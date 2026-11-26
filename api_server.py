#!/usr/bin/env python3
"""
Moon API Server — HTTP wrapper around ai.assistant.Assistant, so Discord/
Telegram bots, the Acode plugin, or anything else that can make an HTTPS
request can drive Moon remotely.

Stdlib only (http.server), matching the rest of Moon. Meant to be paired
with `cloudflared tunnel --url http://localhost:PORT` (or a named tunnel)
to get a public HTTPS URL — see docs/REMOTE.md for the full setup.

SECURITY: this endpoint runs arbitrary shell commands and edits files on
your device on behalf of whoever can reach it. Once it's tunneled to the
internet, the shared secret below is the ONLY thing standing between
"just you" and "anyone with the URL". Treat MOON_API_SECRET like a
password, not a formality:
  - it's generated fresh on first run and printed once, or set your own
    via the MOON_API_SECRET env var
  - every request must send it as: Authorization: Bearer <secret>
  - requests without a valid secret get a 401, period — no dev bypass
  - holding the secret does NOT grant an unrestricted shell by default:
    remote commands are allowlisted (or require per-request approval) —
    see docs/REMOTE.md
"""
from __future__ import annotations
import os, sys, json, re, secrets, hashlib, hmac, time, threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ai.assistant import Assistant
from ai.router import get_active_label
from core.remote_policy import RemotePolicy
from main import resolve_workspace  # reuses the exact same sandbox logic as the CLI

ANSI_RE = re.compile(r"\033\[[0-9;]*m")
SESSION_ID_RE = re.compile(r"[A-Za-z0-9._:-]{1,128}")
MAX_MESSAGE_CHARS = 20_000
MAX_SESSIONS = 64
RATE_WINDOW_SECONDS = 60.0
RATE_LIMIT_PER_WINDOW = 30
STATE_LOCK = threading.RLock()

# ── Secret handling ──────────────────────────────────────────────────────────
SECRET_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "api_secret.txt")

def _harden_secret_file() -> None:
    """Fix permissions on every load, not just first creation — an older
    install may have left the file world-readable."""
    try:
        os.chmod(SECRET_FILE, 0o600)
    except OSError:
        pass


def _load_or_create_secret() -> str:
    env_secret = os.environ.get("MOON_API_SECRET")
    if env_secret:
        return env_secret
    try:
        with open(SECRET_FILE, "r") as f:
            existing = f.read().strip()
            if existing:
                _harden_secret_file()
                return existing
    except FileNotFoundError:
        pass
    new_secret = secrets.token_urlsafe(32)
    os.makedirs(os.path.dirname(SECRET_FILE), exist_ok=True)
    # Create private from the first byte — chmod after open leaves a short
    # window where the secret can be read by another user on the device.
    fd = os.open(SECRET_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(new_secret)
    _harden_secret_file()
    return new_secret

API_SECRET = _load_or_create_secret()

# ── One Assistant per (workspace, session) — sessions map to Discord/Telegram
# chat IDs etc. so each conversation keeps its own history/scope, but they
# all share the same workspace and security mode. ────────────────────────────
_assistants: dict[str, Assistant] = {}
_last_seen: dict[str, float] = {}
_request_times: dict[str, deque] = {}
SESSION_IDLE_EVICT_SECONDS = 60 * 60 * 6  # drop idle sessions after 6h


def _get_assistant(session_id: str, workspace: str, security_mode: str) -> Assistant:
    now = time.time()
    # ThreadingHTTPServer: several chats can arrive at once, and the
    # session maps are shared mutable state.
    with STATE_LOCK:
        # Lazily evict idle sessions so a server left running for days
        # doesn't accumulate Assistant instances (each holds history).
        for sid in [s for s, t in _last_seen.items() if now - t > SESSION_IDLE_EVICT_SECONDS]:
            _assistants.pop(sid, None)
            _last_seen.pop(sid, None)

        if session_id not in _assistants and len(_assistants) >= MAX_SESSIONS:
            oldest = min(_last_seen, key=_last_seen.get)
            _assistants.pop(oldest, None)
            _last_seen.pop(oldest, None)

        _last_seen[session_id] = now
        if session_id not in _assistants:
            # force_autorun is per Assistant: there is no terminal here
            # to answer y/n, and a module-global flag would be
            # overwritten by every new session's persisted settings.
            _assistants[session_id] = Assistant(
                workspace, security_mode=security_mode, force_autorun=True
            )
        return _assistants[session_id]


def _apply_remote_policy(assistant, data: dict) -> None:
    """Apply the request's command policy to this session's Assistant.

    The mode comes from the server environment (not the caller). Only the
    `approve_commands` flag is caller-supplied, and it is honoured only in
    'approval' mode — a trusted bot may set it, a random client cannot
    switch modes by sending a field.
    """
    assistant.remote_policy = RemotePolicy.from_env()
    assistant.remote_approved = data.get("approve_commands") is True


def _rate_allowed(session_id: str) -> bool:
    """Small fixed-window limiter per session. A compromised bearer token
    shouldn't be able to spin up unlimited model calls."""
    now = time.time()
    with STATE_LOCK:
        times = _request_times.setdefault(session_id, deque())
        while times and now - times[0] > RATE_WINDOW_SECONDS:
            times.popleft()
        if len(times) >= RATE_LIMIT_PER_WINDOW:
            return False
        times.append(now)
        if len(_request_times) > MAX_SESSIONS * 2:
            for sid in list(_request_times)[:len(_request_times) - MAX_SESSIONS]:
                _request_times.pop(sid, None)
        return True


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Default logs to stderr with client IP; fine for a terminal, but
        # keep it quiet enough not to spam a phone's logcat under load.
        sys.stderr.write(f"[{self.log_date_time_string()}] {fmt % args}\n")

    def _send_json(self, status: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return False
        token = auth[len("Bearer "):].strip()
        # constant-time compare — this endpoint is internet-reachable,
        # don't leak secret-guessing info through response timing
        return hmac.compare_digest(token, API_SECRET)

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {"ok": True, "model": get_active_label()})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return

        if self.path != "/chat":
            self._send_json(404, {"error": "not found"})
            return

        length = int(self.headers.get("Content-Length", 0))
        if length == 0 or length > 200_000:  # generous cap against abuse
            self._send_json(400, {"error": "missing or oversized body"})
            return

        try:
            data = json.loads(self.rfile.read(length))
        except json.JSONDecodeError:
            self._send_json(400, {"error": "invalid JSON"})
            return

        # session_id lets each Discord channel / Telegram chat / Acode tab
        # keep independent conversation history and !scope, while sharing
        # one workspace. Falls back to a single shared session if omitted
        # (fine for solo Termux-only use). Keep it bounded: an arbitrary
        # client-supplied key would otherwise create unbounded sessions.
        session_id = str(data.get("session_id") or "default")
        if not SESSION_ID_RE.fullmatch(session_id):
            self._send_json(400, {"error": "invalid session_id"})
            return
        if not _rate_allowed(session_id):
            self._send_json(429, {"error": "rate limit exceeded — slow down"})
            return

        message = (data.get("message") or "").strip()
        if not message:
            self._send_json(400, {"error": "'message' is required"})
            return
        if len(message) > MAX_MESSAGE_CHARS:
            self._send_json(400, {"error": "message too long"})
            return

        try:
            assistant = _get_assistant(session_id, WORKSPACE, SECURITY_MODE)
            _apply_remote_policy(assistant, data)
            raw_response = assistant.chat(message)
            clean_response = ANSI_RE.sub("", raw_response or "")
            self._send_json(200, {"response": clean_response, "session_id": session_id})
        except Exception as e:
            # Don't leak tracebacks to the internet — log locally, return
            # a generic message.
            sys.stderr.write(f"[error] session={session_id}: {e}\n")
            self._send_json(500, {"error": "internal error — check the Termux console"})


def main():
    global WORKSPACE, SECURITY_MODE
    workspace_arg = sys.argv[2] if len(sys.argv) > 2 and sys.argv[1] == "--workspace" else None
    WORKSPACE, SECURITY_MODE = resolve_workspace(workspace_arg)
    os.makedirs(WORKSPACE, exist_ok=True)

    # 'high' security mode means every AI-issued command waits on a y/n
    # typed into a terminal (see ai.assistant.confirm_cmd, which calls
    # input()). There's no terminal here — this is a headless HTTP
    # server, potentially answering a Discord message. Depending on how
    # it's started, that either hangs a request-handling thread forever
    # (real TTY attached) or silently skips every command (stdin closed,
    # input() raises EOFError immediately) — both are worse than refusing
    # to start with a clear explanation.
    if SECURITY_MODE == "high":
        sys.stderr.write(
            "\n  ✗ can't start the API server in 'high' security mode.\n"
            "    high mode requires answering a y/n prompt for every command,\n"
            "    which only works in an interactive terminal — not over HTTP.\n\n"
            "    switch to medium (sandboxed, no per-command prompts) first:\n"
            "      moon            # then run: !security medium\n\n"
        )
        sys.exit(1)

    # No human is available to answer a confirmation prompt over HTTP,
    # so every assistant created by _get_assistant() gets its own
    # force_autorun=True (see there) rather than requests silently
    # hanging or being skipped.

    port = int(os.environ.get("MOON_API_PORT", "8765"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)

    print(f"\n  Moon API server")
    print(f"  ───────────────")
    print(f"  listening : http://127.0.0.1:{port}  (localhost only — tunnel to expose it)")
    print(f"  workspace : {WORKSPACE}")
    print(f"  security  : {SECURITY_MODE}")
    print(f"  autorun   : forced ON (see note above — no confirmation prompts over HTTP)")
    policy = RemotePolicy.from_env()
    print(f"  commands  : remote mode={policy.mode} "
          f"({'allowlist: ' + ', '.join(sorted(policy.allowlist)) if policy.mode == 'allowlist' else 'see docs/REMOTE.md'})")
    print(f"  secret    : {API_SECRET}")
    print(f"              (saved to config/api_secret.txt — send as 'Authorization: Bearer <secret>')")
    print(f"  model     : {get_active_label()}")
    print(f"\n  next: in another Termux session, run:")
    print(f"    cloudflared tunnel --url http://localhost:{port}")
    print(f"\n  ctrl+C to stop\n")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  shutting down.")
        server.shutdown()


if __name__ == "__main__":
    main()

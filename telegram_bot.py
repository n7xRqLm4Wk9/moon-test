#!/usr/bin/env python3
"""
Moon Telegram bot — lets you chat with Moon from Telegram.

Long-polls Telegram's Bot API (getUpdates) rather than using a webhook,
so it needs no public URL of its own — it talks to api_server.py over
localhost, the same as anything else running on the phone. The tunnel
you set up for Discord/Acode/browser access isn't needed for this at
all.

SECURITY: this bot has the same reach as api_server.py itself — full
shell/file access on your phone, mediated through Moon. It only ever
acts on messages from TELEGRAM_CHAT_ID; every other chat is logged and
silently ignored. That check is load-bearing. If you ever want a second
person to use this bot, don't just remove the check — give them their
own session_id and think through what they should and shouldn't be able
to do first.
"""
from __future__ import annotations
import os, sys, json, time, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from core.remote_policy import chat_allowed  # noqa: E402


def _load_env_file() -> dict:
    """Same simple KEY="value" parsing convention used elsewhere in this
    project (see ai/openrouter_client.py's _load_env_file)."""
    path = os.path.join(HERE, "config", "api_key.env")
    env: dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                env[key.strip()] = val.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return env


_ENV = _load_env_file()


def _get(name: str) -> str | None:
    # Exported env vars win over the file, matching the rest of the project.
    return os.environ.get(name) or _ENV.get(name)


BOT_TOKEN = _get("TELEGRAM_BOT_TOKEN")
ALLOWED_CHAT_ID = _get("TELEGRAM_CHAT_ID")

if not BOT_TOKEN:
    sys.exit("TELEGRAM_BOT_TOKEN not set in config/api_key.env — see docs/REMOTE.md")
if not ALLOWED_CHAT_ID:
    sys.exit("TELEGRAM_CHAT_ID not set in config/api_key.env — see docs/REMOTE.md")

API_PORT = os.environ.get("MOON_API_PORT", "8765")
# In 'approval' remote mode, this bot speaks only for the one authorized
# chat, so an explicit opt-in can mark its requests as approved. Leave it
# unset and remote commands stay blocked unless the server is in allowlist
# mode. Never set this for a shared bot.
APPROVE_REMOTE_COMMANDS = os.environ.get("MOON_TELEGRAM_APPROVE_COMMANDS", "").lower() in ("1", "true", "yes")
SECRET_FILE = os.path.join(HERE, "config", "api_secret.txt")


def _load_api_secret() -> str:
    try:
        with open(SECRET_FILE, "r", encoding="utf-8") as f:
            secret = f.read().strip()
            if secret:
                return secret
    except FileNotFoundError:
        pass
    sys.exit(
        f"{SECRET_FILE} not found or empty.\n"
        "api_server.py generates this on first run — start it at least "
        "once (or make sure the moon-api service is running) before this bot."
    )


API_SECRET = _load_api_secret()
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"


def tg_call(method: str, timeout: int = 40, **params) -> dict:
    url = f"{TELEGRAM_API}/{method}"
    data = json.dumps(params).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def send_message(chat_id: str, text: str) -> None:
    # Telegram caps messages at 4096 chars — split long Moon responses
    # rather than letting sendMessage fail outright on a long one.
    if not text:
        text = "(empty response)"
    for i in range(0, len(text), 4000):
        chunk = text[i : i + 4000]
        try:
            tg_call("sendMessage", chat_id=chat_id, text=chunk)
        except Exception as e:
            print(f"[error] sendMessage failed: {e}", file=sys.stderr)


def call_moon(message: str, session_id: str) -> str:
    url = f"http://127.0.0.1:{API_PORT}/chat"
    payload = json.dumps({
        "message": message,
        "session_id": session_id,
        "approve_commands": APPROVE_REMOTE_COMMANDS,
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {API_SECRET}",
        },
    )
    try:
        # Generous timeout — some Moon turns (agentic fix loops, slow
        # models) genuinely take a while; failing fast here would just
        # mean "no reply" for something that was actually still working.
        with urllib.request.urlopen(req, timeout=300) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("response") or "(empty response)"
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:300]
        return f"[Moon API error {e.code}] {body}"
    except urllib.error.URLError as e:
        return f"[can't reach Moon locally] {e.reason} — is api_server.py running? (sv status moon-api)"
    except Exception as e:
        return f"[error] {e}"


def main() -> None:
    print(f"Moon Telegram bot started — authorized chat: {ALLOWED_CHAT_ID}")
    offset: int | None = None

    while True:
        try:
            params = {"timeout": 30}
            if offset is not None:
                params["offset"] = offset
            updates = tg_call("getUpdates", timeout=40, **params)
        except Exception as e:
            print(f"[poll error] {e} — retrying in 5s", file=sys.stderr)
            time.sleep(5)
            continue

        for update in updates.get("result", []):
            offset = update["update_id"] + 1
            msg = update.get("message")
            if not msg or "text" not in msg:
                continue

            chat_id = str(msg["chat"]["id"])
            text = msg["text"]

            if not chat_allowed(chat_id, ALLOWED_CHAT_ID):
                # Never act on this — logged so you can see if someone's
                # poking at the bot, but no response is sent, no
                # acknowledgment that it even exists.
                # Don't log message bodies from strangers — the log is a
                # side channel for content they weren't authorized to send.
                print(f"[blocked] unauthorized chat_id {chat_id} ({len(text)} chars)")
                continue

            if text.strip() == "/start":
                send_message(chat_id, "Moon is online. Send any message to chat with it.")
                continue

            session_id = f"telegram-{chat_id}"
            reply = call_moon(text, session_id)
            send_message(chat_id, reply)


if __name__ == "__main__":
    main()

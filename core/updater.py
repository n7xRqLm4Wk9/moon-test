"""Moon self-update: lightweight, consent-based check against GitHub releases.

Design rules:
- Never blocks the REPL for long: 3s network timeout, silent on any failure.
- At most one GitHub call per 24h (cached in config/update_check.json).
- Never downloads anything without an explicit yes from the person.
- THE DOWNLOADED ZIP IS VERIFIED BEFORE OVERLAYING: releases that carry a
  SHA256SUMS asset (published by the release-sums CI) must match —
  mismatch or absence is a refusal, the install stays untouched.
- Only https to GitHub hosts; redirects to any other host are refused.
- Overlays the new tree onto the current install while preserving local
  state: config/api_key.env, config/connectors.env, config/opencode.env,
  config/session.db, config/update_check.json,
  logs/ — your token, setup flag and history survive an update.
- Set MOON_NO_UPDATE_CHECK=1 to disable entirely.

The zip-slip / integrity helpers are deliberately duplicated from
launch.py — the launcher must stay stdlib-only and self-contained, and
this file must work identically inside an already-installed tree.
Keep the two in sync.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from io import BytesIO

MOON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Where person-owned state lives — same contract as config.settings:
# defaults to the install root, overridable via MOON_HOME (the launcher
# sets it). Only the 24h update-check cache honors this; the overlay
# target stays the install root on purpose.
MOON_HOME = os.environ.get("MOON_HOME") or MOON_ROOT

try:
    from config.settings import APP_VERSION
except Exception:  # updater must never take Moon down
    APP_VERSION = "2.6.0"

REPO = "n7xRqLm4Wk9/moon-test"
RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASE_TAG_API = f"https://api.github.com/repos/{REPO}/releases/tags/{{tag}}"
ZIP_URL = f"https://codeload.github.com/{REPO}/zip/refs/tags/{{tag}}"
UA = "moon-updater"

# ── HTTPS, GitHub hosts only (mirror of launch.py) ─────────────────────────────
def _allowed_host(host: str) -> bool:
    host = (host or "").lower()
    return (host in ("api.github.com", "codeload.github.com", "github.com")
            or host.endswith(".githubusercontent.com"))


class _GitHubOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlparse(newurl)
        if u.scheme != "https":
            raise urllib.error.URLError(f"refusing non-https redirect to {newurl!r}")
        if not _allowed_host(u.hostname):
            raise urllib.error.URLError(
                f"refusing redirect to {u.hostname!r} — GitHub hosts only")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_GitHubOnlyRedirectHandler())


def _open(req: urllib.request.Request, timeout: float):
    u = urllib.parse.urlparse(req.full_url)
    if u.scheme != "https" or not _allowed_host(u.hostname):
        raise urllib.error.URLError(f"refusing non-GitHub/non-https URL: {req.full_url!r}")
    return _opener.open(req, timeout=timeout)


# ── integrity verification (mirror of launch.py) ───────────────────────────────
def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return ((info.external_attr >> 16) & 0o170000) == 0o120000


def _safe_extract(zf: zipfile.ZipFile, dest: str) -> None:
    dest_real = os.path.realpath(dest)
    for info in zf.infolist():
        name = info.filename
        if _is_symlink(info):
            raise ValueError(f"symlink in archive: {name!r}")
        norm = name.replace("\\", "/")
        if norm.startswith("/") or (len(norm) > 1 and norm[1] == ":"):
            raise ValueError(f"absolute path in archive: {name!r}")
        parts = [p for p in norm.split("/") if p not in ("", ".")]
        if ".." in parts:
            raise ValueError(f"path traversal in archive: {name!r}")
        target = os.path.realpath(os.path.join(dest_real, *parts))
        if target != dest_real and not target.startswith(dest_real + os.sep):
            raise ValueError(f"archive member escapes destination: {name!r}")
    zf.extractall(dest)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def expected_hash_from(sums_text):
    m = re.search(r"[0-9a-fA-F]{64}", sums_text or "")
    return m.group(0).lower() if m else None


def verify_zip_bytes(data: bytes, sums_text) -> None:
    expected = expected_hash_from(sums_text)
    if not expected:
        raise ValueError("SHA256SUMS is missing or malformed — refusing to install (fail-closed)")
    actual = sha256_bytes(data)
    if actual != expected:
        raise ValueError(
            f"SHA256 mismatch — expected {expected[:16]}…, got {actual[:16]}… — refusing to install")


def fetch_sha256sums(tag: str, timeout: float = 3.0):
    req = urllib.request.Request(
        RELEASE_TAG_API.format(tag=tag),
        headers={"User-Agent": UA, "Accept": "application/vnd.github+json"},
    )
    with _open(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    asset = None
    for a in data.get("assets", []) or []:
        if a.get("name") == "SHA256SUMS":
            asset = a
            break
    if not asset:
        return None
    areq = urllib.request.Request(
        asset.get("url", ""),
        headers={"User-Agent": UA, "Accept": "application/octet-stream"},
    )
    with _open(areq, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")

CACHE_PATH = os.path.join(MOON_HOME, "config", "update_check.json")
CHECK_INTERVAL = 24 * 3600

# Paths (relative to install root) that belong to the person, not to Moon.
_PRESERVE_FILES = (
    os.path.join("config", "api_key.env"),
    os.path.join("config", "connectors.env"),
    os.path.join("config", "opencode.env"),
    os.path.join("config", "session.db"),
    os.path.join("config", "update_check.json"),
)
_PRESERVE_DIRS = ("logs",)

_DIM = "\033[90m"
_GRN = "\033[32m"
_YEL = "\033[33m"
_RED = "\033[31m"
_RST = "\033[0m"

_VERSION_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


def parse_version(text: str):
    """'v2.1.0' / '2.1.0' → (2, 1, 0); None if unparseable."""
    if not text:
        return None
    m = _VERSION_RE.search(str(text).strip())
    if not m:
        return None
    return tuple(int(p) for p in m.groups())


def _launcher_mode() -> bool:
    """True when running under `mooncode` (launch.py). Its prunable runtime
    cache must never be overlaid — updates are the launcher's job."""
    return bool(os.environ.get("MOON_RUNTIME"))


def is_newer(latest, current) -> bool:
    new, cur = parse_version(latest), parse_version(current)
    if new is None or cur is None:
        return False
    return new > cur


# ── cache ──────────────────────────────────────────────────────────────────────
def _read_cache() -> dict:
    try:
        with open(CACHE_PATH) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_cache(latest: str) -> None:
    try:
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        with open(CACHE_PATH, "w") as f:
            json.dump({"checked_at": time.time(), "latest": latest}, f)
    except Exception:
        pass


# ── network ────────────────────────────────────────────────────────────────────
def latest_release_tag(timeout: float = 3.0) -> str | None:
    req = urllib.request.Request(RELEASE_API, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    with _open(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", "replace"))
    tag = payload.get("tag_name") if isinstance(payload, dict) else None
    return tag if parse_version(tag) else None


def check(force: bool = False) -> dict:
    """Compare installed APP_VERSION against the latest GitHub release.

    Uses the 24h cache unless force=True. Never raises."""
    current = APP_VERSION
    if os.environ.get("MOON_NO_UPDATE_CHECK"):
        return {"current": current, "latest": None, "newer": False, "source": "disabled"}
    cached = _read_cache()
    fresh = cached and (time.time() - cached.get("checked_at", 0)) < CHECK_INTERVAL
    if fresh and not force:
        latest = cached.get("latest")
        return {"current": current, "latest": latest,
                "newer": is_newer(latest, current), "source": "cache"}
    try:
        latest = latest_release_tag()
    except Exception:
        return {"current": current, "latest": None, "newer": False, "source": "network-error"}
    if latest:
        _write_cache(latest)
    return {"current": current, "latest": latest,
            "newer": is_newer(latest, current), "source": "network"}


# ── update ─────────────────────────────────────────────────────────────────────
def _download_release_zip(tag: str, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(ZIP_URL.format(tag=tag), headers={"User-Agent": UA})
    with _open(req, timeout=timeout) as resp:
        return resp.read()


def _overlay(tree: str, dest: str) -> int:
    """Copy tree to dest, preserving local state and refusing destination links."""
    copies = []
    for dirpath, dirs, files in os.walk(tree):
        rel_dir = os.path.relpath(dirpath, tree)
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__")
                   and not any(os.path.normpath(os.path.join(rel_dir, d)) == p
                               for p in _PRESERVE_DIRS)]
        for name in files:
            rel = os.path.normpath(os.path.join(rel_dir, name)) if rel_dir != "." else name
            if rel in _PRESERVE_FILES or any(rel == d or rel.startswith(d + os.sep) for d in _PRESERVE_DIRS):
                continue
            copies.append((os.path.join(dirpath, name), rel))
    # Check all existing target components before writing any files. Following
    # a local symlink could otherwise overwrite files outside the install.
    for _, rel in copies:
        current = dest
        for part in rel.split(os.sep):
            current = os.path.join(current, part)
            if os.path.islink(current):
                raise ValueError(f"symlink in update destination: {rel!r}")
    written = 0
    for src, rel in copies:
        target = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(src, target)
        written += 1
    return written


def perform_update(tag: str, download_bytes=None) -> tuple[bool, str]:
    """Download the tag's zip and overlay it onto the install. Never raises."""
    if _launcher_mode():
        return False, ("updates are managed by the mooncode launcher — it fetches the "
                       "latest release automatically; see $MOON_RUNTIME/.cache state via `moon doctor`")
    overlay_started = False
    try:
        data = download_bytes() if download_bytes else _download_release_zip(tag)
        # Download the tag's sums FIRST — a zip that can't be verified is
        # not installed at all (fail-closed). Detail yields to integrity.
        sums = None
        sums_error = None
        try:
            sums = fetch_sha256sums(tag)
        except Exception as e:
            sums_error = e
        if sums_error is not None:
            return False, (f"refusing to install {tag}: could not fetch SHA256SUMS — "
                           "check your connection and retry; your install is unchanged")
        if sums is None:
            return False, (f"refusing to install {tag}: release has no SHA256SUMS asset — "
                           "retry later or report the release; your install is unchanged")
        verify_zip_bytes(data, sums)
        with tempfile.TemporaryDirectory(prefix="moon-update-") as tmp:
            with zipfile.ZipFile(BytesIO(data)) as zf:
                _safe_extract(zf, tmp)
            entries = [e for e in os.scandir(tmp) if e.is_dir()]
            if len(entries) == 1:
                tree = entries[0].path
            else:  # zip lays files at its root
                tree = tmp
            if not os.path.isfile(os.path.join(tree, "main.py")):
                return False, "update archive didn't look like Moon (no main.py) — left your install untouched"
            overlay_started = True
            written = _overlay(tree, MOON_ROOT)
        return True, f"updated to {tag} ({written} files)"
    except Exception as exc:
        if overlay_started:
            return False, (f"update failed while copying files: {exc} — install may be partially updated; "
                           "back up local data and reinstall a verified release")
        return False, f"update failed: {exc} — your install is unchanged; check the connection or release and retry"


# ── prompt ─────────────────────────────────────────────────────────────────────
def maybe_prompt(force: bool = False, result: dict | None = None) -> str:
    """REPL-launch check. Returns one of: disabled, non-tty, up-to-date,
    declined, failed, updated."""
    if os.environ.get("MOON_NO_UPDATE_CHECK"):
        return "disabled"
    if _launcher_mode():
        return "launcher-managed"
    try:
        interactive = sys.stdin.isatty()
    except Exception:
        interactive = False
    if not interactive:
        return "non-tty"
    res = result if result is not None else check(force=force)
    if res.get("source") == "network-error":
        return "failed"
    if not res.get("newer"):
        return "up-to-date"
    tag = res.get("latest")
    print(f"\n{_YEL}  ✦ Moon {tag} is available{_RST} {_DIM}(you have v{res['current']}){_RST}")
    print(f"{_DIM}  Moon checks GitHub for new releases · MOON_NO_UPDATE_CHECK=1 to disable{_RST}")
    try:
        answer = input(f"{_YEL}  Update now and restart? [Y/n] {_RST}").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return "declined"
    if answer not in ("", "y", "yes"):
        return "declined"
    ok, msg = perform_update(tag)
    if ok:
        print(f"{_GRN}  ✓ {msg}{_RST} {_DIM}· restarting…{_RST}\n")
        return "updated"
    print(f"{_RED}  ✗ {msg}{_RST}\n")
    return "failed"


def force_update() -> int:
    """`moon update` — bypass the cache, then prompt."""
    if _launcher_mode():
        print(f"{_DIM}  ✓ the mooncode launcher checks GitHub at every launch — "
              f"it already runs the latest release{_RST}")
        return 0
    res = check(force=True)
    if not res.get("latest"):
        if res.get("source") == "network-error":
            print(f"{_RED}  ✗ couldn't reach GitHub — are you offline?{_RST}")
            return 1
        print(f"{_DIM}  ✓ Moon is up to date (v{res['current']}){_RST}")
        return 0
    if not res.get("newer"):
        print(f"{_GRN}  ✓ Moon is up to date (v{res['current']}){_RST} {_DIM}· latest release: {res['latest']}{_RST}")
        return 0
    outcome = maybe_prompt(force=True, result=res)
    return 0 if outcome in ("updated", "declined") else 1

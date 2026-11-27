"""Moon self-update: lightweight, consent-based check against GitHub releases.

Design rules:
- Never blocks the REPL for long: 3s network timeout, silent on any failure.
- At most one GitHub call per 24h (cached in config/update_check.json).
- Never downloads anything without an explicit yes from the person.
- Overlays the new tree onto the current install while preserving local
  state: config/api_key.env, config/session.db, config/update_check.json,
  logs/ — your token, setup flag and history survive an update.
- Set MOON_NO_UPDATE_CHECK=1 to disable entirely.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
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
    APP_VERSION = "2.2.2"

REPO = "n7xRqLm4Wk9/moon-test"
RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/latest"
ZIP_URL = f"https://codeload.github.com/{REPO}/zip/refs/tags/{{tag}}"
UA = "moon-updater"

CACHE_PATH = os.path.join(MOON_HOME, "config", "update_check.json")
CHECK_INTERVAL = 24 * 3600

# Paths (relative to install root) that belong to the person, not to Moon.
_PRESERVE_FILES = (
    os.path.join("config", "api_key.env"),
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
    with urllib.request.urlopen(req, timeout=timeout) as resp:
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
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _overlay(tree: str, dest: str) -> int:
    """Copy tree → dest, skipping local state. Returns files written."""
    written = 0
    for dirpath, dirs, files in os.walk(tree):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__")]
        rel_dir = os.path.relpath(dirpath, tree)
        target_dir = os.path.join(dest, rel_dir) if rel_dir != "." else dest
        os.makedirs(target_dir, exist_ok=True)
        for name in files:
            src = os.path.join(dirpath, name)
            rel = os.path.normpath(os.path.join(rel_dir, name)) if rel_dir != "." else name
            if rel in _PRESERVE_FILES:
                continue
            if any(rel == d or rel.startswith(d + os.sep) for d in _PRESERVE_DIRS):
                continue
            shutil.copy2(src, os.path.join(target_dir, name))
            written += 1
    return written


def perform_update(tag: str, download_bytes=None) -> tuple[bool, str]:
    """Download the tag's zip and overlay it onto the install. Never raises."""
    if _launcher_mode():
        return False, ("updates are managed by the mooncode launcher — it fetches the "
                       "latest release automatically; see $MOON_RUNTIME/.cache state via `moon doctor`")
    try:
        data = download_bytes() if download_bytes else _download_release_zip(tag)
        with tempfile.TemporaryDirectory(prefix="moon-update-") as tmp:
            with zipfile.ZipFile(BytesIO(data)) as zf:
                zf.extractall(tmp)
            entries = [e for e in os.scandir(tmp) if e.is_dir()]
            if len(entries) == 1:
                tree = entries[0].path
            else:  # zip lays files at its root
                tree = tmp
            if not os.path.isfile(os.path.join(tree, "main.py")):
                return False, "update archive didn't look like Moon (no main.py) — left your install untouched"
            written = _overlay(tree, MOON_ROOT)
        return True, f"updated to {tag} ({written} files)"
    except Exception as exc:
        return False, f"update failed: {exc} — your install is unchanged"


# ── prompt ─────────────────────────────────────────────────────────────────────
def maybe_prompt(force: bool = False) -> str:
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
    res = check(force=force)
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
        home = os.environ.get("MOON_HOME", "~/.moon")
        print(f"{_DIM}  ✓ the mooncode launcher fetches the latest release automatically "
              f"(its check is ≤24h old){_RST}")
        print(f"{_DIM}  force a re-fetch now: rm \"{home}/config/update_check.json\"{_RST}")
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
    result = maybe_prompt(force=True)
    return 0 if result in ("updated", "declined") else 1

"""
Settings — global configuration for Moon.
"""

import os

MOON_ROOT = os.path.dirname(os.path.dirname(__file__))

# State home — everything that belongs to the person rather than the code:
# config/api_key.env, config/session.db, logs/, the update-check cache and
# the default workspace/sandbox fallbacks. Defaults to MOON_ROOT (classic
# install keeps one folder); `moon`'s launcher sets MOON_HOME so the app
# source can live in a throwaway, versioned runtime cache while state stays.
MOON_HOME = os.environ.get("MOON_HOME") or MOON_ROOT

# Workspace path (override via env var) — used when security mode is LOW
WORKSPACE_DIR = os.environ.get(
    "MOON_WORKSPACE",
    os.path.join(MOON_HOME, "workspace"),
)

# ── Security modes ──────────────────────────────────────────────────────────
# low    : full filesystem access (workspace, ~, /sdcard, /storage) — system
#          dirs still blocked. AI commands run per the !autorun setting.
# medium : sandboxed to /sdcard/moon-prj (created if missing). AI commands
#          run per the !autorun setting.
# high   : sandboxed to /sdcard/moon-prj (created if missing). EVERY AI
#          command (<run_cmd>) requires manual y/n confirmation, regardless
#          of !autorun.
SECURITY_MODES = ("low", "medium", "high")
DEFAULT_SECURITY_MODE = "medium"

SANDBOX_DIR_NAME = "moon-prj"
SANDBOX_CANDIDATES = ("/sdcard", "/storage/emulated/0")


def _find_or_create_sandbox() -> str:
    """Locate an existing moon-prj dir on sdcard/storage, or create one."""
    for base in SANDBOX_CANDIDATES:
        cand = os.path.join(base, SANDBOX_DIR_NAME)
        if os.path.isdir(cand):
            return cand
    for base in SANDBOX_CANDIDATES:
        if os.path.isdir(base):
            cand = os.path.join(base, SANDBOX_DIR_NAME)
            try:
                os.makedirs(cand, exist_ok=True)
                return cand
            except Exception:
                continue
    # Fallback (e.g. non-Android dev env): keep it inside the project
    cand = os.path.join(MOON_HOME, SANDBOX_DIR_NAME)
    os.makedirs(cand, exist_ok=True)
    return cand


def storage_reachable() -> bool:
    """Whether shared device storage is actually writable — i.e. on
    Termux, whether `termux-setup-storage` has been run.

    _find_or_create_sandbox() above already falls back safely on its own
    if not, so nothing breaks without calling this. It exists purely so
    the startup path in main.py can tell the person *why* their project
    landed inside Moon's own install folder instead of shared storage —
    previously that fallback happened with zero explanation, which looked
    like a bug rather than a missing one-time permission step."""
    for base in SANDBOX_CANDIDATES:
        if not os.path.isdir(base):
            continue
        try:
            probe = os.path.join(base, ".moon_write_test")
            with open(probe, "w") as f:
                f.write("")
            os.remove(probe)
            return True
        except Exception:
            continue
    return False


def _session_store():
    # Imported lazily to avoid a hard import-order dependency between
    # config/ and core/ at module load time (config.settings is imported
    # very early, before core/ may be fully set up).
    from core.session_store import SessionStore
    return SessionStore()


def load_security_mode() -> str:
    """Local, per-device setting — see SessionStore docstring for why
    security_mode lives in the local SQLite cache rather than synced
    via the server/account."""
    try:
        mode = _session_store().get_setting("security_mode")
        if mode in SECURITY_MODES:
            return mode
    except Exception:
        pass
    return DEFAULT_SECURITY_MODE


def save_security_mode(mode: str) -> bool:
    if mode not in SECURITY_MODES:
        return False
    try:
        return _session_store().set_setting("security_mode", mode)
    except Exception:
        return False


# Default AI parameters
DEFAULT_MAX_TOKENS = 2048
DEFAULT_TEMPERATURE = 0.2

# UI
PROMPT_SYMBOL = "▶ "
APP_NAME = "Moon"
APP_VERSION = "2.4.1"

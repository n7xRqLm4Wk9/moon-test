"""
Mid-turn checkpointing.

Moon's turns can get long (multi-file writes + observe→continue rounds) and
the process can die at any point — Ctrl+C, Termux being swiped away, a
crashed stream. The undo manifest (in Assistant) makes file writes
recoverable, but nothing recorded *what a turn did*, so the next launch
couldn't tell the user "your last turn was interrupted and it touched
these files".

This module is that record. One small JSON file at
$MOON_HOME/config/checkpoint.json (MOON_HOME falls back to the install
root, like session_store):

  - Assistant re-writes it after every mutating action (file write/edit/
    delete, command about to run? no — command actually ran).
  - chat() clears it in a `finally`, so it only ever survives a crash.
  - On the next chat() call, a leftover checkpoint prints a one-time
    warning naming the files, then is deleted — notices never repeat.

Checkpoints older than TTL_SECONDS are discarded silently: an interruption
from last week isn't actionable anymore.
"""
from __future__ import annotations
import json
import os
import time

TTL_SECONDS = 24 * 3600


def _state_path() -> str:
    root = os.environ.get("MOON_HOME") or os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "config", "checkpoint.json")


def load() -> dict | None:
    """Return a fresh checkpoint dict, or None. Never raises."""
    try:
        with open(_state_path()) as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        if time.time() - float(data.get("ts", 0)) > TTL_SECONDS:
            return None
        return data
    except (OSError, ValueError, TypeError):
        return None


def save(workspace: str, user_input: str,
         files: list[str] | None = None,
         commands: list[str] | None = None) -> None:
    """Merge `files`/`commands` into the checkpoint (created on first call)."""
    path = _state_path()
    try:
        data = load() or {"workspace": workspace,
                          "user_input": (user_input or "")[:140],
                          "files": [], "commands": [], "ts": time.time()}
        data["workspace"] = workspace
        data["user_input"] = (user_input or data.get("user_input", ""))[:140]
        data.setdefault("files", [])
        data.setdefault("commands", [])
        if files:
            data["files"] = (data["files"] + list(files))[-30:]
        if commands:
            data["commands"] = (data["commands"] + list(commands))[-30:]
        data["ts"] = time.time()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        pass  # checkpointing must never break a turn


def consume(workspace: str) -> dict | None:
    """Load-and-delete in one step: one-time notice for the next turn."""
    data = load()
    clear()
    if data and data.get("workspace") == workspace:
        return data
    return None


def clear() -> None:
    try:
        os.remove(_state_path())
    except OSError:
        pass

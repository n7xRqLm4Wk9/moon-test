"""Raw model-reply receipts for debugging lost-code reports.

Every reply is written as JSON under $MOON_HOME/logs/ (default: the
install's own logs/; override MOON_RAW_LOG_DIR), chmod 600, newest 10 kept. This is a debugging
side channel only — it never affects the prompt or the tool loop.
"""
from __future__ import annotations

import glob
import json
import os
import time
import uuid

MAX_FILES = 10


def log_dir() -> str:
    override = os.environ.get("MOON_RAW_LOG_DIR")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    root = os.environ.get("MOON_HOME") or os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "logs")


def _harden(path: str, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _prune(directory: str) -> None:
    files = glob.glob(os.path.join(directory, "raw-*.json"))
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for old in files[MAX_FILES:]:
        try:
            os.remove(old)
        except OSError:
            pass


def log_reply(*, model: str, reply: str, finish_reason=None, stop_reason=None,
              usage=None, streamed: bool = False, tool_calls=None,
              interrupted: bool = False) -> str | None:
    """Write one raw reply receipt. Never raises into the model call path."""
    try:
        directory = log_dir()
        os.makedirs(directory, exist_ok=True)
        _harden(directory, 0o700)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        # unique suffix: Windows' coarse clock can quantize time_ns() to
        # ~15.6ms, which used to collide under O_EXCL and drop receipts
        name = f"raw-{stamp}-{os.getpid()}-{time.time_ns() % 1_000_000:06d}-{uuid.uuid4().hex[:8]}.json"
        path = os.path.join(directory, name)
        payload = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime()),
            "model": model,
            "finish_reason": finish_reason,
            "stop_reason": stop_reason,
            "usage": usage,
            "streamed": streamed,
            "interrupted": interrupted,
            "tool_calls": tool_calls or [],
            "reply": reply,
        }
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        _harden(path, 0o600)
        _prune(directory)
        return path
    except Exception:
        return None

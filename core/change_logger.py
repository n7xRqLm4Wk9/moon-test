"""
Change logger — one file per timestamp, central to the Moon install.

Every file is named exactly:

    log:[dd/mm/yy]:[HH:MM:SS Europe/Paris]

Multiple changes in the same second are appended to that same file as
separate entries, so the filename format never needs a collision suffix.

Set MOON_CHANGE_LOG=0 to disable logging (useful in tests).
"""
from __future__ import annotations
import glob
import os
import threading
from datetime import datetime, timedelta, timezone

from config.settings import MOON_HOME

# Windows forbids ':' in filenames, so the exact POSIX format would always
# fail there (and the fallback must avoid it too). Keep the look-alike
# philosophy used for '/': on Windows the colon becomes the look-alike
# modifier letter \uA789 instead of making logging silently do nothing.
_COLON = "\uA789" if os.name == "nt" else ":"

LOG_DIR = os.path.join(MOON_HOME, "logs")
_LOCK = threading.RLock()

try:
    from zoneinfo import ZoneInfo
    _PARIS = ZoneInfo("Europe/Paris")
except Exception:  # Python 3.8 without backports.zoneinfo
    _PARIS = None


def _last_sunday(year: int, month: int) -> datetime:
    if month == 12:
        last = datetime(year, 12, 31)
    else:
        last = datetime(year, month + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def paris_now() -> datetime:
    """Current time in Europe/Paris, stdlib-only on 3.8+."""
    utc = datetime.now(timezone.utc)
    if _PARIS is not None:
        return utc.astimezone(_PARIS)
    # Fallback: CEST runs from the last Sunday in March to the last Sunday
    # in October. Close enough for filenames on devices without zoneinfo.
    start = _last_sunday(utc.year, 3).replace(hour=1, tzinfo=timezone.utc)
    end = _last_sunday(utc.year, 10).replace(hour=1, tzinfo=timezone.utc)
    offset = 2 if start <= utc < end else 1
    return utc.astimezone(timezone(timedelta(hours=offset)))


def format_stamp(now: datetime | None = None) -> tuple[str, str]:
    now = now or paris_now()
    return now.strftime("%d/%m/%y"), now.strftime("%H:%M:%S")


def log_filename(now: datetime | None = None) -> str:
    day, clock = format_stamp(now)
    # POSIX/Android filenames cannot contain '/'. Use the look-alike
    # division slash so the title still reads dd/mm/yy.
    date = day.replace("/", "⁄")
    zone = "Europe⁄Paris"  # '/' is a path separator, so use the look-alike
    return f"log{_COLON}[{date}]{_COLON}[{clock} {zone}]"


class ChangeLogger:
    """Tiny instance wrapper so callers can hold a logger per session."""

    LOG_DIR = LOG_DIR

    @staticmethod
    def log(kind: str, summary: str, details: str = "", workspace: str = "") -> str | None:
        return log(kind, summary, details, workspace)


def log(kind: str, summary: str, details: str = "", workspace: str = "") -> str | None:
    """Append one change entry and return the log file path."""
    if os.environ.get("MOON_CHANGE_LOG", "1") == "0":
        return None

    now = paris_now()
    day, clock = format_stamp(now)
    name = log_filename(now)
    path = os.path.join(LOG_DIR, name)
    entry = (
        f"# {name}\n\n"
        f"- type: {kind}\n"
        f"- when: {day} {clock} Europe/Paris\n"
        f"- workspace: {workspace or '-'}\n"
        f"- summary: {summary}\n"
    )
    if details:
        entry += f"\n{details.rstrip()}\n"
    entry += "\n---\n\n"

    with _LOCK:
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(entry)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            return path
        except OSError:
            # FAT-formatted /sdcard can reject ':'. Keep a readable fallback
            # rather than breaking the change the caller just made.
            safe_name = f"log{_COLON}[{day.replace('/', '⁄')}]_[{clock.replace(':', '-')} Europe Paris]"
            safe_path = os.path.join(LOG_DIR, safe_name)
            try:
                with open(safe_path, "a", encoding="utf-8") as f:
                    f.write(entry)
                try:
                    os.chmod(safe_path, 0o600)
                except OSError:
                    pass
                return safe_path
            except OSError:
                return None


def recent(limit: int = 10) -> list[tuple[str, str, str]]:
    """Return (filename, kind, summary) for the newest entries."""
    with _LOCK:
        try:
            paths = sorted(glob.glob(os.path.join(LOG_DIR, "log:*")),
                           key=os.path.getmtime, reverse=True)
        except OSError:
            return []
        out: list[tuple[str, str, str]] = []
        for path in paths:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    text = f.read()
            except OSError:
                continue
            for block in reversed(text.split("\n---\n")):
                kind = summary = ""
                for line in block.splitlines():
                    if line.startswith("- type: "):
                        kind = line[len("- type: "):].strip()
                    elif line.startswith("- summary: "):
                        summary = line[len("- summary: "):].strip()
                if kind or summary:
                    out.append((os.path.basename(path), kind, summary))
                    if len(out) >= limit:
                        return out
        return out

"""
sync — replace a Moon install with the contents of another folder, safely.

The old `!sync` ran `rsync -a --delete src/ ~/moon/`. Because rsync --delete
removes everything in the destination that the source lacks, and the source
(a zip, a git clone) never contains your gitignored runtime state, every sync
deleted config/api_key.env, config/api_secret.txt, config/connectors.env,
config/opencode.env, config/session.db, your workspace/ and moon-prj/
projects. The fallback path (rmtree + copytree) was
worse, and the single backup was deleted before the next one was made.

`sync_tree` is a pure-Python mirror (no rsync needed) that never deletes and
never overwrites anything in PROTECTED.
"""
from __future__ import annotations

import fnmatch
import os
import shutil
from dataclasses import dataclass, field

# Paths (relative to the install root) that belong to *this machine*, not to the
# code being synced. If one already exists in the destination it is left exactly
# as it is — not overwritten, not deleted. If it is missing, it is copied in.
PROTECTED = (
    ".git", ".env", ".venv", "venv",
    "workspace", "moon-prj",
    "worker/node_modules", "worker/.wrangler",
    "config/api_key.env", "config/.api_key.env.*", "config/api_secret.txt",
    "config/connectors.env", "config/opencode.env", "config/.opencode.env.*",
    "config/security_mode.txt", "config/session.db*",
)
IGNORED_DIRS = {"__pycache__"}
IGNORED_SUFFIXES = (".pyc", ".pyo")


def install_dir() -> str:
    """The folder that holds main.py — i.e. this running Moon install.

    `!sync` must replace the install it is running from, not a hard-coded
    ~/moon that only exists on the original Termux layout.
    """
    if os.environ.get("MOON_RUNTIME"):
        raise SyncError("this is a mooncode launcher install — the code is a versioned "
                        "cache the launcher replaces by itself. Nothing to sync; "
                        "your key, sessions and logs live in $MOON_HOME, untouched.")
    return os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))


class SyncError(Exception):
    pass


@dataclass
class SyncResult:
    copied: int = 0
    deleted: int = 0
    kept: list = field(default_factory=list)      # protected paths left untouched


def _protected_root(rel: str):
    """Topmost protected path that `rel` is, or lives under (else None)."""
    parts = rel.split("/")
    for n in range(1, len(parts) + 1):
        prefix = "/".join(parts[:n])
        if any(fnmatch.fnmatch(prefix, pat) for pat in PROTECTED):
            return prefix
    return None


def _ignored(name: str) -> bool:
    return name in IGNORED_DIRS or name.endswith(IGNORED_SUFFIXES)


def _same_or_nested(a: str, b: str) -> bool:
    a, b = os.path.realpath(a), os.path.realpath(b)
    return a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep)


def _remove(path: str) -> None:
    if os.path.islink(path) or not os.path.isdir(path):
        os.remove(path)
    else:
        shutil.rmtree(path)


def _is_dir(path: str) -> bool:
    return os.path.isdir(path) and not os.path.islink(path)


def _delete_tree(full: str, rel: str, res: SyncResult) -> None:
    """Delete `full` but leave any protected path inside it (and so its parents)."""
    for name in os.listdir(full):
        crel, cfull = f"{rel}/{name}", os.path.join(full, name)
        if _protected_root(crel) is not None:
            continue
        if _is_dir(cfull):
            _delete_tree(cfull, crel, res)
        else:
            os.remove(cfull)
            res.deleted += 1
    try:
        os.rmdir(full)
        res.deleted += 1
    except OSError:
        pass                                            # still holds a protected path


def _prune(dst_dir: str, rel_dir: str, seen: set, res: SyncResult) -> None:
    for name in os.listdir(dst_dir):
        rel = f"{rel_dir}/{name}" if rel_dir else name
        full = os.path.join(dst_dir, name)
        if _ignored(name) or _protected_root(rel) is not None:
            continue
        if rel in seen:
            if _is_dir(full):
                _prune(full, rel, seen, res)
        elif _is_dir(full):
            _delete_tree(full, rel, res)
        else:
            os.remove(full)
            res.deleted += 1


def sync_tree(src: str, dst: str, require: tuple = ()) -> SyncResult:
    """Make `dst` mirror `src`, except for PROTECTED paths. Raises SyncError.

    `require`: files that must exist in `src` (e.g. ("main.py",)) so that a typo'd
    folder can never wipe the install.
    """
    if not os.path.isdir(src):
        raise SyncError(f"not a folder: {src}")
    for needed in require:
        if not os.path.exists(os.path.join(src, needed)):
            raise SyncError(f"{src} doesn't look like a Moon folder (no {needed})")
    if os.path.exists(dst) and _same_or_nested(src, dst):
        raise SyncError("source and destination are the same folder or one contains the other")
    os.makedirs(dst, exist_ok=True)
    res = SyncResult()
    seen: set[str] = set()
    existed: dict[str, bool] = {}

    def pre_existing(root: str) -> bool:
        # answered once, *before* pass 1 creates anything under it
        if root not in existed:
            existed[root] = os.path.lexists(os.path.join(dst, root))
        return existed[root]

    # ── pass 1: copy / update ────────────────────────────────────────────────
    for dirpath, dirnames, filenames in os.walk(src):
        rel_dir = os.path.relpath(dirpath, src).replace(os.sep, "/")
        rel_dir = "" if rel_dir == "." else rel_dir

        keep_dirs = []
        for d in dirnames:
            rel = f"{rel_dir}/{d}" if rel_dir else d
            full = os.path.join(dirpath, d)
            if _ignored(d):
                continue
            if os.path.islink(full):                    # symlinked dir: copy the link
                filenames.append(d)
                continue
            root = _protected_root(rel)
            if root is not None and pre_existing(root):
                res.kept.append(root)
                seen.add(rel)
                continue                                # hands off, don't descend
            keep_dirs.append(d)
            seen.add(rel)
            target = os.path.join(dst, rel)
            if os.path.lexists(target) and not os.path.isdir(target):
                _remove(target)
            os.makedirs(target, exist_ok=True)
        dirnames[:] = keep_dirs

        for f in filenames:
            if _ignored(f):
                continue
            rel = f"{rel_dir}/{f}" if rel_dir else f
            seen.add(rel)
            root = _protected_root(rel)
            target = os.path.join(dst, rel)
            if root is not None and pre_existing(root):
                res.kept.append(root)
                continue
            if os.path.lexists(target) and (os.path.isdir(target) and not os.path.islink(target)):
                shutil.rmtree(target)
            elif os.path.lexists(target):
                os.remove(target)
            shutil.copy2(os.path.join(dirpath, f), target, follow_symlinks=False)
            res.copied += 1

    # ── pass 2: delete what the source no longer has (never protected paths) ──
    _prune(dst, "", seen, res)

    res.kept = sorted(set(res.kept))
    return res


def backup_tree(dst: str, bak: str) -> None:
    """Copy `dst` to `bak`, replacing an older backup only once the new one is complete."""
    tmp = bak + ".new"
    if os.path.exists(tmp):
        shutil.rmtree(tmp, ignore_errors=True)
    try:
        shutil.copytree(dst, tmp, symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    if os.path.exists(bak):
        shutil.rmtree(bak, ignore_errors=True)
    os.rename(tmp, bak)

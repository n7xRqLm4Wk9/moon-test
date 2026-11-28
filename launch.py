#!/usr/bin/env python3
"""moon — launcher that runs Moon from GitHub releases.

All of your stuff lives in one permanent folder:

    $MOON_HOME            (default: ~/.moon)
    ├── config/api_key.env   your OpenRouter key, saved by `moon setup`
    ├── config/session.db    sessions, security mode, setup flag
    ├── config/update_check.json   release-check cache (shared schema)
    └── logs/                  change log + raw replies

The Moon *code* is not carried around — it's fetched from GitHub once
per release into a versioned cache and run from there:

    $MOON_RUNTIME         (default: $MOON_HOME/.runtime)
    └── v2.2.0/           one folder per release, auto-fetched

So `moon` always starts the latest release, every edit lands without
you touching anything, and your key/history survive because they were
never inside the code tree.

Every launch checks GitHub for the latest release and updates if one is
available — no waiting period. Fail-soft: offline, you get the newest
release already cached on disk; only fails if you've never fetched one.

Escape hatches:
    MOON_TAG=v2.2.0              pin a specific release
    MOON_NO_UPDATE_CHECK=1       skip the GitHub check (cached copies only)
    MOON_HOME / MOON_RUNTIME     relocate state / cache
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

REPO = "n7xRqLm4Wk9/moon-test"
RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/latest"
ZIP_URL = f"https://codeload.github.com/{REPO}/zip/refs/tags/{{tag}}"
UA = "moon-launcher"
KEEP_RUNTIMES = 2

_DIM = "\033[90m"
_RED = "\033[31m"
_RST = "\033[0m"

_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def state_home() -> str:
    return os.path.abspath(os.path.expanduser(
        os.environ.get("MOON_HOME") or "~/.moon"))


def runtime_root() -> str:
    return os.path.abspath(os.path.expanduser(
        os.environ.get("MOON_RUNTIME") or os.path.join(state_home(), ".runtime")))


def valid_tag(tag) -> bool:
    return bool(tag) and bool(_TAG_RE.match(tag))


def cache_path(home: str) -> str:
    return os.path.join(home, "config", "update_check.json")


def _log(msg: str) -> None:
    print(f"{_DIM}  moon: {msg}{_RST}", file=sys.stderr)


def read_cache(path: str):
    """(tag, checked_at) from the shared release-check cache, or None.

    Understands both the launcher's {tag, checked_at} shape and the
    in-app updater's {latest, checked_at} one, so a classic install
    that also runs this launcher doesn't double-fetch.
    """
    try:
        with open(path) as f:
            data = json.load(f)
        tag = data.get("tag") or data.get("latest") or ""
        if tag and not tag.startswith("v"):
            tag = "v" + tag
        checked = float(data.get("checked_at") or data.get("time") or 0)
        if valid_tag(tag) and checked > 0:
            return tag, checked
    except Exception:
        pass
    return None


def write_cache(path: str, tag: str) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            # same shape as the in-app updater's cache — one schema, both readers
            json.dump({"latest": tag, "checked_at": time.time()}, f)
    except Exception:
        pass


def fetch_latest_tag(timeout: float = 3.0) -> str:
    req = urllib.request.Request(
        RELEASE_API,
        headers={"User-Agent": UA, "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    tag = data.get("tag_name") or ""
    if not valid_tag(tag):
        raise ValueError(f"unexpected release tag: {tag!r}")
    return tag


def cached_runtimes(root: str):
    """Complete cached runtimes, sorted oldest → newest."""
    out = []
    try:
        names = os.listdir(root)
    except OSError:
        return out
    for n in names:
        if valid_tag(n) and os.path.isfile(os.path.join(root, n, "main.py")):
            out.append(os.path.join(root, n))

    def key(p: str):
        return tuple(int(g) for g in _TAG_RE.match(os.path.basename(p)).groups())

    return sorted(out, key=key)


def newest_cached(root: str):
    rt = cached_runtimes(root)
    return (os.path.basename(rt[-1]), rt[-1]) if rt else (None, None)


def _is_unsafe(member: str, top: str, dest_root: str) -> bool:
    if not member.startswith(top + "/"):
        return True
    target = os.path.realpath(os.path.join(dest_root, member[len(top) + 1:]))
    return os.path.commonpath((dest_root, target)) != dest_root


def extract_runtime(zip_path: str, dest_dir: str) -> None:
    """Extract <top>/ from the release ZIP into dest_dir atomically.

    Refuses anything without a top-level <repo>/main.py or with
    path-traversal members. Never touches an existing dest_dir.
    """
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        tops = {n.split("/", 1)[0] for n in names if "/" in n}
        if len(tops) != 1:
            raise ValueError(f"expected one top-level dir, found: {sorted(tops) or 'none'}")
        top = next(iter(tops))
        if f"{top}/main.py" not in names:
            raise ValueError("archive is missing main.py — refusing to use it")

        tmp = dest_dir + f".extracting-{os.getpid()}"
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        dest_real = os.path.realpath(tmp)
        try:
            for name in names:
                if _is_unsafe(name, top, dest_real):
                    raise ValueError(f"unsafe path in archive: {name!r}")
                rel = name[len(top) + 1:]
                if not rel:
                    continue
                target = os.path.join(tmp, rel)
                if name.endswith("/"):
                    os.makedirs(target, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(name) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise

    if os.path.isdir(dest_dir):
        shutil.rmtree(tmp, ignore_errors=True)  # raced with another launcher — keep theirs
        return
    os.replace(tmp, dest_dir)


def download_zip(tag: str, dest_path: str, timeout: float = 30.0) -> None:
    req = urllib.request.Request(ZIP_URL.format(tag=tag), headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest_path, "wb") as f:
        shutil.copyfileobj(r, f, length=64 * 1024)


STALE_EXTRACT_AGE = 600  # 10 minutes — older than any live fetch, surely abandoned


def prune_runtimes(root: str) -> None:
    rt = cached_runtimes(root)
    for stale in rt[:-KEEP_RUNTIMES]:
        shutil.rmtree(stale, ignore_errors=True)
    # sweep .extracting-* debris from interrupted downloads
    try:
        names = os.listdir(root)
    except OSError:
        return
    now = time.time()
    for n in names:
        if not n.startswith(".extracting-"):
            continue
        d = os.path.join(root, n)
        try:
            if now - os.stat(d).st_mtime > STALE_EXTRACT_AGE:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def resolve_tag(home: str, root: str):
    """Pick the release to run. Returns (tag, source) or (None, reason)."""
    pin = os.environ.get("MOON_TAG", "").strip()
    if pin:
        return (pin, "pin") if valid_tag(pin) else (None, f"MOON_TAG={pin!r} is not a vX.Y.Z tag")

    if os.environ.get("MOON_NO_UPDATE_CHECK") == "1":
        tag, _ = newest_cached(root)
        return (tag, "cache") if tag else (None, "MOON_NO_UPDATE_CHECK=1 and no cached release — connect once to GitHub")

    # Check GitHub at EVERY launch — a release published minutes ago is
    # picked up on this run. Fail-soft: if GitHub is unreachable, start
    # the newest cached release instead of dying.
    try:
        tag = fetch_latest_tag()
        write_cache(cache_path(home), tag)
        return tag, "network"
    except Exception as e:
        tag, _ = newest_cached(root)
        if tag:
            _log(f"can't reach GitHub ({e}) — starting cached {tag}")
            return tag, "offline-fallback"
        return None, f"can't reach GitHub and nothing is cached yet ({e})"


def run(argv, home: str, dest: str) -> int:
    main_py = os.path.join(dest, "main.py")
    env = os.environ.copy()
    env["MOON_HOME"] = home
    env["MOON_RUNTIME"] = os.path.dirname(dest)  # runtime cache root
    env.setdefault("MOON_RAW_LOG_DIR", os.path.join(home, "logs"))
    os.execvpe(sys.executable, [sys.executable, main_py, *argv], env)
    return 127  # unreachable on success


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    home = state_home()
    try:
        os.makedirs(os.path.join(home, "config"), exist_ok=True)
        os.makedirs(os.path.join(home, "logs"), exist_ok=True)
    except OSError as e:
        print(f"{_RED}  moon: can't create state dir {home}: {e}{_RST}", file=sys.stderr)
        return 2
    root = runtime_root()

    tag, source = resolve_tag(home, root)
    if not tag:
        print(f"{_RED}  moon: {source}{_RST}", file=sys.stderr)
        return 2

    dest = os.path.join(root, tag)
    if not os.path.isfile(os.path.join(dest, "main.py")):
        tmpzip = None
        try:
            os.makedirs(root, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                    delete=False, suffix=".zip", dir=root) as tf:
                tmpzip = tf.name
            _log(f"fetching {tag} from GitHub…")
            download_zip(tag, tmpzip)
            extract_runtime(tmpzip, dest)
        except Exception as e:
            print(f"{_RED}  moon: couldn't fetch {tag}: {e}{_RST}", file=sys.stderr)
            alt, alt_path = newest_cached(root)
            if alt:
                _log(f"starting cached {alt} instead")
                dest = alt_path
            else:
                return 2
        finally:
            if tmpzip:
                try:
                    os.unlink(tmpzip)
                except OSError:
                    pass

    prune_runtimes(root)
    return run(argv, home, dest)


if __name__ == "__main__":
    sys.exit(main())

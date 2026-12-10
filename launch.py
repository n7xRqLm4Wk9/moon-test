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
available — no waiting period. Fail-soft: offline or rate-limited, you
get the newest release already cached on disk, silently (MOON_VERBOSE=1
shows notices).

Release integrity: the launcher verifies the downloaded ZIP against the
SHA256SUMS release asset BEFORE extracting — a mismatch, a missing or
malformed sums file is a refusal and the newest cached release starts
instead (fail-closed). Only https to GitHub hosts is allowed; redirects
to any other host are refused. A release published before the
release-sums CI existed carries no SHA256SUMS and will not be installed
by a verifying launcher — pin MOON_TAG=v2.2.3 style tags only if you
accept running unverified code, and prefer waiting for the first sums-
carrying release.

Escape hatches:
    MOON_TAG=v2.2.0              pin a specific release
    MOON_NO_UPDATE_CHECK=1       skip the GitHub check (cached copies only)
    MOON_HOME / MOON_RUNTIME     relocate state / cache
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

REPO = "n7xRqLm4Wk9/moon-test"
RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASE_TAG_API = f"https://api.github.com/repos/{REPO}/releases/tags/{{tag}}"
ZIP_URL = f"https://codeload.github.com/{REPO}/zip/refs/tags/{{tag}}"
UA = "moon-launcher"
KEEP_RUNTIMES = 2
NETWORK_TIMEOUT = 3.0


# ── HTTPS, GitHub hosts only ──────────────────────────────────────────────────
# Everything the launcher touches is GitHub: api.github.com (JSON),
# codeload.github.com (source zips), github.com / *.githubusercontent.com
# (release-asset download redirects — there is no way around that last hop
# for assets, it is GitHub-operated storage). Any other host, or any non-https
# URL, is refused — a compromised release can never redirect us elsewhere.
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
    if os.environ.get("MOON_VERBOSE") == "1":
        print(f"{_DIM}  moon: {msg}{_RST}", file=sys.stderr)


def read_cache(path: str):
    """(tag, checked_at, etag) from the shared release-check cache, or None.

    Understands both the launcher's {tag, checked_at, etag} shape and the
    in-app updater's {latest, checked_at} one, so a classic install
    that also runs this launcher doesn't double-fetch. The etag is only
    used by the launcher; the in-app updater ignores it harmlessly.
    """
    try:
        with open(path) as f:
            data = json.load(f)
        tag = data.get("tag") or data.get("latest") or ""
        if tag and not tag.startswith("v"):
            tag = "v" + tag
        checked = float(data.get("checked_at") or data.get("time") or 0)
        etag = data.get("etag") or ""
        if valid_tag(tag) and checked > 0:
            return tag, checked, etag
    except Exception:
        pass
    return None


def write_cache(path: str, tag: str, etag: str = "") -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            # same shape as the in-app updater's cache — one schema, both readers
            json.dump({"latest": tag, "checked_at": time.time(), "etag": etag}, f)
    except Exception:
        pass


def fetch_latest_release(timeout: float = NETWORK_TIMEOUT, etag: str = ""):
    """Latest release from the GitHub API.

    Returns (tag, etag). With a valid If-None-Match, GitHub answers 304
    and we return (None, etag) — zero-release-diff at negligible quota.
    403/429 (rate limit) raises _RateLimited so the caller can fall back
    to the cached release without a scary message.
    """
    headers = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    if etag:
        headers["If-None-Match"] = etag
    req = urllib.request.Request(RELEASE_API, headers=headers)
    try:
        with _open(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
            new_etag = r.headers.get("ETag", "") or etag
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return None, etag
        if e.code in (403, 429):
            raise _RateLimited(f"GitHub rate limited the release check (HTTP {e.code})")
        raise
    tag = data.get("tag_name") or ""
    if not valid_tag(tag):
        raise ValueError(f"unexpected release tag: {tag!r}")
    return tag, new_etag


def fetch_latest_tag(timeout: float = NETWORK_TIMEOUT) -> str:
    tag, _ = fetch_latest_release(timeout=timeout)
    if tag is None:
        raise ValueError("unexpected 304 without a cached etag")
    return tag


class _RateLimited(Exception):
    pass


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


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    """unix mode in the high 16 bits of external_attr; 0o120000 = S_IFLNK."""
    return ((info.external_attr >> 16) & 0o170000) == 0o120000


def _is_unsafe(member: str, top: str, dest_root: str) -> bool:
    if not member.startswith(top + "/"):
        return True
    rel = member[len(top) + 1:]
    if not rel:
        return False
    parts = rel.split("/")
    if any(part in ("..", "") for part in parts[:-1]) or parts[-1] == "..":
        return True
    if os.path.isabs(rel) or (len(rel) > 1 and rel[1] == ":"):
        return True
    target = os.path.realpath(os.path.join(dest_root, rel))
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
            for info in z.infolist():
                if _is_symlink(info):
                    raise ValueError(f"symlink in archive: {info.filename!r}")
                if _is_unsafe(info.filename, top, dest_real):
                    raise ValueError(f"unsafe path in archive: {info.filename!r}")
                name = info.filename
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
    with _open(req, timeout=timeout) as r, open(dest_path, "wb") as f:
        shutil.copyfileobj(r, f, length=64 * 1024)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def expected_hash_from(sums_text):
    """First 64-hex token in a SHA256SUMS file (our files carry exactly the
    release zip's hash, one line)."""
    m = re.search(r"[0-9a-fA-F]{64}", sums_text or "")
    return m.group(0).lower() if m else None


def verify_zip(zip_path: str, sums_text) -> None:
    """Raise ValueError unless the zip matches the published SHA256SUMS."""
    expected = expected_hash_from(sums_text)
    if not expected:
        raise ValueError("SHA256SUMS is missing or malformed — refusing to install (fail-closed)")
    actual = sha256_file(zip_path)
    if actual != expected:
        raise ValueError(
            f"SHA256 mismatch — expected {expected[:16]}…, got {actual[:16]}… — refusing to install")


def fetch_sha256sums(tag: str, timeout: float = NETWORK_TIMEOUT):
    """Fetch the SHA256SUMS release asset for `tag`, or None when absent.

    The asset's API URL 302-redirects to GitHub-operated storage — the
    _GitHubOnlyRedirectHandler sanctions exactly that host family.
    """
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
    # picked up on this run. Fail-soft and SILENT: offline or rate-limited,
    # start the newest cached release instead of dying or nagging. Set
    # MOON_VERBOSE=1 to see fallback notices.
    cached = read_cache(cache_path(home))
    cached_tag, _, etag = cached if cached else (None, 0.0, "")
    fetch_error = None
    try:
        tag, new_etag = fetch_latest_release(NETWORK_TIMEOUT, etag=etag)
    except Exception as e:
        tag = None  # offline / DNS / TLS / rate-limit — all the same to us
        new_etag = etag
        fetch_error = e
    if tag is None:
        if fetch_error is not None:
            cached_tag = None  # an exception carries no freshness guarantee
        tag = cached_tag or (newest_cached(root)[0])
        if not tag:
            return None, (f"offline: couldn't reach GitHub ({fetch_error}) and nothing "
                          f"is cached yet — connect once to fetch a release")
        if fetch_error is not None:
            # silent, per contract — the cached runtime starts as usual
            return tag, "offline-fallback"
        if new_etag:  # real 304: GitHub confirmed the known release is still latest
            write_cache(cache_path(home), tag, new_etag)
        return tag, "network-304"
    write_cache(cache_path(home), tag, new_etag)
    return tag, "network"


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
            # Verify BEFORE extracting — a bad or tampered zip never
            # reaches the filesystem. Releases published with the
            # release-sums CI carry a SHA256SUMS asset; its absence is
            # a refusal, not a warning (fail-closed).
            verify_zip(tmpzip, fetch_sha256sums(tag))
            extract_runtime(tmpzip, dest)
        except Exception as e:
            print(f"{_RED}  moon: refusing to install {tag}: {e}{_RST}", file=sys.stderr)
            alt, alt_path = newest_cached(root)
            if alt:
                print(f"{_DIM}  moon: starting cached {alt} instead{_RST}", file=sys.stderr)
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

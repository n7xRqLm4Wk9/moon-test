"""
Web fetch — lets Moon read raw content from URLs the user pastes,
including converting GitHub "blob" page URLs to raw.githubusercontent.com
so file contents (not HTML) get fetched.

Gated by !searchmode (default on). No API key required — plain HTTP GET.
"""
from __future__ import annotations
import http.client
import ipaddress
import re
import socket
import urllib.parse
import urllib.request
import urllib.error
from core.sanitize import sanitize_file_content

MAX_FETCH_BYTES = 60_000          # cap per-URL content injected into context
TIMEOUT = 10


class BlockedUrl(ValueError):
    """Raised for a URL that would reach a private/special network."""


def _public_ip(addr: str) -> bool:
    """True only for a globally routable address (no LAN/loopback/metadata)."""
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or
                ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def _check_url(url: str) -> None:
    """Validate scheme, credentials and every DNS answer for one URL.

    Called for the initial URL and by the custom handlers for every redirect,
    so a public host cannot bounce us to 127.0.0.1 or a metadata endpoint.
    """
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise BlockedUrl(f"unsupported scheme: {parts.scheme or '(none)'}")
    if parts.username or parts.password:
        raise BlockedUrl("URLs with credentials are not allowed")
    host = parts.hostname
    if not host:
        raise BlockedUrl("URL has no host")
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80),
                                   0, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise BlockedUrl(f"can't resolve {host}: {exc}") from exc
    if not infos or not all(_public_ip(info[4][0]) for info in infos):
        raise BlockedUrl(f"blocked private/special address for {host}")


def _guarded_connect(host: str, port: int, timeout: float) -> socket.socket:
    """Connect to a pre-validated IP, but keep TLS's original host name."""
    infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    for info in infos:
        addr = info[4][0]
        if _public_ip(addr):
            return socket.create_connection((addr, port), timeout)
    raise BlockedUrl(f"blocked private/special address for {host}")


class _GuardedHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = _guarded_connect(self.host, self.port, self.timeout)


class _GuardedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        sock = _guarded_connect(self.host, self.port, self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _GuardedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        _check_url(req.full_url)
        return self.do_open(_GuardedHTTPConnection, req)


class _GuardedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        _check_url(req.full_url)
        return self.do_open(_GuardedHTTPSConnection, req, context=self._context)


_OPENER = urllib.request.build_opener(_GuardedHTTPHandler, _GuardedHTTPSHandler)

URL_RE = re.compile(r'https?://[^\s<>"\')\]]+')

GITHUB_BLOB_RE = re.compile(
    r'^https?://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.+)$'
)
GITHUB_TREE_RE = re.compile(
    r'^https?://github\.com/([^/]+)/([^/]+)(?:/tree/([^/]+))?/?$'
)


def to_raw_url(url: str) -> str:
    """Convert a github.com blob URL to its raw.githubusercontent.com equivalent.
    Leaves other URLs (including ones already pointing at raw.githubusercontent.com) unchanged."""
    m = GITHUB_BLOB_RE.match(url)
    if m:
        owner, repo, ref, path = m.groups()
        return f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"
    return url


def extract_urls(text: str) -> list[str]:
    """Find http(s) URLs in free text, deduplicated, order preserved."""
    seen = set()
    out = []
    for u in URL_RE.findall(text):
        u = u.rstrip(".,);")
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def fetch_url(url: str) -> tuple[bool, str]:
    """
    Fetch a URL's content as text.
    Returns (ok, content_or_error).
    GitHub blob URLs are transparently converted to raw URLs first.
    """
    target = to_raw_url(url)
    try:
        _check_url(target)
    except BlockedUrl as e:
        return False, f"blocked URL: {e}"
    req = urllib.request.Request(
        target,
        headers={"User-Agent": "Moon-Terminal-IDE/1.0 (+https://github.com/) "},
    )
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            raw = resp.read(MAX_FETCH_BYTES + 1)
            ctype = resp.headers.get("Content-Type", "")
    except BlockedUrl as e:
        return False, f"blocked redirect: {e}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} fetching {target}"
    except urllib.error.URLError as e:
        return False, f"network error fetching {target}: {e.reason}"
    except Exception as e:
        return False, f"error fetching {target}: {e}"

    if "text" not in ctype and "json" not in ctype and ctype:
        # Likely binary (image, etc.) — don't try to decode
        return False, f"unsupported content type '{ctype}' for {target}"

    try:
        text = raw.decode("utf-8", errors="replace")
    except Exception:
        return False, f"could not decode content from {target}"

    truncated = len(raw) > MAX_FETCH_BYTES
    if truncated:
        text = text[:MAX_FETCH_BYTES] + f"\n... [truncated, {len(raw)} bytes total]"

    # This is content from the open internet, not the person's own
    # files — sanitize before it's ever folded into the model's context,
    # the same way core/context_engine.py sanitizes local file content.
    # Without this, a page containing something like a fake <run_cmd>
    # block would land directly in the prompt just by being pasted or
    # linked in a message.
    text = sanitize_file_content(text)

    return True, text


def build_url_context(text: str) -> tuple[str, list[str]]:
    """
    Scan `text` for URLs, fetch each (best-effort), and return a context
    block summarizing the fetched content, plus the list of URLs found.
    Returns ("", []) if no URLs are present.
    """
    urls = extract_urls(text)
    if not urls:
        return "", []

    blocks = []
    for url in urls[:3]:  # cap how many URLs get fetched per message
        ok, content = fetch_url(url)
        label = to_raw_url(url)
        if ok:
            blocks.append(f"[url: {label}]\n{content}")
        else:
            blocks.append(f"[url: {label}]\n(fetch failed: {content})")

    return "\n\n".join(blocks), urls

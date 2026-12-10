"""Item 3: release integrity — verify before extract, GitHub-only hosts,
zip-slip/symlink refusal, fail-closed installs, ETag/304 + rate-limit
tolerance, silent offline launches. No network in any test."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("launch", REPO_ROOT / "launch.py")
launch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launch)

from core import updater


def _zip_bytes(members: dict, symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in members.items():
            info = zipfile.ZipInfo(name)
            if symlink is not None and name == symlink:
                info.external_attr = (0o120777 << 16)  # S_IFLNK | 0777
                z.writestr(info, b"/etc/passwd")
            else:
                z.writestr(info, data.encode() if isinstance(data, str) else data)
    return buf.getvalue()


GOOD_ZIP = _zip_bytes({"moon-test-9.9.9/main.py": "print('hi')\n",
                       "moon-test-9.9.9/config/settings.py": "V='9.9.9'\n"})
GOOD_SUMS = hashlib.sha256(GOOD_ZIP).hexdigest() + "  moon.zip\n"


class ChecksumHelpers(unittest.TestCase):
    def test_expected_hash_from(self):
        self.assertEqual(launch.expected_hash_from(GOOD_SUMS),
                         hashlib.sha256(GOOD_ZIP).hexdigest())
        self.assertEqual(launch.expected_hash_from(
            "sha256: " + "A" * 64 + "  file\r\n"), "a" * 64)
        self.assertIsNone(launch.expected_hash_from(""))
        self.assertIsNone(launch.expected_hash_from("no hex here"))
        self.assertIsNone(launch.expected_hash_from(None))

    def test_verify_zip_match_and_mismatch(self):
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
            tf.write(GOOD_ZIP)
            path = tf.name
        try:
            launch.verify_zip(path, GOOD_SUMS)                      # no raise
            with self.assertRaises(ValueError):
                launch.verify_zip(path, "0" * 64 + "  moon.zip\n")   # mismatch
            with self.assertRaises(ValueError):
                launch.verify_zip(path, "garbage")                   # malformed
            with self.assertRaises(ValueError):
                launch.verify_zip(path, None)                        # missing
        finally:
            os.unlink(path)

    def test_updater_verify_zip_bytes(self):
        updater.verify_zip_bytes(GOOD_ZIP, GOOD_SUMS)
        with self.assertRaises(ValueError):
            updater.verify_zip_bytes(GOOD_ZIP, "0" * 64 + "  moon.zip\n")
        with self.assertRaises(ValueError):
            updater.verify_zip_bytes(GOOD_ZIP, None)


class GitHubOnlyHosts(unittest.TestCase):
    def test_allowed_host_table(self):
        for host in ("api.github.com", "codeload.github.com", "github.com",
                     "objects.githubusercontent.com", "release-assets.githubusercontent.com",
                     "raw.githubusercontent.com"):
            self.assertTrue(launch._allowed_host(host), host)
        for host in ("evil.com", "github.com.evil.com", "notgithub.com",
                     "", "typosquat-githubusercontent.com.evil.io"):
            self.assertFalse(launch._allowed_host(host), host)

    def test_open_refuses_non_github_urls_without_network(self):
        for url in ("https://evil.com/x", "http://api.github.com/x",
                    "ftp://codeload.github.com/x", "https://github.com.evil.com/x"):
            req = launch.urllib.request.Request(url)
            with self.assertRaises(launch.urllib.error.URLError):
                launch._open(req, timeout=0.1)

    def test_redirect_handler_refuses_other_hosts(self):
        h = launch._GitHubOnlyRedirectHandler()
        req = launch.urllib.request.Request("https://api.github.com/x")

        class FakeFP:
            pass
        for newurl in ("https://evil.com/x", "http://objects.githubusercontent.com/x"):
            with self.assertRaises(launch.urllib.error.URLError):
                h.redirect_request(req, FakeFP(), 302, "Found", {}, newurl)
        ok = h.redirect_request(req, FakeFP(), 302, "Found", {},
                                "https://objects.githubusercontent.com/x")
        self.assertIsNotNone(ok)  # GitHub asset storage: the one sanctioned redirect


class FakeResponse:
    def __init__(self, payload: bytes, headers: dict | None = None):
        self._payload = payload
        self.headers = headers or {}

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FetchLatestRelease(unittest.TestCase):
    def _http_error(self, code):
        return launch.urllib.error.HTTPError(
            launch.RELEASE_API, code, f"HTTP {code}", {}, None)

    def test_304_carries_etag_forward(self):
        with mock.patch.object(launch, "_open", side_effect=self._http_error(304)):
            tag, etag = launch.fetch_latest_release(3.0, etag="etag-abc")
        self.assertIsNone(tag)
        self.assertEqual(etag, "etag-abc")

    def test_403_and_429_raise_rate_limited(self):
        for code in (403, 429):
            with mock.patch.object(launch, "_open", side_effect=self._http_error(code)):
                with self.assertRaises(launch._RateLimited):
                    launch.fetch_latest_release(3.0)

    def test_200_returns_tag_and_new_etag(self):
        body = json.dumps({"tag_name": "v9.9.9"}).encode()
        resp = FakeResponse(body, {"ETag": "etag-new"})
        with mock.patch.object(launch, "_open", return_value=resp):
            tag, etag = launch.fetch_latest_release(3.0, etag="etag-old")
        self.assertEqual((tag, etag), ("v9.9.9", "etag-new"))

    def test_junk_tag_rejected(self):
        resp = FakeResponse(json.dumps({"tag_name": "latest"}).encode(), {})
        with mock.patch.object(launch, "_open", return_value=resp):
            with self.assertRaises(ValueError):
                launch.fetch_latest_release(3.0)


class ResolveTagIntegrity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        self.root = os.path.join(self.home, "runtime")
        os.makedirs(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _cached(self, tag):
        d = os.path.join(self.root, tag)
        os.makedirs(d)
        open(os.path.join(d, "main.py"), "w").write("x\n")

    def test_304_returns_cached_tag_as_network_304(self):
        self._cached("v2.2.0")
        launch.write_cache(launch.cache_path(self.home), "v2.2.0", "etag-1")
        with mock.patch.object(launch, "fetch_latest_release", return_value=(None, "etag-1")):
            tag, source = launch.resolve_tag(self.home, self.root)
        self.assertEqual((tag, source), ("v2.2.0", "network-304"))

    def test_rate_limit_falls_back_silently(self):
        self._cached("v2.2.0")
        with mock.patch.object(launch, "fetch_latest_release",
                               side_effect=launch._RateLimited("HTTP 403")):
            tag, source = launch.resolve_tag(self.home, self.root)
        self.assertEqual((tag, source), ("v2.2.0", "offline-fallback"))


class FetchShaSums(unittest.TestCase):
    def test_returns_asset_text(self):
        release = json.dumps({"assets": [
            {"name": "notes.txt", "url": "https://api.github.com/x/1"},
            {"name": "SHA256SUMS", "url": "https://api.github.com/x/2"},
        ]}).encode()
        sums = ("a" * 64) + "  moon.zip\n"

        def fake_open(req, timeout=3.0):
            if "releases/tags" in req.full_url:
                return FakeResponse(release, {})
            assert req.full_url == "https://api.github.com/x/2"
            assert req.get_header("Accept") == "application/octet-stream"
            return FakeResponse(sums.encode(), {})

        with mock.patch.object(launch, "_open", fake_open):
            self.assertEqual(launch.fetch_sha256sums("v9.9.9"), sums)

    def test_missing_asset_returns_none(self):
        release = json.dumps({"assets": [{"name": "notes.txt", "url": "u"}]}).encode()
        with mock.patch.object(launch, "_open", return_value=FakeResponse(release, {})):
            self.assertIsNone(launch.fetch_sha256sums("v9.9.9"))


class EndToEndRefusal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        self.root = os.path.join(self.home, ".runtime")

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_cached(self, tag="v2.1.0"):
        d = os.path.join(self.root, tag)
        os.makedirs(d)
        open(os.path.join(d, "main.py"), "w").write("print('cached')\n")

    def _run(self, zip_bytes, sums):
        captured = {}

        def fake_execvpe(exe, args, env):
            captured["args"] = args

        with mock.patch.dict(os.environ, {"MOON_HOME": self.home,
                                          "MOON_RUNTIME": self.root}, clear=False), \
             mock.patch.object(launch, "fetch_latest_release", return_value=("v9.9.9", "etag")), \
             mock.patch.object(launch, "fetch_sha256sums", return_value=sums), \
             mock.patch.object(launch, "download_zip",
                               lambda t, dest, timeout=30.0: open(dest, "wb").write(zip_bytes)), \
             mock.patch.object(launch.os, "execvpe", fake_execvpe):
            code = launch.main([])
        return code, captured

    def test_mismatched_sums_refuses_and_falls_back(self):
        self._seed_cached("v2.1.0")
        code, cap = self._run(GOOD_ZIP, "0" * 64 + "  moon.zip\n")
        self.assertTrue(cap["args"][1].endswith(os.path.join("v2.1.0", "main.py")))

    def test_missing_sums_refuses_and_falls_back(self):
        self._seed_cached("v2.1.0")
        code, cap = self._run(GOOD_ZIP, None)
        self.assertTrue(cap["args"][1].endswith(os.path.join("v2.1.0", "main.py")))

    def test_mismatch_without_cache_errors_out(self):
        code, cap = self._run(GOOD_ZIP, "0" * 64 + "  moon.zip\n")
        self.assertEqual(code, 2)
        self.assertEqual(cap, {})

    def test_matching_sums_installs(self):
        code, cap = self._run(GOOD_ZIP, GOOD_SUMS)
        self.assertTrue(cap["args"][1].endswith(os.path.join("v9.9.9", "main.py")))


class ZipSlip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _extract(self, members, symlink=None):
        zpath = os.path.join(self.tmp.name, "r.zip")
        open(zpath, "wb").write(_zip_bytes(members, symlink=symlink))
        dest = os.path.join(self.tmp.name, "runtime", "v9.9.9")
        os.makedirs(os.path.dirname(dest))
        launch.extract_runtime(zpath, dest)
        return dest

    def test_dotdot_member_rejected(self):
        with self.assertRaises(ValueError):
            self._extract({"moon-test-9.9.9/main.py": "ok\n",
                           "moon-test-9.9.9/../evil.txt": "pwned\n"})
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "runtime", "evil.txt")))

    def test_nested_dotdot_rejected(self):
        with self.assertRaises(ValueError):
            self._extract({"moon-test-9.9.9/main.py": "ok\n",
                           "moon-test-9.9.9/a/../../evil.txt": "pwned\n"})

    def test_symlink_member_rejected(self):
        with self.assertRaises(ValueError):
            self._extract({"moon-test-9.9.9/main.py": "ok\n",
                           "moon-test-9.9.9/link": "x"}, symlink="moon-test-9.9.9/link")

    def test_multi_top_rejected(self):
        with self.assertRaises(ValueError):
            self._extract({"moon-test-9.9.9/main.py": "ok\n", "other/x.txt": "x\n"})

    def test_updater_safe_extract_rejects_traversal_and_links(self):
        for members, symlink in (
                ({"a/../../evil.txt": "x"}, None),
                ({"a/main.py": "ok\n", "a/link": "y"}, "a/link"),
                ({"/abs/path.txt": "x"}, None)):
            with self.assertRaises(ValueError):
                with zipfile.ZipFile(io.BytesIO(_zip_bytes(members, symlink=symlink))) as zf:
                    updater._safe_extract(zf, os.path.join(self.tmp.name, "dest"))


class PerformUpdateIntegrity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "install")
        os.makedirs(os.path.join(self.root, "config"))
        with open(os.path.join(self.root, "main.py"), "w") as f:
            f.write("# old moon\n")
        self.patch = mock.patch.object(updater, "MOON_ROOT", self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_mismatched_sums_refuses_and_keeps_install(self):
        with mock.patch.object(updater, "fetch_sha256sums", return_value="0" * 64 + "  moon.zip\n"):
            ok, msg = updater.perform_update("v9.9.9", download_bytes=lambda: GOOD_ZIP)
        self.assertFalse(ok)
        self.assertIn("SHA256", msg)
        self.assertEqual(open(os.path.join(self.root, "main.py")).read(), "# old moon\n")

    def test_missing_sums_refuses(self):
        with mock.patch.object(updater, "fetch_sha256sums", return_value=None):
            ok, msg = updater.perform_update("v9.9.9", download_bytes=lambda: GOOD_ZIP)
        self.assertFalse(ok)
        self.assertIn("SHA256SUMS", msg)

    def test_sums_network_error_refuses(self):
        with mock.patch.object(updater, "fetch_sha256sums", side_effect=OSError("no net")):
            ok, msg = updater.perform_update("v9.9.9", download_bytes=lambda: GOOD_ZIP)
        self.assertFalse(ok)
        self.assertIn("SHA256SUMS", msg)


if __name__ == "__main__":
    unittest.main()

"""Self-update: scripted fakes only, never touches the network or GitHub."""
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from io import BytesIO
from unittest import mock

from core import updater


def make_release_zip(files: dict) -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


class VersionParsingTests(unittest.TestCase):
    def test_parse_variants(self):
        self.assertEqual(updater.parse_version("v2.1.0"), (2, 1, 0))
        self.assertEqual(updater.parse_version("2.1.0"), (2, 1, 0))
        self.assertEqual(updater.parse_version("release v10.3.4"), (10, 3, 4))
        self.assertIsNone(updater.parse_version("nonsense"))
        self.assertIsNone(updater.parse_version(""))

    def test_is_newer(self):
        self.assertTrue(updater.is_newer("v2.2.0", "2.1.0"))
        self.assertTrue(updater.is_newer("3.0.0", "2.9.9"))
        self.assertFalse(updater.is_newer("v2.0.0", "2.1.0"))
        self.assertFalse(updater.is_newer("v2.1.0", "2.1.0"))
        self.assertFalse(updater.is_newer("garbage", "2.1.0"))


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = os.path.join(self.tmp.name, "update_check.json")
        self.patches = [
            mock.patch.object(updater, "CACHE_PATH", self.cache),
            mock.patch.object(updater, "APP_VERSION", "2.0.0"),
        ]
        for p in self.patches:
            p.start(); self.addCleanup(p.stop)
        os.environ.pop("MOON_NO_UPDATE_CHECK", None)

    def test_newer_release_detected_and_cached(self):
        with mock.patch.object(updater, "latest_release_tag", return_value="v2.1.0") as m:
            res = updater.check()
            self.assertTrue(res["newer"])
            self.assertEqual(res["source"], "network")
            # second call must come from cache — no network hit
            res2 = updater.check()
            self.assertTrue(res2["newer"])
            self.assertEqual(res2["source"], "cache")
            self.assertEqual(m.call_count, 1)

    def test_up_to_date_does_not_prompt(self):
        with mock.patch.object(updater, "latest_release_tag", return_value="v2.0.0"):
            res = updater.check()
            self.assertFalse(res["newer"])

    def test_network_failure_is_silent(self):
        with mock.patch.object(updater, "latest_release_tag", side_effect=OSError("offline")):
            res = updater.check()
            self.assertFalse(res["newer"])
            self.assertEqual(res["source"], "network-error")

    def test_disabled_by_env(self):
        os.environ["MOON_NO_UPDATE_CHECK"] = "1"
        try:
            with mock.patch.object(updater, "latest_release_tag", side_effect=AssertionError("must not call")):
                res = updater.check()
                self.assertEqual(res["source"], "disabled")
        finally:
            del os.environ["MOON_NO_UPDATE_CHECK"]

    def test_cache_prevents_network_within_interval(self):
        with open(self.cache, "w") as f:
            json.dump({"checked_at": __import__("time").time(), "latest": "v9.9.9"}, f)
        with mock.patch.object(updater, "latest_release_tag", side_effect=AssertionError("must not call")):
            res = updater.check()
            self.assertTrue(res["newer"])
            self.assertEqual(res["source"], "cache")


class PromptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patches = [mock.patch.object(updater, "CACHE_PATH", os.path.join(self.tmp.name, "c.json"))]
        for p in self.patches:
            p.start(); self.addCleanup(p.stop)
        os.environ.pop("MOON_NO_UPDATE_CHECK", None)

    def _fake_stdin(self, tty=True):
        stdin = mock.Mock()
        stdin.isatty.return_value = tty
        return mock.patch.object(sys, "stdin", stdin)

    def test_non_tty_never_prompts(self):
        with self._fake_stdin(tty=False):
            self.assertEqual(updater.maybe_prompt(), "non-tty")

    def test_newer_yes_updates(self):
        with self._fake_stdin(tty=True), \
             mock.patch.object(updater, "check", return_value={"current": "2.0.0", "latest": "v2.1.0", "newer": True, "source": "network"}), \
             mock.patch.object(updater, "perform_update", return_value=(True, "updated to v2.1.0 (10 files)")) as upd, \
             mock.patch("builtins.input", return_value=""):
            out = io.StringIO()
            with redirect_stdout(out):
                result = updater.maybe_prompt()
            self.assertEqual(result, "updated")
            upd.assert_called_once_with("v2.1.0")

    def test_newer_no_declines(self):
        with self._fake_stdin(tty=True), \
             mock.patch.object(updater, "check", return_value={"current": "2.0.0", "latest": "v2.1.0", "newer": True, "source": "network"}), \
             mock.patch.object(updater, "perform_update") as upd, \
             mock.patch("builtins.input", return_value="n"):
            self.assertEqual(updater.maybe_prompt(), "declined")
            upd.assert_not_called()

    def test_up_to_date_exits_quietly(self):
        with self._fake_stdin(tty=True), \
             mock.patch.object(updater, "check", return_value={"current": "2.1.0", "latest": "v2.1.0", "newer": False, "source": "cache"}), \
             mock.patch("builtins.input", side_effect=AssertionError("must not ask")):
            self.assertEqual(updater.maybe_prompt(), "up-to-date")


class PerformUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "install")
        os.makedirs(os.path.join(self.root, "config"))
        os.makedirs(os.path.join(self.root, "logs"))
        with open(os.path.join(self.root, "main.py"), "w") as f:
            f.write("# old moon\n")
        with open(os.path.join(self.root, "config", "api_key.env"), "w") as f:
            f.write('OPENROUTER_API_KEY="sk-or-secret"\n')
        with open(os.path.join(self.root, "config", "connectors.env"), "w") as f:
            f.write('GITHUB_TOKEN="ghp-local"\n')
        with open(os.path.join(self.root, "config", "opencode.env"), "w") as f:
            f.write('OPENCODE_GO_API_KEY="oc-local"\n')
        with open(os.path.join(self.root, "logs", "keep.log"), "w") as f:
            f.write("history\n")
        self.patch = mock.patch.object(updater, "MOON_ROOT", self.root)
        self.patch.start(); self.addCleanup(self.patch.stop)

    def _zip(self):
        return make_release_zip({
            "moon-test-2.1.0/main.py": "# new moon\n",
            "moon-test-2.1.0/config/api_key.env": "OPENROUTER_API_KEY=\"sk-or-SHOULD-NOT-WIN\"\n",
            "moon-test-2.1.0/config/connectors.env": "GITHUB_TOKEN=ghp_SHOULD_NOT_WIN\n",
            "moon-test-2.1.0/config/opencode.env": "OPENCODE_GO_API_KEY=oc_SHOULD_NOT_WIN\n",
            "moon-test-2.1.0/config/settings.py": "X = 1\n",
            "moon-test-2.1.0/core/updater.py": "# new\n",
            "moon-test-2.1.0/logs/evil.log": "nope\n",
        })

    def test_overlay_preserves_local_state(self):
        import hashlib
        sums = hashlib.sha256(self._zip()).hexdigest() + "  moon.zip\n"
        with mock.patch.object(updater, "fetch_sha256sums", return_value=sums):
            ok, msg = updater.perform_update("v2.1.0", download_bytes=self._zip)
        self.assertTrue(ok, msg)
        with open(os.path.join(self.root, "main.py")) as f:
            self.assertEqual(f.read(), "# new moon\n")
        with open(os.path.join(self.root, "config", "api_key.env")) as f:
            self.assertIn("sk-or-secret", f.read())  # local token survives
        with open(os.path.join(self.root, "config", "connectors.env")) as f:
            self.assertIn("ghp-local", f.read())
        with open(os.path.join(self.root, "config", "opencode.env")) as f:
            self.assertIn("oc-local", f.read())
        with open(os.path.join(self.root, "logs", "keep.log")) as f:
            self.assertIn("history", f.read())       # changelog survives
        self.assertFalse(os.path.exists(os.path.join(self.root, "logs", "evil.log")))
        self.assertTrue(os.path.isfile(os.path.join(self.root, "core", "updater.py")))

    def test_bad_archive_leaves_install_untouched(self):
        import hashlib
        bad = make_release_zip({"random/notes.txt": "hi"})
        sums = hashlib.sha256(bad).hexdigest() + "  moon.zip\n"
        with mock.patch.object(updater, "fetch_sha256sums", return_value=sums):
            ok, msg = updater.perform_update("v9.9.9", download_bytes=lambda: bad)
        self.assertFalse(ok)
        with open(os.path.join(self.root, "main.py")) as f:
            self.assertEqual(f.read(), "# old moon\n")

    def test_download_failure_is_reported_not_raised(self):
        def boom():
            raise OSError("no network")
        ok, msg = updater.perform_update("v2.1.0", download_bytes=boom)
        self.assertFalse(ok)
        self.assertIn("no network", msg)

class UpdateDiagnosticsTests(unittest.TestCase):
    def test_checksum_download_error_differs_from_missing_asset(self):
        with mock.patch.object(updater, "_launcher_mode", return_value=False), \
             mock.patch.object(updater, "fetch_sha256sums", side_effect=OSError("offline")):
            ok, msg = updater.perform_update("v1.2.3", download_bytes=lambda: b"zip")
        self.assertFalse(ok)
        self.assertIn("could not fetch SHA256SUMS", msg)
        self.assertNotIn("has no SHA256SUMS", msg)
        self.assertIn("unchanged", msg)

    def test_copy_failure_warns_partial_install(self):
        blob = make_release_zip({"moon/main.py": "new"})
        with mock.patch.object(updater, "_launcher_mode", return_value=False), \
             mock.patch.object(updater, "fetch_sha256sums", return_value=updater.sha256_bytes(blob)), \
             mock.patch.object(updater, "_overlay", side_effect=OSError("disk full")):
            ok, msg = updater.perform_update("v1.2.3", download_bytes=lambda: blob)
        self.assertFalse(ok)
        self.assertIn("may be partially updated", msg)
        self.assertNotIn("unchanged", msg)

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_destination_symlink_refused_before_any_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree, dest, outside = (os.path.join(tmp, n) for n in ("source", "dest", "outside"))
            os.makedirs(os.path.join(tree, "core"))
            os.makedirs(dest)
            os.makedirs(outside)
            try:
                os.symlink(outside, os.path.join(dest, "core"))
            except OSError as exc:
                self.skipTest(f"symlinks unavailable: {exc}")
            with open(os.path.join(tree, "main.py"), "w") as f:
                f.write("new")
            with open(os.path.join(tree, "core", "file.py"), "w") as f:
                f.write("new")
            with self.assertRaisesRegex(ValueError, "symlink"):
                updater._overlay(tree, dest)
            self.assertFalse(os.path.exists(os.path.join(dest, "main.py")))
            self.assertFalse(os.path.exists(os.path.join(outside, "file.py")))


class ForceUpdateRegressionTests(unittest.TestCase):
    def test_force_checks_release_only_once(self):
        latest = {"current": "2.0.0", "latest": "v2.1.0", "newer": True, "source": "network"}
        stdin = mock.Mock()
        stdin.isatty.return_value = True
        with mock.patch.object(updater, "_launcher_mode", return_value=False), \
             mock.patch.object(updater, "check", return_value=latest) as check, \
             mock.patch.object(sys, "stdin", stdin), mock.patch("builtins.input", return_value="n"):
            self.assertEqual(updater.force_update(), 0)
        check.assert_called_once_with(force=True)

    def test_prompt_does_not_claim_network_error_is_up_to_date(self):
        stdin = mock.Mock()
        stdin.isatty.return_value = True
        with mock.patch.object(updater, "_launcher_mode", return_value=False), \
             mock.patch.object(sys, "stdin", stdin), \
             mock.patch.object(updater, "check", return_value={"newer": False, "source": "network-error"}):
            self.assertEqual(updater.maybe_prompt(), "failed")


if __name__ == "__main__":
    unittest.main()

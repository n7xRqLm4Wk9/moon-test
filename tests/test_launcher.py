"""Moon launcher (launch.py): release resolution, caching, safe install."""
import hashlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("launch", REPO_ROOT / "launch.py")
launch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launch)


def fake_zip(tag, with_main=True, top="moon-test-9.9.9"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if with_main:
            z.writestr(f"{top}/main.py", "print('hi')\n")
            z.writestr(f"{top}/config/settings.py", "APP_VERSION='9.9.9'\n")
        else:
            z.writestr(f"{top}/README.md", "no code here\n")
    return buf.getvalue()


class LauncherPackageConsistency(unittest.TestCase):
    def test_npm_launcher_matches_root_byte_for_byte(self):
        self.assertEqual((REPO_ROOT / "launch.py").read_bytes(),
                         (REPO_ROOT / "pkg" / "npm" / "launch.py").read_bytes())


class TagValidation(unittest.TestCase):
    def test_accepts_release_tags(self):
        self.assertTrue(launch.valid_tag("v2.2.0"))
        self.assertTrue(launch.valid_tag("v10.20.30"))

    def test_rejects_junk(self):
        for bad in ("", None, "2.2.0", "v2", "v2.2", "vx.y.z", "v2.2.0; rm -rf /", "../evil", "V2.2.0"):
            self.assertFalse(launch.valid_tag(bad), bad)


class CacheFile(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config", "update_check.json")
            launch.write_cache(p, "v2.2.0")
            tag, ts, _etag = launch.read_cache(p)
            self.assertEqual(tag, "v2.2.0")
            self.assertAlmostEqual(ts, time.time(), delta=5)

    def test_understands_in_app_updater_shape(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "update_check.json")
            with open(p, "w") as f:
                json.dump({"latest": "v2.1.0", "checked_at": time.time()}, f)
            tag, _, _etag = launch.read_cache(p)
            self.assertEqual(tag, "v2.1.0")

    def test_garbage_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "update_check.json")
            for junk in ("", "{not json", '{"latest": 5}', '{"tag": "latest", "checked_at": 1}'):
                with open(p, "w") as f:
                    f.write(junk)
                self.assertIsNone(launch.read_cache(p))


class ResolveTag(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "state")
        self.root = os.path.join(self.tmp.name, "runtime")
        os.makedirs(os.path.join(self.home, "config"))
        os.makedirs(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def make_cached(self, tag, main_py=True):
        d = os.path.join(self.root, tag)
        os.makedirs(d)
        if main_py:
            with open(os.path.join(d, "main.py"), "w") as f:
                f.write("print('hi')\n")
        return d

    def test_fresh_cache_still_checks_network(self):
        # No waiting period: even a 24h-fresh cache does not gate the
        # launch-time check — a just-published release is picked up now.
        self.make_cached("v2.2.0")
        launch.write_cache(launch.cache_path(self.home), "v2.2.0")
        with mock.patch.object(launch, "fetch_latest_release", return_value=("v9.9.9", "etag-x")):
            tag, source = launch.resolve_tag(self.home, self.root)
        self.assertEqual((tag, source), ("v9.9.9", "network"))

    def test_network_check_refreshes_shared_cache(self):
        self.make_cached("v2.2.0")
        p = launch.cache_path(self.home)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            json.dump({"latest": "v2.1.0", "checked_at": time.time() - 90000}, f)
        with mock.patch.object(launch, "fetch_latest_release", return_value=("v9.9.9", "etag-x")):
            tag, source = launch.resolve_tag(self.home, self.root)
        self.assertEqual((tag, source), ("v9.9.9", "network"))
        self.assertEqual(launch.read_cache(p)[0], "v9.9.9")

    def test_network_down_falls_back_to_newest_cached(self):
        self.make_cached("v2.1.0")
        self.make_cached("v2.2.0")
        with mock.patch.object(launch, "fetch_latest_release", side_effect=OSError("offline")):
            tag, source = launch.resolve_tag(self.home, self.root)
        self.assertEqual((tag, source), ("v2.2.0", "offline-fallback"))

    def test_network_down_and_no_cache_fails_cleanly(self):
        with mock.patch.object(launch, "fetch_latest_release", side_effect=OSError("offline")):
            tag, reason = launch.resolve_tag(self.home, self.root)
        self.assertIsNone(tag)
        self.assertIn("offline", reason)

    def test_moon_tag_pin_bypasses_everything(self):
        with mock.patch.dict(os.environ, {"MOON_TAG": "v1.0.0"}), \
             mock.patch.object(launch, "fetch_latest_release",
                               side_effect=AssertionError("network called")):
            tag, source = launch.resolve_tag(self.home, self.root)
        self.assertEqual((tag, source), ("v1.0.0", "pin"))

    def test_bad_moon_tag_rejected(self):
        with mock.patch.dict(os.environ, {"MOON_TAG": "junk"}):
            tag, reason = launch.resolve_tag(self.home, self.root)
        self.assertIsNone(tag)
        self.assertIn("MOON_TAG", reason)

    def test_no_update_check_uses_cache_only(self):
        self.make_cached("v2.1.0")
        with mock.patch.dict(os.environ, {"MOON_NO_UPDATE_CHECK": "1"}), \
             mock.patch.object(launch, "fetch_latest_release",
                               side_effect=AssertionError("network called")):
            tag, source = launch.resolve_tag(self.home, self.root)
        self.assertEqual((tag, source), ("v2.1.0", "cache"))


class Extract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_extracts_and_verifies(self):
        zpath = os.path.join(self.tmp.name, "r.zip")
        open(zpath, "wb").write(fake_zip("v9.9.9"))
        dest = os.path.join(self.tmp.name, "runtime", "v9.9.9")
        os.makedirs(os.path.dirname(dest))
        launch.extract_runtime(zpath, dest)
        self.assertTrue(os.path.isfile(os.path.join(dest, "main.py")))
        self.assertTrue(os.path.isfile(os.path.join(dest, "config", "settings.py")))

    def test_refuses_zip_without_main(self):
        zpath = os.path.join(self.tmp.name, "r.zip")
        open(zpath, "wb").write(fake_zip("v9.9.9", with_main=False))
        dest = os.path.join(self.tmp.name, "runtime", "v9.9.9")
        os.makedirs(os.path.dirname(dest))
        with self.assertRaises(ValueError):
            launch.extract_runtime(zpath, dest)
        self.assertFalse(os.path.exists(dest))

    def test_refuses_zip_slip(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("moon-test-9.9.9/main.py", "print('hi')\n")
            z.writestr("moon-test-9.9.9/../evil.txt", "pwned\n")
        zpath = os.path.join(self.tmp.name, "evil.zip")
        open(zpath, "wb").write(buf.getvalue())
        dest = os.path.join(self.tmp.name, "runtime", "v9.9.9")
        os.makedirs(os.path.dirname(dest))
        with self.assertRaises((ValueError, zipfile.BadZipFile)):
            launch.extract_runtime(zpath, dest)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "runtime", "evil.txt")))


class Prune(unittest.TestCase):
    def test_sweeps_stale_extracting_dirs(self):
        with tempfile.TemporaryDirectory() as root:
            old_tmp = os.path.join(root, ".extracting-111")
            new_tmp = os.path.join(root, ".extracting-222")
            os.makedirs(old_tmp); os.makedirs(new_tmp)
            old = time.time() - 1200  # 20 minutes ago — abandoned
            os.utime(old_tmp, (old, old))
            launch.prune_runtimes(root)
            self.assertFalse(os.path.isdir(old_tmp))
            self.assertTrue(os.path.isdir(new_tmp))

    def test_keeps_two_newest(self):
        with tempfile.TemporaryDirectory() as root:
            for v in ("v2.0.0", "v2.1.0", "v2.2.0", "v9.9.9"):
                d = os.path.join(root, v)
                os.makedirs(d)
                with open(os.path.join(d, "main.py"), "w") as f:
                    f.write("x")
            launch.prune_runtimes(root)
            self.assertEqual(sorted(os.listdir(root)), ["v2.2.0", "v9.9.9"])


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        self.root = os.path.join(self.home, ".runtime")

    def tearDown(self):
        self.tmp.cleanup()

    def run_launcher(self, argv, zip_bytes=None, tag="v9.9.9"):
        captured = {}

        def fake_execvpe(exe, args, env):
            captured["exe"] = exe
            captured["args"] = args
            captured["env"] = env
            return None

        sums = (hashlib.sha256(zip_bytes).hexdigest() + "  moon.zip\n") if zip_bytes is not None else None
        env_patch = mock.patch.dict(os.environ, {
            "MOON_HOME": self.home, "MOON_RUNTIME": self.root}, clear=False)
        with env_patch, \
             mock.patch.object(launch, "fetch_latest_release", return_value=(tag, "etag-x")), \
             mock.patch.object(launch, "fetch_sha256sums", return_value=sums), \
             mock.patch.object(launch, "download_zip",
                               lambda t, dest, timeout=30.0: open(dest, "wb").write(zip_bytes)), \
             mock.patch.object(launch.os, "execvpe", fake_execvpe):
            code = launch.main(argv)
        return code, captured

    def test_full_fetch_and_exec(self):
        code, cap = self.run_launcher(["doctor"], fake_zip("v9.9.9"))
        self.assertEqual(code, 127)  # execvpe mocked to a no-op → run() falls through to 127 (real launcher never reaches it)
        self.assertTrue(cap["args"][1].endswith(os.path.join("v9.9.9", "main.py")))
        self.assertEqual(cap["args"][2], "doctor")
        self.assertEqual(cap["env"]["MOON_HOME"], self.home)
        self.assertEqual(cap["env"]["MOON_RAW_LOG_DIR"], os.path.join(self.home, "logs"))
        self.assertTrue(os.path.isfile(os.path.join(self.root, "v9.9.9", "main.py")))

    def test_bogus_release_falls_back_to_cache(self):
        # seed a good cached runtime
        d = os.path.join(self.root, "v2.1.0")
        os.makedirs(d)
        open(os.path.join(d, "main.py"), "w").write("print('cached')\n")
        code, cap = self.run_launcher([], b"not a zip at all")
        self.assertTrue(cap["args"][1].endswith(os.path.join("v2.1.0", "main.py")))

    def test_bogus_release_and_no_cache_errors(self):
        def fake_execvpe(*a):
            raise AssertionError("exec must not happen")
        with mock.patch.dict(os.environ, {"MOON_HOME": self.home,
                                          "MOON_RUNTIME": self.root}, clear=False), \
             mock.patch.object(launch, "fetch_latest_release", return_value=("v9.9.9", "etag-x")), \
             mock.patch.object(launch, "fetch_sha256sums",
                               return_value=hashlib.sha256(b"garbage").hexdigest() + "  moon.zip\n"), \
             mock.patch.object(launch, "download_zip",
                               lambda t, dest, timeout=30.0: open(dest, "wb").write(b"garbage")), \
             mock.patch.object(launch.os, "execvpe", fake_execvpe):
            code = launch.main([])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()


class MoonHomeEnv(unittest.TestCase):
    """MOON_HOME must re-root all person-owned state (subprocess isolation)."""

    def _py(self, code, env_extra):
        import subprocess
        env = dict(os.environ)
        env.update(env_extra)
        out = subprocess.run([sys.executable, "-c", code],
                             capture_output=True, text=True,
                             cwd=str(REPO_ROOT), env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def test_settings_honors_moon_home(self):
        out = self._py("import config.settings as s; print(s.MOON_HOME); print(s.WORKSPACE_DIR)",
                       {"MOON_HOME": "/tmp/moonhome-test"})
        home, workspace = out.splitlines()
        self.assertEqual(home, "/tmp/moonhome-test")
        self.assertEqual(workspace, os.path.join("/tmp/moonhome-test", "workspace"))

    def test_session_db_honors_moon_home(self):
        out = self._py("from core import session_store; print(session_store.DEFAULT_DB_PATH)",
                       {"MOON_HOME": "/tmp/moonhome-test"})
        self.assertEqual(out, os.path.join("/tmp/moonhome-test", "config", "session.db"))

    def test_change_logger_honors_moon_home(self):
        out = self._py("from core import change_logger; print(change_logger.LOG_DIR)",
                       {"MOON_HOME": "/tmp/moonhome-test"})
        self.assertEqual(out, os.path.join("/tmp/moonhome-test", "logs"))

    def test_defaults_unchanged_without_env(self):
        out = self._py("import config.settings as s; print(s.MOON_HOME == s.MOON_ROOT)",
                       {"MOON_HOME": ""})
        self.assertEqual(out, "True")

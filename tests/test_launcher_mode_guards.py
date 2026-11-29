"""Behavior of Moon when running under the mooncode launcher (MOON_RUNTIME set)."""
import contextlib
import io
import os
import stat
import tempfile
import unittest
from unittest import mock

import main
from core import updater, sync as sync_mod, raw_response_logger, change_logger


class UpdaterGuards(unittest.TestCase):
    def test_maybe_prompt_is_launcher_managed(self):
        with mock.patch.dict(os.environ, {"MOON_RUNTIME": "/tmp/.runtime"}), \
             mock.patch("builtins.input",
                       side_effect=AssertionError("input must not be called")), \
             mock.patch.object(updater, "check",
                               side_effect=AssertionError("check must not be called")):
            self.assertEqual(updater.maybe_prompt(), "launcher-managed")

    def test_force_update_short_circuits(self):
        with mock.patch.dict(os.environ, {"MOON_RUNTIME": "/tmp/.runtime",
                                          "MOON_HOME": "/tmp/moon-home"}), \
             mock.patch.object(updater, "check",
                               side_effect=AssertionError("check must not be called")):
            self.assertEqual(updater.force_update(), 0)

    def test_perform_update_refuses(self):
        with mock.patch.dict(os.environ, {"MOON_RUNTIME": "/tmp/.runtime"}), \
             mock.patch.object(updater, "_download_release_zip",
                               side_effect=AssertionError("download must not happen")):
            ok, msg = updater.perform_update("v9.9.9")
        self.assertFalse(ok)
        self.assertIn("launcher", msg)


class SyncGuard(unittest.TestCase):
    def test_install_dir_raises_in_launcher_mode(self):
        with mock.patch.dict(os.environ, {"MOON_RUNTIME": "/tmp/.runtime"}):
            with self.assertRaises(sync_mod.SyncError) as ctx:
                sync_mod.install_dir()
        self.assertIn("launcher", str(ctx.exception))

    def test_install_dir_normal_without_env(self):
        env = {k: v for k, v in os.environ.items() if k != "MOON_RUNTIME"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(os.path.isdir(sync_mod.install_dir()))


class RawLogDefault(unittest.TestCase):
    def test_log_dir_follows_moon_home(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("MOON_RAW_LOG_DIR", "MOON_HOME")}
        env["MOON_HOME"] = "/tmp/moon-home-test"
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(raw_response_logger.log_dir(),
                             os.path.join("/tmp/moon-home-test", "logs"))

    def test_raw_log_dir_env_still_wins(self):
        with mock.patch.dict(os.environ, {"MOON_RAW_LOG_DIR": "/tmp/custom-logs",
                                          "MOON_HOME": "/tmp/moon-home-test"}):
            self.assertEqual(raw_response_logger.log_dir(),
                             os.path.abspath(os.path.expanduser("/tmp/custom-logs")))


@unittest.skipIf(os.name == "nt", "POSIX permission bits have no meaning on Windows")
class ChangeLogPerms(unittest.TestCase):
    def test_change_log_files_are_600(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(change_logger, "LOG_DIR", d):
                path = change_logger.log("test", "perm check", "details")
            self.assertTrue(path and os.path.isfile(path))
            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode, 0o600)


class SharedUpdateCache(unittest.TestCase):
    """launcher and in-app updater must read each other's cache file."""

    def test_launcher_write_is_read_by_updater(self):
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location(
            "launch", Path(__file__).resolve().parent.parent / "launch.py")
        launch = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launch)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "update_check.json")
            launch.write_cache(p, "v9.9.9")
            with mock.patch.object(updater, "CACHE_PATH", p):
                cached = updater._read_cache()
            self.assertEqual(cached.get("latest"), "v9.9.9")
            self.assertTrue(cached.get("checked_at"))

    def test_updater_write_is_read_by_launcher(self):
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location(
            "launch", Path(__file__).resolve().parent.parent / "launch.py")
        launch = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launch)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "update_check.json")
            with mock.patch.object(updater, "CACHE_PATH", p):
                updater._write_cache("v9.9.9")
            tag, ts, _etag = launch.read_cache(p)
            self.assertEqual(tag, "v9.9.9")
            self.assertGreater(ts, 0)


class DoctorFlavor(unittest.TestCase):
    def _run(self, extra_env):
        class _DummyStore:
            def get(self, key, default=None):
                return default
        env = {"OPENROUTER_API_KEY": ""}
        env.update(extra_env)
        buf = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(main, "_load_env_file", lambda: None), \
             mock.patch.object(main, "SessionStore", lambda *a, **k: _DummyStore()):
            with contextlib.redirect_stdout(buf):
                main.run_doctor()
        return buf.getvalue()

    def test_doctor_reports_classic_install(self):
        env = {k: v for k, v in os.environ.items() if k != "MOON_RUNTIME"}
        with mock.patch.dict(os.environ, env, clear=True):
            out = self._run({"OPENROUTER_API_KEY": ""})
        self.assertIn("classic install", out)

    def test_doctor_reports_launcher_and_paths(self):
        import config.settings as settings
        out = self._run({"MOON_RUNTIME": "/tmp/.runtime", "MOON_HOME": "/tmp/moon-home-x"})
        self.assertIn("mooncode launcher", out)
        self.assertIn(settings.MOON_HOME, out)  # effective state home, as the process sees it
        self.assertIn("versioned cache", out)


if __name__ == "__main__":
    unittest.main()

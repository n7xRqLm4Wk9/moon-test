"""Regression tests for first-launch detection and setup completion."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest.mock import mock_open, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import main  # noqa: E402
from ai.openrouter_client import ModelUnavailableError  # noqa: E402


class FakeStore:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value
        return True

    def last_project(self):
        return None


class TestSetupCompletion(unittest.TestCase):
    def test_wizard_runs_only_until_setup_is_marked_complete(self):
        store = FakeStore()
        with patch.object(main, "SessionStore", lambda: store):
            self.assertTrue(main.is_first_launch())
            main.mark_setup_complete(store)
            self.assertFalse(main.is_first_launch())

    def test_successful_setup_persists_the_flag(self):
        store = FakeStore()
        with contextlib.redirect_stdout(io.StringIO()), \
             patch.object(main, "SessionStore", lambda: store), \
             patch.object(main, "_load_env_file"), \
             patch.object(main, "test_connection", return_value=(True, "connected")), \
             patch.object(main.os, "makedirs"), \
             patch("builtins.open", mock_open()), \
             patch.object(main.os, "chmod") as chmod, \
             patch("builtins.input", return_value="sk-test"), \
             patch.dict(os.environ, {"OPENROUTER_API_KEY": "", "MOON_HOME": ""}):
            main.run_setup()
        self.assertIs(store.get_setting("setup_complete"), True)
        expected = os.path.join(os.path.dirname(os.path.abspath(main.__file__)),
                                "config", "api_key.env")
        chmod.assert_called_once_with(expected, 0o600)

    def test_errors_explain_the_next_step(self):
        self.assertIn("moon setup", main.explain_error(OSError("API key missing for provider")))
        self.assertIn("rejected", main.explain_error(PermissionError("Auth failed")))
        self.assertIn("no internet", main.explain_error(ConnectionError("Network error")))
        self.assertIn("!model", main.explain_error(ModelUnavailableError("unavailable")))

    def test_pasted_key_is_normalized_and_warns_when_unusual(self):
        self.assertEqual(main.normalize_api_key('  "Bearer sk-or-abc"  '), "sk-or-abc")
        self.assertEqual(main.normalize_api_key("'sk-or-xyz'"), "sk-or-xyz")
        store = FakeStore()
        handle = mock_open()
        with contextlib.redirect_stdout(io.StringIO()) as out, \
             patch.object(main, "SessionStore", lambda: store), \
             patch.object(main, "_load_env_file"), \
             patch.object(main, "test_connection", return_value=(True, "connected")), \
             patch.object(main.os, "makedirs"), \
             patch("builtins.open", handle), \
             patch.object(main.os, "chmod"), \
             patch("builtins.input", return_value='  "Bearer sk-or-abc"  '), \
             patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}):
            main.run_setup()
        handle().write.assert_any_call('OPENROUTER_API_KEY="sk-or-abc"\n')
        self.assertIn("free models need no card", out.getvalue())

        with contextlib.redirect_stdout(io.StringIO()) as warned, \
             patch.object(main, "SessionStore", lambda: FakeStore()), \
             patch.object(main, "_load_env_file"), \
             patch.object(main, "test_connection", return_value=(True, "connected")), \
             patch.object(main.os, "makedirs"), \
             patch("builtins.open", mock_open()), \
             patch.object(main.os, "chmod"), \
             patch("builtins.input", return_value="odd-key"), \
             patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}):
            main.run_setup()
        self.assertIn("doesn't look like an OpenRouter key", warned.getvalue())

    def test_setup_completes_with_opencode_without_openrouter(self):
        import core.opencode as oc
        store = FakeStore()
        with tempfile.TemporaryDirectory() as home:
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                 patch.object(main, "SessionStore", lambda: store), \
                 patch.object(main, "_load_env_file"), \
                 patch.dict(os.environ, {"MOON_HOME": home, "OPENROUTER_API_KEY": ""}), \
                 patch("builtins.input", return_value=""):
                oc.save_connection("go", "oc_sk_go_secret")
                main.run_setup()
        self.assertIs(store.get_setting("setup_complete"), True)
        self.assertIn("OpenCode is already configured", out.getvalue())
        self.assertIn("Setup complete with OpenCode", out.getvalue())

    def test_setup_opencode_choice_does_not_ask_for_openrouter_key(self):
        store = FakeStore()
        with tempfile.TemporaryDirectory() as home:
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                 patch.object(main, "SessionStore", lambda: store), \
                 patch.object(main, "_load_env_file"), \
                 patch.dict(os.environ, {"MOON_HOME": home, "OPENROUTER_API_KEY": ""}), \
                 patch("builtins.input", return_value="opencode"):
                main.run_setup()
        self.assertIs(store.get_setting("setup_complete"), True)
        self.assertIn("OpenCode path selected", out.getvalue())

    def test_older_installs_with_local_state_skip_setup(self):
        store = FakeStore()
        store.set_setting("security_mode", "low")
        with patch.object(main, "SessionStore", lambda: store):
            self.assertFalse(main.is_first_launch())


if __name__ == "__main__":
    unittest.main()

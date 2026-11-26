"""Typos should cost a hint, not a model call."""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai.assistant as assistant_module  # noqa: E402
from ai.assistant import Assistant, _known_commands  # noqa: E402


class FakeStore:
    def get_setting(self, key, default=None):
        return default

    def last_project(self):
        return None


class TestUnknownCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with patch.object(assistant_module, "SessionStore", FakeStore), \
             patch.object(assistant_module, "UndoManager",
                          lambda *a, **k: SimpleNamespace(_manifest=[], backup=lambda p: None, save_manifest=lambda: None)), \
             patch.dict(os.environ, {"MOON_CHANGE_LOG": "0"}):
            self.a = Assistant(self.tmp.name, security_mode="low")

    def tearDown(self):
        self.tmp.cleanup()

    def test_known_command_list_contains_bang_words(self):
        self.assertIn("!help", _known_commands())
        self.assertIn("!commands", _known_commands())
        self.assertNotIn("!help all", _known_commands())

    def test_typo_is_reported_before_the_model_call(self):
        with patch.object(self.a, "_call", side_effect=AssertionError("model called")):
            out = self.a.chat("!comand")
        self.assertIn("unknown command", out)
        self.assertIn("did you mean", out)
        self.assertIn("!commands", out)

    def test_close_typo_suggests_the_right_command(self):
        with patch.object(self.a, "_call", side_effect=AssertionError("model called")):
            out = self.a.chat("!chages 5")
        self.assertIn("!changes", out)

    def test_plain_english_is_still_sent_to_the_model(self):
        self.a.config.agentic = False
        with patch.object(self.a, "_call", return_value="ok") as call:
            out = self.a.chat("add a test for this")
        self.assertIn("ok", out)
        call.assert_called_once()


if __name__ == "__main__":
    unittest.main()

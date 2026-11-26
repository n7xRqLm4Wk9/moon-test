"""The terminal UI should read like instructions, not internal jargon."""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai.assistant as assistant_module  # noqa: E402
import main  # noqa: E402
from ai.assistant import Assistant  # noqa: E402


class FakeStore:
    def get_setting(self, key, default=None):
        return default

    def last_project(self):
        return None

    def remember_project(self, *a, **k):
        return True


class TestTerminalUi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = os.path.join(self.tmp.name, "my-app")
        os.makedirs(self.ws)
        with patch.object(assistant_module, "SessionStore", FakeStore), \
             patch.object(assistant_module, "UndoManager",
                          lambda *a, **k: SimpleNamespace(_manifest=[])), \
             patch.dict(os.environ, {"MOON_CHANGE_LOG": "0"}):
            self.a = Assistant(self.ws, security_mode="low")

    def tearDown(self):
        self.tmp.cleanup()

    def test_banner_gives_new_people_a_first_step(self):
        self.assertIn("Say what you want changed", main.BANNER)
        self.assertIn("!help", main.BANNER)

    def test_help_is_grouped_and_not_a_broken_box(self):
        out = self.a._help()
        self.assertIn("START HERE", out)
        self.assertIn("BUILD & FIX", out)
        self.assertIn("MODEL & MODE", out)
        self.assertNotIn("┌", out)
        self.assertIn("plain English", out)

    def test_changes_command_points_at_log_folder(self):
        with patch.object(assistant_module, "recent_changes", lambda *a, **k: []):
            out = self.a.chat("!changes")
        self.assertIn("no changes logged yet", out)
        self.assertIn("logs", out)


if __name__ == "__main__":
    unittest.main()

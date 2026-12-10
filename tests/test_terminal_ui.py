"""The terminal UI should read like instructions, not internal jargon."""
import contextlib
import io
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
from ai.openrouter_client import StreamInterrupted  # noqa: E402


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

    def remember_project(self, *a, **k):
        return True


class TestTerminalUi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = os.path.join(self.tmp.name, "my-app")
        os.makedirs(self.ws)
        with patch.object(assistant_module, "SessionStore", FakeStore), \
             patch.object(assistant_module, "UndoManager",
                          lambda *a, **k: SimpleNamespace(
                              _manifest=[], backup=lambda p: None,
                              save_manifest=lambda: None)), \
             patch.dict(os.environ, {"MOON_CHANGE_LOG": "0"}):
            self.a = Assistant(self.ws, security_mode="low")

    def tearDown(self):
        self.tmp.cleanup()

    def test_banner_gives_new_people_a_first_step(self):
        self.assertIn("Say what you want changed", main.BANNER)
        self.assertIn("!help", main.BANNER)

    def test_help_is_grouped_and_not_a_broken_box(self):
        out = self.a._help(full=True)
        self.assertIn("START HERE", out)
        self.assertIn("BUILD & FIX", out)
        self.assertIn("MODEL & MODE", out)
        self.assertNotIn("┌", out)
        self.assertIn("plain English", out)

    def test_help_is_tiered_and_help_all_does_not_hit_the_model(self):
        short = self.a.chat("!help")
        self.assertLessEqual(len(short.splitlines()), 16)
        self.assertIn("!help all", short)
        self.assertIn("Examples:", short)
        self.assertNotIn("MODEL & MODE", short)
        full = self.a.chat("!help all")
        self.assertIn("MODEL & MODE", full)
        self.assertIn("!sync", full)
        self.assertNotIn("Thinking", full)

    def test_welcome_is_shown_once_with_three_examples(self):
        store = FakeStore()
        with contextlib.redirect_stdout(io.StringIO()) as first, \
             patch.object(main, "SessionStore", lambda: store):
            main.show_welcome_once()
        self.assertIs(store.get_setting("seen_welcome"), True)
        for example in main.WELCOME_EXAMPLES:
            self.assertIn(example, first.getvalue())
        self.assertEqual(len(main.WELCOME_EXAMPLES), 3)
        with contextlib.redirect_stdout(io.StringIO()) as second, \
             patch.object(main, "SessionStore", lambda: store):
            main.show_welcome_once()
        self.assertEqual(second.getvalue(), "")

    def test_working_folder_hint_is_for_nonempty_projects_only(self):
        with contextlib.redirect_stdout(io.StringIO()) as empty, \
             patch.object(self.a.scanner, "count_files", return_value=0), \
             patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            main.show_working_folder(self.a)
        self.assertNotIn("Enter = work on the whole project", empty.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as full, \
             patch.object(self.a.scanner, "count_files", return_value=5):
            main.show_working_folder(self.a)
        self.assertIn("Enter = work on the whole project", full.getvalue())
        self.assertIn("working folder", full.getvalue())

    def test_interrupted_stream_keeps_text_without_applying_tags(self):
        partial = "half reply <write_file path=\"a.py\">oops</write_file>"
        with patch.object(assistant_module, "call_resilient",
                          side_effect=StreamInterrupted(partial)):
            out = self.a.chat("please add a feature")
        self.assertIn("half reply", out)
        self.assertIn("nothing was applied", out)
        self.assertNotIn("<write_file", out)

    def test_changes_command_points_at_log_folder(self):
        with patch.object(assistant_module, "recent_changes", lambda *a, **k: []):
            out = self.a.chat("!changes")
        self.assertIn("no changes logged yet", out)
        self.assertIn("logs", out)


if __name__ == "__main__":
    unittest.main()

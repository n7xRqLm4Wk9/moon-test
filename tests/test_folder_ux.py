"""The working folder should need no explanation at launch."""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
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


def make_assistant(workspace):
    with patch.object(assistant_module, "SessionStore", FakeStore), \
         patch.object(assistant_module, "UndoManager",
                      lambda *a, **k: SimpleNamespace(_manifest=[])):
        return Assistant(workspace, security_mode="medium")


class TestFolderUx(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = os.path.join(self.tmp.name, "my-app")
        os.makedirs(os.path.join(self.ws, "src"))
        self.a = make_assistant(self.ws)

    def tearDown(self):
        self.tmp.cleanup()

    def test_folder_help_uses_plain_words(self):
        out = self.a.chat("!folder")
        self.assertIn("working folder", out)
        self.assertIn("whole project", out)
        self.assertIn("!folder /", out)
        self.assertNotIn("active scope", out)

    def test_folder_alias_and_reset(self):
        with redirect_stdout(io.StringIO()):
            self.a.chat("/folder src")
        self.assertEqual(self.a.scope, "src")
        with redirect_stdout(io.StringIO()):
            self.a.chat("!folder /")
        self.assertEqual(self.a.scope, "")

    def test_launch_does_not_prompt_for_a_folder(self):
        with redirect_stdout(io.StringIO()) as buf, \
             patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            main.show_working_folder(self.a)
        self.assertIn("working folder", buf.getvalue())
        self.assertIn("whole project", buf.getvalue())

    def test_prompt_shows_project_name_not_slash(self):
        self.assertIn("my-app", main.get_prompt(self.a))
        self.a.set_scope("src")
        self.assertIn("src", main.get_prompt(self.a))


if __name__ == "__main__":
    unittest.main()

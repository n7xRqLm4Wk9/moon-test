"""Anonymous chat code must never create output_N files."""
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
from ai.assistant import Assistant  # noqa: E402


class FakeStore:
    def get_setting(self, key, default=None):
        return default

    def last_project(self):
        return None

    def remember_project(self, *a, **k):
        return True


class FakeUndo:
    def __init__(self):
        self._manifest = []

    def backup(self, path):
        pass

    def save_manifest(self):
        pass


def make_assistant(workspace):
    with patch.object(assistant_module, "SessionStore", FakeStore), \
         patch.object(assistant_module, "UndoManager", lambda *a, **k: FakeUndo()):
        return Assistant(workspace, security_mode="medium")


class TestProcessHidesChatCode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = os.path.join(self.tmp.name, "project")
        os.makedirs(self.ws)
        self.a = make_assistant(self.ws)

    def tearDown(self):
        self.tmp.cleanup()

    def process(self, response):
        with redirect_stdout(io.StringIO()):
            return self.a._process(response)

    def test_anonymous_fenced_code_is_never_saved_as_output_n(self):
        out, files = self.process(
            "Here's the code:\n```c++\nint main() { return 0; }\n```\nAll done."
        )
        self.assertEqual(files, [])
        self.assertFalse(any(f.startswith("output") for f in os.listdir(self.ws)))

    def test_anonymous_bare_code_is_never_saved_as_output_n(self):
        out, files = self.process("Here:\ndef foo():\n    return 1\n\nDone.")
        self.assertEqual(files, [])
        self.assertFalse(any(f.startswith("output") for f in os.listdir(self.ws)))

    def test_write_file_is_still_the_primary_path(self):
        out, files = self.process('<write_file path="real.py">print(1)</write_file>')
        self.assertIn("real.py", out)
        self.assertNotIn("output.py", out)
        self.assertEqual(len(files), 1)
        self.assertTrue(os.path.exists(os.path.join(self.ws, "real.py")))


if __name__ == "__main__":
    unittest.main()

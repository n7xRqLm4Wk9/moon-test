"""Code pasted into chat must be saved to a file, not echoed back."""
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
from ai.assistant import Assistant, extract_code_blocks  # noqa: E402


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


class TestExtractCodeBlocks(unittest.TestCase):
    def test_any_fence_language_and_unclosed_fence(self):
        text, blocks = extract_code_blocks("before\n```c++\nint x = 1;\n```\nafter\n```python\nprint(1)")
        self.assertEqual([b[0] for b in blocks], ["cpp", "py"])
        self.assertIn("before", text)
        self.assertIn("after", text)
        self.assertNotIn("int x", text)
        self.assertNotIn("print(1)", text)

    def test_bare_python_code(self):
        text, blocks = extract_code_blocks("Here:\ndef foo():\n    return 1\n\nDone.")
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0][0], "py")
        self.assertIn("Here:", text)
        self.assertIn("Done.", text)
        self.assertNotIn("def foo", text)

    def test_prose_is_not_mistaken_for_code(self):
        original = "The class Foo pattern is common. Use it carefully."
        text, blocks = extract_code_blocks(original)
        self.assertEqual(blocks, [])
        self.assertIn("class Foo pattern", text)

    def test_indented_example(self):
        text, blocks = extract_code_blocks("Example:\n\n    x = 1\n    y = 2\n")
        self.assertEqual(len(blocks), 1)
        self.assertNotIn("x = 1", text)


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

    def test_fenced_code_is_saved_not_printed(self):
        out, files = self.process(
            "Here's the code:\n```c++\nint main() { return 0; }\n```\nAll done."
        )
        self.assertIn("output.cpp", out)
        self.assertIn("All done.", out)
        self.assertNotIn("int main", out)
        self.assertEqual(len(files), 1)
        with open(os.path.join(self.ws, "output.cpp")) as f:
            self.assertEqual(f.read(), "int main() { return 0; }")

    def test_bare_code_is_saved_not_printed(self):
        out, files = self.process("Here:\ndef foo():\n    return 1\n\nDone.")
        self.assertIn("output.py", out)
        self.assertIn("Done.", out)
        self.assertNotIn("def foo", out)
        self.assertEqual(len(files), 1)

    def test_write_file_is_still_the_primary_path(self):
        out, files = self.process('<write_file path="real.py">print(1)</write_file>')
        self.assertIn("real.py", out)
        self.assertNotIn("output.py", out)
        self.assertEqual(len(files), 1)
        self.assertTrue(os.path.exists(os.path.join(self.ws, "real.py")))


if __name__ == "__main__":
    unittest.main()

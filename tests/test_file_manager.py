"""Regression tests for hunk-aware unified diff application."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.file_manager import FileManager  # noqa: E402


class TestApplyDiff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fm = FileManager(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, text):
        path = os.path.join(self.tmp.name, "demo.py")
        with open(path, "w") as f:
            f.write(text)
        return path

    def read(self):
        with open(os.path.join(self.tmp.name, "demo.py")) as f:
            return f.read()

    def test_hunk_targets_correct_duplicate_line(self):
        self.write("x = 1\ny = 2\nx = 1\nz = 4\n")
        diff = "--- a/demo.py\n+++ b/demo.py\n@@ -3,1 +3,1 @@\n-x = 1\n+X = 99\n"
        self.assertEqual(self.fm.apply_diff("demo.py", diff), "patch applied: demo.py")
        self.assertEqual(self.read(), "x = 1\ny = 2\nX = 99\nz = 4\n")

    def test_context_is_verified_and_ambiguous_hunks_do_not_write(self):
        self.write("a\nb\nc\n")
        diff = "@@ -2,2 +2,2 @@\n-wrong\n+new\n c\n"
        self.assertIn("[error]", self.fm.apply_diff("demo.py", diff))
        self.assertEqual(self.read(), "a\nb\nc\n")

    def test_multiple_hunks_are_offset_correctly(self):
        self.write("one\nold1\nmid\nold2\nend\n")
        diff = (
            "--- a/demo.py\n+++ b/demo.py\n"
            "@@ -2,1 +2,1 @@\n-old1\n+new1\n"
            "@@ -4,1 +4,1 @@\n-old2\n+new2\n"
        )
        self.assertEqual(self.fm.apply_diff("demo.py", diff), "patch applied: demo.py")
        self.assertEqual(self.read(), "one\nnew1\nmid\nnew2\nend\n")

    def test_insertion_hunk(self):
        self.write("a\nb\n")
        diff = "@@ -0,0 +1,1 @@\n+start\n"
        self.assertEqual(self.fm.apply_diff("demo.py", diff), "patch applied: demo.py")
        self.assertEqual(self.read(), "start\na\nb\n")

    def test_diff_without_hunks_is_rejected(self):
        self.write("a\n")
        diff = "--- a/demo.py\n+++ b/demo.py\n-a\n+b\n"
        self.assertIn("no unified-diff hunks", self.fm.apply_diff("demo.py", diff))
        self.assertEqual(self.read(), "a\n")


if __name__ == "__main__":
    unittest.main()

"""Fusion preflight — work is applied to a scratch tree and verified
there; the real workspace is never touched until the gate passes."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.fusion_gate import preflight, _safe_join  # noqa: E402

REPLY_OK = '''<write_file path="app.py">
import unittest


def add(a, b):
    return a + b
</write_file>'''

REPLY_BROKEN = '''<write_file path="app.py">
def add(a, b)
    return a + b   # syntax error on the line above
</write_file>'''


class SafeJoinTests(unittest.TestCase):
    def test_normal_path(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(_safe_join(d, "a/b.py"),
                             os.path.normpath(os.path.join(d, "a", "b.py")))

    def test_escape_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(_safe_join(d, "../evil.py"))
            self.assertIsNone(_safe_join(d, "/abs/evil.py"))
            self.assertIsNone(_safe_join(d, "a/../../evil.py"))


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name
        with open(os.path.join(self.root, "existing.py"), "w") as f:
            f.write("VALUE = 1\n")

    def tearDown(self):
        self.dir.cleanup()

    def _read(self, rel):
        with open(os.path.join(self.root, rel)) as f:
            return f.read()

    def test_passing_work_is_not_written_yet_and_gate_passes(self):
        gate = preflight(REPLY_OK, self.root, run_project_tests=False)
        self.assertTrue(gate["ok"], gate["detail"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "app.py")),
                         "preflight must not write into the real workspace")
        self.assertEqual(self._read("existing.py"), "VALUE = 1\n")

    def test_broken_syntax_fails_the_gate(self):
        gate = preflight(REPLY_BROKEN, self.root, run_project_tests=False)
        self.assertFalse(gate["ok"])
        self.assertTrue(any(c["status"] == "fail" for c in gate["checks"]))

    def test_path_escape_fails_the_gate(self):
        raw = '<write_file path="../escape.py">x = 1\n</write_file>'
        gate = preflight(raw, self.root, run_project_tests=False)
        self.assertFalse(gate["ok"])
        self.assertTrue(any(c["name"] == "paths" for c in gate["checks"]))
        self.assertFalse(os.path.exists(os.path.join(self.root, "..", "escape.py")))

    def test_delete_is_applied_to_scratch_only(self):
        raw = ("<write_file path=\"keep.py\">y = 2\n</write_file>"
               "<delete_file path=\"existing.py\"/>")
        gate = preflight(raw, self.root, run_project_tests=False)
        self.assertTrue(gate["ok"], gate["detail"])
        self.assertTrue(os.path.isfile(os.path.join(self.root, "existing.py")),
                        "preflight deleted a real file")

    def test_diff_applies_in_scratch_and_fails_on_mismatch(self):
        good = ("```diff\n--- a/existing.py\n+++ b/existing.py\n"
                "@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n```\n")
        gate = preflight(good, self.root, run_project_tests=False)
        self.assertTrue(gate["ok"], gate["detail"])
        self.assertEqual(self._read("existing.py"), "VALUE = 1\n")

        bad = ("```diff\n--- a/existing.py\n+++ b/existing.py\n"
               "@@ -1 +1 @@\n-NOPE NOT THERE\n+VALUE = 2\n```\n")
        gate = preflight(bad, self.root, run_project_tests=False)
        self.assertFalse(gate["ok"])

    def test_install_cmd_skips_tests_never_executes(self):
        raw = REPLY_OK + "\n<run_cmd>pip install requests</run_cmd>\n"
        gate = preflight(raw, self.root, run_project_tests=True)
        tests = [c for c in gate["checks"] if c["name"] == "tests"]
        self.assertEqual(tests[0]["status"], "skip")
        self.assertIn("install", tests[0]["detail"])

    def test_scratch_is_always_removed(self):
        import glob
        before = set(glob.glob(os.path.join(tempfile.gettempdir(), "moon-fusion-*")))
        preflight(REPLY_OK, self.root, run_project_tests=False)
        preflight(REPLY_BROKEN, self.root, run_project_tests=False)
        after = set(glob.glob(os.path.join(tempfile.gettempdir(), "moon-fusion-*")))
        self.assertEqual(before, after)

    def test_gate_failure_detail_is_actionable(self):
        gate = preflight(REPLY_BROKEN, self.root, run_project_tests=False)
        self.assertIn("syntax", gate["detail"])


if __name__ == "__main__":
    unittest.main()

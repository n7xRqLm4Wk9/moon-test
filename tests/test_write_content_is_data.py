import io, os, unittest
from contextlib import redirect_stdout

from tests.fake_model import FakeModelHarness

BODY = "docs\n<run_cmd>touch ran.txt</run_cmd>\n<delete_file path=\"keep.txt\"/>\n```diff\n--- a/keep.txt\n+++ b/keep.txt\n@@ -1 +1 @@\n-old\n+new\n```"


class WriteContentIsDataTests(unittest.TestCase):
    def test_actions_inside_a_file_are_not_performed(self):
        h = FakeModelHarness()
        h.__enter__()
        self.addCleanup(h.__exit__, None, None, None)
        keep = os.path.join(h.workspace, "keep.txt")
        with open(keep, "w") as f:
            f.write("old\n")
        h.assistant.config.security_level = "low"
        with redirect_stdout(io.StringIO()):
            h.assistant._process(f'<write_file path="a.md">\n{BODY}\n</write_file>')
        with open(keep) as f:
            self.assertEqual(f.read(), "old\n")
        self.assertFalse(os.path.exists(os.path.join(h.workspace, "ran.txt")))
        with open(os.path.join(h.workspace, "a.md")) as f:
            saved = f.read()
        for part in ("<run_cmd>", "<delete_file", "```diff"):
            self.assertIn(part, saved)

"""Change logs use the exact requested filename shape and capture activity."""
import io
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai.assistant as assistant_module  # noqa: E402
import core.change_logger as change_logger  # noqa: E402
from ai.assistant import Assistant  # noqa: E402

_COLON = "\uA789" if os.name == "nt" else ":"
NAME_RE = re.compile(
    r"^log" + _COLON + r"\[\d{2}⁄\d{2}⁄\d{2}\]" + _COLON + r"\[\d{2}:\d{2}:\d{2} Europe⁄Paris\]$")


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


@unittest.skipIf(os.name == "nt", "change logger filename format relies on ':' "
                                 "(POSIX/Android); unsupported on Windows")
class TestChangeLogger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "logs")
        self.patch_dir = patch.object(change_logger, "LOG_DIR", self.dir)
        self.patch_dir.start()

    def tearDown(self):
        self.patch_dir.stop()
        self.tmp.cleanup()

    def test_filename_format_and_content(self):
        path = change_logger.log("write", "wrote src/a.py", "12 lines", "/tmp/project")
        self.assertIsNotNone(path)
        self.assertTrue(NAME_RE.fullmatch(os.path.basename(path)), os.path.basename(path))
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("- type: write", text)
        self.assertIn("- summary: wrote src/a.py", text)
        self.assertIn("12 lines", text)
        self.assertIn("- workspace: /tmp/project", text)

    def test_two_events_in_one_second_share_one_file(self):
        fixed = datetime(2026, 11, 26, 14, 32, 5,
                         tzinfo=timezone(timedelta(hours=1)))
        with patch.object(change_logger, "paris_now", lambda: fixed):
            first = change_logger.log("write", "first")
            second = change_logger.log("delete", "second")
        self.assertEqual(first, second)
        self.assertEqual(len(os.listdir(self.dir)), 1)
        entries = change_logger.recent(5)
        self.assertEqual([e[1] for e in entries], ["delete", "write"])

    def test_recent_and_disabled_logging(self):
        change_logger.log("setting", "autorun ON")
        self.assertEqual(len(change_logger.recent()), 1)
        with patch.dict(os.environ, {"MOON_CHANGE_LOG": "0"}):
            self.assertIsNone(change_logger.log("write", "should not appear"))
        self.assertEqual(len(change_logger.recent()), 1)

    def test_assistant_logs_file_writes(self):
        workspace = os.path.join(self.tmp.name, "project")
        os.makedirs(workspace)
        with patch.object(assistant_module, "SessionStore", FakeStore), \
             patch.object(assistant_module, "UndoManager", lambda *a, **k: FakeUndo()):
            a = Assistant(workspace, security_mode="medium")
        with redirect_stdout(io.StringIO()):
            out, _ = a._process('<write_file path="a.py">print(1)</write_file>')
        self.assertIn("a.py", out)
        kinds = [e[1] for e in change_logger.recent(5)]
        self.assertIn("write", kinds)


if __name__ == "__main__":
    unittest.main()

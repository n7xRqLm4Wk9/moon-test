"""Regression tests for undo scoping, permissions and retention."""
import os
import stat
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ai.assistant import UndoManager  # noqa: E402


class TestUndoManager(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # canonicalize: Windows temp roots may use 8.3 short names (RUNNER~1)
        self.root = os.path.realpath(self.tmp.name)
        self.ws1 = os.path.join(self.root, "project1")
        self.ws2 = os.path.join(self.root, "project2")
        os.makedirs(self.ws1)
        os.makedirs(self.ws2)
        self.patch_root = patch.object(UndoManager, "ROOT", os.path.join(self.root, "undo"))
        self.patch_root.start()

    def tearDown(self):
        self.patch_root.stop()
        self.tmp.cleanup()

    def read(self, path):
        with open(path) as f:
            return f.read()

    def target(self, ws, name="a.py", content="original\n"):
        path = os.path.join(ws, name)
        with open(path, "w") as f:
            f.write(content)
        return path

    def test_backups_are_scoped_per_workspace(self):
        u1 = UndoManager(self.ws1)
        u2 = UndoManager(self.ws2)
        self.assertNotEqual(u1.UNDO_DIR, u2.UNDO_DIR)
        p1 = self.target(self.ws1)
        u1.backup(p1)
        self.assertEqual(len(u1._manifest), 1)
        self.assertEqual(len(u2._manifest), 0)

        with open(p1, "w") as f:
            f.write("changed\n")
        u1.save_manifest()
        # A fresh manager for the same project can still undo.
        restarted = UndoManager(self.ws1)
        self.assertIn("undone", restarted.undo())
        self.assertEqual(self.read(p1), "original\n")

    @unittest.skipIf(os.name == "nt", "POSIX permission bits have no meaning on Windows")
    def test_backup_and_manifest_are_private(self):
        u = UndoManager(self.ws1)
        p = self.target(self.ws1)
        u.backup(p)
        u.save_manifest()
        backup = u._manifest[0]["backup"]
        self.assertEqual(stat.S_IMODE(os.stat(backup).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(u._manifest_path).st_mode), 0o600)

    def test_orphaned_and_expired_backups_are_pruned(self):
        u = UndoManager(self.ws1)
        orphan = os.path.join(u.UNDO_DIR, "old_orphan")
        with open(orphan, "w") as f:
            f.write("stale")
        p = self.target(self.ws1)
        u.backup(p)
        self.assertFalse(os.path.exists(orphan))

        backup = u._manifest[0]["backup"]
        old = time.time() - (UndoManager.MAX_AGE_SECONDS + 60)
        os.utime(backup, (old, old))
        u.save_manifest()
        self.assertFalse(os.path.exists(backup))
        self.assertEqual(u._manifest, [])

    def test_backup_count_is_capped(self):
        with patch.object(UndoManager, "MAX_BACKUPS", 2):
            u = UndoManager(self.ws1)
            backups = []
            for name in ("a.py", "b.py", "c.py"):
                u.backup(self.target(self.ws1, name))
                backups.append(u._manifest[-1]["backup"])
        self.assertEqual(len(u._manifest), 2)
        self.assertFalse(os.path.exists(backups[0]))
        self.assertTrue(os.path.exists(backups[-1]))

    def test_undo_removes_restored_backups(self):
        u = UndoManager(self.ws1)
        p = self.target(self.ws1)
        u.backup(p)
        backup = u._manifest[0]["backup"]
        with open(p, "w") as f:
            f.write("changed\n")
        u.undo()
        self.assertFalse(os.path.exists(backup))
        self.assertFalse(os.path.exists(u._manifest_path))
        self.assertEqual(self.read(p), "original\n")


if __name__ == "__main__":
    unittest.main()

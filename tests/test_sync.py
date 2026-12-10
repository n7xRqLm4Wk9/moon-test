"""Tests for core.sync.  Run:  python3 -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.sync import SyncError, backup_tree, sync_tree  # noqa: E402


def write(root, rel, text="x"):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def read(root, rel):
    with open(os.path.join(root, rel)) as f:
        return f.read()


class SyncCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = os.path.realpath(self._tmp.name)
        self.src = os.path.join(self.base, "src")
        self.dst = os.path.join(self.base, "dst")
        os.makedirs(self.src)
        os.makedirs(self.dst)

    def tearDown(self):
        self._tmp.cleanup()


class TestSync(SyncCase):
    def test_local_secrets_and_projects_survive(self):
        # destination = a running install with state; source = a fresh zip/clone
        write(self.dst, "main.py", "old")
        write(self.dst, "config/api_key.env", "OPENROUTER_API_KEY=sk-real")
        write(self.dst, "config/api_secret.txt", "s3cret")
        write(self.dst, "config/connectors.env", "GITHUB_TOKEN=ghp_secret")
        write(self.dst, "config/opencode.env", "OPENCODE_GO_API_KEY=oc_secret")
        write(self.dst, "config/session.db", "db")
        write(self.dst, "config/session.db-wal", "wal")
        write(self.dst, "config/security_mode.txt", "medium")
        write(self.dst, "workspace/myapp/app.py", "my work")
        write(self.dst, "moon-prj/thing/x.txt", "more work")
        write(self.dst, ".git/HEAD", "ref: refs/heads/main")
        write(self.src, "main.py", "new")
        write(self.src, "config/api_key.env.example", "KEY=")
        write(self.src, "workspace/.gitkeep", "")

        res = sync_tree(self.src, self.dst)

        self.assertEqual(read(self.dst, "main.py"), "new")
        self.assertEqual(read(self.dst, "config/api_key.env"), "OPENROUTER_API_KEY=sk-real")
        self.assertEqual(read(self.dst, "config/api_secret.txt"), "s3cret")
        self.assertEqual(read(self.dst, "config/connectors.env"), "GITHUB_TOKEN=ghp_secret")
        self.assertEqual(read(self.dst, "config/opencode.env"), "OPENCODE_GO_API_KEY=oc_secret")
        self.assertEqual(read(self.dst, "config/session.db"), "db")
        self.assertEqual(read(self.dst, "config/session.db-wal"), "wal")
        self.assertEqual(read(self.dst, "config/security_mode.txt"), "medium")
        self.assertEqual(read(self.dst, "workspace/myapp/app.py"), "my work")
        self.assertEqual(read(self.dst, "moon-prj/thing/x.txt"), "more work")
        self.assertEqual(read(self.dst, ".git/HEAD"), "ref: refs/heads/main")
        self.assertTrue(os.path.exists(os.path.join(self.dst, "config/api_key.env.example")))
        self.assertIn("workspace", res.kept)

    def test_second_sync_still_keeps_everything(self):
        write(self.dst, "config/api_key.env", "K")
        write(self.src, "a.py", "1")
        sync_tree(self.src, self.dst)
        sync_tree(self.src, self.dst)
        self.assertEqual(read(self.dst, "config/api_key.env"), "K")

    def test_removes_files_deleted_upstream(self):
        write(self.dst, "old_module.py")
        write(self.dst, "pkg/gone.py")
        write(self.dst, "pkg/stay.py", "old")
        write(self.src, "pkg/stay.py", "new")
        res = sync_tree(self.src, self.dst)
        self.assertFalse(os.path.exists(os.path.join(self.dst, "old_module.py")))
        self.assertFalse(os.path.exists(os.path.join(self.dst, "pkg/gone.py")))
        self.assertEqual(read(self.dst, "pkg/stay.py"), "new")
        self.assertEqual(res.deleted, 2)

    def test_protected_path_missing_locally_is_copied_in(self):
        write(self.src, "workspace/.gitkeep", "")
        write(self.src, "config/session.db", "from-src")
        sync_tree(self.src, self.dst)
        self.assertTrue(os.path.exists(os.path.join(self.dst, "workspace/.gitkeep")))
        self.assertEqual(read(self.dst, "config/session.db"), "from-src")

    def test_pycache_ignored_both_ways(self):
        write(self.src, "__pycache__/x.pyc", "src")
        write(self.dst, "__pycache__/y.pyc", "dst")
        sync_tree(self.src, self.dst)
        self.assertFalse(os.path.exists(os.path.join(self.dst, "__pycache__/x.pyc")))
        self.assertTrue(os.path.exists(os.path.join(self.dst, "__pycache__/y.pyc")))

    def test_type_changes_and_symlinks(self):
        write(self.dst, "thing/inner.txt")             # dir in dst ...
        write(self.src, "thing", "now a file")          # ... file in src
        write(self.src, "real.txt", "r")
        os.symlink("real.txt", os.path.join(self.src, "link.txt"))
        sync_tree(self.src, self.dst)
        self.assertEqual(read(self.dst, "thing"), "now a file")
        self.assertTrue(os.path.islink(os.path.join(self.dst, "link.txt")))

    def test_refuses_same_or_nested_folders(self):
        with self.assertRaises(SyncError):
            sync_tree(self.dst, self.dst)
        inner = os.path.join(self.dst, "inner")
        os.makedirs(inner)
        with self.assertRaises(SyncError):
            sync_tree(self.dst, inner)
        with self.assertRaises(SyncError):
            sync_tree(inner, self.dst)

    def test_source_must_look_like_moon_when_required(self):
        write(self.dst, "main.py", "keep me")
        write(self.src, "random.txt")
        with self.assertRaises(SyncError):
            sync_tree(self.src, self.dst, require=("main.py",))
        self.assertEqual(read(self.dst, "main.py"), "keep me")      # untouched
        write(self.src, "main.py", "new")
        sync_tree(self.src, self.dst, require=("main.py",))
        self.assertEqual(read(self.dst, "main.py"), "new")

    def test_missing_source(self):
        with self.assertRaises(SyncError):
            sync_tree(os.path.join(self.base, "nope"), self.dst)

    def test_creates_destination(self):
        write(self.src, "a.py")
        new_dst = os.path.join(self.base, "fresh")
        sync_tree(self.src, new_dst)
        self.assertTrue(os.path.exists(os.path.join(new_dst, "a.py")))


class TestBackup(SyncCase):
    def test_new_backup_replaces_old_only_after_success(self):
        bak = os.path.join(self.base, "dst.bak")
        write(self.dst, "v.txt", "one")
        backup_tree(self.dst, bak)
        self.assertEqual(read(bak, "v.txt"), "one")
        write(self.dst, "v.txt", "two")
        backup_tree(self.dst, bak)
        self.assertEqual(read(bak, "v.txt"), "two")
        self.assertFalse(os.path.exists(bak + ".new"))

    def test_failed_backup_keeps_previous(self):
        bak = os.path.join(self.base, "dst.bak")
        write(self.dst, "v.txt", "one")
        backup_tree(self.dst, bak)
        with self.assertRaises(Exception):
            backup_tree(os.path.join(self.base, "missing"), bak)
        self.assertEqual(read(bak, "v.txt"), "one")


if __name__ == "__main__":
    unittest.main()

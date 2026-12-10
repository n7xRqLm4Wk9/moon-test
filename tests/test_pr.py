"""!pr — branch → commit → push → PR, integration-tested against a local
bare 'origin' remote. No network, no real GitHub, no real gh."""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.assistant as assistant_module  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402

PR_MODEL_OUTPUT = ("SUBJECT: feat: add the widget\n"
                   "BODY:\n- added the widget\n- wired it up\n"
                   "## Test plan\nrun the widget tests")


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


def git(repo, *args, check=True):
    out = subprocess.run(["git", "-C", repo, *args],
                         capture_output=True, text=True, timeout=30)
    if check and out.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {out.stderr}")
    return out


class PrTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = self._tmp.name
        self.origin = os.path.join(root, "origin.git")
        self.work = os.path.join(root, "work")
        git(root, "init", "--bare", "-b", "main", self.origin)
        git(root, "clone", self.origin, self.work)
        git(self.work, "config", "user.email", "moon@example.com")
        git(self.work, "config", "user.name", "Moon Test")
        with open(os.path.join(self.work, "README.md"), "w") as f:
            f.write("# test\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-m", "chore: initial commit")
        git(self.work, "push", "-u", "origin", "main")

    def tearDown(self):
        self._tmp.cleanup()

    def _run_pr(self, tty_input="y\n", gh="missing"):
        with FakeModelHarness(PR_MODEL_OUTPUT, workspace=self.work) as h:
            h.assistant._active_role = "build"
            with patch("sys.stdin", FakeTTY(tty_input)), \
                 patch.object(assistant_module.shutil, "which",
                              lambda name: None if gh == "missing" else "/usr/bin/gh"):
                return h.assistant._pr_cmd()

    def test_nothing_to_ship_on_clean_synced_tree(self):
        out = self._run_pr()
        self.assertIn("nothing to ship", out)

    def test_dirty_tree_commits_on_new_branch_when_on_main(self):
        with open(os.path.join(self.work, "widget.py"), "w") as f:
            f.write("def widget():\n    return 1\n")
        out = self._run_pr()
        self.assertIn("pushed", out)
        self.assertIn("paste this", out)  # gh missing → body printed
        self.assertIn("feat: add the widget", out)
        branches = git(self.origin, "branch", "--list").stdout
        self.assertIn("moon/pr-", branches)
        log = git(self.origin, "log", "--oneline", "--all").stdout
        self.assertIn("add the widget", log)

    def test_dirty_tree_can_be_aborted(self):
        with open(os.path.join(self.work, "widget.py"), "w") as f:
            f.write("def widget():\n    return 1\n")
        out = self._run_pr(tty_input="n\n")
        self.assertIn("aborted", out)
        self.assertEqual(git(self.work, "status", "--porcelain").stdout.strip(),
                         "?? widget.py")
        self.assertNotIn("moon/pr-", git(self.work, "branch").stdout)

    def test_non_tty_refuses_before_committing(self):
        with open(os.path.join(self.work, "widget.py"), "w") as f:
            f.write("def widget():\n    return 1\n")
        with FakeModelHarness(PR_MODEL_OUTPUT, workspace=self.work) as h:
            with patch("sys.stdin", io.StringIO("y\n")):  # not a TTY
                out = h.assistant._pr_cmd()
        self.assertIn("refused", out)
        self.assertEqual(git(self.work, "status", "--porcelain").stdout.strip(),
                         "?? widget.py")

    def test_not_a_git_repo(self):
        with tempfile.TemporaryDirectory() as ws:
            with FakeModelHarness("unused", workspace=ws) as h:
                out = h.assistant._pr_cmd()
        self.assertIn("not a git repo", out)


if __name__ == "__main__":
    unittest.main()

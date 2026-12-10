"""Maintainer release driver — version bumps hit only current-version
references; prose is never rewritten; execution is gated."""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("release", ROOT / "tools" / "release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

OLD, NEW = release.current_version(str(ROOT)), "999999.999999.999999"


class BumpContentTests(unittest.TestCase):
    def _bump(self, rel):
        return release.bump_content(rel, (ROOT / rel).read_text(encoding="utf-8"), OLD, NEW)

    def test_settings_bumps_app_version_only(self):
        out, n = self._bump("config/settings.py")
        self.assertEqual(n, 1)
        self.assertIn(f'APP_VERSION = "{NEW}"', out)
        self.assertNotIn(f"APP_VERSION = \"{OLD}\"", out)

    def test_updater_bumps_fallback_not_import(self):
        out, n = self._bump("core/updater.py")
        self.assertEqual(n, 1)
        self.assertIn(f'APP_VERSION = "{NEW}"', out)
        self.assertNotIn(f'APP_VERSION = "{OLD}"', out)
        self.assertIn("from config.settings import APP_VERSION", out)

    def test_package_json_bumps_version(self):
        out, n = self._bump("pkg/npm/package.json")
        self.assertEqual(n, 1)
        import json
        self.assertEqual(json.loads(out)["version"], NEW)

    def test_readme_bumps_headline_and_not_changelog_entries(self):
        out, n = self._bump("README.md")
        self.assertEqual(n, 1, "only the **vX.Y.Z** headline may move")
        self.assertIn(f"**v{NEW}**", out)
        original = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual(out.replace(f"**v{NEW}**", f"**v{OLD}**"), original)

    def test_index_html_bumps_current_references(self):
        out, n = self._bump("docs/index.html")
        self.assertGreaterEqual(n, 3)
        self.assertNotIn(f"v{OLD}", out)

    def test_versions_html_is_not_a_target(self):
        self.assertNotIn("docs/versions.html", release.TARGETS)
        with self.assertRaises(ValueError):
            release.bump_content("docs/versions.html",
                                 (ROOT / "docs/versions.html").read_text(encoding="utf-8"),
                                 OLD, NEW)

    def test_old_to_new_twice_is_stable(self):
        # bumping an already-bumped file must be a no-op (idempotency guard)
        content = (ROOT / "config/settings.py").read_text(encoding="utf-8")
        out, n = release.bump_content("config/settings.py", content, OLD, NEW)
        self.assertEqual(n, 1)
        out2, n2 = release.bump_content("config/settings.py", out, NEW, "10.0.0")
        self.assertEqual(n2, 1)
        out3, n3 = release.bump_content("config/settings.py", out2, NEW, "10.0.1")
        self.assertEqual(n3, 0)   # old version gone — nothing to rewrite

    def test_all_targets_match_at_least_once_in_this_repo(self):
        for rel in release.TARGETS:
            _out, n = self._bump(rel)
            self.assertGreaterEqual(n, 1, f"{rel}: nothing to bump — tool is out of date")


class GateTests(unittest.TestCase):
    def test_semver_validation(self):
        for bad in ("2.4", "v2.4.0", "2.4.0.1", "latest", "02.4.0", ""):
            self.assertIsNone(release.SEMVER_RE.match(bad), bad)
        for good in ("2.4.0", "0.0.1", "10.20.30"):
            self.assertIsNotNone(release.SEMVER_RE.match(good), good)

    def test_tree_dirty_detection(self):
        clean = release.tree_dirty(ROOT)
        self.assertIn(clean, (True, False))  # smoke — no exception


class TagGateTests(unittest.TestCase):
    def test_tag_refuses_when_version_mismatch(self):
        import types
        args = types.SimpleNamespace(version="9.9.9", execute=False,
                                     notes=None, skip_tests=True)
        real = release.current_version
        try:
            release.current_version = lambda root: "2.4.0"
            with self.assertRaises(SystemExit):
                release.cmd_tag(args)
        finally:
            release.current_version = real

class ReleasePreflightTests(unittest.TestCase):
    def test_missing_notes_refuses_before_tests_or_git_mutations(self):
        import types
        from unittest.mock import patch
        args = types.SimpleNamespace(version=OLD, execute=True, notes="missing-notes-file.md", skip_tests=False)
        with patch.object(release, "find_repo_root", return_value=str(ROOT)), \
             patch.object(release, "tag_exists", return_value=False), \
             patch.object(release, "tree_dirty", return_value=False), \
             patch.object(release, "git") as git, \
             patch.object(release.subprocess, "run") as run:
            with self.assertRaisesRegex(SystemExit, "notes file not found"):
                release.cmd_tag(args)
            git.assert_not_called()
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()

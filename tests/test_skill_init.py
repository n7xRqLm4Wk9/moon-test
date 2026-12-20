"""Skill scaffolding stays inside the project and never overwrites."""
from __future__ import annotations
import os
import tempfile
import unittest
from tests.fake_model import FakeModelHarness
import ai.assistant_skills as skills


SAFE_DIRS = (hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_DIRECTORY')
             and os.open in os.supports_dir_fd and os.mkdir in os.supports_dir_fd)


class SkillInitTests(unittest.TestCase):
    @unittest.skipUnless(SAFE_DIRS, 'safe descriptor-relative creation unavailable')
    def test_init_creates_valid_template_without_tools(self):
        with tempfile.TemporaryDirectory() as home, FakeModelHarness() as h:
            result = h.assistant.chat('!skill init example')
            self.assertIn('Created', result)
            found, errors = skills.discover_skills(h.workspace, home)
            self.assertEqual(errors, [])
            self.assertIsNone(found['example'].tools)
            with open(found['example'].path, encoding='utf-8') as file:
                self.assertNotIn('tools:', file.read())
            self.assertIsNone(h.assistant._active_skill)

    def test_bad_names_do_not_create_any_files(self):
        with FakeModelHarness() as h:
            for name in ('../outside', '/tmp/outside', 'a/b', '..', 'foo\\bar'):
                with self.subTest(name=name):
                    self.assertIn('Invalid', h.assistant.chat('!skill init ' + name))
            self.assertFalse(os.path.exists(os.path.join(h.workspace, '.moon')))

    @unittest.skipUnless(SAFE_DIRS, 'safe descriptor-relative creation unavailable')
    def test_existing_skill_is_not_overwritten(self):
        with FakeModelHarness() as h:
            folder = os.path.join(h.workspace, '.moon', 'skills', 'example')
            os.makedirs(folder)
            path = os.path.join(folder, 'SKILL.md')
            with open(path, 'w', encoding='utf-8') as file:
                file.write('sentinel')
            self.assertIn('already exists', h.assistant.chat('!skill init example'))
            with open(path, encoding='utf-8') as file:
                self.assertEqual(file.read(), 'sentinel')

    @unittest.skipUnless(SAFE_DIRS, 'safe descriptor-relative creation unavailable')
    def test_symlinked_skills_folder_is_refused(self):
        with tempfile.TemporaryDirectory() as outside, FakeModelHarness() as h:
            moon = os.path.join(h.workspace, '.moon')
            os.makedirs(moon)
            try:
                os.symlink(outside, os.path.join(moon, 'skills'), target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest('symlink creation unavailable')
            self.assertIn('Could not safely', h.assistant.chat('!skill init example'))
            self.assertEqual(os.listdir(outside), [])

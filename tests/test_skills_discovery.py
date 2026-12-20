"""Skills are inert, validated text, with safe terminal diagnostics."""
from __future__ import annotations
import os
import tempfile
import unittest
from ai.assistant_skills import discover_skills, display_text, MAX_SKILL_BYTES


def write_skill(base, name, text):
    folder = os.path.join(base, '.moon', 'skills', name)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, 'SKILL.md'), 'w', encoding='utf-8') as stream:
        stream.write(text)
    return folder


def body(name, extra=''):
    return '---\nname: ' + name + '\ndescription: useful instructions\n' + extra + '---\nRead this.\n'


class SkillDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = os.path.join(self.tmp.name, 'project')
        self.home = os.path.join(self.tmp.name, 'home')
        os.makedirs(self.project)
        os.makedirs(self.home)

    def test_project_shadows_global_and_metadata_is_parsed(self):
        write_skill(self.home, 'alpha', body('alpha'))
        write_skill(self.project, 'alpha', body('alpha', 'triggers: [test, review]\ntools:\n  - read_file\nmode: review\n'))
        skills, errors = discover_skills(self.project, self.home)
        self.assertEqual(errors, [])
        self.assertEqual(skills['alpha'].source, 'project')
        self.assertEqual(skills['alpha'].triggers, ('test', 'review'))
        self.assertEqual(skills['alpha'].tools, ('read_file',))
        self.assertEqual(skills['alpha'].mode, 'review')

    def test_invalid_project_copy_shadows_valid_global(self):
        write_skill(self.home, 'alpha', body('alpha'))
        write_skill(self.project, 'alpha', body('wrong'))
        skills, errors = discover_skills(self.project, self.home)
        self.assertNotIn('alpha', skills)
        self.assertEqual(len(errors), 1)
        self.assertIn('match folder', errors[0])

    def test_malformed_and_oversized_skipped(self):
        write_skill(self.project, 'bad', 'hello')
        write_skill(self.project, 'big', body('big') + 'x' * MAX_SKILL_BYTES)
        skills, errors = discover_skills(self.project, self.home)
        self.assertEqual(skills, {})
        self.assertEqual(len(errors), 2)
        self.assertTrue(any('frontmatter' in e for e in errors))
        self.assertTrue(any('32 KiB' in e for e in errors))

    def test_symlink_escape_is_rejected(self):
        source = write_skill(self.home, 'outside', body('outside'))
        root = os.path.join(self.project, '.moon', 'skills')
        os.makedirs(root)
        try:
            os.symlink(source, os.path.join(root, 'outside'), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('symlink creation unavailable')
        skills, errors = discover_skills(self.project, self.home)
        self.assertNotIn('outside', skills)
        self.assertIn('symlink', errors[0])

    def test_frontmatter_controls_are_rejected_without_affecting_valid_skills(self):
        write_skill(self.project, 'bad', body('bad').replace(
            'useful instructions', '\x1b[31mred\x1b[0m'))
        write_skill(self.project, 'good', body('good'))
        skills, errors = discover_skills(self.project, self.home)
        self.assertEqual(set(skills), {'good'})
        self.assertEqual(len(errors), 1)
        self.assertIn('control characters', errors[0])
        self.assertEqual(display_text(errors[0]), errors[0])
        self.assertNotIn('\x1b', errors[0])

    def test_body_controls_are_accepted_but_display_is_stripped(self):
        write_skill(self.project, 'alpha', body('alpha').replace(
            'Read this.', '\x1b[31mRead\x1b[0m this.\x1b]0;evil\x07'))
        skills, errors = discover_skills(self.project, self.home)
        self.assertEqual(errors, [])
        self.assertEqual(display_text(skills['alpha'].body.splitlines()[0]), 'Read this.')

    def test_duplicate_and_unsupported_frontmatter_rejected(self):
        write_skill(self.project, 'dup', body('dup', 'name: dup\n'))
        write_skill(self.project, 'badmode', body('badmode', 'mode: admin\n'))
        skills, errors = discover_skills(self.project, self.home)
        self.assertEqual(skills, {})
        self.assertEqual(len(errors), 2)

"""Keep the ready-to-copy skill examples valid with the runtime validator."""
from __future__ import annotations
import os
import shutil
import tempfile
import unittest
from ai.assistant_skills import discover_skills


class DocumentedSkillTests(unittest.TestCase):
    def test_examples_pass_the_runtime_validator(self):
        examples = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                                'docs', 'examples', 'skills')
        with tempfile.TemporaryDirectory() as project, tempfile.TemporaryDirectory() as home:
            target = os.path.join(project, '.moon', 'skills')
            os.makedirs(target)
            for name in ('web-app', 'python-cli'):
                shutil.copytree(os.path.join(examples, name), os.path.join(target, name))
            found, diagnostics = discover_skills(project, home)
            self.assertEqual(diagnostics, [])
            self.assertEqual(set(found), {'web-app', 'python-cli'})
            for skill in found.values():
                self.assertIsNone(skill.tools)
                self.assertTrue(skill.body.strip())

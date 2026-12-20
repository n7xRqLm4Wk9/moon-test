"""Skills commands require explicit selection and show a safe preview."""
from __future__ import annotations
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
import ai.assistant_skills as skills
from tests.fake_model import FakeModelHarness


def make_skill(root, name, body, metadata=''):
    directory = os.path.join(root, '.moon', 'skills', name)
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, 'SKILL.md'), 'w', encoding='utf-8') as file:
        file.write(f'---\nname: {name}\ndescription: Useful skill\n{metadata}---\n{body}')


class SkillCommandTests(unittest.TestCase):
    def test_preview_precedes_activation_and_strips_controls(self):
        with tempfile.TemporaryDirectory() as home, FakeModelHarness() as h:
            make_skill(h.workspace, 'safe', '\x1b[31mFirst\x1b[0m\n2\n3\n4\n5\n6\n')
            discover = skills.discover_skills
            output = io.StringIO()
            with patch.object(skills, 'discover_skills', side_effect=lambda project: discover(project, home)), \
                 redirect_stdout(output):
                self.assertIsNone(h.assistant._active_skill)
                result = h.assistant.chat('!skill use safe')
                self.assertIn('active', result)
                self.assertEqual(h.assistant._active_skill.name, 'safe')
                self.assertIn('(active)', h.assistant.chat('!skill list'))
                self.assertIn('off', h.assistant.chat('!skill off').lower())
                self.assertIsNone(h.assistant._active_skill)
            preview = output.getvalue()
            self.assertIn('safe', preview)
            self.assertIn('bytes', preview)
            self.assertIn('First\n', preview)
            self.assertIn('  5\n', preview)
            self.assertNotIn('  6\n', preview)
            self.assertNotIn('\x1b', preview)

    def test_selection_is_explicit_and_tools_not_activated_without_enforcement(self):
        with tempfile.TemporaryDirectory() as home, FakeModelHarness('hello') as h:
            make_skill(h.workspace, 'reviewer', 'Instructions\n', 'triggers: [review]\n')
            make_skill(h.workspace, 'limited', 'Instructions\n', 'tools: [read_file]\n')
            discover = skills.discover_skills
            with patch.object(skills, 'discover_skills', side_effect=lambda project: discover(project, home)):
                self.assertEqual(skills.skill_suggestions(h.assistant, 'please review this'), ['reviewer'])
                self.assertIsNone(h.assistant._active_skill)
                self.assertIn('not available', h.assistant.chat('!skill use limited'))
                self.assertIsNone(h.assistant._active_skill)
                self.assertIn('Invalid', h.assistant.chat('!skill use ../escape'))

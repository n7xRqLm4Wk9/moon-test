"""Unsupported skill tool metadata is clearly reported, never activated."""
from __future__ import annotations
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
import ai.assistant_skills as skills
from tests.fake_model import FakeModelHarness


def create(root, name, metadata):
    folder = os.path.join(root, '.moon', 'skills', name)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, 'SKILL.md'), 'w', encoding='utf-8') as file:
        file.write(f'---\nname: {name}\ndescription: Safe\n{metadata}---\nInstructions\n')


class UnsupportedSkillsTests(unittest.TestCase):
    def test_list_and_use_explain_skipped_tools_in_one_line(self):
        with tempfile.TemporaryDirectory() as home, FakeModelHarness() as h:
            create(h.workspace, 'limited', 'tools: [read_file]\ntriggers: [review]\n')
            create(h.workspace, 'normal', '')
            discover = skills.discover_skills
            with patch.object(skills, 'discover_skills', side_effect=lambda p: discover(p, home)), \
                 redirect_stdout(io.StringIO()):
                listing = h.assistant.chat('!skill list')
                result = h.assistant.chat('!skill use limited')
                suggestions = skills.skill_suggestions(h.assistant, 'please review')
            self.assertIn("skill 'limited' not loaded", listing)
            self.assertIn("'tools' field is not supported yet", listing)
            self.assertIn('normal — Safe', listing)
            self.assertEqual(len(result.splitlines()), 1)
            self.assertIn("'tools' field is not supported yet", result)
            self.assertEqual(skills.display_text(result), result)
            self.assertIsNone(h.assistant._active_skill)
            self.assertEqual(suggestions, [])

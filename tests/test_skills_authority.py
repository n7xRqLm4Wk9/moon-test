"""Skills do not change roles, permissions or command guards."""
from __future__ import annotations
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
import ai.assistant_skills as skills
from tests.fake_model import FakeModelHarness


def create(root, metadata, body):
    folder = os.path.join(root, '.moon', 'skills', 'example')
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, 'SKILL.md'), 'w', encoding='utf-8') as file:
        file.write(f'---\nname: example\ndescription: sample\n{metadata}---\n{body}\n')


class SkillAuthorityTests(unittest.TestCase):
    def test_skill_mode_is_advisory_and_cannot_grant_permissions(self):
        with tempfile.TemporaryDirectory() as home, FakeModelHarness(settings={'mode': 'review'}) as h:
            create(h.workspace, 'mode: build\n', 'Project style')
            a = h.assistant
            before = (a.mode, a.security_mode, a.config.autorun, a.config.tools_mode,
                      a.config.subagents, h.store.get_setting('mode'))
            discover = skills.discover_skills
            with patch.object(skills, 'discover_skills', side_effect=lambda p: discover(p, home)), \
                 redirect_stdout(io.StringIO()):
                result = a.chat('!skill use example')
                blocked = a._execute_tool({'name': 'run_cmd', 'arguments': {'cmd': 'echo test'}})
            after = (a.mode, a.security_mode, a.config.autorun, a.config.tools_mode,
                     a.config.subagents, h.store.get_setting('mode'))
            self.assertIn('active', result)
            self.assertEqual(before, after)
            self.assertEqual(a._active_role, 'review')
            self.assertIn('blocked', blocked)

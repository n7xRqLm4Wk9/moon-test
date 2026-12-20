"""Do not rerun or reconfirm commands already run in the current turn."""
from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import ai.assistant as assistant_module
from tests.fake_model import FakeModelHarness


def fenced(commands):
    return '```json\n' + json.dumps({'tool_calls': [
        {'tool': 'run_cmd', 'args': {'cmd': cmd}} for cmd in commands]}) + '\n```'


class SoftCommandRepeatTests(unittest.TestCase):
    def test_repeat_is_skipped_and_loop_continues(self):
        with FakeModelHarness(fenced(['echo   one', 'echo one']), 'finished',
                              settings={'mode': 'build'}) as h:
            a = h.assistant
            a.config.agentic = False
            with patch.object(a, '_protocol_for', return_value='json'), \
                 patch.object(a, '_record_protocol'), \
                 patch.object(assistant_module, 'confirm_cmd', return_value=True) as confirm, \
                 patch.object(a, '_shell', return_value='done') as shell, \
                 redirect_stdout(io.StringIO()):
                out = a.chat('please run the commands')
            self.assertEqual(confirm.call_count, 1)
            self.assertEqual(shell.call_count, 1)
            self.assertEqual(len(h.model.calls), 2)
            observation = h.model.calls[1]['messages'][-1]['content'].lower()
            self.assertIn('this exact command already ran this turn and was not run again', observation)
            self.assertIn('do something different or finish', observation)
            self.assertIn('finished', out)

    def test_same_command_is_allowed_in_different_turns(self):
        command = fenced(['echo one'])
        with FakeModelHarness(command, 'finished', command, 'finished',
                              settings={'mode': 'build'}) as h:
            a = h.assistant
            a.config.agentic = False
            with patch.object(a, '_protocol_for', return_value='json'), \
                 patch.object(a, '_record_protocol'), \
                 patch.object(assistant_module, 'confirm_cmd', return_value=True) as confirm, \
                 patch.object(a, '_shell', return_value='done') as shell, \
                 redirect_stdout(io.StringIO()):
                a.chat('please run the command')
                a.chat('please run the command again')
            self.assertEqual(confirm.call_count, 2)
            self.assertEqual(shell.call_count, 2)

    def test_declined_command_is_not_marked_as_run(self):
        with FakeModelHarness(fenced(['echo one', 'echo one']), 'finished',
                              settings={'mode': 'build'}) as h:
            a = h.assistant
            a.config.agentic = False
            with patch.object(a, '_protocol_for', return_value='json'), \
                 patch.object(a, '_record_protocol'), \
                 patch.object(assistant_module, 'confirm_cmd', return_value=False) as confirm, \
                 patch.object(a, '_shell') as shell, \
                 redirect_stdout(io.StringIO()):
                a.chat('please run the command')
            self.assertEqual(confirm.call_count, 2)
            shell.assert_not_called()

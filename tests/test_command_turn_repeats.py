"""Repeated command requests stop a turn, not subsequent turns."""
from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import ai.assistant as assistant_module
from ai.native_tools import json_calls_from
from ai.openrouter_client import NativeResult
from tests.fake_model import FakeModelHarness


def bare_json(commands):
    return json.dumps({'tool_calls': [
        {'tool': 'run_cmd', 'args': {'cmd': cmd}} for cmd in commands]})


def native_batch(commands):
    return NativeResult('', [{'id': f'call-{i}', 'name': 'run_cmd',
                              'arguments': {'cmd': cmd}}
                             for i, cmd in enumerate(commands)])


class CommandRepeatTests(unittest.TestCase):
    def test_nested_json_is_not_replayed(self):
        one = bare_json(['echo one'])
        self.assertEqual(len(json_calls_from(one)), 1)
        self.assertEqual(len(json_calls_from(one + '\n' + one)), 2)

    def test_repeated_commands_stop_before_confirmation_in_all_protocols(self):
        commands = ['echo    hello', 'echo hello']
        for protocol in ('tags', 'json', 'native'):
            with self.subTest(protocol=protocol):
                raw = bare_json(commands) if protocol == 'json' else ''.join(
                    f'<run_cmd>{cmd}</run_cmd>' for cmd in commands)
                with FakeModelHarness(raw, settings={'mode': 'build'}) as h:
                    a = h.assistant
                    a.config.agentic = False
                    with patch.object(a, '_protocol_for', return_value=protocol), \
                         patch.object(a, '_record_protocol'), \
                         patch.object(assistant_module, 'confirm_cmd', return_value=True) as confirm, \
                         patch.object(a, '_shell', return_value='done') as shell, \
                         patch.object(assistant_module, '_native_call_resilient',
                                      return_value=(native_batch(commands), None)), \
                         redirect_stdout(io.StringIO()):
                        out = a.chat('please run these commands')
                    self.assertEqual(confirm.call_count, 1)
                    self.assertEqual(shell.call_count, 1)
                    self.assertEqual(out, 'Same command repeated — stopped; nothing new was run.')

    def test_same_command_is_allowed_in_two_turns(self):
        command = bare_json(['echo one'])
        with FakeModelHarness(command, 'finished', command, 'finished',
                              settings={'mode': 'build'}) as h:
            a = h.assistant
            a.config.agentic = False
            with patch.object(a, '_protocol_for', return_value='json'), \
                 patch.object(a, '_record_protocol'), \
                 patch.object(assistant_module, 'confirm_cmd', return_value=True) as confirm, \
                 patch.object(a, '_shell', return_value='done') as shell, \
                 redirect_stdout(io.StringIO()):
                first = a.chat('please run the command')
                second = a.chat('please run the command again')
            self.assertNotIn('Same command repeated', first + second)
            self.assertEqual(confirm.call_count, 2)
            self.assertEqual(shell.call_count, 2)
            self.assertEqual(len(h.model.calls), 4)

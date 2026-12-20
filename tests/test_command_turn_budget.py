"""Model command budgets are shared by paths but isolated by user turn."""
from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import ai.assistant as assistant_module
from ai.openrouter_client import NativeResult
from tests.fake_model import FakeModelHarness


def json_batch(commands):
    # Fencing prevents the bare-object scanner from reading nested objects twice.
    return '```json\n' + json.dumps({'tool_calls': [
        {'tool': 'run_cmd', 'args': {'cmd': cmd}} for cmd in commands]}) + '\n```'


def native_batch(commands):
    return NativeResult('', [{'id': f'call-{i}', 'name': 'run_cmd',
                              'arguments': {'cmd': cmd}}
                             for i, cmd in enumerate(commands)])


class CommandTurnBudgetTests(unittest.TestCase):
    def test_each_protocol_stops_before_command_thirteen(self):
        commands = [f'echo {i}' for i in range(13)]
        for protocol in ('tags', 'json', 'native'):
            with self.subTest(protocol=protocol):
                raw = json_batch(commands) if protocol == 'json' else ''.join(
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
                    self.assertEqual(confirm.call_count, 12)
                    self.assertEqual(shell.call_count, 12)
                    self.assertIn('Command limit reached (12 per turn)', out)

    def test_two_consecutive_turns_each_get_a_full_budget(self):
        batch = json_batch([f'echo {i}' for i in range(13)])
        with FakeModelHarness(batch, batch, settings={'mode': 'build'}) as h:
            a = h.assistant
            a.config.agentic = False
            with patch.object(a, '_protocol_for', return_value='json'), \
                 patch.object(a, '_record_protocol'), \
                 patch.object(assistant_module, 'confirm_cmd', return_value=True) as confirm, \
                 patch.object(a, '_shell', return_value='done') as shell, \
                 redirect_stdout(io.StringIO()):
                first = a.chat('please run these commands')
                second = a.chat('please run these commands again')
            self.assertIn('Command limit reached', first)
            self.assertIn('Command limit reached', second)
            self.assertEqual(confirm.call_count, 24)
            self.assertEqual(shell.call_count, 24)

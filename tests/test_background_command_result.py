"""Background command observations are useful without waiting on child pipes."""
from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

import ai.assistant as assistant_module
from tests.fake_model import FakeModelHarness


class BackgroundCommandResultTests(unittest.TestCase):
    def test_fake_model_receives_background_observation(self):
        raw = '```json\n' + json.dumps({
            'tool': 'run_cmd', 'args': {'cmd': 'echo hello &'}}) + '\n```'
        with FakeModelHarness(raw, 'finished', settings={'mode': 'build'}) as h:
            a = h.assistant
            a.config.agentic = False
            original_shell = a._shell
            invocations = []

            def shell(cmd):
                with patch.object(assistant_module.subprocess, 'run',
                                  return_value=SimpleNamespace(returncode=0)) as run:
                    result = original_shell(cmd)
                    invocations.append(run.call_args)
                    return result

            with patch.object(a, '_protocol_for', return_value='json'), \
                 patch.object(a, '_record_protocol'), \
                 patch.object(assistant_module, 'confirm_cmd', return_value=True) as confirm, \
                 patch.object(a, '_shell', side_effect=shell), \
                 redirect_stdout(io.StringIO()):
                a.chat('please run the command')
            self.assertEqual(len(h.model.calls), 2)
            observation = h.model.calls[1]['messages'][-1]['content']
            self.assertIn('started in the background; no output expected', observation)
            self.assertIn('does not confirm', observation)
            self.assertEqual(confirm.call_count, 1)
            self.assertEqual(len(invocations), 1)
            self.assertEqual(invocations[0].kwargs['stdout'], assistant_module.subprocess.DEVNULL)
            self.assertEqual(invocations[0].kwargs['stderr'], assistant_module.subprocess.DEVNULL)

    def test_operator_detection_excludes_quotes_and_redirects(self):
        for command in ('echo "a & b"', 'echo a && echo b', 'echo a 2>&1', 'echo a # &'):
            with self.subTest(command=command):
                self.assertFalse(assistant_module._has_background_job(command))
        for command in ('echo a &', 'echo a & echo b', 'echo "&" &'):
            with self.subTest(command=command):
                self.assertTrue(assistant_module._has_background_job(command))

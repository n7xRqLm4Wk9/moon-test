"""The interactive doctor is read-only and never reveals secrets."""
from __future__ import annotations
import io
import json
import os
import tempfile
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

import ai.assistant as assistant_module
import ai.assistant_doctor as doctor
from tests.fake_model import FakeModelHarness


class DoctorTests(unittest.TestCase):
    def test_no_key_and_read_only_command(self):
        with FakeModelHarness() as h, \
             patch.dict(os.environ, {'OPENROUTER_API_KEY': ''}), \
             patch.object(assistant_module, 'get_active_model', return_value='openrouter/free'), \
             patch.object(assistant_module.checkpoint, 'consume', side_effect=AssertionError('checkpoint mutated')), \
             patch.object(assistant_module.checkpoint, 'clear', side_effect=AssertionError('checkpoint mutated')), \
             patch.object(doctor.urllib.request, 'urlopen', side_effect=urllib.error.URLError('offline')) as probe:
            before = set(os.listdir(h._state_dir))
            mode = h.assistant.mode
            result = h.assistant.chat('!doctor')
            self.assertEqual(set(os.listdir(h._state_dir)), before)
            self.assertEqual(h.assistant.mode, mode)
            self.assertIn('Python:', result)
            self.assertIn('API key: not set', result)
            self.assertIn('Model endpoint: unreachable', result)
            self.assertIn('Git:', result)
            self.assertIn('Config files:', result)
            self.assertEqual(probe.call_args.kwargs['timeout'], 3)
            self.assertEqual(probe.call_args.args[0].get_method(), 'HEAD')
            self.assertFalse(probe.call_args.args[0].has_header('Authorization'))
            self.assertEqual(h.model.calls, [])

    def test_key_body_and_url_never_appear_in_output(self):
        secret = 'sk-doctor-secret-abc'
        raw = 'Authorization: Bearer ' + secret + ' https://example.invalid/?key=' + secret
        with FakeModelHarness() as h, \
             patch.dict(os.environ, {'OPENROUTER_API_KEY': secret}), \
             patch.object(assistant_module, 'get_active_model', return_value='openrouter/free'), \
             patch.object(doctor.urllib.request, 'urlopen', side_effect=urllib.error.URLError(raw)):
            config = os.path.join(h._state_dir, 'config')
            os.makedirs(config, exist_ok=True)
            with open(os.path.join(config, 'plugins.json'), 'w', encoding='utf-8') as file:
                file.write(raw)
            with open(os.path.join(config, 'api_key.env'), 'w', encoding='utf-8') as file:
                file.write('OPENROUTER_API_KEY="' + secret + '"\n')
            result = h.assistant.chat('!doctor')
            self.assertIn('API key: set', result)
            self.assertIn('plugins.json: invalid', result)
            self.assertNotIn(secret, result)
            self.assertNotIn('Authorization', result)
            self.assertNotIn('example.invalid', result)

    def test_http_error_is_reachable_without_claiming_model_availability(self):
        err = urllib.error.HTTPError('https://test.invalid', 401, 'secret', {}, io.BytesIO(b'secret'))
        with patch.object(doctor.urllib.request, 'urlopen', side_effect=err):
            status = doctor._endpoint_status('https://test.invalid/v1')
        self.assertIn('reachable', status)
        self.assertIn('not verified', status)
        self.assertNotIn('secret', status)

    def test_unsafe_endpoint_query_is_not_requested(self):
        with patch.object(doctor.urllib.request, 'urlopen') as probe:
            result = doctor._endpoint_status('https://test.invalid/v1?key=secret')
        probe.assert_not_called()
        self.assertNotIn('secret', result)

    def test_missing_optional_files_do_not_create_config_directory(self):
        with tempfile.TemporaryDirectory() as home, \
             patch.dict(os.environ, {'MOON_HOME': home, 'OPENROUTER_API_KEY': ''}), \
             patch.object(doctor.urllib.request, 'urlopen', side_effect=TimeoutError()):
            report = doctor.doctor_report('openrouter/free')
            self.assertIn('not present', report)
            self.assertFalse(os.path.exists(os.path.join(home, 'config')))

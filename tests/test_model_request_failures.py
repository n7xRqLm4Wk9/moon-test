"""Bounded, credential-safe model request failures."""
from __future__ import annotations

import io
import os
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest.mock import patch

from ai import openrouter_client as client


class RequestFailureTests(unittest.TestCase):
    def test_rate_limit_has_bounded_wait_and_no_final_sleep(self):
        output = io.StringIO()
        def limit(req, **kwargs):
            raise urllib.error.HTTPError(req.full_url, 429, 'secret', {}, io.BytesIO(b'api-key-secret'))
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': 'api-key-secret'}), \
             patch.object(client.urllib.request, 'urlopen', side_effect=limit) as request, \
             patch.object(client.time, 'sleep') as sleep, redirect_stdout(output):
            with self.assertRaises(client.RateLimitError) as exc:
                client.call_openrouter([], 'test/model:free', retries=100)
        self.assertEqual(request.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4])
        self.assertEqual(len(output.getvalue().splitlines()), 2)
        self.assertNotIn('api-key-secret', output.getvalue() + str(exc.exception))

    def test_unparseable_and_error_responses_do_not_echo_secrets(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'not-json api-key-secret'
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': 'api-key-secret'}), \
             patch.object(client.urllib.request, 'urlopen', return_value=Response()):
            with self.assertRaises(client.ModelResponseError) as exc:
                client.call_openrouter([], 'test/model:free', retries=1)
        self.assertNotIn('api-key-secret', str(exc.exception))
        def server_error(req, **kwargs):
            raise urllib.error.HTTPError(req.full_url, 500, 'error', {}, io.BytesIO(b'api-key-secret'))
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': 'api-key-secret'}), \
             patch.object(client.urllib.request, 'urlopen', side_effect=server_error):
            with self.assertRaises(client.ModelRequestError) as exc:
                client.call_openrouter([], 'test/model:free', retries=1)
        self.assertNotIn('api-key-secret', str(exc.exception))

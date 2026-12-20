"""Provider failure diagnostics never echo credentials or upstream bodies."""
from __future__ import annotations

import io
import os
import traceback
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest.mock import patch

from ai import openrouter_client as client


SECRET = 'sk-secret-example-123'
RAW = 'Authorization: Bearer ' + SECRET + ' https://example.invalid/?key=' + SECRET + ' upstream-private-body'


class SanitizedFailureTests(unittest.TestCase):
    def assert_sanitized(self, text):
        for private in (SECRET, 'Authorization:', 'Bearer ', 'key=', 'upstream-private-body'):
            self.assertNotIn(private, text)

    def test_classification_uses_original_body_without_exposing_it(self):
        for code, native, expected in (
            (400, True, client.ToolsUnsupported),
            (429, False, client.RateLimitError),
            (401, False, PermissionError),
            (404, False, client.ModelUnavailableError),
            (502, False, client.ModelUnavailableError),
        ):
            with self.subTest(code=code):
                err = urllib.error.HTTPError('https://example.invalid/?key=' + SECRET,
                                             code, RAW, {}, None)
                # No argument is accepted: classification must use read() as before.
                err.read = lambda: ('tools unsupported ' + RAW).encode()
                output = io.StringIO()
                with patch.dict(os.environ, {'OPENROUTER_API_KEY': SECRET}), \
                     patch.object(client.urllib.request, 'urlopen', side_effect=err), \
                     redirect_stdout(output):
                    with self.assertRaises(expected) as exc:
                        client.call_openrouter([], 'test/model:free', retries=1, native=native)
                shown = output.getvalue() + ''.join(traceback.format_exception(
                    type(exc.exception), exc.exception, exc.exception.__traceback__))
                self.assert_sanitized(shown)

    def test_local_and_opencode_errors_hide_private_url_key_and_headers(self):
        url = 'http://user:' + SECRET + '@example.invalid/?key=' + SECRET
        with patch('ai.local_models.local_chat_url', return_value=url), \
             patch.object(client.urllib.request, 'urlopen', side_effect=urllib.error.URLError(RAW)):
            with self.assertRaises(ConnectionError) as exc:
                client.call_openrouter([], 'ollama/test', retries=1)
        self.assertIn('ollama serve', str(exc.exception))
        self.assert_sanitized(''.join(traceback.format_exception(
            type(exc.exception), exc.exception, exc.exception.__traceback__)))

        def forbidden(req, **kwargs):
            return_error = urllib.error.HTTPError(req.full_url, 403, RAW, {}, io.BytesIO(RAW.encode()))
            raise return_error
        with patch.dict(client.KEYS, {'opencode': lambda: SECRET}), \
             patch.object(client.opencode_client, 'active_root', return_value='https://example.invalid'), \
             patch.object(client.urllib.request, 'urlopen', side_effect=forbidden):
            with self.assertRaises(PermissionError) as exc:
                client.call_openrouter([], 'opencode/' + SECRET + '-free', retries=1)
        self.assert_sanitized(''.join(traceback.format_exception(
            type(exc.exception), exc.exception, exc.exception.__traceback__)))
        self.assertIn('reserved for the OpenCode client', str(exc.exception))

    def test_catalog_and_connection_diagnostics_hide_upstream_details(self):
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': SECRET}), \
             patch.object(client.urllib.request, 'urlopen', side_effect=urllib.error.URLError(RAW)):
            ok, diagnostic = client.test_connection()
            self.assertFalse(ok)
            self.assert_sanitized(diagnostic)
            for action in (client.search_models, client.fetch_full_catalog):
                with self.assertRaises(ConnectionError) as exc:
                    action()
                self.assert_sanitized(''.join(traceback.format_exception(
                    type(exc.exception), exc.exception, exc.exception.__traceback__)))

    def test_connection_test_unknown_exception_is_summarized(self):
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': SECRET}), \
             patch.object(client.urllib.request, 'urlopen', side_effect=RuntimeError(RAW)):
            ok, diagnostic = client.test_connection()
        self.assertFalse(ok)
        self.assert_sanitized(diagnostic)

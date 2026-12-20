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


class FakeFailureModel:
    """Adapt the shared deterministic fake model to the client call contract."""
    def __init__(self, *outputs):
        from tests.fake_model import FakeModel
        self.fake = FakeModel(*outputs)

    def __call__(self, messages, model=None, **kwargs):
        value, _ = self.fake(messages, model=model, **kwargs)
        if isinstance(value, BaseException):
            raise value
        return value


class FreeFallbackTests(unittest.TestCase):
    def setUp(self):
        from ai import router
        self.router = router
        self.models = {
            str(i): {'id': 'test/model%d:free' % i, 'label': 'Model %d' % i,
                     'tags': ['free']}
            for i in range(5)
        }
        self.candidates = [(key, value['label'], value['tags'])
                           for key, value in self.models.items()]

    def test_each_failure_switches_once_without_leaking_exception(self):
        cases = [
            (client.RateLimitError('secret-key'), 'rate-limited'),
            (client.ModelRequestError('secret-key'), 'request failed'),
            (TimeoutError('secret-key'), 'timed out'),
            (client.ModelUnavailableError('secret-key'), 'unavailable'),
            (client.ModelResponseError('secret-key'), 'unparseable'),
            ('', 'unparseable'),
        ]
        for error, text in cases:
            with self.subTest(error=error):
                fake = FakeFailureModel(error, 'answer')
                out = io.StringIO()
                with patch.object(self.router, 'MODELS', self.models), \
                     patch.object(self.router, 'find_free_models', return_value=self.candidates), \
                     patch.object(self.router, 'set_model') as select, \
                     patch.object(client, 'call_openrouter', fake), redirect_stdout(out):
                    answer, note = self.router.call_resilient([], 'test/model0:free')
                self.assertEqual(answer, 'answer')
                self.assertEqual(len(fake.fake.calls), 2)
                self.assertIn(text, out.getvalue())
                self.assertIn('switching to test/model1:free', out.getvalue())
                self.assertEqual(len(out.getvalue().splitlines()), 1)
                self.assertNotIn('secret-key', out.getvalue() + note)
                select.assert_called_once_with('1')

    def test_all_fallbacks_fail_reports_advice_and_limit(self):
        fake = FakeFailureModel(*[client.ModelUnavailableError('secret-key') for _ in range(6)])
        out = io.StringIO()
        with patch.object(self.router, 'MODELS', self.models), \
             patch.object(self.router, 'find_free_models', return_value=self.candidates), \
             patch.object(self.router, 'set_model') as select, \
             patch.object(client, 'call_openrouter', fake), redirect_stdout(out):
            with self.assertRaises(self.router.FreeModelsExhausted) as exc:
                self.router.call_resilient([], 'test/model0:free')
        self.assertEqual(len(fake.fake.calls), 1 + self.router.MAX_FREE_FALLBACKS)
        self.assertEqual(len(out.getvalue().splitlines()), self.router.MAX_FREE_FALLBACKS)
        self.assertIn('limit', str(exc.exception))
        self.assertIn('try again later', str(exc.exception))
        self.assertIn('!model', str(exc.exception))
        self.assertIn('API key', str(exc.exception))
        self.assertNotIn('secret-key', out.getvalue() + str(exc.exception))
        select.assert_not_called()

    def test_auth_and_interrupted_stream_do_not_fallback(self):
        for error in (PermissionError('denied'), client.StreamInterrupted('partial')):
            with self.subTest(error=error):
                fake = FakeFailureModel(error, 'answer')
                with patch.object(client, 'call_openrouter', fake), \
                     patch.object(self.router, 'find_free_models', side_effect=AssertionError('no fallback')):
                    with self.assertRaises(type(error)):
                        self.router.call_resilient([], 'test/model0:free')
                self.assertEqual(len(fake.fake.calls), 1)

    def test_candidate_exhaustion_advice_reaches_cli(self):
        import main
        fake = FakeFailureModel(client.ModelRequestError('secret'),
                                client.ModelUnavailableError('secret'))
        with patch.object(self.router, 'MODELS', self.models), \
             patch.object(self.router, 'find_free_models', return_value=self.candidates[:2]), \
             patch.object(client, 'call_openrouter', fake), redirect_stdout(io.StringIO()):
            with self.assertRaises(self.router.FreeModelsExhausted) as exc:
                self.router.call_resilient([], 'test/model0:free')
        message = main.explain_error(exc.exception)
        self.assertIn('all free-model fallbacks failed', message)
        self.assertIn('try again later', message)
        self.assertIn('!model', message)
        self.assertIn('API key', message)
        self.assertNotIn('secret', message)

    def test_json_tool_path_does_not_retry_exhausted_fallbacks(self):
        import ai.assistant as assistant_module
        from tests.fake_model import FakeModelHarness
        failure = self.router.FreeModelsExhausted('all free models failed')
        with FakeModelHarness('unused') as harness, \
             patch.object(assistant_module, 'call_resilient', side_effect=failure) as call:
            with self.assertRaises(self.router.FreeModelsExhausted):
                harness.assistant._json_tool_loop([], 100, 'test/model:free')
            self.assertEqual(call.call_count, 1)

    def test_native_initial_failure_switches_using_assistant_patch_target(self):
        from unittest.mock import Mock
        import ai.assistant as assistant_module
        from tests.fake_model import FakeModelHarness
        with FakeModelHarness() as harness:
            harness.assistant.thinking = Mock()
            output = io.StringIO()
            with patch.object(self.router, 'MODELS', self.models), \
                 patch.object(self.router, 'find_free_models', return_value=self.candidates), \
                 patch.object(self.router, 'set_model') as select, \
                 patch.object(assistant_module, 'get_active_model', return_value='test/model1:free'), \
                 patch.object(assistant_module, 'call_openrouter', side_effect=[
                     client.ModelUnavailableError('secret'), client.NativeResult('done', [])]) as call, \
                 redirect_stdout(output):
                answer = harness.assistant._native_tool_loop([], 100, 'test/model0:free')
            self.assertEqual(answer, 'done')
            self.assertEqual(call.call_count, 2)
            self.assertTrue(all(c.kwargs['native'] for c in call.call_args_list))
            select.assert_called_once_with('1')
            self.assertIn('switching to test/model1:free', output.getvalue())
            self.assertNotIn('secret', output.getvalue())

    def test_native_error_after_tool_actions_does_not_replay(self):
        from unittest.mock import Mock
        import ai.assistant as assistant_module
        from tests.fake_model import FakeModelHarness
        first = client.NativeResult('', [{'name': 'read_file', 'id': 'c', 'arguments': '{}'}])
        with FakeModelHarness() as harness:
            harness.assistant.thinking = Mock()
            harness.assistant._execute_tool = Mock(return_value='ok')
            with patch.object(assistant_module, 'call_openrouter', side_effect=[
                    first, client.ModelRequestError('private response')]) as call:
                with self.assertRaises(self.router.FreeModelsExhausted) as exc:
                    harness.assistant._native_tool_loop([], 100, 'test/model0:free')
            self.assertEqual(call.call_count, 2)
            harness.assistant._execute_tool.assert_called_once()
            self.assertIn('giving up', str(exc.exception))
            self.assertNotIn('private response', str(exc.exception))

    def test_fusion_planner_reports_each_failure_and_final_advice(self):
        import ai.fusion as fusion
        agent = fusion.Fusion()
        output = io.StringIO()
        fake = FakeFailureModel(client.ModelUnavailableError('api-key-secret'),
                                'invalid plan', client.RateLimitError('api-key-secret'),
                                client.ModelRequestError('api-key-secret'))
        with patch.object(fusion, 'call_openrouter', fake), redirect_stdout(output):
            with self.assertRaises(fusion.FusionError) as exc:
                agent.plan('build', '')
        self.assertEqual(len(fake.fake.calls), 4)
        self.assertEqual(len(output.getvalue().splitlines()), 3)
        self.assertIn('unavailable', output.getvalue())
        self.assertIn('unparseable', output.getvalue())
        self.assertIn('rate-limited', output.getvalue())
        self.assertIn('all planner attempts failed', str(exc.exception))
        self.assertIn('try again later', str(exc.exception))
        self.assertNotIn('api-key-secret', output.getvalue() + str(exc.exception))

    def test_fusion_executor_stops_after_fallback_exhaustion(self):
        import ai.fusion as fusion
        agent = fusion.Fusion()
        failure = self.router.FreeModelsExhausted('all free models failed')
        with patch.object(fusion, 'call_resilient', side_effect=failure) as call:
            with self.assertRaises(self.router.FreeModelsExhausted):
                agent.execute([{'file': 'a', 'goal': 'a'}, {'file': 'b', 'goal': 'b'}], '')
        self.assertEqual(call.call_count, 1)

    def test_fusion_partial_and_verify_errors_do_not_include_raw_exception(self):
        import ai.fusion as fusion
        agent = fusion.Fusion()
        secret = 'api-key-secret Authorization: Bearer api-key-secret'
        with patch.object(fusion, 'call_resilient', side_effect=[RuntimeError(secret), ('done', None)]), \
             redirect_stdout(io.StringIO()) as output:
            result = agent.execute([{'file': 'a', 'goal': 'a'}, {'file': 'b', 'goal': 'b'}], '')
        self.assertNotIn(secret, result + output.getvalue())
        self.assertIn('continuing with the next subtask', output.getvalue())
        with patch.object(fusion, 'call_openrouter', side_effect=RuntimeError(secret)):
            ok, note = agent._verify('request', [], '')
        self.assertTrue(ok)
        self.assertNotIn(secret, note)

    def test_model_errors_never_echo_keys_headers_urls_or_upstream_body(self):
        from contextlib import redirect_stdout
        secret = 'secret-api-value'
        raw = 'Authorization: Bearer ' + secret + ' raw-provider-body'
        def http_error(req, **kwargs):
            raise urllib.error.HTTPError(req.full_url, 403, raw, {}, io.BytesIO(raw.encode()))
        with patch.dict(client.KEYS, {'opencode': lambda: secret}), \
             patch.object(client.opencode_client, 'active_root', return_value='https://example.invalid'), \
             patch.object(client.urllib.request, 'urlopen', side_effect=http_error):
            with self.assertRaises(PermissionError) as exc:
                client.call_openrouter([], 'opencode/' + secret + '-free', retries=1)
        message = str(exc.exception)
        self.assertIn('403', message)
        self.assertNotIn(secret, message)
        self.assertNotIn('Authorization', message)
        self.assertNotIn('raw-provider-body', message)

        private_url = 'http://user:' + secret + '@example.invalid/v1/chat/completions'
        with patch('ai.local_models.local_chat_url', return_value=private_url), \
             patch.object(client.urllib.request, 'urlopen', side_effect=urllib.error.URLError(raw)):
            with self.assertRaises(ConnectionError) as exc:
                client.call_openrouter([], 'ollama/llama', retries=1)
        self.assertIn('ollama serve', str(exc.exception))
        self.assertNotIn(secret, str(exc.exception))
        self.assertNotIn('Authorization', str(exc.exception))

        with patch.dict(os.environ, {'OPENROUTER_API_KEY': secret}), \
             patch.object(client.urllib.request, 'urlopen', side_effect=urllib.error.URLError(raw)):
            ok, summary = client.test_connection()
            self.assertFalse(ok)
            with self.assertRaises(ConnectionError) as exc:
                client.search_models('test')
        self.assertNotIn(secret, summary + str(exc.exception))
        self.assertNotIn('Authorization', summary + str(exc.exception))

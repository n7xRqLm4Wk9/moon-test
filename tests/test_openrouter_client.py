"""Regression tests for the provider-specific request bodies."""
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ai.openrouter_client import (StreamInterrupted, _request_timeout,  # noqa: E402
                                  call_openrouter, reply_meta)


def _stream_line(text):
    return ("data: " + json.dumps({"choices": [{"delta": {"content": text}}]}) + "\n").encode()


class _StreamResponse:
    def __init__(self, lines):
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def __iter__(self):
        return iter(self._lines)


class _FakeResponse:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._payload


class TestAnthropicRequest(unittest.TestCase):
    def test_system_prompt_is_a_top_level_field(self):
        messages = [
            {"role": "system", "content": "You are Moon."},
            {"role": "user", "content": "hello"},
        ]
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            captured["headers"] = req.headers
            return _FakeResponse({"content": [{"type": "text", "text": "hi"}]})

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-test"}), \
             patch("ai.openrouter_client.urllib.request.urlopen", fake_urlopen):
            out = call_openrouter(messages, "claude-3-5-haiku-20241022", retries=1)

        body = captured["body"]
        self.assertEqual(out, "hi")
        self.assertTrue(body["system"][0]["text"].endswith("You are Moon."))
        self.assertIn("Instruction hierarchy", body["system"][0]["text"])
        self.assertEqual(body["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertEqual(body["messages"], [{"role": "user", "content": "hello"}])
        self.assertNotIn("Authorization", captured["headers"])
        self.assertEqual(captured["headers"]["X-api-key"], "sk-ant-test")
        # The caller's list is reused for retries — it must not be mutated.
        self.assertEqual(messages[0], {"role": "system", "content": "You are Moon."})

    def test_openrouter_keeps_system_in_messages(self):
        messages = [
            {"role": "system", "content": "You are Moon."},
            {"role": "user", "content": "hello"},
        ]
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResponse({"choices": [{"message": {"content": "hi"}}]})

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test"}), \
             patch("ai.openrouter_client.urllib.request.urlopen", fake_urlopen):
            call_openrouter(messages, "z-ai/glm-4.5-air:free", retries=1)

        self.assertNotIn("system", captured["body"])
        self.assertIn("Instruction hierarchy", captured["body"]["messages"][0]["content"])
        self.assertEqual(captured["body"]["messages"][1:], messages[1:])


class TestTimeoutAndStreaming(unittest.TestCase):
    def test_timeout_is_read_at_call_time(self):
        with patch.dict(os.environ, {"MOON_TIMEOUT": "900"}):
            self.assertEqual(_request_timeout(), 900)
        with patch.dict(os.environ, {"MOON_TIMEOUT": "oops"}):
            self.assertEqual(_request_timeout(), 600)

    def test_timeout_error_becomes_a_friendly_connection_error(self):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["timeout"] = timeout
            raise TimeoutError("too slow")

        with patch.dict(os.environ, {"MOON_TIMEOUT": "900", "OPENROUTER_API_KEY": "sk-or-x"}), \
             patch("ai.openrouter_client.urllib.request.urlopen", fake_urlopen):
            with self.assertRaises(ConnectionError) as ctx:
                call_openrouter([{"role": "user", "content": "hi"}],
                                "z-ai/glm-4.5-air:free", retries=1)
        self.assertEqual(captured["timeout"], 900)
        self.assertIn("900s", str(ctx.exception))

    def test_sse_chunks_are_streamed_to_the_callback(self):
        seen = []
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _StreamResponse([_stream_line("Hel"), _stream_line("lo"),
                                    b"data: [DONE]\n"])

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-x"}), \
             patch("ai.openrouter_client.urllib.request.urlopen", fake_urlopen):
            out = call_openrouter([{"role": "user", "content": "hi"}],
                                  "z-ai/glm-4.5-air:free", retries=1,
                                  on_chunk=seen.append)
        self.assertEqual(out, "Hello")
        self.assertEqual(seen, ["Hel", "lo"])
        self.assertTrue(captured["body"]["stream"])

    def test_raw_receipt_records_finish_reason_and_usage(self):
        import tempfile
        payload = {"choices": [{"message": {"content": "hi"},
                                "finish_reason": "length"}],
                   "usage": {"prompt_tokens": 4, "completion_tokens": 2}}
        with tempfile.TemporaryDirectory() as d, \
             patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-x",
                                     "MOON_RAW_LOG_DIR": d}), \
             patch("ai.openrouter_client.urllib.request.urlopen",
                   lambda req, timeout=None: _FakeResponse(payload)):
            out = call_openrouter([{"role": "user", "content": "hi"}],
                                  "z-ai/glm-4.5-air:free", retries=1)
            meta = reply_meta()
            files = [os.path.join(d, f) for f in os.listdir(d)]
        self.assertEqual(out, "hi")
        self.assertEqual(meta["finish_reason"], "length")
        self.assertEqual(meta["usage"]["completion_tokens"], 2)
        self.assertEqual(len(files), 1)

    def test_ctrl_c_keeps_partial_output(self):
        class Interrupting:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def __iter__(self):
                yield _stream_line("half reply")
                raise KeyboardInterrupt()

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-x"}), \
             patch("ai.openrouter_client.urllib.request.urlopen",
                   lambda req, timeout=None: Interrupting()):
            with self.assertRaises(StreamInterrupted) as ctx:
                call_openrouter([{"role": "user", "content": "hi"}],
                                "z-ai/glm-4.5-air:free", retries=1,
                                on_chunk=lambda x: None)
        self.assertIn("half reply", ctx.exception.partial)
        self.assertIn("interrupted", ctx.exception.partial)


if __name__ == "__main__":
    unittest.main()

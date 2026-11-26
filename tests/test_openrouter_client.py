"""Regression tests for the provider-specific request bodies."""
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ai.openrouter_client import call_openrouter  # noqa: E402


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
        self.assertEqual(body["system"], "You are Moon.")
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
        self.assertEqual(captured["body"]["messages"], messages)


if __name__ == "__main__":
    unittest.main()

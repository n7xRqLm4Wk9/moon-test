"""Local models (Ollama) — discovery, selection, request wiring, cost.

No network: every HTTP call is mocked. The contract that matters:
  - discovery never hangs the REPL (4s timeout, friendly error)
  - l1..lN keys select through the normal path
  - the request hits the local /v1 endpoint with the bare model name,
    no Authorization header requirement, no tools/reasoning params
  - local spend does not register against the cost tracker
"""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.local_models as lm  # noqa: E402
import ai.openrouter_client as client  # noqa: E402
import ai.router as router  # noqa: E402
from core.cost_tracker import CostTracker  # noqa: E402

TAGS_REPLY = json.dumps({
    "models": [
        {"name": "llama3.2:latest", "size": 2_000_000_000,
         "modified_at": "2026-11-20T10:00:00Z"},
        {"name": "qwen2.5-coder:7b", "size": 4_700_000_000,
         "modified_at": "2026-11-10T10:00:00Z"},
    ]
}).encode()


def _mock_response(body: bytes):
    resp = MagicMock()
    resp.read.return_value = body
    resp.__enter__ = lambda s: s
    resp.__exit__ = MagicMock(return_value=False)
    return resp


class DiscoveryTests(unittest.TestCase):
    def test_list_local_models_parses_tags(self):
        with patch("urllib.request.urlopen", return_value=_mock_response(TAGS_REPLY)):
            models = lm.list_local_models()
        self.assertEqual([m["name"] for m in models],
                         ["llama3.2:latest", "qwen2.5-coder:7b"])
        self.assertEqual(models[0]["size"], 2_000_000_000)

    def test_list_local_models_down_raises_friendly(self):
        with patch("urllib.request.urlopen",
                   side_effect=urllib.error.URLError("Connection refused")):
            with self.assertRaises(ConnectionError) as ctx:
                lm.list_local_models()
        self.assertIn("MOON_OLLAMA_URL", str(ctx.exception))

    def test_list_local_models_bad_json_raises_friendly(self):
        with patch("urllib.request.urlopen",
                   return_value=_mock_response(b"<html>not ollama</html>")):
            with self.assertRaises(ConnectionError) as ctx:
                lm.list_local_models()
        self.assertIn("did not answer", str(ctx.exception))

    def test_base_url_strips_v1_suffix(self):
        with patch.dict(os.environ, {"MOON_OLLAMA_URL": "http://192.168.1.10:11434/v1"}):
            self.assertEqual(lm.local_base(), "http://192.168.1.10:11434")
            self.assertEqual(lm.local_chat_url(),
                             "http://192.168.1.10:11434/v1/chat/completions")
        with patch.dict(os.environ, {"MOON_OLLAMA_URL": "http://box:11434/"}):
            self.assertEqual(lm.local_chat_url(),
                             "http://box:11434/v1/chat/completions")


class SelectionTests(unittest.TestCase):
    def setUp(self):
        router._local_results.clear()
        self._saved = (router._active_model_id, router._active_model_label,
                       router._active_model_tags)

    def tearDown(self):
        router._local_results.clear()
        (router._active_model_id, router._active_model_label,
         router._active_model_tags) = self._saved

    def test_register_and_select(self):
        router.register_local_models([
            {"name": "llama3.2:latest", "size": 0, "modified_at": ""},
            {"name": "qwen2.5-coder:7b", "size": 0, "modified_at": ""},
        ])
        label = router.set_model("l2")
        self.assertEqual(router.get_active_model(), "ollama/qwen2.5-coder:7b")
        self.assertIn("local", label.lower())

    def test_local_keys_do_not_persist_default(self):
        # set_default_model must not write volatile lN keys to disk
        router.register_local_models([{"name": "m:1", "size": 0, "modified_at": ""}])
        with patch("builtins.open", side_effect=AssertionError("must not write")):
            label = router.set_default_model("l1")
        self.assertIsNotNone(label)


class RequestWiringTests(unittest.TestCase):
    def _call(self, model="ollama/llama3.2:latest"):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["headers"] = dict(req.header_items())
            captured["body"] = json.loads(req.data.decode())
            body = json.dumps({"choices": [{"message": {"content": "hi"},
                                            "finish_reason": "stop"}],
                               "usage": {}}).encode()
            return _mock_response(body)

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            out = client.call_openrouter([{"role": "user", "content": "hello"}],
                                         model, max_tokens=10)
        return out, captured

    def test_ollama_request_shape(self):
        out, cap = self._call()
        self.assertEqual(out, "hi")
        self.assertTrue(cap["url"].endswith("/v1/chat/completions"))
        self.assertEqual(cap["body"]["model"], "llama3.2:latest")     # prefix stripped
        self.assertNotIn("tools", cap["body"])                        # tag/json protocol, no tools
        self.assertNotIn("reasoning", cap["body"])
        self.assertIn("localhost:11434", cap["url"])

    def test_ollama_failure_is_friendly(self):
        with patch("urllib.request.urlopen",
                   side_effect=urllib.error.URLError("refused")):
            with self.assertRaises(ConnectionError) as ctx:
                client.call_openrouter([{"role": "user", "content": "hi"}],
                                       "ollama/llama3.2:latest", retries=1)
        self.assertIn("ollama serve", str(ctx.exception))


class CostTests(unittest.TestCase):
    def test_local_models_cost_nothing(self):
        tracker = CostTracker()
        tracker.set_model("ollama/llama3.2:latest")
        tracker.track([{"role": "user", "content": "x " * 400}], "y " * 400)
        self.assertEqual(tracker.total_cost, 0.0)


if __name__ == "__main__":
    unittest.main()


class CommandTests(unittest.TestCase):
    def test_model_local_lists_and_registers(self):
        import types
        import ai.assistant as assistant_module
        stub = assistant_module.Assistant.__new__(assistant_module.Assistant)
        fake = [{"name": "llama3.2:latest", "size": 2_000_000_000,
                 "modified_at": "2026-11-20T10:00:00Z"}]
        router._local_results.clear()
        with patch("ai.local_models.list_local_models", return_value=fake):
            out = stub._local_models_cmd()
        self.assertIn("llama3.2:latest", out)
        self.assertIn("!model l1", out)
        router._local_results.clear()

    def test_model_local_down_is_friendly(self):
        import ai.assistant as assistant_module
        stub = assistant_module.Assistant.__new__(assistant_module.Assistant)
        with patch("ai.local_models.list_local_models",
                   side_effect=ConnectionError("no local model server at http://localhost:11434")):
            out = stub._local_models_cmd()
        self.assertIn("11434", out)

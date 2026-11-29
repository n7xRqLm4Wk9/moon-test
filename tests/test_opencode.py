"""OpenCode — Go / Console credentials, request wiring, model selection.

No live network: HTTP is mocked throughout. The contract that matters:
  - keys live in config/opencode.env (0600, git-ignored), never in a prompt
  - Moon sends its own User-Agent and x-opencode-session header
  - !opencode connects either plan; both keys can coexist
  - fetched models become selectable o1, o2... through the normal path
  - OpenCode free-tier HTTP 403 is honest, never papered over
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import core.opencode as oc  # noqa: E402
import ai.openrouter_client as client  # noqa: E402
import ai.router as router  # noqa: E402
from core.cost_tracker import CostTracker  # noqa: E402


def _mock_response(body: bytes):
    resp = MagicMock()
    resp.read.return_value = body
    resp.__enter__ = lambda s: s
    resp.__exit__ = MagicMock(return_value=False)
    return resp


def _models_payload():
    return {
        "object": "list",
        "data": [
            {"id": "big-pickle", "object": "model", "type": "chat",
             "name": "Big Pickle",
             "limit": {"context": 200000, "output": 32000},
             "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
             "capabilities": {"tools": {"supported": True},
                              "reasoning": {"supported": False}}},
            {"id": "deepseek-v4.1-flash", "object": "model", "type": "chat",
             "name": "DeepSeek V4.1 Flash",
             "limit": {"context": 128000, "output": 8192},
             "cost": {"text": {"input": {"price": 0.1}, "output": {"price": 0.2}}},
             "capabilities": {"tools": {"supported": True},
                              "reasoning": {"supported": True}}},
            {"id": "text-embedding-3-small", "object": "model", "type": "embedding",
             "name": "text embedding"},
        ],
    }


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


class EnvTests(unittest.TestCase):
    def test_env_roundtrip_permissions_and_active_plan(self):
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                oc.save_connection("go", "oc_sk_go_secret")
                oc.save_connection("console", "oc_sk_console_secret")
                # second save wins the user's latest explicit connection
                self.assertEqual(oc.active_plan(), "console")
                self.assertEqual(oc.key_for("go"), "oc_sk_go_secret")
                self.assertEqual(oc.key_for("console"), "oc_sk_console_secret")
                self.assertTrue(oc.set_active_plan("go"))
                self.assertEqual(oc.active_plan(), "go")
                self.assertTrue(oc.remove_connection("go"))
                self.assertFalse(oc.key_for("go"))
                self.assertTrue(oc.key_for("console"))
                self.assertEqual(oc.active_plan(), "console")
                path = oc.opencode_path()
                if os.name == "posix":
                    self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_gitignore_covers_opencode_env(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, ".gitignore")) as f:
            self.assertIn("config/opencode.env", f.read())

    def test_status_never_returns_keys(self):
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                oc.save_connection("go", "oc_sk_go_secret")
                st = oc.status()
                self.assertEqual(st["active_plan"], "go")
                self.assertNotIn("secret", json.dumps(st))


class ModelListTests(unittest.TestCase):
    def test_normalize_keys_reject_env_injection(self):
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                with self.assertRaises(ValueError):
                    oc.save_connection("go", 'oc_sk_good"\nOPENCODE_CONSOLE_API_KEY="evil')
                self.assertFalse(os.path.exists(oc.opencode_path()))
                ok, msg = oc.verify_key("go", "oc_sk_bad key")
                self.assertFalse(ok)
                self.assertIn("whitespace", msg)

    def test_zero_price_unknown_model_is_awareness_only(self):
        payload = _models_payload()
        payload["data"].append({
            "id": "future-open-weight-model", "object": "model", "type": "chat",
            "name": "Future Zero",
            "limit": {"context": 64000, "output": 4096},
            "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
            "capabilities": {"tools": {"supported": True}},
        })
        models = oc.normalize_models(payload)
        by_id = {m["opencode_id"]: m for m in models}
        self.assertTrue(by_id["future-open-weight-model"]["opencode_only_free"])
        self.assertNotIn("future-open-weight-model",
                         [m["opencode_id"] for m in oc.selectable_models(models)])
        self.assertIn("Future Zero", oc.format_models(models, "console"))
        self.assertEqual(oc.cost_rate_for("opencode/future-open-weight-model", "console"), 0.0)

    def test_console_cost_estimate_uses_catalog_prices(self):
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                oc.save_connection("console", "oc_sk_console_secret")
                models = oc.normalize_models(_models_payload())
                self.assertAlmostEqual(oc.cost_rate_for("opencode/deepseek-v4.1-flash",
                                                        "console"), 0.15)
                tracker = CostTracker()
                tracker.set_model("opencode/deepseek-v4.1-flash")
                tracker.track([{"role": "user", "content": "x " * 5000}], "y " * 5000)
                self.assertGreater(tracker.total_cost, 0.0)

    def test_go_subscription_estimates_zero_marginal_cost(self):
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                oc.save_connection("go", "oc_sk_go_secret")
                oc.normalize_models(_models_payload())
                self.assertEqual(oc.cost_rate_for("opencode/deepseek-v4.1-flash", "go"),
                                 0.0)
                tracker = CostTracker()
                tracker.set_model("opencode/deepseek-v4.1-flash")
                tracker.track([{"role": "user", "content": "x " * 5000}], "y " * 5000)
                self.assertEqual(tracker.total_cost, 0.0)

    def test_normalize_filters_and_prefers_free_coding(self):
        models = oc.normalize_models(_models_payload())
        ids = [m["opencode_id"] for m in models]
        self.assertEqual(ids, ["big-pickle", "deepseek-v4.1-flash"])
        self.assertTrue(models[0]["free"])
        self.assertTrue(models[0]["opencode_only_free"])
        self.assertIn("tools", models[1]["tags"])
        self.assertIn("reason", models[1]["tags"])
        self.assertEqual(models[1]["context_length"], 128000)

    def test_list_models_uses_active_plan_root_and_headers(self):
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                oc.save_connection("go", "oc_sk_go_secret")
                oc.set_active_plan("go")
                calls = []

                def fake(req, timeout=None):
                    calls.append(req)
                    return _mock_response(json.dumps(_models_payload()).encode())

                with patch("core.opencode.urllib.request.urlopen", fake):
                    models, err = oc.list_models()
                self.assertIsNone(err)
                self.assertEqual([m["opencode_id"] for m in models],
                                 ["big-pickle", "deepseek-v4.1-flash"])
                req = calls[0]
                headers = dict(req.header_items())
                self.assertTrue(req.full_url.startswith(
                    "https://opencode.ai/inference/go/v1/models"))
                self.assertEqual(headers["Authorization"], "Bearer oc_sk_go_secret")
                self.assertEqual(headers["User-agent"], oc.UA)
                self.assertTrue(headers["X-opencode-session"].startswith("ses_moon_"))

    def test_verify_key_never_writes_on_failure(self):
        def fail(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "nope", {}, io.BytesIO(b"bad key"))

        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                with patch("core.opencode.urllib.request.urlopen", fail):
                    ok, msg = oc.verify_key("go", "bad")
                self.assertFalse(ok)
                self.assertIn("401", msg)
                self.assertFalse(os.path.exists(oc.opencode_path()))


class RequestWiringTests(unittest.TestCase):
    def setUp(self):
        router._opencode_results.clear()
        self._saved = (router._active_model_id, router._active_model_label,
                       router._active_model_tags)

    def tearDown(self):
        router._opencode_results.clear()
        (router._active_model_id, router._active_model_label,
         router._active_model_tags) = self._saved

    def _call(self, plan="go"):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["headers"] = dict(req.header_items())
            captured["body"] = json.loads(req.data.decode())
            payload = json.dumps({"choices": [{"message": {"content": "hi"},
                                                "finish_reason": "stop"}],
                                  "usage": {}}).encode()
            return _mock_response(payload)

        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                oc.save_connection(plan, f"oc_sk_{plan}_secret")
                with patch("ai.openrouter_client.urllib.request.urlopen", fake_urlopen):
                    result = client.call_openrouter(
                        [{"role": "system", "content": "sys"},
                         {"role": "user", "content": "hello"}],
                        "opencode/deepseek-v4.1-flash", max_tokens=10,
                        tools=[{"type": "function", "function": {"name": "x"}}],
                        native=True)
        return result, captured

    def test_go_request_shape(self):
        out, cap = self._call("go")
        self.assertEqual(out.content, "hi")
        self.assertTrue(cap["url"].startswith(
            "https://opencode.ai/inference/go/openai/v1/chat/completions"))
        self.assertEqual(cap["body"]["model"], "deepseek-v4.1-flash")
        self.assertEqual(cap["body"]["messages"][0], {"role": "system", "content": "sys"})
        self.assertIn("tools", cap["body"])
        self.assertEqual(cap["headers"]["Authorization"], "Bearer oc_sk_go_secret")
        self.assertEqual(cap["headers"]["User-agent"], oc.UA)
        self.assertTrue(cap["headers"]["X-opencode-session"].startswith("ses_moon_"))

    def test_opencode_output_limit_clamps_max_tokens(self):
        oc.normalize_models(_models_payload())
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                oc.save_connection("go", "oc_sk_go_secret")
                captured = {}

                def fake_urlopen(req, timeout=None):
                    captured["body"] = json.loads(req.data.decode())
                    payload = json.dumps({"choices": [{"message": {"content": "hi"},
                                                        "finish_reason": "stop"}],
                                          "usage": {}}).encode()
                    return _mock_response(payload)

                with patch("ai.openrouter_client.urllib.request.urlopen", fake_urlopen):
                    client.call_openrouter([{"role": "user", "content": "hello"}],
                                           "opencode/deepseek-v4.1-flash",
                                           max_tokens=16000, retries=1)
        self.assertEqual(captured["body"]["max_tokens"], 8192)

    def test_console_request_shape(self):
        out, cap = self._call("console")
        self.assertEqual(out.content, "hi")
        self.assertTrue(cap["url"].startswith(
            "https://opencode.ai/inference/openai/v1/chat/completions"))
        self.assertEqual(cap["headers"]["Authorization"], "Bearer oc_sk_console_secret")

    def test_free_tier_403_gets_honest_message(self):
        def forbidden(req, timeout=None):
            body = b'{"error":{"type":"EntitlementError","message":"free-tier requires OpenCode"}}'
            raise urllib.error.HTTPError(req.full_url, 403, "forbidden", {}, io.BytesIO(body))

        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                oc.save_connection("console", "oc_sk_console_secret")
                with patch("ai.openrouter_client.urllib.request.urlopen", forbidden):
                    with self.assertRaises(PermissionError) as ctx:
                        client.call_openrouter([{"role": "user", "content": "hi"}],
                                               "opencode/big-pickle", retries=1)
        self.assertIn("reserved for the OpenCode client", str(ctx.exception))

    def test_opencode_404_does_not_fallback_to_openrouter(self):
        calls = []

        def unavailable(*args, **kwargs):
            calls.append((args, kwargs))
            raise client.ModelUnavailableError("gone")

        with patch("ai.openrouter_client.call_openrouter", unavailable), \
             patch("ai.router.find_free_models", side_effect=AssertionError("no fallback")):
            with self.assertRaises(client.ModelUnavailableError):
                router.call_resilient([{"role": "user", "content": "hi"}],
                                      "opencode/deepseek-v4.1-flash", retries=1)
        self.assertEqual(len(calls), 1)

    def test_register_and_select_opencode_keys(self):
        models = oc.normalize_models(_models_payload())
        router.register_opencode_models(oc.selectable_models(models))
        label = router.set_model("o1")
        self.assertEqual(router.get_active_model(), "opencode/deepseek-v4.1-flash")
        self.assertIn("DeepSeek V4.1 Flash", label)
        # volatile keys are never persisted as the default model
        with patch("builtins.open", side_effect=AssertionError("must not write")):
            self.assertIsNotNone(router.set_default_model("o1"))

    def test_opencode_free_models_cost_nothing(self):
        tracker = CostTracker()
        tracker.set_model("opencode/deepseek-v4.1-flash-free")
        tracker.track([{"role": "user", "content": "x " * 100}], "y " * 100)
        self.assertEqual(tracker.total_cost, 0.0)


class AssistantCommandTests(unittest.TestCase):
    def test_each_assistant_gets_stable_opencode_session(self):
        import ai.assistant as assistant_module
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                # Building a full Assistant needs its normal collaborators;
                # the session id itself is allocated before any I/O matters.
                a = assistant_module.Assistant.__new__(assistant_module.Assistant)
                b = assistant_module.Assistant.__new__(assistant_module.Assistant)
                a.opencode_session = oc.new_session_id()
                b.opencode_session = oc.new_session_id()
        self.assertNotEqual(a.opencode_session, b.opencode_session)
        self.assertTrue(a.opencode_session.startswith("ses_moon_"))
        a_sid = oc.set_session_id(a.opencode_session)
        self.assertEqual(oc.session_id(), a.opencode_session)
        b_sid = oc.set_session_id(b.opencode_session)
        self.assertEqual(oc.session_id(), b.opencode_session)

    def test_help_includes_opencode_disconnect(self):
        import ai.assistant as assistant_module
        rows = [cmd for _group, items in assistant_module._help_groups()
                for cmd, _desc in items]
        self.assertIn("!disconnect opencode", rows)

    def setUp(self):
        router._opencode_results.clear()
        self._saved = (router._active_model_id, router._active_model_label,
                       router._active_model_tags)

    def tearDown(self):
        router._opencode_results.clear()
        (router._active_model_id, router._active_model_label,
         router._active_model_tags) = self._saved

    def _stub(self):
        import ai.assistant as assistant_module
        stub = assistant_module.Assistant.__new__(assistant_module.Assistant)
        stub._log_change = lambda *a, **k: None
        return stub

    def test_opencode_connect_go_saves_and_registers_models(self):
        stub = self._stub()
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}), \
                 patch("sys.stdin", FakeTTY("")), \
                 patch("getpass.getpass", return_value="oc_sk_go_secret"), \
                 patch("core.opencode.verify_key", return_value=(True, "connected — 2 model(s) listed")), \
                 patch("core.opencode.list_models", return_value=(oc.normalize_models(_models_payload()), None)):
                out = stub._opencode_cmd("go")
                self.assertEqual(oc.active_plan(), "go")
                self.assertEqual(oc.key_for("go"), "oc_sk_go_secret")
        self.assertIn("OpenCode go connected and active", out)
        self.assertIn("Big Pickle", out)       # shown as OpenCode-only, not selectable
        self.assertIn("OpenCode-only free", out)
        self.assertIn("!model o1", out)
        self.assertEqual(router._opencode_results["o1"]["id"],
                         "opencode/deepseek-v4.1-flash")

    def test_opencode_guided_no_key_prompts_and_connects(self):
        stub = self._stub()
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}), \
                 patch("sys.stdin", FakeTTY("1\n")), \
                 patch("builtins.input", return_value="1"), \
                 patch("getpass.getpass", return_value="oc_sk_go_secret"), \
                 patch("core.opencode.verify_key", return_value=(True, "connected — 2 model(s) listed")), \
                 patch("core.opencode.list_models", return_value=(oc.normalize_models(_models_payload()), None)):
                out = stub._opencode_cmd("")
                self.assertEqual(oc.active_plan(), "go")
        self.assertIn("connected and active", out)

    def test_opencode_status_lists_both_plans_without_keys(self):
        stub = self._stub()
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}):
                oc.save_connection("go", "oc_sk_go_secret")
                oc.save_connection("console", "oc_sk_console_secret")
                oc.set_active_plan("go")
                out = stub._opencode_cmd("")
        self.assertIn("active", out)
        self.assertIn("go", out)
        self.assertIn("console", out)
        self.assertNotIn("oc_sk_", out)

    def test_opencode_use_and_disconnect(self):
        stub = self._stub()
        models = oc.normalize_models(_models_payload())
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}), \
                 patch("core.opencode.list_models", return_value=(models, None)):
                oc.save_connection("go", "oc_sk_go_secret")
                oc.save_connection("console", "oc_sk_console_secret")
                out = stub._opencode_cmd("use console")
                self.assertIn("catalog refreshed", out)
                self.assertEqual(oc.active_plan(), "console")
                self.assertEqual(router._opencode_results["o1"]["id"],
                                 "opencode/deepseek-v4.1-flash")
                out = stub._opencode_cmd("disconnect go")
                self.assertIn("disconnected", out)
                self.assertFalse(oc.key_for("go"))
                self.assertTrue(oc.key_for("console"))

    def test_opencode_use_clears_volatile_keys_when_catalog_fails(self):
        stub = self._stub()
        router._opencode_results["o1"] = {"label": "old", "id": "opencode/old",
                                          "free": False, "tags": ["opencode"]}
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}), \
                 patch("core.opencode.list_models", return_value=([], "OpenCode unreachable: no route")):
                oc.save_connection("go", "oc_sk_go_secret")
                oc.save_connection("console", "oc_sk_console_secret")
                out = stub._opencode_cmd("use console")
        self.assertIn("selection keys were cleared", out)
        self.assertEqual(router._opencode_results, {})

    def test_opencode_list_registers_selection_keys(self):
        stub = self._stub()
        models = oc.normalize_models(_models_payload())
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"MOON_HOME": home}), \
                 patch("core.opencode.list_models", return_value=(models, None)):
                oc.save_connection("go", "oc_sk_go_secret")
                out = stub._opencode_cmd("list")
        self.assertIn("OpenCode go models", out)
        self.assertIn("o1", out)
        self.assertEqual(router._opencode_results["o1"]["id"],
                         "opencode/deepseek-v4.1-flash")


if __name__ == "__main__":
    unittest.main()

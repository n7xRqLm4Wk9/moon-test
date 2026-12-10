"""Native tool calling must not bypass Moon's validators or tag-mode fallback."""
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai.assistant as assistant_module  # noqa: E402
import ai.openrouter_client as client  # noqa: E402
from ai.native_tools import (anthropic_tools, as_anthropic_tools,  # noqa: E402
                             openai_tools, parse_arguments, supports_native_tools)
from core.cost_tracker import CostTracker  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402


class _Resp:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._payload


class TestWireFormats(unittest.TestCase):
    def test_model_support_detection(self):
        for model in ("z-ai/glm-4.5-air:free", "anthropic/claude-sonnet-4",
                      "openai/gpt-4o", "claude-3-5-haiku-20241022", "gpt-4o-mini"):
            self.assertTrue(supports_native_tools(model), model)
        for model in ("qwen/qwen3-32b:free", "google/gemma-4-31b-it:free"):
            self.assertFalse(supports_native_tools(model), model)

    def test_two_wire_formats(self):
        self.assertEqual(openai_tools()[0]["type"], "function")
        self.assertIn("input_schema", anthropic_tools()[0])
        self.assertEqual(as_anthropic_tools(openai_tools())[0]["name"], "write_file")
        self.assertEqual(parse_arguments('{"path":"a.py"}'), {"path": "a.py"})
        self.assertEqual(parse_arguments({"path": "a.py"}), {"path": "a.py"})

    def test_openai_tool_calls_are_parsed(self):
        payload = {"choices": [{"message": {
            "content": "", "tool_calls": [{
                "id": "call-1", "type": "function",
                "function": {"name": "write_file",
                             "arguments": '{"path":"a.py","content":"x=1\\n"}'},
            }]}}]}
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-x"}), \
             patch.object(client.urllib.request, "urlopen", lambda req, timeout=None: _Resp(payload)):
            result = client.call_openrouter(
                [{"role": "user", "content": "hi"}], "z-ai/glm-4.5-air:free",
                tools=openai_tools(), retries=1, native=True)
        self.assertEqual(len(result.tool_calls), 1)
        self.assertEqual(result.tool_calls[0]["name"], "write_file")
        self.assertIn("path", parse_arguments(result.tool_calls[0]["arguments"]))

    def test_anthropic_tool_use_and_top_level_system(self):
        payload = {"content": [
            {"type": "text", "text": "sure"},
            {"type": "tool_use", "id": "t1", "name": "read_file",
             "input": {"path": "a.py"}},
        ]}
        captured = {}

        def fake(req, timeout=None):
            captured["body"] = json.loads(req.data.decode())
            return _Resp(payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-x"}), \
             patch.object(client.urllib.request, "urlopen", fake):
            result = client.call_openrouter(
                [{"role": "system", "content": "You are Moon."},
                 {"role": "user", "content": "hi"}],
                "claude-3-5-haiku-20241022", tools=openai_tools(), retries=1, native=True)
        system_blocks = captured["body"]["system"]
        self.assertTrue(system_blocks[0]["text"].endswith("You are Moon."))
        self.assertIn("Instruction hierarchy", system_blocks[0]["text"])
        self.assertEqual(system_blocks[0]["cache_control"], {"type": "ephemeral"})
        self.assertIn("input_schema", captured["body"]["tools"][0])
        self.assertEqual(result.content, "sure")
        self.assertEqual(result.tool_calls[0]["arguments"], {"path": "a.py"})

    def test_tools_rejection_marks_unsupported(self):
        class Err(Exception):
            def read(self):
                return b'{"error":"invalid tools parameter"}'

        err = client.urllib.error.HTTPError("url", 400, "bad", {}, None)
        err.read = lambda: b'{"error":"tools not supported"}'
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-x"}), \
             patch.object(client.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(client.ToolsUnsupported):
                client.call_openrouter([{"role": "user", "content": "hi"}],
                                       "z-ai/glm-4.5-air:free", tools=openai_tools(),
                                       retries=1, native=True)


class TestNativeExecution(unittest.TestCase):
    def test_cost_tracker_flattens_none_and_blocks(self):
        tracker = CostTracker()
        tracker.track([
            {"role": "assistant", "content": None},
            {"role": "assistant", "content": [
                {"type": "text", "text": "hello"},
                {"type": "tool_use", "name": "read_file"},
            ]},
        ], "done")
        self.assertEqual(tracker.call_count, 1)
        self.assertGreater(tracker.total_tokens, 0)

    def test_write_and_edit_go_through_validators(self):
        with FakeModelHarness() as h:
            a = h.assistant
            out = a._execute_tool({"name": "write_file", "arguments":
                                   json.dumps({"path": "notes.txt", "content": "alpha\n"})})
            self.assertIn("wrote notes.txt", out)
            out = a._execute_tool({"name": "edit_file", "arguments":
                                   json.dumps({"path": "notes.txt", "old": "alpha",
                                               "new": "beta"})})
            self.assertIn("edited notes.txt", out)
            with open(os.path.join(h.workspace, "notes.txt")) as f:
                self.assertIn("beta\n", f.read())
            out = a._execute_tool({"name": "edit_file", "arguments":
                                   json.dumps({"path": "notes.txt", "old": "beta",
                                               "new": "beta"})})
            # The new text is now present twice? No - old "beta" occurs once.
            self.assertIn("edited", out)
            with FakeModelHarness(security_mode="medium") as mh:
                blocked = mh.assistant._execute_tool({"name": "write_file", "arguments":
                                                      json.dumps({"path": "../../escape.txt",
                                                                  "content": "x"})})
                self.assertIn("blocked path", blocked)

    def test_unique_match_is_enforced(self):
        with FakeModelHarness() as h:
            h.assistant._execute_tool({"name": "write_file", "arguments":
                                       json.dumps({"path": "a.txt", "content": "x x"})})
            out = h.assistant._execute_tool({"name": "edit_file", "arguments":
                                             json.dumps({"path": "a.txt", "old": "x",
                                                         "new": "y"})})
            self.assertIn("must be exactly 1", out)

    def test_delegate_is_tool_less_capped_and_persisted(self):
        with FakeModelHarness("report-" * 2000) as h:
            a = h.assistant
            out = a._execute_tool({"name": "delegate", "arguments":
                                   json.dumps({"task": "summarise", "files": [],
                                               "role": "reviewer"})})
            self.assertIn("subagents are off", out)
            a.chat("!subagents on")
            self.assertIs(a.config.subagents, True)
            self.assertIs(h.store.get_setting("subagents"), True)
            out = a._execute_tool({"name": "delegate", "arguments":
                                   json.dumps({"task": "summarise", "files": []})})
            self.assertLessEqual(len(out), 6000)
            self.assertNotIn("tools", h.model.calls[-1]["kwargs"])

    def test_tools_setting_is_persisted_and_off_disables_native(self):
        with FakeModelHarness() as h:
            a = h.assistant
            a.chat("!tools off")
            self.assertEqual(h.store.get_setting("tools_mode"), "off")
            self.assertEqual(a._protocol_for("z-ai/glm-x"), "tags")
            a.chat("!tools auto")
            with patch.object(assistant_module, "get_active_model", return_value="z-ai/glm-x"):
                self.assertEqual(a._protocol_for("z-ai/glm-x"), "native")

    def test_native_loop_executes_tools_then_returns_final_text(self):
        with FakeModelHarness() as h:
            a = h.assistant
            a.thinking = Mock()
            first = client.NativeResult("", [{
                "id": "c1", "name": "write_file",
                "arguments": json.dumps({"path": "made.txt", "content": "hello\n"}),
            }])
            second = client.NativeResult("all done", [])
            msgs = [{"role": "user", "content": "make it"}]
            with patch.object(assistant_module, "call_openrouter",
                              side_effect=[first, second]) as call:
                out = a._native_tool_loop(msgs, 1000, "z-ai/glm-x")
            self.assertEqual(out, "all done")
            self.assertEqual(call.call_count, 2)
            self.assertTrue(os.path.exists(os.path.join(h.workspace, "made.txt")))
            self.assertEqual(len(msgs), 3)      # assistant tool_use + tool result
            a.thinking.stop.assert_called()
            a.thinking.start.assert_called()

    def test_four_delegates_use_at_most_three_workers(self):
        from concurrent.futures import ThreadPoolExecutor
        with FakeModelHarness(*(["short report"] * 5)) as h:
            a = h.assistant
            a.config.subagents = True
            a.thinking = Mock()
            calls = [{"id": f"d{i}", "name": "delegate",
                      "arguments": json.dumps({"task": "summarise"})}
                     for i in range(4)]
            first = client.NativeResult("", calls)
            done = client.NativeResult("done", [])
            with patch.object(assistant_module, "ThreadPoolExecutor",
                              wraps=ThreadPoolExecutor) as pool, \
                 patch.object(assistant_module, "call_openrouter",
                              side_effect=[first, done]):
                out = a._native_tool_loop([{"role": "user", "content": "go"}],
                                          1000, "z-ai/glm-x")
            self.assertEqual(out, "done")
            pool.assert_called_once_with(max_workers=3)

    def test_rejected_tools_fall_back_to_tag_mode(self):
        with FakeModelHarness('hello from tags') as h:
            a = h.assistant
            a.config.agentic = False
            with patch.object(assistant_module, "get_active_model",
                              return_value="z-ai/glm-x"), \
                 patch.object(assistant_module, "call_openrouter",
                              side_effect=client.ToolsUnsupported("no tools")):
                out = a.chat("please add something")
            self.assertIn("hello from tags", out)
            # native rejection is cached — JSON protocol takes over for this model
            self.assertEqual(a._protocol_cache.get("z-ai/glm-x"), "json")


if __name__ == "__main__":
    unittest.main()

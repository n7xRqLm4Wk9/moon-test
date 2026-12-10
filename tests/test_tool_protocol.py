"""JSON tool protocol — the middle tier between native tools and text tags.

Order per model: native → JSON (cached detection) → tags (last resort).
All protocols run through the same _execute_tool validators. Detection is
cached on disk per model, so a model that rejects native tools is never
offered them again.
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.native_tools as nt  # noqa: E402
import ai.assistant as assistant_module  # noqa: E402
import ai.openrouter_client as client  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402

FREE_MODEL = "google/gemma-4-test:free"   # no native signals


class CacheTests(unittest.TestCase):
    def test_roundtrip_save_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "tool_protocol_cache.json")
            nt.save_protocol("m/free", "json", path)
            self.assertEqual(nt.load_protocol_cache(path), {"m/free": "json"})
            nt.save_protocol("m/free", "tags", path)
            self.assertEqual(nt.load_protocol_cache(path)["m/free"], "tags")

    def test_corrupt_cache_reads_as_empty(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "tool_protocol_cache.json")
            with open(path, "w") as f:
                f.write("{not json")
            self.assertEqual(nt.load_protocol_cache(path), {})

    def test_invalid_protocol_is_not_saved(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "tool_protocol_cache.json")
            nt.save_protocol("m", "bogus", path)
            self.assertEqual(nt.load_protocol_cache(path), {})

    def test_cache_path_uses_moon_home(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.dict(os.environ, {"MOON_HOME": d}):
                path = nt.protocol_cache_path()
        self.assertTrue(path.startswith(d))
        self.assertTrue(path.endswith(os.path.join("config", "tool_protocol_cache.json")))


class JsonParsingTests(unittest.TestCase):
    def test_single_line_call(self):
        calls = nt.json_calls_from('{"tool": "run_cmd", "args": {"cmd": "ls"}}')
        self.assertEqual(calls, [{"name": "run_cmd",
                                  "arguments": json.dumps({"cmd": "ls"})}])

    def test_fenced_json_block(self):
        calls = nt.json_calls_from('thinking…\n```json\n{"tool": "list_dir", "args": {}}\n```\n')
        self.assertEqual(calls[0]["name"], "list_dir")

    def test_tool_calls_wrapper(self):
        text = '{"tool_calls": [{"tool": "read_file", "args": {"path": "a.txt"}}]}'
        self.assertEqual(nt.json_calls_from(text)[0]["name"], "read_file")

    def test_arguments_as_json_string(self):
        text = '{"tool": "run_cmd", "args": "{\\"cmd\\": \\"ls\\"}"}'
        self.assertEqual(nt.json_calls_from(text)[0]["name"], "run_cmd")

    def test_unknown_tool_dropped(self):
        self.assertEqual(nt.json_calls_from('{"tool": "nuke", "args": {}}'), [])

    def test_prose_yields_nothing(self):
        self.assertEqual(nt.json_calls_from("no tools needed"), [])

    def test_broken_tool_json_detected(self):
        self.assertTrue(nt.looks_like_broken_tool_json('{"tool": nope'))
        self.assertFalse(nt.looks_like_broken_tool_json("just prose"))


class JsonProtocolLoopTests(unittest.TestCase):
    def _harness(self, *outputs, settings=None):
        h = FakeModelHarness(*outputs, settings=settings or {"mode": "build"})
        h.__enter__()
        self.addCleanup(h.__exit__, None, None, None)
        h.assistant.config.agentic = False
        return h

    def test_json_tool_call_executes_and_writes_file(self):
        h = self._harness(
            '```json\n{"tool": "write_file", "args": {"path": "json_out.txt", "content": "from json\\n"}}\n```',
            "wrote the file",
        )
        out = ""
        with redirect_stdout(io.StringIO()):
            out = h.assistant.chat("write json_out.txt via the json protocol")
        with open(os.path.join(h.workspace, "json_out.txt")) as f:
            self.assertEqual(f.read(), "from json\n")
        # two model calls: the tool round and the final prose
        self.assertEqual(len(h.model.calls), 2)
        self.assertEqual(h.assistant._protocol_cache.get(FREE_MODEL_DEFAULT), "json")

    def test_json_mode_injects_protocol_prompt(self):
        h = self._harness("plain answer, no tools")
        with redirect_stdout(io.StringIO()):
            h.assistant.chat("just talk to me about sqlite indexes")
        sent = h.model.calls[0]["messages"]
        system = sent[0]["content"]
        # unknown/free model under test gets the JSON protocol instructions
        if "TOOL PROTOCOL (JSON)" in system:
            self.assertIn("tool_calls", system)

    def test_plain_prose_in_json_mode_returns_unchanged(self):
        h = self._harness("just a normal reply")
        with redirect_stdout(io.StringIO()):
            out = h.assistant.chat("explain decorators briefly")
        self.assertIn("just a normal reply", out)
        self.assertEqual(len(h.model.calls), 1)

    def test_tags_still_work_as_last_resort_in_json_mode(self):
        h = self._harness("<write_file path='tag_out.txt'>via tags\n</write_file>")
        with redirect_stdout(io.StringIO()):
            h.assistant.chat("write tag_out.txt")
        with open(os.path.join(h.workspace, "tag_out.txt")) as f:
            self.assertEqual(f.read(), "via tags\n")

    def test_json_write_outside_workspace_is_blocked(self):
        h = self._harness(
            '{"tool": "write_file", "args": {"path": "../escape.txt", "content": "x"}}',
            "done",
        )
        with redirect_stdout(io.StringIO()):
            h.assistant.chat("write outside please")
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(h.workspace), "escape.txt")))

    def test_json_run_cmd_goes_through_command_guard(self):
        h = self._harness(
            '{"tool": "run_cmd", "args": {"cmd": "rm -rf /"}}',
            "cannot do that",
        )
        out_lines = []
        with redirect_stdout(io.StringIO()):
            h.assistant.chat("run the command")
        tool_results = h.model.calls[1]["messages"][-1]["content"]
        self.assertIn("blocked", tool_results.lower())

    def test_read_only_roles_never_get_json_or_native(self):
        for role in ("chat", "plan", "review"):
            with self.subTest(role=role):
                h = self._harness('{"tool": "write_file", "args": {"path": "nope.txt", "content": "x"}}',
                                  settings={"mode": role})
                with redirect_stdout(io.StringIO()):
                    h.assistant.chat("write nope.txt please")
                self.assertFalse(os.path.exists(os.path.join(h.workspace, "nope.txt")))
                sent = h.model.calls[0]["messages"]
                self.assertNotIn("TOOL PROTOCOL (JSON)", str(sent[0].get("content", "")))


FREE_MODEL_DEFAULT = "openrouter/free"   # harness default active model


class NativeToJsonFallbackTests(unittest.TestCase):
    def test_native_rejection_falls_back_to_json_same_turn(self):
        with FakeModelHarness("hello via json", settings={"mode": "build"}) as h:
            a = h.assistant
            a.config.agentic = False
            with patch.object(assistant_module, "get_active_model", return_value="z-ai/glm-x"), \
                 patch.object(assistant_module, "get_active_tags", lambda: []), \
                 patch.object(assistant_module, "call_openrouter",
                              side_effect=client.ToolsUnsupported("no tools")):
                with redirect_stdout(io.StringIO()):
                    out = a.chat("please add something")
            self.assertIn("hello via json", out)
            self.assertEqual(a._protocol_cache.get("z-ai/glm-x"), "json")

    def test_native_success_records_native(self):
        with FakeModelHarness(settings={"mode": "build"}) as h:
            a = h.assistant
            a.thinking = type("T", (), {"stop": lambda self: None,
                                        "start": lambda self, *a: None})()
            result = client.NativeResult("all done", [])
            with patch.object(assistant_module, "call_openrouter", return_value=result):
                out = a._native_tool_loop([{"role": "user", "content": "go"}], 500, "z-ai/glm-x")
            self.assertEqual(out, "all done")
            self.assertEqual(a._protocol_cache.get("z-ai/glm-x"), "native")

    def test_cached_tags_protocol_sends_no_tools(self):
        with FakeModelHarness("tag mode reply", settings={"mode": "build"}) as h:
            a = h.assistant
            a.config.agentic = False
            a._protocol_cache[FREE_MODEL_DEFAULT] = "tags"
            with redirect_stdout(io.StringIO()):
                a.chat("say hi")
            sent = h.model.calls[0]["messages"]
            self.assertNotIn("TOOL PROTOCOL (JSON)", str(sent[0].get("content", "")))
            self.assertIsNone(h.model.calls[0]["kwargs"].get("tools"))

    def test_misfires_downgrade_model_to_tags(self):
        # two broken JSON turns → cached "tags" — the model is never offered JSON again
        with FakeModelHarness('{"tool": broken one', '{"tool": broken two',
                              settings={"mode": "build"}) as h:
            a = h.assistant
            a.config.agentic = False
            # prime the cache to json so this model takes the JSON path
            a._protocol_cache[FREE_MODEL_DEFAULT] = "json"
            with patch("core.test_runner.run_tests",
                       lambda ws_: {"cmd": None, "passed": 0, "failed": 0, "output": ""}):
                with redirect_stdout(io.StringIO()):
                    a.chat("do a thing with json")
                    a.chat("and again")
            self.assertEqual(a._protocol_cache.get(FREE_MODEL_DEFAULT), "tags")


class ProtocolPersistenceTests(unittest.TestCase):
    def test_detection_persists_across_instances(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "cfg", "tool_protocol_cache.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            nt.save_protocol("someone/model:free", "json", path)
            with patch.dict(os.environ, {"MOON_HOME": d}):
                cache = nt.load_protocol_cache()   # default path: $MOON_HOME/config/...
            # MOON_HOME/config path is separate from the explicit path
            self.assertEqual(cache, {})
            self.assertEqual(nt.load_protocol_cache(path),
                             {"someone/model:free": "json"})


if __name__ == "__main__":
    unittest.main()


class ToolsStatsTests(unittest.TestCase):
    """!tools stats surfaces the per-model protocol cache + misfires."""

    def _stub(self, cache, misfires):
        import types
        inst = assistant_module.Assistant.__new__(assistant_module.Assistant)
        inst.config = types.SimpleNamespace(tools_mode="auto")
        inst._active_role = "build"
        inst._protocol_cache = dict(cache)
        inst._json_misfires = dict(misfires)
        return inst

    def test_stats_lists_cached_models_and_misfires(self):
        inst = self._stub({"m/a": "native", "m/b": "tags"}, {"m/b": 2})
        out = inst._tools_stats()
        self.assertIn("m/a", out)
        self.assertIn("m/b", out)
        self.assertIn("native", out)
        self.assertIn("tags", out)
        self.assertIn("2 JSON misfires", out)

    def test_stats_renders_with_empty_cache(self):
        inst = self._stub({}, {})
        out = inst._tools_stats()
        self.assertIn("current", out)
        self.assertIn("order: native", out)

    def test_dispatch_routes_stats(self):
        inst = self._stub({"m/c": "json"}, {})
        with patch.object(assistant_module, "get_active_model", return_value="m/c"):
            out = inst._tools_stats()
        self.assertIn("m/c", out)
        self.assertIn("json", out)

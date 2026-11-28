"""P1 hardening: cap_output, rolling digest, fix-loop escalation,
native-tool-first gating, prompt caching, and mid-turn checkpointing."""
from __future__ import annotations

import io
import json
import os
import sys
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.assistant as assistant_module  # noqa: E402
import core.checkpoint as checkpoint  # noqa: E402
from ai.openrouter_client import apply_prompt_caching  # noqa: E402
from ai.assistant import cap_output  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402


class CapOutputTests(unittest.TestCase):
    def test_short_text_is_untouched(self):
        text = "line one\nline two\n"
        self.assertEqual(cap_output(text, 8000), text)
        self.assertEqual(cap_output("", 8000), "")
        self.assertEqual(cap_output(None, 8000), None)

    def test_long_text_keeps_both_ends(self):
        head = "H" * 2000
        middle = "noise\n" * 4000
        tail = "TAIL-ERROR: boom\n"
        text = head + middle + tail
        out = cap_output(text, 1000)
        self.assertTrue(out.startswith("H" * 100))
        self.assertTrue(out.rstrip().endswith("TAIL-ERROR: boom"))
        self.assertIn("chars /", out)
        self.assertLessEqual(len(out), 1000)

    def test_error_lines_are_rescued_from_the_middle(self):
        middle = "ok line\n" * 200 + "FATAL: database exploded\n" + "ok line\n" * 200
        text = "x" * 1500 + middle + "y" * 1500
        out = cap_output(text, 1200)
        self.assertIn("FATAL: database exploded", out)
        self.assertIn("error lines rescued", out)
        self.assertLessEqual(len(out), 1200)

    def test_middle_without_errors_has_no_rescue_block(self):
        text = "a\n" * 5000
        out = cap_output(text, 1000)
        self.assertIn("chars /", out)
        self.assertNotIn("error lines rescued", out)
        self.assertLessEqual(len(out), 1000)


class DigestTests(unittest.TestCase):
    def test_over_budget_history_folds_into_digest(self):
        with FakeModelHarness() as h:
            a = h.assistant
            a.history = [
                {"role": "user", "content": "u" * 30 + " old-turn-marker"},
                {"role": "assistant", "content": "a" * 30},
                {"role": "user", "content": "new-u"},
                {"role": "assistant", "content": "new-a"},
            ]
            with patch.object(assistant_module, "HISTORY_CHAR_BUDGET", 60):
                recent = a._recent_history()
            self.assertEqual([m["content"] for m in recent], ["new-u", "new-a"])
            self.assertTrue(any("old-turn-marker" in line for line in a._digest))

    def test_build_messages_carries_the_digest(self):
        with FakeModelHarness() as h:
            a = h.assistant
            a._digest = ["- you: earlier question | moon: earlier answer"]
            msgs = a._build_messages("hi there, how are things?", "", "generate")
            joined = "\n".join(str(m.get("content")) for m in msgs)
            self.assertIn("SESSION DIGEST", joined)
            self.assertIn("earlier question", joined)

    def test_digest_stays_bounded(self):
        with FakeModelHarness() as h:
            a = h.assistant
            for i in range(200):
                a._fold_pair_into_digest([
                    {"role": "user", "content": f"question {i} " + "q" * 100},
                    {"role": "assistant", "content": f"answer {i} " + "a" * 200},
                ])
            self.assertLessEqual(sum(len(l) for l in a._digest), 4000)
            self.assertLessEqual(len(a._digest), 40)


class EscalationTests(unittest.TestCase):
    def test_picks_strongest_free_model_not_the_current_one(self):
        with FakeModelHarness() as h:
            with patch.object(assistant_module, "get_active_model",
                              lambda: "poolside/laguna-m.1:free"):
                self.assertEqual(h.assistant._escalation_model(),
                                 "qwen/qwen3-235b-a22b:free")
            with patch.object(assistant_module, "get_active_model",
                              lambda: "qwen/qwen3-235b-a22b:free"):
                self.assertEqual(h.assistant._escalation_model(),
                                 "qwen/qwen3-coder:free")

    def test_escalated_fix_reports_failure_when_errors_persist(self):
        with FakeModelHarness() as h:
            a = h.assistant
            open_err = {"output": "Traceback ... ValueError: bad", "error": True}
            with patch.object(assistant_module, "call_openrouter",
                              lambda *a_, **k: "<write_file path=\"x.py\">print(0)\n</write_file>"), \
                 patch.object(a, "_run_capture", lambda full: open_err):
                lines, fixed = a._escalated_fix(["x.py"], {"x.py": "ValueError: bad"})
            self.assertFalse(fixed)
            self.assertIn("escalation did not fix it", "\n".join(lines))

    def test_escalated_fix_reports_success_when_rerun_passes(self):
        with FakeModelHarness() as h:
            a = h.assistant
            ok = {"output": "", "error": False}
            with patch.object(assistant_module, "call_openrouter",
                              lambda *a_, **k: "<write_file path=\"x.py\">print(0)\n</write_file>"), \
                 patch.object(a, "_run_capture", lambda full: ok):
                lines, fixed = a._escalated_fix(["x.py"], {"x.py": "ValueError: bad"})
            self.assertTrue(fixed)
            self.assertIn("ran OK after escalation", "\n".join(lines))


class NativeToolFirstTests(unittest.TestCase):
    def _protocol(self, tools_mode, model, tags):
        with FakeModelHarness() as h:
            a = h.assistant
            a.config.tools_mode = tools_mode
            with patch.object(assistant_module, "get_active_model", lambda: model), \
                 patch.object(assistant_module, "get_active_tags", lambda: tags):
                return a._protocol_for(model)

    def test_tagged_tools_models_get_native_tools_in_auto(self):
        # moonshotai/ prefix is NOT in the hardcoded native prefix list —
        # the curated "tools" tag is what unlocks it.
        self.assertEqual(self._protocol("auto", "moonshotai/kimi-k2.6:free", ["free", "tools"]),
                         "native")

    def test_untagged_unknown_model_gets_json_protocol(self):
        # No native signals → JSON-in-text protocol (tags are the last resort).
        self.assertEqual(self._protocol("auto", "google/gemma-4-31b-it:free", ["free"]),
                         "json")

    def test_cached_protocol_wins_over_heuristics(self):
        with FakeModelHarness() as h:
            a = h.assistant
            a._protocol_cache["z-ai/glm-x"] = "json"
            with patch.object(assistant_module, "get_active_model", lambda: "z-ai/glm-x"), \
                 patch.object(assistant_module, "get_active_tags", lambda: ["tools"]):
                self.assertEqual(a._protocol_for("z-ai/glm-x"), "json")

    def test_tools_off_disables_even_for_tagged_models(self):
        self.assertEqual(self._protocol("off", "anthropic/claude-sonnet-4", ["tools"]),
                         "tags")

    def test_tools_on_forces_even_untagged_models(self):
        self.assertEqual(self._protocol("on", "google/gemma-4-31b-it:free", ["free"]),
                         "native")


class PromptCachingTests(unittest.TestCase):
    def test_anthropic_direct_system_becomes_cached_block(self):
        body = {"system": "You are Moon.", "messages": [{"role": "user", "content": "hi"}]}
        apply_prompt_caching(body, "anthropic", "claude-sonnet-4-5")
        self.assertEqual(body["system"][0]["text"], "You are Moon.")
        self.assertEqual(body["system"][0]["cache_control"], {"type": "ephemeral"})
        # caller's message list untouched
        self.assertEqual(body["messages"], [{"role": "user", "content": "hi"}])

    def test_openrouter_anthropic_system_message_becomes_cached_block(self):
        body = {"messages": [{"role": "system", "content": "You are Moon."},
                             {"role": "user", "content": "hi"}]}
        apply_prompt_caching(body, "openrouter", "anthropic/claude-sonnet-4")
        self.assertEqual(body["messages"][0]["content"][0]["cache_control"],
                         {"type": "ephemeral"})
        self.assertEqual(body["messages"][1], {"role": "user", "content": "hi"})

    def test_non_anthropic_openrouter_is_untouched(self):
        body = {"messages": [{"role": "system", "content": "You are Moon."}]}
        apply_prompt_caching(body, "openrouter", "openai/gpt-4o")
        self.assertEqual(body["messages"][0]["content"], "You are Moon.")

    def test_openai_direct_is_untouched(self):
        body = {"messages": [{"role": "system", "content": "You are Moon."}]}
        apply_prompt_caching(body, "openai", "gpt-4o")
        self.assertEqual(body["messages"][0]["content"], "You are Moon.")


class CheckpointTests(unittest.TestCase):
    def _home(self, tmp):
        return patch.dict(os.environ, {"MOON_HOME": tmp})

    def test_roundtrip_merges_files_and_commands(self):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            with self._home(home):
                checkpoint.save("/ws", "create things", files=["a.py"], commands=["ls"])
                checkpoint.save("/ws", "create things", files=["b.py"])
                data = checkpoint.load()
                self.assertEqual(data["files"], ["a.py", "b.py"])
                self.assertEqual(data["commands"], ["ls"])
                self.assertEqual(data["user_input"], "create things")

    def test_consume_returns_and_deletes_for_same_workspace_only(self):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            with self._home(home):
                checkpoint.save("/ws-a", "task", files=["a.py"])
                self.assertIsNone(checkpoint.consume("/ws-b"))  # other project
                self.assertFalse(os.path.exists(checkpoint._state_path()))
                checkpoint.save("/ws-a", "task", files=["a.py"])
                data = checkpoint.consume("/ws-a")
                self.assertEqual(data["files"], ["a.py"])
                self.assertFalse(os.path.exists(checkpoint._state_path()))

    def test_stale_checkpoint_is_discarded(self):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            with self._home(home):
                checkpoint.save("/ws", "old task", files=["a.py"])
                path = checkpoint._state_path()
                with open(path) as f:
                    data = json.load(f)
                data["ts"] = time.time() - (checkpoint.TTL_SECONDS + 10)
                with open(path, "w") as f:
                    json.dump(data, f)
                self.assertIsNone(checkpoint.load())

    def test_interrupted_turn_prints_one_time_notice(self):
        with FakeModelHarness("<write_file path=\"x.py\">print(0)\n</write_file>") as h:
            home = os.environ["MOON_HOME"]
            # seed a checkpoint from a "previous, crashed" turn
            checkpoint.save(h.assistant.workspace, "earlier task",
                            files=["crashed.py"], commands=["python3 run.py"])
            buf = io.StringIO()
            with redirect_stdout(buf):
                h.assistant.chat("!clear")
            out = buf.getvalue()
            self.assertIn("interrupted", out)
            self.assertIn("crashed.py", out)
            # consumed — a second turn prints nothing
            buf = io.StringIO()
            with redirect_stdout(buf):
                h.assistant.chat("!clear")
            self.assertNotIn("interrupted", buf.getvalue())

    def test_clean_turn_leaves_no_checkpoint(self):
        with FakeModelHarness("<write_file path=\"x.py\">print(0)\n</write_file>") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("save x.py")
            home = os.environ["MOON_HOME"]
            self.assertFalse(os.path.exists(os.path.join(home, "config", "checkpoint.json")))


if __name__ == "__main__":
    unittest.main()

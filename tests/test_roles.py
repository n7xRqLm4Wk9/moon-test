"""Specialized agent roles (!mode / /mode) layered on the existing Fusion
orchestrator. Fusion is not replaced — roles scope who answers and what
may happen to the disk."""
from __future__ import annotations

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.fusion as fusion_module  # noqa: E402
import ai.assistant as assistant_module  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402


def _write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(content)


class RoleResolutionTests(unittest.TestCase):
    def test_casual_message_goes_to_chat_agent_in_auto(self):
        with FakeModelHarness("doing great, thanks for asking!") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("how are you doing tonight?")
            system = h.model.calls[0]["messages"][0]["content"]
            self.assertIn("CHAT agent", system)
            self.assertEqual(h.assistant._active_role, "chat")

    def test_short_general_question_goes_to_chat(self):
        with FakeModelHarness("Paris.") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("capital of France?")
            self.assertEqual(h.assistant._active_role, "chat")

    def test_implementation_request_is_not_casual(self):
        with FakeModelHarness("<write_file path='t.py'>x\n</write_file>") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("create a tictactoe game")
            system = h.model.calls[0]["messages"][0]["content"]
            self.assertIn("BUILD agent", system)

    def test_at_attachment_forces_non_casual(self):
        with FakeModelHarness("noted") as h:
            _write(os.path.join(h.workspace, "a.txt"), "data\n")
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("how are you? @a.txt")
            self.assertNotEqual(h.assistant._active_role, "chat")

    def test_explicit_mode_overrides_casual_detection(self):
        with FakeModelHarness("writing it now") as h:
            h.store.settings["mode"] = "build"
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("how are you doing tonight?")
            self.assertEqual(h.assistant._active_role, "build")

    def test_unknown_mode_falls_back_to_auto(self):
        with FakeModelHarness("ok") as h:
            h.store.settings["mode"] = "bogus"
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("hi")
            self.assertEqual(h.assistant.mode, "auto")


class TagPolicyTests(unittest.TestCase):
    def test_plan_mode_never_executes_actions(self):
        with FakeModelHarness("sure thing!\n<write_file path='p.txt'>hi\n</write_file>") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!mode plan")
                out = h.assistant.chat("make me a file please")
            self.assertFalse(os.path.exists(os.path.join(h.workspace, "p.txt")))
            self.assertIn("blocked", out.lower())
            self.assertIn("/mode build", out)

    def test_review_mode_blocks_run_cmd_and_write(self):
        with FakeModelHarness("findings: low risk\n<run_cmd>rm -rf /</run_cmd>\n"
                              "<write_file path='r.txt'>x\n</write_file>") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("/mode review")
                out = h.assistant.chat("review this code")
            self.assertFalse(os.path.exists(os.path.join(h.workspace, "r.txt")))
            self.assertIn("blocked", out.lower())
            self.assertIn("findings", out)   # prose preserved, only actions dropped

    def test_build_mode_executes(self):
        with FakeModelHarness("<write_file path='b.txt'>built\n</write_file>") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!mode build")
                h.assistant.chat("create b.txt")
            self.assertTrue(os.path.exists(os.path.join(h.workspace, "b.txt")))

    def test_role_switch_is_instant_and_history_preserved(self):
        with FakeModelHarness("plan step 1", "done") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("/mode plan")
                h.assistant.chat("plan a thing")
                h.assistant.chat("/mode build")
                h.assistant.chat("now build it")
            self.assertEqual(h.store.get_setting("mode"), "build")
            stored = "\n".join(m["content"] for m in h.assistant.history)
            self.assertIn("plan a thing", stored)   # context survives switches


class ModeCommandTests(unittest.TestCase):
    def test_mode_card_lists_all_roles(self):
        with FakeModelHarness() as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("!mode")
            for role in ("chat", "plan", "build", "review"):
                self.assertIn(role, out)

    def test_slash_mode_alias_works(self):
        with FakeModelHarness() as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("/mode review")
            self.assertEqual(h.store.get_setting("mode"), "review")

    def test_status_shows_mode(self):
        with FakeModelHarness() as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!mode plan")
                out = h.assistant.chat("!status")
            self.assertIn("plan", out)

    def test_model_override_pinned_and_used(self):
        with FakeModelHarness("hello there") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!mode model chat 17")   # paid Claude Sonnet 4
                h.assistant.chat("/mode chat")
                h.assistant.chat("hi there friend")
            self.assertEqual(h.model.calls[0]["model"], "anthropic/claude-sonnet-4")

    def test_model_off_restores_default(self):
        with FakeModelHarness("one", "two") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!mode model chat 17")
                h.assistant.chat("!mode model chat off")
                h.assistant.chat("/mode chat")
                h.assistant.chat("hi there friend")
            from ai.router import get_active_model
            self.assertEqual(h.model.calls[0]["model"], get_active_model())

    def test_temperature_override_passes_through(self):
        with FakeModelHarness("lively reply") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!mode temperature chat 0.9")
                h.assistant.chat("/mode chat")
                h.assistant.chat("hi there friend")
            self.assertEqual(h.model.calls[0]["kwargs"].get("temperature"), 0.9)

    def test_bogus_temperature_rejected(self):
        with FakeModelHarness() as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("!mode temperature chat 7")
            self.assertIn("0", out) and self.assertIn("2", out)

    def test_reasoning_override_passes_through(self):
        with FakeModelHarness("deep thought") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!mode reasoning chat high")
                h.assistant.chat("/mode chat")
                h.assistant.chat("hi there friend")
            self.assertEqual(h.model.calls[0]["kwargs"].get("reasoning"), "high")


class FusionRoleTests(unittest.TestCase):
    def _fusion_fakes(self, plan_raw, executor_outs, verify_raw):
        plan_calls = []
        exec_calls = []

        def fake_plan_call(msgs, model, **kwargs):
            plan_calls.append({"msgs": msgs, "model": model})
            return plan_raw

        exec_iter = iter(executor_outs)

        def fake_exec_call(msgs, model, **kwargs):
            exec_calls.append({"msgs": msgs, "model": model})
            return (next(exec_iter), None)

        return plan_calls, exec_calls, fake_plan_call, fake_exec_call

    def test_fusion_pipeline_with_review_verification_pass(self):
        plan_calls, exec_calls, fake_plan, fake_exec = self._fusion_fakes(
            '<subtask file="game.txt">write the game</subtask>',
            ["<write_file path='game.txt'>tictactoe code\n</write_file>"],
            "PASS")

        def fake_openrouter(msgs, model, **kwargs):
            # planner and verification both go through call_openrouter
            if "VERIFICATION" in msgs[0]["content"].upper() or "FIRST line" in msgs[0]["content"]:
                return "PASS"
            return fake_plan(msgs, model, **kwargs)

        with FakeModelHarness("<write_file path='unused.txt'>no\n</write_file>",
                              settings={"fusion_enabled": True}) as h:
            with redirect_stdout(io.StringIO()), \
                    patch.object(fusion_module, "call_openrouter", fake_openrouter), \
                    patch.object(fusion_module, "call_resilient", fake_exec):
                out = h.assistant.chat("create a game")
            self.assertTrue(os.path.isfile(os.path.join(h.workspace, "game.txt")))
            self.assertEqual(len(exec_calls), 1)          # executor ran the subtask
            self.assertEqual(h.model.calls, [])            # single-model path NOT used

    def test_fusion_review_fail_falls_back_to_single_model(self):
        plan_calls, exec_calls, fake_plan, fake_exec = self._fusion_fakes(
            '<subtask file="nope.txt">write it</subtask>',
            ["<write_file path='nope.txt'>unverified\n</write_file>"],
            "FAIL")

        def fake_openrouter(msgs, model, **kwargs):
            if "VERIFICATION" in msgs[0]["content"].upper() or "FIRST line" in msgs[0]["content"]:
                return "FAIL: output is not the requested work"
            return fake_plan(msgs, model, **kwargs)

        with FakeModelHarness("<write_file path='fixed.txt'>verified work\n</write_file>",
                              settings={"fusion_enabled": True}) as h:
            with redirect_stdout(io.StringIO()), \
                    patch.object(fusion_module, "call_openrouter", fake_openrouter), \
                    patch.object(fusion_module, "call_resilient", fake_exec):
                h.assistant.chat("create a game")
            # verification failed → fusion abandoned → single-model fallback
            self.assertTrue(os.path.isfile(os.path.join(h.workspace, "fixed.txt")))

    def test_review_subtask_gets_read_only_review_prompt(self):
        _, exec_calls, fake_plan, fake_exec = self._fusion_fakes(
            '<subtask file="a.txt" role="review">review it</subtask>',
            ["critical: none found"],
            "PASS")

        def fake_openrouter(msgs, model, **kwargs):
            if "VERIFICATION" in msgs[0]["content"].upper() or "FIRST line" in msgs[0]["content"]:
                return "PASS"
            return fake_plan(msgs, model, **kwargs)

        with FakeModelHarness(settings={"fusion_enabled": True}) as h:
            with redirect_stdout(io.StringIO()), \
                    patch.object(fusion_module, "call_openrouter", fake_openrouter), \
                    patch.object(fusion_module, "call_resilient", fake_exec):
                h.assistant.chat("create a game")
            system = exec_calls[0]["msgs"][0]["content"]
            self.assertIn("REVIEW agent", system)
            self.assertIn("read-only", system.lower())

    def test_fusion_never_runs_in_plan_mode(self):
        with FakeModelHarness("<write_file path='x.txt'>x\n</write_file>",
                              settings={"fusion_enabled": True}) as h:
            with redirect_stdout(io.StringIO()), \
                    patch.object(fusion_module, "call_openrouter",
                                 side_effect=AssertionError("fusion called")) as m:
                h.assistant.chat("/mode plan")
                h.assistant.chat("make me a thing")
            self.assertEqual(m.call_count, 0)
            self.assertFalse(os.path.exists(os.path.join(h.workspace, "x.txt")))


if __name__ == "__main__":
    unittest.main()

class ModeDispatcherTests(unittest.TestCase):
    """Regression: '!mode' must not shadow '!model'."""

    def test_model_key_selection_still_works(self):
        import ai.router as router
        old_id, old_label, old_tags = (router._active_model_id,
                                       router._active_model_label,
                                       router._active_model_tags)
        try:
            with FakeModelHarness() as h:
                with redirect_stdout(io.StringIO()):
                    out = h.assistant.chat("!model 17")
                self.assertNotIn("usage: !mode", out)
                self.assertEqual(h.model.calls, [])   # not a model call — a command
                self.assertEqual(router.get_active_model(), "anthropic/claude-sonnet-4")
        finally:
            router._active_model_id, router._active_model_label, router._active_model_tags = \
                old_id, old_label, old_tags

    def test_models_bogus_key_is_not_eaten_by_mode(self):
        with FakeModelHarness() as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("!model boguskey")
            self.assertIn("no model", out.lower())
            self.assertNotIn("agent roles", out.lower())

    def test_mode_exact_match_and_subcommands(self):
        with FakeModelHarness() as h:
            with redirect_stdout(io.StringIO()):
                card = h.assistant.chat("!mode")
                plan = h.assistant.chat("!mode plan")
            self.assertIn("agent roles", card.lower())
            self.assertIn("PLAN", plan)


if __name__ == "__main__":
    unittest.main()

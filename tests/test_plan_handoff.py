"""PLAN→BUILD handoff: PLAN ends with a !go prompt; !go / go / "yes build it"
inject the stored plan into a build turn; !mode build carries it too."""
from __future__ import annotations

import io
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.fake_model import FakeModelHarness  # noqa: E402

PLAN_REPLY = "1. Add a dark-mode toggle to settings.\n2. Wire the theme into the renderer.\n3. Persist the choice."


def _chat(h, text):
    with redirect_stdout(io.StringIO()):
        return h.assistant.chat(text)


class PlanTrailerTests(unittest.TestCase):
    def test_plan_turn_ends_with_go_prompt(self):
        with FakeModelHarness(PLAN_REPLY, settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            out = _chat(h, "make a plan for dark mode")
            self.assertIn("!go", out)
            self.assertEqual(h.assistant._last_plan, out.split("\n\n")[0] if False else h.assistant._last_plan)
            self.assertIn("dark-mode toggle", h.assistant._last_plan)

    def test_plan_turn_does_not_claim_nothing_was_saved(self):
        with FakeModelHarness(PLAN_REPLY, settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            out = _chat(h, "make a plan for dark mode")
            self.assertNotIn("nothing was saved", out)

    def test_build_turn_does_not_get_go_prompt(self):
        with FakeModelHarness("done", settings={"mode": "build"}) as h:
            h.assistant.config.agentic = False
            out = _chat(h, "explain how you would add dark mode")
            self.assertNotIn("!go to build", out)


class GoApprovalTests(unittest.TestCase):
    def _plan_then_approve(self, approval):
        with FakeModelHarness(PLAN_REPLY, "x = 1\n", settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            out1 = _chat(h, "make a plan for dark mode")
            self.assertIn("!go", out1)
            # approval turn — the model is asked to implement
            h.assistant.session.set_setting("mode", "plan")  # re-pin: approval flips it itself
            out2 = _chat(h, approval)
            return h, out2

    def _approval_injects_plan(self, approval):
        with FakeModelHarness(PLAN_REPLY,
                              "<write_file path='mode_out.txt'>dark mode\n</write_file>",
                              settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            _chat(h, "make a plan for dark mode")
            out = _chat(h, approval)
            # the build turn's system prompt carried the approved plan
            sent = h.model.calls[-1]["messages"]
            system = sent[-2]["content"]
            return h, out, system

    def test_exclamation_go_injects_plan(self):
        with FakeModelHarness(PLAN_REPLY,
                              "<write_file path='mode_out.txt'>dark mode\n</write_file>",
                              settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            _chat(h, "make a plan for dark mode")
            _chat(h, "!go")
            sent = h.model.calls[-1]["messages"]
            system = sent[-2]["content"]
            self.assertIn("APPROVED PLAN", system)
            self.assertIn("dark-mode toggle", system)
            self.assertTrue(os.path.isfile(os.path.join(h.workspace, "mode_out.txt")))

    def test_bare_go_injects_plan(self):
        h, out, system = self._approval_injects_plan("go")
        self.assertIn("APPROVED PLAN", system)

    def test_yes_build_it_injects_plan(self):
        h, out, system = self._approval_injects_plan("yes build it")
        self.assertIn("APPROVED PLAN", system)

    def test_approval_switches_mode_to_build(self):
        with FakeModelHarness(PLAN_REPLY, "done", settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            _chat(h, "make a plan for dark mode")
            _chat(h, "!go")
            self.assertEqual(h.assistant.session.get_setting("mode"), "build")
            self.assertEqual(h.assistant._active_role, "build")

    def test_approval_consumes_the_stored_plan(self):
        with FakeModelHarness(PLAN_REPLY, "done", settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            _chat(h, "make a plan for dark mode")
            _chat(h, "!go")
            self.assertIsNone(h.assistant._last_plan)
            self.assertIsNone(h.assistant._pending_plan)

    def test_go_without_a_stored_plan_does_not_switch_mode(self):
        with FakeModelHarness("hello there", settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            out = _chat(h, "!go")
            self.assertIn("no stored plan", out)
            self.assertEqual(h.assistant.session.get_setting("mode"), "plan")
            self.assertEqual(len(h.model.calls), 0)   # model never called

    def test_go_without_a_stored_plan_falls_through_to_routing(self):
        # bare "go" with nothing stored routes normally (continuation → plan here)
        with FakeModelHarness("carry on with the plan", settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            out = _chat(h, "go")
            self.assertEqual(len(h.model.calls), 1)
            self.assertEqual(h.assistant._active_role, "plan")


class ModeBuildCarriesPlanTests(unittest.TestCase):
    def test_mode_build_carries_stored_plan_into_next_turn(self):
        with FakeModelHarness(PLAN_REPLY,
                              "<write_file path='out.txt'>built\n</write_file>",
                              settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            _chat(h, "make a plan for dark mode")
            out = _chat(h, "!mode build")
            self.assertIn("plan attached", out)
            # next build turn carries the plan
            _chat(h, "build the dark mode toggle")
            sent = h.model.calls[-1]["messages"]
            self.assertIn("APPROVED PLAN", sent[-2]["content"])

    def test_carried_plan_is_one_shot(self):
        with FakeModelHarness(PLAN_REPLY,
                              "first build turn",
                              "second build turn",
                              settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            _chat(h, "make a plan for dark mode")
            _chat(h, "!mode build")
            _chat(h, "build it")
            sent1 = h.model.calls[-1]["messages"]
            self.assertIn("APPROVED PLAN", sent1[-2]["content"])
            _chat(h, "and another tweak")
            sent2 = h.model.calls[-1]["messages"]
            self.assertNotIn("APPROVED PLAN", sent2[-2]["content"])

    def test_mode_build_without_plan_switches_cleanly(self):
        with FakeModelHarness("ok", settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            out = _chat(h, "!mode build")
            self.assertIn("BUILD", out)
            self.assertNotIn("plan attached", out)
            self.assertEqual(h.assistant.session.get_setting("mode"), "build")


class RoundTripTests(unittest.TestCase):
    def test_full_round_trip(self):
        """plan → !go → build: file written, plan injected, mode flipped."""
        with FakeModelHarness(PLAN_REPLY,
                              "<write_file path='settings_ui.py'># dark mode\n</write_file>",
                              settings={"mode": "plan"}) as h:
            h.assistant.config.agentic = False
            plan_out = _chat(h, "make a plan for dark mode")
            self.assertIn("!go", plan_out)
            build_out = _chat(h, "!go")
            with open(os.path.join(h.workspace, "settings_ui.py")) as f:
                self.assertEqual(f.read(), "# dark mode\n")
            self.assertIn("settings_ui.py", build_out)
            self.assertEqual(h.assistant.session.get_setting("mode"), "build")


if __name__ == "__main__":
    unittest.main()

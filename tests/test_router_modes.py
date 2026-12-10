"""Table-driven router tests for auto mode (the mode-gate matrix companion).

Auto routing rules under test:
- implementation work → build
- short "carry on" messages → the PREVIOUS active role
- casual chatter → chat
- review imperatives → review
- plan asks → plan
- auto never promotes plan→build on a continuation phrase (approval is !go / !mode build)
- the visible prompt shows mode/tier/role
"""
from __future__ import annotations

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402
from ai.roles import (is_casual_message, is_continuation_message,
                      is_review_request, is_plan_request)
from tests.fake_model import FakeModelHarness  # noqa: E402


def _resolve(harness, text, previous=None):
    if previous is not None:
        harness.assistant._active_role = previous
    return harness.assistant._resolve_turn_role(text, "")


class DetectorTests(unittest.TestCase):
    def test_continuation_phrases(self):
        for phrase in ("fix it", "yes do it", "continue", "go ahead",
                       "keep going", "go on", "do it", "proceed", "yes", "go"):
            self.assertTrue(is_continuation_message(phrase), phrase)
            self.assertTrue(is_continuation_message(phrase + " please"), phrase + " please")
        for phrase in ("fix it later tonight", "continue"):
            self.assertTrue(is_continuation_message(phrase))
        for phrase in ("fix the tests", "add dark mode",
                       "yes we should definitely refactor this whole module and also",
                       "go to the store", "going forward we should rewrite"):
            self.assertFalse(is_continuation_message(phrase), phrase)

    def test_review_requests(self):
        for phrase in ("review this", "review this please", "please review my code",
                       "can you review this?", "could you review the diff",
                       "audit this", "critique my implementation"):
            self.assertTrue(is_review_request(phrase), phrase)
        for phrase in ("add a review feature to the page", "the review is done",
                       "write a function that reviews input"):
            self.assertFalse(is_review_request(phrase), phrase)

    def test_plan_requests(self):
        for phrase in ("make a plan for the migration", "make a plan for x",
                       "create a plan", "draft a plan for the rewrite",
                       "write a plan to add dark mode", "can you make a plan for this?",
                       "put together a plan for the api", "plan the refactor",
                       "plan for the database migration",
                       "plan", "plan out the new module"):
            self.assertTrue(is_plan_request(phrase), phrase)
        for phrase in ("add a plan for the meeting",
                       "implement the plan", "add dark mode",
                       "write the implementation"):
            self.assertFalse(is_plan_request(phrase), phrase)

    def test_casual_includes_file_curiosity(self):
        for phrase in ("thx", "hello", "hey", "what does utils.py do",
                       "what does utils.py do?", "whats utils.py do?",
                       "what is this", "thanks for the help"):
            self.assertTrue(is_casual_message(phrase), phrase)
        for phrase in ("what does the fix do", "what does the build script do"):
            # code-word present → real work or code question, never casual-gate
            self.assertFalse(is_casual_message(phrase), phrase)


class AutoRouteTableTests(unittest.TestCase):
    def _harness(self):
        h = FakeModelHarness("ok", settings={"mode": "auto"})
        h.__enter__()
        self.addCleanup(h.__exit__, None, None, None)
        return h

    def test_table(self):
        h = self._harness()
        cases = [
            # (message, previous_role, expected)
            ("add dark mode", None, "build"),
            ("add dark mode", "chat", "build"),
            ("implement the login flow", None, "build"),
            ("write a game loop", None, "build"),
            ("fix it", "build", "build"),
            ("fix it", "chat", "chat"),
            ("fix it", "plan", "plan"),
            ("yes do it", "build", "build"),
            ("yes do it", "plan", "plan"),
            ("continue", "plan", "plan"),
            ("continue", "build", "build"),
            ("go ahead", "plan", "plan"),
            ("go ahead", "chat", "chat"),
            ("yes", "plan", "plan"),
            ("thx", None, "chat"),
            ("hello", None, "chat"),
            ("what does utils.py do", None, "chat"),
            ("what does utils.py do", "build", "chat"),
            ("review this", None, "review"),
            ("review this", "build", "review"),
            ("review this", "plan", "review"),
            ("can you review my changes?", None, "review"),
            ("add a review feature to the page", None, "build"),
            ("make a plan for the migration", None, "plan"),
            ("make a plan for x", "build", "plan"),
            ("make a plan for the migration", "review", "plan"),
        ]
        for message, previous, expected in cases:
            with self.subTest(message=message, previous=previous):
                self.assertEqual(_resolve(h, message, previous), expected)

    def test_plan_never_auto_promotes_to_build_across_approvals(self):
        h = self._harness()
        # Turn 1: ask for a plan → plan
        role = _resolve(h, "make a plan for the migration")
        self.assertEqual(role, "plan")
        # Turn 2+: every bare continuation keeps plan — approval is !go / !mode build only
        for message in ("go ahead", "yes do it", "yes", "continue", "do it", "proceed", "go"):
            role = _resolve(h, message, previous="plan")
            self.assertEqual(role, "plan", f"plan auto-promoted to build on {message!r}")

    def test_explicit_mode_wins_over_table(self):
        with FakeModelHarness("ok", settings={"mode": "plan"}) as h:
            self.assertEqual(_resolve(h, "add dark mode"), "plan")
            self.assertEqual(_resolve(h, "thx"), "plan")
        with FakeModelHarness("ok", settings={"mode": "review"}) as h:
            self.assertEqual(_resolve(h, "add dark mode"), "review")
        with FakeModelHarness("ok", settings={"mode": "chat"}) as h:
            self.assertEqual(_resolve(h, "make a plan for x"), "chat")
        with FakeModelHarness("ok", settings={"mode": "build"}) as h:
            self.assertEqual(_resolve(h, "thx"), "build")

    def test_attachments_force_build(self):
        h = self._harness()
        self.assertEqual(h.assistant._resolve_turn_role("hello", "@file.py snippet"), "build")

    def test_two_turn_plan_sequence_stays_plan(self):
        h = self._harness()
        role1 = _resolve(h, "make a plan for the migration")
        h.assistant._active_role = role1
        role2 = _resolve(h, "go ahead")
        self.assertEqual((role1, role2), ("plan", "plan"))


class PromptTests(unittest.TestCase):
    def _prompt(self, h, workspace_label):
        return main.get_prompt(h.assistant)

    def test_auto_prompt_shows_mode_tier_and_role(self):
        with FakeModelHarness("ok", settings={"mode": "auto"}) as h:
            h.assistant._active_role = "build"
            prompt = re.sub(r"\x1b\[[0-9;]*m", "", main.get_prompt(h.assistant))
            self.assertRegex(prompt, r"\[Auto \w+ \. build\]")
            self.assertIn(os.path.basename(h.workspace) or "project", prompt)
            self.assertTrue(prompt.rstrip().endswith(">"))

    def test_auto_prompt_reflects_previous_role(self):
        with FakeModelHarness("ok", settings={"mode": "auto"}) as h:
            h.assistant._active_role = "plan"
            prompt = re.sub(r"\x1b\[[0-9;]*m", "", main.get_prompt(h.assistant))
            self.assertIn(". plan]", prompt)

    def test_explicit_mode_prompt(self):
        with FakeModelHarness("ok", settings={"mode": "plan"}) as h:
            prompt = re.sub(r"\x1b\[[0-9;]*m", "", main.get_prompt(h.assistant))
            self.assertRegex(prompt, r"\[Plan \w+\]")
            self.assertNotIn(". plan", prompt)

    def test_free_tier_shown_for_free_models(self):
        from ai.router import get_active_model
        if not get_active_model().lower().endswith(":free") and get_active_model().lower() != "openrouter/free":
            self.skipTest("active model is not a free-tier model")
        with FakeModelHarness("ok", settings={"mode": "auto"}) as h:
            prompt = re.sub(r"\x1b\[[0-9;]*m", "", main.get_prompt(h.assistant))
            self.assertIn("[Auto Free .", prompt)


if __name__ == "__main__":
    unittest.main()

"""!compact (force-fold + model summarize) and !retry (re-run last turn)."""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai.assistant as assistant_module  # noqa: E402
from ai.router import get_active_model  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402


def _seed_history(h, pairs=3):
    for i in range(pairs):
        h.assistant.history.append({"role": "user", "content": f"task number {i}"})
        h.assistant.history.append({"role": "assistant", "content": f"did task number {i}"})


class CompactTests(unittest.TestCase):
    def test_empty_history_is_a_no_op(self):
        with FakeModelHarness() as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("!compact")
            self.assertIn("nothing to compact", out)

    def test_folds_every_pair_into_digest(self):
        with FakeModelHarness() as h:
            _seed_history(h, 3)
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("!compact")
            self.assertIn("compacted 3 exchange(s)", out)
            self.assertEqual(h.assistant.history, [])
            digest = "\n".join(h.assistant._digest)
            self.assertIn("task number 0", digest)
            self.assertIn("did task number 2", digest)

    def test_model_pass_summarizes_and_honors_focus(self):
        with FakeModelHarness("Decided: keep monkeys. Wrote src/x.py.") as h:
            _seed_history(h, 4)
            with patch.object(assistant_module, "DIGEST_MIN_ENTRIES", 2):
                with redirect_stdout(io.StringIO()):
                    out = h.assistant.chat("!compact keep the monkey decision")
            self.assertIn("compacted 4 exchange(s)", out)
            self.assertIn("model-summarized", out)
            self.assertEqual(len(h.assistant._digest), 1)
            self.assertIn("session summary", h.assistant._digest[0])
            prompt = h.model.calls[-1]["messages"][-1]["content"]
            self.assertIn("keep the monkey decision", prompt)

    def test_model_failure_keeps_deterministic_notes(self):
        with FakeModelHarness() as h:
            _seed_history(h, 3)
            with patch.object(assistant_module, "DIGEST_MIN_ENTRIES", 2), \
                 patch.object(assistant_module, "call_resilient",
                              side_effect=RuntimeError("boom")):
                with redirect_stdout(io.StringIO()):
                    out = h.assistant.chat("!compact")
            self.assertIn("compacted 3 exchange(s)", out)
            self.assertIn("kept verbatim", out)
            self.assertTrue(any("task number 0" in l for l in h.assistant._digest))


class RetryTests(unittest.TestCase):
    def test_nothing_to_retry_without_history(self):
        with FakeModelHarness() as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("!retry")
            self.assertIn("nothing to retry", out)

    def test_reruns_last_user_turn_and_replaces_attempt(self):
        with FakeModelHarness("first answer", "second answer") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("write the docs for the parser")
            self.assertEqual(h.model.calls[-1]["messages"][-1]["content"],
                             "write the docs for the parser")
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("!retry")
            self.assertIn("second answer", out)
            self.assertEqual(len(h.model.calls), 2)
            users = [m for m in h.assistant.history if m["role"] == "user"]
            asst = [m for m in h.assistant.history if m["role"] == "assistant"]
            self.assertEqual([m["content"] for m in users], ["write the docs for the parser"])
            self.assertIn("second answer", asst[-1]["content"])
            self.assertNotIn("first answer", asst[-1]["content"])

    def test_invalid_pin_leaves_history_untouched(self):
        with FakeModelHarness("first answer") as h:
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("do the thing")
            before = list(h.assistant.history)
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("!retry zzz-not-a-key")
            self.assertIn("[invalid]", out)
            self.assertEqual(h.assistant.history, before)

    def test_valid_pin_applies_to_this_turn_only(self):
        with FakeModelHarness("first answer", "pinned answer") as h:
            original_model = get_active_model()
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("make a plan")
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!retry 2")
            self.assertEqual(len(h.model.calls), 2)
            self.assertEqual(h.model.calls[-1]["model"],
                             assistant_module.MODELS["2"]["id"])
            self.assertEqual(get_active_model(), original_model)


if __name__ == "__main__":
    unittest.main()

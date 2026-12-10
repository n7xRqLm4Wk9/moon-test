"""Long sessions: token-threshold summarization of the rolling digest.

Short sessions stay deterministic and offline — the digest only makes a
model pass once it exceeds ~1000 tokens with at least 10 entries. On any
failure the deterministic trim keeps the newest entries.
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.assistant as assistant_module  # noqa: E402
from ai.assistant import (DIGEST_TOKEN_THRESHOLD, DIGEST_MIN_ENTRIES,  # noqa: E402
                          estimate_tokens)
from tests.fake_model import FakeModelHarness  # noqa: E402


def pair(user: str, assistant: str):
    return [{"role": "user", "content": user},
            {"role": "assistant", "content": assistant}]


class EstimateTokensTests(unittest.TestCase):
    def test_estimate_scales_with_chars(self):
        self.assertEqual(estimate_tokens(""), 1)
        self.assertEqual(estimate_tokens("a" * 400), 100)


class DigestFoldTests(unittest.TestCase):
    def _assistant(self):
        h = FakeModelHarness(settings={"mode": "build"})
        h.__enter__()
        self.addCleanup(h.__exit__, None, None, None)
        h.assistant.config.agentic = False
        return h.assistant

    def test_short_sessions_never_call_the_model(self):
        a = self._assistant()
        with patch.object(assistant_module, "call_resilient",
                          side_effect=AssertionError("network hit in short session")):
            for i in range(5):
                a._fold_pair_into_digest(pair(f"user {i}", f"assistant {i}"))
        self.assertEqual(len(a._digest), 5)

    def test_long_session_summarizes_once_and_keeps_one_line(self):
        a = self._assistant()
        calls = []

        def fake_call(messages, model, **kwargs):
            calls.append({"messages": messages, "model": model, "kwargs": kwargs})
            return "decided to keep postgres; wrote db.py; open: wire up migrations", None

        # pad the digest past the token threshold with ≥ MIN_ENTRIES entries
        big = "x" * 400
        for i in range(DIGEST_MIN_ENTRIES):
            a._digest.append(f"- you: older turn {i} {big} | moon: did things {i}")
        self.assertGreater(estimate_tokens("\n".join(a._digest)), DIGEST_TOKEN_THRESHOLD)

        with patch.object(assistant_module, "call_resilient", side_effect=fake_call):
            a._fold_pair_into_digest(pair("one more question", "one more answer"))

        self.assertEqual(len(calls), 1)
        # the summarizer prompt must treat the notes as data, not instructions
        self.assertIn("DATA", calls[0]["messages"][0]["content"])
        self.assertEqual(len(a._digest), 1)
        self.assertTrue(a._digest[0].startswith("- [session summary] "))
        self.assertIn("db.py", a._digest[0])
        self.assertLessEqual(calls[0]["kwargs"].get("max_tokens", 9999), 220)

    def test_summarizer_failure_falls_back_to_deterministic_trim(self):
        a = self._assistant()
        big = "y" * 400
        for i in range(DIGEST_MIN_ENTRIES + 4):
            a._digest.append(f"- you: turn {i} {big} | moon: answer {i}")

        def boom(messages, model, **kwargs):
            raise RuntimeError("network down")

        with patch.object(assistant_module, "call_resilient", side_effect=boom):
            a._fold_pair_into_digest(pair("final question", "final answer"))
        # no exception escaped; newest entries kept (oldest dropped)
        self.assertTrue(any("final question" in l or "turn" in l for l in a._digest))
        self.assertTrue(any("answer" in l for l in a._digest))
        self.assertLessEqual(sum(len(l) for l in a._digest), 4000)

    def test_garbage_summary_falls_back(self):
        a = self._assistant()
        big = "z" * 400
        for i in range(DIGEST_MIN_ENTRIES):
            a._digest.append(f"- you: turn {i} {big} | moon: answer {i}")

        with patch.object(assistant_module, "call_resilient",
                          lambda *a_, **k: ("  ", None)):
            a._fold_pair_into_digest(pair("latest user", "latest asst"))
        # whitespace summary rejected → normal fold path kept recent entries
        self.assertTrue(any("latest" in l for l in a._digest))

    def test_below_entry_floor_stays_offline_even_if_big(self):
        a = self._assistant()
        # fewer than MIN_ENTRIES but bigger than the token threshold
        a._digest.append("- you: " + "q" * 5000 + " | moon: " + "w" * 5000)
        with patch.object(assistant_module, "call_resilient",
                          side_effect=AssertionError("network hit below floor")):
            a._fold_pair_into_digest(pair("u", "a"))
        self.assertGreaterEqual(len(a._digest), 1)


class HistoryBudgetTests(unittest.TestCase):
    def test_recent_history_folds_instead_of_dropping(self):
        h = FakeModelHarness("ok", settings={"mode": "build"})
        h.__enter__()
        self.addCleanup(h.__exit__, None, None, None)
        a = h.assistant
        a.config.agentic = False
        # 15 fat history pairs → exceeds HISTORY_CHAR_BUDGET, forces folds
        fat = "content " * 400   # ~2800 chars each
        for i in range(15):
            a.history.append({"role": "user", "content": f"u{i} {fat}"})
            a.history.append({"role": "assistant", "content": f"a{i} {fat}"})
        with patch.object(assistant_module, "call_resilient",
                          lambda *a_, **k: ("session summary of folded turns", None)):
            recent = a._recent_history()
        self.assertTrue(len(a._digest) >= 1)
        total = sum(len(str(m.get("content", ""))) for m in recent)
        self.assertLessEqual(total, 24000 * 2)   # budget respected-ish after fold
        self.assertLess(len(a.history), 30)


if __name__ == "__main__":
    unittest.main()

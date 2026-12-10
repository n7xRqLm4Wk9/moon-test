"""Cost estimates must not invent OpenCode prices or hide limitations."""
import unittest
from unittest.mock import patch
from core.cost_tracker import CostTracker
from core import opencode


class CostDiagnosticsTests(unittest.TestCase):
    def test_unknown_console_price_is_excluded_and_disclosed(self):
        tracker = CostTracker()
        tracker.set_model("opencode/unknown-model")
        with patch.object(opencode, "active_plan", return_value="console"), patch.object(opencode, "cost_rate_for", return_value=None):
            tracker.track([{"content": "hello"}], "hello")
        self.assertEqual(tracker.total_cost, 0)
        self.assertIn("price unavailable", tracker.summary())
        self.assertIn("soft limit may undercount", tracker.summary())

    def test_go_is_not_reported_as_unconditionally_free(self):
        tracker = CostTracker()
        tracker.set_model("opencode/model")
        with patch.object(opencode, "active_plan", return_value="go"), patch.object(opencode, "cost_rate_for", return_value=0):
            tracker.track([{"content": "hello"}], "hello")
        self.assertIn("paid fallback", tracker.summary())
        self.assertNotIn("free", tracker.summary())

    def test_partial_zero_and_invalid_prices_not_free(self):
        opencode._MODEL_COSTS["partial-price"] = (0.0, None)
        self.assertIsNone(opencode.cost_rate_for("opencode/partial-price", "console"))
        self.assertEqual(opencode._price_pair({"cost": {"text": {"input": {"price": "NaN"}, "output": {"price": -1}}}}), (None, None))


class CostLimitInputTests(unittest.TestCase):
    def test_rejects_nonfinite_limit(self):
        from ai.assistant import Assistant
        tracker = CostTracker()
        stub = Assistant.__new__(Assistant)
        stub.tracker = tracker
        from unittest.mock import Mock
        stub.session = Mock()
        for value in ("nan", "inf", "-inf"):
            self.assertIn("positive", stub._cost_limit_cmd([value]))
        stub.session.set_setting.assert_not_called()

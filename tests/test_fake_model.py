"""End-to-end-ish tests with a fake model — no network anywhere."""
import importlib
import os
import sys
import unittest
from unittest.mock import mock_open, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.fake_model import FakeModelHarness  # noqa: E402


class TestFakeModelHarness(unittest.TestCase):
    def test_process_applies_a_write_tag(self):
        with FakeModelHarness(
            '<write_file path="a.py">print("hi")\n</write_file>'
        ) as h:
            out, wrote = h.assistant._process(h.model("ignored")[0])
            self.assertEqual(wrote, [("a.py", 1)])
            with open(os.path.join(h.workspace, "a.py")) as f:
                self.assertEqual(f.read(), 'print("hi")\n')
            self.assertIn("a.py", out)

    def test_chat_routes_commands_without_spending_a_call(self):
        with FakeModelHarness("done") as h:
            h.assistant.config.agentic = False
            out = h.assistant.chat("!status")
            self.assertIn("model", out.lower())
            self.assertEqual(len(h.model.calls), 0)
            h.assistant.chat("!comand")
            self.assertEqual(len(h.model.calls), 0)
            h.assistant.chat("please add a feature")
            self.assertEqual(len(h.model.calls), 1)

    def test_api_server_uses_constant_time_secret_check(self):
        with patch.dict(os.environ, {"MOON_API_SECRET": "unit-secret"}):
            import api_server

        class Handler:
            def __init__(self, token):
                self.headers = {"Authorization": "Bearer " + token}

        with patch.object(api_server, "API_SECRET", "unit-secret"):
            self.assertTrue(api_server.Handler._authorized(Handler("unit-secret")))
            self.assertFalse(api_server.Handler._authorized(Handler("unit-secre")))
            self.assertFalse(api_server.Handler._authorized(Handler("")))

    def test_telegram_bot_uses_the_chat_id_allowlist(self):
        with patch("builtins.open", mock_open(read_data='TELEGRAM_BOT_TOKEN=x\nTELEGRAM_CHAT_ID=42\n')), \
             patch.dict(os.environ, {}, clear=True):
            sys.modules.pop("telegram_bot", None)
            bot = importlib.import_module("telegram_bot")
        self.assertTrue(bot.chat_allowed(42, "42"))
        self.assertFalse(bot.chat_allowed(43, "42"))
        self.assertFalse(bot.APPROVE_REMOTE_COMMANDS)


if __name__ == "__main__":
    unittest.main()

"""Default chat mode and explicit-only test and analysis commands."""
from __future__ import annotations

import contextlib
import io
import unittest
from unittest.mock import patch

from tests.fake_model import FakeModelHarness


class ChatDefaultsTests(unittest.TestCase):
    def test_default_chat_and_persisted_auto(self):
        with FakeModelHarness("hello") as h:
            self.assertEqual(h.assistant.mode, "chat")
            self.assertEqual(h.assistant._resolve_turn_role("create a file"), "chat")
        with FakeModelHarness("hello", settings={"mode": "auto"}) as h:
            self.assertEqual(h.assistant._resolve_turn_role("create a file"), "build")

    def test_test_keywords_do_not_run_tests(self):
        with FakeModelHarness("Let's discuss tests.", settings={"mode": "build"}) as h:
            with patch("ai.assistant.run_tests") as run, contextlib.redirect_stdout(io.StringIO()):
                h.assistant.chat("please run tests")
            run.assert_not_called()
            self.assertTrue(h.model.calls)

    def test_analysis_keywords_do_not_scan_folder(self):
        with FakeModelHarness("Let's discuss the project.", settings={"mode": "build"}) as h:
            with patch.object(h.assistant, "_analyse_cmd") as analyse, contextlib.redirect_stdout(io.StringIO()):
                h.assistant.chat("analyse this project")
            analyse.assert_not_called()
            self.assertTrue(h.model.calls)

    def test_explicit_commands_still_dispatch(self):
        with FakeModelHarness() as h:
            with patch.object(h.assistant, "_run_tests_cmd", return_value="tests") as run:
                self.assertEqual(h.assistant.chat("!test"), "tests")
                run.assert_called_once_with()
            with patch.object(h.assistant, "_analyse_cmd", return_value="analysis") as analyse:
                self.assertEqual(h.assistant.chat("!analyse"), "analysis")
                analyse.assert_called_once_with(None)

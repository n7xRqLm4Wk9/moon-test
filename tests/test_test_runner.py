"""Regression tests: test success must come from the exit code, not output text."""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import test_runner  # noqa: E402


class TestTestRunner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = os.path.join(self.tmp.name, "project")
        os.makedirs(self.ws)
        with open(os.path.join(self.ws, "test_demo.py"), "w") as f:
            f.write("def test_ok(): pass\n")

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def _proc(code, text):
        return SimpleNamespace(returncode=code, stdout=text, stderr="")

    def test_detect_cmd_has_no_output_pipeline(self):
        cmd = test_runner.detect_test_cmd(self.ws)
        self.assertIsNotNone(cmd)
        self.assertNotIn("| head", cmd)
        self.assertNotIn("| tail", cmd)

    def test_failure_exit_code_wins_over_success_words(self):
        output = "3 passed, ok, PASSED\nsome error text"
        with patch.object(test_runner.subprocess, "run",
                          return_value=self._proc(1, output)):
            result = test_runner.run_tests(self.ws)
        self.assertEqual(result["failed"], 1)
        self.assertFalse(test_runner.tests_ran_and_passed(result))

    def test_zero_exit_wins_over_error_words(self):
        with patch.object(test_runner.subprocess, "run",
                          return_value=self._proc(0, "0 failed, ERROR in a warning")):
            result = test_runner.run_tests(self.ws)
        self.assertEqual(result["failed"], 0)
        self.assertTrue(test_runner.tests_ran_and_passed(result))

    def test_no_runner_is_not_a_pass(self):
        empty = os.path.join(self.tmp.name, "empty")
        os.makedirs(empty)
        result = test_runner.run_tests(empty)
        self.assertIsNone(result["cmd"])
        self.assertFalse(test_runner.tests_ran_and_passed(result))
        self.assertIn("no tests", test_runner.format_test_result(result))

    def test_specific_test_uses_exit_code(self):
        with patch.object(test_runner.subprocess, "run",
                          return_value=self._proc(2, "passed ok")):
            result = test_runner.run_specific_test("test_demo.py", self.ws)
        self.assertEqual(result["failed"], 1)


if __name__ == "__main__":
    unittest.main()

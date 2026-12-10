"""Fixed internal verification tools — core/verify.py and their gates.

Covers: syntax checks (.py/.js/.html/.css), consistency gate, project-test
gate, fusion's deterministic FAIL-before-model verdict, the assistant
post-write verification gate, and the REVIEW role's evidence injection.
"""
from __future__ import annotations

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import core.verify as verify  # noqa: E402
import core.test_runner as test_runner  # noqa: E402
import ai.fusion as fusion_module  # noqa: E402
import ai.assistant as assistant_module  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402


class SyntaxCheckTests(unittest.TestCase):
    def test_python_ok(self):
        r = verify.check_syntax("a.py", "x = 1\n")
        self.assertEqual(r["status"], "pass")

    def test_python_syntax_error_fails_with_line(self):
        r = verify.check_syntax("a.py", "def broken(:\n")
        self.assertEqual(r["status"], "fail")
        self.assertIn("line", r["detail"])

    def test_html_ok(self):
        r = verify.check_syntax("a.html", "<html><body><div>hi</div></body></html>")
        self.assertEqual(r["status"], "pass")

    def test_html_mismatched_close_fails(self):
        r = verify.check_syntax("a.html", "<html><body><div></body></html>")
        self.assertEqual(r["status"], "fail")

    def test_html_unclosed_tag_fails(self):
        r = verify.check_syntax("a.html", "<html><body><div>text")
        self.assertEqual(r["status"], "fail")

    def test_html_void_elements_do_not_fail(self):
        r = verify.check_syntax("a.html", '<html><body><br><img src="x.png"><input></body></html>')
        self.assertEqual(r["status"], "pass")

    def test_css_ok(self):
        r = verify.check_syntax("a.css", "body { margin: 0; }\n.a { color: red; }\n")
        self.assertEqual(r["status"], "pass")

    def test_css_unbalanced_brace_fails(self):
        r = verify.check_syntax("a.css", "body { margin: 0;\n")
        self.assertEqual(r["status"], "fail")

    def test_css_extra_brace_fails(self):
        r = verify.check_syntax("a.css", "body {}}\n")
        self.assertEqual(r["status"], "fail")

    def test_unknown_extension_skips(self):
        r = verify.check_syntax("a.txt", "hello")
        self.assertEqual(r["status"], "skip")

    def test_node_check_when_node_present(self):
        import shutil
        if not shutil.which("node"):
            self.skipTest("node not installed")
        self.assertEqual(verify.check_syntax("a.js", "const a = 1;\n")["status"], "pass")
        self.assertEqual(verify.check_syntax("a.js", "const = ;\n")["status"], "fail")

    def test_node_check_skips_without_node(self):
        with patch.object(verify.shutil, "which", return_value=None):
            r = verify.check_syntax("a.js", "const = ;\n")
        self.assertEqual(r["status"], "skip")


class VerifyRunTests(unittest.TestCase):
    def _ws(self, files):
        import tempfile, shutil
        ws = tempfile.mkdtemp(prefix="moon-verify-test-")
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        for rel, content in files.items():
            full = os.path.join(ws, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as f:
                f.write(content)
        return ws

    def test_clean_web_set_passes(self):
        ws = self._ws({})
        written = {
            "index.html": '<html><body><div id="x"></div></body></html>',
            "app.js": "const el = document.getElementById('x');\n",
        }
        with patch.object(test_runner, "run_tests",
                          return_value={"cmd": None, "passed": 0, "failed": 0, "output": ""}):
            report = verify.verify_run(root=ws, written=written, run_project_tests=False)
        self.assertTrue(report["ok"], report)

    def test_python_syntax_error_fails_run(self):
        ws = self._ws({})
        with patch.object(test_runner, "run_tests",
                          return_value={"cmd": None, "passed": 0, "failed": 0, "output": ""}):
            report = verify.verify_run(root=ws, written={"a.py": "def broken(:\n"},
                                       run_project_tests=False)
        self.assertFalse(report["ok"])
        fails = [c for c in report["checks"] if c["status"] == "fail"]
        self.assertTrue(any(c["name"] == "syntax:a.py" for c in fails))

    def test_inconsistent_web_set_fails_run(self):
        ws = self._ws({})
        written = {
            "index.html": '<html><body><script src="script.js"></script></body></html>',
            "game.js": "console.log(1)\n",
        }
        with patch.object(test_runner, "run_tests",
                          return_value={"cmd": None, "passed": 0, "failed": 0, "output": ""}):
            report = verify.verify_run(root=ws, written=written, run_project_tests=False)
        self.assertFalse(report["ok"])
        kinds = [c for c in report["checks"] if c["name"] == "consistency"]
        self.assertEqual(kinds[0]["status"], "fail")

    def test_project_tests_fail_gates_run(self):
        ws = self._ws({})
        with patch("core.test_runner.run_tests",
                   lambda ws_: {"cmd": "python -m pytest -x -q", "passed": 0,
                                "failed": 1, "output": "1 failed"}):
            report = verify.verify_run(root=ws, written={"a.py": "x = 1\n"},
                                       run_project_tests=True)
        self.assertFalse(report["ok"])
        tests = [c for c in report["checks"] if c["name"] == "tests"][0]
        self.assertEqual(tests["status"], "fail")

    def test_project_tests_no_runner_is_skip_not_fail(self):
        ws = self._ws({})
        with patch("core.test_runner.run_tests",
                   lambda ws_: {"cmd": None, "passed": 0, "failed": 0,
                                "output": "no test runner detected"}):
            report = verify.verify_run(root=ws, written={"a.py": "x = 1\n"},
                                       run_project_tests=True)
        self.assertTrue(report["ok"])
        tests = [c for c in report["checks"] if c["name"] == "tests"][0]
        self.assertEqual(tests["status"], "skip")

    def test_report_format_marks_every_check(self):
        report = {"ok": False, "checks": [
            {"name": "a", "status": "pass", "detail": ""},
            {"name": "b", "status": "fail", "detail": "boom"},
            {"name": "c", "status": "skip", "detail": ""},
        ]}
        out = verify.format_report(report)
        self.assertIn("✓ a", out)
        self.assertIn("✗ b: boom", out)
        self.assertIn("– c", out)


class FusionVerifyGateTests(unittest.TestCase):
    def _run_fusion(self, tmp, executor_reply, review_flag):
        plan_raw = '<subtask file="broken.py">write it</subtask>'

        def fake_openrouter(msgs, model, **kwargs):
            content = msgs[0]["content"]
            if "VERIFICATION" in content.upper() or "FIRST line" in content:
                review_flag.append(True)
                return "PASS"
            return plan_raw

        def fake_resilient(msgs, model, **kwargs):
            return executor_reply, None

        f = fusion_module.Fusion()
        f.workspace = tmp
        import unittest.mock as mock
        with mock.patch.object(fusion_module, "call_openrouter", fake_openrouter), \
             mock.patch.object(fusion_module, "call_resilient", fake_resilient):
            try:
                f.run("write it", "", "")
                return "no-error"
            except fusion_module.FusionError as e:
                return str(e)

    def test_syntax_error_fails_verdict_before_model_call(self):
        import tempfile, shutil
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        review_flag = []
        result = self._run_fusion(tmp, '<write_file path="broken.py">def broken(:\n</write_file>', review_flag)
        self.assertIn("fixed-tool verification FAIL", result)
        self.assertEqual(review_flag, [], "static gate must run before the model verify")

    def test_clean_work_reaches_model_verdict(self):
        import tempfile, shutil
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        review_flag = []
        result = self._run_fusion(tmp, '<write_file path="okfile.py">x = 1\n</write_file>', review_flag)
        self.assertEqual(review_flag, [True])
        self.assertEqual(result, "no-error")


class AssistantPostWriteGateTests(unittest.TestCase):
    def test_syntax_error_in_written_file_fails_output_gate(self):
        with FakeModelHarness('<write_file path="broken.py">def broken(:\n</write_file>') as h:
            h.assistant.config.agentic = False
            with patch.object(assistant_module, "verify_run",
                              lambda **kwargs: {
                                  "ok": False,
                                  "checks": [{"name": "syntax:broken.py",
                                              "status": "fail",
                                              "detail": "invalid syntax (line 1)"}]}):
                with redirect_stdout(io.StringIO()):
                    out = h.assistant.chat("write a file called widget.py")
        self.assertIn("VERIFICATION FAILED", out)
        self.assertIn("syntax:broken.py", out)

    def test_clean_write_passes_output_gate(self):
        with FakeModelHarness('<write_file path="okfile.py">x = 1\n</write_file>') as h:
            h.assistant.config.agentic = False
            report = {"ok": True,
                      "checks": [{"name": "syntax:okfile.py", "status": "pass", "detail": "compile() ok"},
                                 {"name": "consistency", "status": "pass", "detail": "ok"},
                                 {"name": "tests", "status": "skip", "detail": "no runner"}]}
            captured = {}

            def fake_verify_run(**kwargs):
                captured.update(kwargs)
                return report

            with patch.object(assistant_module, "verify_run", fake_verify_run):
                with redirect_stdout(io.StringIO()):
                    out = h.assistant.chat("write a file called okfile.py")
        self.assertNotIn("VERIFICATION FAILED", out)
        self.assertEqual(captured["written"], {"okfile.py": "x = 1\n"})
        self.assertTrue(captured["run_project_tests"])

    def test_review_turn_gets_evidence_and_trailer(self):
        with FakeModelHarness("the diff looks fine to me",
                              settings={"mode": "review"}) as h:
            h.assistant.config.agentic = False
            report = {"ok": False,
                      "checks": [{"name": "tests", "status": "fail",
                                  "detail": "python -m pytest -x -q — 1 failed"}]}
            with patch.object(assistant_module, "verify_run", lambda **kw: report):
                with redirect_stdout(io.StringIO()):
                    out = h.assistant.chat("review this")
        # evidence was injected into the prompt as ground truth
        sent = h.model.calls[0]["messages"]
        evidence_msgs = [m for m in sent
                         if "FIXED TOOL EVIDENCE" in str(m.get("content"))]
        self.assertTrue(evidence_msgs, "fixed-tool evidence was not injected")
        self.assertIn("python -m pytest", evidence_msgs[0]["content"])
        # and Moon appended its own verdict trailer
        self.assertIn("fixed tools", out)
        self.assertIn("VERIFICATION FAILED", out)


if __name__ == "__main__":
    unittest.main()

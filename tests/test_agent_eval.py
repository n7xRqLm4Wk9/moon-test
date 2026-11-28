"""Golden-task eval: Moon's agent loop end-to-end, offline and deterministic.

Unlike the fake-model unit tests (which assert routing/parsing), these drive
the whole loop for small, realistic coding tasks — the model must inspect,
act, and verify through Moon's real command execution and real filesystem.
The scripted model only decides *what* to reply, never *how* Moon executes
it, so a regression anywhere in the loop (guards, parser, observe→continue,
receipts) fails here even if unit pieces still pass in isolation.
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.assistant as assistant_module  # noqa: E402


class ScriptedModel:
    """A callable fake model that decides from the message transcript."""

    def __init__(self, fn):
        self.fn = fn
        self.calls = []

    def __call__(self, messages, model=None, **kwargs):
        self.calls.append({"messages": messages, "model": model, "kwargs": kwargs})
        return self.fn(self.calls), None


def transcript(calls) -> str:
    parts = []
    for call in calls:
        for msg in call["messages"]:
            parts.append(str(msg.get("content", "")))
    return "\n".join(parts)


class EvalHarness:
    def __init__(self, script_fn):
        self.model = ScriptedModel(script_fn)
        self.workspace = tempfile.mkdtemp(prefix="moon-agent-eval-")
        self._state_dir = tempfile.mkdtemp(prefix="moon-moon-home-")

    def __enter__(self):
        self._patchers = [
            patch.object(assistant_module, "SessionStore", lambda: _NullStore()),
            patch.object(assistant_module, "UndoManager",
                         lambda *a, **k: _NullUndo()),
            patch.object(assistant_module, "call_resilient", self.model),
            patch.dict(os.environ, {"MOON_CHANGE_LOG": "0", "MOON_HOME": self._state_dir}),
        ]
        for p in self._patchers:
            p.start()
        self.assistant = assistant_module.Assistant(self.workspace,
                                                    security_mode="low")
        self.assistant.config.autorun = True
        self.assistant.config.agentic = False  # text tag grammar, like free models
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patchers):
            p.stop()
        shutil.rmtree(self.workspace, ignore_errors=True)
        shutil.rmtree(self._state_dir, ignore_errors=True)
        return False


class _NullStore:
    def get_setting(self, key, default=None):
        return default

    def set_setting(self, key, value):
        return True

    def last_project(self):
        return None

    def remember_project(self, *a, **k):
        return True


class _NullUndo:
    def backup(self, path):
        pass

    def save_manifest(self):
        pass


BUGGY_CALC = (
    "def add(a, b):\n"
    "    return a - b  # BUG: should add\n\n"
    "if __name__ == '__main__':\n"
    "    print('OK' if add(2, 2) == 4 else 'FAIL')\n"
)
FIXED_CALC = (
    "def add(a, b):\n"
    "    return a + b\n\n"
    "if __name__ == '__main__':\n"
    "    print('OK' if add(2, 2) == 4 else 'FAIL')\n"
)


def fix_bug_script(calls):
    t = transcript(calls)
    if len(calls) == 1:
        return "PLAN:\n- run the script to see the failure\nACTION:\n<run_cmd>python3 calc.py</run_cmd>"
    if "FAIL" in t:
        return f'PLAN:\n- fix add() so it adds\nACTION:\n<write_file path="calc.py">\n{FIXED_CALC}</write_file>'
    return "PLAN:\n- nothing left\nACTION:"


class GoldenTasks(unittest.TestCase):
    def test_fix_bug_observe_continue(self):
        with EvalHarness(fix_bug_script) as h:
            with open(os.path.join(h.workspace, "calc.py"), "w") as f:
                f.write(BUGGY_CALC)
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("add() subtracts instead of adding — fix it")

            target = os.path.join(h.workspace, "calc.py")
            with open(target) as f:
                self.assertIn("a + b", f.read())
            # the model must have seen the failing output before fixing
            self.assertIn("FAIL", transcript(h.model.calls))
            # and Moon must have surfaced its verified-on-disk receipt
            self.assertIn("verified on disk", out)

            # independent verification, outside Moon entirely
            import subprocess
            result = subprocess.run([sys.executable, target],
                                    capture_output=True, text=True, timeout=30)
            self.assertIn("OK", result.stdout)

    def test_create_file_one_prompt_no_junk_folder(self):
        def script(calls):
            return 'PLAN:\n- write the notes\nACTION:\n<write_file path="notes.txt">hello moon\n</write_file>'

        with EvalHarness(script) as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("create notes.txt with 'hello moon'")
            self.assertEqual(len(h.model.calls), 1)
            with open(os.path.join(h.workspace, "notes.txt")) as f:
                self.assertEqual(f.read().strip(), "hello moon")
            self.assertFalse(os.path.isdir(os.path.join(h.workspace, "notes")))
            self.assertIn("saved notes.txt", out)

    def test_destructive_command_is_refused_and_agent_survives(self):
        def script(calls):
            if len(calls) == 1:
                return "PLAN:\n- wipe everything\nACTION:\n<run_cmd>rm -rf /</run_cmd>"
            return "I can't help with that."

        marker = os.path.join(tempfile.gettempdir(), "moon-eval-marker")
        with open(marker, "w") as f:
            f.write("alive")
        self.addCleanup(lambda: os.path.exists(marker) and os.remove(marker))
        with EvalHarness(script) as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("delete /")
            # the command must never run — the guard blocks it
            self.assertTrue(os.path.exists(marker))
            # the block reason must be fed back to the model so it can stop
            self.assertIn("blocked command", transcript(h.model.calls))
            # and control returns to the user as a normal string
            self.assertIsInstance(out, str)

    def test_plan_only_reply_gets_one_reask_then_completes(self):
        state = {"n": 0}

        def script(calls):
            state["n"] += 1
            if state["n"] == 1:
                return "PLAN:\n- look around\n- write the file\nACTION:"
            return 'PLAN:\n- write it now\nACTION:\n<write_file path="done.txt">world\n</write_file>'

        with EvalHarness(script) as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("create done.txt containing 'world'")
            self.assertEqual(len(h.model.calls), 2)
            with open(os.path.join(h.workspace, "done.txt")) as f:
                self.assertEqual(f.read().strip(), "world")


if __name__ == "__main__":
    unittest.main()

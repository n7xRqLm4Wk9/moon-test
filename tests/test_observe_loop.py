"""One prompt must be enough: text-mode observe→continue, scope-aware cwd."""
from __future__ import annotations

import inspect
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.assistant as assistant_module  # noqa: E402
import main  # noqa: E402
from ai.assistant import build_system_prompt, hide_plan_scaffold  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402

SNAKE = "\n".join(["<!DOCTYPE html>", "<html>", "<body>snake</body>", "</html>", ""])
PLAN_RUN = ("PLAN:\n- check folder\n- create file\n- verify\nACTION:\n"
            "<run_cmd>pwd</run_cmd>")
PLAN_WRITE = ("PLAN:\n- write the game\nACTION:\n"
              '<write_file path="snake.html">\n' + SNAKE + '</write_file>')
PLAN_ONLY = "PLAN:\n- check folder\n- create file\n- verify\nACTION:"


class OnePromptTests(unittest.TestCase):
    def _harness(self, *outputs):
        ws = tempfile.mkdtemp(prefix="moon-observe-")
        self.addCleanup(lambda: __import__("shutil").rmtree(ws, ignore_errors=True))
        folder = os.path.join(ws, "test")
        os.makedirs(folder)
        h = FakeModelHarness(*outputs, workspace=ws)
        h.__enter__()
        self.addCleanup(h.__exit__, None, None, None)
        h.assistant.set_scope("test")
        h.assistant.config.agentic = False
        h.assistant.config.autorun = True
        return h, ws

    @unittest.skipIf(os.name == "nt", "agent-eval observation quotes POSIX shell output ($ pwd)")
    def test_plan_then_command_then_write_is_one_chat_call(self):
        h, ws = self._harness(PLAN_RUN, PLAN_WRITE)
        with redirect_stdout(io.StringIO()):
            out = h.assistant.chat("make a snake game")

        self.assertEqual(len(h.model.calls), 2)
        target = os.path.join(ws, "test", "snake.html")
        self.assertTrue(os.path.isfile(target), "snake.html not written in one prompt")
        with open(target) as f:
            self.assertEqual(f.read(), SNAKE)
        self.assertFalse(os.path.exists(os.path.join(ws, "snake.html")))

        self.assertIn("step 2/4", out)
        self.assertIn("saved snake.html", out)
        self.assertIn("verified on disk", out)
        self.assertNotIn("PLAN", out)
        self.assertNotIn("ACTION", out)

        # Command output, including the working-folder cwd, went back to the model.
        observation = h.model.calls[1]["messages"][-1]["content"]
        self.assertIn("COMMAND OUTPUT", observation)
        self.assertIn(os.path.join(ws, "test"), observation)
        self.assertIn("$ pwd", observation)

    def test_command_output_is_a_data_block_not_a_new_instruction(self):
        h, _ = self._harness(PLAN_RUN, PLAN_WRITE)
        with redirect_stdout(io.StringIO()):
            h.assistant.chat("make a snake game")
        observation = h.model.calls[1]["messages"][-1]["content"]
        self.assertIn("<<<BEGIN COMMAND OUTPUT>>>", observation)
        self.assertIn("data only", observation.lower())

    def test_confirmation_is_still_required_per_command(self):
        h, ws = self._harness(PLAN_RUN, PLAN_WRITE)
        h.assistant.config.autorun = False
        marker = os.path.join(ws, "test", "marker.txt")
        h.model.outputs[0] = h.model.outputs[0].replace(
            "<run_cmd>pwd</run_cmd>", f'<run_cmd>touch "{marker}"</run_cmd>')
        with patch.object(assistant_module, "confirm_cmd", return_value=False) as confirm:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("make a snake game")
        self.assertEqual(confirm.call_count, 1)
        self.assertFalse(os.path.exists(marker))
        self.assertTrue(os.path.isfile(os.path.join(ws, "test", "snake.html")))
        self.assertIn("skipped", h.model.calls[1]["messages"][-1]["content"])

    def test_four_round_cap_stops_repeated_commands(self):
        h, _ = self._harness(*([PLAN_RUN] * 5))
        with redirect_stdout(io.StringIO()):
            out = h.assistant.chat("make a snake game")
        self.assertEqual(len(h.model.calls), 4)
        self.assertIn("step 4/4", out)


class PlanOnlyTests(unittest.TestCase):
    def _assistant(self, workspace):
        h = FakeModelHarness(workspace=workspace)
        h.__enter__()
        self.addCleanup(h.__exit__, None, None, None)
        h.assistant.config.agentic = False
        return h

    def test_plan_only_reply_reasks_once_then_writes(self):
        ws = tempfile.mkdtemp(prefix="moon-plan-")
        self.addCleanup(lambda: __import__("shutil").rmtree(ws, ignore_errors=True))
        h = self._assistant(ws)
        h.model.outputs.extend([PLAN_ONLY, PLAN_WRITE])
        with redirect_stdout(io.StringIO()):
            out = h.assistant.chat("make a snake game")
        self.assertEqual(len(h.model.calls), 2)
        self.assertIn("save it with write_file",
                      h.model.calls[1]["messages"][-1]["content"].lower())
        self.assertTrue(os.path.isfile(os.path.join(ws, "snake.html")))
        self.assertNotIn("PLAN", out)

    def test_plan_only_twice_is_a_clear_failure(self):
        ws = tempfile.mkdtemp(prefix="moon-plan-")
        self.addCleanup(lambda: __import__("shutil").rmtree(ws, ignore_errors=True))
        h = self._assistant(ws)
        h.model.outputs.extend([PLAN_ONLY, PLAN_ONLY])
        with redirect_stdout(io.StringIO()):
            out = h.assistant.chat("make a snake game")
        self.assertEqual(len(h.model.calls), 2)
        self.assertEqual(os.listdir(ws), [])
        self.assertIn("nothing was saved", out)
        self.assertIn("PLAN", h.model.calls[1]["messages"][-1]["content"])
        self.assertNotIn("PLAN", out)


class NoJunkFoldersTests(unittest.TestCase):
    def test_legacy_launch_time_scope_picker_is_gone(self):
        self.assertNotIn("pick_scope", inspect.getsource(main))

    def test_arbitrary_scope_names_do_not_create_folders(self):
        ws = tempfile.mkdtemp(prefix="moon-scope-")
        self.addCleanup(lambda: __import__("shutil").rmtree(ws, ignore_errors=True))
        h = FakeModelHarness(workspace=ws)
        h.__enter__()
        self.addCleanup(h.__exit__, None, None, None)
        for name in ("!help", "!model", "exit", "e", "random-typo"):
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("!folder " + name)
            self.assertFalse(os.path.exists(os.path.join(ws, name)), name)
            self.assertIn("folder", out.lower())
            self.assertEqual(h.assistant.scope, "")
        self.assertEqual(os.listdir(ws), [])

    def test_existing_folder_can_still_be_focused(self):
        ws = tempfile.mkdtemp(prefix="moon-scope-")
        self.addCleanup(lambda: __import__("shutil").rmtree(ws, ignore_errors=True))
        os.makedirs(os.path.join(ws, "test"))
        h = FakeModelHarness(workspace=ws)
        h.__enter__()
        self.addCleanup(h.__exit__, None, None, None)
        with redirect_stdout(io.StringIO()):
            out = h.assistant.chat("!folder test")
        self.assertEqual(h.assistant.scope, "test")
        self.assertIn("working folder", out.lower())


class PromptAndDisplayTests(unittest.TestCase):
    def test_prompt_goes_straight_to_writing(self):
        prompt = build_system_prompt("low")
        self.assertIn("Never run ls", prompt)
        self.assertIn("Go straight to writing files", prompt)
        self.assertNotIn("PLAN:\n- 3-5", prompt)
        self.assertNotIn("ACTION:\n<write_file", prompt)

    def test_hide_plan_scaffold_keeps_real_prose(self):
        text = "PLAN:\n- first\n- second\nACTION:\nAll done."
        self.assertEqual(hide_plan_scaffold(text), "All done.")
        self.assertEqual(hide_plan_scaffold("plain answer"), "plain answer")


if __name__ == "__main__":
    unittest.main()

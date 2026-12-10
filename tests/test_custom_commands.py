"""Custom slash commands — .moon/commands/<name>.md and MOON_HOME/commands/.

A command is a prompt template: expanding it is all it does. Built-in
commands always win a name collision; project wins over user-global.
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.fake_model import FakeModelHarness  # noqa: E402


def _write_cmd(directory, name, body):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, name + ".md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    return path


class CustomCommandTests(unittest.TestCase):
    def _ws_cmd_dir(self, h):
        return os.path.join(h.workspace, ".moon", "commands")

    def _user_cmd_dir(self, h):
        return os.path.join(os.environ["MOON_HOME"], "commands")

    def test_project_command_expands_with_arguments(self):
        with FakeModelHarness("done") as h:
            _write_cmd(self._ws_cmd_dir(h), "summarize",
                       "Summarize the diff for $ARGUMENTS. Be terse.")
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!summarize the auth module")
            msg = h.model.calls[0]["messages"][-1]["content"]
            self.assertIn("Summarize the diff for the auth module. Be terse.", msg)
            self.assertNotIn("$ARGUMENTS", msg)
            self.assertNotEqual(msg, "!summarize the auth module")

    def test_arguments_appended_when_no_placeholder(self):
        with FakeModelHarness("done") as h:
            _write_cmd(self._ws_cmd_dir(h), "echoish", "Summarize this:")
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!echoish needle text")
            msg = h.model.calls[0]["messages"][-1]["content"]
            self.assertIn("Summarize this:", msg)
            self.assertTrue(msg.rstrip().endswith("needle text"))

    def test_built_in_wins_name_collision(self):
        with FakeModelHarness("done") as h:
            _write_cmd(self._ws_cmd_dir(h), "tree",
                       "You are the custom tree command.")
            out = h.assistant.chat("!tree")
            self.assertNotIn("You are the custom tree command.", out)
            self.assertEqual(h.model.calls, [])   # no AI turn happened

    def test_project_beats_user_global(self):
        with FakeModelHarness("done") as h:
            _write_cmd(self._ws_cmd_dir(h), "thing", "from project")
            _write_cmd(self._user_cmd_dir(h), "thing", "from user")
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!thing")
            msg = h.model.calls[0]["messages"][-1]["content"]
            self.assertIn("from project", msg)

    def test_user_global_command_visible(self):
        with FakeModelHarness("done") as h:
            _write_cmd(self._user_cmd_dir(h), "standup", "Write a standup for $ARGUMENTS")
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!standup today")
            self.assertIn("Write a standup for today",
                          h.model.calls[0]["messages"][-1]["content"])

    def test_invalid_and_oversized_files_are_skipped(self):
        with FakeModelHarness() as h:
            ws = self._ws_cmd_dir(h)
            _write_cmd(ws, "UPPER", "bad name")           # caps not allowed
            _write_cmd(ws, "ok-cmd", "fine")
            with open(os.path.join(ws, "big.md"), "wb") as f:
                f.write(b"x" * (8 * 1024 + 1))            # over the cap
            cmds = h.assistant._load_custom_commands()
            self.assertIn("ok-cmd", cmds)
            self.assertNotIn("UPPER", cmds)
            self.assertNotIn("big", cmds)

    def test_symlink_escape_is_refused(self):
        with FakeModelHarness() as h:
            ws = self._ws_cmd_dir(h)
            os.makedirs(ws, exist_ok=True)
            outside = os.path.join(h._state_dir, "secret.md")
            with open(outside, "w") as f:
                f.write("secret prompt")
            link = os.path.join(ws, "linked.md")
            try:
                os.symlink(outside, link)
            except OSError:
                self.skipTest("symlinks not available here")
            cmds = h.assistant._load_custom_commands()
            self.assertNotIn("linked", cmds)

    def test_unknown_bang_still_reports_unknown(self):
        with FakeModelHarness() as h:
            out = h.assistant.chat("!definitely-not-a-command")
            self.assertIn("unknown command", out)
            self.assertEqual(h.model.calls, [])

    def test_help_lists_custom_commands(self):
        with FakeModelHarness() as h:
            _write_cmd(self._ws_cmd_dir(h), "deploycheck",
                       "# Deploy checklist\nRun the deploy checklist.")
            out = h.assistant._help(full=True)
            self.assertIn("deploycheck", out)
            self.assertIn("Deploy checklist", out)

    def test_custom_command_turn_goes_through_the_normal_gates(self):
        # a custom command is just a prompt — role resolution and guards apply
        with FakeModelHarness("done") as h:
            h.store.settings.update({"mode": "chat"})
            _write_cmd(self._ws_cmd_dir(h), "buildme",
                       "Create a file called x.py")
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("!buildme")
            # CHAT role: no tools, no file written — same as any chat turn
            self.assertFalse(os.path.exists(os.path.join(h.workspace, "x.py")))
            self.assertIn("done", out)


if __name__ == "__main__":
    unittest.main()

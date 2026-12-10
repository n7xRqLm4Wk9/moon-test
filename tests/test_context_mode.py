"""!context lazy|full — on-demand project context.

full (default): mentioned files and the project tree are pre-attached to
the prompt (the behavior Moon has always had).
lazy: nothing is pre-attached — the model pulls files on demand with its
tools. Git status still rides along; it is tiny and not project content.
"""
from __future__ import annotations

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.assistant as assistant_module  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402


def _seed_project(ws: str):
    with open(os.path.join(ws, "main.py"), "w") as f:
        f.write("def main():\n    return 'secret-content-123'\n")


class ContextModeTests(unittest.TestCase):
    def test_default_is_full_and_pre_attaches_files(self):
        with FakeModelHarness("ok", settings={"mode": "build"}) as h:
            _seed_project(h.workspace)
            h.assistant.config.agentic = False
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("rewrite the header comments in main.py")
            sent = h.model.calls[0]["messages"]
            context = sent[-2]["content"]
            self.assertIn("secret-content-123", context)
            self.assertNotIn("secret-content-123", sent[0]["content"])

    def test_lazy_attaches_nothing(self):
        with FakeModelHarness("ok", settings={"mode": "build", "context_mode": "lazy"}) as h:
            _seed_project(h.workspace)
            h.assistant.config.agentic = False
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("rewrite the header comments in main.py")
            sent = h.model.calls[0]["messages"]
            system = sent[0]["content"]
            self.assertNotIn("secret-content-123", system)
            self.assertIn("LAZY CONTEXT", system)

    def test_lazy_keeps_git_status_but_not_file_body(self):
        with FakeModelHarness("ok", settings={"mode": "build", "context_mode": "lazy"}) as h:
            _seed_project(h.workspace)
            h.assistant.config.agentic = False
            with patch.object(assistant_module, "get_git_context",
                              lambda *a, **k: "GIT: branch main, 2 dirty"):
                with redirect_stdout(io.StringIO()):
                    h.assistant.chat("rewrite the header comments in main.py")
            system = h.model.calls[0]["messages"][-2]["content"]
            self.assertIn("GIT: branch main", system)
            self.assertNotIn("secret-content-123", system)

    def test_full_mode_has_no_lazy_note(self):
        with FakeModelHarness("ok", settings={"mode": "build"}) as h:
            h.assistant.config.agentic = False
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("hello there, how are you today")
            system = h.model.calls[0]["messages"][0]["content"]
            self.assertNotIn("LAZY CONTEXT", system)

    def test_context_command_toggles_and_persists(self):
        with FakeModelHarness(settings={"mode": "build"}) as h:
            a = h.assistant
            a.config.agentic = False
            with redirect_stdout(io.StringIO()):
                out = a.chat("!context lazy")
            self.assertEqual(a.config.context_mode, "lazy")
            self.assertEqual(h.store.settings.get("context_mode"), "lazy")
            self.assertIn("lazy", out)
            with redirect_stdout(io.StringIO()):
                out = a.chat("!context")
            self.assertIn("lazy", out)
            with redirect_stdout(io.StringIO()):
                out = a.chat("!context full")
            self.assertEqual(a.config.context_mode, "full")

    def test_context_command_rejects_garbage(self):
        with FakeModelHarness(settings={"mode": "build"}) as h:
            a = h.assistant
            with redirect_stdout(io.StringIO()):
                out = a.chat("!context bogus")
            self.assertIn("usage", out.lower())
            self.assertEqual(a.config.context_mode, "full")

    def test_persisted_lazy_survives_restart(self):
        with FakeModelHarness(settings={"mode": "build", "context_mode": "lazy"}) as h:
            self.assertEqual(h.assistant.config.context_mode, "lazy")

    def test_corrupt_persisted_value_falls_back_to_full(self):
        with FakeModelHarness(settings={"mode": "build", "context_mode": "banana"}) as h:
            self.assertEqual(h.assistant.config.context_mode, "full")

    def test_help_lists_context_command(self):
        from ai.assistant import HELP_ESSENTIALS, _help_groups, _known_commands
        rows = [(c, d) for _g, items in _help_groups() for c, d in items]
        self.assertIn("!context lazy|full", [c for c, _ in rows])
        self.assertIn("context", [c.lstrip("!") for c in _known_commands()])

    def test_slash_alias_registered(self):
        from ai.assistant import SLASH_ALIASES
        self.assertEqual(SLASH_ALIASES.get("/context"), "!context")


if __name__ == "__main__":
    unittest.main()

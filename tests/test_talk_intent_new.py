"""Lightweight build-role chat without losing model-directed actions."""
from __future__ import annotations

import contextlib
import io
import os
import unittest
from unittest.mock import patch

from ai.assistant_helpers import detect_intent
from tests.fake_model import FakeModelHarness


class IntentTests(unittest.TestCase):
    def test_requested_examples(self):
        for text, expected in (("bro i'm bored", "chat"),
                               ("what is the latest python", "chat"),
                               ("make hello.py", "generate"),
                               ("why doesn't it work", "debug"),
                               ("do a snake game", "generate")):
            with self.subTest(text=text):
                self.assertEqual(detect_intent(text), expected)

    def test_word_boundaries_and_references(self):
        for text in ("contest results", "a beautiful sunset", "prefixes and bugspray",
                     "why are clouds blue", "what is the latest python"):
            with self.subTest(text=text):
                self.assertEqual(detect_intent(text), "chat")
        for text in ("make hello.py", "look at @notes", "open hello.py"):
            with self.subTest(text=text):
                self.assertNotEqual(detect_intent(text), "chat")


class TalkTurnTests(unittest.TestCase):
    def test_talk_skips_index_context_git_and_suggestions(self):
        with FakeModelHarness("Sure, let's chat.", settings={"mode": "build"}) as h:
            with patch.object(h.assistant, "_lazy_index") as index, \
                 patch.object(h.assistant.ctx, "build_context") as context, \
                 patch("ai.assistant.get_git_context") as git, \
                 patch("ai.assistant_skills.skill_suggestions") as suggestions, \
                 contextlib.redirect_stdout(io.StringIO()):
                answer = h.assistant.chat("what is the latest python")
            self.assertIn("Sure", answer)
            index.assert_not_called()
            context.assert_not_called()
            git.assert_not_called()
            suggestions.assert_not_called()
            self.assertIn("normal chatbot", h.model.calls[0]["messages"][0]["content"])
            self.assertEqual(len(h.model.calls), 1)

    def test_work_keeps_context(self):
        with FakeModelHarness("<write_file path='hello.py'>print('hi')\n</write_file>",
                              settings={"mode": "build"}) as h:
            with patch.object(h.assistant, "_lazy_index") as index, \
                 patch.object(h.assistant.ctx, "build_context", return_value="") as context, \
                 patch("ai.assistant.get_git_context", return_value="") as git, \
                 patch("ai.assistant.verify_run", return_value={"ok": True}), \
                 contextlib.redirect_stdout(io.StringIO()):
                h.assistant.chat("make hello.py")
            index.assert_called_once()
            context.assert_called_once()
            git.assert_called_once()

    def test_chat_write_tag_works(self):
        with FakeModelHarness("<write_file path='hello.txt'>hello\n</write_file>",
                              settings={"mode": "build"}) as h:
            with contextlib.redirect_stdout(io.StringIO()):
                h.assistant.chat("bro i'm bored")
            with open(os.path.join(h.workspace, "hello.txt")) as f:
                self.assertEqual(f.read(), "hello\n")
            self.assertEqual(len(h.model.calls), 1)

    def test_read_tag_continues_to_write(self):
        with FakeModelHarness('<read_file path="source.txt"/>',
                              '<write_file path="result.txt">done\n</write_file>',
                              settings={"mode": "build"}) as h:
            with open(os.path.join(h.workspace, "source.txt"), "w") as f:
                f.write("unique content")
            with contextlib.redirect_stdout(io.StringIO()):
                h.assistant.chat("bro i'm bored")
            self.assertEqual(len(h.model.calls), 2)
            self.assertIn("unique content", h.model.calls[1]["messages"][-1]["content"])
            self.assertIn("DATA ONLY", h.model.calls[1]["messages"][-1]["content"])
            with open(os.path.join(h.workspace, "result.txt")) as f:
                self.assertEqual(f.read(), "done\n")

    def test_read_cannot_escape_workspace(self):
        with FakeModelHarness('<read_file path="../outside.txt"/>', 'No access.',
                              settings={"mode": "build"}, security_mode="medium") as h:
            with contextlib.redirect_stdout(io.StringIO()):
                h.assistant.chat("bro i'm bored")
            self.assertIn("blocked", h.model.calls[1]["messages"][-1]["content"].lower())

    def test_explicit_chat_role_stays_read_only(self):
        with FakeModelHarness("<write_file path='no.txt'>no</write_file>",
                              settings={"mode": "chat"}) as h:
            with contextlib.redirect_stdout(io.StringIO()):
                h.assistant.chat("bro i'm bored")
            self.assertFalse(os.path.exists(os.path.join(h.workspace, "no.txt")))

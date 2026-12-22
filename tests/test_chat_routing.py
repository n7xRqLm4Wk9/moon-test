import io, os, unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from ai.assistant_helpers import detect_intent
from tests.fake_model import FakeModelHarness


class ChatRoutingTests(unittest.TestCase):
    def harness(self, *outputs):
        h = FakeModelHarness(*outputs)
        h.__enter__()
        self.addCleanup(h.__exit__, None, None, None)
        return h

    def ask(self, h, text):
        with redirect_stdout(io.StringIO()):
            return h.assistant.chat(text)

    def test_intents(self):
        for text in ("bro", "bro i'm bored", "what is the latest python"):
            self.assertEqual(detect_intent(text), "chat", text)
        for text in ("make hello.py", "why doesn't it work", "do a snake game",
                     "delete /", "run the tests"):
            self.assertNotEqual(detect_intent(text), "chat", text)

    def test_casual_message_does_not_index(self):
        h = self.harness("yeah, same")
        with patch.object(h.assistant, "_lazy_index") as index:
            self.ask(h, "bro i'm bored")
        index.assert_not_called()
        self.assertEqual(len(h.model.calls), 1)

    def test_chat_read_gets_a_follow_up(self):
        h = self.harness("<run_cmd>\ncat a.txt\n</run_cmd>", "it says hi")
        with open(os.path.join(h.workspace, "a.txt"), "w") as f:
            f.write("hi")
        out = self.ask(h, "what's in the readme thing")
        self.assertEqual(len(h.model.calls), 2)
        self.assertIn("it says hi", out)

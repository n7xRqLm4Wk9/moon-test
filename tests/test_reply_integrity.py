"""Regression: model code writes named files, never anonymous output_N."""
from __future__ import annotations

import io
import json
import os
import random
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.assistant as assistant_module  # noqa: E402
from ai.openrouter_client import _read_sse  # noqa: E402
from core.reply_parser import parse_writes  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402

SENTINELS = ("rule-149", "piece149", "board[149]")
PAGES = {}


def _page(n=150):
    key = n
    if key not in PAGES:
        lines = ["<!DOCTYPE html>", "<html>", "<head>", "<style>"]
        for i in range(n):
            lines.extend([f"  .rule-{i} {{ color: #111; }}", "  background: #111;"])
        lines += ["</style>", "</head>", "<body>", "<canvas id='board'></canvas>", "<script>"]
        for i in range(n):
            lines.extend([f"const piece{i} = {i};", f"  board[{i}] = piece{i};"])
        lines += ["</script>", "</body>", "</html>", ""]
        PAGES[key] = "\n".join(lines)
    return PAGES[key]


def tag(path, body, open_tag='<write_file path="%s">', close="</write_file>"):
    return open_tag % path + body + close


class ShapeTests(unittest.TestCase):
    def _harness(self, *outputs):
        ws = tempfile.mkdtemp(prefix="moon-reply-test-")
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        return FakeModelHarness(*outputs, workspace=ws)

    def _run(self, reply, *, meta=None, model_outputs=(), stream_chunks=None):
        with self._harness(*model_outputs) as h:
            if meta is not None:
                p = patch.object(assistant_module, "reply_meta", side_effect=meta)
                p.start()
            if stream_chunks is not None:
                frames = [b"data: " + json.dumps({
                    "choices": [{"delta": {"content": c}}]
                }).encode() + b"\n" for c in stream_chunks]
                reply = _read_sse(iter(frames), lambda chunk: None)
            with redirect_stdout(io.StringIO()):
                out, wrote = h.assistant._process(reply, receipt=True)
            return h, out, wrote

    def _assert_full(self, h, out, wrote, expected_files=("index.html",)):
        for name in expected_files:
            full = _page()
            if name == "index.html":
                path = os.path.join(h.workspace, name)
                self.assertTrue(os.path.exists(path), f"{name} missing")
                with open(path) as f:
                    saved = f.read()
                self.assertEqual(saved, full, "saved file differs from model output")
            self.assertTrue(any(w[0] == name for w in wrote), wrote)
        files = os.listdir(h.workspace)
        self.assertFalse([f for f in files if f.startswith("output")], files)
        # No generated code is echoed into chat.
        for marker in SENTINELS:
            self.assertNotIn(marker, out)

    def test_a_full_tag(self):
        h, out, wrote = self._run(tag("index.html", "\n" + _page()))
        self._assert_full(h, out, wrote)
        self.assertIn("saved", out)

    def test_b_truncated_tag_is_not_a_half_file(self):
        partial = tag("index.html", "\n" + _page())[:6000]
        h, out, wrote = self._run(partial)
        self.assertFalse(os.path.exists(os.path.join(h.workspace, "index.html")))
        self.assertEqual(wrote, [])
        for marker in SENTINELS[:2]:
            self.assertNotIn(marker, out)
        self.assertFalse([f for f in os.listdir(h.workspace) if f.startswith("output")])

    def test_c_fence_wrapped_tag(self):
        h, out, wrote = self._run("```html\n" + tag("index.html", _page()) + "\n```")
        self._assert_full(h, out, wrote)

    def test_d_small_stream_chunks_inside_tags_and_fences(self):
        reply = "```html\n" + tag("index.html", _page()) + "\n```"
        chunks = [reply[i:i + 7] for i in range(0, len(reply), 7)]
        self.assertTrue(any("<w" in c and not c.endswith(">") for c in chunks))
        h, out, wrote = self._run(reply, stream_chunks=chunks)
        self._assert_full(h, out, wrote)

    def test_e_unquoted_path_and_loose_close(self):
        body = "\n" + _page()
        for shape in (tag("index.html", body, "<write_file path=%s>", "</write_files>"),
                      tag("index.html", body, "<write_file file='%s'>", "</WRITEFILE>")):
            with self.subTest(shape=shape[:40]):
                h, out, wrote = self._run(shape)
                self._assert_full(h, out, wrote)

    def test_f_several_files_in_one_reply(self):
        body = "\n" + _page()
        reply = (tag("index.html", body) + "\n"
                 + tag("style.css", "body { color: white; }\n")
                 + tag("game.js", "const x = 1;\n"))
        h, out, wrote = self._run(reply)
        self._assert_full(h, out, wrote, ("index.html", "style.css", "game.js"))
        with open(os.path.join(h.workspace, "style.css")) as f:
            self.assertEqual(f.read(), "body { color: white; }\n")

    def test_named_code_blocks_are_written(self):
        for label, reply in (
            ("stars", "**main.py**\n```python\ndef f():\n    return 1\n```"),
            ("title", '```python title="main.py"\ndef f():\n    return 1\n```'),
            ("first-line", "```python\n# main.py\ndef f():\n    return 1\n```"),
        ):
            with self.subTest(label=label):
                with FakeModelHarness() as h:
                    with redirect_stdout(io.StringIO()):
                        out, wrote = h.assistant._process(reply, receipt=True)
                    self.assertEqual(os.listdir(h.workspace), ["main.py"])
                    with open(os.path.join(h.workspace, "main.py")) as f:
                        self.assertIn("def f():", f.read())
                    self.assertTrue(any(w[0] == "main.py" for w in wrote), wrote)
                    self.assertNotIn("def f():", out)

    def test_never_anonymous_output_files(self):
        for reply in (
            "Here:\n```js\nconst x = 1;\n```",
            "Here:\ndef foo():\n    return 1\n\nDone.",
            "```css\n  color: red;\n  background: blue;\n```",
        ):
            with self.subTest(reply=reply[:20]):
                with FakeModelHarness() as h:
                    with redirect_stdout(io.StringIO()):
                        _, wrote = h.assistant._process(reply, receipt=True)
                    self.assertEqual(wrote, [])
                    self.assertEqual(os.listdir(h.workspace), [])


class ChunkPropertyTest(unittest.TestCase):
    def test_random_chunking_matches_unchunked(self):
        reply = "Planned.\n" + tag("index.html", "\n" + _page(20)) + "\nDone."
        expected = parse_writes(reply)[0]

        def stream(chunks):
            frames = [b"data: " + json.dumps({
                "choices": [{"delta": {"content": c}}]
            }).encode() + b"\n" for c in chunks] + [b"data: [DONE]\n"]
            return _read_sse(iter(frames), lambda chunk: None)

        rng = random.Random(20261126)
        for trial in range(60):
            chunks, i = [], 0
            while i < len(reply):
                size = rng.randint(1, 11)
                chunks.append(reply[i:i + size])
                i += size
            got = stream(chunks)
            self.assertEqual(got, reply, f"chunking changed reply on trial {trial}")
            self.assertEqual(parse_writes(got)[0], expected)
        # Boundaries inside '<write_file' and inside the fence too.
        self.assertEqual(stream(["<w", "rite_fi", "le path=", '"index.html">',
                                 "hi\n</write_fi", "le>"]),
                         '<write_file path="index.html">hi\n</write_file>')


class ChatIntegrityTests(unittest.TestCase):
    def test_truncated_reply_is_stitched(self):
        page = _page(12)
        full = tag("index.html", "\n" + page)
        cut = full[:len(full) - 30]
        tail = full[len(full) - 30:]
        with FakeModelHarness(cut, tail) as h:
            h.assistant.config.agentic = False
            meta = patch.object(assistant_module, "reply_meta", side_effect=[
                {"finish_reason": "length"}, {"finish_reason": "stop"}])
            meta.start()
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("make a chess game")
            meta.stop()
            with open(os.path.join(h.workspace, "index.html")) as f:
                self.assertEqual(f.read(), page)
            self.assertIn("saved index.html", out)
            self.assertEqual(len(h.model.calls), 2)

    def test_truncation_beyond_three_tries_saves_nothing(self):
        cut = tag("index.html", "\n" + _page(8))[:300]
        with FakeModelHarness(*([cut] * 4)) as h:
            h.assistant.config.agentic = False
            meta = patch.object(assistant_module, "reply_meta",
                                side_effect=[{"finish_reason": "length"}] * 4)
            meta.start()
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("make a chess game")
            meta.stop()
            self.assertEqual(os.listdir(h.workspace), [])
            self.assertIn("nothing was saved", out)
            self.assertEqual(len(h.model.calls), 4)

    def test_code_only_reply_is_asked_to_save_once(self):
        code = "const a = 1;\n" * 8
        saved = tag("game.js", code)
        with FakeModelHarness(code, saved) as h:
            h.assistant.config.agentic = False
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("make a chess game")
            self.assertEqual(len(h.model.calls), 2)
            self.assertIn("save it with write_file", h.model.calls[1]["messages"][-1]["content"].lower())
            with open(os.path.join(h.workspace, "game.js")) as f:
                self.assertEqual(f.read(), code)
            self.assertIn("saved game.js", out)

    def test_code_only_after_retry_fails_loudly(self):
        code = "const a = 1;\n" * 8
        with FakeModelHarness(code, code) as h:
            h.assistant.config.agentic = False
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("make a chess game")
            self.assertEqual(os.listdir(h.workspace), [])
            self.assertIn("nothing was saved", out)
            self.assertNotIn("const a", out)

    def test_receipt_on_a_plain_generate_turn(self):
        with FakeModelHarness(tag("index.html", "\n" + _page(3))) as h:
            h.assistant.config.agentic = False
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("make a chess game")
            self.assertIn("saved index.html (", out)
            self.assertTrue(re.search(r"saved index\.html \(\d+ lines\)", out))

    def test_native_tools_on_by_default_for_supported_models(self):
        for model in ("z-ai/glm-4.5-air:free", "anthropic/claude-3", "openai/gpt-4o"):
            with self.subTest(model=model):
                with FakeModelHarness() as h, \
                     patch.object(assistant_module, "get_active_model", return_value=model):
                    self.assertEqual(h.assistant._protocol_for(model), "native")
                from ai.native_tools import supports_native_tools
                self.assertTrue(supports_native_tools(model))


if __name__ == "__main__":
    unittest.main()

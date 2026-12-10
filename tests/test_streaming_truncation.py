"""Streaming truncation handling: fake-SSE tests.

Covers the failure modes of a streamed reply that used to be invisible:
- finish_reason == "error" with an unclosed write_file  → continue, then give up
- an SSE {"error": ...} frame mid-stream                → keep partial, continue
- a dropped [DONE] sentinel                             → treated as cut off
- IncompleteRead / ConnectionResetError mid-stream      → keep partial, continue
- reasoning-only streamed replies                       → fall back to reasoning text

Everything is offline: urlopen and the model are both faked.
"""
from __future__ import annotations

import http.client
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.assistant as assistant_module  # noqa: E402
import ai.openrouter_client as client  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402


def _frame(obj) -> bytes:
    return b"data: " + json.dumps(obj).encode("utf-8") + b"\n"


def _content_frame(text: str, finish_reason=None):
    return {"choices": [{"delta": {"content": text}, "finish_reason": finish_reason}]}


class FakeSSEResponse:
    """Context manager whose iteration can die mid-stream."""

    def __init__(self, lines):
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def __iter__(self):
        return iter(self._lines)


def _sse_resp(*items):
    """items are frame dicts, raw byte lines, or Exception instances (raised mid-iter)."""
    def gen():
        for item in items:
            if isinstance(item, Exception):
                raise item
            yield item if isinstance(item, bytes) else _frame(item)
    return FakeSSEResponse(gen())


def _call_streamed(fake_resp):
    """Run call_openrouter against fake_resp; return (text, meta)."""
    captured = {}
    real_read_sse = client._read_sse

    def capture(resp, on_chunk, meta=None):
        text = real_read_sse(resp, on_chunk, meta)
        captured["meta"] = meta
        return text

    with patch.object(client.urllib.request, "urlopen", return_value=fake_resp), \
         patch.object(client, "_read_sse", capture), \
         patch.object(client, "log_reply", MagicMock()), \
         patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key", "MOON_STREAM": "1"}):
        text = client.call_openrouter(
            [{"role": "user", "content": "hi"}], "test/model:free",
            on_chunk=lambda chunk: None)
    return text, captured.get("meta") or {}


def _drain(fake_resp):
    """Run _read_sse directly; return (text, meta)."""
    meta: dict = {}
    text = client._read_sse(fake_resp, lambda chunk: None, meta)
    return text, meta


class SSEFrameTests(unittest.TestCase):
    def test_clean_finish_reason_without_done_is_not_aborted(self):
        text, meta = _drain(_sse_resp(_content_frame("hello", "stop")))
        self.assertEqual(text, "hello")
        self.assertNotIn("stream_aborted", meta)
        self.assertEqual(meta["finish_reason"], "stop")

    def test_done_sentinel_without_finish_reason_is_not_aborted(self):
        text, meta = _drain(_sse_resp(_content_frame("hello"), b"data: [DONE]\n"))
        self.assertEqual(text, "hello")
        self.assertNotIn("stream_aborted", meta)

    def test_dropped_done_without_finish_reason_marks_aborted(self):
        text, meta = _drain(_sse_resp(_content_frame("partial content")))
        self.assertEqual(text, "partial content")
        self.assertIn("without [DONE]", meta.get("stream_aborted", ""))

    def test_sse_error_frame_keeps_partial_and_marks_aborted(self):
        text, meta = _drain(_sse_resp(
            _content_frame("first half "),
            {"error": {"message": "model overloaded", "code": 502}}))
        self.assertEqual(text, "first half ")
        self.assertEqual(meta["stream_aborted"], "model overloaded")

    def test_sse_error_frame_before_any_content(self):
        text, meta = _drain(_sse_resp({"error": {"message": "upstream gone", "code": 500}}))
        self.assertEqual(text, "")
        self.assertEqual(meta["stream_aborted"], "upstream gone")

    def test_sse_error_frame_non_dict_payload(self):
        text, meta = _drain(_sse_resp({"error": "plain string error"}))
        self.assertEqual(text, "")
        self.assertEqual(meta["stream_aborted"], "plain string error")

    def test_incomplete_read_mid_stream_keeps_partial(self):
        text, meta = _drain(_sse_resp(
            _content_frame("abc"),
            http.client.IncompleteRead(b"partial-bytes")))
        self.assertEqual(text, "abc")
        self.assertIn("IncompleteRead", meta.get("stream_aborted", ""))

    def test_connection_reset_mid_stream_keeps_partial(self):
        text, meta = _drain(_sse_resp(
            _content_frame("abc"),
            ConnectionResetError("connection reset by peer")))
        self.assertEqual(text, "abc")
        self.assertIn("ConnectionResetError", meta.get("stream_aborted", ""))

    def test_finish_reason_error_is_recorded(self):
        text, meta = _drain(_sse_resp(_content_frame("abc", "error"), b"data: [DONE]\n"))
        self.assertEqual(text, "abc")
        self.assertEqual(meta["finish_reason"], "error")
        self.assertNotIn("stream_aborted", meta)


class ReasoningFallbackTests(unittest.TestCase):
    def test_reasoning_only_stream_falls_back_to_reasoning_text(self):
        resp = _sse_resp(
            {"choices": [{"delta": {"reasoning": "step one, "}}]},
            {"choices": [{"delta": {"reasoning": "step two"}}]},
            b"data: [DONE]\n")
        text, meta = _call_streamed(resp)
        self.assertEqual(text, "step one, step two")
        self.assertEqual(meta["reasoning_text"], "step one, step two")

    def test_reasoning_and_content_prefers_content(self):
        resp = _sse_resp(
            {"choices": [{"delta": {"reasoning": "thinking out loud"}}]},
            _content_frame("real answer", "stop"),
            b"data: [DONE]\n")
        text, _ = _call_streamed(resp)
        self.assertEqual(text, "real answer")

    def test_reasoning_content_key_also_counted(self):
        resp = _sse_resp(
            {"choices": [{"delta": {"reasoning_content": "thinking"}}]},
            b"data: [DONE]\n")
        text, meta = _call_streamed(resp)
        self.assertEqual(text, "thinking")


class StitchTests(unittest.TestCase):
    def _harness(self, *outputs):
        h = FakeModelHarness(*outputs)
        h.__enter__()
        self.addCleanup(h.__exit__, None, None, None)
        h.assistant.config.agentic = False
        return h

    def _chat(self, h, metas):
        meta = patch.object(assistant_module, "reply_meta", side_effect=metas)
        meta.start()
        self.addCleanup(meta.stop)
        with redirect_stdout(io.StringIO()):
            return h.assistant.chat("make a chess game")

    @staticmethod
    def _cut_tag(path="index.html", body_len=120):
        from core.reply_parser import parse_writes  # noqa: F401  (sanity import)
        body = "\n" + ("const piece = 1;\n" * ((body_len // 16) + 1))
        full = '<write_file path="%s">%s</write_file>' % (path, body)
        return full, full[: body_len]

    def test_finish_reason_error_continues_and_saves(self):
        full, cut = self._cut_tag()
        tail = full[len(cut):]
        h = self._harness(cut, tail)
        out = self._chat(h, [{"finish_reason": "error"}, {"finish_reason": "stop"}])
        with open(os.path.join(h.workspace, "index.html")) as f:
            self.assertTrue(f.read().startswith("const piece"))
        self.assertIn("saved index.html", out)
        self.assertEqual(len(h.model.calls), 2)

    def test_sse_aborted_empty_reply_is_retried(self):
        full, _ = self._cut_tag()
        h = self._harness("", full)
        out = self._chat(h, [{"stream_aborted": "IncompleteRead: partial"},
                             {"finish_reason": "stop"}])
        self.assertIn("saved index.html", out)
        self.assertEqual(len(h.model.calls), 2)

    def test_sse_aborted_mid_write_continues_and_saves(self):
        full, cut = self._cut_tag()
        tail = full[len(cut):]
        h = self._harness(cut, tail)
        out = self._chat(h, [{"stream_aborted": "model overloaded"},
                             {"finish_reason": "stop"}])
        self.assertIn("saved index.html", out)
        self.assertEqual(len(h.model.calls), 2)

    def test_sse_aborted_never_completing_saves_nothing_and_says_so(self):
        full, cut = self._cut_tag()
        h = self._harness(cut, cut, cut, cut)
        out = self._chat(h, [{"stream_aborted": "ConnectionResetError: reset"}] * 4)
        self.assertEqual(os.listdir(h.workspace), [])
        self.assertIn("nothing was saved", out)
        self.assertIn("cut off", out)
        self.assertEqual(len(h.model.calls), 4)

    def test_finish_reason_error_never_completing_saves_nothing(self):
        full, cut = self._cut_tag()
        h = self._harness(cut, cut, cut, cut)
        out = self._chat(h, [{"finish_reason": "error"}] * 4)
        self.assertEqual(os.listdir(h.workspace), [])
        self.assertIn("nothing was saved", out)
        self.assertIn("cut off", out)
        self.assertEqual(len(h.model.calls), 4)


if __name__ == "__main__":
    unittest.main()

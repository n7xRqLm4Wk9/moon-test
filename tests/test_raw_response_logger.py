"""Raw-reply receipts exist so lost-code reports can be debugged."""
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core.raw_response_logger as raw  # noqa: E402


class TestRawResponseLogger(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "POSIX permission bits have no meaning on Windows")
    def test_reply_is_written_private_with_metadata(self):
        with tempfile.TemporaryDirectory() as d, \
             patch.dict(os.environ, {"MOON_RAW_LOG_DIR": d}):
            path = raw.log_reply(model="z-ai/glm-4.5-air:free", reply="<write_file>...",
                                 finish_reason="length", stop_reason=None,
                                 usage={"prompt_tokens": 10, "completion_tokens": 20},
                                 streamed=True)
            self.assertTrue(path)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            with open(path) as f:
                data = json.load(f)
        self.assertEqual(data["model"], "z-ai/glm-4.5-air:free")
        self.assertEqual(data["finish_reason"], "length")
        self.assertEqual(data["usage"]["completion_tokens"], 20)
        self.assertTrue(data["streamed"])
        self.assertIn("<write_file>", data["reply"])

    def test_only_last_ten_replies_are_kept(self):
        with tempfile.TemporaryDirectory() as d, \
             patch.dict(os.environ, {"MOON_RAW_LOG_DIR": d}):
            for i in range(12):
                raw.log_reply(model="m", reply=str(i))
            files = [os.path.join(d, f) for f in os.listdir(d) if f.startswith("raw-")]
        self.assertEqual(len(files), 10)


if __name__ == "__main__":
    unittest.main()

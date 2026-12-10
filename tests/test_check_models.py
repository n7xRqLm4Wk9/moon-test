"""tools/check_models.py — router inventory must match OpenRouter."""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tools.check_models as cm  # noqa: E402


class _Resp:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._payload


def fake_openrouter(ids):
    return lambda req, timeout=None: _Resp({"data": [{"id": i} for i in ids]})


class CheckModels(unittest.TestCase):
    def test_all_router_ids_exist_exits_zero(self):
        live_ids = [e["id"] for e in cm.MODELS.values() if "/" in e["id"]]
        with mock.patch.object(cm.urllib.request, "urlopen", fake_openrouter(live_ids)):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cm.main()
        self.assertEqual(code, 0)
        self.assertIn("resolve", buf.getvalue())

    def test_stale_id_is_reported_and_fails(self):
        live_ids = [e["id"] for e in cm.MODELS.values() if "/" in e["id"]][:-1]
        with mock.patch.object(cm.urllib.request, "urlopen", fake_openrouter(live_ids)):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cm.main()
        self.assertEqual(code, 1)
        self.assertIn("STALE", buf.getvalue())

    def test_network_failure_exits_2(self):
        def boom(req, timeout=None):
            raise OSError("no network")
        with mock.patch.object(cm.urllib.request, "urlopen", boom):
            self.assertEqual(cm.main(), 2)

    def test_direct_ids_split_out(self):
        listed, direct = cm.split_ids()
        for mid in listed:
            self.assertIn("/", mid)
        for mid in direct:
            self.assertNotIn("/", mid)


if __name__ == "__main__":
    unittest.main()

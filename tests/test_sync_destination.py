"""`!sync` must target the running install, not a hard-coded ~/moon."""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai.assistant as assistant_module  # noqa: E402
import core.sync as sync_module  # noqa: E402
from ai.assistant import Assistant  # noqa: E402
from core.sync import install_dir  # noqa: E402


class FakeStore:
    def get_setting(self, key, default=None):
        return default

    def last_project(self):
        return None


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class TestSyncDestination(unittest.TestCase):
    def test_install_dir_is_the_parent_of_core(self):
        expected = os.path.realpath(os.path.join(
            os.path.dirname(os.path.abspath(sync_module.__file__)), os.pardir))
        self.assertEqual(install_dir(), expected)

    def test_sync_uses_the_real_install_dir(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "moon-patched")
            dst = os.path.join(d, "custom-install")
            write(src, "main.py", "new code")
            write(src, "ai/assistant.py", "new assistant")
            write(dst, "main.py", "old code")
            write(dst, "config/api_key.env", "OPENROUTER_API_KEY=sk-or-real")
            with patch.object(assistant_module, "SessionStore", FakeStore), \
                 patch.object(assistant_module, "UndoManager",
                              lambda *a, **k: SimpleNamespace(_manifest=[])), \
                 patch.object(assistant_module, "install_dir", lambda: dst), \
                 patch.dict(os.environ, {"MOON_CHANGE_LOG": "0"}):
                a = Assistant(os.path.join(d, "workspace"), security_mode="low")
                out = a.chat("!sync " + src)

                with open(os.path.join(dst, "main.py")) as f:
                    self.assertEqual(f.read(), "new code")
                self.assertTrue(os.path.exists(dst + ".bak"))
                with open(os.path.join(dst, "config/api_key.env")) as f:
                    self.assertEqual(f.read(), "OPENROUTER_API_KEY=sk-or-real")
                self.assertIn(dst, out)
                self.assertNotIn("~/moon", out)


if __name__ == "__main__":
    unittest.main()

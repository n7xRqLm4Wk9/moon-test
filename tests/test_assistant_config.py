"""Regression tests for per-session config and validated file access."""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai.assistant as assistant_module  # noqa: E402
from ai.assistant import Assistant, AssistantConfig, validate_path  # noqa: E402
from core.file_manager import FileManager  # noqa: E402
from core.storage_backend import StorageError  # noqa: E402


class FakeStore:
    def __init__(self, settings=None):
        self.settings = settings or {}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value
        return True

    def last_project(self):
        return None

    def remember_project(self, *args, **kwargs):
        return True


def make_assistant(store, workspace, **kwargs):
    """Build an Assistant without touching the real ~/.moon_undo DB."""
    with patch.object(assistant_module, "SessionStore", lambda: store), \
         patch.object(assistant_module, "UndoManager",
                      lambda *a, **k: SimpleNamespace(_manifest=[])):
        return Assistant(workspace, **kwargs)


class TestAssistantConfig(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="moon-cfg-", dir=os.path.expanduser("~"))
        self.ws1 = os.path.join(self.base, "ws1")
        self.ws2 = os.path.join(self.base, "ws2")
        os.makedirs(self.ws1)
        os.makedirs(self.ws2)

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def test_two_sessions_have_independent_settings(self):
        store1 = FakeStore({"autorun": True, "websearch": True, "agentic_enabled": False})
        store2 = FakeStore({"autorun": False, "websearch": False})
        a1 = make_assistant(store1, self.ws1, security_mode="medium")
        a2 = make_assistant(store2, self.ws2, security_mode="low")

        self.assertTrue(a1.config.autorun)
        self.assertFalse(a2.config.autorun)
        self.assertTrue(a1.config.websearch)
        self.assertFalse(a2.config.websearch)
        self.assertFalse(a1.config.agentic)
        self.assertEqual(a1.security_mode, "medium")
        self.assertEqual(a2.security_mode, "low")

        a1.config.autorun = False
        a1.config.websearch = False
        self.assertFalse(a2.config.autorun)
        self.assertFalse(a2.config.websearch)
        self.assertEqual(a2.security_mode, "low")

    def test_force_autorun_applies_to_one_instance(self):
        store = FakeStore({"autorun": False})
        remote = make_assistant(store, self.ws1, security_mode="medium", force_autorun=True)
        local = make_assistant(store, self.ws2, security_mode="medium")
        self.assertTrue(remote.config.autorun)
        self.assertFalse(local.config.autorun)

        high = make_assistant(store, self.ws1, security_mode="high", force_autorun=True)
        self.assertFalse(high.config.autorun)  # high mode always wins

    def test_validate_path_uses_the_supplied_config(self):
        outside = os.path.join(self.base, "secret.txt")
        with open(outside, "w") as f:
            f.write("secret")
        medium = AssistantConfig(security_mode="medium")
        low = AssistantConfig(security_mode="low")
        self.assertFalse(validate_path(outside, self.ws1, medium)[0])
        self.assertTrue(validate_path(outside, self.ws1, low)[0])


class TestValidatedFileAccess(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="moon-path-", dir=os.path.expanduser("~"))
        self.ws = os.path.join(self.base, "project")
        self.scope = os.path.join(self.ws, "src")
        os.makedirs(self.scope)
        self.secret = os.path.join(self.base, "secret.txt")
        with open(self.secret, "w") as f:
            f.write("private")
        os.symlink(self.secret, os.path.join(self.scope, "link.txt"))
        self.a = make_assistant(FakeStore(), self.ws, security_mode="medium")
        self.a.set_scope("src")

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def test_user_read_cannot_escape_workspace_via_dotdot(self):
        out = self.a._read_validated_file("../secret.txt")
        self.assertIn("blocked path", out)
        self.assertNotIn("private", out)

    def test_user_read_cannot_escape_via_symlink(self):
        out = self.a._read_validated_file("link.txt")
        self.assertIn("blocked path", out)
        self.assertNotIn("private", out)

    def test_mkdir_cannot_escape_workspace(self):
        with contextlib.redirect_stdout(io.StringIO()):
            out = self.a.chat("!mkdir ../escape")
        self.assertIn("blocked path", out)
        self.assertFalse(os.path.exists(os.path.join(self.base, "escape")))

    def test_analyse_cannot_read_system_files(self):
        out = self.a._analyse_cmd("/etc/passwd")
        self.assertIn("blocked path", out)

    def test_backend_resolves_symlinks_before_reading(self):
        with self.assertRaises(StorageError):
            FileManager(self.ws).backend.read("src/link.txt")


if __name__ == "__main__":
    unittest.main()

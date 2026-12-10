"""Regression tests for the remote server's session and secret handling."""
import os
import stat
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestApiServerSessions(unittest.TestCase):
    def test_new_sessions_get_their_own_forced_autorun(self):
        with patch.dict(os.environ, {"MOON_API_SECRET": "test-only-secret"}):
            import api_server
            fake = Mock()
            api_server._assistants.clear()
            api_server._last_seen.clear()
            with patch.object(api_server, "Assistant", return_value=fake) as ctor:
                got = api_server._get_assistant("chat-1", "/tmp/moon-ws", "medium")
            self.assertIs(got, fake)
            ctor.assert_called_once_with(
                "/tmp/moon-ws", security_mode="medium", force_autorun=True
            )

    def test_session_count_is_bounded(self):
        import api_server
        api_server._assistants.clear()
        api_server._last_seen.clear()
        with patch.object(api_server, "MAX_SESSIONS", 1), \
             patch.object(api_server, "Assistant", side_effect=lambda *a, **k: Mock()):
            api_server._get_assistant("s1", "/tmp/ws", "medium")
            api_server._get_assistant("s2", "/tmp/ws", "medium")
        self.assertNotIn("s1", api_server._assistants)
        self.assertIn("s2", api_server._assistants)

    def test_rate_limit_and_session_id_shape(self):
        import api_server
        api_server._request_times.clear()
        with patch.object(api_server, "RATE_LIMIT_PER_WINDOW", 2):
            self.assertTrue(api_server._rate_allowed("chat-1"))
            self.assertTrue(api_server._rate_allowed("chat-1"))
            self.assertFalse(api_server._rate_allowed("chat-1"))
        self.assertTrue(api_server.SESSION_ID_RE.fullmatch("telegram-1234"))
        self.assertIsNone(api_server.SESSION_ID_RE.fullmatch("../etc/passwd"))

    @unittest.skipIf(os.name == "nt", "POSIX permission bits have no meaning on Windows")
    def test_new_secret_file_is_created_private(self):
        import api_server
        with tempfile.TemporaryDirectory() as d:
            secret = os.path.join(d, "api_secret.txt")
            with patch.object(api_server, "SECRET_FILE", secret), \
                 patch.dict(os.environ, {}, clear=True):
                api_server._load_or_create_secret()
            self.assertEqual(stat.S_IMODE(os.stat(secret).st_mode), 0o600)

    @unittest.skipIf(os.name == "nt", "POSIX permission bits have no meaning on Windows")
    def test_existing_secret_file_permissions_are_tightened(self):
        import api_server
        with tempfile.TemporaryDirectory() as d:
            secret = os.path.join(d, "api_secret.txt")
            with open(secret, "w") as f:
                f.write("existing-secret")
            os.chmod(secret, 0o644)
            with patch.object(api_server, "SECRET_FILE", secret), \
                 patch.dict(os.environ, {}, clear=True):
                value = api_server._load_or_create_secret()
            self.assertEqual(value, "existing-secret")
            self.assertEqual(stat.S_IMODE(os.stat(secret).st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()

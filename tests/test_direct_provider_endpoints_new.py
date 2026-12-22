"""Local-only coverage for direct-provider endpoint selection."""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from ai import openrouter_client as client


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((self.path, dict(self.headers), body))
        if self.server.fail:
            self.send_response(400)
            response = self.headers.get("Authorization", "").encode()
        else:
            self.send_response(200)
            response = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, format, *args):
        pass


class DirectProviderEndpointTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.requests = []
        self.server.fail = False
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d/chat" % self.server.server_port
        self.secret = "local-test-secret-never-display"
        self.env = patch.dict(os.environ, {"GEMINI_API_KEY": self.secret,
                                          "API_CUSTOM_KEY": self.secret}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.shutdown)

    def call(self, model):
        return client.call_openrouter([{"role": "user", "content": "hello"}], model, retries=1)

    def check_request(self):
        self.assertEqual(len(self.server.requests), 1)
        path, headers, body = self.server.requests[0]
        self.assertEqual(path, "/chat")
        self.assertTrue(headers.get("Authorization") == "Bearer " + self.secret)
        self.assertFalse(any(self.secret in value for name, value in headers.items()
                             if name.lower() != "authorization"))
        self.assertFalse(self.secret.encode() in body)
        self.assertFalse(self.secret in path)

    def test_gemini_default_url_routes_to_local_server(self):
        real_urlopen = urllib.request.urlopen
        observed = []

        def redirect(req, timeout=None):
            observed.append(req.full_url)
            local = urllib.request.Request(self.url, data=req.data, headers=req.headers, method="POST")
            return real_urlopen(local, timeout=timeout)

        with patch("ai.openrouter_client.urllib.request.urlopen", redirect):
            self.assertEqual(self.call("gemini-test"), "ok")
        self.assertEqual(observed, ["https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"])
        self.check_request()

    def test_gemini_override(self):
        os.environ["MOON_GEMINI_URL"] = self.url
        self.assertEqual(self.call("gemini-test"), "ok")
        self.check_request()

    def test_custom_endpoint_loaded_from_env_file(self):
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, "config"))
            with open(os.path.join(home, "config", "api_key.env"), "w") as f:
                f.write("API_CUSTOM=" + self.url + "\n")
            os.environ["MOON_HOME"] = home
            client._load_env_file()
            self.assertEqual(self.call("custom/test"), "ok")
        self.check_request()

    def test_custom_environment_wins_over_env_file(self):
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, "config"))
            with open(os.path.join(home, "config", "api_key.env"), "w") as f:
                f.write("API_CUSTOM=http://127.0.0.1:1/wrong\n")
            os.environ.update(MOON_HOME=home, API_CUSTOM=self.url)
            client._load_env_file()
            self.assertEqual(self.call("custom/test"), "ok")
        self.check_request()

    def test_error_does_not_display_server_echoed_secret(self):
        self.server.fail = True
        os.environ["MOON_GEMINI_URL"] = self.url
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(client.ModelRequestError) as caught:
                self.call("gemini-test")
        self.assertFalse(self.secret in str(caught.exception))
        self.assertFalse(self.secret in out.getvalue() + err.getvalue())
        self.check_request()

"""Plugins — GitHub-only fetch, strict manifest, disabled by default,
scrubbed subprocess execution. No network anywhere in these tests."""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import plugins  # noqa: E402
import ai.native_tools as nt  # noqa: E402

MANIFEST = {
    "name": "wordcount",
    "version": "0.1.0",
    "description": "count words in text",
    "author": "tests",
    "tools": [
        {"name": "word_count",
         "description": "count words",
         "parameters": {"type": "object",
                        "properties": {"text": {"type": "string"}},
                        "required": ["text"]},
         "command": ["python3", "wc.py"],
         "timeout_sec": 5}
    ],
}

TOOL_SRC = (
    "import json, sys\n"
    "args = json.load(sys.stdin)\n"
    "print('words:' + str(len(str(args.get('text', '')).split())))\n"
)

FAIL_TOOL = "import sys\nsys.stderr.write('boom\\n')\nsys.exit(3)\n"
SLEEP_TOOL = "import time\ntime.sleep(5)\n"
ENV_TOOL = (
    "import json, os\n"
    "print(json.dumps(sorted(os.environ)))\n"
)


def _zip_bytes(files: dict, symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            if symlink is not None and name == symlink:
                info.external_attr = (0o120777 << 16)
                z.writestr(info, "/etc/passwd")
            else:
                z.writestr(info, data)
    return buf.getvalue()


def _opener_for(payload: bytes, fail_first: int = 0):
    calls = {"n": 0}

    class _Resp:
        def __init__(self, data):
            self._data = data
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self, n=-1):
            return self._data if n < 0 else self._data[:n]

    class _Opener:
        def open(self, req, timeout=None):
            calls["n"] += 1
            if fail_first and calls["n"] <= fail_first:
                import urllib.error
                raise urllib.error.URLError("404")
            return _Resp(payload)

    return _Opener(), calls


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.home = self.dir.name
        self._env = patch.dict(os.environ, {"MOON_HOME": self.home})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self.dir.cleanup()


class ManifestTests(Base):
    def test_good_manifest(self):
        m = plugins.validate_manifest(dict(MANIFEST), source="owner/repo")
        self.assertEqual(m["name"], "wordcount")
        self.assertEqual(m["tools"][0]["name"], "word_count")

    def test_bad_plugin_name(self):
        bad = dict(MANIFEST, name="Bad_Name!")
        with self.assertRaises(plugins.PluginError):
            plugins.validate_manifest(bad)

    def test_tool_name_collides_with_core(self):
        bad = dict(MANIFEST)
        bad["tools"] = [dict(t, name="read_file") for t in MANIFEST["tools"]]
        with self.assertRaises(plugins.PluginError):
            plugins.validate_manifest(bad)

    def test_tool_traversal_arg_refused(self):
        bad = dict(MANIFEST)
        bad["tools"] = [dict(t, command=["python3", "../outside.py"])
                        for t in MANIFEST["tools"]]
        with self.assertRaises(plugins.PluginError):
            plugins.validate_manifest(bad)

    def test_absolute_command_refused(self):
        bad = dict(MANIFEST)
        bad["tools"] = [dict(t, command=["/bin/sh", "-c", "echo hi"])
                        for t in MANIFEST["tools"]]
        with self.assertRaises(plugins.PluginError):
            plugins.validate_manifest(bad)

    def test_timeout_bounds(self):
        bad = dict(MANIFEST)
        bad["tools"] = [dict(t, timeout_sec=999) for t in MANIFEST["tools"]]
        with self.assertRaises(plugins.PluginError):
            plugins.validate_manifest(bad)

    def test_no_tools_refused(self):
        with self.assertRaises(plugins.PluginError):
            plugins.validate_manifest(dict(MANIFEST, tools=[]))


class InstallTests(Base):
    def _payload(self, wrapper="wordcount-abc123/"):
        files = {f"{wrapper}moon-plugin.json": json.dumps(MANIFEST),
                 f"{wrapper}wc.py": TOOL_SRC}
        return _zip_bytes(files)

    def test_install_disables_by_default(self):
        opener, _ = _opener_for(self._payload())
        m = plugins.install("owner/wordcount", opener=opener)
        self.assertEqual(m["name"], "wordcount")
        p = plugins.find_plugin("wordcount")
        self.assertFalse(p["enabled"])
        self.assertEqual(nt.plugin_tool_names(), set())   # nothing leaked to the model

    def test_install_shorthand_falls_back_to_master(self):
        payload = self._payload()
        opener, calls = _opener_for(payload, fail_first=1)
        m = plugins.install("owner/wordcount", opener=opener)
        self.assertEqual(m["name"], "wordcount")
        self.assertEqual(calls["n"], 2)

    def test_non_github_source_refused(self):
        opener, _ = _opener_for(self._payload())
        with self.assertRaises(plugins.PluginError):
            plugins.install("https://evil.example.com/plugin.zip", opener=opener)

    def test_path_traversal_archive_refused(self):
        payload = _zip_bytes({"wordcount/moon-plugin.json": json.dumps(MANIFEST),
                              "wordcount/../../evil.py": "x = 1\n"})
        opener, _ = _opener_for(payload)
        with self.assertRaises(Exception):
            plugins.install("owner/wordcount", opener=opener)
        self.assertFalse(os.path.exists(os.path.join(self.home, "evil.py")))

    def test_symlink_archive_refused(self):
        payload = _zip_bytes({"wordcount/moon-plugin.json": json.dumps(MANIFEST),
                              "wordcount/link.py": "x = 1\n"}, symlink="wordcount/link.py")
        opener, _ = _opener_for(payload)
        with self.assertRaises(Exception):
            plugins.install("owner/wordcount", opener=opener)

    def test_missing_manifest_refused(self):
        payload = _zip_bytes({"wordcount/README.md": "nope\n"})
        opener, _ = _opener_for(payload)
        with self.assertRaises(plugins.PluginError):
            plugins.install("owner/wordcount", opener=opener)

    def test_reinstall_refused_until_removed(self):
        opener, _ = _opener_for(self._payload())
        plugins.install("owner/wordcount", opener=opener)
        opener2, _ = _opener_for(self._payload())
        with self.assertRaises(plugins.PluginError):
            plugins.install("owner/wordcount", opener=opener2)
        self.assertTrue(plugins.remove_plugin("wordcount"))
        opener3, _ = _opener_for(self._payload())
        plugins.install("owner/wordcount", opener=opener3)


class EnableAndExecuteTests(Base):
    def _install(self, tool_src=TOOL_SRC, tool_name="word_count", timeout=5):
        manifest = dict(MANIFEST)
        manifest["tools"] = [dict(t, name=tool_name,
                                  command=["python3", "wc.py"],
                                  timeout_sec=timeout)
                             for t in MANIFEST["tools"]]
        payload = _zip_bytes({"wordcount/moon-plugin.json": json.dumps(manifest),
                              "wordcount/wc.py": tool_src})
        opener, _ = _opener_for(payload)
        plugins.install("owner/wordcount", opener=opener)
        plugins.set_enabled("wordcount", True)

    def test_enabled_tool_is_offered_and_runs(self):
        self._install()
        self.assertIn("word_count", nt.plugin_tool_names())
        out = plugins.run_plugin_tool("word_count", json.dumps({"text": "a b c d"}))
        self.assertEqual(out, "words:4")
        # offered on the wire too
        offered = nt.openai_tools()
        self.assertIn("word_count", [t["function"]["name"] for t in offered])
        self.assertIn("word_count", nt.json_protocol_prompt())

    def test_failing_tool_reports_exit_code(self):
        self._install(tool_src=FAIL_TOOL)
        out = plugins.run_plugin_tool("word_count", "{}")
        self.assertIn("exit 3", out)

    def test_tool_timeout(self):
        self._install(tool_src=SLEEP_TOOL, timeout=1)
        out = plugins.run_plugin_tool("word_count", "{}")
        self.assertIn("timed out", out)

    def test_env_never_carries_api_keys(self):
        os.environ["OPENROUTER_API_KEY"] = "sk-secret-marker"
        self._install(tool_src=ENV_TOOL)
        out = plugins.run_plugin_tool("word_count", "{}")
        self.assertNotIn("sk-secret-marker", out)
        self.assertNotIn("OPENROUTER_API_KEY", out)

    def test_disabled_plugin_tool_is_not_callable(self):
        self._install()
        plugins.set_enabled("wordcount", False)
        self.assertEqual(nt.plugin_tool_names(), set())
        out = plugins.run_plugin_tool("word_count", "{}")
        self.assertIn("unknown tool", out)

    def test_read_only_role_blocks_plugin_tool(self):
        self._install()
        import ai.assistant as assistant_module
        stub = assistant_module.Assistant.__new__(assistant_module.Assistant)
        stub._active_role = "review"
        out = stub._execute_tool({"name": "word_count", "arguments": "{}"})
        self.assertIn("blocked", out)


if __name__ == "__main__":
    unittest.main()

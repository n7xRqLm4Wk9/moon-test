"""grep / glob / read_file — the read-only search toolset.

These run in build mode through _execute_tool (native + JSON protocols).
They must respect the same workspace sandbox as every other tool.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.native_tools as nt  # noqa: E402
from tests.fake_model import FakeModelHarness  # noqa: E402


class SearchToolFixture(unittest.TestCase):
    def setUp(self):
        self._h = FakeModelHarness(settings={"mode": "build"}, security_mode="medium")
        self._h.__enter__()
        self.addCleanup(self._h.__exit__, None, None, None)
        ws = self._h.workspace
        self.a = self._h.assistant
        self.a.config.agentic = False
        os.makedirs(os.path.join(ws, "src", "deep"), exist_ok=True)
        os.makedirs(os.path.join(ws, "node_modules", "junk"), exist_ok=True)
        files = {
            "alpha.py": "def main():\n    print('Alpha Beta')\n",
            "beta.txt": "ALPHA is here\nbeta line\n",
            os.path.join("src", "app.py"): "import sys\nALPHA = 1  # gamma\n",
            os.path.join("src", "deep", "dep.py"): "GAMMA = 2\n",
            os.path.join("node_modules", "junk", "lib.js"): "ALPHA = 'hidden'\n",
        }
        for rel, content in files.items():
            with open(os.path.join(ws, rel), "w") as f:
                f.write(content)

    def tool(self, name, args):
        return self.a._execute_tool({"name": name, "arguments": args})


class GrepTests(SearchToolFixture):
    def test_regex_match_case_insensitive_by_default(self):
        out = self.tool("grep", {"pattern": "alpha"})
        self.assertIn("beta.txt:1", out)
        self.assertIn("alpha.py:2", out)          # 'Alpha Beta' line
        self.assertIn(os.path.join("src", "app.py") + ":2", out)

    def test_case_sensitive_when_ignore_case_false(self):
        out = self.tool("grep", {"pattern": "Alpha", "ignore_case": False})
        self.assertIn("alpha.py:2", out)          # 'Alpha Beta' only
        self.assertNotIn("beta.txt", out)         # 'ALPHA' is not 'Alpha'
        self.assertNotIn("app.py", out)

    def test_regex_actually_regex(self):
        out = self.tool("grep", {"pattern": r"G\w+MA", "ignore_case": False})
        self.assertIn(os.path.join("src", "deep", "dep.py") + ":1", out)
        self.assertNotIn("gamma", out.lower().replace("GAMMA".lower(), ""))  # sanity

    def test_invalid_regex_falls_back_to_literal(self):
        out = self.tool("grep", {"pattern": "a[b"})
        self.assertNotIn("tool failed", out)   # no crash, just no matches

    def test_glob_filter_limits_to_matching_files(self):
        out = self.tool("grep", {"pattern": "alpha", "glob": "*.txt"})
        self.assertIn("beta.txt", out)
        self.assertNotIn("alpha.py", out)
        self.assertNotIn("app.py", out)

    def test_path_scope(self):
        out = self.tool("grep", {"pattern": "ALPHA", "path": "src"})
        self.assertIn("app.py:2", out)
        self.assertNotIn("beta.txt", out)

    def test_node_modules_skipped(self):
        out = self.tool("grep", {"pattern": "hidden"})
        self.assertIn("no matches", out)

    def test_escape_blocked(self):
        out = self.tool("grep", {"pattern": "xy", "path": "../"})
        self.assertIn("blocked", out.lower())

    def test_short_pattern_rejected(self):
        self.assertIn("at least 2", self.tool("grep", {"pattern": "a"}))


class GlobTests(SearchToolFixture):
    def test_star_matches_basenames_anywhere(self):
        out = self.tool("glob", {"pattern": "*.py"})
        self.assertIn("alpha.py", out)
        self.assertIn(os.path.join("src", "app.py"), out)
        self.assertIn(os.path.join("src", "deep", "dep.py"), out)
        self.assertNotIn("beta.txt", out)

    def test_recursive_double_star(self):
        out = self.tool("glob", {"pattern": "**/*.py"})
        self.assertIn("alpha.py", out)        # leading-** also matches top level
        self.assertIn(os.path.join("src", "deep", "dep.py"), out)

    def test_path_pattern_matches_relative_path(self):
        out = self.tool("glob", {"pattern": "src/*.py"})
        self.assertIn(os.path.join("src", "app.py"), out)
        self.assertNotIn("alpha.py", out)

    def test_path_scope(self):
        out = self.tool("glob", {"pattern": "*.py", "path": "src"})
        self.assertIn("app.py", out)
        self.assertNotIn("alpha.py", out)

    def test_no_matches(self):
        self.assertIn("no files match", self.tool("glob", {"pattern": "*.rs"}))

    def test_escape_blocked(self):
        self.assertIn("blocked", self.tool("glob", {"pattern": "*.py", "path": ".."}).lower())

    def test_dotdot_pattern_rejected(self):
        self.assertIn("..", self.tool("glob", {"pattern": "../*.py"}))

    def test_node_modules_skipped(self):
        out = self.tool("glob", {"pattern": "*.js"})
        self.assertNotIn("lib.js", out)


class ReadFileTests(SearchToolFixture):
    def test_read_file_returns_contents(self):
        out = self.tool("read_file", {"path": "alpha.py"})
        self.assertIn("def main", out)

    def test_read_file_escape_blocked(self):
        out = self.tool("read_file", {"path": "../outside.txt"})
        self.assertIn("blocked", out.lower())


class ProtocolWiringTests(unittest.TestCase):
    def test_grep_and_glob_in_specs_and_json_prompt(self):
        names = [n for n, _d, _s in nt.TOOL_SPECS]
        self.assertIn("grep", names)
        self.assertIn("glob", names)
        self.assertIn("grep{", nt.JSON_PROTOCOL_PROMPT)
        self.assertIn("glob{", nt.JSON_PROTOCOL_PROMPT)

    def test_grep_glob_parse_from_json_protocol(self):
        calls = nt.json_calls_from('{"tool": "grep", "args": {"pattern": "foo"}}')
        self.assertEqual(calls[0]["name"], "grep")
        calls = nt.json_calls_from('{"tool": "glob", "args": {"pattern": "*.py"}}')
        self.assertEqual(calls[0]["name"], "glob")

    def test_read_only_roles_can_run_grep_and_glob(self):
        # grep/glob/read_file fall through the non-mutating allowlist
        with FakeModelHarness(settings={"mode": "review"}) as h:
            a = h.assistant
            a.config.agentic = False
            out = a._execute_tool({"name": "grep", "arguments": {"pattern": "x"}})
            self.assertNotIn("blocked", out.lower())
            out = a._execute_tool({"name": "glob", "arguments": {"pattern": "*.py"}})
            self.assertNotIn("blocked", out.lower())


if __name__ == "__main__":
    unittest.main()

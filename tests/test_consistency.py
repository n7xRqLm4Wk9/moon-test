"""Static cross-file consistency checks for generator output.

Covers the reviewer fixture: index.html loads script.js (actual file is
game.js), getElementById('restart-btn') vs id="restart", CSS styles a
.scoreboard nothing uses — plus the repair pass and the REVIEW gate.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.consistency import check_files, splice_writes  # noqa: E402
import ai.fusion as fusion_module  # noqa: E402

HTML = """<!DOCTYPE html>
<html><head></head>
<body>
<div id="scoreboard">0</div>
<button id="restart">again</button>
<script src="script.js"></script>
</body></html>
"""
JS = """const btn = document.getElementById('restart-btn');
btn.addEventListener('click', () => location.reload());
"""
CSS = """body { margin: 0; }
.scoreboard { font-size: 24px; }
"""

CONSISTENT_HTML = HTML.replace('src="script.js"', 'src="game.js"') \
                       .replace('id="restart"', 'id="restart-btn"')


class CheckFilesTests(unittest.TestCase):
    def test_reviewer_fixture_reports_all_three_kinds(self):
        files = {"index.html": HTML, "game.js": JS, "style.css": CSS}
        issues = check_files(files)
        kinds = {i["kind"] for i in issues}
        self.assertIn("file_ref", kinds)     # script.js missing
        self.assertIn("id_ref", kinds)       # restart-btn vs id="restart"
        self.assertIn("css_class", kinds)    # .scoreboard styled but unused

    def test_file_ref_names_missing_script(self):
        issues = check_files({"index.html": HTML, "game.js": JS})
        refs = [i for i in issues if i["kind"] == "file_ref"]
        self.assertEqual([i["ref"] for i in refs], ["script.js"])

    def test_id_ref_reports_getElementById_mismatch(self):
        issues = check_files({"index.html": HTML, "game.js": JS})
        refs = [i for i in issues if i["kind"] == "id_ref"]
        self.assertTrue(any(i["ref"] == "restart-btn" for i in refs), issues)

    def test_css_hook_unused_is_reported(self):
        css = ".scoreboard { color: red; }\n"
        files = {"index.html": CONSISTENT_HTML, "style.css": css}
        issues = check_files(files)
        refs = [i for i in issues if i["kind"] == "css_class"]
        self.assertEqual([i["ref"] for i in refs], ["scoreboard"])

    def test_consistent_set_reports_nothing(self):
        files = {
            "index.html": CONSISTENT_HTML,
            "game.js": "const btn = document.getElementById('restart-btn');\n",
            "style.css": "#scoreboard { font-size: 24px; }\n#restart-btn { color: red; }\n",
        }
        self.assertEqual(check_files(files), [])

    def test_external_and_absolute_refs_are_ignored(self):
        html = ('<html><head><script src="https://cdn.example.com/x.js"></script>\n'
                '<script src="//cdn.example.com/y.js"></script>\n'
                '<link href="data:text/css,body{}"></head>'
                '<body><img src="/abs/pic.png"></body></html>')
        self.assertEqual(check_files({"index.html": html}), [])

    def test_reference_to_file_on_disk_is_accepted(self):
        html = '<html><body><script src="lib/already-there.js"></script></body></html>'
        issues = check_files({"index.html": html},
                             exists=lambda p: p == "lib/already-there.js")
        self.assertEqual([i for i in issues if i["kind"] == "file_ref"], [])

    def test_id_assigned_dynamically_counts_as_defined(self):
        html = '<html><body></body></html>'
        js = 'const d = document.createElement("div");\nd.id = "panel";\ndocument.getElementById("panel");\n'
        issues = check_files({"index.html": html, "app.js": js})
        self.assertEqual([i for i in issues if i["kind"] == "id_ref"], [])

    def test_class_added_via_classlist_counts_as_used(self):
        html = '<html><body><div></div></body></html>'
        js = 'const d = document.querySelector("div");\nd.classList.add("active");\n'
        css = 'div { color: black; }\n.active { color: red; }\n'
        issues = check_files({"index.html": html, "app.js": js, "style.css": css})
        self.assertEqual([i for i in issues if i["kind"] in ("css_class", "class_ref")], [])

    def test_subdirectory_reference_resolution(self):
        files = {
            "web/index.html": '<html><body><script src="js/app.js"></script></body></html>',
            "web/js/app.js": "console.log(1)\n",
        }
        self.assertEqual(check_files(files), [])

    def test_non_web_files_are_ignored(self):
        files = {"main.py": "print('hello')\n", "notes.txt": "restart-btn\n"}
        self.assertEqual(check_files(files), [])

    def test_issues_are_deterministic_order(self):
        files = {"b.js": "getElementById('nope-b')", "a.js": "getElementById('nope-a')",
                 "index.html": '<html><body></body></html>'}
        issues = check_files(files)
        keys = [(i["file"], i["ref"]) for i in issues]
        self.assertEqual(keys, sorted(keys))


class SpliceWritesTests(unittest.TestCase):
    def test_replaces_block_in_place(self):
        combined = ('<write_file path="a.txt">old a\n</write_file>\n'
                    '<run_cmd>ls</run_cmd>\n'
                    '<write_file path="b.txt">old b\n</write_file>\n')
        out = splice_writes(combined, {"b.txt": "new b\n"})
        self.assertIn("new b", out)
        self.assertNotIn("old b", out)
        self.assertIn("old a", out)
        self.assertIn("<run_cmd>ls</run_cmd>", out)

    def test_appends_missing_block(self):
        out = splice_writes("<run_cmd>ls</run_cmd>\n", {"new.txt": "data\n"})
        self.assertIn('<write_file path="new.txt">\ndata\n</write_file>', out)

    def test_handles_unclosed_block_replacement(self):
        combined = '<write_file path="a.txt">cut off'
        out = splice_writes(combined, {"a.txt": "full\n"})
        self.assertIn("full", out)
        self.assertNotIn("cut off", out)


class FusionConsistencyTests(unittest.TestCase):
    def _fusion(self, tmp):
        f = fusion_module.Fusion()
        f.workspace = tmp
        return f

    def test_repair_pass_fixes_drift_and_verify_passes(self):
        import tempfile, shutil
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        f = self._fusion(tmp)

        plan_raw = ('<subtask file="index.html">write the html</subtask>\n'
                    '<subtask file="game.js">write the game</subtask>')
        executor_outs = [
            '<write_file path="index.html">' + HTML + '</write_file>',
            '<write_file path="game.js">' + JS + '</write_file>',
        ]
        repair_out = ('<write_file path="index.html">' + CONSISTENT_HTML + '</write_file>')
        issue_seen = []

        def fake_openrouter(msgs, model, **kwargs):
            content = msgs[0]["content"]
            if "VERIFICATION" in content.upper() or "FIRST line" in content:
                return "PASS"
            return plan_raw

        def fake_resilient(msgs, model, **kwargs):
            content = msgs[0]["content"]
            if "CROSS-FILE INCONSISTENCIES" in content:
                return repair_out, None
            return executor_outs.pop(0), None

        import unittest.mock as mock
        with mock.patch.object(fusion_module, "call_openrouter", fake_openrouter), \
             mock.patch.object(fusion_module, "call_resilient", fake_resilient):
            combined = f.run("make a chess game", "", "",
                            on_repair=lambda issues: issue_seen.extend(issues))
        self.assertTrue(issue_seen, "repair pass was not triggered")
        self.assertIn('src="game.js"', combined)
        self.assertIn('id="restart-btn"', combined)

    def test_unrepaired_drift_fails_review_gate_without_verify_call(self):
        import tempfile, shutil
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        f = self._fusion(tmp)

        plan_raw = '<subtask file="index.html">write the html</subtask>\n<subtask file="game.js">write the js</subtask>'
        executor_outs = [
            '<write_file path="index.html">' + HTML + '</write_file>',
            '<write_file path="game.js">' + JS + '</write_file>',
        ]
        verify_called = []

        def fake_openrouter(msgs, model, **kwargs):
            content = msgs[0]["content"]
            if "VERIFICATION" in content.upper() or "FIRST line" in content:
                verify_called.append(True)
                return "PASS"
            return plan_raw

        def fake_resilient(msgs, model, **kwargs):
            if "CROSS-FILE INCONSISTENCIES" in msgs[0]["content"]:
                return "I cannot fix this", None   # no write_file blocks → unrepaired
            return executor_outs.pop(0), None

        import unittest.mock as mock
        with mock.patch.object(fusion_module, "call_openrouter", fake_openrouter), \
             mock.patch.object(fusion_module, "call_resilient", fake_resilient):
            with self.assertRaises(fusion_module.FusionError):
                f.run("make a chess game", "", "")
        self.assertEqual(verify_called, [], "static gate must run before the model verify")

    def test_already_written_files_feed_later_subtasks(self):
        f = fusion_module.Fusion()  # no workspace — write-time check only
        seen_contexts = []

        plan_raw = ('<subtask file="a.js">write a</subtask>\n'
                    '<subtask file="b.js">write b using a</subtask>')

        def fake_openrouter(msgs, model, **kwargs):
            content = msgs[0]["content"]
            if "VERIFICATION" in content.upper() or "FIRST line" in content:
                return "PASS"
            return plan_raw

        outputs = iter([
            '<write_file path="a.js">const secret_marker = 42;\n</write_file>',
            '<write_file path="b.js">console.log(secret_marker);\n</write_file>',
        ])

        def fake_resilient(msgs, model, **kwargs):
            seen_contexts.append(msgs[1]["content"])
            return next(outputs), None

        import unittest.mock as mock
        with mock.patch.object(fusion_module, "call_openrouter", fake_openrouter), \
             mock.patch.object(fusion_module, "call_resilient", fake_resilient):
            f.run("build something", "", "")
        self.assertEqual(len(seen_contexts), 2)
        self.assertNotIn("FILES ALREADY WRITTEN", seen_contexts[0])
        self.assertIn("FILES ALREADY WRITTEN", seen_contexts[1])
        self.assertIn("secret_marker", seen_contexts[1])

    def test_review_subtask_also_sees_written_contract(self):
        f = fusion_module.Fusion()
        seen = []

        plan_raw = ('<subtask file="only.js">write it</subtask>\n'
                    '<subtask file="only.js" role="review">review it</subtask>')

        def fake_openrouter(msgs, model, **kwargs):
            return "PASS" if ("VERIFICATION" in msgs[0]["content"].upper()
                              or "FIRST line" in msgs[0]["content"]) else plan_raw

        outputs = iter([
            '<write_file path="only.js">const marker_z = 7;\n</write_file>',
            "nothing critical",
        ])

        def fake_resilient(msgs, model, **kwargs):
            seen.append(msgs[1]["content"])
            return next(outputs), None

        import unittest.mock as mock
        with mock.patch.object(fusion_module, "call_openrouter", fake_openrouter), \
             mock.patch.object(fusion_module, "call_resilient", fake_resilient):
            f.run("build", "", "")
        self.assertEqual(len(seen), 2)
        self.assertIn("marker_z", seen[1])


if __name__ == "__main__":
    unittest.main()

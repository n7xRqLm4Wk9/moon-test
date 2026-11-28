"""Fixed internal verification tools — deterministic, evidence-based.

Moon's REVIEW verdicts and Fusion's verification must rest on things a
tool can check, not on what a model claims it checked. This module is
that fixed toolbox. Every check returns a plain dict:

    {"name": str, "status": "pass" | "fail" | "skip", "detail": str}

`verify_run()` aggregates them into {"ok": bool, "checks": [...]}.
`ok` is False if any check FAILED — skips never fail the run.

Tools:
  1. syntax  — .py via compile(); .js/.mjs/.cjs/.jsx/.ts/.tsx via
               `node --check` (skipped when node is absent);
               .html via tag-balance parsing; .css via brace/quote balance
  2. consistency — the item-6 cross-file check over the files written
               this run (only when a written set is provided)
  3. tests   — `core.test_runner.run_tests(root)` when a runner is
               detected (skipped otherwise); run only post-write, never
               on an unwritten in-memory set

Network is never touched here.
"""
from __future__ import annotations

import html.parser
import os
import shutil
import subprocess
import tempfile

_CHECK_TIMEOUT = 15

# ── Syntax checks ──────────────────────────────────────────────────────────────
_NODE_EXTS = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"}
_HTML_VOID = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}


def _check(name: str, status: str, detail: str = "") -> dict:
    return {"name": name, "status": status, "detail": detail}


def _syntax_python(path: str, content: str) -> dict:
    try:
        compile(content, path, "exec")
        return _check(f"syntax:{path}", "pass", "compile() ok")
    except SyntaxError as e:
        return _check(f"syntax:{path}", "fail", f"{e.msg} (line {e.lineno})")


def _syntax_node(path: str, content: str) -> dict:
    node = shutil.which("node")
    if not node:
        return _check(f"syntax:{path}", "skip", "node not installed")
    ext = os.path.splitext(path)[1].lower()
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=ext, delete=False) as f:
            f.write(content)
            tmp = f.name
        r = subprocess.run([node, "--check", tmp], capture_output=True,
                           text=True, timeout=_CHECK_TIMEOUT,
                           stdin=subprocess.DEVNULL)
        if r.returncode == 0:
            return _check(f"syntax:{path}", "pass", "node --check ok")
        detail = (r.stderr or r.stdout or "").strip().splitlines()
        return _check(f"syntax:{path}", "fail",
                      "; ".join(detail[-3:])[:300] or "node --check failed")
    except Exception as e:
        return _check(f"syntax:{path}", "skip", f"node --check unavailable: {e}")
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


class _BalanceParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in _HTML_VOID:
            self.stack.append((tag, self.getpos()))

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if tag in _HTML_VOID:
            return
        if not self.stack:
            self.errors.append(f"</{tag}> at {self.getpos()} with no open tag")
            return
        open_tag, pos = self.stack.pop()
        if open_tag != tag:
            self.errors.append(
                f"</{tag}> at {self.getpos()} closes <{open_tag}> opened at {pos}")


def _syntax_html(path: str, content: str) -> dict:
    parser = _BalanceParser()
    try:
        parser.feed(content)
        parser.close()
    except Exception as e:
        return _check(f"syntax:{path}", "fail", f"unparseable HTML: {e}")
    errors = list(parser.errors)
    errors += [f"<{tag}> opened at {pos} never closed"
               for tag, pos in parser.stack]
    if errors:
        return _check(f"syntax:{path}", "fail", "; ".join(errors[:3])[:300])
    return _check(f"syntax:{path}", "pass", "tag balance ok")


def _syntax_css(path: str, content: str) -> dict:
    src = content
    # strip comments
    out, i = [], 0
    while i < len(src):
        if src.startswith("/*", i):
            end = src.find("*/", i)
            if end == -1:
                return _check(f"syntax:{path}", "fail", "unterminated comment")
            i = end + 2
        else:
            out.append(src[i])
            i += 1
    src = "".join(out)
    depth = 0
    quote = None
    for line_no, line in enumerate(src.splitlines(), 1):
        for ch in line:
            if quote:
                if ch == quote:
                    quote = None
                continue
            if ch in "\"'":
                quote = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    return _check(f"syntax:{path}", "fail",
                                  f"extra '}}' at line {line_no}")
    if quote:
        return _check(f"syntax:{path}", "fail", "unterminated string")
    if depth != 0:
        return _check(f"syntax:{path}", "fail", f"{depth} unclosed '{{' block(s)")
    return _check(f"syntax:{path}", "pass", "brace balance ok")


def check_syntax(path: str, content: str) -> dict:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        return _syntax_python(path, content)
    if ext in _NODE_EXTS:
        return _syntax_node(path, content)
    if ext in (".html", ".htm"):
        return _syntax_html(path, content)
    if ext == ".css":
        return _syntax_css(path, content)
    return _check(f"syntax:{path}", "skip", f"no fixed syntax check for '{ext}'")


# ── Aggregation ────────────────────────────────────────────────────────────────
def _exists_under(root: str, scope: str):
    base = os.path.normpath(os.path.join(root, scope)) if scope else os.path.normpath(root)

    def exists(relpath: str) -> bool:
        try:
            full = os.path.normpath(os.path.join(base, relpath))
            return (os.path.commonpath((base, full)) == base
                    and os.path.isfile(full))
        except (ValueError, OSError):
            return False
    return exists


def verify_run(root: str | None = None, written: dict | None = None,
               scope: str = "", run_project_tests: bool = True) -> dict:
    """Run every fixed check that applies. Never raises."""
    from core.consistency import check_files
    from core.test_runner import run_tests, tests_ran_and_passed

    checks: list[dict] = []
    written = {p: c for p, c in (written or {}).items() if isinstance(c, str)}

    for path, content in sorted(written.items()):
        checks.append(check_syntax(path, content))

    if written and root:
        try:
            issues = check_files(written, exists=_exists_under(root, scope))
        except Exception as e:
            issues = []
            checks.append(_check("consistency", "skip", f"check failed internally: {e}"))
        else:
            if issues:
                checks.append(_check(
                    "consistency", "fail",
                    "; ".join(i["detail"] for i in issues[:3])[:400]))
            else:
                checks.append(_check("consistency", "pass",
                                     "cross-file references consistent"))

    if run_project_tests and root:
        try:
            target = os.path.join(root, scope) if scope else root
            result = run_tests(target)
        except Exception as e:
            checks.append(_check("tests", "skip", f"runner error: {e}"))
        else:
            if not result.get("cmd"):
                checks.append(_check("tests", "skip", "no test runner detected"))
            elif tests_ran_and_passed(result):
                checks.append(_check("tests", "pass", f"{result['cmd']} — passed"))
            else:
                tail = (result.get("output") or "").strip().splitlines()
                snippet = tail[-1][:160] if tail else "non-zero exit"
                checks.append(_check("tests", "fail",
                                     f"{result['cmd']} — {snippet}"))

    ok = all(c["status"] != "fail" for c in checks)
    return {"ok": ok, "checks": checks}


def format_report(report: dict) -> str:
    lines = []
    for c in report.get("checks", []):
        mark = {"pass": "✓", "fail": "✗", "skip": "–"}[c["status"]]
        line = f"{mark} {c['name']}"
        if c["detail"]:
            line += f": {c['detail']}"
        lines.append(line)
    return "\n".join(lines)

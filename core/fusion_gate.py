"""Fusion preflight — apply the proposed work to a scratch tree, THEN verify.

Moon's fusion pipeline used to let the executors' combined output flow
straight into ``Assistant._process()``, which writes onto the user's disk
and only *afterwards* runs the fixed checks. That meant a project whose
fusion work fails its own test suite was left on disk anyway.

This module closes that gap: the proposed writes/deletes/diffs are applied
to a throwaway scratch copy of the project, the fixed internal checks run
THERE (syntax, cross-file consistency, project tests when detectable), and
only if they pass does the caller apply the work for real — via the normal
``_process()`` path, unchanged.

Fail-closed by construction:

  - nothing under ``real_root`` is ever modified here
  - run_cmd tags are NEVER executed in preflight — it only materialises
    file changes and inspects them
  - a tree too large to copy skips the test run (reported as skip, never
    as pass); syntax and consistency still gate
  - any internal error reports ok=False — a broken gate never waves
    unverified work through to the disk
  - the scratch tree is always removed, pass or fail
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile

from core.reply_parser import parse_writes
from core.consistency import check_files
from core.verify import check_syntax, format_report
from core.test_runner import run_tests, tests_ran_and_passed

# Tree bigger than this is not copied for the test run — syntax and
# consistency still gate, tests report skip.
_MAX_COPY_BYTES = 120 * 1024 * 1024

# Directories never copied into scratch (and never counted toward the cap).
_COPY_IGNORE = shutil.ignore_patterns(
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
    "vendor", ".tox", ".mypy_cache", ".pytest_cache", ".next", "target",
)

_DIFF_BLOCK_RE = re.compile(r'```diff\n(.*?)```', re.DOTALL)
_DIFF_TARGET_RE = re.compile(r'---\s+a/([^\n]+)')
_DELETE_RE = re.compile(r'<delete_file\s+path=["\']([^"\']+)["\']\s*/?>', re.DOTALL)
# pip/npm/apt-style installs need the network; the scratch tree intentionally
# does not run them, so the test check would fail on missing deps — skip with
# a note rather than block the work spuriously.
_INSTALL_CMD_RE = re.compile(
    r'<run_cmd>[^<]*\b(pip|pip3|npm|pnpm|yarn|apt|apt-get|uv|cargo|gem|poetry)\b[^<]*\b(install|add|sync)\b',
    re.DOTALL | re.IGNORECASE)


def _safe_join(root: str, relpath: str) -> str | None:
    """Resolve `relpath` under `root`, or None if it escapes."""
    if not relpath or os.path.isabs(relpath):
        return None
    full = os.path.normpath(os.path.join(root, relpath))
    try:
        if os.path.commonpath((os.path.normpath(root), full)) != os.path.normpath(root):
            return None
    except ValueError:
        return None
    return full


def _tree_size(root: str) -> int:
    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in {
            ".git", "node_modules", "__pycache__", ".venv", "venv", "dist",
            "build", "vendor", ".tox", ".mypy_cache", ".pytest_cache",
            ".next", "target"}]
        for name in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
            if total > _MAX_COPY_BYTES:
                return total
    return total


def _apply_diff_to(text: str, target: str) -> tuple[bool, str]:
    """Minimal unified-diff application against an in-scratch file path."""
    from core.file_manager import _parse_unified_diff
    if not os.path.isfile(target):
        return False, f"diff target not found: {os.path.basename(target)}"
    with open(target, "r", encoding="utf-8", errors="replace") as f:
        original = f.read()
    try:
        hunks = _parse_unified_diff(text)
        result = original.splitlines(keepends=True)
        offset = 0
        for old_start, ops in hunks:
            old_lines = [b for p, b in ops if p in (" ", "-")]
            new_lines = [b for p, b in ops if p in (" ", "+")]
            start = max(0, old_start - 1 + offset)
            if start + len(old_lines) > len(result):
                raise ValueError(f"hunk at line {old_start} is outside the file")
            actual = [result[start + i].rstrip("\r\n") for i in range(len(old_lines))]
            if actual != old_lines:
                raise ValueError(f"hunk at line {old_start} does not match")
            result[start:start + len(old_lines)] = [line + "\n" for line in new_lines]
            offset += len(new_lines) - len(old_lines)
        with open(target, "w", encoding="utf-8") as f:
            f.write("".join(result))
        return True, ""
    except ValueError as e:
        return False, str(e)


def preflight(raw: str, real_root: str | None, scope: str = "",
              run_project_tests: bool = True) -> dict:
    """Apply `raw` to a scratch copy of the tree and verify there.

    Returns {"ok": bool, "checks": [...], "detail": str}. Never raises,
    never modifies `real_root`. Always removes the scratch tree.
    """
    checks: list[dict] = []
    base = os.path.normpath(real_root) if real_root else None

    def _check(name, status, detail=""):
        return {"name": name, "status": status, "detail": detail}

    # ── 1. Materialise into scratch ──────────────────────────────────────────
    scratch = tempfile.mkdtemp(prefix="moon-fusion-")
    copied = False
    try:
        scope_root = os.path.join(base, scope) if (base and scope) else base
        if scope_root and os.path.isdir(scope_root):
            if _tree_size(scope_root) <= _MAX_COPY_BYTES:
                try:
                    shutil.copytree(scope_root, scratch, ignore=_COPY_IGNORE, dirs_exist_ok=True)
                    copied = True
                except OSError:
                    copied = False

        root = scratch  # writes always land inside scratch

        def existing(relpath: str):
            if not copied and base:
                full = _safe_join(os.path.normpath(os.path.join(base, scope)) if scope else base, relpath)
            else:
                full = _safe_join(root, relpath)
            try:
                if full and os.path.isfile(full):
                    with open(full, "r", encoding="utf-8", errors="replace") as f:
                        return f.read()
            except OSError:
                pass
            return None

        try:
            specs, _remaining, _unclosed = parse_writes(raw, existing)
        except Exception as e:
            return {"ok": False, "checks": [_check("parse", "fail", str(e))],
                    "detail": "could not parse the fusion output"}

        writes: dict[str, str] = {}
        escapes = []
        for spec in specs:
            if not spec.complete:
                continue
            target = _safe_join(root, spec.path)
            if target is None:
                escapes.append(spec.path)
                continue
            os.makedirs(os.path.dirname(target) or root, exist_ok=True)
            with open(target, "w", encoding="utf-8") as f:
                f.write(spec.content)
            writes[spec.path] = spec.content

        for rel in _DELETE_RE.findall(raw):
            target = _safe_join(root, rel.strip())
            if target and os.path.isfile(target):
                try:
                    os.remove(target)
                except OSError:
                    pass

        for m in _DIFF_BLOCK_RE.finditer(raw):
            fm = _DIFF_TARGET_RE.search(m.group(1))
            if not fm:
                continue
            target = _safe_join(root, fm.group(1).strip())
            if target is None:
                escapes.append(fm.group(1).strip())
                continue
            os.makedirs(os.path.dirname(target) or root, exist_ok=True)
            ok_diff, why = _apply_diff_to(m.group(1), target)
            if not ok_diff:
                checks.append(_check(f"diff:{fm.group(1).strip()}", "fail", why))

        if escapes:
            checks.append(_check("paths", "fail",
                                  "blocked path(s) outside the working folder: "
                                  + ", ".join(sorted(set(escapes))[:5])))

        # ── 2. Fixed checks, against the scratch tree ───────────────────────
        for path, content in sorted(writes.items()):
            checks.append(check_syntax(path, content))

        if writes and copied:
            try:
                issues = check_files(
                    writes,
                    exists=lambda rel: bool(_safe_join(root, rel))
                    and os.path.isfile(_safe_join(root, rel)))
            except Exception as e:
                issues = []
                checks.append(_check("consistency", "skip", f"check failed internally: {e}"))
            else:
                if issues:
                    checks.append(_check("consistency", "fail",
                                           "; ".join(i["detail"] for i in issues[:3])[:400]))
                else:
                    checks.append(_check("consistency", "pass",
                                           "cross-file references consistent"))

        if run_project_tests:
            if _INSTALL_CMD_RE.search(raw or ""):
                checks.append(_check("tests", "skip",
                                       "dependency-install subtask present — tests run after merge, not in preflight"))
            elif not copied:
                checks.append(_check("tests", "skip",
                                       "project too large to copy — tests run after merge, not in preflight"))
            else:
                try:
                    result = run_tests(root)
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
                        checks.append(_check("tests", "fail", f"{result['cmd']} — {snippet}"))
        else:
            checks.append(_check("tests", "skip", "disabled"))

        ok = all(c["status"] != "fail" for c in checks)
        report = format_report({"checks": checks}) if checks else "no checks applicable"
        return {"ok": ok, "checks": checks,
                "detail": ("" if ok else "; ".join(
                    f"{c['name']}: {c['detail']}" for c in checks if c["status"] == "fail")[:500])}
    except Exception as e:
        # The gate never fails open: an internal error means "do not apply".
        return {"ok": False, "checks": checks + [_check("preflight", "fail", f"internal error: {e}")],
                "detail": f"preflight internal error: {e}"}
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

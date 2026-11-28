"""
TestRunner — runs tests and feeds results back to AI.
Supports: pytest, npm test, node, sh, Gradle, Maven. Includes specific
target testing.
"""
from __future__ import annotations
import os, subprocess, shlex
from core.analyser import cmd_timeout
from core.theme import DIM, TEXT as WB, OK as GRN, ERR as RED, RST

def _gradle_cmd(workspace: str) -> str:
    """Prefer the wrapper (./gradlew) when present — it pins a project's
    intended Gradle version, whereas a bare `gradle` depends on whatever
    happens to be on PATH, which may not exist at all in Termux."""
    return "./gradlew" if os.path.exists(os.path.join(workspace, "gradlew")) else "gradle"

def detect_test_cmd(workspace: str) -> str | None:
    # Commands deliberately have NO `| head` / `| tail`. A pipeline's exit
    # status is the last command's status, so piping hid test failures from
    # run_tests(); output is truncated in Python instead.
    files = os.listdir(workspace) if os.path.isdir(workspace) else []
    if any(f.startswith("test_") or f.endswith("_test.py") for f in files): return "python -m pytest -x -q"
    if "pytest.ini" in files or "setup.cfg" in files or "pyproject.toml" in files: return "python -m pytest -x -q"
    if "package.json" in files: return "npm test"
    if any(f.endswith("_test.js") or f.endswith(".test.js") or f.endswith(".spec.js") for f in files): return "node --test"
    if any(f.endswith("_test.ts") or f.endswith(".test.ts") for f in files): return "npx jest"
    if "build.gradle" in files or "build.gradle.kts" in files:
        return f"{_gradle_cmd(workspace)} test --console=plain -q"
    if "pom.xml" in files: return "mvn -q -B test"
    return None

def tests_ran_and_passed(result: dict) -> bool:
    """True only when a runner was found and it exited successfully.

    Callers used to check `failed == 0`, which also matched "no runner
    detected" and produced a false '✓ all tests passed'.
    """
    return bool(result.get("cmd")) and result.get("failed", 0) == 0

def run_tests(workspace: str, cmd: str | None = None) -> dict:
    """Run tests, return {output, passed, failed, cmd}.

    `failed` is derived from the process exit code, not from words that
    happen to appear in the output.
    """
    if not cmd:
        cmd = detect_test_cmd(workspace)
    if not cmd:
        return {"output": "no test runner detected", "passed": 0, "failed": 0, "cmd": None}
    timeout = cmd_timeout(cmd)
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True,
                           text=True, timeout=timeout, cwd=workspace,
                           stdin=subprocess.DEVNULL)
        output = (r.stdout + r.stderr).strip()
        if len(output) > 2000:
            output = output[:2000] + "\n... [truncated]"
        ok = r.returncode == 0
        return {"output": output, "passed": 1 if ok else 0,
                "failed": 0 if ok else 1, "cmd": cmd}
    except subprocess.TimeoutExpired:
        return {"output": f"[test timeout after {timeout}s]", "passed": 0, "failed": 1, "cmd": cmd}
    except Exception as e:
        return {"output": f"[error] {e}", "passed": 0, "failed": 1, "cmd": cmd}

def run_specific_test(target: str, workspace: str) -> dict:
    """Run a specific test file, function, or pattern. e.g. test_auth.py,
    TestUser::test_create, or (Gradle) com.example.FooTest.someMethod"""
    files = os.listdir(workspace) if os.path.isdir(workspace) else []
    safe_target = shlex.quote(target)
    # Python pytest
    cmd = f"python -m pytest {safe_target} -v"
    if "package.json" in files and not target.endswith(".py"):
        cmd = f"npm test -- --testNamePattern={safe_target}"
    elif ("build.gradle" in files or "build.gradle.kts" in files) and not target.endswith(".py"):
        cmd = f"{_gradle_cmd(workspace)} test --console=plain -q --tests {safe_target}"
    elif "pom.xml" in files and not target.endswith(".py"):
        cmd = f"mvn -q -B test -Dtest={safe_target}"
    timeout = cmd_timeout(cmd)
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True,
                           text=True, timeout=timeout, cwd=workspace,
                           stdin=subprocess.DEVNULL)
        output = (r.stdout + r.stderr).strip()
        ok = r.returncode == 0
        return {"output": output, "passed": 1 if ok else 0,
                "failed": 0 if ok else 1, "cmd": cmd}
    except subprocess.TimeoutExpired:
        return {"output": f"[timeout after {timeout}s]", "passed": 0, "failed": 1, "cmd": cmd}
    except Exception as e:
        return {"output": f"[error] {e}", "passed": 0, "failed": 1, "cmd": cmd}

def format_test_result(result: dict) -> str:
    if not result["cmd"]:
        return f"{DIM}  no tests found{RST}"
    icon = GRN + "✓" if tests_ran_and_passed(result) else RED + "✗"
    out  = [f"{icon}{RST} {WB}{result['cmd']}{RST}",
            f"{DIM}{result['output']}{RST}"]
    return "\n".join(out)

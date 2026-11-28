"""
Analyser — proactive code analysis: run files, lint, tail logs, feed results to AI.
"""
from __future__ import annotations
import os, subprocess, re, shutil
from core.theme import DIM, TEXT as WB, OK as GRN, ERR as RED, WARN as YL, RST

# ── Adaptive command timeouts ─────────────────────────────────────────────────
# Commands matching these substrings are genuinely slow (dependency
# downloads, compilation, full builds) and get a much longer timeout than
# the default. Without this, a cold `./gradlew build` — which downloads
# the Gradle wrapper distribution plus every dependency on first run,
# often several minutes even on good wifi — gets killed early, reported
# back to the model as a "failure", and sends it into a pointless fix
# loop on code that was never actually broken. Shared by every module
# that shells out on the model's behalf (this file, ai/assistant.py,
# core/test_runner.py) so the threshold only needs tuning in one place.
SLOW_CMD_MARKERS = (
    "gradle", "gradlew", "./gradlew", "mvn ", "maven",
    "npm install", "npm ci", "yarn install", "yarn add", "pnpm install",
    "pip install", "pip3 install", "poetry install", "poetry add",
    "apt install", "apt-get install", "pkg install", "docker build",
    "cargo build", "go build", "go mod download",
)
DEFAULT_CMD_TIMEOUT = 60     # generous default for one-off commands
SLOW_CMD_TIMEOUT    = 600    # 10 min — build/dependency-install commands
INTERACTIVE_TIMEOUT = 8      # kill interactive hangs fast — Moon cannot drive a TTY

# Commands that need a real terminal (editor, pager, REPL, interactive
# init). With stdin=DEVNULL most of them fail quickly on their own, but
# some still spin or eat CPU — so they get a hard 8-second ceiling and a
# clear message instead of a silent hang until the general timeout.
# A false positive costs one re-run; a false negative costs ten minutes.
# Best-effort heuristics, erring toward false positives (one clear message,
# user re-runs non-interactively) over false negatives (silent 10-minute hang).
INTERACTIVE_CMD_RE = re.compile(
    r"(?:^|[;&|]\s*|&&\s*|\|\|\s*)(?:sudo\s+)?"
    r"(?:vim?|nvim|nano|emacs|pico|helix|less|more|most|man|top|htop|btop|watch)\b"
    r"|(?:^|[;&|]\s*)(?:python3?|node|irb|ipython|mysql|psql|sqlite3|mongosh|redis-cli|telnet|ftp)\s*$"
    r"|git\s+commit(?![^\n]*(?:-m\b|--message\b|--file\b|-F\b))"   # no message flag -> editor
    r"|git\s+merge(?![^\n]*(?:-m\b|--message\b|--no-edit\b|--no-commit\b))"
    r"|git\s+revert(?![^\n]*(?:--no-edit\b|-n\b))"                  # revert opens an editor by default
    r"|git\s+rebase\s+(?:-i\b|--interactive\b)"
    r"|git\s+(?:tag|cherry-pick)\s+(?:-a\b|-e\b|--annotate\b|--edit\b)"
    r"(?![^\n]*(?:-m\b|--message\b|-F\b|--file\b))"
    r"|git\s+add\s+-p\b"
    r"|npm\s+(?:init|create)\b(?![^\n]*-y\b)"
    r"|npm\s+run\s+(?:dev|start)\b"
    r"|(?:^|[;&|]\s*)read\b",
    re.IGNORECASE,
)

def interactive_timeout(cmd: str):
    """INTERACTIVE_TIMEOUT if `cmd` needs a TTY, else None."""
    return INTERACTIVE_TIMEOUT if INTERACTIVE_CMD_RE.search(cmd or "") else None

def cmd_timeout(cmd: str, default: int = DEFAULT_CMD_TIMEOUT) -> int:
    low = cmd.lower()
    return SLOW_CMD_TIMEOUT if any(m in low for m in SLOW_CMD_MARKERS) else default

# ── Run a file and capture output ─────────────────────────────────────────────
RUNNERS = {
    ".py":   "python {file}",
    ".js":   "node {file}",
    ".ts":   "npx ts-node --skipProject {file}",
    ".sh":   "bash {file}",
    ".rb":   "ruby {file}",
    ".go":   "go run {file}",
    ".php":  "php {file}",
    ".rs":   "rustc {file} -o /tmp/_moon_rs_out 2>&1 && /tmp/_moon_rs_out",
}
# NOTE: Java/.java deliberately has no single-file RUNNERS entry. Standalone
# javac+java execution needs the public class name (not just the filename)
# to invoke correctly, and in practice Java work on a project big enough for
# Moon to help with is Gradle- or Maven-driven anyway — see
# core.test_runner.detect_test_cmd() and PROJECT_BUILD_FILES below for that
# project-level path instead.

# Project-level build file → (label, build tool). Used by ai/assistant.py to
# recognise a Gradle/Maven project up front (e.g. to set expectations about
# build time) even before any command has been run.
PROJECT_BUILD_FILES = {
    "build.gradle":     "Gradle",
    "build.gradle.kts": "Gradle",
    "pom.xml":          "Maven",
}

def run_file(path: str, workspace: str, timeout: int = 15) -> dict:
    """Run a single file, return {output, error, exit_code}."""
    ext  = os.path.splitext(path)[1].lower()
    tmpl = RUNNERS.get(ext)
    if not tmpl:
        return {"output": f"no runner for {ext}", "error": True, "exit_code": -1}
    cmd = tmpl.format(file=path)
    try:
        r = subprocess.run(
            cmd, shell=True, capture_output=True,
            text=True, timeout=timeout, cwd=workspace,
            stdin=subprocess.DEVNULL)
        combined = (r.stdout + r.stderr).strip()
        err_kws  = ("error","traceback","exception","syntaxerror",
                    "nameerror","typeerror","importerror","fatal","undefined")
        has_err  = r.returncode != 0 or any(k in combined.lower() for k in err_kws)
        return {"output": combined, "error": has_err, "exit_code": r.returncode}
    except subprocess.TimeoutExpired:
        return {"output": f"[timeout after {timeout}s]", "error": True, "exit_code": -1}
    except Exception as e:
        return {"output": f"[run error] {e}", "error": True, "exit_code": -1}


# ── Lint / static analysis ────────────────────────────────────────────────────
LINTERS = {
    ".py":  [
        ("ruff",   "ruff check {file} --output-format=concise 2>&1 | head -30"),
        ("flake8", "flake8 {file} --max-line-length=120 2>&1 | head -30"),
        ("pylint", "pylint {file} --score=no -f text 2>&1 | head -40"),
    ],
    ".js":  [
        ("eslint", "eslint {file} --no-eslintrc -c '{{\"env\":{{\"es2021\":true}}}}' 2>&1 | head -30"),
    ],
    ".ts":  [
        ("eslint", "eslint {file} 2>&1 | head -30"),
    ],
    ".go":  [
        ("go vet", "go vet {file} 2>&1"),
    ],
    ".sh":  [
        ("shellcheck", "shellcheck {file} 2>&1 | head -20"),
    ],
}

def lint_file(path: str, workspace: str) -> dict:
    """Run best available linter for file, return {tool, output, issues}."""
    ext      = os.path.splitext(path)[1].lower()
    options  = LINTERS.get(ext, [])

    for tool, tmpl in options:
        if shutil.which(tool.split()[0]):   # check tool is installed
            cmd = tmpl.format(file=path)
            try:
                r = subprocess.run(
                    cmd, shell=True, capture_output=True,
                    text=True, timeout=20, cwd=workspace,
                    stdin=subprocess.DEVNULL)
                output = (r.stdout + r.stderr).strip()
                issues = len(re.findall(r'error|warning|E\d{3,}|W\d{3,}', output, re.IGNORECASE))
                return {"tool": tool, "output": output, "issues": issues}
            except Exception as e:
                return {"tool": tool, "output": f"[lint error] {e}", "issues": 0}

    return {"tool": None, "output": "no linter available (install ruff, flake8, or eslint)", "issues": 0}


# ── Log tail ──────────────────────────────────────────────────────────────────
LOG_PATTERNS = ["*.log", "logs/*.log", "log/*.log", "*.out", "nohup.out"]

def find_logs(workspace: str) -> list[str]:
    """Find log files in workspace."""
    import glob
    found = []
    for pat in LOG_PATTERNS:
        found += glob.glob(os.path.join(workspace, pat))
    return sorted(found, key=os.path.getmtime, reverse=True)[:5]

def tail_log(path: str, lines: int = 30) -> str:
    """Return last N lines of a log file."""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            all_lines = f.readlines()
        tail = all_lines[-lines:]
        return "".join(tail).strip()
    except Exception as e:
        return f"[error reading log] {e}"

def run_with_log(cmd: str, workspace: str, timeout: int | None = None) -> dict:
    """Run a command and stream/capture full output."""
    if timeout is None:
        timeout = cmd_timeout(cmd, default=20)
    try:
        r = subprocess.run(
            cmd, shell=True, capture_output=True,
            text=True, timeout=timeout, cwd=workspace,
            stdin=subprocess.DEVNULL)
        output = (r.stdout + r.stderr).strip()
        return {"output": output, "exit_code": r.returncode,
                "error": r.returncode != 0}
    except subprocess.TimeoutExpired:
        return {"output": f"[timeout after {timeout}s]", "exit_code": -1, "error": True}
    except Exception as e:
        return {"output": f"[error] {e}", "exit_code": -1, "error": True}


# NOTE: specific-target test running lives in core/test_runner.py
# (run_specific_test) — that's the version ai/assistant.py imports.
# A near-duplicate used to live here too; removed to avoid the two
# copies drifting apart.


# ── Format helpers ────────────────────────────────────────────────────────────
def fmt_run(path: str, result: dict) -> str:
    icon = f"{GRN}✓{RST}" if not result["error"] else f"{RED}✗{RST}"
    out  = [f"  {icon} ran {WB}{path}{RST}  {DIM}(exit {result['exit_code']}){RST}"]
    if result["output"]:
        for line in result["output"].splitlines()[:25]:
            out.append(f"  {DIM}{line}{RST}")
    return "\n".join(out)

def fmt_lint(path: str, result: dict) -> str:
    if not result["tool"]:
        return f"  {DIM}{result['output']}{RST}"
    icon = f"{GRN}✓{RST}" if result["issues"] == 0 else f"{YL}!{RST}"
    out  = [f"  {icon} {DIM}{result['tool']}{RST}  {WB}{path}{RST}  "
            f"{DIM}({result['issues']} issue{'s' if result['issues']!=1 else ''}){RST}"]
    if result["output"] and result["issues"] > 0:
        for line in result["output"].splitlines()[:20]:
            out.append(f"    {DIM}{line}{RST}")
    return "\n".join(out)

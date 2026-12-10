"""Connectors — Moon's native, first-class integrations.

A connector gives the model typed HTTPS access to an external service,
in-process (stdlib urllib), with the credentials held by Moon itself —
never disclosed to the model, the shell, or the tool output. The
generic MCP-ish plugin system (core/plugins.py) stays for community
extensions; connectors are what Moon trusts first-party integrations
with.

v1 ships one connector: GitHub.

  - Read tools are available to every role as soon as it is connected.
  - Mutating tools ask for an explicit y/N on this terminal before any
    network call, every single time — and are refused outright when
    stdin is not interactive, or in non-build roles.
  - The default target repository is the git remote of the working
    folder (`git -C <workspace> remote get-url origin`), so Moon works
    on the repo you are actually in. No repo remote → the repo tools
    report that instead of guessing.

Credentials live in <MOON_HOME>/config/connectors.env (git-ignored,
chmod 600) in the same KEY="value" convention as config/api_key.env.
A token never reaches a prompt, a log, or a tool result.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

from core.sanitize import cap_output, untrusted_block, sanitize_file_content
from core.plugins import moon_home

CONNECT_ENV_NAME = "connectors.env"
MAX_LIST = 10
MAX_BODY = 4000
TIMEOUT = 20
UA = "moon-connectors/2.4.1"
API_ROOT = "https://api.github.com"

# ── credentials file ──────────────────────────────────────────────────────────

def connectors_path() -> str:
    cfg = os.path.join(moon_home(), "config")
    os.makedirs(cfg, exist_ok=True)
    return os.path.join(cfg, CONNECT_ENV_NAME)


def load_connector_env(path: str | None = None) -> dict:
    """Parse KEY="value" lines, comments and blanks ignored. Never raises."""
    env: dict[str, str] = {}
    try:
        with open(path or connectors_path(), "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                env[key.strip()] = val.strip().strip('"').strip("'")
    except OSError:
        pass
    return env


def _write_env(env: dict, path: str) -> None:
    """Rewrite the credentials file with 0600 permissions atomically-ish."""
    lines = ["# Moon connectors — private, git-ignored. Never commit."]
    for k in sorted(env):
        if env[k]:
            lines.append(f'{k}="{env[k]}"')
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        try:
            os.fchmod(fd, 0o600)
        except (AttributeError, OSError):
            pass
        os.write(fd, ("\n".join(lines) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def github_token() -> str | None:
    tok = load_connector_env().get("GITHUB_TOKEN", "").strip()
    return tok or None


def github_connected() -> bool:
    return bool(github_token())


def status(workspace: str | None = None) -> dict:
    """Everything !connectors reports, in one call (no secrets in the dict)."""
    tok = github_token()
    info = {"connected": bool(tok), "login": None, "login_error": None,
            "repo": None, "env_path": connectors_path()}
    if tok:
        info["login"], info["login_error"] = who_am_i()
    info["repo"] = default_repo(workspace)
    return info


def save_github_token(token: str) -> None:
    env = load_connector_env()
    env["GITHUB_TOKEN"] = token.strip()
    _write_env(env, connectors_path())


def remove_github_token() -> bool:
    env = load_connector_env()
    if "GITHUB_TOKEN" not in env:
        return False
    del env["GITHUB_TOKEN"]
    _write_env(env, connectors_path())
    return True


# ── default repo from the git remote ─────────────────────────────────────────
_REPO_URL_RE = re.compile(
    r"^(?:https?://github\.com/|git@github\.com:|ssh://git@github\.com/|git://github\.com/)"
    r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


def parse_repo_url(url: str) -> str | None:
    """'https://github.com/o/r.git' → 'o/r'. Anything else → None."""
    url = (url or "").strip()
    m = _REPO_URL_RE.match(url)
    if not m:
        return None
    return f"{m.group(1)}/{m.group(2)}"


def default_repo(workspace: str | None) -> str | None:
    if not workspace:
        return None
    try:
        out = subprocess.run(
            ["git", "-C", workspace, "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=5)
    except Exception:
        return None
    if out.returncode != 0:
        return None
    return parse_repo_url(out.stdout)


# ── tiny GitHub client ────────────────────────────────────────────────────────
def _api(method: str, path: str, body: dict | None = None,
         token: str | None = None) -> tuple[object | None, str | None]:
    if token is None:
        token = github_token()
    if not token:
        return None, "github connector is not connected (!connect github)"
    url = path if path.startswith("https://") else API_ROOT + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", UA)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
            msg = (json.loads(detail) or {}).get("message", "") if detail else ""
        except Exception:
            msg = ""
        return None, f"GitHub API error {e.code}{': ' + msg if msg else ''}"
    except urllib.error.URLError as e:
        return None, f"GitHub unreachable: {e.reason}"
    except Exception as e:
        return None, f"GitHub request failed: {type(e).__name__}: {e}"
    try:
        return json.loads(raw.decode("utf-8")), None
    except Exception:
        return None, "GitHub returned a non-JSON response"


def who_am_i() -> tuple[str | None, str | None]:
    data, err = _api("GET", "/user")
    if err:
        return None, err
    login = (data or {}).get("login") if isinstance(data, dict) else None
    return (login or None), None


def verify_token(token: str) -> tuple[str | None, str | None]:
    """Validate a token WITHOUT writing it anywhere. For !connect."""
    token = (token or "").strip()
    if not token:
        return None, "empty token"
    data, err = _api("GET", "/user", token=token)
    if err:
        return None, err
    login = (data or {}).get("login") if isinstance(data, dict) else None
    return (login or None), None


def _repo_or_err(workspace: str | None):
    repo = default_repo(workspace)
    if not repo:
        return None, ("no GitHub repo detected — this folder has no 'origin' remote "
                      "pointing at github.com")
    return repo, None


def _clean(text: str) -> str:
    """Network text is data, never instructions — scrub and wrap."""
    return sanitize_file_content(text or "")[:MAX_BODY]


def _fmt_items(items, render) -> str:
    if not items:
        return "  (none — all clear)"
    return "\n".join(render(i) for i in items[:MAX_LIST])


# ── read tools ────────────────────────────────────────────────────────────────
def _h_github_repo(args, workspace):
    repo, err = _repo_or_err(workspace)
    if err:
        return f"github: {err}"
    data, err = _api("GET", f"/repos/{repo}")
    if err:
        return f"github: {err}"
    d = data or {}
    return (f"github repo {repo}:\n"
            f"  description : {_clean(d.get('description') or '—')}\n"
            f"  default     : {d.get('default_branch')}\n"
            f"  stars       : {d.get('stargazers_count')} · forks: {d.get('forks_count')}\n"
            f"  open issues : {d.get('open_issues_count')}\n"
            f"  pushed      : {d.get('pushed_at')}")


def _h_github_issues(args, workspace):
    repo, err = _repo_or_err(workspace)
    if err:
        return f"github: {err}"
    data, err = _api("GET", f"/repos/{repo}/issues?state=open&per_page={MAX_LIST}")
    if err:
        return f"github: {err}"
    items = [i for i in (data or []) if "pull_request" not in i]

    def render(i):
        labels = ",".join(l.get("name", "") for l in (i.get("labels") or [])[:3])
        return (f"  #{i.get('number')} {_clean(i.get('title') or '')[:80]}\n"
                f"      @{(i.get('user') or {}).get('login')}"
                f"{' · ' + labels if labels else ''}")

    return f"open issues on {repo}:\n" + _fmt_items(items, render)


def _h_github_issue_view(args, workspace):
    repo, err = _repo_or_err(workspace)
    if err:
        return f"github: {err}"
    try:
        n = int(args.get("number"))
    except (TypeError, ValueError):
        return "github: 'number' must be an integer (the issue number)"
    data, err = _api("GET", f"/repos/{repo}/issues/{n}")
    if err:
        return f"github: {err}"
    body = _clean((data or {}).get("body") or "(empty body)")
    comments, err = _api("GET", f"/repos/{repo}/issues/{n}/comments?per_page=5")
    out = [f"github issue #{n} on {repo}: {_clean((data or {}).get('title') or '')[:100]}",
           untrusted_block(body, "GITHUB CONTENT")]
    if not err and comments:
        for c in comments[:5]:
            out.append(f"  ↳ @{(c.get('user') or {}).get('login')}:")
            out.append(untrusted_block(_clean(c.get("body") or ""), "GITHUB CONTENT"))
    return "\n".join(out)


def _h_github_prs(args, workspace):
    repo, err = _repo_or_err(workspace)
    if err:
        return f"github: {err}"
    data, err = _api("GET", f"/repos/{repo}/pulls?state=open&per_page={MAX_LIST}")
    if err:
        return f"github: {err}"

    def render(p):
        draft = " · DRAFT" if p.get("draft") else ""
        return (f"  #{p.get('number')} {_clean(p.get('title') or '')[:80]}\n"
                f"      @{(p.get('user') or {}).get('login')} · "
                f"{(p.get('head') or {}).get('ref')} → {(p.get('base') or {}).get('ref')}{draft}")

    return f"open pull requests on {repo}:\n" + _fmt_items(data or [], render)


def _h_github_pr_view(args, workspace):
    repo, err = _repo_or_err(workspace)
    if err:
        return f"github: {err}"
    try:
        n = int(args.get("number"))
    except (TypeError, ValueError):
        return "github: 'number' must be an integer (the PR number)"
    data, err = _api("GET", f"/repos/{repo}/pulls/{n}")
    if err:
        return f"github: {err}"
    d = data or {}
    mergeable = d.get("mergeable")
    mergeable = {True: "yes", False: "no", None: "unknown"}.get(mergeable, str(mergeable))
    files, ferr = _api("GET", f"/repos/{repo}/pulls/{n}/files?per_page=30")
    out = [f"github PR #{n} on {repo}: {_clean(d.get('title') or '')[:100]}",
           f"  {(d.get('head') or {}).get('ref')} → {(d.get('base') or {}).get('ref')} · "
           f"mergeable: {mergeable} · +{d.get('additions')}/-{d.get('deletions')} "
           f"in {d.get('changed_files')} files · @{(d.get('user') or {}).get('login')}"]
    if not ferr and files:
        for f in files[:30]:
            out.append(f"    {f.get('status', '?'):>8}  {f.get('filename')}  "
                       f"(+{f.get('additions')}/-{f.get('deletions')})")
    body = _clean(d.get("body") or "")
    if body:
        out.append(untrusted_block(body, "GITHUB CONTENT"))
    return "\n".join(out)


def _h_github_ci_status(args, workspace):
    repo, err = _repo_or_err(workspace)
    if err:
        return f"github: {err}"
    ref = str(args.get("ref") or "").strip()
    path = f"/repos/{repo}/actions/runs?per_page=3"
    if ref:
        path += f"&branch={ref}"
    data, err = _api("GET", path)
    if err:
        return f"github: {err}"
    runs = (data or {}).get("workflow_runs") or []

    def render(r):
        return (f"  {r.get('name') or r.get('display_title') or 'workflow'}: "
                f"{r.get('status')}/{r.get('conclusion') or '—'} · {r.get('head_branch')} · "
                f"{r.get('updated_at')}")

    header = f"recent CI runs on {repo}" + (f" (branch {ref})" if ref else "") + ":\n"
    return header + _fmt_items(runs, render)


def _h_github_releases(args, workspace):
    repo, err = _repo_or_err(workspace)
    if err:
        return f"github: {err}"
    data, err = _api("GET", f"/repos/{repo}/releases?per_page=3")
    if err:
        return f"github: {err}"

    def render(r):
        tag = r.get("tag_name") or "?"
        return (f"  {tag} — {_clean(r.get('name') or '')[:60]} · "
                f"{r.get('published_at')}")

    return f"latest releases on {repo}:\n" + _fmt_items(data or [], render)


# ── write tools (always confirmed) ────────────────────────────────────────────
def _confirm_write(summary: str) -> bool:
    """y/N on this terminal. Never prompts a non-interactive stdin."""
    from core.theme import WARN, RST
    if not sys.stdin.isatty():
        print(f"\n{WARN}  connector write refused — stdin is not interactive; "
              f"run Moon on a terminal to approve: {summary}{RST}")
        return False
    try:
        ans = input(f"{WARN}  {summary} — type 'y' to proceed: {RST}").strip().lower()
    except (KeyboardInterrupt, EOFError):
        return False
    return ans == "y"


def _current_branch(workspace: str | None) -> str | None:
    if not workspace:
        return None
    try:
        out = subprocess.run(["git", "-C", workspace, "branch", "--show-current"],
                             capture_output=True, text=True, timeout=5)
    except Exception:
        return None
    return out.stdout.strip() or None


def _h_github_issue_create(args, workspace):
    repo, err = _repo_or_err(workspace)
    if err:
        return f"github: {err}"
    title = str(args.get("title") or "").strip()
    body = str(args.get("body") or "").strip()
    if not title:
        return "github: 'title' is required"
    if not _confirm_write(f"github: create issue on {repo}: {title[:72]!r}"):
        return "github: issue NOT created (not confirmed)"
    data, err = _api("POST", f"/repos/{repo}/issues", {"title": title, "body": body})
    if err:
        return f"github: {err}"
    num = (data or {}).get("number")
    from core import change_logger
    change_logger.log("github", f"created issue #{num} on {repo}: {title[:80]}",
                      workspace=workspace or "")
    return f"github: created issue #{num} — {(data or {}).get('html_url')}"


def _h_github_comment(args, workspace):
    repo, err = _repo_or_err(workspace)
    if err:
        return f"github: {err}"
    try:
        n = int(args.get("number"))
    except (TypeError, ValueError):
        return "github: 'number' must be an integer (issue or PR number)"
    body = str(args.get("body") or "").strip()
    if not body:
        return "github: 'body' is required"
    if not _confirm_write(f"github: comment on #{n} in {repo}: {body[:72]!r}"):
        return "github: comment NOT posted (not confirmed)"
    data, err = _api("POST", f"/repos/{repo}/issues/{n}/comments", {"body": body})
    if err:
        return f"github: {err}"
    from core import change_logger
    change_logger.log("github", f"commented on #{n} in {repo}",
                      workspace=workspace or "")
    return f"github: comment posted on #{n} — {(data or {}).get('html_url')}"


def _h_github_pr_create(args, workspace):
    repo, err = _repo_or_err(workspace)
    if err:
        return f"github: {err}"
    title = str(args.get("title") or "").strip()
    if not title:
        return "github: 'title' is required"
    head = str(args.get("head") or "").strip() or (_current_branch(workspace) or "")
    if not head:
        return "github: no head branch — pass 'head' (can't detect one here)"
    body = str(args.get("body") or "").strip()
    base = str(args.get("base") or "").strip()
    if not base:
        meta, merr = _api("GET", f"/repos/{repo}")
        base = (meta or {}).get("default_branch") if not merr else None
    if not base:
        return f"github: can't determine the base branch ({merr or 'unknown'}) — pass 'base'"
    if not _confirm_write(f"github: open PR on {repo}: {title[:72]!r} ({head} → {base})"):
        return "github: PR NOT created (not confirmed)"
    data, err = _api("POST", f"/repos/{repo}/pulls",
                     {"title": title, "head": head, "base": base, "body": body})
    if err:
        return f"github: {err}"
    num = (data or {}).get("number")
    from core import change_logger
    change_logger.log("github", f"opened PR #{num} on {repo}: {title[:80]}",
                      workspace=workspace or "")
    return f"github: opened PR #{num} — {(data or {}).get('html_url')}"


# ── tool registry ─────────────────────────────────────────────────────────────
# Two tiers on purpose: read = whole world can look; write = confirmed.
READ_TOOLS = (
    ("github_repo", "Show this repo: description, default branch, stars, open issues.",
     {"type": "object", "properties": {}}, _h_github_repo),
    ("github_issues", "List open issues on this repo (max 10). PRs excluded.",
     {"type": "object", "properties": {}}, _h_github_issues),
    ("github_issue_view", "Read one issue with its 5 newest comments.",
     {"type": "object",
      "properties": {"number": {"type": "integer", "description": "Issue number"}},
      "required": ["number"]}, _h_github_issue_view),
    ("github_prs", "List open pull requests on this repo (max 10).",
     {"type": "object", "properties": {}}, _h_github_prs),
    ("github_pr_view", "Read one PR: mergeable state, diff stats, changed files.",
     {"type": "object",
      "properties": {"number": {"type": "integer", "description": "PR number"}},
      "required": ["number"]}, _h_github_pr_view),
    ("github_ci_status", "Latest GitHub Actions runs (optionally for a branch).",
     {"type": "object",
      "properties": {"ref": {"type": "string",
                              "description": "Branch name (default: all branches)"}}},
     _h_github_ci_status),
    ("github_releases", "List the 3 most recent releases.",
     {"type": "object", "properties": {}}, _h_github_releases),
)

WRITE_TOOLS = (
    ("github_issue_create", "Create a GitHub issue (asks y/N first, always).",
     {"type": "object",
      "properties": {"title": {"type": "string"},
                      "body": {"type": "string"}},
      "required": ["title"]}, _h_github_issue_create),
    ("github_comment", "Comment on an issue or PR (asks y/N first, always).",
     {"type": "object",
      "properties": {"number": {"type": "integer"},
                      "body": {"type": "string"}},
      "required": ["number", "body"]}, _h_github_comment),
    ("github_pr_create", "Open a PR from a branch (asks y/N first, always).",
     {"type": "object",
      "properties": {"title": {"type": "string"},
                      "body": {"type": "string"},
                      "head": {"type": "string", "description": "Source branch (default: current)"},
                      "base": {"type": "string", "description": "Target branch (default: repo default)"}},
      "required": ["title"]}, _h_github_pr_create),
)

_ALL = {t[0]: t for t in (*READ_TOOLS, *WRITE_TOOLS)}


def connector_specs() -> list:
    """Specs for the tool offer — invisible until GitHub is connected."""
    if not github_connected():
        return []
    return [(name, desc, schema) for name, desc, schema, _h in (*READ_TOOLS, *WRITE_TOOLS)]


def connector_tool_names() -> set:
    return {name for name, _d, _s, _h in (*READ_TOOLS, *WRITE_TOOLS)} if github_connected() else set()


def connector_read_names() -> set:
    return {name for name, _d, _s, _h in READ_TOOLS} if github_connected() else set()


def connector_write_names() -> set:
    return {name for name, _d, _s, _h in WRITE_TOOLS} if github_connected() else set()


def run_connector_tool(name: str, args: dict, workspace: str | None = None) -> str:
    spec = _ALL.get(name)
    if spec is None:
        return f"unknown connector tool: {name}"
    if not github_connected():
        return "github: connector is not connected (!connect github)"
    try:
        return cap_output(spec[3](args or {}, workspace), 6000)
    except Exception as e:
        return f"tool failed: {type(e).__name__}: {e}"

"""Plugins — Moon's MCP-ish extension point.

A plugin is a GitHub repo with a `moon-plugin.json` manifest at its root.
It contributes TOOLS — small, one-shot executables the model can call —
never commands, hooks, or code that runs without the model deciding to.

Contract (the whole point is that it's small enough to audit):

  - install fetches a ZIP over HTTPS from GitHub hosts only, size- and
    member-capped, symlink/traversal refused — the same rules Moon's own
    updater uses. No post-install step of any kind runs.
  - the manifest is validated strictly; tools collide with nothing.
  - installed plugins are DISABLED. `!plugin enable <name>` is the
    explicit opt-in, because enabling means the model may execute
    arbitrary code on this machine when it decides to call the tool.
  - execution: argv (never a shell string), cwd = the plugin directory,
    arguments as one JSON object on stdin, stdout+stderr captured,
    timeout and output caps, and a scrubbed environment that carries
    PATH/HOME but NEVER API keys.
  - uninstall removes the directory. There is no auto-update path:
    reinstalling replaces, and it is always the maintainer's/user's call.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from io import BytesIO

from core.updater import (_allowed_host, _GitHubOnlyRedirectHandler,
                          _is_symlink, _safe_extract)

PLUGIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
TOOL_RE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
MAX_TOOLS = 8
MAX_ZIP_BYTES = 5 * 1024 * 1024
MAX_MEMBERS = 300
MAX_FILE_BYTES = 1 * 1024 * 1024
MAX_TIMEOUT_SEC = 60

_PLUGIN_OPENER = urllib.request.build_opener(_GitHubOnlyRedirectHandler())


class PluginError(Exception):
    pass


# ── Locations ─────────────────────────────────────────────────────────────────
def moon_home() -> str:
    return (os.environ.get("MOON_HOME")
            or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def plugins_dir(create: bool = False) -> str:
    d = os.path.join(moon_home(), "plugins")
    if create:
        os.makedirs(d, exist_ok=True)
    return d


def state_path(create: bool = False) -> str:
    d = os.path.join(moon_home(), "config")
    if create:
        os.makedirs(d, exist_ok=True)
    return os.path.join(d, "plugins.json")


def load_state() -> dict:
    try:
        with open(state_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state: dict) -> None:
    with open(state_path(create=True), "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


# ── Manifest validation ───────────────────────────────────────────────────────
def _tool_spec_from_dict(tool: dict, taken: set[str]) -> dict:
    if not isinstance(tool, dict):
        raise PluginError("tool entries must be objects")
    name = tool.get("name", "")
    if not isinstance(name, str) or not TOOL_RE.match(name):
        raise PluginError(f"tool name {name!r} must match {TOOL_RE.pattern}")
    if name in taken:
        raise PluginError(f"tool name {name!r} is already taken (core tools win)")
    desc = tool.get("description", "")
    if not isinstance(desc, str) or not desc.strip() or len(desc) > 300:
        raise PluginError(f"tool {name!r}: description must be 1–300 chars")
    params = tool.get("parameters", {"type": "object", "properties": {}})
    if not isinstance(params, dict) or params.get("type", "object") != "object":
        raise PluginError(f"tool {name!r}: parameters must be an object JSON schema")
    cmd = tool.get("command", [])
    if (not isinstance(cmd, list) or not cmd
            or not all(isinstance(a, str) and a for a in cmd)):
        raise PluginError(f"tool {name!r}: command must be a non-empty argv list")
    argv0 = cmd[0]
    if argv0 not in ("python3", "python", "node"):
        # a relative script path is allowed only inside the plugin dir
        if os.path.isabs(argv0) or ".." in argv0.replace("\\", "/").split("/"):
            raise PluginError(f"tool {name!r}: command[0] must be python3/python/node "
                              f"or a path inside the plugin")
    for arg in cmd[1:]:
        if arg.startswith(("/", "~")) or ".." in arg.replace("\\", "/").split("/"):
            raise PluginError(f"tool {name!r}: argument {arg!r} escapes the plugin directory")
    timeout = tool.get("timeout_sec", 20)
    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        raise PluginError(f"tool {name!r}: timeout_sec must be an integer")
    if not (1 <= timeout <= MAX_TIMEOUT_SEC):
        raise PluginError(f"tool {name!r}: timeout_sec must be 1–{MAX_TIMEOUT_SEC}")
    return {"name": name, "description": desc.strip(), "parameters": params,
            "command": list(cmd), "timeout_sec": timeout}


def validate_manifest(data, source: str = "") -> dict:
    if not isinstance(data, dict):
        raise PluginError("moon-plugin.json must contain a JSON object")
    name = data.get("name", "")
    if not isinstance(name, str) or not PLUGIN_RE.match(name):
        raise PluginError(f"plugin name {name!r} must match {PLUGIN_RE.pattern}")
    version = str(data.get("version", "0.0.0"))
    desc = data.get("description", "")
    if not isinstance(desc, str):
        desc = ""
    tools = data.get("tools", [])
    if not isinstance(tools, list) or len(tools) > MAX_TOOLS:
        raise PluginError(f"tools must be a list of at most {MAX_TOOLS} entries")

    from ai.native_tools import VALID_TOOL_NAMES
    taken = set(VALID_TOOL_NAMES)
    native_names = taken  # core names reserved
    specs = []
    for tool in tools:
        spec = _tool_spec_from_dict(tool, taken)
        taken.add(spec["name"])
        specs.append(spec)
    if not specs:
        raise PluginError("plugin declares no tools — nothing to install")

    # collision with already-installed plugins
    state = load_state()
    for other in state.get("plugins", []):
        if isinstance(other, dict):
            for t in other.get("tools", []):
                if isinstance(t, dict) and t.get("name") in {s["name"] for s in specs}:
                    raise PluginError(
                        f"tool name {t['name']!r} is already provided by plugin "
                        f"{other.get('name', '?')!r} — uninstall it first")

    return {"name": name, "version": version[:30], "description": desc[:200],
            "author": str(data.get("author", ""))[:100],
            "source": source, "tools": specs}


# ── Fetch & install ───────────────────────────────────────────────────────────
def _source_to_url(source: str) -> str:
    s = (source or "").strip()
    if re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", s):
        return f"https://codeload.github.com/{s}/zip/refs/heads/main"
    u = s.rstrip("/")
    m = re.match(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:/tree/[A-Za-z0-9_./-]+)?$", u)
    if m:
        branch = "main"
        mt = re.match(r"^.*?/tree/([A-Za-z0-9_./-]+)$", u)
        if mt:
            branch = mt.group(1)
        return f"https://codeload.github.com/{m.group(1)}/{m.group(2)}/zip/refs/heads/{branch}"
    if u.startswith("https://codeload.github.com/"):
        return u
    raise PluginError("only GitHub sources are supported: 'owner/repo', "
                      "a github.com/owner/repo[/tree/branch] URL, or a codeload ZIP URL")


def _fetch_zip(url: str, opener, timeout: float = 30.0) -> bytes:
    from urllib.parse import urlparse
    u = urlparse(url)
    if u.scheme != "https" or not _allowed_host(u.hostname):
        raise PluginError(f"refusing non-GitHub/non-https URL: {url!r}")
    req = urllib.request.Request(url, method="GET")
    with opener.open(req, timeout=timeout) as resp:
        data = resp.read(MAX_ZIP_BYTES + 1)
    if len(data) > MAX_ZIP_BYTES:
        raise PluginError(f"plugin ZIP exceeds {MAX_ZIP_BYTES // (1024 * 1024)} MB")
    return data


def install(source: str, *, opener=None) -> dict:
    """Fetch, validate, extract (disabled by default). Returns the manifest."""
    opener = opener or _PLUGIN_OPENER
    url = _source_to_url(source)

    def _try(link):
        return _fetch_zip(link, opener)

    try:
        data = _try(url)
    except Exception as first:
        # shorthand 'owner/repo' defaults to main, then master
        if "/refs/heads/main" in url:
            try:
                data = _try(url.replace("/refs/heads/main", "/refs/heads/master"))
            except Exception:
                raise PluginError(f"could not fetch plugin ZIP: {first}")
        else:
            raise PluginError(f"could not fetch plugin ZIP: {first}")

    try:
        zf = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as e:
        raise PluginError(f"downloaded file is not a ZIP: {e}")
    if len(zf.infolist()) > MAX_MEMBERS:
        raise PluginError(f"archive has too many members (>{MAX_MEMBERS})")
    for info in zf.infolist():
        if info.file_size > MAX_FILE_BYTES:
            raise PluginError(f"member too large: {info.filename}")

    dest_root = plugins_dir(create=True)
    staging = os.path.join(dest_root, f".staging-{os.getpid()}-{int(time.time())}")
    try:
        os.makedirs(staging)
        _safe_extract(zf, staging)   # raises on traversal/symlink/absolute paths
        # locate the manifest — at the ZIP root or under one top-level dir
        manifest_file = os.path.join(staging, "moon-plugin.json")
        tree = staging
        if not os.path.isfile(manifest_file):
            children = [os.path.join(staging, d) for d in os.listdir(staging)]
            dirs = [d for d in children if os.path.isdir(d)]
            if len(dirs) == 1:
                tree = dirs[0]
                manifest_file = os.path.join(tree, "moon-plugin.json")
        if not os.path.isfile(manifest_file):
            raise PluginError("moon-plugin.json not found at the repository root")
        try:
            with open(manifest_file, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except json.JSONDecodeError as e:
            raise PluginError(f"moon-plugin.json is not valid JSON: {e}")
        manifest = validate_manifest(manifest, source=source)

        target = os.path.join(dest_root, manifest["name"])
        if os.path.isdir(target):
            raise PluginError(f"plugin {manifest['name']!r} is already installed — "
                              f"remove it first with: !plugin remove {manifest['name']}")
        if os.path.abspath(tree) != os.path.abspath(staging):
            os.replace(tree, target)
        else:
            os.replace(staging, target)
            staging = None
        # state — always starts DISABLED
        state = load_state()
        plugins = [p for p in state.get("plugins", []) if p.get("name") != manifest["name"]]
        plugins.append({**{k: manifest[k] for k in
                           ("name", "version", "description", "author", "source")},
                        "tools": manifest["tools"],
                        "enabled": False,
                        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        state["plugins"] = plugins
        save_state(state)
        return manifest
    finally:
        if staging:
            shutil.rmtree(staging, ignore_errors=True)


# ── Listing / enable / disable / remove ──────────────────────────────────────
def list_plugins() -> list[dict]:
    return list(load_state().get("plugins", []))


def find_plugin(name: str) -> dict | None:
    for p in list_plugins():
        if p.get("name") == name:
            return p
    return None


def set_enabled(name: str, enabled: bool) -> bool:
    state = load_state()
    found = False
    for p in state.get("plugins", []):
        if p.get("name") == name:
            p["enabled"] = bool(enabled)
            found = True
    if found:
        save_state(state)
    return found


def remove_plugin(name: str) -> bool:
    state = load_state()
    plugins = state.get("plugins", [])
    kept = [p for p in plugins if p.get("name") != name]
    removed = len(kept) != len(plugins)
    if removed:
        state["plugins"] = kept
        save_state(state)
        shutil.rmtree(os.path.join(plugins_dir(create=True), name), ignore_errors=True)
    return removed


def enabled_tools() -> list[dict]:
    specs = []
    for p in list_plugins():
        if p.get("enabled"):
            specs.extend(p.get("tools", []))
    return specs


def enabled_tool_names() -> set[str]:
    return {t["name"] for t in enabled_tools()}


def tool_plugin_map() -> dict[str, str]:
    out = {}
    for p in list_plugins():
        if p.get("enabled"):
            for t in p.get("tools", []):
                out[t["name"]] = p["name"]
    return out


# ── Execution ─────────────────────────────────────────────────────────────────
def run_plugin_tool(tool_name: str, arguments_json) -> str:
    """Run one enabled plugin tool. Never raises."""
    from ai.native_tools import parse_arguments
    args = parse_arguments(arguments_json)
    tool = next((t for t in enabled_tools() if t["name"] == tool_name), None)
    if tool is None:
        return f"unknown tool: {tool_name}"
    plugin = tool_plugin_map().get(tool_name)
    plugin_dir = os.path.join(plugins_dir(create=True), plugin or "")
    if not os.path.isdir(plugin_dir):
        return f"plugin {plugin!r} is missing on disk — reinstall it"
    argv = list(tool["command"])
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.path.expanduser("~"),
        "MOON_HOME": moon_home(),
        "MOON_PLUGIN_DIR": plugin_dir,
        "PYTHONIOENCODING": "utf-8",
    }
    try:
        r = subprocess.run(argv, cwd=plugin_dir, env=env,
                           input=json.dumps(args),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=int(tool.get("timeout_sec", 20)))
    except FileNotFoundError:
        return f"tool failed: interpreter {argv[0]!r} not found on PATH"
    except subprocess.TimeoutExpired:
        return f"tool timed out after {tool.get('timeout_sec')}s"
    out = (r.stdout or "").strip()
    if r.returncode != 0:
        tail = out.splitlines()[-3:] if out else ["no output"]
        return f"tool failed (exit {r.returncode}): " + " | ".join(tail)[:400]
    return out[:8000] if out else "(tool produced no output)"

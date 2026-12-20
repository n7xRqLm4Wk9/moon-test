"""Native tool-calling wire formats and model support detection.

The tools map onto Moon's existing tag mode validators — this module only
describes them on the wire. Execution lives in Assistant, which calls the
same path/command guards used by <write_file>/<run_cmd>.

Tool protocols, in preference order: native tool calling → JSON-in-text
protocol (for models without it) → Moon's text tags as the last resort.
`supports_native_tools()` is the static heuristic; the per-model protocol
is DETECTED once and CACHED on disk (tool_protocol_cache.json), so a
model that rejects `tools` is never offered them again.
"""
from __future__ import annotations

import json
import os
import re

TOOL_SPECS = (
    ("write_file", "Write a complete file inside the working folder.", {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
        },
        "required": ["path", "content"],
    }),
    ("edit_file", "Replace one exact, unique snippet in a file.", {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "old": {"type": "string"},
            "new": {"type": "string"},
        },
        "required": ["path", "old", "new"],
    }),
    ("read_file", "Read a file from the working folder.", {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
    }),
    ("run_cmd", "Run a shell command (still goes through Moon's command guard).", {
        "type": "object",
        "properties": {"cmd": {"type": "string"}},
        "required": ["cmd"],
    }),
    ("delete_file", "Delete a file after confirmation.", {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
    }),
    ("search_code", "Search the working folder for a case-insensitive substring. Returns rel:line matches (max 50).", {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "path": {"type": "string",
                      "description": "Optional subdirectory to scope the search"},
        },
        "required": ["query"],
    }),
    ("grep", "Regex (or literal) search over file contents. Returns rel:line matches (max 50).", {
        "type": "object",
        "properties": {
            "pattern": {"type": "string",
                        "description": "Regex; falls back to a literal search if it does not compile"},
            "path": {"type": "string",
                     "description": "Optional subdirectory to scope the search"},
            "glob": {"type": "string",
                     "description": "Optional filename glob filter, e.g. '*.py' (matched against basenames)"},
            "ignore_case": {"type": "boolean",
                            "description": "Case-insensitive matching (default true)"},
        },
        "required": ["pattern"],
    }),
    ("glob", "Find files by glob pattern. Paths are returned relative to the working folder (max 200).", {
        "type": "object",
        "properties": {
            "pattern": {"type": "string",
                        "description": "Glob like '*.py', 'src/**/*.py' or '**/*.py' — '*' also matches path separators"},
            "path": {"type": "string",
                     "description": "Optional subdirectory to scope the search"},
        },
        "required": ["pattern"],
    }),
    ("list_dir", "List entries of a directory inside the working folder.", {
        "type": "object",
        "properties": {
            "path": {"type": "string",
                      "description": "Directory relative to the working folder root (default: root)"},
        },
    }),
    ("delegate", "Ask a tool-less helper model for a short report.", {
        "type": "object",
        "properties": {
            "task": {"type": "string"},
            "files": {"type": "array", "items": {"type": "string"}},
            "role": {"type": "string"},
        },
        "required": ["task"],
    }),
)

# Prefixes OpenRouter exposes; direct provider ids have no slash.
_NATIVE_PREFIXES = ("z-ai/", "anthropic/", "openai/")
_NATIVE_DIRECT = ("claude-", "gpt-")


def supports_native_tools(model: str) -> bool:
    m = (model or "").lower()
    return m.startswith(_NATIVE_PREFIXES) or m.startswith(_NATIVE_DIRECT)


VALID_TOOL_NAMES = frozenset(name for name, _desc, _schema in TOOL_SPECS)


def _valid_tool_names() -> set:
    return set(VALID_TOOL_NAMES) | plugin_tool_names() | connector_tool_names()
PROTOCOLS = ("native", "json", "tags")


# ── Per-model protocol detection, cached on disk ───────────────────────────────
def protocol_cache_path() -> str:
    base = (os.environ.get("MOON_HOME")
            or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cfg = os.path.join(base, "config")
    os.makedirs(cfg, exist_ok=True)
    return os.path.join(cfg, "tool_protocol_cache.json")


def load_protocol_cache(path: str | None = None) -> dict:
    try:
        with open(path or protocol_cache_path()) as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {}
        return {str(k): v for k, v in data.items() if v in PROTOCOLS}
    except Exception:
        return {}


def save_protocol(model: str, protocol: str, path: str | None = None) -> None:
    """Persist one model's detected protocol. Best-effort — a read-only
    config dir must never break a turn."""
    if protocol not in PROTOCOLS:
        return
    try:
        path = path or protocol_cache_path()
        cache = load_protocol_cache(path)
        cache[str(model)] = protocol
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(cache, f)
        os.replace(tmp, path)
    except Exception:
        pass


# ── JSON-in-text protocol ──────────────────────────────────────────────────────
JSON_PROTOCOL_PROMPT = (
    "TOOL PROTOCOL (JSON): to call a tool, output the call as the ONLY content "
    "of a fenced ```json block, or as a single line, in exactly one of these "
    "shapes:\n"
    '{"tool": "<name>", "args": {...}}\n'
    '{"tool_calls": [{"tool": "<name>", "args": {...}}]}\n'
    "Available tools: write_file{path, content} · edit_file{path, old, new} · "
    "read_file{path} · run_cmd{cmd} · delete_file{path} · "
    "search_code{query, path?} · grep{pattern, path?, glob?, ignore_case?} ·\n"
    "glob{pattern, path?} · read_file{path} · list_dir{path?} ·\n"
    "delegate{task, files?, role?}.\n"
    "Use tools for actions. Never invent tool names. If you need no tool, "
    "reply in plain prose (or with <write_file> tags as usual) — no JSON wrapper."
)


def json_protocol_prompt() -> str:
    """The JSON protocol prompt with ENABLED plugin tools appended.
    Same contract, same order — plugins add to the menu, never change it."""
    try:
        from core.plugins import enabled_tools
        extra = list(enabled_tools())
    except Exception:
        extra = []
    try:
        from core.connectors import connector_specs
        extra += [{"name": n, "description": d, "parameters": sc}
                  for n, d, sc in connector_specs()]
    except Exception:
        pass
    if not extra:
        return JSON_PROTOCOL_PROMPT
    listing = " · ".join(
        f"{t['name']}{{{', '.join((t.get('parameters') or {}).get('properties', {}))}}}"
        for t in extra)
    base = JSON_PROTOCOL_PROMPT.replace(
        "Available tools: write_file",
        f"Available tools: {listing} · write_file", 1)
    return base


def _try_json(text: str):
    try:
        return json.loads(text)
    except (TypeError, ValueError, RecursionError):
        return None


def _normalize_json_calls(obj) -> list:
    """Accept {"tool","args"} / {"name","arguments"} / {"tool_calls":[...]} /
    [...] — return _execute_tool-shaped dicts. Unknown tools/fields drop out."""
    out = []
    if isinstance(obj, dict):
        tc = obj.get("tool_calls")
        items = tc if isinstance(tc, list) else [obj]
    elif isinstance(obj, list):
        items = obj
    else:
        return out
    for item in items:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else {}
        name = item.get("tool") or item.get("name") or fn.get("name")
        args = item.get("args", item.get("arguments", fn.get("arguments")))
        if not isinstance(name, str) or name not in _valid_tool_names():
            continue
        if args is None:
            args = {}
        elif isinstance(args, str):
            parsed = _try_json(args)
            args = parsed if isinstance(parsed, dict) else {}
        if not isinstance(args, dict):
            continue
        out.append({"name": name, "arguments": json.dumps(args)})
    return out


def json_calls_from(text: str) -> list:
    """Extract tool calls from a JSON-protocol reply. Never raises."""
    calls: list = []
    if not text:
        return calls
    # fenced json blocks first — the preferred, least ambiguous form
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```",
                         text, re.DOTALL):
        calls.extend(_normalize_json_calls(_try_json(m.group(1))))
    if calls:
        return calls
    # bare JSON objects (first line may be prose around them)
    decoder = json.JSONDecoder()
    consumed = 0
    for m in re.finditer(r'\{\s*"tool', text):
        if m.start() < consumed:
            continue  # nested object already handled with its outer wrapper
        try:
            obj, end = decoder.raw_decode(text[m.start():])
        except (ValueError, RecursionError):
            continue
        consumed = m.start() + end
        calls.extend(_normalize_json_calls(obj))
    return calls


def looks_like_broken_tool_json(text: str) -> bool:
    """Reply mentions a tool call shape but yields no valid call — the
    signature of a model that botches the protocol."""
    if not text:
        return False
    return ('"tool' in text or '"tool_calls"' in text) and not json_calls_from(text)


def _all_specs() -> list:
    """Core tools plus tools from ENABLED plugins (installed plugins are
    dormant until the user opts in). Built fresh per call — installing or
    enabling a plugin takes effect on the next tool offer, no restart."""
    try:
        from core.plugins import enabled_tools
        extra = [(t["name"], t["description"], t["parameters"]) for t in enabled_tools()]
    except Exception:
        extra = []
    try:
        from core.connectors import connector_specs
        extra += connector_specs()
    except Exception:
        pass
    return list(TOOL_SPECS) + extra


def plugin_tool_names() -> set:
    try:
        from core.plugins import enabled_tool_names
        return enabled_tool_names()
    except Exception:
        return set()


def connector_tool_names() -> set:
    try:
        from core.connectors import connector_tool_names as _names
        return _names()
    except Exception:
        return set()


def openai_tools() -> list:
    return [
        {"type": "function",
         "function": {"name": name, "description": desc, "parameters": schema}}
        for name, desc, schema in _all_specs()
    ]


def anthropic_tools() -> list:
    return [
        {"name": name, "description": desc, "input_schema": schema}
        for name, desc, schema in _all_specs()
    ]


def as_anthropic_tools(tools) -> list:
    """Convert OpenAI-style function tools to Anthropic's input_schema form."""
    out = []
    for tool in tools or []:
        fn = tool.get("function") if tool.get("type") == "function" else None
        if not fn or not fn.get("name"):
            continue
        out.append({
            "name": fn["name"],
            "description": fn.get("description", ""),
            "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
        })
    return out


def parse_arguments(raw) -> dict:
    """Model arguments arrive as a JSON string (OpenAI) or dict (Anthropic)."""
    import json
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}

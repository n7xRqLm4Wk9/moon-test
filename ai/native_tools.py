"""Native tool-calling wire formats and model support detection.

The tools map onto Moon's existing tag mode validators — this module only
describes them on the wire. Execution lives in Assistant, which calls the
same path/command guards used by <write_file>/<run_cmd>.
"""
from __future__ import annotations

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


def openai_tools() -> list:
    return [
        {"type": "function",
         "function": {"name": name, "description": desc, "parameters": schema}}
        for name, desc, schema in TOOL_SPECS
    ]


def anthropic_tools() -> list:
    return [
        {"name": name, "description": desc, "input_schema": schema}
        for name, desc, schema in TOOL_SPECS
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

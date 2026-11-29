"""Local models — first-class citizens via Ollama (or any OpenAI-compatible
local server on a LAN host).

Moon treats a local model exactly like any other model: same REPL, same
protocols (native → json → tags), same fixed-verify gates. The only
differences, by design:

  - no API key required (Ollama ignores Authorization)
  - $0.00 in the cost tracker
  - discovery via Ollama's own /api/tags, selected with `!model local`
    then `!model l<N>`

The base URL comes from MOON_OLLAMA_URL (default http://localhost:11434).
Termux users typically run Moon and Ollama on the same phone; pointing
MOON_OLLAMA_URL at a laptop on the LAN works too.
"""
from __future__ import annotations

import json
import os
import urllib.request
import urllib.error

DEFAULT_BASE = "http://localhost:11434"


def local_base() -> str:
    base = (os.environ.get("MOON_OLLAMA_URL") or DEFAULT_BASE).strip().rstrip("/")
    # Accept either the bare host or an OpenAI-compat /v1 endpoint.
    for suffix in ("/v1/chat/completions", "/v1"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    return base


def local_chat_url() -> str:
    return local_base() + "/v1/chat/completions"


def local_tags_url() -> str:
    return local_base() + "/api/tags"


def list_local_models(timeout: float = 4) -> list[dict]:
    """Return [{"name", "size", "modified_at"}], sorted by recency.

    Raises ConnectionError with a friendly message when the server isn't
    there — callers show it verbatim; Moon never hangs waiting for a
    missing local daemon.
    """
    req = urllib.request.Request(local_tags_url(), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as e:
        raise ConnectionError(
            f"no local model server at {local_base()} ({e.reason}).\n"
            f"  start Ollama with 'ollama serve', or point MOON_OLLAMA_URL "
            f"at your server (e.g. http://192.168.1.10:11434)."
        ) from e
    except json.JSONDecodeError as e:
        raise ConnectionError(
            f"{local_base()} did not answer with Ollama's JSON model list — "
            f"is something else using that port? ({e})"
        ) from e
    models = []
    for m in data.get("models", []):
        name = m.get("name") or m.get("model") or ""
        if not name:
            continue
        models.append({
            "name": name,
            "size": int(m.get("size", 0) or 0),
            "modified_at": m.get("modified_at", ""),
        })
    models.sort(key=lambda m: m.get("modified_at", ""), reverse=True)
    return models


def _fmt_size(n: int) -> str:
    if n <= 0:
        return "?"
    gb = n / 1e9
    return f"{gb:.1f} GB" if gb >= 1 else f"{n / 1e6:.0f} MB"


def format_local_models(models: list[dict]) -> str:
    if not models:
        return ("  no local models installed yet.\n"
                "  pull one with e.g. 'ollama pull llama3.2' (or qwen2.5-coder:7b),\n"
                "  then run '!model local' again.")
    lines = [f"  local models ({local_base()}):"]
    for i, m in enumerate(models, 1):
        lines.append(f"    l{i}. {m['name']}  ({_fmt_size(m['size'])})")
    lines.append(f"\n  select with: !model l1 … l{len(models)}")
    return "\n".join(lines)

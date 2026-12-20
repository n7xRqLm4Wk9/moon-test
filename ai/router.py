from __future__ import annotations  # PEP 604 annotations stay strings on 3.8
from typing import Optional
import os
from core.theme import ACCENT as CY, DIM, TEXT as WB, RST

MODELS = {
    # ── Free (OpenRouter) — coding / agentic focused ──────────────────────────────
    "1":  {"label": "Poolside Laguna M.1    (free · agentic coding)", "id": "poolside/laguna-m.1:free",            "tags": ["free","tools","reason"]},
    "2":  {"label": "Poolside Laguna XS.2   (free · agentic coding)", "id": "poolside/laguna-xs.2:free",           "tags": ["free","tools","reason"]},
    "3":  {"label": "Kimi K2.6              (free · agentic coding)", "id": "moonshotai/kimi-k2.6:free",           "tags": ["free","tools"]},
    "4":  {"label": "NVIDIA Nemotron Ultra  (free · agentic coding)", "id": "nvidia/nemotron-3-ultra-550b-a55b:free","tags": ["free","tools","reason"]},
    "5":  {"label": "NVIDIA Nemotron Super  (free · agentic coding)", "id": "nvidia/nemotron-3-super-120b-a12b:free","tags": ["free","tools","reason"]},
    "6":  {"label": "GLM 4.5 Air            (free · agentic)",        "id": "z-ai/glm-4.5-air:free",               "tags": ["free","tools","reason"]},
    "7":  {"label": "GPT-OSS 120B           (free)",                  "id": "openai/gpt-oss-120b:free",            "tags": ["free","reason"]},
    "8":  {"label": "GPT-OSS 20B            (free)",                  "id": "openai/gpt-oss-20b:free",             "tags": ["free","reason"]},
    "9":  {"label": "DeepSeek R1            (free)",                  "id": "deepseek/deepseek-r1:free",           "tags": ["free","reason"]},
    "10": {"label": "NVIDIA Nemotron Nano   (free)",                  "id": "nvidia/nemotron-3-nano-30b-a3b:free", "tags": ["free","tools"]},
    "11": {"label": "Owl Alpha              (free · agentic)",        "id": "openrouter/owl-alpha",                "tags": ["free","tools","reason"]},
    "12": {"label": "Gemma 4 31B            (free)",                  "id": "google/gemma-4-31b-it:free",          "tags": ["free"]},
    "13": {"label": "Gemma 4 26B A4B        (free)",                  "id": "google/gemma-4-26b-a4b-it:free",      "tags": ["free"]},
    "14": {"label": "Nemotron Nano 9B V2    (free)",                  "id": "nvidia/nemotron-nano-9b-v2:free",     "tags": ["free"]},
    "15": {"label": "Auto Free              (free)",                  "id": "openrouter/free",                     "tags": ["free"]},
    # ── Additional free OpenRouter models ────────────────────────────────────────
    "27": {"label": "DeepSeek R1 Distill Llama 70B (free)",           "id": "deepseek/deepseek-r1-distill-llama-70b:free", "tags": ["free","reason"]},
    "28": {"label": "DeepSeek Chat          (free)",                  "id": "deepseek/deepseek-chat:free",         "tags": ["free","tools"]},
    "29": {"label": "Llama 4 Scout          (free)",                  "id": "meta-llama/llama-4-scout:free",       "tags": ["free","tools"]},
    "30": {"label": "Llama 4 Maverick       (free)",                  "id": "meta-llama/llama-4-maverick:free",    "tags": ["free","tools"]},
    "31": {"label": "Qwen3 32B              (free)",                  "id": "qwen/qwen3-32b:free",                 "tags": ["free","tools","reason"]},
    "32": {"label": "Qwen3 235B A22B        (free)",                  "id": "qwen/qwen3-235b-a22b:free",           "tags": ["free","tools","reason"]},
    "33": {"label": "Gemini 2.0 Flash       (free)",                  "id": "google/gemini-2.0-flash-exp:free",    "tags": ["free","tools","vision"]},
    "34": {"label": "Mistral Small 3.1 24B  (free)",                  "id": "mistralai/mistral-small-3.1-24b-instruct:free", "tags": ["free","tools"]},
    "35": {"label": "Phi-4                  (free)",                  "id": "microsoft/phi-4:free",                "tags": ["free","reason"]},
    "36": {"label": "Gemini 2.5 Flash       (free)",                  "id": "google/gemini-2.5-flash-preview:free","tags": ["free","tools","reason","vision"]},
    "37": {"label": "Qwen3 Coder            (free)",                  "id": "qwen/qwen3-coder:free",               "tags": ["free","tools"]},
    "38": {"label": "DeepSeek V3            (free)",                  "id": "deepseek/deepseek-chat-v3:free",      "tags": ["free","tools"]},
    "39": {"label": "GLM 4.5                (free)",                  "id": "z-ai/glm-4.5:free",                   "tags": ["free","tools","reason"]},
    "40": {"label": "Mistral Nemo           (free)",                  "id": "mistralai/mistral-nemo:free",         "tags": ["free","tools"]},
    "41": {"label": "Llama 3.3 70B          (free)",                  "id": "meta-llama/llama-3.3-70b-instruct:free","tags": ["free","tools"]},
    "42": {"label": "QwQ 32B                (free)",                  "id": "qwen/qwq-32b:free",                   "tags": ["free","reason"]},
    "43": {"label": "Gemini 2.0 Flash Lite  (free)",                  "id": "google/gemini-2.0-flash-lite-001:free","tags": ["free","tools"]},
    "44": {"label": "DeepSeek R1 Distill Qwen 32B (free)",            "id": "deepseek/deepseek-r1-distill-qwen-32b:free", "tags": ["free","reason"]},
    "45": {"label": "Llama 3.1 8B           (free)",                  "id": "meta-llama/llama-3.1-8b-instruct:free","tags": ["free","tools"]},
    "46": {"label": "Qwen 2.5 72B           (free)",                  "id": "qwen/qwen-2.5-72b-instruct:free",     "tags": ["free","tools"]},
    "47": {"label": "Qwen 2.5 Coder 32B     (free)",                  "id": "qwen/qwen-2.5-coder-32b-instruct:free","tags": ["free"]},
    "48": {"label": "Qwen 2.5 VL 72B        (free)",                  "id": "qwen/qwen-2.5-vl-72b-instruct:free",  "tags": ["free","vision"]},
    "49": {"label": "Mistral 7B             (free)",                  "id": "mistralai/mistral-7b-instruct:free",  "tags": ["free"]},
    "50": {"label": "Gemini 1.5 Flash       (free)",                  "id": "google/gemini-1.5-flash:free",        "tags": ["free","tools","vision"]},
    # ── OpenRouter paid — top-10 most used ───────────────────────────────────────
    "16": {"label": "Claude 3.5 Haiku       (paid · OpenRouter)",     "id": "anthropic/claude-3-5-haiku",          "tags": ["tools"]},
    "17": {"label": "Claude Sonnet 4        (paid · OpenRouter)",     "id": "anthropic/claude-sonnet-4",           "tags": ["tools","reason"]},
    "18": {"label": "DeepSeek Coder V2      (paid · OpenRouter)",     "id": "deepseek/deepseek-coder-v2",          "tags": ["tools"]},
    "19": {"label": "Qwen3 Coder Next       (paid · OpenRouter)",     "id": "qwen/qwen3-coder-next",               "tags": ["tools"]},
    "51": {"label": "GPT-4o                 (paid · OpenRouter)",     "id": "openai/gpt-4o",                       "tags": ["tools","vision"]},
    "52": {"label": "GPT-4o Mini            (paid · OpenRouter)",     "id": "openai/gpt-4o-mini",                  "tags": ["tools","vision"]},
    "53": {"label": "Gemini 1.5 Pro         (paid · OpenRouter)",     "id": "google/gemini-1.5-pro",               "tags": ["tools","vision"]},
    "54": {"label": "Claude Opus 4          (paid · OpenRouter)",     "id": "anthropic/claude-opus-4",             "tags": ["tools","reason"]},
    "55": {"label": "GPT-4.1                (paid · OpenRouter)",     "id": "openai/gpt-4.1",                      "tags": ["tools"]},
    "56": {"label": "Gemini 2.5 Pro         (paid · OpenRouter)",     "id": "google/gemini-2.5-pro-preview",       "tags": ["tools","reason","vision"]},
    # ── Direct APIs ───────────────────────────────────────────────────────────────
    "20": {"label": "GPT-4o                 (OpenAI key)",            "id": "gpt-4o",                              "tags": ["tools","vision"]},
    "21": {"label": "GPT-4o Mini            (OpenAI key)",            "id": "gpt-4o-mini",                         "tags": ["tools","vision"]},
    "22": {"label": "Claude 3.5 Haiku       (Anthropic key)",         "id": "claude-3-5-haiku-20241022",           "tags": ["tools"]},
    "23": {"label": "Claude Sonnet 4.5      (Anthropic key)",         "id": "claude-sonnet-4-5",                   "tags": ["tools","reason"]},
    "24": {"label": "Gemini 2.0 Flash       (Gemini key)",            "id": "gemini-2.0-flash",                    "tags": ["tools","vision"]},
    "25": {"label": "Gemini 1.5 Pro         (Gemini key)",            "id": "gemini-1.5-pro",                      "tags": ["tools","vision"]},
    # ── Custom ────────────────────────────────────────────────────────────────────
    "26": {"label": "Custom API             (API_CUSTOM env)",        "id": "custom/my-model",                     "tags": []},
}

_CFG = os.path.join(os.path.dirname(__file__), "..", "config", "default_model.txt")

# "15" = Auto Free (openrouter/free) — an OpenRouter-side router that picks
# from whatever free models are currently live. Previously this defaulted
# to a single named model (Laguna M.1); free-tier model availability shifts
# week to week as providers rotate capacity, so a single hardcoded default
# tends to go stale. call_resilient() below is the second layer of defense
# for whichever model ends up active, free or not.
DEFAULT_MODEL_KEY   = "15"
_active_model_id:    str = MODELS[DEFAULT_MODEL_KEY]["id"]
_active_model_label: str = MODELS[DEFAULT_MODEL_KEY]["label"]
_active_model_tags:  list[str] = MODELS[DEFAULT_MODEL_KEY].get("tags", [])

# Live OpenRouter catalog search results, registered under temporary keys
# (e.g. "s1", "s2"...) so `!model <key>` works identically for both the
# curated MODELS list and search results. Cleared/replaced on every new search.
_search_results: dict[str, dict] = {}

def get_active_model() -> str:  return _active_model_id
def get_active_label() -> str:  return _active_model_label
def get_active_tags() -> list[str]: return _active_model_tags

_local_results: dict = {}
_opencode_results: dict = {}


def _lookup(key: str) -> Optional[dict]:
    """Resolve a selection key against the local-model set, the
    search-result set, or the curated MODELS list — most recently
    surfaced first, since those are what the person just saw."""
    return _local_results.get(key) or _opencode_results.get(key) or _search_results.get(key) or MODELS.get(key)

def set_model(key: str) -> Optional[str]:
    global _active_model_id, _active_model_label, _active_model_tags
    entry = _lookup(key)
    if not entry: return None
    _active_model_id    = entry["id"]
    _active_model_label = entry["label"]
    _active_model_tags  = entry.get("tags", [])
    return _active_model_label

def set_default_model(key: str) -> Optional[str]:
    entry = _lookup(key)
    if not entry: return None
    if key in _search_results or key in _local_results or key in _opencode_results:
        # volatile keys — there is no stable position in a live list, so
        # nothing is persisted (same contract as search results)
        return set_model(key)
    try:
        with open(_CFG, "w") as f: f.write(key)
    except Exception: pass
    return set_model(key)

def _load_default():
    try:
        if os.path.exists(_CFG):
            with open(_CFG) as f:
                set_model(f.read().strip())
    except Exception: pass

_load_default()

def get_model_tags(key: str) -> list[str]:
    """Return the tags list for a model key, or [] if not found."""
    entry = _lookup(key)
    return entry.get("tags", []) if entry else []

def get_model_id(key: str) -> Optional[str]:
    """Return the model id for a key, or None."""
    entry = _lookup(key)
    return entry["id"] if entry else None


# ── Web search server tool ───────────────────────────────────────────────────
# OpenRouter's "server tool" for web search: the model decides for itself
# whether/when to search during a single request, and OpenRouter runs the
# search + folds the results back in server-side — Moon just gets back a
# normal, already-grounded response. Costs OpenRouter credits per search
# the model actually performs (not per request), separate from token
# costs — see !websearch in ai/assistant.py for the on/off toggle and the
# cost disclosure shown when it's enabled.
WEB_SEARCH_TOOL = {
    "type": "openrouter:web_search",
    "parameters": {"max_results": 4, "search_context_size": "low"},
}


MAX_FREE_FALLBACKS = 3


class FreeModelsExhausted(RuntimeError):
    """No bounded free-model fallback produced a usable reply."""


def call_resilient(messages: list, model: str, max_tokens: int = 8192,
                    temperature: float = 0.2, retries: int = 3,
                    tools: list | None = None,
                    on_chunk=None,
                    reasoning: Optional[str] = None,
                    native: bool = False, request_func=None) -> tuple[str, Optional[str]]:
    """Call a model, trying a bounded number of free OpenRouter alternatives."""
    from ai.openrouter_client import (call_openrouter, ModelUnavailableError,
        RateLimitError, ModelResponseError, ModelRequestError, StreamInterrupted,
        ToolsUnsupported, NativeResult, detect_provider)

    def request(candidate, attempts):
        request_fn = request_func or call_openrouter
        options = dict(max_tokens=max_tokens, temperature=temperature, retries=attempts,
                       tools=tools, on_chunk=on_chunk, reasoning=reasoning)
        if native:
            options["native"] = True
        result = request_fn(messages, candidate, **options)
        if native:
            if not isinstance(result, NativeResult) or not (result.content.strip() or result.tool_calls):
                raise ModelResponseError("Model returned an unparseable response.")
        elif not isinstance(result, str) or not result.strip():
            raise ModelResponseError("Model returned an unparseable response.")
        return result

    def reason(error):
        if isinstance(error, ModelUnavailableError):
            return "Model unavailable"
        if isinstance(error, RateLimitError):
            return "Model rate-limited"
        if isinstance(error, (TimeoutError, ConnectionError)):
            return "Model timed out or network failed"
        if isinstance(error, ModelResponseError):
            return "Model returned an unparseable response"
        return "Model request failed"

    try:
        return request(model, retries), None
    except (StreamInterrupted, ToolsUnsupported, PermissionError):
        raise
    except (ModelUnavailableError, RateLimitError, ModelResponseError,
            ModelRequestError, TimeoutError, ConnectionError, RuntimeError) as error:
        if detect_provider(model) != "openrouter":
            raise
        is_free = (model.endswith(":free") or model == "openrouter/free" or
                   any(entry.get("id") == model and "free" in entry.get("tags", [])
                       for entry in list(MODELS.values()) + list(_search_results.values())))
        # Preserve the old unavailable-model fallback for OpenRouter selections.
        if not is_free and not isinstance(error, ModelUnavailableError):
            raise
        failure = reason(error)

    tried = {model}
    count = 0
    limit_hit = False
    for key, label, tags in find_free_models():
        candidate = MODELS[key]["id"]
        if candidate in tried:
            continue
        if count >= MAX_FREE_FALLBACKS:
            limit_hit = True
            break
        tried.add(candidate)
        count += 1
        # Candidate IDs come from the curated list, never from exception text.
        print(f"  {failure} — switching to {candidate}.")
        try:
            content = request(candidate, 1)
        except (StreamInterrupted, ToolsUnsupported, PermissionError):
            raise
        except (ModelUnavailableError, RateLimitError, ModelResponseError,
                ModelRequestError, TimeoutError, ConnectionError, RuntimeError) as error:
            failure = reason(error)
            continue
        set_model(key)
        short = label.split("(")[0].strip()
        return content, f"switched to {short} for this and future turns"
    outcome = "fallback limit reached" if limit_hit else "all free-model fallbacks failed"
    raise FreeModelsExhausted(
        f"{failure} — {outcome}; try again later, pick another model with !model, "
        "or check the API key."
    ) from None


def find_free_models() -> list[tuple[str, str, list[str]]]:
    """Return (key, label, tags) for all free models in the curated list.
    Used by fusion auto mode to pick the best free planner/executor."""
    result = []
    for key, entry in MODELS.items():
        if "free" in entry.get("tags", []):
            result.append((key, entry["label"], entry.get("tags", [])))
    return result

def show_model_menu() -> str:
    sections = [
        ("Free  (OpenRouter)",  [str(i) for i in range(1, 16)] + [str(i) for i in range(27, 51)]),
        ("Paid  (OpenRouter)",  ["16","17","18","19","51","52","53","54","55","56"]),
        ("OpenAI  (direct)",    ["20","21"]),
        ("Anthropic  (direct)", ["22","23"]),
        ("Gemini  (direct)",    ["24","25"]),
        ("Custom API",          ["26"]),
    ]

    lines = [f"\n{CY}  ┌─ Select Model {'─'*34}┐{RST}"]
    for section_label, keys in sections:
        lines.append(f"{CY}  │{RST}  {DIM}{section_label}{RST}")
        for k in keys:
            if k not in MODELS: continue
            v      = MODELS[k]
            marker = f"{WB}●{RST}" if v["id"] == _active_model_id else f"{DIM}·{RST}"
            lines.append(f"{CY}  │{RST}  {marker} {k:>2}. {WB}{v['label']}{RST}")
    lines.append(f"{CY}  └{'─'*48}┘{RST}")
    lines.append(f"\n{CY}  Enter number (or ENTER to cancel): {RST}")
    return "\n".join(lines)


def _fmt_price(per_token: float) -> str:
    """OpenRouter prices are $/token. Display as $/M tokens."""
    if per_token == 0:
        return "free"
    per_million = per_token * 1_000_000
    return f"${per_million:.2f}/M"


def register_search_results(results: list[dict]) -> dict[str, dict]:
    """
    Take raw results from ai.openrouter_client.search_models() and
    register them under fresh "s1", "s2"... keys so they become
    selectable via the same set_model(key)/set_default_model(key) path
    as the curated MODELS list. Replaces any previous search results.

    Returns the same dict that's now stored in _search_results, keyed
    by the new "sN" ids.
    """
    global _search_results
    _search_results = {}
    for i, r in enumerate(results, 1):
        key = f"s{i}"
        price_tag = "free" if r.get("free") else _fmt_price(r.get("prompt_price", 0))
        ctx = r.get("context_length")
        if ctx and ctx >= 1_000_000:
            ctx_tag = f"{ctx // 1_000_000}M ctx"
        elif ctx:
            ctx_tag = f"{ctx // 1000}k ctx"
        else:
            ctx_tag = ""
        bits = " · ".join(b for b in (price_tag, ctx_tag) if b)
        _search_results[key] = {
            "label": f"{r['name'][:38]:<38} ({bits})" if bits else r["name"],
            "id":    r["id"],
            "free":  bool(r.get("free")),
            "tags":  [t for t, has in [("free", r.get("free")),
                                       ("tools", r.get("supports_tools")),
                                       ("reason", r.get("supports_reasoning"))] if has],
        }
    return _search_results


def format_search_results(results: list[dict], query: str) -> str:
    """Render search_models() output as a numbered, selectable list."""
    if not results:
        return f"{DIM}  no models found for '{query}'{RST}"

    lines = [f"\n{CY}  ┌─ Search: \"{query}\" {'─'*30}┐{RST}"]
    for key, entry in _search_results.items():
        lines.append(f"{CY}  │{RST}  {DIM}{key:>3}.{RST} {WB}{entry['label']}{RST}")
        lines.append(f"{CY}  │{RST}      {DIM}{entry['id']}{RST}")
    lines.append(f"{CY}  └{'─'*48}┘{RST}")
    lines.append(f"{DIM}  !model <key>  to select, e.g. !model s1{RST}")
    return "\n".join(lines)

# ── OpenCode models (Go / Console) ───────────────────────────────────────────
def register_opencode_models(models: list[dict]) -> dict[str, dict]:
    """Register a fetched OpenCode chat-model list under fresh "o1", "o2"…
    keys so it selects through the normal !model path. Replaces the
    previous OpenCode set. Callers must pass selectable models only;
    OpenCode-only free models are awareness-only and must not receive keys."""
    _opencode_results.clear()
    for i, m in enumerate(models, 1):
        _opencode_results[f"o{i}"] = {
            "label": m.get("label") or m["id"],
            "id": m["id"],
            "free": bool(m.get("free")),
            "tags": list(m.get("tags") or ["opencode"]),
            "opencode_only_free": bool(m.get("opencode_only_free")),
        }
    return dict(_opencode_results)



# ── Local models (Ollama etc.) ───────────────────────────────────────────────
def register_local_models(models: list[dict]) -> dict[str, dict]:
    """Register local models under fresh "l1", "l2"… keys so they become
    selectable with !model lN. Replaces any previous local set."""
    _local_results.clear()
    for i, m in enumerate(models, 1):
        _local_results[f"l{i}"] = {
            "label": f"{m['name']} (local · Ollama)",
            "id":    f"ollama/{m['name']}",
            "free":  True,
            "tags":  ["local", "free"],
        }
    return dict(_local_results)


def local_selection_keys() -> list[str]:
    return list(_local_results)

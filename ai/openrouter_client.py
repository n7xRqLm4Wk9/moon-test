"""
API Client — routes to OpenRouter, OpenAI, Anthropic, Gemini, or Custom endpoint.
"""
from __future__ import annotations  # PEP 604 annotations stay strings on 3.8
import os, json, threading, time, urllib.request, urllib.error, urllib.parse
import http.client
from dataclasses import dataclass

from ai.native_tools import as_anthropic_tools
import core.opencode as opencode_client
from core.raw_response_logger import log_reply

_LOCAL = threading.local()


def reply_meta() -> dict:
    """Metadata of the last reply on this thread (safe across API sessions)."""
    return dict(getattr(_LOCAL, "reply", {}))


def clear_reply_meta() -> None:
    _LOCAL.reply = {}


def _note_reply(**meta):
    _LOCAL.reply = meta
    try:
        log_reply(**meta)
    except Exception:
        pass

CODING_SYSTEM_PROMPT = ""  # kept for imports


@dataclass
class NativeResult:
    content: str
    tool_calls: list


class ToolsUnsupported(RuntimeError):
    """The endpoint rejected `tools`; caller should fall back to tag mode."""


class StreamInterrupted(RuntimeError):
    """Ctrl+C during an SSE reply. `partial` is what arrived before the stop."""

    def __init__(self, partial: str):
        super().__init__("interrupted — partial output kept")
        self.partial = partial


class ModelUnavailableError(RuntimeError):
    """Raised when OpenRouter reports a model as gone/unroutable (HTTP 404,
    or 400/502/503 for a ':free'-suffixed model specifically). OpenRouter's
    free-tier lineup drifts week to week as providers rotate capacity on
    and off — a model that worked last week can start 404ing with no
    warning. Callers (see ai.router.call_resilient) catch this specifically
    to fall back to a different free model rather than surfacing a raw
    HTTP error and giving up.

    The narrower condition for 400/502/503 (only on :free models) is
    deliberate: those codes can also mean a genuinely malformed request,
    which we don't want to silently paper over for paid/direct-API calls."""
    pass

class RateLimitError(RuntimeError):
    """A provider exhausted the bounded rate-limit retry budget."""


class ModelResponseError(RuntimeError):
    """The provider response could not be parsed."""


class ModelRequestError(RuntimeError):
    """The provider returned an unsuccessful response."""


MAX_REQUEST_ATTEMPTS = 3

# ── Endpoints ───────────────────────────────────────────────────────────────────
ENDPOINTS = {
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "openai":     "https://api.openai.com/v1/chat/completions",
    "anthropic":  "https://api.anthropic.com/v1/messages",
    "gemini":     "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "custom":     "",  # API_CUSTOM is resolved per call
    "ollama":     os.environ.get("MOON_OLLAMA_URL", ""),   # resolved per-call in call_openrouter
}

KEYS = {
    "openrouter": lambda: os.environ.get("OPENROUTER_API_KEY",""),
    "openai":     lambda: os.environ.get("OPENAI_API_KEY",""),
    "anthropic":  lambda: os.environ.get("ANTHROPIC_API_KEY",""),
    "gemini":     lambda: os.environ.get("GEMINI_API_KEY",""),
    "custom":     lambda: os.environ.get("API_CUSTOM_KEY",""),
"ollama":     lambda: "ollama",   # local daemons ignore auth; key only satisfies the shared path
    "opencode":   lambda: opencode_client.active_key(),
}

def _load_env_file():
    env_path = os.path.join(
        os.environ.get("MOON_HOME")
        or os.path.join(os.path.dirname(__file__), ".."),
        "config", "api_key.env",
    )
    if not os.path.exists(env_path): return
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

_load_env_file()

# Models that support reasoning effort control via OpenRouter
REASONING_MODELS = {
    "z-ai/glm-4.5-air:free",
    "openai/gpt-oss-120b:free",
    "openai/gpt-oss-20b:free",
    "openrouter/owl-alpha",
    "deepseek/deepseek-r1:free",
    "poolside/laguna-m.1:free",
    "poolside/laguna-xs.2:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3-super-120b-a12b:free",
    "nvidia/nemotron-nano-9b-v2:free",
    "anthropic/claude-3-5-haiku",
    "anthropic/claude-sonnet-4",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
}


def detect_provider(model: str) -> str:
    """Determine which API provider to use for a given model id."""
    m = model.lower()
    if m.startswith("ollama/") or m.startswith("local/"):
        return "ollama"
    if m.startswith("custom/"):  return "custom"
    if m.startswith("opencode/"): return "opencode"
    # Direct API models (no slash prefix)
    if m.startswith("gpt-"):     return "openai"
    if m.startswith("claude-"):  return "anthropic"
    if m.startswith("gemini-"):  return "gemini"
    # Everything with a slash = OpenRouter
    return "openrouter"


def search_models(query: str = "", sort: str = "", free_only: bool = False,
                  max_price: float | None = None, limit: int = 20) -> list[dict]:
    """
    Search OpenRouter's live model catalog (hundreds of models, far more
    than Moon's curated MODELS list in ai/router.py). Hits the public
    GET /api/v1/models endpoint, which supports free-text search (`q`)
    and server-side filtering/sorting — see
    https://openrouter.ai/docs/api/api-reference/models/get-models

    Returns a list of dicts (already trimmed to what Moon's display/
    selection code needs): [{"id", "name", "context_length",
    "prompt_price", "completion_price", "free", "supports_tools",
    "supports_reasoning", "provider"}], capped at `limit` entries.

    Raises ConnectionError/RuntimeError on network or API failure —
    callers (ai/assistant.py) are expected to catch these and show a
    friendly error rather than crash the REPL.
    """
    params = {}
    if query:
        params["q"] = query
    if sort:
        params["sort"] = sort
    if max_price is not None:
        params["max_price"] = str(max_price)

    url = "https://openrouter.ai/api/v1/models"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    headers = {}
    key = KEYS["openrouter"]()
    if key:
        headers["Authorization"] = f"Bearer {key}"

    try:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"OpenRouter model search failed: HTTP {e.code}") from None
    except urllib.error.URLError:
        raise ConnectionError("Network error searching models — check your connection and try again.") from None

    results = []
    for m in data.get("data", []):
        pricing = m.get("pricing") or {}
        try:
            prompt_price = float(pricing.get("prompt", 0) or 0)
        except (TypeError, ValueError):
            prompt_price = 0.0
        try:
            completion_price = float(pricing.get("completion", 0) or 0)
        except (TypeError, ValueError):
            completion_price = 0.0
        is_free = prompt_price == 0.0 and completion_price == 0.0

        if free_only and not is_free:
            continue

        # Detect tool support from supported_parameters
        supported_params = m.get("supported_parameters") or []
        supports_tools = "tools" in supported_params

        # Detect reasoning support
        architecture = m.get("architecture") or {}
        modality = architecture.get("input_modalities") or []
        supports_reasoning = (
            "reasoning" in (m.get("id", "").lower()) or
            m.get("id", "") in REASONING_MODELS or
            any("reason" in str(p).lower() for p in supported_params)
        )

        # Provider name from id prefix
        model_id = m.get("id", "")
        provider = model_id.split("/")[0] if "/" in model_id else "other"

        results.append({
            "id":                  model_id,
            "name":                m.get("name", model_id),
            "context_length":      m.get("context_length") or (m.get("top_provider") or {}).get("context_length"),
            "prompt_price":        prompt_price,
            "completion_price":    completion_price,
            "free":                is_free,
            "supports_tools":      supports_tools,
            "supports_reasoning":  supports_reasoning,
            "provider":            provider,
        })
        if len(results) >= limit:
            break

    return results


def fetch_full_catalog() -> list[dict]:
    """
    Fetch the complete OpenRouter model catalog (all models, no filtering).
    Used by the provider/model browser to build the provider list and
    per-provider model lists. Returns the same dict shape as
    search_models() but without any limit cap.

    Raises ConnectionError/RuntimeError on failure.
    """
    url = "https://openrouter.ai/api/v1/models"
    headers = {}
    key = KEYS["openrouter"]()
    if key:
        headers["Authorization"] = f"Bearer {key}"

    try:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"OpenRouter catalog fetch failed: HTTP {e.code}") from None
    except urllib.error.URLError:
        raise ConnectionError("Network error fetching catalog — check your connection and try again.") from None

    results = []
    for m in data.get("data", []):
        pricing = m.get("pricing") or {}
        try:
            prompt_price = float(pricing.get("prompt", 0) or 0)
        except (TypeError, ValueError):
            prompt_price = 0.0
        try:
            completion_price = float(pricing.get("completion", 0) or 0)
        except (TypeError, ValueError):
            completion_price = 0.0
        is_free = prompt_price == 0.0 and completion_price == 0.0

        supported_params = m.get("supported_parameters") or []
        supports_tools = "tools" in supported_params

        model_id = m.get("id", "")
        supports_reasoning = (
            "reasoning" in model_id.lower() or
            model_id in REASONING_MODELS or
            any("reason" in str(p).lower() for p in supported_params)
        )

        provider = model_id.split("/")[0] if "/" in model_id else "other"

        results.append({
            "id":                  model_id,
            "name":                m.get("name", model_id),
            "context_length":      m.get("context_length") or (m.get("top_provider") or {}).get("context_length"),
            "prompt_price":        prompt_price,
            "completion_price":    completion_price,
            "free":                is_free,
            "supports_tools":      supports_tools,
            "supports_reasoning":  supports_reasoning,
            "provider":            provider,
        })

    return results


def test_connection() -> tuple[bool, str]:
    """
    Test the OpenRouter API connection by hitting the /api/v1/models
    endpoint. Returns (ok, message). Used by `moon setup` and
    `moon doctor`.
    """
    key = KEYS["openrouter"]()
    if not key:
        return False, "OPENROUTER_API_KEY not set"
    url = "https://openrouter.ai/api/v1/models"
    headers = {"Authorization": f"Bearer {key}"}
    try:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        count = len(data.get("data", []))
        return True, f"connected — {count} models available"
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return False, f"auth failed (HTTP {e.code}) — invalid API key"
        return False, f"HTTP {e.code}"
    except urllib.error.URLError:
        return False, "network error — check your connection and try again"
    except Exception:
        return False, "connection test failed — try again or check the API key"


def apply_prompt_caching(body: dict, provider: str, model: str) -> None:
    """Mark the stable system prefix for prompt caching where supported.

    - anthropic (direct API): body["system"] becomes a content-block list
      with cache_control ephemeral — the 5-minute cache TTL covers a full
      observe→continue tool session.
    - OpenRouter with an anthropic/* model: system message content becomes
      a content-block list; OpenRouter passes cache_control through.
    - Everything else is a no-op. OpenAI caches prompts automatically;
      Gemini needs a separate context-cache API Moon doesn't use.
    """
    ephemeral = {"type": "ephemeral"}
    if provider == "anthropic":
        sys_val = body.get("system")
        if isinstance(sys_val, str) and sys_val.strip():
            body["system"] = [{"type": "text", "text": sys_val,
                               "cache_control": ephemeral}]
        return
    if provider == "openrouter" and (model or "").lower().startswith("anthropic/"):
        for m in body.get("messages", []):
            content = m.get("content")
            if m.get("role") == "system" and isinstance(content, str) and content.strip():
                m["content"] = [{"type": "text", "text": content,
                                 "cache_control": ephemeral}]


def _anthropic_messages(messages: list) -> list:
    """Translate OpenAI tool-result messages into Anthropic content blocks."""
    out = []
    for msg in messages:
        if msg.get("role") == "tool":
            out.append({
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_call_id": msg.get("tool_call_id", ""),
                    "content": str(msg.get("content", "")),
                }],
            })
        else:
            out.append(msg)
    return out


def _request_timeout() -> int:
    """Read at call time — config/api_key.env is loaded after imports."""
    raw = os.environ.get("MOON_TIMEOUT", "600")
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 600


def _read_sse(resp, on_chunk, meta: dict | None = None) -> str:
    """Collect OpenAI-style `data: {...}` frames into one reply.

    Chunks are joined verbatim — boundaries inside tags or fences never
    affect parsing. Any finish_reason/usage sent in the frames is recorded.

    Abnormal endings are *not* raised (except Ctrl+C): they return whatever
    arrived and record `meta["stream_aborted"]` so the caller can decide
    whether to continue the reply. Covered cases: an SSE `{"error": ...}`
    frame, the connection dying mid-stream (http.client.HTTPException —
    e.g. IncompleteRead — ConnectionError/OSError), and a stream that ends
    with no [DONE] sentinel and no finish_reason. A clean finish_reason
    ("stop"/"length"/…) or an explicit [DONE] is a normal end.

    Reasoning-only replies: `delta.reasoning` chunks are accumulated into
    `meta["reasoning_text"]` so the caller can fall back to them when the
    model produced no content at all.
    """
    parts: list[str] = []
    reasoning_parts: list[str] = []
    saw_done = False
    aborted: str | None = None
    try:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                saw_done = True
                break
            try:
                frame = json.loads(data)
            except ValueError:
                continue
            if not isinstance(frame, dict):
                continue
            err = frame.get("error")
            if err is not None:
                # e.g. OpenRouter mid-stream: {"error": {"message": ...,"code": ...}}
                aborted = (err.get("message") if isinstance(err, dict) else str(err)) \
                    or "upstream stream error"
                break
            choices = frame.get("choices") or []
            if meta is not None:
                if frame.get("usage"):
                    meta["usage"] = frame["usage"]
                if choices and choices[0].get("finish_reason"):
                    meta["finish_reason"] = choices[0]["finish_reason"]
            delta = (choices or [{}])[0].get("delta") or {}
            chunk = delta.get("content") or ""
            if chunk:
                parts.append(chunk)
                on_chunk(chunk)
            rchunk = delta.get("reasoning") or delta.get("reasoning_content") or ""
            if rchunk:
                reasoning_parts.append(rchunk)
    except KeyboardInterrupt:
        # Never throw away tokens the person already waited for. The caller
        # turns this into a message without running any tool tags in it.
        text = "".join(parts) + "\n[interrupted — partial output]"
        if meta is not None:
            meta["interrupted"] = True
        raise StreamInterrupted(text)
    except (http.client.HTTPException, ConnectionError, OSError) as exc:
        # The connection died mid-stream — HTTPException covers
        # IncompleteRead/BadStatusLine; ConnectionError covers
        # reset/broken pipes; both usually surface raw (not as URLError).
        aborted = f"{type(exc).__name__}: {exc}"
    if meta is not None:
        if reasoning_parts:
            meta["reasoning_text"] = "".join(reasoning_parts)
        if aborted:
            meta["stream_aborted"] = aborted
        elif not saw_done and "finish_reason" not in meta:
            meta["stream_aborted"] = "stream ended without [DONE] or finish_reason"
    return "".join(parts)


def call_openrouter(messages: list, model: str,
                    max_tokens: int = 8192, temperature: float = 0.2,
                    retries: int = 3, tools: list | None = None,
                    on_chunk=None, native: bool = False,
                    reasoning: str | None = None):
    # Every model path, including Fusion and local providers, receives the
    # same fixed policy. Never mutate caller-owned conversation objects.
    from core.prompt_policy import AGENT_POLICY
    messages = [dict(m) if isinstance(m, dict) else m for m in messages]
    if messages and isinstance(messages[0], dict) and messages[0].get("role") == "system":
        content = messages[0].get("content", "")
        if isinstance(content, str) and not content.startswith(AGENT_POLICY):
            messages[0]["content"] = AGENT_POLICY + "\n\n" + content
        elif not isinstance(content, str):
            messages.insert(0, {"role": "system", "content": AGENT_POLICY})
    else:
        messages.insert(0, {"role": "system", "content": AGENT_POLICY})
    provider = detect_provider(model)
    if provider == "ollama":
        # resolved at call time so MOON_OLLAMA_URL is honored per session
        from ai.local_models import local_chat_url
        url = local_chat_url()
    elif provider == "gemini":
        url = os.environ.get("MOON_GEMINI_URL") or ENDPOINTS["gemini"]
    elif provider == "custom":
        url = os.environ.get("API_CUSTOM", "")
    elif provider == "opencode":
        # resolved at call time so !opencode use / reconnects are honored
        url = opencode_client.active_root() + "/openai/v1/chat/completions"
        cap = opencode_client.output_limit_for(model)
        if cap:
            max_tokens = min(max_tokens, cap)
    else:
        url = ENDPOINTS.get(provider, ENDPOINTS["openrouter"])
    key = KEYS.get(provider, KEYS["openrouter"])()

    if not url:
        raise EnvironmentError(f"API_CUSTOM endpoint not set. Add to config/api_key.env")
    if not key:
        raise EnvironmentError(
            f"API key missing for provider '{provider}'.\n"
            f"Set the corresponding env var in config/api_key.env"
        )

    # Strip provider prefix for actual model name
    actual_model = (model.split("/", 1)[1]
                    if "/" in model and provider in ("custom", "ollama", "opencode")
                    else model)

    wire_messages = _anthropic_messages(messages) if provider == "anthropic" else messages
    body = {
        "model":       actual_model,
        "messages":    wire_messages,
        "max_tokens":  max_tokens,
        "temperature": temperature,
    }
    if provider == "anthropic":
        # Anthropic's /v1/messages rejects role:"system" inside `messages`;
        # system instructions belong in their own top-level field. Preserve
        # the caller's list untouched (callers reuse it across retries).
        system_parts = [m.get("content", "") for m in messages
                        if isinstance(m, dict) and m.get("role") == "system"]
        if system_parts:
            body["system"] = "\n\n".join(str(p) for p in system_parts)
            body["messages"] = [m for m in wire_messages
                                if not (isinstance(m, dict) and m.get("role") == "system")]
    apply_prompt_caching(body, provider, model)
    # Always max reasoning for models that support it (OpenRouter only —
    # local daemons get no reasoning param by default)
    if model in REASONING_MODELS and provider == "openrouter":
        body["reasoning"] = {"effort": "high"}
    # Explicit per-role reasoning setting (low|medium|high) — user choice
    # wins over the automatic default. OpenRouter-only param; elsewhere
    # it is ignored (not every provider accepts it).
    if reasoning and provider == "openrouter":
        body["reasoning"] = {"effort": reasoning}
    # Server tools (e.g. openrouter:web_search) are an OpenRouter-only
    # extension; OpenCode's OpenAI-compatible inference API has its own
    # tool schema and does not accept openrouter:* tool types. Native tool
    # loops build provider-appropriate tool objects themselves and pass
    # native=True.
    if tools and (provider == "openrouter" or native):
        body["tools"] = as_anthropic_tools(tools) if provider == "anthropic" else tools
    # Streaming is opt-in per call (the REPL passes a callback). Anthropic's
    # direct API uses a different event format, so it stays non-streaming.
    stream = bool(on_chunk) and provider != "anthropic" and \
        os.environ.get("MOON_STREAM", "1").lower() not in ("0", "false", "no")
    if stream:
        body["stream"] = True

    payload = json.dumps(body).encode("utf-8")

    headers = {
        "Content-Type":  "application/json",
        "Authorization": f"Bearer {key}",
    }
    if provider == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/moon-cli/moon"
        headers["X-Title"]      = "Moon Terminal IDE"
    if provider == "opencode":
        headers["User-Agent"]       = opencode_client.UA
        headers["X-Title"]          = "Moon Terminal IDE"
        headers["x-opencode-session"] = opencode_client.session_id()
    if provider == "anthropic":
        headers["x-api-key"]         = key
        headers["anthropic-version"]  = "2023-06-01"
        del headers["Authorization"]

    retries = max(1, min(MAX_REQUEST_ATTEMPTS, int(retries)))
    for attempt in range(1, retries + 1):
        meta: dict = {}
        try:
            timeout = _request_timeout()      # env may change after imports
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if stream:
                    try:
                        text = _read_sse(resp, on_chunk, meta).strip()
                    except StreamInterrupted as exc:
                        _note_reply(model=model, reply=exc.partial, streamed=True,
                                    finish_reason=meta.get("finish_reason"),
                                    stop_reason=meta.get("stop_reason"),
                                    usage=meta.get("usage"), interrupted=True)
                        raise
                    if not text and meta.get("reasoning_text"):
                        # Reasoning-only reply (e.g. the model spent its whole
                        # budget thinking). Fall back to the reasoning text,
                        # like the non-streaming path does.
                        text = meta["reasoning_text"].strip()
                    _note_reply(model=model, reply=text, streamed=True,
                                finish_reason=meta.get("finish_reason"),
                                stop_reason=meta.get("stop_reason"),
                                usage=meta.get("usage"),
                                interrupted=bool(meta.get("stream_aborted")))
                    return text
                data = json.loads(resp.read().decode("utf-8"))
                # Anthropic returns differently
                if provider == "anthropic":
                    blocks = data.get("content") or []
                    text = "".join(b.get("text", "") for b in blocks
                                   if b.get("type") == "text")
                    meta.update(finish_reason=data.get("stop_reason"),
                                stop_reason=data.get("stop_reason"),
                                usage=data.get("usage"))
                    if native:
                        calls = [{
                            "id": b.get("id"),
                            "name": b.get("name"),
                            "arguments": b.get("input") or {},
                        } for b in blocks if b.get("type") == "tool_use"]
                        _note_reply(model=model, reply=text.strip(), tool_calls=calls, **meta)
                        return NativeResult(text.strip(), calls)
                    _note_reply(model=model, reply=text.strip(), **meta)
                    return text.strip()
                choice = data["choices"][0]
                msg = choice["message"]
                content = msg.get("content") or msg.get("reasoning") or ""
                meta.update(finish_reason=choice.get("finish_reason"),
                            usage=data.get("usage"))
                if native:
                    calls = [{
                        "id": tc.get("id"),
                        "name": (tc.get("function") or {}).get("name"),
                        "arguments": (tc.get("function") or {}).get("arguments") or "{}",
                    } for tc in (msg.get("tool_calls") or [])]
                    _note_reply(model=model, reply=content.strip(), tool_calls=calls, **meta)
                    return NativeResult(content.strip(), calls)
                _note_reply(model=model, reply=content.strip(), **meta)
                return content.strip()

        except TimeoutError:
            # socket.timeout is an alias of TimeoutError, NOT a URLError.
            if attempt < retries:
                print("  Model timed out — waiting 1.5s before retrying.")
                time.sleep(1.5)
                continue
            raise ConnectionError(
                f"Timed out after {timeout}s — giving up; try again or pick another model"
            ) from None

        except urllib.error.HTTPError as e:
            resp_body = e.read().decode("utf-8", errors="replace")
            if provider == "opencode":
                resp_body = opencode_client.clean_text(resp_body, 500)
            if e.code == 429:
                if attempt < retries:
                    wait = 2 ** attempt
                    print(f"  Model rate-limited — waiting {wait}s before retrying.")
                    time.sleep(wait)
                    continue
                raise RateLimitError("Model rate-limited — retry limit reached; giving up.") from None
            if native and e.code == 400 and "tool" in resp_body.lower():
                raise ToolsUnsupported(f"{provider} rejected tools (HTTP 400)") from None
            if provider == "opencode" and e.code in (401, 403):
                reason = ""
                lower = resp_body.lower()
                if e.code == 403 and (model.lower().endswith("-free")
                                      or "free-tier" in lower
                                      or "requires opencode" in lower
                                      or "entitlement" in lower):
                    reason = ("\nOpenCode free-tier chat models are reserved for the OpenCode client. "
                              "Use a paid model, an OpenCode Go model included in your plan, "
                              "or run the opencode CLI for the free models.")
                    raise PermissionError(f"OpenCode refused the model (HTTP 403).{reason}") from None
                raise PermissionError(f"OpenCode auth failed (HTTP {e.code}) — check the API key.") from None
            if e.code in (401, 403):
                raise PermissionError(f"Auth failed for '{provider}' — check the API key.") from None
            if provider == "opencode" and e.code == 404:
                raise ModelUnavailableError("Model unavailable (HTTP 404) — giving up.") from None
            if e.code == 404 or (e.code in (400, 502, 503) and model.endswith(":free")):
                raise ModelUnavailableError(
                    f"Model unavailable (HTTP {e.code}) — giving up."
                ) from None
            raise ModelRequestError(f"Model request failed (HTTP {e.code}) — giving up.") from None

        except urllib.error.URLError as e:
            if provider == "ollama":
                raise ConnectionError(
                    "cannot reach the local model server — try ollama serve "
                    "or check MOON_OLLAMA_URL."
                ) from None
            if attempt < retries:
                print("  Network error — waiting 1.5s before retrying.")
                time.sleep(1.5)
                continue
            raise ConnectionError("Network error — giving up; check your connection and try again.") from None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, UnicodeError):
            raise ModelResponseError("Model returned an unparseable response — giving up.") from None

    raise RuntimeError("Retry limit reached — giving up.")
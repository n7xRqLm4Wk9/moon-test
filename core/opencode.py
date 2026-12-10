"""OpenCode Console / Go — Moon's client-side integration.

OpenCode offers two paid ways to call models from Moon:

  - Console (pay-as-you-go): a workspace key billed per token.
  - Go ($10/mo subscription): included usage, designed for coding agents.

Moon stores the two keys separately so both can coexist. The active plan
is used for model discovery and requests; `!opencode use go|console`
switches it. Credentials live in <MOON_HOME>/config/opencode.env (git-
ignored, chmod 600), never in a prompt or log.

Free-tier chat models are limited by OpenCode to the OpenCode client
itself; other clients receive HTTP 403. Moon lists them when the server
does, but cannot unlock them and never pretends otherwise.
"""
from __future__ import annotations

import json
import os
import secrets
import contextvars
import tempfile
import datetime
import math
import socket
import urllib.error
import urllib.request
from typing import Any
import re

from core.plugins import moon_home
from config.settings import APP_VERSION

OPENCODE_ENV_NAME = "opencode.env"
PLANS = ("go", "console")
TIMEOUT = 20
UA = f"mooncode/{APP_VERSION}"


def _clean_session_id(value: str | None) -> str:
    raw = (value or "").strip()
    if raw and len(raw) <= 128 and all(31 < ord(ch) < 127 and not ch.isspace() for ch in raw):
        return raw
    return f"ses_moon_{secrets.token_hex(16)}"


# Stable fallback for non-Assistant calls. Assistant turns set a
# per-conversation ContextVar so API sessions sharing one process do not
# all collapse into one Go cache-routing session.
SESSION_ID = _clean_session_id(os.environ.get("MOON_OPENCODE_SESSION"))
_SESSION_VAR = contextvars.ContextVar(
    "moon_opencode_session", default=None)

# Last list response seen by this process. Costs are USD per 1M tokens,
# as returned by OpenCode; Moon uses them only for !cost estimation.
_MODEL_COSTS: dict[str, tuple[float | None, float | None]] = {}
_MODEL_OUTPUT_LIMITS: dict[str, int] = {}

API_ROOTS = {
    "console": "https://opencode.ai/inference",
    "go":      "https://opencode.ai/inference/go",
}

_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")


def clean_text(value: Any, max_len: int = 200) -> str:
    """Remove terminal controls/format chars and collapse whitespace."""
    text = "".join(ch for ch in str(value or "") if ch.isprintable())
    return " ".join(text.split())[:max_len]


FREE_OPENCODE_ONLY = (
    "big-pickle", "beam-free", "tidepool-alpha-free", "seaglass-alpha-free",
    "iceman-free", "deepseek-v4.1-flash-free", "flint-40b-free",
    "hy4-flash-free", "mimo-v2.6-flash-free", "nemotron-3.5-lightning-free",
    "nemotron-3.5-super-vl-free", "jev-1.13-free",
)


def opencode_path() -> str:
    cfg = os.path.join(moon_home(), "config")
    os.makedirs(cfg, exist_ok=True)
    return os.path.join(cfg, OPENCODE_ENV_NAME)


def load_opencode_env(path: str | None = None) -> dict:
    env: dict[str, str] = {}
    try:
        with open(path or opencode_path(), "r", encoding="utf-8") as f:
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
    lines = ["# Moon OpenCode credentials — private, git-ignored. Never commit."]
    for k in sorted(env):
        if env[k]:
            lines.append(f'{k}="{env[k]}"')
    data = ("\n".join(lines) + "\n").encode("utf-8")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".opencode.env.", dir=os.path.dirname(path))
    try:
        try:
            os.fchmod(fd, 0o600)
        except (AttributeError, OSError):
            pass
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def normalize_key(raw: str) -> str:
    """Accept keys pasted with quotes, spaces or a Bearer prefix."""
    key = (raw or "").strip()
    if key[:1] in ('"', "'") and key[-1:] == key[:1]:
        key = key[1:-1].strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return key


def _key_name(plan: str) -> str:
    return f"OPENCODE_{plan.upper()}_API_KEY"


def key_for(plan: str, env: dict | None = None) -> str:
    plan = (plan or "").strip().lower()
    if plan not in PLANS:
        return ""
    env = env if env is not None else load_opencode_env()
    return env.get(_key_name(plan), "").strip()


def active_plan(env: dict | None = None) -> str:
    """The plan Moon will call right now.

    An explicit saved choice wins if it is connected; otherwise use the
    first connected plan (Go first), or Go as the default for a fresh
    install/status card.
    """
    env = env if env is not None else load_opencode_env()
    saved = env.get("OPENCODE_ACTIVE_PLAN", "").strip().lower()
    if saved in PLANS and key_for(saved, env):
        return saved
    for plan in PLANS:
        if key_for(plan, env):
            return plan
    return saved if saved in PLANS else "go"


def active_key(env: dict | None = None) -> str:
    env = env if env is not None else load_opencode_env()
    return key_for(active_plan(env), env)


def active_root(env: dict | None = None) -> str:
    return API_ROOTS[active_plan(env)]


def new_session_id() -> str:
    return _clean_session_id(None)


def set_session_id(value: str | None = None) -> str:
    sid = _clean_session_id(value)
    _SESSION_VAR.set(sid)
    return sid


def session_id() -> str:
    return _SESSION_VAR.get() or SESSION_ID


def is_free_opencode_model(model_id: str) -> bool:
    m = (model_id or "").lower().split("/", 1)[-1]
    return m in FREE_OPENCODE_ONLY or m.endswith("-free")


def _validate_key(key: str) -> str:
    if any(ord(ch) < 32 or ch.isspace() or ch in '"\'`' for ch in key):
        raise ValueError("API key contains whitespace, quotes or control characters")
    return key


def save_connection(plan: str, key: str) -> None:
    plan = plan.strip().lower()
    if plan not in PLANS:
        raise ValueError(f"unknown OpenCode plan: {plan}")
    key = _validate_key(normalize_key(key))
    if not key:
        raise ValueError("empty key")
    path = opencode_path()
    env = load_opencode_env(path)
    env[_key_name(plan)] = key
    env["OPENCODE_ACTIVE_PLAN"] = plan
    _write_env(env, path)


def set_active_plan(plan: str) -> bool:
    plan = (plan or "").strip().lower()
    if plan not in PLANS:
        return False
    path = opencode_path()
    env = load_opencode_env(path)
    if not key_for(plan, env):
        return False
    env["OPENCODE_ACTIVE_PLAN"] = plan
    _write_env(env, path)
    return True


def remove_connection(plan: str | None = None) -> bool:
    """Remove one key (or both when plan is None). Returns True if something changed."""
    path = opencode_path()
    env = load_opencode_env(path)
    targets = PLANS if plan in (None, "all") else ((plan or "").strip().lower(),)
    changed = False
    for p in targets:
        name = _key_name(p)
        if name in env:
            del env[name]
            changed = True
    if changed:
        active = env.get("OPENCODE_ACTIVE_PLAN", "").strip().lower()
        if plan in (None, "all", active):
            env["OPENCODE_ACTIVE_PLAN"] = next((p for p in PLANS if key_for(p, env)), "go")
        _write_env(env, path)
    return changed


def status() -> dict:
    env = load_opencode_env()
    active = active_plan(env)
    return {
        "active_plan": active,
        "go_connected": bool(key_for("go", env)),
        "console_connected": bool(key_for("console", env)),
        "env_path": opencode_path(),
        "api_root": API_ROOTS[active],
    }


def _headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "User-Agent": UA,
        "x-opencode-session": session_id(),
        "Accept": "application/json",
    }


def verify_key(plan: str, key: str) -> tuple[bool, str]:
    """Validate a key WITHOUT writing it anywhere. For !opencode."""
    plan = (plan or "").strip().lower()
    try:
        key = _validate_key(normalize_key(key))
    except ValueError as e:
        return False, str(e)
    if plan not in PLANS:
        return False, "unknown plan"
    if not key:
        return False, "empty key"
    # Verify against the plan's inference list rather than the Console
    # workspace list, so Moon needs only an inference-capable key.
    url = f"{API_ROOTS[plan]}/v1/models"
    req = urllib.request.Request(url, headers=_headers(key), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return False, _request_error(e, "list models")
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        return False, "OpenCode returned an invalid model catalog"
    return True, f"connected — {len(data['data'])} model(s) listed"


def _request_error(error: Exception, action: str) -> str:
    # Never echo server bodies or exception strings: they may contain credentials.
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 401:
            return "key rejected (HTTP 401) — reconnect with !opencode"
        if error.code == 403:
            return f"cannot {action} (HTTP 403) — check plan entitlement and key permissions"
        if error.code == 429:
            return "OpenCode rate limit reached (HTTP 429) — try again later"
        return f"OpenCode API error (HTTP {error.code}) — try again later"
    if isinstance(error, (TimeoutError, socket.timeout)) or (
        isinstance(error, urllib.error.URLError) and isinstance(error.reason, (TimeoutError, socket.timeout))
    ):
        return "OpenCode request timed out — try again later"
    if isinstance(error, urllib.error.URLError):
        return "OpenCode unreachable — check your connection and try again"
    if isinstance(error, (ValueError, UnicodeError)):
        return "OpenCode returned an invalid response"
    return "OpenCode request failed — try again later"


def go_usage() -> tuple[dict | None, str | None]:
    """Read Go's plan-wide usage meters, independent of the active plan."""
    key = key_for("go")
    if not key:
        return None, "OpenCode Go is not connected — run !opencode go"
    req = urllib.request.Request(f"{API_ROOTS['go']}/v1/usage", headers=_headers(key), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return None, _request_error(e, "read Go usage")
    meters = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(meters, dict):
        return None, "OpenCode returned an invalid usage response"
    result = {}
    for name in ("rolling", "weekly", "monthly"):
        meter = meters.get(name)
        if not isinstance(meter, dict):
            continue
        percent = meter.get("percent")
        if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not 0 <= percent <= 100 or not math.isfinite(percent):
            continue
        status = meter.get("status")
        if status not in ("ok", "rate-limited"):
            status = "unknown"
        reset = meter.get("resetsAt")
        if not isinstance(reset, str) or len(reset) > 40:
            reset = None
        else:
            try:
                datetime.datetime.fromisoformat(reset.replace("Z", "+00:00"))
            except ValueError:
                reset = None
        result[name] = {"percent": percent, "status": status, "reset": reset}
    if not result:
        return None, "OpenCode returned no usable Go usage meters"
    return result, None


def format_go_usage(meters: dict) -> str:
    lines = ["  OpenCode Go usage (percentage used, plan-wide):"]
    for name, label in (("rolling", "5-hour"), ("weekly", "Weekly"), ("monthly", "Monthly")):
        meter = meters.get(name)
        if not meter:
            lines.append(f"    {label}: unavailable")
            continue
        reset = meter['reset'] or "unavailable"
        lines.append(f"    {label}: {meter['percent']:g}% used · {meter['status']} · resets {reset}")
    return "\n".join(lines)


def _price_pair(item: dict) -> tuple[float | None, float | None]:
    cost = item.get("cost") or {}
    text = cost.get("text") if isinstance(cost, dict) else {}

    def _one(kind: str) -> float | None:
        block = (text or {}).get(kind) if isinstance(text, dict) else None
        raw = block.get("price") if isinstance(block, dict) else block
        try:
            value = float(raw) if raw is not None else None
            return value if value is not None and math.isfinite(value) and value >= 0 else None
        except (TypeError, ValueError, OverflowError):
            return None

    return _one("input"), _one("output")


def _price_tag(item: dict) -> str:
    inp, out = _price_pair(item)
    if item.get("free") is True or (inp == 0 and out == 0):
        return "free"
    return "paid"


def normalize_models(data: Any) -> list[dict]:
    """Inference /v1/models → Moon's internal model dicts."""
    items = data.get("data", []) if isinstance(data, dict) else []
    models: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        model_type = str(item.get("type") or "chat").lower()
        if model_type and model_type != "chat":
            continue
        model_id = str(item.get("id") or "").strip()
        if not _MODEL_ID_RE.fullmatch(model_id):
            continue
        caps = item.get("capabilities") or {}
        tools = bool((caps.get("tools") or {}).get("supported")) if isinstance(caps, dict) else False
        reasoning = bool((caps.get("reasoning") or {}).get("supported")) if isinstance(caps, dict) else False
        limit = item.get("limit") or {}
        context = limit.get("context") if isinstance(limit, dict) else None
        output_limit = limit.get("output") if isinstance(limit, dict) else None
        if isinstance(output_limit, int) and output_limit > 0:
            _MODEL_OUTPUT_LIMITS[model_id] = output_limit
        inp_cost, out_cost = _price_pair(item)
        _MODEL_COSTS[model_id] = (inp_cost, out_cost)
        price = "free" if is_free_opencode_model(model_id) else _price_tag(item)
        name = clean_text(item.get("name") or model_id, 120) or model_id
        bits = [price]
        if isinstance(context, int):
            bits.append(f"{context // 1000}k ctx" if context < 1_000_000 else f"{context // 1_000_000}M ctx")
        tags = ["opencode"]
        if price == "free":
            tags.append("free")
        if tools:
            tags.append("tools")
        if reasoning:
            tags.append("reason")
        opencode_only_free = is_free_opencode_model(model_id) or price == "free"
        if opencode_only_free:
            tags.append("opencode-only-free")
        models.append({
            "label": f"{name[:42]:<42} ({' · '.join(bits)})",
            "id": f"opencode/{model_id}",
            "name": name,
            "opencode_id": model_id,
            "free": price == "free",
            "tags": tags,
            "context_length": context,
            "output_limit": output_limit if isinstance(output_limit, int) else None,
            "opencode_only_free": opencode_only_free,
        })
    models.sort(key=lambda m: (not m["free"], not _coding_score(m["opencode_id"]), m["id"]))
    return models


_CODING_HINTS = (
    "code", "coder", "codestral", "deepseek", "glm", "kimi", "qwen",
    "minimax", "mimo", "nemotron", "hy4", "big-pickle", "tidepool",
    "seaglass", "iceman", "beam", "flint", "laguna", "mistral-large",
)


def _coding_score(model_id: str) -> bool:
    m = (model_id or "").lower()
    return any(h in m for h in _CODING_HINTS)


def list_models(plan: str | None = None, key: str | None = None) -> tuple[list[dict], str | None]:
    """Fetch the inference list for a plan (active plan by default)."""
    plan = (plan or active_plan()).strip().lower()
    if plan not in PLANS:
        return [], "unknown plan"
    try:
        key = _validate_key(normalize_key(key)) if key is not None else key_for(plan)
    except ValueError as e:
        return [], str(e)
    if not key:
        return [], f"OpenCode {plan} is not connected — run !opencode {plan}"
    url = f"{API_ROOTS[plan]}/v1/models"
    req = urllib.request.Request(url, headers=_headers(key), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return [], _request_error(e, "list models")
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        return [], "OpenCode returned an invalid model catalog"
    clear_catalog_metadata()
    try:
        return normalize_models(data), None
    except (TypeError, AttributeError, ValueError):
        clear_catalog_metadata()
        return [], "OpenCode returned an invalid model catalog"


def cost_rate_for(model: str, plan: str | None = None) -> float | None:
    """Estimated USD per 1M tokens for an OpenCode model.

    Go is a subscription, so its marginal per-token rate is 0 (Moon does
    not account for the monthly fee). Console is billed per token; use the
    blended rate from the last model-list response Moon saw. Returns None
    when no reliable Console price is known.
    """
    m = (model or "").split("/", 1)[-1]
    pair = _MODEL_COSTS.get(m)
    known_zero = pair == (0.0, 0.0)
    if is_free_opencode_model(m) or known_zero:
        return 0.0
    plan = (plan or active_plan()).strip().lower()
    if plan == "go":
        return 0.0
    if plan != "console":
        return None
    if not pair or any(v is None for v in pair):
        return None
    return sum(pair) / 2


def clear_catalog_metadata() -> None:
    """Forget plan-specific pricing and limits when the active plan changes."""
    _MODEL_COSTS.clear()
    _MODEL_OUTPUT_LIMITS.clear()


def output_limit_for(model: str) -> int | None:
    return _MODEL_OUTPUT_LIMITS.get((model or "").split("/", 1)[-1])


def selectable_models(models: list[dict], limit: int | None = None) -> list[dict]:
    """Models Moon can offer through !model.

    OpenCode-only free models are intentionally excluded: OpenCode documents
    that other clients receive HTTP 403 for them even with a valid key.
    """
    usable = [m for m in models if not m.get("opencode_only_free")]
    return usable if limit is None else usable[:limit]


def format_models(models: list[dict], plan: str, limit: int = 30) -> str:
    if not models:
        return f"  no chat models listed for {plan}"
    usable = selectable_models(models)
    shown = usable[:limit]
    blocked = [m for m in models if m.get("opencode_only_free")]
    lines = [f"  OpenCode {plan} models available from Moon:"]
    if shown:
        for i, m in enumerate(shown, 1):
            lines.append(f"    o{i}. {m['label']}")
        if len(usable) > len(shown):
            lines.append(f"    … and {len(usable) - len(shown)} more — first {len(shown)} shown")
        lines.append(f"\n  select with: !model o1 … o{len(shown)}")
    else:
        lines.append("    (none — the models your key can call are not listable/eligible here)")
    if blocked:
        lines.append(f"\n  OpenCode-only free models (shown for awareness, not selectable from Moon):")
        for m in blocked[:12]:
            lines.append(f"    · {m.get('name') or m.get('opencode_id')}")
        if len(blocked) > 12:
            lines.append(f"    · … and {len(blocked) - 12} more")
        lines.append("  OpenCode reserves these for the OpenCode client; Moon would get HTTP 403.")
    return "\n".join(lines)

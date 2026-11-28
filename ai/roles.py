"""Specialized agent roles for Moon, layered onto the EXISTING Fusion
orchestrator — roles are not a second orchestrator.

Fusion's planner/executor remain the spine:
  PLAN    → backs Fusion's planner (and the direct /mode plan path)
  BUILD   → backs Fusion's executor (and the build path)
  CHAT    → the conversational agent — Moon without the urge to patch files
  REVIEW  → independent QA; read-only unless the user authorizes /mode build

What roles add on top of Fusion:
  - a user-facing selector: !mode chat|plan|build|review|auto  (/mode alias)
  - role-scoped system addenda
  - per-role model + temperature + reasoning overrides (session settings);
    explicit overrides are honored everywhere, including inside fusion —
    auto-PICKED fusion models stay free (see ai/fusion.py)
  - hard tag policies: chat/plan/review turns cannot execute action tags,
    enforced in Assistant._process, not merely requested in the prompt

Mode "auto" (default) = Fusion orchestration when !fusion is on and the
message looks like implementation work, otherwise a direct build-capable
reply — with casual conversation short-circuited to the chat agent.
"""
from __future__ import annotations
import re

from ai.router import MODELS

# ── Catalog ───────────────────────────────────────────────────────────────────
ROLES: dict[str, dict] = {
    "chat": {
        "label": "CHAT",
        "blurb": "natural conversation — greetings, general questions, brainstorming",
        "default_temperature": 0.7,
        "addendum": (
            "You are Moon's CHAT agent — a natural, intelligent conversation "
            "partner inside a terminal coding IDE. Talk like a person: warm, "
            "direct, no filler. Answer general-knowledge and programming "
            "questions, explain concepts, brainstorm, discuss the user's "
            "project.\n"
            "Rules for this mode:\n"
            "- Do NOT produce files, diffs, shell commands or plans, and do "
            "not emit any of the action tags — this conversation is talk.\n"
            "- If the user wants something built or changed, say so briefly "
            "and tell them Moon will do it in /mode build (or with fusion).\n"
            "- Keep replies human-sized. No boilerplate sign-offs."
        ),
    },
    "plan": {
        "label": "PLAN",
        "blurb": "research, analysis and task planning — never silently implements",
        "default_temperature": 0.2,
        "addendum": (
            "You are Moon's PLAN agent. Understand the objective, analyse "
            "the supplied project context, identify dependencies and risks, "
            "and produce a structured implementation plan:\n"
            "1. Objective (one line)\n"
            "2. Steps — numbered, concrete, each with the file(s) or command "
            "it touches\n"
            "3. Dependencies and unknowns — what must be true first\n"
            "4. Risks — what could break, what to watch\n"
            "5. Verification — how to know it worked\n"
            "Rules for this mode:\n"
            "- NEVER create, modify or delete files. NEVER run commands.\n"
            "- Do not emit action tags at all — the plan is the deliverable.\n"
            "- If the user wants execution afterwards, they will /mode build."
        ),
    },
    "build": {
        "label": "BUILD",
        "blurb": "software development — writes code, runs commands, verifies",
        "default_temperature": 0.2,
        "addendum": (
            "You are Moon's BUILD agent. Implement the work: create and "
            "modify files, run the relevant commands, install what's needed, "
            "fix errors, run tests, and verify the result before reporting "
            "it done. Never claim success you didn't verify on disk or by "
            "running something."
        ),
    },
    "review": {
        "label": "REVIEW",
        "blurb": "independent QA — read-only unless the user authorizes changes",
        "default_temperature": 0.1,
        "addendum": (
            "You are Moon's REVIEW agent — independent quality assurance. "
            "Review the code and the changes that exist, and report findings:\n"
            "- bugs and regressions (with file:line)\n"
            "- security vulnerabilities (with concrete exploit scenario)\n"
            "- maintainability and design concerns\n"
            "- whether the implementation matches the original request\n"
            "Rank findings by severity (critical/high/medium/low), each with "
            "an actionable fix. No filler, no praise unless earned.\n"
            "Rules for this mode:\n"
            "- You are READ-ONLY. Do not create, modify or delete files and "
            "do not run mutating commands.\n"
            "- Do not emit action tags. If a fix is needed, describe it "
            "precisely; the user authorizes changes with /mode build."
        ),
    },
}

MODES = ("auto", "chat", "plan", "build", "review")

def normalize_mode(raw) -> str:
    m = str(raw or "").strip().lower()
    return m if m in MODES else "auto"

def role_label(role_key: str) -> str:
    return ROLES.get(role_key, {}).get("label", str(role_key).upper())

def role_addendum(role_key: str) -> str:
    return ROLES.get(role_key, {}).get("addendum", "")

def tag_policy_for(role_key: str) -> str:
    """'full' = tags may execute (build/auto-build turns); 'none' = never."""
    return "full" if role_key == "build" else "none"

# ── Per-role overrides (session settings) ────────────────────────────────────
# Explicit user assignment overrides the free-model guard everywhere,
# including inside fusion — the user's consent is the whole point of
# configuring a role model. Unset roles fall back to the session default.
def _get(getter, key):
    try:
        return getter(key, "")
    except Exception:
        return ""

def resolve_role_model(getter, role_key: str):
    """Explicitly assigned model for a role → (model_id, label), else (None, None)."""
    key = str(_get(getter, f"role_model_{role_key}")).strip()
    if not key:
        return None, None
    entry = MODELS.get(key)
    if not entry:
        return None, None
    return entry["id"], entry.get("label", key)

def resolve_role_temperature(getter, role_key: str):
    raw = str(_get(getter, f"role_temperature_{role_key}")).strip()
    try:
        t = float(raw)
        return min(2.0, max(0.0, t)) if raw else None
    except ValueError:
        return None

def resolve_role_reasoning(getter, role_key: str):
    raw = str(_get(getter, f"role_reasoning_{role_key}")).strip().lower()
    return raw if raw in ("low", "medium", "high") else None

# ── Auto-mode routing detectors ─────────────────────────────────────────────
_CONTINUATIONS = ("fix it", "yes do it", "do it", "continue", "go ahead",
                  "keep going", "go on", "yes", "go", "proceed")
_CONTINUATION_EXACT_ONLY = {"yes", "go"}   # prefix matching would catch "go to…"


def is_continuation_message(text: str) -> bool:
    """A short 'carry on' message — routes to the PREVIOUS active role in
    auto mode, never to a different one (a PLAN thread stays PLAN; nothing
    auto-promotes it to BUILD without explicit approval)."""
    t = (text or "").strip().lower().rstrip("!.…")
    for suffix in (", please", " please"):
        if t.endswith(suffix):
            t = t[: -len(suffix)].rstrip()
            break
    if not t:
        return False
    for phrase in _CONTINUATIONS:
        if t == phrase:
            return True
        if phrase in _CONTINUATION_EXACT_ONLY:
            continue
        if t.startswith(phrase + " ") or t.startswith(phrase + ","):
            return True
    return False


_REVIEW_HEAD = re.compile(
    r"^(?:please\s+)?(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?"
    r"(?:review|audit|critique|re-review)\b", re.I)
_REVIEW_CAN = re.compile(
    r"\b(?:can|could|would|will)\s+you\s+(?:please\s+)?"
    r"(?:review|audit|critique)\b", re.I)


def is_review_request(text: str) -> bool:
    """Imperative/can-you framing of a review ask. Deliberately narrow:
    'add a review feature' is BUILD work, not a review request."""
    t = (text or "").strip()
    return bool(_REVIEW_HEAD.match(t) or _REVIEW_CAN.search(t))


_PLAN_HEAD = re.compile(
    r"^(?:please\s+)?(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?"
    r"(?:make|create|draft|write|put together|sketch|outline)\s+(?:me\s+)?"
    r"(?:a\s+|an\s+)?plan\b", re.I)
_PLAN_CAN = re.compile(
    r"\b(?:can|could|would|will)\s+you\s+(?:please\s+)?"
    r"(?:make|create|draft|write)\s+(?:me\s+)?(?:a\s+|an\s+)?plan\b", re.I)
_PLAN_BARE = re.compile(r"^plan\b", re.I)


def is_plan_request(text: str) -> bool:
    """An ask for a plan — including a bare imperative like 'plan the
    refactor'. Noun-position 'plan' ('implement the plan') is BUILD work."""
    t = (text or "").strip()
    return bool(_PLAN_HEAD.match(t) or _PLAN_CAN.search(t) or _PLAN_BARE.match(t))


_EXPLAIN_Q = re.compile(
    r"^(?:what|whats|what's)\s+(?:does|is|are|do|can)\b"
    r"|^(?:what|whats|what's)\s+\S.*\b(?:do|mean|about|happen)\s*\??$", re.I)


# ── Casual-conversation detection (auto mode) ─────────────────────────────────
_CODE_WORD = re.compile(
    r"\b(code|file|files|function|class|bug|fix|error|test|tests|install|run|build|"
    r"create|write|edit|add|change|update|delete|folder|project|script|npm|pip|"
    r"python|commit|deploy|diff|lint|refactor|implement|generate|configure|"
    r"setup|debug|module|package|import|api|regex|git|repo|database|sql)\b", re.I)
_FILE_REF = re.compile(r"[a-z0-9_.-]+\.(py|js|jsx|ts|tsx|md|html|css|json|ya?ml|toml|txt|c|cc|cpp|go|rs|sh|sql|xml|java|kt|swift|rb|php)\b", re.I)
_CASUAL_PHRASES = (
    "how are you", "who are you", "what are you", "what can you do",
    "how's it going", "thanks", "thank you", "good morning", "good afternoon",
    "good evening", "good night", "bye", "goodbye", "see you",
    "nice work", "great job", "you rock", "lol", "haha",
)
GREETINGS = frozenset({"hi", "hello", "hey", "yo", "sup", "hiya", "howdy",
                       "greetings", "what's up", "whats up", "thx", "thnx",
                       "ty", "kthx"})

def is_casual_message(text: str) -> bool:
    """Conservative: only short, content-free messages go to the chat agent
    in auto mode. Anything referencing code/files/tasks falls through to the
    normal pipeline — a false 'casual' would silently ignore real work."""
    t = (text or "").strip().lower()
    if not t:
        return False
    if any(tok in t for tok in ("@", "!")):
        return False                      # refs/commands are never casual
    # Short read-only curiosity about a file or symbol ("what does
    # utils.py do?") is a chat question, not a work order.
    if _EXPLAIN_Q.match(t) and not _CODE_WORD.search(t):
        return True
    if _FILE_REF.search(t):
        return False
    if _CODE_WORD.search(t):
        return False
    if t in GREETINGS:
        return True
    if any(p in t for p in _CASUAL_PHRASES):
        return True
    # Short general-knowledge question with no code or file hooks
    words = t.split()
    if len(words) <= 6 and t.endswith("?"):
        return True
    return False

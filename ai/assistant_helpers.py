"""General assistant text helpers."""
from __future__ import annotations
import os
import re


def estimate_tokens(text: str) -> int:
    """Rough token estimate (chars/4) — good enough for thresholds."""
    return max(1, len(text or "") // 4)


_WRITE_TAG_RE = re.compile(
    r'(<write_file\s+path=["\']([^"\']+)["\']>)(.*?)(</write_file>)', re.DOTALL
)


_DIFF_FENCE_RE = re.compile(r'```diff\n.*?```', re.DOTALL)


_CODE_FENCE_RE = re.compile(r'```(\w+)?\n(.*?)```', re.DOTALL)


def compact_for_history(text: str) -> str:
    """Keep a model reply's decisions, omit its bulky code payloads.

    The history only needs to tell the model which files it touched and
    what it planned — the actual file contents are already on disk and
    get re-read into context when relevant.
    """
    def _write(m: re.Match) -> str:
        lines = len(m.group(3).lstrip("\n").splitlines())
        return f'[wrote {m.group(2)} ({lines} lines)]'

    def _diff(m: re.Match) -> str:
        head = re.search(r'---\s+a/([^\n]+)', m.group(0))
        return f'[patched {head.group(1).strip()}]' if head else '[patched file]'

    text = _WRITE_TAG_RE.sub(_write, text)
    text = _DIFF_FENCE_RE.sub(_diff, text)

    def _fence(m: re.Match) -> str:
        lang = m.group(1) or ""
        if lang == "diff":
            return m.group(0)  # already summarized by _DIFF_FENCE_RE
        lines = len(m.group(2).splitlines())
        return f'```{lang}\n[code omitted: {lines} lines]\n```'

    return _CODE_FENCE_RE.sub(_fence, text)


ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')


def plain(text: str) -> str:
    """Terminal colour codes removed (safe to put back into a prompt)."""
    return ANSI_RE.sub("", text or "").strip()


_WORK = re.compile(
    r"\b(make|create|write|build|add|fix|edit|update|change|modify|delete|remove|"
    r"run|install|implement|generate|refactor|patch|rename|tests?|testing|pytest|"
    r"debug|analy[sz]e|review|audit|inspect|check|explain|code|files?|folder|"
    r"project|script|app|game|bugs?|errors?|crash(?:ed|es)?|failing|broken)\b"
    r"|\b(?:not|doesn'?t|didn'?t|isn'?t|won'?t)(?: it| this| that)? work|@|\w\.(?:py|js|ts|html|css|json|md|sh)\b",
    re.I)


def detect_intent(text: str) -> str:
    t = text.lower()
    if not _WORK.search(t): return "chat"
    # Debug intent: triggered by "why", "broken", "not working", "error"
    if any(w in t for w in ("why","broken","not working","not work","doesn't work",
                             "doesnt work","error","failing","crash","crashed",
                             "wrong output","unexpected")): return "debug"
    if re.search(r"\b(tests?|testing|pytest|unittest|assertion|specs?)\b", t): return "test"
    if any(w in t for w in ("analyse","analyze","review","audit","inspect","look at",
                             "what's wrong","whats wrong","find bugs","find issues",
                             "any issues","any bugs","any errors","check for bugs",
                             "check the","search for bugs","scan for")): return "analyse"
    if any(w in t for w in ("fix","bug","edit","update","modify","refactor","patch","change")): return "patch"
    if any(w in t for w in ("explain","what is","how does","describe","tell me","what does")): return "explain"
    return "generate"


def extract_path(text: str) -> str | None:
    # 1. Explicit absolute path
    m = re.search(r'(/(?:sdcard|storage|data|home|mnt)[^\s,\'"]*)', text)
    if m: return m.group(1).rstrip(".,")
    # 2. ~ path
    m = re.search(r'(~/[^\s,\'"]+)', text)
    if m: return os.path.expanduser(m.group(1).rstrip(".,"))
    # 3. "folder X in/inside sdcard"
    m = re.search(r'(?:folder|dir|directory|project)\s+["\']?(\w[\w.-]*)["\']?\s+(?:in|on|inside|at|from)\s+sdcard', text, re.IGNORECASE)
    if m: return f"/sdcard/{m.group(1)}"
    # 4. "X folder in sdcard"
    m = re.search(r'["\']?(\w[\w.-]*)["\']?\s+(?:folder|dir|directory|project)\s+(?:in|on|inside|at|from)\s+sdcard', text, re.IGNORECASE)
    if m: return f"/sdcard/{m.group(1)}"
    # 5. "in sdcard/X"
    m = re.search(r'(?:in|inside|on|at|from)\s+sdcard/(\w[\w.-/]*)', text, re.IGNORECASE)
    if m: return f"/sdcard/{m.group(1).rstrip('/')}"
    # 6. "the X folder" — check sdcard
    m = re.search(r'(?:the\s+)?["\']?(\w[\w.-]*)["\']?\s+(?:folder|dir|project|directory|repo)', text, re.IGNORECASE)
    if m:
        candidate = f"/sdcard/{m.group(1)}"
        if os.path.exists(candidate): return candidate
    # 7. Bare word that exists on sdcard/home
    words = re.findall(r'\b([a-zA-Z][\w.-]{2,})\b', text)
    skip  = {"analyse","analyze","folder","sdcard","inside","check","bugs","files",
              "code","review","find","search","look","the","and","for","bug","patch",
              "fix","each","file","fule","moon","termux","project","please","just"}
    for w in words:
        if w.lower() in skip: continue
        for base in ("/sdcard", os.path.expanduser("~"), "/storage/emulated/0"):
            p = os.path.join(base, w)
            if os.path.isdir(p): return p
    return None

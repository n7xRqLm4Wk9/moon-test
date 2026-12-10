"""Tolerant parser for model replies that contain file writes.

The old parser accepted only `<write_file path="...">...</write_file>` with
quoted paths and exact closing tags. Anything else fell through to an
anonymous `output_N` saver, which is how a chat reply turned into 19 stray
fragments instead of index.html. This module recognises the shapes models
actually emit and returns named writes only — no anonymous files, ever.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

TAG_RE = re.compile(
    r'<\s*write_file\b(?P<attrs>[^>]*)>\s*(?P<body>.*?)'
    r'(?:(?P<close></\s*write[ _]?file\w*\s*>)|(?=<\s*write_file\b)|\Z)',
    re.IGNORECASE | re.DOTALL,
)
FENCE_RE = re.compile(r'```(?P<info>[^\n`]*)\n(?P<body>.*?)(?P<close>```|\Z)', re.DOTALL)
LABELED_FENCE_RE = re.compile(
    r'^(?P<label>[^\n]*)\n```(?P<info>[^\n`]*)\n(?P<body>.*?)(?P<close>```|\Z)',
    re.MULTILINE | re.DOTALL,
)
ATTR_RE = re.compile(
    r'(?P<key>[\w:-]+)\s*=\s*(?:"(?P<q1>[^"]*)"|\'(?P<q2>[^\']*)\'|(?P<bare>[^\s>]+))'
)
PATH_ALIASES = frozenset({"path", "file", "filename", "name", "src", "to", "target", "title"})
LABEL_RE = re.compile(
    r'^\s*(?:\*\*(?P<star>[^*\n]+)\*\*|file\s*:\s*(?P<file>[^\n]+)|'
    r'(?:#|//)\s*(?P<hash>[^\n]+))\s*$', re.IGNORECASE)
CODE_LINE_RE = re.compile(
    r'^(?:(?:def|class|async\s+def|import|from|function|const|let|var|export|'
    r'public|private|static|fn|func|package|using|include|return|if|for|while|'
    r'else|elif|try|except|finally|with|raise|pass|break|continue|yield|await)\b|'
    r'</?[A-Za-z][^>]*>|[\w-]+\s*:|[{}()\[\]]\s*;?\s*$|@\w+|#include\b)'
)


@dataclass
class WriteSpec:
    path: str
    content: str
    complete: bool = True
    source: str = "tag"          # tag | named-block


def _attrs(raw: str) -> dict:
    out = {}
    for m in ATTR_RE.finditer(raw or ""):
        key = m.group("key").lower()
        value = m.group("q1") or m.group("q2") or m.group("bare") or ""
        out[key] = value.strip()
    return out


def _path_from_attrs(attrs: dict) -> str:
    for key in PATH_ALIASES:
        if attrs.get(key):
            return attrs[key].strip().strip('"\'')
    return ""


def _strip_fence(content: str) -> str:
    """Remove a markdown wrapper without changing the file bytes inside."""
    if not content.startswith("```"):
        return content
    lines = content.splitlines(keepends=True)
    if lines and lines[0].lstrip().startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "".join(lines)


def _name_from_info(info: str) -> str:
    attrs = _attrs(info)
    path = _path_from_attrs(attrs)
    if path:
        return path
    parts = info.strip().split()
    for part in parts:
        if "." in part and not part.startswith(("-", "=")):
            return part.strip('"\'')
    return ""


def _name_from_label(label: str) -> str:
    m = LABEL_RE.match(label)
    if not m:
        return ""
    name = m.group("star") or m.group("file") or m.group("hash") or ""
    name = name.strip()
    # "# main.py" is a filename; "# a heading" is not.
    if " " in name and not re.search(r'\.\w{1,10}$', name):
        return ""
    return name if re.search(r'\.\w{1,10}$', name) else ""


def _looks_whole_file(path: str, content: str,
                      existing_content: Callable[[str], str | None]) -> bool:
    """Named blocks replace an existing file only if they look complete."""
    old = existing_content(path)
    if not old:
        return True
    old_lines = [l for l in old.splitlines() if l.strip()]
    new_lines = [l for l in content.splitlines() if l.strip()]
    if not old_lines or not new_lines:
        return False
    return (len(new_lines) >= len(old_lines) * 0.7
            and new_lines[0].strip() == old_lines[0].strip())


def parse_writes(reply: str,
                 existing_content: Callable[[str], str | None] | None = None
                 ) -> tuple[list[WriteSpec], str, bool]:
    """Return (named writes, prose left over, has an unclosed write_file tag)."""
    existing_content = existing_content or (lambda path: None)
    writes: list[WriteSpec] = []
    spans: list[tuple[int, int]] = []

    for m in TAG_RE.finditer(reply or ""):
        attrs = _attrs(m.group("attrs"))
        path = _path_from_attrs(attrs)
        if not path:
            continue                              # don't invent a filename
        body = m.group("body")
        if body.startswith("\n"):
            body = body[1:]
        writes.append(WriteSpec(path, _strip_fence(body),
                                complete=bool(m.group("close")), source="tag"))
        spans.append(m.span())

    # Fenced code blocks with an explicit filename: **main.py** above the
    # fence, ```python title="main.py", ```python main.py, or a first line
    # like "# main.py" inside the block.
    candidates = []
    for m in LABELED_FENCE_RE.finditer(reply or ""):
        name = _name_from_label(m.group("label").strip()) or _name_from_info(m.group("info").strip())
        candidates.append((m, name, m.group("body")))
    for m in FENCE_RE.finditer(reply or ""):
        if any(m.start() >= c.start() and m.end() <= c.end() for c, _, _ in candidates):
            continue
        info = m.group("info").strip()
        body = m.group("body")
        name = _name_from_info(info)
        if not name:
            first, _, rest = body.partition("\n")
            name = _name_from_label(first.strip())
            if name:
                body = rest
        candidates.append((m, name, body))
    for m, name, body in candidates:
        if not name or any(m.start() >= s and m.end() <= e for s, e in spans):
            continue
        if not _looks_whole_file(name, body, existing_content):
            continue
        writes.append(WriteSpec(name, body, complete=bool(m.group("close")),
                                source="named-block"))
        spans.append(m.span())

    leftover = reply or ""
    for start, end in reversed(spans):
        leftover = leftover[:start] + leftover[end:]
    leftover = re.sub(r'^\s*```[^\n]*\n?|\n?```\s*$', '', leftover.strip(), flags=re.M)
    unclosed = any(not w.complete and w.source == "tag" for w in writes)
    return writes, leftover.strip(), unclosed


def count_code_lines(text: str) -> int:
    """How many lines look like code (used to refuse 'saved only in chat')."""
    n = 0
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(r"^[-*]\s", stripped):
            continue
        if CODE_LINE_RE.match(stripped) or line.startswith((" ", "\t")):
            n += 1
    return n

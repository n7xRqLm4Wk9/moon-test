"""Static cross-file consistency checks for files written in one run.

File-by-file generators (Fusion included) produce projects whose files
disagree with each other: an index.html that loads script.js when the JS
was actually written to game.js, a getElementById('restart-btn') for an
element the HTML gives id="restart", CSS rules for a .scoreboard that no
element carries. This module finds those disagreements with plain static
analysis — no network, no execution — so a targeted repair pass can fix
them before REVIEW signs off.

Only web files are analysed, keyed by extension (.html/.htm, .js/.mjs,
.css). `check_files()` takes {relpath: content} plus an optional `exists`
callable for files that were not written this run (they may exist on disk
from an earlier run). It never raises: anything unparseable yields no
issues. Issues are plain dicts: {"kind", "file", "ref", "detail"}.

`splice_writes()` grafts repaired file contents back into a combined
tag-grammar reply, replacing the write_file blocks for those paths in
place and appending any paths the reply never carried.
"""
from __future__ import annotations

import os
import re

_HTML_EXT = {".html", ".htm"}
_CSS_EXT = {".css"}
_JS_EXT = {".js", ".mjs", ".cjs"}

# <script ... src="X">, <link ... href="X">, <img ... src="X">
_REF_RE = re.compile(
    r'<\s*(?:script|link|img)\b[^>]*?\b(?:src|href)\s*=\s*["\']([^"\']+)["\']',
    re.IGNORECASE)
_ID_DEF_RE = re.compile(r'\bid\s*=\s*["\']([\w-]+)["\']', re.IGNORECASE)
_CLASS_DEF_RE = re.compile(r'\bclass\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)
_GET_EL_RE = re.compile(r'getElementById\(\s*["\']([\w-]+)["\']')
_QS_ID_RE = re.compile(r'querySelector(?:All)?\(\s*["\']#([\w-]+)')
_QS_CLASS_RE = re.compile(r'querySelector(?:All)?\(\s*["\']\.([\w-]+)')
_CLASSLIST_RE = re.compile(r'classList\.(?:add|toggle|remove)\(\s*["\']([\w -]+)')
_JS_ID_ASSIGN_RE = re.compile(r'\.id\s*=\s*["\']([\w-]+)["\']')
_INLINE_SCRIPT_RE = re.compile(r'<script\b[^>]*>(.*?)</script>',
                               re.IGNORECASE | re.DOTALL)
# selector block (anything not containing braces or @ before an opening brace)
_SELECTOR_BLOCK_RE = re.compile(r'([^{}@][^{}]*)\{')
_CSS_HOOK_RE = re.compile(r'([.#])([A-Za-z_][\w-]*)')
_SKIP_PREFIXES = ("http://", "https://", "//", "data:", "mailto:",
                  "javascript:", "tel:", "#")

_TAG_SPAN_RE = re.compile(
    r'<\s*write_file\b[^>]*>.*?(?:</\s*write[ _]?file\w*\s*>|(?=<\s*write_file\b)|\Z)',
    re.IGNORECASE | re.DOTALL)
_PATH_ATTR_RE = re.compile(
    r'(?:path|file|filename|name|src|to|target|title)\s*=\s*'
    r'(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))',
    re.IGNORECASE)


def _ext(path: str) -> str:
    return os.path.splitext(path.replace("\\", "/"))[1].lower()


def _norm(path: str) -> str:
    norm = os.path.normpath(path.replace("\\", "/")).replace("\\", "/")
    return norm[2:] if norm.startswith("./") else norm


def _norm_ref(base_dir: str, ref: str) -> str | None:
    ref = ref.split("#")[0].split("?")[0].strip()
    if not ref or ref.startswith(_SKIP_PREFIXES) or ref.startswith("/"):
        return None
    joined = _norm(os.path.join(base_dir, ref))
    if joined.startswith(".."):
        return None
    return joined


def _defined_hooks(html_files, js_files):
    ids, classes = set(), set()
    for content in html_files.values():
        ids |= set(_ID_DEF_RE.findall(content))
        for m in _CLASS_DEF_RE.finditer(content):
            classes |= set(m.group(1).split())
    for content in js_files.values():
        ids |= set(_JS_ID_ASSIGN_RE.findall(content))
        for m in _CLASSLIST_RE.finditer(content):
            classes |= set(m.group(1).split())
    return ids, classes


def check_files(files, exists=None):
    """Return a stable-sorted list of consistency issues in `files`.

    files: {relpath: content}. exists: optional callable(relpath) -> bool
    for referenced files that were not written this run.
    """
    issues = []
    norm_files = {}
    for path, content in (files or {}).items():
        if isinstance(content, str):
            norm_files[_norm(path)] = content
    html_files = {p: c for p, c in norm_files.items() if _ext(p) in _HTML_EXT}
    css_files = {p: c for p, c in norm_files.items() if _ext(p) in _CSS_EXT}
    js_files = {p: c for p, c in norm_files.items() if _ext(p) in _JS_EXT}

    # Inline <script> blocks in HTML are JS too.
    js_scan = dict(js_files)
    for path, content in html_files.items():
        inline = " ".join(_INLINE_SCRIPT_RE.findall(content))
        if inline.strip():
            js_scan[path] = inline

    # 1) <script src> / <link href> / <img src> must resolve.
    for path, content in html_files.items():
        base = os.path.dirname(path)
        for m in _REF_RE.finditer(content):
            ref = _norm_ref(base, m.group(1))
            if not ref:
                continue
            if ref in norm_files:
                continue
            if exists and exists(ref):
                continue
            issues.append({
                "kind": "file_ref", "file": path, "ref": ref,
                "detail": f"{path}: references '{m.group(1)}' but '{ref}' is not "
                          f"written this run nor present on disk",
            })

    ids, classes = _defined_hooks(html_files, js_files)

    # 2) getElementById / querySelector('#id'|'.class') must match the DOM.
    if html_files:
        for path, content in js_scan.items():
            for m in _GET_EL_RE.finditer(content):
                if m.group(1) not in ids:
                    issues.append({
                        "kind": "id_ref", "file": path, "ref": m.group(1),
                        "detail": f"{path}: getElementById('{m.group(1)}') but no "
                                  f"HTML element defines id=\"{m.group(1)}\"",
                    })
            for m in _QS_ID_RE.finditer(content):
                if m.group(1) not in ids:
                    issues.append({
                        "kind": "id_ref", "file": path, "ref": m.group(1),
                        "detail": f"{path}: querySelector('#{m.group(1)}') but no "
                                  f"HTML element defines id=\"{m.group(1)}\"",
                    })
            for m in _QS_CLASS_RE.finditer(content):
                if m.group(1) not in classes:
                    issues.append({
                        "kind": "class_ref", "file": path, "ref": m.group(1),
                        "detail": f"{path}: querySelector('.{m.group(1)}') but no "
                                  f"HTML element carries class=\"{m.group(1)}\"",
                    })

        # 3) CSS hooks (.class / #id) must be used by the HTML.
        for path, content in css_files.items():
            for sm in _SELECTOR_BLOCK_RE.finditer(content):
                for hm in _CSS_HOOK_RE.finditer(sm.group(1)):
                    name = hm.group(2)
                    if hm.group(1) == "#":
                        if name not in ids:
                            issues.append({
                                "kind": "css_id", "file": path, "ref": name,
                                "detail": f"{path}: styles #{name} but no HTML "
                                          f"element defines that id",
                            })
                    else:
                        if name not in classes:
                            issues.append({
                                "kind": "css_class", "file": path, "ref": name,
                                "detail": f"{path}: styles .{name} but no HTML "
                                          f"element carries that class",
                            })

    seen, out = set(), []
    for issue in issues:
        key = (issue["kind"], issue["file"], issue["ref"])
        if key not in seen:
            seen.add(key)
            out.append(issue)
    out.sort(key=lambda i: (i["file"], i["kind"], i["ref"]))
    return out


def splice_writes(combined: str, repaired: dict) -> str:
    """Graft repaired {relpath: content} back into a combined reply.

    Each existing <write_file> block for a repaired path is replaced in
    place; repaired paths with no block in the reply are appended.
    """
    if not repaired or not combined:
        return combined
    norm_map = {}
    for path, content in repaired.items():
        norm_map.setdefault(_norm(path), (path, content))

    out, last, used = [], 0, set()
    for m in _TAG_SPAN_RE.finditer(combined):
        pm = _PATH_ATTR_RE.search(m.group(0))
        if not pm:
            continue
        path = next((g for g in pm.groups() if g), "").strip().strip("\"'")
        key = _norm(path)
        if key not in norm_map:
            continue
        orig, content = norm_map[key]
        out.append(combined[last:m.start()])
        out.append(f'<write_file path="{orig}">\n{content}</write_file>')
        last = m.end()
        used.add(key)
    out.append(combined[last:])
    for key, (orig, content) in norm_map.items():
        if key not in used:
            out.append(f'\n<write_file path="{orig}">\n{content}</write_file>')
    return "".join(out)

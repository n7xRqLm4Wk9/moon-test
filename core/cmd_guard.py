"""
cmd_guard — static pre-flight check for shell commands the *model* proposes.

Why this exists
---------------
The old check was a substring denylist ("is '/etc' anywhere in the text?"),
which both missed real bypasses (any command that merely *mentioned* the
workspace skipped the path check entirely) and blocked harmless commands
(`2>/dev/null`, `echo "wait..."`, `rm -rf /sdcard/x`).

This module tokenises the command the way a shell would, resolves every
path-like word to a real path (expanding ~, $HOME, globs, braces, '..' and
symlinks) and asks the caller whether that path is allowed.

What it is — and is not
-----------------------
It is a best-effort guard against *accidents and obvious obfuscation*. It is
NOT a sandbox. Anything that runs code it cannot read — `python script.py`,
`./build.sh`, `python -c "...computed paths..."` — can still reach whatever
the Termux app itself can reach. If you need real containment, run Moon inside
proot/a container or keep `high` mode (every command needs a human 'y').

Strict mode (security modes medium/high) additionally refuses constructs whose
result cannot be known before running: command/process substitution,
${...} parameter tricks, ANSI-C quoting, `eval`, and shells/interpreters that
read their program from stdin.
"""
from __future__ import annotations

import glob
import itertools
import os
import posixpath
import re
import shlex
from dataclasses import dataclass
from typing import Callable

# Harmless device files that are always fine to reference (e.g. `2>/dev/null`).
SAFE_DEVICE_FILES = frozenset({
    "/dev/null", "/dev/zero", "/dev/urandom", "/dev/random",
    "/dev/stdin", "/dev/stdout", "/dev/stderr",
})

_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash"})

# interpreter -> regex for the flag(s) that introduce an inline code string
_INLINE_FLAG = {
    "python": re.compile(r"-[A-Za-z]*c"),
    "node":   re.compile(r"-e|-p|--eval|--print"),
    "perl":   re.compile(r"-[A-Za-z]*[eE]"),
    "ruby":   re.compile(r"-[A-Za-z]*e"),
    "php":    re.compile(r"-r"),
    "lua":    re.compile(r"-e"),
}
_SHELL_C = re.compile(r"-[A-Za-z]*c[A-Za-z]*")
_INFO_FLAGS = frozenset({"--version", "-V", "-v", "--help", "-h"})

# Words that run another command: `env FOO=1 sh`, `xargs bash`, `nohup python`...
_WRAPPERS = frozenset({
    "env", "command", "exec", "nohup", "time", "sudo", "doas", "xargs",
    "timeout", "nice", "setsid", "stdbuf", "busybox", "builtin", "ionice",
})
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})

# Tools whose first operand is a script/pattern ('/pattern/d'), not a file.
_SCRIPT_TOOLS = frozenset({"sed", "awk", "gawk", "mawk", "grep", "egrep", "fgrep", "rg", "ag"})
_SCRIPT_OPT = re.compile(r"-[A-Za-z]*e|--expression|--regexp")
_SED_FILE_CMD = re.compile(r"(?:^|[\s;{}])[wWrR][ \t]*(~?/[^\s;}]+)")   # sed 'w /path'
_SED_EXEC = re.compile(r"(?:^|[;{}\n])\s*e\s+(.+)$", re.M)               # sed 'e cmd'  (GNU)
_AWK_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')                       # awk "..." literals

_ASSIGN = re.compile(r"[A-Za-z_]\w*=")
_PUNCT = ";<>|&()\n"
_VAR = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
_BAD_BRACE = re.compile(r"\$\{(?!\w+\})")
_EXPANSION = re.compile(r"\$\(|`|\$\{(?!\w+\})")
_GLOB_CHARS = re.compile(r"[*?\[]")
_BRACE = re.compile(r"\{([^{}]*,[^{}]*)\}")
# an absolute/home path embedded in a code string, e.g. open('/etc/passwd')
_EMBEDDED = re.compile(r"(?<![\w:./~$@-])(~?/[^\s'\"`;|&<>()=,{}\\]+)")


@dataclass
class _Ctx:
    workspace: str
    strict: bool
    path_ok: Callable[[str], bool]
    vars: dict


# ── 1. quote-aware pre-pass ───────────────────────────────────────────────────
def _preprocess(cmd: str) -> tuple[str, str | None, str | None]:
    """
    One pass over the raw text that
      * drops here-doc bodies (they are data, not commands),
      * joins backslash-newline continuations and drops comments,
      * notes dynamic constructs that appear where the shell would expand them
        (outside single quotes).

    Returns (text, dynamic_reason, always_reason). `dynamic_reason` is only a
    problem in strict mode; `always_reason` (ANSI-C quoting) is a problem in
    every mode because it hides paths from inspection.
    """
    out: list[str] = []
    dynamic: str | None = None
    always: str | None = None
    pending: list[tuple[str, bool, bool]] = []   # (delimiter, strip_tabs, expands)
    i, n, q = 0, len(cmd), None

    def note(reason: str) -> None:
        nonlocal dynamic
        if dynamic is None:
            dynamic = reason

    while i < n:
        c = cmd[i]
        nxt = cmd[i + 1] if i + 1 < n else ""

        if q == "'":
            out.append(c)
            if c == "'":
                q = None
            i += 1
            continue

        # backslash: escapes the next char; backslash-newline is a continuation
        if c == "\\":
            if nxt == "\n":
                i += 2
                continue
            out.append(c + nxt)
            i += 2
            continue

        if c == "`":
            note("backtick command substitution")
        elif c == "$":
            if nxt == "(":
                note("command substitution $(...)")
            elif nxt == "{" and _BAD_BRACE.match(cmd, i):
                note("${...} parameter expansion")
            elif nxt == "[":
                note("arithmetic expansion $[...]")
            elif nxt == "'" and q is None:
                always = always or "ANSI-C quoting $'...'"

        if q == '"':
            out.append(c)
            if c == '"':
                q = None
            i += 1
            continue

        # ── unquoted from here on ──
        if c in "'\"":
            q = c
            out.append(c)
            i += 1
            continue

        if c in "<>" and nxt == "(":
            note("process substitution")

        if c == "#" and (i == 0 or cmd[i - 1] in " \t\n;|&()"):
            while i < n and cmd[i] != "\n":      # comment: inert, drop it
                i += 1
            continue

        if c == "<" and nxt == "<" and (i + 2 >= n or cmd[i + 2] != "<") \
                and (i == 0 or cmd[i - 1] != "<"):
            m = re.compile(
                r"<<(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|(\\?)([^\s;|&<>()'\"]+))"
            ).match(cmd, i)
            if m:
                delim = m.group(2) if m.group(2) is not None else \
                        m.group(3) if m.group(3) is not None else m.group(5)
                quoted = m.group(2) is not None or m.group(3) is not None or bool(m.group(4))
                pending.append((delim, m.group(1) == "-", not quoted))
                out.append(m.group(0))
                i = m.end()
                continue

        if c == "\n" and pending:
            out.append("\n")
            i += 1
            for delim, strip_tabs, expands in pending:
                body: list[str] = []
                while i < n:
                    j = cmd.find("\n", i)
                    line = cmd[i:] if j == -1 else cmd[i:j]
                    i = n if j == -1 else j + 1
                    if (line.lstrip("\t") if strip_tabs else line) == delim:
                        break
                    body.append(line)
                if expands and _EXPANSION.search("\n".join(body)):
                    note("expansion inside an unquoted here-doc")
            pending = []
            continue

        out.append(c)
        i += 1

    return "".join(out), dynamic, always


# ── 2. tokenising ─────────────────────────────────────────────────────────────
def _tokenize(text: str) -> list[str]:
    lex = shlex.shlex(text, posix=True, punctuation_chars=_PUNCT)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""            # '#' mid-word is NOT a comment in a real shell
    return list(lex)


def _is_punct(tok: str) -> bool:
    return bool(tok) and all(ch in _PUNCT for ch in tok)


def _is_split(tok: str) -> bool:
    """Does this operator token end the current command?"""
    return _is_punct(tok) and (any(ch in ";|\n()" for ch in tok) or tok in ("&", "&&"))


def _is_redirect(tok: str) -> bool:
    return _is_punct(tok) and ("<" in tok or ">" in tok) and not _is_split(tok)


def _segments(tokens: list[str]) -> list[list[str]]:
    segs: list[list[str]] = [[]]
    for t in tokens:
        if _is_split(t):
            segs.append([])
        else:
            segs[-1].append(t)
    return [s for s in segs if s]


def _operands(args: list[str]) -> list[str]:
    """Positional arguments: not options, not redirect targets, not fd numbers."""
    out: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if _is_redirect(a):
            i += 2
            continue
        if a.isdigit() and i + 1 < len(args) and _is_redirect(args[i + 1]):
            i += 1
            continue
        if not a.startswith("-"):
            out.append(a)
        i += 1
    return out


def _norm(word: str) -> str:
    """'/usr/bin/python3.12' -> 'python'; 'bash' -> 'bash'."""
    return re.sub(r"[\d.]+$", "", os.path.basename(word))


def _command_positions(seg: list[str]) -> list[int]:
    """Indexes in `seg` where a command word starts (after env assignments and wrappers)."""
    n = len(seg)

    def skip_prefix(i: int) -> int:
        while i < n:
            t = seg[i]
            if _ASSIGN.match(t) and not t.startswith("-"):
                i += 1
            elif os.path.basename(t) in _WRAPPERS:
                i += 1
                while i < n and (seg[i].startswith("-") or seg[i] == "{}"
                                 or re.fullmatch(r"\d+[smhd]?", seg[i]) or _ASSIGN.match(seg[i])):
                    i += 1
            else:
                break
        return i

    pos: list[int] = []
    i = skip_prefix(0)
    if i < n:
        pos.append(i)
    for j, t in enumerate(seg):
        if t in _FIND_EXEC and j + 1 < n:
            k = skip_prefix(j + 1)
            if k < n:
                pos.append(k)
    return pos


def command_names(cmd: str) -> list[str]:
    """Command names a shell would actually run, using the same parser as the guard.

    Used by the remote-command allowlist. Dynamic constructs are reported as
    '<dynamic>' so callers fail closed instead of guessing at hidden commands.
    """
    text, dynamic, always = _preprocess(cmd)
    if always or dynamic:
        return ["<dynamic>"]
    try:
        tokens = _tokenize(text)
    except ValueError:
        return []
    names: list[str] = []
    for seg in _segments(tokens):
        for i in _command_positions(seg):
            names.append(_norm(seg[i]))
    return names


def _script_indexes(seg: list[str], i: int) -> list[int]:
    """Indexes in `seg` of the script/pattern argument of a sed/awk/grep at position i."""
    idx: list[int] = []
    first_operand = None
    k = i + 1
    while k < len(seg):
        a = seg[k]
        if _is_redirect(a):
            k += 2
        elif a.isdigit() and k + 1 < len(seg) and _is_redirect(seg[k + 1]):
            k += 1
        elif a.startswith(("--expression=", "--regexp=")):
            idx.append(k)
            k += 1
        elif _SCRIPT_OPT.fullmatch(a) and k + 1 < len(seg):
            idx.append(k + 1)
            k += 2
        elif a in ("-f", "--file") and k + 1 < len(seg):
            k += 2                                   # script *file*: path-checked as usual
        else:
            if not a.startswith("-") and first_operand is None:
                first_operand = k
            k += 1
    if not idx and first_operand is not None:
        idx.append(first_operand)
    return idx


def _script_skips(seg: list[str]) -> set[int]:
    skips: set[int] = set()
    for i in _command_positions(seg):
        if _norm(seg[i]) in _SCRIPT_TOOLS:
            skips.update(_script_indexes(seg, i))
    return skips


# ── 3. path resolution ────────────────────────────────────────────────────────
def _pathlike(s: str) -> bool:
    return (s.startswith(("~", "/", "$")) or "/" in s or "{" in s
            or s in (".", ".."))


def _expand_vars(s: str, ctx: _Ctx) -> str:
    def sub(m: re.Match) -> str:
        v = ctx.vars.get(m.group(1) or m.group(2))
        return v if v is not None else m.group(0)
    return _VAR.sub(sub, s)


def _braces(s: str, limit: int = 64) -> list[str]:
    """Expand simple comma brace lists: '/{a,b}/x' -> ['/a/x', '/b/x']."""
    results, work = [], [s]
    while work and len(results) < limit:
        cur = work.pop()
        m = _BRACE.search(cur)
        if not m:
            results.append(cur)
            continue
        for opt in m.group(1).split(","):
            work.append(cur[:m.start()] + opt + cur[m.end():])
    return results or [s]


def _abs(path: str, ctx: _Ctx) -> str:
    return path if os.path.isabs(path) else os.path.join(ctx.workspace, path)


def _targets(variant: str, ctx: _Ctx) -> list[str]:
    """The concrete paths a word can touch: itself, or its glob matches + base dir."""
    if not _GLOB_CHARS.search(variant):
        return [variant]
    full = _abs(variant, ctx)
    cut = _GLOB_CHARS.search(full).start()
    base = full[:cut]
    base_dir = base[: base.rfind("/") + 1] or "/"
    matches = list(itertools.islice(glob.iglob(full), 200))
    return [base_dir] + matches


def _check_resolved(target: str, ctx: _Ctx) -> str | None:
    # a literal POSIX device path typed on any platform is device-safe by name
    posix_target = posixpath.normpath(target.replace("\\", "/"))
    if posix_target in SAFE_DEVICE_FILES:
        return None
    p = _abs(target, ctx)
    if os.path.normpath(p) in SAFE_DEVICE_FILES:
        return None
    real = os.path.realpath(p)
    if not ctx.path_ok(real):
        return f"path not allowed here: {real}"
    return None


def _check_candidate(cand: str, ctx: _Ctx) -> str | None:
    if not _pathlike(cand):
        return None
    if ctx.strict and re.match(r"~[^/]", cand):
        return f"can't verify '{cand.split('/')[0]}' (user/special home)"
    s = os.path.expanduser(cand) if cand.startswith("~") else cand
    s = _expand_vars(s, ctx)
    if "$" in s:
        # a bare unknown variable ($f in a loop) can't be resolved and has no '/',
        # but anything path-shaped built from one can't be verified
        return f"path built from an unknown variable: {cand}" if "/" in s else None
    for variant in _braces(s):
        for target in _targets(variant, ctx):
            reason = _check_resolved(target, ctx)
            if reason:
                return reason
    return None


def _token_candidates(tok: str) -> list[str]:
    cands = [tok]
    if tok.startswith("-"):
        if "=" in tok:                                   # --out=/etc/x
            cands.append(tok.split("=", 1)[1])
        m = re.search(r"[/~]", tok)                      # -I/usr/include
        if m:
            cands.append(tok[m.start():])
    elif "=" in tok:                                     # of=/dev/sda  PATH=/a:/b
        cands.extend(tok.split("=", 1)[1].split(":"))
    return cands


# ── 4. the checks ─────────────────────────────────────────────────────────────
def _long_path(p: str) -> str:
    """Expand Windows 8.3 short names to the long form (no-op elsewhere)."""
    if os.name != "nt":
        return p
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(512)
        n = ctypes.windll.kernel32.GetLongPathNameW(p, buf, len(buf))
        if n > len(buf) - 1:
            buf = ctypes.create_unicode_buffer(n + 1)
            n = ctypes.windll.kernel32.GetLongPathNameW(p, buf, len(buf))
        if n:
            return buf.value
    except Exception:
        pass
    return p


def _protected_roots(ctx: _Ctx) -> set[str]:
    home = os.path.realpath(ctx.vars.get("HOME") or os.path.expanduser("~"))
    roots = {"/", home, os.path.dirname(home), "/sdcard", "/storage",
             "/storage/emulated", "/storage/emulated/0", "/data", "/data/data"}
    # On Windows expanduser('~') follows USERPROFILE and ignores $HOME; the
    # environment variable, when set, is still a home-like root worth protecting.
    env_home = os.environ.get("HOME")
    if env_home:
        roots.add(os.path.realpath(env_home))
        roots.add(env_home)
    resolved = set()
    for r in roots:
        for cand in {r, os.path.realpath(r), _long_path(os.path.realpath(r))}:
            resolved.add(os.path.normcase(cand))
    return resolved


def _check_rm(args: list[str], ctx: _Ctx) -> str | None:
    recursive = any(a in ("-r", "-R", "--recursive")
                    or (re.fullmatch(r"-[A-Za-z]+", a) and re.search(r"[rR]", a))
                    for a in args if a.startswith("-"))
    if not recursive:
        return None
    roots = _protected_roots(ctx)
    for a in _operands(args):
        s = _expand_vars(os.path.expanduser(a) if a.startswith("~") else a, ctx)
        if "$" in s:
            continue
        for variant in _braces(s):
            full = os.path.normpath(_abs(variant, ctx))
            probe = full
            if _GLOB_CHARS.search(full):                 # rm -rf ~/*  -> its parent dir
                base = full[:_GLOB_CHARS.search(full).start()]
                probe = os.path.normpath(base[: base.rfind("/") + 1] or "/")
            rp = os.path.realpath(probe)
            candidates = {os.path.normcase(probe), os.path.normcase(rp),
                          os.path.normcase(_long_path(rp))}
            if candidates & roots:
                return f"refusing recursive delete of {probe}"
    return None


def _check_embedded(code: str, pattern: re.Pattern, ctx: _Ctx) -> str | None:
    for m in pattern.finditer(code):
        reason = _check_candidate(m.group(1), ctx)
        if reason:
            return reason
    return None


def _check_segment(seg: list[str], ctx: _Ctx, depth: int) -> str | None:
    for i in _command_positions(seg):
        name = _norm(seg[i])
        args = seg[i + 1:]
        ops = _operands(args)
        info = any(a in _INFO_FLAGS for a in args)

        if name == "rm":
            reason = _check_rm(args, ctx)
            if reason:
                return reason

        if name in ("sed", "awk", "gawk", "mawk"):
            for k in _script_indexes(seg, i):
                script = seg[k]
                if name == "sed":
                    parts = [(script, _SED_FILE_CMD)] + \
                            [(m.group(1), _EMBEDDED) for m in _SED_EXEC.finditer(script)]
                else:   # only inside "string literals": /regex/ addresses are not paths
                    parts = [(m.group(1), _EMBEDDED) for m in _AWK_STRING.finditer(script)]
                for text, pat in parts:
                    reason = _check_embedded(text, pat, ctx)
                    if reason:
                        return reason

        if name in _SHELLS:
            c_idx = next((k for k, a in enumerate(args) if _SHELL_C.fullmatch(a)), None)
            if c_idx is not None:
                if c_idx + 1 >= len(args):
                    return f"{name} -c with no command"
                ok, why = check_command(args[c_idx + 1], ctx.workspace, strict=ctx.strict,
                                        path_ok=ctx.path_ok, depth=depth + 1)
                if not ok:
                    return why
            elif ctx.strict and not ops and not info:
                return f"{name} reads its program from stdin — can't be checked"
        elif name in _INLINE_FLAG:
            pat = _INLINE_FLAG[name]
            c_idx = next((k for k, a in enumerate(args) if pat.fullmatch(a)), None)
            if c_idx is not None:
                code = args[c_idx + 1] if c_idx + 1 < len(args) else ""
                reason = _check_embedded(code, _EMBEDDED, ctx)
                if reason:
                    return reason
            elif ctx.strict and not ops and not info:
                return f"{name} reads its program from stdin — can't be checked"

        if ctx.strict:
            if name == "eval":
                return "eval can't be checked"
            if name in ("cd", "pushd") and (not ops or ops == ["-"]):
                return f"bare '{name}' leaves the workspace"
    return None


def check_command(cmd: str, workspace: str, *, strict: bool,
                  path_ok: Callable[[str], bool], depth: int = 0) -> tuple[bool, str]:
    """
    Decide whether a model-proposed shell command may run.

    workspace  directory the command will run in (relative paths resolve here)
    strict     True for medium/high security (also refuse unverifiable constructs)
    path_ok    callback: given a fully resolved real path, is it allowed?

    Returns (ok, reason). `reason` is empty when ok.
    """
    if depth > 3:
        return False, "shell -c nested too deeply"

    home = os.path.expanduser("~")
    env_vars = {"HOME": home, "PWD": workspace}
    for k in ("PREFIX", "TMPDIR", "EXTERNAL_STORAGE"):
        if os.environ.get(k):
            env_vars[k] = os.environ[k]
    ctx = _Ctx(workspace=os.path.realpath(workspace), strict=strict,
               path_ok=path_ok, vars=env_vars)

    text, dynamic, always = _preprocess(cmd)
    if always:
        return False, always
    if strict and dynamic:
        return False, f"{dynamic} can't be verified in this security mode"

    try:
        tokens = _tokenize(text)
    except ValueError:
        if strict:
            return False, "couldn't parse the command safely (unbalanced quotes?)"
        tokens = text.split()

    for seg in _segments(tokens):
        skips = _script_skips(seg)
        for j, tok in enumerate(seg):
            if j in skips or _is_punct(tok):
                continue
            for cand in _token_candidates(tok):
                reason = _check_candidate(cand, ctx)
                if reason:
                    return False, reason
        reason = _check_segment(seg, ctx, depth)
        if reason:
            return False, reason
    return True, ""

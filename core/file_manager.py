"""
FileManager — user-facing file operations (read/write/delete/ls/diff),
formatted as the strings Moon prints to the terminal (or, eventually,
sends back to Discord/Telegram/CLI clients).

This class owns NO storage logic itself. It validates/normalizes paths
and formats results, then delegates all actual reads/writes to a
StorageBackend. That seam is what lets the exact same FileManager
(and everything built on top of it — ContextEngine, the write_file /
delete_file handling in ai/assistant.py) run either against local disk
(LocalFileBackend, what the Termux CLI uses standalone) or against a
server-side store (e.g. Postgres-backed), without changing a single
caller.

Public API is unchanged from the pre-refactor version — same method
names/signatures/return shapes — so this is a drop-in replacement.
"""
from __future__ import annotations
import os
import re

from core.storage_backend import StorageBackend, StorageError
from core.local_backend import LocalFileBackend

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _parse_unified_diff(diff_text: str) -> list[tuple[int, list[tuple[str, str]]]]:
    """Return [(old_start_line, [(prefix, body), ...]), ...] from a diff.

    Raises ValueError for malformed diffs so callers never silently write
    an unpatched (or half-patched) file.
    """
    hunks: list[tuple[int, list[tuple[str, str]]]] = []
    start: int | None = None
    ops: list[tuple[str, str]] = []
    for raw in diff_text.splitlines():
        if raw.startswith("@@"):
            m = _HUNK_RE.match(raw)
            if not m:
                raise ValueError("malformed hunk header")
            if start is not None:
                hunks.append((start, ops))
            start, ops = int(m.group(1)), []
            continue
        if start is None:
            continue
        if raw.startswith("\\") or raw.startswith(("--- ", "+++ ")):
            continue  # "\ No newline..." marker and file headers
        if not raw:
            prefix, body = " ", ""  # blank context line
        else:
            prefix, body = raw[0], raw[1:]
        if prefix not in (" ", "+", "-"):
            raise ValueError(f"unexpected diff line: {raw[:40]!r}")
        ops.append((prefix, body))
    if start is not None:
        hunks.append((start, ops))
    if not hunks:
        raise ValueError("no unified-diff hunks found")
    return hunks


class FileManager:
    def __init__(self, workspace: str | None = None, backend: StorageBackend | None = None):
        """
        Either pass `workspace` (local-disk mode, current default — used
        by the CLI today) or pass a pre-built `backend` directly (e.g. a
        DB-backed one, used server-side). Passing both is fine too;
        `backend` wins if given.
        """
        if backend is not None:
            self.backend = backend
            # workspace is kept only for display/back-compat (e.g. code
            # elsewhere that reads fm.workspace for logging); not used
            # for path resolution when a custom backend is supplied.
            self.workspace = os.path.abspath(workspace) if workspace else ""
        elif workspace is not None:
            self.workspace = os.path.abspath(workspace)
            self.backend = LocalFileBackend(self.workspace)
        else:
            raise ValueError("FileManager requires either workspace= or backend=")

    # ── Reads ────────────────────────────────────────────────────────────
    def read(self, path: str) -> str:
        try:
            content = self.backend.read(path)
            return f"── {path} ({len(content.splitlines())} lines) ──\n{content}"
        except StorageError as e:
            return f"  [error] {e}"

    def write(self, path: str, content: str, silent: bool = False) -> str:
        try:
            existed = self.backend.write(path, content)
            return "" if silent else f"  ✓ {'updated' if existed else 'created'}: {path}"
        except StorageError as e:
            return f"  [error] {e}"

    def delete(self, path: str) -> str:
        try:
            self.backend.delete(path)
            return f"  ✓ deleted: {path}"
        except StorageError as e:
            return f"  [error] {e}"

    def mkdir(self, path: str) -> str:
        try:
            self.backend.mkdir(path)
            return f"  ✓ folder: {path}"
        except StorageError as e:
            return f"  [error] {e}"

    def ls(self, path: str = ".") -> list[str]:
        norm = "" if path in (".", "") else path
        return self.backend.listdir(norm)

    def exists(self, path: str) -> bool:
        return self.backend.exists(path)

    def read_capped(self, path: str, max_chars: int = 4000) -> str:
        if not self.backend.is_file(path):
            return ""
        try:
            content = self.backend.read(path)
        except StorageError:
            return ""
        return (content[:max_chars] + "\n... [truncated]") if len(content) > max_chars else content

    def apply_diff(self, path: str, diff_text: str) -> str:
        """Apply a unified diff using hunk line numbers and context.

        The previous implementation stripped all hunk headers and replaced
        the first matching `-` line anywhere in the file — with duplicate
        lines (very common in real code) it patched the wrong occurrence.
        Here each hunk is anchored at its @@ old-file line and verified
        against the surrounding context before anything is written.
        """
        try:
            original = self.backend.read(path)
        except StorageError as e:
            return f"[error] not found: {path}" if "not found" in str(e) else f"[error] {e}"

        try:
            hunks = _parse_unified_diff(diff_text)
            result = original.splitlines(keepends=True)
            offset = 0  # accumulated line delta from earlier hunks
            for old_start, ops in hunks:
                old_lines = [body for prefix, body in ops if prefix in (" ", "-")]
                new_lines = [body for prefix, body in ops if prefix in (" ", "+")]
                start = max(0, old_start - 1 + offset)
                if start + len(old_lines) > len(result):
                    raise ValueError(f"hunk at line {old_start} is outside the file")
                actual = [result[start + i].rstrip("\r\n") for i in range(len(old_lines))]
                if actual != old_lines:
                    raise ValueError(f"hunk at line {old_start} does not match {path}")
                result[start:start + len(old_lines)] = [line + "\n" for line in new_lines]
                offset += len(new_lines) - len(old_lines)

            self.backend.write(path, "".join(result))
            return f"patch applied: {path}"
        except (ValueError, StorageError) as e:
            return f"[error] diff failed: {e}"

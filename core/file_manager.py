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

from core.storage_backend import StorageBackend, StorageError
from core.local_backend import LocalFileBackend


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
        try:
            original = self.backend.read(path)
        except StorageError as e:
            return f"[error] not found: {path}" if "not found" in str(e) else f"[error] {e}"

        try:
            lines = original.splitlines(keepends=True)

            removed, added = [], []
            for line in diff_text.splitlines():
                if line.startswith(("--- ", "@@ ")):
                    continue
                if line.startswith("-") and not line.startswith("---"):
                    removed.append(line[1:].rstrip("\n"))
                elif line.startswith("+") and not line.startswith("+++"):
                    added.append(line[1:].rstrip("\n"))

            result, add_idx = [], 0
            for line in lines:
                stripped = line.rstrip("\n")
                if removed and stripped == removed[0]:
                    if add_idx < len(added):
                        result.append(added[add_idx] + "\n")
                        add_idx += 1
                    removed.pop(0)
                else:
                    result.append(line)
            result.extend(a + "\n" for a in added[add_idx:])

            self.backend.write(path, "".join(result))
            return f"patch applied: {path}"
        except StorageError as e:
            return f"[error] diff failed: {e}"

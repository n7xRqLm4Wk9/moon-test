"""
LocalFileBackend — StorageBackend implementation backed by real files
on disk, rooted at a workspace directory. This is what the Termux CLI
uses today (and will keep using when running standalone / offline).
"""
from __future__ import annotations
import os
import shutil

from core.storage_backend import StorageBackend, StorageError


class LocalFileBackend(StorageBackend):
    def __init__(self, workspace: str):
        self.workspace = os.path.realpath(os.path.abspath(workspace))
        os.makedirs(self.workspace, exist_ok=True)

    # ── Path resolution ──────────────────────────────────────────────────
    def _resolve(self, path: str) -> str:
        """Map a relative '/'-separated path to an absolute disk path,
        refusing anything that would escape the workspace."""
        norm_path = path.replace("\\", "/").strip("/")
        joined = os.path.join(self.workspace, norm_path) if norm_path else self.workspace
        # realpath (not just normpath): a symlink inside the workspace that
        # points elsewhere must not turn a "safe" relative path into a write
        # or read outside the workspace.
        full = os.path.realpath(joined)
        if full != self.workspace and not full.startswith(self.workspace + os.sep):
            raise StorageError(f"path outside workspace: {path}")
        return full

    # ── Reads ────────────────────────────────────────────────────────────
    def read(self, path: str) -> str:
        full = self._resolve(path)
        if not os.path.exists(full):
            raise StorageError(f"not found: {path}")
        if os.path.isdir(full):
            raise StorageError(f"is a directory: {path}")
        try:
            with open(full, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError as e:
            raise StorageError(str(e)) from e

    def exists(self, path: str) -> bool:
        try:
            return os.path.exists(self._resolve(path))
        except StorageError:
            return False

    def is_dir(self, path: str) -> bool:
        try:
            return os.path.isdir(self._resolve(path))
        except StorageError:
            return False

    def is_file(self, path: str) -> bool:
        try:
            return os.path.isfile(self._resolve(path))
        except StorageError:
            return False

    def listdir(self, path: str = "") -> list[str]:
        try:
            full = self._resolve(path)
        except StorageError:
            return []
        if not os.path.isdir(full):
            return []
        return sorted(os.listdir(full))

    def walk(self) -> list[str]:
        out = []
        for dirpath, _dirnames, filenames in os.walk(self.workspace):
            for fname in filenames:
                full = os.path.join(dirpath, fname)
                rel = os.path.relpath(full, self.workspace).replace(os.sep, "/")
                out.append(rel)
        return out

    # ── Writes ───────────────────────────────────────────────────────────
    def write(self, path: str, content: str) -> bool:
        full = self._resolve(path)
        parent = os.path.dirname(full)
        if parent:
            os.makedirs(parent, exist_ok=True)
        existed = os.path.exists(full)
        try:
            with open(full, "w", encoding="utf-8") as f:
                f.write(content)
        except OSError as e:
            raise StorageError(str(e)) from e
        return existed

    def delete(self, path: str) -> None:
        full = self._resolve(path)
        if not os.path.exists(full):
            raise StorageError(f"not found: {path}")
        try:
            if os.path.isdir(full):
                shutil.rmtree(full)
            else:
                os.remove(full)
        except OSError as e:
            raise StorageError(str(e)) from e

    def mkdir(self, path: str) -> None:
        try:
            os.makedirs(self._resolve(path), exist_ok=True)
        except OSError as e:
            raise StorageError(str(e)) from e

    # ── Metadata ─────────────────────────────────────────────────────────
    def mtime(self, path: str) -> float:
        full = self._resolve(path)
        if not os.path.exists(full):
            raise StorageError(f"not found: {path}")
        return os.path.getmtime(full)

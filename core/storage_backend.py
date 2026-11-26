"""
StorageBackend — abstract interface for project file storage.

FileManager (and everything above it: ContextEngine, ProjectScanner, the
Assistant's write_file/delete_file handling) talks to a backend through
this interface only. It never touches os.* / shutil.* directly. That
seam lets the same FileManager logic run either:

  - locally, against real files on disk (LocalFileBackend), as Moon's
    Termux CLI does today, or
  - against a server-side store keyed by project_id (e.g. a Postgres-backed
    backend), once Moon moves behind a server.

All paths passed to a backend are *relative*, already validated and
normalized by FileManager (no "..", not absolute). Backends should treat
the path as an opaque key scoped to whatever project/workspace they were
constructed for — they don't need to know about sandboxing rules, only
about storing/retrieving bytes at a relative path.

Every method is synchronous. A server built on this (e.g. FastAPI) can
wrap calls in a threadpool/async executor if needed; keeping the
interface sync keeps LocalFileBackend trivial and keeps this safe to
reuse from the existing synchronous CLI code without an asyncio rewrite.
"""
from __future__ import annotations
from abc import ABC, abstractmethod


class StorageError(Exception):
    """Raised by a backend for failures it wants FileManager to format
    as a user-facing [error] message rather than letting propagate as
    a raw exception."""


class StorageBackend(ABC):
    """Minimal key-value-ish filesystem interface.

    Paths are POSIX-style relative paths using "/" separators (never
    backslashes, never a leading "/"), e.g. "src/utils.py" or
    "assets/img/logo.png". Implementations are responsible for their
    own internal representation (real subdirectories, a flat table
    keyed by full relative path, etc.) — directories are a *view*
    derived from paths, not necessarily stored as their own entities.
    """

    # ── Reads ────────────────────────────────────────────────────────────
    @abstractmethod
    def read(self, path: str) -> str:
        """Return full text content at `path`.
        Raises StorageError if the path doesn't exist or is a directory."""

    @abstractmethod
    def exists(self, path: str) -> bool:
        """True if `path` refers to an existing file OR directory."""

    @abstractmethod
    def is_dir(self, path: str) -> bool:
        """True if `path` refers to a directory (or the root, path='')."""

    @abstractmethod
    def is_file(self, path: str) -> bool:
        """True if `path` refers to a file."""

    @abstractmethod
    def listdir(self, path: str = "") -> list[str]:
        """Return immediate child names (files and dirs) of `path`,
        non-recursive, sorted. Empty list if `path` doesn't exist or
        has no children."""

    @abstractmethod
    def walk(self) -> list[str]:
        """Return ALL file paths (relative, '/' separated) in the
        project, recursively. Order is not guaranteed; callers sort
        if they need determinism. Used by ProjectScanner / context
        building — directories are not included, only files."""

    # ── Writes ───────────────────────────────────────────────────────────
    @abstractmethod
    def write(self, path: str, content: str) -> bool:
        """Create or overwrite the file at `path` with `content`.
        Creates any implied parent directories. Returns True if the
        file already existed (this was an update), False if newly
        created. Raises StorageError on failure."""

    @abstractmethod
    def delete(self, path: str) -> None:
        """Delete the file or directory (recursively) at `path`.
        Raises StorageError if `path` doesn't exist."""

    @abstractmethod
    def mkdir(self, path: str) -> None:
        """Create a directory at `path` (and parents), no-op if it
        already exists."""

    # ── Metadata ─────────────────────────────────────────────────────────
    @abstractmethod
    def mtime(self, path: str) -> float:
        """Unix timestamp of last modification. Used for things like
        log-file tailing/sorting (find_logs). Raises StorageError if
        `path` doesn't exist."""

"""
SessionStore — local SQLite cache for the Termux CLI's own session state.

IMPORTANT — what this is NOT: it does not store chat history, conversation
messages, or anything project-related. Moon's design is deliberately
stateless about conversations (nothing is ever saved turn-by-turn) and
project files live server-side in Firestore, shared across CLI/Discord/
Telegram under one account. This module only caches things the CLI itself
needs locally to avoid re-asking the user every launch:

  - the cached Firebase auth token (so `moon login` isn't needed every run)
  - which project/scope was last used (so launch can default to it)
  - small local-only settings (e.g. security_mode, autorun) that genuinely
    are per-device rather than per-account

Why SQLite instead of more flat files (the prior approach for e.g.
security_mode.txt): a single `key -> value` table scales to new settings
without spawning a new file per value, gives us atomic writes, and is
zero-setup — exactly the "lightweight, portable, no server required"
property the CLI needs for things that must work even before the user
has logged in or has network access at all.

Schema is intentionally a single flexible key-value table (`kv`) rather
than a rigid per-field schema. Session-cache data is small, low-volume,
and accessed by simple key lookups — a key-value table is the right
amount of structure for that, and it means adding a new cached value
later (e.g. "last security_mode per workspace") never requires a
migration. If a future feature needs real relational queries (e.g.
something with foreign keys / joins), that's a sign it belongs in
Firestore as project data, not in this local cache.
"""
from __future__ import annotations
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Any


class SessionStoreError(Exception):
    """Raised for unrecoverable local-DB failures (e.g. disk full,
    corrupted file the caller should know about). Routine "key not
    found" cases are not errors — get() just returns the default."""


# Default location: alongside the rest of Moon's local config, NOT
# inside the workspace (which may be on /sdcard and is meant for
# project files the user/AI manage directly, not internal app state).
DEFAULT_DB_PATH = os.path.join(
    os.environ.get("MOON_HOME")
    or os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "config", "session.db",
)


class SessionStore:
    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        self._mem_conn = None
        if db_path == ":memory:":
            self._mem_conn = sqlite3.connect(":memory:")
            self._init_schema()
            return
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        try:
            self._init_schema()
        except SessionStoreError:
            self._rebuild()

    def _rebuild(self) -> None:
        try:
            if os.path.exists(self.db_path):
                os.remove(self.db_path)
        except OSError:
            pass
        try:
            self._init_schema()
        except SessionStoreError:
            # Still failing after a clean rebuild attempt (e.g. the
            # directory itself is unwritable) — fall back to an
            # in-memory DB for this process so the CLI still runs;
            # caching just won't persist across launches this session.
            # :memory: databases live only as long as their connection
            # stays open, so we hold one persistent connection rather
            # than the usual open-per-call pattern.
            self.db_path = ":memory:"
            self._mem_conn = sqlite3.connect(":memory:")
            self._init_schema()

    # ── Connection handling ──────────────────────────────────────────────
    @contextmanager
    def _connect(self):
        """One short-lived connection per operation. This is a low-traffic,
        single-process local cache (one CLI session at a time per device),
        so there's no need for a long-lived pooled connection — opening
        per-call keeps the file unlocked between operations, which matters
        on Android/Termux where the filesystem can be slow/flaky and we'd
        rather fail one operation than hold a stale lock.

        Exception: if we've fallen back to an in-memory DB (see _rebuild),
        we reuse the one persistent connection created at fallback time —
        a fresh sqlite3.connect(":memory:") would otherwise create a
        brand-new, empty in-memory database on every call."""
        if self._mem_conn is not None:
            try:
                yield self._mem_conn
                self._mem_conn.commit()
            except sqlite3.Error as e:
                self._mem_conn.rollback()
                raise SessionStoreError(str(e)) from e
            return

        conn = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=5.0)
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn
            conn.commit()
        except sqlite3.Error as e:
            if conn:
                conn.rollback()
            raise SessionStoreError(str(e)) from e
        finally:
            if conn:
                conn.close()

    def _init_schema(self) -> None:
        """Create tables on first run. Safe to call every launch —
        CREATE TABLE IF NOT EXISTS is idempotent."""
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS kv (
                    key        TEXT PRIMARY KEY,
                    value      TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
            """)
            # Recently-used projects/scopes, most-recent-first. Kept as
            # its own small table (rather than packed into kv as JSON)
            # because it's a short ordered list we want to query/trim
            # efficiently, not a single scalar.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS recent_projects (
                    project_id TEXT PRIMARY KEY,
                    name       TEXT,
                    scope      TEXT NOT NULL DEFAULT '',
                    used_at    REAL NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_recent_projects_used_at
                ON recent_projects (used_at DESC)
            """)

    # ── Generic key-value cache ──────────────────────────────────────────
    # Covers: cached auth token, last-used project_id/scope, local-only
    # settings (security_mode, autorun, etc). Values are JSON-encoded so
    # callers can store strings, numbers, bools, or small dicts without
    # the schema caring what's inside.
    def get(self, key: str, default: Any = None) -> Any:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT value FROM kv WHERE key = ?", (key,)
                ).fetchone()
            if row is None:
                return default
            return json.loads(row[0])
        except SessionStoreError:
            # A broken local cache should never crash the CLI — worst
            # case the user re-logs-in / re-picks a scope, which is
            # exactly the graceful-degradation behavior local cache
            # data should have.
            return default

    def set(self, key: str, value: Any) -> bool:
        try:
            with self._connect() as conn:
                conn.execute(
                    """INSERT INTO kv (key, value, updated_at) VALUES (?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                                                       updated_at = excluded.updated_at""",
                    (key, json.dumps(value), time.time()),
                )
            return True
        except SessionStoreError:
            return False

    def delete(self, key: str) -> bool:
        try:
            with self._connect() as conn:
                conn.execute("DELETE FROM kv WHERE key = ?", (key,))
            return True
        except SessionStoreError:
            return False

    # ── Auth token cache ─────────────────────────────────────────────────
    # Thin, intention-revealing wrappers over get/set so call sites read
    # as "what" not "how" (e.g. assistant/main.py call save_auth_token(),
    # not set('auth_token', ...)).
    def save_auth_token(self, id_token: str, uid: str, expires_at: float) -> bool:
        return self.set("auth", {"id_token": id_token, "uid": uid, "expires_at": expires_at})

    def load_auth_token(self) -> dict | None:
        """Returns {"id_token", "uid", "expires_at"} if a cached token
        exists AND hasn't expired, else None (forcing re-login)."""
        cached = self.get("auth")
        if not cached:
            return None
        if cached.get("expires_at", 0) <= time.time():
            self.delete("auth")
            return None
        return cached

    def clear_auth_token(self) -> bool:
        return self.delete("auth")

    # ── Last-used project/scope ──────────────────────────────────────────
    def remember_project(self, project_id: str, name: str = "", scope: str = "",
                          keep_last: int = 10) -> bool:
        """Record a project as recently used (upsert + bump timestamp),
        then trim to the `keep_last` most recent so this table never
        grows unbounded over months of use."""
        try:
            with self._connect() as conn:
                conn.execute(
                    """INSERT INTO recent_projects (project_id, name, scope, used_at)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(project_id) DO UPDATE SET
                           name = excluded.name,
                           scope = excluded.scope,
                           used_at = excluded.used_at""",
                    (project_id, name, scope, time.time()),
                )
                conn.execute(
                    """DELETE FROM recent_projects WHERE project_id NOT IN (
                           SELECT project_id FROM recent_projects
                           ORDER BY used_at DESC LIMIT ?
                       )""",
                    (keep_last,),
                )
            return True
        except SessionStoreError:
            return False

    def last_project(self) -> dict | None:
        """The single most-recently-used project/scope, for defaulting
        the launch-time picker — None if the user has never picked one
        (e.g. first run)."""
        try:
            with self._connect() as conn:
                row = conn.execute(
                    """SELECT project_id, name, scope, used_at FROM recent_projects
                       ORDER BY used_at DESC LIMIT 1"""
                ).fetchone()
            if not row:
                return None
            return {"project_id": row[0], "name": row[1], "scope": row[2], "used_at": row[3]}
        except SessionStoreError:
            return None

    def recent_projects(self, limit: int = 10) -> list[dict]:
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """SELECT project_id, name, scope, used_at FROM recent_projects
                       ORDER BY used_at DESC LIMIT ?""",
                    (limit,),
                ).fetchall()
            return [{"project_id": r[0], "name": r[1], "scope": r[2], "used_at": r[3]} for r in rows]
        except SessionStoreError:
            return []

    # ── Local-only settings (security_mode, autorun, etc) ────────────────
    # These genuinely belong on-device rather than synced via the account
    # (e.g. you might want "high" security on a shared/work phone but
    # "low" on your own, even logged into the same Moon account).
    def get_setting(self, name: str, default: Any = None) -> Any:
        return self.get(f"setting:{name}", default)

    def set_setting(self, name: str, value: Any) -> bool:
        return self.set(f"setting:{name}", value)

    # ── Maintenance ──────────────────────────────────────────────────────
    def clear_all(self) -> bool:
        """Wipe the local cache entirely (e.g. `moon logout --reset`).
        Does not touch anything server-side — purely local state."""
        try:
            with self._connect() as conn:
                conn.execute("DELETE FROM kv")
                conn.execute("DELETE FROM recent_projects")
            return True
        except SessionStoreError:
            return False

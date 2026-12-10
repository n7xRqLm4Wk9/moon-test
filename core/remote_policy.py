"""Policy for commands issued through a remote client (API server / bots).

Local `moon` keeps the existing behaviour. Remote clients all share one API
secret, so holding it must not silently grant an unrestricted shell. The
default is a small allowlist; `approval` mode additionally requires an
explicit per-request flag from a trusted client. This sits *on top of* the
normal cmd_guard checks — it never replaces them.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from core.cmd_guard import command_names

ALLOW_MODES = ("allowlist", "approval", "all")

DEFAULT_ALLOWLIST = (
    "ls", "cat", "python", "pip", "git", "npm", "node",
)
# `python3`/`pip3` are normal spellings of the same tools on Termux.
DEFAULT_ALLOWLIST += ("python3", "pip3")


@dataclass(frozen=True)
class RemotePolicy:
    mode: str = "allowlist"
    allowlist: frozenset = frozenset(DEFAULT_ALLOWLIST)

    @classmethod
    def from_env(cls, env=None) -> "RemotePolicy":
        env = os.environ if env is None else env
        mode = (env.get("MOON_REMOTE_COMMANDS") or "allowlist").strip().lower()
        if mode not in ALLOW_MODES:
            mode = "allowlist"                       # fail closed on a typo
        raw = env.get("MOON_REMOTE_ALLOWLIST")
        if raw is None:
            names = DEFAULT_ALLOWLIST
        else:
            names = tuple(n.strip().lower() for n in raw.split(",") if n.strip())
        return cls(mode=mode, allowlist=frozenset(names))


def chat_allowed(chat_id, allowed_chat_id) -> bool:
    """Telegram/bot chat-id allowlist, compared as text (ids are numeric)."""
    return str(chat_id) == str(allowed_chat_id)


def check_remote_command(policy: RemotePolicy | None, cmd: str,
                         approved: bool = False) -> tuple[bool, str]:
    """Additional gate for a shell command that came in over the API."""
    if policy is None:
        return True, ""                              # local CLI, unchanged
    if policy.mode == "all":
        return True, ""
    if policy.mode == "approval":
        if approved:
            return True, ""
        return False, ("remote commands need per-request approval "
                       "(approve_commands: true, or MOON_REMOTE_COMMANDS=allowlist)")
    names = command_names(cmd)
    if not names:
        return False, "couldn't identify the command — refusing it remotely"
    blocked = [n for n in names if n not in policy.allowlist]
    if blocked:
        return False, ("remote command not in MOON_REMOTE_ALLOWLIST: "
                       + ", ".join(sorted(set(blocked))))
    return True, ""

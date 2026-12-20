"""Command help and aliases."""
from __future__ import annotations


SLASH_ALIASES = {
    "/help":    "!help",    "/model":   "!model",
    "/tree":    "!tree",    "/clear":   "!clear",
    "/status":  "!status",  "/cost":    "!cost",
    "/test":    "!test",    "/git":     "!git",
    "/analyse": "!analyse", "/lint":    "!lint",
    "/log":     "!log",     "/undo":    "!undo",
    "/compact": "!compact", "/retry":   "!retry",
    "/connect": "!connect", "/connectors": "!connectors",
    "/disconnect": "!disconnect", "/opencode": "!opencode", "/pr": "!pr",
    "/instructions": "!instructions",
    "/security": "!security", "/file":  "!file", "/folder": "!folder",
    "/agentic": "!agentic",
    "/mode": "!mode",
    "/context": "!context",
}


HELP_EXAMPLES = (
    "add a function to utils.py that validates email addresses",
    "fix the failing tests",
    "@AGENT.MD create a tictactoe game",
)


def _help_groups():
    """All commands, grouped. Also the source of the typo-suggestion list."""
    return [
        ("START HERE", [
            ("!help", "show this list"),
            ("@file / @folder", "attach a file or folder to this turn"),
            ("!status", "model, security, folder, cost"),
            ("!doctor", "read-only environment and provider health check"),
            ("!tree", "list project files"),
            ("!folder [name|/]", "focus a subfolder, / = whole project"),
            ("!read <file>", "print a file"),
            ("!undo", "revert the last AI changes"),
            ("!changes [n]", "recent changes from the log folder"),
        ]),
        ("BUILD & FIX", [
            ("!test [target]", "run tests (or one test)"),
            ("!analyse [path]", "find and fix bugs"),
            ("!lint [path]", "lint code"),
            ("!search <text>", "find text in the working folder"),
            ("!run <cmd>", "run a shell command"),
            ("!mkdir <dir>", "create a directory"),
            ("!delete <file>", "delete with confirmation"),
            ("!instructions", "project rules in MOON.md"),
            ("!memory [edit|clear]", "durable project notes (.moon/memory.md)"),
            ("!log [file]", "tail a log file"),
        ]),
        ("MODEL & MODE", [
            ("!model", "browse and switch models"),
            ("!model search <q>", "search OpenRouter's catalog"),
            ("!model local", "list local Ollama models → !model l1 …"),
            ("!default <n>", "save a default model"),
            ("!fusion on|off|auto", "planner + executor models"),
            ("!mode [chat|plan|build|review|auto]", "agent role selector — /mode works too"),
            ("!go", "approve the stored plan and switch to build"),
            ("!context lazy|full", "on-demand files (tools) vs pre-attached context"),
            ("!mode model <role> <key|off>", "pin a model to a role"),
            ("!agentic true/false", "multi-step fix loop"),
            ("!autorun true/false", "run AI commands without asking"),
            ("!security low|medium|high", "device access level"),
            ("!searchmode true/false", "fetch links you paste"),
            ("!websearch true/false", "let the model search (costs credits)"),
            ("!tools auto|on|off|stats", "protocol per model · tag fallback"),
            ("!plugin list|install|enable…", "MCP-ish plugins from GitHub (off by default)"),
            ("!subagents on|off", "parallel helper reports (max 3)"),
            ("!cost [limit <usd|off>]", "token estimate, cost, soft spend limit"),
            ("!git", "branch, status, diff"),
        ]),
        ("SESSION", [
            ("!skill list|use|off|init", "list, activate, turn off or create a skill"),
            ("!compact [focus]", "fold the conversation into the digest now"),
            ("!retry [model]", "re-run the last turn (optional model pin)"),
        ]),
        ("CONNECTORS", [
            ("!connect github", "connect GitHub (issues, PRs, CI, releases)"),
            ("!connectors", "connector status — what's live"),
            ("!opencode", "connect OpenCode Go or Console — !opencode list"),
            ("!disconnect opencode", "remove the active OpenCode key (or go|console|all)"),
            ("!disconnect github", "remove the GitHub token"),
            ("!pr", "branch → commit → push → PR, from this session"),
        ]),
        ("HOUSEKEEPING", [
            ("!sync [path]", "replace this Moon install from another folder"),
            ("!clear", "clear conversation history"),
            ("exit", "quit Moon"),
        ]),
    ]


def _help_essentials() -> list:
    """Derived from _help_groups() so the short list can never drift from
    the full one — each essential is guaranteed to be a real command with
    the documented description, and a test pins that."""
    rows = {}
    for _group, items in _help_groups():
        for cmd, desc in items:
            rows.setdefault(cmd.split()[0], (cmd, desc))
    wanted = ["!help", "!status", "!folder", "!test", "!changes", "!undo"]
    picked = [rows[k] for k in wanted if k in rows]
    return [("!help all", "show every command")] + picked


HELP_ESSENTIALS = _help_essentials()


def _known_commands() -> list[str]:
    """Command names used for typo suggestions (no arguments, just !word)."""
    names = set()
    for _, rows in _help_groups():
        for cmd, _desc in rows:
            if not cmd.startswith("!"):
                continue   # @-mention rows aren't commands; never suggested
            word = cmd.split()[0].lstrip("!")
            if word:
                names.add("!" + word)
    for bang in SLASH_ALIASES.values():
        names.add(bang.split()[0])
    names.update({"!exit", "!quit", "!commands", "!models", "!analyze",
                  "!activity"})
    return sorted(names)

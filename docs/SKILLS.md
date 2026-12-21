# Skills

Skills are text-only project instructions. Put each `SKILL.md` in
`<project>/.moon/skills/<name>/` or `~/.moon/skills/<name>/`. A project
skill shadows a global skill of the same name, even when the project copy
is invalid.

```markdown
---
name: web-app
description: Conventions for web application work
triggers: [frontend, accessibility]
mode: review
---
Prefer semantic HTML and keyboard-accessible interactions.
```

`name` and `description` are required; the name must match the folder and
contain only letters, digits, `-` or `_`. The description is 1–300 characters,
and the body must not be empty. `triggers` and `mode` are optional. A list of
up to 16 triggers (each at most 80 characters) can suggest a skill but never
activate it. `mode` may be `auto`, `chat`, `plan`, `build` or `review`; it is
advisory and does not change permissions. The `tools` field is not supported yet: a skill that
declares it is skipped. Files are limited to 32 KiB and injected bodies to
6,000 characters; malformed or unsafe files are skipped with diagnostics.
Symlinked skill folders and files are rejected.

- `!skill list` — list skills and any skipped entries.
- `!skill use <name>` — preview the first five body lines and activate one.
- `!skill off` — deactivate it.
- `!skill init <name>` — create a project template without overwriting.

Nothing is active by default. `!skill init` requires safe directory access;
it is unavailable on standard Windows Python. On Termux and Linux, for
example, copy either ready-to-use example from a source checkout:

```sh
mkdir -p .moon/skills
cp -R docs/examples/skills/web-app .moon/skills/
# Or copy docs/examples/skills/python-cli instead.
```

A skill is instructions only: Moon does not execute the skill file. Its
selected text is sanitized and sent as lower-trust project context, not a
system prompt or permission to run a command. Existing role, path, command
and confirmation guards still apply. Prompt-injection defenses are not a
sandbox; inspect skills before selecting them and review model actions.

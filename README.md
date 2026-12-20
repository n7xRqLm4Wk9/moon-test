# Moon

A terminal AI coding assistant for Android (Termux) and Linux. Chat in plain
English — Moon reads and writes files, runs commands, runs tests, lints
code, and fixes its own mistakes in a loop, all from a single REPL.

**v3.0.0** — Skills, diagnostics and clearer model failures. Select reusable
project or global instructions with `!skill`, and run read-only checks with
`!doctor`. See the [release notes](docs/releases/v3.0.0.md).

**v2.6.0** — Safer agent context, clearer installation and OpenCode usage.
Select project conventions for a conversation with `@AGENT.md` or `@MOON.md`;
other files and tool output remain lower-trust data. Moon applies a shared agent
policy across providers and Fusion, but prompt-injection defenses are not a
guarantee and the open-source prompt is not secret. `!opencode usage` shows
Go plan-wide meters; cost and update diagnostics are clearer. The website puts
`npm install -g mooncode` first, with source downloads optional.
**v2.5.0** — OpenCode: Go or Console, side by side with OpenRouter.
`!opencode` connects your OpenCode Go ($10/mo) or Console pay-as-you-go
key — hidden key entry, verified before it is saved, stored in
`config/opencode.env` (chmod 600, git-ignored, never echoed or logged).
`!opencode list` discovers the live catalog and registers selectable
models as `!model o1…oN`; `!opencode use go|console` switches plan and
refreshes those keys automatically. OpenCode calls carry a
`mooncode/<version>` User-Agent and a stable per-conversation
`x-opencode-session` header, as OpenCode requires; `max_tokens` is
clamped to the catalog output limit. `moon setup` and `moon doctor` now
work OpenCode-only installs — no OpenRouter key required — and
`api_key.env` is written atomically. Free-tier OpenCode models stay
OpenCode-client-only (HTTP 403) — Moon shows them for awareness but
never selects them.
**v2.4.1** — Connectors: Moon's first native integration. `!connect
github` gives the model typed, in-process access to the repo you're
standing in (auto-detected from `origin`) — read issues, PRs, CI runs and
releases from any role; create issues and comments and open PRs from
build mode. Writes always ask y/N on your terminal — never unattended
automation. `!pr` ships the session in one move: branch → commit → push
→ PR, with a Conventional Commit and PR body written from the staged
diff, and a `moon/pr-<timestamp>` branch cut instead of committing on
`main`. The token lives in `config/connectors.env` (git-ignored,
chmod 600) and never reaches a prompt, a tool output, a shell or a log.
**v2.4.0** — Smarter tool use: native tool calling, a JSON-in-text
protocol in between and Moon's tags as the always-works fallback — picked
per model and cached on disk. New read-only `grep` (regex) and `glob`
tools. `!context lazy|full` — on-demand project context. `!go` approves a
stored plan and builds it. Long sessions summarize their digest with one
cheap model pass instead of dropping older context. Fusion and REVIEW
verify with fixed internal tools; the launchers and updater verify every
release ZIP against SHA256SUMS before installing.
**v2.3.0** — Agent modes: `!mode chat|plan|build|review|auto`. Moon works
as four specialized agents layered on the existing Fusion orchestrator —
CHAT (natural conversation, no files), PLAN (structured plans, never
silently implements), BUILD (writes code, runs commands, verifies),
REVIEW (independent read-only QA — ranked findings, gates fusion runs
with a PASS/FAIL verdict). `auto` routes casual talk to chat and work to
build. Per role: pin a model, temperature and reasoning effort
(`!mode model plan <key|id>`, `!mode temperature review 0.1`,
`!mode reasoning build medium`). Chat/plan/review turns cannot execute
action tags — enforced, not just requested. npm launcher checks GitHub
at every launch — no 24h gate.
**v2.2.3** — `@`-mentions: point Moon at any file or folder
(`Check @index.html for bugs`, `@AGENT.MD create a tictactoe game`);
attachments ride the turn as project material — never as a system prompt.
Plus the hardening train: fusion guardrails, `.moon/memory.md`, cost
soft-guard, destructive-op preview, interactive command auto-kill,
post-write verification, generated `!help`.
**v2.2.2** — Launcher-proof: `moon update`/`!sync` refuse cleanly in
`mooncode` installs; `moon --version`; doctor shows install flavor + paths;
change log is chmod 600; raw logs follow `MOON_HOME`; fetch-debris swept.
**v2.2.1** — The CLI now shows which Moon it is (banner + doctor); the
launcher ships on npm as `mooncode` (`npm install -g mooncode`).
**v2.2.0** — `launch.py`, a ~9 KB launcher that fetches the latest release
from GitHub at invocation and runs it — the app source never lives in your
folder again. `MOON_HOME` re-roots all state (key, sessions, logs, workspace);
offline launches fall back to the newest cached release. Classic folder
installs are unchanged (`MOON_HOME` unset = today's behavior).
**v2.1.0** — Auto-update: each `moon` launch does one cached GitHub check per
day and offers to update you (`[Y/n]`); your API key, session and change log
survive. `moon update` forces a check; `MOON_NO_UPDATE_CHECK=1` disables it.
**v2.0.0** — Observe→continue loop (no "continue" needed), plan-only replies
are automatically re-asked, saved files verified on disk, `run_cmd` executes
inside the active working folder.

```
  ┌──────────────────────────────────┐
  │ Moon  ·  AI Terminal IDE         │
  │ OpenRouter · OpenCode Go/Console │
  └──────────────────────────────────┘
```

## Features

- **Natural-language file edits** — "add a login form to App.jsx", "fix the
  off-by-one in pagination.py"
- **Runs and fixes its own output** — writes a file, runs it, feeds errors
  back to the model, retries in a loop
- **Gradle & Maven aware** — detects a Gradle/Maven project and gives
  build/dependency commands a much longer timeout (cold builds can take
  several minutes), instead of killing them early and confusing the model
  into "fixing" code that was never broken
- **Live web search** — the model can search the web itself mid-response
  when it needs current information (`!websearch` — costs a small amount
  of OpenRouter credit per search; off by default, see below)
- **Custom instructions** — drop project-specific standing preferences in
  `MOON.md` or `AGENT.md`, selected with `@MOON.md` or `@AGENT.md`
- **Skills** — explicitly select reusable, lower-trust project instructions;
  see [Skills](docs/SKILLS.md) and the ready-to-copy examples
- **Security modes** — `low` (broad filesystem access), `medium` (sandboxed
  to a dedicated project folder), `high` (sandboxed + every command needs
  manual approval)
- **Resilient free-model routing** — if the selected free model has gone
  stale/unrouted on OpenRouter, Moon automatically retries on a different
  free model instead of just failing
- **Built-in test runner, linter, git status/diff, undo, cost tracking**
- **50+ models** via OpenRouter — free agentic/coding models by default, or
  bring your own OpenAI/Anthropic/Gemini/custom API key
- **Local models via Ollama** — `!model local` discovers your installed
  models and registers `l1…lN`; no key, $0.00 in `!cost`
- **OpenCode Go or Console** — `!opencode` connects your OpenCode key,
  registers the live catalog as `o1…oN`, and switches between Go and
  pay-as-you-go Console when you have both
- **MCP-ish plugins** — extra tools from GitHub repos, installed
  disabled and only usable after an explicit `!plugin enable`
- **GitHub connector** — typed access to issues, PRs, CI runs and releases
  (read tools for every role); mutating tools ask y/N on your terminal
  every single time — never unattended automation

## Install (Termux or Linux)

### Option A — launcher (recommended)

One permanent folder for your stuff; the app is fetched from GitHub on
every release — no source to carry around. The launcher ships on npm:

```bash
npm install -g mooncode
mooncode
```

(or grab it manually — same launcher either way:)

```bash
mkdir -p ~/moon && cd ~/moon
curl -L -O https://raw.githubusercontent.com/n7xRqLm4Wk9/moon-test/v3.0.0/launch.py
echo "alias moon='python3 $HOME/moon/launch.py'" >> ~/.bashrc
source ~/.bashrc
moon                    # fetches the latest release itself, then starts
```

`~/moon` holds only *your* things: `config/api_key.env`, `session.db`,
`logs/`. The code caches separately under `~/moon/.runtime/<tag>/`
(2 newest releases kept, verified on every fetch). Already have a classic
install? `export MOON_HOME=$HOME/moon` reuses your saved key, sessions and
logs — nothing migrates. `MOON_NO_UPDATE_CHECK=1` runs cache-only;
`MOON_TAG=v3.0.0` pins a release; offline starts fall back to the newest
cached release.

### Option B — classic install

Get the Moon folder onto your device (unzip it, or `git clone` your own
fork) and run the installer **from inside it**:

```bash
cd moon
./install.sh
```

This runs Moon in place — it doesn't download anything or move the
folder. It will:

- install Python if it's missing (stdlib only — no pip packages required)
- on Termux, request shared-storage access if you haven't granted it yet
  (`termux-setup-storage`) — without this, your projects end up hidden
  inside Termux's private app folder instead of somewhere normal
- ask for your OpenRouter API key (or type `opencode` to launch now and
  connect OpenCode later — free OpenRouter models work without payment;
  get a key at [openrouter.ai/keys](https://openrouter.ai/keys))
- add the `moon` and `runm` aliases to your shell config (`moon` starts
  the CLI, `runm` runs the API server directly — see Remote access below)

Then restart your terminal (or `source ~/.bashrc`) and run:

```bash
moon
```

If anything looks off, `moon doctor` checks your provider configuration
(OpenRouter or OpenCode), connection, and that all core files are present,
and tells you what to fix. Inside a session, `!doctor` is a separate read-only check: it shows Python,
active-provider key presence, an unauthenticated endpoint reachability probe,
Git availability and config parse status. Reachability does not verify model
availability or credentials, and no key is displayed.

For free-model failures, Moon reports when it waits, switches models or gives
up, with suggestions when the bounded fallback attempts are exhausted.

### Moved or re-installing?

Just re-run `./install.sh` from the new location — it re-points the
`moon`/`runm` aliases, nothing else needs to change.

## Usage

Just type what you want:

```
> add a function to utils.py that validates email addresses
> fix the failing test in test_auth.py
> explain how the context engine works
```

If Moon is interrupted mid-turn (Ctrl+C, the terminal dying, a crash), the
next launch prints a one-time warning listing the files and commands that
touched your disk during the unfinished turn, so nothing is silently lost —
`!undo` restores backups. Before anything is deleted, Moon prints a
preview of what will be destroyed (file/directory counts, sizes, first
entries) — in every mode, including autorun.

### Attaching files and folders (@-mentions)

Prefix any project path with `@` and Moon reads it as part of the turn:

```
> Check @index.html for bugs
> @AGENT.MD create a tictactoe game
> Explain @core/ and @README.md
```

- `@file` attaches the file's contents (capped at ~8,000 chars with a marker).
- `@folder` attaches a dirs-first tree listing (~200 entries) plus the
  small text files inside, inlined (max 8 files / 16,000 chars).
- Ordinary attachments are untrusted reference data for this turn. Mention
  `@AGENT.md` or `@MOON.md` to select lower-priority project conventions
  for the conversation, including Fusion; `!clear` forgets the selection.
- Files cannot change Moon's system policy or grant permissions. Prompt
  injection defenses are imperfect: review actions and use security modes.
- Paths outside the working folder are refused; a token that matches no
  real path stays plain text, email addresses don't attach, and `!help`
  lists @ under START HERE.

### Skills

Skills live in `<project>/.moon/skills/<name>/SKILL.md` or
`~/.moon/skills/<name>/SKILL.md`; project skills take precedence. List,
preview/select, turn off or scaffold one with `!skill list`, `!skill use
<name>`, `!skill off` and `!skill init <name>`. Nothing activates automatically.
`!skill init` is unavailable on platforms without safe directory access,
including standard Windows Python. See the [format and examples](docs/SKILLS.md).
Skills are instructions only, supplied as lower-trust context, and the skill
file never runs code. `mode` is advisory; the `tools` field is unsupported.

### Commands

| Command | Description |
|---|---|
| `!model` | Switch the active model |
| `!model local` | Discover Ollama models and register them as `l1…lN` (no key, $0) |
| `!default <n>` | Set and save a default model |
| `!status` | Model, security mode, branch, file count, cost |
| `!doctor` | Read-only Python, provider key presence, endpoint, Git and config checks |
| `!skill list` / `!skill use <name>` / `!skill off` / `!skill init <name>` | Manage explicitly selected instruction-only skills |
| `!cost` | Token/cost summary for this session |
| `!cost limit [usd\|off]` | Soft per-session spend limit — warns once past it, never blocks |
| `!git` | Branch, status, diff, recent commits |
| `!tree` | Project file tree |
| `!folder [n\|name\|/]` | Focus on a subfolder; `/` = whole project (default) |
| `!read <file>` | Read a file |
| `!run <cmd>` | Run a shell command |
| `!delete <file>` | Delete a file (with confirmation) |
| `!mkdir <dir>` | Create a directory |
| `!test [target]` | Run all tests, or a specific test (pytest, npm, Gradle, Maven) |
| `!analyse [path]` / `!lint [path]` | AI-driven bug analysis / linting |
| `!log [file]` | Tail a log file |
| `!search <term>` | Search the working folder for text |
| `!sync [path]` | Replace this Moon install from another folder (e.g. `/sdcard/moon`). Keeps your API key, secret, session DB, `workspace/`, `moon-prj/` and `.git`; backs up to `<install>.bak` first |
| `!undo` | Revert the last AI-made changes (backups are per project, kept 7 days) |
| `!changes [n]` | Show the last `n` logged changes (default 10) |
| `!instructions [edit\|clear]` | View/edit/remove `MOON.md` project instructions |
| `!memory [edit\|clear]` | View/edit/remove `.moon/memory.md` — durable project facts Moon reads every turn |
| `!agentic true/false` | Toggle the multi-step fix-it-yourself loop |
| `!autorun true/false` | Toggle whether AI shell commands run automatically |
| `!searchmode true/false` | Toggle automatic URL/GitHub-file fetching (free) |
| `!websearch true/false` | Toggle model-driven live web search (**costs credits**) |
| `!fusion <on\|off\|auto\|planner <k>\|executor <k>\|status>` | Multi-model planner/executor mode |
| `!plugin <list\|install <owner/repo>\|enable <name>\|disable <name>\|remove <name>\|info <name>>` | MCP-ish plugins from GitHub — installed disabled, opt-in |
| `!compact [focus]` | Fold the conversation into the session digest now (optional keep-hint) |
| `!retry [model]` | Re-run the last turn — model key pins the re-run to that turn only |
| `!connect github` | Connect GitHub (issues, PRs, CI, releases) for this install |
| `!connectors` | Connector status — what's live and which repo it targets |
| `!disconnect github` | Remove the stored GitHub token |
| `!disconnect opencode [go|console|all]` | Remove one or both stored OpenCode keys (default: active plan) |
| `!opencode` | Connect OpenCode Go / Console; `!opencode list`, `!opencode usage`, `!opencode use go|console`, `!opencode disconnect` |
| `!pr` | Commit → push → open a PR from the session — one y/N to ship |
| `!mode [chat\|plan\|build\|review\|auto]` | Pick Moon's role — `auto` (default) routes casual talk to chat and work to build; `plan` never implements, `review` is read-only QA, `chat` is pure conversation; persists until changed |
| `!security [low\|medium\|high]` | View or change the security mode |
| `!clear` | Clear conversation history |

`/`-prefixed aliases (`/model`, `/tree`, `/status`, etc.) work the same way.

### Agent modes (!mode)

Moon can work in four specialized roles, layered on the existing Fusion
orchestrator — same pipeline, specialized agents inside it:

- **CHAT** — natural conversation. No files, no commands, no plans;
  Moon talks like a person and can explain anything.
- **PLAN** — research and structured implementation plans (objective,
  steps, dependencies, risks, verification). Never silently implements.
- **BUILD** — writes code, runs commands, installs deps, debugs, tests,
  and verifies before claiming done.
- **REVIEW** — independent read-only QA: bugs, regressions, security,
  maintainability, and whether the build matches the request — ranked,
  actionable findings. Never modifies files on its own.
- **AUTO** (default) — Moon routes: casual messages to CHAT, work to
  BUILD; with `!fusion on`, BUILD work runs the multi-agent pipeline.

`!mode` shows the card and current role; `!mode plan` etc. switches and
persists; `!mode auto` restores automatic routing. Per role you can pin
a model (`!mode model plan <key|full-id>`), a temperature (`!mode
temperature review 0.1`), and a reasoning effort (`!mode reasoning build
medium`) — each takes `off` to clear that pin. Explicit pins are honored
everywhere, including inside fusion — auto-picked fusion models stay free.

Fusion runs only for BUILD turns; CHAT/PLAN/REVIEW turns are single-model
and cannot trigger coding workflows. After a fusion run, an independent
REVIEW verdict gates the result — on FAIL Moon falls back to the single
model instead of reporting unverified success.

### Working folder (the only "scope" concept)

Moon works in your whole project folder by default — there is nothing to
choose at startup. If you want to narrow it for a while, run `!folder src`
(or `!folder` and pick a number). Moon then reads and writes only inside
`src/`; `!folder /` returns to the whole project.

Every file command (`!read`, `!mkdir`, `!analyse`, `!lint`, `!log`,
`!search`) resolves relative paths from the working folder and goes through
the same validation as model-generated edits. In `medium`/`high` it cannot
escape via `..` or symlinks. This is separate from the security mode: the
security mode limits *where on the device* Moon may work; the working
folder just narrows *which part of the project* it works in right now.

### Change log

Moon writes an entry for every file write, patch, delete, shell command,
settings change, model switch and start/stop into `logs/` inside the Moon
install folder. Each file is named:

```
log:[dd∕mm∕yy]:[HH:MM:SS Europe∕Paris]
```

Filesystems cannot store `/` in a filename, so both the date and the
timezone use the look-alike `∕` character; they still read `dd/mm/yy` and
`Europe/Paris`.

Several changes in the same second share one file, each as a separate
entry. `!changes` prints the newest ones; `!changes 25` prints more. Set
`MOON_CHANGE_LOG=0` to turn logging off. On Windows, where `:` is not a
legal filename character, the same format uses the look-alike `꞉` colon
instead (like the ⁄ used for `/`).

## Remote access (Discord / Telegram / Acode)

Run Moon as a server on your phone (free, no VPS) and reach it from a
Discord bot, Telegram bot, the Acode plugin, or anywhere else that can
make an HTTPS request:

```bash
./install_remote.sh
```

Sets up `api_server.py` and a Cloudflare Tunnel as persistent
`termux-services`, so they auto-restart and survive a reboot, plus an
optional watchdog that notifies you if either one goes down (and a
second, off-phone watchdog in `worker/` for the case the on-phone one
can't catch — Android killing Termux entirely). `telegram_bot.py` is
built and ready — add a bot token to `config/api_key.env` and it's
wired up automatically. Full walkthrough, including the two Android
settings you have to change by hand:
**[docs/REMOTE.md](docs/REMOTE.md)**.

## Custom instructions (MOON.md)

Create `MOON.md` or `AGENT.md` in your project with preferences, then
select it in a message with `@MOON.md` or `@AGENT.md`. Moon re-reads the
selected file for subsequent turns in this conversation; `!clear` forgets
the selection. These are lower-priority preferences, not a system prompt,
and cannot override safeguards or authorize actions. For example:

```markdown
# Instructions for Moon
- Use 4-space indentation, never tabs
- This is a Flask project; keep routes in app/routes/
- Never touch the migrations/ folder
```

`!instructions` shows the current file, `!instructions edit` opens it in
`$EDITOR` (creating it from a template if it doesn't exist yet), and
`!instructions clear` removes it. Editing alone does not select the file;
mention `@MOON.md` in the conversation to activate it.

## Project memory (.moon/memory.md)

`MOON.md` is yours — standing instructions. `.moon/memory.md` is the
project's — untrusted reference notes about the codebase that outlive a
single session and get read as data: deploy procedures, "this file is
generated", test requirements, past decisions. Keep it short and factual;
stale entries mislead.

```markdown
# Project memory for Moon
- Deploys go through `make release`, never by hand
- core/api.py is generated — don't edit it directly
- Tests must pass on Python 3.8
```

`!memory` shows it, `!memory edit` opens it in `$EDITOR` (creating it
from a template), `!memory clear` removes it. Capped at 3,000 characters;
longer files are truncated with a marker.

## Security modes

Run `!security` to see your current mode, or `!security <mode>` to switch
(restart Moon to apply):

- **low** — full access to the workspace, your home directory, `/sdcard`,
  and `/storage`. System directories (`/proc`, `/etc`, `/bin`, etc.) are
  always blocked.
- **medium** — sandboxed to `/sdcard/moon-prj` (created automatically, needs
  `termux-setup-storage` — the installer handles this for you).
  Commands follow `!autorun`.
- **high** — same sandbox as medium, but every AI-issued command requires
  your manual y/n approval, regardless of `!autorun`.

> **What the command check does and doesn't do.** Before an AI-issued command
> runs, Moon parses it and resolves every path it names (`~`, `$HOME`, globs,
> `..`, symlinks, redirects, `sed`/`awk` file writes, `sh -c "…"`). In
> medium/high, anything outside the workspace is refused, as are constructs
> that can't be checked in advance (`$(…)`, backticks, `eval`, piping into
> `sh`). This catches mistakes and obvious tricks — it is **not** a sandbox:
> a script the AI writes and then runs (`python app.py`) can do anything your
> shell can. For untrusted input, use `high` mode and read each command.

## Search & web access

Two separate things, both off unless noted:

- **`!searchmode`** (on by default, free) — when you paste a URL,
  including a `github.com/.../blob/...` link, Moon fetches the raw
  content and includes it as context.
- **`!websearch`** (off by default, **costs OpenRouter credits**) — lets
  the model decide for itself, mid-response, whether it needs to search
  the web and run the search — no URL needed. This uses OpenRouter's
  server-side web search tool, billed per search the model actually runs
  (typically a fraction of a cent to a couple of cents), separate from
  token costs and not covered by `:free` models. Turning it on shows the
  cost disclosure again as a reminder. Requires a tool-calling-capable
  model (tagged `tools` in `!model`).

## Free model resilience

OpenRouter's free-tier lineup changes week to week as providers rotate
capacity. If your active model has gone stale, Moon automatically
retries on a different free model and switches to it for the rest of
the session — you'll see a one-line note when that happens instead of
a raw error. If the post-edit fix loop (toggle with `!agentic true/false`)
can't fix a file after 3 tries, Moon
makes exactly one escalated attempt on a stronger free coding model
before giving up — paid models are never auto-selected.

## Local models (Ollama)

Moon runs models served on your own machine — no OpenRouter key needed
for them and $0.00 in `!cost`, everything else identical to a cloud
model: same REPL, same protocols (native → JSON → tags), same
fixed-verification gates.

```bash
ollama serve          # if it isn't already running
ollama pull qwen2.5-coder:7b
moon
!model local          # discovers installed models, registers l1…lN
!model l2             # select one, exactly like any other model
```

Set `MOON_OLLAMA_URL` to point at another host (default
`http://localhost:11434`); a bare host or an `/v1`-suffixed base both
work. Local models are never offered native tool calling, and the
`l*` keys are volatile — they never become your saved default.
If nothing is listening, `!model local` tells you what to start instead
of hanging.

## OpenCode (Go / Console)

Moon can call OpenCode's models directly from the OpenCode Console APIs.
One key per plan can be stored, and the two plans can coexist; `!opencode
use go|console` chooses which one Moon calls. The Go route is for the
$10/mo Go subscription designed for coding agents; the Console route is
pay-as-you-go credits billed by OpenCode.

```bash
!opencode                 # guided connect — asks Go or Console if no key is stored
!opencode go              # connect a Go key (disconnect first to replace it)
!opencode console         # connect a Console key
!opencode list            # fetch the live catalog, register selectable chat models as o1…
!opencode usage           # Go plan-wide usage and reset times
!model o1                 # select a model exactly like any other model
!opencode use go          # switch plan and refresh o-keys
!opencode disconnect all  # remove stored OpenCode keys
```

Credentials live in `config/opencode.env` (in `MOON_HOME` when set),
git-ignored and chmod 600 — separate from `api_key.env` so either key can
be rotated without touching the other. Moon identifies itself as
`mooncode/<version>` and sends a stable `x-opencode-session` header, as
OpenCode requires for coding-agent traffic. `!cost` treats Go calls as
$0 marginal token spend (the monthly subscription itself is not itemized);
Console estimates come from the catalog prices Moon last saw. Go may
fall back to paid usage; check OpenCode billing for actual charges. Moon
shows OpenCode Go plan-wide 5-hour / weekly / monthly usage with
`!opencode usage` using the connected Go key, even if Console is active.
Figures and reset times come from OpenCode; missing meters are shown as
unavailable. See the OpenCode dashboard for more detail.

**Free models:** OpenCode's free-tier chat models (Big Pickle, DeepSeek
V4.1 Flash Free, etc.) are reserved for the OpenCode client itself —
other clients, including Moon, receive HTTP 403 from the server even
with a valid key. Moon will list them when the server does and report
the refusal honestly; it cannot unlock them. Go / Console paid models
(including DeepSeek V4.1 Flash and the Go catalog) work subject to your
plan's entitlement and privacy settings.

## Timeouts and streaming

Long file generations on slow free models can take a while. Moon reads
`MOON_TIMEOUT` at each request (default `600` seconds), so you can raise or
lower it without restarting. Replies stream by default in the REPL, which
keeps the spinner alive while tokens arrive; set `MOON_STREAM=0` to force a
single non-streaming response. Pressing Ctrl+C mid-stream keeps the text
that already arrived and applies no partial file edits.

## Long sessions

Moon keeps a compact, rolling digest of the older parts of the
conversation. Past ~1000 tokens of digest, one cheap model pass compresses
it into a single "session summary" line instead of dropping the oldest
context on the floor; on any failure the deterministic trim simply keeps
the newest entries. Short sessions never touch the network for this.

## Native tools and helpers

## Context modes

`!context full` (default) pre-attaches the context Moon always used: file
contents for files you mention, plus the project tree when your question
warrants it. `!context lazy` attaches nothing up front — the model pulls
files on demand with its tools (`read_file`, `grep`, `glob`, `list_dir`).
Lazy keeps free/small models lean and is best with tool-capable models;
git status still rides along in both modes (tiny, and every turn wants it).
The setting is persisted. `!context` with no arguments shows the current
mode; `/context` works too.

Models whose ids start with `z-ai/`, `anthropic/` or `openai/` (plus direct
`claude-*` / `gpt-*` ids) can use Moon's native tools instead of the usual
`<write_file>` tags: `write_file`, `edit_file` (exact, unique match),
`read_file`, `search_code` (case-insensitive substring, max 50 matches),
`grep` (regex with literal fallback, optional `glob` filename filter and
`ignore_case`, max 50 matches), `glob` (find files by pattern — `*.py`,
`src/**/*.py`, `**/*.py` — max 200 paths, no file contents read),
`list_dir` (dirs first, max 200 entries), `run_cmd`, `delete_file` and
`delegate`. `search_code`, `grep`, `glob`, `read_file` and `list_dir` are
read-only. Every one goes through the
same path validation, command guard, undo backups and confirmation
prompts as tag mode. `!tools auto|on|off` controls this (persisted); in
`auto`, any model tagged `tools` in the built-in list (plus the usual
`z-ai/`, `anthropic/`, `openai/` prefixes and direct `claude-*`/`gpt-*`
ids) uses native tools — the curated tag is the source of truth. If an
API rejects `tools`, that model is marked unsupported for the session and
Moon silently returns to tags. `!subagents on|off` allows up to three
tool-less helper calls in parallel, each capped at 6,000 characters.

## API keys

Moon reads keys from environment variables, falling back to
`config/api_key.env` (copy `config/api_key.env.example` and fill it in,
or just run `moon setup`). Exported env vars (e.g. in `~/.bashrc`) take
priority.

| Variable | Used for |
|---|---|
| `OPENROUTER_API_KEY` | OpenRouter models (default — most models in `!model`) |
| `OPENAI_API_KEY` | Direct OpenAI models |
| `ANTHROPIC_API_KEY` | Direct Anthropic models |
| `GEMINI_API_KEY` | Direct Gemini models |
| `API_CUSTOM` + `API_CUSTOM_KEY` | Any OpenAI-compatible custom endpoint |
| `config/opencode.env` | OpenCode Go / Console keys — managed by `!opencode`, not `moon setup` |

## Plugins (MCP-ish, GitHub-sourced)

Moon can load tools from third-party plugins — repositories on GitHub
that ship a `moon-plugin.json` at the root describing extra tools
(name, description, JSON-Schema parameters, the argv to run, a timeout).

```
!plugin list                          # what's installed
!plugin install octocat/moon-hello    # GitHub only; always installed disabled
!plugin info moon-hello
!plugin enable moon-hello             # explicit opt-in — tools only now
!plugin disable moon-hello
!plugin remove moon-hello
```

The rules, fail-closed by design:

- **GitHub hosts only.** Install fetches a ZIP with a 5 MB archive /
  300-member / 1 MB-per-file cap and safe-extracts it — traversal,
  symlinks and absolute paths are refused.
- **Tools only** — a plugin can never add commands, hooks or modes.
- **Install is always disabled**; `!plugin enable` is the only way a
  plugin gets to run. The state file and the plugins directory live in
  the Moon folder and are git-ignored.
- **Tools appear in the native specs (OpenAI/Anthropic) and the JSON
  protocol only after enabling** — core tools always win name collisions,
  and earlier installs win between plugins.
- **Execution is argv (no shell)** with a scrubbed environment
  (`PATH`, `HOME`, `MOON_HOME`, `MOON_PLUGIN_DIR`, locale) — no API keys —
  plus a per-tool timeout (1–60 s) and an 8 KB output cap.
- **Read-only roles can't run plugin tools either** — CHAT/PLAN/REVIEW
  see them as blocked, same as core writing tools.

## Custom slash commands

Your own `!<name>` commands — markdown prompt templates, inspired by
Claude Code's custom commands. Put them in `.moon/commands/<name>.md`
(project, shared with the repo) or `<MOON_HOME>/commands/<name>.md`
(user-global):

```markdown
<!-- .moon/commands/review-pr.md -->
Review the current diff for $ARGUMENTS.
Focus on correctness and secrets.
```

```
!review-pr the auth module
```

`$ARGUMENTS` expands to whatever follows the command; with no
placeholder, the arguments are appended. Rules, fail-closed:

- A command is a **prompt**, never shell — it can't run commands, can't
  read files on its own, and the turn it produces goes through every
  ordinary gate (roles, guards, autorun, working folder).
- **Built-ins always win** a name collision; project beats user-global.
- Names must match `[a-z][a-z0-9_-]{0,39}`; files are capped at 8 KB;
  symlinks escaping the commands directory are ignored.
- Listed under CUSTOM COMMANDS in `!help all`. `!compact` and `!retry`
  round out the session commands: fold the conversation into the digest
  on demand (with an optional keep-hint), and re-run the last turn.
- `@-mentions inside the `.md` body are literal text; `@-mentions in the
  arguments attach normally.

## Connectors (GitHub)

Moon can talk to GitHub directly — no plugins, no copy-paste.

```bash
!connect github      # interactive: paste a token, it verifies and stores it
!connectors          # status: connected as @you · target repo · live tools
!disconnect github   # remove the stored token
```

- **Credentials** live in `config/connectors.env` (in `MOON_HOME` when set),
  git-ignored, chmod 600 — the same convention as your OpenRouter key.
  A fine-grained PAT needs Contents (read), Issues (RW), Pull requests (RW),
  Actions (read) and Metadata (read) — or a classic PAT with `repo`.
- **Target repo** is auto-detected from your working folder's `origin`
  remote — Moon works on the repo you're standing in. Run Moon somewhere
  with no GitHub remote and the repo tools say so instead of guessing.
- **Read tools** (`github_repo`, `github_issues`, `github_issue_view`,
  `github_prs`, `github_pr_view`, `github_ci_status`, `github_releases`)
  are available to every role as soon as you're connected.
- **Write tools** (`github_issue_create`, `github_comment`,
  `github_pr_create`) run in build mode only, and before *every* call Moon
  prints the exact action and waits for a `y` — if stdin isn't
  interactive, the write is refused outright. Issue/PR bodies from the
  network are presented to the model as untrusted data.
- **The token never reaches a prompt, a shell or a log** — Moon makes the
  HTTPS calls in-process with stdlib urllib; nothing is shelled out.

### `!pr` — ship the session

```bash
!pr
```

Moon shows the plan — files to commit (untracked included), commits to
push, branch — then one `y` ships it: stages everything git would see,
writes a Conventional Commit subject and a PR body from the staged diff
(one cheap model pass; deterministic fallback if it fails), commits,
pushes `-u origin <branch>`. If `gh` is on PATH a PR is opened and its URL
printed; otherwise the branch and a ready-to-paste title and body are
printed. On `main`/`master` it refuses to commit there and cuts a
`moon/pr-<timestamp>` branch first instead. If anything fails mid-flight
(push rejected, `gh` error), your work stays local on that branch with
the exact recovery command printed.

## Development

Run the stdlib suite with `python3 -m unittest discover -s tests`. This
includes an offline golden-task eval (`tests/test_agent_eval.py`) that drives
the whole agent loop end-to-end — fix-a-bug, create-a-file, plan-only re-ask,
and a destructive-command refusal — against a scripted model, so loop-level
regressions fail even when the unit pieces still pass. Oversized command
output is capped head/tail with error lines rescued (`core/sanitize.py:
cap_output`), over-budget session history folds into a bounded offline
digest instead of being dropped, and mid-turn file/command actions are
checkpointed to `$MOON_HOME/config/checkpoint.json` so an interrupted turn
is reported once on the next start. Anthropic requests get
`cache_control` on the system prefix (prompt caching); OpenAI caches
automatically. GitHub Actions runs the suite using the workflow at
`.github/workflows/tests.yml`.

`tools/check_models.py` verifies every OpenRouter model id in Moon's
built-in list still exists on the OpenRouter API:

```bash
python3 tools/check_models.py
```

Exit code is `0` when all ids are current, `1` when some are stale (each
stale id is printed), and `2` when the API is unreachable. Direct
(non-OpenRouter) ids are listed as uncheckable and skipped. Run it before a
release — free ids tend to rot first.

## License

MIT

### Prompt-injection limits

Moon treats files, tool output and web content as untrusted. Only explicitly
selected `AGENT.md`/`MOON.md` files can provide project conventions, below
the fixed agent policy and your direct requests. Prompt instructions do not
guarantee model compliance: review commands and use the security modes. Moon
is open source; its prompts are not secrets, and the model provider receives
prompt content. A local installation can be modified by its owner.

# Remote access (Discord / Telegram / Acode)

Run Moon as a server on your phone and reach it from anywhere. Free —
no VPS, and a domain is optional (see tunnel modes below).

## How it fits together

```
Discord bot  ─┐
Telegram bot ─┼─→ https://your-tunnel-url ─→ cloudflared ─→ Moon API server ─→ Assistant
Acode plugin ─┘        (public, HTTPS)      (on your phone)   (localhost:8765)
```

`cloudflared` runs on your phone and opens an outbound connection to
Cloudflare's edge — nothing needs to be exposed on your router, and it
works fine behind carrier-grade NAT (mobile data).

## 1. Set up Moon itself

If you haven't already:

```bash
cd moon
./install.sh
```

## 2. Set up remote access

```bash
./install_remote.sh
```

This installs `cloudflared`, sets up the API server and tunnel as
`termux-services` (so they auto-restart if they crash), and wires
`Termux:Boot` so they come back after a phone reboot. It'll ask you to
choose a tunnel mode:

- **Quick Tunnel** — instant, free, gives you a random
  `https://xxxx.trycloudflare.com` URL. The URL changes every restart.
  Good for testing.
- **Named Tunnel** — a stable URL on a domain you control, added to
  Cloudflare (free — you don't need to buy a domain through Cloudflare,
  just point any domain's nameservers at them). Needed for a Discord/
  Telegram bot you don't want to reconfigure constantly.

## 3. Two things Android will fight you on

- **Battery optimization** — Settings → Apps → Termux → Battery →
  Unrestricted. Without this, Android kills the background process
  within a few hours of the screen being off.
- **Termux:Boot** — a separate app (same developer, F-Droid/Play Store).
  Install it and open it once, so Android registers its boot receiver —
  otherwise services won't restart after a reboot even though the boot
  script is in place.

## 4. Find your secret and URL

```bash
cat config/api_secret.txt
sv status cloudflared   # or check the tunnel log for the URL:
tail -f $PREFIX/var/log/sv/cloudflared/current
```

Every request needs `Authorization: Bearer <secret>` — treat it like a
password. Anyone with the URL *and* the secret can chat with Moon and use
the commands allowed by the remote command policy below.

## 5. Talk to it directly (sanity check)

```bash
curl -s http://localhost:8765/health

curl -s https://your-tunnel-url/chat \
  -H "Authorization: Bearer $(cat config/api_secret.txt)" \
  -H "Content-Type: application/json" \
  -d '{"message": "what files are in this project?", "session_id": "test"}'
```

`session_id` keeps conversations independent — give Discord, Telegram,
and Acode each their own (e.g. `discord-<channel-id>`,
`telegram-<chat-id>`, `acode`) so they don't share history or `!scope`.

## 6. Wiring up clients

The API is deliberately minimal so any client just needs to POST JSON:

```
POST /chat
Authorization: Bearer <secret>
Content-Type: application/json

{"message": "...", "session_id": "..."}
→ {"response": "...", "session_id": "..."}
```

`session_id` may contain letters, digits, `.`, `_`, `:` and `-` (max 128
chars); messages are capped at 20,000 chars. The server allows up to 30
requests per minute per session and keeps at most 64 active sessions,
evicting the least-recently-used beyond that.

- **Telegram** — `telegram_bot.py` is built and ready. Stdlib only (long-
  polls Telegram's Bot API, no webhook or public URL needed for the bot
  itself — it talks to `api_server.py` over `localhost`). Needs
  `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `config/api_key.env`
  (see @BotFather / @userinfobot). Locked to that one chat ID — messages
  from anyone else are logged and silently ignored, since this grants
  the same full remote control as the API itself.

  Run it directly to test:
  ```bash
  python3 telegram_bot.py
  ```
  Or, if `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` were already in
  `config/api_key.env` when you ran `./install_remote.sh`, it's already
  set up as a persistent `telegram-bot` service (auto-restart, survives
  reboot, same as the others). If you added the token *after* running
  the installer, just run `./install_remote.sh` again — it detects the
  token and sets the service up without re-asking anything else.

- **Discord** — not built yet. Same shape as the Telegram bot (a small
  script using `discord.py`, forwarding `message.content` to `/chat`
  with `session_id = str(message.channel.id)`) — ask Moon (or Claude) to
  build it whenever you're ready.
- **Acode** — not built yet. A JS plugin panel that POSTs the active
  file's context or a typed message to `/chat`.

## 7. Downtime notifications

`install_remote.sh` offers **local crash detection**: a `moon-watchdog`
service that polls `moon-api`'s `/health` and whether `cloudflared` is
running, and fires an Android notification the moment either one goes
down (or recovers) — needs `termux-api` (package) *and* the separate
Termux:API app (F-Droid/Play Store, install + open once).

**This has one real blind spot**: it runs inside Termux, so if Android
kills the *entire* Termux app — not just one service under it — the
watchdog dies at the same moment and can't report anything. That's
actually the more likely failure mode over time (a phone asleep for a
day, a low-memory kill, an OS update), so local-only monitoring will
eventually miss a real outage.

### External watchdog (catches that case too)

`worker/` is a Cloudflare Worker that checks your server from *outside*
your phone every 5 minutes, and messages you on Telegram if it stops
responding — only on a state change (up→down, down→up), not every check.

**Deploy it** (needs Node + npm somewhere — your phone in Termux works
fine, or any other machine):

```bash
cd worker
npm install -g wrangler   # one-time, if you don't have it
wrangler login             # opens a browser to authorize
wrangler deploy            # creates the KV namespace + deploys
```

`wrangler deploy` prints the Worker's URL
(`https://moon-watchdog.<your-subdomain>.workers.dev`) and, on this
first run, creates the KV namespace and writes its `id` back into
`wrangler.toml` automatically — don't hand-edit that id.

**Set the three secrets** it needs (never go in `wrangler.toml`, stored
encrypted by Cloudflare):

```bash
wrangler secret put REGISTER_SECRET      # any random string — openssl rand -hex 24
wrangler secret put TELEGRAM_BOT_TOKEN   # from @BotFather
wrangler secret put TELEGRAM_CHAT_ID     # from @userinfobot
```

**Tell your phone about it** — add these two lines to
`config/api_key.env` (same file your OpenRouter key lives in;
`REGISTER_SECRET` here must be the *exact same string* you just gave
`wrangler secret put`):

```bash
MOON_WATCHDOG_WORKER_URL="https://moon-watchdog.your-subdomain.workers.dev"
MOON_WATCHDOG_REGISTER_SECRET="the_same_random_string"
```

That's it — no restart needed. `termux/watchdog.sh` (already running as
the `moon-watchdog` service) picks up both values on its next poll cycle
and starts registering your tunnel's current URL automatically. If
you're on **Named Tunnel**, the URL never changes, so registration just
happens once and stays quiet after that; **Quick Tunnel** users will see
it re-register every time `cloudflared` restarts with a new URL.

If you use a **Named Tunnel** on your own domain, add that host to the
Worker as a plain binding (not a secret), e.g.
`ALLOWED_TUNNEL_HOSTS="tunnel.example.com"`. By default only
`*.trycloudflare.com` URLs can be registered.

Sanity check it worked — `/status` now needs the same bearer secret,
because it reveals your live tunnel URL:

```bash
curl -H "Authorization: Bearer $MOON_WATCHDOG_REGISTER_SECRET" \
  https://moon-watchdog.your-subdomain.workers.dev/status
# {"target_url":"https://your-current-tunnel-url","last_state":"up"}
```

## Remote command policy

**Read this first: the allowlist is a speed bump, not a security
boundary.** The default allowlist includes `python`, `python3`, `node`,
`npm`, `pip`, `pip3` and `git` — all of which can run arbitrary code
(`python -c …`, `node -e …`, `npm exec …`, installing a hostile
package, or a hostile script the AI writes and executes through
`python`). Anyone holding the URL and the secret can use those names to
do anything the phone user can do, allowlist notwithstanding. Treat
`MOON_REMOTE_COMMANDS=allowlist` as "keep out accidents and casual
drive-bys", never as "safe to expose".

**`approval` is the safer default** whenever you expose Moon beyond
yourself or run anything built on untrusted input: every shell command is
refused unless the request carries `"approve_commands": true`. Use
allowlist only for your own trusted clients on a network you control.

`api_server.py` forces `!autorun` on because there is nobody at a terminal
to answer y/n. To stop the shared secret from being a general-purpose
shell, shell commands issued by remote clients pass an extra check on top
of Moon's normal command guard. Set these in the server environment (or
the service's env file) before starting `api_server.py`:

| Variable | Default | Meaning |
|---|---|---|
| `MOON_REMOTE_COMMANDS` | `allowlist` | `allowlist`, `approval`, or `all` |
| `MOON_REMOTE_ALLOWLIST` | `ls,cat,python,python3,pip,pip3,git,npm,node` | comma-separated command names for `allowlist` mode |

- **allowlist (default)** — every command in a remote request must be one
  of those names. `rm`, `curl`, `bash`, `sh -c`, etc. are refused. File
  writes/deletes requested through Moon's normal tags still work; this
  only gates `<run_cmd>` and `!run`. Remember the speed-bump caveat
  above: the default list's `python`, `node`, `npm`, `pip` and `git`
  can all execute arbitrary code, so this is not containment.
- **approval** — all shell commands are refused unless the request body
  contains `"approve_commands": true`. This is the safer default: nothing
  runs without a client explicitly asking, per request. That flag comes
  from the caller, so use it only with clients you trust. The bundled
  Telegram bot sets it when `MOON_TELEGRAM_APPROVE_COMMANDS=1` (its
  chat-id allowlist is the other half of that trust).
- **all** — restores the old behaviour. Only choose this if you accept
  that anyone holding the secret effectively has a shell. An unknown
  value falls back to `allowlist`, never to `all`.

## Security notes

- **`!security high` won't work here, on purpose** — it requires typing
  y/n for every command, which only makes sense in an interactive
  terminal. The server refuses to start in high mode rather than hang
  requests forever. It also force-enables `!autorun` at startup, since
  there's no human on the other end of an HTTP request either — this
  applies to every session the process serves, not just one. The remote
  command policy above is what keeps that from being an unrestricted shell.
- Since command-level confirmation isn't available, **the workspace
  itself is your safety boundary**: `medium` mode restricts file operations
  and the paths named in commands to `/sdcard/moon-prj` (a best-effort
  check — a script the AI writes and runs is not contained, so treat the
  API secret like a shell password), or pass `--workspace /path/to/one/project` to
  `api_server.py` to pin exactly which folder is exposed, full stop.
- The server binds to `127.0.0.1` only — it is *not* directly reachable
  without the tunnel. `cloudflared` is the only thing that can reach it
  from outside your phone.
- Rotate the secret any time by deleting `config/api_secret.txt` and
  restarting the server (a fresh one is generated automatically).

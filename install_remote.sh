#!/bin/bash
# Moon Remote Access Installer
#
# Sets up everything needed to reach Moon from Discord/Telegram/Acode/
# anywhere: the API server as a persistent Termux service, and a
# Cloudflare Tunnel exposing it with a public HTTPS URL.
#
# Run this AFTER ./install.sh, from inside the Moon folder:
#   ./install_remote.sh
#
# Termux-only — the systemd/launchd equivalent for regular Linux is out
# of scope here since the whole point of this script is phone-as-server.

set -uo pipefail

CY="\033[38;2;157;92;255m"
GRN="\033[32m"
DIM="\033[90m"
RED="\033[31m"
YL="\033[33m"
WB="\033[97m"
RST="\033[0m"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo -e "\n${CY}  Moon Remote Access Setup${RST}\n"

if [ ! -d "/data/data/com.termux" ]; then
    echo -e "${RED}  ✗ this script is Termux-only${RST}"
    echo -e "${DIM}  (it sets up termux-services + Termux:Boot, which only exist on Termux —"
    echo -e "   for a regular Linux box, just run api_server.py under systemd/tmux/screen)${RST}\n"
    exit 1
fi

if [ ! -f "$SCRIPT_DIR/api_server.py" ]; then
    echo -e "${RED}  ✗ api_server.py not found next to this script${RST}"
    echo -e "${DIM}  run this from inside the Moon folder${RST}\n"
    exit 1
fi

# ── 1. cloudflared ────────────────────────────────────────────────────────────
echo -e "${DIM}  · checking cloudflared...${RST}"
if ! command -v cloudflared &>/dev/null; then
    pkg install -y cloudflared || {
        echo -e "${RED}  ✗ pkg install cloudflared failed${RST}"
        echo -e "${DIM}    check your Termux package mirror (pkg update) and re-run${RST}\n"
        exit 1
    }
fi
echo -e "${GRN}  ✓ cloudflared $(cloudflared --version 2>&1 | head -1 | awk '{print $3}')${RST}"

# ── 2. termux-services (for auto-restart + boot persistence) ─────────────────
echo -e "${DIM}  · checking termux-services...${RST}"
NEEDED_FRESH_INSTALL=false
if ! command -v sv-enable &>/dev/null; then
    NEEDED_FRESH_INSTALL=true
    pkg install -y termux-services || {
        echo -e "${YL}  ⚠ termux-services install failed — you can still run things manually,${RST}"
        echo -e "${YL}    but they won't restart on crash or survive a reboot${RST}"
    }
fi

# termux-services' own README says to "restart your shell so the service
# daemon is started" — the daemon (runsvdir, which actually supervises
# services) normally only launches via a hook on shell login, so a fresh
# install within THIS SAME live session won't have it running yet. Every
# sv-enable/sv up call below would fail with "unable to change to service
# directory: file does not exist" until that happens. Rather than making
# the person close and reopen Termux mid-setup, start it here directly if
# it isn't already running — guarded so this can't launch a duplicate on
# a re-run where it's already active.
if [ "$NEEDED_FRESH_INSTALL" = true ] || ! pgrep -f "runsvdir.*var/service" >/dev/null 2>&1; then
    runsvdir "$PREFIX/var/service" >/dev/null 2>&1 &
    disown 2>/dev/null || true
    sleep 1   # give it a moment to actually start supervising before sv-enable calls below
    echo -e "${GRN}  ✓ service supervisor started${RST}"
fi

# ── 3. Choose tunnel mode ──────────────────────────────────────────────────────
echo -e "\n${WB}  Tunnel mode:${RST}"
echo -e "  ${CY}1${RST}) Quick Tunnel  — instant, free, random *.trycloudflare.com URL"
echo -e "     ${DIM}(URL changes every time cloudflared restarts — fine to start with)${RST}"
echo -e "  ${CY}2${RST}) Named Tunnel  — stable URL on your own domain"
echo -e "     ${DIM}(requires a domain added to Cloudflare — needed for a permanent Discord/Telegram target)${RST}"
printf "  choose [1/2]: "
read -r TUNNEL_MODE
TUNNEL_MODE="${TUNNEL_MODE:-1}"

PORT="${MOON_API_PORT:-8765}"

if [ "$TUNNEL_MODE" = "2" ]; then
    echo -e "\n${DIM}  · this opens a browser login — grant Termux access to your Cloudflare account${RST}"
    cloudflared tunnel login
    printf "  tunnel name (e.g. moon): "
    read -r TUNNEL_NAME
    TUNNEL_NAME="${TUNNEL_NAME:-moon}"
    cloudflared tunnel create "$TUNNEL_NAME"
    TUNNEL_ID=$(cloudflared tunnel list | grep "$TUNNEL_NAME" | awk '{print $1}')
    printf "  hostname to route (e.g. moon.yourdomain.com): "
    read -r TUNNEL_HOST
    cloudflared tunnel route dns "$TUNNEL_NAME" "$TUNNEL_HOST"

    mkdir -p "$HOME/.cloudflared"
    cat > "$HOME/.cloudflared/config.yml" <<EOF
tunnel: $TUNNEL_ID
credentials-file: $HOME/.cloudflared/$TUNNEL_ID.json
ingress:
  - hostname: $TUNNEL_HOST
    service: http://localhost:$PORT
  - service: http_status:404
EOF
    TUNNEL_CMD="cloudflared tunnel run $TUNNEL_NAME"
    PUBLIC_URL="https://$TUNNEL_HOST"
    echo -e "${GRN}  ✓ named tunnel configured: $PUBLIC_URL${RST}"
else
    TUNNEL_CMD="cloudflared tunnel --url http://localhost:$PORT"
    PUBLIC_URL="(printed by cloudflared on start — check the tunnel log)"
    echo -e "${GRN}  ✓ quick tunnel mode selected${RST}"
fi

# ── 4. Generate termux-services run files (paths baked in — same idea as ─────
#      install.sh's alias generation, since a service file can't rely on
#      the interactive shell's env vars) ──────────────────────────────────────
if command -v sv-enable &>/dev/null; then
    echo -e "\n${DIM}  · installing services...${RST}"

    mkdir -p "$PREFIX/var/service/moon-api/log"
    ln -sf "$PREFIX/share/termux-services/svlogger" "$PREFIX/var/service/moon-api/log/run"
    cat > "$PREFIX/var/service/moon-api/run" <<EOF
#!$PREFIX/bin/sh
cd "$SCRIPT_DIR" || exit 1
export MOON_API_PORT="$PORT"
exec python3 api_server.py
EOF
    chmod +x "$PREFIX/var/service/moon-api/run"

    mkdir -p "$PREFIX/var/service/cloudflared/log"
    ln -sf "$PREFIX/share/termux-services/svlogger" "$PREFIX/var/service/cloudflared/log/run"
    cat > "$PREFIX/var/service/cloudflared/run" <<EOF
#!$PREFIX/bin/sh
exec $TUNNEL_CMD
EOF
    chmod +x "$PREFIX/var/service/cloudflared/run"

    sv-enable moon-api 2>/dev/null || true
    sv-enable cloudflared 2>/dev/null || true

    echo -e "${GRN}  ✓ services installed (moon-api, cloudflared)${RST}"
    echo -e "${DIM}    they'll restart automatically if they crash${RST}"

    # ── Crash/downtime notifications (optional) ──────────────────────────────
    echo -e "\n${WB}  Get a phone notification if moon-api or cloudflared go down?${RST}"
    echo -e "${DIM}  (requires the termux-api package + the separate Termux:API app —"
    echo -e "  same developer, install from WHICHEVER SOURCE you got Termux itself"
    echo -e "  from. They're signature-locked to match — F-Droid Termux needs"
    echo -e "  Termux:API from F-Droid too, mixing sources fails to install)${RST}"
    printf "  [y/N]: "
    read -r WANT_WATCHDOG
    if [ "$WANT_WATCHDOG" = "y" ] || [ "$WANT_WATCHDOG" = "Y" ]; then
        command -v termux-notification &>/dev/null || pkg install -y termux-api

        echo -e "${DIM}  · sending a test notification (10s timeout)...${RST}"
        # termux-notification talks to the separate Termux:API app over an
        # Android broadcast and waits for a reply. If that app isn't
        # installed, or is installed but has never been opened once, the
        # request can sit waiting indefinitely instead of erroring — which
        # previously hung this entire script with no way forward but
        # Ctrl+C. `timeout` guarantees this step always terminates either
        # way, and we report which one happened immediately, rather than
        # a hint tucked in afterward that's easy to miss if it hung.
        if timeout 10 termux-notification --title "Moon" \
            --content "Watchdog test — if you see this, notifications work" 2>/dev/null; then
            echo -e "${GRN}  ✓ sent — check your notification shade${RST}"
        else
            echo -e "${YL}  ⚠ timed out or failed — Termux:API app likely isn't installed/opened${RST}"
            echo -e "${DIM}    (installing the termux-api PACKAGE alone isn't enough — you also"
            echo -e "    need the separate Termux:API APP, opened at least once)${RST}"
            echo -e "${DIM}    the watchdog service still gets installed below; fix this and run:"
            echo -e "    ${CY}sv down moon-watchdog && sv up moon-watchdog${RST}${DIM} whenever ready${RST}"
        fi

        mkdir -p "$PREFIX/var/service/moon-watchdog/log"
        ln -sf "$PREFIX/share/termux-services/svlogger" "$PREFIX/var/service/moon-watchdog/log/run"
        cat > "$PREFIX/var/service/moon-watchdog/run" <<EOF
#!$PREFIX/bin/sh
export MOON_API_PORT="$PORT"
exec sh "$SCRIPT_DIR/termux/watchdog.sh"
EOF
        chmod +x "$PREFIX/var/service/moon-watchdog/run"
        sv-enable moon-watchdog 2>/dev/null || true
        echo -e "${GRN}  ✓ watchdog installed${RST}"
        echo -e "${YL}  ⚠ this only catches a service crashing while Termux itself stays"
        echo -e "    alive. If Android kills the whole Termux app, this dies with it —"
        echo -e "    see docs/REMOTE.md for the external (Cloudflare Worker) watchdog"
        echo -e "    that catches that case too.${RST}"
    fi

    # ── Telegram bot (optional, only if already configured) ──────────────────
    # Doesn't prompt for the token here — it belongs in config/api_key.env,
    # not typed into a setup wizard where it'd be easy to fat-finger and
    # hard to correct. If it's already there (from following docs/REMOTE.md
    # beforehand), set it up as a service automatically; otherwise just
    # point at how to add it, and this can be run again after.
    if grep -q "TELEGRAM_BOT_TOKEN" "$SCRIPT_DIR/config/api_key.env" 2>/dev/null && \
       grep -q "TELEGRAM_CHAT_ID" "$SCRIPT_DIR/config/api_key.env" 2>/dev/null; then
        echo -e "\n${DIM}  · TELEGRAM_BOT_TOKEN found — setting up the Telegram bot service...${RST}"
        mkdir -p "$PREFIX/var/service/telegram-bot/log"
        ln -sf "$PREFIX/share/termux-services/svlogger" "$PREFIX/var/service/telegram-bot/log/run"
        cat > "$PREFIX/var/service/telegram-bot/run" <<EOF
#!$PREFIX/bin/sh
cd "$SCRIPT_DIR" || exit 1
export MOON_API_PORT="$PORT"
exec python3 telegram_bot.py
EOF
        chmod +x "$PREFIX/var/service/telegram-bot/run"
        sv-enable telegram-bot 2>/dev/null || true
        echo -e "${GRN}  ✓ telegram-bot installed${RST}"
        echo -e "${DIM}    message your bot on Telegram once it's up (sv up telegram-bot)${RST}"
    else
        echo -e "\n${DIM}  · Telegram bot: not configured yet (no TELEGRAM_BOT_TOKEN in"
        echo -e "    config/api_key.env) — add it and re-run this script to set up the"
        echo -e "    service, see docs/REMOTE.md${RST}"
    fi
else
    echo -e "\n${YL}  ⚠ termux-services unavailable — skipping persistent services${RST}"
    echo -e "${DIM}    run these manually instead (e.g. in separate tmux panes):${RST}"
    echo -e "    ${CY}python3 api_server.py${RST}"
    echo -e "    ${CY}$TUNNEL_CMD${RST}"
fi

# ── 5. Termux:Boot, so services survive a phone reboot ───────────────────────
if [ -d "$HOME/.termux/boot" ] || command -v termux-info &>/dev/null; then
    mkdir -p "$HOME/.termux/boot"
    cat > "$HOME/.termux/boot/start-services.sh" <<EOF
#!$PREFIX/bin/sh
termux-wake-lock
sv-enable moon-api 2>/dev/null
sv-enable cloudflared 2>/dev/null
sv-enable moon-watchdog 2>/dev/null
exec runsvdir -P "$PREFIX/var/service"
EOF
    chmod +x "$HOME/.termux/boot/start-services.sh"
    echo -e "${GRN}  ✓ boot script installed${RST}"
    echo -e "${YL}  ⚠ this only runs if the Termux:Boot app is installed${RST}"
    echo -e "${DIM}    (separate app — same developer, get it from F-Droid/Play Store,"
    echo -e "    open it once after installing so Android registers the boot receiver)${RST}"
fi

# ── 6. Battery optimization reminder ──────────────────────────────────────────
echo -e "\n${YL}  ⚠ one manual step Android won't let scripts do for you:${RST}"
echo -e "${DIM}  Settings → Apps → Termux → Battery → set to \"Unrestricted\"${RST}"
echo -e "${DIM}  Without this, Android will eventually kill the server in the background,"
echo -e "  usually within a few hours of the screen being off.${RST}"

# ── Done ───────────────────────────────────────────────────────────────────────
echo -e "\n${GRN}  ✓ remote access configured${RST}"
echo -e "${DIM}  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RST}"
if command -v sv-enable &>/dev/null; then
    SVCS="moon-api cloudflared"
    [ -d "$PREFIX/var/service/moon-watchdog" ] && SVCS="$SVCS moon-watchdog"
    [ -d "$PREFIX/var/service/telegram-bot" ] && SVCS="$SVCS telegram-bot"
    echo -e "  Start now: ${CY}sv up $SVCS${RST}"
    echo -e "  Check:     ${CY}sv status $SVCS${RST}"
    echo -e "  Logs:      ${CY}tail -f \$PREFIX/var/log/sv/moon-api/current${RST}"
else
    echo -e "  Start manually — see commands above"
fi
echo -e "  URL: ${WB}$PUBLIC_URL${RST}"
echo -e "  Secret: in ${WB}config/api_secret.txt${RST} — every request needs this"
echo -e "${DIM}  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RST}\n"

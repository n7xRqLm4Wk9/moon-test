#!/data/data/com.termux/files/usr/bin/sh
# Moon local watchdog — polls moon-api and cloudflared, fires an Android
# notification the moment either one goes down (or comes back). Also
# self-registers the current tunnel URL with an external Cloudflare
# Worker watchdog, if one is configured — see docs/REMOTE.md, section 7.
#
# LIMITATION, read this: this script runs as a Termux service. If Android
# kills the *entire* Termux app (not just one service under it), this
# watchdog dies too and can't report anything — same fate as what it's
# watching. It only catches "a service under a still-alive Termux crashed
# or was slow to start". For the "Termux itself got killed" case, you
# need something running off the phone — the worker/ Worker + this
# script's self-registration below is exactly that.
#
# Requires: pkg install termux-api  +  the separate Termux:API app
# (installed once from F-Droid/Play Store, same developer as Termux).

PORT="${MOON_API_PORT:-8765}"
CHECK_INTERVAL=30   # seconds between checks — frequent enough to notice
                     # fast, not so tight it noticeably drains battery

# install_remote.sh always invokes this script with an absolute path
# baked in ("$SCRIPT_DIR/termux/watchdog.sh"), so $0 is reliable here
# specifically because of how it's launched — this isn't a general-
# purpose "find my own path" trick.
MOON_HOME="$(dirname "$(dirname "$0")")"

# Pull in MOON_WATCHDOG_WORKER_URL / MOON_WATCHDOG_REGISTER_SECRET if
# they've been added to config/api_key.env — both optional. Sourcing a
# plain KEY="value" file like this is fine; it's the same format the
# Python side already reads.
[ -f "$MOON_HOME/config/api_key.env" ] && . "$MOON_HOME/config/api_key.env"

# State files track the last known status so we only notify on a
# transition (up->down or down->up), not on every single poll while
# something stays down — nobody wants a notification every 30s for hours.
STATE_DIR="$HOME/.moon_watchdog"
mkdir -p "$STATE_DIR"
API_STATE_FILE="$STATE_DIR/api_state"
TUNNEL_STATE_FILE="$STATE_DIR/tunnel_state"
REGISTERED_URL_FILE="$STATE_DIR/registered_url"

notify() {
    # $1 = title, $2 = content, $3 = priority (default high)
    termux-notification \
        --title "$1" \
        --content "$2" \
        --priority "${3:-high}" \
        --id "moon-watchdog" 2>/dev/null
}

check_and_report() {
    name="$1"           # human label, e.g. "moon-api"
    state_file="$2"
    is_up="$3"           # "1" if currently up, "0" if down

    prev="$(cat "$state_file" 2>/dev/null || echo "1")"  # assume up on first run — avoid a false "down" alert on watchdog startup

    if [ "$is_up" != "$prev" ]; then
        if [ "$is_up" = "0" ]; then
            notify "⚠ Moon: $name is down" "Stopped responding as of $(date '+%H:%M')" "max"
        else
            notify "✓ Moon: $name is back up" "Recovered at $(date '+%H:%M')" "low"
        fi
    fi
    echo "$is_up" > "$state_file"
}

register_tunnel_url() {
    # No-op unless the external watchdog is actually configured.
    [ -z "$MOON_WATCHDOG_WORKER_URL" ] && return
    [ -z "$MOON_WATCHDOG_REGISTER_SECRET" ] && return

    # Quick Tunnel prints its assigned URL in cloudflared's own startup
    # banner; termux-services' svlogger captures that to this log. Named
    # Tunnel users don't need any of this (their URL never changes), so
    # a miss here is expected and silently skipped for them.
    log_file="$PREFIX/var/log/sv/cloudflared/current"
    [ -f "$log_file" ] || return

    current_url="$(grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$log_file" | tail -1)"
    [ -z "$current_url" ] && return

    last_registered="$(cat "$REGISTERED_URL_FILE" 2>/dev/null || echo "")"
    [ "$current_url" = "$last_registered" ] && return  # nothing changed, skip the network call

    resp="$(curl -s -m 10 -o /dev/null -w '%{http_code}' \
        -X POST "$MOON_WATCHDOG_WORKER_URL/register" \
        -H "Authorization: Bearer $MOON_WATCHDOG_REGISTER_SECRET" \
        -H "Content-Type: application/json" \
        -d "{\"url\":\"$current_url\"}")"

    if [ "$resp" = "200" ]; then
        echo "$current_url" > "$REGISTERED_URL_FILE"
        echo "registered new tunnel URL with external watchdog: $current_url"
    else
        echo "failed to register tunnel URL (HTTP $resp) — will retry next cycle"
    fi
}

echo "moon-watchdog started, checking every ${CHECK_INTERVAL}s"

while true; do
    # moon-api: authoritative check via its own /health endpoint —
    # if this responds, the server is genuinely serving requests, not
    # just "a process exists".
    if curl -s -m 5 -o /dev/null -w '' "http://127.0.0.1:$PORT/health"; then
        api_up="1"
    else
        api_up="0"
    fi
    check_and_report "moon-api" "$API_STATE_FILE" "$api_up"

    # cloudflared: process-presence check. This only confirms the tunnel
    # process is alive on-device, not that the public URL is actually
    # reachable from the internet — that's what the external watchdog
    # layer (registered below) is for.
    if pgrep -f "cloudflared tunnel" >/dev/null 2>&1; then
        tunnel_up="1"
    else
        tunnel_up="0"
    fi
    check_and_report "cloudflared" "$TUNNEL_STATE_FILE" "$tunnel_up"

    register_tunnel_url

    sleep "$CHECK_INTERVAL"
done

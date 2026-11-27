#!/bin/bash
# Moon Installer
#
# Run this FROM INSIDE the Moon folder (wherever you unzipped or cloned
# it — this script uses its own location, not a fixed path, so Moon can
# live anywhere):
#
#   cd moon
#   ./install.sh
#
# This does NOT download anything — it sets up Moon to run from right
# here. Move the folder later and just re-run install.sh to update the
# `moon`/`runm` aliases.

# Deliberately not `set -e`: a single non-critical step failing (e.g. one
# package manager entry that's already installed) shouldn't silently kill
# the whole script partway through with no explanation. Each step below
# reports its own status; only genuinely fatal problems (no Python) exit.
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

echo -e "\n${CY}  Installing Moon...${RST}\n"

# ── Sanity check: are we actually inside a Moon checkout? ───────────────────────
if [ ! -f "$SCRIPT_DIR/main.py" ] || [ ! -d "$SCRIPT_DIR/ai" ] || [ ! -d "$SCRIPT_DIR/core" ]; then
    echo -e "${RED}  ✗ install.sh must be run from inside the Moon folder${RST}"
    echo -e "${DIM}  (couldn't find main.py / ai/ / core/ next to this script —"
    echo -e "   did you cd into the extracted moon/ folder first?)${RST}\n"
    exit 1
fi

# ── Detect environment: Termux vs regular Linux ────────────────────────────────
IS_TERMUX=false
if [ -n "${PREFIX:-}" ] && [ -d "/data/data/com.termux" ]; then
    IS_TERMUX=true
elif [ -d "/data/data/com.termux" ]; then
    IS_TERMUX=true
fi

if [ "$IS_TERMUX" = true ]; then
    echo -e "${DIM}  · detected: Termux on Android${RST}"
else
    echo -e "${DIM}  · detected: Linux${RST}"
fi

# ── Dependencies ────────────────────────────────────────────────────────────────
# Moon's own code is Python stdlib only (see requirements.txt) — python3
# and git are all that's actually required. curl is only needed if you
# later ask Moon to shell out to it; not required for Moon itself.
echo -e "${DIM}  · checking dependencies...${RST}"

if [ "$IS_TERMUX" = true ]; then
    if ! command -v python &>/dev/null; then
        echo -e "${DIM}    installing python...${RST}"
        pkg install -y python || echo -e "${YL}    ⚠ pkg install python failed — install it manually and re-run${RST}"
    fi
    if ! command -v git &>/dev/null; then
        pkg install -y git || echo -e "${YL}    ⚠ pkg install git failed (optional — only needed for !git){RST}"
    fi
else
    if ! command -v python3 &>/dev/null; then
        if command -v apt-get &>/dev/null; then
            sudo apt-get install -y python3 git
        elif command -v dnf &>/dev/null; then
            sudo dnf install -y python3 git
        elif command -v yum &>/dev/null; then
            sudo yum install -y python3 git
        elif command -v pacman &>/dev/null; then
            sudo pacman -S --noconfirm python git
        else
            echo -e "${YL}  ⚠ no known package manager found, and python3 isn't on PATH${RST}"
            echo -e "${DIM}    install Python 3.8+ yourself, then re-run this script${RST}"
        fi
    fi
fi

# ── Termux shared storage permission ─────────────────────────────────────────────
# Moon's default (medium/high) security mode sandboxes your projects into
# a folder on shared storage (/sdcard/moon-prj). Without this one-time
# permission grant, that folder silently isn't reachable and Moon falls
# back to putting your projects inside its own install directory instead
# — which works, but isn't where most people expect their files to be,
# and previously happened with zero explanation.
if [ "$IS_TERMUX" = true ]; then
    if [ ! -d "$HOME/storage/shared" ]; then
        echo -e "\n${WB}  Moon needs one-time access to shared storage${RST}"
        echo -e "${DIM}  (so your projects land in a normal, visible folder — not hidden"
        echo -e "  inside Termux's private app storage)${RST}"
        termux-setup-storage 2>/dev/null || true
        echo -e "${DIM}  · if a permission popup appeared, grant it, then press Enter${RST}"
        read -r _ || true
        if [ -d "$HOME/storage/shared" ]; then
            echo -e "${GRN}  ✓ storage access granted${RST}"
        else
            echo -e "${YL}  ⚠ still not detected — you can grant it later by running${RST}"
            echo -e "${DIM}    termux-setup-storage${RST}${YL}, then restart Moon${RST}"
        fi
    else
        echo -e "${GRN}  ✓ shared storage already accessible${RST}"
    fi
fi

# ── Determine Python command ──────────────────────────────────────────────────
if command -v python3 &>/dev/null; then
    PYTHON_CMD="python3"
elif command -v python &>/dev/null; then
    PYTHON_CMD="python"
else
    echo -e "\n${RED}  ✗ Python not found — this is required, can't continue${RST}"
    echo -e "${DIM}  install Python 3.8+ and re-run ./install.sh${RST}\n"
    exit 1
fi
echo -e "${DIM}  · using $($PYTHON_CMD --version 2>&1)${RST}"

# ── Set up API key (interactive) ──────────────────────────────────────────────
ENV_FILE="$SCRIPT_DIR/config/api_key.env"
mkdir -p "$SCRIPT_DIR/config"
if [ -f "$ENV_FILE" ] && grep -q "OPENROUTER_API_KEY=" "$ENV_FILE" 2>/dev/null \
   && ! grep -q "your_openrouter_api_key_here" "$ENV_FILE" 2>/dev/null; then
    echo -e "${GRN}  ✓ API key already configured${RST}"
else
    echo -e "\n${WB}  OpenRouter API key required (get one free at openrouter.ai/keys)${RST}"
    echo -e "${DIM}  you can skip this and run 'moon setup' later instead${RST}"
    printf "${CY}  Enter your API key (or press Enter to skip): ${RST}"
    read -r API_KEY || true
    if [ -n "${API_KEY:-}" ]; then
        echo "OPENROUTER_API_KEY=\"$API_KEY\"" > "$ENV_FILE"
        chmod 600 "$ENV_FILE" 2>/dev/null || true
        echo -e "${GRN}  ✓ API key saved${RST}"
    else
        echo -e "${DIM}  · skipped — run 'moon setup' to configure later${RST}"
    fi
fi

# ── Install the `moon` and `runm` commands ──────────────────────────────────
echo -e "${DIM}  · setting up the 'moon' and 'runm' commands...${RST}"

SHELL_RC="$HOME/.bashrc"
[ -n "${ZSH_VERSION:-}" ] && [ -f "$HOME/.zshrc" ] && SHELL_RC="$HOME/.zshrc"

# Strip any previous Moon aliases (from this or an older install) before
# adding fresh ones, so re-running install.sh after moving the folder —
# or after this alias layout changed — doesn't leave stale/duplicate
# entries pointing at an old location.
if [ -f "$SHELL_RC" ]; then
    # NOTE: grep -v exits 1 (not 0) when it filters out every single line
    # of input — which happens whenever $SHELL_RC contains *only* Moon's
    # aliases and nothing else. Deliberately not chaining `mv` with `&&`
    # on grep's exit code for that reason: it would silently skip the mv
    # in exactly that case, leaving stale aliases in place.
    grep -v -e "alias runm=" -e "alias moon=" "$SHELL_RC" > "${SHELL_RC}.moon_tmp" 2>/dev/null
    mv "${SHELL_RC}.moon_tmp" "$SHELL_RC" 2>/dev/null || true
fi

{
    echo ""
    echo "# Moon Terminal IDE"
    echo "alias moon='$PYTHON_CMD \"$SCRIPT_DIR/main.py\"'"
    echo "# Moon API server (see install_remote.sh / docs/REMOTE.md) — runs it"
    echo "# directly in the foreground; 'sv up moon-api' is the persistent,"
    echo "# auto-restarting way to run the same thing if you've set that up."
    echo "alias runm='$PYTHON_CMD \"$SCRIPT_DIR/api_server.py\"'"
} >> "$SHELL_RC"

export PATH="$PATH:$SCRIPT_DIR"

# ── Done ───────────────────────────────────────────────────────────────────────
echo -e "\n${GRN}  ✓ Moon installed successfully!${RST}"
echo -e "${DIM}  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RST}"
echo -e "  Running from: ${WB}$SCRIPT_DIR${RST}"
echo -e "  Restart your terminal (or run: ${CY}source $SHELL_RC${RST}) then:"
echo -e "    ${CY}moon${RST}         start Moon"
echo -e "    ${CY}moon setup${RST}   (re)configure your API key"
echo -e "    ${CY}moon doctor${RST}  check everything is working"
echo -e "    ${CY}moon update${RST}  check GitHub for a newer Moon"
echo -e "${DIM}    ${CY}runm${RST}${DIM}         run the API server directly (see ./install_remote.sh"
echo -e "                for the persistent, auto-restarting version)${RST}"
echo -e "${DIM}  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RST}\n"

# Try to make `moon`/`runm` available immediately in this same shell too
source "$SHELL_RC" 2>/dev/null || true

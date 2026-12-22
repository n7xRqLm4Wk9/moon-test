#!/usr/bin/env python3
from __future__ import annotations  # keep PEP 604/585 annotations 3.8-safe
import sys, os, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config.settings import WORKSPACE_DIR, load_security_mode, _find_or_create_sandbox, storage_reachable, APP_VERSION
from ai.assistant import Assistant
from ai.router import get_active_model, FreeModelsExhausted
from ai.roles import normalize_mode, role_label
from ai.openrouter_client import test_connection, _load_env_file, ModelUnavailableError
from core.session_store import SessionStore
from core.change_logger import ChangeLogger
from core.theme import ACCENT as CY, DIM, TEXT as WB, ACCENT as OR, OK as GRN, ERR as RED, WARN as YL, RST

BANNER = f"""\
{CY}  Moon{RST} {DIM}· AI Terminal IDE · v{APP_VERSION}{RST}
{DIM}  Say what you want changed. Type !help for commands.{RST}"""

WELCOME_EXAMPLES = (
    "add a function to utils.py that validates email addresses",
    "fix the failing tests",
    "what does this project do?",
)

# ── Required Python packages (all stdlib in Moon's case) ────────────────────────
REQUIRED_PACKAGES = []  # Moon uses only stdlib — no pip packages required

# ── Core files that must exist for Moon to function ─────────────────────────────
def _runtime_files() -> list[str]:
    """Every runtime Python module Moon ships, relative to the install root.

    Generated from the tree so doctor cannot go green when a newly added
    module is missing from an installation."""
    root = os.path.dirname(os.path.abspath(__file__))
    files = ["main.py", "api_server.py", "telegram_bot.py"]
    for dirname in ("ai", "core", "config"):
        base = os.path.join(root, dirname)
        for name in sorted(os.listdir(base)):
            if name.endswith(".py"):
                files.append(f"{dirname}/{name}")
    return files


CORE_FILES = _runtime_files()


def _opencode_ready() -> bool:
    try:
        from core.opencode import status
        st = status()
        return bool(st.get("go_connected") or st.get("console_connected"))
    except Exception:
        return False


def explain_error(exc: BaseException) -> str:
    """Turn common API failures into a next step a new user can actually take."""
    if isinstance(exc, FreeModelsExhausted):
        return str(exc)
    if isinstance(exc, PermissionError):
        return "the provider rejected the key — re-check the active provider (`moon setup` for OpenRouter, `!opencode` for OpenCode)"
    if isinstance(exc, ConnectionError):
        return "no internet — check your connection and try again"
    if isinstance(exc, ModelUnavailableError):
        return "that model isn't available right now — try !model"
    msg = str(exc).lower()
    if "api key missing" in msg or ("api key" in msg and "not set" in msg):
        return "no API key yet — run `moon setup`"
    if "model" in msg and "unavailable" in msg:
        return "that model isn't available right now — try !model"
    return str(exc)


def normalize_api_key(raw: str) -> str:
    """Accept keys pasted with quotes, spaces or a 'Bearer ' prefix."""
    key = (raw or "").strip()
    if key[:1] in ('"', "'") and key[-1:] == key[:1]:
        key = key[1:-1].strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return key


def parse_args():
    p = argparse.ArgumentParser(
        prog="moon",
        description="Moon — AI Terminal IDE powered by OpenRouter or OpenCode",
    )
    p.add_argument("--workspace", "-w", default=None,
                    help="Override workspace dir (bypasses security-mode sandboxing)")
    p.add_argument("--version", "-V", action="version",
                    version=f"Moon v{APP_VERSION}",
                    help="Print the installed Moon version and exit")
    sub = p.add_subparsers(dest="subcommand")
    sub.add_parser("setup", help="Interactive setup: configure API key and test connection")
    sub.add_parser("doctor", help="Diagnose: check API key, connection, packages, files")
    sub.add_parser("update", help="Check GitHub for a newer Moon and install it (asks first)")
    return p.parse_args()


def get_prompt(assistant):
    """`[Auto Free . build] folder >` — mode, model tier and the role the
    next/last turn resolves to, then the working folder."""
    label = assistant.scope or os.path.basename(assistant.workspace) or "project"
    try:
        mode = normalize_mode(assistant.session.get_setting("mode", "chat"))
    except Exception:
        mode = "chat"
    model_id = (get_active_model() or "").lower()
    tier = "Free" if (model_id.endswith(":free")
                      or model_id in ("openrouter/owl-alpha", "openrouter/free")) else "Paid"
    if mode == "auto":
        role = getattr(assistant, "_active_role", "build") or "build"
        segment = f"Auto {tier} . {role}"
    else:
        segment = f"{role_label(mode).title()} {tier}"
    return f"{DIM}[{segment}]{RST} {OR}{label}{RST} {WB}>{RST} "


def resolve_workspace(explicit: str | None) -> tuple[str, str]:
    """Return (workspace_path, security_mode)."""
    mode = load_security_mode()
    if explicit:
        return os.path.abspath(explicit), mode
    if mode in ("medium", "high"):
        return _find_or_create_sandbox(), mode
    return WORKSPACE_DIR, mode


def show_welcome_once(store=None) -> None:
    """One-time starter prompts. A persisted flag stops this becoming noise."""
    store = store or SessionStore()
    if store.get_setting("seen_welcome") is True:
        return
    print(f"{DIM}  try one of these:{RST}")
    for i, example in enumerate(WELCOME_EXAMPLES, 1):
        print(f"  {DIM}{i}.{RST} {WB}{example}{RST}")
    print()
    try:
        store.set_setting("seen_welcome", True)
    except Exception:
        pass


def show_working_folder(assistant) -> None:
    """Show the single folder Moon works in. No launch-time picker: the
    project folder is the default, and `!folder` is opt-in."""
    here = os.path.relpath(assistant.root, assistant.workspace)
    label = "the whole project" if here == "." else here
    hint = ""
    if here == "." and assistant.scanner.count_files() > 0:
        # A beginner should never be asked to choose a scope at launch.
        hint = f" {DIM}(Enter = work on the whole project){RST}"
    print(f"{DIM}  working folder: {WB}{label}{RST}{hint}  "
          f"{DIM}(change with !folder, reset with !folder /){RST}")


# ── moon setup ──────────────────────────────────────────────────────────────────
def mark_setup_complete(store=None) -> None:
    """Record that onboarding finished successfully.

    Without this flag, a device whose only state is an API key looks
    "first launch" forever: run_setup() never touched SessionStore, so
    every `moon` re-ran the wizard and its connection test.
    """
    try:
        (store or SessionStore()).set_setting("setup_complete", True)
    except Exception:
        pass


def run_setup():
    """Interactive setup: ask for OpenRouter API key, write it to
    config/api_key.env, test the connection with a real API call."""
    print()
    print(BANNER)
    print(f"\n{CY}  ┌─ Setup {'─'*42}┐{RST}")
    print(f"{CY}  │{RST}  {WB}Moon Setup{RST}")
    print(f"{CY}  └{'─'*48}┘{RST}\n")

    moon_root = os.path.dirname(os.path.abspath(__file__))
    moon_home = os.environ.get("MOON_HOME") or moon_root
    env_path = os.path.join(moon_home, "config", "api_key.env")

    # Check if key already exists
    _load_env_file()
    existing_key = os.environ.get("OPENROUTER_API_KEY", "")

    if existing_key and existing_key != "your_openrouter_api_key_here":
        print(f"{GRN}  ✓ OpenRouter API key already configured{RST}")
        print(f"{DIM}  Testing connection...{RST}")
        ok, msg = test_connection()
        if ok:
            print(f"{GRN}  ✓ {msg}{RST}")
            mark_setup_complete()
            print(f"\n{GRN}  ✓ Setup complete!{RST} {DIM}Type 'moon' to start.{RST}\n")
            return
        else:
            print(f"{RED}  ✗ Connection failed: {msg}{RST}")
            print(f"{DIM}  Let's reconfigure your API key.{RST}\n")

    # OpenCode-only installs are valid. Ask anyway so `moon setup` can also add
    # an OpenRouter key later; Enter keeps the existing OpenCode configuration.
    opencode_ready = _opencode_ready()
    if opencode_ready:
        print(f"{GRN}  ✓ OpenCode is already configured{RST}")
        print(f"{DIM}  Press Enter to keep it, or paste an OpenRouter key to add that too.{RST}")
    else:
        print(f"{WB}  Get your free API key at: {CY}https://openrouter.ai/keys{RST}")
        print(f"{DIM}  Prefer OpenCode? Type {WB}opencode{RST}{DIM} — launch now, then run {WB}!opencode{RST}")
    print()
    try:
        api_key = input(f"{CY}  Enter your OpenRouter API key (or 'opencode'): {RST}").strip()
    except (KeyboardInterrupt, EOFError):
        print(f"\n{DIM}  Setup cancelled.{RST}")
        sys.exit(0)
    if opencode_ready and not api_key:
        mark_setup_complete()
        print(f"{GRN}  ✓ Setup complete with OpenCode{RST} {DIM}— use !opencode list and !model o1.{RST}\n")
        return
    if api_key.lower() in ("opencode", "open code", "skip"):
        mark_setup_complete()
        if opencode_ready:
            print(f"{GRN}  ✓ Setup complete with OpenCode{RST} {DIM}— use !opencode list and !model o1.{RST}\n")
        else:
            print(f"{GRN}  ✓ OpenCode path selected{RST}")
            print(f"{DIM}  Launch Moon, run {WB}!opencode{RST}{DIM} to choose Go or Console, then {WB}!model o1{RST}{DIM}.{RST}\n")
        return

    api_key = normalize_api_key(api_key)
    if not api_key:
        print(f"{DIM}  No key entered. You can add it later to config/api_key.env{RST}")
        sys.exit(0)
    if not api_key.startswith("sk-or-"):
        print(f"{YL}  ⚠ that doesn't look like an OpenRouter key (should start with sk-or-).{RST}")
        print(f"{DIM}  Free models need no card — a free key still starts sk-or-.{RST}\n")
    else:
        print(f"{DIM}  free models need no card — you're good to go.{RST}\n")

    # Write to config/api_key.env
    os.makedirs(os.path.dirname(env_path), exist_ok=True)
    with open(env_path, "w") as f:
        f.write(f'OPENROUTER_API_KEY="{api_key}"\n')
    # The file holds a credential; don't leave it readable by other users.
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass  # e.g. a filesystem without chmod (FAT/sdcard)

    # Set in environment for the test
    os.environ["OPENROUTER_API_KEY"] = api_key

    print(f"\n{GRN}  ✓ API key saved to config/api_key.env{RST}")
    print(f"{DIM}  Testing connection to OpenRouter...{RST}")

    ok, msg = test_connection()
    if ok:
        print(f"{GRN}  ✓ {msg}{RST}")
        mark_setup_complete()
        print(f"\n{GRN}  ✓ Setup complete!{RST} {DIM}Type 'moon' to start.{RST}\n")
    else:
        print(f"{RED}  ✗ Connection failed: {msg}{RST}")
        print(f"{DIM}  Check your API key at https://openrouter.ai/keys{RST}")
        print(f"{DIM}  You can re-run setup with: moon setup{RST}\n")
        sys.exit(1)


# ── moon doctor ─────────────────────────────────────────────────────────────────
def run_doctor():
    """Diagnose Moon's environment: API key, connection, packages, files."""
    print()
    print(BANNER)
    print(f"\n{CY}  ┌─ Doctor {'─'*40}┐{RST}")
    print(f"{CY}  │{RST}  {WB}Moon Doctor — Diagnostics{RST}")
    print(f"{CY}  └{'─'*48}┘{RST}\n")

    moon_root = os.path.dirname(os.path.abspath(__file__))
    all_ok = True

    # 1. API key check — OpenRouter or an OpenCode connection
    _load_env_file()
    api_key = os.environ.get("OPENROUTER_API_KEY", "")
    opencode_ready = _opencode_ready()
    if api_key and api_key != "your_openrouter_api_key_here":
        print(f"  {GRN}✓{RST} {WB}API key{RST} {DIM}— OPENROUTER_API_KEY is set{RST}")
    elif opencode_ready:
        print(f"  {GRN}✓{RST} {WB}Provider{RST} {DIM}— OpenCode is configured (OpenRouter not required){RST}")
    else:
        print(f"  {RED}✗{RST} {WB}Provider{RST} {DIM}— OPENROUTER_API_KEY not set and OpenCode not connected{RST}")
        print(f"    {DIM}run: moon setup, or connect OpenCode with !opencode{RST}")
        all_ok = False

    # 2. Connection check (OpenRouter only; OpenCode has !opencode status)
    if api_key and api_key != "your_openrouter_api_key_here":
        print(f"  {DIM}· testing OpenRouter connection...{RST}", end="", flush=True)
        ok, msg = test_connection()
        if ok:
            print(f"\r  {GRN}✓{RST} {WB}Connection{RST} {DIM}— {msg}{RST}")
        else:
            print(f"\r  {RED}✗{RST} {WB}Connection{RST} {DIM}— {msg}{RST}")
            all_ok = False
    elif opencode_ready:
        print(f"  {GRN}✓{RST} {WB}Connection{RST} {DIM}— skipped (OpenCode configured; run !opencode status inside Moon){RST}")
    else:
        print(f"  {RED}✗{RST} {WB}Connection{RST} {DIM}— skipped (no provider configured){RST}")
        all_ok = False

    # 3. Python packages check
    missing_packages = []
    for pkg in REQUIRED_PACKAGES:
        try:
            __import__(pkg)
        except ImportError:
            missing_packages.append(pkg)

    if not missing_packages:
        print(f"  {GRN}✓{RST} {WB}Packages{RST} {DIM}— all required packages available{RST}")
    else:
        print(f"  {RED}✗{RST} {WB}Packages{RST} {DIM}— missing: {', '.join(missing_packages)}{RST}")
        all_ok = False

    # 4. Core files check
    missing_files = []
    for f in CORE_FILES:
        fpath = os.path.join(moon_root, f)
        if not os.path.exists(fpath):
            missing_files.append(f)

    if not missing_files:
        print(f"  {GRN}✓{RST} {WB}Core files{RST} {DIM}— all {len(CORE_FILES)} files present{RST}")
    else:
        print(f"  {RED}✗{RST} {WB}Core files{RST} {DIM}— missing {len(missing_files)} file(s):{RST}")
        for f in missing_files:
            print(f"    {RED}·{RST} {DIM}{f}{RST}")
        all_ok = False

    # 5. Session store check
    try:
        session = SessionStore()
        session.get("doctor_test", None)
        print(f"  {GRN}✓{RST} {WB}Session store{RST} {DIM}— SQLite cache working{RST}")
    except Exception as e:
        print(f"  {RED}✗{RST} {WB}Session store{RST} {DIM}— error: {e}{RST}")
        all_ok = False

    # 6. Install flavor — launcher (mooncode) vs classic install
    from config.settings import MOON_HOME
    install_root = os.path.dirname(os.path.abspath(__file__))
    if os.environ.get("MOON_RUNTIME"):
        print(f"  {GRN}✓{RST} {WB}Install{RST} {DIM}— mooncode launcher{RST}")
        print(f"    {DIM}code: {install_root}  (versioned cache — safe to delete){RST}")
        print(f"    {DIM}state: {MOON_HOME}  (api key, sessions, logs){RST}")
    else:
        print(f"  {GRN}✓{RST} {WB}Install{RST} {DIM}— classic install{RST}")
        print(f"    {DIM}code + state: {install_root}{RST}")

    # Summary
    print()
    if all_ok:
        print(f"  {GRN}✓ All checks passed — Moon is ready!{RST}\n")
    else:
        print(f"  {RED}✗ Some checks failed — see above{RST}")
        print(f"  {DIM}  run 'moon setup' to fix API key issues{RST}\n")


# ── First-launch detection ──────────────────────────────────────────────────────
def is_first_launch(session=None) -> bool:
    """Detect if this is the first time Moon is launched on this device.

    `setup_complete` is the authoritative flag; the other two checks are
    kept so installs upgraded from older Moon versions (which never wrote
    the flag) don't re-run onboarding if they already have local state.
    """
    try:
        session = session or SessionStore()
        if session.get_setting("setup_complete") is True:
            return False
        last = session.last_project()
        has_settings = session.get_setting("security_mode") is not None
        return last is None and not has_settings
    except Exception:
        return False


def main():
    args = parse_args()

    # Handle subcommands
    if args.subcommand == "setup":
        run_setup()
        return
    if args.subcommand == "doctor":
        run_doctor()
        return
    if args.subcommand == "update":
        from core import updater
        sys.exit(updater.force_update())

    # Auto-update: one cached GitHub check per day. Silent, non-blocking,
    # consent-based — MOON_NO_UPDATE_CHECK=1 disables it entirely.
    try:
        from core import updater
        if updater.maybe_prompt() == "updated":
            os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)] + sys.argv[1:])
    except Exception:
        pass

    # First-launch: run setup automatically
    if is_first_launch():
        print(f"\n{DIM}  Welcome to Moon! Let's get you set up.{RST}")
        run_setup()
        # After setup, continue to normal launch

    workspace, mode = resolve_workspace(args.workspace)
    os.makedirs(workspace, exist_ok=True)

    assistant = Assistant(workspace, security_mode=mode)
    assistant.change_logger.log(
        "session", "Moon started",
        f"security={mode} · workspace={workspace}",
        workspace=workspace,
    )

    print()
    print(BANNER)
    if mode in ("medium", "high") and not args.workspace and not storage_reachable():
        print(f"\n{YL}  ⚠ shared storage isn't accessible yet{RST}")
        print(f"{DIM}  on Termux, run: {WB}termux-setup-storage{RST}{DIM}, grant the")
        print(f"  permission, then restart Moon. Until then your project folder")
        print(f"  lives inside Moon's own install dir, not on shared storage:{RST}")
    print(f"\n{DIM}  workspace : {WB}{workspace}{RST}")
    print(f"{DIM}  security  : {OR}{mode}{RST}")
    if assistant.load_custom_instructions().strip():
        print(f"{DIM}  MOON.md   : present · select with @MOON.md{RST}")
    print(f"{DIM}  changes   : {WB}{ChangeLogger.LOG_DIR}{RST}")
    print(f"{DIM}  !changes shows recent activity · !help lists everything{RST}\n")

    show_welcome_once()
    show_working_folder(assistant)
    print()

    while True:
        try:
            user_input = input(get_prompt(assistant)).strip()
        except (KeyboardInterrupt, EOFError):
            assistant._log_change("session", "Moon stopped")
            print(f"\n{DIM}  goodbye.{RST}")
            sys.exit(0)

        if not user_input: continue
        if user_input.lower() in ("exit","quit","!exit","!quit"):
            assistant._log_change("session", "Moon stopped")
            print(f"{DIM}  goodbye.{RST}")
            sys.exit(0)

        try:
            pre_changes = len(assistant.undo._manifest)
            response = assistant.chat(user_input)
            changed = len(assistant.undo._manifest) - pre_changes
            if response:
                print(f"\n{response}\n")
            # Contextual footer: only shown when this turn actually wrote
            # or deleted something, since that's the only time there's
            # anything to "accept" or undo. Previously a static
            # "accept edits · esc to interrupt" line — copied from
            # Claude Code's chrome — printed after every single response,
            # including !help and !status, with no accept/reject step
            # for it to actually refer to.
            if changed > 0:
                print(f"{DIM}  {changed} file change{'s' if changed != 1 else ''} this turn "
                      f"· !undo to revert{RST}")
        except PermissionError as e:
            print(f"\n{WB}  {explain_error(e)}{RST}\n")
        except ConnectionError as e:
            print(f"\n{WB}  {explain_error(e)}{RST}\n")
        except ModelUnavailableError as e:
            print(f"\n{WB}  {explain_error(e)}{RST}\n")
        except OSError as e:
            # EnvironmentError (missing key) lands here. PermissionError is
            # caught above, so this stays a distinct, actionable message.
            print(f"\n{WB}  {explain_error(e)}{RST}\n")
        except Exception as e:
            print(f"\n{WB}  {explain_error(e)}{RST}\n")

if __name__ == "__main__":
    main()
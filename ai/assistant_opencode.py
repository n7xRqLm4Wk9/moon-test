"""OpenCode command handlers."""
from __future__ import annotations
import sys
from ai.router import register_opencode_models
from core.theme import ACCENT, DIM, OK as GRN, ERR as RED, WARN as YL, RST, TEXT as WB
CY = ACCENT


def _opencode_help(self) -> str:
    return (f"{DIM}  usage: !opencode                     — status / guided connect{RST}\n"
            f"{DIM}  !opencode go                     — connect an OpenCode Go key{RST}\n"
            f"{DIM}  !opencode console                — connect a Console (pay-as-you-go) key{RST}\n"
            f"{DIM}  !opencode use go|console         — switch the active plan{RST}\n"
            f"{DIM}  !opencode list                   — list models as o1… and !model o1{RST}\n"
            f"{DIM}  !opencode usage                  — show Go usage limits{RST}\n"
            f"{DIM}  !opencode disconnect [go|console|all]{RST}")


def _opencode_status(self) -> str:
    import core.opencode as oc
    st = oc.status()
    active = st["active_plan"]
    lines = [f"{ACCENT}  OpenCode{RST}"]
    for plan, label in (("go", "Go ($10/mo subscription)"),
                        ("console", "Console (pay-as-you-go)")):
        connected = st[f"{plan}_connected"]
        dot = f"{GRN}●{RST}" if connected else f"{DIM}○{RST}"
        current = f" {YL}active{RST}" if plan == active else ""
        state = f"{DIM}connected{RST}" if connected else f"{DIM}not connected{RST}"
        lines.append(f"  {dot} {plan:<8}{state}{current}  {DIM}{label}{RST}")
    lines.append(f"        endpoint {DIM}{st['api_root']}{RST}")
    lines.append(f"        file     {DIM}{st['env_path']}{RST}")
    lines.append(f"{DIM}  !opencode list fetches the live catalog for the active plan{RST}")
    lines.append(f"{DIM}  free-tier chat models are OpenCode-only — other clients get HTTP 403{RST}")
    if not (st["go_connected"] or st["console_connected"]):
        lines.append(f"{DIM}  no key yet — run {WB}!opencode{RST}{DIM} to connect one{RST}")
    else:
        lines.append(f"{DIM}  !opencode use go|console to switch · !opencode disconnect to remove{RST}")
    return "\n".join(lines)


def _opencode_prompt_plan(self) -> str | None:
    print(f"{ACCENT}  Connect OpenCode{RST}")
    print(f"{DIM}  Moon can use OpenCode's Go subscription and Console pay-as-you-go models.{RST}")
    print(f"{WB}  1.{RST} OpenCode Go     {DIM}$10/mo — included usage for coding agents (recommended){RST}")
    print(f"{WB}  2.{RST} OpenCode Console {DIM}pay-as-you-go — credits billed per token{RST}")
    if not sys.stdin.isatty():
        return None
    try:
        choice = input(f"{CY}  choose [1]: {RST}").strip().lower() or "1"
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if choice in ("1", "go"):
        return "go"
    if choice in ("2", "console", "payg", "console payg"):
        return "console"
    print(f"{YL}  unknown choice — pick 1 for Go or 2 for Console{RST}")
    return None


def _opencode_connect(self, plan: str | None) -> str:
    import core.opencode as oc
    plan = (plan or "").strip().lower()
    if plan not in oc.PLANS:
        return f"{DIM}  usage: !opencode go|console{RST}"
    existing = oc.key_for(plan)
    if existing:
        other = "console" if plan == "go" else "go"
        return (f"{GRN}  OpenCode {plan} already connected{RST}\n"
                f"{DIM}  !opencode use {plan} if you want it active{RST}\n"
                f"{DIM}  !opencode console / !opencode go connect the other key{RST}\n"
                f"{DIM}  active plan: {oc.active_plan()} · other: {other}{RST}\n"
                f"{DIM}  !opencode disconnect {plan} to replace it{RST}")
    if plan == "go":
        print(f"{DIM}  subscribe at https://opencode.ai/console — OpenCode Go{RST}")
        print(f"{DIM}  Go works from Moon with a stable x-opencode-session header{RST}")
    else:
        print(f"{DIM}  add credits at https://opencode.ai/console — Console pay-as-you-go{RST}")
        print(f"{DIM}  free-tier chat models remain reserved for the OpenCode client{RST}")
    if not sys.stdin.isatty():
        return f"{RED}  !opencode needs a terminal — it reads a key from stdin{RST}"
    import getpass
    try:
        key = getpass.getpass(f"{CY}  paste OpenCode {plan} API key (hidden): {RST}").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return f"{DIM}  no key entered — nothing changed{RST}"
    except Exception:
        try:
            key = input(f"{CY}  paste OpenCode {plan} API key: {RST}").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return f"{DIM}  no key entered — nothing changed{RST}"
        except Exception:
            print()
            return f"{DIM}  no key entered — nothing changed{RST}"
    key = oc.normalize_key(key)
    if not key:
        return f"{DIM}  no key entered — nothing changed{RST}"
    ok, msg = oc.verify_key(plan, key)
    if not ok:
        return f"{RED}  key rejected: {msg}{RST} {DIM}— nothing saved{RST}"
    oc.save_connection(plan, key)
    self._log_change("connector", f"connected opencode {plan}")
    tail = f"{DIM}  {msg}{RST}"
    # Connecting changes the active plan; old o-keys belong to the previous catalog.
    from ai.router import _opencode_results
    _opencode_results.clear()
    oc.clear_catalog_metadata()
    models, err = oc.list_models(plan, key)
    if err:
        return (f"{GRN}  ✓ OpenCode {plan} connected{RST}\n"
                f"{DIM}  key saved to {oc.opencode_path()} (chmod 600){RST}\n"
                f"{tail}\n"
                f"{YL}  couldn't fetch the model list: {err}{RST}\n"
                f"{DIM}  try again with !opencode list{RST}")
    selectable = oc.selectable_models(models, limit=30)
    register_opencode_models(selectable)
    return (f"{GRN}  ✓ OpenCode {plan} connected and active{RST}\n"
            f"{DIM}  key saved to {oc.opencode_path()} (chmod 600){RST}\n"
            f"{DIM}  {msg}{RST}\n"
            + oc.format_models(models, plan, limit=30) + "\n"
            f"{DIM}  Moon sends its own User-Agent and x-opencode-session header, per OpenCode's client rules{RST}")


def _opencode_list(self) -> str:
    import core.opencode as oc
    from ai.router import register_opencode_models
    plan = oc.active_plan()
    models, err = oc.list_models()
    if err:
        return f"{RED}  ✗ {err}{RST}"
    selectable = oc.selectable_models(models, limit=30)
    register_opencode_models(selectable)
    return f"{DIM}{oc.format_models(models, plan, limit=30)}{RST}"


def _opencode_use(self, plan: str) -> str:
    import core.opencode as oc
    from ai.router import register_opencode_models, _opencode_results
    if plan not in oc.PLANS:
        return f"{DIM}  usage: !opencode use go|console{RST}"
    if oc.set_active_plan(plan):
        self._log_change("setting", f"opencode plan → {plan}")
        # oN keys are plan-specific catalog positions. Refresh them so a
        # switch never leaves Console requests using a Go ordering (or
        # vice versa).
        oc.clear_catalog_metadata()
        models, err = oc.list_models(plan)
        if err:
            _opencode_results.clear()
            return (f"{GRN}  ✓ OpenCode active plan →{RST} {WB}{plan}{RST}\n"
                    f"{YL}  couldn't refresh the {plan} catalog: {err}{RST}\n"
                    f"{DIM}  selection keys were cleared — run !opencode list{RST}")
        selectable = oc.selectable_models(models, limit=30)
        register_opencode_models(selectable)
        return (f"{GRN}  ✓ OpenCode active plan →{RST} {WB}{plan}{RST}\n"
                f"{DIM}  catalog refreshed — {len(selectable)} selectable model(s) as o1…{RST}")
    return f"{RED}  OpenCode {plan} is not connected{RST} {DIM}— run !opencode {plan}{RST}"


def _opencode_disconnect(self, plan: str = "") -> str:
    import core.opencode as oc
    plan = (plan or oc.active_plan()).strip().lower()
    if plan not in ("go", "console", "all"):
        return f"{DIM}  usage: !opencode disconnect [go|console|all]{RST}"
    if oc.remove_connection(None if plan == "all" else plan):
        from ai.router import _opencode_results
        _opencode_results.clear()
        oc.clear_catalog_metadata()
        self._log_change("connector", f"disconnected opencode {plan}")
        return f"{DIM}  OpenCode {plan} disconnected — key(s) removed from {oc.opencode_path()}{RST}"
    return f"{DIM}  OpenCode {plan} wasn't connected{RST}"


def _opencode_cmd(self, arg: str = "") -> str:
    import core.opencode as oc
    parts = (arg or "").split()
    sub = parts[0].lower() if parts else ""
    if not sub or sub == "status":
        st = oc.status()
        if not (st["go_connected"] or st["console_connected"]):
            if not sys.stdin.isatty():
                return (f"{RED}  OpenCode isn't connected{RST}\n"
                        f"{DIM}  run !opencode in a terminal to choose Go or Console and paste a key{RST}")
            plan = self._opencode_prompt_plan()
            if not plan:
                return f"{DIM}  nothing changed — run !opencode when you're ready{RST}"
            return self._opencode_connect(plan)
        return self._opencode_status()
    if sub in ("go", "console"):
        return self._opencode_connect(sub)
    if sub == "use":
        return self._opencode_use(parts[1] if len(parts) > 1 else "")
    if sub == "usage":
        meters, err = oc.go_usage()
        return f"{RED}  ✗ {err}{RST}" if err else f"{DIM}{oc.format_go_usage(meters)}{RST}"
    if sub in ("list", "models", "refresh"):
        return self._opencode_list()
    if sub in ("disconnect", "remove"):
        return self._opencode_disconnect(parts[1] if len(parts) > 1 else "")
    if sub in ("help", "-h", "--help"):
        return self._opencode_help()
    return f"{RED}  unknown !opencode action '{sub}'{RST}\n" + self._opencode_help()

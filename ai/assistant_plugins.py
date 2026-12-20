"""Plugin command handlers."""
from __future__ import annotations
from core.theme import ACCENT, DIM, OK as GRN, ERR as RED, OR, RST, TEXT as WB


def _plugin_list_cmd(self) -> str:
    from core import plugins
    ps = plugins.list_plugins()
    if not ps:
        return (f"{DIM}  no plugins installed.\n"
                f"  install one with: !plugin install <owner/repo>\n"
                f"  a plugin is a GitHub repo with a moon-plugin.json — it adds\n"
                f"  tools the model may call, nothing more.{RST}")
    lines = [f"{ACCENT}  Plugins{RST}"]
    for p in ps:
        state = f"{GRN}enabled{RST}" if p.get("enabled") else f"{DIM}disabled{RST}"
        tools = ", ".join(t["name"] for t in p.get("tools", []))
        lines.append(f"  {WB}{p['name']}{RST} {DIM}v{p.get('version', '?')}{RST} — {state}")
        lines.append(f"    {DIM}{p.get('description', '')[:90]}{RST}")
        lines.append(f"    {DIM}tools: {tools}{RST}")
    lines.append(f"{DIM}  !plugin enable <name> runs plugin code when the model calls it — trust the source{RST}")
    return "\n".join(lines)


def _plugin_install_cmd(self, source: str) -> str:
    if not source:
        return (f"{DIM}  usage: !plugin install <owner/repo[/tree/branch] | github url | codeload url>{RST}")
    from core import plugins
    try:
        manifest = plugins.install(source)
    except plugins.PluginError as e:
        return f"{RED}  ✗ {e}{RST}"
    tools = ", ".join(t["name"] for t in manifest["tools"])
    return (f"{GRN}  ✓ installed{RST} {WB}{manifest['name']}{RST} v{manifest['version']} "
            f"{DIM}(disabled){RST}\n"
            f"{DIM}  {manifest['description']}\n"
            f"  tools: {tools}\n"
            f"  nothing runs yet — !plugin enable {manifest['name']} authorizes the BUILD\n"
            f"  agent to call these tools{RST}")


def _plugin_enable_cmd(self, name: str, enable: bool) -> str:
    if not name:
        return f"{DIM}  usage: !plugin {'enable' if enable else 'disable'} <name>{RST}"
    from core import plugins
    if not plugins.set_enabled(name, enable):
        return f"{RED}  no plugin named {name!r}{RST} {DIM}(!plugin list){RST}"
    if enable:
        p = plugins.find_plugin(name) or {}
        tools = ", ".join(t["name"] for t in p.get("tools", []))
        self._log_change("plugin", f"enabled plugin {name}", tools)
        return (f"{OR}  ✓ plugin {WB}{name}{RST}{OR} enabled{RST} {DIM}— the BUILD agent may now\n"
                f"  call: {tools}. Plugin code runs with your permissions and\n"
                f"  a scrubbed env (no API keys). !plugin disable {name} to stop.{RST}")
    self._log_change("plugin", f"disabled plugin {name}")
    return f"{DIM}  plugin {name} disabled — its tools are gone from the model{RST}"


def _plugin_remove_cmd(self, name: str) -> str:
    if not name:
        return f"{DIM}  usage: !plugin remove <name>{RST}"
    from core import plugins
    if plugins.find_plugin(name) is None:
        return f"{RED}  no plugin named {name!r}{RST}"
    plugins.remove_plugin(name)
    self._log_change("plugin", f"removed plugin {name}")
    return f"{GRN}  ✓{RST} plugin {WB}{name}{RST} removed"


def _plugin_info_cmd(self, name: str) -> str:
    if not name:
        return f"{DIM}  usage: !plugin info <name>{RST}"
    from core import plugins
    p = plugins.find_plugin(name)
    if p is None:
        return f"{RED}  no plugin named {name!r}{RST}"
    lines = [f"{ACCENT}  {p['name']}{RST} {DIM}v{p.get('version', '?')}{RST}",
             f"  {DIM}{p.get('description', '')}{RST}",
             f"  {DIM}author : {p.get('author', '—')}{RST}",
             f"  {DIM}source : {p.get('source', '—')}{RST}",
             f"  {DIM}status : {'enabled' if p.get('enabled') else 'disabled'}{RST}"]
    for t in p.get("tools", []):
        lines.append(f"  {WB}{t['name']}{RST} {DIM}— {t['description'][:70]}{RST}")
    return "\n".join(lines)

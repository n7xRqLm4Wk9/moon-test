"""Read-only diagnostics for the active model and local configuration."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request

from ai.local_models import local_chat_url
from ai.openrouter_client import ENDPOINTS, detect_provider
from core.opencode import API_ROOTS, active_plan

PROBE_TIMEOUT = 3
_CONFIG_LIMIT = 128 * 1024
_ENV_KEYS = {
    'openrouter': 'OPENROUTER_API_KEY', 'openai': 'OPENAI_API_KEY',
    'anthropic': 'ANTHROPIC_API_KEY', 'gemini': 'GEMINI_API_KEY',
    'custom': 'API_CUSTOM_KEY',
}


def _read_config(path: str, kind: str):
    """Parse bounded local files without creating files or printing contents."""
    try:
        with open(path, 'r', encoding='utf-8') as stream:
            text = stream.read(_CONFIG_LIMIT + 1)
    except FileNotFoundError:
        return 'not present', {}
    except (OSError, UnicodeError):
        return 'unreadable', {}
    if len(text) > _CONFIG_LIMIT:
        return 'too large', {}
    if kind == 'json':
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return 'invalid', {}
        return ('ok', data) if isinstance(data, dict) else ('invalid', {})
    values = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        key, sep, value = line.partition('=')
        key, value = key.strip(), value.strip()
        if not sep or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
            return 'invalid', {}
        if value.startswith(('"', "'")):
            if len(value) < 2 or value[-1] != value[0]:
                return 'invalid', {}
            value = value[1:-1]
        values[key] = value
    return 'ok', values


def _endpoint_status(url: str) -> str:
    """Unauthenticated HEAD probe, with no credential-bearing URLs or output."""
    try:
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            return 'not checked (endpoint unavailable or unsafe)'
        request = urllib.request.Request(url, method='HEAD')
        with urllib.request.urlopen(request, timeout=PROBE_TIMEOUT):
            return 'server reachable (model availability not verified)'
    except urllib.error.HTTPError:
        return 'server reachable (model availability not verified)'
    except (OSError, ValueError, TypeError):
        return 'unreachable (connection failed or timed out)'


def doctor_report(model: str) -> str:
    """Return sanitized static status lines; never mutate configuration."""
    home = os.environ.get('MOON_HOME') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    config = os.path.join(home, 'config')
    files = (('api_key.env', 'env'), ('opencode.env', 'env'),
             ('connectors.env', 'env'), ('plugins.json', 'json'),
             ('tool_protocol_cache.json', 'json'))
    checks = {name: _read_config(os.path.join(config, name), kind)
              for name, kind in files}
    api_values = checks['api_key.env'][1]
    opencode_values = checks['opencode.env'][1]
    provider = detect_provider(model)
    if provider == 'ollama':
        key_status = 'not required for local models'
        url = local_chat_url()
    elif provider == 'opencode':
        plan = active_plan(opencode_values)
        key = opencode_values.get('OPENCODE_' + plan.upper() + '_API_KEY', '')
        key_status = 'set' if key else 'not set'
        url = API_ROOTS[plan] + '/openai/v1/chat/completions'
    else:
        variable = _ENV_KEYS.get(provider, 'OPENROUTER_API_KEY')
        key = os.environ.get(variable, api_values.get(variable, ''))
        key_status = 'set' if key and not key.startswith('your_') else 'not set'
        url = ENDPOINTS.get(provider, '')
    version = '.'.join(str(part) for part in sys.version_info[:3])
    lines = [f'Python: {version}', f'API key: {key_status}',
             f'Model endpoint: {_endpoint_status(url)}',
             'Git: ' + ('available' if shutil.which('git') else 'not found'),
             'Config files:']
    lines.extend(f'  {name}: {checks[name][0]}' for name, _ in files)
    return '\n'.join(lines)

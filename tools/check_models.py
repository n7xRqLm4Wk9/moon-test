#!/usr/bin/env python3
"""Model-inventory smoke check for Moon's router.

Every OpenRouter-style id in ai.router.MODELS must exist in OpenRouter's
public model list, or `!model` entries fail live — usually on a phone,
mid-task. Direct-API ids (no "/") aren't checkable without a paid key and
are reported as 'direct' for manual confirmation.

Exit codes: 0 = all OpenRouter ids valid · 1 = stale/missing ids found ·
2 = couldn't reach OpenRouter at all.

Usage: python3 tools/check_models.py
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai.router import MODELS  # noqa: E402

MODELS_URL = "https://openrouter.ai/api/v1/models"
UA = "moon-model-check"


def fetch_live_ids(timeout: float = 15.0) -> set:
    req = urllib.request.Request(MODELS_URL, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", "replace"))
    return {m.get("id") for m in payload.get("data", []) if m.get("id")}


def split_ids():
    openrouter_ids, direct = set(), set()
    for entry in MODELS.values():
        mid = entry.get("id", "")
        if "/" in mid:
            openrouter_ids.add(mid)
        else:
            direct.add(mid)
    return openrouter_ids, direct


def main() -> int:
    listed, direct = split_ids()
    try:
        live = fetch_live_ids()
    except Exception as e:
        print(f"check_models: couldn't reach OpenRouter ({e})", file=sys.stderr)
        return 2

    missing = sorted(listed - live)
    print(f"checked {len(listed)} OpenRouter ids against {len(live)} live models")
    for mid in sorted(listed - set(missing)):
        print(f"  ✓ {mid}")
    for mid in missing:
        print(f"  ✗ STALE: {mid}")
    for mid in sorted(direct):
        print(f"  · direct (not checkable here): {mid}")
    if missing:
        print(f"\n{len(missing)} stale id(s) — remove or replace them in ai/router.py")
        return 1
    print("\nall OpenRouter ids resolve")
    return 0


if __name__ == "__main__":
    sys.exit(main())

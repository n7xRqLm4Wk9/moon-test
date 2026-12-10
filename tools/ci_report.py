"""CI reporter — runs the unittest suite and, on failure, emits
::error:: annotations so the failing tests are visible through the
check-runs annotations API (logs are not always reachable).

Exit code mirrors the suite: 0 pass, 1 fail.
"""
from __future__ import annotations

import sys
import unittest

def main() -> int:
    # CI pipes stdout; on Windows the pipe may be cp1252 with strict errors,
    # and any non-ASCII byte in a traceback would crash the reporter itself
    # before it can print the ::error:: lines. Force UTF-8 with replacement.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    loader = unittest.TestLoader()
    suite = loader.discover("tests")
    runner = unittest.TextTestRunner(verbosity=1)
    result = runner.run(suite)
    failures = list(result.failures) + list(result.errors)
    for test, tb in failures[:10]:
        # first meaningful line of the traceback, trimmed for annotation use
        lines = [l for l in tb.strip().splitlines() if l.strip()]
        detail = lines[-1] if lines else "failed"
        detail = detail.replace("\n", " ")[:400]
        print(f"::error::{test} — {detail}")
    if failures:
        print(f"::error::{len(failures)} failing test(s) — see annotations")
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())

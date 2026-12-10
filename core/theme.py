"""
Theme — single source of truth for Moon's terminal colors.

Previously seven different files each redefined their own ANSI codes,
which had drifted: CY ("cyan") and OR ("orange") were both literally
the same purple, and warning lines inconsistently used purple in some
places and yellow in others. Import from here instead of redefining
locally, and prefer the semantic names (OK/WARN/ERR/...) over the
legacy short names in new code.

    from core.theme import ACCENT, DIM, TEXT, OK, WARN, ERR, RST

Semantic roles:
  ACCENT  brand white — banners, headers, the active prompt (matches the site)
  DIM     secondary/quiet text (paths, hints, timestamps)
  TEXT    primary readable text
  OK      success
  WARN    caution / non-fatal — the user should notice, nothing broke
  ERR     failure / blocked
  RST     reset — every styled string should end with this
"""

ACCENT = "\033[38;2;255;255;255m"   # brand white, matching the website
DIM    = "\033[90m"
TEXT   = "\033[97m"
OK     = "\033[92m"
WARN   = "\033[33m"
ERR    = "\033[91m"
RST    = "\033[0m"

# ── Legacy aliases ──────────────────────────────────────────────────────────
# Existing code across the project uses these short names. Keeping them as
# aliases (rather than rewriting every call site in one pass) means the
# theme lives in one definition, not a thousand find/replace edits that
# are each individually low-risk but collectively easy to botch.
# CY and OR used to be two different mistakes for the same purple; they're
# now explicitly the same white accent on purpose, not an accident.
CY  = ACCENT
OR  = ACCENT
WB  = TEXT
GRN = OK
RED = ERR
YL  = WARN

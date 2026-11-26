"""
Provider + Model Browser — two-level interactive picker that replaces
the flat numbered !model menu. Level 1 shows all providers from the
live OpenRouter catalog (sorted by model count). Level 2 shows the
selected provider's models with context length, pricing, [TOOLS] and
[REASON] labels.

Caching: provider list and per-provider model lists are cached in
SessionStore with a 1-hour TTL so repeated !model invocations don't
hit the API every time.
"""
from __future__ import annotations
import json
import time
from typing import Optional

from ai.openrouter_client import fetch_full_catalog
from core.session_store import SessionStore
from core.theme import DIM, TEXT as WB, OK as GRN, ERR as RED, WARN as YL, ACCENT as OR, RST

CACHE_TTL = 3600  # 1 hour in seconds


class ModelBrowser:
    """Two-level provider → model browser backed by OpenRouter's live
    catalog, with SessionStore caching (1-hour TTL)."""

    def __init__(self, session: SessionStore | None = None):
        self.session = session or SessionStore()
        self._catalog: list[dict] = []
        self._providers: list[tuple[str, int]] = []  # (provider_name, model_count)

    # ── Catalog fetching with cache ──────────────────────────────────────────────
    def _get_catalog(self) -> list[dict]:
        """Fetch the full catalog, using SessionStore cache if fresh."""
        cached = self.session.get("browser_catalog")
        cached_ts = self.session.get("browser_catalog_ts", 0)

        if cached and (time.time() - cached_ts) < CACHE_TTL:
            return cached

        # Cache miss or expired — fetch live
        raw = fetch_full_catalog()
        self.session.set("browser_catalog", raw)
        self.session.set("browser_catalog_ts", time.time())
        return raw

    def _build_providers(self, catalog: list[dict]) -> list[tuple[str, int]]:
        """Group models by provider, return sorted (name, count) list."""
        counts: dict[str, int] = {}
        for m in catalog:
            p = m.get("provider", "other")
            counts[p] = counts.get(p, 0) + 1
        return sorted(counts.items(), key=lambda x: (-x[1], x[0]))

    def _get_provider_models(self, provider: str) -> list[dict]:
        """Get models for a specific provider from the (cached) catalog."""
        catalog = self._get_catalog()
        return [m for m in catalog if m.get("provider") == provider]

    # ── Formatting helpers ───────────────────────────────────────────────────────
    @staticmethod
    def _fmt_ctx(ctx: int | None) -> str:
        if not ctx: return ""
        if ctx >= 1_000_000: return f"{ctx // 1_000_000}M"
        return f"{ctx // 1000}k"

    @staticmethod
    def _fmt_price(prompt_price: float, completion_price: float) -> str:
        if prompt_price == 0 and completion_price == 0:
            return f"{GRN}[FREE]{RST}"
        pm = prompt_price * 1_000_000
        cm = completion_price * 1_000_000
        return f"{DIM}${pm:.2f}/${cm:.2f}/M{RST}"

    @staticmethod
    def _fmt_tags(supports_tools: bool, supports_reasoning: bool) -> str:
        tags = []
        if supports_tools:
            tags.append(f"{YL}[TOOLS]{RST}")
        if supports_reasoning:
            tags.append(f"{OR}[REASON]{RST}")
        return " ".join(tags)

    # ── Level 1: Provider list ───────────────────────────────────────────────────
    def show_providers(self) -> str:
        """Render the provider list (Level 1). Returns the formatted string."""
        try:
            catalog = self._get_catalog()
        except (ConnectionError, RuntimeError) as e:
            return f"{RED}  ✗ could not fetch catalog: {e}{RST}\n{DIM}  tip: check your network or try !model search <query>{RST}"

        self._catalog = catalog
        self._providers = self._build_providers(catalog)

        lines = [f"\n{OR}  ┌─ Providers {'─'*38}┐{RST}"]
        for i, (name, count) in enumerate(self._providers, 1):
            lines.append(f"{OR}  │{RST}  {DIM}{i:>3}.{RST} {WB}{name:<25}{RST} {DIM}({count} models){RST}")
        lines.append(f"{OR}  └{'─'*48}┘{RST}")
        lines.append(f"\n{DIM}  Enter provider number (or 'search <query>' to search, ENTER to cancel): {RST}")
        return "\n".join(lines)

    def get_provider_key(self, choice: str) -> Optional[str]:
        """Resolve a user's provider selection (number or name) to a
        provider name string. Returns None if invalid."""
        if not self._providers:
            return None
        if choice.isdigit():
            idx = int(choice) - 1
            if 0 <= idx < len(self._providers):
                return self._providers[idx][0]
        # Try matching by name (case-insensitive)
        choice_lower = choice.lower()
        for name, _ in self._providers:
            if name.lower() == choice_lower:
                return name
        return None

    # ── Level 2: Provider's models ───────────────────────────────────────────────
    def show_provider_models(self, provider: str) -> str:
        """Render the model list for a provider (Level 2)."""
        models = self._get_provider_models(provider)
        if not models:
            return f"{DIM}  no models found for provider '{provider}'{RST}"

        lines = [f"\n{OR}  ┌─ {provider} Models {'─'*30}┐{RST}"]
        for i, m in enumerate(models, 1):
            name   = m["name"][:35]
            ctx    = self._fmt_ctx(m.get("context_length"))
            price  = self._fmt_price(m.get("prompt_price", 0), m.get("completion_price", 0))
            tags   = self._fmt_tags(m.get("supports_tools", False), m.get("supports_reasoning", False))
            ctx_str = f"{DIM}{ctx} ctx{RST}" if ctx else ""
            parts = " ".join(p for p in (price, ctx_str, tags) if p)
            lines.append(f"{OR}  │{RST}  {DIM}{i:>3}.{RST} {WB}{name:<35}{RST} {parts}")
            lines.append(f"{OR}  │{RST}      {DIM}{m['id']}{RST}")
        lines.append(f"{OR}  └{'─'*48}┘{RST}")
        lines.append(f"\n{DIM}  Enter model number to select (ENTER to go back): {RST}")
        return "\n".join(lines)

    def get_model_by_index(self, provider: str, index: int) -> Optional[dict]:
        """Get the model dict at a 1-based index within a provider's list."""
        models = self._get_provider_models(provider)
        if 1 <= index <= len(models):
            return models[index - 1]
        return None

    # ── Interactive flow ─────────────────────────────────────────────────────────
    def interact(self) -> Optional[dict]:
        """
        Run the full two-level browser interactively (reads from stdin).
        Returns the selected model dict, or None if cancelled.

        The caller (assistant.py) is responsible for calling set_model()
        with the returned model's id — this function just handles the
        browsing UI.
        """
        print(self.show_providers(), end="")

        try:
            choice = input().strip()
        except (KeyboardInterrupt, EOFError):
            return None

        if not choice:
            return None

        # Allow "search <query>" as a shortcut from the provider menu
        if choice.lower().startswith("search "):
            # Signal to caller that a search was requested
            return {"_search": choice[7:].strip()}

        provider = self.get_provider_key(choice)
        if not provider:
            print(f"{RED}  ✗ invalid provider selection{RST}")
            return None

        # Level 2: show models for this provider
        print(self.show_provider_models(provider), end="")

        try:
            model_choice = input().strip()
        except (KeyboardInterrupt, EOFError):
            return None

        if not model_choice:
            # Go back to provider list
            return self.interact()

        if not model_choice.isdigit():
            print(f"{RED}  ✗ enter a number{RST}")
            return None

        model = self.get_model_by_index(provider, int(model_choice))
        if not model:
            print(f"{RED}  ✗ invalid model number{RST}")
            return None

        return model
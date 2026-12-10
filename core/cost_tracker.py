"""
CostTracker — estimates token usage and cost per session.
No API calls. All local estimation.

NOTE ON SCOPE: this tracks token spend only. The !websearch server tool
(see ai/router.WEB_SEARCH_TOOL) bills per-search on top of tokens and
isn't reflected in these numbers — OpenRouter's own dashboard is the
source of truth for that. !websearch's on/off toggle in ai/assistant.py
discloses this inline rather than silently under-reporting it here.
"""
from __future__ import annotations
from core.theme import DIM, TEXT as WB, RST

# Rough pricing per 1M tokens (input/output blended) USD
MODEL_COSTS: dict[str, float] = {
    # Free models
    "poolside/laguna-m.1:free":                   0.0,
    "poolside/laguna-xs.2:free":                  0.0,
    "moonshotai/kimi-k2.6:free":                  0.0,
    "nvidia/nemotron-3-ultra-550b-a55b:free":     0.0,
    "nvidia/nemotron-3-super-120b-a12b:free":     0.0,
    "z-ai/glm-4.5-air:free":                      0.0,
    "openai/gpt-oss-120b:free":                   0.0,
    "openai/gpt-oss-20b:free":                    0.0,
    "deepseek/deepseek-r1:free":                  0.0,
    "nvidia/nemotron-3-nano-30b-a3b:free":        0.0,
    "openrouter/owl-alpha":                       0.0,
    "google/gemma-4-31b-it:free":                 0.0,
    "google/gemma-4-26b-a4b-it:free":             0.0,
    "nvidia/nemotron-nano-9b-v2:free":            0.0,
    "openrouter/free":                            0.0,
    # Additional free models
    "deepseek/deepseek-r1-distill-llama-70b:free": 0.0,
    "deepseek/deepseek-chat:free":                0.0,
    "meta-llama/llama-4-scout:free":              0.0,
    "meta-llama/llama-4-maverick:free":           0.0,
    "qwen/qwen3-32b:free":                        0.0,
    "qwen/qwen3-235b-a22b:free":                  0.0,
    "google/gemini-2.0-flash-exp:free":           0.0,
    "mistralai/mistral-small-3.1-24b-instruct:free": 0.0,
    "microsoft/phi-4:free":                       0.0,
    "google/gemini-2.5-flash-preview:free":       0.0,
    "qwen/qwen3-coder:free":                      0.0,
    "deepseek/deepseek-chat-v3:free":             0.0,
    "z-ai/glm-4.5:free":                          0.0,
    "mistralai/mistral-nemo:free":                0.0,
    "meta-llama/llama-3.3-70b-instruct:free":     0.0,
    "qwen/qwq-32b:free":                          0.0,
    "google/gemini-2.0-flash-lite-001:free":      0.0,
    "deepseek/deepseek-r1-distill-qwen-32b:free": 0.0,
    "meta-llama/llama-3.1-8b-instruct:free":      0.0,
    "qwen/qwen-2.5-72b-instruct:free":            0.0,
    "qwen/qwen-2.5-coder-32b-instruct:free":      0.0,
    "qwen/qwen-2.5-vl-72b-instruct:free":         0.0,
    "mistralai/mistral-7b-instruct:free":         0.0,
    "google/gemini-1.5-flash:free":               0.0,
    # Paid models
    "anthropic/claude-3-5-haiku":                 1.0,
    "anthropic/claude-sonnet-4":                  3.0,
    "deepseek/deepseek-coder-v2":                 0.14,
    "qwen/qwen3-coder-next":                      0.5,
    "openai/gpt-4o":                              5.0,
    "openai/gpt-4o-mini":                         0.15,
    "anthropic/claude-opus-4":                    15.0,
    "openai/gpt-4.1":                             2.0,
    "google/gemini-2.5-pro-preview":              1.25,
    # Direct API models
    "gpt-4o":                                     5.0,
    "gpt-4o-mini":                                0.15,
    "claude-3-5-haiku-20241022":                  1.0,
    "claude-sonnet-4-5":                          3.0,
    "gemini-2.0-flash":                           0.1,
    "gemini-1.5-pro":                             1.25,
}

def estimate_tokens(text: str) -> int:
    """~4 chars per token rough estimate."""
    return max(1, len(text) // 4)

class CostTracker:
    def __init__(self):
        self.total_tokens  = 0
        self.total_cost    = 0.0
        self.call_count    = 0
        self._model        = ""
        self.unknown_price_calls = 0
        self.go_calls = 0
        self.console_estimated_calls = 0

    def set_model(self, model_id: str):
        self._model = model_id

    @staticmethod
    def _flatten(content) -> str:
        """Message content can be a string, None, or tool-use content blocks."""
        if content is None:
            return ""
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for block in content:
                if isinstance(block, str):
                    parts.append(block)
                elif isinstance(block, dict):
                    parts.append(str(block.get("text") or block.get("content") or ""))
            return " ".join(parts)
        return str(content)

    def track(self, messages: list, response: str):
        input_text = " ".join(self._flatten(m.get("content")) for m in messages)
        input_tok   = estimate_tokens(input_text)
        output_tok  = estimate_tokens(response)
        total_tok   = input_tok + output_tok

        mid = self._model.lower()
        if mid.startswith(("ollama/", "local/")):
            rate    = 0.0   # local models cost electricity, not tokens
        elif mid.startswith("opencode/"):
            # Go calls may use paid fallback; Console prices may be unavailable.
            try:
                from core.opencode import active_plan, cost_rate_for
                plan = active_plan()
                rate = cost_rate_for(self._model, plan)
            except Exception:
                plan, rate = None, None
            if plan == "go":
                self.go_calls += 1
            elif plan == "console" and rate is not None:
                self.console_estimated_calls += 1
            if rate is None:
                self.unknown_price_calls += 1
                rate = 0.0  # excluded from estimate, explicitly reported below
        else:
            rate    = MODEL_COSTS.get(self._model, 1.0)
        cost        = (total_tok / 1_000_000) * rate

        self.total_tokens += total_tok
        self.total_cost   += cost
        self.call_count   += 1

    def summary(self) -> str:
        cost_str = f"~${self.total_cost:.5f}"
        lines = [f"{DIM}  calls   :{RST} {WB}{self.call_count}{RST}",
                 f"{DIM}  tokens  :{RST} {WB}~{self.total_tokens:,}{RST}",
                 f"{DIM}  cost    :{RST} {WB}{cost_str}{RST} {DIM}(estimate){RST}"]
        if self.unknown_price_calls:
            lines.append(f"{DIM}  {self.unknown_price_calls} call(s) excluded: OpenCode price unavailable; soft limit may undercount{RST}")
        if self.console_estimated_calls:
            lines.append(f"{DIM}  Console prices are catalog-based blended estimates, not billed amounts{RST}")
        if self.go_calls:
            lines.append(f"{DIM}  Go estimate excludes subscription and any paid fallback; check OpenCode usage/billing{RST}")
        return "\n".join(lines)

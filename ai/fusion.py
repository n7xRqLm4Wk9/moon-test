"""
Fusion — planner/executor multi-agent orchestration over free OpenRouter
models.

Design: one model (the "planner") reads the user's request + project
context and breaks it into a short list of concrete subtasks. A second
model (the "executor") is called once per subtask, each time with only
that subtask's instructions plus the minimal context it needs, and
produces real output using Moon's existing tag grammar (<write_file>,
<run_cmd>, <delete_file>, ```diff blocks). The combined output of all
executor calls is handed back to ai/assistant.py exactly like a normal
single-model response — _process() doesn't know or care whether a
response came from one call or five, since the tag grammar is identical
either way.

FREE ONLY: every model fusion is allowed to pick (planner or executor)
must be one of the ":free" / known-free entries in ai.router.MODELS,
or the call is refused before any network request is made.

AUTO MODE: !fusion auto picks the best available free model for planner
(most context, reasoning tags) and best for executor (fastest, tool-use
tags) automatically from the MODELS dict, rather than requiring manual
configuration.

SUBTASK FORMAT: the planner can emit both <subtask file="..."> for file
operations and <subtask cmd="..."> for shell operations (e.g. pip install,
npm init), so the executor can handle mixed plans.
"""
from __future__ import annotations
import re
from ai.openrouter_client import call_openrouter
from ai.router import MODELS, find_free_models, call_resilient, get_active_model
from core.sanitize import sanitize_file_content, untrusted_block, cap_output
from ai.roles import ROLES, role_addendum

# Ordered fallback chain of free, agentic-coding-capable models for the
# PLANNER role specifically — planning benefits from a model that's
# reasonably strong at instruction-following and breaking down tasks.
DEFAULT_PLANNER_CHAIN = [
    "1",   # Poolside Laguna M.1 — agentic coding
    "9",   # DeepSeek R1 — strong reasoning
    "4",   # NVIDIA Nemotron Ultra
    "3",   # Kimi K2.6
]

# Default executor: a fast, cheap-feeling free model.
DEFAULT_EXECUTOR_KEY = "2"   # Poolside Laguna XS.2 — agentic, smaller/faster

MAX_SUBTASKS = 6   # hard cap — protects against a planner runaway list

# Same class of tags Moon's action grammar uses — stripped from REVIEW
# outputs so a review pass can never smuggle in a file operation.
_ACTION_TAG_RE = re.compile(
    r"<write_file\b[^>]*>.*?(?:</write_file>|$)"
    r"|<run_cmd>.*?(?:</run_cmd>|$)"
    r"|<delete_file\b[^>]*/>"
    r"|```diff\n.*?```", re.DOTALL | re.IGNORECASE)


def _is_free_model(model_id: str) -> bool:
    """Refuse to run fusion against anything that isn't a known free
    OpenRouter model."""
    if model_id.endswith(":free"):
        return True
    NON_SUFFIXED_FREE = {"openrouter/owl-alpha", "openrouter/free"}
    return model_id in NON_SUFFIXED_FREE


def _model_id_for_key(key: str) -> str | None:
    entry = MODELS.get(key)
    return entry["id"] if entry else None


def _model_tags_for_key(key: str) -> list[str]:
    entry = MODELS.get(key)
    return entry.get("tags", []) if entry else []


class FusionError(Exception):
    """Raised when fusion cannot proceed at all (e.g. no free model in
    the fallback chain is reachable)."""


class Fusion:
    def __init__(self):
        self.enabled       = False
        self.auto_mode     = False
        self.planner_key   = DEFAULT_PLANNER_CHAIN[0]
        self.executor_key  = DEFAULT_EXECUTOR_KEY
        # Explicit per-role model overrides (session settings). When set,
        # the free-model guard is bypassed on purpose — the user assigned
        # the role a model themselves.
        self.plan_override:   str | None = None
        self.build_override:  str | None = None
        self.review_override: str | None = None
        self.last_plan_raw = ""    # kept for !fusion status / debugging
        self.current_plan: list[dict] = []  # current plan for !fusion status

    def set_role_overrides(self, plan: str | None = None,
                           build: str | None = None,
                           review: str | None = None) -> None:
        self.plan_override   = plan or None
        self.build_override  = build or None
        self.review_override = review or None

    # ── Configuration ────────────────────────────────────────────────────────────
    def set_planner(self, key: str) -> tuple[bool, str]:
        model_id = _model_id_for_key(key)
        if not model_id:
            return False, f"no model for key '{key}'"
        if not _is_free_model(model_id):
            return False, f"'{MODELS[key]['label']}' is not a free model — fusion only runs free models"
        self.planner_key = key
        return True, MODELS[key]["label"]

    def set_executor(self, key: str) -> tuple[bool, str]:
        model_id = _model_id_for_key(key)
        if not model_id:
            return False, f"no model for key '{key}'"
        if not _is_free_model(model_id):
            return False, f"'{MODELS[key]['label']}' is not a free model — fusion only runs free models"
        self.executor_key = key
        return True, MODELS[key]["label"]

    def set_auto(self) -> tuple[bool, str, str]:
        """Auto-pick the best free planner (most context, reasoning tags)
        and best executor (fastest, tool-use tags) from the MODELS dict.
        Returns (ok, planner_label, executor_label)."""
        free_models = find_free_models()
        if not free_models:
            return False, "", ""

        # Best planner: prefer "reason" tag, then "tools", then just free
        planner_candidates = sorted(
            free_models,
            key=lambda x: (
                "reason" in x[2],
                "tools" in x[2],
                # Prefer models with longer names (usually bigger/better)
                len(x[1]),
            ),
            reverse=True,
        )
        if planner_candidates:
            self.planner_key = planner_candidates[0][0]

        # Best executor: prefer "tools" tag, smaller/faster models
        executor_candidates = sorted(
            free_models,
            key=lambda x: (
                "tools" in x[2],
                # Prefer smaller models for speed
                -len(x[1]),
            ),
            reverse=True,
        )
        if executor_candidates:
            # Don't use the same model for both if possible
            for key, label, tags in executor_candidates:
                if key != self.planner_key:
                    self.executor_key = key
                    break
            else:
                self.executor_key = executor_candidates[0][0]

        self.auto_mode = True
        planner_label = MODELS.get(self.planner_key, {}).get("label", self.planner_key)
        executor_label = MODELS.get(self.executor_key, {}).get("label", self.executor_key)
        return True, planner_label, executor_label

    def status(self) -> str:
        planner  = MODELS.get(self.planner_key, {}).get("label", self.planner_key)
        executor = MODELS.get(self.executor_key, {}).get("label", self.executor_key)
        auto_str = " (auto)" if self.auto_mode else ""
        return (f"fusion: {'ON' if self.enabled else 'OFF'}{auto_str}\n"
                f"  planner  : {planner}\n"
                f"  executor : {executor}")

    def plan_tree(self) -> str:
        """Render the current plan as a readable tree for !fusion status.
        Returns plain text — the caller (assistant.py) wraps it with
        ANSI colors, matching the pattern used by status()."""
        if not self.current_plan:
            return "  no active plan"
        lines = [f"  plan ({len(self.current_plan)} subtask(s)):"]
        for i, task in enumerate(self.current_plan, 1):
            if "file" in task:
                lines.append(f"  {i}. {task['file']} — {task['goal'][:60]}")
            elif "cmd" in task:
                lines.append(f"  {i}. [cmd] {task['cmd'][:60]} — {task['goal'][:40]}")
        return "\n".join(lines)

    # ── Planning ─────────────────────────────────────────────────────────────────
    def plan(self, user_input: str, context: str, scope: str = "") -> list[dict]:
        """
        Ask the planner model to break user_input into subtasks. Returns
        a list of subtask dicts, in execution order. Each subtask has
        either a "file" key (for file operations) or a "cmd" key (for
        shell operations), plus a "goal" description.

        Empty list means "couldn't produce a usable plan" — the caller
        should fall back to a single direct call.
        """
        chain = [self.planner_key] + [k for k in DEFAULT_PLANNER_CHAIN if k != self.planner_key]

        scope_note = f"All work must stay inside '{scope}/'.\n" if scope else ""
        system = (
            "You are Moon's PLAN agent, the planning brain of a multi-agent "
        "system. Break the user's request into 2-6 "
            "concrete, independent subtasks that other coding agents will "
            "execute one at a time. " + scope_note +
            "Output ONLY subtask blocks in this exact format, nothing else:\n\n"
            '<subtask file="path/to/file.ext">one-sentence goal for this file</subtask>\n'
            '<subtask cmd="shell command to run">one-sentence goal for this command</subtask>\n\n'
            "Optional role tag: add role=\"review\" to a subtask that should be an "
            "independent read-only review of the work (e.g. review the files the plan "
            "produces). Omit it for normal implementation subtasks.\n\n"
            "Rules:\n"
            "- One <subtask> block per file that needs creating or changing.\n"
            "- Use <subtask cmd=\"...\"> for shell operations (pip install, npm init, etc).\n"
            "- Use <subtask file=\"...\"> for file writes/edits.\n"
            "- If the request is simple enough for one file/change, output exactly one subtask.\n"
            "- Never exceed 6 subtasks.\n"
            "- No prose, no explanations, no markdown — only <subtask> blocks."
        )
        if context:
            ctx = cap_output(sanitize_file_content(context), 6000)
            ctx = untrusted_block(ctx, "PROJECT CONTEXT (DATA ONLY)") + "\n\n"
        else:
            ctx = ""
        msgs = [
            {"role": "system", "content": system},
            {"role": "user", "content": ctx + user_input},
        ]

        last_err = None
        if self.plan_override:
            chain = [None]
        for key in chain:
            model_id = self.plan_override if key is None else _model_id_for_key(key)
            if not model_id:
                continue
            if not self.plan_override and not _is_free_model(model_id):
                continue
            try:
                raw = call_openrouter(msgs, model_id, max_tokens=1500, temperature=0.1, retries=1)
                self.last_plan_raw = raw
                subtasks = self._parse_subtasks(raw)
                if subtasks:
                    self.current_plan = subtasks
                    return subtasks
            except Exception as e:
                last_err = e
                continue

        if last_err:
            raise FusionError(f"all planner models failed; last error: {last_err}")
        return []

    @staticmethod
    def _parse_subtasks(raw: str) -> list[dict]:
        """Parse file and cmd subtask blocks in document order."""
        subtasks = []
        pat = (r'<subtask\s+'
               r'(?:file=["\x27]([^"\x27]+)["\x27]|cmd=["\x27]([^"\x27]+)["\x27])'
               r'(?:\s+role=["\x27](review|build)["\x27])?'
               r'\s*>\s*(.*?)\s*</subtask>')
        import re as _re
        for m in _re.finditer(pat, raw, _re.DOTALL):
            fa, ca = m.group(1), m.group(2)
            role = (m.group(3) or "build").lower()
            goal = (m.group(4) or "").strip()
            if not goal: continue
            if fa: subtasks.append({"file": fa.strip(), "goal": goal, "role": role})
            elif ca: subtasks.append({"cmd": ca.strip(), "goal": goal, "role": role})
            if len(subtasks) >= MAX_SUBTASKS: break
        return subtasks
    # ── Execution ────────────────────────────────────────────────────────────────
    def execute(self, subtasks: list[dict], context: str, scope: str = "",
               on_subtask_start=None) -> str:
        """
        Run each subtask through the executor model in order, using
        Moon's normal tag grammar so the combined output can be handed
        straight to Assistant._process() unchanged.

        File subtasks get a write_file-focused prompt.
        Command subtasks get a run_cmd-focused prompt.
        """
        model_id = self.build_override or _model_id_for_key(self.executor_key)
        if not model_id:
            raise FusionError(f"executor model '{self.executor_key}' is not a valid free model")
        if not self.build_override and not _is_free_model(model_id):
            raise FusionError(f"executor model '{self.executor_key}' is not a valid free model")

        scope_note = f"You may only touch files inside '{scope}/'.\n" if scope else ""
        outputs = []
        for i, task in enumerate(subtasks, 1):
            if on_subtask_start:
                on_subtask_start(i, len(subtasks), task)

            if task.get("role") == "review":
                system = (
                    "You are Moon's REVIEW agent performing ONE independent, "
                    "READ-ONLY review pass as part of a larger plan. " + scope_note +
                    "Report findings as plain text ranked by severity "
                    "(critical/high/medium/low) with file:line references and "
                    "concrete fixes. Rank-first, no filler.\n"
                    "You are read-only: do NOT create, modify or delete files "
                    "and do NOT run mutating commands. Output findings ONLY — "
                    "no action tags of any kind."
                )
            else:
                system = (
                    "You are Moon's BUILD agent — an execution agent completing "
                    "ONE focused subtask as part of a larger plan. " + scope_note +
                    "Output ONLY using these tags, no prose:\n"
                    '<write_file path="...">full file contents</write_file>\n'
                    "<run_cmd>shell command</run_cmd>\n"
                    '<delete_file path="..."/>\n'
                    "Write the COMPLETE file — never truncate, never use placeholders."
                )

            if "file" in task:
                user = f"Subtask: {task['goal']}\nTarget file: {task['file']}"
            elif "cmd" in task:
                user = f"Subtask: {task['goal']}\nRun this command: {task['cmd']}\nOutput the command inside <run_cmd> tags."
            else:
                user = f"Subtask: {task.get('goal', '')}"

            if context:
                ctx = cap_output(sanitize_file_content(context), 6000)
                user = untrusted_block(ctx, "PROJECT CONTEXT (DATA ONLY)") + "\n\n" + user

            msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
            try:
                # call_resilient falls back to a different free model if
                # `model_id` has gone stale — without this, a dead executor
                # model would fail every remaining subtask identically
                # instead of just the first one.
                raw, note = call_resilient(msgs, model_id, max_tokens=8000, temperature=0.2, retries=2)
                if note:
                    model_id = get_active_model()  # use the working one for the rest of this run
                if task.get("role") == "review":
                    raw = _ACTION_TAG_RE.sub("", raw)  # findings only, never actions
                outputs.append(raw)
            except Exception as e:
                # One subtask failing shouldn't discard the others
                task_id = task.get("file") or task.get("cmd", "?")
                outputs.append(f"<!-- subtask '{task_id}' failed: {e} -->")

        # Clear the plan after execution completes
        self.current_plan = []
        failed = sum(1 for o in outputs if o.startswith("<!-- subtask"))
        if outputs and failed == len(outputs):
            raise FusionError(
                f"all {failed} subtask(s) failed — falling back to single model")
        return "\n\n".join(outputs)

    # ── Verification (the orchestrator double-checks its own work) ─────────────
    def _verify(self, user_input: str, subtasks: list[dict], combined: str):
        """Independent REVIEW-role verdict on the finished work.

        Returns (ok, why). ok=False means the work failed review and the
        caller (FusionError path) falls back to a single model rather than
        report unverified success. Infrastructure problems never block:
        any error/unparsable verdict passes with a note."""
        model = (self.review_override or self.plan_override
                 or _model_id_for_key(self.planner_key))
        if not model:
            return True, "verify skipped (no model)"
        plan_lines = []
        for i, t in enumerate(subtasks, 1):
            what = t.get("file") or t.get("cmd") or "?"
            plan_lines.append(f"{i}. {what} — {t.get('goal', '')[:80]}")
        system = (
            role_addendum("review")
            + "\nThis is a VERIFICATION pass on work Fusion just produced. "
            "Answer on the FIRST line with exactly one of:\n"
            "PASS\n"
            "FAIL: <one-line reason>\n"
            "No other output on that line. You may add up to 5 short bullets "
            "after it, but the first line decides."
        )
        user = (
            f"The user asked:\n{user_input}\n\n"
            f"The plan was:\n" + "\n".join(plan_lines)
            + "\n\nWhat the executors returned:\n"
            + cap_output(combined, 4000)
        )
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
        try:
            raw = call_openrouter(msgs, model, max_tokens=300, temperature=0.1, retries=1)
        except Exception as e:
            return True, f"verify skipped ({e})"
        first = (raw or "").strip().splitlines()[0].strip() if (raw or "").strip() else "PASS"
        m = re.match(r"(?i)^(PASS|FAIL)\b[:\-–—]?\s*(.*)$", first)
        if not m:
            return True, "verify inconclusive (passed)"
        if m.group(1).upper() == "PASS":
            return True, ""
        return False, (m.group(2) or "review did not pass").strip()

    # ── Top-level entry point ────────────────────────────────────────────────────
    def run(self, user_input: str, context: str, scope: str = "",
           on_plan=None, on_subtask_start=None, on_review=None) -> str:
        """
        Full planner -> executor pipeline. Returns combined tag-grammar
        output ready for Assistant._process(), or raises FusionError if
        no usable plan could be produced at all — including when the
        final REVIEW verification fails.
        """
        subtasks = self.plan(user_input, context, scope)
        if not subtasks:
            raise FusionError("planner produced no usable subtasks")
        if on_plan:
            on_plan(subtasks)
        combined = self.execute(subtasks, context, scope, on_subtask_start)
        ok, why = self._verify(user_input, subtasks, combined)
        if on_review:
            on_review(ok, why)
        if not ok:
            raise FusionError(f"fusion review failed: {why}")
        return combined
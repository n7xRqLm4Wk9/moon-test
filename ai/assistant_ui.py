"""Terminal presentation helpers."""
import re
import sys
import threading
import time
from core.theme import DIM, OR, RST, TEXT as WB


PLAN_LABEL_RE = re.compile(r'^\s*(?:\*\*)?(?:PLAN|ACTION)\b[^\n]*$', re.IGNORECASE)


BULLET_RE = re.compile(r'^\s*[-*•]\s')


def hide_plan_scaffold(text: str) -> str:
    """Older models still emit PLAN:/ACTION: labels; don't show them."""
    kept, skipping_plan = [], False
    for line in (text or "").splitlines():
        label = PLAN_LABEL_RE.match(line)
        if label:
            skipping_plan = bool(re.match(r'^\s*(?:\*\*)?PLAN\b', line, re.I))
            continue
        if skipping_plan and BULLET_RE.match(line):
            continue
        if line.strip():
            skipping_plan = False
        kept.append(line)
    return "\n".join(kept).strip()


_THINK_LABELS = [
    "Thinking","Pondering","Reasoning","Reflecting","Considering",
    "Analyzing","Processing","Computing","Evaluating","Discombobulating",
]


def tool_line(icon: str, name: str, arg: str = "", running: bool = False):
    """Print a Claude Code style tool call line."""
    arg_short = (arg[:60] + "...") if len(arg) > 63 else arg
    arg_str   = f'({arg_short})' if arg_short else ""
    sys.stdout.write(f"\r\033[K{OR}  └ {RST}{WB}{name}{RST}{DIM}{arg_str}{RST}\n")
    if running:
        sys.stdout.write(f"{DIM}    Running...{RST}\n")
    sys.stdout.flush()


def agent_header(task: str = ""):
    """Print Agent(...) header like Claude Code."""
    label = (task[:58] + "...") if len(task) > 61 else task
    sys.stdout.write(f"\n{OR}  Agent{RST}{DIM}({label}){RST}\n")
    sys.stdout.flush()


def status(msg: str):
    """Print a status line that stays visible."""
    sys.stdout.write(f"\r\033[K{DIM}  · {msg}{RST}\n")
    sys.stdout.flush()


def clean_markdown(text: str) -> str:
    """Strip markdown formatting from AI plain-text output."""
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)   # **bold**
    text = re.sub(r'\*([^*]+)\*',     r'\1', text)   # *italic*
    text = re.sub(r'__([^_]+)__',     r'\1', text)   # __bold__
    text = re.sub(r'`([^`]+)`',       r'\1', text)   # `code`
    text = re.sub(r'^#{1,6}\s+',      '',    text, flags=re.MULTILINE)  # headers
    text = re.sub(r'^\s*[-*]\s+',     '  · ', text, flags=re.MULTILINE) # bullets
    return text.strip()


class Thinking:
    """Claude Code style spinner: rotating labels, live timer, token count."""
    FRAMES = ["⠋","⠙","⠹","⠸","⠼","⠴","⠦","⠧","⠇","⠏"]

    def __init__(self):
        self._stop    = False
        self._thread  = None
        self._force   = None
        self._start_t = 0.0
        self._tokens  = 0

    def start(self, label: str = None):
        self._stop    = False
        self._force   = label
        self._start_t = time.time()
        self._tokens  = 0
        self._thread  = threading.Thread(target=self._animate, daemon=True)
        self._thread.start()

    def set(self, label: str):
        self._force = label

    def set_tokens(self, n: int):
        self._tokens = n

    def stop(self):
        self._stop = True
        if self._thread: self._thread.join()
        sys.stdout.write(f"\r\033[K")
        sys.stdout.flush()

    def _animate(self):
        i = 0
        while not self._stop:
            elapsed   = time.time() - self._start_t
            label_idx = int(elapsed / 4) % len(_THINK_LABELS)
            label     = self._force if self._force else _THINK_LABELS[label_idx]
            tok_str   = f" · ↓ {self._tokens} tokens" if self._tokens > 0 else ""
            sys.stdout.write(
                f"\r\033[K{OR}{self.FRAMES[i%len(self.FRAMES)]} "
                f"{label}...{RST} {DIM}({elapsed:.0f}s{tok_str}){RST}"
            )
            sys.stdout.flush()
            time.sleep(0.08)
            i += 1

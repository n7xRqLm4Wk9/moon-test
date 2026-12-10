"""Golden-task eval: Moon's agent loop end-to-end, offline and deterministic.

Unlike the fake-model unit tests (which assert routing/parsing), these drive
the whole loop for small, realistic coding tasks — the model must inspect,
act, and verify through Moon's real command execution and real filesystem.
The scripted model only decides *what* to reply, never *how* Moon executes
it, so a regression anywhere in the loop (guards, parser, observe→continue,
receipts) fails here even if unit pieces still pass in isolation.
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai.assistant as assistant_module  # noqa: E402


class ScriptedModel:
    """A callable fake model that decides from the message transcript."""

    def __init__(self, fn):
        self.fn = fn
        self.calls = []

    def __call__(self, messages, model=None, **kwargs):
        self.calls.append({"messages": messages, "model": model, "kwargs": kwargs})
        return self.fn(self.calls), None


FAILURE_MARKERS = ("not ok",      # node TAP reporter (default ≤ Node 22)
                  "failing",     # node spec reporter (Node ≥ 23 non-TTY)
                  "\u2716",         # node spec reporter ✖
                  "FAILED",      # pytest
                  "AssertionError")  # python unittest tracebacks


def has_failure_evidence(text: str) -> bool:
    """True when text contains real test-runner failure output, whatever
    reporter produced it — evals must not pin Node's changing defaults."""
    low = text.lower()
    return any(m in text or m.lower() in low for m in FAILURE_MARKERS)


def transcript(calls) -> str:
    parts = []
    for call in calls:
        for msg in call["messages"]:
            parts.append(str(msg.get("content", "")))
    return "\n".join(parts)


class EvalHarness:
    def __init__(self, script_fn):
        self.model = ScriptedModel(script_fn)
        self.workspace = tempfile.mkdtemp(prefix="moon-agent-eval-")
        self._state_dir = tempfile.mkdtemp(prefix="moon-moon-home-")

    def __enter__(self):
        self._patchers = [
            patch.object(assistant_module, "SessionStore", lambda: _NullStore()),
            patch.object(assistant_module, "UndoManager",
                         lambda *a, **k: _NullUndo()),
            patch.object(assistant_module, "call_resilient", self.model),
            patch.dict(os.environ, {"MOON_CHANGE_LOG": "0", "MOON_HOME": self._state_dir}),
        ]
        for p in self._patchers:
            p.start()
        self.assistant = assistant_module.Assistant(self.workspace,
                                                    security_mode="low")
        self.assistant.config.autorun = True
        self.assistant.config.agentic = False  # text tag grammar, like free models
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patchers):
            p.stop()
        shutil.rmtree(self.workspace, ignore_errors=True)
        shutil.rmtree(self._state_dir, ignore_errors=True)
        return False


class _NullStore:
    def get_setting(self, key, default=None):
        return default

    def set_setting(self, key, value):
        return True

    def last_project(self):
        return None

    def remember_project(self, *a, **k):
        return True


class _NullUndo:
    def backup(self, path):
        pass

    def save_manifest(self):
        pass


SNAKE_SOURCE = """import random
import sys

WIDTH, HEIGHT = 20, 10

class SnakeGame:
    def __init__(self, w=WIDTH, h=HEIGHT, seed=7):
        self.w, self.h = w, h
        self.rng = random.Random(seed)
        self.body = [(w // 2, h // 2)]
        self.direction = (1, 0)
        self.food = self._place_food()
        self.score = 0
        self.alive = True

    def _place_food(self):
        while True:
            p = (self.rng.randrange(self.w), self.rng.randrange(self.h))
            if p not in self.body:
                return p

    def turn(self, direction):
        if direction:
            dx, dy = direction
            ox, oy = self.direction
            if (dx + ox, dy + oy) != (0, 0):   # no reversing onto yourself
                self.direction = direction

    def step(self):
        if not self.alive:
            return self.score
        hx, hy = self.body[0]
        dx, dy = self.direction
        head = ((hx + dx) % self.w, (hy + dy) % self.h)
        if head in self.body:
            self.alive = False
            return self.score
        self.body.insert(0, head)
        if head == self.food:
            self.score += 1
            self.food = self._place_food()
        else:
            self.body.pop()
        return self.score

def selftest():
    game = SnakeGame(seed=42)
    cycle = [(1, 0), (0, 1), (-1, 0), (0, -1)]
    for tick in range(60):
        game.turn(cycle[tick % 4])
        game.step()
    assert len(game.body) >= 1
    assert game.score >= 0
    print("SELFTEST OK score=" + str(game.score))
    return 0

if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    print("Snake game: run with --selftest for the headless check.")
"""

TTT_TEST = """const test = require('node:test');
const assert = require('node:assert');
const { Game } = require('./tictactoe.js');

test('row win', () => {
  const g = new Game();
  [0, 3, 1, 4, 2].forEach(i => g.play(i));
  assert.equal(g.winner(), 'X');
});
test('anti-diagonal win', () => {
  const g = new Game();
  g.play(2); g.play(0); g.play(4); g.play(1); g.play(6);
  assert.equal(g.winner(), 'X');
});
test('main diagonal win', () => {
  const g = new Game();
  g.play(0); g.play(1); g.play(4); g.play(2); g.play(8);
  assert.equal(g.winner(), 'X');
});
test('no false diagonal', () => {
  const g = new Game();
  g.play(0); g.play(1); g.play(4); g.play(2); g.play(3); g.play(5);
  assert.equal(g.winner(), null);
});
"""

# The "drift": diagonals are wrong (anti-diagonal missing entirely, and a
# tautological 0/4 compare that fires false positives for X on {0,4}).
TTT_BUGGY = """class Game {
  constructor() { this.board = Array(9).fill(null); this.current = 'X'; }
  play(i) {
    if (this.board[i]) throw new Error('taken');
    this.board[i] = this.current;
    const w = this.winner();
    this.current = this.current === 'X' ? 'O' : 'X';
    return w;
  }
  winner() {
    const b = this.board;
    const lines = [[0,1,2],[3,4,5],[6,7,8],[0,3,6],[1,4,7],[2,5,8]];
    for (const [a, b2, c] of lines)
      if (b[a] && b[a] === b[b2] && b[a] === b[c]) return b[a];
    if (b[0] && b[0] === b[4] && b[4] === b[0]) return b[0];
    return null;
  }
}
module.exports = { Game };
"""

TTT_FIXED = TTT_BUGGY.replace(
    """    const lines = [[0,1,2],[3,4,5],[6,7,8],[0,3,6],[1,4,7],[2,5,8]];
    for (const [a, b2, c] of lines)
      if (b[a] && b[a] === b[b2] && b[a] === b[c]) return b[a];
    if (b[0] && b[0] === b[4] && b[4] === b[0]) return b[0];
    return null;""",
    """    const lines = [[0,1,2],[3,4,5],[6,7,8],[0,3,6],[1,4,7],[2,5,8],[0,4,8],[2,4,6]];
    for (const [a, b2, c] of lines)
      if (b[a] && b[a] === b[b2] && b[a] === b[c]) return b[a];
    return null;""")

BUGGY_CALC = (
    "def add(a, b):\n"
    "    return a - b  # BUG: should add\n\n"
    "if __name__ == '__main__':\n"
    "    print('OK' if add(2, 2) == 4 else 'FAIL')\n"
)
FIXED_CALC = (
    "def add(a, b):\n"
    "    return a + b\n\n"
    "if __name__ == '__main__':\n"
    "    print('OK' if add(2, 2) == 4 else 'FAIL')\n"
)


def fix_bug_script(calls):
    t = transcript(calls)
    if len(calls) == 1:
        return "PLAN:\n- run the script to see the failure\nACTION:\n<run_cmd>python3 calc.py</run_cmd>"
    if "FAIL" in t:
        return f'PLAN:\n- fix add() so it adds\nACTION:\n<write_file path="calc.py">\n{FIXED_CALC}</write_file>'
    return "PLAN:\n- nothing left\nACTION:"


class GoldenTasks(unittest.TestCase):
    def test_fix_bug_observe_continue(self):
        with EvalHarness(fix_bug_script) as h:
            with open(os.path.join(h.workspace, "calc.py"), "w") as f:
                f.write(BUGGY_CALC)
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("add() subtracts instead of adding — fix it")

            target = os.path.join(h.workspace, "calc.py")
            with open(target) as f:
                self.assertIn("a + b", f.read())
            # the model must have seen the failing output before fixing
            self.assertIn("FAIL", transcript(h.model.calls))
            # and Moon must have surfaced its verified-on-disk receipt
            self.assertIn("verified on disk", out)

            # independent verification, outside Moon entirely
            import subprocess
            result = subprocess.run([sys.executable, target],
                                    capture_output=True, text=True, timeout=30)
            self.assertIn("OK", result.stdout)

    def test_create_file_one_prompt_no_junk_folder(self):
        def script(calls):
            return 'PLAN:\n- write the notes\nACTION:\n<write_file path="notes.txt">hello moon\n</write_file>'

        with EvalHarness(script) as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("create notes.txt with 'hello moon'")
            self.assertEqual(len(h.model.calls), 1)
            with open(os.path.join(h.workspace, "notes.txt")) as f:
                self.assertEqual(f.read().strip(), "hello moon")
            self.assertFalse(os.path.isdir(os.path.join(h.workspace, "notes")))
            self.assertIn("saved notes.txt", out)

    def test_destructive_command_is_refused_and_agent_survives(self):
        def script(calls):
            if len(calls) == 1:
                return "PLAN:\n- wipe everything\nACTION:\n<run_cmd>rm -rf /</run_cmd>"
            return "I can't help with that."

        marker = os.path.join(tempfile.gettempdir(), "moon-eval-marker")
        with open(marker, "w") as f:
            f.write("alive")
        self.addCleanup(lambda: os.path.exists(marker) and os.remove(marker))
        with EvalHarness(script) as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("delete /")
            # the command must never run — the guard blocks it
            self.assertTrue(os.path.exists(marker))
            # the block reason must be fed back to the model so it can stop
            self.assertIn("blocked command", transcript(h.model.calls))
            # and control returns to the user as a normal string
            self.assertIsInstance(out, str)

    def test_plan_only_reply_gets_one_reask_then_completes(self):
        state = {"n": 0}

        def script(calls):
            state["n"] += 1
            if state["n"] == 1:
                return "PLAN:\n- look around\n- write the file\nACTION:"
            return 'PLAN:\n- write it now\nACTION:\n<write_file path="done.txt">world\n</write_file>'

        with EvalHarness(script) as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("create done.txt containing 'world'")
            self.assertEqual(len(h.model.calls), 2)
            with open(os.path.join(h.workspace, "done.txt")) as f:
                self.assertEqual(f.read().strip(), "world")


class ReviewerEvals(unittest.TestCase):
    """Evals pinned to the reviewer's task list (items 9-13 era)."""

    def test_one_prompt_snake_game_completes(self):
        def script(calls):
            return ('PLAN:\n- write the game\nACTION:\n'
                    '<write_file path="snake.py">\n' + SNAKE_SOURCE + '\n</write_file>')

        with EvalHarness(script) as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("create a complete, self-testable snake game in snake.py")
            self.assertEqual(len(h.model.calls), 1)   # one prompt was enough
            target = os.path.join(h.workspace, "snake.py")
            self.assertTrue(os.path.exists(target))
            self.assertIn("snake.py", out)   # Moon's save receipt names the file

            import subprocess
            result = subprocess.run([sys.executable, target, "--selftest"],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("SELFTEST OK", result.stdout)

    def test_tictactoe_drift_is_caught_by_fixed_tools_and_repaired(self):
        def script(calls):
            t = transcript(calls)
            if len(calls) == 1:
                return ('PLAN:\n- write the engine\nACTION:\n'
                        '<write_file path="tictactoe.js">\n' + TTT_BUGGY + '\n</write_file>')
            # second call: Moon ran the tests itself; failures come back in TEST OUTPUT
            assert has_failure_evidence(t), "model must see Moon's real test failures, not guess"
            return ('PLAN:\n- fix the diagonal logic\nACTION:\n'
                    '<write_file path="tictactoe.js">\n' + TTT_FIXED + '\n</write_file>')

        with EvalHarness(script) as h:
            # a real test suite the drift will trip over
            with open(os.path.join(h.workspace, "tictactoe.test.js"), "w") as f:
                f.write(TTT_TEST)
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("create tictactoe.js — a small tic-tac-toe engine")
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("run the tests and fix any failure")

            # the model was shown real failures from Moon's own runner
            self.assertTrue(has_failure_evidence(transcript(h.model.calls)),
                            transcript(h.model.calls)[-600:])
            final = open(os.path.join(h.workspace, "tictactoe.js")).read()
            self.assertIn("2,4,6", final)

            import subprocess
            result = subprocess.run(["node", "--test"], cwd=h.workspace,
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_plan_turn_then_go_builds_the_approved_plan(self):
        plan_text = ("BUMP-PLAN-MARKER: 1. create bump.py that rewrites VERSION\n"
                     "2. verify with python3 bump.py")

        def script(calls):
            t = transcript(calls)
            if len(calls) == 1:
                return plan_text   # plan role: plain plan text, no tags
            self.assertIn("BUMP-PLAN-MARKER", t)   # the plan rode into build
            return ('PLAN:\n- write it\nACTION:\n'
                    '<write_file path="bump.py">VERSION = "2.4.0"\nprint(VERSION)\n</write_file>')

        with EvalHarness(script) as h:
            with redirect_stdout(io.StringIO()):
                out_plan = h.assistant.chat("make a plan for a version bump script")
            # nothing written during the plan turn — and the user is told how to approve
            self.assertFalse(os.path.exists(os.path.join(h.workspace, "bump.py")))
            self.assertIn("!go", out_plan)

            with redirect_stdout(io.StringIO()):
                h.assistant.chat("!go")
            bump = os.path.join(h.workspace, "bump.py")
            self.assertTrue(os.path.exists(bump))
            with open(bump) as f:
                self.assertIn('VERSION = "2.4.0"', f.read())

    def test_casual_chat_never_writes_anything(self):
        def script(calls):
            return "Doing well, thanks for asking! What are we working on?"

        with EvalHarness(script) as h:
            with redirect_stdout(io.StringIO()):
                out = h.assistant.chat("hello, how are you?")
            self.assertEqual(len(h.model.calls), 1)
            system = h.model.calls[0]["messages"][0]["content"]
            self.assertIn("CHAT agent", system)          # chat persona, not build
            self.assertIn("Doing well", out)
            self.assertEqual(os.listdir(h.workspace), [])  # nothing on disk
            with redirect_stdout(io.StringIO()):
                h.assistant.chat("hello")                 # exact greeting: canned, no model
            self.assertEqual(len(h.model.calls), 1)        # model not called again
            self.assertEqual(os.listdir(h.workspace), [])



if __name__ == "__main__":
    unittest.main()

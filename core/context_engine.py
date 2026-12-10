from __future__ import annotations
import math
import os, re
from core.file_manager import FileManager
from core.project_scanner import ProjectScanner
from core.sanitize import sanitize_file_content

TOKEN_BUDGET  = 2500   # default when no model hint is given
SNIPPET_RADIUS = 25

# Context-window-aware retrieval budgets, in characters. Free/small models
# stay lean; big-context models may see much more of the repo per prompt.
# Unknown models get the default. Numbers are deliberately conservative —
# Moon's own tool scaffolding rides in the same prompt.
_MODEL_CHAR_BUDGETS = (
    ("claude", 60000), ("anthropic/", 60000), ("gpt-4", 60000), ("openai/", 50000),
    ("gemini", 60000), ("google/", 60000), ("deepseek", 24000), ("z-ai/", 24000),
    ("qwen", 16000), ("mistral", 16000), ("meta-llama", 16000), ("kimi", 40000),
    ("nemotron", 32000), ("poolside", 32000),
)

def token_budget_for(model) -> int:
    m = (model or "").lower()
    for marker, budget in _MODEL_CHAR_BUDGETS:
        if marker in m:
            return budget
    return TOKEN_BUDGET


CODE_EXTENSIONS = {".py",".js",".ts",".jsx",".tsx",".java",".go",".rs",".c",".cpp",".h",".cs",".html",".css",".json",".yaml",".yml",".sh",".sql"}
SKIP_CONTEXT = {"hi","hello","hey","thanks","ok","okay","yes","no","sure","cool","nice","great","good"}

class ContextEngine:
    def __init__(self, workspace: str):
        self.workspace = os.path.abspath(workspace)
        self.fm = FileManager(workspace)
        self.scanner = ProjectScanner(workspace)

    def build_context(self, query: str, scope: str = "", model: str = None) -> str:
        q = query.lower().strip()
        if any(q.startswith(s) for s in SKIP_CONTEXT): return ""
        if len(query.split()) < 4 and not re.search(r'\w+\.\w{1,6}', query): return ""

        parts = []
        budget = token_budget_for(model)
        mentioned = self._extract_file_mentions(query)
        if scope:
            scope_prefix = scope.rstrip("/") + "/"
            mentioned = [f for f in mentioned if f == scope or f.startswith(scope_prefix)]

        for fname in mentioned:
            content = self._slice_relevant(fname, query)
            if content:
                block = f"[{fname}]\n{content}"
                parts.append(block)
                budget -= len(block)
                if budget < 300: break

        if not mentioned and self._needs_project_context(query):
            tree = self.scanner.tree(scope) if scope else self.scanner.tree()
            block = f"[tree]\n{tree}"
            if len(block) < budget:
                parts.append(block)

        return "\n\n".join(parts).strip()

    # ── Retrieval scoring (stdlib BM25 over lines) ───────────────────────────
    @staticmethod
    def _split_identifier(tok: str) -> list[str]:
        tok = tok.replace("_", " ").replace("-", " ")
        tok = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", tok)
        tok = re.sub(r"([A-Z])([A-Z][a-z])", r"\1 \2", tok)
        return [t.lower() for t in tok.split() if t]

    @classmethod
    def _tokenize(cls, text: str) -> list[str]:
        out: list[str] = []
        for tok in re.findall(r"[A-Za-z0-9_\-]+", text):
            out.extend(cls._split_identifier(tok))
        return out

    def _bm25_line_scores(self, lines: list[str], keywords: list[str]) -> list[float]:
        """BM25 (k1=1.5, b=0.75) with prefix-match discounting.

        Each line is a document. Query terms shorter than 4 chars must match
        exactly; longer terms may prefix-match a token at half weight, so
        'auth' still finds `authenticate_user` without swamping the ranking.
        """
        tokenized = [self._tokenize(l) for l in lines]
        n_docs = len(tokenized)
        avgdl = (sum(len(t) for t in tokenized) / n_docs) if n_docs else 1.0
        if avgdl == 0:
            avgdl = 1.0
        # document frequency per keyword
        df = {}
        for kw in set(keywords):
            df[kw] = sum(
                1 for terms in tokenized
                if any(t == kw or (len(kw) >= 4 and t.startswith(kw)) for t in terms))
        k1, b = 1.5, 0.75
        scores = []
        for terms in tokenized:
            dl = len(terms) or 1
            counts: dict[str, float] = {}
            for t in terms:
                for kw in keywords:
                    if t == kw:
                        counts[kw] = counts.get(kw, 0.0) + 1.0
                    elif len(kw) >= 4 and t.startswith(kw):
                        counts[kw] = counts.get(kw, 0.0) + 0.5
            s = 0.0
            for kw, tf in counts.items():
                f = df.get(kw, 0)
                idf = math.log(1 + (n_docs - f + 0.5) / (f + 0.5))
                s += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / avgdl))
            scores.append(s)
        return scores

    def _slice_relevant(self, path: str, query: str) -> str:
        content = self.fm.read_capped(path, 8000)
        if not content: return ""
        content = sanitize_file_content(content)
        lines = content.splitlines()
        if len(lines) <= 60: return content

        keywords = self._extract_keywords(query)
        # Split identifier-shaped keywords the same way documents are
        # tokenized, so "refresh_session" matches refresh + session docs.
        expanded = []
        for w in keywords:
            parts = [t for t in self._split_identifier(w) if len(t) >= 2]
            expanded.extend(parts or [w])
        keywords = list(dict.fromkeys(expanded))
        if not keywords:
            return "\n".join(lines[:50]) + f"\n... [{len(lines)-50} more lines]"

        scores = self._bm25_line_scores(lines, keywords)
        if not any(s > 0 for s in scores):
            return "\n".join(lines[:50]) + f"\n... [{len(lines)-50} more lines]"

        # Best WINDOW, not best single line — prefer the region dense with
        # relevant terms (a genuinely on-topic function) over one loud line.
        window = 2 * SNIPPET_RADIUS + 1
        prefix = [0.0]
        for s in scores:
            prefix.append(prefix[-1] + s)
        best_start, best_sum = 0, -1.0
        for start in range(len(lines)):
            end = min(len(lines), start + window)
            total = prefix[end] - prefix[start]
            if total > best_sum:
                best_sum, best_start = total, start

        start = best_start
        end   = min(len(lines), start + window)
        return f"... [lines {start+1}-{end} of {len(lines)}]\n" + "\n".join(lines[start:end])

    def summarize_project(self) -> str:
        lines = []
        for fpath in self.scanner.list_files(list(CODE_EXTENSIONS)):
            content = self.fm.read_capped(fpath, 100)
            if content:
                lines.append(f"  {fpath}: {content.splitlines()[0][:80]}")
            if len("\n".join(lines)) > 2000: break
        return "\n".join(lines) or "  (empty)"

    def _extract_file_mentions(self, query: str) -> list[str]:
        found = []
        for c in re.findall(r'[\w./\\-]+\.\w{1,10}', query):
            c = c.replace("\\", "/")
            if self.fm.exists(c): found.append(c)
        return found

    def _extract_keywords(self, query: str) -> list[str]:
        stop = {"create","edit","delete","read","file","the","a","an","in","for","to","of","and","or","my","this","that","code","function","class","add","with","use","make","fix","bug","error","update","change","modify"}
        return [w for w in re.findall(r'\b[a-zA-Z_]\w*\b', query.lower()) if w not in stop and len(w) > 2]

    def _needs_project_context(self, query: str) -> bool:
        return any(t in query.lower() for t in {"project","analyze","refactor","structure","folder","all files","codebase","overview","workspace","tree"})

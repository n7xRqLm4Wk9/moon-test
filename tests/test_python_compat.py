"""Guard the advertised Python 3.8+ support."""
import ast
import os
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class TestPythonCompat(unittest.TestCase):
    def test_modules_using_pep604_annotations_postpone_evaluation(self):
        offenders = []
        for path in sorted(ROOT.glob("**/*.py")):
            if ".git" in path.parts:
                continue
            source = path.read_text(encoding="utf-8")
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            has_future = any(
                isinstance(n, ast.ImportFrom) and n.module == "__future__"
                and any(a.name == "annotations" for a in n.names)
                for n in tree.body
            )
            uses_pep604 = any(
                isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr)
                for n in ast.walk(tree)
            )
            if uses_pep604 and not has_future:
                offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [])

    def test_install_docs_claim_is_specific(self):
        requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("Python 3.8+", requirements)


if __name__ == "__main__":
    unittest.main()

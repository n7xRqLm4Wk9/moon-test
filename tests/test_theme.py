"""Moon's terminal accent matches the black-and-white website."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core.theme as theme  # noqa: E402

OLD_PURPLE = "157;" + "92;255"


class TestTheme(unittest.TestCase):
    def test_accent_is_white_not_purple(self):
        self.assertEqual(theme.ACCENT, "\033[38;2;255;255;255m")
        self.assertNotIn(OLD_PURPLE, theme.ACCENT)
        self.assertIs(theme.CY, theme.ACCENT)
        self.assertIs(theme.OR, theme.ACCENT)

    def test_no_source_file_hardcodes_the_old_purple(self):
        root = Path(__file__).resolve().parent.parent
        for path in root.rglob("*.py"):
            if any(part in {".git", "__pycache__"} for part in path.parts):
                continue
            with self.subTest(path=path):
                self.assertNotIn(OLD_PURPLE, path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

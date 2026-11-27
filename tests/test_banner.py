"""The REPL banner must always tell the person which Moon they're running."""
import re
import unittest

import main
from config.settings import APP_VERSION

ANSI = re.compile(r"\x1b\[[0-9;]*m")


class Banner(unittest.TestCase):
    def test_banner_shows_current_version(self):
        plain = ANSI.sub("", main.BANNER)
        self.assertIn(f"v{APP_VERSION}", plain)

    def test_banner_version_matches_settings(self):
        # settings is the single source of truth — updater's fallback must agree
        from core import updater
        self.assertEqual(updater.APP_VERSION, APP_VERSION)


if __name__ == "__main__":
    unittest.main()

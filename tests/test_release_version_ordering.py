"""Check numeric release ordering across the updater and both launchers."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import tempfile
import unittest

from core import updater

ROOT = Path(__file__).resolve().parent.parent



class ReleaseVersionOrderingTests(unittest.TestCase):
    def test_updater_orders_numeric_versions(self):
        for newer, older in (('3.0.0', '2.6.0'), ('2.10.0', '2.9.0')):
            with self.subTest(newer=newer, older=older):
                self.assertTrue(updater.is_newer(newer, older))
                self.assertFalse(updater.is_newer(older, newer))
                self.assertFalse(updater.is_newer(newer, newer))

    def test_both_launchers_order_cached_runtimes_numerically(self):
        for launcher in (ROOT / 'launch.py', ROOT / 'pkg' / 'npm' / 'launch.py'):
            spec = importlib.util.spec_from_file_location('ordering_launcher', launcher)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            with self.subTest(launcher=str(launcher)), tempfile.TemporaryDirectory() as root:
                expected = ['v2.6.0', 'v2.9.0', 'v2.10.0', 'v3.0.0']
                for tag in reversed(expected):
                    directory = Path(root) / tag
                    directory.mkdir()
                    (directory / 'main.py').touch()
                self.assertEqual([Path(p).name for p in module.cached_runtimes(root)], expected)
                tag, path = module.newest_cached(root)
                self.assertEqual(tag, expected[-1])
                self.assertEqual(Path(path).name, expected[-1])

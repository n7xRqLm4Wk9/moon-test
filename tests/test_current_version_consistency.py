"""Keep package, application, and updater fallback versions in sync."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import unittest

from config import settings
from core import updater

ROOT = Path(__file__).resolve().parent.parent


def version_literal(path: Path) -> str:
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    values = [node.value for node in ast.walk(tree)
              if isinstance(node, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == 'APP_VERSION'
                      for target in node.targets)]
    if len(values) != 1:
        raise AssertionError(f'{path}: expected one APP_VERSION assignment')
    value = ast.literal_eval(values[0])
    if not isinstance(value, str) or not value:
        raise AssertionError(f'{path}: APP_VERSION must be a nonempty string')
    return value


class CurrentVersionConsistencyTests(unittest.TestCase):
    def test_package_settings_and_updater_versions_match(self):
        package = json.loads((ROOT / 'pkg/npm/package.json').read_text(encoding='utf-8'))
        expected = version_literal(ROOT / 'config/settings.py')
        self.assertEqual(package['version'], expected)
        self.assertEqual(version_literal(ROOT / 'core/updater.py'), expected)
        self.assertEqual(settings.APP_VERSION, expected)
        self.assertEqual(updater.APP_VERSION, expected)

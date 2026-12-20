"""A JSON wrapper and its child are not separate model requests."""
from __future__ import annotations

import json
import unittest

from ai.native_tools import json_calls_from


class JsonCallDeduplicationTests(unittest.TestCase):
    def test_bare_wrapper_is_parsed_once_and_separate_replies_remain(self):
        raw = json.dumps({'tool_calls': [
            {'tool': 'run_cmd', 'args': {'cmd': 'echo one'}}]})
        self.assertEqual(len(json_calls_from(raw)), 1)
        self.assertEqual(len(json_calls_from(raw + '\n' + raw)), 2)
        self.assertEqual(len(json_calls_from('```json\n' + raw + '\n```')), 1)

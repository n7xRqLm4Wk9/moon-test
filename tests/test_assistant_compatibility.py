"""Compatibility of the historical assistant import surface."""
import importlib
import importlib.util
import unittest

from ai.assistant import (
    Assistant, AssistantConfig, UndoManager, Thinking, validate_path,
    build_system_prompt, hide_plan_scaffold, compact_for_history, cap_output,
    DIGEST_TOKEN_THRESHOLD, DIGEST_MIN_ENTRIES, estimate_tokens,
    SLASH_ALIASES, HELP_ESSENTIALS, MODELS, _help_groups, _known_commands,
)


class TestAssistantCompatibility(unittest.TestCase):
    def test_historical_names_import(self):
        names = (Assistant, AssistantConfig, UndoManager, Thinking, validate_path,
                 build_system_prompt, hide_plan_scaffold, compact_for_history,
                 cap_output, DIGEST_TOKEN_THRESHOLD, DIGEST_MIN_ENTRIES,
                 estimate_tokens, SLASH_ALIASES, HELP_ESSENTIALS, MODELS,
                 _help_groups, _known_commands)
        self.assertTrue(all(name is not None for name in names))

    def test_undo_class_identity(self):
        self._assert_moved_class('core.undo_manager', 'UndoManager', UndoManager)

    def test_thinking_class_identity(self):
        self._assert_moved_class('ai.assistant_ui', 'Thinking', Thinking)

    def _assert_moved_class(self, module_name, class_name, old_class):
        if importlib.util.find_spec(module_name) is None:
            self.skipTest('destination module not created yet')
        self.assertIs(old_class, getattr(importlib.import_module(module_name), class_name))

    def test_undo_uses_patched_assistant_shutil(self):
        import os
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        import ai.assistant as assistant_module
        with tempfile.TemporaryDirectory() as root:
            source = os.path.join(root, 'source')
            with open(source, 'w') as stream:
                stream.write('original')
            copy = Mock()
            with patch.object(UndoManager, 'ROOT', root), \
                 patch.object(assistant_module, 'shutil', SimpleNamespace(copy2=copy)):
                UndoManager(root).backup(source)
            copy.assert_called_once()

    def test_project_edit_commands_use_patched_assistant_subprocess(self):
        import os
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        import ai.assistant as assistant_module
        with tempfile.TemporaryDirectory() as root:
            assistant = Assistant.__new__(Assistant)
            assistant.workspace = root
            assistant._validated_path = lambda path, **kwargs: (True, path)
            run = Mock()
            with patch.object(assistant_module, 'subprocess', SimpleNamespace(run=run)), \
                 patch.dict(os.environ, {'EDITOR': 'test-editor'}):
                assistant._instructions_cmd(['edit'])
                assistant._memory_cmd(['edit'])
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args_list[0].args[0], ['test-editor', assistant.moon_md_path])
            self.assertEqual(run.call_args_list[1].args[0], ['test-editor', assistant.memory_path()])

"""Small fake-model harness: no network, deterministic Assistant replies."""
from __future__ import annotations

import os
import shutil
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import ai.assistant as assistant_module


class FakeModel:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, messages, model=None, **kwargs):
        self.calls.append({"messages": messages, "model": model, "kwargs": kwargs})
        return (self.outputs.pop(0) if self.outputs else ""), None


class FakeStore:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value
        return True

    def last_project(self):
        return None

    def remember_project(self, *a, **k):
        return True


class FakeUndo:
    def __init__(self):
        self._manifest = []
        self.backed_up = []

    def backup(self, path):
        self.backed_up.append(path)

    def save_manifest(self):
        pass


class FakeModelHarness:
    """Patch the network and logging layers, then build a real Assistant."""

    def __init__(self, *outputs, workspace=None, settings=None, security_mode="low"):
        self.security_mode = security_mode
        self.model = FakeModel(*outputs)
        self._own_workspace = workspace is None
        self.workspace = workspace or tempfile.mkdtemp(prefix="moon-fake-model-")
        self.store = FakeStore()
        if settings:
            self.store.settings.update(settings)
        self.undo = FakeUndo()
        self._state_dir = tempfile.mkdtemp(prefix="moon-moon-home-")
        self._patchers = []

    def __enter__(self):
        self._patchers = [
            patch.object(assistant_module, "SessionStore", lambda: self.store),
            patch.object(assistant_module, "UndoManager", lambda *a, **k: self.undo),
            patch.object(assistant_module, "call_resilient", self.model),
            patch.dict(os.environ, {"MOON_CHANGE_LOG": "0", "MOON_HOME": self._state_dir}),
        ]
        for p in self._patchers:
            p.start()
        self.assistant = assistant_module.Assistant(self.workspace, security_mode=self.security_mode)
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patchers):
            p.stop()
        if self._own_workspace:
            shutil.rmtree(self.workspace, ignore_errors=True)
        shutil.rmtree(self._state_dir, ignore_errors=True)
        return False

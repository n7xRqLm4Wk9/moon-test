"""Workspace-scoped undo backups."""
from __future__ import annotations
import hashlib
import json
import os
import time
from core.theme import DIM, OK as GRN, RST


class UndoManager:
    """Backs up files before writing, supports single-level undo.

    Backups are kept per workspace (so `!undo` can't restore files from a
    different project after a restart), written with 0600 permissions,
    and pruned after MAX_AGE_SECONDS so ~/.moon_undo doesn't grow forever.
    """

    ROOT = os.path.join(os.path.expanduser("~"), ".moon_undo")
    MAX_BACKUPS = 50
    MAX_AGE_SECONDS = 7 * 24 * 60 * 60

    def __init__(self, workspace: str | None = None):
        key = (hashlib.sha256(os.path.realpath(workspace).encode()).hexdigest()[:12]
               if workspace else "global")
        self.UNDO_DIR = os.path.join(self.ROOT, key)
        os.makedirs(self.UNDO_DIR, exist_ok=True)
        try:
            os.chmod(self.UNDO_DIR, 0o700)
        except OSError:
            pass
        self._manifest: list[dict] = []
        self._load_manifest()
        self._prune()

    @property
    def _manifest_path(self) -> str:
        return os.path.join(self.UNDO_DIR, "manifest.json")

    def _load_manifest(self) -> None:
        try:
            with open(self._manifest_path) as f:
                data = json.load(f)
            if isinstance(data, list):
                self._manifest = [
                    e for e in data
                    if isinstance(e, dict) and e.get("original") and e.get("backup")
                ]
        except Exception:
            pass

    def _prune(self) -> None:
        """Drop backups no longer referenced by the manifest and any
        older than the retention window."""
        now = time.time()
        keep = {e["backup"] for e in self._manifest}
        removed = set()
        try:
            names = os.listdir(self.UNDO_DIR)
        except OSError:
            return
        for name in names:
            full = os.path.join(self.UNDO_DIR, name)
            if name == "manifest.json" or not os.path.isfile(full):
                continue
            try:
                stale = (now - os.path.getmtime(full)) > self.MAX_AGE_SECONDS
            except OSError:
                stale = True
            if full not in keep or stale:
                try:
                    os.remove(full)
                    removed.add(full)
                except OSError:
                    pass
        if removed:
            self._manifest = [e for e in self._manifest if e["backup"] not in removed]

        if len(self._manifest) > self.MAX_BACKUPS:
            for entry in self._manifest[:-self.MAX_BACKUPS]:
                try:
                    os.remove(entry["backup"])
                except OSError:
                    pass
            self._manifest = self._manifest[-self.MAX_BACKUPS:]

    def backup(self, path: str) -> None:
        if not os.path.exists(path):
            return
        # flatten to a single filename-safe component: '/', '\' and the whole
        # Windows-illegal set (incl. ':' from drive letters) become '_'
        rel = path.replace("/", "_").replace("\\", "_")
        for bad in '<>:"|?*':
            rel = rel.replace(bad, "_")
        rel = rel.lstrip("_")
        ts = str(int(time.time() * 1000))
        backup = os.path.join(self.UNDO_DIR, f"{ts}_{rel}")
        from ai import assistant as assistant_module
        assistant_module.shutil.copy2(path, backup)
        try:
            os.chmod(backup, 0o600)
        except OSError:
            pass
        self._manifest.append({"original": path, "backup": backup})
        self._prune()

    def save_manifest(self) -> None:
        mpath = self._manifest_path
        try:
            with open(mpath, "w") as f:
                json.dump(self._manifest, f)
            os.chmod(mpath, 0o600)
        except Exception:
            pass
        self._prune()

    def undo(self) -> str:
        manifest = list(self._manifest)
        if not manifest:
            return f"{DIM}  nothing to undo{RST}"

        restored = []
        for entry in reversed(manifest):
            orig, bak = entry["original"], entry["backup"]
            if os.path.exists(bak):
                os.makedirs(os.path.dirname(os.path.abspath(orig)), exist_ok=True)
                from ai import assistant as assistant_module
                assistant_module.shutil.copy2(bak, orig)
                restored.append(orig)
            try:
                os.remove(bak)
            except OSError:
                pass

        self._manifest.clear()
        try:
            os.remove(self._manifest_path)
        except OSError:
            pass
        self._prune()

        if restored:
            lines = [f"{GRN}  ✓ undone — {len(restored)} file{'s' if len(restored)>1 else ''} restored{RST}"]
            for r in restored:
                lines.append(f"  {DIM}↩ {r}{RST}")
            return "\n".join(lines)
        return f"{DIM}  nothing to restore{RST}"

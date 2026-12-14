"""Bounded, metadata-only prewarm for a local Code Space workspace.

This index is intentionally not a VS Code file provider. VS Code's existing
filesystem watcher remains authoritative for reads, saves and live changes.
A warm scan populates the OS directory-entry cache without loading file bytes
or blocking Textual's event loop. Individual directories are invalidated by
their modification time when explicitly requested.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import os
from pathlib import Path
import threading
import time


SKIP_RECURSION = frozenset({
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".cache", "site-packages",
})


@dataclass(frozen=True)
class PathEntry:
    name: str
    is_directory: bool


class WorkspacePathIndex:
    """Metadata-only, bounded workspace directory index (never file content)."""

    def __init__(self, root, *, max_entries=12000, max_seconds=1.2):
        self.root = Path(root).resolve()
        self.max_entries = max(1, int(max_entries))
        self.max_seconds = max(0.01, float(max_seconds))
        self._lock = threading.RLock()
        self._directories = {}
        self._total_entries = 0

    def _scan_directory(self, directory, *, limit=None, deadline=None):
        items = []
        with os.scandir(directory) as children:
            for entry in children:
                if limit is not None and len(items) >= limit:
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    break
                try:
                    items.append(PathEntry(entry.name, entry.is_dir(follow_symlinks=False)))
                except OSError:
                    continue
        return tuple(sorted(items, key=lambda e: (not e.is_directory, e.name.casefold())))

    def warm(self):
        """Scan paths once after editor startup, with strict I/O and time bounds."""
        pending = deque([self.root])
        visited = set()
        deadline = time.monotonic() + self.max_seconds
        staged = {}
        count = 0
        while pending and count < self.max_entries and time.monotonic() < deadline:
            directory = pending.popleft()
            if directory in visited:
                continue
            visited.add(directory)
            try:
                stamp = directory.stat().st_mtime_ns
                items = self._scan_directory(
                    directory, limit=self.max_entries - count, deadline=deadline)
            except OSError:
                continue
            staged[directory] = (stamp, items)
            count += len(items)
            for item in items:
                if item.is_directory and item.name not in SKIP_RECURSION:
                    pending.append(directory / item.name)
        with self._lock:
            self._directories = staged
            self._total_entries = count
        return {"directories": len(staged), "entries": count}

    def directory(self, directory):
        """Return cached names when fresh; rescan only a changed directory."""
        path = Path(directory).resolve()
        if path != self.root and self.root not in path.parents:
            raise ValueError("Directory must be inside Code Space workspace")
        try:
            stamp = path.stat().st_mtime_ns
            if not path.is_dir():
                raise NotADirectoryError(path)
        except OSError:
            with self._lock:
                self._directories.pop(path, None)
            return ()
        with self._lock:
            saved = self._directories.get(path)
            if saved is not None and saved[0] == stamp:
                return saved[1]
        try:
            names = self._scan_directory(path, limit=self.max_entries)
        except OSError:
            names = ()
        with self._lock:
            self._directories[path] = (stamp, names)
        return names

    @property
    def totals(self):
        with self._lock:
            return {"directories": len(self._directories), "entries": self._total_entries}

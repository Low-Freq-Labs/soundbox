"""Disposable metadata-only scheduling receipts, never content/ownership proofs.

A receipt suppresses repeated background preparation only. Interactive readers
and exporters retain their independent validation. Missing/corrupt inventories
are ordinary cold starts; inaccessible inputs cannot produce a reusable receipt.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Iterable
from .cache_locks import cache_lock


def signature(paths: Iterable[Path], policy: object) -> str | None:
    rows = []
    try:
        for path in paths:
            try:
                st = path.stat()
                identity = [st.st_dev, st.st_ino, st.st_mode, st.st_size,
                            st.st_mtime_ns, st.st_ctime_ns, getattr(st, 'st_flags', 0)]
            except FileNotFoundError:
                identity = None
            rows.append([str(path), identity])
        raw = json.dumps([policy, rows], sort_keys=True, allow_nan=False).encode()
        return hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError, TypeError):
        return None


class PreparationInventory:
    def __init__(self, path: Path):
        self.path = path
        try:
            if path.stat().st_size > 16 * 1024**2:
                raise ValueError('Oversized preparation inventory')
            raw = json.loads(path.read_text())
            self.rows = {k: v for k, v in raw.items()
                         if isinstance(k, str) and isinstance(v, str)}
        except (OSError, ValueError, AttributeError):
            self.rows = {}
        self.dirty = False
        self._updates: dict[str, str] = {}
        self._removals: dict[str, str] = {}

    def matches(self, key: str, value: str | None) -> bool:
        return value is not None and self.rows.get(key) == value

    def remember(self, key: str, before: str | None, after: str | None) -> None:
        with cache_lock(self.path):
            if before is not None and before == after and not self.matches(key, after):
                self.rows[key] = before
                self._updates[key] = before
                self._removals.pop(key, None)
                self.dirty = True

    def prune(self, keys: Iterable[str]) -> None:
        keep = set(keys)
        with cache_lock(self.path):
            stale = self.rows.keys() - keep
            for key in stale:
                self._removals[key] = self.rows.pop(key)
                self._updates.pop(key, None)
            self.dirty |= bool(stale)

    def forget(self, key: str) -> None:
        with cache_lock(self.path):
            if key in self.rows:
                self._removals[key] = self.rows.pop(key)
                self._updates.pop(key, None)
                self.dirty = True

    def flush(self) -> None:
        with cache_lock(self.path):
            self._flush()

    def _flush(self) -> None:
        if not self.dirty:
            return
        try:
            if self.path.stat().st_size > 16 * 1024**2:
                raise ValueError('Oversized preparation inventory')
            raw = json.loads(self.path.read_text())
            current = {key: value for key, value in raw.items()
                       if isinstance(key, str) and isinstance(value, str)}
        except (OSError, ValueError, AttributeError):
            current = {}
        for key, before in self._removals.items():
            if current.get(key) == before:
                current.pop(key)
        current.update(self._updates)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix='.preparation-', dir=self.path.parent)
        try:
            with os.fdopen(fd, 'w') as stream:
                json.dump(current, stream, sort_keys=True)
            os.replace(name, self.path)
            self.rows = current
            self._updates.clear()
            self._removals.clear()
            self.dirty = False
        finally:
            Path(name).unlink(missing_ok=True)

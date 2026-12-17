"""Shared path locks for disposable cache metadata and individual derivatives.

Registry ownership is weak. Its mutex protects only lookup; each returned lock
covers one cache index or content key, never source capture or whole exports.
"""
from contextlib import contextmanager
import os
import json
from threading import Lock, RLock
from _thread import RLock as RLockType
from weakref import WeakValueDictionary

_LOCKS: WeakValueDictionary[str, RLockType] = WeakValueDictionary()
_GUARD = Lock()


@contextmanager
def cache_lock(path):
    path = os.fspath(path)
    key = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
    with _GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = RLock()
            _LOCKS[key] = lock
    with lock:
        yield


def source_index_rows(path):
    """Read bounded disposable source hints; malformed rows never join a merge."""
    try:
        if path.stat().st_size > 16 * 1024**2:
            return {}
        raw=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(raw,dict):
            return {}
        return {key:row for key,row in raw.items() if isinstance(row,dict)
                and all(type(row.get(field)) is int
                        for field in ('dev','ino','size','mtime_ns','ctime_ns'))
                and isinstance(row.get('source_sha256'),str)
                and len(row['source_sha256'])==64
                and all(char in '0123456789abcdef' for char in row['source_sha256'])}
    except (OSError,ValueError,AttributeError):
        return {}

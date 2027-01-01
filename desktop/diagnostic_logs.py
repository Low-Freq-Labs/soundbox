"""Bounded, process-owned diagnostics. Logging must never veto editing or Quit."""
from __future__ import annotations

from contextlib import suppress
import faulthandler
import fcntl
import io
import os
from pathlib import Path
import stat
import threading
import weakref


_LIMIT = 1024 * 1024
_CURRENT = 'desktop.log'
_PREVIOUS = 'desktop.previous.log'
_CRASH = 'crash.log'


def _regular(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise OSError('Not a private log file')


def _open(folder, name, *, exclusive=False):
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
    if exclusive:
        flags |= os.O_EXCL
    fd = os.open(name, flags, 0o600, dir_fd=folder)
    try:
        _regular(os.fstat(fd))
        return os.fdopen(fd, 'a+b', buffering=0)
    except BaseException:
        os.close(fd)
        raise


def _check(folder, name, file):
    info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    _regular(info)
    if not os.path.samestat(info, os.fstat(file.fileno())):
        raise OSError('Log file changed')
    return info.st_size


def _write(file, data):
    view = memoryview(data)
    while view:
        written = os.write(file.fileno(), view)
        if not written:
            raise OSError('Short log write')
        view = view[written:]


def _crash_file(folder):
    # Never rotate an enabled fault descriptor. One fatal trace may take the
    # file over budget until next startup. Preserve the original on trim error.
    current = _open(folder, _CRASH)
    if os.fstat(current.fileno()).st_size <= _LIMIT:
        return current
    with current:
        current.seek(-_LIMIT, os.SEEK_END)
        tail = current.read(_LIMIT)
        if len(tail) != _LIMIT:
            raise OSError('Short crash log read')
        name = 'crash.pending'
        try:
            pending = _open(folder, name, exclusive=True)
        except FileExistsError:
            # Preserve a disputed or interrupted trim. Never sweep stale files.
            name = 'crash.retry'
            pending = _open(folder, name, exclusive=True)
        try:
            _write(pending, tail)
            os.fsync(pending.fileno())
            _check(folder, _CRASH, current)
            _check(folder, name, pending)
            os.replace(name, _CRASH, src_dir_fd=folder, dst_dir_fd=folder)
            return pending
        except OSError:
            with suppress(OSError):
                _check(folder, name, pending)
                os.unlink(name, dir_fd=folder)
            pending.close()
            raise


class DesktopLog(io.TextIOBase):
    """One lock and file position across logging, packaged stdout and stderr."""

    def __init__(self, root: Path):
        super().__init__()
        directory = root / 'diagnostics-v1'
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        weakref.finalize(self, os.close, folder)
        owner = os.fstat(folder)
        if owner.st_uid != os.getuid() or owner.st_mode & 0o077:
            raise OSError('Not a private log directory')
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self._folder = folder
        self.path = directory / _CURRENT
        self._lock = threading.Lock()
        self._file = _open(folder, _CURRENT)
        try:
            self._crash = _crash_file(folder)
        except OSError:
            return
        with suppress(OSError, ValueError, RuntimeError):
            faulthandler.enable(self._crash)

    @property
    def encoding(self):
        return 'utf-8'

    def writable(self):
        return True

    def _rotate(self):
        folder = self._folder
        try:
            previous = os.stat(_PREVIOUS, dir_fd=folder, follow_symlinks=False)
            _regular(previous)
            if previous.st_size > _LIMIT:
                raise OSError('Unexpected previous log size')
        except FileNotFoundError:
            pass
        os.replace(_CURRENT, _PREVIOUS, src_dir_fd=folder, dst_dir_fd=folder)
        self._file.close()
        self._file = _open(folder, _CURRENT)

    def write(self, text):
        with self._lock:
            if self._file.closed:
                return len(text)
            data = text[-_LIMIT:].encode('utf-8', 'backslashreplace')
            if len(data) > _LIMIT:
                data = data[-_LIMIT:].decode('utf-8', 'ignore').encode('utf-8')
            try:
                size = _check(self._folder, _CURRENT, self._file)
                if size > _LIMIT:
                    raise OSError('Unexpected current log size')
                if size + len(data) > _LIMIT:
                    self._rotate()
                _write(self._file, data)
            except OSError:
                # No retry storm or recursive error via redirected stderr.
                # The original console handler is still attached.
                with suppress(OSError):
                    self._file.close()
        return len(text)

"""Joined, latest-request browser preparation outside gesture callbacks.

The first complete desktop remains owned by startup. This owner handles later
large refreshes using Qt-free builders over captured presentation inputs, while
the current complete view remains available. It never publishes user state.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Callable

from PySide6.QtCore import QObject

from .task_owner import TaskOwner
from .workers import OneShotTask

LOG = logging.getLogger('soundbox')


def presentation_ready(window):
    """Read current ordinary presentation owners before the first reveal.

    Owners retain pending through joined publication and clear it on attention.
    Check their current references each time: a newer source/generation can
    replace a completed preparation while startup is still showing branding.
    Older small-window hosts do not need to manufacture these optional owners.
    """
    owned = vars(window)
    if owned.get('_typed_search') is not None:
        return False
    for name in ('_browser_queries', '_browser_refresh', '_playback_preparation'):
        if getattr(owned.get(name), 'pending', False):
            return False
    return not bool(getattr(owned.get('model'), 'query_pending', False))


@dataclass(frozen=True)
class BrowserPreparationScope:
    repository: object
    repository_generation: int
    area_generation: int
    source_owner: object
    source: tuple[str, str, str]
    row_generation: int
    structure_generation: object
    cache_owner: object = None
    cache_generation: object = None


@dataclass(frozen=True)
class PreparedBrowserResult:
    scope: BrowserPreparationScope
    value: object
    preparation_ms: float


@dataclass(frozen=True)
class _Request:
    serial: int
    scope: BrowserPreparationScope
    build: Callable[[], object]
    publish: Callable[[PreparedBrowserResult], None]
    current: Callable[[BrowserPreparationScope], bool]
    failed: Callable[[Exception], None] | None


class BrowserPreparation(QObject):
    """One active builder and one coalesced newest request; no GUI fallback."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.owner = TaskOwner(self)
        self.retirement = TaskOwner(self)
        self.owner.drained.connect(self._pump)
        self._wanted = None
        self._serial = 0
        self.closed = False
        self.error = None

    @property
    def pending(self):
        return bool(self.owner.pending or self.retirement.pending) or self._wanted is not None

    def submit(self, scope, build, publish, current, failed=None):
        """Capture callbacks on GUI; only ``build`` executes on the worker.

        ``build`` must be Qt-free and use captured presentation data, never a
        MainWindow or mutable worker-side GUI reads. ``current(scope)`` runs
        before admission and after actual join, fencing every source/repository
        and row/structure generation before ``publish(result)`` touches widgets.
        """
        if self.closed or self.owner.stopping:
            return False
        if (type(scope) is not BrowserPreparationScope
                or not all(callable(callback) for callback in (build, publish, current))
                or failed is not None and not callable(failed)):
            raise ValueError('Browser preparation requires a typed scope and explicit callbacks')
        if not self._current(scope, current):
            return False
        self._serial += 1
        self.error = None
        self._wanted = _Request(self._serial, scope, build, publish, current, failed)
        self._pump()
        return True

    @staticmethod
    def _current(scope, callback):
        try:
            return callback(scope) is True
        except Exception:
            LOG.exception('Could not verify browser preparation ownership')
            return False

    def _failed(self, request, error):
        self.error = error
        if request.failed is not None:
            try:
                request.failed(error)
            except Exception:
                LOG.exception('Browser preparation attention callback raised')
        else:
            LOG.error('Browser preparation failed: %s', error)

    def _pump(self):
        if self.closed or self.owner.stopping or self.owner.pending or self._wanted is None:
            return
        request, self._wanted = self._wanted, None
        if not self._current(request.scope, request.current):
            return

        def build():
            started = time.perf_counter()
            value = request.build()
            return PreparedBrowserResult(request.scope, value, (time.perf_counter() - started) * 1000)

        def completed(worker):
            if (self.closed or request.serial != self._serial
                    or not self._current(request.scope, request.current)):
                return
            if isinstance(worker.result, Exception):
                self._failed(request, worker.result)
                return
            if type(worker.result) is not PreparedBrowserResult or worker.result.scope is not request.scope:
                self._failed(request, ValueError('Browser preparation lost its captured result scope'))
                return
            try:
                request.publish(worker.result)
            except Exception as error:
                # These are derived display objects. Retain the current view
                # and report attention; no canonical/source operation is retried.
                self._failed(request, error)

        worker = OneShotTask(build)
        self.owner.start(worker, completed)

    def retire_rows(self, rows):
        """Release replaced scalar cells in bounded worker batches after swap."""
        if not rows:
            return
        def release():
            while rows:
                for _index in range(min(256, len(rows))):
                    rows.popitem()
                time.sleep(0.0001)
        self.retirement.start(OneShotTask(release))

    def invalidate(self):
        """Retire pending publication while retaining any running builder."""
        self._serial += 1
        self._wanted = None
        self.error = None

    def close(self):
        self.closed = True
        self.invalidate()
        self.owner.drain()
        self.retirement.drain()

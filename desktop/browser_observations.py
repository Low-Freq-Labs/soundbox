"""Prepared filesystem hints for browser menus, never mutation permission."""
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

from soundbox.file_locations import is_missing
from .task_owner import TaskOwner
from .workers import OneShotTask


class BrowserObservations(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.owner = TaskOwner(self)
        self.owner.drained.connect(self._pump)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._pump)
        self.poll = QTimer(self)
        self.poll.setInterval(3000)
        self.poll.timeout.connect(self._observe_idle)
        self.poll.start()
        self.requested = False
        self.imported = None
        self.missing_ids = frozenset()
        self.scope = None
        self.closed = False
        self.serial = 0
        self.idle_ticks = 10

    def _scope(self):
        window = self.window
        repository = window._state_repository
        library = window.lib
        return (repository, repository.generation, repository.area.generation,
                (str(library.source), library.source_kind, library.source_library_id) if library else None)

    def schedule(self, *, idle=False):
        if not idle:
            self.idle_ticks = 10
        if not self.closed:
            self.serial += 1
            self.requested = True
            self.timer.start(0)

    def rows_changed(self):
        """Editing display values does not change the library's file inventory."""
        scope = self._scope()
        if self.imported is not self.window.imported or self.scope is None or self.scope[-1] != scope[-1]:
            self.schedule()
        elif self.imported and self.scope != scope:
            # A canonical save invalidates menu hints. Refresh imports without
            # bringing forward the next whole-library check.
            self.schedule(idle=True)

    def _observe_idle(self):
        self.idle_ticks += 1
        if (not self.closed and (self.window.imported or (self.window.lib and self.idle_ticks >= 10)) and not self.requested
                and not self.owner.pending and not self.window._state_maintenance):
            self.schedule(idle=True)

    def _pump(self):
        if self.closed or not self.requested or self.owner.pending:
            return
        window = self.window
        if window._shutting_down or window._state_maintenance:
            return
        self.requested = False
        serial, scope, imported = self.serial, self._scope(), window.imported
        library = window.lib
        scan_library = library is not None and self.idle_ticks >= 10
        tracks = tuple((tid, t.path) for tid, t in getattr(library, 'tracks_by_id', {}).items()) if scan_library else ()
        paths = tuple((identity, str(record.get('path', ''))) for identity, record in imported.items())
        def observe():
            from soundbox.operation_control import checkpoint
            lost = set()
            for tid, path in tracks:
                checkpoint()
                if is_missing(path):
                    lost.add(tid)
            return frozenset(identity for identity, path in paths if not Path(path).is_file()), frozenset(lost)
        def completed(task):
            if (self.closed or self.serial != serial or window.imported is not imported
                    or self._scope() != scope or isinstance(task.result, Exception)):
                return
            self.imported = imported
            self.scope = scope
            self.missing_ids, missing = task.result
            if window.lib is library and (scan_library or library is None):
                self.idle_ticks = 0
                for view in (getattr(window, 'table', None), getattr(window, 'artists_view', None)):
                    if view is None:
                        continue
                    if getattr(view, 'missing_tracks', None) != missing:
                        view.missing_tracks = missing
                        view.viewport().update()
        worker = OneShotTask(observe)
        self.owner.start(worker, completed)

    def missing(self):
        return (self.missing_ids if self.imported is self.window.imported and self.scope == self._scope()
                else frozenset())

    def close(self):
        self.closed = True
        self.poll.stop()
        self.timer.stop()
        self.owner.drain()

    def suspend(self):
        self.serial += 1
        self.requested = False
        self.timer.stop()
        self.owner.join()

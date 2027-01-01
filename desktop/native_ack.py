"""Coalesce cleanup of durable native acknowledgements for the active source."""
import logging
from pathlib import Path

from PySide6.QtCore import QObject, QThread

from soundbox.native_ack import metadata_ack_pending, pending_acks
from .task_owner import DeferredCall, TaskOwner

LOG = logging.getLogger(__name__)


def _handler(domain):
    if domain in ('analysis', 'cbr-analysis'):
        from soundbox.rekordbox_analysis_store import retire_native_ack
    elif domain in ('cue', 'grid', 'tag_assignment', 'tag_definition', 'tag_deletion', 'tag_order', 'tag_rename'):
        from soundbox.native_edit_ack import retire_native_ack
    elif domain == 'metadata':
        from soundbox.rekordbox_metadata_store import retire_native_ack
    elif domain == 'playlist':
        from soundbox.rekordbox_playlist_store import retire_native_ack
    elif domain == 'registration':
        from soundbox.rekordbox_registration_store import retire_native_ack
    elif domain == 'removal':
        from soundbox.rekordbox_removal_store import retire_native_ack
    else:
        raise ValueError('No retirement handler for this native domain')
    return retire_native_ack


def _scope(window):
    lib = getattr(window, 'lib', None)
    if (getattr(window, '_rekordbox_source_verified', False)
            and getattr(lib, 'source_kind', None) == 'rekordbox-db'):
        return window._state_repository, (str(lib.source), lib.source_library_id)


def _drain(repository, scope, batch=None):
    failed = False
    for ack in pending_acks(repository) if batch is None else batch:
        if (ack.source, ack.library_id) != scope:
            continue
        try:
            if ack.domain == 'metadata' and not metadata_ack_pending(repository, ack):
                continue
            identity = Path(ack.source).stat()
            if (identity.st_dev, identity.st_ino) != ack.source_file_id:
                raise ValueError('Native source identity changed')
            _handler(ack.domain)(repository, ack)
        except Exception:
            failed = True
            LOG.exception('Retained pending %s recovery data', ack.domain)
    return not failed


class _Inventory(QThread):
    """Startup observes only local tickets. No source access or busy signal."""
    def __init__(self, key):
        super().__init__()
        self.key = key
        self.error = None
        self.tickets = ()

    def run(self):
        try:
            repository, scope = self.key
            self.tickets = tuple(a for a in pending_acks(repository) if (a.source, a.library_id) == scope)
        except Exception as exc:
            self.error = exc


class _Dispatcher(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.owner = TaskOwner(self)
        self.owner.drained.connect(self.pump)
        self.requested = None
        self.pending = {}
        self.running = None
        self.retry_at_shutdown = False
        # Foreground library turns already queue on changed, before idle.
        self.wakeup = DeferredCall(self.pump, self)
        window.tag_controller.idle.connect(self.wakeup.schedule)

    def inventory_done(self, worker):
        if worker.error:
            LOG.warning('Could not read native recovery tickets: %s', worker.error)
            self.retry_at_shutdown = True
        elif worker.tickets and worker.key == _scope(self.window):
            self.pending.update(dict.fromkeys(t for t in worker.tickets if t != self.running))
            self.pump()

    def pump(self):
        window = self.window
        if not self.pending or self.owner.pending or getattr(window, '_shutting_down', False):
            return
        key = _scope(window)
        if key is None or key != self.requested:
            return
        tags = window.tag_controller
        if tags.source_job_owned or tags.prep_priority or tags.foreground_waiting:
            return
        # Return to the foreground scheduler between expensive archive checks.
        ticket = next(iter(self.pending))
        if tags._run_source_job('retirement', lambda: _drain(*key, (ticket,)), self.finished):
            self.running = ticket
            self.pending.pop(ticket)

    def finished(self, worker):
        self.running = None
        if worker.error or worker.result is not True:
            self.retry_at_shutdown = True
            if worker.error:
                LOG.warning('Native cleanup remains pending: %s', worker.error)

    def finish_shutdown(self):
        """Source admission is closed and all admitted workers have joined."""
        self.wakeup.stop()
        self.owner.join()
        key = _scope(self.window)
        if key and (self.pending or self.retry_at_shutdown):
            from .tag_controller import _TagTask
            owner = TaskOwner(self)
            owner.start(_TagTask(lambda: _drain(*key), operation='retirement'), self.finished)
            owner.join()


def schedule_retirement(window, tickets=(), *, startup=False):
    key = _scope(window)
    dispatch = getattr(window, '_native_ack_dispatch', None)
    if key is None:
        if dispatch is not None and startup:
            dispatch.requested = None
            dispatch.pending.clear()
        return
    try:
        if dispatch is None:
            dispatch = window._native_ack_dispatch = _Dispatcher(window)
        if dispatch.requested != key:
            dispatch.pending.clear()
            dispatch.requested = key
            # A write can finish before the first startup notification.
            dispatch.owner.start(_Inventory(key), dispatch.inventory_done, priority=QThread.LowPriority)
        if not startup:
            dispatch.pending.update(dict.fromkeys(t for t in tickets if t != dispatch.running and (t.source, t.library_id) == key[1]))
            dispatch.pump()
    except Exception:
        LOG.exception('Unable to schedule native recovery cleanup')

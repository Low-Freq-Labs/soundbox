"""Ordered local playlist intentions; admission never means durable success."""
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
import logging

from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal

from soundbox.state_io import StateChangedError

LOG = logging.getLogger('soundbox')
MAX_PENDING_PLAYLIST_CHANGES = 128


@dataclass(frozen=True)
class LocalPlaylistChange:
    name: str
    before: tuple[str, ...]
    after: tuple[str, ...]
    scope: tuple
    committed: Callable[[], None]
    failed: Callable[[Exception], None]
    current: Callable[[], bool] | None = None


class LocalStateAdmission(QObject):
    """Keep captured local membership changes on the shared canonical lane.

    Presentation remains unchanged until durability. Callers compose repeated
    gestures from ``projected_playlist`` and show pending feedback themselves.
    No request reads a GUI document from a worker or authorizes native SQL.
    """
    settled = Signal()

    def __init__(self, committer):
        super().__init__(committer)
        self.committer = committer
        self.window = committer.window
        self._requests: deque[LocalPlaylistChange] = deque()
        self.active = False
        self.error: Exception | None = None
        self._durable = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.pump)

    @property
    def pending(self):
        return bool(self._requests) or self.active

    def _scope(self):
        window = self.window
        repository = window._state_repository
        library = getattr(window, 'lib', None)
        source = ((library.source_kind, str(library.source), library.source_library_id)
                  if library is not None else None)
        return repository, repository.generation, repository.area.generation, source

    def pending_for(self, names):
        """Opposing edits can restore the original value while both still need a destination."""
        return any(request.name in names for request in self._requests)

    def projected_playlist(self, name):
        """Return an immutable membership value including admitted predecessors."""
        for request in reversed(self._requests):
            if request.name == name:
                return request.after
        return tuple(getattr(self.window, 'custom', {}).get(name, ()))

    def submit_playlist(self, name, track_ids, committed, failed, *, current=None):
        window = self.window
        if (self.error is not None or len(self._requests) >= MAX_PENDING_PLAYLIST_CHANGES
                or window._state_maintenance or window._shutting_down
                or self.committer.owner.stopping):
            return False
        if (type(name) is not str or not name or name not in getattr(window, 'custom', {})
                or not callable(committed) or not callable(failed)
                or current is not None and not callable(current)):
            raise ValueError('Local playlist changes require an existing playlist and completion callbacks')
        after = tuple(track_ids)
        if any(type(identity) is not str or not identity for identity in after):
            raise ValueError('Local playlist members require nonempty string track identities')
        before = self.projected_playlist(name)
        request = LocalPlaylistChange(name, before, after, self._scope(), committed, failed, current)
        self._requests.append(request)
        self.schedule()
        return True

    def schedule(self):
        if (self.pending and not self.active and self.error is None
                and not self.committer.owner.stopping):
            self.timer.start(0)

    def _current(self, request):
        if self._scope() != request.scope or self.window._state_maintenance:
            return False
        actual = getattr(self.window, 'custom', {}).get(request.name)
        if actual is None or tuple(actual) != request.before:
            return False
        return request.current is None or request.current() is True

    def _failed(self, request, error):
        self.active = False
        self.error = error
        self._durable = self._durable or bool(getattr(error, 'durable', False))
        self.timer.stop()
        try:
            request.failed(error)
        except Exception:
            LOG.exception('Local playlist failure callback raised')
        self.settled.emit()

    def _completed(self, request):
        self.active = False
        self.error = None
        self._durable = False
        if self._requests and self._requests[0] is request:
            self._requests.popleft()
        try:
            request.committed()
        except Exception:
            # The musical change is durable. A failed repaint must never cause
            # another membership mutation or resurrect the accepted intention.
            LOG.exception('Local playlist saved, but its presentation callback raised')
        self.schedule()
        self.committer._schedule_preferences()
        self.settled.emit()

    def pump(self):
        if (not self._requests or self.active or self.error is not None
                or self.committer._synchronous_waiters or self.committer.owner.stopping):
            return False
        request = self._requests[0]
        try:
            if not self._current(request):
                self._failed(request, StateChangedError('The local playlist changed before saving; its intention is retained'))
                return False
        except Exception as error:
            self._failed(request, error)
            return False
        repository = request.scope[0]
        path = ('custom', request.name)
        before, after = list(request.before), list(request.after)

        def prepare():
            # Exact selected predecessors and patch encoding run on the worker.
            # The shared source/canonical token prevents an admitted ACK from
            # interleaving between this verification and the durable commit.
            proof = repository.verify_selected_values({path: before})
            return repository.prepare_patch({path: after}, base=proof)

        self.active = True
        try:
            accepted = self.committer._submit(
                {path: after}, (), lambda: self._completed(request),
                lambda error: self._failed(request, error),
                current=lambda: self._current(request), prepare=prepare)
        except Exception as error:
            self._failed(request, error)
            return False
        if not accepted:
            self.active = False
            # A source owner may not emit idle until its joined continuation.
            # A bounded retry also handles an already queued preference owner.
            self.timer.start(50)
        return bool(accepted)

    def retry(self):
        if not self._requests or self.active or self.error is None or self.committer.owner.stopping:
            return False
        request = self._requests[0]
        if not self._durable:
            self.error = None
            self.schedule()
            return True
        # A committed operation is reconciled by a read-only checkpoint. Never
        # write its membership a second time after a failed GUI acknowledgement.
        self.active = True
        self.error = None
        path = ('custom', request.name)

        def captured():
            return request, {path: list(request.after)}, ()

        def completed(_payload):
            if not self._current(request):
                raise StateChangedError('Saved local playlist no longer owns its presentation')
            self.window.custom = {**self.window.custom, request.name: list(request.after)}
            self._completed(request)

        self.committer.queue_checkpoint(
            captured, completed, lambda error: self._failed(request, error),
            current=lambda: self._current(request))
        return True

    def discard(self):
        """Discard uncommitted RAM requests; a durable result needs reconciliation."""
        if self.active or self._durable:
            return False
        self.timer.stop()
        self._requests.clear()
        self.error = None
        return True

    def flush(self):
        """Join accepted local work before closing admission for Quit/Restore.

        Waiting dispatches completions without admitting user input. A busy
        independent source owner refuses this transition so the window stays
        open; no timeout grants permission to drop an intention.
        """
        self.timer.stop()
        while self.pending:
            if self.error is not None:
                return False
            if not self.active and not self.pump():
                return False
            if not self.active:
                continue
            loop = QEventLoop()
            self.settled.connect(loop.quit)
            try:
                loop.exec(QEventLoop.ExcludeUserInputEvents)
            finally:
                self.settled.disconnect(loop.quit)
        return True

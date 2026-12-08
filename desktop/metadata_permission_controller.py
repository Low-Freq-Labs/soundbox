"""One exact metadata-permission revocation on the existing joined source lane.

The composition root supplies the source/canonical lifecycle callbacks. Pending
revocation closes new metadata admission and parks uncaptured work; this owner
waits only for already active work and never drains a queue by dispatching it.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, ContextManager, Protocol

from PySide6.QtCore import QObject, QTimer

from soundbox.metadata_permission_lifecycle import PermissionRevocation, revoke_permission, RevokedPermission
from soundbox.rekordbox_metadata_field_store import FieldAuthority
from soundbox.rekordbox_write import WriteProofError


@dataclass(frozen=True)
class PermissionDrainStatus:
    waiting: bool = False
    blocker: str = ''


class PermissionWorker(Protocol):
    result: object
    error: str


class MetadataPermissionHost(Protocol):
    data_root: Path

    def capture_permission_owner(self) -> object | None: ...
    def permission_owner_current(self, owner: object) -> bool: ...
    def permission_capabilities(self, owner: object) -> dict[tuple[str, str], FieldAuthority]: ...
    def permission_capture(self, owner: object, field: str, profile: str) -> PermissionRevocation | None: ...
    def permission_admission_blocker(self, owner: object) -> str: ...
    def permission_drain_status(self, owner: object) -> PermissionDrainStatus: ...
    def permission_lease(self, owner: object, authority: FieldAuthority) -> ContextManager[None]: ...
    def run_permission_job(self, work: Callable[[], RevokedPermission],
                           finished: Callable[[PermissionWorker], None]) -> bool: ...
    def permission_invalidate(self, owner: object) -> None: ...
    def permission_notify(self, message: str, *, attention: bool = False) -> None: ...


@dataclass(frozen=True)
class _RevocationRequest:
    owner: object
    authority: FieldAuthority
    capture: PermissionRevocation


class MetadataPermissionController(QObject):
    def __init__(self, host: MetadataPermissionHost, parent=None):
        super().__init__(parent)
        self.host = host
        self._request: _RevocationRequest | None = None
        self._busy = False
        self._closing = False
        self.error = ''
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.pump)

    @property
    def pending(self) -> bool:
        return self._request is not None

    @property
    def busy(self) -> bool:
        return self._busy

    def request_revoke(self, field: str, profile: str) -> bool:
        """Capture prepared exact grant ownership; perform no interaction IO."""
        if self._closing or self.pending:
            return False
        owner = self.host.capture_permission_owner()
        if owner is None or not self.host.permission_owner_current(owner):
            self._refuse('Refresh the native library before revoking a metadata permission')
            return False
        blocker = self.host.permission_admission_blocker(owner)
        if blocker:
            self._refuse(blocker)
            return False
        authority = self.host.permission_capabilities(owner).get((field, profile))
        if (type(authority) is not FieldAuthority or authority.accepted is not True
                or (authority.field, authority.profile) != (field, profile)):
            self._refuse('This metadata permission is unavailable; refresh the prepared grants')
            return False
        capture = self.host.permission_capture(owner, field, profile)
        if (type(capture) is not PermissionRevocation or capture.authority != authority
                or capture.data_root != self.host.data_root):
            self._refuse('This metadata permission needs a fresh exact slot observation')
            return False
        blocker = self.host.permission_admission_blocker(owner)
        if blocker:
            self._refuse(blocker)
            return False
        self._request = _RevocationRequest(owner, authority, capture)
        self.error = ''
        self.host.permission_notify('Finishing accepted metadata saves before revocation')
        self.timer.start(0)
        return True

    def _refuse(self, message: str) -> None:
        self.error = message
        self.host.permission_notify(message, attention=True)

    def _guard(self, request: _RevocationRequest) -> None:
        if (self._closing or self._request is not request
                or not self.host.permission_owner_current(request.owner)):
            raise WriteProofError('The metadata permission source or repository owner changed')
        status = self.host.permission_drain_status(request.owner)
        if type(status) is not PermissionDrainStatus or type(status.waiting) is not bool or type(status.blocker) is not str:
            raise WriteProofError('Metadata permission lifecycle status is unavailable')
        if status.blocker:
            raise WriteProofError(status.blocker)
        if status.waiting:
            raise WriteProofError('Accepted metadata work has not finished joining')

    def pump(self) -> None:
        request = self._request
        if request is None or self._busy:
            return
        if self._closing or not self.host.permission_owner_current(request.owner):
            self._request = None
            self._refuse('The metadata permission source or repository owner changed')
            return
        status = self.host.permission_drain_status(request.owner)
        if type(status) is not PermissionDrainStatus or type(status.waiting) is not bool or type(status.blocker) is not str:
            self._request = None
            self._refuse('Metadata permission lifecycle status is unavailable')
            return
        if status.blocker:
            self._request = None
            self._refuse(status.blocker)
            return
        if status.waiting:
            self.timer.start(100)
            return

        def work():
            self._guard(request)
            with self.host.permission_lease(request.owner, request.authority):
                self._guard(request)
                return revoke_permission(request.capture, guard=lambda: self._guard(request))

        def finished(worker):
            self._busy = False
            self.timer.stop()
            # A durability error may follow publication. Never reuse a prepared
            # grant or restore its old bytes merely because the operation failed.
            self.host.permission_invalidate(request.owner)
            current = self.host.permission_owner_current(request.owner)
            self._request = None
            if worker.error:
                self._refuse(worker.error)
            elif not current:
                self._refuse('Permission revocation finished for a previous library; refresh the current grants')
            elif (type(worker.result) is not RevokedPermission
                    or worker.result.authority != replace(request.authority, accepted=False)):
                self._refuse('Metadata permission revocation returned an unknown result; refresh its grants')
            else:
                self.error = ''
                self.host.permission_notify('Selected metadata permission revoked')

        self._busy = True
        try:
            admitted = self.host.run_permission_job(work, finished)
        except Exception as error:
            self._busy = False
            self._request = None
            self.host.permission_invalidate(request.owner)
            self._refuse(str(error))
            return
        if not admitted:
            self._busy = False
            self.timer.start(100)

    def close(self) -> None:
        """Stop unstarted admission; the shared source owner joins active work."""
        self._closing = True
        self.timer.stop()
        if not self._busy:
            self._request = None

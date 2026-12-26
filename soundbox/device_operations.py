"""Qt-independent ownership for device operations and disjoint export roles.

Repair/drift state is deliberately absent: it cannot make an idle mount busy.
Result publication never releases a worker; only its owner's finished callback
may release the lane. Engine DeviceSessions retain per-write filesystem guards.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
import logging
import time
from uuid import uuid4
from .operation_control import CancellationEvent, CancellationReason, request_cancel


class Phase(StrEnum):
    DISCOVERING = "discovering"
    INSPECTING = "inspecting"
    READY = "ready"
    PLANNING = "planning"
    EXECUTING = "executing"
    ROLLING_BACK = "rolling back"
    FINALIZING = "finalizing"
    EJECTING = "ejecting"
    DISCONNECTED = "disconnected"


@dataclass(frozen=True)
class DeviceSessionIdentity:
    path: str
    mount_token: int
    library_identity: str = ""
    mount_epoch: str = field(default_factory=lambda: uuid4().hex)


@dataclass(frozen=True)
class DeviceCommand:
    target: DeviceSessionIdentity
    intent: str
    playlists: tuple[str, ...] = ()
    confirmation_scope: str = ""
    operation_id: str = field(default_factory=lambda: uuid4().hex)
    domain: str = 'device'


@dataclass(frozen=True)
class DeviceOperationResult:
    committed: bool = False
    cancelled: bool = False
    failure: str = ""
    recovery: str = "not needed"
    changed_files: int = 0
    refresh: str = "not requested"


@dataclass
class DeviceOperationState:
    command: DeviceCommand
    phase: Phase
    worker: object
    cancellation: CancellationEvent = field(default_factory=CancellationEvent)
    progress: tuple[int, int, str] = (0, 0, "")
    result: DeviceOperationResult | None = None
    started: float = field(default_factory=time.monotonic)


class DeviceOperationCoordinator:
    def __init__(self, *, serialize_copies: bool = True) -> None:
        self.mounts: dict[str, DeviceSessionIdentity] = {}
        self.operations: dict[str, DeviceOperationState] = {}
        self._primary: str | None = None
        self.probe_claims: dict[str, object] = {}
        self.last_results: dict[tuple[str, str], DeviceOperationResult] = {}
        self._independent: set[str] = set()
        self._last_operation: dict[str, str] = {}
        self.serialize_copies = serialize_copies
        self.physical_devices: dict[str, str] = {}
        self.queued: deque[DeviceCommand] = deque()
        self.stopping = False
        self.eject_pending: str = ""
        self.eject_paths: set[str] = set()
        self.last_result: DeviceOperationResult | None = None

    @property
    def primary(self) -> DeviceOperationState | None:
        return self.operations.get(self._primary) if self._primary is not None else None

    @property
    def active(self) -> DeviceOperationState | None:
        """The desktop's legacy operation; independent controllers own theirs."""
        return self.primary or next(iter(self.operations.values()), None)

    def state_for(self, worker: object) -> DeviceOperationState | None:
        return next((state for state in self.operations.values() if state.worker is worker), None)

    @staticmethod
    def conflicts(first: DeviceCommand, second: DeviceCommand) -> bool:
        if not first.target.path or not second.target.path:
            return True
        if first.target.path != second.target.path:
            return False
        return {first.domain, second.domain} != {'ipod', 'cdj'}

    def owned(self, path: str | None = None, domain: str = 'device') -> bool:
        if path is None:
            return bool(self.operations or self.probe_claims)
        if path in self.probe_claims or path in self.eject_paths:
            return True
        target = self.mounts.get(path, DeviceSessionIdentity(path, 0))
        probe = DeviceCommand(target, 'inspect', domain=domain)
        return any(self.conflicts(state.command, probe) for state in self.operations.values())

    @property
    def busy(self) -> bool:
        return bool(self.operations or self.probe_claims)

    def bind_physical(self, path: str, identity: str) -> None:
        """Group cached physical facts for exclusion; never grant mount authority."""
        self.physical_devices[path] = identity or path

    def copy_allowed(self, command, *, excluding=None):
        if not self.serialize_copies:
            return True
        physical = self.physical_devices.get(command.target.path, command.target.path)
        writing = {Phase.EXECUTING, Phase.ROLLING_BACK, Phase.FINALIZING, Phase.EJECTING}
        return not any(state is not excluding and state.phase in writing
            and self.physical_devices.get(state.command.target.path, state.command.target.path) == physical
            for state in self.operations.values())

    def reserve_probes(self, paths, worker) -> frozenset[str]:
        """Exclude writers before observation without inventing mount authority."""
        admitted = set()
        if self.stopping:
            return frozenset()
        for path in paths:
            if path == self.eject_pending or self.owned(path):
                continue
            self.probe_claims[path] = worker
            admitted.add(path)
        return frozenset(admitted)

    def release_probes(self, worker) -> None:
        self.probe_claims = {path: owner for path, owner in self.probe_claims.items() if owner is not worker}

    def observation_epoch(self, path: str) -> tuple[str, str]:
        """Invalidate display inputs on admission, including an unscoped owner."""
        return self._last_operation.get(path, ''), self._last_operation.get('', '')

    @property
    def polling_allowed(self) -> bool:
        return not (self.busy or self.stopping or self.eject_pending)

    def observe(self, identity: DeviceSessionIdentity) -> None:
        previous = self.mounts.get(identity.path)
        if (previous is not None and previous.mount_token == identity.mount_token
                and previous.library_identity == identity.library_identity):
            return
        self.mounts[identity.path] = identity
        if previous is not None and previous != identity:
            self.queued = deque(c for c in self.queued if c.target.path != identity.path)
            for state in self.operations.values():
                if state.command.target.path == identity.path:
                    request_cancel(state.cancellation, CancellationReason.STALE)

    def disconnect(self, path: str) -> None:
        self.mounts.pop(path, None)
        self._last_operation.pop(path, None)
        self.queued = deque(c for c in self.queued if c.target.path != path)
        for state in self.operations.values():
            if state.command.target.path == path:
                request_cancel(state.cancellation, CancellationReason.DISCONNECTED)

    def current(self, command: DeviceCommand) -> bool:
        return (not command.target.path or
                self.mounts.get(command.target.path) == command.target)

    def begin(self, command: DeviceCommand, worker: object, phase: Phase, *, independent=False) -> DeviceOperationState:
        if command.operation_id in self.operations or self.state_for(worker) is not None:
            raise RuntimeError('Device worker or operation already has an owner')
        if (self.stopping or self.eject_pending == command.target.path and self.eject_pending and command.intent != 'eject'
                or command.target.path in self.eject_paths and command.intent != 'eject'
                or command.target.path in self.probe_claims
                or not command.target.path and self.probe_claims
                or any(self.conflicts(state.command, command) for state in self.operations.values())):
            raise RuntimeError("Device I/O lane is already owned or stopping")
        if not self.current(command):
            raise RuntimeError("Device mount changed; request a new operation")
        if phase in {Phase.EXECUTING, Phase.ROLLING_BACK, Phase.FINALIZING, Phase.EJECTING} and not self.copy_allowed(command):
            raise RuntimeError('The physical device copy stream is already owned')
        state = DeviceOperationState(command, phase, worker)
        self._last_operation[command.target.path] = command.operation_id
        self.operations[command.operation_id] = state
        if not independent:
            self._primary = command.operation_id
        else:
            self._independent.add(command.operation_id)
        return state

    def publish(self, worker: object, result: DeviceOperationResult) -> bool:
        state = self.state_for(worker)
        if state is None:
            return False
        state.result = result
        return self.current(state.command)

    def handoff(self, predecessor, command, worker, phase):
        """Transfer a joined review owner without an unowned admission gap."""
        state = self.state_for(predecessor)
        if (state is None or state.phase != Phase.READY or not self.current(state.command)
                or command.target != state.command.target or command.domain != state.command.domain
                or self.state_for(worker) is not None):
            raise RuntimeError('Device continuation lost its exact review owner')
        if state.cancellation.is_set():
            from .operation_control import OperationCancelled
            raise OperationCancelled('Device request cancelled before publication')
        if phase in {Phase.EXECUTING, Phase.ROLLING_BACK, Phase.FINALIZING, Phase.EJECTING} and not self.copy_allowed(command, excluding=state):
            raise RuntimeError('The physical device copy stream is already owned')
        from dataclasses import replace
        state.command = replace(command, operation_id=state.command.operation_id)
        state.worker = worker
        state.phase = phase
        state.result = None
        return state

    def finished(self, worker: object) -> bool:
        state = self.state_for(worker)
        if state is None:
            return False
        current = self.current(state.command)
        logging.getLogger("soundbox").info("Device phase %s operation=%s seconds=%.3f",
            state.phase, state.command.operation_id,
            time.monotonic() - state.started)
        if state.result is not None:
            self.last_results[(state.command.target.path, state.command.domain)] = state.result
            if state.command.operation_id not in self._independent:
                self.last_result = state.result
        if state.result and (state.result.cancelled or state.result.failure):
            self.queued = deque(command for command in self.queued
                                if not self.conflicts(command, state.command))
        del self.operations[state.command.operation_id]
        self._independent.discard(state.command.operation_id)
        if self._primary == state.command.operation_id:
            self._primary = None
        return current

    def cancel(self, *, shutdown: bool = False, worker=None, reason=None) -> None:
        reason = reason or (CancellationReason.SHUTDOWN if shutdown else CancellationReason.USER_CANCEL)
        states = tuple(self.operations.values()) if shutdown else (self.state_for(worker) if worker is not None else self.active,)
        self.stopping |= shutdown
        if shutdown:
            self.queued.clear()
        for state in states:
            if state is None:
                continue
            self.queued = deque(command for command in self.queued
                                if not self.conflicts(command, state.command))
            request_cancel(state.cancellation, reason)

    def enqueue(self, command: DeviceCommand) -> None:
        if self.stopping or not self.current(command):
            raise RuntimeError("Queued command has no current mount authority")
        self.queued.append(command)

    def next_batch(self) -> tuple[DeviceCommand, ...]:
        if self.active is not None or self.stopping:
            return ()
        while self.queued and not self.current(self.queued[0]):
            self.queued.popleft()
        if not self.queued:
            return ()
        first = self.queued.popleft()
        batch = [first]
        if first.intent == "export" and first.confirmation_scope:
            while self.queued:
                following = self.queued[0]
                if (following.target != first.target or following.intent != "export"
                        or following.domain != first.domain
                        or following.confirmation_scope != first.confirmation_scope):
                    break
                batch.append(self.queued.popleft())
        return tuple(batch)


def adapter_result(command: DeviceCommand, result: object) -> DeviceOperationResult:
    """Normalize existing engine reports without changing their public APIs."""
    from .operation_control import OperationCancelled
    from .report import SyncReport

    if isinstance(result, (Exception, str)):
        return DeviceOperationResult(
            committed=bool(getattr(result, "committed", False)),
            cancelled=isinstance(result, OperationCancelled),
            failure=('' if isinstance(result, OperationCancelled) and getattr(result, 'committed', False)
                     else str(result)),
            recovery=str(getattr(result, "recovery_status", "not needed")),
        )
    reports = []
    if isinstance(result, SyncReport):
        reports = [result]
    elif command.intent == "export" and isinstance(result, list):
        reports = [report for _target, report in result]
    if reports:
        errors = [str(report) for report in reports if isinstance(report, str)]
        errors.extend(error for report in reports if isinstance(report, SyncReport)
                      for playlist in report.playlists for error in playlist.errors)
        cancelled = any(report.cancelled for report in reports if isinstance(report, SyncReport))
        changed = sum(playlist.copied for report in reports if isinstance(report, SyncReport)
                      for playlist in report.playlists)
        return DeviceOperationResult(
            committed=not errors and not cancelled, cancelled=cancelled,
            failure="; ".join(errors), changed_files=changed,
            recovery="partial filesystem export" if errors or cancelled else "not needed")
    return DeviceOperationResult(
        committed=command.intent.startswith("commit"),
        cancelled=bool(getattr(result, 'cancelled', False)),
        changed_files=sum(int(getattr(result, field, 0) or 0) for field in
                          ("copied_tracks", "rewritten_tracks", "copied_media", "copied_artwork")),
    )

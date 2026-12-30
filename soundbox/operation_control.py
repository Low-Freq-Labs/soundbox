"""Cooperative cancellation scoped to a worker, disabled during recovery."""
import logging
import time
from contextlib import contextmanager
from contextvars import Context, ContextVar, copy_context
from enum import StrEnum
from threading import Event, Lock
from typing import Callable, Iterator


class CommittedOperationError(RuntimeError):
    committed = True

    def __init__(self, message: str, result: object = None):
        super().__init__(message)
        self.result = result


class OperationCancelled(RuntimeError):
    pass


class CancellationReason(StrEnum):
    USER_CANCEL = 'user_cancel'
    DISCONNECTED = 'disconnected'
    STALE = 'stale'
    SHUTDOWN = 'shutdown'
    FAILURE = 'failure'


class CancellationEvent(Event):
    """A stop request whose cause cannot accidentally grant partial publication."""

    def __init__(self):
        super().__init__()
        self.reason: CancellationReason | None = None
        self._reason_lock = Lock()

    def request(self, reason: CancellationReason) -> None:
        with self._reason_lock:
            # Loss of authority always supersedes an earlier user request.
            if self.reason is None or reason != CancellationReason.USER_CANCEL:
                self.reason = reason
            self.set()


def request_cancel(event: Event, reason: CancellationReason) -> None:
    if isinstance(event, CancellationEvent):
        event.request(reason)
    else:
        event.set()  # Old untyped callers stop safely without partial authority.


def user_cancelled() -> bool:
    event = _stop.get()
    return bool(isinstance(event, CancellationEvent) and event.is_set()
                and event.reason == CancellationReason.USER_CANCEL)


_progress: ContextVar[Callable[[str, int, int, str], None] | None] = ContextVar("device_progress", default=None)


_metrics: ContextVar[dict[str, int] | None] = ContextVar("device_metrics", default=None)
_metrics_lock: ContextVar[Lock | None] = ContextVar('operation_metrics_lock', default=None)


_stop: ContextVar[Event | None] = ContextVar("device_stop", default=None)


@contextmanager
def operation_scope(event: Event | None, progress: Callable[[str, int, int, str], None] | None = None) -> Iterator[None]:
    metrics_token = _metrics.set({})
    token = _stop.set(event)
    progress_token = _progress.set(progress)
    try:
        yield
    finally:
        metrics = _metrics.get()
        if metrics:
            logging.getLogger("soundbox").info("Device operation metrics: %s", metrics)
        _metrics.reset(metrics_token)
        _stop.reset(token)
        _progress.reset(progress_token)


def checkpoint() -> None:
    event = _stop.get()
    if event is not None and event.is_set():
        raise OperationCancelled("Operation cancelled at a safe boundary")


def cancellation_enabled() -> bool:
    """Whether this operation has a cooperative cancellation owner."""
    return _stop.get() is not None


@contextmanager
def cancellation_disabled() -> Iterator[None]:
    """Finish a commit/recovery boundary without losing its progress or metrics."""
    token = _stop.set(None)
    try:
        yield
    finally:
        _stop.reset(token)


def phase_progress(phase: str, done: int, total: int, label: str) -> None:
    callback = _progress.get()
    if callback is not None:
        callback(phase, done, total, label)


def record_metric(name: str, value: int = 1, *, peak: bool = False) -> None:
    metrics = _metrics.get()
    if metrics is not None:
        lock = _metrics_lock.get()
        if lock is None:
            previous = metrics.get(name, 0)
            metrics[name] = max(previous, value) if peak else previous + value
        else:
            with lock:
                previous = metrics.get(name, 0)
                metrics[name] = max(previous, value) if peak else previous + value


@contextmanager
def measure_io(stage: str) -> Iterator[None]:
    """Use fixed stage names and bounded latency buckets, including failed calls."""
    if _metrics.get() is None:
        yield
        return
    started = time.monotonic_ns()
    try:
        yield
    finally:
        elapsed = time.monotonic_ns() - started
        record_metric(stage + '_elapsed_ns', elapsed)
        record_metric(stage + '_max_ns', elapsed, peak=True)
        for limit in (1, 10, 100, 1000):
            if elapsed < limit * 1_000_000:
                record_metric(f'{stage}_under_{limit}ms')
                break
        else:
            record_metric(stage + '_at_least_1s')


def copied_operation_contexts(count: int) -> list[Context]:
    """Copy cancellation/progress, sharing one synchronized metrics owner.

    The caller must join all sibling work before leaving its operation scope.
    Separate Context objects may run concurrently; their counters still belong
    to the one admitted operation and preserve additive and peak semantics.
    """
    lock = _metrics_lock.get() or Lock()
    contexts = [copy_context() for _ in range(count)]
    for context in contexts:
        context.run(_metrics_lock.set, lock)
    return contexts

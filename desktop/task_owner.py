"""GUI-owned worker lifetime through queued finished delivery and actual join.

Adopt before start. A stop request closes admission permanently; cancellation is
cooperative, and drain keeps Qt dispatching until every adopted worker retires.
This is a lifetime primitive, not the device-operation scheduler.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QObject, QThread, QEventLoop, QTimer, Signal, Slot, Qt


class DeferredCall(QObject):
    """One GUI callback per event turn, with explicit stop admission.

    Queue data stays with its controller; a wakeup never carries a command or
    replaces the controller's fresh admission checks. The QObject context also
    cancels delivery if its parent is deleted before the next event turn.
    """
    def __init__(self, callback: Callable[[], None], parent: QObject | None = None):
        super().__init__(parent)
        self._callback = callback
        self._pending = False
        self.stopping = False

    @property
    def pending(self) -> bool:
        return self._pending and not self.stopping

    def schedule(self) -> None:
        if self.stopping or self._pending:
            return
        self._pending = True
        QTimer.singleShot(0, self, self._deliver)

    def _deliver(self) -> None:
        self._pending = False
        if not self.stopping:
            self._callback()

    def stop(self) -> None:
        self.stopping = True


class TaskOwner(QObject):
    drained = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.stopping = False
        self._workers: dict[QThread, Callable[[QThread], None] | None] = {}
        self._join_pending: set[QThread] = set()
        self._retiring: set[QThread] = set()

    @property
    def pending(self) -> int:
        return len(self._workers)

    def adopt(self, worker: QThread,
              retired: Callable[[QThread], None] | None = None) -> None:
        if self.stopping:
            raise RuntimeError("Cannot start work on a stopping task owner")
        if worker in self._workers or worker.isRunning() or worker.isFinished():
            raise RuntimeError("Adopt a fresh worker before starting it")
        self._workers[worker] = retired
        worker.finished.connect(self._retire, Qt.QueuedConnection)

    def start(self, worker: QThread,
              retired: Callable[[QThread], None] | None = None, *,
              priority: QThread.Priority | None = None) -> bool:
        """Adopt before launch; failed fresh launches still retire on the GUI.

        A start exception cannot strand a never-started worker or release an
        admitted continuation early. If the thread may have run, retain its
        normal finished/join route and preserve its actual result instead.
        """
        self.adopt(worker, retired)
        try:
            if priority is None:
                worker.start()
            else:
                worker.start(priority)
        except Exception as error:
            if worker.isRunning() or worker.isFinished():
                return True
            worker.result = error
            if hasattr(worker, 'error'):
                worker.error = error
            QTimer.singleShot(0, self, lambda: self._retire_worker(worker))
            return False
        return True

    @Slot()
    def _retire(self) -> None:
        worker = self.sender()
        self._retire_worker(worker)

    def _retire_worker(self, worker) -> None:
        if worker not in self._workers or worker in self._retiring:
            return
        # finished is emitted before thread-local cleanup; join that too before
        # releasing resources. Cleanup must never wait on the GUI thread.
        if not worker.wait(0):
            if worker not in self._join_pending:
                self._join_pending.add(worker)
                QTimer.singleShot(1, self, lambda: self._retry_join(worker))
            return
        self._join_pending.discard(worker)
        self._retiring.add(worker)
        callback = self._workers[worker]
        try:
            if callback is not None:
                callback(worker)
        finally:
            self._retiring.discard(worker)
            del self._workers[worker]
            worker.deleteLater()
            if not self._workers:
                self.drained.emit()

    def _retry_join(self, worker) -> None:
        self._join_pending.discard(worker)
        self._retire_worker(worker)

    def stop(self) -> None:
        self.stopping = True
        for worker in tuple(self._workers):
            if hasattr(worker, "cancel"):
                worker.cancel()
            elif hasattr(worker, "stop"):
                worker.stop()
            else:
                worker.requestInterruption()

    def drain(self) -> None:
        self.stop()
        self.join()

    def join(self) -> None:
        """Retire admitted work with events alive, keeping admission reusable."""
        if not self._workers:
            return
        loop = QEventLoop()
        reached_boundary = False

        def completed():
            nonlocal reached_boundary
            reached_boundary = True
            loop.quit()

        self.drained.connect(completed)
        try:
            if not self._retiring:
                loop.exec(QEventLoop.ExcludeUserInputEvents)
            # A second application quit exits nested loops before drained and
            # can prevent exec from re-entering. Block on Qt events instead.
            # A callback re-entering join already owns its joined worker and
            # cannot finish retiring it until this call returns.
            while not reached_boundary and len(self._workers) > len(self._retiring):
                QCoreApplication.processEvents(
                    QEventLoop.ExcludeUserInputEvents | QEventLoop.WaitForMoreEvents)
        finally:
            self.drained.disconnect(completed)

"""A worker's unfinished thread cleanup must not occupy the GUI thread."""
import threading
import unittest

from PySide6.QtCore import QCoreApplication,QEvent,QThread,Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QLineEdit
from desktop.task_owner import TaskOwner


class JoinControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_unjoined_finished_owner_keeps_keyboard_and_transport_callbacks_available(self):
        owner=TaskOwner();editor=QLineEdit()
        self.addCleanup(editor.deleteLater);self.addCleanup(owner.deleteLater)
        entered,release=threading.Event(),threading.Event()
        class Worker(QThread):
            def run(self):
                entered.set();release.wait(2)
        worker=Worker();joined=[]
        self.addCleanup(owner.drain);self.addCleanup(release.set)
        owner.start(worker,lambda captured:joined.append((captured.wait(0),editor.text())))
        self.assertTrue(entered.wait(1))
        # Model QThread.finished arriving ahead of its remaining cleanup. The
        # actual worker remains running until normal posted input releases it.
        owner._retire_worker(worker)
        self.assertEqual(joined,[])
        self.assertEqual(owner.pending,1)
        editor.textChanged.connect(lambda _:release.set())
        QCoreApplication.postEvent(editor,QKeyEvent(QEvent.KeyPress,Qt.Key_X,Qt.NoModifier,'x'))
        QCoreApplication.postEvent(editor,QKeyEvent(QEvent.KeyRelease,Qt.Key_X,Qt.NoModifier,'x'))
        for _ in range(500):
            if not owner.pending:break
            QTest.qWait(2)
        self.assertEqual(joined,[(True,'x')])
        self.assertEqual(owner.pending,0)
        self.assertFalse(owner.stopping)

    def test_duplicate_finished_delivery_during_callback_does_not_repeat_publication(self):
        owner=TaskOwner();self.addCleanup(owner.deleteLater)
        worker=QThread();calls=[]
        def retired(captured):
            calls.append(captured)
            owner._retire_worker(captured)
        owner.adopt(worker,retired)
        owner._retire_worker(worker)
        self.assertEqual(calls,[worker])
        self.assertEqual(owner.pending,0)



class TaskExecution(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _run_joined(self, task):
        owner = TaskOwner()
        self.addCleanup(owner.deleteLater)
        done, retired = [], []
        task.done.connect(done.append, Qt.DirectConnection)
        self.assertTrue(owner.start(task, lambda worker: retired.append(
            (worker.wait(0), worker.result, len(done)))))
        owner.join()
        self.assertEqual(retired, [(True, task.result, 1)])
        self.assertIs(done[0], task.result)
        return done[0]

    def test_mount_change_before_and_after_work(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace

        from desktop.workers import OneShotTask, ProgressTask

        with TemporaryDirectory() as root:
            device = Path(root).stat().st_dev
            for worker in (OneShotTask, ProgressTask):
                for intent in ('inspect', 'verify', 'import', 'export'):
                    for before in (True, False):
                        with self.subTest(worker=worker, intent=intent, before=before):
                            target = SimpleNamespace(path=root, mount_token=device + int(before))
                            calls = []

                            def work(*args):
                                calls.append(intent)
                                target.mount_token = device + 1
                                return 'written'

                            task = worker(work)
                            task.device_command = SimpleNamespace(target=target, intent=intent)
                            result = self._run_joined(task)
                            self.assertEqual(calls, [] if before else [intent])
                            if before or intent != 'export':
                                self.assertIsInstance(result, RuntimeError)
                                self.assertIn('mount changed', str(result))
                            else:
                                self.assertEqual(result, 'written')

    def test_progress_and_cancellation_boundaries(self):
        from desktop.workers import OneShotTask, ProgressTask
        from soundbox.operation_control import OperationCancelled, phase_progress

        for worker in (OneShotTask, ProgressTask):
            for mode in ('early', 'planned', 'committed', 'failed'):
                with self.subTest(worker=worker, mode=mode):
                    events = []
                    failure = OSError('write failed')

                    def work(*args):
                        phase_progress('copy', 1, 2, 'track')
                        if args:
                            emit, = args
                            emit(1, 2, 'track')
                        task.cancel()
                        if mode == 'failed':
                            raise failure
                        return 'saved'

                    task = worker(work)
                    task.phase_progress.connect(lambda *event: events.append(event), Qt.DirectConnection)
                    if worker is ProgressTask:
                        task.progress.connect(lambda *event: events.append(event), Qt.DirectConnection)
                    if mode == 'early':
                        task.cancel()
                    task.cancel_after_result = mode in ('planned', 'failed')
                    result = self._run_joined(task)
                    expected = [('copy', 1, 2, 'track')]
                    if worker is ProgressTask:
                        expected.append((1, 2, 'track'))
                    self.assertEqual(events, [] if mode == 'early' else expected)
                    if mode == 'committed':
                        self.assertEqual(result, 'saved')
                    elif mode == 'failed':
                        self.assertIs(result, failure)
                    else:
                        self.assertIsInstance(result, OperationCancelled)

"""Launch failures retain owned delivery and never destroy a running thread."""
import threading
import unittest

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from desktop.task_owner import TaskOwner


class Worker(QThread):
    def __init__(self, started_then_raised=False):
        super().__init__()
        self.result = None
        self.error = None
        self.started_then_raised = started_then_raised
        self.release = threading.Event()

    def start(self):
        if self.started_then_raised:
            super().start()
        raise OSError('Generated OS launch exception')

    def run(self):
        if not self.release.wait(3):
            self.result = RuntimeError('Generated worker did not receive release')
        else:
            self.result = 'actual completed result'


class OwnedLaunch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_never_started_failure_delivers_later_on_gui_and_drain_retires_it(self):
        owner = TaskOwner()
        self.addCleanup(owner.deleteLater)
        worker = Worker()
        results = []
        main = threading.get_ident()
        self.assertFalse(owner.start(worker, lambda task: results.append((task.result, task.error, threading.get_ident()))))
        self.assertEqual(results, [])
        self.assertEqual(owner.pending, 1)
        owner.drain()
        self.assertEqual(owner.pending, 0)
        self.assertEqual(len(results), 1)
        self.assertIsInstance(results[0][0], OSError)
        self.assertIs(results[0][0], results[0][1])
        self.assertEqual(results[0][2], main)

    def test_exception_after_real_start_keeps_actual_worker_until_joined_completion(self):
        owner = TaskOwner()
        self.addCleanup(owner.deleteLater)
        worker = Worker(started_then_raised=True)
        results = []
        try:
            self.assertTrue(owner.start(worker, lambda task: results.append(task.result)))
            self.assertEqual(owner.pending, 1)
            self.assertEqual(results, [])
        finally:
            worker.release.set()
            owner.drain()
        self.assertEqual(results, ['actual completed result'])
        self.assertEqual(owner.pending, 0)

    def test_closed_owner_refuses_without_adopting_or_launching(self):
        owner = TaskOwner()
        self.addCleanup(owner.deleteLater)
        owner.stop()
        worker = Worker()
        self.addCleanup(worker.deleteLater)
        with self.assertRaises(RuntimeError):
            owner.start(worker)
        self.assertEqual(owner.pending, 0)

    def test_join_retires_a_boundary_without_closing_later_admission(self):
        owner = TaskOwner()
        self.addCleanup(owner.drain)
        first = Worker()
        delivered = []
        owner.start(first, lambda task: delivered.append(task.result))
        owner.join()
        self.assertEqual(owner.pending, 0)
        self.assertFalse(owner.stopping)
        self.assertIsInstance(delivered[0], OSError)
        second = Worker(started_then_raised=True)
        second.release.set()
        owner.start(second, lambda task: delivered.append(task.result))
        owner.join()
        self.assertEqual(delivered[1], 'actual completed result')


class QuitDuringDrain(unittest.TestCase):
    def probe(self, code):
        import subprocess
        import sys
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_reentrant_drain_waits_for_sibling_and_keeps_callback_owned(self):
        self.probe("""
from PySide6.QtCore import QCoreApplication, QThread
from desktop.task_owner import TaskOwner

app = QCoreApplication([])
owner = TaskOwner(app)
events = []

class Refused(QThread):
    def start(self):
        raise RuntimeError('refused')

def first(worker):
    events.append('first')
    owner.start(Refused(), lambda _: events.append('second'))
    owner.drain()
    events.append(('inner', owner.pending))

owner.drained.connect(lambda: events.append('drained'))
owner.start(Refused(), first)
owner.join()
assert events == ['first', 'second', ('inner', 1), 'drained'], events
assert not owner.pending
""")

    def test_repeated_quit_waits_for_real_completion_and_final_acknowledgement(self):
        self.probe("""
import threading
from PySide6.QtCore import QCoreApplication, QThread, QTimer
from desktop.task_owner import TaskOwner

app = QCoreApplication([])
owner = TaskOwner(app)
release = threading.Event()
events = []
gui = threading.get_ident()

class Job(QThread):
    def run(self):
        if release.wait(3):
            events.append('write')

def retired(worker):
    assert threading.get_ident() == gui and worker.wait(0)
    events.append('ack')

def interrupt():
    events.append('quit again')
    app.quit()

def shutdown():
    if owner.stopping:
        return
    QTimer.singleShot(0, interrupt)
    QTimer.singleShot(40, release.set)
    owner.drain()
    events.append(('returned', owner.pending))

worker = Job()
app.aboutToQuit.connect(shutdown)
owner.start(worker, retired)
QTimer.singleShot(0, app.quit)
app.exec()
if owner.pending:
    release.set()
    worker.wait()
assert events == ['quit again', 'write', 'ack', ('returned', 0)], events
""")

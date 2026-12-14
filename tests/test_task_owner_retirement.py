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


"""A quiet Qt decoder must cancel and dispose entirely on its worker thread."""
import threading
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QMetaObject, QObject, QStandardPaths, QThread, QTimer, Qt, Slot
from PySide6.QtMultimedia import QAudioDecoder as RealDecoder
from desktop.audio_decode import qt_detail_peaks


class _Port:
    def __init__(self):self.callbacks = []
    def connect(self, callback):self.callbacks.append(callback)
    def disconnect(self, callback):self.callbacks.remove(callback)
    def __call__(self):return RealDecoder.Error.NoError
    def emit(self):
        for callback in tuple(self.callbacks):callback()


class AudioDecodeCancellation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        QStandardPaths.setTestModeEnabled(True)
        cls.app = QApplication.instance() or QApplication([])

    def decode(self, cancellation, *, normal_finish=False):
        started = threading.Event()
        checkpoint_cancel = threading.Event()
        records = {'normal_events': 0, 'stop_threads': [], 'disposal_threads': []}
        class QuietDecoder(QObject):
            Error = RealDecoder.Error
            def __init__(self):
                super().__init__()
                self.error, self.finished, self.bufferReady = _Port(), _Port(), _Port()
                self.destroyed.connect(lambda *_: records['disposal_threads'].append(threading.get_ident()), Qt.DirectConnection)
                self.backstop = QTimer(self); self.backstop.setSingleShot(True)
                self.backstop.timeout.connect(self.release)
                records['decoder'] = self
            def setAudioFormat(self, _format):pass
            def setSource(self, _source):pass
            def start(self):
                self.backstop.start(800)
                if normal_finish:QTimer.singleShot(5, self.finish_normally)
                started.set()
            def stop(self):records['stop_threads'].append(threading.get_ident())
            def isDecoding(self):return False
            def bufferAvailable(self):return False
            def errorString(self):return 'Synthetic bounded cleanup'
            @Slot()
            def release(self):
                records['normal_events'] += 1
                self.error.emit()
            @Slot()
            def finish_normally(self):
                records['normal_events'] += 1
                self.finished.emit()
        class Worker(QThread):
            def run(self):
                records['worker_thread'] = threading.get_ident()
                self.result = qt_detail_peaks('/synthetic/not-opened.aac',
                    checkpoint=lambda: not checkpoint_cancel.is_set())
        worker = Worker()
        with mock.patch('PySide6.QtMultimedia.QAudioDecoder', QuietDecoder):
            worker.start()
            self.assertTrue(started.wait(2))
            if cancellation == 'thread':worker.requestInterruption()
            elif cancellation == 'checkpoint':checkpoint_cancel.set()
            joined = worker.wait(300)
            if not joined:
                QMetaObject.invokeMethod(records['decoder'], 'release', Qt.QueuedConnection)
            self.assertTrue(worker.wait(2000), 'Synthetic cleanup must join even a failing regression')
        self.assertTrue(joined, 'Quiet decoder waited for an unrelated backend event after cancellation')
        self.assertIsNone(worker.result)
        worker.deleteLater()
        return records

    def test_quiet_decoder_interrupt_retires_without_decoder_events(self):
        result = self.decode('thread')
        self.assertEqual(result['normal_events'], 0)
        self.assertEqual(result['stop_threads'], [result['worker_thread']])

    def test_quiet_decoder_checkpoint_cancel_retires_without_decoder_events(self):
        result = self.decode('checkpoint')
        self.assertEqual(result['normal_events'], 0)
        self.assertEqual(result['stop_threads'], [result['worker_thread']])

    def test_quiet_decoder_stop_and_disposal_run_on_owning_thread(self):
        result = self.decode(None, normal_finish=True)
        self.assertEqual(result['normal_events'], 1)
        self.assertNotEqual(result['worker_thread'], threading.get_ident())
        self.assertEqual(result['stop_threads'], [result['worker_thread']])
        self.assertEqual(result['disposal_threads'], [result['worker_thread']])

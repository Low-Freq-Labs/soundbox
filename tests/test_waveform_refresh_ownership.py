"""Same-source waveform refreshes retain one joined native-upload owner."""
from pathlib import Path
import threading
import time
import unittest
from unittest import mock

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QApplication

from desktop.native_deck import UnavailableDeckBackend
from desktop.player import PlayerBar


class HeldWaveform(QThread):
    manifest_ready = Signal(str, int, dict)
    overview_ready = Signal(str, int, dict)
    detail_ready = Signal(str, int, dict)
    workers = None

    def __init__(self, path, **kwargs):
        super().__init__()
        self.path = path
        self.analysis_path = kwargs['analysis_path']
        self.generation = kwargs['generation']
        self.track_id = kwargs['track_id']
        self.detected_analysis = kwargs['detected_analysis']
        self.error = ''
        self.release = threading.Event()
        self.entered = threading.Event()
        self.workers.append(self)

    def run(self):
        self.entered.set()
        self.release.wait(5)


class RefreshOwnership(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workers = []
        self.enterContext(mock.patch.object(HeldWaveform, 'workers', self.workers))
        self.enterContext(mock.patch('desktop.player.WaveformWorker', HeldWaveform))
        self.enterContext(mock.patch('desktop.player.NativeDeckBackend', side_effect=lambda _wave, parent:
                                    UnavailableDeckBackend('Isolated ownership regression', parent)))
        self.player = PlayerBar()
        self.player.track_analysis_dir = Path('/synthetic/not-opened')
        self.player._track_id = 'same'
        self.player._src_path = '/synthetic/not-opened.wav'
        self.player._analysis_path = ''
        self.player._analysis_generation = 11
        self.player._waveform_ready = True
        self.player._analysis_parts = {'owner': 'resident'}
        self.player.wave._native_rendering = True
        self.addCleanup(self.close_player)

    def close_player(self):
        for worker in self.workers:
            worker.release.set()
        self.player.shutdown()
        self.player.close()
        self.player.deleteLater()
        self.app.processEvents()

    def wait(self, predicate):
        deadline = time.monotonic() + 2
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            QThread.msleep(1)
        self.assertTrue(predicate())

    def publish(self, worker, owner):
        worker.manifest_ready.emit(worker.path, worker.generation,
            {'beats': [[1, 0, 120]], 'cues': [], 'owner': owner})
        worker.detail_ready.emit(worker.path, worker.generation,
            {'_native_uploaded': True, '_waveform_complete': True, 'owner': owner})
        self.app.processEvents()

    def refresh(self):
        self.player.refresh_audio_detail(self.player._src_path)

    def test_refresh_coalesces_behind_actual_retirement_and_ignores_queued_old_payload(self):
        self.refresh()
        old = self.workers[0]
        self.assertTrue(old.entered.wait(1))
        self.player.detected_analysis = {'request': 'middle'}
        self.refresh()
        self.player.detected_analysis = {'request': 'latest'}
        self.refresh()
        self.assertEqual(sum(worker.entered.is_set() for worker in self.workers), 1)
        self.assertTrue(old.isInterruptionRequested())
        self.publish(old, 'obsolete')
        self.assertEqual(self.player._analysis_parts['owner'], 'resident')
        self.assertTrue(self.player._waveform_ready)
        self.assertEqual(self.player._analysis_generation, 11)
        old.release.set()
        self.wait(lambda: any(worker is not old and worker.entered.is_set() for worker in self.workers))
        latest = self.player._wf
        self.assertEqual(latest.detected_analysis, {'request': 'latest'})
        self.assertNotIn(old, self.player._wf_pending)
        self.publish(latest, 'latest')
        self.assertEqual(self.player._analysis_parts['owner'], 'latest')
        self.assertTrue(self.player._waveform_ready)

    def test_new_track_starts_without_waiting_for_old_generation_refresh(self):
        self.refresh()
        old = self.workers[0]
        self.assertTrue(old.entered.wait(1))
        self.refresh()
        self.player._analysis_generation = 12
        self.player._track_id = 'next'
        self.player._src_path = '/synthetic/next-not-opened.wav'
        self.refresh()
        newest = self.player._wf
        self.assertIsNot(newest, old)
        self.assertTrue(newest.entered.wait(1))
        self.publish(newest, 'next')
        old.release.set()
        self.wait(lambda: old not in self.player._wf_pending)
        self.assertIs(self.player._wf, newest)
        self.assertEqual(self.player._analysis_parts['owner'], 'next')
        self.assertEqual(sum(worker.entered.is_set() for worker in self.workers), 2)

    def test_shutdown_discards_waiting_refresh_and_joins_admitted_worker(self):
        self.refresh()
        old = self.workers[0]
        self.assertTrue(old.entered.wait(1))
        self.refresh()
        old.release.set()
        self.player.shutdown_waveforms()
        self.assertEqual(self.player._wf_pending, [])
        self.assertEqual(sum(worker.entered.is_set() for worker in self.workers), 1)
        self.assertIsNone(self.player._wf)

    def test_cache_removal_cancels_unstarted_refresh_before_it_can_publish(self):
        self.refresh()
        old = self.workers[0]
        self.assertTrue(old.entered.wait(1))
        self.refresh()
        old.discard_cached_record = old.requestInterruption
        self.player.cancel_analysis_cache_writes({'same'})
        old.release.set()
        self.wait(lambda: not self.player._wf_pending)
        self.assertEqual(sum(worker.entered.is_set() for worker in self.workers), 1)

    def test_refresh_inside_detail_signal_cannot_be_readied_by_old_callback(self):
        self.refresh()
        old = self.workers[0]
        self.assertTrue(old.entered.wait(1))
        self.player._waveform_ready = False
        self.player._load_started = time.perf_counter()
        phases = []

        def replace(phase, _elapsed):
            phases.append(phase)
            if phase == 'ultra-detail-promoted':
                self.refresh()

        self.player.load_diagnostic.connect(replace)
        self.publish(old, 'old')
        self.assertFalse(self.player._waveform_ready)
        self.assertNotIn('complete-waveform-ready', phases)

    def test_failed_refresh_reports_attention_without_clearing_resident_metadata(self):
        self.refresh()
        worker = self.workers[0]
        self.assertTrue(worker.entered.wait(1))
        errors = []
        self.player.playback_error.connect(errors.append)
        worker.error = 'Generated cache epoch changed'
        worker.release.set()
        self.wait(lambda: not self.player._wf_pending)
        self.assertEqual(self.player._analysis_parts, {'owner': 'resident'})
        self.assertTrue(self.player._waveform_ready)
        self.assertEqual(errors, ['Waveform refresh failed: Generated cache epoch changed'])


"""Captured waveform → BPM → key precedes native publication admission."""
import hashlib
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock
import wave

import numpy as np
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desktop.analysis_priority import AnalysisWaveformWorker
from soundbox import analysis, analysis_jobs, track_analysis
from soundbox.library import Library, Track
from soundbox.state_repository import StateRepository


class WaveformPriority(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.area = tempfile.TemporaryDirectory(); self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name).resolve()
        self.audio = self.root / 'song.wav'
        rate = 8000
        samples = np.zeros(rate * 4, dtype='<i2')
        for start in range(0, len(samples), rate // 2):
            samples[start:start+80] = (np.sin(np.arange(80) * .4) * 20000).astype('<i2')
        with wave.open(str(self.audio), 'wb') as out:
            out.setnchannels(1); out.setsampwidth(2); out.setframerate(rate); out.writeframes(samples.tobytes())
        self.track = Track('sb-local', 'Song', '', self.audio.as_uri(), imported=True,
                           size=self.audio.stat().st_size)
        self.lib = Library({self.track.track_id: self.track}, [], 'synthetic')
        self.cache = self.root / 'cache'

    def test_waveform_is_built_from_capture_then_checkpointed_to_exact_original_bytes(self):
        seen = []
        original = track_analysis.analyze_soundfile
        def build(path, *args):
            self.assertNotEqual(Path(path), self.audio)
            seen.append(hashlib.sha256(Path(path).read_bytes()).hexdigest())
            return original(path, *args)
        worker = AnalysisWaveformWorker(self.lib, self.track, {'id': 'wave'}, self.cache, mock.Mock())
        with mock.patch.object(track_analysis, 'analyze_soundfile', side_effect=build):worker.run()
        self.assertIsInstance(worker.result, dict)
        self.assertEqual(seen, [worker.result['sha256']])
        self.assertEqual(worker.result['sha256'], hashlib.sha256(self.audio.read_bytes()).hexdigest())
        self.assertEqual(worker.result['epoch'], analysis.identity(self.audio.stat()))
        self.assertTrue(track_analysis.is_ready(self.cache, self.track.track_id, self.audio))
        worker.prepare_cache.assert_called_once_with(self.track.track_id)

    def test_real_audio_change_during_waveform_build_does_not_publish_a_waveform(self):
        original = track_analysis.analyze_soundfile
        def changed(*args):
            data = original(*args)
            with self.audio.open('ab') as handle:handle.write(b'changed')
            return data
        worker = AnalysisWaveformWorker(self.lib, self.track, {'id': 'wave'}, self.cache, lambda _tid: None)
        with mock.patch.object(track_analysis, 'analyze_soundfile', side_effect=changed):worker.run()
        self.assertIsInstance(worker.result, Exception)
        self.assertFalse(track_analysis.is_ready(self.cache, self.track.track_id, self.audio))

    def test_metadata_only_change_is_proved_without_losing_completed_waveform(self):
        original = track_analysis.analyze_soundfile
        def metadata(*args):
            data = original(*args)
            os.chmod(self.audio, 0o640)
            return data
        worker = AnalysisWaveformWorker(self.lib, self.track, {'id': 'wave'}, self.cache, lambda _tid: None)
        with mock.patch.object(track_analysis, 'analyze_soundfile', side_effect=metadata):worker.run()
        self.assertIsInstance(worker.result, dict)
        self.assertTrue(track_analysis.is_ready(self.cache, self.track.track_id, self.audio))

    def test_audio_change_at_store_boundary_cannot_bind_old_waveform_to_changed_bytes(self):
        previous=track_analysis.store(self.cache,self.track.track_id,self.audio,
                                      track_analysis.analyze_soundfile(self.audio))
        original_bytes=previous.read_bytes()
        original=track_analysis.store
        def changed(*args,**kwargs):
            with self.audio.open('r+b') as handle:
                handle.seek(100);handle.write(b'\x01\x02')
            return original(*args,**kwargs)
        worker=AnalysisWaveformWorker(self.lib,self.track,{'id':'wave'},self.cache,lambda _tid:None)
        with mock.patch.object(track_analysis,'store',side_effect=changed):worker.run()
        self.assertIsInstance(worker.result,Exception)
        self.assertFalse(track_analysis.is_ready(self.cache,self.track.track_id,self.audio))
        self.assertEqual(previous.read_bytes(),original_bytes)

    def test_automatic_analysis_runs_waveform_then_bpm_then_key_and_saves_each_dependency(self):
        from desktop.app import MainWindow
        with mock.patch('soundbox.rekordbox_db.db_available', return_value=False), \
                mock.patch.object(MainWindow, '_refresh_devices'):
            win = MainWindow(isolated_dir=self.root / 'state')
        self.addCleanup(lambda: (win.shutdown(), win.close(), win.deleteLater(), self.app.processEvents()))
        win.lib = self.lib; win.tag_controller.configure(win.lib, False)
        win.grid_controller.configure(); win._view_key = 'sb:Collection'
        win._waveform_rechecks_enabled = False; win._waveform_recheck_timer.stop()
        win.model.set_rows([win._row_for(self.track)])
        events = []
        original = track_analysis.analyze_soundfile
        def build(*args):events.append('waveform'); return original(*args)
        def detect(_lib, track, prefs, **kwargs):
            phase = 'bpm' if prefs['bpm'] else 'key'
            events.append(phase)
            saved = StateRepository(win._data_file).load()['settings']
            job = saved[analysis_jobs.KEY][0]
            self.assertIn('waveform_sha256', job)
            self.assertTrue(track_analysis.is_ready(win._track_analysis_dir, track.track_id, track.path))
            if phase == 'key':
                self.assertEqual(saved['analysis_results'][analysis.result_key(track.path)]['bpm'], 120)
            sha = hashlib.sha256(track.path.read_bytes()).hexdigest()
            self.assertEqual(kwargs['expected_sha256'], sha)
            return dict(engine=analysis.ENGINE, path=str(track.path), epoch=analysis.identity(track.path.stat()),
                size=track.path.stat().st_size, sha256=sha, duration=4, bpm=120 if prefs['bpm'] else None,
                beats=[[1,0,120],[2,500,120]] if prefs['bpm'] else [],
                key='8A' if prefs['key'] else None, first_cue=None)
        with mock.patch.object(track_analysis, 'analyze_soundfile', side_effect=build), \
                mock.patch.object(analysis, 'analyze', side_effect=detect):
            win._analyze_tracks([self.track.track_id], automatic=True)
            end = time.monotonic() + 10
            while win.settings.get(analysis_jobs.KEY) and time.monotonic() < end:QTest.qWait(5)
        self.assertEqual(events, ['waveform','bpm','key'])
        self.assertEqual(win.settings.get(analysis_jobs.KEY), [])
        self.assertEqual(win.model._rows[0]['bpm'], '120.00')
        self.assertEqual(win.model._rows[0]['key'], '8A')
        self.assertFalse(win._analysis_priority_pending())

    def test_source_admission_between_each_phase_cannot_starve_remaining_analysis(self):
        from dataclasses import replace
        from PySide6.QtCore import QTimer
        from desktop.app import MainWindow
        second_path=self.root/'second.wav';second_path.write_bytes(self.audio.read_bytes())
        second=replace(self.track,track_id='sb-second',location_uri=second_path.as_uri())
        self.lib.tracks_by_id[second.track_id]=second
        with mock.patch('soundbox.rekordbox_db.db_available',return_value=False), \
                mock.patch.object(MainWindow,'_refresh_devices'):
            win=MainWindow(isolated_dir=self.root/'fair-state')
        self.addCleanup(lambda:(win.shutdown(),win.close(),win.deleteLater(),self.app.processEvents()))
        win.lib=self.lib;win.tag_controller.configure(win.lib,False)
        win.grid_controller.configure();win._view_key='sb:Collection'
        win._waveform_rechecks_enabled=False;win._waveform_recheck_timer.stop()
        events=[];sources=[];extra=[];original=track_analysis.analyze_soundfile
        def build(*args):
            self.assertFalse(win.tag_controller.busy)
            events.append('waveform');return original(*args)
        def detect(_lib,track,prefs,**kwargs):
            self.assertFalse(win.tag_controller.busy)
            component='bpm' if prefs['bpm'] else 'key';events.append(component)
            sha=hashlib.sha256(track.path.read_bytes()).hexdigest()
            return dict(engine=analysis.ENGINE,path=str(track.path),epoch=analysis.identity(track.path.stat()),
                size=track.path.stat().st_size,sha256=sha,duration=4,bpm=120 if prefs['bpm'] else None,
                beats=[[1,0,120],[2,500,120]] if prefs['bpm'] else [],
                key='8A' if prefs['key'] else None,first_cue=None)
        def source_work():
            self.assertIsNone(win._analysis_worker)
            sources.append(True);events.append('source')
        def source_finished(_worker):
            # Continually arriving source work cannot take a second turn before
            # the next local phase. Use the real shared source owner/callbacks.
            if win._analysis_priority_pending():
                extra.append(win.tag_controller.run_playlist_job(source_work,source_finished))
                QTimer.singleShot(0,win,source_pump)
        def source_pump():
            if len(sources)<6:
                win.tag_controller.run_playlist_job(source_work,source_finished)
        with mock.patch.object(win.playlist_controller,'pump',side_effect=source_pump), \
                mock.patch.object(track_analysis,'analyze_soundfile',side_effect=build), \
                mock.patch.object(analysis,'analyze',side_effect=detect):
            win._analyze_tracks([self.track.track_id,second.track_id], automatic=True)
            end=time.monotonic()+15
            while (win.settings.get(analysis_jobs.KEY) or win.tag_controller.busy) and time.monotonic()<end:
                QTest.qWait(5)
        self.assertEqual(events,['waveform','source','bpm','source','key','source']*2)
        self.assertEqual(len(sources),6)
        self.assertTrue(extra);self.assertFalse(any(extra))
        self.assertEqual(win.settings[analysis_jobs.KEY],[])

    def test_source_turn_requires_current_source_and_shutdown_discards_it(self):
        from dataclasses import replace
        from types import SimpleNamespace
        from desktop.analysis_priority import AnalysisPriorityMixin
        tags=SimpleNamespace(_start_next_cue=mock.Mock(),busy=False,checking=False)
        host=SimpleNamespace(lib=self.lib,_shutting_down=False,_state_maintenance=False,
            _analysis_worker=None,tag_controller=tags,_analysis_priority_pending=lambda:True)
        host._analysis_source_turn=None
        foreign=replace(self.lib,source='other')
        AnalysisPriorityMixin._analysis_offer_source_turn(host,foreign)
        tags._start_next_cue.assert_not_called()
        self.assertTrue(AnalysisPriorityMixin._analysis_source_priority(host))
        AnalysisPriorityMixin._analysis_offer_source_turn(host,self.lib)
        self.assertFalse(AnalysisPriorityMixin._analysis_source_priority(host))
        host.lib=foreign
        self.assertTrue(AnalysisPriorityMixin._analysis_source_priority(host))
        host._analysis_worker=object();host._analysis_priority_pending=lambda:False
        # An unrelated/absent current batch retains the established foreground
        # Delete semantics; a stale worker alone cannot invent a global hold.
        self.assertFalse(AnalysisPriorityMixin._analysis_source_priority(host))
        host._analysis_worker=None;host._analysis_priority_pending=lambda:True
        host.lib=self.lib;host._shutting_down=True
        AnalysisPriorityMixin._analysis_offer_source_turn(host,self.lib)
        self.assertIsNone(host._analysis_source_turn)

    def test_source_idle_wakes_only_an_existing_live_analysis_owner(self):
        from types import SimpleNamespace
        from desktop.analysis_priority import AnalysisPriorityMixin
        host=SimpleNamespace(_shutting_down=False,_state_maintenance=False,
            _analysis_queue=[('retained intention',)],_start_next_analysis=mock.Mock())
        AnalysisPriorityMixin._analysis_lane_released(host)
        host._start_next_analysis.assert_not_called()
        host._analysis_owner=SimpleNamespace(stopping=True)
        AnalysisPriorityMixin._analysis_lane_released(host)
        host._start_next_analysis.assert_not_called()
        host._analysis_owner.stopping=False
        AnalysisPriorityMixin._analysis_lane_released(host)
        host._start_next_analysis.assert_called_once()
        host._start_next_analysis.reset_mock();host._shutting_down=True
        AnalysisPriorityMixin._analysis_lane_released(host)
        host._start_next_analysis.assert_not_called()

    def test_cancelled_and_metadata_pending_waveforms_offer_source_without_retiring_intent(self):
        from types import SimpleNamespace
        import threading
        from desktop.analysis_priority import AnalysisPriorityMixin
        from soundbox.native_media import METADATA_PENDING
        for cancelled in (False,True):
            with self.subTest(cancelled=cancelled):
                stop=threading.Event()
                if cancelled:stop.set()
                worker=SimpleNamespace(stop=stop,result=RuntimeError(METADATA_PENDING),library=self.lib)
                host=SimpleNamespace(_shutting_down=False,_analysis_owner=SimpleNamespace(stopping=False),
                    _analysis_offer_source_turn=mock.Mock(),_schedule_next_analysis=mock.Mock(),
                    settings={analysis_jobs.KEY:[{'durable':'intention'}]})
                AnalysisPriorityMixin._analysis_waveform_retired(host,worker)
                host._analysis_offer_source_turn.assert_called_once_with(self.lib)
                host._schedule_next_analysis.assert_called_once_with(*(() if cancelled else (2000,)))
                self.assertEqual(host.settings[analysis_jobs.KEY],[{'durable':'intention'}])

    def test_failed_detector_yields_after_persisting_only_its_own_failure(self):
        from types import SimpleNamespace
        from desktop.analysis import AnalysisMixin,AnalysisWorker
        jobs=analysis_jobs.admit([],self.lib,[self.track],{})
        worker=AnalysisWorker(self.lib,[self.track],{},{});worker.job_id=jobs[0]['id']
        worker.result=ValueError('Detection fixture failed')
        host=SimpleNamespace(_shutting_down=False,_state_publication=False,
            _analysis_owner=SimpleNamespace(stopping=False),
            settings={analysis_jobs.KEY:jobs},_save_state=mock.Mock(return_value=True),
            _flash_status=mock.Mock(),_analysis_offer_source_turn=mock.Mock(),_schedule_next_analysis=mock.Mock())
        AnalysisMixin._analysis_retired(host,worker)
        saved=host.settings[analysis_jobs.KEY]
        self.assertEqual(saved[0]['id'],jobs[0]['id'])
        self.assertEqual(saved[0]['state'],'failed')
        self.assertEqual(saved[0]['error'],'Detection fixture failed')
        host._save_state.assert_called_once()
        host._analysis_offer_source_turn.assert_called_once_with(self.lib)

    def test_alternating_analysis_and_idle_turns_include_local_admission(self):
        from desktop.analysis_priority import AnalysisPriorityMixin
        from desktop.tag_controller import TagEditController
        from types import SimpleNamespace
        from PySide6.QtWidgets import QFrame

        host = QFrame()
        self.addCleanup(host.deleteLater)
        host.lib = self.lib
        host._shutting_down = host._state_maintenance = False
        tags = host.tag_controller = TagEditController(self.root/'alternating', host, store_factory=lambda _: None)
        self.addCleanup(tags.shutdown)
        turns = []
        token = object()
        def offer(kind):
            if tags.reserve_state_commit(token):
                turns.append(kind)
        host.playlist_controller = SimpleNamespace(pending=True, pump=lambda: offer('playlist'))
        host.native_analysis_controller = SimpleNamespace(pending=True, pump=lambda: offer('analysis'))
        admission = SimpleNamespace(pending=True, pump=lambda: offer('local'))
        host.metadata_controller = SimpleNamespace(pending=False, admission=admission)
        for index in range(60):
            if index % 2:
                AnalysisPriorityMixin._offer_idle_library_turn(host)
            else:
                AnalysisPriorityMixin._analysis_offer_source_turn(host, host.lib)
            self.assertTrue(tags.release_state_commit(token))
        self.assertEqual(turns, ['playlist', 'analysis', 'local'] * 20)

    def test_ordinary_turn_respects_withdrawn_and_suspended_source_wakeups(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QFrame
        from desktop.analysis_priority import AnalysisPriorityMixin
        from desktop.tag_controller import TagEditController

        host = QFrame()
        self.addCleanup(host.deleteLater)
        host.lib = self.lib
        host._shutting_down = host._state_maintenance = False
        tags = host.tag_controller = TagEditController(self.root/'paused', host, store_factory=lambda _: None)
        self.addCleanup(tags.shutdown)
        calls = []
        timer = QTimer(host)
        host.metadata_controller = SimpleNamespace(
            pending=[True], timer=timer, pump=lambda: calls.append('metadata'))
        host.playlist_controller = SimpleNamespace(pending=[True], pump=lambda: calls.append('playlist'))
        AnalysisPriorityMixin._offer_idle_library_turn(host)
        timer.start(0)
        timer.blockSignals(True)
        AnalysisPriorityMixin._offer_idle_library_turn(host)
        timer.blockSignals(False)
        AnalysisPriorityMixin._offer_idle_library_turn(host)
        self.assertEqual(calls, ['playlist', 'playlist', 'playlist', 'metadata'])

    def test_idle_turn_recognizes_queued_delivery_without_a_retry_timer(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QFrame
        from desktop.analysis_priority import AnalysisPriorityMixin
        from desktop.tag_controller import TagEditController
        from desktop.task_owner import DeferredCall

        host = QFrame()
        self.addCleanup(host.deleteLater)
        host.lib = self.lib
        host._shutting_down = host._state_maintenance = False
        tags = host.tag_controller = TagEditController(self.root/'deferred', host, store_factory=lambda _: None)
        self.addCleanup(tags.shutdown)
        calls = []
        tokens = []
        for name in ('playlist', 'shared_import', 'native_analysis'):
            def pump(kind=name):
                token = object()
                if tags.reserve_state_commit(token):
                    tokens.append(token)
                    calls.append(kind)
            wake = DeferredCall(pump, host)
            timer = QTimer(host)
            setattr(host, name + '_controller', SimpleNamespace(
                pending=[True], pump=pump, timer=timer, _pump_wakeup=wake))
            wake.schedule()
            self.addCleanup(wake.stop)
        host.shared_import_controller.timer.blockSignals(True)
        for expected in ('playlist', 'native_analysis', 'playlist', 'shared_import'):
            AnalysisPriorityMixin._offer_idle_library_turn(host)
            self.assertTrue(tokens)
            self.assertEqual(calls[-1], expected)
            self.assertTrue(tags.release_state_commit(tokens.pop()))
            if len(calls) == 3:
                host.shared_import_controller.timer.blockSignals(False)
        for name in ('playlist', 'shared_import', 'native_analysis'):
            getattr(host, name + '_controller')._pump_wakeup.stop()
        AnalysisPriorityMixin._offer_idle_library_turn(host)
        self.assertEqual(len(calls), 4)
        # Delivery must recheck the lane already claimed by the direct offer.
        host.playlist_controller._pump_wakeup = DeferredCall(host.playlist_controller.pump, host)
        host.playlist_controller._pump_wakeup.schedule()
        AnalysisPriorityMixin._offer_idle_library_turn(host)
        self.app.processEvents()
        self.assertFalse(host.playlist_controller._pump_wakeup.pending)
        self.assertEqual(calls[4:], ['playlist'])
        self.assertTrue(tags.release_state_commit(tokens.pop()))

    def test_queued_removal_review_has_a_turn_before_delete_approval(self):
        from uuid import uuid4
        from PySide6.QtWidgets import QFrame
        from desktop.analysis_priority import AnalysisPriorityMixin
        from desktop.removal import RemovalController, REVIEW
        from desktop.tag_controller import TagEditController

        host = QFrame()
        self.addCleanup(host.deleteLater)
        host.lib = self.lib
        host._shutting_down = host._state_maintenance = False
        host._refresh_worker = None
        host._device_operation_owned = lambda: False
        review = dict(id=str(uuid4()), source=str(self.lib.source), library_id='fixture',
                      ids=[self.track.track_id], error='')
        host.lib.source_library_id = 'fixture'
        host.settings = {REVIEW: [review]}
        tags = host.tag_controller = TagEditController(self.root/'review', host, store_factory=lambda _: None)
        tags.verified = True
        self.addCleanup(tags.shutdown)
        controller = host.removal_controller = RemovalController(host)
        controller.refresh_feedback = mock.Mock()
        controller._prepare_review = mock.Mock()
        controller.schedule()
        self.assertTrue(tags.foreground_waiting)
        self.assertFalse(controller.pending_delete_ids)
        AnalysisPriorityMixin._offer_idle_library_turn(host)
        controller._prepare_review.assert_called_once_with(review)
        self.assertEqual(host.settings[REVIEW], [review])
        controller.timer.stop()

    def test_queued_idle_rotation_precedes_a_continuously_rescheduled_playlist(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QFrame
        from desktop.analysis_priority import AnalysisPriorityMixin
        from desktop.tag_controller import TagEditController
        from desktop.task_owner import DeferredCall

        class Host(AnalysisPriorityMixin, QFrame):
            pass

        host = Host()
        self.addCleanup(host.deleteLater)
        host.lib = self.lib
        host._shutting_down = host._state_maintenance = False
        tags = host.tag_controller = TagEditController(self.root/'queued', host, store_factory=lambda _: None)
        self.addCleanup(tags.shutdown)
        host._connect_library_turns()
        with mock.patch.object(host, '_offer_idle_library_turn') as offer:
            tags.changed.emit()
            self.app.processEvents()
            offer.assert_not_called()
        turns = []
        for name, kind in (('playlist', 'playlists'), ('shared_import', 'registration')):
            lane = SimpleNamespace(pending=list(range(12)), timer=QTimer(host))
            def pump(owner=lane, domain=kind):
                if not owner.pending or tags.source_job_owned:
                    return
                def completed(worker):
                    turns.append((domain, owner.pending.pop(0)))
                tags._run_source_job(domain, lambda: True, completed)
            lane.pump = pump
            lane._pump_wakeup = DeferredCall(pump, host)
            self.addCleanup(lane._pump_wakeup.stop)
            setattr(host, name + '_controller', lane)
            if name == 'playlist':
                tags.changed.connect(lane._pump_wakeup.schedule)
            tags.idle.connect(lane._pump_wakeup.schedule)
        token = object()
        tags.reserve_source_ack(token)
        tags.release_source_ack(token)
        end = time.monotonic() + 5
        while len(turns) < 24 and time.monotonic() < end:
            QTest.qWait(2)
        self.assertEqual(turns, [(kind, i) for i in range(12) for kind in ('playlists', 'registration')])
        self.assertFalse(tags.busy)

    def test_nested_analysis_offer_cannot_overwrite_ordinary_turn(self):
        from desktop.analysis_priority import AnalysisPriorityMixin
        from types import SimpleNamespace

        tags = SimpleNamespace(_analysis_fair_kind='metadata', checking=False, busy=False,
                               _start_next_cue=mock.Mock())
        host = SimpleNamespace(tag_controller=tags, lib=self.lib, _shutting_down=False,
                               _state_maintenance=False, _analysis_source_turn=None)
        AnalysisPriorityMixin._analysis_offer_source_turn(host, host.lib)
        tags._start_next_cue.assert_not_called()
        self.assertEqual(tags._analysis_fair_kind, 'metadata')
        self.assertIsNone(host._analysis_source_turn)

    def test_continuous_playlist_dispatch_leaves_turns_for_durable_tag_admission(self):
        from types import SimpleNamespace
        from desktop.analysis_priority import AnalysisPriorityMixin
        from tests.test_tag_async_state import TagAsyncState

        fixture = TagAsyncState()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        host, tags = fixture.w, fixture.tags
        pending = list(range(32))
        completed = []
        admitted = []
        published = []
        tags.saved.connect(lambda _: published.append(len(completed)))
        def observe():
            if tags.pending and not admitted:
                admitted.append(len(completed))
        tags.changed.connect(observe)
        def finish(worker):
            self.assertFalse(worker.error)
            completed.append(pending.pop(0))
        def pump():
            tags.run_playlist_job(lambda: True, finish)
        host.playlist_controller = SimpleNamespace(pending=pending, pump=pump)
        tags.idle.connect(lambda: AnalysisPriorityMixin._offer_idle_library_turn(host))
        tags.idle.emit()
        self.assertTrue(tags.busy)
        self.assertTrue(tags.request(['one'], '11', True))
        self.assertTrue(tags.tag_state_lane.pending)
        fixture.wait(lambda: not pending and bool(published))
        fixture.settled()
        self.assertEqual(completed, list(range(32)))
        self.assertEqual(admitted, [1])
        self.assertEqual(published, [1])
        self.assertEqual(len(fixture.writes), 1)
        self.assertEqual(fixture.source.tracks_by_id['one'].source_tag_ids, ['11'])

    def test_joined_release_resumes_rotation_after_worker_failure_and_exclusive_ack(self):
        from types import SimpleNamespace
        from desktop.analysis_priority import AnalysisPriorityMixin
        from desktop.tag_controller import TagEditController
        from PySide6.QtWidgets import QFrame
        host = QFrame()
        self.addCleanup(host.deleteLater)
        host.lib = self.lib
        host._shutting_down = host._state_maintenance = False
        tags = host.tag_controller = TagEditController(self.root/'joined', host, store_factory=lambda _: None)
        self.addCleanup(tags.shutdown)
        turns = []
        outcomes = []
        token = object()
        def controller(kind, submit):
            lane = SimpleNamespace(pending=list(range(12)))
            def pump():
                index = lane.pending[0]
                def work():
                    turns.append((kind, index))
                    if kind == 'playlists' and index == 3:
                        raise OSError('isolated rejection')
                    return index
                def finish(worker):
                    outcomes.append((kind, lane.pending.pop(0), bool(worker.error)))
                    if kind == 'metadata' and index == 5:
                        tags.reserve_source_ack(token)
                submit(work, finish)
            lane.pump = pump
            return lane
        host.playlist_controller = controller('playlists', tags.run_playlist_job)
        host.metadata_controller = controller('metadata', lambda fn, done: tags._run_source_job('metadata', fn, done))
        host.native_analysis_controller = controller('analysis', tags.run_analysis_job)
        tags.idle.connect(lambda: AnalysisPriorityMixin._offer_idle_library_turn(host))
        tags.idle.emit()
        def wait_until(predicate):
            end = time.monotonic() + 5
            while not predicate() and time.monotonic() < end:
                QTest.qWait(2)
            self.assertTrue(predicate())
        wait_until(lambda: tags.source_ack_pending)
        self.assertFalse(tags.busy)
        tags.idle.emit()
        self.assertFalse(tags.busy)
        self.assertEqual(len(turns), 17)
        tags.release_source_ack(token)
        wait_until(lambda: len(outcomes) == 36)
        expected = [(kind, i) for i in range(12) for kind in ('playlists', 'metadata', 'analysis')]
        self.assertEqual(turns, expected)
        self.assertEqual(outcomes, [(kind, i, (kind, i) == ('playlists', 3)) for kind, i in expected])
        self.assertFalse(tags.busy)

    def _prep_scheduler(self, tracks):
        from types import SimpleNamespace
        from desktop.prep_controller import PrepEditController

        class Owner(SimpleNamespace):
            pump = PrepEditController.pump
            _prep_candidates = PrepEditController._prep_candidates
            _queue_valid = PrepEditController._queue_valid
            _refresh_priority = PrepEditController._refresh_priority
            _parked = PrepEditController._parked
            _permission_refused_before_apply = PrepEditController._permission_refused_before_apply

            def _source_job_owner(self, job):
                self.selected = job['id']

            def submit(self, work, completed):
                if self.tags.source_ack_pending:
                    return False
                self.launches.append(self.selected)
                return True

        track = SimpleNamespace(imported=False, source_analysis_path='fixture')
        lib = SimpleNamespace(tracks_by_id=dict.fromkeys(tracks, track), source_kind='rekordbox-db')
        tags = SimpleNamespace(prep_priority=False, busy=False, checking=False, grid_waiting=False,
                               verified=True, source_ack_pending=False)
        w = SimpleNamespace(_shutting_down=False, _state_maintenance=False, _refresh_worker=None,
                            lib=lib, grid_controller=SimpleNamespace(_requires_authority=False))
        jobs = [dict(track_id=k, id=k, source='fixture', library_id='library', error='', version=2, native_ready=False, prepared=None,
                     operations=[dict(id=f'{k}{i}', kind='grid', operation='double') for i in range(64)])
                for k in tracks]
        owner = Owner(window=w, tags=tags, pending=jobs, errors={}, state_lane=SimpleNamespace(pending=False),
                      closing=False, quit_requested=False, busy=False, _owned_queue_capture=lambda: True,
                      _parked_endpoints={}, _unapplied_preparations={}, retry=lambda **kwargs: False,
                      _endpoint_bound=lambda job: True, _source_job_current=lambda source: True,
                      _job_needs_source_attention=lambda job: False, _native_owner_not_before=0,
                      timer=SimpleNamespace(start=lambda *_: None), _job_matches=lambda *_: True,
                      _status=lambda *_: None, launches=[])
        tags.run_prep_job = owner.submit
        return owner

    def test_only_unprepared_tracks_rotate_while_session_proofs_are_current(self):
        from copy import deepcopy
        from types import SimpleNamespace

        owner = self._prep_scheduler('APBR')
        _, parked, _, refused = owner.pending
        parked.update(prepared={'id': 'P0'}, error='Unverified grid/audio end bounds')
        refused['prepared'] = {'id': 'R0'}
        owner._parked_endpoints['P'] = (SimpleNamespace(job_id='P'), deepcopy(parked['prepared']))
        owner._unapplied_preparations['R'] = (SimpleNamespace(job_id='R'), deepcopy(refused['prepared']), True)
        owner.errors['R'] = 'Permission refused'
        before = deepcopy(owner.pending)
        with mock.patch('desktop.tag_controller.device_blocks_library_work', return_value=False):
            for _ in range(4):
                owner.pump()
                self.assertTrue(owner.tags.prep_priority)
                owner.busy = False
            self.assertEqual(owner.launches, ['A', 'B', 'A', 'B'])
            # Without the proof the refused job may own a native result.
            owner._unapplied_preparations.clear()
            owner.pump()
            self.assertEqual(owner.launches, ['A', 'B', 'A', 'B'])
            owner.errors.clear()
            # The next ordinary turn would be A. Recovery must take R first.
            owner._last_offered_job = 'R'
            self.assertEqual([job['id'] for job in owner._prep_candidates()], ['A', 'B'])
            owner.pump()
            self.assertEqual(owner.launches, ['A', 'B', 'A', 'B', 'R'])
        self.assertEqual(owner.pending, before)

    def test_refused_pump_before_each_launch_cannot_consume_another_tracks_turn(self):
        owner = self._prep_scheduler('AB')
        tags = owner.tags
        jobs = owner.pending
        with mock.patch('desktop.tag_controller.device_blocks_library_work', return_value=False):
            for field in ('busy', 'checking', 'source_ack_pending'):
                for _ in range(32):
                    count = len(owner.launches)
                    setattr(tags, field, True)
                    owner.pump()
                    self.assertEqual(len(owner.launches), count)
                    setattr(tags, field, False)
                    owner.pump()
                    self.assertEqual(len(owner.launches), count + 1)
                    next(job for job in jobs if job['id'] == owner.launches[-1])['operations'].pop(0)
                    owner.busy = False
                self.assertEqual(owner.launches[-32:], ['A', 'B'] * 16)

    def test_prep_tracks_rotate_without_mutating_or_skipping_a_retained_head(self):
        from types import SimpleNamespace
        from desktop.prep_controller import PrepEditController
        jobs = [dict(id=i, track_id=str(i), prepared=None, error='', operations=[1, 2]) for i in range(5)]
        jobs[2]['error'] = 'retained'
        owner = SimpleNamespace(pending=jobs, errors={}, _job_needs_source_attention=lambda job: job['id'] == 3)
        turns = []
        for _ in range(120):
            selected = next(PrepEditController._prep_candidates(owner))
            owner._last_offered_job = selected['id']
            turns.append(selected['id'])
        self.assertEqual(turns, [0, 1, 4] * 40)
        self.assertEqual([job['id'] for job in jobs], list(range(5)))
        self.assertTrue(all(job['operations'] == [1, 2] for job in jobs))
        self.assertEqual(jobs[2]['error'], 'retained')

    def test_idle_round_robin_without_analysis_keeps_progress_across_refusals(self):
        from types import SimpleNamespace
        from desktop.analysis_priority import AnalysisPriorityMixin
        from desktop.tag_controller import TagEditController
        from PySide6.QtWidgets import QFrame
        host = QFrame()
        self.addCleanup(host.deleteLater)
        host.lib = self.lib
        host._shutting_down = host._state_maintenance = False
        tags = host.tag_controller = TagEditController(self.root/'ordinary', host, store_factory=lambda _: None)
        self.addCleanup(tags.shutdown)
        seen = []
        def offer(kind):
            if tags.source_job_owned:
                return
            tags._run_source_job(kind, lambda: seen.append(kind), lambda _: None)
        for name, kind in (('playlist_controller', 'playlists'), ('metadata_controller', 'metadata'),
                           ('shared_import_controller', 'registration'), ('native_analysis_controller', 'analysis'),
                           ('tag_definition_controller', 'tag-definitions')):
            setattr(host, name, SimpleNamespace(pending=[True], pump=lambda k=kind: offer(k)))
        host.prep_controller = SimpleNamespace(pending=[True], pump=lambda: None)
        for index in range(50):
            AnalysisPriorityMixin._offer_idle_library_turn(host)
            self.assertTrue(tags.busy)
            AnalysisPriorityMixin._offer_idle_library_turn(host)
            end = time.monotonic() + 3
            while tags.busy and time.monotonic() < end:
                QTest.qWait(2)
            self.assertFalse(tags.busy)
            self.assertEqual(len(seen), index + 1)
        self.assertEqual(seen, ['playlists', 'tag-definitions', 'metadata', 'registration', 'analysis'] * 10)

    def test_rotating_source_turns_do_not_starve_eligible_domains_behind_continuous_cues(self):
        from types import MethodType,SimpleNamespace
        from PySide6.QtWidgets import QFrame
        from desktop.analysis_priority import AnalysisPriorityMixin
        from desktop.tag_controller import TagEditController
        host=QFrame();self.addCleanup(host.deleteLater)
        host.lib=self.lib;host._shutting_down=False;host._state_maintenance=False;host._analysis_worker=None
        host._analysis_priority_pending=lambda:True
        host._analysis_source_priority=MethodType(AnalysisPriorityMixin._analysis_source_priority,host)
        host._analysis_source_admitted=MethodType(AnalysisPriorityMixin._analysis_source_admitted,host)
        tags=host.tag_controller=TagEditController(self.root/'contention-state',host,store_factory=lambda _:None)
        self.addCleanup(tags.shutdown)
        tags.analysis_priority=host._analysis_priority_pending
        tags.analysis_admission=host._analysis_source_priority;tags.source_admitted=host._analysis_source_admitted
        # A sustained logical cue backlog continues to fence ordinary observers.
        # Only the selected source opportunity may admit an unrelated task.
        tags._cue_queue=[SimpleNamespace(page='hot')]
        self.addCleanup(lambda:tags._cue_queue.clear())
        seen=[]
        def pump(kind,admit):
            if host._analysis_source_priority() or tags.source_job_owned:return
            admit(lambda:seen.append(kind),lambda _worker:None)
        cue=lambda: pump('cues',lambda work,done:tags._run_source_job('cues',work,done))
        tags._start_next_cue=cue
        methods=(('grid_controller','grid',tags.run_grid_job,'_drain'),
                 ('prep_controller','prep',tags.run_prep_job,'pump'),
                 ('playlist_controller','playlists',tags.run_playlist_job,'pump'),
                 ('tag_definition_controller','tag-definitions',lambda work,done:tags._run_source_job('tag-definitions',work,done),'pump'),
                 ('metadata_controller','metadata',lambda work,done:tags._run_source_job('metadata',work,done),'pump'),
                 ('shared_import_controller','registration',tags.run_registration_job,'pump'),
                 ('native_analysis_controller','analysis',tags.run_analysis_job,'pump'),
                 ('removal_controller','removal',tags.run_removal_job,'pump'),
                 ('media_controller','media',tags.run_media_job,'pump'))  # Retired media pump must never run.
        for name,kind,admit,method in methods:
            setattr(host,name,SimpleNamespace(**{method:lambda k=kind,a=admit:pump(k,a)}))
        expected=['cues','grid','prep','playlists','tag-definitions','metadata','registration','analysis','removal']*2
        for count in range(len(expected)):
            AnalysisPriorityMixin._analysis_offer_source_turn(host,host.lib)
            end=time.monotonic()+3
            while tags.busy and time.monotonic()<end:QTest.qWait(5)
            self.assertFalse(tags.busy);self.assertTrue(tags.owned)
            self.assertEqual(len(seen),count+1)
        self.assertEqual(seen,expected)

    def test_fair_source_turn_preserves_prepared_reservation_and_physical_ownership(self):
        from types import MethodType
        from PySide6.QtWidgets import QFrame
        from desktop.analysis_priority import AnalysisPriorityMixin
        from desktop.tag_controller import TagEditController
        host=QFrame();self.addCleanup(host.deleteLater)
        host.lib=self.lib;host._shutting_down=False;host._state_maintenance=False;host._analysis_worker=None
        host._analysis_priority_pending=lambda:True
        host._analysis_source_priority=MethodType(AnalysisPriorityMixin._analysis_source_priority,host)
        tags=host.tag_controller=TagEditController(self.root/'reserved-state',host,store_factory=lambda _:None)
        self.addCleanup(tags.shutdown)
        tags.analysis_priority=host._analysis_priority_pending;tags.analysis_admission=host._analysis_source_priority
        host._analysis_source_turn=(str(self.lib.source),self.lib.source_library_id)
        tags._analysis_fair_kind='playlists';tags.prep_priority=True
        self.assertFalse(tags.run_playlist_job(lambda:None,lambda _worker:None))
        tags.prep_priority=False;tags.busy=True
        self.assertTrue(tags.source_job_owned)
        self.assertFalse(tags.run_playlist_job(lambda:None,lambda _worker:None))
        tags.busy=False;tags.admission_paused=True
        self.assertTrue(tags.source_job_owned)
        self.assertFalse(tags.run_playlist_job(lambda:None,lambda _worker:None))
        tags.admission_paused=False

    def test_offered_source_turn_cannot_start_a_real_cue_head_while_admission_is_paused(self):
        from types import MethodType
        from PySide6.QtWidgets import QFrame
        from desktop.analysis_priority import AnalysisPriorityMixin
        from desktop.cue_session import CueIntent
        from desktop.tag_controller import TagEditController
        host=QFrame();self.addCleanup(host.deleteLater)
        host.lib=self.lib;host._shutting_down=False;host._state_maintenance=False;host._analysis_worker=None
        host._analysis_priority_pending=lambda:True
        host._analysis_source_priority=MethodType(AnalysisPriorityMixin._analysis_source_priority,host)
        tags=host.tag_controller=TagEditController(self.root/'paused-state',host,store_factory=lambda _:None)
        self.addCleanup(tags.shutdown)
        tags.lib=self.lib;tags.analysis_priority=host._analysis_priority_pending
        tags.analysis_admission=host._analysis_source_priority;tags.admission_paused=True
        intent=CueIntent(self.track.track_id,self.track.source_uuid,str(self.audio),'hot',0,'add',200,'fixture-key')
        tags._cue_queue=[intent]
        self.addCleanup(lambda:tags._cue_queue.clear())
        AnalysisPriorityMixin._analysis_offer_source_turn(host,self.lib)
        self.app.processEvents()
        self.assertFalse(tags.busy);self.assertEqual(tags.owner.pending,0)
        self.assertEqual(tags._cue_queue,[intent])
        self.assertIsNone(host._analysis_source_turn)

    def test_prepared_reservation_suppresses_fair_cue_and_actual_grid_dispatch(self):
        from copy import deepcopy
        from types import MethodType
        from PySide6.QtWidgets import QFrame
        from desktop.analysis_priority import AnalysisPriorityMixin
        from desktop.cue_session import CueIntent
        from desktop.grid_controller import GridEditController,_Group
        from desktop.tag_controller import TagEditController
        host=QFrame();self.addCleanup(host.deleteLater)
        host.lib=self.lib;host._shutting_down=False;host._state_maintenance=False;host._analysis_worker=None
        host._analysis_priority_pending=lambda:True
        host._analysis_source_priority=MethodType(AnalysisPriorityMixin._analysis_source_priority,host)
        tags=host.tag_controller=TagEditController(self.root/'prep-reserved-state',host,store_factory=lambda _:None)
        self.addCleanup(tags.shutdown)
        tags.lib=self.lib;tags.analysis_priority=host._analysis_priority_pending
        tags.analysis_admission=host._analysis_source_priority
        cue=CueIntent(self.track.track_id,self.track.source_uuid,str(self.audio),'hot',0,'add',200,'fixture-key')
        tags._cue_queue=[cue]
        self.addCleanup(lambda:tags._cue_queue.clear())
        grid=host.grid_controller=GridEditController(tags,host,store_factory=lambda _lib,_track:None)
        group=_Group(self.track.track_id,self.track.source_uuid,str(self.audio),'nudge',1)
        grid._queue=[group];grid._set_owned()
        pending=deepcopy(grid._queue);tags.prep_priority=True
        host._analysis_source_turn=(str(self.lib.source),self.lib.source_library_id)
        host._analysis_source_cursor=6
        with mock.patch.object(tags,'_start_next_cue',wraps=tags._start_next_cue) as cue_start, \
                mock.patch.object(grid,'_drain',wraps=grid._drain) as grid_drain:
            AnalysisPriorityMixin._analysis_offer_source_turn(host,self.lib)
            self.app.processEvents()
            cue_start.assert_not_called();grid_drain.assert_not_called()
        # The cue entrypoint independently respects the reservation as well.
        tags._start_next_cue()
        self.assertFalse(tags.busy);self.assertEqual(tags.owner.pending,0)
        self.assertEqual(tags._cue_queue,[cue]);self.assertEqual(grid._queue,pending)
        self.assertIsNone(grid._probe_wanted);self.assertIsNone(grid._active)
        self.assertIsNone(host._analysis_source_turn)
        self.assertEqual(host._analysis_source_cursor,6)
        self.assertTrue(host._analysis_source_priority())

    def test_prerequisite_conversion_blocks_waveform_until_durable_media_checkpoint(self):
        from types import SimpleNamespace
        from desktop.analysis_priority import AnalysisPriorityMixin
        pending = dict(source='synthetic', library_id='', tracks=[dict(id=self.track.track_id)], request=None)
        host = SimpleNamespace(lib=self.lib, settings={'shared_import_jobs': [pending]},
            shared_import_controller=SimpleNamespace(schedule=mock.Mock()), _analysis_worker=None,
            _analysis_source_busy=lambda: False)
        job = dict(id='job', waveform_sha256='a'*64)
        self.assertFalse(AnalysisPriorityMixin._analysis_prerequisite_ready(host, self.track, job))
        host.shared_import_controller.schedule.assert_called_once()
        pending['media_ready'] = True
        self.assertTrue(AnalysisPriorityMixin._analysis_prerequisite_ready(host, self.track, job))

    def test_failed_compatibility_prerequisite_retires_only_detection_priority(self):
        from types import SimpleNamespace
        from desktop.analysis_priority import AnalysisPriorityMixin
        queued = analysis_jobs.admit([], self.lib, [self.track], {})
        pending = dict(source='synthetic', library_id='', tracks=[dict(id=self.track.track_id)],
                       request=None, error='Unsupported audio')
        host = SimpleNamespace(lib=self.lib,
            settings={'shared_import_jobs': [pending], analysis_jobs.KEY: queued},
            shared_import_controller=SimpleNamespace(schedule=mock.Mock()),
            _analysis_worker=None, _analysis_source_busy=lambda: False, _save_state=mock.Mock(return_value=True))
        self.assertFalse(AnalysisPriorityMixin._analysis_prerequisite_ready(host, self.track, queued[0]))
        self.assertEqual(host.settings[analysis_jobs.KEY][0]['state'], 'failed')
        self.assertEqual(host.settings['shared_import_jobs'], [pending])
        self.assertEqual(host.settings[analysis_jobs.KEY][0]['path'], str(self.audio))

    def test_repeated_metadata_changes_during_cache_encoding_stay_pending_without_redecoding(self):
        from soundbox.native_media import METADATA_PENDING
        original = track_analysis.store
        modes = iter((0o640, 0o600))
        def metadata(*args, **kwargs):
            os.chmod(self.audio, next(modes))
            return original(*args, **kwargs)
        worker = AnalysisWaveformWorker(self.lib, self.track, {'id': 'wave'}, self.cache, lambda _tid: None)
        with mock.patch.object(track_analysis, 'store', side_effect=metadata), \
                mock.patch.object(track_analysis, 'analyze_soundfile', wraps=track_analysis.analyze_soundfile) as decode:
            worker.run()
        self.assertEqual(str(worker.result), METADATA_PENDING)
        self.assertEqual(decode.call_count, 1)

    def test_waveform_only_intent_finishes_without_starting_either_detector(self):
        from desktop.app import MainWindow
        with mock.patch('soundbox.rekordbox_db.db_available', return_value=False), \
                mock.patch.object(MainWindow, '_refresh_devices'):
            win = MainWindow(isolated_dir=self.root / 'wave-only-state')
        self.addCleanup(lambda: (win.shutdown(), win.close(), win.deleteLater(), self.app.processEvents()))
        win.lib = self.lib; win.tag_controller.configure(win.lib, False)
        win.grid_controller.configure(); win._view_key = 'sb:Collection'
        win.settings[analysis_jobs.KEY] = analysis_jobs.admit([], self.lib, [self.track], dict(bpm=False, key=False))
        with mock.patch.object(analysis, 'analyze', side_effect=AssertionError('Wave-only must not run detectors')):
            win._resume_analysis_jobs()
            end = time.monotonic() + 10
            while win.settings.get(analysis_jobs.KEY) and time.monotonic() < end:QTest.qWait(5)
        self.assertEqual(win.settings[analysis_jobs.KEY], [])
        self.assertTrue(track_analysis.is_ready(win._track_analysis_dir, self.track.track_id, self.audio))


if __name__ == '__main__':unittest.main()

"""Actual window import/analysis flow, with controlled detector completion."""
from copy import deepcopy
from dataclasses import replace
import hashlib
from pathlib import Path
import tempfile
import threading
import time
import wave
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QObject, QEvent, QMimeData, QPointF, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDropEvent, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox, QTreeWidgetItem

from soundbox import analysis, analysis_jobs, imports, local_cues, local_grid, shared_imports
from soundbox.library import Library, Track, Playlist
from soundbox.source_verification import SourceVerificationCache
from soundbox.state_repository import StateRepository


class ImportAnalysisFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from desktop.app import MainWindow
        self.area = tempfile.TemporaryDirectory(); self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name).resolve()
        with mock.patch('soundbox.rekordbox_db.db_available', return_value=False), \
                mock.patch.object(MainWindow, '_refresh_devices'):
            self.win = MainWindow(isolated_dir=self.root / 'state')
        self.win.lib = Library({}, [], 'synthetic')
        self.win.tag_controller.configure(self.win.lib, False)
        self.win.grid_controller.configure()
        self.win._view_key = 'sb:Collection'
        self.app.processEvents()
        # No artwork/codec preparation belongs to this detector/UI fixture.
        for name in ('_maybe_fill_waveforms', '_maybe_autostart_art_fill', '_maybe_prepare_stock_artwork'):
            patcher = mock.patch.object(self.win, name)
            patcher.start(); self.addCleanup(patcher.stop)
        gate=mock.patch.object(MainWindow,'_analysis_prerequisite_ready',return_value=True,create=True)
        gate.start();self.addCleanup(gate.stop)
        self.win._waveform_rechecks_enabled = False
        self.win._waveform_recheck_timer.stop()
        self.addCleanup(self.cleanup_window)

    def cleanup_window(self):
        self.win.shutdown(); self.win.close(); self.win.deleteLater(); self.app.processEvents()

    def wait(self, predicate, *, timeout=5):
        end = time.monotonic() + timeout
        while not predicate() and time.monotonic() < end:
            QTest.qWait(5)
        self.assertTrue(predicate())

    def track(self, name):
        path = self.root / (name + '.wav'); path.write_bytes(b'captured fixture ' + name.encode())
        track = Track('sb-' + name, name, '', path.as_uri(), imported=True)
        self.win.lib.tracks_by_id[track.track_id] = track
        return track

    def result(self, track, bpm=120):
        return dict(engine=analysis.ENGINE, path=str(track.path), epoch=analysis.identity(track.path.stat()),
            size=track.path.stat().st_size, sha256=hashlib.sha256(track.path.read_bytes()).hexdigest(),
            duration=10, bpm=bpm, key='8A', first_cue=None,
            beats=[[(i % 4) + 1, i * 500, bpm] for i in range(21)])

    def load(self, track, record):
        pb = self.win.player_bar
        pb._track_id = track.track_id; pb._src_path = str(track.path)
        pb._pending_autoplay = False; pb._native_error = ''; pb._dur = 10000
        pb.cue_panel._loaded = True
        pb._analysis_parts = analysis.playback_data({}, record, track.path)
        return pb

    def completed_analysis(self, track, record):
        prefs=analysis.options(dict(bpm=True,key=False,first_cue=False))
        self.win.settings[analysis_jobs.KEY]=analysis_jobs.admit([],self.win.lib,[track],prefs)
        self.assertTrue(self.win._save_state())
        with mock.patch.object(self.win,'_start_next_analysis'):
            self.win._resume_analysis_jobs()
        job=self.win.settings[analysis_jobs.KEY][0]
        self.win._analysis_queue=[entry for entry in self.win._analysis_queue if entry[3]!=job['id']]
        worker=SimpleNamespace(library=self.win.lib,tracks=[track],preferences=prefs,
            result={analysis.result_key(track.path):record},job_id=job['id'],stop=threading.Event())
        self.win._analysis_worker=worker
        return worker

    def waveform_projection(self, track, bpm=140):
        from desktop.workers import WaveformFillWorker
        worker = WaveformFillWorker(self.win.lib, self.win._track_analysis_dir)
        self.win._wf_fill_worker = worker
        self.addCleanup(lambda: setattr(self.win, '_wf_fill_worker', None))
        self.addCleanup(worker.deleteLater)
        value = dict(track_id=track.track_id, path=str(track.path), track_size=track.size,
            source=str(self.win.lib.source), source_kind=self.win.lib.source_kind,
            library_id=self.win.lib.source_library_id, native_id=track.native_id,
            uuid=track.source_uuid, bpm=bpm, provenance='soundbox-zero-anchor',
            size=track.path.stat().st_size, epoch=analysis.identity(track.path.stat()))
        return worker, value

    def test_unchanged_tempo_result_does_not_traverse_prepared_playlist(self):
        from soundbox.browser_views import ViewProjection

        class Rows(list):
            visits = 0

            def __iter__(self):
                for row in super().__iter__():
                    self.visits += 1
                    yield row

        track = self.track('prepared')
        worker, value = self.waveform_projection(track, bpm=None)
        for included in (True, False):
            with self.subTest(included=included):
                rows = Rows([{'id': 'other'}])
                if included:
                    rows.append(self.win._row_for(track))
                self.win.model.set_projection(ViewProjection(rows))
                rows.visits = 0
                self.win._on_waveform_bpm_ready(worker, value)
                self.assertEqual(rows.visits, 0)

    def test_background_waveform_estimate_fills_key_only_row_without_loading_or_saving(self):
        track = self.track('inconclusive')
        record = {**self.result(track), 'bpm': None, 'beats': [], 'confidence': .18}
        self.win.settings['analysis_results'] = {analysis.result_key(track.path): record}
        self.win.model.set_rows([self.win._row_for(track)])
        before = deepcopy(self.win.settings)
        worker, value = self.waveform_projection(track)
        with mock.patch.object(self.win.player_bar, 'play_track') as load, \
                mock.patch.object(self.win, '_save_state') as save, \
                mock.patch.object(Path, 'stat', side_effect=AssertionError('GUI must not stat audio')):
            self.win._on_waveform_bpm_ready(worker, value)
        self.assertEqual(self.win.model._rows[0]['bpm'], '140.00')
        self.assertEqual(self.win.model._rows[0]['key'], '8A')
        self.assertTrue(self.win.model._rows[0]['bpm_estimated'])
        self.assertEqual(self.win._row_for(track)['bpm'], '140.00')
        self.assertEqual(self.win.settings, before)
        load.assert_not_called(); save.assert_not_called()
        # A later stale/missing cache removes the disposable estimate.
        self.win._on_waveform_bpm_ready(worker, {**value, 'bpm': None})
        self.assertFalse(self.win.model._rows[0]['bpm'])

        self.assertFalse(self.win.model._rows[0]['bpm_estimated'])

    def test_waveform_estimate_rejects_old_worker_binding_and_invalid_tempos(self):
        track = self.track('estimate-identity')
        self.win.model.set_rows([self.win._row_for(track)])
        worker, value = self.waveform_projection(track)
        for field, changed in (('path', '/different.wav'), ('track_size', 999),
                               ('uuid', 'different'), ('source', 'different'),
                               ('bpm', float('nan')), ('bpm', -1),
                               ('size', 999), ('epoch', None),
                               ('provenance', 'rekordbox')):
            with self.subTest(field=field, changed=changed):
                self.win._on_waveform_bpm_ready(worker, {**value, field: changed})
                self.assertFalse(self.win.model._rows[0]['bpm'])
        worker.lib = Library({}, [], 'different')
        self.win._on_waveform_bpm_ready(worker, value)
        self.assertFalse(self.win.model._rows[0]['bpm'])

    def test_loaded_waveform_fallback_retains_estimate_marker_and_a_miss_clears_it(self):
        track = self.track('loaded-estimate')
        record = {**self.result(track), 'bpm': None, 'beats': []}
        self.win.settings['analysis_results'] = {analysis.result_key(track.path): record}
        self.win.model.set_rows([self.win._row_for(track)])
        worker, value = self.waveform_projection(track)
        self.win._on_waveform_bpm_ready(worker, value)
        pb = self.load(track, record)
        pb._analysis_parts = dict(beats=[[1, 0, 140], [2, 429, 140]],
                                  provenance=dict(grid='soundbox-zero-anchor'))
        with mock.patch.object(pb, 'refresh_live_grid'), mock.patch.object(pb, 'refresh_live_cues'):
            self.win.prep_controller.refresh(track.track_id)
        self.assertTrue(self.win.model._rows[0]['bpm_estimated'])
        # Repair an old deck-only projection even if the stored value is unchanged.
        self.win.model.update_bpm(track.track_id, '140.00')
        self.assertFalse(self.win.model._rows[0]['bpm_estimated'])
        self.win._on_waveform_bpm_ready(worker, value)
        self.assertTrue(self.win.model._rows[0]['bpm_estimated'])
        self.win._on_waveform_bpm_ready(worker, {**value, 'bpm': None})
        self.assertFalse(self.win.model._rows[0]['bpm'])

        # A native BPM is not labelled an estimate even if its cache has a fallback.
        track.bpm = '140.00'
        with mock.patch.object(pb, 'refresh_live_grid'), mock.patch.object(pb, 'refresh_live_cues'):
            self.win.prep_controller.refresh(track.track_id)
        self.assertFalse(self.win.model._rows[0]['bpm_estimated'])

    def test_native_detector_and_manual_bpm_take_priority_over_waveform_estimate(self):
        track = self.track('estimate-priority')
        worker, value = self.waveform_projection(track)
        self.win._on_waveform_bpm_ready(worker, value)
        for native_bpm, record in (('155', None), ('', self.result(track, 120)),
                ('', {**self.result(track, 120), 'bpm': None, 'beats': [],
                    'grid_draft': dict(origin='manual', revision=1,
                        base_sha256=self.result(track)['sha256'],
                        bpm=130, beats=[[1, 0, 130], [2, 462, 130]])})):
            with self.subTest(native=native_bpm, record=bool(record)):
                current = replace(track, bpm=native_bpm)
                self.win.lib.tracks_by_id[track.track_id] = current
                self.win.settings['analysis_results'] = {analysis.result_key(track.path): record} if record else {}
                self.win._invalidate_rows([track.track_id])
                row = self.win._row_for(current)
                self.assertEqual(row['bpm'], {'155': '155'}.get(native_bpm,
                    '130.00' if record and record.get('grid_draft') else '120.00'))
                self.assertFalse(row['bpm_estimated'])
        # A refreshed Library must rebuild disposable estimates off-thread.
        self.win.lib = Library({track.track_id: track}, [], 'synthetic')
        self.win.settings['analysis_results'] = {}
        self.win._invalidate_rows()
        self.assertFalse(self.win._row_for(track)['bpm'])

    def test_waveform_estimate_updates_sorted_filtered_rows_and_preserves_selection(self):
        from PySide6.QtCore import QItemSelectionModel
        from desktop.model import COLUMNS
        first, second = self.track('estimate-first'), self.track('estimate-second')
        second.bpm = '150'
        self.win.model.set_rows([self.win._row_for(t) for t in (first, second)])
        self.win.model.sort(next(i for i, col in enumerate(COLUMNS) if col[0] == 'bpm'), Qt.DescendingOrder)
        self.win.table.selectionModel().select(self.win.model.index(0, 0),
            QItemSelectionModel.Select | QItemSelectionModel.Rows)
        selected = self.win._selected_ids()
        worker, value = self.waveform_projection(first, 160)
        self.win._on_waveform_bpm_ready(worker, value)
        self.assertEqual(self.win.model._rows[0]['id'], first.track_id)
        self.assertEqual(self.win._selected_ids(), selected)
        self.win.model.set_filter('140')
        self.assertEqual(self.win.model.rowCount(), 0)
        self.win._on_waveform_bpm_ready(worker, {**value, 'bpm': 140})
        self.assertEqual([row['id'] for row in self.win.model._rows], [first.track_id])

    def test_held_grid_shortcut_repeats_durable_edits_and_stops_on_release_or_new_track(self):
        first=self.track('held-grid');record=self.result(first)
        key=analysis.result_key(first.path);self.win.settings['analysis_results']={key:record}
        self.assertTrue(self.win._save_state())
        pb=self.load(first,record);self.win.grid_controller.configure()
        router=self.win._keyboard_router;router.keymap.assign('grid.right','F3');router.keymap.assign('grid.right','F4')
        with mock.patch.object(QApplication,'focusWidget',return_value=self.win.table), \
                mock.patch.object(pb.player,'set_grid'),mock.patch.object(pb,'_update_transport'):
            router.handle(QKeyEvent(QEvent.KeyPress,Qt.Key_F3,Qt.NoModifier),True)
            router.handle(QKeyEvent(QEvent.KeyPress,Qt.Key_F4,Qt.NoModifier),True)
            start=self.win.prep_controller.grid_view(first.track_id)[0][0][1]
            QTest.qWait(500)
            repeated=self.win.prep_controller.grid_view(first.track_id)[0][0][1]
            self.assertGreater(repeated,start)
            router.handle(QKeyEvent(QEvent.KeyRelease,Qt.Key_F3,Qt.NoModifier),False)
            QTest.qWait(110)
            self.assertGreater(self.win.prep_controller.grid_view(first.track_id)[0][0][1],repeated)
            router.handle(QKeyEvent(QEvent.KeyRelease,Qt.Key_F4,Qt.NoModifier),False)
            self.wait(lambda:not self.win.prep_controller.admission_pending)
            self.assertFalse(self.win.prep_controller.admission_error)
            stopped=deepcopy(self.win.settings['analysis_results'][key]);QTest.qWait(150)
            self.assertEqual(self.win.settings['analysis_results'][key],stopped)
            router.handle(QKeyEvent(QEvent.KeyPress,Qt.Key_F3,Qt.NoModifier),True)
            second=self.track('different');self.load(second,self.result(second))
            self.wait(lambda:not self.win.prep_controller.admission_pending)
            self.assertFalse(self.win.prep_controller.admission_error)
            captured=deepcopy(self.win.settings['analysis_results'][key]);QTest.qWait(400)
            self.assertEqual(self.win.settings['analysis_results'][key],captured)
            self.assertNotIn(analysis.result_key(second.path),self.win.settings['analysis_results'])
            router.release_all()

    def test_held_grid_shortcut_stops_when_typing_or_a_dialog_takes_focus(self):
        router=self.win._keyboard_router;router.keymap.assign('grid.left','F3')
        editor=QLineEdit(self.win)
        with mock.patch.object(self.win,'_edit_grid',return_value=True) as edit, \
                mock.patch.object(QApplication,'focusWidget',return_value=editor):
            router.handle(QKeyEvent(QEvent.KeyPress,Qt.Key_F3,Qt.NoModifier),True)
            QTest.qWait(450);self.assertEqual(edit.call_count,1)
            router.release_all()

    def test_background_batch_publishes_each_track_then_accepts_more_without_windows(self):
        first, second, third = [self.track(n) for n in ('first','second','third')]
        release = threading.Event(); self.addCleanup(release.set)
        self.win.model.set_rows([self.win._row_for(t) for t in (first,second,third)])
        self.win.settings['analysis'] = dict(automatic=True)
        def detect(_lib, track, _prefs, *, should_cancel,automatic=False,**_kwargs):
            if track == second:
                while not release.wait(.005):
                    if should_cancel(): raise RuntimeError('cancelled')
            return self.result(track)
        with mock.patch('desktop.analysis.analysis.analyze', side_effect=detect), \
                mock.patch.object(QDialog, 'open') as popup, \
                mock.patch.object(self.win, '_flash_status') as status:
            self.win._analyze_tracks([first.track_id, second.track_id], automatic=True)
            key = analysis.result_key(first.path)
            self.wait(lambda: key in self.win.settings.get('analysis_results', {})
                      and not any(j['track_id']==first.track_id for j in self.win.settings[analysis_jobs.KEY]))
            self.assertNotIn(analysis.result_key(second.path), self.win.settings['analysis_results'])
            self.assertEqual(self.win.model._rows[0]['bpm'], '120.00')
            self.assertEqual(self.win.model._rows[0]['key'], '8A')
            self.assertEqual(self.win.model._all_rows[0]['key'], '8A')
            self.assertEqual(StateRepository(self.win._data_file).load()['settings']['analysis_results'][key]['key'], '8A')
            # Edit the completed first song while the second is still analyzing.
            record = self.win.settings['analysis_results'][key]; pb = self.load(first, record)
            with mock.patch.object(pb.player, 'set_grid'), mock.patch.object(pb, '_update_transport'):
                self.assertTrue(self.win._edit_grid('shift', 1))
            self.win._analyze_tracks([second.track_id, third.track_id], automatic=True)
            self.assertEqual(len(self.win._analysis_queue), 1)
            release.set()
            self.wait(lambda: len(self.win.settings['analysis_results']) == 3 and self.win._analysis_owner.pending == 0)
            self.assertEqual(local_grid.effective_result(self.win.settings['analysis_results'][key])['beats'][0][1], 1)
            popup.assert_not_called(); status.assert_not_called()

    def test_bpm_is_durable_before_key_and_key_merge_preserves_newer_manual_grid(self):
        track=self.track('staged');key=analysis.result_key(track.path)
        release=threading.Event();self.addCleanup(release.set)
        calls=[]
        def detect(_lib,current,prefs,*,should_cancel,**kwargs):
            calls.append((dict(prefs),kwargs.get('expected_sha256')))
            record=self.result(current)
            if prefs['bpm']:
                record['key']=None
            else:
                while not release.wait(.005):
                    if should_cancel():raise RuntimeError('cancelled')
                record.update(bpm=None,beats=[],key='9A',first_cue=None)
            return record
        self.win.model.set_rows([self.win._row_for(track)])
        with mock.patch('desktop.analysis.analysis.analyze',side_effect=detect), \
                mock.patch.object(self.win.native_analysis_controller,'discover') as publish:
            self.win._analyze_tracks([track.track_id])
            self.wait(lambda:len(calls)==2)
            disk=StateRepository(self.win._data_file).load()['settings']
            self.assertEqual(disk['analysis_results'][key]['bpm'],120)
            self.assertIsNone(disk['analysis_results'][key]['key'])
            self.assertEqual(disk[analysis_jobs.KEY][0]['phase'],'key')
            self.assertTrue(disk[analysis_jobs.KEY][0]['preferences']['bpm'])
            publish.assert_not_called()
            edited=local_grid.edit(self.win.settings['analysis_results'][key],'shift',1)
            self.win.settings['analysis_results'][key]=edited
            self.assertTrue(self.win._save_state())
            release.set()
            self.wait(lambda:not self.win.settings[analysis_jobs.KEY])
            result=self.win.settings['analysis_results'][key]
            self.assertEqual(result['key'],'9A')
            self.assertEqual(result['grid_draft'],edited['grid_draft'])
            self.assertEqual(result['bpm'],120)
            publish.assert_called_once()
        self.assertEqual([(p['bpm'],p['key']) for p,_sha in calls],[(True,False),(False,True)])
        self.assertEqual(calls[1][1],self.result(track)['sha256'])

    def test_key_failure_retains_bpm_advances_other_tracks_and_retry_resumes_only_key(self):
        first,second=self.track('key-fails'),self.track('key-succeeds')
        calls=[]
        def detect(_lib,track,prefs,**_kwargs):
            calls.append((track.track_id,prefs['bpm'],prefs['key']))
            if track.track_id==first.track_id and prefs['key']:raise ValueError('Key unavailable')
            record=self.result(track)
            if prefs['bpm']:record['key']=None
            else:record.update(bpm=None,beats=[])
            return record
        with mock.patch('desktop.analysis.analysis.analyze',side_effect=detect), \
                mock.patch.object(self.win,'_flash_status'):
            self.win._analyze_tracks([first.track_id,second.track_id], automatic=True)
            self.wait(lambda:self.win._analysis_owner.pending==0 and len(calls)==4)
        self.assertEqual(calls,[(first.track_id,True,False),(first.track_id,False,True),
                                (second.track_id,True,False),(second.track_id,False,True)])
        failed=deepcopy(self.win.settings[analysis_jobs.KEY][0])
        self.assertEqual((failed['state'],failed['phase']),('failed','key'))
        self.assertEqual(self.win._analysis_result(first)['bpm'],120)
        resumed=[]
        def key_only(_lib,track,prefs,**_kwargs):
            resumed.append(dict(prefs));return {**self.result(track),'bpm':None,'beats':[]}
        with mock.patch('desktop.analysis.analysis.analyze',side_effect=key_only):
            # Resume the serialized automatic intention, rather than issuing
            # a new explicit Analyze request for all selected components.
            self.win.settings[analysis_jobs.KEY] = analysis_jobs.admit(
                self.win.settings[analysis_jobs.KEY], self.win.lib, [first],
                failed['preferences'], automatic=True, retry_failed=True)
            self.assertTrue(self.win._save_state())
            self.win._resume_analysis_jobs()
            self.wait(lambda:not self.win.settings[analysis_jobs.KEY])
        self.assertEqual(len(resumed),1)
        self.assertFalse(resumed[0]['bpm']);self.assertTrue(resumed[0]['key'])
        self.assertEqual(self.win._analysis_result(first)['bpm'],120)

    def test_inconclusive_bpm_advances_key_but_changed_audio_cannot_merge_components(self):
        track=self.track('staged-identity');calls=[]
        def detect(_lib,current,prefs,**_kwargs):
            calls.append((prefs['bpm'],prefs['key']))
            record=self.result(current)
            record.update(bpm=None,beats=[],confidence=.1,key=None)
            if prefs['key']:record.update(sha256='a'*64,key='9A')
            return record
        with mock.patch('desktop.analysis.analysis.analyze',side_effect=detect), \
                mock.patch.object(self.win,'_flash_status') as status:
            self.win._analyze_tracks([track.track_id])
            self.wait(lambda:self.win.settings[analysis_jobs.KEY][0]['state']=='failed')
        self.assertEqual(calls,[(True,False),(False,True)])
        record=self.win._analysis_result(track)
        self.assertIsNone(record['bpm']);self.assertIsNone(record['key'])
        self.assertEqual(record['sha256'],self.result(track)['sha256'])
        self.assertIn('identity changed',status.call_args.args[0])

    def test_prerequisite_wait_keeps_the_durable_head_and_does_not_start_detection(self):
        track=self.track('waiting-wave')
        with mock.patch.object(self.win,'_analysis_prerequisite_ready',return_value=False,create=True), \
                mock.patch('desktop.analysis.analysis.analyze') as detect:
            self.win._analyze_tracks([track.track_id])
            self.assertEqual(len(self.win._analysis_queue),1)
            self.assertEqual(len(self.win.settings[analysis_jobs.KEY]),1)
            self.assertIsNone(self.win._analysis_worker)
            detect.assert_not_called()

    def test_restart_after_bpm_checkpoint_runs_only_key_with_original_preferences(self):
        from desktop.app import MainWindow
        track=self.track('restart-key');record=self.result(track);record['key']=None
        queued=analysis_jobs.admit([],self.win.lib,[track],dict(bpm=True,key=True,first_cue=True))
        self.win.settings[analysis_jobs.KEY]=analysis_jobs.advance(queued,queued[0]['id'],record['sha256'])
        self.win.settings['analysis_results']={analysis.result_key(track.path):record}
        self.assertTrue(self.win._save_state())
        self.win.shutdown();self.win.close();self.win.deleteLater();self.app.processEvents()
        with mock.patch('soundbox.rekordbox_db.db_available',return_value=False), \
                mock.patch.object(MainWindow,'_refresh_devices'):
            self.win=MainWindow(isolated_dir=self.root/'state')
        self.win.lib=Library({track.track_id:deepcopy(track)},[],'synthetic')
        self.win.settings['analysis']=dict(bpm=True,key=False)
        calls=[]
        def key_only(_lib,current,prefs,**kwargs):
            calls.append((dict(prefs),kwargs['expected_sha256']))
            return {**self.result(current),'bpm':None,'beats':[],'key':'9A'}
        with mock.patch('desktop.analysis.analysis.analyze',side_effect=key_only):
            self.win._resume_analysis_jobs()
            self.wait(lambda:not self.win.settings[analysis_jobs.KEY])
        self.assertEqual(len(calls),1)
        self.assertFalse(calls[0][0]['bpm']);self.assertTrue(calls[0][0]['key'])
        self.assertEqual(calls[0][1],record['sha256'])
        self.assertEqual((self.win._analysis_result(track)['bpm'],self.win._analysis_result(track)['key']),(120,'9A'))

    def test_changed_queued_identity_is_reported_and_preserves_the_original_intention(self):
        track=self.track('identity-before-start')
        with mock.patch.object(self.win,'_analysis_prerequisite_ready',return_value=False), \
                mock.patch('desktop.analysis.analysis.analyze') as detect, \
                mock.patch.object(self.win,'_flash_status') as status:
            self.win._analyze_tracks([track.track_id])
            original=deepcopy(self.win.settings[analysis_jobs.KEY][0])
            self.win.lib.tracks_by_id[track.track_id]=replace(track,source_uuid='changed')
            self.win._start_next_analysis()
        job=self.win.settings[analysis_jobs.KEY][0]
        self.assertEqual((job['id'],job['path'],job['source_uuid']),
                         (original['id'],original['path'],original['source_uuid']))
        self.assertEqual(job['state'],'failed')
        self.assertIn('identity changed',job['error'])
        self.assertIn('identity changed',status.call_args.args[0])
        self.assertEqual(self.win._analysis_queue,[])
        detect.assert_not_called()

    def test_checkpointed_waveform_is_not_rebuilt_again_after_key_completion(self):
        track=self.track('one-waveform');record=self.result(track);record['key']=None
        queued=analysis_jobs.admit([],self.win.lib,[track],{},rebuild_waveform=True)
        queued=analysis_jobs.wave_ready(queued,queued[0]['id'],record['sha256'],record['epoch'])
        self.win.settings[analysis_jobs.KEY]=analysis_jobs.advance(queued,queued[0]['id'],record['sha256'])
        self.win.settings['analysis_results']={analysis.result_key(track.path):record}
        with mock.patch('desktop.analysis.analysis.analyze',return_value={**record,'key':'9A'}), \
                mock.patch.object(self.win,'_maybe_fill_waveforms') as rebuild:
            self.win._resume_analysis_jobs()
            self.wait(lambda:not self.win.settings[analysis_jobs.KEY])
        self.assertNotIn(track.track_id,self.win._waveform_force_pending)
        rebuild.assert_not_called()

    def test_retargeted_conversion_uses_current_path_library_and_waveform_identity(self):
        from desktop.task_owner import TaskOwner
        track=self.track('before-conversion')
        old_path=self.root/'original.flac';old_path.write_bytes(track.path.read_bytes())
        track=replace(track,location_uri=old_path.as_uri())
        self.win.lib.tracks_by_id[track.track_id]=track
        original_library=self.win.lib
        queued=analysis_jobs.admit([],original_library,[track],dict(bpm=True,key=False))
        self.win._analysis_owner=TaskOwner(self.win);self.win._analysis_worker=None
        self.win._analysis_queue=[(original_library,deepcopy(track),dict(queued[0]['preferences']),queued[0]['id'])]
        converted=self.root/'compatible.wav';converted.write_bytes(b'captured converted fixture bytes')
        current=replace(track,location_uri=converted.as_uri(),size=converted.stat().st_size)
        self.win.lib=Library({current.track_id:current},[],'synthetic')
        queued[0]['path']=str(converted)
        record=self.result(current)
        queued=analysis_jobs.wave_ready(queued,queued[0]['id'],record['sha256'],record['epoch'])
        self.win.settings[analysis_jobs.KEY]=queued
        observed=[]
        def detect(library,captured,prefs,**kwargs):
            observed.append((library,captured.path,kwargs['expected_sha256']))
            return self.result(captured)
        with mock.patch('desktop.analysis.analysis.analyze',side_effect=detect), \
                mock.patch.object(self.win,'_flash_status') as status:
            self.win._start_next_analysis()
            self.wait(lambda:not self.win.settings[analysis_jobs.KEY])
        self.assertEqual(observed,[(self.win.lib,converted,record['sha256'])])
        self.assertEqual(self.win._analysis_result(current)['path'],str(converted))
        status.assert_not_called()

    def test_ready_waveform_only_intent_finishes_without_a_detector_or_musical_result(self):
        track=self.track('ready-wave-only')
        self.win.settings[analysis_jobs.KEY]=analysis_jobs.admit([],self.win.lib,[track],dict(bpm=False,key=False))
        with mock.patch('desktop.analysis.analysis.analyze') as detect:
            self.win._resume_analysis_jobs()
        self.assertEqual(self.win.settings[analysis_jobs.KEY],[])
        self.assertEqual(self.win._analysis_queue,[])
        self.assertNotIn(analysis.result_key(track.path),self.win.settings.get('analysis_results',{}))
        detect.assert_not_called()
        self.assertEqual(StateRepository(self.win._data_file).load()['settings'][analysis_jobs.KEY],[])

    def test_ready_waveform_only_intent_retains_durable_and_ram_identity_when_save_fails(self):
        track=self.track('ready-wave-save-failure')
        pending=analysis_jobs.admit([],self.win.lib,[track],dict(bpm=False,key=False))
        self.win.settings[analysis_jobs.KEY]=deepcopy(pending)
        with mock.patch.object(self.win,'_save_state',return_value=False), \
                mock.patch('desktop.analysis.analysis.analyze') as detect:
            self.win._resume_analysis_jobs()
        self.assertEqual(self.win.settings[analysis_jobs.KEY],pending)
        self.assertEqual(self.win._analysis_queue[0][3],pending[0]['id'])
        self.assertIsNone(self.win._analysis_worker)
        detect.assert_not_called()

    def test_one_failure_does_not_discard_finished_song_or_block_next_song(self):
        tracks = [self.track(n) for n in ('first','bad','last')]
        def detect(_lib, track, _prefs, **_kwargs):
            if track == tracks[1]: raise ValueError('Unreadable audio')
            return self.result(track)
        with mock.patch('desktop.analysis.analysis.analyze', side_effect=detect), \
                mock.patch.object(self.win, '_flash_status') as status:
            self.win._analyze_tracks([t.track_id for t in tracks])
            self.wait(lambda: analysis.result_key(tracks[2].path) in self.win.settings.get('analysis_results', {}))
        self.assertEqual(len(self.win.settings['analysis_results']), 2)
        self.assertIn('Unreadable audio', status.call_args.args[0])

    def test_explicit_analysis_never_rebuilds_waveforms_and_requires_a_musical_component(self):
        first,bad=[self.track(n) for n in ('first','bad')]
        def detect(_lib,track,_preferences,**_kwargs):
            if track.track_id==bad.track_id:raise ValueError('Unreadable audio')
            return self.result(track)
        with mock.patch('desktop.analysis.analysis.analyze',side_effect=detect):
            self.win._analyze_tracks([first.track_id,bad.track_id])
            self.wait(lambda:self.win.settings[analysis_jobs.KEY][-1]['state']=='failed')
        self.assertNotIn(first.track_id,self.win._waveform_force_pending)
        self.assertNotIn(bad.track_id,self.win._waveform_force_pending)
        self.win.settings['analysis']=dict(bpm=False,key=False)
        with mock.patch.object(self.win,'_reanalyze_tracks') as waveform, \
                mock.patch('desktop.analysis.analysis.analyze') as detector:
            self.win._analyze_tracks([first.track_id]);waveform.assert_not_called()
            detector.assert_not_called()

    def test_restart_resumes_only_unfinished_jobs_with_the_original_preferences(self):
        from desktop.app import MainWindow
        first,second=[self.track(n) for n in ('finished','unfinished')]
        release=threading.Event();self.addCleanup(release.set)
        self.win.settings['analysis']=dict(bpm=True,key=False)
        def detect(_library,track,_preferences,*,should_cancel):
            if track.track_id==second.track_id:
                while not release.wait(.005):
                    if should_cancel():raise RuntimeError('cancelled')
            return self.result(track)
        with mock.patch('desktop.analysis.analysis.analyze',side_effect=detect):
            self.win._analyze_tracks([first.track_id,second.track_id])
            self.wait(lambda:analysis.result_key(first.path) in self.win.settings.get('analysis_results',{}))
            self.win.shutdown();self.win.close();self.win.deleteLater();self.app.processEvents()
        disk=StateRepository(self.root/'state/library.json').load()['settings']
        self.assertEqual([j['track_id'] for j in disk[analysis_jobs.KEY]],[second.track_id])
        with mock.patch('soundbox.rekordbox_db.db_available',return_value=False),mock.patch.object(MainWindow,'_refresh_devices'):
            self.win=MainWindow(isolated_dir=self.root/'state')
        self.win.lib=Library({t.track_id:deepcopy(t) for t in (first,second)},[],'synthetic')
        self.win.settings['analysis']=dict(bpm=False,key=True)
        calls=[]
        def resumed(_library,track,preferences,**_kwargs):
            calls.append((track.track_id,preferences));return self.result(track)
        with mock.patch('desktop.analysis.analysis.analyze',side_effect=resumed):
            self.win._resume_analysis_jobs()
            self.wait(lambda:not self.win.settings[analysis_jobs.KEY])
        self.assertEqual([tid for tid,_prefs in calls],[second.track_id])
        self.assertTrue(calls[0][1]['bpm']);self.assertFalse(calls[0][1]['key'])
        self.assertEqual(StateRepository(self.win._data_file).load()['settings'][analysis_jobs.KEY],[])

    def test_failed_admission_never_starts_a_detector_and_foreign_source_intents_stay_pending(self):
        track=self.track('queued')
        with mock.patch.object(self.win,'_save_state',return_value=False),mock.patch('desktop.analysis.analysis.analyze') as detect:
            self.win._analyze_tracks([track.track_id]);self.app.processEvents();detect.assert_not_called()
        self.assertFalse(self.win.settings.get(analysis_jobs.KEY))
        with mock.patch.object(self.win,'_device_operation_owned',return_value=True):
            self.win._analyze_tracks([track.track_id])
        pending=deepcopy(self.win.settings[analysis_jobs.KEY]);self.win.lib.source='foreign'
        with mock.patch('desktop.analysis.analysis.analyze') as detect:
            self.win._resume_analysis_jobs();self.app.processEvents();detect.assert_not_called()
        self.assertEqual(self.win.settings[analysis_jobs.KEY],pending)

    def test_existing_song_fallback_does_not_veto_edits_and_cues_are_durable(self):
        track = self.track('existing'); record = self.result(track)
        key = analysis.result_key(track.path)
        self.win.settings['analysis_results'] = {key:record}
        self.assertTrue(self.win._save_state())
        pb = self.load(track, record)
        pb._analysis_parts['beats'] = [[1,0,119.85]]  # stale fallback delivery
        self.win.model.set_rows([self.win._row_for(track)])
        with mock.patch.object(pb.player, 'set_grid'), mock.patch.object(pb, '_update_transport'), \
                mock.patch.object(pb.player, 'set_cues'), \
                mock.patch.object(pb, 'capture_cue_position', return_value=1234), \
                mock.patch.object(pb, 'play_track') as reload_audio:
            self.assertTrue(self.win._edit_grid('shift',1))  # last row at EOF clips
            self.assertTrue(self.win._edit_grid('bpm',12100))
            self.assertTrue(self.win._edit_cue('hot',0,'add'))
            self.assertEqual(pb.cue_panel._cues['hot'][0]['position_ms'],1234)
            self.wait(lambda:not self.win.prep_controller.admission_pending)
            self.assertFalse(self.win.prep_controller.admission_error)
            saved = deepcopy(self.win.settings['analysis_results'])
            with mock.patch.object(self.win._state_repository, 'commit_patch', side_effect=OSError('fixture disk full')):
                self.assertTrue(self.win._edit_cue('hot',0,'delete'))
                self.assertIsNone(pb.cue_panel._cues['hot'][0])
                self.wait(lambda:not self.win.prep_controller.admission_pending)
            self.assertIn('fixture disk full',self.win.prep_controller.admission_error)
            self.assertEqual(self.win.settings['analysis_results'],saved)
            self.assertIsNone(pb.cue_panel._cues['hot'][0])
            reload_audio.assert_not_called()
        restarted = StateRepository(self.win._data_file).load()['settings']['analysis_results'][key]
        self.assertEqual(local_grid.effective_result(restarted)['bpm'],121)
        self.assertEqual(local_cues.cues(restarted)[0]['position_ms'],1234)
        late = analysis.merge_result(restarted,record,dict(bpm=True,key=True))
        self.assertEqual(local_cues.cues(late),local_cues.cues(restarted))
        self.assertEqual(analysis.playback_data({},late,track.path)['cues'],local_cues.cues(restarted))
        self.win.prep_controller.retry()
        self.wait(lambda:not self.win.prep_controller.admission_pending)
        self.assertFalse(self.win.prep_controller.admission_error)
        final=StateRepository(self.win._data_file).load()['settings']['analysis_results'][key]
        self.assertEqual(local_cues.cues(final),[])
        self.assertEqual(local_grid.effective_result(final)['bpm'],121)

    def test_set_cue_uses_first_empty_slot_on_active_page_and_preserves_existing_cues(self):
        track=self.track('next-cue');record=self.result(track);key=analysis.result_key(track.path)
        self.win.settings['analysis_results']={key:record};pb=self.load(track,record)
        self.assertTrue(self.win._save_state())
        with mock.patch.object(pb.player,'set_cues'),mock.patch.object(pb,'capture_cue_position',side_effect=[1000,2000,3000]),mock.patch.object(pb,'_update_transport'):
            self.win._dispatch_keyboard_action('cues.set');self.win._dispatch_keyboard_action('cues.set')
            pb.cue_panel.memory_tab.click();self.win._dispatch_keyboard_action('cues.set')
        self.wait(lambda:not self.win.prep_controller.admission_pending)
        self.assertFalse(self.win.prep_controller.admission_error)
        cues=local_cues.cues(StateRepository(self.win._data_file).load()['settings']['analysis_results'][key])
        self.assertEqual([(c['kind'],c['slot'],c['position_ms']) for c in cues],[('hot',0,1000),('hot',1,2000),('memory',0,3000)])
        pb.cue_panel._cues['memory']=[dict(position_ms=i) for i in range(8)]
        with mock.patch.object(self.win,'_edit_cue') as edit:self.assertFalse(self.win._set_next_cue());edit.assert_not_called()

    def test_held_grid_button_repeats_durable_moves_and_stops_on_release(self):
        track=self.track('held-grid');record=self.result(track);key=analysis.result_key(track.path)
        self.win.settings['analysis_results']={key:record};pb=self.load(track,record);self.win.show();self.app.processEvents()
        self.assertTrue(self.win._save_state())
        self.win._sync_grid();button=self.win.grid_edit_buttons[2];self.assertTrue(button.isEnabled())
        with mock.patch.object(pb.player,'set_grid'),mock.patch.object(pb,'_update_transport'):
            QTest.mousePress(button,Qt.LeftButton);QTest.qWait(510);QTest.mouseRelease(button,Qt.LeftButton);self.app.processEvents()
            self.assertGreaterEqual(self.win.prep_controller.grid_view(track.track_id)[0][0][1],2)
            self.wait(lambda:not self.win.prep_controller.admission_pending)
            self.assertFalse(self.win.prep_controller.admission_error)
            saved=deepcopy(self.win.settings['analysis_results'][key]);self.assertGreaterEqual(saved['grid_draft']['revision'],2)
            QTest.qWait(180);self.assertEqual(self.win.settings['analysis_results'][key],saved)
        self.assertEqual(StateRepository(self.win._data_file).load()['settings']['analysis_results'][key],saved)

    def test_cloud_metadata_drift_reuses_completed_analysis_only_after_exact_byte_proof(self):
        track = self.track('cloud'); record = self.result(track)
        track.path.chmod(0o600)
        self.assertNotEqual(record['epoch'],analysis.identity(track.path.stat()))
        cache = SourceVerificationCache(self.root / 'proofs')
        fallback = dict(beats=[[1,0,119.85]])
        resolved = analysis.playback_data(fallback,record,track.path,verification_cache=cache)
        self.assertEqual(resolved['beats'],record['beats'])
        self.assertEqual(cache.reads,1)
        again = analysis.playback_data(fallback,record,track.path,verification_cache=cache)
        self.assertEqual(again,resolved); self.assertEqual(cache.hits,1)
        track.path.write_bytes(b'different captured audio')
        self.assertEqual(analysis.playback_data(fallback,record,track.path,verification_cache=cache),fallback)

    def test_folder_drop_expands_nested_audio_and_playlist_import_also_joins_collection(self):
        from desktop.trees import _audio_paths
        folder = self.root / 'album'; (folder / 'nested').mkdir(parents=True)
        for rel in ('first.wav','nested/second.wav','cover.txt'):
            (folder / rel).write_bytes(b'fixture')
        md = QMimeData(); md.setUrls([QUrl.fromLocalFile(str(folder))])
        self.assertEqual(_audio_paths(md),[str(folder)])
        self.win.custom['Set'] = []
        with mock.patch.object(self.win, '_analyze_tracks') as analyze:
            self.win.settings['analysis'] = dict(automatic=False)
            self.win._import_files([str(folder)], 'Set')
            self.wait(lambda: len(self.win.imported) == 2)
            self.assertEqual(set(self.win.custom['Set']),set(self.win.imported))
            self.assertEqual({t.track_id for t in self.win._collection_tracks()},set(self.win.imported))
            analyze.assert_not_called()
        self.assertEqual(len(imports.expand_paths([folder,folder / 'first.wav'])),2)

    def _held_local_folder_drop(self, mutate, *, accepted=False):
        w=self.win;w.custom={'Set':[]};w.settings['analysis']=dict(automatic=False)
        self.assertTrue(w._save_state());w._refresh_custom()
        folder=self.root/'held-local-target';folder.mkdir()
        path=folder/'new.wav';path.write_bytes(b'owned import fixture')
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        expand=imports.expand_paths
        def held(*args,**kwargs):
            entered.set()
            if not release.wait(5):raise AssertionError('Held folder expansion was not released')
            return expand(*args,**kwargs)
        with mock.patch('soundbox.imports.expand_paths',side_effect=held), \
                mock.patch.object(w,'_probe_import_metadata'):
            w.table.files_dropped.emit('Set',[str(folder)])
            self.assertTrue(entered.wait(2));self.assertEqual(w._import_tasks.pending,1)
            mutate()
            before=StateRepository(w._data_file).load();raw=w._data_file.read_bytes()
            members=list(w.custom.get('Set',[]))
            release.set();self.wait(lambda:w._import_tasks.pending==0)
        if accepted:
            tid,=w.imported
            self.assertEqual(w.custom['Set'],members+[tid])
            self.assertEqual(w.lib.tracks_by_id[tid].path,path)
            saved=StateRepository(w._data_file).load()
            self.assertEqual(saved['custom'],w.custom);self.assertEqual(saved['imported'],w.imported)
        else:
            self.assertFalse(w.imported,'Expired destination admitted a fresh import')
            self.assertEqual(StateRepository(w._data_file).load(),before)
            self.assertEqual(w._data_file.read_bytes(),raw)
            self.assertFalse(w.settings.get(shared_imports.KEY));self.assertFalse(w.settings.get(analysis_jobs.KEY))

    def test_folder_drop_cannot_recreate_a_renamed_local_destination(self):
        def rename():
            self.win._rename_local_node('playlist','Set','Renamed')
            self.assertEqual(self.win.custom,{'Renamed':[]})
        self._held_local_folder_drop(rename)

    def test_folder_drop_cannot_recreate_a_deleted_local_destination(self):
        def delete():
            with mock.patch('desktop.playlist_folders.QMessageBox.question',return_value=QMessageBox.Yes):
                self.win._delete_local_node('playlist','Set')
            self.assertEqual(self.win.custom,{})
        self._held_local_folder_drop(delete)

    def test_folder_drop_expires_after_destination_rename_round_trip(self):
        def rename():
            self.win._rename_local_node('playlist','Set','Renamed')
            self.win._rename_local_node('playlist','Renamed','Set')
            self.assertEqual(self.win.custom,{'Set':[]})
        self._held_local_folder_drop(rename)

    def test_folder_drop_expires_after_destination_delete_and_equal_recreation(self):
        def recreate():
            with mock.patch('desktop.playlist_folders.QMessageBox.question',return_value=QMessageBox.Yes):
                self.win._delete_local_node('playlist','Set')
            with mock.patch('desktop.playlist_folders.QInputDialog.getText',return_value=('Set',True)):
                self.win._new_local_playlist(parent='')
            self.assertEqual(self.win.custom,{'Set':[]})
        self._held_local_folder_drop(recreate)

    def test_folder_drop_keeps_an_unchanged_destination(self):
        self._held_local_folder_drop(lambda:None,accepted=True)

    def test_folder_drop_keeps_destination_through_membership_replacement_and_save(self):
        def edit():
            first=self.track('earlier');second=self.track('keep')
            self.win._on_tracks_dropped('Set',[first.track_id,second.track_id])
            self.win._remove_from_custom('Set',[first.track_id])
            lane = self.win._state_committer.local
            self.wait(lambda: lane.error is not None or not lane.pending)
            self.assertIsNone(lane.error)
            self.assertEqual(self.win.custom['Set'],[second.track_id])
            saved = self.win._state_repository.load()
            self.assertEqual(saved['custom']['Set'], [second.track_id])
            self.win.settings['import_dir']=str(self.root/'other-choice')
            self.assertTrue(self.win._save_state())
        self._held_local_folder_drop(edit,accepted=True)

    def test_folder_drop_keeps_destination_through_unrelated_tree_creation_and_move(self):
        def edit():
            with mock.patch('desktop.playlist_folders.QInputDialog.getText',return_value=('Folder',True)):
                self.win._new_local_folder(parent='')
            node=self.win.settings['custom_playlist_tree'][0]
            if 'folder' not in node:node=self.win.settings['custom_playlist_tree'][1]
            self.win._move_local_node('playlist:Set',node['folder'],0)
            self.assertEqual(self.win.custom,{'Set':[]})
        self._held_local_folder_drop(edit,accepted=True)

    def test_folder_drop_keeps_destination_after_refused_rename_save(self):
        def refused():
            with mock.patch.object(self.win,'_save_state',return_value=False):
                self.win._rename_local_node('playlist','Set','Refused')
            self.assertEqual(self.win.custom,{'Set':[]})
        self._held_local_folder_drop(refused,accepted=True)

    def test_folder_drop_keeps_destination_after_refused_delete_save(self):
        def refused():
            with mock.patch('desktop.playlist_folders.QMessageBox.question',return_value=QMessageBox.Yes), \
                    mock.patch.object(self.win,'_save_state',return_value=False):
                self.win._delete_local_node('playlist','Set')
            self.assertEqual(self.win.custom,{'Set':[]})
        self._held_local_folder_drop(refused,accepted=True)

    def test_folder_drop_keeps_destination_through_compatible_source_snapshot(self):
        def refreshed():
            self.win.lib=Library(dict(self.win.lib.tracks_by_id),[],self.win.lib.source)
        self._held_local_folder_drop(refreshed,accepted=True)

    def test_named_picker_refuses_renamed_destination_before_import_directory_changes(self):
        w=self.win;w.custom={'Set':[]};w.settings['analysis']=dict(automatic=False)
        self.assertTrue(w._save_state());before=w.settings.get('import_dir');saved=[]
        path=self.root/'new.wav';path.write_bytes(b'owned import fixture')
        def choose(*_args):
            w._rename_local_node('playlist','Set','Renamed');saved.append(w._data_file.read_bytes())
            return [str(path)],''
        with mock.patch('desktop.app.QFileDialog.getOpenFileNames',side_effect=choose):
            w._import_dialog('Set')
        self.assertEqual(w.custom,{'Renamed':[]});self.assertFalse(w.imported)
        self.assertEqual(w.settings.get('import_dir'),before);self.assertEqual(w._data_file.read_bytes(),saved[0])

    def test_duplicate_import_cannot_cross_a_destination_rename_round_trip(self):
        w=self.win;w.settings['analysis']=dict(automatic=False)
        old=self.root/'old.wav';new=self.root/'new.wav'
        old.write_bytes(b'old fixture');new.write_bytes(b'fresh fixture')
        with mock.patch.object(w,'_probe_import_metadata'):
            w._import_files([str(old)])
        tid,=w.imported;w.custom={'Set':[tid]};self.assertTrue(w._save_state())
        original=deepcopy(w.imported);saved=[]
        def confirm(*_args):
            w._rename_local_node('playlist','Set','Renamed')
            w._rename_local_node('playlist','Renamed','Set')
            self.assertEqual(w.custom,{'Set':[tid]});saved.append(w._data_file.read_bytes())
            return True
        with mock.patch.object(w,'_confirm_duplicate_add',side_effect=confirm), \
                mock.patch.object(w,'_probe_import_metadata'):
            w.table.files_dropped.emit('Set',[str(old),str(new)])
        self.assertEqual(w.imported,original)
        self.assertEqual(w.custom,{'Set':[tid]});self.assertEqual(w._data_file.read_bytes(),saved[0])

    def test_formatting_refuses_new_file_folder_dialog_and_shared_import_before_admission(self):
        path=self.root/'new.wav';path.write_bytes(b'owned import fixture')
        folder=self.root/'folder';folder.mkdir()
        track=Track('sb-new','New','',path.as_uri(),imported=True)
        before=(deepcopy(self.win.imported),deepcopy(self.win.custom),deepcopy(self.win.settings))
        with mock.patch.object(self.win,'_usb_format_device','/synthetic/formatting'), \
                mock.patch.object(self.win,'_save_state') as save, \
                mock.patch('desktop.app.QFileDialog.getOpenFileNames') as picker, \
                mock.patch('soundbox.imports.expand_paths') as expand, \
                mock.patch.object(self.win,'_probe_import_metadata') as probe, \
                mock.patch.object(self.win,'_flash_status') as status:
            self.win._import_dialog(None)
            self.win._import_files([str(path)])
            self.win._import_files([str(folder)])
            self.assertFalse(self.win._queue_shared_import([track],dict(kind='collection')))
        self.assertEqual((self.win.imported,self.win.custom,self.win.settings),before)
        self.assertEqual(self.win.lib.tracks_by_id,{})
        save.assert_not_called();picker.assert_not_called();expand.assert_not_called();probe.assert_not_called()
        self.assertEqual(status.call_count,4)
        self.assertTrue(all('formatting' in call.args[0] for call in status.call_args_list))

    def _picker_refresh_fixture(self):
        w=self.win
        for name in ('_apply_loaded_library','_sync_rekordbox_connection','_sync_tags','_cache_library',
                     '_arm_waveform_rechecks','_schedule_stock_artwork','_refresh_devices',
                     '_resume_analysis_jobs','_probe_import_metadata'):
            self.enterContext(mock.patch.object(w,name))
        self.enterContext(mock.patch.object(w.shared_import_controller,'schedule'))
        self.enterContext(mock.patch.object(w.media_controller,'discover'))
        a=Library({},[],self.root/'a/master.db',source_kind='rekordbox-db',source_library_id='111')
        b=Library({},[],self.root/'b/master.db',source_kind='rekordbox-db',source_library_id='222')
        w.lib=Library({},[],self.root/'previous.xml',source_kind='rekordbox-xml')
        self.assertTrue(w._on_refresh_done(a,selection_path=str(a.source)),w.status_label.text())
        start=self.root/'picker-start';start.mkdir()
        w.settings['import_dir']=str(start);w.settings['analysis']=dict(automatic=False)
        self.assertTrue(w._save_state())
        path=self.root/'chosen/picked.wav';path.parent.mkdir()
        with wave.open(str(path),'wb') as audio:
            audio.setnchannels(2);audio.setsampwidth(2);audio.setframerate(44100);audio.writeframes(b'\0'*4096)
        return a,b,path

    def _admitted_picker_refresh(self,library):
        readers=[]
        class Reader(QObject):
            finished=Signal()
            def __init__(self,_path):
                super().__init__();self.result=library;self.error='';self.metadata_changed_ids=();readers.append(self)
            def start(self):pass
        self.enterContext(mock.patch('desktop.app.RefreshWorker',Reader))
        self.win._start_rekordbox_refresh(library.source,selection=True)
        self.assertEqual(len(readers),1);self.assertIs(self.win._refresh_worker,readers[0])
        return readers[0]

    def _choose_file_after(self,path,during):
        errors=[];case=self
        def choose(*_args,**_kwargs):
            # Model the picker boundary with an owned real Qt modal loop, so
            # queued source publication can run without browsing host folders.
            dialog=QDialog(self.win)
            def publish():
                try:
                    case.assertIs(QApplication.activeModalWidget(),dialog);during()
                except BaseException as exc:errors.append(exc)
                finally:dialog.accept()
            QTimer.singleShot(0,dialog,publish)
            try:dialog.exec()
            finally:dialog.deleteLater()
            return [str(path)],'Audio files'
        with mock.patch('desktop.app.QFileDialog.getOpenFileNames',side_effect=choose):self.win._import_dialog(None)
        if errors:raise errors[0]

    def test_picker_opened_on_a_cannot_admit_into_queued_selected_b(self):
        a,b,path=self._picker_refresh_fixture();w=self.win;reader=self._admitted_picker_refresh(b)
        self.assertEqual(w.lib.source,a.source);expected=[]
        def publish():
            reader.finished.emit();self.assertEqual(w.lib.source,b.source)
            expected.append(StateRepository(w._data_file).load())
        self._choose_file_after(path,publish)
        current=StateRepository(w._data_file).load()
        self.assertEqual(current['settings'].get(shared_imports.KEY,[]),[])
        self.assertEqual(current,expected[0]);self.assertEqual(w.imported,{})
        self.assertEqual(w.lib.source,b.source);self.assertEqual(w.lib.source_library_id,'222')

    def test_picker_allows_same_source_readback_and_retains_opening_analysis_options(self):
        a,_b,path=self._picker_refresh_fixture();w=self.win;reader=self._admitted_picker_refresh(replace(a))
        opening=shared_imports.import_preferences(w.settings['analysis'])
        later=dict(automatic=True,bpm=False,key=False)
        def publish():
            reader.finished.emit();self.assertEqual(w.lib.source,a.source)
            w.settings['analysis']=later;self.assertTrue(w._save_state())
        self._choose_file_after(path,publish)
        state=StateRepository(w._data_file).load();job,=state['settings'][shared_imports.KEY]
        self.assertEqual((job['source'],job['library_id']),(str(a.source),'111'))
        self.assertEqual(job['preferences'],opening);self.assertEqual(state['settings']['analysis'],later)
        self.assertEqual(state['imported'],w.imported);self.assertEqual(len(w.imported),1)
        self.assertEqual(state['settings']['import_dir'],str(path.parent))

    def test_picker_restore_epoch_change_refuses_before_directory_or_import_mutation(self):
        _a,_b,path=self._picker_refresh_fixture();w=self.win;before=w._data_file.read_bytes()
        start=w.settings['import_dir']
        def restored():w._state_repository.area.generation+=1
        self._choose_file_after(path,restored)
        self.assertEqual(w._data_file.read_bytes(),before);self.assertEqual(w.settings['import_dir'],start)
        self.assertEqual(w.imported,{});self.assertFalse(w.settings.get(shared_imports.KEY))

    def test_picker_shutdown_maintenance_and_cancel_leave_canonical_state_unchanged(self):
        self._picker_refresh_fixture();w=self.win;before=w._data_file.read_bytes()
        for flag in ('_shutting_down','_state_maintenance'):
            with self.subTest(flag=flag),mock.patch.object(w,flag,True), \
                    mock.patch('desktop.app.QFileDialog.getOpenFileNames') as picker:
                w._import_dialog(None);picker.assert_not_called()
        with mock.patch('desktop.app.QFileDialog.getOpenFileNames',return_value=([],'')):
            w._import_dialog(None)
        self.assertEqual(w._data_file.read_bytes(),before);self.assertEqual(w.imported,{})

    def test_admitted_folder_drop_blocks_format_until_complete_visible_and_durable_import(self):
        folder=self.root/'held-folder';folder.mkdir()
        path=folder/'new.wav';path.write_bytes(b'owned import fixture')
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        expand=imports.expand_paths
        def held(*args,**kwargs):
            entered.set();release.wait(5)
            return expand(*args,**kwargs)
        self.win.settings['analysis']=dict(automatic=False)
        with mock.patch('soundbox.imports.expand_paths',side_effect=held), \
                mock.patch('soundbox.usb_format.capture') as capture, \
                mock.patch.object(self.win,'_probe_import_metadata'):
            self.win._import_files([str(folder)])
            self.assertTrue(entered.wait(2));self.assertGreater(self.win._import_tasks.pending,0)
            self.win._reformat_usb('/synthetic/no-target-access')
            capture.assert_not_called();self.assertEqual(self.win._usb_format_device,'')
            release.set();self.wait(lambda:bool(self.win.imported) and self.win._import_tasks.pending==0)
        tid,=self.win.imported
        self.assertEqual(self.win.lib.tracks_by_id[tid].path,path)
        self.assertIn(tid,{row['id'] for row in self.win.model._rows})
        self.assertEqual(StateRepository(self.win._data_file).load()['imported'],self.win.imported)

    def test_read_only_recovery_requires_confirmed_selection_in_settings(self):
        from PySide6.QtWidgets import QFileDialog, QPushButton
        w = self.win
        selected = w._data_file.parent / 'backups/library-old.json'
        selected.parent.mkdir(exist_ok=True)
        selected.write_bytes(b'{"custom":{"Chosen":[]}}')
        original = selected.stat()
        w._data_file.write_bytes(b'incomplete')
        with mock.patch.object(QMessageBox, 'warning') as warning:
            w._load_state(defer_library=True)
        self.assertIn('Saving is disabled', warning.call_args.args[2])
        self.assertFalse(w._state_repository.writable)
        self.assertTrue(w.art_cache.read_only)
        self.assertEqual(w.custom, {})
        restore, = (button for button in w.findChildren(QPushButton) if button.text() == 'Restore…')
        self.assertTrue(restore.isEnabled())
        with (mock.patch.object(QFileDialog, 'getOpenFileName', return_value=(str(selected), '')) as chooser,
              mock.patch.object(QMessageBox, 'question', side_effect=[QMessageBox.No, QMessageBox.Yes]),
              mock.patch.object(QMessageBox, 'warning') as failure):
            restore.click()
            chooser.assert_called_once()
            self.assertIsNone(w._backup_worker)
            self.assertEqual(w._data_file.read_bytes(), b'incomplete')
            restore.click()
            self.wait(lambda: w._backup_worker is None and not w._state_maintenance)
            failure.assert_not_called()
        self.assertTrue(w._state_repository.writable)
        self.assertFalse(w.art_cache.read_only)
        self.assertEqual(w.custom, {'Chosen': []})
        self.assertEqual(StateRepository(w._data_file).load()['custom'], w.custom)
        self.assertEqual(selected.stat().st_ino, original.st_ino)
        self.assertEqual(selected.stat().st_mtime_ns, original.st_mtime_ns)

    def test_accepted_folder_import_refuses_backup_restore_until_join_then_restore_stays_exact(self):
        from soundbox import backup
        w=self.win;folder=self.root/'held-before-restore';folder.mkdir()
        path=folder/'accepted.wav';path.write_bytes(b'owned import fixture')
        selected=self.root/'selected-state';selected.mkdir()
        StateRepository(selected/'library.json').save(dict(custom={'Restored':[]},imported={},
            artist_overrides={},title_overrides={},hidden_tracks={},settings={'analysis':{'automatic':False}}))
        archive=self.root/'selected.zip';backup.export_backup(selected,archive)
        destination=self.root/'later-backup.zip'
        w.settings['analysis']=dict(automatic=False);w.custom={'Queued':[]};self.assertTrue(w._save_state())
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        expand=imports.expand_paths
        def held(*args,**kwargs):
            entered.set()
            if not release.wait(5):raise AssertionError('Owned folder expansion was not released')
            return expand(*args,**kwargs)
        with mock.patch('soundbox.imports.expand_paths',side_effect=held):
            w._import_files([str(folder)],'Queued');self.assertTrue(entered.wait(2))
            self.assertEqual(w._import_tasks.pending,1);worker=next(iter(w._import_tasks._workers))
            before=StateRepository(w._data_file).load();manifest=w._data_file.read_bytes()
            for restoring in (False,True):
                with self.subTest(restoring=restoring):
                    operation=mock.Mock(side_effect=lambda:backup.restore_backup(w._data_file.parent,archive)
                        if restoring else backup.export_backup(w._data_file.parent,destination))
                    w._run_state_task(operation,restoring=restoring)
                    operation.assert_not_called();self.assertIsNone(w._backup_worker)
                    self.assertFalse(w._state_maintenance);self.assertFalse(w._state_publication)
                    self.assertTrue(w.isEnabled());self.assertEqual(w._import_tasks.pending,1)
                    self.assertFalse(worker.cancellation.is_set());self.assertFalse(w._import_tasks.stopping)
                    self.assertEqual(StateRepository(w._data_file).load(),before)
                    self.assertEqual(w._data_file.read_bytes(),manifest)
            with mock.patch('desktop.app.engine.load_library') as loader:
                self.assertFalse(w.open_library(str(self.root/'other.xml')))
            loader.assert_not_called();self.assertEqual(w.lib.source,'synthetic')
            with mock.patch.object(worker,'wait',wraps=worker.wait) as joined:
                release.set();self.wait(lambda:w._import_tasks.pending==0)
                self.assertTrue(joined.call_args_list)
                self.assertTrue(all(call == mock.call(0) for call in joined.call_args_list))
        tid,=w.imported
        self.assertEqual(w.custom['Queued'],[tid]);self.assertEqual(w.lib.tracks_by_id[tid].path,path)
        committed=StateRepository(w._data_file).load()
        self.assertEqual(committed['imported'],w.imported);self.assertEqual(committed['custom'],w.custom)
        # Both operations become available after the accepted publication joins.
        w._run_state_task(lambda:backup.export_backup(w._data_file.parent,destination),restoring=False)
        self.assertIsNotNone(w._backup_worker);self.assertTrue(w._state_maintenance)
        self.wait(lambda:w._backup_worker is None and not w._state_maintenance,timeout=15)
        self.assertTrue(destination.is_file())
        epoch=w._state_repository.area.generation
        w._run_state_task(lambda:backup.restore_backup(w._data_file.parent,archive),restoring=True)
        self.assertIsNotNone(w._backup_worker);self.assertTrue(w._state_maintenance)
        self.wait(lambda:w._backup_worker is None and not w._state_maintenance,timeout=15)
        self.assertGreater(w._state_repository.area.generation,epoch)
        self.assertEqual(w.imported,{});self.assertEqual(w.custom,{'Restored':[]})
        restored=StateRepository(w._data_file).load();self.app.processEvents();self.app.processEvents()
        self.assertEqual(StateRepository(w._data_file).load(),restored)
        self.assertEqual(restored.get('imported',{}),{})
        self.assertEqual(restored['custom'],{'Restored':[]})
        self.assertEqual(restored.get('settings',{}).get(shared_imports.KEY,[]),[])
        self.assertEqual(restored.get('settings',{}).get(analysis_jobs.KEY,[]),[])
        self.assertEqual(w._import_tasks.pending,0)
        fresh=self.root/'fresh-after-restore.wav';fresh.write_bytes(b'new owned import')
        w._import_files([str(fresh)]);self.wait(lambda:w._import_tasks.pending==0)
        current=StateRepository(w._data_file).load()
        self.assertEqual(len(current['imported']),1)
        self.assertEqual(next(iter(current['imported'].values()))['path'],str(fresh))
        self.assertEqual(current['custom'],{'Restored':[]})
        self.assertEqual(path.read_bytes(),b'owned import fixture')

    def test_finished_import_metadata_probe_blocks_maintenance_until_queued_joined_publication(self):
        track=self.track('accepted-probe');path=track.path
        with wave.open(str(path),'wb') as audio:
            audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(44100)
            audio.writeframes(b'\0\0'*44100)
        w=self.win;w.imported[track.track_id]=dict(path=str(path),size=path.stat().st_size,time=0)
        self.assertTrue(w._save_state());entered=threading.Event();release=threading.Event()
        self.addCleanup(release.set);probe=imports.probe
        def held(candidate):
            entered.set()
            if not release.wait(5):raise AssertionError('Owned metadata probe was not released')
            return probe(candidate)
        with mock.patch('soundbox.imports.probe',side_effect=held):
            w._probe_import_metadata([track.track_id]);self.assertTrue(entered.wait(2))
            worker=next(iter(w._import_tasks._workers));release.set()
            self.assertTrue(worker.wait(5000));self.assertFalse(worker.isRunning())
            self.assertTrue(worker.isFinished());self.assertEqual(w._import_tasks.pending,1)
            before=StateRepository(w._data_file).load();manifest=w._data_file.read_bytes()
            for restoring in (False,True):
                with self.subTest(restoring=restoring):
                    self.assertFalse(w._begin_state_maintenance(restoring=restoring))
                    self.assertFalse(w._state_maintenance);self.assertFalse(w._state_publication)
                    self.assertFalse(worker.cancellation.is_set());self.assertFalse(w._import_tasks.stopping)
                    self.assertEqual(w._import_tasks.pending,1)
                    self.assertEqual(StateRepository(w._data_file).load(),before)
                    self.assertEqual(w._data_file.read_bytes(),manifest)
            self.wait(lambda:w._import_tasks.pending==0)
        self.assertEqual(w.imported[track.track_id]['time'],1)
        self.assertEqual(StateRepository(w._data_file).load()['imported'],w.imported)
        self.assertTrue(w._begin_state_maintenance());w._end_state_maintenance()

    def _held_state_publication(self):
        from desktop.state_commit import StateCommitter
        w=self.win;self.assertTrue(w._save_state());w._state_committer=StateCommitter(w)
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        commit=w._state_repository.commit_patch
        def held(*args,**kwargs):
            entered.set()
            if not release.wait(5):raise AssertionError('Held state publication was not released')
            return commit(*args,**kwargs)
        self.enterContext(mock.patch.object(w._state_repository,'commit_patch',side_effect=held))
        self.assertTrue(w._state_committer.submit({('settings','accepted-state'):True},(),mock.Mock(),mock.Mock()))
        self.assertTrue(entered.wait(2));return release

    def test_joined_folder_result_waits_for_canonical_owner_without_dropping_accepted_import(self):
        w=self.win;w.settings['analysis']=dict(automatic=False)
        folder=self.root/'joined-folder';folder.mkdir();path=folder/'new.wav';path.write_bytes(b'accepted folder file')
        entered=threading.Event();expand_release=threading.Event();self.addCleanup(expand_release.set)
        expand=imports.expand_paths
        def held(*args,**kwargs):
            entered.set()
            if not expand_release.wait(5):raise AssertionError('Folder result did not join')
            return expand(*args,**kwargs)
        with mock.patch('soundbox.imports.expand_paths',side_effect=held),mock.patch.object(w,'_probe_import_metadata'):
            w._import_files([str(folder)]);self.assertTrue(entered.wait(2))
            state_release=self._held_state_publication();expand_release.set()
            self.wait(lambda:w._import_tasks.pending==0)
            self.assertFalse(w.imported);self.assertTrue(w._state_committer.pending)
            self.assertEqual(len(w._state_committer._deliveries),1)
            self.assertFalse(w._begin_state_maintenance())
            state_release.set();self.wait(lambda:bool(w.imported) and not w._state_committer.pending)
        tid,=w.imported
        self.assertEqual(str(w.lib.tracks_by_id[tid].path),str(path))
        self.assertEqual(StateRepository(w._data_file).load()['imported'],w.imported)

    def test_joined_metadata_result_waits_for_canonical_owner_then_persists_complete_details(self):
        track=self.track('joined-metadata');path=track.path;w=self.win
        with wave.open(str(path),'wb') as audio:
            audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(44100);audio.writeframes(b'\0\0'*44100)
        w.imported[track.track_id]=dict(path=str(path),size=path.stat().st_size,time=0)
        release=self._held_state_publication();w._probe_import_metadata([track.track_id])
        self.wait(lambda:w._import_tasks.pending==0)
        self.assertEqual(w.imported[track.track_id]['time'],0)
        self.assertEqual(len(w._state_committer._deliveries),1)
        release.set();self.wait(lambda:not w._state_committer.pending)
        self.assertEqual(w.imported[track.track_id]['time'],1)
        self.assertEqual(StateRepository(w._data_file).load()['imported'],w.imported)

    def test_import_metadata_save_failure_retains_records_and_track_until_durable_retry(self):
        track=self.track('metadata-save');path=track.path;w=self.win
        with wave.open(str(path),'wb') as audio:
            audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(44100)
            audio.writeframes(b'\0\0'*44100)
        w.imported={track.track_id:dict(path=str(path),size=0,time=0,added_ts=123)}
        prior=w.imported;record=prior[track.track_id];before=deepcopy(prior)
        original=imports.make_track(track.track_id,record);w.lib.tracks_by_id[track.track_id]=original
        self.assertTrue(w._save_state());manifest=w._data_file.read_bytes()
        with mock.patch.object(w._state_repository,'save',side_effect=OSError('generated metadata storage failure')), \
                mock.patch.object(w,'_invalidate_rows') as invalidate,mock.patch.object(w,'_reload_current_view') as reload:
            w._probe_import_metadata([track.track_id]);self.wait(lambda:w._import_tasks.pending==0)
        self.assertIs(w.imported,prior);self.assertIs(w.imported[track.track_id],record)
        self.assertEqual(w.imported,before);self.assertIs(w.lib.tracks_by_id[track.track_id],original)
        self.assertEqual(w._data_file.read_bytes(),manifest);invalidate.assert_not_called();reload.assert_not_called()
        def publish(_ids):
            current=StateRepository(w._data_file).load()['imported']
            self.assertEqual(current,w.imported);self.assertEqual(current[track.track_id]['time'],1)
            self.assertGreater(current[track.track_id]['size'],0)
            self.assertEqual(current[track.track_id]['added_ts'],123)
            self.assertTrue(current[track.track_id].get('file_bookmark'))
        with mock.patch.object(w,'_invalidate_rows',side_effect=publish) as invalidate, \
                mock.patch.object(w,'_reload_current_view') as reload:
            w._probe_import_metadata([track.track_id]);self.wait(lambda:w._import_tasks.pending==0)
        invalidate.assert_called_once_with([track.track_id]);reload.assert_called_once_with()
        self.assertEqual(w.lib.tracks_by_id[track.track_id].total_time,1)
        self.assertEqual(w.imported[track.track_id]['added_ts'],123)

    @staticmethod
    def _probe_wav(path, *, frames=44100, rate=44100):
        with wave.open(str(path),'wb') as audio:
            audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(rate)
            audio.writeframes(b'\0\0'*frames)

    def _changed_probe_file(self,kind,*,during=False,reimport=False):
        import os
        w=self.win;track=self.track('probe-epoch');path=track.path
        self._probe_wav(path);w.settings['analysis']=dict(automatic=False)
        w.imported={track.track_id:dict(path=str(path),size=path.stat().st_size,time=0,
            added_ts=123,file_bookmark='preserved earlier bookmark')}
        original=imports.make_track(track.track_id,w.imported[track.track_id]);w.lib.tracks_by_id[track.track_id]=original
        prior=w.imported;record=prior[track.track_id];before=deepcopy(prior)
        self.assertTrue(w._save_state());manifest=w._data_file.read_bytes();old=path.stat()
        def mutate():
            if kind=='replace':
                other=self.root/'replacement.wav';self._probe_wav(other,frames=88200);other.replace(path)
                self.assertNotEqual(path.stat().st_ino,old.st_ino)
            elif kind=='rewrite':
                self._probe_wav(path,rate=22050)
                os.utime(path,ns=(old.st_atime_ns,old.st_mtime_ns))
                now=path.stat();self.assertEqual((now.st_ino,now.st_size,now.st_mtime_ns),
                    (old.st_ino,old.st_size,old.st_mtime_ns))
                self.assertNotEqual(now.st_ctime_ns,old.st_ctime_ns)
            elif kind=='missing':path.unlink()
            elif kind=='link':
                other=self.root/'linked.wav';self._probe_wav(other,frames=88200)
                path.unlink();path.symlink_to(other)
            else:raise AssertionError('Unknown fixture mutation')
        probe=imports.probe
        def changed(candidate):
            value=probe(candidate);mutate();return value
        with mock.patch('soundbox.imports.probe',side_effect=changed if during else probe), \
                mock.patch.object(w,'_invalidate_rows') as invalidate, \
                mock.patch.object(w,'_reload_current_view') as reload:
            w._probe_import_metadata([track.track_id]);worker=next(iter(w._import_tasks._workers))
            self.assertTrue(worker.wait(5000));self.assertFalse(worker.isRunning())
            self.assertEqual(w._import_tasks.pending,1)
            if not during:mutate()
            self.wait(lambda:w._import_tasks.pending==0)
        self.assertTrue(w.imported is prior,'Stale probe replaced imported root')
        self.assertTrue(w.imported[track.track_id] is record,'Stale probe replaced imported record')
        self.assertTrue(w.imported==before,'Stale probe changed imported facts')
        self.assertTrue(w.lib.tracks_by_id[track.track_id] is original,'Stale probe replaced Track')
        self.assertTrue(w._data_file.read_bytes()==manifest,'Stale probe changed canonical state')
        invalidate.assert_not_called();reload.assert_not_called()
        if reimport:
            w._import_files([str(path)]);self.wait(lambda:w._import_tasks.pending==0)
            self.assertEqual(set(w.imported),{track.track_id})
            self.assertEqual(w.imported[track.track_id]['time'],2)
            self.assertEqual(w.imported[track.track_id]['size'],path.stat().st_size)
            self.assertEqual(w.imported[track.track_id]['added_ts'],123)
            self.assertEqual(w.lib.tracks_by_id[track.track_id].total_time,2)
            self.assertEqual(StateRepository(w._data_file).load()['imported'],w.imported)

    def test_joined_import_probe_cannot_publish_an_atomically_replaced_file(self):
        self._changed_probe_file('replace',reimport=True)

    def test_joined_import_probe_detects_same_inode_size_and_mtime_rewrite(self):
        self._changed_probe_file('rewrite')

    def test_import_probe_cannot_mix_facts_across_a_worker_side_replacement(self):
        self._changed_probe_file('replace',during=True)

    def test_joined_import_probe_preserves_records_when_file_disappears(self):
        self._changed_probe_file('missing')

    def test_joined_import_probe_refuses_a_leaf_link_replacement(self):
        self._changed_probe_file('link')

    def test_import_probe_keeps_unknown_duration_and_optional_bookmark_contract(self):
        w=self.win;track=self.track('unknown-header');path=track.path
        w.imported={track.track_id:dict(path=str(path),size=0,time=0,added_ts=123,file_bookmark='existing')}
        self.assertTrue(w._save_state())
        with mock.patch('soundbox.file_locations.create_bookmark',return_value=''):
            w._probe_import_metadata([track.track_id]);self.wait(lambda:w._import_tasks.pending==0)
        rec=w.imported[track.track_id]
        self.assertEqual((rec['time'],rec['size'],rec['added_ts'],rec['file_bookmark']),
                         (0,path.stat().st_size,123,'existing'))
        self.assertEqual(set(rec),{'path','time','size','added_ts','file_bookmark','audio_sha256'})
        self.assertEqual(rec['audio_sha256'],hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(StateRepository(w._data_file).load()['imported'],w.imported)

    def test_import_probe_publishes_only_unchanged_members_of_a_mixed_batch(self):
        w=self.win;stale=self.track('stale-probe');good=self.track('good-probe')
        self._probe_wav(stale.path);self._probe_wav(good.path,frames=132300)
        w.imported={t.track_id:dict(path=str(t.path),size=0,time=0,added_ts=123) for t in (stale,good)}
        prior=w.imported;old_record=prior[stale.track_id];self.assertTrue(w._save_state())
        def published(ids):
            self.assertEqual(ids,[good.track_id])
            self.assertEqual(StateRepository(w._data_file).load()['imported'],w.imported)
        with mock.patch.object(w,'_invalidate_rows',side_effect=published) as invalidate:
            w._probe_import_metadata([stale.track_id,good.track_id]);worker=next(iter(w._import_tasks._workers))
            self.assertTrue(worker.wait(5000));self.assertEqual(w._import_tasks.pending,1)
            replacement=self.root/'replaced-batch.wav';self._probe_wav(replacement,frames=88200)
            replacement.replace(stale.path)
            self.wait(lambda:w._import_tasks.pending==0)
        self.assertIs(w.imported[stale.track_id],old_record)
        self.assertIs(w.lib.tracks_by_id[stale.track_id],stale)
        self.assertEqual(w.imported[good.track_id]['time'],3)
        self.assertEqual(w.imported[good.track_id]['size'],good.path.stat().st_size)
        self.assertEqual(w.lib.tracks_by_id[good.track_id].total_time,3)
        invalidate.assert_called_once_with([good.track_id])

    def test_explicit_reimport_refreshes_complete_cached_details_without_losing_curation(self):
        w=self.win;track=self.track('known-details');path=track.path;self._probe_wav(path)
        w.settings['analysis']=dict(automatic=False)
        w.imported={track.track_id:dict(path=str(path),size=path.stat().st_size,time=1,added_ts=123)}
        w.lib.tracks_by_id[track.track_id]=imports.make_track(track.track_id,w.imported[track.track_id])
        w.custom={'Keep':[track.track_id]};w.titles[track.track_id]='Curated title'
        self.assertTrue(w._save_state());self._probe_wav(path,frames=88200)
        w.table.files_dropped.emit('',[str(path)])
        self.wait(lambda:getattr(getattr(w,'_import_tasks',None),'pending',0)==0)
        self.assertEqual(set(w.imported),{track.track_id})
        self.assertEqual((w.imported[track.track_id]['time'],w.imported[track.track_id]['size']),
                         (2,path.stat().st_size))
        self.assertEqual(w.imported[track.track_id]['added_ts'],123)
        self.assertEqual(w.custom,{'Keep':[track.track_id]});self.assertEqual(w.titles[track.track_id],'Curated title')
        self.assertEqual(w.lib.tracks_by_id[track.track_id].total_time,2)
        saved=StateRepository(w._data_file).load()
        self.assertEqual(saved['imported'],w.imported);self.assertEqual(saved['custom'],w.custom)
        self.assertEqual(saved['title_overrides'],w.titles)
        self.assertEqual(saved['imported'][track.track_id]['audio_sha256'],hashlib.sha256(path.read_bytes()).hexdigest())

    def test_analysis_disabled_import_saves_original_digest_then_real_fix_links_relocates_it(self):
        w=self.win;path=self.root/'original.wav';self._probe_wav(path)
        w.settings['analysis']=dict(automatic=False)
        expected=hashlib.sha256(path.read_bytes()).hexdigest()
        gui=threading.get_ident();hash_threads=[];digest=imports._payload_digest
        def observed_hash(*args,**options):
            hash_threads.append(threading.get_ident())
            return digest(*args,**options)
        with mock.patch.object(imports,'_payload_digest',side_effect=observed_hash):
            w.table.files_dropped.emit('',[str(path)])
            self.wait(lambda:getattr(getattr(w,'_import_tasks',None),'pending',0)==0)
        self.assertEqual(len(w.imported),1)
        tid=next(iter(w.imported));saved=StateRepository(w._data_file).load()['imported']
        self.assertEqual(saved[tid]['audio_sha256'],expected)
        self.assertTrue(hash_threads);self.assertNotIn(gui,hash_threads)
        self.assertEqual(w.settings.get(analysis_jobs.KEY,[]),[])
        # Reconstruct the durable record before searching. No hash is manually
        # seeded and no analysis component or native Locator is involved.
        w.imported=saved;w.custom={'Keep':[tid]};w.titles[tid]='Curated original'
        self.assertTrue(w._save_state())
        moved=self.root/'moved'/'renamed.wav';moved.parent.mkdir();path.rename(moved)
        w._fix_links([moved.parent])
        self.wait(lambda:w.imported[tid]['path']==str(moved))
        self.wait(lambda:not w._oneshots)
        reloaded=StateRepository(w._data_file).load()
        self.assertEqual(reloaded['imported'][tid]['audio_sha256'],expected)
        self.assertEqual(reloaded['imported'][tid]['path'],str(moved))
        self.assertEqual(reloaded['custom'],{'Keep':[tid]})
        self.assertEqual(reloaded['title_overrides'][tid],'Curated original')
        self.assertEqual(w.lib.tracks_by_id[tid].path,moved)

    def test_skipped_complete_file_duplicate_does_not_probe_details(self):
        w=self.win;track=self.track('skipped-details');path=track.path;self._probe_wav(path)
        w.settings['analysis']=dict(automatic=False)
        w.imported={track.track_id:dict(path=str(path),size=path.stat().st_size,time=1,added_ts=123)}
        w.custom={'Set':[track.track_id]};self.assertTrue(w._save_state());before=deepcopy(w.imported)
        self._probe_wav(path,frames=88200)
        with mock.patch.object(w,'_confirm_duplicate_add',return_value=False) as confirm, \
                mock.patch.object(w,'_probe_import_metadata') as probe:
            w.table.files_dropped.emit('Set',[str(path)])
        confirm.assert_called_once();probe.assert_not_called()
        self.assertEqual(w.imported,before);self.assertEqual(w.custom,{'Set':[track.track_id]})

    def test_accepted_new_membership_refreshes_complete_import_details(self):
        w=self.win;track=self.track('member-details');path=track.path;self._probe_wav(path)
        w.settings['analysis']=dict(automatic=False)
        w.imported={track.track_id:dict(path=str(path),size=path.stat().st_size,time=1,added_ts=123)}
        w.custom={'New':[]};self.assertTrue(w._save_state());self._probe_wav(path,frames=88200)
        w.table.files_dropped.emit('New',[str(path)])
        self.wait(lambda:getattr(getattr(w,'_import_tasks',None),'pending',0)==0)
        self.assertEqual(w.custom,{'New':[track.track_id]})
        self.assertEqual((w.imported[track.track_id]['time'],w.imported[track.track_id]['size']),
                         (2,path.stat().st_size))
        self.assertEqual(StateRepository(w._data_file).load()['imported'],w.imported)

    def test_explicit_native_only_file_drop_does_not_create_an_import_probe(self):
        w=self.win;path=self.root/'native.wav';self._probe_wav(path)
        track=Track('17','Native','Artist',path.as_uri(),bpm='140')
        w.lib.tracks_by_id={'17':track};w.imported={};w.settings['analysis']=dict(automatic=False)
        self.assertTrue(w._save_state())
        with mock.patch.object(w,'_probe_import_metadata') as probe:
            w.table.files_dropped.emit('',[str(path)])
        probe.assert_not_called();self.assertEqual(w.imported,{})
        self.assertIs(w.lib.tracks_by_id['17'],track)

    def test_collection_drop_is_visible_before_slow_metadata_and_clears_stale_search_sort(self):
        old = self.track('older')
        old.added_ts = 1
        self.win.model.set_rows([self.win._row_for(old)])
        self.win.search.setText('older')
        self.win.model.sort(0)
        files = [self.root / name for name in ('z-new.wav','y-new.wav')]
        for path in files: path.write_bytes(b'fixture')
        release = threading.Event(); self.addCleanup(release.set)
        def probe(path):
            release.wait(5)
            return dict(time=10,size=path.stat().st_size)
        with mock.patch('soundbox.imports.probe',side_effect=probe):
            self.win._import_files([str(p) for p in files])
            self.assertEqual(self.win.search.text(),'')
            self.assertEqual(self.win.model._sort,None)
            self.assertEqual({r['id'] for r in self.win.model._rows[:2]},set(self.win.imported))
            self.assertTrue(all(r['time']==0 for r in self.win.imported.values()))
            self.assertEqual(self.win._view_key,'sb:Collection')
            release.set()
            self.wait(lambda: all(r['time']==10 for r in self.win.imported.values()))

    def test_failed_import_save_never_admits_analysis_or_visible_unsaved_tracks(self):
        path = self.root / 'new.wav'; path.write_bytes(b'fixture')
        self.win.settings['analysis'] = dict(automatic=True)
        with mock.patch.object(self.win,'_save_state',return_value=False), \
                mock.patch.object(self.win,'_analyze_tracks') as analyze, \
                mock.patch.object(self.win,'_probe_import_metadata') as probe:
            self.win._import_files([str(path)])
        self.assertEqual(self.win.imported,{})
        self.assertEqual(self.win.lib.tracks_by_id,{})
        analyze.assert_not_called();probe.assert_not_called()
        missing=self.track('missing');missing.path.unlink()
        with mock.patch.object(self.win,'_flash_status') as status:
            self.assertFalse(self.win._queue_shared_import([missing],dict(kind='collection')))
            status.assert_called_once()

    def test_late_stat_failure_in_a_multi_file_drop_exposes_no_partial_import(self):
        w=self.win;existing=self.track('prior-import')
        w.imported={existing.track_id:dict(path=str(existing.path),time=0,size=existing.path.stat().st_size)}
        w.custom={'Existing':[existing.track_id]};self.assertTrue(w._save_state())
        before=w._data_file.read_bytes();imported=w.imported;custom=w.custom;tracks=dict(w.lib.tracks_by_id)
        first=self.root/'first.wav';second=self.root/'second.wav'
        first.write_bytes(b'generated first source');second.write_bytes(b'generated second source')
        allocate=imports.new_id;stat=Path.stat;allocated=[]
        def new_identity():
            identity=allocate();allocated.append(identity);return identity
        def storage(path,*args,**kwargs):
            if path==second and len(allocated)==2:raise OSError('generated disappearance after file admission checks')
            return stat(path,*args,**kwargs)
        with mock.patch('soundbox.imports.new_id',side_effect=new_identity), \
                mock.patch.object(Path,'stat',storage),mock.patch.object(w,'_save_state') as save, \
                mock.patch.object(w,'_probe_import_metadata') as probe, \
                mock.patch.object(w,'_refresh_custom') as refresh,mock.patch.object(w,'_flash_status') as status:
            w._import_files([str(first),str(second)],'Existing')
        self.assertEqual(len(allocated),2);self.assertIs(w.imported,imported);self.assertIs(w.custom,custom)
        self.assertEqual(w.lib.tracks_by_id,tracks);self.assertEqual(w._data_file.read_bytes(),before)
        save.assert_not_called();probe.assert_not_called();refresh.assert_not_called()
        self.assertIn('Couldn’t import files',status.call_args.args[0])
        self.assertIn('after file admission',status.call_args.args[0])
        self.assertTrue(w._save_state());self.assertEqual(w._data_file.read_bytes(),before)

    def _duplicate_finder_fixture(self):
        w=self.win;existing=self.track('duplicate-existing');later=self.track('later-membership')
        w.imported={existing.track_id:dict(path=str(existing.path),size=existing.path.stat().st_size,time=0)}
        w.custom={'Set':[existing.track_id]};w.settings['analysis']=dict(automatic=False)
        self.assertTrue(w._save_state())
        fresh=self.root/'new-duplicate-drop.wav';fresh.write_bytes(b'generated fresh import')
        return existing,later,fresh

    def _finder_drop_during_duplicate(self,paths,during,*,accept=True):
        from desktop.duplicate_dialog import DuplicateAddDialog
        failures=[];case=self
        class Dialog(DuplicateAddDialog):
            def __init__(self,*args,**kwargs):
                super().__init__(*args,**kwargs);QTimer.singleShot(0,self,self.run_during)
            def run_during(self):
                try:
                    case.assertIs(QApplication.activeModalWidget(),self);during()
                except BaseException as exc:failures.append(exc)
                finally:self.accept() if accept else self.reject()
        with mock.patch('desktop.duplicate_dialog.DuplicateAddDialog',Dialog):
            self.win.table.files_dropped.emit('Set',[str(path) for path in paths])
        if failures:raise failures[0]

    def test_ordinary_hard_link_without_private_archives_is_importable(self):
        w = self.win
        w.settings['analysis'] = dict(automatic=False)
        song = self.root / 'track.wav'
        song.write_bytes(b'ordinary')
        alias = self.root / 'existing link.wav'
        alias.hardlink_to(song)
        with mock.patch.object(w, '_probe_import_metadata'), mock.patch('desktop.app.QMessageBox.warning') as warning:
            w._import_files([str(alias)])
            warning.assert_not_called()
        self.assertEqual([row['path'] for row in w.imported.values()], [str(alias)])
        self.assertEqual(song.read_bytes(), b'ordinary')

    def test_archived_link_is_excluded_before_local_import(self):
        w = self.win
        w.settings['analysis'] = dict(automatic=False)
        private = w.tag_controller.data_root / 'media-conversion-originals' / 'op'
        private.mkdir(parents=True)
        original = private / 'original.wav'
        original.write_bytes(b'protected')
        alias = self.root / 'apparently-normal.wav'
        alias.hardlink_to(original)
        clean = self.root / 'ordinary.wav'
        clean.write_bytes(b'ordinary')
        with mock.patch.object(w, '_probe_import_metadata'), mock.patch.object(w, '_flash_status') as status:
            w._import_files([str(alias), str(clean)])
            self.assertIn('recovery', status.call_args.args[0].lower())
        self.assertEqual([r['path'] for r in w.imported.values()], [str(clean)])
        self.assertEqual(StateRepository(w._data_file).load()['imported'], w.imported)
        self.assertEqual(original.read_bytes(), b'protected')
        self.assertTrue(original.samefile(alias))

    def test_redirected_archive_refuses_backup_before_publication(self):
        w = self.win
        archive = self.root / 'external'
        archive.mkdir()
        original = archive / 'saved.wav'
        original.write_bytes(b'protected')
        private = w.tag_controller.data_root / 'wave-conversion-originals'
        private.symlink_to(archive, target_is_directory=True)
        with mock.patch.object(w, '_probe_import_metadata') as probe, mock.patch.object(w, '_save_state') as save, \
                mock.patch('desktop.app.QMessageBox.warning'), mock.patch.object(w, '_flash_status') as status:
            w._import_files([str(original)])
            save.assert_not_called()
            probe.assert_not_called()
            self.assertFalse(w.imported)
            self.assertIn('recovery', status.call_args.args[0].lower())
        self.assertEqual(original.read_bytes(), b'protected')

    def test_drop_excludes_private_stages_and_originals_but_keeps_hidden_music(self):
        from uuid import uuid4
        w = self.win
        w.settings['analysis'] = dict(automatic=False)
        folder = self.root / 'drop'
        folder.mkdir()
        clean = folder / '.demo.wav'
        clean.write_bytes(b'ordinary audio')
        protected = []
        for kind in ('wave', 'media'):
            stage = folder / f'.soundbox-{kind}-{uuid4()}.wav'
            backup = w.tag_controller.data_root / f'{kind}-conversion-originals' / 'op' / 'original.wav'
            backup.parent.mkdir(parents=True)
            for path in (stage, backup):
                path.write_bytes(b'preserve')
                protected.append(path)
        with mock.patch.object(w, '_probe_import_metadata') as probe, \
                mock.patch('desktop.app.QMessageBox.warning') as warning:
            w._import_files([str(p) for p in protected])
            warning.assert_called_once()
            self.assertFalse(w.imported)
            probe.assert_not_called()
            w._import_files([str(folder)])
            self.wait(lambda: not w._import_tasks.pending)
            self.assertEqual([rec['path'] for rec in w.imported.values()], [str(clean)])
            self.assertEqual(StateRepository(w._data_file).load()['imported'], w.imported)
            self.assertTrue(all(p.read_bytes() == b'preserve' for p in protected))

    def test_duplicate_confirmation_cannot_redirect_a_fresh_drop_to_a_stage(self):
        self._redirect_drop_during_confirmation(fresh_drop=True)

    def test_duplicate_confirmation_cannot_redirect_existing_only_to_a_stage(self):
        self._redirect_drop_during_confirmation(fresh_drop=False)

    def test_duplicate_confirmation_cannot_queue_existing_stage_for_registration(self):
        w = self.win
        w.lib = Library({}, [], self.root/'master.db', source_kind='rekordbox-db', source_library_id='123')
        w._rekordbox_source_verified = True
        w.tag_controller.configure(w.lib, True)
        self._redirect_drop_during_confirmation(fresh_drop=False)

    def _redirect_drop_during_confirmation(self, *, fresh_drop):
        w = self.win
        existing, _later, fresh = self._duplicate_finder_fixture()
        selected = [existing.path, fresh] if fresh_drop else [existing.path]
        target = selected[-1]
        stage = self.root / '.soundbox-wave-123.wav'
        stage.write_bytes(b'preserve')
        before = w._data_file.read_bytes()
        owners = deepcopy((w.imported, w.custom, w.settings.get(shared_imports.KEY), w.settings.get(analysis_jobs.KEY)))
        def redirect():
            target.rename(self.root / 'previous.wav')
            target.symlink_to(stage)
        with mock.patch.object(w, '_probe_import_metadata') as probe, \
                mock.patch.object(w.shared_import_controller, 'schedule'):
            self._finder_drop_during_duplicate(selected, redirect)
            self.assertTrue(target.is_symlink())
            self.assertEqual(w._data_file.read_bytes(), before)
            self.assertEqual((w.imported, w.custom, w.settings.get(shared_imports.KEY),
                              w.settings.get(analysis_jobs.KEY)), owners)
            probe.assert_not_called()
        self.assertEqual(stage.read_bytes(), b'preserve')

    def test_finder_duplicate_modal_keeps_unaccepted_imports_out_of_nested_saves(self):
        existing,_later,fresh=self._duplicate_finder_fixture();w=self.win
        before=deepcopy(w.imported);prior=w.imported
        def nested_save():
            self.assertEqual(w.imported,before);self.assertIs(w.imported,prior)
            w.settings['modal_note']='later preference';self.assertTrue(w._save_state())
            self.assertEqual(StateRepository(w._data_file).load()['imported'],before)
        with mock.patch.object(w,'_probe_import_metadata'),mock.patch.object(w,'_resume_analysis_jobs'):
            self._finder_drop_during_duplicate([existing.path,fresh],nested_save)
        self.assertEqual(len(w.imported),2)
        self.assertEqual(StateRepository(w._data_file).load()['imported'],w.imported)

    def test_finder_duplicate_modal_cannot_overwrite_queued_membership(self):
        existing, _later, fresh = self._duplicate_finder_fixture()
        w = self.win
        before = deepcopy(w.imported)
        def remove():
            w._remove_from_custom('Set', [existing.track_id])
            self.assertEqual(w._state_committer.local.projected_playlist('Set'), ())
        with mock.patch.object(w, '_probe_import_metadata') as probe, mock.patch.object(w, '_resume_analysis_jobs'):
            self._finder_drop_during_duplicate([existing.path, fresh], remove)
        self.assertEqual(w.imported, before)
        probe.assert_not_called()
        local = w._state_committer.local
        self.wait(lambda: not local.pending or local.error is not None)
        self.assertIsNone(local.error)
        state = StateRepository(w._data_file).load()
        self.assertEqual(state['custom'], {'Set': []})
        self.assertEqual(state['imported'], before)

    def test_finder_cannot_bypass_pending_add_then_remove_with_same_final_membership(self):
        existing, later, fresh = self._duplicate_finder_fixture()
        w = self.win
        w._prep_source_occurrence()
        before = deepcopy(w.imported)
        def during_prompt():
            w._on_tracks_dropped('Set', [later.track_id])
            w._remove_from_custom('Set', [later.track_id])
            self.assertEqual(w._state_committer.local.projected_playlist('Set'), (existing.track_id,))
        with mock.patch.object(w, '_probe_import_metadata') as probe, mock.patch.object(w, '_resume_analysis_jobs'):
            self._finder_drop_during_duplicate([existing.path, fresh], during_prompt)
        self.assertEqual(w.imported, before)
        probe.assert_not_called()
        self.assertTrue(w._state_committer.local.flush())
        state = StateRepository(w._data_file).load()
        self.assertEqual(state['custom'], {'Set': [existing.track_id]})
        self.assertEqual(state['imported'], before)

    def test_finder_duplicate_modal_preserves_later_durable_membership(self):
        existing,later,fresh=self._duplicate_finder_fixture();w=self.win
        before=deepcopy(w.imported);root=w.custom;bag=root['Set'];expected=[]
        def newer():
            bag.append(later.track_id);self.assertTrue(w._save_state())
            expected.append(StateRepository(w._data_file).load())
        with mock.patch.object(w,'_probe_import_metadata') as probe, \
                mock.patch.object(w,'_resume_analysis_jobs'),mock.patch.object(w,'_flash_status') as status:
            self._finder_drop_during_duplicate([existing.path,fresh],newer)
        self.assertIs(w.custom,root);self.assertIs(w.custom['Set'],bag)
        self.assertEqual(bag,[existing.track_id,later.track_id]);self.assertEqual(w.imported,before)
        self.assertEqual(StateRepository(w._data_file).load(),expected[0]);probe.assert_not_called()
        self.assertFalse(any('Imported ' in call.args[0] for call in status.call_args_list))

    def test_finder_duplicate_skip_keeps_existing_once_and_saves_new_song_before_refresh(self):
        existing,_later,fresh=self._duplicate_finder_fixture();w=self.win
        before=deepcopy(w.imported)
        def publish():
            saved=StateRepository(w._data_file).load()
            self.assertEqual(saved['imported'],w.imported);self.assertEqual(saved['custom'],w.custom)
        with mock.patch.object(w,'_probe_import_metadata') as probe, \
                mock.patch.object(w,'_resume_analysis_jobs'),mock.patch.object(w,'_refresh_custom',side_effect=publish):
            self._finder_drop_during_duplicate([existing.path,fresh],lambda:self.assertEqual(w.imported,before),accept=False)
        fresh_id=next(tid for tid in w.imported if tid!=existing.track_id)
        self.assertEqual(w.custom['Set'],[existing.track_id,fresh_id]);probe.assert_called_once_with([fresh_id])

    def test_finder_duplicate_save_failure_retains_later_queue_and_exact_current_owners(self):
        existing,later,fresh=self._duplicate_finder_fixture();w=self.win;owners=[];stored=[]
        w.settings['analysis']=dict(automatic=True,bpm=True,key=False)
        save=w._state_repository.save
        def newer():
            w.settings[analysis_jobs.KEY]=analysis_jobs.admit([],w.lib,[later],dict(bpm=True,key=False))
            self.assertTrue(w._save_state())
            owners.append((w.imported,w.custom,w.custom['Set'],w.settings[analysis_jobs.KEY]))
            stored.append(StateRepository(w._data_file).load())
        def storage(changes):
            if owners:raise OSError('generated import save failure after nested edit')
            return save(changes)
        with mock.patch.object(w._state_repository,'save',side_effect=storage), \
                mock.patch.object(w,'_probe_import_metadata') as probe, \
                mock.patch.object(w,'_resume_analysis_jobs'),mock.patch.object(w,'_refresh_custom') as refresh:
            self._finder_drop_during_duplicate([existing.path,fresh],newer)
        previous,custom,bag,jobs=owners[0]
        self.assertIs(w.imported,previous);self.assertIs(w.custom,custom);self.assertIs(w.custom['Set'],bag)
        self.assertIs(w.settings[analysis_jobs.KEY],jobs)
        self.assertEqual(StateRepository(w._data_file).load(),stored[0]);probe.assert_not_called();refresh.assert_not_called()

    def test_finder_duplicate_success_appends_to_later_analysis_queue(self):
        existing,later,fresh=self._duplicate_finder_fixture();w=self.win
        w.settings['analysis']=dict(automatic=True,bpm=True,key=False)
        def newer():
            w.settings[analysis_jobs.KEY]=analysis_jobs.admit([],w.lib,[later],dict(bpm=True,key=False))
            self.assertTrue(w._save_state())
        with mock.patch.object(w,'_probe_import_metadata'),mock.patch.object(w,'_resume_analysis_jobs'):
            self._finder_drop_during_duplicate([existing.path,fresh],newer)
        fresh_id=next(tid for tid in w.imported if tid!=existing.track_id)
        self.assertEqual(w.custom['Set'],[existing.track_id,existing.track_id,fresh_id])
        self.assertEqual([job['track_id'] for job in w.settings[analysis_jobs.KEY]],[later.track_id,fresh_id])
        self.assertEqual(StateRepository(w._data_file).load()['settings'][analysis_jobs.KEY],w.settings[analysis_jobs.KEY])

    def test_finder_duplicate_refuses_path_already_admitted_by_a_nested_collection_import(self):
        existing,_later,fresh=self._duplicate_finder_fixture();w=self.win;owners=[];stored=[]
        def newer():
            w._import_files([str(fresh)])
            fresh_id=next(tid for tid,rec in w.imported.items() if rec['path']==str(fresh))
            owners.append((w.imported,w.custom,fresh_id));stored.append(StateRepository(w._data_file).load())
        with mock.patch.object(w,'_probe_import_metadata') as probe,mock.patch.object(w,'_resume_analysis_jobs'):
            self._finder_drop_during_duplicate([existing.path,fresh],newer)
        imported,custom,fresh_id=owners[0]
        self.assertIs(w.imported,imported);self.assertIs(w.custom,custom)
        self.assertEqual(w.custom['Set'],[existing.track_id]);self.assertEqual(len(w.imported),2)
        self.assertEqual(StateRepository(w._data_file).load(),stored[0]);probe.assert_called_once_with([fresh_id])

    def test_finder_duplicate_refuses_source_adoption_and_restore_changes_without_staging(self):
        existing,_later,fresh=self._duplicate_finder_fixture();w=self.win
        before=StateRepository(w._data_file).load();prior=w.imported;custom=w.custom
        changes=(lambda:setattr(w,'lib',replace(w.lib,source='replacement-source')),
                 lambda:setattr(w.unification_controller,'state',lambda:dict(customs_done=True,
                     nodes={'custom:Set':dict(id='42',uuid='native')})),
                 lambda:setattr(w._state_repository.area,'generation',w._state_repository.area.generation+1))
        for change in changes:
            with self.subTest(change=changes.index(change)), \
                    mock.patch.object(w,'_probe_import_metadata') as probe, \
                    mock.patch.object(w,'_resume_analysis_jobs'),mock.patch.object(w,'_refresh_custom') as refresh:
                self._finder_drop_during_duplicate([existing.path,fresh],change)
                self.assertIs(w.imported,prior);self.assertIs(w.custom,custom)
                self.assertEqual(StateRepository(w._data_file).load(),before)
                probe.assert_not_called();refresh.assert_not_called()

    def test_direct_native_playlist_file_drop_captures_target_and_both_collection_membership(self):
        from test_ui_source_playlists import native_catalog
        self.win.lib=Library({},[Playlist('List',[],[],'1000')],self.root/'master.db',
            source_kind='rekordbox-db',source_library_id='123',source_playlist_catalog=native_catalog())
        self.win._rekordbox_source_verified=True;self.win.tag_controller.configure(self.win.lib,True)
        self.win.settings['analysis']=dict(automatic=False)
        path=self.root/'new.wav';path.write_bytes(b'fixture')
        with mock.patch.object(self.win,'_probe_import_metadata'):
            self.win._native_import_files('1000',[str(path)])
        job=self.win.settings[shared_imports.KEY][0];tid=next(iter(self.win.imported))
        self.assertEqual(job['destination']['id'],'1000');self.assertFalse(job['preferences']['automatic'])
        self.assertEqual(job['tracks'],[dict(id=tid,path=str(path))])
        self.assertEqual([t.track_id for t in self.win._collection_tracks()],[tid])
        self.assertEqual(self.win._native_presentation().playlists[0].keys,[tid])
        self.assertEqual(self.win.lib.playlists[0].keys,[])
        saved=StateRepository(self.win._data_file).load()
        self.assertEqual(saved['settings'][shared_imports.KEY],[job])

    def test_collection_finder_drop_survives_source_refresh_deleting_hovered_row(self):
        self.win.lib=Library({},[],self.root/'master.db',source_kind='rekordbox-db',source_library_id='123')
        self.win._rekordbox_source_verified=True;self.win.tag_controller.configure(self.win.lib,True)
        self.win.settings['analysis']=dict(automatic=False)
        self.win._refresh_custom();self.win.show();self.app.processEvents()
        tree=self.win.sb_tree
        tree._set_hover(tree.topLevelItem(0))
        self.win._refresh_custom()  # native readback deletes the hovered item
        path=self.root/'collection.wav';path.write_bytes(b'fixture')
        md=QMimeData();md.setUrls([QUrl.fromLocalFile(str(path))])
        point=QPointF(tree.visualItemRect(tree.topLevelItem(0)).center())
        event=QDropEvent(point,Qt.CopyAction,md,Qt.LeftButton,Qt.NoModifier)
        with mock.patch.object(self.win,'_probe_import_metadata'):
            tree.dropEvent(event)
        self.assertTrue(event.isAccepted())
        saved=StateRepository(self.win._data_file).load()
        self.assertEqual(len(saved['imported']),1)
        job=saved['settings'][shared_imports.KEY][0]
        self.assertEqual(job['destination'],dict(kind='collection'))
        self.assertFalse(job['preferences']['automatic'])
        self.assertEqual(job['tracks'][0]['path'],str(path))

    def test_bare_native_identity_keeps_completed_grid_and_cue_drafts_editable_without_reanalysis(self):
        track=self.track('registered');record=self.result(track);key=analysis.result_key(track.path)
        self.win.settings['analysis_results']={key:record};pb=self.load(track,record)
        self.assertTrue(self.win._save_state())
        native=replace(track,imported=False,source_native_id='42',source_uuid='native-uuid',source_cues=[])
        self.win.lib.tracks_by_id[track.track_id]=native
        self.win.tag_controller.configure(self.win.lib,False);self.win.grid_controller.configure()
        self.assertTrue(self.win.grid_controller.is_local(track.track_id))
        with mock.patch.object(pb.player,'set_grid'),mock.patch.object(pb,'_update_transport'), \
                mock.patch.object(self.win,'_analyze_tracks') as analyze:
            self.assertTrue(self.win._edit_grid('shift',1))
            self.assertTrue(self.win._edit_local_cue(native,'memory',0,'add',500))
            analyze.assert_not_called()
        self.wait(lambda:not self.win.prep_controller.admission_pending)
        self.assertFalse(self.win.prep_controller.admission_error)
        after=self.win.settings['analysis_results'][key]
        self.assertEqual(after['sha256'],record['sha256']);self.assertEqual(after['beats'],record['beats'])
        self.assertEqual(local_grid.effective_result(after)['beats'][0][1],1)
        self.assertEqual(local_cues.cues(after)[0]['position_ms'],500)
        self.assertEqual(self.win.lib.tracks_by_id[track.track_id].native_id,'42')
        with mock.patch.object(pb,'clear_live_grid') as clear:
            self.win._apply_loaded_library()
            clear.assert_not_called()
        self.assertEqual(local_grid.effective_result(self.win.settings['analysis_results'][key])['beats'][0][1],1)

    def test_import_prep_is_durable_while_publication_refresh_and_device_work_are_busy(self):
        track=self.track('immediate');record=self.result(track);key=analysis.result_key(track.path)
        self.win.settings['analysis_results']={key:record};pb=self.load(track,record)
        self.assertTrue(self.win._save_state())
        native=replace(track,imported=False,source_native_id='42',source_uuid='native-uuid',source_cues=[])
        self.win.lib.tracks_by_id[track.track_id]=native
        self.win.tag_controller.configure(self.win.lib,False)
        self.win.tag_controller.busy=True;self.win.tag_controller._busy_kind='analysis'
        self.win._refresh_worker=object()
        with mock.patch.object(self.win,'_device_operation_owned',return_value=True), \
                mock.patch.object(pb.player,'set_grid'),mock.patch.object(pb,'_update_transport'), \
                mock.patch.object(pb,'capture_cue_position',return_value=1234):
            self.win._sync_grid();self.win._sync_cue_editing()
            self.assertTrue(all(b.isEnabled() for b in self.win.grid_edit_buttons))
            self.assertTrue(pb.cue_panel._editable)
            self.assertTrue(self.win._edit_grid('shift',1))
            self.assertTrue(self.win._edit_cue('hot',0,'add'))
        self.assertEqual(pb.cue_panel._cues['hot'][0]['position_ms'],1234)
        self.win.tag_controller.busy=False;self.win._refresh_worker=None
        self.wait(lambda:not self.win.prep_controller.admission_pending)
        self.assertFalse(self.win.prep_controller.admission_error)
        saved=StateRepository(self.win._data_file).load()['settings']
        self.assertEqual(len(saved['pending_prep_edits'][0]['operations']),2)
        self.assertEqual(saved['pending_prep_edits'][0]['cues'][0]['position_ms'],1234)
        self.assertEqual(saved['analysis_results'][key]['beats'],record['beats'])
        self.assertEqual(local_grid.effective_result(saved['analysis_results'][key])['beats'][0][1],1)
        # Initial publication can acquire a native analysis path before the newer
        # intents finish; it must not disable controls or replace their display.
        self.win.lib.tracks_by_id[track.track_id]=replace(native,source_analysis_path='/synthetic/ANLZ.DAT')
        self.assertTrue(self.win.grid_controller.is_local(track.track_id))
        self.assertEqual(self.win.prep_controller.grid_view(track.track_id)[0][0][1],1)

    def test_prep_before_detector_completion_is_retained_when_real_result_arrives(self):
        track=self.track('before-detection');record=self.result(track);pb=self.load(track,record)
        self.assertNotIn(analysis.result_key(track.path),self.win.settings.get('analysis_results',{}))
        with mock.patch.object(pb.player,'set_grid'),mock.patch.object(pb,'_update_transport'):
            self.assertTrue(self.win._edit_grid('shift',1))
            self.assertTrue(self.win._edit_local_cue(track,'hot',0,'add',777))
        self.wait(lambda:not self.win.prep_controller.admission_pending)
        self.assertFalse(self.win.prep_controller.admission_error)
        bound=self.win.prep_controller.attach_result(track,record)
        self.assertEqual(local_grid.effective_result(bound)['beats'][0][1],1)
        self.assertEqual(local_cues.cues(bound)[0]['position_ms'],777)
        self.assertEqual(bound['sha256'],record['sha256'])
        saved=StateRepository(self.win._data_file).load()['settings']['pending_prep_edits']
        self.assertEqual(saved[0]['cues'][0]['position_ms'],777)

    def test_queued_cue_keeps_new_detector_binding_and_exact_operation_ids(self):
        track=self.track('queued-binding');record=self.result(track);pb=self.load(track,record)
        key=analysis.result_key(track.path);controller=self.win.prep_controller
        with mock.patch.object(pb.player,'set_grid'),mock.patch.object(pb,'_update_transport'):
            self.assertTrue(self.win._edit_grid('shift',1))
            self.wait(lambda:not controller.admission_pending)
            self.assertFalse(controller.admission_error)
            self.addCleanup(setattr,self.win.tag_controller,'busy',False)
            self.win.tag_controller.busy=True
            self.assertTrue(self.win._edit_local_cue(track,'hot',0,'add',777))
        intended=deepcopy(controller.state_lane.queue[-1]['job']['operations'])
        bound=controller.attach_result(track,record)
        self.win.settings['analysis_results']={key:bound}
        self.assertTrue(self.win._save_state())
        self.assertEqual(controller.job(track.track_id)['sha256'],record['sha256'])
        self.assertEqual(pb.cue_panel._cues['hot'][0]['position_ms'],777)
        self.win.tag_controller.busy=False
        self.wait(lambda:not controller.admission_pending)
        self.assertFalse(controller.admission_error)
        saved=StateRepository(self.win._data_file).load()['settings']
        job=saved['pending_prep_edits'][0]
        self.assertEqual(job['operations'],intended)
        self.assertEqual((job['sha256'],job['epoch']),(record['sha256'],record['epoch']))
        self.assertEqual(local_cues.cues(saved['analysis_results'][key])[0]['position_ms'],777)
        self.assertEqual(local_grid.effective_result(saved['analysis_results'][key])['beats'][0][1],1)

    def test_queued_cue_keeps_verified_cloud_epoch_and_cleared_identity_hold(self):
        track=self.track('queued-renewal');record=self.result(track);pb=self.load(track,record)
        key=analysis.result_key(track.path);controller=self.win.prep_controller
        self.win.settings['analysis_results']={key:record}
        self.assertTrue(self.win._save_state())
        track.path.chmod(0o600)
        self.assertNotEqual(analysis.identity(track.path.stat()),record['epoch'])
        with mock.patch.object(pb.player,'set_grid'),mock.patch.object(pb,'_update_transport'):
            self.assertTrue(self.win._edit_grid('shift',1))
            self.wait(lambda:not controller.admission_pending)
            self.assertFalse(controller.admission_error)
            self.win.tag_controller.busy=True
            try:
                self.assertTrue(self.win._edit_local_cue(track,'hot',0,'add',777))
                intended=deepcopy(controller.state_lane.queue[-1]['job']['operations'])
                self.assertTrue(controller.state_lane.queue[-1]['job']['identity_pending'])
                def verified(work,completed):
                    completed(SimpleNamespace(result=work(),error=''))
                    return True
                with mock.patch.object(controller.tags,'run_prep_job',side_effect=verified):
                    controller._check_identity(deepcopy(controller.job(track.track_id)),self.win.lib,track)
            finally:
                # This fixture owns the fake source hold. Release it even if a
                # proof assertion fails so normal shutdown can drain its lane.
                self.win.tag_controller.busy=False
        self.wait(lambda:not controller.admission_pending)
        self.assertFalse(controller.admission_error)
        renewed=deepcopy(controller.job(track.track_id))
        self.assertNotIn('identity_pending',renewed)
        self.assertEqual(renewed['epoch'],analysis.identity(track.path.stat()))
        job=StateRepository(self.win._data_file).load()['settings']['pending_prep_edits'][0]
        self.assertEqual(job['operations'],intended)
        self.assertEqual((job['sha256'],job['epoch']),(renewed['sha256'],renewed['epoch']))
        self.assertNotIn('identity_pending',job)

    def test_queued_cue_cannot_borrow_identity_from_retargeted_same_job(self):
        track=self.track('queued-other-binding');record=self.result(track);pb=self.load(track,record)
        controller=self.win.prep_controller
        with mock.patch.object(pb.player,'set_grid'),mock.patch.object(pb,'_update_transport'):
            self.assertTrue(self.win._edit_grid('shift',1))
            self.wait(lambda:not controller.admission_pending)
            self.assertFalse(controller.admission_error)
            self.addCleanup(setattr,self.win.tag_controller,'busy',False)
            self.win.tag_controller.busy=True
            self.assertTrue(self.win._edit_local_cue(track,'hot',0,'add',777))
        before=self.win.settings['pending_prep_edits']
        changed=deepcopy(before);changed[0].update(path=str(track.path.with_name('foreign.wav')),sha256='b'*64)
        self.win.settings['pending_prep_edits']=changed
        row=controller.state_lane.queue[-1]
        try:
            with self.assertRaisesRegex(ValueError,'different source'):
                controller.state_lane._compose(row)
            self.assertEqual(row['job']['sha256'],'')
        finally:
            self.win.settings['pending_prep_edits']=before
            self.win.tag_controller.busy=False
        self.wait(lambda:not controller.admission_pending)
        self.assertFalse(controller.admission_error)
        self.assertEqual(controller.job(track.track_id)['sha256'],'')

    def test_detector_completion_waits_for_queued_cue_and_preserves_loaded_markers(self):
        track=self.track('detector-queued');record=self.result(track);pb=self.load(track,record)
        key=analysis.result_key(track.path);controller=self.win.prep_controller
        with mock.patch.object(pb.player,'set_grid'),mock.patch.object(pb,'_update_transport'):
            self.assertTrue(self.win._edit_grid('shift',1))
        worker=self.completed_analysis(track,record)
        self.win.tag_controller.busy=True
        self.assertTrue(self.win._edit_local_cue(track,'hot',0,'add',777))
        intended=deepcopy(controller.state_lane.queue[-1]['job']['operations'])
        with mock.patch.object(self.win.native_analysis_controller,'discover'), \
                mock.patch('desktop.analysis.analysis.analyze') as detect:
            self.win._analysis_retired(worker)
            self.assertIsNotNone(self.win._analysis_worker)
            self.assertNotIn(key,self.win.settings.get('analysis_results',{}))
            self.assertEqual(pb.cue_panel._cues['hot'][0]['position_ms'],777)
            self.win.tag_controller.busy=False
            self.wait(lambda:self.win._analysis_worker is None and not controller.admission_pending)
            detect.assert_not_called()
        saved=StateRepository(self.win._data_file).load()['settings']
        self.assertEqual(saved[analysis_jobs.KEY],[])
        self.assertEqual(saved['pending_prep_edits'][0]['operations'],intended)
        self.assertEqual(saved['pending_prep_edits'][0]['sha256'],record['sha256'])
        self.assertEqual(local_grid.effective_result(saved['analysis_results'][key])['beats'][0][1],1)
        self.assertEqual(local_cues.cues(saved['analysis_results'][key])[0]['position_ms'],777)
        self.assertEqual(pb.cue_panel._cues['hot'][0]['position_ms'],777)

    def test_detector_completion_waits_for_active_cue_ack_without_redetection(self):
        track=self.track('detector-active');record=self.result(track);pb=self.load(track,record)
        key=analysis.result_key(track.path);controller=self.win.prep_controller
        with mock.patch.object(pb.player,'set_grid'),mock.patch.object(pb,'_update_transport'):
            self.assertTrue(self.win._edit_grid('shift',1))
        worker=self.completed_analysis(track,record)
        entered,release=threading.Event(),threading.Event();self.addCleanup(release.set)
        commit=self.win._state_repository.commit_patch
        def held(patch):
            entered.set()
            if not release.wait(5):raise RuntimeError('held canonical fixture timed out')
            return commit(patch)
        with mock.patch.object(self.win._state_repository,'commit_patch',side_effect=held), \
                mock.patch.object(self.win.native_analysis_controller,'discover'), \
                mock.patch('desktop.analysis.analysis.analyze') as detect:
            self.assertTrue(self.win._edit_local_cue(track,'hot',0,'add',777))
            self.wait(entered.is_set)
            self.assertTrue(self.win._state_publication)
            self.win._analysis_retired(worker)
            self.assertIsNotNone(self.win._analysis_worker)
            self.assertNotIn(key,self.win.settings.get('analysis_results',{}))
            self.assertEqual(pb.cue_panel._cues['hot'][0]['position_ms'],777)
            release.set()
            self.wait(lambda:self.win._analysis_worker is None and not controller.admission_pending)
            detect.assert_not_called()
        saved=StateRepository(self.win._data_file).load()['settings']
        self.assertEqual(saved[analysis_jobs.KEY],[])
        self.assertFalse(controller.admission_error)
        self.assertEqual(len(saved['pending_prep_edits'][0]['operations']),2)
        self.assertEqual(saved['pending_prep_edits'][0]['sha256'],record['sha256'])
        self.assertEqual(local_grid.effective_result(saved['analysis_results'][key])['beats'][0][1],1)
        self.assertEqual(local_cues.cues(saved['analysis_results'][key])[0]['position_ms'],777)

    def test_real_detector_thread_retires_before_deferred_result_publication(self):
        from desktop.analysis import _CompletedAnalysis
        from shiboken6 import isValid
        track=self.track('detector-retired-thread');record=self.result(track);pb=self.load(track,record)
        key=analysis.result_key(track.path);controller=self.win.prep_controller
        detecting,finish_detector,committing,finish_commit=(threading.Event() for _ in range(4))
        self.addCleanup(finish_detector.set);self.addCleanup(finish_commit.set)
        calls=[]
        def detector(*_args,**_kwargs):
            calls.append(True);detecting.set()
            if not finish_detector.wait(5):raise RuntimeError('detector fixture timed out')
            return record
        commit=self.win._state_repository.commit_patch
        def held(patch):
            committing.set()
            if not finish_commit.wait(5):raise RuntimeError('canonical fixture timed out')
            return commit(patch)
        self.win.settings['analysis']=dict(bpm=True,key=False,first_cue=False)
        with mock.patch('desktop.analysis.analysis.analyze',side_effect=detector), \
                mock.patch.object(self.win.native_analysis_controller,'discover'), \
                mock.patch.object(pb.player,'set_grid'),mock.patch.object(pb,'_update_transport'):
            self.win._analyze_tracks([track.track_id], automatic=True);self.wait(detecting.is_set)
            original_thread=self.win._analysis_worker
            self.assertTrue(self.win._edit_grid('shift',1))
            with mock.patch.object(self.win._state_repository,'commit_patch',side_effect=held):
                self.assertTrue(self.win._edit_local_cue(track,'hot',0,'add',777))
                self.wait(committing.is_set)
                finish_detector.set()
                self.wait(lambda:self.win._analysis_owner.pending==0
                    and isinstance(self.win._analysis_worker,_CompletedAnalysis))
                self.assertTrue(self.win._state_publication)
                self.assertNotIn(key,self.win.settings.get('analysis_results',{}))
                if isValid(original_thread):
                    self.app.sendPostedEvents(original_thread,QEvent.DeferredDelete)
                self.assertFalse(isValid(original_thread))
                # Only the detached Python completion is used from this point.
                finish_commit.set()
                self.wait(lambda:self.win._analysis_worker is None and not controller.admission_pending)
        saved=StateRepository(self.win._data_file).load()['settings']
        self.assertEqual(len(calls),1)
        self.assertEqual(saved[analysis_jobs.KEY],[])
        self.assertEqual(saved['pending_prep_edits'][0]['sha256'],record['sha256'])
        self.assertEqual(len(saved['pending_prep_edits'][0]['operations']),2)
        self.assertEqual(local_grid.effective_result(saved['analysis_results'][key])['beats'][0][1],1)
        self.assertEqual(local_cues.cues(saved['analysis_results'][key])[0]['position_ms'],777)
        self.assertEqual(pb.cue_panel._cues['hot'][0]['position_ms'],777)

    def deferred_detector_stop(self, *, owner=False):
        track=self.track('detector-owner-stop' if owner else 'detector-event-stop')
        record=self.result(track);self.load(track,record)
        key=analysis.result_key(track.path);controller=self.win.prep_controller
        worker=self.completed_analysis(track,record)
        self.win.tag_controller.busy=True
        self.assertTrue(self.win._edit_local_cue(track,'hot',0,'add',777))
        self.win._analysis_retired(worker);completion=self.win._analysis_worker
        before=self.win._data_file.read_bytes()
        if owner:self.win._analysis_owner.stop()
        else:completion.stop.set()
        self.win.tag_controller.busy=False
        self.wait(lambda:not controller.admission_pending)
        cue_checkpoint=StateRepository(self.win._data_file).load()
        self.win._analysis_retired(completion)
        self.assertIsNone(self.win._analysis_worker)
        self.assertNotIn(key,self.win.settings.get('analysis_results',{}))
        self.assertEqual(StateRepository(self.win._data_file).load(),cue_checkpoint)
        self.assertNotEqual(self.win._data_file.read_bytes(),before)  # accepted cue alone finished
        self.assertEqual(self.win.settings[analysis_jobs.KEY][0]['state'],'queued')

    def test_deferred_detector_stop_event_retains_restart_intent_without_publication(self):
        self.deferred_detector_stop()

    def test_deferred_detector_stopping_owner_retains_restart_intent_without_publication(self):
        self.deferred_detector_stop(owner=True)

    def test_deferred_detector_completion_cannot_publish_into_restored_epoch(self):
        track=self.track('detector-restored');record=self.result(track);self.load(track,record)
        key=analysis.result_key(track.path);controller=self.win.prep_controller
        worker=self.completed_analysis(track,record)
        self.win.tag_controller.busy=True
        self.assertTrue(self.win._edit_local_cue(track,'hot',0,'add',777))
        self.win._analysis_retired(worker);completion=self.win._analysis_worker
        before=self.win._data_file.read_bytes()
        self.win._state_maintenance=True
        self.win._state_repository.generation+=1
        self.win._analysis_retired(completion)
        self.assertIsNone(self.win._analysis_worker)
        self.assertEqual(self.win._data_file.read_bytes(),before)
        self.assertNotIn(key,self.win.settings.get('analysis_results',{}))
        self.win._state_maintenance=False;self.win.tag_controller.busy=False
        self.wait(lambda:not controller.admission_pending)
        self.assertTrue(controller.admission_error)
        # The isolated refusal is proved above; undo only the synthetic epoch
        # increment so normal fixture teardown can save its window preferences.
        self.win._state_repository.generation-=1

    def test_deferred_detector_completion_cannot_publish_after_shutdown(self):
        track=self.track('detector-shutdown');record=self.result(track);self.load(track,record)
        key=analysis.result_key(track.path);controller=self.win.prep_controller
        worker=self.completed_analysis(track,record)
        self.win.tag_controller.busy=True
        self.assertTrue(self.win._edit_local_cue(track,'hot',0,'add',777))
        self.win._analysis_retired(worker);completion=self.win._analysis_worker
        before=self.win._data_file.read_bytes();self.win._shutting_down=True
        self.win._analysis_retired(completion)
        self.assertIsNone(self.win._analysis_worker)
        self.assertEqual(self.win._data_file.read_bytes(),before)
        self.assertNotIn(key,self.win.settings.get('analysis_results',{}))
        self.win._shutting_down=False;self.win.tag_controller.busy=False
        self.wait(lambda:not controller.admission_pending)
        QTest.qWait(35)
        self.assertNotIn(key,self.win.settings.get('analysis_results',{}))
        self.assertEqual(self.win.settings[analysis_jobs.KEY][0]['state'],'queued')

    def test_failed_prep_persistence_retains_preview_and_exact_intent_until_durable_retry(self):
        track=self.track('disk-full');record=self.result(track);key=analysis.result_key(track.path)
        self.win.settings['analysis_results']={key:record};pb=self.load(track,record)
        self.assertTrue(self.win._save_state())
        controller=self.win.prep_controller
        before=deepcopy(self.win.settings)
        disk_before=self.win._data_file.read_bytes()
        with mock.patch.object(self.win._state_repository,'commit_patch',side_effect=OSError('fixture disk full')), \
                mock.patch.object(pb,'refresh_live_grid') as paint, \
                mock.patch.object(self.win,'_flash_status') as status:
            self.assertTrue(self.win._edit_grid('shift',1))
            self.assertTrue(controller.admission_pending)
            intended=deepcopy(controller.state_lane.queue[-1]['job'])
            self.assertEqual(controller.grid_view(track.track_id)[0][0][1],1)
            paint.assert_called()
            self.assertEqual(paint.call_args.args[2][0][1],1)
            paints=paint.call_count
            self.wait(lambda:not controller.admission_pending)
            self.assertEqual(paint.call_count,paints)
            self.assertIn('fixture disk full',controller.admission_error)
            self.assertIn('could not be confirmed',status.call_args.args[0])
        self.assertEqual(self.win.settings,before)
        self.assertEqual(self.win._data_file.read_bytes(),disk_before)
        self.assertFalse(controller.pending)
        self.assertEqual(controller.state_lane.failed[0][0]['job'],intended)
        controller.retry()
        self.wait(lambda:not controller.admission_pending)
        self.assertFalse(controller.admission_error)
        saved=StateRepository(self.win._data_file).load()['settings']
        self.assertEqual(saved['pending_prep_edits'],[intended])
        self.assertEqual(saved['analysis_results'][key]['beats'],record['beats'])
        self.assertEqual(local_grid.effective_result(saved['analysis_results'][key])['beats'][0][1],1)

    def test_cmd_r_renames_focused_playlist_inline_and_keeps_membership(self):
        from desktop.trees import CUSTOM_ROLE
        self.win.custom={'Rap':['kept-one','kept-two']};self.win._refresh_custom();self.win.show();self.app.processEvents()
        item=next(i for i in self.win.sb_tree.findItems('',Qt.MatchContains|Qt.MatchRecursive) if i.data(0,CUSTOM_ROLE)=='Rap')
        self.win.sb_tree.setCurrentItem(item);self.win.sb_tree.setFocus();self.app.processEvents()
        with mock.patch('desktop.playlist_folders.QInputDialog.getText') as popup:
            self.win._keyboard_router.dispatch('browser.rename');self.app.processEvents()
            editor=self.win.sb_tree.findChild(QLineEdit,'PlaylistNameEditor');self.assertIsNotNone(editor)
            self.assertEqual(editor.text(),'Rap');QTest.keyClicks(editor,'Drums');QTest.keyClick(editor,Qt.Key_Return);QTest.qWait(30)
            popup.assert_not_called()
        self.assertEqual(self.win.custom,{'Drums':['kept-one','kept-two']})
        self.assertEqual(StateRepository(self.win._data_file).load()['custom'],self.win.custom)

    def test_graveyard_cmd_a_selects_all_without_running_custom_downbeat_binding(self):
        from desktop.keyboard import Keymap
        self.win._ensure_settings_page()
        grave=self.win._grave;grave.clear()
        for title in ('One','Two','Three'):grave.addTopLevelItem(QTreeWidgetItem([title,'' ]))
        self.win._keyboard_router.keymap=Keymap({'schema':1,'bindings':{'grid.downbeat':['Ctrl+A']}})
        event=QKeyEvent(QEvent.KeyPress,Qt.Key_A,Qt.ControlModifier,'a')
        with mock.patch('desktop.app.QApplication.focusWidget',return_value=grave),mock.patch.object(self.win,'_edit_grid') as grid:
            self.assertTrue(self.win.eventFilter(grave,event));grid.assert_not_called()
        self.assertEqual(len(grave.selectedItems()),3)

    def test_theme_and_text_hex_commit_through_existing_save_path_without_picker(self):
        self.win.show();self.win._open_settings();self.win.activateWindow();QTest.qWait(1)
        with mock.patch('desktop.settings_page.QColorDialog') as picker, mock.patch.object(self.win,'_schedule_settings_save') as save:
            button=self.win._theme_color;button._start_edit();QTest.keyClicks(button.editor,'12ab34');QTest.keyClick(button.editor,Qt.Key_Return)
            self.assertEqual(self.win.settings['theme_accent'],'#12ab34');save.assert_called_once()
            self.win._theme_text_mode.setCurrentIndex(self.win._theme_text_mode.findData('custom'));save.reset_mock()
            button=self.win._theme_text_color;button._start_edit();QTest.keyClicks(button.editor,'#345678');QTest.keyClick(button.editor,Qt.Key_Return)
            self.assertEqual(self.win.settings['theme_text_custom'],'#345678');save.assert_called_once();picker.assert_not_called()

    def test_collection_import_saves_native_intent_and_detection_preferences_atomically(self):
        self.win.lib=Library({},[],self.root/'master.db',source_kind='rekordbox-db',source_library_id='123')
        self.win._rekordbox_source_verified=True;self.win.tag_controller.configure(self.win.lib,True)
        self.win.settings['analysis']=dict(automatic=True,bpm=True,key=False)
        path=self.root/'new.wav';path.write_bytes(b'fixture')
        with mock.patch.object(self.win,'_probe_import_metadata'),mock.patch.object(self.win,'_resume_analysis_jobs'):
            self.win._import_files([str(path)])
            saved=StateRepository(self.win._data_file).load()['settings']
            self.assertEqual(saved[shared_imports.KEY][0]['destination'],dict(kind='collection'))
            self.assertTrue(saved[shared_imports.KEY][0]['preferences']['automatic'])
            self.assertFalse(saved[analysis_jobs.KEY][0]['preferences']['key'])
            self.win.settings['analysis']=dict(automatic=False,bpm=False,key=True)
            self.assertFalse(self.win.settings[analysis_jobs.KEY][0]['preferences']['key'])

    def test_refresh_keeps_native_source_usable_after_bound_song_is_removed_in_rekordbox(self):
        from uuid import uuid4
        track=self.track('removed');record=self.result(track);key=analysis.result_key(track.path)
        self.win.imported[track.track_id]=dict(path=str(track.path),time=10,size=track.path.stat().st_size)
        self.win.settings['analysis_results']={key:record}
        source=self.root/'master.db'
        self.win.settings[shared_imports.BINDINGS]=[dict(local_id=track.track_id,source=str(source),library_id='123',
            native_id='42',native_uuid=str(uuid4()),canonical=str(track.path))]
        other=replace(self.track('other'),track_id='43',imported=False,source_uuid=str(uuid4()))
        self.win.lib=Library({'43':other},[],source,source_kind='rekordbox-db',source_library_id='123')
        self.win._rekordbox_source_verified=True;self.win._rekordbox_connection_error=''
        with mock.patch.object(self.win,'_arm_waveform_rechecks'):
            self.win._apply_loaded_library()
        self.assertTrue(self.win._rekordbox_source_verified)
        self.assertEqual(self.win._rekordbox_connection_error,'')
        self.assertNotIn(track.track_id,self.win.lib.tracks_by_id)
        self.assertEqual(self.win.lib.tracks_by_id['43'].source_uuid,other.source_uuid)
        self.assertEqual(self.win.settings['analysis_results'][key],record)
        self.assertIn(track.track_id,self.win.imported)

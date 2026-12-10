"""Explicit BPM/key detection reuses waveforms and preserves newer musical edits.

These windows own disposable state and generated audio identities. Detector
completion is controlled; no source discovery, codec, account or device is used.
"""
from copy import deepcopy
import hashlib
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
from unittest import mock

from PySide6.QtCore import QStandardPaths
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from soundbox import analysis, analysis_jobs, local_cues, local_grid, prep_edits
from soundbox.library import Library, Track
from soundbox.rekordbox_grid import Beat, GridSnapshot
from soundbox.state_repository import read_state


class ExplicitReanalysis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        QStandardPaths.setTestModeEnabled(True)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from desktop.app import MainWindow

        self.area = tempfile.TemporaryDirectory()
        self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name).resolve()
        self.enterContext(mock.patch('soundbox.rekordbox_db.db_available', return_value=False))
        self.enterContext(mock.patch.object(MainWindow, '_refresh_devices'))
        self.win = MainWindow(isolated_dir=self.root / 'state')
        self.win.lib = Library({}, [], 'synthetic')
        self.win.tag_controller.configure(self.win.lib, False)
        self.win.grid_controller.configure()
        self.win._view_key = 'sb:Collection'
        self.app.processEvents()
        self.waveform_fill = self.enterContext(mock.patch.object(self.win, '_maybe_fill_waveforms'))
        self.enterContext(mock.patch.object(self.win, '_maybe_autostart_art_fill'))
        self.enterContext(mock.patch.object(self.win, '_maybe_prepare_stock_artwork'))
        self.waveform_worker = self.enterContext(mock.patch(
            'desktop.analysis_priority.AnalysisWaveformWorker',
            side_effect=AssertionError('Explicit Analyze must not prepare waveforms')))
        self.waveform_rebuild = self.enterContext(mock.patch.object(
            self.win, '_reanalyze_tracks',
            side_effect=AssertionError('Explicit Analyze must not rebuild waveforms')))
        self.win._waveform_rechecks_enabled = False
        self.win._waveform_recheck_timer.stop()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.win.shutdown()
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()

    def wait(self, predicate, timeout=8):
        end = time.monotonic() + timeout
        while not predicate() and time.monotonic() < end:
            QTest.qWait(5)
        self.assertTrue(predicate())

    def track(self, name):
        path = self.root / (name + '.wav')
        path.write_bytes(b'generated captured identity ' + name.encode())
        track = Track('sb-' + name, name, 'Generated artist', path.as_uri(), imported=True)
        self.win.lib.tracks_by_id[track.track_id] = track
        return track

    def result(self, track, bpm=120.0, key='8A', anchor=257):
        return dict(engine=analysis.ENGINE, path=str(track.path),
            epoch=analysis.identity(track.path.stat()), size=track.path.stat().st_size,
            sha256=hashlib.sha256(track.path.read_bytes()).hexdigest(),
            duration=10, bpm=bpm, key=key, first_cue=None,
            beats=[[(i % 4) + 1, anchor + i * 500, bpm] for i in range(19)], confidence=.95)

    def native_target(self):
        from soundbox import rekordbox_ordinary_scalar as ordinary
        from tests.test_rekordbox_grid import container, content_file, primary, section

        track = self.track('native-selected')
        track.imported = False
        track.source_native_id = '2'
        track.source_uuid = '44444444-2222-4333-8444-555555555555'
        track.source_analysis_path = str(self.root / 'ANLZ0000.DAT')
        track.source_cues = [dict(kind='hot', slot=2, position_ms=777,
                                  type='single', end_ms=-1, label='Keep this cue')]
        track.source_cue_revision = 'generated-cue-revision'
        track.bpm = '138.00'
        track.key = '8A'
        track.source_metadata_raw = dict(KeyID='1', Analysed=105, rb_data_status=0,
            rb_local_data_status=0, rb_local_deleted=0, rb_local_synced=0, usn=None)
        catalog = [dict(ID='1', ScaleName='Am', rb_local_deleted=0),
                   dict(ID='2', ScaleName='Em', rb_local_deleted=0)]
        self.win.lib = Library({track.track_id: track}, [], self.root / 'source/master.db',
            source_kind='rekordbox-db', source_library_id='generated-library',
            source_metadata_catalogs={'key': catalog})
        self.win.tag_controller.lib = self.win.lib
        self.win.tag_controller.verified = True
        self.enterContext(mock.patch.object(self.win.metadata_controller.whole_saves,
                                           '_profiles', return_value={'key': ordinary.PROFILE}))
        self.enterContext(mock.patch.object(self.win.metadata_controller.whole_saves,
                                           'available', return_value=True))
        # This test ends at durable admission. Source SQL/recovery is qualified
        # by the existing native writer fixtures; no real source is opened here.
        self.enterContext(mock.patch.object(self.win.prep_controller, 'schedule'))
        self.enterContext(mock.patch.object(self.win.prep_controller, 'pump'))
        self.enterContext(mock.patch.object(self.win.metadata_controller, 'schedule'))
        self.enterContext(mock.patch.object(self.win.metadata_controller, 'pump'))
        self.win.prep_controller.timer.stop()
        self.win.metadata_controller.timer.stop()
        rows = tuple(Beat((i + 2) % 4 + 1, 13800, 317 + round(i * 6000000 / 13800))
                     for i in range(20))
        dat = primary(rows)
        ext = container(section(b'PQT2', bytes.fromhex('000000000100000200000000') + bytes(32), 56),
                        section(b'PWV3', struct.pack('>III', 1, 1500, 0x960000) + bytes(1500), 24))
        raw = dict(ID=track.native_id, UUID=track.source_uuid, FolderPath=str(track.path),
            BPM=13800, KeyID='1', Analysed=105, FileType=11,
            AnalysisDataPath='/PIONEER/USBANLZ/generated/ANLZ0000.DAT',
            AnalysisUpdated='1', TrackInfoUpdated='6', rb_local_usn=41,
            rb_local_deleted=0, updated_at='generated-original-time')
        snapshot = GridSnapshot(raw, dat, ext, content_file(raw, dat))
        self.enterContext(mock.patch('desktop.reanalysis.native_grid_snapshot', return_value=snapshot))
        # A menu selection must not inherit another loaded song's grid, cues,
        # duration or transport ownership when the detector completes.
        self.win.player_bar._track_id = 'other-loaded-song'
        self.win.player_bar._src_path = str(self.root / 'other-song.wav')
        self.win.player_bar._analysis_parts = {'beats': [[1, 42, 90]]}
        self.live_grid = self.enterContext(mock.patch.object(self.win.player_bar, 'refresh_live_grid'))
        self.deck_load = self.enterContext(mock.patch.object(self.win.player_bar, 'play_track'))
        self.assertTrue(self.win._save_state())
        return track, snapshot

    def completed(self):
        return (not self.win.settings.get(analysis_jobs.KEY)
                and self.win._analysis_worker is None
                and self.win._analysis_owner.pending == 0)

    def settled(self):
        return (self.win._analysis_worker is None
                and self.win._analysis_owner.pending == 0
                and all(job['state'] == 'failed'
                        for job in self.win.settings.get(analysis_jobs.KEY, [])))

    def assert_no_waveform_work(self):
        self.waveform_worker.assert_not_called()
        self.waveform_rebuild.assert_not_called()
        self.waveform_fill.assert_not_called()
        self.assertEqual(self.win._waveform_force_pending, set())

    def test_explicit_components_finish_without_waveform_preparation_or_rebuild(self):
        for prefs in (dict(bpm=True, key=True), dict(bpm=False, key=True)):
            with self.subTest(preferences=prefs):
                track = self.track('components-' + str(prefs['bpm']))
                calls = []

                def detect(_library, song, preferences, **kwargs):
                    calls.append((song.track_id, preferences['bpm'], preferences['key']))
                    record = self.result(song, bpm=136.31427280832693, key='9A')
                    if preferences['bpm']:
                        record['key'] = None
                    else:
                        record.update(bpm=None, beats=[])
                    return record

                self.win.settings['analysis'] = analysis.options(prefs)
                with mock.patch('desktop.analysis.analysis.analyze', side_effect=detect):
                    self.win._analyze_tracks([track.track_id])
                    self.wait(self.completed)
                expected = [(track.track_id, True, False), (track.track_id, False, True)]
                self.assertEqual(calls, expected if prefs['bpm'] else expected[1:])
                disk = read_state(self.win._data_file)['settings']
                record = disk['analysis_results'][analysis.result_key(track.path)]
                self.assertEqual(record['key'], '9A')
                if prefs['bpm']:
                    self.assertAlmostEqual(local_grid.effective_result(record)['bpm'], 136.31, places=2)
                self.assertFalse(disk[analysis_jobs.KEY])
                self.assert_no_waveform_work()

    def test_no_selected_musical_components_never_falls_back_to_waveform_rebuild(self):
        track = self.track('nothing-selected')
        self.win.settings['analysis'] = analysis.options(dict(bpm=False, key=False))
        with mock.patch('desktop.analysis.analysis.analyze') as detect:
            self.win._analyze_tracks([track.track_id])
            self.app.processEvents()
        detect.assert_not_called()
        self.assertFalse(self.win.settings.get(analysis_jobs.KEY))
        self.assert_no_waveform_work()

    def test_explicit_bpm_replaces_prior_manual_tempo_and_keeps_start_and_cues(self):
        track = self.track('prior-manual')
        key = analysis.result_key(track.path)
        prior = local_grid.edit(self.result(track), 'bpm', 13800)
        prior = local_cues.edit(prior, 'hot', 3, 'add', 777)
        prior = local_cues.edit(prior, 'memory', 0, 'add', 3456)
        self.win.settings['analysis_results'] = {key: prior}
        self.win.settings['analysis'] = analysis.options(dict(bpm=True, key=False))
        self.assertTrue(self.win._save_state())
        fresh = self.result(track, bpm=136.31427280832693, key=None, anchor=0)
        with mock.patch('desktop.analysis.analysis.analyze', return_value=fresh):
            self.win._analyze_tracks([track.track_id])
            self.wait(self.completed)
        result = read_state(self.win._data_file)['settings']['analysis_results'][key]
        effective = local_grid.effective_result(result)
        self.assertAlmostEqual(effective['bpm'], 136.31, places=2)
        self.assertEqual(effective['beats'][0][:2], local_grid.effective_result(prior)['beats'][0][:2])
        self.assertEqual(local_cues.cues(result), local_cues.cues(prior))
        self.assertEqual(result['key'], prior['key'])
        self.assert_no_waveform_work()

    def test_newer_grid_and_cue_edits_survive_a_held_explicit_detector(self):
        track = self.track('newer-intentions')
        key = analysis.result_key(track.path)
        prior = local_grid.edit(self.result(track), 'bpm', 13800)
        self.win.settings['analysis_results'] = {key: prior}
        self.win.settings['analysis'] = analysis.options(dict(bpm=True, key=False))
        self.assertTrue(self.win._save_state())
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def detect(_library, song, preferences, *, should_cancel, **kwargs):
            entered.set()
            while not release.wait(.005):
                if should_cancel():
                    raise RuntimeError('cancelled')
            return self.result(song, bpm=136.31427280832693, key=None, anchor=0)

        with mock.patch('desktop.analysis.analysis.analyze', side_effect=detect):
            self.win._analyze_tracks([track.track_id])
            self.wait(entered.is_set)
            newer = local_grid.edit(self.win.settings['analysis_results'][key], 'bpm', 14200)
            newer = local_cues.edit(newer, 'hot', 5, 'add', 1777)
            self.win.settings['analysis_results'] = {key: newer}
            self.assertTrue(self.win._save_state())
            release.set()
            self.wait(self.settled)
        result = read_state(self.win._data_file)['settings']['analysis_results'][key]
        self.assertEqual(result['grid_draft'], newer['grid_draft'])
        self.assertEqual(local_cues.cues(result), local_cues.cues(newer))
        self.assertEqual(local_grid.effective_result(result)['bpm'], 142)
        self.assert_no_waveform_work()

    def test_inconclusive_detection_keeps_the_prior_manual_grid_and_cues(self):
        track = self.track('inconclusive')
        key = analysis.result_key(track.path)
        prior = local_cues.edit(local_grid.edit(self.result(track), 'bpm', 13800),
                               'hot', 0, 'add', 999)
        before = deepcopy(prior)
        self.win.settings['analysis_results'] = {key: prior}
        self.win.settings['analysis'] = analysis.options(dict(bpm=True, key=False))
        self.assertTrue(self.win._save_state())
        fresh = {**self.result(track), 'bpm': None, 'beats': [], 'key': None, 'confidence': .1}
        with mock.patch('desktop.analysis.analysis.analyze', return_value=fresh):
            self.win._analyze_tracks([track.track_id])
            self.wait(self.completed)
        result = read_state(self.win._data_file)['settings']['analysis_results'][key]
        self.assertEqual(result['grid_draft'], before['grid_draft'])
        self.assertEqual(local_cues.cues(result), local_cues.cues(before))
        self.assertEqual(local_grid.effective_result(result)['bpm'], 138)
        self.assert_no_waveform_work()

    def test_failed_durable_admission_does_not_start_detection_or_change_saved_music(self):
        track = self.track('admission-full')
        key = analysis.result_key(track.path)
        prior = local_grid.edit(self.result(track), 'bpm', 13800)
        self.win.settings['analysis_results'] = {key: prior}
        self.assertTrue(self.win._save_state())
        before = read_state(self.win._data_file)
        with mock.patch.object(self.win, '_save_state', return_value=False), \
                mock.patch('desktop.analysis.analysis.analyze') as detect:
            self.win._analyze_tracks([track.track_id])
            self.app.processEvents()
        detect.assert_not_called()
        self.assertFalse(self.win.settings.get(analysis_jobs.KEY))
        self.assertEqual(self.win.settings['analysis_results'][key], prior)
        self.assertEqual(read_state(self.win._data_file), before)
        self.assert_no_waveform_work()

    def test_failed_result_save_preserves_music_and_retry_gets_one_durable_result(self):
        track = self.track('result-full')
        key = analysis.result_key(track.path)
        prior = local_cues.edit(local_grid.edit(self.result(track), 'bpm', 13800),
                               'memory', 0, 'add', 777)
        self.win.settings['analysis_results'] = {key: prior}
        self.win.settings['analysis'] = analysis.options(dict(bpm=True, key=False))
        self.assertTrue(self.win._save_state())
        saved = self.win._save_state
        rejected = []

        def save(*args, **kwargs):
            if (not rejected
                    and self.win.settings['analysis_results'][key] != prior):
                rejected.append(True)
                return False
            return saved(*args, **kwargs)

        fresh = self.result(track, bpm=136.31427280832693, key=None, anchor=0)
        with mock.patch.object(self.win, '_save_state', side_effect=save), \
                mock.patch('desktop.analysis.analysis.analyze', return_value=fresh) as detect, \
                mock.patch.object(self.win, '_flash_status'):
            self.win._analyze_tracks([track.track_id])
            self.wait(lambda: self.win._analysis_worker is None
                and bool(self.win.settings.get(analysis_jobs.KEY))
                and self.win.settings[analysis_jobs.KEY][0]['state'] == 'failed')
            failed = read_state(self.win._data_file)['settings']
            self.assertTrue(rejected)
            self.assertEqual(failed['analysis_results'][key], prior)
            self.assertEqual(self.win.settings['analysis_results'][key], prior)
            self.win._analyze_tracks([track.track_id])
            self.wait(self.completed)
            self.assertEqual(detect.call_count, 2)
        final = read_state(self.win._data_file)['settings']
        self.assertFalse(final[analysis_jobs.KEY])
        result = final['analysis_results'][key]
        self.assertAlmostEqual(local_grid.effective_result(result)['bpm'], 136.31, places=2)
        self.assertEqual(local_cues.cues(result), local_cues.cues(prior))
        self.assert_no_waveform_work()

    def test_native_bpm_refresh_stages_the_existing_guarded_intention_for_selected_song(self):
        track, snapshot = self.native_target()
        self.win.settings['analysis'] = analysis.options(dict(bpm=True, key=False))
        key = analysis.result_key(track.path)
        self.assertNotIn(key, self.win.settings.get('analysis_results', {}))
        fresh = self.result(track, bpm=136.31427280832693, key=None, anchor=0)
        with mock.patch('desktop.analysis.analysis.analyze', return_value=fresh):
            self.win._analyze_tracks([track.track_id])
            self.wait(self.completed)
        saved = read_state(self.win._data_file)['settings']
        pending = saved[prep_edits.KEY]
        self.assertEqual(len(pending), 1)
        intent = pending[0]
        self.assertEqual((intent['track_id'], intent['native_id'], intent['source_uuid']),
                         (track.track_id, '2', track.source_uuid))
        self.assertEqual(intent['operations'][0]['operation'], 'bpm')
        self.assertEqual(intent['operations'][0]['value'], 13631)
        self.assertEqual(intent['prepared']['request']['revision'], snapshot.revision)
        self.assertEqual(intent['prepared']['request']['value'], 13631)
        self.assertEqual(intent['grid'][0], [3, 317, 136.31])
        self.assertEqual(intent['cues'], track.source_cues)
        self.assertAlmostEqual(saved['analysis_results'][key]['bpm'], fresh['bpm'])
        self.assertEqual(self.win.player_bar.current_track(), 'other-loaded-song')
        self.live_grid.assert_not_called()
        self.deck_load.assert_not_called()
        self.assert_no_waveform_work()

    def test_native_inconclusive_bpm_does_not_publish_the_retained_old_value(self):
        track, _snapshot = self.native_target()
        key = analysis.result_key(track.path)
        previous = self.result(track, bpm=138)
        self.win.settings['analysis_results'] = {key: previous}
        self.win.settings['analysis'] = analysis.options(dict(bpm=True, key=False))
        self.assertTrue(self.win._save_state())
        fresh = {**self.result(track), 'bpm': None, 'beats': [], 'key': None, 'confidence': .1}
        with mock.patch('desktop.analysis.analysis.analyze', return_value=fresh):
            self.win._analyze_tracks([track.track_id])
            self.wait(self.completed)
        saved = read_state(self.win._data_file)['settings']
        self.assertFalse(saved.get(prep_edits.KEY))
        self.assertEqual(saved['analysis_results'][key]['bpm'], 138)
        self.assertEqual(track.bpm, '138.00')
        self.live_grid.assert_not_called()
        self.assert_no_waveform_work()

    def test_native_key_refresh_stages_an_exact_catalog_save_without_a_bpm_operation(self):
        from desktop.metadata_controller import KEY
        from soundbox import rekordbox_ordinary_scalar as ordinary

        track, _snapshot = self.native_target()
        self.win.settings['analysis'] = analysis.options(dict(bpm=False, key=True))
        fresh = {**self.result(track), 'bpm': None, 'beats': [], 'key': '9A'}
        with mock.patch('desktop.analysis.analysis.analyze', return_value=fresh):
            self.win._analyze_tracks([track.track_id])
            self.wait(self.completed)
        saved = read_state(self.win._data_file)['settings']
        pending = saved[KEY]
        self.assertEqual(len(pending), 1)
        save = pending[0]['request']
        self.assertEqual(save['binding']['local_id'], track.track_id)
        self.assertEqual(save['binding']['native_id'], '2')
        self.assertEqual(len(save['fields']), 1)
        field = save['fields'][0]
        self.assertEqual((field['field'], field['raw_expected'], field['value'], field['profile']),
                         ('key', '1', '2', ordinary.PROFILE))
        self.assertEqual(field['catalog'], self.win.lib.source_metadata_catalogs['key'])
        self.assertFalse(saved.get(prep_edits.KEY))
        self.assertEqual(saved['analysis_results'][analysis.result_key(track.path)]['key'], '9A')
        self.assertEqual(self.win.player_bar.current_track(), 'other-loaded-song')
        self.live_grid.assert_not_called()
        self.deck_load.assert_not_called()
        self.assert_no_waveform_work()

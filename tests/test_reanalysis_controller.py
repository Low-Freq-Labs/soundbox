"""Detector-owned publication refuses changed audio on the real source task lane."""
from copy import deepcopy
import hashlib
import threading
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from desktop.metadata_controller import KEY
from soundbox import analysis, analysis_jobs, rekordbox_db, rekordbox_metadata_field_store as native
from soundbox.rekordbox_write import _connect
from soundbox.state_repository import read_state
from tests import test_metadata_save_controller as save_fixture
from tests import test_prep_grid_fast_path as prep_fixture
from tests import test_explicit_reanalysis as explicit_fixture
from tests import test_import_analysis_flow as flow_fixture
from soundbox import local_grid
from desktop.reanalysis import native_grid_intention
from soundbox import prep_edits


class DetectorOwnedPublication(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def analysis_flow(self):
        flow_fixture.ImportAnalysisFlow.setUpClass()
        case = flow_fixture.ImportAnalysisFlow()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def test_explicit_batch_replaces_active_automatic_with_two_fresh_jobs_without_old_error(self):
        case = self.analysis_flow()
        w = case.win
        first, second = case.track('superseded-active'), case.track('fresh-next')
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        calls = []
        def detected(_library, track, preferences, *, should_cancel, automatic=False, **_kwargs):
            calls.append((track.track_id, preferences['bpm'], preferences['key'], automatic))
            if automatic and track.track_id == first.track_id and preferences['bpm']:
                entered.set()
                while not release.wait(.005):
                    if should_cancel():
                        raise RuntimeError('Synthetic superseded detection cancelled')
            result = case.result(track)
            if preferences['bpm']:
                result['key'] = None
            else:
                result.update(bpm=None, beats=[])
            return result
        with mock.patch('desktop.analysis.analysis.analyze', side_effect=detected), \
                mock.patch.object(w, '_flash_status') as status:
            w._analyze_tracks([first.track_id, second.track_id], automatic=True)
            case.wait(entered.is_set)
            old = w._analysis_worker
            original_ids = {job['id'] for job in w.settings[analysis_jobs.KEY]}
            self.assertEqual(len(w._analysis_queue), 1)
            w._analyze_tracks([first.track_id, second.track_id])
            self.assertTrue(old.stop.is_set())
            self.assertEqual(len(w._analysis_queue), 2)
            admitted = read_state(w._data_file)['settings'][analysis_jobs.KEY]
            self.assertEqual([job['track_id'] for job in admitted], [first.track_id, second.track_id])
            self.assertTrue(all('reanalysis' in job and not job.get('automatic') for job in admitted))
            self.assertTrue(original_ids.isdisjoint(job['id'] for job in admitted))
            self.assertEqual({entry[3] for entry in w._analysis_queue}, {job['id'] for job in admitted})
            release.set()
            case.wait(lambda: not w.settings[analysis_jobs.KEY] and w._analysis_owner.pending == 0)
            status.assert_not_called()
        self.assertEqual(calls, [(first.track_id, True, False, True),
            (first.track_id, True, False, False), (first.track_id, False, True, False),
            (second.track_id, True, False, False), (second.track_id, False, True, False)])
        self.assertEqual(set(w.settings['analysis_results']),
                         {analysis.result_key(track.path) for track in (first, second)})

    def test_failed_replacement_admission_preserves_active_worker_and_queued_job(self):
        case = self.analysis_flow()
        w = case.win
        first, second, third = [case.track(name) for name in ('retained-active', 'retained-queued', 'not-admitted')]
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def detected(_library, track, preferences, *, should_cancel, **_kwargs):
            if track.track_id == first.track_id and preferences['bpm']:
                entered.set()
                while not release.wait(.005):
                    if should_cancel():
                        raise RuntimeError('A failed replacement cancelled valid work')
            result = case.result(track)
            if preferences['bpm']:
                result['key'] = None
            else:
                result.update(bpm=None, beats=[])
            return result
        with mock.patch('desktop.analysis.analysis.analyze', side_effect=detected):
            w._analyze_tracks([first.track_id, second.track_id], automatic=True)
            case.wait(entered.is_set)
            worker = w._analysis_worker
            queued = w._analysis_queue
            queued_ids = [entry[3] for entry in queued]
            pending = deepcopy(w.settings[analysis_jobs.KEY])
            durable = read_state(w._data_file)
            with mock.patch.object(w, '_save_state', return_value=False):
                w._analyze_tracks([first.track_id, third.track_id])
            self.assertIs(w._analysis_worker, worker)
            self.assertFalse(worker.stop.is_set())
            self.assertIs(w._analysis_queue, queued)
            self.assertEqual([entry[3] for entry in queued], queued_ids)
            self.assertEqual(w.settings[analysis_jobs.KEY], pending)
            self.assertEqual(read_state(w._data_file), durable)
            release.set()
            case.wait(lambda: not w.settings[analysis_jobs.KEY] and w._analysis_owner.pending == 0)
        self.assertNotIn(analysis.result_key(third.path), w.settings['analysis_results'])

    def test_explicit_failed_key_request_redetects_all_selected_components(self):
        case = self.analysis_flow()
        w = case.win
        track = case.track('fresh-components-after-key-failure')
        calls = []
        fail_key = True
        def detected(_library, song, preferences, **_kwargs):
            calls.append((preferences['bpm'], preferences['key']))
            if preferences['key'] and fail_key:
                raise ValueError('Synthetic key unavailable')
            result = case.result(song)
            if preferences['bpm']:
                result['key'] = None
            else:
                result.update(bpm=None, beats=[], key='9A')
            return result
        with mock.patch('desktop.analysis.analysis.analyze', side_effect=detected), \
                mock.patch.object(w, '_flash_status'):
            w._analyze_tracks([track.track_id])
            case.wait(lambda: w._analysis_owner.pending == 0 and
                bool(w.settings[analysis_jobs.KEY]) and w.settings[analysis_jobs.KEY][0]['state'] == 'failed')
            failed = deepcopy(w.settings[analysis_jobs.KEY][0])
            self.assertEqual(failed['phase'], 'key')
            self.assertEqual(w._analysis_result(track)['bpm'], 120)
            fail_key = False
            w._analyze_tracks([track.track_id])
            fresh = w.settings[analysis_jobs.KEY][0]
            self.assertNotEqual(fresh['id'], failed['id'])
            self.assertEqual(fresh['phase'], 'bpm')
            self.assertNotIn('component_sha256', fresh)
            case.wait(lambda: not w.settings[analysis_jobs.KEY] and w._analysis_owner.pending == 0)
        self.assertEqual(calls, [(True, False), (False, True)] * 2)
        self.assertEqual(w._analysis_result(track)['key'], '9A')

    def test_key_source_worker_rejects_changed_audio_without_losing_exact_retry(self):
        case = save_fixture.CompleteSaveController()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.catalog_source()
        path = case.case.root / 'selected.wav'
        path.write_bytes(b'owned synthetic detector audio')
        conn = _connect(case.w.lib.source)
        try:
            conn.execute("UPDATE djmdContent SET FolderPath=? WHERE ID='1'", (str(path),))
        finally:
            conn.close()
        case.w.lib = rekordbox_db.load_live(case.w.lib.source, resolve_media_paths=False)
        case.tags.lib = case.w.lib
        track = case.w.lib.tracks_by_id['1']
        proof = dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), epoch=analysis.identity(path.stat()))
        capture = dict(key_raw='700', key_profile=native.profile_for('key'),
                       catalogs={'key': deepcopy(case.w.lib.source_metadata_catalogs['key'])})
        case.controller.whole_saves.stage_analysis_key(track, '701', capture, proof)
        self.assertTrue(case.w._save_state())
        original = deepcopy(case.controller.pending[0])
        self.assertEqual(read_state(case.w._state_repository.path)['settings'][KEY], [original])
        path.write_bytes(b'replaced after canonical intent, before source dispatch')
        with mock.patch.object(native.SourceMetadataFieldStore, 'apply',
                               side_effect=AssertionError('Changed audio must refuse before source SQL')):
            case.controller.whole_saves.pump(deepcopy(original))
            case.wait(lambda: bool(case.controller.pending[0]['error']))
        retained = case.controller.pending[0]
        self.assertIn('Audio changed', retained['error'])
        self.assertEqual(retained['id'], original['id'])
        self.assertEqual(retained['request'], original['request'])
        self.assertEqual(retained['analysis_audio'], proof)
        conn = _connect(case.w.lib.source, readonly=True)
        try:
            self.assertEqual(conn.execute("SELECT KeyID FROM djmdContent WHERE ID='1'").fetchone()[0], '700')
        finally:
            conn.close()
        saved = read_state(case.w._state_repository.path)['settings'][KEY][0]
        self.assertEqual(saved['analysis_audio'], proof)
        self.assertEqual(saved['request'], original['request'])

    def test_frozen_native_prep_transports_audio_owner_and_reaches_exact_ack(self):
        prep_fixture.PrepGridFastPath.setUpClass()
        case = prep_fixture.PrepGridFastPath()
        case.setUp()
        self.addCleanup(case.doCleanups)
        w = case.window
        track = w.lib.tracks_by_id['7']
        raw = {**w._analysis_result(track), 'bpm': 136.31427280832693}
        job = native_grid_intention(track, raw, case.native.snapshot())
        job.update(source=str(w.lib.source), library_id=w.lib.source_library_id,
                   cues=prep_edits.cues(track.source_cues))
        w.settings[prep_edits.KEY][0] = job
        self.assertTrue(w._save_state())
        self.assertTrue(w.settings[prep_edits.KEY][0]['analysis_audio'])
        case.native.applied.clear()
        w.prep_controller._native_owner_not_before = 0
        case.wait(lambda: w.prep_controller.job('7') is None and not w.prep_controller.busy, pump=True)
        self.assertEqual(len(case.native.applied), 1)
        self.assertEqual(case.native.cues.track['BPM'], 13631)
        self.assertEqual(w.lib.tracks_by_id['7'].bpm, '136.31')
        self.assertEqual(case.native.snapshot().dat[:4], case.original_dat[:4])
        self.assertEqual(case.native.cues.cues, case.cue_state.cues)

    def test_manual_local_bpm_immediately_followed_by_analyze_completes_after_durable_prep(self):
        explicit_fixture.ExplicitReanalysis.setUpClass()
        case = explicit_fixture.ExplicitReanalysis()
        case.setUp()
        self.addCleanup(case.doCleanups)
        track = case.track('immediate-manual')
        w = case.win
        original = case.result(track, bpm=120, anchor=257)
        w.settings['analysis_results'] = {analysis.result_key(track.path): original}
        w.settings['analysis'] = analysis.options(dict(bpm=True, key=False))
        self.assertTrue(w._save_state())
        self.assertTrue(w.prep_controller.request_grid(track.track_id, 'bpm', 13800))
        self.assertTrue(w.prep_controller.admission_pending)
        fresh = case.result(track, bpm=136.31427280832693, key=None, anchor=0)
        with mock.patch('desktop.analysis.analysis.analyze', return_value=fresh) as detector:
            w._analyze_tracks([track.track_id])
            case.wait(lambda: not w.prep_controller.admission_pending)
            case.wait(case.completed)
        detector.assert_called_once()
        record = w._analysis_result(track)
        self.assertEqual(local_grid.effective_result(record)['bpm'], 136.31)
        self.assertEqual(local_grid.effective_result(record)['beats'][0][1], 257)
        job = w.prep_controller.job(track.track_id)
        self.assertEqual(job['grid'][0][2], 136.31)
        self.assertEqual([operation['value'] for operation in job['operations'] if operation['kind'] == 'grid'], [13800, 13631])
        saved = read_state(w._data_file)['settings']
        self.assertEqual(saved['pending_prep_edits'][0]['grid'][0][2], 136.31)

    def test_existing_local_fields_and_overlays_show_fresh_bpm_and_key(self):
        explicit_fixture.ExplicitReanalysis.setUpClass()
        case = explicit_fixture.ExplicitReanalysis()
        case.setUp()
        self.addCleanup(case.doCleanups)
        track = case.track('existing-fields')
        track.bpm = '138.00'
        track.key = '8A'
        w = case.win
        prior = local_grid.edit(case.result(track), 'bpm', 13800)
        w.settings['analysis_results'] = {analysis.result_key(track.path): prior}
        w.settings['track_info'] = {track.track_id: {'bpm': '138.00', 'key': '8A', 'comments': 'Keep this text'}}
        w.settings['analysis'] = analysis.options(dict(bpm=True, key=True))
        self.assertTrue(w._save_state())
        def detected(_library, song, preferences, **_kwargs):
            raw = case.result(song, bpm=136.31427280832693, key='9A', anchor=0)
            if preferences['bpm']:
                raw['key'] = None
            else:
                raw.update(bpm=None, beats=[])
            return raw
        with mock.patch('desktop.analysis.analysis.analyze', side_effect=detected):
            w._analyze_tracks([track.track_id])
            case.wait(case.completed)
        row = w._row_for(track)
        self.assertEqual((row['bpm'], row['key']), ('136.31', '9A'))
        saved = read_state(w._data_file)['settings']['track_info'][track.track_id]
        self.assertEqual(saved, {'bpm': '136.31', 'key': '9A', 'comments': 'Keep this text'})

"""Real MainWindow prep entrypoints over owned state and inert generated source.

The physical audio decoder, native writer and native upload are never activated.
"""
from copy import deepcopy
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
from unittest import mock
from uuid import UUID

from PySide6.QtCore import QStandardPaths, QTimer
from PySide6.QtWidgets import QApplication

from desktop.app import MainWindow
from desktop.model import TrackModel
from desktop.native_deck import UnavailableDeckBackend
from soundbox import analysis, backup, prep_edits, prep_grid_admission as admission, rekordbox_db, rekordbox_grid
from soundbox.library import Library, Track
from soundbox.mutation_domain import ObservedList, observe
from soundbox.providers import Providers
from soundbox.rekordbox_cue_store import _encode_row
from soundbox.state_io import atomic_bytes
from soundbox.state_repository import StateRepository, read_state
from tests import test_rekordbox_cues as cue_fixture
from tests import test_rekordbox_grid as grid_fixture


class GeneratedGridSource:
    def __init__(self, case):
        self.case = case
        self.applied = []
        self.attempted = []
        self.requests = []
        self.reset()

    def reset(self):
        case = self.case
        self.cues = deepcopy(case.cue_state)
        self.dat = case.original_dat
        self.ext = case.original_ext
        self.file = grid_fixture.content_file(self.cues.track, self.dat)
        self.counter = dict(registry_id='localUpdateCount', int_1=41, updated_at='retained')

    def snapshot(self):
        return rekordbox_grid.GridSnapshot(deepcopy(self.cues.track), self.dat, self.ext,
                                            deepcopy(self.file))

    def cue_snapshot(self):
        return deepcopy(self.cues)

    def apply(self, request, *, expected_after=None):
        case = self.case
        jobs = read_state(case.repository.path)['settings'][prep_edits.KEY]
        job = next(row for row in jobs if row['track_id'] == '7')
        case.assertEqual(job['prepared']['request'], json.loads(json.dumps(asdict(request))))
        operation_id = job['prepared']['operation_id']
        self.attempted.append(operation_id)
        self.requests.append(request)
        case.assertNotIn(operation_id, self.applied)
        delta = rekordbox_grid.plan_grid_edit(self.snapshot(), self.counter, request,
                                               timestamp=cue_fixture.STAMP)
        if expected_after is not None:
            rows = [[b.number, b.time_ms, b.tempo / 100] for b in rekordbox_grid.read_grid(delta.dat)]
            case.assertEqual(prep_edits.digest(rows), expected_after)
        self.dat, self.ext = delta.dat, delta.ext
        if delta.changes:
            self.cues = replace(self.cues, track=delta.changes[0].after)
            self.counter = delta.changes[1].after
            if len(delta.changes) > 2:
                self.file = delta.changes[2].after
        after = self.snapshot()
        receipt = dict(format='soundbox-native-grid-v1', source=str(case.source),
            library_id=case.library.source_library_id, track_id='7',
            source_file_id=[case.source.stat().st_dev, case.source.stat().st_ino],
            request=asdict(request), outcome='committed', track_after=_encode_row(after.track),
            content_file_after=_encode_row(after.content_file),
            files={role: dict(after=hashlib.sha256(raw).hexdigest())
                   for role, raw in (('DAT', self.dat), ('EXT', self.ext))})
        recovery = case.window.tag_controller._write_root(case.library)
        recovery.mkdir(parents=True, exist_ok=True)
        atomic_bytes(recovery / 'grid-completed.json', json.dumps(receipt).encode())
        self.applied.append(operation_id)


class PrepGridFastPath(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        QStandardPaths.setTestModeEnabled(True)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='prep-grid-flow-')))
        self.source = self.root / 'master.db'
        self.source.write_bytes(b'Generated identity sentinel; never SQL')
        self.rows = [[index % 4 + 1, 39 + round(index * 60000 / 128), 128.0]
                     for index in range(64)]
        self.original_dat = grid_fixture.primary(tuple(
            rekordbox_grid.Beat(row[0], 12800, row[1]) for row in self.rows))
        self.original_ext = grid_fixture.container(
            grid_fixture.section(b'PQT2', bytes.fromhex('000000000100000200000000') + bytes(32), 56),
            grid_fixture.section(b'PWV3', struct.pack('>III', 1, 31 * 150, 0x960000) + bytes(31 * 150), 24))
        cue_template = cue_fixture.snapshot()
        tracks = {}
        self.jobs = []
        records = {}
        self.original_audio = {}
        for index, tid in enumerate(('7', '8')):
            audio = self.root / ('generated-' + tid + '.wav')
            audio.write_bytes(('Generated, never decoded audio ' + tid).encode())
            self.original_audio[audio] = audio.read_bytes()
            raw = dict(cue_template.track, ID=tid, FolderPath=str(audio),
                UUID=str(UUID(int=1000 + index)), Analysed=105, BPM=12800, Length=31,
                TrackInfoUpdated='6', AnalysisUpdated='2',
                AnalysisDataPath='/PIONEER/USBANLZ/generated/ANLZ0000.DAT')
            cues = replace(cue_template, track=raw)
            if index == 0:
                self.cue_state = cues
            track = Track(tid, 'Generated ' + tid, '', audio.as_uri(), bpm='128.00',
                source_native_id=tid, source_uuid=raw['UUID'],
                source_analysis_path=str(self.root / 'generated-analysis'),
                info={'nativeFileType': 11, 'nativeAnalysisFlags': 105},
                **rekordbox_db.cue_snapshot_fields(cues))
            tracks[tid] = track
            record = dict(engine=analysis.ENGINE, path=str(audio), epoch=analysis.identity(audio.stat()),
                size=audio.stat().st_size, sha256=hashlib.sha256(audio.read_bytes()).hexdigest(),
                duration=31, bpm=128, key='8A', first_cue=None, beats=deepcopy(self.rows))
            analysis.validate_result(record)
            records[analysis.result_key(audio)] = record
            job = dict(version=2, id=str(UUID(int=2000 + index)), track_id=tid,
                path=str(audio), source=str(self.source), library_id='generated-grid-library',
                epoch=record['epoch'], sha256=record['sha256'], duration=31, native_ready=True,
                grid=deepcopy(self.rows), cues=[], operations=[], prepared=None, error='',
                native_id=tid, source_uuid=raw['UUID'], native_path=str(audio))
            with mock.patch.object(prep_edits, 'uuid4', return_value=UUID(int=3000 + index)):
                job = prep_edits.operation(job, 'grid', 'shift', 1)
            if index:
                job['error'] = 'Retained generated backlog; no dispatch'
            self.jobs.append(job)
        self.library = Library(tracks, [], self.source, source_kind='rekordbox-db',
                               source_library_id='generated-grid-library')
        self.initial = {'settings': {prep_edits.KEY: deepcopy(self.jobs),
            'analysis_results': records, 'rekordbox_db_path': str(self.source)}}
        self.repository = StateRepository(self.root / 'app/library.json')
        self.repository.save(self.initial)
        self.enterContext(mock.patch.object(MainWindow, '_refresh_devices', lambda *_: None))
        self.enterContext(mock.patch('soundbox.rekordbox_db.db_available', return_value=False))
        for target in ('soundbox.rekordbox_db.load_live', 'sqlite3.connect', 'socket.socket',
                       'subprocess.Popen', 'subprocess.run', 'psutil.process_iter',
                       'soundbox.native_cipher.key_connection', 'soundbox.mac_process.rekordbox_running',
                       'desktop.app.DeviceScanWorker', 'desktop.grid_controller.PilotGridStore'):
            self.enterContext(mock.patch(target, side_effect=AssertionError('Forbidden live baseline entrypoint')))
        self.enterContext(mock.patch('desktop.player.NativeDeckBackend',
            side_effect=lambda _wave, parent: UnavailableDeckBackend('Inert generated prep flow', parent)))
        self.enterContext(mock.patch('desktop.prep_controller.assert_rekordbox_closed', return_value=None))
        self.enterContext(mock.patch('desktop.prep_controller.validate_track_path',
            side_effect=lambda track: self.assertIn(track.path, self.original_audio)))
        self.window = self.make_window()
        self.addCleanup(self.close_window)

    def make_window(self, **kwargs):
        window = MainWindow(providers=Providers('public'), isolated_dir=self.root / 'app',
                            repository=self.repository, **kwargs)
        for method in ('_cache_library', '_arm_waveform_rechecks', '_schedule_stock_artwork',
                       '_resume_analysis_jobs', '_maybe_fill_waveforms'):
            self.enterContext(mock.patch.object(window, method))
        window.lib = self.library
        window.tag_controller.configure(self.library, False)
        window.tag_controller.verified = True
        window.tag_controller._recover_pending = lambda *_: None
        window.grid_controller._requires_authority = False
        window.tag_controller._requires_cue_authority = False
        window.model = TrackModel([window._row_for(track) for track in self.library.tracks_by_id.values()])
        window.prep_controller.timer.stop()
        window.prep_controller._native_owner_not_before = time.monotonic() + 3600
        self.window = window
        self.native = GeneratedGridSource(self)
        window.grid_controller._factory = lambda *_: self.native
        return window

    def close_window(self):
        self.window.shutdown()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        for path, expected in self.original_audio.items():
            self.assertEqual(path.read_bytes(), expected)

    def open_track(self, tid='7', *, occurrence=None):
        pb = self.window.player_bar
        def load(identity, path, **kwargs):
            pb._analysis_generation += 1
            pb._track_id = identity
            pb._src_path = str(path)
            pb._dur = 31_000
            pb._native_error = ''
            pb._pending_autoplay = False
            pb._live_grid = None
            pb.cue_panel._loaded = True
            job = next(row for row in self.window.settings[prep_edits.KEY] if row['track_id'] == identity)
            pb._analysis_parts = {'beats': deepcopy(job['grid']), 'provenance': {'grid': 'rekordbox'}}
            pb.refresh_live_cues(identity, path, kwargs['cues'])
            kwargs['on_started']()
        with mock.patch.object(pb, 'play_track', side_effect=load):
            self.assertTrue(self.window._open_track(self.library.tracks_by_id[tid], False, occurrence=occurrence))

    def wait(self, condition, *, pump=False):
        deadline = time.monotonic() + 8
        while not condition() and time.monotonic() < deadline:
            if pump:
                self.window.prep_controller._native_owner_not_before = 0
                self.window.prep_controller.pump()
            self.app.processEvents()
            time.sleep(.001)
        self.assertTrue(condition(), self.window.prep_controller.errors)

    def test_ordinary_repo_load_installs_observed_mutable_owner_before_interaction(self):
        owned = self.window._prep_owned_queue
        self.assertIsNotNone(owned)
        self.assertIs(self.window.settings[prep_edits.KEY], owned.queue)
        self.assertIsInstance(owned.queue, ObservedList)
        self.assertEqual(owned.queue, self.jobs)
        detached = deepcopy(owned.queue[0])
        self.assertIs(type(detached), dict)
        self.assertIs(type(detached['grid']), list)
        detached['grid'][0][2] = 119
        self.assertEqual(owned.queue, self.jobs)
        self.assertFalse(self.native.applied)

    def ready_selection(self, tid='7'):
        self.open_track(tid)
        self.wait(lambda: self.window.prep_controller.prepared_grid_selection(tid) is not None)
        return self.window.prep_controller.prepared_grid_selection(tid)

    def finish_selected(self):
        self.wait(lambda: self.window.prep_controller.job('7') is None
                  and not self.window.prep_controller.busy
                  and not self.window.prep_controller.admission_pending, pump=True)

    def native_prepared_request(self, selection):
        job = selection.frozen_job
        source = self.native.snapshot()
        native = rekordbox_grid.GridEdit(job['native_id'], job['source_uuid'], source.revision,
                                         'shift', job['operations'][0]['value'])
        descriptor = observe(dict(operation_id=job['operations'][0]['id'], kind='grid',
            request=json.loads(json.dumps(asdict(native))))).frozen_snapshot()
        owner = admission.ShiftRequest(selection, str(UUID(int=9999)), 1,
                                       selection.predecessor_ids).job_owner
        return admission.SourceAckRequest(selection.capture, owner, job['operations'][0]['id'],
            'prepared', None, descriptor, selection.predecessor_ids)

    def hold_next_commit(self, when=lambda _patch: True):
        entered, release = threading.Event(), threading.Event()
        original = self.repository.commit_prep_record_update
        held = [False]
        original_prepare = self.repository.prepare_prep_record_update
        stages = {}

        def prepare(values, *, changed_id, base):
            update = original_prepare(values, changed_id=changed_id, base=base)
            job = next((row for row in values if row['track_id'] == '7'), None)
            stages[id(update)] = None if job is None else (
                job['prepared'] is not None, tuple(op['id'] for op in job['operations']))
            return update

        def commit(patch, **kwargs):
            if not held[0] and when(stages[id(patch)]):
                held[0] = True
                entered.set()
                if not release.wait(5):
                    raise RuntimeError('Generated canonical hold timed out')
            return original(patch, **kwargs)

        self.enterContext(mock.patch.object(self.repository, 'prepare_prep_record_update', side_effect=prepare))
        self.enterContext(mock.patch.object(self.repository, 'commit_prep_record_update', side_effect=commit))
        self.addCleanup(release.set)
        return entered, release

    def restore_endpoint_failure(self, *, full=False, metadata_jobs=()):
        self.close_window()
        base = dict(self.jobs[0], operations=[], grid=self.rows)
        job = prep_edits.operation(base, 'grid', 'double')
        request = rekordbox_grid.GridEdit('7', job['source_uuid'], self.native.snapshot().revision, 'double', 0)
        job['prepared'] = dict(operation_id=job['operations'][0]['id'], kind='grid',
                               request=json.loads(json.dumps(asdict(request))))
        if full:
            # Alternate two verified shifts. Each contributes a distinct ID.
            right = prep_edits.operation(job, 'grid', 'shift', 1)
            left = prep_edits.operation(right, 'grid', 'shift', -1)
            self.assertEqual(left['grid'], job['grid'])
            for index in range(2047):
                step = (right, left)[index % 2]['operations'][-1]
                job['operations'].append(dict(step, id=str(UUID(int=10000 + index))))
            job = {**right, 'operations': job['operations'], 'prepared': job['prepared']}
        job['error'] = 'Unverified grid/audio end bounds'
        prep_edits.validate([job])
        self.jobs[0] = job
        if metadata_jobs:
            from desktop.metadata_controller import KEY
            self.initial['settings'][KEY] = deepcopy(list(metadata_jobs))
        self.initial['settings'][prep_edits.KEY] = deepcopy(self.jobs)
        self.repository.save(self.initial)
        self.make_window()
        return job

    def test_permission_refusal_keeps_reservation_but_allows_other_track_checks(self):
        from soundbox.state_io import StateChangedError
        self.close_window()
        self.jobs[1]['error'] = ''
        self.initial['settings'][prep_edits.KEY] = deepcopy(self.jobs)
        self.repository.save(self.initial)
        w = self.make_window()
        prep = w.prep_controller
        tags = w.tag_controller
        attempts = []

        def capture(_lib, _domains, expected):
            tid = next(value for key, value in expected.items() if key[-1] == 'track_id')
            def check():
                attempts.append(tid)
                if len(attempts) > 1:
                    raise StateChangedError('Generated permission refusal')
            return check

        with mock.patch.object(w.grid_controller, '_requires_authority', True), \
                mock.patch.object(tags, 'native_permission_intent_required', return_value=True), \
                mock.patch.object(tags, 'capture_native_permission_intent', side_effect=capture):
            self.wait(lambda: '7' in prep.errors and not prep.busy, pump=True)
            self.assertTrue(tags.prep_priority)
            saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
            self.assertIsNotNone(saved[0]['prepared'])
            self.wait(lambda: '8' in prep.errors and not prep.busy, pump=True)
        self.assertEqual(attempts, ['7', '7', '8'])
        self.assertTrue(tags.prep_priority)
        self.assertFalse(self.native.attempted)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], saved)

        # A restored request may have reached the writer before shutdown.
        # Another refusal cannot recreate this session's proof.
        self.close_window()
        w = self.make_window()
        prep = w.prep_controller
        tags = w.tag_controller
        with mock.patch.object(w.grid_controller, '_requires_authority', True), \
                mock.patch.object(tags, 'native_permission_intent_required', return_value=True), \
                mock.patch.object(tags, 'capture_native_permission_intent', side_effect=capture):
            self.wait(lambda: '7' in prep.errors and not prep.busy, pump=True)
            prep.pump()
            self.assertFalse(prep.busy)
        self.assertEqual(attempts, ['7', '7', '8', '7'])
        self.assertTrue(tags.prep_priority)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], saved)

    def test_first_set_after_restart_recovers_prepared_double_and_survives_another_restart(self):
        original = self.restore_endpoint_failure()
        self.ready_selection()
        w = self.window
        w.player_bar.wave._position_ms = 0
        self.assertFalse(self.native.attempted)
        self.assertTrue(w._edit_grid('downbeat'))
        self.wait(lambda: not w.prep_controller.admission_pending)
        saved, sibling = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(sibling, self.jobs[1])
        self.assertEqual(saved['prepared'], original['prepared'])
        self.assertEqual(saved['operations'][0], original['operations'][0])
        self.assertEqual([op['operation'] for op in saved['operations']], ['double', 'downbeat'])
        self.assertFalse(saved['error'])
        self.assertEqual(saved['grid'][0][:2], [1, 0])
        self.close_window()
        self.make_window()
        self.ready_selection()
        self.finish_selected()
        self.assertEqual(self.native.applied, [op['id'] for op in saved['operations']])
        self.assertEqual(self.window.settings[prep_edits.KEY], [sibling])
        actual = [[b.number, b.time_ms, b.tempo / 100] for b in rekordbox_grid.read_grid(self.native.dat)]
        self.assertEqual(actual, saved['grid'])

    def test_set_on_existing_downbeat_retries_only_its_prepared_head(self):
        original = self.restore_endpoint_failure()
        self.ready_selection()
        w = self.window
        w.player_bar.wave._position_ms = next(row[1] for row in original['grid'] if row[0] == 1)
        self.assertTrue(w._edit_grid('downbeat'))
        self.finish_selected()
        self.assertEqual(self.native.applied, [original['operations'][0]['id']])
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [self.jobs[1]])

    def title_job(self, tid):
        from soundbox.rekordbox_metadata_store import request_for
        track = self.library.tracks_by_id[tid]
        request = request_for(self.library.source_library_id, track.native_id, track.source_uuid,
                              track.path, 'title', 'Generated change', track.name,
                              operation_id=UUID(int=5000 + int(tid)).hex)
        return dict(id=request['operation_id'], source=str(self.source),
                    library_id=self.library.source_library_id, local_id=tid,
                    native_id=track.native_id, track_uuid=track.source_uuid,
                    path=str(track.path), field='title', value=request['value'],
                    request=request, retry=False, error='')

    def test_parked_tempo_pins_native_metadata_row_across_restart_until_ack(self):
        from desktop.metadata_controller import KEY
        metadata = self.title_job('7')
        original = self.restore_endpoint_failure(metadata_jobs=[metadata])
        turns = []

        def capture(_turn, window):
            saved = read_state(self.repository.path)['settings']
            turns.append((deepcopy(window.settings[KEY]), saved[KEY], saved[prep_edits.KEY]))

        for attempt in range(2):
            if attempt:
                self.close_window()
                self.repository = StateRepository(self.root / 'app/library.json')
                self.make_window()
            w = self.window
            controller = w.metadata_controller
            # Stop at the native metadata dispatch boundary, after real timer
            # delivery and admission. No test call to pump after grid retry.
            self.enterContext(mock.patch.object(controller, '_dispatch_legacy_field', side_effect=capture))
            self.ready_selection()
            self.assertTrue(w.tag_controller.prep_priority)
            self.wait(lambda: not w.tag_controller.prep_priority, pump=True)
            controller.pump()
            self.assertFalse(turns)
            self.assertFalse(self.native.attempted)
            saved = read_state(self.repository.path)['settings']
            self.assertEqual(saved[prep_edits.KEY][0], original)
            self.assertEqual(saved[KEY], [metadata])
            self.assertEqual(controller.pending, [metadata])

        controller.timer.stop()
        w.player_bar.wave._position_ms = next(row[1] for row in original['grid'] if row[0] == 1)
        self.assertTrue(w._edit_grid('downbeat'))
        self.finish_selected()
        self.wait(lambda: bool(turns))
        self.assertEqual(self.native.applied, [original['operations'][0]['id']])
        self.assertTrue(all(turn == ([metadata], [metadata], [self.jobs[1]]) for turn in turns))

    def test_real_tempo_retry_releases_only_the_joined_group_between_fields(self):
        from desktop.metadata_batch import MetadataReadbackGroup
        from desktop.metadata_controller import KEY
        from soundbox.rekordbox_metadata_store import request_for
        title = self.title_job('8')
        request = request_for(title['library_id'], title['native_id'], title['track_uuid'],
                              title['path'], 'artist', 'Artist', '')
        jobs = [title, dict(title, id=request['operation_id'], field='artist', value='Artist', request=request)]
        original = self.restore_endpoint_failure(metadata_jobs=jobs)
        w = self.window
        controller = w.metadata_controller
        with mock.patch.object(controller, '_dispatch_legacy_field') as dispatch:
            self.ready_selection()
            self.wait(lambda: not w.tag_controller.prep_priority, pump=True)
            controller.timer.stop()
            dispatch.reset_mock()
            group = MetadataReadbackGroup(jobs, controller._truth_epoch(), controller._truth_source_context())
            controller._readback_group = group
            group.record(title, None)
            controller._reserve_readback_group(group)
            w.player_bar.wave._position_ms = next(row[1] for row in original['grid'] if row[0] == 1)
            self.assertTrue(w._edit_grid('downbeat'))
            self.wait(lambda: w.tag_controller.prep_priority and not w.prep_controller.busy)
            self.assertFalse(read_state(self.repository.path)['settings'][prep_edits.KEY][0]['error'])
            controller.pump()
            self.assertFalse(w.tag_controller.source_ack_pending)
            self.assertIsNone(controller._readback_group)
            self.finish_selected()
            self.wait(lambda: dispatch.called)
        self.assertEqual(self.native.applied, [original['operations'][0]['id']])
        self.assertEqual(controller.pending, jobs)
        self.assertEqual(read_state(self.repository.path)['settings'][KEY], jobs)

    def test_parked_tempo_splits_deferred_metadata_group_without_losing_request(self):
        from desktop.metadata_batch import MetadataReadbackGroup
        from desktop.metadata_controller import KEY
        jobs = [self.title_job('8'), self.title_job('7')]
        self.restore_endpoint_failure(metadata_jobs=jobs)
        w = self.window
        controller = w.metadata_controller
        with mock.patch.object(controller, '_dispatch_legacy_field'):
            self.ready_selection()
            self.wait(lambda: not w.tag_controller.prep_priority, pump=True)
        controller.timer.stop()
        controller._readback_group = MetadataReadbackGroup(
            jobs, controller._truth_epoch(), controller._truth_source_context())
        controller._readback_group.continuation = controller._group_continuation(controller._readback_group)
        with mock.patch.object(controller, 'reason', return_value=''), \
                mock.patch.object(w.tag_controller, 'native_permission_intent_required', return_value=False), \
                mock.patch.object(w.tag_controller, '_run_source_job', return_value=False) as dispatch:
            controller.pump()
            dispatch.assert_called_once()
            self.assertIsNone(controller._readback_group)
            controller.timer.stop()
            controller.pump()
            self.assertEqual(dispatch.call_count, 2)
            self.assertIsNone(controller._readback_group)
        controller.timer.stop()
        self.assertEqual(controller.pending, jobs)
        self.assertEqual(read_state(self.repository.path)['settings'][KEY], jobs)

    def test_full_history_allows_only_retry_at_existing_bar_start(self):
        original = self.restore_endpoint_failure(full=True)
        self.ready_selection()
        w = self.window
        self.assertEqual(len(original['operations']), 2048)
        w.player_bar.wave._position_ms = next(row[1] for row in original['grid'] if row[0] == 2)
        self.assertFalse(w._edit_grid('downbeat'))
        self.assertFalse(w._edit_grid('shift', 1))
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], self.jobs)
        w.player_bar.wave._position_ms = next(row[1] for row in original['grid'] if row[0] == 1)
        self.assertTrue(w._edit_grid('downbeat'))
        self.wait(lambda: not w.prep_controller.admission_pending and not w.prep_controller.busy)
        saved, sibling = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved, {**original, 'error': ''})
        self.assertEqual(sibling, self.jobs[1])
        self.assertFalse(self.native.attempted)

    def reopen_with_pending(self, expected):
        self.assertFalse(self.native.attempted)
        self.assertIsNot(self.window.shutdown(), False)
        self.assertTrue(self.window._shutdown_complete)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], expected)
        self.close_window()
        self.repository = StateRepository(self.root / 'app/library.json')
        self.make_window()
        self.assertEqual(self.window.prep_controller.pending, expected)

    def test_last_track_retry_preserves_queue_and_rejects_another_track(self):
        self.close_window()
        # Valid retained jobs from other tracks. Neither selected track has work yet.
        jobs = []
        for index in range(255):
            tid = str(100 + index)
            job = deepcopy(self.jobs[1])
            job.update(track_id=tid, native_id=tid, source_uuid=str(UUID(int=5000 + index)),
                       id=str(UUID(int=6000 + index)))
            job['operations'][0]['id'] = str(UUID(int=7000 + index))
            jobs.append(job)
        prep_edits.validate(jobs)
        self.initial['settings'][prep_edits.KEY] = jobs
        self.repository.save(self.initial)
        w = self.make_window()
        prep = w.prep_controller
        lane = prep.state_lane

        # A new job captures the generated recording's duration from the deck.
        w.player_bar._dur = 31_000

        def refuse_extra():
            self.assertFalse(prep.request_cue('8', 'memory', 0, 'add', 2000))
            self.assertEqual(w.status_label.text(), 'Wait for pending cue/grid edits to finish')
            self.assertIsNone(prep.requested_cues('8'))

        with mock.patch.object(self.repository, 'commit_patch', side_effect=OSError('Generated full disk')):
            self.assertTrue(prep.request_cue('7', 'hot', 0, 'add', 1000), w.status_label.text())
            accepted = deepcopy(lane.job('7'))
            refuse_extra()
            self.wait(lambda: not prep.admission_pending)
        self.assertIn('Generated full disk', prep.admission_error)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], jobs)
        self.assertTrue(lane.retry())
        self.wait(lambda: not prep.admission_pending)
        self.assertFalse(prep.admission_error)
        refuse_extra()
        self.reopen_with_pending([*jobs, accepted])
        w = self.window
        prep = w.prep_controller
        refuse_extra()

    def test_bulk_limit_retry_preserves_order_through_shutdown(self):
        self.close_window()
        job = self.initial['settings'][prep_edits.KEY][0]
        job['duration'] = 960
        job['grid'] = [[i % 4 + 1, 40 + round(i * 60000 / 128), 128.0] for i in range(2048)]
        self.repository.save(self.initial)
        w = self.make_window()
        self.open_track()
        prep = w.prep_controller
        lane = prep.state_lane
        durable = []
        lane.gesture_durable.connect(durable.append)
        with mock.patch.object(self.repository, 'commit_prep_record_update',
                               side_effect=OSError('Generated bulk storage failure')):
            for i in range(128):
                self.assertTrue(prep.request_grid('7', 'shift', 1 if i % 2 == 0 else -1))
            accepted = [row['gesture'].operation_id for row in lane.queue]
            self.assertEqual(len(set(accepted)), 128)
            before = list(w.player_bar.wave._beat_times)
            self.assertFalse(prep.request_grid('7', 'shift', 1))
            self.assertEqual(w.status_label.text(), 'Wait for pending cue/grid edits to finish')
            self.assertEqual(w.player_bar.wave._beat_times, before)
            self.wait(lambda: not prep.admission_pending)
        self.assertIn('Generated bulk storage failure', prep.admission_error)
        self.assertEqual([row['gesture'].operation_id for row, _ in lane.failed], accepted)
        self.assertEqual(durable, [])
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY],
                         self.initial['settings'][prep_edits.KEY])
        self.assertTrue(lane.retry())
        self.assertIsNot(w.shutdown(), False)
        self.assertTrue(w._shutdown_complete)
        self.assertEqual(durable, accepted)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[1], self.jobs[1])
        self.assertEqual(saved[0]['grid'], job['grid'])
        self.assertEqual(saved[0]['operations'][:1], job['operations'])
        self.assertEqual([op['id'] for op in saved[0]['operations'][1:]], accepted)
        self.reopen_with_pending(saved)

    def test_bulk_admission_excludes_local_and_native_ack_rows(self):
        self.ready_selection()
        w = self.window
        lane = w.prep_controller.state_lane
        track = w.lib.tracks_by_id['7']
        self.assertFalse(lane.pending)
        try:
            lane.queue.extend(dict(kind='bulk', tid='7') for _ in range(127))
            for kind in ('fast', 'save'):
                lane.queue.append(dict(kind=kind, tid='7', committed=lambda: None))
            with mock.patch.object(lane, 'schedule'), mock.patch.object(w.prep_controller, '_status'):
                self.assertTrue(lane.admit_preparation(track, 'grid', 'shift', 1))
                self.assertFalse(lane.admit_preparation(track, 'grid', 'shift', 1))
        finally:
            lane.queue.clear()

    def test_endpoint_recovery_preserves_live_errors_and_analysis_lock(self):
        self.restore_endpoint_failure()
        self.ready_selection()
        w = self.window
        controller = w.prep_controller
        controller.errors['7'] = 'Unverified grid/audio end bounds'
        self.assertFalse(w._edit_grid('downbeat'))
        controller.errors.clear()
        track = w.lib.tracks_by_id['7']
        w.lib.tracks_by_id['7'] = replace(track, info={**track.info, 'nativeAnalysisFlags': 0x80})
        self.assertFalse(w._edit_grid('downbeat'))
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], self.jobs)
        self.assertFalse(self.native.attempted)

    def test_actual_load_producer_shift_prepared_and_completed_ack_use_same_owned_path(self):
        selected = self.ready_selection()
        controller = self.window.prep_controller
        self.assertIs(controller.grid_view('7')[0], selected.rows)
        self.assertIs(selected.rows, selected.frozen_job['grid'])
        self.assertIs(selected.witness.job, selected.frozen_job)
        self.assertIs(selected.witness.rows, selected.rows)
        expected = prep_edits.grid_edit(self.jobs[0]['grid'], 'shift', 1, 31, native=True)
        with mock.patch.object(self.window, '_commit_prep_grid',
                               wraps=self.window._commit_prep_grid) as submitted:
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.wait(lambda: not controller.admission_pending)
            saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
            operation_ids = [op['id'] for op in saved[0]['operations']]
            self.assertEqual(len(operation_ids), 2)
            self.assertEqual(saved[0]['grid'], expected)
            self.assertFalse(self.native.applied)
            self.assertEqual(self.window.player_bar.wave._beat_times, [row[1] for row in expected])
            self.finish_selected()
        requests = [call.args[0] for call in submitted.call_args_list]
        self.assertEqual(len(requests), 5)
        self.assertEqual(requests[0].operation_id, operation_ids[-1])
        self.assertEqual([request.kind for request in requests[1:]],
                         ['prepared', 'completed', 'prepared', 'completed'])
        self.assertEqual([request.head_id for request in requests[1:] if request.kind == 'completed'],
                         operation_ids)
        self.assertEqual(self.native.applied, operation_ids)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [self.jobs[1]])
        self.assertEqual(self.window.settings[prep_edits.KEY], [self.jobs[1]])
        self.assertEqual([[beat.number, beat.time_ms, beat.tempo / 100]
                          for beat in rekordbox_grid.read_grid(self.native.dat)], expected)

    def test_accepted_shift_and_native_ack_survive_navigation_without_repainting_other_track(self):
        selected = self.ready_selection()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.repository.commit_prep_record_update

        def commit(patch, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated navigation hold timed out')
            return original(patch, **kwargs)

        with mock.patch.object(self.repository, 'commit_prep_record_update', side_effect=commit):
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.wait(entered.is_set)
            self.open_track('8')
            self.assertIsNone(self.window.prep_controller.prepared_grid_selection('7'))
            self.assertFalse(self.window._edit_grid('shift', 1, track_id='7'))
            release.set()
            self.wait(lambda: not self.window.prep_controller.admission_pending)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(len(saved[0]['operations']), len(selected.predecessor_ids) + 1)
        self.finish_selected()
        self.assertEqual(len(self.native.applied), 2)
        self.assertEqual(self.window.player_bar.current_track(), '8')
        self.assertEqual(self.window.player_bar._analysis_parts['beats'], self.jobs[1]['grid'])
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [self.jobs[1]])

    def test_ordinary_save_cannot_rebind_changed_or_replaced_bulk_intentions(self):
        self.open_track('7')
        controller = self.window.prep_controller
        lane = controller.state_lane
        original = controller._owned_queue_capture()
        with mock.patch('desktop.prep_state._BULK_GRID_ROWS', 64):
            self.assertTrue(controller.request_grid('7', 'shift', 1))
        row = lane.queue[-1]
        self.assertEqual(row['kind'], 'bulk')
        changed = deepcopy(original.owned.queue)
        changed[0]['operations'][0]['id'] = str(UUID(int=7300))
        altered = admission.capture_queue(admission.prepare_owned_queue(changed, self.repository))
        replacement = admission.capture_queue(admission.prepare_owned_queue(
            deepcopy(original.owned.queue), self.repository))
        with mock.patch.object(controller, '_owned_queue_capture', return_value=altered):
            lane._advance_unchanged_bulk('8', original)
        self.assertIs(row['admission_capture'].owned, original.owned)
        with mock.patch.object(controller, '_owned_queue_capture', return_value=replacement):
            lane._advance_unchanged_bulk('7', original)
            lane._advance_unchanged_bulk('8', altered)
        self.assertIs(row['admission_capture'].owned, original.owned)
        self.wait(lambda: not controller.admission_pending)
        self.assertFalse(lane.failed)

    def test_multi_song_publication_borrows_the_existing_collection_owner(self):
        from desktop.tag_creation import TagCreationMixin
        window = self.window
        policy = window.prep_controller.state_lane.grid_collections
        with mock.patch.object(window, '_publish_created_library', create=True) as publish, \
                mock.patch.object(policy, 'activity', wraps=policy.activity) as activity:
            TagCreationMixin._publish_metadata_library(window, window.lib, ('7',))
            activity.assert_not_called()
            TagCreationMixin._publish_metadata_library(window, window.lib, ('7','8'))
            activity.assert_called_once_with()
            self.assertEqual(publish.call_count, 2)

    def test_bulk_navigation_keeps_quiet_window_across_shorter_publications(self):
        import gc
        from soundbox import source_truth
        w = self.window
        policy = w.prep_controller.state_lane.grid_collections
        previous = gc.get_threshold()
        self.addCleanup(gc.set_threshold, *previous)
        self.addCleanup(policy.restore)
        gc.set_threshold(*policy._normal)
        with mock.patch.dict(w.settings, {source_truth.MIGRATION: dict(order=['a'], cursor=0)}):
            w._defer_library_prep()
            self.assertEqual(gc.get_threshold(), policy._burst)
            policy.activity()
            self.assertGreater(policy.timer.remainingTime(), 1000)
            policy.restore()
            w.settings[source_truth.MIGRATION]['cursor'] = 1
            w._defer_library_prep()
            self.assertEqual(gc.get_threshold(), policy._normal)

    def test_bulk_collection_policy_restores_on_idle_stop_and_destruction(self):
        import gc
        from PySide6.QtCore import QEvent, QObject
        from desktop.prep_state import _GridCollections

        original = gc.get_threshold()
        enabled = gc.isenabled()
        controller = self.window.prep_controller
        policy = controller.state_lane.grid_collections
        normal = (2000, 10, 10)
        burst = (2000, 10, 100)
        parent = QObject()
        temporary = _GridCollections(parent)
        try:
            gc.enable()
            gc.set_threshold(*normal)
            self.open_track('7')
            samples = []
            controller.state_lane.gesture_prepared.connect(
                lambda *_: samples.append((gc.isenabled(), gc.get_threshold())))
            with mock.patch('desktop.prep_state._BULK_GRID_ROWS', len(self.rows)):
                self.assertTrue(controller.request_grid('7', 'shift', 1))
                self.wait(lambda: not controller.admission_pending)
            self.assertEqual(samples, [(True, burst)])
            self.wait(lambda: not policy.timer.isActive())
            self.assertEqual(gc.get_threshold(), normal)

            policy.activity()
            self.assertEqual(gc.get_threshold(), burst)
            controller.stop()
            self.assertEqual(gc.get_threshold(), normal)

            temporary.activity()
            self.assertEqual(gc.get_threshold(), burst)
            parent.deleteLater()
            self.app.sendPostedEvents(parent, QEvent.DeferredDelete)
            self.assertEqual(gc.get_threshold(), normal)
            self.assertTrue(gc.isenabled())
        finally:
            policy.restore()
            temporary.restore()
            gc.set_threshold(*original)
            (gc.enable if enabled else gc.disable)()

    def test_bulk_collection_policy_respects_external_configuration(self):
        import gc

        original = gc.get_threshold()
        enabled = gc.isenabled()
        policy = self.window.prep_controller.state_lane.grid_collections
        normal = (2000, 10, 10)
        custom = (1273, 17, 42)
        try:
            gc.disable()
            gc.set_threshold(*normal)
            policy.activity()
            self.assertFalse(gc.isenabled())
            self.assertEqual(gc.get_threshold(), normal)
            gc.enable()
            for settings in (custom, (2000, 10, 100)):
                gc.set_threshold(*settings)
                policy.activity()
                policy.restore()
                self.assertEqual(gc.get_threshold(), settings)
            gc.set_threshold(*normal)
            policy.activity()
            self.assertEqual(gc.get_threshold(), (2000, 10, 100))
            gc.set_threshold(*custom)
            policy.restore()
            self.assertEqual(gc.get_threshold(), custom)
        finally:
            policy.restore()
            gc.set_threshold(*original)
            (gc.enable if enabled else gc.disable)()

    def test_deferred_noop_requires_the_entire_captured_queue_even_on_sibling_drift(self):
        self.open_track('7')
        controller = self.window.prep_controller
        lane = controller.state_lane
        durable = []
        lane.gesture_durable.connect(durable.append)
        with mock.patch('desktop.prep_state._BULK_GRID_ROWS', len(self.rows)):
            self.assertTrue(controller.request_cue('7', 'hot', 0, 'delete', None))
            first = lane.queue[-1]['gesture'].operation_id
            self.wait(lambda: not controller.admission_pending)
            self.assertEqual(durable, [first])
            self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], self.jobs)

            self.assertTrue(controller.request_cue('7', 'hot', 0, 'delete', None))
            second = lane.queue[-1]['gesture'].operation_id
            changed = deepcopy(self.jobs)
            changed[1]['error'] = 'Attention on other song'
            patch = self.repository.prepare_patch({('settings', prep_edits.KEY): changed})
            self.repository.commit_patch(patch)
            self.wait(lambda: not controller.admission_pending)
        self.assertEqual(durable, [first])
        self.assertEqual([row['gesture'].operation_id for row, _ in lane.failed], [second])
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], changed)
        self.assertEqual(self.native.applied, [])

    def test_short_cue_then_long_grid_across_tracks_keeps_both_intentions(self):
        self.close_window()
        long_job = self.initial['settings'][prep_edits.KEY][1]
        long_job['error'] = ''
        long_job['duration'] = 960
        long_job['grid'] = [[i % 4 + 1, 40 + round(i * 60000 / 128), 128.0]
                            for i in range(2048)]
        self.repository.save(self.initial)
        self.window = self.make_window()
        controller = self.window.prep_controller
        lane = controller.state_lane
        self.open_track('7')
        self.assertTrue(controller.request_cue('7', 'hot', 0, 'add', 1000))
        self.open_track('8')
        self.assertTrue(controller.request_grid('8', 'shift', 1))
        self.assertEqual([row['kind'] for row in lane.queue], ['admit', 'bulk'])
        gesture = lane.queue[-1]['gesture']
        self.wait(lambda: not controller.admission_pending)
        self.assertFalse(lane.failed, controller.errors)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[0]['cues'][0]['slot'], 0)
        self.assertEqual(saved[1]['operations'][-1]['id'], gesture.operation_id)
        self.assertEqual(saved[1]['grid'], prep_edits.operation(long_job, 'grid', 'shift', 1)['grid'])

    def test_rapid_opposing_shift_intentions_keep_separate_ids_and_ordered_arithmetic(self):
        self.ready_selection()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.repository.commit_prep_record_update

        def commit(patch, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated rapid shift hold timed out')
            return original(patch, **kwargs)

        with mock.patch.object(self.repository, 'commit_prep_record_update', side_effect=commit), \
                mock.patch.object(self.window, '_commit_prep_grid',
                                  wraps=self.window._commit_prep_grid) as submitted:
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.wait(entered.is_set)
            self.assertTrue(self.window._edit_grid('shift', -1, track_id='7'))
            release.set()
            self.wait(lambda: not self.window.prep_controller.admission_pending)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        operations = saved[0]['operations']
        self.assertEqual([op['value'] for op in operations], [1, 1, -1])
        self.assertEqual(len({op['id'] for op in operations}), 3)
        requests = [call.args[0] for call in submitted.call_args_list]
        self.assertEqual([request.operation_id for request in requests], [op['id'] for op in operations[1:]])
        expected = prep_edits.grid_edit(prep_edits.grid_edit(self.jobs[0]['grid'], 'shift', 1,
            31, native=True), 'shift', -1, 31, native=True)
        self.assertEqual(saved[0]['grid'], expected)
        self.assertEqual(saved[1], self.jobs[1])
        self.assertFalse(self.native.applied)

    def test_shutdown_drains_an_already_accepted_queued_shift(self):
        self.ready_selection()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.assertTrue(self.window.prep_controller.admission_pending)
        self.window.shutdown()
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual([op['value'] for op in saved[0]['operations']], [1, 1])
        self.assertFalse(self.window.prep_controller.admission_pending)
        self.assertFalse(self.native.applied)
        self.assertEqual(saved[1], self.jobs[1])

    def test_shutdown_joins_an_inflight_shift_commit_without_discarding_the_command(self):
        self.ready_selection()
        entered, release = self.hold_next_commit()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(entered.is_set)
        QTimer.singleShot(5, release.set)
        self.window.shutdown()
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual([op['value'] for op in saved[0]['operations']], [1, 1])
        self.assertFalse(self.window.prep_controller.admission_pending)
        self.assertFalse(self.native.applied)

    def test_shutdown_confirms_inflight_native_head_ack_and_retains_its_newer_suffix(self):
        self.ready_selection()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        before = read_state(self.repository.path)['settings'][prep_edits.KEY][0]
        head, suffix = (op['id'] for op in before['operations'])

        def completed_head(stage):
            return bool(self.native.applied == [head] and stage
                        and stage[1] == (suffix,))

        entered, release = self.hold_next_commit(completed_head)
        self.wait(entered.is_set, pump=True)
        QTimer.singleShot(5, release.set)
        self.window.shutdown()
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual([op['id'] for op in saved[0]['operations']], [suffix])
        self.assertIsNone(saved[0]['prepared'])
        self.assertEqual(saved[1], self.jobs[1])
        self.assertEqual(self.native.applied, [head])
        self.assertFalse(self.window.prep_controller.admission_pending)

    def test_accepted_fast_shift_then_unsupported_operation_recomputes_from_its_durable_result(self):
        self.ready_selection()
        entered, release = self.hold_next_commit()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(entered.is_set)
        QTimer.singleShot(5, release.set)
        self.assertTrue(self.window._edit_grid('double', track_id='7'))
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        expected = prep_edits.grid_edit(prep_edits.grid_edit(self.jobs[0]['grid'], 'shift', 1,
            31, native=True), 'double', 0, 31, native=True)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[0]['grid'], expected)
        self.assertEqual([op['operation'] for op in saved[0]['operations']], ['shift', 'shift', 'double'])
        self.assertFalse(self.window.prep_controller.admission_error)
        self.assertEqual(saved[1], self.jobs[1])
        self.assertFalse(self.native.applied)

    def test_clipping_fallback_after_fast_shift_retains_sequential_arithmetic_and_prefix(self):
        self.ready_selection()
        entered, release = self.hold_next_commit()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(entered.is_set)
        QTimer.singleShot(5, release.set)
        self.assertTrue(self.window._edit_grid('shift', -100, track_id='7'))
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        expected = prep_edits.grid_edit(prep_edits.grid_edit(self.jobs[0]['grid'], 'shift', 1,
            31, native=True), 'shift', -100, 31, native=True)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[0]['grid'], expected)
        self.assertEqual([op['value'] for op in saved[0]['operations']], [1, 1, -100])
        self.assertEqual(len(expected), len(self.rows) - 1)
        self.assertFalse(self.window.prep_controller.admission_error)
        self.assertFalse(self.native.applied)

    def test_cue_overlap_keeps_captured_position_and_immediate_overlay_behind_fast_shift(self):
        self.ready_selection()
        entered, release = self.hold_next_commit()
        with mock.patch.object(self.window, '_commit_prep_grid',
                               wraps=self.window._commit_prep_grid) as submitted:
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.wait(entered.is_set)
            with mock.patch.object(self.window.player_bar.player, 'position', return_value=1234):
                self.assertTrue(self.window._edit_cue('hot', 0, 'add'))
            self.assertEqual(self.window.player_bar.cue_panel._cues['hot'][0]['position_ms'], 1234)
            self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], self.jobs)
            release.set()
            self.wait(lambda: not self.window.prep_controller.admission_pending)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        operations = saved[0]['operations']
        self.assertEqual([op['kind'] for op in operations], ['grid', 'grid', 'cue'])
        self.assertEqual(operations[-1]['position'], 1234)
        self.assertEqual(saved[0]['cues'], [dict(kind='hot', slot=0, position_ms=1234,
            end_ms=-1, type='single', label='')])
        self.assertEqual(saved[0]['grid'], prep_edits.grid_edit(self.jobs[0]['grid'], 'shift', 1,
            31, native=True))
        requests = [call.args[0] for call in submitted.call_args_list]
        cue_requests = [request for request in requests if type(request).__name__ == 'CueRequest']
        self.assertEqual(len(cue_requests), 1)
        self.assertEqual(cue_requests[0].position, 1234)
        self.assertEqual(cue_requests[0].operation_id, operations[-1]['id'])
        self.assertEqual(saved[1], self.jobs[1])
        self.assertFalse(self.native.applied)

    def test_stale_optional_selection_cue_fallback_joins_the_accepted_fast_predecessor(self):
        self.ready_selection()
        entered, release = self.hold_next_commit()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(entered.is_set)
        self.window.player_bar.reserve_load_request()
        self.assertIsNone(self.window.prep_controller.prepared_grid_selection('7'))
        QTimer.singleShot(5, release.set)
        with mock.patch.object(self.window.player_bar.player, 'position', return_value=2345):
            self.assertTrue(self.window._edit_cue('hot', 0, 'add'))
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual([op['kind'] for op in saved[0]['operations']], ['grid', 'grid', 'cue'])
        self.assertEqual(saved[0]['cues'][0]['position_ms'], 2345)
        self.assertEqual(saved[0]['grid'], prep_edits.grid_edit(self.jobs[0]['grid'], 'shift', 1,
            31, native=True))
        self.assertFalse(self.window.prep_controller.admission_error)
        self.assertFalse(self.native.applied)

    def test_zero_shift_of_fractional_saved_tempo_keeps_original_normalization_fallback(self):
        self.close_window()
        for row in self.jobs[0]['grid']:
            row[2] = 128.123
        self.initial['settings'][prep_edits.KEY] = deepcopy(self.jobs)
        self.repository.save(self.initial)
        self.window = self.make_window()
        selected = self.ready_selection()
        self.assertFalse(selected.zero_shift_noop)
        expected = prep_edits.grid_edit(self.jobs[0]['grid'], 'shift', 0, 31, native=True)
        self.assertNotEqual(expected, self.jobs[0]['grid'])
        with mock.patch.object(self.window, '_commit_prep_grid',
                               wraps=self.window._commit_prep_grid) as submit:
            self.assertTrue(self.window._edit_grid('shift', 0, track_id='7'))
            self.wait(lambda: not self.window.prep_controller.admission_pending)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[0]['grid'], expected)
        self.assertTrue(all(row[2] == 128.12 for row in saved[0]['grid']))
        self.assertEqual([op['value'] for op in saved[0]['operations']], [1, 0])
        self.assertEqual(len(submit.call_args_list), 1)
        request = submit.call_args.args[0]
        self.assertIs(type(request), admission.GridRequest)
        self.assertEqual((request.operation, request.value), ('shift', 0))
        self.assertFalse(self.native.applied)

    def test_source_occurrence_aba_fences_old_accepted_publication_without_native_dispatch(self):
        self.ready_selection()
        original_occurrence = self.window._prep_source_occurrence()
        entered, release = self.hold_next_commit()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(entered.is_set)
        other_source = self.root / 'other-master.db'
        other_source.write_bytes(b'Other generated source identity')
        self.window.lib = replace(self.library, source=other_source,
                                  source_library_id='another-generated-library')
        self.window._prep_source_occurrence()
        self.window.lib = self.library
        self.assertIsNot(self.window._prep_source_occurrence(), original_occurrence)
        release.set()
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        self.assertTrue(self.window.prep_controller.admission_error)
        self.assertIsNone(self.window.prep_controller.prepared_grid_selection('7'))
        self.assertFalse(self.native.applied)
        self.window.prep_controller.retry()
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        self.assertFalse(self.native.applied)

    def test_real_restore_replaces_owned_ingress_and_fences_an_old_held_shift(self):
        self.ready_selection()
        old_repository = self.repository
        entered, release = self.hold_next_commit()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(entered.is_set)
        restored = self.root / 'selected-restore'
        restored_repository = StateRepository(restored / 'library.json')
        restored_repository.save({'settings': {prep_edits.KEY: [self.jobs[1]],
            'theme_accent': '#1234ab', 'rekordbox_db_path': str(self.source)}})
        with self.assertRaisesRegex(ValueError, 'pending native edits'):
            backup.restore_backup(old_repository.path.parent, restored)
        self.assertEqual(read_state(old_repository.path)['settings'][prep_edits.KEY], self.jobs)
        # Simulate an independent completed head, then preserve its exact remaining queue.
        other = StateRepository(old_repository.path)
        other.load()
        other.save({'settings': {prep_edits.KEY: [self.jobs[1]]}})
        backup.restore_backup(old_repository.path.parent, restored)
        self.window._load_state()
        self.repository = self.window._state_repository
        self.assertIsNot(self.repository, old_repository)
        self.assertIsNotNone(self.window._prep_owned_queue)
        self.assertIs(self.window.settings[prep_edits.KEY], self.window._prep_owned_queue.queue)
        release.set()
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [self.jobs[1]])
        self.assertEqual(self.window.settings[prep_edits.KEY], [self.jobs[1]])
        self.assertEqual(self.window.settings['theme_accent'], '#1234ab')
        self.assertIsNone(self.window.prep_controller.prepared_grid_selection('7'))
        self.assertFalse(self.native.applied)

    def test_native_completed_ack_publication_failure_never_revives_retired_source_head(self):
        self.ready_selection()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        before = read_state(self.repository.path)['settings'][prep_edits.KEY][0]
        head, suffix = (op['id'] for op in before['operations'])
        original = admission.bind_publication
        failed = threading.Event()
        committed_after = []

        def bind(prepared, current_owner=None):
            if (type(prepared.request).__name__ == 'SourceAckRequest'
                    and prepared.request.kind == 'completed' and not failed.is_set()):
                committed_after.append(read_state(self.repository.path)['settings'][prep_edits.KEY])
                failed.set()
                raise OSError('Generated postcommit native ACK publication failure')
            return original(prepared, current_owner)

        with mock.patch.object(admission, 'bind_publication', side_effect=bind):
            self.wait(lambda: failed.is_set() and not self.window.prep_controller.busy
                      and not self.window.prep_controller.admission_pending, pump=True)
        self.assertEqual(self.native.applied, [head])
        self.assertEqual(self.native.attempted, [head])
        self.assertEqual(len(committed_after), 1)
        self.assertEqual([op['id'] for op in committed_after[0][0]['operations']], [suffix])
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], committed_after[0])
        self.assertTrue(self.window.prep_controller.errors or self.window.prep_controller.admission_error)

    def test_native_worker_does_not_mix_frozen_job_with_later_mutable_operation_alias(self):
        self.ready_selection()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        alias = self.window.settings[prep_edits.KEY][0]['operations'][0]
        original_id = alias['id']
        replacement_id = str(UUID(int=99999))
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        snapshot = self.native.snapshot
        held = [False]

        def held_snapshot():
            if not held[0]:
                held[0] = True
                entered.set()
                if not release.wait(5):
                    raise RuntimeError('Generated native snapshot hold timed out')
            return snapshot()

        with mock.patch.object(self.native, 'snapshot', side_effect=held_snapshot):
            self.wait(entered.is_set, pump=True)
            alias['id'] = replacement_id
            alias['value'] = 2
            release.set()
            self.wait(lambda: not self.window.prep_controller.busy
                      and not self.window.prep_controller.admission_pending)
        self.assertNotIn(replacement_id, self.native.attempted)
        for operation_id, request in zip(self.native.attempted, self.native.requests, strict=True):
            self.assertEqual(operation_id, original_id)
            self.assertEqual(request.value, 1)
        canonical = read_state(self.repository.path)['settings'][prep_edits.KEY]
        for job in canonical:
            self.assertNotIn(replacement_id, [op['id'] for op in job['operations']])
            if job['prepared'] is not None:
                self.assertNotEqual(job['prepared']['operation_id'], replacement_id)

    def test_old_source_worker_error_cannot_stamp_or_save_the_replacement_source_job(self):
        self.ready_selection()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def old_source_failure(_request):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated source failure hold timed out')
            raise OSError('Error from the departed source')

        with mock.patch.object(self.native, 'apply', side_effect=old_source_failure):
            self.wait(entered.is_set, pump=True)
            other_source = self.root / 'replacement-master.db'
            other_source.write_bytes(b'New generated source')
            replacement_jobs = deepcopy(self.jobs)
            replacement_jobs[0].update(source=str(other_source), library_id='replacement-library',
                native_id='70', source_uuid=str(UUID(int=7000)))
            replacement_track = replace(self.library.tracks_by_id['7'], source_native_id='70',
                                         source_uuid=replacement_jobs[0]['source_uuid'])
            self.window.lib = replace(self.library, source=other_source,
                source_library_id='replacement-library',
                tracks_by_id={**self.library.tracks_by_id, '7': replacement_track})
            self.window._prep_source_occurrence()
            self.repository.save({'settings': {prep_edits.KEY: replacement_jobs,
                                                'rekordbox_db_path': str(other_source)}})
            self.window._load_state()
            self.repository = self.window._state_repository
            self.window.prep_controller._native_owner_not_before = time.monotonic() + 3600
            release.set()
            self.wait(lambda: not self.window.prep_controller.busy
                      and not self.window.prep_controller.admission_pending)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], replacement_jobs)
        self.assertEqual(self.window.settings[prep_edits.KEY], replacement_jobs)
        self.assertNotIn('7', self.window.prep_controller.errors)
        self.assertFalse(self.native.applied)

    def test_storage_failure_then_other_track_commit_allows_exact_original_retry(self):
        self.close_window()
        self.jobs[1]['error'] = ''
        self.initial['settings'][prep_edits.KEY] = deepcopy(self.jobs)
        self.repository.save(self.initial)
        self.window = self.make_window()
        self.ready_selection()
        with mock.patch.object(self.window, '_commit_prep_grid',
                               wraps=self.window._commit_prep_grid) as submitted:
            with mock.patch.object(self.repository, 'commit_prep_record_update', side_effect=OSError('Generated full disk')):
                self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
                self.wait(lambda: not self.window.prep_controller.admission_pending)
            self.assertTrue(self.window.prep_controller.admission_error)
            failed_request = submitted.call_args_list[0].args[0]
            self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], self.jobs)
            self.ready_selection('8')
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='8'))
            self.wait(lambda: not self.window.prep_controller.admission_pending)
            other_after = deepcopy(read_state(self.repository.path)['settings'][prep_edits.KEY][1])
            self.assertEqual(len(other_after['operations']), 2)
            self.window.prep_controller.retry()
            self.wait(lambda: not self.window.prep_controller.admission_pending)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertFalse(self.window.prep_controller.admission_error)
        self.assertEqual([op['id'] for op in saved[0]['operations']],
                         [self.jobs[0]['operations'][0]['id'], failed_request.operation_id])
        self.assertEqual(saved[1], other_after)
        self.assertFalse(self.native.attempted)

    def test_final_job_retirement_runs_existing_grid_and_cache_continuation_after_durability(self):
        self.close_window()
        self.jobs = self.jobs[:1]
        self.initial['settings'][prep_edits.KEY] = deepcopy(self.jobs)
        self.repository.save(self.initial)
        self.window = self.make_window()
        self.ready_selection()
        configure = self.window.grid_controller.configure

        def configured():
            self.assertFalse(self.window.prep_controller.pending)
            self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [])
            return configure()

        def cached():
            self.assertFalse(self.window.prep_controller.pending)
            self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [])

        with mock.patch.object(self.window.grid_controller, 'configure', side_effect=configured) as reset_grid, \
                mock.patch.object(self.window, '_cache_library', side_effect=cached) as cache:
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.wait(lambda: not self.window.prep_controller.admission_pending)
            self.finish_selected()
        reset_grid.assert_called_once_with()
        cache.assert_called_once_with()
        self.assertEqual(len(self.native.applied), 2)

    def test_failed_predecessor_notifies_dependent_native_ack_once_and_releases_busy(self):
        selection = self.ready_selection()
        native_request = self.native_prepared_request(selection)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        calls = []
        completed = []

        def commit(_patch, **_kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated predecessor failure hold timed out')
            raise OSError('Generated predecessor storage failure')

        def failed(error):
            calls.append(error)
            self.window.prep_controller.busy = False

        with mock.patch.object(self.repository, 'commit_prep_record_update', side_effect=commit):
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.wait(entered.is_set)
            self.window.prep_controller.busy = True
            self.window.prep_controller.state_lane.save_native(native_request, completed.append, failed)
            release.set()
            self.wait(lambda: not self.window.prep_controller.admission_pending)
            self.assertEqual(len(calls), 1)
            self.assertFalse(self.window.prep_controller.busy)
            self.window.prep_controller.state_lane.retry()
            self.wait(lambda: not self.window.prep_controller.admission_pending)
        self.assertEqual(len(calls), 2)
        self.assertFalse(completed)
        self.assertFalse(self.window.prep_controller.busy)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], self.jobs)

    def test_noncontiguous_dependent_native_ack_notifies_refusal_once_after_predecessor_commit(self):
        selection = self.ready_selection()
        separate = admission.prepare_owned_queue(deepcopy(self.jobs), self.repository)
        other_selection = admission.capture_selection(admission.capture_queue(separate), selection.owner)
        native_request = self.native_prepared_request(other_selection)
        entered, release = self.hold_next_commit()
        calls = []
        completed = []

        def failed(error):
            calls.append(error)
            self.window.prep_controller.busy = False

        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(entered.is_set)
        self.window.prep_controller.busy = True
        self.window.prep_controller.state_lane.save_native(native_request, completed.append, failed)
        release.set()
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        self.assertEqual(len(calls), 1)
        self.assertFalse(completed)
        self.assertFalse(self.window.prep_controller.busy)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(len(saved[0]['operations']), 2)
        self.assertIsNone(saved[0]['prepared'])
        self.assertFalse(self.native.applied)

    def native_ack_storage_failure_retry(self, kind):
        self.ready_selection()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        operations = read_state(self.repository.path)['settings'][prep_edits.KEY][0]['operations']
        head, suffix = (op['id'] for op in operations)
        original = self.repository.commit_prep_record_update
        failed = threading.Event()
        captured = []
        original_prepare = self.repository.prepare_prep_record_update
        stages = {}

        def prepare(values, *, changed_id, base):
            update = original_prepare(values, changed_id=changed_id, base=base)
            job = next((row for row in values if row['track_id'] == '7'), None)
            stage = None if job is None else (
                job['prepared'] is not None, tuple(op['id'] for op in job['operations']))
            # This existing request-equality oracle needs a detached PUBLIC
            # prepared descriptor; no private recipe or capsule field is read.
            descriptor = deepcopy(job['prepared']) if job and kind == 'prepared' else None
            stages[id(update)] = stage, descriptor
            return update

        def commit(patch, **kwargs):
            stage, descriptor = stages[id(patch)]
            prepared_phase = bool(stage and stage[0] and not self.native.applied)
            completed_phase = bool(stage and stage[1] == (suffix,)
                                   and self.native.applied == [head])
            if not failed.is_set() and (prepared_phase if kind == 'prepared' else completed_phase):
                captured.append({'prepared': descriptor})
                failed.set()
                raise OSError('Generated ' + kind + ' ACK storage failure')
            return original(patch, **kwargs)

        with mock.patch.object(self.repository, 'prepare_prep_record_update', side_effect=prepare), \
                mock.patch.object(self.repository, 'commit_prep_record_update', side_effect=commit):
            self.wait(lambda: failed.is_set() and not self.window.prep_controller.busy
                      and not self.window.prep_controller.admission_pending, pump=True)
            self.assertIsNotNone(self.window._prep_owned_queue)
            self.assertTrue(self.window.settings[prep_edits.KEY] is self.window._prep_owned_queue.queue,
                            kind + ' ACK storage failure lost observed queue custody')
            failed_acks = [row['request'] for row, error in self.window.prep_controller.state_lane.failed
                if row.get('kind') == 'fast' and type(row.get('request')).__name__ == 'SourceAckRequest'
                and not getattr(error, 'durable', False)]
            self.assertEqual(len(failed_acks), 1)
            self.assertEqual(failed_acks[0].head_id, head)
            self.assertEqual(failed_acks[0].kind, kind)
            self.assertEqual(self.native.applied, [] if kind == 'prepared' else [head])
            self.window.prep_controller.retry()
            self.finish_selected()
        self.assertEqual(self.native.applied, [head, suffix])
        self.assertEqual(self.native.attempted, [head, suffix])
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [self.jobs[1]])
        if kind == 'prepared':
            self.assertEqual(captured[0]['prepared']['request'],
                             json.loads(json.dumps(asdict(self.native.requests[0]))))

    def test_prepared_native_ack_storage_failure_retries_exact_request_without_losing_custody(self):
        self.native_ack_storage_failure_retry('prepared')

    def test_completed_native_ack_storage_failure_retries_receipt_without_reapplying_source(self):
        self.native_ack_storage_failure_retry('completed')

    def test_supplied_initial_state_uses_full_freeze_and_persists_changed_valid_gui_grid(self):
        self.close_window()
        self.window = self.make_window(initial_state=deepcopy(self.initial))
        self.assertIsNone(self.window._prep_owned_queue)
        self.window.settings[prep_edits.KEY][0]['grid'] = [[1, 0, 119], [2, 505, 119]]
        intended = prep_edits.grid_edit(self.window.settings[prep_edits.KEY][0]['grid'],
                                       'shift', 1, 31, native=True)
        self.open_track()
        with mock.patch.object(self.window, '_commit_prep_grid',
                               side_effect=AssertionError('Unowned producer used fast transport')):
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.wait(lambda: not self.window.prep_controller.admission_pending)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[0]['grid'], intended)
        self.assertEqual(saved[1], self.jobs[1])
        self.assertFalse(self.native.applied)

    def test_readable_but_invalid_saved_prep_is_retained_without_startup_capture(self):
        self.close_window()
        malformed = [{'unexpected': ['Retain this raw saved data', 1]}]
        self.repository.save({'settings': {prep_edits.KEY: malformed,
                                            'rekordbox_db_path': str(self.source)}})
        self.window = self.make_window()
        self.assertIsNone(self.window._prep_owned_queue)
        self.assertEqual(self.window.settings[prep_edits.KEY], malformed)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], malformed)
        self.assertTrue(self.window.prep_controller.reason('7', grid=True))
        self.assertFalse(self.native.applied)

    def test_valid_duplicate_job_uuid_startup_declines_optimization_and_keeps_full_fallback(self):
        self.close_window()
        self.jobs[1]['id'] = self.jobs[0]['id']
        prep_edits.validate(self.jobs)
        self.initial['settings'][prep_edits.KEY] = deepcopy(self.jobs)
        self.repository.save(self.initial)
        self.window = self.make_window()
        self.assertIsNone(self.window._prep_owned_queue)
        self.assertEqual(self.window.settings[prep_edits.KEY], self.jobs)
        self.open_track()
        with mock.patch.object(self.window, '_commit_prep_grid',
                               side_effect=AssertionError('Ambiguous job UUID used fast transport')):
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.wait(lambda: not self.window.prep_controller.admission_pending)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[1], self.jobs[1])
        self.assertEqual(len(saved[0]['operations']), 2)
        self.assertEqual(saved[0]['id'], saved[1]['id'])
        self.assertFalse(self.native.applied)

    def test_private_owned_ingress_legacy_v1_uses_mutable_upgrade_and_original_source_ack(self):
        self.close_window()
        self.jobs[0].update(version=1, native_ready=False)
        prep_edits.validate(self.jobs)
        self.initial['settings'][prep_edits.KEY] = deepcopy(self.jobs)
        self.repository.save(self.initial)
        self.window = self.make_window()
        self.open_track()
        with mock.patch.object(self.window, '_commit_prep_grid',
                               side_effect=AssertionError('Legacy v1 borrowed fast native ACK')):
            self.finish_selected()
        self.assertEqual(self.native.applied, [self.jobs[0]['operations'][0]['id']])
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [self.jobs[1]])
        self.assertEqual([[beat.number, beat.time_ms, beat.tempo / 100]
                          for beat in rekordbox_grid.read_grid(self.native.dat)], self.jobs[0]['grid'])

    def test_private_owned_ingress_missing_v2_binding_keeps_track_fallback_source_route(self):
        self.close_window()
        for key in ('native_id', 'source_uuid', 'native_path'):
            self.jobs[0].pop(key)
        prep_edits.validate(self.jobs)
        self.initial['settings'][prep_edits.KEY] = deepcopy(self.jobs)
        self.repository.save(self.initial)
        self.window = self.make_window()
        self.open_track()
        with mock.patch.object(self.window, '_commit_prep_grid',
                               side_effect=AssertionError('Unbound v2 borrowed typed fast ACK')):
            self.finish_selected()
        self.assertEqual(self.native.applied, [self.jobs[0]['operations'][0]['id']])
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [self.jobs[1]])
        self.assertEqual([[beat.number, beat.time_ms, beat.tempo / 100]
                          for beat in rekordbox_grid.read_grid(self.native.dat)], self.jobs[0]['grid'])

    def test_ordered_grid_operation_uses_captured_worker_transport(self):
        self.open_track()
        expected = prep_edits.grid_edit(self.jobs[0]['grid'], 'double', 0, 31, native=True)
        self.wait(lambda: self.window.prep_controller.prepared_grid_selection('7') is not None)
        with mock.patch.object(self.window, '_commit_prep_grid',
                               wraps=self.window._commit_prep_grid) as submit:
            self.assertTrue(self.window._edit_grid('double', track_id='7'))
            self.wait(lambda: not self.window.prep_controller.admission_pending)
        saved = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[0]['grid'], expected)
        self.assertEqual(saved[1], self.jobs[1])
        self.assertEqual(len(submit.call_args_list), 1)
        request = submit.call_args.args[0]
        self.assertIs(type(request), admission.GridRequest)
        self.assertEqual(request.operation, 'double')
        self.assertEqual(request.predecessor_ids, tuple(op['id'] for op in self.jobs[0]['operations']))
        self.assertFalse(self.native.applied)


if __name__ == '__main__':
    unittest.main()

"""Tempo fallback uses existing native BPM transactions and durable prep FIFO.

Only disposable encrypted-source fixtures and generated in-memory source planners
are used. No installed application, personal permission or live audio is opened.
"""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import struct
import threading
import unittest
from unittest import mock

from desktop.prep_controller import PrepEditController
from desktop.state_commit import load_owned_prep_state
from soundbox import analysis, prep_edits, rekordbox_db
from soundbox import rekordbox_grid as grid
from soundbox import rekordbox_grid_store as stores
from soundbox import rekordbox_write as writes
from soundbox.grid_tempo_intents import plan_grid_step, resolve_grid_gesture
from soundbox.mutation_domain import freeze_private_json
from soundbox.state_repository import read_state
from tests import test_prep_grid_fast_path as prep_fixture
from tests import test_rekordbox_cues as cue_fixture
from tests import test_rekordbox_grid as grid_fixture
from tests import test_rekordbox_grid_store as source_fixture
from tests.test_pcm_endpoint import wave_bytes


def original_rows():
    return [[(index + 3) % 4 + 1, 600 + index * 2000 // 3, 90.0]
            for index in range(46)]


def native_ext():
    return grid_fixture.container(
        grid_fixture.section(b'PQT2', bytes.fromhex('000000000100000200000000') + bytes(32), 56),
        grid_fixture.section(b'PCOB', b'Preserved generated native cues'),
        grid_fixture.section(b'PWV3', struct.pack('>III', 1, 31 * 150, 0x960000) + bytes(31 * 150), 24))


class NativeTempoTransactions(unittest.TestCase):
    """Real SQLCipher, native BPM profile, journal and cold recovery."""
    def setUp(self):
        self.case = source_fixture.GridSourceTransactions()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        case = self.case
        self.audio = case.base / 'generated.wav'
        self.audio.write_bytes(wave_bytes(frames=31 * 8000, rate=8000, channels=1, bits=16))
        self.audio_sha = hashlib.sha256(self.audio.read_bytes()).hexdigest()
        conn = writes._connect(case.source)
        conn.execute("UPDATE djmdContent SET FolderPath=? WHERE ID='2'", (str(self.audio),))
        conn.close()
        case.dat = grid_fixture.primary(tuple(grid.Beat(row[0], 9000, row[1]) for row in original_rows()))
        case.ext = native_ext()
        case.dat_path.write_bytes(case.dat)
        case.ext_path.write_bytes(case.ext)
        case.enable_manual_bpm()
        self.before = case.state()

    def apply(self, operation, value=0):
        case = self.case
        current = case.store.snapshot()
        rows = [[beat.number, beat.time_ms, beat.tempo / 100] for beat in grid.read_grid(current.dat)]
        operation, value = resolve_grid_gesture(rows, operation, value)
        request = grid.GridEdit('2', source_fixture.UID, current.revision, operation, value)
        self.assertTrue(case.store.apply(request))
        self.assertFalse(case.store.journal.exists())
        self.assertFalse(case.store.payloads.exists())
        return request, case.store.snapshot()

    def manual_then_half(self):
        request, manual = self.apply('bpm', 18000)
        self.assertEqual((request.operation, grid.read_grid(manual.dat)[0]),
                         ('bpm', grid.Beat(4, 18000, 600)))
        _, half = self.apply('halve')
        self.assertEqual(grid.read_grid(half.dat)[0], grid.Beat(1, 9000, 933))
        return half

    def test_inverse_half_replays_cold_on_both_sides_of_sql_commit(self):
        case = self.case
        original = grid.read_grid(case.store.snapshot().dat)
        _, _, _, history, _ = plan_grid_step(original_rows(), 'halve', 0, {})
        _, snapshot = self.apply('halve')
        rows = [[b.number, b.time_ms, b.tempo / 100] for b in grid.read_grid(snapshot.dat)]
        action, target, _, remaining, frame = plan_grid_step(rows, 'double', 0, history)
        self.assertFalse(remaining)
        self.assertIsNotNone(frame)
        request = grid.InverseHalf('2', source_fixture.UID, snapshot.revision, action, target,
                                   inverse=tuple(frame))
        for phase, outcome in (('published-DAT', 'rolled-back'), ('after-commit', 'committed')):
            def interrupt(at):
                if at == phase:
                    raise RuntimeError('interrupted inverse')
            with mock.patch.object(stores, '_fault', side_effect=interrupt), \
                    self.assertRaisesRegex(RuntimeError, 'interrupted inverse'):
                case.store.apply(request, expected_after=prep_edits.digest(original_rows()))
            case.store = stores.PilotGridStore(case.authority, case.root)
            self.assertEqual(case.store.recover(), outcome)
            self.assertIsNone(case.store.recover())
            if outcome == 'rolled-back':
                self.assertEqual(case.store.snapshot(), snapshot)
        after = case.store.snapshot()
        self.assertEqual(grid.read_grid(after.dat), original)
        self.assertEqual(after.track['BPM'], 9000)
        self.assertEqual(hashlib.sha256(self.audio.read_bytes()).hexdigest(), self.audio_sha)

    def assert_final_source(self, snapshot):
        case = self.case
        rows = grid.read_grid(snapshot.dat)
        self.assertEqual(rows[0], grid.Beat(1, 18000, 933))
        self.assertTrue(all(beat.tempo == 18000 for beat in rows))
        self.assertEqual((snapshot.track['BPM'], snapshot.track['AnalysisUpdated'],
                          snapshot.track['TrackInfoUpdated'], snapshot.track['rb_local_usn']),
                         (18000, '4', '9', 51))
        conn = writes._connect(case.source, readonly=True)
        try:
            self.assertEqual(conn.execute("SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'").fetchone()[0], 51)
        finally:
            conn.close()
        self.assertEqual(snapshot.content_file['Hash'], hashlib.md5(snapshot.dat).hexdigest())
        self.assertEqual(snapshot.content_file['Size'], len(snapshot.dat))
        self.assertEqual(snapshot.content_file['rb_local_usn'], 49)
        after = case.state()
        self.assertEqual({table for table in self.before['tables']
                          if self.before['tables'][table] != after['tables'][table]},
                         {'djmdContent', 'agentRegistry', 'contentFile'})
        self.assertEqual(self.before['tables']['djmdCue'], after['tables']['djmdCue'])
        self.assertEqual(case.extra_path.read_bytes(), b'never touch this companion')
        self.assertEqual(hashlib.sha256(self.audio.read_bytes()).hexdigest(), self.audio_sha)

    def test_paced_manual_half_double_uses_real_bpm_bookkeeping_and_exact_source_readback(self):
        half = self.manual_then_half()
        with self.assertRaises(writes.WriteProofError):
            grid.double_grid(grid.read_grid(half.dat))
        request, result = self.apply('double')
        self.assertEqual((request.operation, request.value), ('bpm', 18000))
        receipt = json.loads((self.case.root / 'grid-completed.json').read_text())
        self.assertEqual(receipt['request']['operation'], 'bpm')
        self.assertEqual(receipt['request']['revision'], half.revision)
        self.assertEqual(receipt['outcome'], 'committed')
        self.assert_final_source(result)

    def test_committed_fallback_recovers_once_after_real_process_exit(self):
        half = self.manual_then_half()
        self.assertEqual(resolve_grid_gesture([[b.number, b.time_ms, b.tempo / 100]
                         for b in grid.read_grid(half.dat)], 'double'), ('bpm', 18000))
        self.case.crash('bpm', 'after-commit', wal=True, value=18000)
        self.assertTrue(self.case.store.journal.exists())
        captured = json.loads(self.case.store.journal.read_text())
        self.assertEqual((captured['request']['operation'], captured['request']['value']), ('bpm', 18000))
        self.assertEqual(captured['request']['revision'], half.revision)
        fresh = stores.PilotGridStore(self.case.authority, self.case.root)
        self.assertEqual(fresh.recover(), 'committed')
        self.assertIsNone(fresh.recover())
        self.assert_final_source(fresh.snapshot())
        self.assertFalse(fresh.journal.exists())
        self.assertFalse(fresh.payloads.exists())
        stale = grid.GridEdit('2', source_fixture.UID, half.revision, 'bpm', 18000)
        with self.assertRaises(writes.WriteProofError):fresh.apply(stale)
        self.assert_final_source(fresh.snapshot())

    def test_fallback_without_manual_profile_refuses_without_source_or_grant_mutation(self):
        half = self.manual_then_half()
        before_sql = self.case.source.read_bytes()
        before_files = (self.case.dat_path.read_bytes(), self.case.ext_path.read_bytes())
        authority = replace(self.case.authority, manual_bpm_accepted=False)
        refused = stores.PilotGridStore(authority, self.case.root)
        operation, value = resolve_grid_gesture([[b.number, b.time_ms, b.tempo / 100]
                          for b in grid.read_grid(half.dat)], 'double')
        with self.assertRaisesRegex(writes.WriteProofError, 'separate native acceptance'):
            refused.apply(grid.GridEdit('2', source_fixture.UID, half.revision, operation, value))
        self.assertEqual(self.case.source.read_bytes(), before_sql)
        self.assertEqual((self.case.dat_path.read_bytes(), self.case.ext_path.read_bytes()), before_files)
        self.assertFalse(refused.journal.exists())
        self.assertFalse(refused.payloads.exists())
        self.assertFalse(authority.manual_bpm_accepted)


class QueuedTempoIntentions(unittest.TestCase):
    """Actual MainWindow/state lane and native planner, with inert source I/O."""
    @classmethod
    def setUpClass(cls):
        prep_fixture.PrepGridFastPath.setUpClass()

    def setUp(self):
        self.case = prep_fixture.PrepGridFastPath()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        case = self.case
        case.close_window()
        case.rows = original_rows()
        case.original_dat = grid_fixture.primary(tuple(grid.Beat(row[0], 9000, row[1]) for row in case.rows))
        case.original_ext = native_ext()
        retained_cue = cue_fixture.existing(1, 1234)
        case.cue_state = replace(case.cue_state,
            track={**case.cue_state.track, 'BPM': 9000}, cues=(retained_cue,))
        track = replace(case.library.tracks_by_id['7'], bpm='90.00',
                        **rekordbox_db.cue_snapshot_fields(case.cue_state))
        case.library = replace(case.library, tracks_by_id={**case.library.tracks_by_id, '7': track})
        case.initial['settings'][prep_edits.KEY] = []
        case.repository.save(case.initial)
        case.window = case.make_window()
        self.window = case.window
        self.controller = self.window.prep_controller
        pb = self.window.player_bar
        pb._track_id = '7'
        pb._src_path = str(track.path)
        pb._dur = 31000
        pb._analysis_generation += 1
        pb.reserve_load_request()
        pb.cue_panel._loaded = True
        pb._analysis_parts = dict(beats=freeze_private_json(case.rows),
            provenance={'grid': 'rekordbox'}, _prep_audio_epoch=tuple(analysis.identity(track.path.stat())))
        pb._live_grid = None
        pb.wave.set_grid(pb._analysis_parts['beats'])
        self.cues_before = deepcopy(track.source_cues)

    def settle_admission(self):
        self.case.wait(lambda: not self.controller.admission_pending)

    def gesture(self, operation, value=0):
        self.assertTrue(self.window._edit_grid(operation, value, track_id='7'))

    def finish_source(self):
        self.case.finish_selected()
        self.assertFalse(self.controller.pending)
        self.assertFalse(read_state(self.case.repository.path)['settings'][prep_edits.KEY])
        self.assertEqual([(request.operation, request.value) for request in self.case.native.requests],
                         [('bpm', 18000), ('halve', 0), ('bpm', 18000)])
        self.assertEqual(grid.read_grid(self.case.native.dat)[0], grid.Beat(1, 18000, 933))
        self.assertEqual(self.window.lib.tracks_by_id['7'].source_cues, self.cues_before)
        self.assertEqual(self.case.native.counter['int_1'], 51)

    def test_rapid_manual_half_double_preserves_genuine_order_and_durable_ack(self):
        self.gesture('bpm', 18000)
        self.gesture('halve')
        self.gesture('double')
        self.settle_admission()
        saved = read_state(self.case.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual([(op['operation'], op['value']) for op in saved[0]['operations']],
                         [('bpm', 18000), ('halve', 0), ('bpm', 18000)])
        self.assertEqual(saved[0]['grid'][0], [1, 933, 180.0])
        self.assertEqual(saved[0]['cues'], prep_edits.cues(self.cues_before))
        self.assertFalse(self.case.native.applied)
        self.finish_source()

    def test_durable_queued_fallback_survives_controller_restart_without_new_operation_identity(self):
        for operation, value in (('bpm', 18000), ('halve', 0), ('double', 0)):
            self.gesture(operation, value)
            self.settle_admission()
        saved = read_state(self.case.repository.path)
        ids = [op['id'] for op in saved['settings'][prep_edits.KEY][0]['operations']]
        self.controller.stop()
        loaded, owned = load_owned_prep_state(self.case.repository)
        self.window.settings = loaded['settings']
        self.window._prep_owned_queue = owned
        self.window.prep_controller = PrepEditController(self.window)
        self.controller = self.window.prep_controller
        self.assertEqual([op['id'] for op in self.controller.pending[0]['operations']], ids)
        self.finish_source()
        self.assertEqual(self.case.native.applied, ids)

    def test_queued_reverse_nudges_restore_exact_opening_after_fractional_subdivision(self):
        self.gesture('downbeat', 0)
        self.settle_admission()
        self.case.ready_selection()
        self.gesture('double')
        original = deepcopy(self.controller.grid_view('7')[0])
        for delta in (-1, -150, -150, -150, 50, 150, 150, 100, 1):
            self.gesture('shift', delta)
        self.assertTrue(self.controller.state_lane.fast_pending('7'))
        self.assertEqual(self.controller.grid_view('7')[0], original)
        self.settle_admission()
        job = read_state(self.case.repository.path)['settings'][prep_edits.KEY][0]
        self.assertTrue(any(step.get('pickups') for step in job['operations']))
        self.assertEqual(job['grid'], original)
        self.case.finish_selected()
        self.assertEqual([[b.number, b.time_ms, b.tempo / 100]
                          for b in grid.read_grid(self.case.native.dat)], original)

    def test_inverse_halves_restore_clipped_fractional_grid_through_queue_and_native_ack(self):
        self.gesture('downbeat', 0)
        self.gesture('bpm', 14397)
        self.settle_admission()
        self.case.ready_selection()
        original = deepcopy(self.controller.grid_view('7')[0])
        for _ in range(3):
            self.gesture('halve')
        self.gesture('shift', -1)
        for _ in range(3):
            self.gesture('double')
        self.gesture('shift', 1)
        self.assertEqual(self.controller.grid_view('7')[0], original)
        self.settle_admission()
        job = read_state(self.case.repository.path)['settings'][prep_edits.KEY][0]
        self.assertEqual(sum('inverse' in op for op in job['operations']), 3)
        self.assertEqual(job['grid'], original)
        self.assertNotIn('halves', job)
        self.case.finish_selected()
        saved = grid.read_grid(self.case.native.dat)
        self.assertEqual([[b.number, b.time_ms, b.tempo / 100] for b in saved], original)

    def test_fast_grid_uses_projected_remainders_across_reversed_nudges(self):
        self.gesture('bpm', 14397)
        self.settle_admission()
        self.case.ready_selection()
        for action, value in (('halve', 0), ('halve', 0), ('shift', 1),
                              ('double', 0), ('shift', -1), ('double', 0)):
            self.gesture(action, value)
        self.assertTrue(self.controller.state_lane.fast_pending('7'))
        self.assertEqual(self.controller.grid_view('7')[1], 143.97)
        self.settle_admission()
        job = read_state(self.case.repository.path)['settings'][prep_edits.KEY][0]
        self.assertEqual([op['value'] for op in job['operations']], [14397, 0, 0, 1, 0, -1, 14397])
        self.case.finish_selected()
        self.assertEqual({beat.tempo for beat in grid.read_grid(self.case.native.dat)}, {14397})

    def test_deferred_fractional_double_restores_the_correct_long_lead_tempo(self):
        self.enterContext(mock.patch('desktop.prep_state._BULK_GRID_ROWS', 32))
        self.gesture('bpm', 18001)
        self.gesture('halve')
        self.gesture('double')
        self.settle_admission()
        job = read_state(self.case.repository.path)['settings'][prep_edits.KEY][0]
        self.assertEqual([(op['operation'], op['value']) for op in job['operations']],
                         [('bpm', 18001), ('halve', 0), ('bpm', 18001)])
        self.case.finish_selected()
        self.assertEqual({beat.tempo for beat in grid.read_grid(self.case.native.dat)}, {18001})

    def test_deferred_double_resolves_actual_predecessor_off_gui_and_keeps_original_request_profile(self):
        self.enterContext(mock.patch('desktop.prep_state._BULK_GRID_ROWS', 32))
        owner = threading.get_ident()
        resolve = resolve_grid_gesture
        calls = []
        def worker_resolve(*args, **kwargs):
            self.assertNotEqual(threading.get_ident(), owner, 'Long grid walked during GUI gesture')
            result = resolve(*args, **kwargs)
            calls.append(result)
            return result
        with mock.patch('soundbox.grid_tempo_intents.resolve_grid_gesture', side_effect=worker_resolve):
            self.gesture('bpm', 18000)
            self.gesture('halve')
            with mock.patch.object(self.window.grid_controller, '_bpm_reason',
                                   side_effect=AssertionError('Long grid scanned for presentation capability')):
                # Bound admission itself. MainWindow's separate post-gesture
                # presentation refresh has its existing eligibility checks;
                # it is not the deferred command's capability capture.
                self.assertTrue(self.window.grid_controller.request('7', 'double'))
            self.settle_admission()
        self.assertEqual(calls, [('bpm', 18000)])
        saved = read_state(self.case.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[0]['grid'][0], [1, 933, 180.0])
        self.assertEqual([op['operation'] for op in saved[0]['operations']], ['bpm', 'halve', 'bpm'])
        self.finish_source()


if __name__ == '__main__':
    unittest.main()

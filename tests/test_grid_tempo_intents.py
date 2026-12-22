"""Tempo gestures retain native profiles while handling longer first anchors."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest import mock

from desktop.grid_controller import GridEditController
from desktop.prep_controller import PrepEditController
from soundbox import analysis, local_grid, prep_edits, rekordbox_grid
from soundbox.grid_tempo_intents import resolve_grid_gesture
from soundbox.rekordbox_grid import Beat, double_grid
from soundbox.rekordbox_write import WriteProofError


class GridTempoIntents(unittest.TestCase):
    def test_deep_local_halves_keep_exact_terminal_count_and_nested_clipped_prefix(self):
        rows = [[i % 4 + 1, round(i * 60000 / 72.5), 72.5] for i in range(166)]
        source = dict(engine=analysis.ENGINE, path='/synthetic/tempo.wav', epoch=[1] * 5,
                      size=1, sha256='a' * 64, duration=137.38, beats=rows, bpm=72.5)
        for sequence in ('H' * 12 + 'D' * 12, 'HHHLDDDR', 'HLHRHDDD', 'HHHLLDDDRR'):
            with self.subTest(sequence=sequence):
                record = source
                for step in sequence:
                    op, value = {'H': ('halve', 0), 'D': ('double', 0),
                                 'L': ('shift', -1), 'R': ('shift', 1)}[step]
                    record = json.loads(json.dumps(local_grid.edit(record, op, value)))
                self.assertEqual(local_grid.effective_result(record)['beats'], rows)
                self.assertNotIn('halves', record['grid_draft'])
                self.assertNotIn('pickups', record['grid_draft'])
                self.assertNotIn('grid_draft', source)

    def test_inverse_rejects_stale_rows_corrupt_packed_times_and_wrong_tempo(self):
        rows = self.rows(first=0, phase=1)
        parent = tuple(Beat(n, 9000, ms) for n, ms, _ in rows)
        half = rekordbox_grid.halve_grid(parent)
        frame = rekordbox_grid.capture_half(rows)
        self.assertEqual(rekordbox_grid.inverse_half(half, 'double', 0, frame), parent)
        corrupt = [None, frame[1][:-4] + 'AAAA']
        for current, value, evidence in (
                (half[:-1], 0, frame), (half, 9001, frame), (half, 0, corrupt),
                (half, 0, [1, frame[1]]), (half, 0, [False, frame[1]])):
            with self.assertRaises(WriteProofError):
                rekordbox_grid.inverse_half(current, 'double', value, evidence)
        rows[5][1] += 150
        self.assertIsNone(rekordbox_grid.capture_half(rows))

    def rows(self, *, phase=4, first=600, tempo=90):
        return [[(phase - 1 + index) % 4 + 1, first + index * 2000 // 3, tempo]
                for index in range(40)]

    def late_rows(self):
        manual = prep_edits.grid_edit(self.rows(), 'bpm', 18000, 31, native=True)
        return prep_edits.grid_edit(manual, 'halve', 0, 31, native=True)

    def test_preview_uses_current_frames_even_when_display_rounds_up(self):
        from desktop.native_deck import NativeDeckBackend
        from desktop.prep_state import prep_duration

        backend = SimpleNamespace(_snapshot=SimpleNamespace(duration_frames=47999), _sample_rate=48000)
        backend.prep_duration_seconds = lambda: NativeDeckBackend.prep_duration_seconds(backend)
        bar = SimpleNamespace(player=backend, _dur=1000)
        rows = [[1, 0, 90.0], [2, 667, 90.0]]
        changed = prep_edits.grid_edit(rows, 'bpm', 12000, prep_duration(bar), native=True)
        self.assertEqual(changed, [[1, 0, 120.0], [2, 500, 120.0]])
        backend._snapshot.duration_frames = 48000
        changed = prep_edits.grid_edit(rows, 'bpm', 12000, prep_duration(bar), native=True)
        self.assertEqual(changed[-1], [3, 1000, 120.0])
        bar._dur = 2500
        self.assertEqual(prep_duration(bar), 2.5)

    def test_manual_half_double_resolves_real_bpm_and_preserves_first_beat(self):
        initial = self.rows()
        manual = prep_edits.grid_edit(initial, 'bpm', 18000, 31, native=True)
        halved = prep_edits.grid_edit(manual, 'halve', 0, 31, native=True)
        self.assertEqual(halved[0], [1, 933, 90])
        operation, value = resolve_grid_gesture(halved, 'double')
        self.assertEqual((operation, value), ('bpm', 18000))
        restored = prep_edits.grid_edit(halved, operation, value, 31, native=True)
        self.assertEqual(restored[0], [1, 933, 180])
        self.assertTrue(all(row[2] == 180 for row in restored))
        self.assertLessEqual(restored[-1][1], 31000)
        self.assertEqual(initial, self.rows())

    def test_late_manual_fallback_keeps_the_same_phase_in_deferred_composition(self):
        from soundbox.grid_tempo_intents import plan_grid_step
        rows = self.late_rows()
        projected = plan_grid_step(rows, 'double', 0, {})
        composed = plan_grid_step(rows, 'bpm', 18000, {})
        self.assertEqual(projected, composed)
        self.assertTrue(projected[3]['manual_phase'])

    def test_remainders_unwind_at_every_legal_depth_and_manual_entry_resets(self):
        from soundbox.grid_tempo_intents import tempo_step
        for start in (3, 9003, 14005, 14200, 14397, 32768, 65535):
            tempo, bits = start, ''
            parents = []
            while tempo >= 2:
                parents.append(tempo)
                _, _, bits = tempo_step([[1, 0, tempo / 100]], 'halve', 0, bits)
                tempo //= 2
            while parents:
                parent = parents.pop()
                action, target, bits = tempo_step([[1, 0, tempo / 100], [2, 6000000 // tempo, tempo / 100]], 'double', 0, bits)
                self.assertEqual((action, target or tempo * 2), ('double', parent))
                tempo = parent
            self.assertEqual((tempo, bits), (start, ''))
        self.assertEqual(tempo_step(self.late_rows(), 'double', 0, '101'), ('bpm', 18001, '10'))
        self.assertEqual(tempo_step(self.rows(), 'bpm', 14000, '101'), ('bpm', 14000, ''))

    def test_precision_receipt_requires_matching_grid_and_source(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from soundbox.grid_tempo_intents import confirm_tempo, resume_tempo
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = dict(grid=self.rows(), native_ready=True, source_uuid='track', operations=[],
                       library_id='library', source='db', path='song', native_id='id')
            op = dict(kind='grid', after=prep_edits.digest(job['grid']))
            confirm_tempo(root, dict(job, operations=[op], tempo_bits='101'), op)
            self.assertEqual(resume_tempo(root, job)['tempo_bits'], '101')
            for change in (dict(grid=self.rows(first=601)), dict(library_id='other'),
                           dict(source_uuid='other'), dict(path='other')):
                self.assertNotIn('tempo_bits', resume_tempo(root, {**job, **change}))

    def test_reversing_left_does_not_invent_a_second_opening_or_lose_coarse_extension(self):
        from soundbox.grid_tempo_intents import grid_step, update_history
        for times, bpm, delta in (((0, 828, 1656, 2484, 3311), 72.5, 1),
                                  ((0, 428, 856, 1285), 140, 1),
                                  ((0, 103, 207, 310, 414), 580, 150)):
            original = [[i % 4 + 1, t, bpm] for i, t in enumerate(times)]
            history = {}
            rows = original
            for offset in (-1, delta):
                op, value, prefix, next_history = grid_step(rows, 'shift', offset, history)
                rows = prep_edits.grid_edit(rows, op, value, 10, native=True, pickups=prefix)
                update_history(history, next_history)
                if offset < 0:
                    self.assertEqual(rows, [[n, t-1, bpm] for n, t, bpm in original[1:]])
            self.assertEqual(rows, prep_edits.grid_edit(original, 'shift', delta-1, 10, native=True))
            self.assertFalse(history)

    def test_partial_reverse_preserves_each_clipped_tempo_across_a_transition(self):
        from soundbox.grid_tempo_intents import grid_step
        original = [[1, 0, 155], [2, 386, 155], [3, 773, 150], [4, 1173, 150]]
        rows, history = original, {}
        for delta in (-400, -400, 30, 400, 370):
            op, value, prefix, history = grid_step(rows, 'shift', delta, history)
            rows = prep_edits.grid_edit(rows, op, value, 10, native=True, pickups=prefix)
            self.assertEqual([r[2] for r in rows], [r[2] for r in original[-len(rows):]])
        self.assertEqual(rows, original)
        self.assertFalse(history)

    def test_single_anchor_does_not_propagate_slow_tempo_rounding_to_the_whole_track(self):
        from soundbox.grid_tempo_intents import grid_step
        rows = [[1, 0, 0.28]]
        history = {'tempo_bits': '1001010'}
        for tempo in (56, 113, 226, 453, 906, 1812, 3625, 7250):
            op, target, _, history = grid_step(rows, 'double', 0, history)
            rows = prep_edits.grid_edit(rows, op, target, 137.379, native=True)
            self.assertEqual(round(rows[0][2] * 100), tempo)
        self.assertFalse(history)
        self.assertLessEqual(max(abs(row[1] - i * 6000000 / 7250)
                                 for i, row in enumerate(rows)), 1.5)

    def test_qualified_double_keeps_existing_leading_half_beat_behavior(self):
        rows = [[1, 705, 45], [2, 2039, 45], [3, 3372, 45]]
        self.assertEqual(resolve_grid_gesture(rows, 'double'), ('double', 0))
        self.assertEqual(double_grid(tuple(Beat(row[0], row[2] * 100, row[1]) for row in rows))[0],
                         Beat(4, 9000, 38))
        self.assertEqual(resolve_grid_gesture(self.rows(), 'double'), ('double', 0))

    def test_unqualified_low_level_double_still_refuses_long_lead(self):
        rows = self.late_rows()
        with self.assertRaisesRegex(WriteProofError, 'lead-in longer than one beat'):
            double_grid(tuple(Beat(row[0], round(row[2] * 100), row[1]) for row in rows))

    def test_invalid_or_other_gestures_do_not_gain_manual_bpm_operation(self):
        late = self.late_rows()
        invalid = [[], late[:1], [[1, 900, 90], [2, 1567, 91]],
                   [[1, 900, 400], [2, 1050, 400]], [[1, 900, 90], [4, 1567, 90]],
                   [[1, 900, 90], [2, 899, 90]], [[1, 900, float('nan')], [2, 1000, 90]]]
        for rows in invalid:
            with self.subTest(rows=rows):
                self.assertEqual(resolve_grid_gesture(rows, 'double'), ('double', 0))
        for operation, value in [('double', 1), ('double', True), ('halve', 0), ('bpm', 18000), ('shift', 1)]:
            self.assertEqual(resolve_grid_gesture(late, operation, value), (operation, value))

    def controller(self, reason=''):
        return SimpleNamespace(reason=mock.Mock(return_value=''),
            view=mock.Mock(return_value=(deepcopy(self.late_rows()), 90)),
            bpm_reason=mock.Mock(return_value=reason), rejected=mock.Mock(),
            is_local=mock.Mock(return_value=True), parent=lambda: None)

    def test_controller_uses_real_manual_bpm_route_before_local_admission(self):
        controller = self.controller()
        prep = SimpleNamespace(request_grid=mock.Mock(return_value=True))
        controller.parent = lambda: SimpleNamespace(prep_controller=prep)
        self.assertTrue(GridEditController.request(controller, 'song', 'double'))
        prep.request_grid.assert_called_once_with('song', 'bpm', 18000)
        controller.bpm_reason.assert_called_once_with('song')

    def test_controller_blocks_fallback_when_manual_profile_is_unaccepted(self):
        reason = 'Manual BPM editing awaits native acceptance for this library'
        controller = self.controller(reason)
        self.assertFalse(GridEditController.request(controller, 'song', 'double'))
        controller.rejected.emit.assert_called_once_with(reason)
        controller.is_local.assert_not_called()

    def test_direct_prep_entry_also_checks_manual_profile_before_fallback(self):
        reason = 'Manual BPM editing awaits native acceptance for this library'
        controller = SimpleNamespace(grid_view=lambda _tid: (self.late_rows(), 90),
            defers_grid_preparation=lambda _tid: False,
            window=SimpleNamespace(grid_controller=SimpleNamespace(bpm_reason=mock.Mock(return_value=reason)),
                                   _flash_status=mock.Mock()), _request=mock.Mock())
        self.assertFalse(PrepEditController.request_grid(controller, 'song', 'double', 0))
        controller._request.assert_not_called()
        controller.window._flash_status.assert_called_once_with(reason, 10)

    def test_deferred_controller_gesture_does_not_project_or_scan_rows(self):
        controller = self.controller()
        controller.view.side_effect = AssertionError('Large grids resolve on their worker')
        controller.bpm_reason.side_effect = AssertionError('Constancy stays on the worker')
        prep = SimpleNamespace(defers_grid_preparation=lambda _tid: True,
                               request_grid=mock.Mock(return_value=True))
        controller.parent = lambda: SimpleNamespace(prep_controller=prep)
        self.assertTrue(GridEditController.request(controller, 'song', 'double'))
        prep.request_grid.assert_called_once_with('song', 'double', 0)

    def test_deferred_direct_prep_gesture_does_not_project_or_scan_rows(self):
        controller = SimpleNamespace(defers_grid_preparation=lambda _tid: True,
            grid_view=mock.Mock(side_effect=AssertionError('Large grids resolve on their worker')),
            _request=mock.Mock(return_value=True))
        self.assertTrue(PrepEditController.request_grid(controller, 'song', 'double', 0))
        controller._request.assert_called_once_with('song', 'grid', 'double', 0)

    def test_manual_capability_check_never_reads_grid_rows(self):
        controller = SimpleNamespace(is_local=lambda _tid: True,
            _track=lambda _tid: SimpleNamespace(source_analysis_path='generated'),
            _requires_authority=True, _authority=SimpleNamespace(manual_bpm_accepted=True),
            view=mock.Mock(side_effect=AssertionError('Capability checks do not inspect rows')))
        self.assertEqual(GridEditController.manual_bpm_capability_reason(controller, 'song'), '')
        controller._authority.manual_bpm_accepted = False
        self.assertIn('native acceptance', GridEditController.manual_bpm_capability_reason(controller, 'song'))

"""Tempo gestures retain native profiles while handling longer first anchors."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest import mock

from desktop.grid_controller import GridEditController
from desktop.prep_controller import PrepEditController
from soundbox import prep_edits
from soundbox.grid_tempo_intents import resolve_grid_gesture
from soundbox.rekordbox_grid import Beat, double_grid
from soundbox.rekordbox_write import WriteProofError


class GridTempoIntents(unittest.TestCase):
    def rows(self, *, phase=4, first=600, tempo=90):
        return [[(phase - 1 + index) % 4 + 1, first + index * 2000 // 3, tempo]
                for index in range(40)]

    def late_rows(self):
        manual = prep_edits.grid_edit(self.rows(), 'bpm', 18000, 31, native=True)
        return prep_edits.grid_edit(manual, 'halve', 0, 31, native=True)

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

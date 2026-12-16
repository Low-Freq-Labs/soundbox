"""Repeated real grid gestures retain each acknowledged native generation."""
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from soundbox import rekordbox_grid as grid
from soundbox import prep_edits
from soundbox.state_repository import StateRepository, read_state
from tests import test_prep_edit_journeys as fixtures


class NativePrepStressJourney(unittest.TestCase):
    def test_sixty_four_real_grid_clicks_keep_intermediate_native_rows_and_cold_state(self):
        fixtures.NativePrepJourneys.setUpClass()
        case = fixtures.NativePrepJourneys()
        case.setUp()
        self.addCleanup(case.doCleanups)
        # Each burst has a nonzero independently calculated displacement. A
        # silently discarded burst cannot pass just because the full run nets zero.
        forward = (1, 2, 1, 1, 2, 1, 2, 1, 1, 2, 1, 2, 1, 1, 2, 1)
        backward = tuple(3 - button for button in reversed(forward))
        offset = 0
        step = case.window.player_bar.grid_nudge_ms()
        for burst in (forward, forward, backward, backward):
            for button in burst:
                control = case.window.grid_edit_buttons[button]
                self.assertTrue(control.isEnabled())
                QTest.mouseClick(control, Qt.LeftButton)
            offset += sum(-step if button == 1 else step for button in burst)
            case.wait(lambda: not case.window.prep_controller.admission_pending)
            case.settle()
            expected = [[number, position + offset, bpm] for number, position, bpm in case.initial_rows]
            actual = [[beat.number, beat.time_ms, beat.tempo / 100]
                for beat in grid.read_grid(case.dat_path.read_bytes())]
            self.assertEqual(actual, expected)
            self.assertEqual(case.window.player_bar.wave._beat_times, [row[1] for row in expected])
            case.assert_unrelated_preserved({'djmdContent', 'agentRegistry', 'contentFile'})
        self.assertEqual(offset, 0)
        case.close_window()
        case.repository = StateRepository(case.root / 'app/library.json')
        case.open_window()
        self.assertEqual(case.window.player_bar.wave._beat_times, [row[1] for row in case.initial_rows])
        self.assertEqual(read_state(case.repository.path)['settings'][prep_edits.KEY], [])

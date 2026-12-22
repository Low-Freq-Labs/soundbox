"""Long grids retain complete geometry while steady paint visits visible beats."""
import ctypes
from copy import deepcopy
from dataclasses import replace
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from desktop.native_deck import NativeDeckBackend
from desktop.player import PlayerBar
from desktop.state_commit import load_owned_prep_state
from desktop.waveform_preparation import WaveformWorker
from desktop.waveform_view import WaveformBar
from soundbox.grid_presentation import native_grid_buffers, prepare_edited_grid, prepare_grid_geometry
from soundbox.mutation_domain import FrozenList, observe
from soundbox import analysis, prep_edits, prep_grid_admission as grid_admission
from soundbox.state_repository import read_state
from tests import test_prep_grid_fast_path as prep_fixture


class LongGridPresentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wave(self):
        wave = WaveformBar()
        wave.resize(800, 142)
        self.addCleanup(wave.deleteLater)
        return wave

    def rows(self, count=20000):
        return [[index % 4 + 1, 39 + index * 500, 120.0] for index in range(count)]

    def test_frozen_grid_reuses_complete_geometry_without_scanning_rows_again(self):
        rows = observe(self.rows()).frozen_snapshot()
        first = prepare_grid_geometry(rows)
        self.assertEqual(len(first.positions), 20000)
        with mock.patch.object(FrozenList, '__iter__', side_effect=AssertionError('Rescanned frozen grid')):
            second = prepare_grid_geometry(rows)
        self.assertIs(first, second)
        with self.assertRaises(TypeError):
            second.times[0] = 999
        with self.assertRaises(TypeError):
            second.positions.clear()

    def test_edited_grid_detaches_exact_cells_and_prepares_player_without_rescanning(self):
        rows = [[3, 0, 120], [4, 500, 120.0], [1, 1000, 120.25], [2, 1500, 120.25]]
        expected = prepare_grid_geometry(rows)
        buffers = native_grid_buffers(rows)
        frozen = prepare_edited_grid(rows)
        self.assertEqual(frozen, rows)
        self.assertIs(type(frozen[0][2]), int)
        self.assertIs(type(frozen[1][2]), float)
        rows[0][1] = 50
        self.assertEqual(frozen[0][1], 0)
        with self.assertRaises(TypeError):
            frozen[0][1] = 100
        with mock.patch.object(FrozenList, '__iter__', side_effect=AssertionError('GUI rescan')):
            geometry = prepare_grid_geometry(frozen)
            self.assertEqual(native_grid_buffers(frozen), buffers)
        self.assertEqual(geometry.positions, expected.positions)
        self.assertEqual(geometry.paint_positions, expected.paint_positions)
        self.assertEqual(geometry.times, expected.times)
        self.assertEqual(geometry.paint_times, expected.paint_times)

    def test_edited_grid_refuses_non_scalar_or_disordered_private_rows(self):
        for invalid in ([1, 2, []], [1, 2, float('nan')], [1, True, 120.0],
                        [5, 2, 120.0], [2, 0, 120.0], (2, 4, 120.0)):
            with self.subTest(row=invalid), self.assertRaises(ValueError):
                prepare_edited_grid([[1, 0, 120.0], invalid])

    def test_mutable_grid_and_untrusted_subclass_cannot_reuse_stale_geometry(self):
        class UntrustedFrozen(FrozenList):
            def __init__(self, rows):
                list.__init__(self, rows)

        for rows in (self.rows(3), UntrustedFrozen(self.rows(3))):
            with self.subTest(kind=type(rows)):
                first = prepare_grid_geometry(rows)
                rows[0][1] += 10
                second = prepare_grid_geometry(rows)
                self.assertIsNot(first, second)
                self.assertEqual(first.times[0], 39)
                self.assertEqual(second.times[0], 49)

    def test_native_buffers_retain_exact_seconds_wrapping_and_cache_only_frozen_rows(self):
        rows = observe([[260, 100, 120], [-1, 999, 120]]).frozen_snapshot()
        seconds, numbers = native_grid_buffers(rows)
        self.assertEqual(list((ctypes.c_double * 2).from_buffer_copy(seconds)), [.1, .999])
        self.assertEqual(list(numbers), [4, 255])
        with mock.patch.object(FrozenList, '__iter__', side_effect=AssertionError('Rebuilt native grid buffers')):
            self.assertIs(native_grid_buffers(rows), prepare_grid_geometry(rows)._native)
        mutable = [[1, 100, 120]]
        original = native_grid_buffers(mutable)
        mutable[0][1] = 200
        changed = native_grid_buffers(mutable)
        self.assertNotEqual(original[0], changed[0])

    def test_long_fallback_paint_visits_only_visible_beats_with_exact_coordinates(self):
        wave = self.wave()
        rows = self.rows()
        wave.set_grid(rows)
        wave._position_ms = 5_000_039
        wave.set_zoom(92, emit=False)
        head = 400
        painted = []
        painter = SimpleNamespace(setPen=lambda *_: None,
            drawLine=lambda first, second: painted.append((first.x(), first.y(), second.x(), second.y())))
        expected = []
        visible_count = 0
        # The documented smooth tick growth at 92 points/second, expressed
        # independently of the painter's zoom/geometry implementation.
        growth_at_92 = 9537 / 4394
        for number, ms, _bpm in rows:
            x = head + ms * wave.PIXELS_PER_SECOND / 1000 - wave._position_ms * wave.PIXELS_PER_SECOND / 1000
            if 0 <= x < wave.width():
                visible_count += 1
                tick_height = (4 if number == 1 else 3) + growth_at_92
                expected.extend(((x, 49.0, x, 49.0 + tick_height),
                                 (x, wave.height() - tick_height, x, float(wave.height()))))
        with mock.patch.object(wave, '_song_x', wraps=wave._song_x) as project:
            wave._paint_grid(painter, head, wave.height())
        self.assertEqual(painted, expected)
        self.assertEqual(len(painted), 2 * visible_count)
        self.assertLessEqual(project.call_count, visible_count + 3)
        self.assertLess(visible_count, 25)
        self.assertEqual(len(wave._beat_positions), len(rows))

    def test_unsorted_fallback_rows_preserve_original_bar_phase_and_paint_all_visible_rows(self):
        wave = self.wave()
        wave.set_zoom(92, emit=False)
        wave.set_grid([[4, 1100, 120], [1, 100, 120], [2, 600, 120]])
        self.assertEqual(wave._beat_positions, [(1100, 0, 4), (100, 1, 1), (600, 1, 2)])
        self.assertEqual(wave._paint_grid_times, [100, 600, 1100])
        painted = []
        painter = SimpleNamespace(setPen=lambda *_: None,
            drawLine=lambda first, second: painted.append((first.x(), first.y(), second.x(), second.y())))
        wave._position_ms = 600
        wave._paint_grid(painter, 400, wave.height())
        expected = []
        for x, number in ((354.0, 1), (400.0, 2), (446.0, 4)):
            tick_height = (4 if number == 1 else 3) + 9537 / 4394
            expected.extend(((x, 49.0, x, 49.0 + tick_height),
                             (x, wave.height() - tick_height, x, float(wave.height()))))
        self.assertEqual(painted, expected)

    def test_player_waveform_and_native_adapter_share_exact_immutable_preparation(self):
        rows = observe(self.rows()).frozen_snapshot()
        wave = self.wave()
        host = SimpleNamespace(_live_grid=(rows, 120.0))
        first = PlayerBar._with_live_grid(host, {})
        second = PlayerBar._with_live_grid(host, {})
        self.assertIs(first['beats'], rows)
        self.assertIs(first['_beat_times'], second['_beat_times'])
        wave.set_analysis(first)
        self.assertIs(wave._beats, rows)
        self.assertIs(wave._beat_times, first['_beat_times'])
        self.assertIs(wave._beat_positions, prepare_grid_geometry(rows).positions)
        calls = []

        def upload(handle, generation, seconds, numbers, count, pinned):
            calls.append((handle, generation, seconds[count - 1], numbers[count - 1], count, pinned))
            return 1

        native = SimpleNamespace(_lib=SimpleNamespace(sb_deck_set_grid_for_generation=upload),
                                 _handle=123, _analysis_generation=99)
        self.assertTrue(NativeDeckBackend.set_grid(native, rows, 98))
        self.assertEqual(calls, [(123, 98, rows[-1][1] / 1000, rows[-1][0], 20000, 1)])

    def test_disposable_cache_retains_two_grids_and_eviction_preserves_live_geometry(self):
        from soundbox import grid_presentation
        original = observe(self.rows(10)).frozen_snapshot()
        live = prepare_grid_geometry(original)
        for offset in range(5):
            prepare_grid_geometry(observe([[1, offset, 128.0]]).frozen_snapshot())
        self.assertLessEqual(len(grid_presentation._cache), 2)
        self.assertEqual(live.times, [39 + index * 500 for index in range(10)])
        self.assertEqual(live.rows, original)


class LongGridGestures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        prep_fixture.PrepGridFastPath.setUpClass()
        cls.app = prep_fixture.PrepGridFastPath.app

    def setUp(self):
        self.case = prep_fixture.PrepGridFastPath()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.close_window()
        self.case.jobs[1]['error'] = ''
        self.case.initial['settings'][prep_edits.KEY] = deepcopy(self.case.jobs)
        self.case.repository.save(self.case.initial)
        self.case.window = self.case.make_window()
        self.enterContext(mock.patch('desktop.prep_state._BULK_GRID_ROWS', 32))
        self.window = self.case.window
        self.case.ready_selection()

    def wait(self, predicate):
        self.case.wait(predicate)

    def settle(self):
        self.wait(lambda: not self.window.prep_controller.admission_pending)
        self.assertFalse(self.window.prep_controller.admission_error)

    def test_pure_preparation_reuses_only_exact_current_issued_selection(self):
        lane = self.window.prep_controller.state_lane
        issued = self.window.prep_controller.prepared_grid_selection('7')
        self.assertIsNotNone(issued)
        captured = []
        original = grid_admission.capture_selection

        def capture(capture, owner):
            captured.append(owner)
            return original(capture, owner)

        # Final canonical ACK issues a fresh selection. The pure prep phase
        # must retain the already issued exact queue/load/source witness.
        previews = []
        lane.gesture_prepared.connect(lambda _identity, _job: previews.append(len(captured)))
        with mock.patch('desktop.prep_state.grid_admission.capture_selection', side_effect=capture):
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.settle()
        self.assertEqual(previews, [0])
        self.assertTrue(captured)

    def test_replaced_load_selection_uses_fresh_worker_capture(self):
        controller = self.window.prep_controller
        issued = controller.prepared_grid_selection('7')
        self.assertIsNotNone(issued)
        player = self.window.player_bar
        previous = player._load_request_token
        self.addCleanup(setattr, player, '_load_request_token', previous)
        player._load_request_token = object()
        captured = []
        original = grid_admission.capture_selection

        def capture(capture, owner):
            captured.append(owner)
            return original(capture, owner)

        previews = []
        controller.state_lane.gesture_prepared.connect(
            lambda _identity, _job: previews.append(len(captured)))
        with mock.patch('desktop.prep_state.grid_admission.capture_selection', side_effect=capture):
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.settle()
        self.assertEqual(previews, [1])

    def test_mixed_grid_cue_grid_revisits_preserve_scalar_capture_and_fifo(self):
        window = self.window
        before = deepcopy(self.case.jobs[0])
        original = prep_edits.operation
        main = threading.get_ident()
        threads = []

        def worker_operation(*args, **kwargs):
            threads.append(threading.get_ident())
            self.assertNotEqual(threading.get_ident(), main, 'Long-grid transform ran in a GUI gesture')
            return original(*args, **kwargs)

        with mock.patch('desktop.prep_state.edits.operation', side_effect=worker_operation):
            self.assertTrue(window._edit_grid('shift', 1, track_id='7'))
            self.assertTrue(window.prep_controller.request_cue('7', 'hot', 0, 'add', 777))
            self.assertTrue(window._edit_grid('double', track_id='7'))
            self.case.open_track('8')
            self.assertTrue(window._edit_grid('shift', 3, track_id='8'))
            self.case.open_track('7')
            self.assertTrue(window._edit_grid('halve', track_id='7'))
            accepted = [row['gesture'].operation_id for row in window.prep_controller.state_lane.queue
                        if row['tid'] == '7']
            self.settle()
        after = next(job for job in read_state(self.case.repository.path)['settings'][prep_edits.KEY]
                     if job['track_id'] == '7')
        expected = original(before, 'grid', 'shift', 1)
        expected = original(expected, 'cue', 'add', page='hot', slot=0, position=777)
        expected = original(expected, 'grid', 'double')
        expected = original(expected, 'grid', 'halve')
        self.assertEqual(after['grid'], expected['grid'])
        self.assertEqual(after['cues'], expected['cues'])
        self.assertEqual([op['id'] for op in after['operations'][1:]], accepted)
        self.assertEqual([op['kind'] for op in after['operations']], ['grid', 'grid', 'cue', 'grid', 'grid'])
        self.assertTrue(threads)
        self.assertEqual(self.case.native.applied, [])
        other = next(job for job in read_state(self.case.repository.path)['settings'][prep_edits.KEY]
                     if job['track_id'] == '8')
        self.assertEqual(other['grid'], prep_edits.grid_edit(self.case.jobs[1]['grid'], 'shift', 3, 31, native=True))

    def test_mixed_assigned_keys_and_buttons_publish_each_complete_grid_in_order(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        window = self.window
        player = window.player_bar
        window.show()
        window.table.setFocus()
        window._sync_grid()
        self.app.processEvents()
        keymap = window._keyboard_router.keymap
        for action, binding in (('downbeat', 'A'), ('left', 'Shift+J'), ('right', 'K'),
                                ('double', 'D'), ('halve', 'H')):
            keymap.assign('grid.' + action, binding, move=True)
        lane = window.prep_controller.state_lane
        previews = []
        lane.gesture_prepared.connect(lambda identity, job: previews.append(
            (identity, player.wave._beats, player._beat_grid, job['grid'])))
        player.wave.set_zoom(128, emit=False)
        player.wave._position_ms = 1416
        QTest.mouseClick(window.grid_edit_buttons[0], Qt.LeftButton)
        QTest.keyClick(window.table, Qt.Key_J, Qt.ShiftModifier)
        QTest.mouseClick(window.grid_edit_buttons[2], Qt.LeftButton)
        QTest.keyClick(window.table, Qt.Key_H)
        QTest.mouseClick(window.grid_edit_buttons[3], Qt.LeftButton)
        player.wave.set_zoom(1500, emit=False)
        player.wave._position_ms = 1479
        QTest.keyClick(window.table, Qt.Key_A)
        QTest.mouseClick(window.grid_edit_buttons[1], Qt.LeftButton, Qt.ShiftModifier)
        QTest.keyClick(window.table, Qt.Key_K)
        QTest.mouseClick(window.grid_edit_buttons[4], Qt.LeftButton)
        QTest.keyClick(window.table, Qt.Key_D)
        self.settle()

        gestures = [('downbeat', 1416), ('shift', -30), ('shift', 10), ('halve', 0),
                    ('double', 0), ('downbeat', 1479), ('shift', -3), ('shift', 1),
                    ('halve', 0), ('double', 0)]
        self.assertEqual(len(previews), len(gestures))
        expected = self.case.jobs[0]
        for (operation, value), (_, painted, times, prepared) in zip(gestures, previews):
            expected = prep_edits.operation(expected, 'grid', operation, value)
            self.assertEqual(painted, expected['grid'])
            self.assertEqual(prepared, painted)
            self.assertEqual(times, [row[1] for row in painted])
        queue = read_state(self.case.repository.path)['settings'][prep_edits.KEY]
        saved = next(job for job in queue if job['track_id'] == '7')
        self.assertEqual(saved['grid'], expected['grid'])
        self.assertEqual([op['id'] for op in saved['operations'][1:]], [row[0] for row in previews])

    def test_complete_pending_preview_precedes_durability_and_no_gui_patch_encoding(self):
        window = self.window
        entered, release = threading.Event(), threading.Event()
        repository = self.case.repository
        commit = repository.commit_patch
        commit_record = repository.commit_prep_record_update
        encode = repository.prepare_patch
        main = threading.get_ident()

        def held_commit(patch, **kwargs):
            entered.set()
            if not release.wait(4):
                raise RuntimeError('Generated long-grid hold timed out')
            return commit(patch, **kwargs)

        def worker_encode(*args, **kwargs):
            self.assertNotEqual(threading.get_ident(), main)
            return encode(*args, **kwargs)

        def held_record(update):
            entered.set()
            if not release.wait(4):
                raise RuntimeError('Generated long-grid record hold timed out')
            return commit_record(update)

        try:
            with mock.patch.object(repository, 'commit_patch', side_effect=held_commit), \
                    mock.patch.object(repository, 'commit_prep_record_update', side_effect=held_record), \
                    mock.patch.object(repository, 'prepare_patch', side_effect=worker_encode):
                self.assertTrue(window._edit_grid('shift', 1, track_id='7'))
                self.wait(entered.is_set)
                expected = prep_edits.grid_edit(self.case.jobs[0]['grid'], 'shift', 1, 31, native=True)
                self.assertEqual(window.player_bar.wave._beats, expected)
                preview = window.player_bar.wave._beats
                with mock.patch.object(FrozenList, '__iter__', side_effect=AssertionError('GUI rescan')):
                    actual = native_grid_buffers(preview)
                self.assertEqual(actual, native_grid_buffers(expected))
                durable = next(job for job in read_state(repository.path)['settings'][prep_edits.KEY]
                               if job['track_id'] == '7')
                self.assertEqual(durable['grid'], self.case.jobs[0]['grid'])
                self.assertTrue(window.prep_controller.admission_pending)
                release.set()
                self.settle()
        finally:
            release.set()

    def test_prepare_failure_retains_exact_request_and_explicit_retry_uses_same_operation_id(self):
        window = self.window
        with mock.patch('desktop.prep_state.edits.operation', side_effect=ValueError('Generated prep failure')):
            self.assertTrue(window._edit_grid('shift', 1, track_id='7'))
            request = window.prep_controller.state_lane.queue[0]['gesture']
            self.wait(lambda: bool(window.prep_controller.admission_error))
        row, _error = window.prep_controller.state_lane.failed[0]
        self.assertIs(row['gesture'], request)
        self.assertEqual(read_state(self.case.repository.path)['settings'][prep_edits.KEY], self.case.jobs)
        self.assertTrue(window.prep_controller.state_lane.retry())
        self.settle()
        saved = next(job for job in read_state(self.case.repository.path)['settings'][prep_edits.KEY]
                     if job['track_id'] == '7')
        self.assertEqual(saved['operations'][-1]['id'], request.operation_id)

    def test_source_change_during_preparation_never_publishes_to_new_library(self):
        window = self.window
        entered, release = threading.Event(), threading.Event()
        operation = prep_edits.operation

        def held(*args, **kwargs):
            entered.set()
            if not release.wait(4):
                raise RuntimeError('Generated prep hold timed out')
            return operation(*args, **kwargs)

        original = window.lib
        try:
            with mock.patch('desktop.prep_state.edits.operation', side_effect=held):
                self.assertTrue(window._edit_grid('shift', 1, track_id='7'))
                self.wait(entered.is_set)
                window.lib = replace(original, source_library_id='new-source')
                release.set()
                self.wait(lambda: bool(window.prep_controller.admission_error))
        finally:
            release.set()
            window.lib = original
        self.assertEqual(read_state(self.case.repository.path)['settings'][prep_edits.KEY], self.case.jobs)
        self.assertEqual(self.case.native.applied, [])

    def test_shutdown_drain_keeps_accepted_preparation_and_complete_intentions(self):
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.assertTrue(self.window.prep_controller.request_cue('7', 'memory', 0, 'add', 1234))
        self.assertTrue(self.window.prep_controller.drain_admissions())
        self.assertFalse(self.window.prep_controller.admission_pending)
        saved = next(job for job in read_state(self.case.repository.path)['settings'][prep_edits.KEY]
                     if job['track_id'] == '7')
        self.assertEqual([op['kind'] for op in saved['operations']], ['grid', 'grid', 'cue'])
        self.assertEqual(saved['cues'][0]['position_ms'], 1234)

    def test_source_departure_and_return_with_equal_identity_refuses_old_preparation(self):
        window = self.window
        entered, release = threading.Event(), threading.Event()
        operation = prep_edits.operation
        original = window.lib
        previous_session = window._prep_source_occurrence()

        def held(*args, **kwargs):
            entered.set()
            if not release.wait(4):
                raise RuntimeError('Generated ABA prep hold timed out')
            return operation(*args, **kwargs)

        try:
            with mock.patch('desktop.prep_state.edits.operation', side_effect=held):
                self.assertTrue(window._edit_grid('shift', 1, track_id='7'))
                self.wait(entered.is_set)
                window.lib = replace(original, source_library_id='temporary-other-source')
                window._prep_source_occurrence()
                window.lib = original
                self.assertIsNot(window._prep_source_occurrence(), previous_session)
                release.set()
                self.wait(lambda: bool(window.prep_controller.admission_error))
        finally:
            release.set()
            window.lib = original
        self.assertEqual(read_state(self.case.repository.path)['settings'][prep_edits.KEY], self.case.jobs)
        self.assertEqual(self.case.native.applied, [])

    def test_failed_typed_request_advances_only_through_unrelated_known_ack_then_retries(self):
        window = self.window
        commit = self.case.repository.commit_prep_record_update
        fail_once = True

        def failing(update):
            nonlocal fail_once
            if fail_once:
                fail_once = False
                raise OSError('Generated first-record failure')
            return commit(update)

        with mock.patch.object(self.case.repository, 'commit_prep_record_update', side_effect=failing):
            self.assertTrue(window._edit_grid('shift', 1, track_id='7'))
            operation_id = window.prep_controller.state_lane.queue[0]['gesture'].operation_id
            self.wait(lambda: bool(window.prep_controller.admission_error))
            self.case.open_track('8')
            self.assertTrue(window._edit_grid('shift', 2, track_id='8'))
            self.wait(lambda: not window.prep_controller.admission_pending)
            self.assertTrue(window.prep_controller.state_lane.retry())
            self.settle()
        saved = next(job for job in read_state(self.case.repository.path)['settings'][prep_edits.KEY]
                     if job['track_id'] == '7')
        self.assertEqual(saved['operations'][-1]['id'], operation_id)
        self.assertEqual(saved['grid'], prep_edits.grid_edit(self.case.jobs[0]['grid'], 'shift', 1, 31, native=True))

    def test_preparation_launch_failure_releases_shared_turn_and_keeps_exact_retry(self):
        with mock.patch('desktop.workers.OneShotTask.start', side_effect=OSError('Generated prep launch failure')):
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            identity = self.window.prep_controller.state_lane.queue[0]['gesture'].operation_id
            self.wait(lambda: bool(self.window.prep_controller.admission_error))
        self.assertFalse(self.window._state_publication)
        self.assertFalse(self.window.tag_controller.state_commit_owned)
        self.assertEqual(self.window.prep_controller.state_lane._bulk_owner.pending, 0)
        self.assertTrue(self.window.prep_controller.state_lane.retry())
        self.settle()
        saved = next(job for job in read_state(self.case.repository.path)['settings'][prep_edits.KEY]
                     if job['track_id'] == '7')
        self.assertEqual(saved['operations'][-1]['id'], identity)

    def test_rapid_cue_slots_show_bounded_pending_overlay_before_long_grid_preparation(self):
        window = self.window
        self.assertTrue(window._edit_grid('double', track_id='7'))
        self.assertTrue(window.prep_controller.request_cue('7', 'memory', 0, 'add', 1234))
        self.assertTrue(window.prep_controller.request_cue('7', 'memory', 1, 'add', 2345))
        self.assertEqual([cue['position_ms'] for cue in window.prep_controller.cue_rows('7')], [1234, 2345])
        self.assertEqual([cue['position_ms'] for cue in window.player_bar._live_cues], [1234, 2345])
        self.settle()
        saved = next(job for job in read_state(self.case.repository.path)['settings'][prep_edits.KEY]
                     if job['track_id'] == '7')
        self.assertEqual([cue['position_ms'] for cue in saved['cues']], [1234, 2345])


class AsyncPrepEvidence(unittest.TestCase):
    def test_complete_preview_and_durability_endpoints_cannot_be_omitted_or_reversed(self):
        from scripts.benchmark_edit_pipeline import validate_evidence
        event = dict(accepted=True, request_return_ms=1, preparation_id='captured-command',
            prepared_feedback_ms=20, canonical_durable_ms=30, visible_pending=True,
            prepared_paint_proxy=True)
        result = dict(events=[event], heartbeat=dict(samples_ms=[2]), requested=1, accepted=1,
            refused=[], exact_final_prep=True, exact_final_metadata=True,
            local_workers_drained=True, admission_errors={})
        validate_evidence('gui', result)
        for changes in ({'visible_pending': False}, {'prepared_paint_proxy': False},
                        {'canonical_durable_ms': 10}, {'prepared_feedback_ms': -1}):
            broken = {**result, 'events': [{**event, **changes}]}
            with self.assertRaises(ValueError):
                validate_evidence('gui', broken)
        absent = {key: value for key, value in event.items() if key != 'canonical_durable_ms'}
        with self.assertRaises(ValueError):
            validate_evidence('gui', {**result, 'events': [absent]})


class FirstLongGridIntention(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        LongGridGestures.setUpClass()

    def setUp(self):
        self.host = LongGridGestures()
        self.host.setUp()
        self.addCleanup(self.host.doCleanups)
        self.case = self.host.case
        self.window = self.host.window
        saved = read_state(self.case.repository.path)
        saved['settings'][prep_edits.KEY] = []
        self.case.repository.save(saved)
        loaded, owned = load_owned_prep_state(self.case.repository)
        self.window.settings = loaded['settings']
        self.window._prep_owned_queue = owned
        self.window.prep_controller._grid_selections.clear()
        self.rows = [[index % 4 + 1, 39 + round(index * 60000 / 128), 128.0] for index in range(15360)]
        self.audio = self.case.library.tracks_by_id['7'].path
        self.worker = WaveformWorker(str(self.audio), '/synthetic/native-analysis', track_id='7')
        self.addCleanup(self.worker.deleteLater)
        self.epoch = analysis.identity(self.audio.stat())
        prepared = self.worker._prepare_prep_manifest({'beats': self.rows, 'provenance': {'grid': 'rekordbox'}}, self.epoch)
        self.window.player_bar._analysis_parts = prepared
        self.window.player_bar._dur = 7_200_000
        self.window.player_bar._live_grid = None
        self.window.player_bar.wave.set_grid(prepared['beats'])

    def settle(self):
        self.host.settle()

    def test_first_grid_from_empty_queue_uses_worker_preparation_and_original_wire_format(self):
        main = threading.get_ident()
        original = prep_edits.operation
        threads = []

        def operation(*args, **kwargs):
            threads.append(threading.get_ident())
            self.assertNotEqual(threading.get_ident(), main)
            return original(*args, **kwargs)

        with mock.patch('desktop.prep_state.edits.operation', side_effect=operation):
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.assertEqual(self.window.settings[prep_edits.KEY], [])
            captured = self.window.prep_controller.state_lane.queue[0]['gesture'].operation_id
            self.settle()
        saved = read_state(self.case.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(len(saved), 1)
        job = saved[0]
        self.assertEqual(job['version'], 2)
        self.assertTrue(job['native_ready'])
        self.assertEqual(job['operations'][0]['id'], captured)
        self.assertEqual(job['epoch'], self.epoch)
        self.assertEqual(job['grid'], prep_edits.grid_edit(self.rows, 'shift', 1, 7200, native=True))
        self.assertEqual(self.case.native.applied, [])
        self.assertTrue(threads)

    def test_first_cue_then_grid_then_cue_share_one_exact_created_job(self):
        self.assertTrue(self.window.prep_controller.request_cue('7', 'hot', 0, 'add', 777))
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.assertTrue(self.window.prep_controller.request_cue('7', 'memory', 0, 'add', 1234))
        rows = list(self.window.prep_controller.state_lane.queue)
        self.assertEqual(len({row['job_id'] for row in rows}), 1)
        self.settle()
        saved = read_state(self.case.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(len(saved), 1)
        self.assertEqual([op['id'] for op in saved[0]['operations']], [row['gesture'].operation_id for row in rows])
        self.assertEqual([op['kind'] for op in saved[0]['operations']], ['cue', 'grid', 'cue'])
        self.assertEqual([cue['position_ms'] for cue in saved[0]['cues']], [777, 1234])
        self.assertEqual(saved[0]['grid'], prep_edits.grid_edit(self.rows, 'shift', 1, 7200, native=True))

    def test_first_intention_refuses_changed_loaded_audio_epoch_without_canonical_or_native_write(self):
        before = read_state(self.case.repository.path)
        original = self.audio.read_bytes()
        try:
            self.audio.write_bytes(original + b' changed epoch')
            self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
            self.host.wait(lambda: bool(self.window.prep_controller.admission_error))
        finally:
            self.audio.write_bytes(original)
        self.assertEqual(read_state(self.case.repository.path), before)
        self.assertEqual(self.case.native.applied, [])

    def test_manifest_producer_declines_seed_when_audio_changes_during_preparation(self):
        stale = [*self.epoch]
        stale[-1] += 1
        prepared = self.worker._prepare_prep_manifest({'beats': self.rows}, stale)
        self.assertNotIn('_prep_audio_epoch', prepared)
        self.assertIs(prepared['beats'], self.rows)

    def test_noop_first_cue_retires_without_a_job_or_stale_source_seed(self):
        self.assertTrue(self.window.prep_controller.request_cue('7', 'hot', 0, 'delete', None))
        self.settle()
        self.assertEqual(self.window.settings[prep_edits.KEY], [])
        self.assertEqual(self.window.prep_controller.state_lane._native_seeds, {})
        self.assertFalse(self.window.tag_controller.state_commit_owned)

    def test_noop_first_cue_then_source_departure_return_does_not_block_next_first_edit(self):
        self.assertTrue(self.window.prep_controller.request_cue('7', 'hot', 0, 'delete', None))
        self.settle()
        original = self.window.lib
        self.window.lib = replace(original, source_library_id='temporary-other-source')
        self.window._prep_source_occurrence()
        self.window.lib = original
        self.window._prep_source_occurrence()
        self.assertTrue(self.window._edit_grid('shift', 1, track_id='7'))
        self.settle()
        self.assertEqual(len(self.window.settings[prep_edits.KEY]), 1)

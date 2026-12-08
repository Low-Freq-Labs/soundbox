"""Mixed edit order over real canonical workers and isolated generated sources."""
from copy import deepcopy
from dataclasses import replace
import random
import threading
import time
import unittest
from unittest import mock
from uuid import uuid4

from soundbox import analysis, prep_edits, prep_grid_admission as admission
from soundbox.state_repository import read_state
from soundbox.state_io import StateChangedError
from tests import test_prep_grid_admission as domain_fixture
from tests import test_prep_grid_fast_path as window_fixture


class OrderedGridCommands(unittest.TestCase):
    def test_generated_command_orders_keep_exact_arithmetic_prefix_and_unselected_job(self):
        rng = random.Random(194195)
        commands = [('shift', 1), ('shift', -1), ('double', 0), ('halve', 0),
                    ('bpm', 12750), ('downbeat', 400)]
        for sample in range(12):
            with self.subTest(sample=sample):
                case = domain_fixture.PrepGridAdmission()
                case.setUp()
                try:
                    base = {**case.jobs[0], 'grid': [[index % 4 + 1, index * 500, 120]
                            for index in range(64)], 'operations': []}
                    case.jobs[0] = prep_edits.operation(base, 'grid', 'shift', 1)
                    case.repository.save({'settings': {prep_edits.KEY: deepcopy(case.jobs)}})
                    case.owned = admission.prepare_owned_queue(deepcopy(case.jobs), case.repository)
                    case.capture = admission.capture_queue(case.owned)
                    case.selection = admission.capture_selection(case.capture, case.owner)
                    order = list(commands)
                    rng.shuffle(order)
                    expected = deepcopy(case.jobs[0])
                    selection = case.selection
                    requests = []
                    prefix = selection.predecessor_ids
                    for action, value in order:
                        operation_id = str(uuid4())
                        requests.append(admission.GridRequest(selection, operation_id, value, prefix, operation=action))
                        prefix = (*prefix, operation_id)
                    for index, request in enumerate(requests):
                        expected = prep_edits.operation(expected, 'grid', request.operation, request.value)
                        expected['operations'][-1]['id'] = request.operation_id
                        prepared = case.compose(request)
                        ack = case.publish(prepared)
                        requests[index + 1:] = [admission.rebase_request(next_request, ack)
                                                 for next_request in requests[index + 1:]]
                    saved = case.canonical()
                    self.assertEqual(saved, [expected, case.jobs[1]])
                    self.assertEqual([operation['id'] for operation in saved[0]['operations']], list(prefix))
                finally:
                    case.doCleanups()

    def test_grid_operation_detaches_retained_fields_and_preserves_noop_aliases(self):
        case = domain_fixture.PrepGridAdmission()
        case.setUp()
        self.addCleanup(case.doCleanups)
        original = deepcopy(case.jobs[0])
        original['retained_grid_alias'] = original['grid']
        original['retained_nested'] = {'rows': [1, 2]}
        expected_rows = prep_edits.grid_edit(original['grid'], 'shift', 1,
                                             original['duration'], native=True)
        changed = prep_edits.operation(original, 'grid', 'shift', 1)
        noop = prep_edits.operation(original, 'grid', 'shift', 0)
        self.assertEqual(changed['grid'], expected_rows)
        self.assertEqual(changed['retained_grid_alias'], original['grid'])
        self.assertIsNot(changed['grid'], changed['retained_grid_alias'])
        self.assertIs(noop['grid'], noop['retained_grid_alias'])
        self.assertIsNot(noop['grid'], original['grid'])
        original['grid'][0][1] += 5
        original['retained_nested']['rows'].append(3)
        self.assertEqual(changed['grid'], expected_rows)
        self.assertEqual(changed['retained_nested'], {'rows': [1, 2]})
        self.assertNotEqual(noop['grid'], original['grid'])

    def test_generic_command_refuses_invalid_capture_math_and_identity_without_writes(self):
        case = domain_fixture.PrepGridAdmission()
        case.setUp()
        self.addCleanup(case.doCleanups)
        original = case.repository.path.read_bytes()
        valid = admission.GridRequest(case.selection, str(uuid4()), 12800,
                                      case.selection.predecessor_ids, operation='bpm')
        for request in (replace(valid, operation='unknown'), replace(valid, value=12800.0),
                        replace(valid, operation_id=valid.predecessor_ids[0]),
                        replace(valid, predecessor_ids=())):
            expected_error = StateChangedError if not request.predecessor_ids else ValueError
            with self.subTest(request=request.operation), self.assertRaises(expected_error):
                case.compose(request)
            self.assertEqual(case.repository.path.read_bytes(), original)


class MixedPrepWhileSaving(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        window_fixture.PrepGridFastPath.setUpClass()

    def setUp(self):
        self.case = window_fixture.PrepGridFastPath()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_all_grid_actions_and_both_cue_pages_return_before_held_commit(self):
        case = self.case
        case.ready_selection()
        entered, release = case.hold_next_commit()
        watchdog = threading.Timer(2, release.set)
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        expected = deepcopy(case.jobs[0])
        try:
            self.assertTrue(case.window._edit_grid('shift', 1, track_id='7'))
            expected = prep_edits.operation(expected, 'grid', 'shift', 1)
            case.wait(entered.is_set)
            for action, value in (('double', 0), ('halve', 0), ('bpm', 12750), ('shift', -1), ('downbeat', 1000)):
                with mock.patch.object(case.window.player_bar, 'capture_grid_position', return_value=1000):
                    self.assertTrue(case.window._edit_grid(action, value, track_id='7'))
                expected = prep_edits.operation(expected, 'grid', action, value)
                self.assertFalse(release.is_set(), 'A gesture waited for the held storage writer')
                self.assertEqual(case.window.prep_controller.grid_view('7')[0], expected['grid'])
            for page, position in (('hot', 1000), ('memory', 1500)):
                self.assertTrue(case.window.prep_controller.request_cue('7', page, 0, 'add', position))
                expected = prep_edits.operation(expected, 'cue', 'add', page=page, slot=0, position=position)
                self.assertFalse(release.is_set(), 'Cue admission waited for a different pending grid command')
                self.assertEqual(case.window.prep_controller.cue_rows('7'), expected['cues'])
        finally:
            release.set()
        case.wait(lambda: not case.window.prep_controller.admission_pending)
        self.assertFalse(case.window.prep_controller.admission_error)
        saved = read_state(case.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[0]['grid'], expected['grid'])
        self.assertEqual(saved[0]['cues'], expected['cues'])
        self.assertEqual([(operation['kind'], operation['operation'], operation['value'])
                          for operation in saved[0]['operations']],
                         [(operation['kind'], operation['operation'], operation['value'])
                          for operation in expected['operations']])
        self.assertEqual(saved[1], case.jobs[1])
        self.assertFalse(case.native.applied)

    def test_pending_nudge_and_downbeat_keep_native_headline_until_tempo_edit(self):
        case = self.case
        w = case.window
        track = w.lib.tracks_by_id['7']
        w.lib.tracks_by_id['7'] = replace(track, bpm='127.50')
        case.ready_selection()
        entered, release = case.hold_next_commit()
        try:
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            case.wait(entered.is_set)
            self.assertEqual(w.prep_controller.grid_view('7')[1], 127.5)
            with mock.patch.object(w.player_bar, 'capture_grid_position', return_value=1000):
                self.assertTrue(w._edit_grid('downbeat', track_id='7'))
            self.assertEqual(w.prep_controller.grid_view('7')[1], 127.5)
            self.assertTrue(w._edit_grid('bpm', 12900, track_id='7'))
            self.assertEqual(w.prep_controller.grid_view('7')[1], 129)
        finally:
            release.set()
        case.wait(lambda: not w.prep_controller.admission_pending)
        self.assertEqual(w.prep_controller.grid_view('7')[1], 129)
        self.assertFalse(w.prep_controller.admission_error)

    def test_cross_track_legacy_suffix_after_fast_prefix_preserves_every_track(self):
        case = self.case
        case.close_window()
        case.jobs[1]['error'] = ''
        case.initial['settings'][prep_edits.KEY] = deepcopy(case.jobs)
        case.repository.save(case.initial)
        case.window = case.make_window()
        w = case.window
        case.ready_selection()
        expected = {job['track_id']: deepcopy(job) for job in case.jobs}
        entered, release = case.hold_next_commit()
        watchdog = threading.Timer(2, release.set)
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        try:
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            expected['7'] = prep_edits.operation(expected['7'], 'grid', 'shift', 1)
            case.wait(entered.is_set)
            # Track8 has no prepared selection yet: its full admission must not
            # discard Track7's earlier accepted fast prefix on a later revisit.
            case.open_track('8')
            self.assertTrue(w.prep_controller.request_cue('8', 'memory', 0, 'add', 1000))
            expected['8'] = prep_edits.operation(expected['8'], 'cue', 'add', page='memory', slot=0, position=1000)
            self.assertTrue(w._edit_grid('double', track_id='8'))
            expected['8'] = prep_edits.operation(expected['8'], 'grid', 'double', 0)
            case.open_track('7')
            self.assertTrue(w._edit_grid('bpm', 13000, track_id='7'))
            expected['7'] = prep_edits.operation(expected['7'], 'grid', 'bpm', 13000)
            self.assertFalse(release.is_set(), 'Cross-track edits waited for canonical IO')
            self.assertEqual(w.prep_controller.grid_view('7')[0], expected['7']['grid'])
        finally:
            release.set()
        case.wait(lambda: not w.prep_controller.admission_pending)
        self.assertFalse(w.prep_controller.admission_error)
        saved = read_state(case.repository.path)['settings'][prep_edits.KEY]
        for job in saved:
            wanted = expected[job['track_id']]
            self.assertEqual(job['grid'], wanted['grid'])
            self.assertEqual(job['cues'], wanted['cues'])
            self.assertEqual([op['operation'] for op in job['operations']],
                             [op['operation'] for op in wanted['operations']])
        self.assertEqual(w.player_bar.current_track(), '7')
        self.assertFalse(case.native.applied)

    def test_full_capture_after_fast_command_keeps_original_prefix_without_drain(self):
        case = self.case
        case.ready_selection()
        entered, release = case.hold_next_commit()
        watchdog = threading.Timer(2, release.set)
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        try:
            self.assertTrue(case.window._edit_grid('shift', 1, track_id='7'))
            case.wait(entered.is_set)
            with mock.patch.object(case.window.prep_controller.state_lane, 'supports_fast', return_value=False):
                self.assertTrue(case.window._edit_grid('double', track_id='7'))
                self.assertTrue(case.window.prep_controller.request_cue('7', 'memory', 0, 'add', 1000))
            self.assertFalse(release.is_set(), 'Full captured continuation drained the writer from an input callback')
        finally:
            release.set()
        case.wait(lambda: not case.window.prep_controller.admission_pending)
        saved = read_state(case.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual([operation['operation'] for operation in saved[0]['operations']],
                         ['shift', 'shift', 'double', 'add'])
        self.assertEqual(saved[0]['grid'], prep_edits.grid_edit(prep_edits.grid_edit(
            case.jobs[0]['grid'], 'shift', 1, 31, native=True), 'double', 0, 31, native=True))
        self.assertFalse(case.window.prep_controller.admission_error)
        self.assertFalse(case.native.applied)

    def test_native_ack_retires_only_its_head_before_fast_and_full_captured_suffixes(self):
        case = self.case
        case.ready_selection()
        w = case.window
        entered, release = threading.Event(), threading.Event()
        original = case.native.apply
        def held(request):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated native source hold timed out')
            return original(request)
        with mock.patch.object(case.native, 'apply', side_effect=held):
            try:
                case.wait(entered.is_set, pump=True)
                w.prep_controller._native_owner_not_before = time.monotonic() + 3600
                self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
                with mock.patch.object(w.prep_controller.state_lane, 'supports_fast', return_value=False):
                    self.assertTrue(w._edit_grid('double', track_id='7'))
            finally:
                release.set()
            case.wait(lambda: not w.prep_controller.busy and not w.prep_controller.admission_pending)
        self.assertFalse(w.prep_controller.admission_error)
        saved = read_state(case.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual([(job['track_id'], [op['operation'] for op in job['operations']]) for job in saved],
                         [('8', ['shift']), ('7', ['shift', 'double'])],
                         repr({'applied': case.native.applied, 'attempted': case.native.attempted,
                               'failed': [(row['kind'], str(error)) for row, error in w.prep_controller.state_lane.failed]}))
        self.assertEqual([operation['operation'] for operation in saved[1]['operations']], ['shift', 'double'])
        self.assertEqual(saved[1]['grid'], prep_edits.grid_edit(prep_edits.grid_edit(
            case.jobs[0]['grid'], 'shift', 1, 31, native=True), 'double', 0, 31, native=True))
        self.assertEqual(case.native.applied, [case.jobs[0]['operations'][0]['id']])
        self.assertEqual(saved[0], case.jobs[1])

    def test_failed_native_ack_keeps_full_suffix_queued_until_exact_retry(self):
        case = self.case
        case.ready_selection()
        w = case.window
        entered, release, failed = threading.Event(), threading.Event(), threading.Event()
        original_apply = case.native.apply
        original_commit = case.repository.commit_prep_record_update
        head = case.jobs[0]['operations'][0]['id']
        def held(request):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated native source hold timed out')
            return original_apply(request)
        def failing_commit(update):
            if case.native.applied == [head] and not failed.is_set():
                failed.set()
                raise OSError('Generated completed ACK storage failure')
            return original_commit(update)
        with mock.patch.object(case.native, 'apply', side_effect=held),                 mock.patch.object(case.repository, 'commit_prep_record_update', side_effect=failing_commit):
            try:
                case.wait(entered.is_set, pump=True)
                w.prep_controller._native_owner_not_before = time.monotonic() + 3600
                with mock.patch.object(w.prep_controller.state_lane, 'supports_fast', return_value=False):
                    self.assertTrue(w._edit_grid('double', track_id='7'))
            finally:
                release.set()
            case.wait(lambda: failed.is_set() and not w.prep_controller.busy
                      and not w.prep_controller.state_lane.active)
            lane = w.prep_controller.state_lane
            self.assertTrue(lane.blocked_on_failed_capture)
            self.assertTrue(w.prep_controller.admission_pending)
            self.assertIn('storage failure', w.prep_controller.admission_error)
            self.assertIn('needs attention', w._pending_save_reason())
            self.assertEqual(case.native.applied, [head])
            self.assertEqual(lane.queue[0]['job']['operations'][-1]['operation'], 'double')
            w.prep_controller.retry()
            case.wait(lambda: not w.prep_controller.admission_pending)
        self.assertFalse(w.prep_controller.admission_error)
        self.assertEqual(case.native.applied, [head], 'Retry reapplied an already committed native mutation')
        saved = read_state(case.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual([(job['track_id'], [op['operation'] for op in job['operations']]) for job in saved],
                         [('8', ['shift']), ('7', ['double'])])
        self.assertEqual([operation['operation'] for operation in saved[1]['operations']], ['double'])
        self.assertEqual(saved[1]['grid'], prep_edits.grid_edit(case.jobs[0]['grid'], 'double', 0, 31, native=True))
        self.assertIsNone(saved[1]['prepared'])
        self.assertEqual(saved[0], case.jobs[1])

    def test_full_then_issued_other_song_failures_retry_without_invalidating_capture(self):
        case = self.case
        case.close_window()
        case.jobs[1]['error'] = ''
        case.initial['settings'][prep_edits.KEY] = deepcopy(case.jobs)
        case.repository.save(case.initial)
        case.window = case.make_window()
        w = case.window
        case.ready_selection('7')
        with mock.patch.object(w.prep_controller.state_lane, 'supports_fast', return_value=False), \
                mock.patch.object(case.repository, 'commit_patch', side_effect=OSError('Generated full admission fault')):
            self.assertTrue(w._edit_grid('double', track_id='7'))
            case.wait(lambda: not w.prep_controller.admission_pending)
        case.ready_selection('8')
        with mock.patch.object(case.repository, 'commit_prep_record_update', side_effect=OSError('Generated issued admission fault')):
            self.assertTrue(w._edit_grid('shift', 1, track_id='8'))
            case.wait(lambda: not w.prep_controller.admission_pending)
        lane = w.prep_controller.state_lane
        self.assertEqual([row['kind'] for row, _error in lane.failed], ['admit', 'fast'])
        full_id = lane.failed[0][0]['job']['operations'][-1]['id']
        issued_id = lane.failed[1][0]['request'].operation_id
        w.prep_controller.retry()
        case.wait(lambda: not w.prep_controller.admission_pending)
        self.assertFalse(w.prep_controller.admission_error)
        saved = read_state(case.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual([job['track_id'] for job in saved], ['7', '8'])
        self.assertEqual(saved[0]['operations'][-1]['id'], full_id)
        self.assertEqual(saved[1]['operations'][-1]['id'], issued_id)
        self.assertEqual(saved[0]['grid'], prep_edits.grid_edit(case.jobs[0]['grid'], 'double', 0, 31, native=True))
        self.assertEqual(saved[1]['grid'], prep_edits.grid_edit(case.jobs[1]['grid'], 'shift', 1, 31, native=True))
        self.assertFalse(case.native.applied)

    def test_unregistered_grid_and_cue_drafts_commit_together_off_input_path(self):
        case = self.case
        case.open_track()
        w = case.window
        track = w.lib.tracks_by_id['7']
        w.lib.tracks_by_id['7'] = replace(track, source_analysis_path='', imported=True,
                                          source_native_id='', source_uuid='')
        w.settings[prep_edits.KEY] = []
        case.repository.save({'settings': w.settings})
        w._prep_owned_queue = None
        w.prep_controller._grid_selections.clear()
        original = case.repository.commit_patch
        entered, release = threading.Event(), threading.Event()
        watchdog = threading.Timer(2, release.set)
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        def held(patch):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Local draft fixture writer timed out')
            return original(patch)
        with mock.patch.object(case.repository, 'commit_patch', side_effect=held), \
                mock.patch.object(w, '_save_state', side_effect=AssertionError('Input performed a synchronous save')):
            try:
                self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
                case.wait(entered.is_set)
                self.assertTrue(w.prep_controller.request_cue('7', 'hot', 0, 'add', 1000))
                self.assertTrue(w._edit_grid('bpm', 12900, track_id='7'))
                self.assertFalse(release.is_set(), 'Local grid/cue gestures waited for disk')
            finally:
                release.set()
            case.wait(lambda: not w.prep_controller.admission_pending)
        self.assertFalse(w.prep_controller.admission_error)
        state = read_state(case.repository.path)
        queue = state['settings'][prep_edits.KEY]
        record = state['settings']['analysis_results'][analysis.result_key(track.path)]
        self.assertEqual(record['grid_draft']['beats'], queue[0]['grid'])
        self.assertEqual(record['grid_draft']['bpm'], 129)
        self.assertEqual(record['grid_draft']['revision'], 2)
        self.assertEqual(record['cue_draft']['revision'], 2)
        self.assertEqual(record['prep_grid_ids'], [operation['id'] for operation in queue[0]['operations']
                                                if operation['kind'] == 'grid'])
        self.assertEqual(record['cue_draft']['cues'], queue[0]['cues'])
        self.assertEqual([operation['operation'] for operation in queue[0]['operations']], ['shift', 'add', 'bpm'])
        self.assertFalse(case.native.applied)

"""Mixed edit order over real canonical workers and isolated generated sources."""
from copy import deepcopy
from dataclasses import replace
import errno
import random
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock
from uuid import uuid4

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from desktop.prep_state import PrepStateLane

from soundbox import analysis, prep_edits, prep_grid_admission as admission
from soundbox.state_repository import StateRepository, read_state
from soundbox.state_io import StateChangedError
from tests import test_prep_grid_admission as domain_fixture
from tests import test_prep_grid_fast_path as window_fixture
from tests.test_prep_indexed_capture import _IndexedFixture


class _LaneTags(QObject):
    idle = Signal()
    changed = Signal()


class _LaneController(QObject):
    def __init__(self, case):
        super().__init__()
        self.case = case
        self.tags = _LaneTags(self)
        self.errors = {}
        self.window = SimpleNamespace(settings={prep_edits.KEY: case.owned.queue},
            _state_repository=case.repository, _flash_status=mock.Mock())

    def _source_job_current(self, owner):
        return (owner.repository is self.case.repository
                and owner.source_session is self.case.source_session)

    def current_grid_owner(self, tid):return self.case.owner
    def _owned_queue_capture(self):return self.case.capture
    def job(self, tid):return next((job for job in self.case.owned.queue if job['track_id'] == tid), None)
    def prepared_grid_selection(self, tid):return None
    def refresh(self, *args, **kwargs):pass
    def publish_cues(self, tid):pass
    def schedule(self):pass


class PacedPrepContinuations(_IndexedFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        base = {**self.jobs[0], 'grid': [[index % 4 + 1, index * 500, 120]
                for index in range(64)], 'operations': []}
        self.jobs[0] = prep_edits.operation(base, 'grid', 'shift', 1)
        self.repository.save({'settings': {prep_edits.KEY: self.jobs, 'theme_accent': '#1234ab'}})
        self.owned = admission.prepare_owned_queue(deepcopy(self.jobs), self.repository)
        self.capture = admission.capture_queue(self.owned)
        self.selection = admission.capture_selection(self.capture, self.owner)
        self.controller = _LaneController(self)
        self.lane = PrepStateLane(self.controller)
        self.addCleanup(self.lane.timer.stop)

    def publish_request(self, request):
        proof, prepared = self.factory(request)
        _commit, ack = self.publish(proof, prepared)
        self.controller.window.settings[prep_edits.KEY] = self.owned.queue
        self.lane._advance_issued_requests(ack)
        self.assertFalse(self.lane.failed)

    def retire_native_head(self):
        job = self.controller.job('selected')
        head = job['operations'][0]['id']
        descriptor = self.descriptor(job)
        if job['operations'][0]['kind'] == 'cue':
            operation = job['operations'][0]
            descriptor = admission._frozen(dict(operation_id=head, kind='cue', request=dict(
                track_id=job['native_id'], track_uuid=job['source_uuid'], revision='a' * 64,
                page=operation['page'], slot=operation['slot'], operation=operation['operation'],
                position_ms=operation['position'], cue_id='', cue_uuid='')))
        owner = self.lane.queue[0]['request'].job_owner
        for kind, before, after in (('prepared', None, descriptor), ('completed', descriptor, None)):
            request = admission.SourceAckRequest(self.capture, owner, head, kind, before, after,
                tuple(operation['id'] for operation in job['operations']))
            self.publish_request(request)
        return head

    def test_new_gestures_inherit_verified_edges_across_retirement_and_paced_mixed_edits(self):
        lane = self.lane
        expected = deepcopy(self.jobs[0])
        ids = [expected['operations'][0]['id']]
        retired = []
        commands = [('shift', 1), ('shift', -1), ('double', 0), ('halve', 0),
                    ('bpm', 12750), ('downbeat', 400)] * 6
        lane.admit_shift(self.selection, str(uuid4()), 1)
        expected = prep_edits.operation(expected, 'grid', 'shift', 1)
        ids.append(lane.queue[-1]['request'].operation_id)
        for index, (operation, value) in enumerate(commands):
            if index % 3 == 0:
                retired.append(self.retire_native_head())
            selection = lane.pending_selection('selected')
            self.assertIsNotNone(selection)
            queued = len(lane.queue)
            self.assertTrue(lane.admit_grid(selection, str(uuid4()), operation, value))
            expected = prep_edits.operation(expected, 'grid', operation, value)
            if len(lane.queue) > queued:
                ids.append(lane.queue[-1]['request'].operation_id)
            if index % 4 == 0:
                page = 'hot' if index % 8 == 0 else 'memory'
                action = 'delete' if any(cue['kind'] == page for cue in expected['cues']) else 'add'
                position = None if action == 'delete' else 1000 + index
                self.assertTrue(lane.admit_overlap_cue('selected', str(uuid4()), page, 0, action, position))
                expected = prep_edits.operation(expected, 'cue', action, page=page, slot=0, position=position)
                ids.append(lane.queue[-1]['request'].operation_id)
            while len(lane.queue) > 1:
                self.publish_request(lane.queue.popleft()['request'])
        self.publish_request(lane.queue.popleft()['request'])
        saved = self.canonical()
        selected = next(job for job in saved if job['track_id'] == 'selected')
        self.assertEqual(selected['grid'], expected['grid'])
        self.assertEqual(selected['cues'], expected['cues'])
        self.assertEqual([operation['id'] for operation in selected['operations']],
                         [operation_id for operation_id in ids if operation_id not in retired])
        self.assertEqual([job for job in saved if job['track_id'] != 'selected'], self.jobs[1:])
        self.assertEqual(read_state(self.repository.path)['settings']['theme_accent'], '#1234ab')

    def test_pending_selection_cannot_borrow_lineage_from_an_unrelated_queue_owner(self):
        self.lane.admit_shift(self.selection, str(uuid4()), 1)
        self.retire_native_head()
        self.capture = admission.capture_queue(admission.prepare_owned_queue(
            deepcopy(self.owned.queue), self.repository))
        before = self.repository.path.read_bytes()
        with self.assertRaises(admission.PrepCaptureIneligible):
            self.lane.admit_shift(self.selection, str(uuid4()), -1)
        self.assertEqual(self.repository.path.read_bytes(), before)
        self.assertEqual(len(self.lane.queue), 1)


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

    def quit_prompt(self):
        case = self.case
        case.wait(lambda: isinstance(QApplication.activeModalWidget(), QMessageBox))
        box = QApplication.activeModalWidget()
        buttons = {b.text().replace('&', ''): b for b in box.buttons()}
        self.assertEqual(set(buttons), {'Retry', 'Cancel Quit', 'Quit Without Saving'})
        self.assertIs(box.defaultButton(), buttons['Cancel Quit'])
        self.assertIs(box.escapeButton(), buttons['Cancel Quit'])
        return box, buttons

    def test_immediate_quit_retries_one_failed_save_after_switch_with_original_ids(self):
        case = self.case
        case.ready_selection()
        w = case.window
        lane = w.prep_controller.state_lane
        original = case.repository.commit_prep_record_update
        attempts = []

        def commit(update):
            attempts.append(update)
            if len(attempts) == 1:
                raise OSError(errno.ENOSPC, 'Generated full volume')
            return original(update)

        with mock.patch.object(case.repository, 'commit_prep_record_update', side_effect=commit):
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            self.assertTrue(w.prep_controller.request_cue('7', 'hot', 0, 'add', 1000))
            ids = [row['request'].operation_id for row in lane.queue]
            self.assertEqual(len(ids), 2)
            case.open_track('8')
            event = QEvent(QEvent.Quit)
            self.assertTrue(w.eventFilter(case.app, event))
            self.assertFalse(event.isAccepted())
            case.wait(lambda: getattr(w, '_shutdown_complete', False))
        saved = StateRepository(case.repository.path).load()['settings'][prep_edits.KEY]
        self.assertEqual(len(attempts), 3)
        self.assertEqual(saved[1:], case.jobs[1:])
        self.assertEqual([row['id'] for row in saved[0]['operations']],
                         [case.jobs[0]['operations'][0]['id'], *ids])
        self.assertFalse(case.native.attempted)

    def test_denied_quit_preserves_partial_suffix_until_explicit_retry(self):
        case = self.case
        case.ready_selection()
        w = case.window
        lane = w.prep_controller.state_lane
        original = case.repository.commit_prep_record_update
        attempts = []

        def commit(update):
            attempts.append(update)
            if len(attempts) != 2:
                raise PermissionError(errno.EACCES, 'Generated permission loss')
            return original(update)

        with mock.patch.object(case.repository, 'commit_prep_record_update', side_effect=commit):
            for value in (1, -1, 1):
                self.assertTrue(w._edit_grid('shift', value, track_id='7'))
            ids = [row['request'].operation_id for row in lane.queue]
            case.wait(lambda: bool(lane.failed) and not lane.pending)
            case.open_track('8')
            event = QCloseEvent()
            w.closeEvent(event)
            self.assertFalse(event.isAccepted())
            box, buttons = self.quit_prompt()
            self.assertEqual(len(attempts), 3)
            self.assertEqual([row['request'].operation_id for row, _ in lane.failed], ids[1:])
            self.assertTrue(w.eventFilter(case.app, QEvent(QEvent.Quit)))
            self.assertIs(QApplication.activeModalWidget(), box)
            self.assertEqual(len(attempts), 3)
            self.assertTrue(buttons['Retry'].isEnabled())
        buttons['Retry'].click()
        case.wait(lambda: getattr(w, '_shutdown_complete', False))
        saved = StateRepository(case.repository.path).load()['settings'][prep_edits.KEY]
        self.assertEqual([row['id'] for row in saved[0]['operations']],
                         [case.jobs[0]['operations'][0]['id'], *ids])
        self.assertFalse(case.native.attempted)

    def test_escape_cancels_quit_and_retains_all_failed_gestures(self):
        case = self.case
        case.ready_selection()
        w = case.window
        prep = w.prep_controller
        lane = prep.state_lane
        with mock.patch.object(case.repository, 'commit_prep_record_update',
                               side_effect=OSError(errno.ENOSPC, 'Generated disk full')) as commit:
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            operation = lane.queue[0]['request'].operation_id
            self.assertTrue(w.eventFilter(case.app, QEvent(QEvent.Quit)))
            box, _ = self.quit_prompt()
            self.assertEqual(commit.call_count, 2)
            QTest.keyClick(box, Qt.Key.Key_Escape)
            case.wait(lambda: not prep.quit_requested)
            self.assertFalse(w.tag_controller.quit_requested)
            self.assertFalse(w._quit_saves.requested)
            self.assertEqual([row['request'].operation_id for row, _ in lane.failed], [operation])
            self.assertFalse(w._shutting_down)
            self.assertFalse(case.native.attempted)
        self.assertTrue(lane.retry())
        case.wait(lambda: not lane.pending)
        self.assertFalse(lane.failed)
        self.assertEqual(read_state(case.repository.path)['settings'][prep_edits.KEY][0]['operations'][-1]['id'],
                         operation)

    def test_quit_refuses_retry_when_storage_error_follows_publication(self):
        case = self.case
        case.ready_selection()
        w = case.window
        lane = w.prep_controller.state_lane
        original = case.repository.commit_prep_record_update

        def uncertain(update):
            original(update)
            raise OSError(errno.ENOSPC, 'Generated ambiguous return')

        with mock.patch.object(case.repository, 'commit_prep_record_update', side_effect=uncertain) as commit:
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            self.assertTrue(w._edit_grid('shift', -1, track_id='7'))
            ids = [row['request'].operation_id for row in lane.queue]
            case.wait(lambda: bool(lane.failed) and not lane.pending)
            event = QCloseEvent()
            w.closeEvent(event)
            self.assertFalse(event.isAccepted())
            _, buttons = self.quit_prompt()
            self.assertFalse(buttons['Retry'].isEnabled())
            self.assertEqual(commit.call_count, 1)
            buttons['Quit Without Saving'].click()
            case.wait(lambda: getattr(w, '_shutdown_complete', False))
        saved = StateRepository(case.repository.path).load()['settings'][prep_edits.KEY]
        self.assertEqual([row['id'] for row in saved[0]['operations']],
                         [case.jobs[0]['operations'][0]['id'], ids[0]])
        self.assertFalse(case.native.attempted)

    def test_quit_never_retries_over_unresolved_journal(self):
        case = self.case
        case.ready_selection()
        w = case.window
        lane = w.prep_controller.state_lane
        before = case.repository.path.read_bytes()
        with mock.patch.object(case.repository, 'commit_prep_record_update',
                               side_effect=OSError(errno.ENOSPC, 'Generated disk full')) as commit:
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            case.wait(lambda: bool(lane.failed) and not lane.pending)
            journal = case.repository.area.journal
            journal.mkdir()
            try:
                w.closeEvent(QCloseEvent())
                box, buttons = self.quit_prompt()
                self.assertFalse(buttons['Retry'].isEnabled())
                self.assertEqual(commit.call_count, 1)
                self.assertEqual(case.repository.path.read_bytes(), before)
                self.assertTrue(journal.is_dir())
                box.close()
                case.wait(lambda: not w.prep_controller.quit_requested)
                self.assertEqual(len(lane.failed), 1)
            finally:
                journal.rmdir()

    def test_chained_marker_failure_never_retries_even_with_permission_errno(self):
        case = self.case
        case.ready_selection()
        w = case.window
        lane = w.prep_controller.state_lane

        def uncertain(update):
            try:
                raise OSError(errno.EIO, 'Generated marker sync failure')
            except OSError:
                raise PermissionError(errno.EACCES, 'Generated marker unlink failure')

        with mock.patch.object(case.repository, 'commit_prep_record_update', side_effect=uncertain) as commit:
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            case.wait(lambda: bool(lane.failed) and not lane.pending)
            w.closeEvent(QCloseEvent())
            _, buttons = self.quit_prompt()
            self.assertFalse(buttons['Retry'].isEnabled())
            self.assertEqual(commit.call_count, 1)
            buttons['Cancel Quit'].click()
            self.assertEqual(len(lane.failed), 1)
            self.assertFalse(w._shutting_down)

    def test_discard_consent_does_not_clear_unsaved_work_when_quit_is_vetoed(self):
        case = self.case
        case.ready_selection()
        w = case.window
        prep = w.prep_controller
        lane = prep.state_lane
        with mock.patch.object(case.repository, 'commit_prep_record_update',
                               side_effect=PermissionError(errno.EACCES, 'Generated read-only state')):
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            case.wait(lambda: bool(lane.failed) and not lane.pending)
            w.closeEvent(QCloseEvent())
            _, buttons = self.quit_prompt()
            with mock.patch.object(type(w), '_flush_settings_preferences', return_value=False):
                buttons['Quit Without Saving'].click()
            self.assertFalse(w._shutting_down)
            self.assertEqual(len(lane.failed), 1)
            self.assertFalse(prep.quit_discard_ready)
            self.assertFalse(prep.quit_requested)
        self.assertTrue(lane.retry())
        case.wait(lambda: not lane.pending)
        self.assertFalse(lane.failed)

    def test_tag_gesture_cancels_quit_before_retry_checkpoint_runs(self):
        from soundbox.library import LibraryTag
        case = self.case
        case.ready_selection()
        w = case.window
        lane = w.prep_controller.state_lane
        tags = w.tag_controller
        tags._requires_authority = False
        tags._ready = True
        tags.prep_priority = True
        w.lib.source_tags = [LibraryTag('11', 'Generated', source_uuid='tag-uuid')]
        w.lib.tracks_by_id['7'].source_tag_ids = []
        with mock.patch.object(case.repository, 'commit_prep_record_update',
                               side_effect=OSError(errno.ENOSPC, 'Generated disk full')) as commit:
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            case.wait(lambda: bool(lane.failed) and not lane.pending)
            w.closeEvent(QCloseEvent())
            self.assertTrue(w.prep_controller.quit_requested)
            self.assertTrue(tags.request(['7'], '11', True))
            self.assertFalse(w.prep_controller.quit_requested)
            case.wait(lambda: not w._state_committer.pending and not tags.tag_state_lane.pending)
            self.assertEqual(commit.call_count, 1)
            self.assertEqual(len(lane.failed), 1)
            self.assertFalse(w._shutting_down)
            self.assertEqual(len(tags.pending), 1)
            self.assertEqual(read_state(case.repository.path)['settings']['pending_tag_assignments'], tags.pending)

    def test_deferred_veto_requires_fresh_quit_consent(self):
        case = self.case
        case.ready_selection()
        w = case.window
        lane = w.prep_controller.state_lane
        with mock.patch.object(case.repository, 'commit_prep_record_update',
                               side_effect=OSError(errno.ENOSPC, 'Generated disk full')):
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            case.wait(lambda: bool(lane.failed) and not lane.pending)
            w.closeEvent(QCloseEvent())
            _, buttons = self.quit_prompt()
            with mock.patch.object(type(w), '_pending_save_reason', return_value='Finishing saves') as reason:
                buttons['Quit Without Saving'].click()
                self.assertTrue(w._quit_saves.requested)
                self.assertTrue(w.prep_controller.quit_discard_ready)
                reason.return_value = 'Save needs attention'
                with mock.patch.object(w.prep_controller, 'busy', True):
                    self.assertFalse(w.prep_controller.quit_discard_ready)
                    w._quit_saves.poll()
            self.assertFalse(w._quit_saves.requested)
            self.assertFalse(w.prep_controller.quit_requested)
            self.assertFalse(w.tag_controller.quit_requested)
            self.assertEqual(len(lane.failed), 1)
            w.closeEvent(QCloseEvent())
            _, buttons = self.quit_prompt()
            buttons['Cancel Quit'].click()
            self.assertFalse(w._shutting_down)
            self.assertEqual(len(lane.failed), 1)

    def test_final_shutdown_retry_keeps_failed_rows_and_canonical_queue_until_success(self):
        case = self.case
        case.ready_selection()
        w = case.window
        prep = w.prep_controller
        before = read_state(case.repository.path)['settings'][prep_edits.KEY]
        with mock.patch.object(case.repository, 'commit_prep_record_update',
                               side_effect=OSError(errno.ENOSPC, 'Generated disk full')) as commit:
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            case.wait(lambda: bool(prep.admission_error) and not prep.admission_pending)
            w.closeEvent(QCloseEvent())
            _, buttons = self.quit_prompt()
            with mock.patch.object(type(w), '_flush_shutdown_saves', return_value=False):
                buttons['Quit Without Saving'].click()
            self.assertTrue(w._shutting_down)
            self.assertFalse(getattr(w, '_shutdown_complete', False))
            self.assertTrue(prep.quit_requested)
            self.assertEqual(len(prep.state_lane.failed), 1)
            self.assertEqual(read_state(case.repository.path)['settings'][prep_edits.KEY], before)
            self.assertIsNot(w.shutdown(), False)
            self.assertTrue(w._shutdown_complete)
            self.assertFalse(prep.state_lane.failed)
            self.assertEqual(commit.call_count, 2)
        self.assertEqual(StateRepository(case.repository.path).load()['settings'][prep_edits.KEY], before)
        self.assertFalse(case.native.attempted)

    def test_early_shutdown_veto_returns_to_editing_without_discard(self):
        case = self.case
        case.ready_selection()
        w = case.window
        prep = w.prep_controller
        with mock.patch.object(case.repository, 'commit_prep_record_update',
                               side_effect=OSError(errno.ENOSPC, 'Generated disk full')):
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            case.wait(lambda: bool(prep.admission_error) and not prep.admission_pending)
            w.closeEvent(QCloseEvent())
            _, buttons = self.quit_prompt()
            with mock.patch.object(w._state_committer.local, 'flush', return_value=False) as flush:
                buttons['Quit Without Saving'].click()
                case.wait(lambda: flush.called)
            self.assertFalse(w._shutting_down)
            self.assertFalse(prep.quit_requested)
            self.assertFalse(w.tag_controller.quit_requested)
            self.assertEqual(len(prep.state_lane.failed), 1)
            w.closeEvent(QCloseEvent())
            _, buttons = self.quit_prompt()
            buttons['Cancel Quit'].click()

    def test_durable_predecessor_does_not_hide_unsaved_successor_on_quit(self):
        case = self.case
        case.ready_selection()
        w = case.window
        lane = w.prep_controller.state_lane
        with mock.patch.object(admission, 'publish_prep_ack', side_effect=StateChangedError('Generated late failure')):
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            self.assertTrue(w._edit_grid('shift', -1, track_id='7'))
            ids = [row['request'].operation_id for row in lane.queue]
            case.wait(lambda: bool(lane.failed) and not lane.pending)
        w.closeEvent(QCloseEvent())
        _, buttons = self.quit_prompt()
        self.assertFalse(buttons['Retry'].isEnabled())
        self.assertEqual(len(lane.failed), 2)
        buttons['Quit Without Saving'].click()
        case.wait(lambda: getattr(w, '_shutdown_complete', False))
        saved = StateRepository(case.repository.path).load()['settings'][prep_edits.KEY]
        self.assertEqual([row['id'] for row in saved[0]['operations']],
                         [case.jobs[0]['operations'][0]['id'], ids[0]])
        self.assertFalse(case.native.attempted)

    def test_quit_after_failed_ram_grid_admission_preserves_durable_grid_and_closes(self):
        case = self.case
        case.ready_selection()
        w = case.window
        before = read_state(case.repository.path)['settings'][prep_edits.KEY]
        with mock.patch.object(case.repository, 'commit_prep_record_update',
                               side_effect=OSError(errno.ENOSPC, 'Generated storage exhaustion')) as commit:
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            case.wait(lambda: bool(w.prep_controller.admission_error)
                      and not w.prep_controller.admission_pending)
            event = QCloseEvent()
            w.closeEvent(event)
            self.assertFalse(event.isAccepted())
            _, buttons = self.quit_prompt()
            self.assertEqual(commit.call_count, 2)
            self.assertTrue(w.prep_controller.state_lane.failed)
            buttons['Quit Without Saving'].click()
            case.wait(lambda: getattr(w, '_shutdown_complete', False))
        self.assertTrue(w._shutdown_complete)
        self.assertEqual(read_state(case.repository.path)['settings'][prep_edits.KEY], before)
        self.assertFalse(case.native.attempted)

    def test_quit_deferred_checkpoint_keeps_committed_grid_after_gui_ack_failure_and_unrelated_curation(self):
        case = self.case
        case.ready_selection()
        w = case.window
        entered, release = case.hold_next_commit()
        with mock.patch.object(admission, 'publish_prep_ack',
                               side_effect=StateChangedError('Generated GUI publication failure')):
            try:
                self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
                case.wait(entered.is_set)
                w.titles['7'] = 'Retain this unrelated title'
                self.assertFalse(w._save_state())
                self.assertTrue(w._state_committer.deferred_save)
            finally:
                release.set()
            case.wait(lambda: bool(w.prep_controller.admission_error)
                      and not w.prep_controller.admission_pending)
        committed = read_state(case.repository.path)['settings'][prep_edits.KEY]
        self.assertNotEqual(committed[0]['grid'], w.settings[prep_edits.KEY][0]['grid'])
        event = QCloseEvent()
        w.closeEvent(event)
        self.assertTrue(event.isAccepted())
        saved = read_state(case.repository.path)
        self.assertEqual(saved['settings'][prep_edits.KEY], committed)
        self.assertEqual(saved['title_overrides']['7'], 'Retain this unrelated title')
        self.assertFalse(w._state_committer.deferred_save)
        self.assertFalse(case.native.attempted)

    def test_quit_deferred_checkpoint_does_not_recreate_an_absent_canonical_prep_namespace(self):
        case = self.case
        case.ready_selection()
        w = case.window
        patch = case.repository.prepare_patch({}, (('settings', prep_edits.KEY),))
        case.repository.commit_patch(patch)
        w.titles['7'] = 'Retain title alongside absent prep'
        from desktop.state_commit import StateCommitter
        if w._state_committer is None:w._state_committer = StateCommitter(w)
        w._state_committer.defer_save()
        self.assertIn(prep_edits.KEY, w.settings)
        event = QCloseEvent()
        w.closeEvent(event)
        self.assertTrue(event.isAccepted())
        saved = read_state(case.repository.path)
        self.assertNotIn(prep_edits.KEY, saved['settings'])
        self.assertEqual(saved['title_overrides']['7'], 'Retain title alongside absent prep')
        self.assertFalse(case.native.attempted)

    def test_quit_deferred_checkpoint_cannot_resurrect_a_durably_retired_native_operation(self):
        case = self.case
        case.ready_selection()
        w = case.window
        entered, release = case.hold_next_commit(when=lambda stage: stage is None)
        publish = admission.publish_prep_ack

        def fail_retirement(ack, capture):
            if ack.retired_ids:
                raise StateChangedError('Generated completed ACK GUI failure')
            return publish(ack, capture)

        with mock.patch.object(admission, 'publish_prep_ack', side_effect=fail_retirement):
            try:
                case.wait(entered.is_set, pump=True)
                w.titles['7'] = 'Retain title after native retirement'
                self.assertFalse(w._save_state())
                self.assertTrue(w._state_committer.deferred_save)
            finally:
                release.set()
            case.wait(lambda: bool(w.prep_controller.admission_error) and not w.prep_controller.busy)
        self.assertEqual(read_state(case.repository.path)['settings'][prep_edits.KEY], [case.jobs[1]])
        self.assertIsNotNone(w.prep_controller.job('7'))
        event = QCloseEvent()
        w.closeEvent(event)
        self.assertTrue(event.isAccepted())
        saved = read_state(case.repository.path)
        self.assertEqual(saved['settings'][prep_edits.KEY], [case.jobs[1]])
        self.assertEqual(saved['title_overrides']['7'], 'Retain title after native retirement')
        self.assertEqual(case.native.applied, [case.jobs[0]['operations'][0]['id']])

    def test_quit_joins_active_native_write_and_ack_without_starting_another_operation(self):
        case = self.case
        case.ready_selection()
        w = case.window
        entered, release = threading.Event(), threading.Event()
        apply = case.native.apply

        def held(request):
            entered.set()
            if not release.wait(5):raise RuntimeError('Generated native hold expired')
            return apply(request)

        with mock.patch.object(case.native, 'apply', side_effect=held):
            try:
                case.wait(entered.is_set, pump=True)
                event = QCloseEvent()
                w.closeEvent(event)
                self.assertFalse(event.isAccepted())
                self.assertFalse(w._shutting_down)
                self.assertTrue(w.prep_controller.quit_requested)
            finally:
                release.set()
            case.wait(lambda: getattr(w, '_shutdown_complete', False))
        self.assertEqual(case.native.applied, [case.jobs[0]['operations'][0]['id']])
        self.assertEqual(read_state(case.repository.path)['settings'][prep_edits.KEY], [case.jobs[1]])

    def test_new_grid_gesture_cancels_pending_quit_and_preserves_both_admissions(self):
        case = self.case
        case.ready_selection()
        w = case.window
        entered, release = case.hold_next_commit()
        try:
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            case.wait(entered.is_set)
            event = QCloseEvent()
            w.closeEvent(event)
            self.assertFalse(event.isAccepted())
            self.assertTrue(w.prep_controller.quit_requested)
            self.assertTrue(w._edit_grid('shift', -1, track_id='7'))
            self.assertFalse(w.prep_controller.quit_requested)
            self.assertFalse(w._quit_saves.requested)
        finally:
            release.set()
        case.wait(lambda: not w.prep_controller.admission_pending)
        self.assertFalse(w._shutting_down)
        self.assertFalse(w.prep_controller.admission_error)
        saved = read_state(case.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[0]['grid'], case.jobs[0]['grid'])
        self.assertEqual([operation['value'] for operation in saved[0]['operations']], [1, 1, -1])

    def test_quit_with_lineage_failure_and_blocked_suffix_does_not_hold_grid_or_rewrite_state(self):
        case = self.case
        case.ready_selection()
        w = case.window
        lane = w.prep_controller.state_lane
        before = read_state(case.repository.path)
        error = StateChangedError('Pending prep command has unknown publication lineage')
        with mock.patch.object(case.repository, 'commit_prep_record_update', side_effect=error):
            self.assertTrue(w._edit_grid('shift', 1, track_id='7'))
            with mock.patch.object(lane, 'supports_fast', return_value=False):
                self.assertTrue(w._edit_grid('double', track_id='7'))
            case.wait(lambda: bool(lane.failed) and not lane.active)
        self.assertIs(lane.failed[0][1], error)
        self.assertTrue(lane.blocked_on_failed_capture)
        self.assertEqual(lane.queue[0]['job']['operations'][-1]['operation'], 'double')
        event = QCloseEvent()
        w.closeEvent(event)
        self.assertFalse(event.isAccepted())
        _, buttons = self.quit_prompt()
        self.assertFalse(buttons['Retry'].isEnabled())
        self.assertEqual(len(lane.queue), 1)
        self.assertEqual(len(lane.failed), 1)
        buttons['Quit Without Saving'].click()
        case.wait(lambda: getattr(w, '_shutdown_complete', False))
        self.assertTrue(w._shutdown_complete)
        self.assertEqual(read_state(case.repository.path)['settings'][prep_edits.KEY],
                         before['settings'][prep_edits.KEY])
        self.assertFalse(case.native.attempted)

    def test_quit_waits_for_active_admission_and_saves_it_without_starting_native_write(self):
        case = self.case
        case.ready_selection()
        w = case.window
        entered, release = case.hold_next_commit()
        try:
            self.assertTrue(w._edit_grid('shift', -1, track_id='7'))
            case.wait(entered.is_set)
            event = QCloseEvent()
            w.closeEvent(event)
            self.assertFalse(event.isAccepted())
            self.assertFalse(w._shutting_down)
            self.assertTrue(w.prep_controller.quit_requested)
            release.set()
            case.wait(lambda: getattr(w, '_shutdown_complete', False))
        finally:
            release.set()
        saved = read_state(case.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved[0]['grid'], prep_edits.grid_edit(case.jobs[0]['grid'],
                         'shift', -1, case.jobs[0]['duration'], native=True))
        self.assertEqual(saved[1], case.jobs[1])
        self.assertFalse(case.native.attempted)

    def test_failed_completed_native_ack_can_quit_then_recover_without_reapplying(self):
        case = self.case
        case.ready_selection()
        w = case.window
        native = case.native
        head = case.jobs[0]['operations'][0]['id']
        commit = case.repository.commit_prep_record_update

        def fail_completed(update):
            if native.applied == [head]:
                raise OSError('Generated completed ACK storage failure')
            return commit(update)

        with mock.patch.object(case.repository, 'commit_prep_record_update', side_effect=fail_completed):
            case.wait(lambda: bool(w.prep_controller.admission_error)
                      and not w.prep_controller.busy, pump=True)
            before = read_state(case.repository.path)['settings'][prep_edits.KEY]
            self.assertIsNotNone(before[0]['prepared'])
            receipt = w.tag_controller._write_root(case.library) / 'grid-completed.json'
            self.assertTrue(receipt.exists())
            event = QCloseEvent()
            w.closeEvent(event)
        self.assertTrue(event.isAccepted())
        self.assertEqual(read_state(case.repository.path)['settings'][prep_edits.KEY], before)
        self.assertTrue(receipt.exists())
        self.assertEqual(native.applied, [head])
        case.make_window()
        case.native = native
        case.window.grid_controller._factory = lambda *_: native
        case.finish_selected()
        self.assertEqual(native.applied, [head], 'Cold recovery repeated a committed native edit')
        self.assertEqual(read_state(case.repository.path)['settings'][prep_edits.KEY], [case.jobs[1]])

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

"""Retire only verified source tickets, off the GUI, with joined ownership."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject, QThread
from PySide6.QtWidgets import QApplication

from desktop import native_ack as dispatch
from desktop.tag_controller import TagEditController
from soundbox.native_ack import NativeAck, pending_acks, retire_ack
from soundbox.state_repository import StateRepository


class NativeAckDispatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = root / 'fixture.db'
        source.write_bytes(b'generated')
        stat = source.stat()
        self.ack = NativeAck('tag_assignment', str(source), 'library', 'one', '1'*64,
                              source_file_id=(stat.st_dev, stat.st_ino))
        job = dict(source=str(source), library_id='library', request={'operation_id':'one'})
        self.repo = StateRepository(root / 'state/library.json')
        self.repo.save({'settings': {'pending_tag_assignments': [job]}})
        patch_value = self.repo.prepare_patch({('settings','pending_tag_assignments'): []})
        self.repo.commit_patch(patch_value, native_acks=(self.ack,))
        self.window = QObject()
        self.window.tag_controller = TagEditController(root / 'state', self.window, store_factory=lambda _: None)
        self.addCleanup(self.window.tag_controller.shutdown)
        self.window._state_repository = self.repo
        self.window.lib = SimpleNamespace(source_kind='rekordbox-db', source=source, source_library_id='library')
        self.window._rekordbox_source_verified = True

    def test_joined_startup_and_duplicate_notification_dispatch_only_once(self):
        events = []
        def handler(repository, ticket):
            events.append((ticket, QThread.currentThread() != self.app.thread()))
            retire_ack(repository, ticket, validate=lambda ack, doc: not doc['settings']['pending_tag_assignments'],
                       retire=lambda ack: True)
        with patch.object(dispatch, '_handler', return_value=handler):
            dispatch.schedule_retirement(self.window, startup=True)
            dispatch.schedule_retirement(self.window, startup=True)
            owner = self.window._native_ack_dispatch.owner
            owner.join()
            self.window.tag_controller.owner.join()
            self.assertEqual(owner.pending, 0)
        self.assertEqual(events, [(self.ack, True)])
        self.assertFalse(pending_acks(self.repo))

    def test_inventory_isolates_deep_malformed_ticket_on_worker_stack(self):
        malformed = self.repo.path.parent / '.native-acks' / ('0' * 64 + '.json')
        payload = b'[' * 32767 + b'0' + b']' * 32767
        malformed.write_bytes(payload)
        worker = dispatch._Inventory(dispatch._scope(self.window))
        with self.assertLogs('soundbox.native_ack', level='ERROR'):
            worker.start()
            worker.wait()
        self.assertIsNone(worker.error)
        self.assertEqual(worker.tickets, (self.ack,))
        self.assertEqual(malformed.read_bytes(), payload)

    def test_unverified_other_and_replaced_sources_retain_ticket(self):
        self.window._rekordbox_source_verified = False
        dispatch.schedule_retirement(self.window, (self.ack,))
        self.assertFalse(hasattr(self.window, '_native_ack_dispatch'))
        self.window._rekordbox_source_verified = True
        self.window.lib.source_library_id = 'elsewhere'
        with patch.object(dispatch, '_handler') as handler:
            dispatch.schedule_retirement(self.window, (self.ack,))
            owner = self.window._native_ack_dispatch.owner
            owner.join()
            self.window.lib.source_library_id = 'library'
            source = self.window.lib.source
            source.rename(source.with_suffix('.old'))
            source.write_bytes(b'generated')
            with self.assertLogs(dispatch.LOG, level='ERROR'):
                dispatch.schedule_retirement(self.window, (self.ack,))
                owner.join()
                self.window.tag_controller.owner.join()
            handler.assert_not_called()
        self.assertEqual(pending_acks(self.repo), (self.ack,))

    def test_only_idle_source_lane_can_take_cleanup_turn(self):
        tags = self.window.tag_controller
        token = object()
        self.assertTrue(tags.reserve_state_commit(token))
        calls = []
        def handler(repository, ticket):
            retire_ack(repository, ticket, validate=lambda *_: True, retire=calls.append)
        with patch.object(dispatch, '_handler', return_value=handler):
            dispatch.schedule_retirement(self.window, (self.ack,))
            self.window._native_ack_dispatch.owner.join()
            self.assertFalse(tags.busy)
            self.assertFalse(calls)
            tags.release_state_commit(token)
            self.assertFalse(tags.busy)
            self.app.processEvents()
            self.assertTrue(tags.busy)
            self.assertFalse(tags._run_source_job('metadata', self.fail, self.fail))
            tags.owner.join()
        self.assertFalse(tags.busy)
        self.assertFalse(tags.owner.pending)
        self.assertEqual(calls, [self.ack])

    def test_quit_joins_late_ack_after_normal_admission_closed(self):
        tags = self.window.tag_controller
        tags.admission_paused = True
        self.window._shutting_down = True
        dispatch.schedule_retirement(self.window, (self.ack,))
        tags.shutdown()
        calls = []
        def handler(repository, ticket):
            retire_ack(repository, ticket, validate=lambda *_: True, retire=calls.append)
        with patch.object(dispatch, '_handler', return_value=handler):
            self.window._native_ack_dispatch.finish_shutdown()
        self.assertEqual(calls, [self.ack])
        self.assertFalse(pending_acks(self.repo))

    def test_immediate_shutdown_joins_startup_inventory_before_final_drain(self):
        calls = []
        def handler(repository, ticket):
            retire_ack(repository, ticket, validate=lambda *_: True, retire=calls.append)
        with patch.object(dispatch, '_handler', return_value=handler):
            dispatch.schedule_retirement(self.window, startup=True)
            self.window._shutting_down = True
            self.window.tag_controller.shutdown()
            dispatcher = self.window._native_ack_dispatch
            dispatcher.finish_shutdown()
            self.assertEqual(dispatcher.owner.pending, 0)
        self.assertEqual(calls, [self.ack])
        self.assertFalse(pending_acks(self.repo))

    def test_queued_foreground_save_precedes_cleanup_at_idle(self):
        from desktop.task_owner import DeferredCall
        tags = self.window.tag_controller
        first, foreground = object(), object()
        self.assertTrue(tags.reserve_state_commit(first))
        turns = []
        wake = DeferredCall(lambda: turns.append(tags.reserve_state_commit(foreground)), self.window)
        tags.changed.connect(wake.schedule)
        def handler(repository, ticket):
            retire_ack(repository, ticket, validate=lambda *_: True, retire=turns.append)
        with patch.object(dispatch, '_handler', return_value=handler):
            dispatch.schedule_retirement(self.window, (self.ack,))
            self.window._native_ack_dispatch.owner.join()
            tags.release_state_commit(first)
            self.app.processEvents()
            wake.stop()
            self.assertEqual(turns, [True])
            self.assertFalse(tags.busy)
            self.assertTrue(tags.release_state_commit(foreground))
            self.app.processEvents()
            tags.owner.join()
        self.assertEqual(turns, [True, self.ack])
        self.assertFalse(pending_acks(self.repo))

    def test_first_notification_does_not_suppress_inventory_after_scope_change(self):
        tags = self.window.tag_controller
        token = object()
        self.assertTrue(tags.reserve_state_commit(token))
        events = []
        def handler(repository, ticket):
            retire_ack(repository, ticket, validate=lambda *_: True, retire=events.append)
        with patch.object(dispatch, '_handler', return_value=handler):
            dispatch.schedule_retirement(self.window, (self.ack,))
            worker = self.window._native_ack_dispatch
            self.window.lib.source_library_id = 'other'
            dispatch.schedule_retirement(self.window, startup=True)
            self.window.lib.source_library_id = 'library'
            dispatch.schedule_retirement(self.window, ())
            dispatch.schedule_retirement(self.window, startup=True)
            worker.owner.join()
            self.assertEqual(list(worker.pending), [self.ack])
            self.assertFalse(tags.busy)
            tags.release_state_commit(token)
            worker.pump()
            self.assertTrue(tags.busy)
            dispatch.schedule_retirement(self.window, (self.ack,))
            tags.owner.join()
            self.app.processEvents()
            tags.owner.join()
        self.assertEqual(events, [self.ack])
        self.assertFalse(worker.pending)
        self.assertFalse(worker.retry_at_shutdown)
        self.assertFalse(pending_acks(self.repo))

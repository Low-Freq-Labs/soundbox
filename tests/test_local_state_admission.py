"""Local playlist gestures retain ordered custody across durable worker saves."""
from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame

from desktop.state_commit import StateCommitter
from desktop.tag_controller import TagEditController
from soundbox.state_repository import StateRepository, read_state
from soundbox.state_io import StateChangedError


class LocalPlaylistAdmission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.window = QFrame()
        window = self.window
        window.custom = {'Local': ['a', 'a', 'b'], 'Other': ['c']}
        window.settings = {'quantize': False}
        window.titles = {}
        window.overrides = {}
        window.aliases = {}
        window._state_publication = False
        window._state_maintenance = False
        window._shutting_down = False
        window.lib = SimpleNamespace(source_kind='xml', source=self.root / 'source.xml', source_library_id='')
        window._state_repository = StateRepository(self.root / 'state/library.json')
        window._state_repository.save({'custom': window.custom, 'settings': window.settings})
        window.tag_controller = TagEditController(self.root / 'state', window, store_factory=lambda _: None)
        self.committer = StateCommitter(window)
        self.local = self.committer.local
        self.saved = mock.Mock()
        self.failed = mock.Mock()
        self.addCleanup(self.close)

    def close(self):
        self.committer.owner.drain()
        self.window.tag_controller.owner.drain()
        self.local.timer.stop()
        self.window.deleteLater()
        self.app.processEvents()

    def events_until(self, predicate, seconds=4):
        deadline = time.monotonic() + seconds
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(1)
        self.assertTrue(predicate(), 'Local intention did not reach its expected boundary')

    def submit(self, ids=('b',), **options):
        return self.committer.submit_local_playlist('Local', ids, self.saved, self.failed, **options)

    @contextmanager
    def held_commit(self):
        entered, release = threading.Event(), threading.Event()
        original = self.window._state_repository.commit_patch
        threads = []

        def delayed(patch, **kwargs):
            threads.append(threading.get_ident())
            entered.set()
            if not release.wait(4):
                raise RuntimeError('Disposable local commit fixture timed out')
            return original(patch, **kwargs)

        with mock.patch.object(self.window._state_repository, 'commit_patch', side_effect=delayed):
            try:
                yield entered, release, threads
            finally:
                release.set()
                self.events_until(lambda: not self.local.active)

    def test_admission_does_not_encode_read_or_publish_canonical_state(self):
        repository = self.window._state_repository
        with mock.patch.object(repository, 'prepare_patch', side_effect=AssertionError('GUI encoded state')), \
                mock.patch.object(repository, 'verify_selected_values', side_effect=AssertionError('GUI read state')):
            self.assertTrue(self.submit())
        self.saved.assert_not_called()
        self.failed.assert_not_called()
        self.assertEqual(self.window.custom['Local'], ['a', 'a', 'b'])
        self.assertEqual(self.local.projected_playlist('Local'), ('b',))
        self.assertTrue(self.committer.pending)
        self.events_until(lambda: not self.committer.pending)
        self.saved.assert_called_once_with()

    def test_worker_save_retains_old_visible_membership_until_joined_durability(self):
        with self.held_commit() as (entered, release, threads):
            self.assertTrue(self.submit(('b', 'b')))
            self.app.processEvents()
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.window.custom['Local'], ['a', 'a', 'b'])
            self.assertEqual(read_state(self.window._state_repository.path)['custom']['Local'], ['a', 'a', 'b'])
            self.saved.assert_not_called()
            self.assertNotEqual(threads[0], threading.get_ident())
            self.assertTrue(self.window.tag_controller.state_commit_owned)
            release.set()
        self.assertEqual(self.window.custom['Local'], ['b', 'b'])
        self.assertEqual(read_state(self.window._state_repository.path)['custom']['Local'], ['b', 'b'])
        self.saved.assert_called_once_with()
        self.failed.assert_not_called()

    def test_rapid_same_playlist_requests_compose_and_commit_in_order(self):
        self.assertTrue(self.submit(('a', 'b')))
        projected = self.local.projected_playlist('Local')
        self.assertTrue(self.submit((*projected, 'c')))
        self.assertEqual(self.local.projected_playlist('Local'), ('a', 'b', 'c'))
        self.events_until(lambda: not self.committer.pending)
        self.assertEqual(self.window.custom['Local'], ['a', 'b', 'c'])
        self.assertEqual(read_state(self.window._state_repository.path)['custom']['Local'], ['a', 'b', 'c'])
        self.saved.assert_has_calls([mock.call(), mock.call()])
        self.failed.assert_not_called()

    def test_unrelated_newer_ram_and_canonical_leaves_survive_sparse_save(self):
        self.assertTrue(self.submit())
        self.window.settings['quantize'] = True
        self.assertTrue(self.committer.queue_preferences({'quantize': True}))
        self.window.custom['Other'] = ['c', 'newer-unsaved']
        self.events_until(lambda: not self.committer.pending)
        self.assertEqual(self.window.custom['Other'], ['c', 'newer-unsaved'])
        state = read_state(self.window._state_repository.path)
        self.assertEqual(state['custom']['Other'], ['c'])
        self.assertTrue(state['settings']['quantize'])
        self.assertTrue(self.window.settings['quantize'])

    def test_disk_failure_retains_intention_without_visible_success_and_can_retry(self):
        before = read_state(self.window._state_repository.path)
        with mock.patch.object(self.window._state_repository.area, 'publish', side_effect=OSError('Generated disk full')):
            self.assertTrue(self.submit())
            self.events_until(lambda: self.local.error is not None)
        self.assertEqual(read_state(self.window._state_repository.path), before)
        self.assertEqual(self.window.custom['Local'], ['a', 'a', 'b'])
        self.assertTrue(self.committer.pending)
        self.saved.assert_not_called()
        self.failed.assert_called_once()
        self.assertTrue(self.local.retry())
        self.events_until(lambda: not self.committer.pending)
        self.assertEqual(self.window.custom['Local'], ['b'])
        self.saved.assert_called_once_with()

    def test_changed_canonical_predecessor_refuses_instead_of_overwriting(self):
        self.assertTrue(self.submit())
        repository = self.window._state_repository
        repository.save({'custom': {'Local': ['foreign'], 'Other': ['c']}, 'settings': self.window.settings})
        self.events_until(lambda: self.local.error is not None)
        self.assertEqual(read_state(repository.path)['custom']['Local'], ['foreign'])
        self.assertEqual(self.window.custom['Local'], ['a', 'a', 'b'])
        self.saved.assert_not_called()
        self.assertIsInstance(self.failed.call_args.args[0], StateChangedError)

    def test_postcommit_owner_drift_reconciles_read_only_without_repeating_write(self):
        current = True
        with self.held_commit() as (entered, release, _threads):
            self.assertTrue(self.submit(current=lambda: current))
            self.app.processEvents()
            self.assertTrue(entered.wait(2))
            current = False
            release.set()
        self.assertTrue(self.local.error.durable)
        self.assertEqual(read_state(self.window._state_repository.path)['custom']['Local'], ['b'])
        self.assertEqual(self.window.custom['Local'], ['a', 'a', 'b'])
        self.assertFalse(self.local.discard())
        self.window.settings['quantize'] = True
        self.assertTrue(self.committer.queue_preferences({'quantize': True}))
        self.events_until(lambda: not self.committer.preferences_pending)
        current = True
        with mock.patch.object(self.window._state_repository, 'commit_patch', side_effect=AssertionError('Repeated durable write')):
            self.assertTrue(self.local.retry())
            self.events_until(lambda: not self.committer.pending)
        self.assertEqual(self.window.custom['Local'], ['b'])
        self.assertTrue(read_state(self.window._state_repository.path)['settings']['quantize'])
        self.saved.assert_called_once_with()

    def test_source_change_retains_intention_and_blocks_old_publication(self):
        self.assertTrue(self.submit())
        self.window.lib.source_library_id = 'different-library'
        self.events_until(lambda: self.local.error is not None)
        self.assertTrue(self.local.pending)
        self.assertEqual(self.window.custom['Local'], ['a', 'a', 'b'])
        self.saved.assert_not_called()
        self.assertTrue(self.local.discard())
        self.assertFalse(self.committer.pending)

    def test_shared_source_turn_delays_local_admission_and_resumes_on_idle(self):
        token = object()
        self.assertTrue(self.window.tag_controller.reserve_state_commit(token))
        self.assertTrue(self.submit())
        self.app.processEvents()
        self.assertFalse(self.local.active)
        self.saved.assert_not_called()
        self.window.tag_controller.release_state_commit(token)
        self.events_until(lambda: not self.committer.pending)
        self.saved.assert_called_once_with()

    def test_new_gestures_refuse_during_restore_shutdown_and_closed_owner(self):
        for attribute in ('_state_maintenance', '_shutting_down'):
            setattr(self.window, attribute, True)
            self.assertFalse(self.submit())
            setattr(self.window, attribute, False)
        self.committer.owner.stop()
        self.assertFalse(self.submit())

    def test_failed_request_and_its_dependents_can_be_explicitly_discarded(self):
        self.assertTrue(self.submit())
        self.assertTrue(self.submit(('c',)))
        self.window.custom['Local'] = ['changed']
        self.events_until(lambda: self.local.error is not None)
        self.assertTrue(self.local.discard())
        self.assertEqual(self.window.custom['Local'], ['changed'])
        self.assertFalse(self.committer.pending)

    def test_invalid_member_and_missing_playlist_cannot_enter_lane(self):
        with self.assertRaises(ValueError):
            self.submit(('a', None))
        with self.assertRaises(ValueError):
            self.committer.submit_local_playlist('Missing', (), self.saved, self.failed)
        self.assertFalse(self.local.pending)

    def test_shutdown_flush_joins_multiple_requests_without_closing_shared_owner(self):
        self.assertTrue(self.submit(('a',)))
        self.assertTrue(self.submit(('a', 'c')))
        self.assertTrue(self.local.flush())
        self.assertFalse(self.local.pending)
        self.assertFalse(self.committer.owner.stopping)
        self.assertEqual(read_state(self.window._state_repository.path)['custom']['Local'], ['a', 'c'])
        self.saved.assert_has_calls([mock.call(), mock.call()])

    def test_flush_refuses_failed_intention_and_preserves_exact_retry_custody(self):
        with mock.patch.object(self.window._state_repository.area, 'publish', side_effect=OSError('Generated disk full')):
            self.assertTrue(self.submit())
            self.assertFalse(self.local.flush())
        self.assertTrue(self.local.pending)
        self.assertEqual(self.local.projected_playlist('Local'), ('b',))
        self.assertEqual(self.window.custom['Local'], ['a', 'a', 'b'])

    def test_worker_launch_failure_releases_turn_and_retains_exact_local_retry(self):
        with mock.patch('desktop.state_commit._CommitTask.start', side_effect=OSError('Generated thread launch failure')):
            self.assertTrue(self.submit())
            self.events_until(lambda: self.local.error is not None)
        self.assertFalse(self.window._state_publication)
        self.assertFalse(self.window.tag_controller.state_commit_owned)
        self.assertEqual(self.window.custom['Local'], ['a', 'a', 'b'])
        self.assertTrue(self.committer.pending)
        self.assertTrue(self.local.retry())
        self.events_until(lambda: not self.committer.pending)
        self.assertEqual(self.window.custom['Local'], ['b'])

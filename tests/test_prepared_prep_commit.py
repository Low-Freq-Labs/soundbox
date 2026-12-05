"""Prepared prep commits retain the captured canonical owner and frozen bytes.

Only generated temporary state is used. These checks grant no source authority.
"""
from copy import deepcopy
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QFrame

from desktop.state_commit import StateCommitter
from desktop.tag_controller import TagEditController

from soundbox import prep_edits, prep_grid_admission as admission
from soundbox.state_io import StateChangedError
from soundbox.state_repository import StateRepository, read_state
from soundbox.state_repository import StatePatch
from tests import test_prep_grid_admission as admission_fixtures
from tests.test_grid_edit_intents import prep_job


class PreparedPrepRepositoryCapture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='prepared-prep-state-')))
        self.selected = prep_job('selected')
        self.other = prep_job('untouched')
        self.repository = StateRepository(self.root / 'library.json')
        self.repository.save({'settings': {prep_edits.KEY: [self.selected, self.other],
                                           'theme_accent': 'white'}})
        self.path = ('settings', prep_edits.KEY, 0)

    def files(self):
        return {str(path.relative_to(self.root)): path.read_bytes()
                for path in self.root.rglob('*') if path.is_file()}

    def test_selected_capture_is_detached_and_missing_is_not_an_invented_value(self):
        before = self.files()
        proof, values = self.repository.capture_selected_values(
            (self.path, ('settings', 'not-present')))
        self.assertTrue(self.repository.current_verification(proof))
        self.assertEqual(values, {self.path: self.selected})
        self.assertIsNot(values[self.path], self.selected)
        values[self.path]['grid'][0][2] = 119
        values[self.path]['operations'].clear()
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY],
                         [self.selected, self.other])
        self.assertEqual(self.files(), before)

    def test_capture_rejects_boolean_index_and_overlapping_or_noncontainer_paths(self):
        before = self.files()
        for paths in (((('settings', prep_edits.KEY, False),)),
                      (('settings', prep_edits.KEY), self.path),
                      (('settings', 'theme_accent', 0),)):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                self.repository.capture_selected_values(paths)
        self.assertEqual(self.files(), before)

    def test_base_bound_patch_freezes_intended_rows_and_preserves_other_jobs(self):
        proof, values = self.repository.capture_selected_values((self.path,))
        intended = values[self.path]
        intended['grid'] = [[1, 0, 119], [2, 505, 119]]
        prep_edits.validate([intended])
        expected = deepcopy(intended)
        patch = self.repository.prepare_patch(
            {('settings', prep_edits.KEY): [intended, self.other]}, base=proof)
        intended['grid'][0][2] = 118
        intended['operations'].clear()
        self.repository.commit_patch(patch)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY],
                         [expected, self.other])

    def test_foreign_or_unrelated_new_revision_cannot_renew_a_captured_recipe(self):
        proof, _values = self.repository.capture_selected_values((self.path,))
        other = StateRepository(self.root / 'foreign/library.json')
        other.save({'settings': {prep_edits.KEY: [self.selected, self.other]}})
        with self.assertRaises(StateChangedError):
            other.prepare_patch({('settings', 'theme_accent'): 'red'}, base=proof)
        self.repository.save({'settings': {prep_edits.KEY: [self.selected, self.other],
                                           'theme_accent': 'blue'}})
        before = self.files()
        with self.assertRaises(StateChangedError):
            self.repository.prepare_patch({('settings', 'theme_accent'): 'red'}, base=proof)
        self.assertEqual(self.files(), before)
        self.assertEqual(read_state(self.repository.path)['settings']['theme_accent'], 'blue')

    def test_save_between_preparation_and_commit_does_not_rebase_the_grid_patch(self):
        proof, _values = self.repository.capture_selected_values((self.path,))
        changed = deepcopy(self.selected)
        changed['grid'] = [[1, 0, 119], [2, 505, 119]]
        patch = self.repository.prepare_patch(
            {('settings', prep_edits.KEY): [changed, self.other]}, base=proof)
        self.repository.save({'settings': {prep_edits.KEY: [self.selected, self.other],
                                           'theme_accent': 'blue'}})
        before = self.files()
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)
        self.assertEqual(self.files(), before)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY],
                         [self.selected, self.other])


class PreparedPrepStateWorker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.case = admission_fixtures.PrepGridAdmission('runTest')
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.window = QFrame()
        w = self.window
        w.settings = {prep_edits.KEY: self.case.owned.queue, 'theme_accent': 'white'}
        w.titles = {}
        w.overrides = {}
        w.aliases = {}
        w.removals = {}
        w._state_publication = False
        w._state_maintenance = False
        w._shutting_down = False
        w._state_repository = self.case.repository
        w._prep_owned_queue = self.case.owned
        # This state-worker host has no selected deck. Accepted job durability
        # is independent of an optional selected-view installation.
        w.prep_controller = SimpleNamespace(current_grid_owner=lambda _tid: None)
        w.tag_controller = TagEditController(self.case.root, w, store_factory=lambda _: None)
        self.committer = StateCommitter(w)
        self.successes = []
        self.failures = []
        self.addCleanup(self.close)

    def close(self):
        self.committer.owner.drain()
        self.window.tag_controller.owner.drain()
        self.window.deleteLater()
        self.app.processEvents()

    def wait(self):
        deadline = time.monotonic() + 6
        while self.committer.pending and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.001)
        self.assertFalse(self.committer.pending)

    def submit(self, request, *, current=lambda: True):
        accepted = self.committer.submit_prep_grid(request, self.successes.append,
            self.failures.append, current=current)
        self.assertTrue(accepted)

    def test_worker_prepares_with_captured_base_and_gui_publishes_without_patch_decode(self):
        main = threading.get_ident()
        repository = self.case.repository
        original_capture = repository.capture_selected_values
        original_prepare = repository.prepare_prep_record_update
        original_edits = StatePatch.edits
        proofs = []
        threads = []

        def capture(paths):
            self.assertNotEqual(threading.get_ident(), main)
            proof, values = original_capture(paths)
            proofs.append(proof)
            return proof, values

        def prepare(values, *, changed_id, base):
            threads.append(threading.get_ident())
            self.assertNotEqual(threads[-1], main)
            self.assertTrue(proofs)
            self.assertEqual(base, proofs[-1])
            self.assertEqual(changed_id, request.job_owner.job_id)
            return original_prepare(values, changed_id=changed_id, base=base)

        def edits(patch):
            self.assertNotEqual(threading.get_ident(), main, 'GUI decoded a prepared full prep patch')
            return original_edits(patch)

        request = self.case.shift()
        with mock.patch.object(repository, 'capture_selected_values', side_effect=capture), \
                mock.patch.object(repository, 'prepare_prep_record_update', side_effect=prepare), \
                mock.patch.object(StatePatch, 'edits', edits):
            self.submit(request)
            self.assertTrue(self.window._state_publication)
            self.assertTrue(self.window.tag_controller.state_commit_owned)
            self.wait()
        self.assertFalse(self.failures)
        self.assertEqual(len(self.successes), 1)
        self.assertTrue(threads)
        self.assertIs(self.window.settings[prep_edits.KEY], self.window._prep_owned_queue.queue)
        self.assertEqual(self.window.settings[prep_edits.KEY], self.case.canonical())
        self.assertEqual(self.case.canonical()[0]['operations'][-1]['id'], request.operation_id)
        self.assertEqual(self.window.settings['theme_accent'], 'white')

    def test_storage_failure_retains_original_request_for_one_exact_retry(self):
        request = self.case.shift()
        with mock.patch.object(self.case.repository, 'commit_prep_record_update', side_effect=OSError('Generated disk full')):
            self.submit(request)
            self.wait()
        self.assertFalse(self.successes)
        self.assertEqual(len(self.failures), 1)
        self.assertFalse(getattr(self.failures[0], 'durable', False))
        self.assertEqual(self.case.canonical(), self.case.jobs)
        self.assertIs(self.window._prep_owned_queue, self.case.owned)
        self.submit(request)
        self.wait()
        self.assertEqual(len(self.successes), 1)
        self.assertEqual([op['id'] for op in self.case.canonical()[0]['operations']],
                         [self.case.jobs[0]['operations'][0]['id'], request.operation_id])

    def test_successful_commit_with_lost_publication_is_durable_attention_not_replay(self):
        request = self.case.shift()
        current = [True]
        original = self.case.repository.commit_prep_record_update

        def commit(patch, **kwargs):
            result = original(patch, **kwargs)
            current[0] = False
            return result

        with mock.patch.object(self.case.repository, 'commit_prep_record_update', side_effect=commit):
            self.submit(request, current=lambda: current[0])
            self.wait()
        self.assertFalse(self.successes)
        self.assertEqual(len(self.failures), 1)
        self.assertTrue(self.failures[0].durable)
        self.assertIsNotNone(self.failures[0].commit)
        durable = self.case.canonical()
        self.assertEqual(durable[0]['operations'][-1]['id'], request.operation_id)
        self.assertEqual(self.window.settings[prep_edits.KEY], self.case.jobs)
        self.submit(request)
        self.wait()
        self.assertEqual(self.case.canonical(), durable)
        self.assertFalse(self.successes)
        self.assertEqual(len(self.failures), 2)

    def test_newer_observed_gui_job_survives_late_durable_publication_failure(self):
        request = self.case.shift()
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        original = admission.bind_publication

        def bind(prepared, current_owner=None):
            ack = original(prepared, current_owner)
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated held publication timed out')
            return ack

        with mock.patch.object(admission, 'bind_publication', side_effect=bind):
            self.submit(request)
            deadline = time.monotonic() + 5
            while not entered.is_set() and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.001)
            self.assertTrue(entered.is_set())
            self.window.settings[prep_edits.KEY][1]['error'] = 'New GUI-owned attention'
            self.window.settings['theme_accent'] = 'red'
            release.set()
            self.wait()
        self.assertFalse(self.successes)
        self.assertEqual(len(self.failures), 1)
        self.assertTrue(self.failures[0].durable)
        self.assertEqual(self.window.settings[prep_edits.KEY][1]['error'], 'New GUI-owned attention')
        self.assertEqual(self.window.settings['theme_accent'], 'red')
        self.assertEqual(self.case.canonical()[0]['operations'][-1]['id'], request.operation_id)
        self.assertEqual(self.case.canonical()[1], self.case.jobs[1])

    def test_postcommit_consumer_failure_retains_durable_attention_and_releases_lane(self):
        def consumer(_ack):
            raise OSError('Generated selected-view publication failed')

        self.assertTrue(self.committer.submit_prep_grid(self.case.shift(), consumer,
            self.failures.append, current=lambda: True))
        self.wait()
        self.assertEqual(len(self.failures), 1)
        self.assertTrue(self.failures[0].durable)
        self.assertIsNotNone(self.failures[0].commit)
        self.assertFalse(self.window._state_publication)
        self.assertFalse(self.window.tag_controller.state_commit_owned)


if __name__ == '__main__':
    unittest.main()

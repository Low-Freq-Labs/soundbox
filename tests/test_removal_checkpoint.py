"""Approved removal checkpoints use real disposable canonical/cache workers."""
from copy import deepcopy
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from threading import Event, get_ident, local
import tempfile
import time
import unittest
from unittest import mock
from uuid import uuid4

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame

from desktop.removal import KEY, REVIEW
from desktop.removal_checkpoint import RemovalConfirmationCheckpoint
from desktop.state_commit import StateCommitter
from desktop.tag_controller import TagEditController
from desktop.task_owner import TaskOwner
from soundbox import graveyard, source_truth
from soundbox.rekordbox_removal_store import confirmation
from soundbox.cache_process import CacheProcess
from soundbox.library import Library, Track
from soundbox.state_repository import StateRepository, read_state


class CheckpointFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        w = self.window = QFrame()
        tracks = {name: Track(name, name, 'Artist', (self.root / (name + '.wav')).as_uri(),
                    source_native_id=str(index), source_uuid=f'00000000-0000-4000-8000-{index:012d}')
                  for index, name in enumerate(('chosen', 'other'), 1)}
        w.lib = Library(tracks, [], self.root / 'disabled-source.db',
                        source_kind='rekordbox-db', source_library_id='fixture')
        self.review = dict(id=str(uuid4()), source=str(w.lib.source), library_id='fixture',
                           ids=['chosen'], error='')
        self.other_review = {**self.review, 'id': str(uuid4()), 'ids': ['other']}
        self.intent = dict(folder=str(self.root / 'prepared'), sha256='a' * 64,
            selection_sha256='b' * 64, source=str(w.lib.source), library_id='fixture', ids=['chosen'], error='')
        document = dict(settings={REVIEW: [self.review, self.other_review], 'window_rect': [0, 0, 1240, 800]},
            title_overrides={}, artist_overrides={}, artist_aliases={}, custom={}, imported={},
            playlist_removals={}, playlist_additions={}, hidden_tracks={'chosen': '2026-12-07'})
        document = source_truth.stage_scope(document, w.lib, previous=w.lib)
        w.settings = deepcopy(document['settings'])
        w.titles = {}; w.overrides = {}; w.aliases = {}; w.imported = {}
        w.hidden_dates = dict(document['hidden_tracks']); w.hidden = set(w.hidden_dates)
        w._state_repository = StateRepository(self.root / 'library.json')
        w._state_repository.save(document)
        w._state_publication = False; w._state_maintenance = False; w._shutting_down = False
        w._libcache_worker = None; w._oneshots = []; w._cache_tasks = TaskOwner(w)
        w.tag_controller = TagEditController(self.root, w, store_factory=lambda _lib: None)
        w.tag_controller.lib = w.lib; w.tag_controller.verified = True
        w._state_committer = StateCommitter(w)
        w._cache_process = CacheProcess(self.root)
        w._cache_process.start()
        self.checkpoint = RemovalConfirmationCheckpoint(w)
        self.source_token = object()
        w.tag_controller.reserve_source_ack(self.source_token)
        self.committed = mock.Mock(); self.failed = mock.Mock()
        self.addCleanup(self.close)

    def close(self):
        self.checkpoint.stop()
        self.checkpoint.tasks.drain()
        self.window._state_committer.owner.drain()
        self.window._cache_tasks.drain()
        self.window.tag_controller.owner.drain()
        self.window._cache_process.close()
        self.window.deleteLater()
        self.app.processEvents()

    def wait(self, predicate):
        deadline = time.monotonic() + 8
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(5)
        self.assertTrue(predicate(), self.checkpoint.error)

    def submit(self, *, current=lambda: True):
        return self.checkpoint.submit(self.window.lib, self.review, self.intent,
                                      self.committed, self.failed, current=current)


class RemovalCheckpoints(CheckpointFixture):
    def test_confirmation_is_worker_only_atomic_and_durable_before_gui_callback(self):
        w = self.window; original = w._state_repository.prepare_patch; threads = []
        def prepare(*args, **kwargs):
            threads.append(get_ident())
            return original(*args, **kwargs)
        def committed():
            saved = read_state(w._state_repository.path)['settings']
            self.assertEqual(saved[KEY], self.intent)
            self.assertEqual(saved[REVIEW], [self.other_review])
            self.committed()
        with mock.patch.object(w._state_repository, 'prepare_patch', side_effect=prepare):
            self.assertTrue(self.checkpoint.submit(w.lib, self.review, self.intent,
                                                  committed, self.failed, current=lambda: True))
            self.assertNotIn(KEY, w.settings)
            self.wait(lambda: not self.checkpoint.pending)
        self.committed.assert_called_once_with(); self.failed.assert_not_called()
        self.assertEqual(w.settings[KEY], self.intent)
        self.assertEqual(w.settings[REVIEW], [self.other_review])
        self.assertTrue(threads); self.assertTrue(all(thread != get_ident() for thread in threads))
        self.assertEqual(w.tag_controller._source_ack_tokens, {self.source_token})
        self.assertFalse(w._oneshots)

    def test_preparation_rebases_only_curation_after_another_canonical_commit(self):
        from desktop.removal_checkpoint import prepare_cache_patch
        entered, release = Event(), Event(); self.addCleanup(release.set)
        first = []
        def hold(*args, **kwargs):
            if not first:
                first.append(True); entered.set()
                if not release.wait(6):raise RuntimeError('Generated preparation hold expired')
            return prepare_cache_patch(*args, **kwargs)
        w = self.window; other_saved = mock.Mock(); other_failed = mock.Mock()
        with mock.patch('desktop.removal_checkpoint.prepare_cache_patch', side_effect=hold):
            self.assertTrue(self.submit()); self.wait(entered.is_set)
            self.assertTrue(w._state_committer.submit({('title_overrides', 'other'): 'Durable other'}, (),
                                                     other_saved, other_failed))
            self.wait(lambda: not w._state_committer.pending)
            w.settings['newer_RAM_preference'] = 'Keep this'
            w.titles['draft'] = 'Keep RAM draft'
            release.set(); self.wait(lambda: not self.checkpoint.pending)
        other_saved.assert_called_once_with(); other_failed.assert_not_called()
        self.committed.assert_called_once_with(); self.failed.assert_not_called()
        saved = read_state(w._state_repository.path)
        self.assertEqual(saved['title_overrides']['other'], 'Durable other')
        self.assertEqual(w.titles['draft'], 'Keep RAM draft')
        self.assertEqual(w.settings['newer_RAM_preference'], 'Keep this')
        self.assertEqual(saved['settings'][REVIEW], [self.other_review])

    def test_an_unrelated_existing_confirmation_is_never_replaced(self):
        repository = self.window._state_repository
        foreign = {**self.intent, 'sha256': 'c' * 64}
        repository.commit_patch(repository.prepare_patch({('settings', KEY): foreign}))
        before = read_state(repository.path)
        self.assertTrue(self.submit()); self.wait(lambda: not self.checkpoint.pending)
        self.committed.assert_not_called(); self.failed.assert_called_once()
        self.assertEqual(read_state(repository.path), before)
        self.assertNotIn(KEY, self.window.settings)

    def test_changed_or_missing_exact_approved_review_refuses_without_publication(self):
        repository = self.window._state_repository
        repository.commit_patch(repository.prepare_patch({('settings', REVIEW): [self.other_review]}))
        before = read_state(repository.path)
        self.assertTrue(self.submit()); self.wait(lambda: not self.checkpoint.pending)
        self.committed.assert_not_called(); self.failed.assert_called_once()
        self.assertEqual(read_state(repository.path), before)

    def test_generation_change_while_preparing_never_renews_approval(self):
        from desktop.removal_checkpoint import prepare_cache_patch
        entered, release = Event(), Event(); self.addCleanup(release.set)
        def hold(*args, **kwargs):
            entered.set()
            if not release.wait(6):raise RuntimeError('Generated preparation hold expired')
            return prepare_cache_patch(*args, **kwargs)
        w = self.window; before = read_state(w._state_repository.path)
        with mock.patch('desktop.removal_checkpoint.prepare_cache_patch', side_effect=hold):
            self.assertTrue(self.submit()); self.wait(entered.is_set)
            w._state_repository.generation += 1
            release.set(); self.wait(lambda: not self.checkpoint.pending)
        self.committed.assert_not_called(); self.failed.assert_called_once()
        self.assertEqual(read_state(w._state_repository.path), before)
        self.assertEqual(w.tag_controller._source_ack_tokens, {self.source_token})

    def test_durable_gui_failure_retries_exact_confirmation_without_reapproving_or_dropping_other_review(self):
        w = self.window
        with mock.patch('desktop.state_commit._prepare_gui_publication', side_effect=ValueError('Generated delivery fault')):
            self.assertTrue(self.submit()); self.wait(lambda: not self.checkpoint.pending)
        self.assertTrue(self.failed.call_args.args[0].durable)
        self.assertEqual(read_state(w._state_repository.path)['settings'][KEY], self.intent)
        self.assertNotIn(KEY, w.settings)
        self.failed.reset_mock()
        self.assertTrue(self.submit()); self.wait(lambda: not self.checkpoint.pending)
        self.committed.assert_called_once_with(); self.failed.assert_not_called()
        self.assertEqual(w.settings[REVIEW], [self.other_review])
        self.assertEqual(w.settings[KEY], self.intent)

    def test_source_or_caller_approval_change_refuses_the_captured_turn(self):
        self.assertTrue(self.submit())
        self.window.lib = replace(self.window.lib, source_library_id='foreign')
        self.wait(lambda: not self.checkpoint.pending)
        self.committed.assert_not_called(); self.failed.assert_called_once()
        self.assertNotIn(KEY, read_state(self.window._state_repository.path)['settings'])


class RemovalAcknowledgements(CheckpointFixture):
    @contextmanager
    def hold_selected_ack_capture(self):
        """Pause the real selected read immediately before its second fence."""
        from soundbox import state_records
        repository = self.window._state_repository
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        scope = local()
        held, retries = [], []
        capture = repository.capture_selected_values
        validate = state_records.validate_epochs
        retry = self.checkpoint._retry
        def selected(paths):
            paths = tuple(paths)
            scope.ack_capture = ('settings', KEY) in paths
            try:
                return capture(paths)
            finally:
                scope.ack_capture = False
        def validated(*args, **options):
            result = validate(*args, **options)
            if getattr(scope, 'ack_capture', False) and not held:
                held.append(get_ident())
                entered.set()
                if not release.wait(6):
                    raise RuntimeError('Generated selected ACK capture hold expired')
            return result
        def retried(error, request, revision):
            accepted = retry(error, request, revision)
            retries.append((error, accepted))
            return accepted
        with mock.patch.object(repository, 'capture_selected_values', side_effect=selected), \
                mock.patch.object(state_records, 'validate_epochs', side_effect=validated), \
                mock.patch.object(self.checkpoint, '_retry', side_effect=retried), \
                mock.patch.object(repository, 'load', side_effect=AssertionError('No blind canonical renewal')):
            yield entered, release, held, retries

    def test_selected_ack_capture_retries_known_local_publication_before_one_exact_receipt(self):
        from soundbox.state_io import StateChangedError
        self.seed_confirmed()
        w = self.window
        repository = w._state_repository
        other_saved, other_failed = mock.Mock(), mock.Mock()
        with self.hold_selected_ack_capture() as (entered, release, threads, retries):
            self.assertTrue(self.submit_ack())
            self.wait(entered.is_set)
            revision = repository.capture_save_revision()
            self.assertTrue(w._state_committer.submit(
                {('title_overrides', 'other'): 'Durable during ACK capture'}, (), other_saved, other_failed))
            self.wait(lambda: other_saved.called)
            self.assertNotEqual(repository.capture_save_revision(), revision)
            self.assertIn(KEY, read_state(repository.path)['settings'])
            self.committed.assert_not_called()
            release.set()
            self.wait(lambda: not self.checkpoint.pending)
        self.assertEqual(len(threads), 1)
        self.assertNotEqual(threads[0], get_ident())
        self.assertEqual(len(retries), 1)
        self.assertIsInstance(retries[0][0], StateChangedError)
        self.assertTrue(retries[0][1])
        self.committed.assert_called_once_with()
        self.failed.assert_not_called()
        other_saved.assert_called_once_with()
        other_failed.assert_not_called()
        saved = read_state(repository.path)
        self.assertEqual(saved['title_overrides']['other'], 'Durable during ACK capture')
        self.assertNotIn(KEY, saved['settings'])
        receipts = list(saved['settings'][graveyard.DISPOSAL_KEY].values())
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]['operation_id'], self.result['operation_id'])
        self.assertEqual(receipts[0]['plan_sha256'], self.intent['sha256'])
        self.assertEqual(saved['settings'][REVIEW], [self.other_review])
        self.assertEqual(w.tag_controller._source_ack_tokens, {self.source_token})
        self.assertFalse((Path(self.intent['folder']) / 'plan.json').exists())

    def test_selected_ack_capture_does_not_adopt_changed_source_after_local_publication(self):
        self._selected_ack_capture_owner_change('source')

    def test_selected_ack_capture_does_not_adopt_changed_area_after_local_publication(self):
        self._selected_ack_capture_owner_change('area')

    def _selected_ack_capture_owner_change(self, changed):
        self.seed_confirmed()
        w = self.window
        repository = w._state_repository
        saved_other, failed_other = mock.Mock(), mock.Mock()
        with self.hold_selected_ack_capture() as (entered, release, _threads, retries):
            self.assertTrue(self.submit_ack())
            self.wait(entered.is_set)
            self.assertTrue(w._state_committer.submit(
                {('title_overrides', 'other'): 'Preserved unrelated value'}, (), saved_other, failed_other))
            self.wait(lambda: saved_other.called)
            durable = read_state(repository.path)
            if changed == 'source':
                w.lib = replace(w.lib, source_library_id='another-source')
            else:
                repository.area.generation += 1
            release.set()
            self.wait(lambda: not self.checkpoint.pending)
        self.assertEqual([accepted for _error, accepted in retries], [False])
        self.committed.assert_not_called()
        self.failed.assert_called_once()
        saved_other.assert_called_once_with()
        failed_other.assert_not_called()
        self.assertEqual(read_state(repository.path), durable)
        self.assertIn(KEY, durable['settings'])
        self.assertEqual(w.tag_controller._source_ack_tokens, {self.source_token})

    def seed_confirmed(self):
        w = self.window
        track = w.lib.tracks_by_id['chosen']
        plan = dict(operation_id=str(uuid4()), selections=[dict(id='chosen', native_id='1',
            uuid=track.source_uuid, path=str(track.path), native_path=str(track.path), title='Chosen')],
            targets=[dict(id='1', uuid=track.source_uuid, path=str(track.path))],
            audio=[dict(path=str(track.path), size=1, sha256='d' * 64)])
        raw = json.dumps(plan, indent=2).encode()
        self.intent = {**self.intent, 'sha256': hashlib.sha256(raw).hexdigest(),
                       'selection_sha256': confirmation(plan)}
        changes = {('settings', KEY): self.intent, ('settings', REVIEW): [self.other_review]}
        w._state_repository.commit_patch(w._state_repository.prepare_patch(changes))
        w.settings[KEY] = deepcopy(self.intent)
        w.settings[REVIEW] = [deepcopy(self.other_review)]
        self.result = dict(approved_delete=True, prepared_plan=plan, prepared_plan_raw=raw,
            outcome='committed', operation_id=plan['operation_id'], plan_sha256=self.intent['sha256'],
            trash={str(track.path): str(self.root / 'synthetic-trash/chosen.wav')},
            library=replace(w.lib, tracks_by_id={'other': w.lib.tracks_by_id['other']}))

    def submit_ack(self):
        return self.checkpoint.submit_ack(self.intent, self.result, self.committed,
                                           self.failed, current=lambda: True)

    def test_native_ack_retires_only_exact_key_and_publishes_scoped_receipt_after_durability(self):
        self.seed_confirmed(); w = self.window
        self.assertTrue(self.submit_ack())
        self.assertIn(KEY, w.settings)
        self.wait(lambda: not self.checkpoint.pending)
        self.committed.assert_called_once_with(); self.failed.assert_not_called()
        saved = read_state(w._state_repository.path)
        self.assertNotIn(KEY, saved['settings']); self.assertNotIn(KEY, w.settings)
        receipts = list(saved['settings'][graveyard.DISPOSAL_KEY].values())
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]['operation_id'], self.result['operation_id'])
        self.assertEqual(receipts[0]['plan_sha256'], self.intent['sha256'])
        self.assertEqual(saved['settings'][REVIEW], [self.other_review])
        self.assertIn('chosen', w.hidden)
        self.assertEqual(w.tag_controller._source_ack_tokens, {self.source_token})

    def test_held_ack_preserves_newer_ram_and_analysis_jobs_without_claiming_them_durable(self):
        self.seed_confirmed(); w = self.window
        selected = dict(id='selected', source=str(w.lib.source), library_id='fixture', track_id='chosen')
        other = {**selected, 'id': 'other', 'track_id': 'other'}
        queue = [selected, other]
        w._state_repository.commit_patch(w._state_repository.prepare_patch({('settings', 'analysis_jobs'): queue}))
        w.settings['analysis_jobs'] = deepcopy(queue)
        entered, release = Event(), Event(); self.addCleanup(release.set)
        original = w._state_repository.commit_patch
        def held(*args, **kwargs):
            entered.set()
            if not release.wait(6):raise RuntimeError('Generated ACK hold expired')
            return original(*args, **kwargs)
        newer = {**other, 'id': 'newer-RAM'}
        with mock.patch.object(w._state_repository, 'commit_patch', side_effect=held):
            self.assertTrue(self.submit_ack()); self.wait(entered.is_set)
            w.settings['analysis_jobs'].append(newer)
            w.settings['newer_editor_feedback'] = {'other': 'Pending'}
            w.titles['other'] = 'Newer title draft'
            self.assertIn(KEY, read_state(w._state_repository.path)['settings'])
            self.committed.assert_not_called()
            release.set(); self.wait(lambda: not self.checkpoint.pending)
        self.failed.assert_not_called(); self.committed.assert_called_once_with()
        saved = read_state(w._state_repository.path)
        self.assertEqual(saved['settings']['analysis_jobs'], [other])
        self.assertEqual(w.settings['analysis_jobs'], [other, newer])
        self.assertNotIn('newer_editor_feedback', saved['settings'])
        self.assertEqual(w.settings['newer_editor_feedback'], {'other': 'Pending'})
        self.assertEqual(w.titles['other'], 'Newer title draft')

    def test_gui_failure_after_ack_retries_same_receipt_without_source_or_plan_io(self):
        self.seed_confirmed(); w = self.window
        with mock.patch('desktop.state_commit._prepare_gui_publication', side_effect=ValueError('Generated ACK GUI fault')):
            self.assertTrue(self.submit_ack()); self.wait(lambda: not self.checkpoint.pending)
        self.assertTrue(self.failed.call_args.args[0].durable)
        self.assertNotIn(KEY, read_state(w._state_repository.path)['settings'])
        self.assertIn(KEY, w.settings)
        self.failed.reset_mock()
        # The native plan path never existed. Retrying can use only its exact
        # frozen worker bytes and the private canonical/cache files.
        self.assertFalse((Path(self.intent['folder']) / 'plan.json').exists())
        self.assertTrue(self.submit_ack()); self.wait(lambda: not self.checkpoint.pending)
        self.committed.assert_called_once_with(); self.failed.assert_not_called()
        self.assertEqual(len(read_state(w._state_repository.path)['settings'][graveyard.DISPOSAL_KEY]), 1)

    def test_changed_frozen_plan_bytes_refuse_ack_without_retiring_key(self):
        self.seed_confirmed()
        self.result['prepared_plan_raw'] += b' '
        before = read_state(self.window._state_repository.path)
        self.assertTrue(self.submit_ack()); self.wait(lambda: not self.checkpoint.pending)
        self.committed.assert_not_called(); self.failed.assert_called_once()
        self.assertEqual(read_state(self.window._state_repository.path), before)

    def test_all_stale_dismissal_saves_only_fresh_absence_receipt_and_own_review(self):
        w = self.window
        result = dict(approved_delete=True, library=replace(w.lib, tracks_by_id={'other': w.lib.tracks_by_id['other']}),
            dismiss=[dict(id='chosen', native_id='1', native_absent=True,
                          proof=dict(kind='native-absent-snapshot', database_sha256='c' * 64))])
        self.assertTrue(self.checkpoint.submit_dismissal(self.review, result,
            self.committed, self.failed, current=lambda: True))
        self.wait(lambda: not self.checkpoint.pending)
        self.failed.assert_not_called(); self.committed.assert_called_once_with()
        saved = read_state(w._state_repository.path)['settings']
        self.assertEqual(saved[REVIEW], [self.other_review]); self.assertNotIn(KEY, saved)
        self.assertEqual(next(iter(saved[graveyard.DISPOSAL_KEY].values()))['kind'], 'unresolved-entry-dismissal')

    def test_issued_readback_publication_is_bound_to_this_callback_and_exact_owners(self):
        self.seed_confirmed(); w = self.window; tokens = []
        self.assertIsNone(self.checkpoint.publication_for(self.result['library']))
        def committed():
            library = self.result['library']
            token = self.checkpoint.publication_for(library)
            self.assertIsNotNone(token)
            tokens.append(token)
            self.assertTrue(self.checkpoint.publication_current(token, library))
            self.assertFalse(self.checkpoint.publication_current(object(), library))
            self.assertIsNone(self.checkpoint.publication_for(replace(library)))
            owner = w.settings[source_truth.CURATION]
            w.settings[source_truth.CURATION] = deepcopy(owner)
            self.assertFalse(self.checkpoint.publication_current(token, library))
            w.settings[source_truth.CURATION] = owner
            self.assertTrue(self.checkpoint.publication_current(token, library))
            self.committed()
            return True
        self.assertTrue(self.checkpoint.submit_ack(self.intent, self.result,
            committed, self.failed, current=lambda: True))
        self.wait(lambda: not self.checkpoint.pending)
        self.failed.assert_not_called(); self.committed.assert_called_once_with()
        self.assertIsNone(self.checkpoint.publication_for(self.result['library']))
        self.assertFalse(self.checkpoint.publication_current(tokens[0], self.result['library']))

    def test_false_library_publication_keeps_durable_attention_and_expires_its_proof(self):
        self.seed_confirmed(); tokens = []
        def declined():
            tokens.append(self.checkpoint.publication_for(self.result['library']))
            return False
        self.assertTrue(self.checkpoint.submit_ack(self.intent, self.result,
            declined, self.failed, current=lambda: True))
        self.wait(lambda: not self.checkpoint.pending)
        self.assertTrue(self.checkpoint.error)
        self.assertNotIn(KEY, read_state(self.window._state_repository.path)['settings'])
        self.failed.assert_not_called()
        self.assertFalse(self.checkpoint.publication_current(tokens[0], self.result['library']))
        self.assertTrue(self.submit_ack()); self.wait(lambda: not self.checkpoint.pending)
        self.failed.assert_not_called(); self.committed.assert_called_once_with()
        self.assertFalse(self.checkpoint.error)

    def test_uncertain_published_ack_is_recognized_without_blessing_stale_private_state(self):
        self.seed_confirmed(); repository = self.window._state_repository
        with mock.patch.object(repository, '_published_identity', side_effect=OSError('Generated post-publication refusal')), \
                mock.patch.object(repository, 'load', side_effect=AssertionError('Never renew uncertain ownership')):
            self.assertTrue(self.submit_ack()); self.wait(lambda: not self.checkpoint.pending)
        self.committed.assert_not_called(); self.failed.assert_called_once()
        self.assertTrue(self.failed.call_args.args[0].durable)
        durable = read_state(repository.path)
        self.assertNotIn(KEY, durable['settings'])
        self.assertEqual(len(durable['settings'][graveyard.DISPOSAL_KEY]), 1)
        self.failed.reset_mock()
        with mock.patch.object(repository, 'load', side_effect=AssertionError('No blind reload on retry')):
            self.assertTrue(self.submit_ack()); self.wait(lambda: not self.checkpoint.pending)
        self.committed.assert_not_called(); self.failed.assert_called_once()
        self.assertTrue(self.failed.call_args.args[0].durable)
        self.assertEqual(read_state(repository.path), durable)
        self.assertEqual(self.window.tag_controller._source_ack_tokens, {self.source_token})

    def test_legacy_hidden_list_normalizes_without_losing_newer_ram_hidden_dates(self):
        self.seed_confirmed(); w = self.window
        w._state_repository.commit_patch(w._state_repository.prepare_patch({('hidden_tracks',): ['chosen']}))
        w.hidden_dates['newer-RAM'] = '2026-12-08'
        w.hidden.add('newer-RAM')
        self.assertTrue(self.submit_ack()); self.wait(lambda: not self.checkpoint.pending)
        self.failed.assert_not_called(); self.committed.assert_called_once_with()
        self.assertEqual(read_state(w._state_repository.path)['hidden_tracks'], {'chosen': ''})
        self.assertEqual(w.hidden_dates['newer-RAM'], '2026-12-08')
        self.assertIn('newer-RAM', w.hidden)

    def test_selected_ram_analysis_jobs_retire_even_when_canonical_queue_was_absent(self):
        self.seed_confirmed(); w = self.window
        for key, field in (('analysis_jobs', 'track_id'), ('native_analysis_jobs', 'local_id')):
            selected = dict(source=str(w.lib.source), library_id='fixture', **{field: 'chosen'})
            other = {**selected, field: 'other'}
            foreign = {**selected, 'library_id': 'foreign'}
            w.settings[key] = [selected, other, foreign]
        self.assertTrue(self.submit_ack()); self.wait(lambda: not self.checkpoint.pending)
        self.failed.assert_not_called(); self.committed.assert_called_once_with()
        canonical = read_state(w._state_repository.path)['settings']
        for key, field in (('analysis_jobs', 'track_id'), ('native_analysis_jobs', 'local_id')):
            self.assertNotIn(key, canonical)
            self.assertEqual([(row['library_id'], row[field]) for row in w.settings[key]],
                             [('fixture', 'other'), ('foreign', 'chosen')])

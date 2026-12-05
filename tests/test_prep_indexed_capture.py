"""Indexed prep inputs retain exact repository, immutable recipe and ACK custody."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock
from uuid import uuid4

from soundbox import grid_edit_intents, prep_edits, prep_grid_admission as admission, state_records
from soundbox.mutation_domain import FrozenDict, FrozenList, ObservedDict, observe
from soundbox.state_io import StateChangedError, atomic_bytes
from soundbox.state_repository import StateRepository, SelectedValuesMismatch, StatePatch, read_state
from tests.test_grid_edit_intents import prep_job


KEY = ('settings', prep_edits.KEY)


class _IndexedFixture:
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='prep-indexed-input-')))
        self.repository = StateRepository(self.root / 'library.json')
        self.source_session, self.selected_load = object(), object()
        self.seed(3)

    def seed(self, count):
        self.jobs = [prep_job('selected'), *(prep_job('other-' + str(i)) for i in range(count - 1))]
        self.repository.save({'settings': {prep_edits.KEY: self.jobs, 'theme_accent': '#1234ab'}})
        private = self.repository.load()['settings'][prep_edits.KEY]
        self.owned = admission.prepare_owned_queue(private, self.repository)
        self.capture = admission.capture_queue(self.owned)
        self.owner = self.owner_for(self.jobs[0])
        self.selection = admission.capture_selection(self.capture, self.owner)

    def owner_for(self, job):
        return grid_edit_intents.GridOwner(self.repository, self.repository.generation,
            self.repository.area.generation, job['source'], 'rekordbox-db', job['library_id'],
            self.source_session, self.selected_load, job['track_id'], job['path'],
            job['native_id'], job['source_uuid'], job['native_path'])

    def request(self):
        return admission.ShiftRequest(self.selection, str(uuid4()), 1, self.selection.predecessor_ids)

    def canonical(self):
        return read_state(self.repository.path)['settings'][prep_edits.KEY]

    def factory(self, request=None):
        return admission.prepare_captured_request(self.repository, request or self.request())

    def publish(self, proof, prepared, owner=None):
        patch = self.repository.prepare_patch({KEY: prepared.queue}, base=proof)
        commit = self.repository.commit_patch(patch)
        ack = admission.bind_publication(prepared, owner or self.owner)
        self.owned = admission.publish_prep_ack(ack, self.capture)
        self.capture = admission.capture_queue(self.owned)
        return commit, ack

    def descriptor(self, job):
        head = job['operations'][0]
        return observe(dict(operation_id=head['id'], kind='grid', request=dict(
            track_id=job['native_id'], track_uuid=job['source_uuid'], revision='a' * 64,
            operation=head['operation'], value=head['value'], nudges=[]))).frozen_snapshot()

    def retire_selected(self):
        held = self.request()
        head = self.jobs[0]['operations'][0]['id']
        descriptor = self.descriptor(self.jobs[0])
        ready = admission.SourceAckRequest(self.capture, held.job_owner, head,
            'prepared', None, descriptor, (head,))
        proof, prepared = self.factory(ready)
        _commit, ready_ack = self.publish(proof, prepared)
        held = admission.rebase_request(held, ready_ack)
        completed = admission.SourceAckRequest(self.capture, held.job_owner, head,
            'completed', descriptor, None, (head,))
        proof, prepared = self.factory(completed)
        _commit, ack = self.publish(proof, prepared)
        return admission.rebase_request(held, ack)


class IndexedPrepCapture(_IndexedFixture, unittest.TestCase):
    def test_normal_factory_captures_only_selected_and_batch_proves_every_other_index_and_length(self):
        captures, verifications = [], []
        original_capture = self.repository.capture_selected_values
        original_verify = self.repository.verify_selected_values

        def capture(paths):
            paths = tuple(paths)
            proof, values = original_capture(paths)
            captures.append((paths, proof))
            return proof, values

        def verify(expected, *, missing=()):
            verifications.append((dict(expected), tuple(missing)))
            return original_verify(expected, missing=missing)

        request = self.request()
        with mock.patch.object(self.repository, 'capture_selected_values', side_effect=capture), \
                mock.patch.object(self.repository, 'verify_selected_values', side_effect=verify):
            proof, prepared = self.factory(request)
        self.assertEqual([paths for paths, _proof in captures], [(KEY + (0,),)])
        self.assertIs(proof, captures[0][1])
        self.assertEqual(len(verifications), 1)
        expected, missing = verifications[0]
        self.assertEqual(set(expected), {KEY + (1,), KEY + (2,)})
        self.assertEqual(missing, (KEY + (3,),))
        self.assertIs(type(prepared.queue[0]), FrozenDict)
        self.assertIs(prepared.queue[0], prepared.after_job)
        for index in (1, 2):
            self.assertIs(expected[KEY + (index,)], self.owned.queue[index].frozen_snapshot())
            self.assertIs(type(prepared.queue[index]), FrozenDict)
            self.assertIs(type(prepared.queue[index]['grid']), FrozenList)
            self.assertIs(prepared.queue[index], expected[KEY + (index,)])
            self.assertIs(prepared.publication.queue[index], self.owned.queue[index])
        _commit, ack = self.publish(proof, prepared)
        self.assertEqual(self.canonical()[0]['operations'][-1]['id'], request.operation_id)
        self.assertIs(ack.selection.frozen_job, prepared.after_job)

    def test_selected_headers_refresh_but_unselected_headers_and_body_still_refuse(self):
        current = deepcopy(self.jobs)
        current[0].update(error='Fresh canonical attention', sha256='b' * 64, epoch=[1, 2, 20, 4, 6])
        self.repository.save({'settings': {prep_edits.KEY: current}})
        proof, prepared = self.factory()
        for key in ('error', 'sha256', 'epoch'):
            self.assertEqual(prepared.after_job[key], current[0][key])
        self.publish(proof, prepared)
        refreshed = self.canonical()
        for field in ('error', 'grid'):
            changed = deepcopy(refreshed)
            changed[1][field] = ('Unselected durable attention' if field == 'error'
                                 else [[1, 3, 121], [2, 503, 121]])
            self.repository.save({'settings': {prep_edits.KEY: changed}})
            self.selection = admission.capture_selection(self.capture, self.owner)
            with self.subTest(field=field), self.assertRaises(StateChangedError):
                self.factory()
            self.assertEqual(self.canonical(), changed)

    def test_shorter_longer_and_reordered_canonical_membership_cannot_pass_index_proof(self):
        variants = [self.jobs[:-1], [*self.jobs, prep_job('extra')],
                    [self.jobs[1], self.jobs[0], self.jobs[2]],
                    [self.jobs[0], self.jobs[2], self.jobs[1]]]
        for index, current in enumerate(variants):
            self.repository.save({'settings': {prep_edits.KEY: current}})
            with self.subTest(index=index), self.assertRaises(StateChangedError):
                self.factory()
            self.assertEqual(self.canonical(), current)
            self.assertEqual(self.owned.queue, self.jobs)

    def test_missing_empty_and_nonlist_key_never_gain_authority_from_missing_index(self):
        missing = object()
        for value in (missing, None, [], {}, {'0': self.jobs[0]}, 'not a queue', 0):
            settings = {} if value is missing else {prep_edits.KEY: value}
            payload = json.dumps({'settings': settings}).encode()
            atomic_bytes(self.repository.path, payload)
            self.repository.load()
            with self.subTest(value=value), \
                    mock.patch.object(self.repository, 'capture_selected_values',
                                      wraps=self.repository.capture_selected_values) as capture, \
                    self.assertRaises(StateChangedError) as failure:
                self.factory()
            paths = [call.args[0] for call in capture.call_args_list]
            if value is not missing and not isinstance(value, list):
                self.assertNotIn((KEY,), paths, 'Malformed parent must not gain a new fallback proof')
                self.assertIsInstance(failure.exception.__cause__, ValueError)
            self.assertEqual(self.repository.path.read_bytes(), payload)

    def test_terminal_then_empty_known_suffix_uses_actual_whole_key_capture(self):
        self.seed(1)
        held = self.retire_selected()
        self.assertEqual(self.canonical(), [])
        original = self.repository.capture_selected_values
        captures = []

        def capture(paths):
            paths = tuple(paths)
            proof, values = original(paths)
            captures.append((paths, proof))
            return proof, values

        with mock.patch.object(self.repository, 'capture_selected_values', side_effect=capture):
            proof, prepared = self.factory(held)
        self.assertEqual([paths for paths, _proof in captures], [(KEY,)])
        self.assertIs(proof, captures[0][1])
        self.assertEqual(prepared.queue[0]['operations'][0]['id'], held.operation_id)
        self.publish(proof, prepared)
        self.assertEqual(self.canonical()[0]['id'], self.jobs[0]['id'])

    def test_absent_selected_with_remaining_jobs_uses_raw_provenance_and_preserves_suffix(self):
        held = self.retire_selected()
        before = self.canonical()
        with mock.patch.object(self.repository, 'capture_selected_values',
                               wraps=self.repository.capture_selected_values) as capture:
            proof, prepared = self.factory(held)
        self.assertEqual(capture.call_args_list, [mock.call((KEY,))])
        self.assertEqual(prepared.queue[:-1], before)
        self.assertEqual(prepared.queue[-1]['operations'][0]['id'], held.operation_id)
        self.publish(proof, prepared)
        self.assertEqual(self.canonical()[:-1], before)

    def test_revision_change_after_selected_read_cannot_renew_original_proof(self):
        original = self.repository.capture_selected_values
        captured = []

        def capture(paths):
            proof, values = original(paths)
            captured.append(proof)
            self.repository.save({'settings': {prep_edits.KEY: self.jobs, 'theme_accent': '#abcdef'}})
            return proof, values

        with mock.patch.object(self.repository, 'capture_selected_values', side_effect=capture), \
                mock.patch.object(self.repository, 'verify_selected_values',
                                  wraps=self.repository.verify_selected_values) as verify, \
                self.assertRaises(StateChangedError):
            self.factory()
        self.assertEqual(len(captured), 1)
        verify.assert_not_called()
        self.assertFalse(self.repository.current_verification(captured[0]))

    def test_revision_change_after_batch_cannot_retry_with_a_later_token(self):
        original = self.repository.verify_selected_values

        def verify(expected, *, missing=()):
            proof = original(expected, missing=missing)
            self.repository.save({'settings': {prep_edits.KEY: self.jobs, 'theme_accent': '#abcdef'}})
            return proof

        with mock.patch.object(self.repository, 'verify_selected_values', side_effect=verify), \
                mock.patch.object(self.repository, 'capture_selected_values',
                                  wraps=self.repository.capture_selected_values) as capture, \
                self.assertRaises(StateChangedError):
            self.factory()
        self.assertEqual(capture.call_args_list, [mock.call((KEY + (0,),))])

    def key_order_drift(self):
        current = deepcopy(self.jobs)
        current[1] = dict(reversed(list(current[1].items())))
        self.repository.save({'settings': {prep_edits.KEY: current}})
        return current

    def test_key_order_mismatch_fallback_keeps_original_proof_and_matches_raw_commit_bind_attention(self):
        current = self.key_order_drift()
        request = self.request()
        original = self.repository.capture_selected_values
        captures = []

        def capture(paths):
            paths = tuple(paths)
            proof, values = original(paths)
            captures.append((paths, proof))
            return proof, values

        with mock.patch.object(self.repository, 'capture_selected_values', side_effect=capture):
            proof, prepared = self.factory(request)
        self.assertEqual([paths for paths, _proof in captures], [(KEY + (0,),), (KEY,)])
        self.assertIs(proof, captures[0][1])
        self.assertIsNot(proof, captures[1][1])
        raw = admission.compose_request(request, deepcopy(current), capture=self.capture)
        self.assertEqual(json.dumps(prepared.queue), json.dumps(raw.queue))
        self.repository.commit_patch(self.repository.prepare_patch({KEY: prepared.queue}, base=proof))
        with self.assertRaises(StateChangedError):
            admission.bind_publication(prepared, self.owner)
        with self.assertRaises(StateChangedError):
            admission.bind_publication(raw, self.owner)
        self.assertEqual(self.canonical()[0]['operations'][-1]['id'], request.operation_id)

    def test_newer_valid_fallback_proof_cannot_replace_stale_original_proof(self):
        current = self.key_order_drift()
        original = self.repository.capture_selected_values
        captures = []

        def capture(paths):
            paths = tuple(paths)
            if paths == (KEY,):
                self.repository.save({'settings': {prep_edits.KEY: current, 'theme_accent': '#abcdef'}})
            proof, values = original(paths)
            captures.append((paths, proof))
            return proof, values

        with mock.patch.object(self.repository, 'capture_selected_values', side_effect=capture), \
                self.assertRaises(StateChangedError):
            self.factory()
        self.assertEqual(len(captures), 2)
        self.assertFalse(self.repository.current_verification(captures[0][1]))
        self.assertTrue(self.repository.current_verification(captures[1][1]))
        self.assertEqual(self.canonical(), current)

    def test_actual_record_drift_is_not_swallowed_as_a_soft_value_mismatch(self):
        digest = hashlib.sha256(state_records.encode(self.jobs[1])).hexdigest()
        record = state_records.record_path(self.repository.path, digest)
        original = self.repository.verify_selected_values

        def verify(expected, *, missing=()):
            record.write_bytes(record.read_bytes() + b' ')
            return original(expected, missing=missing)

        with mock.patch.object(self.repository, 'verify_selected_values', side_effect=verify), \
                mock.patch.object(self.repository, 'capture_selected_values',
                                  wraps=self.repository.capture_selected_values) as capture, \
                self.assertRaises(StateChangedError) as failure:
            self.factory()
        self.assertNotIsInstance(failure.exception, SelectedValuesMismatch)
        self.assertEqual(capture.call_args_list, [mock.call((KEY + (0,),))])

    def test_manifest_drift_is_not_swallowed_as_a_soft_value_mismatch(self):
        original = self.repository.verify_selected_values

        def verify(expected, *, missing=()):
            self.repository.path.write_bytes(self.repository.path.read_bytes() + b' ')
            return original(expected, missing=missing)

        with mock.patch.object(self.repository, 'verify_selected_values', side_effect=verify), \
                mock.patch.object(self.repository, 'capture_selected_values',
                                  wraps=self.repository.capture_selected_values) as capture, \
                self.assertRaises(StateChangedError) as failure:
            self.factory()
        self.assertNotIsInstance(failure.exception, SelectedValuesMismatch)
        self.assertEqual(capture.call_args_list, [mock.call((KEY + (0,),))])

    def test_identical_error_text_without_typed_mismatch_does_not_enable_fallback(self):
        with mock.patch.object(self.repository, 'verify_selected_values', side_effect=StateChangedError(
                'Selected domain differs from saved canonical state')), \
                mock.patch.object(self.repository, 'capture_selected_values',
                                  wraps=self.repository.capture_selected_values) as capture, \
                self.assertRaises(StateChangedError):
            self.factory()
        self.assertEqual(capture.call_args_list, [mock.call((KEY + (0,),))])

    def test_private_captured_input_cannot_rebind_request_capture_queue_or_proof(self):
        request = self.request()
        original = admission._compose_request
        issued = []

        def compose(actual_request, queue, *, capture, captured=None):
            issued.append(captured)
            return original(actual_request, queue, capture=capture, captured=captured)

        with mock.patch.object(admission, '_compose_request', new=compose):
            self.factory(request)
        captured = issued[0]
        self.assertIsNotNone(captured)
        with self.assertRaises(StateChangedError):
            admission._CapturedPrepInput(self.repository, request, self.capture,
                                         captured.proof, captured.queue)
        with self.assertRaises(StateChangedError):
            replace(captured, proof=captured.proof)
        alternatives = [(replace(request, operation_id=str(uuid4())), captured.queue, self.capture),
                        (request, list(captured.queue), self.capture),
                        (request, captured.queue, admission.capture_queue(self.owned))]
        for changed_request, queue, capture in alternatives:
            with self.subTest(request_changed=changed_request is not request,
                              queue_changed=queue is not captured.queue,
                              capture_changed=capture is not self.capture), self.assertRaises(StateChangedError):
                original(changed_request, queue, capture=capture, captured=captured)

    def test_new_canonical_revision_after_factory_keeps_original_patch_base_stale(self):
        proof, prepared = self.factory()
        self.repository.save({'settings': {prep_edits.KEY: self.jobs, 'theme_accent': '#abcdef'}})
        with self.assertRaises(StateChangedError):
            self.repository.prepare_patch({KEY: prepared.queue}, base=proof)
        self.assertEqual(self.canonical(), self.jobs)

    def test_more_than_32_cached_leaves_eviction_still_recompares_and_detects_drift(self):
        self.seed(41)
        self.factory()
        self.assertLessEqual(len(self.repository._verification_leaves), 32)
        from soundbox import state_repository
        original = state_repository._same_json
        compared = []

        def compare(left, right):
            if isinstance(left, dict) and left.get('track_id', '').startswith('other-'):
                compared.append(left['track_id'])
            return original(left, right)

        with mock.patch.object(state_repository, '_same_json', new=compare):
            _proof, prepared = self.factory()
        self.assertEqual(len(compared), 8)
        self.assertEqual(prepared.queue[1:], self.jobs[1:])
        changed = deepcopy(self.jobs)
        changed[40]['error'] = 'Changed after cached verification'
        self.repository.save({'settings': {prep_edits.KEY: changed}})
        with self.assertRaises(StateChangedError):
            self.factory()
        self.assertEqual(self.canonical(), changed)

    def test_actual_retirement_index_shift_reverifies_correct_job_at_new_index(self):
        self.seed(35)
        self.factory()
        self.retire_selected()
        remaining = self.canonical()
        self.owner = self.owner_for(remaining[0])
        self.selection = admission.capture_selection(self.capture, self.owner)
        request = self.request()
        with mock.patch.object(self.repository, 'capture_selected_values',
                               wraps=self.repository.capture_selected_values) as capture:
            proof, prepared = self.factory(request)
        self.assertEqual(capture.call_args_list, [mock.call((KEY + (0,),))])
        self.assertEqual(prepared.queue[0]['track_id'], remaining[0]['track_id'])
        self.assertEqual(prepared.queue[0]['operations'][-1]['id'], request.operation_id)
        self.assertEqual(prepared.queue[1:], remaining[1:])
        self.publish(proof, prepared)

    def test_gui_alias_mutation_after_factory_cannot_enter_patch_recipe_or_overwrite_newer_gui(self):
        proof, prepared = self.factory()
        expected = json.loads(json.dumps(prepared.queue))
        self.assertIsInstance(prepared.queue[1], FrozenDict)
        self.assertNotIsInstance(prepared.queue[1], ObservedDict)
        self.owned.queue[1]['error'] = 'New GUI attention'
        self.owned.queue[1]['grid'][0][1] += 10
        patch = self.repository.prepare_patch({KEY: prepared.queue}, base=proof)
        replacements, _removed = patch.edits()
        self.assertEqual(replacements[KEY], expected)
        self.repository.commit_patch(patch)
        self.assertEqual(self.canonical(), expected)
        with self.assertRaises(StateChangedError):
            admission.bind_publication(prepared, self.owner)
        self.assertEqual(self.owned.queue[1]['error'], 'New GUI attention')
        self.assertNotEqual(self.owned.queue[1]['grid'], expected[1]['grid'])

    def test_private_selected_read_detaches_before_factory_returns(self):
        original = self.repository.capture_selected_values
        captured = []

        def capture(paths):
            proof, values = original(paths)
            captured.append(values)
            return proof, values

        with mock.patch.object(self.repository, 'capture_selected_values', side_effect=capture):
            proof, prepared = self.factory()
        expected = json.loads(json.dumps(prepared.queue))
        captured[0][KEY + (0,)]['grid'][0][1] += 50
        patch = self.repository.prepare_patch({KEY: prepared.queue}, base=proof)
        self.assertEqual(patch.edits()[0][KEY], expected)

    def test_foreign_repository_refuses_before_io_and_public_raw_composer_has_no_skip_input(self):
        other = StateRepository(self.root / 'foreign/library.json')
        other.save({'settings': {prep_edits.KEY: self.jobs}})
        with mock.patch.object(other, 'capture_selected_values', side_effect=AssertionError('Foreign IO')), \
                mock.patch.object(self.repository, 'capture_selected_values', side_effect=AssertionError('Foreign IO')), \
                self.assertRaises(StateChangedError):
            admission.prepare_captured_request(other, self.request())
        for options in ({'verified': True}, {'proof': object()}, {'skip_validation': True}):
            with self.subTest(options=tuple(options)), self.assertRaises(TypeError):
                admission.compose_request(self.request(), self.canonical(), capture=self.capture, **options)
            with self.assertRaises(TypeError):
                admission.prepare_captured_request(self.repository, self.request(), **options)
        with mock.patch.object(prep_edits, 'digest', wraps=prep_edits.digest) as digest:
            admission.compose_request(self.request(), self.canonical(), capture=self.capture)
        self.assertTrue(any(isinstance(call.args[0], FrozenDict)
                            and call.args[0].get('id') == self.jobs[1]['id'] for call in digest.call_args_list))

    def committed_recipe(self):
        proof, prepared = self.factory()
        self.repository.commit_patch(self.repository.prepare_patch({KEY: prepared.queue}, base=proof))
        return prepared

    def test_publication_verifies_one_exact_index_batch_and_reuses_positive_unselected_paths(self):
        from soundbox import state_repository
        prepared = self.committed_recipe()
        original_verify = self.repository.verify_selected_values
        original_same = state_repository._same_json
        batches, rows = [], []

        def verify(expected, *, missing=()):
            batches.append((dict(expected), tuple(missing)))
            return original_verify(expected, missing=missing)

        def same(left, right):
            if isinstance(left, list) and len(left) == 3 and type(left[0]) is int:
                rows.append(True)
            return original_same(left, right)

        with mock.patch.object(self.repository, 'verify_selected_values', side_effect=verify), \
                mock.patch.object(state_repository, '_same_json', new=same), \
                mock.patch.object(state_records, 'validate_epochs', wraps=state_records.validate_epochs) as epochs:
            ack = admission.bind_publication(prepared, self.owner)
        self.assertEqual(set(batches[0][0]), {KEY + (0,), KEY + (1,), KEY + (2,)})
        self.assertEqual(batches[0][1], (KEY + (3,),))
        self.assertNotIn(KEY, batches[0][0])
        for index, job in enumerate(prepared.publication.queue):
            self.assertIs(batches[0][0][KEY + (index,)], job.frozen_snapshot())
        self.assertEqual(len(rows), 2, 'Only the changed selected job should need a value walk')
        self.assertEqual(epochs.call_count, 2, 'Batch and selected witness both retain fresh record checks')
        self.assertIs(ack.selection.frozen_job, prepared.after_job)
        self.assertIs(ack.selection.witness.rows, prepared.after_job['grid'])

    def test_publication_more_than_32_paths_recompares_evicted_values_without_losing_guards(self):
        from soundbox import state_repository
        self.seed(41)
        prepared = self.committed_recipe()
        original = state_repository._same_json
        rows = []

        def same(left, right):
            if isinstance(left, list) and len(left) == 3 and type(left[0]) is int:
                rows.append(True)
            return original(left, right)

        with mock.patch.object(state_repository, '_same_json', new=same):
            ack = admission.bind_publication(prepared, None)
        self.assertEqual(len(rows), 18, 'Selected plus eight evicted two-row jobs need exact comparison')
        self.assertIsNone(ack.selection)
        self.assertLessEqual(len(self.repository._verification_leaves), 32)
        self.assertEqual(ack.after_job, self.canonical()[0])

    def test_empty_publication_verifies_present_whole_key_and_refuses_missing_or_wrong_parent(self):
        self.seed(1)
        job = self.jobs[0]
        head = job['operations'][0]['id']
        descriptor = self.descriptor(job)
        ready = admission.SourceAckRequest(self.capture, self.selection.job_owner, head,
            'prepared', None, descriptor, (head,))
        proof, prepared = self.factory(ready)
        _commit, ack = self.publish(proof, prepared)
        completed = admission.SourceAckRequest(self.capture, ack.job_owner, head,
            'completed', descriptor, None, (head,))
        proof, prepared = self.factory(completed)
        self.repository.commit_patch(self.repository.prepare_patch({KEY: prepared.queue}, base=proof))
        with mock.patch.object(self.repository, 'verify_selected_values',
                               wraps=self.repository.verify_selected_values) as verify:
            empty = admission.bind_publication(prepared, self.owner)
        self.assertIsNone(empty.after_job)
        self.assertEqual(len(verify.call_args_list), 1)
        self.assertEqual(set(verify.call_args.args[0]), {KEY})
        self.assertIs(type(verify.call_args.args[0][KEY]), FrozenList)
        self.assertEqual(verify.call_args.args[0][KEY], [])
        self.assertFalse(verify.call_args.kwargs.get('missing'))
        for settings in ({}, {prep_edits.KEY: None}, {prep_edits.KEY: {}}, {prep_edits.KEY: 'wrong'}):
            payload = json.dumps({'settings': settings}).encode()
            atomic_bytes(self.repository.path, payload)
            self.repository.load()
            with self.subTest(settings=settings), self.assertRaises(StateChangedError):
                admission.bind_publication(prepared, self.owner)
            self.assertEqual(self.repository.path.read_bytes(), payload)

    def test_publication_rejects_extra_missing_reordered_and_nonlist_current_queue(self):
        prepared = self.committed_recipe()
        expected = self.canonical()
        variants = [expected[:-1], [*expected, prep_job('extra')],
                    [expected[1], expected[0], expected[2]]]
        for index, current in enumerate(variants):
            self.repository.save({'settings': {prep_edits.KEY: current}})
            with self.subTest(index=index), self.assertRaises(StateChangedError):
                admission.bind_publication(prepared, self.owner)
            self.assertEqual(self.canonical(), current)
        payload = json.dumps({'settings': {prep_edits.KEY: {}}}).encode()
        atomic_bytes(self.repository.path, payload)
        self.repository.load()
        with self.assertRaises(StateChangedError):
            admission.bind_publication(prepared, self.owner)

    def test_publication_alias_aba_while_freezing_refuses_before_repository_verification(self):
        prepared = self.committed_recipe()
        shared = prepared.publication.queue[1]
        original = type(shared).frozen_snapshot

        def changed_after_snapshot(value):
            result = original(value)
            if value is shared:
                old = shared['grid'][0][1]
                shared['grid'][0][1] = old + 1
                shared['grid'][0][1] = old
            return result

        with mock.patch.object(type(shared), 'frozen_snapshot', new=changed_after_snapshot), \
                mock.patch.object(self.repository, 'verify_selected_values',
                                  wraps=self.repository.verify_selected_values) as verify, \
                self.assertRaises(StateChangedError):
            admission.bind_publication(prepared, self.owner)
        verify.assert_not_called()
        self.assertEqual(self.canonical(), prepared.queue)

    def test_publication_alias_aba_after_verification_cannot_issue_an_edge(self):
        prepared = self.committed_recipe()
        original = self.repository.verify_selected_values
        shared = self.owned.queue[1]

        def verify(expected, *, missing=()):
            proof = original(expected, missing=missing)
            old = shared['grid'][0][1]
            shared['grid'][0][1] = old + 1
            shared['grid'][0][1] = old
            return proof

        with mock.patch.object(self.repository, 'verify_selected_values', side_effect=verify), \
                self.assertRaises(StateChangedError):
            admission.bind_publication(prepared, self.owner)
        self.assertEqual(self.canonical(), prepared.queue)

    def test_publication_original_capture_must_survive_even_if_selected_publication_is_unchanged(self):
        prepared = self.committed_recipe()
        self.owned.queue[0]['error'] = 'New selected GUI attention'
        self.assertEqual(prepared.publication.queue[0]['error'], self.jobs[0]['error'])
        with mock.patch.object(self.repository, 'verify_selected_values',
                               wraps=self.repository.verify_selected_values) as verify, \
                self.assertRaises(StateChangedError):
            admission.bind_publication(prepared, self.owner)
        verify.assert_not_called()
        self.assertEqual(self.owned.queue[0]['error'], 'New selected GUI attention')

    def test_publication_returned_verification_cannot_renew_after_a_preference_revision(self):
        prepared = self.committed_recipe()
        original = self.repository.verify_selected_values
        proofs = []

        def verify(expected, *, missing=()):
            proof = original(expected, missing=missing)
            proofs.append(proof)
            if len(proofs) == 1:
                self.repository.save({'settings': {prep_edits.KEY: prepared.queue, 'theme_accent': '#abcdef'}})
            return proof

        with mock.patch.object(self.repository, 'verify_selected_values', side_effect=verify), \
                mock.patch.object(self.repository, 'capture_selected_values',
                                  side_effect=AssertionError('Publication renewed its proof')), \
                self.assertRaises(StateChangedError):
            admission.bind_publication(prepared, self.owner)
        self.assertFalse(self.repository.current_verification(proofs[0]))
        self.assertEqual(read_state(self.repository.path)['settings']['theme_accent'], '#abcdef')

    def test_publication_optional_view_absent_other_track_and_new_load_keep_exact_job_facts(self):
        prepared = self.committed_recipe()
        for owner in (None, self.owner_for(self.jobs[1])):
            with self.subTest(owner=owner.track_id if owner else None):
                ack = admission.bind_publication(prepared, owner)
                self.assertIsNone(ack.selection)
                self.assertEqual(ack.after_grid_digest, prep_edits.digest(prepared.after_job['grid']))
        new_load = replace(self.owner, selected_load=object())
        ack = admission.bind_publication(prepared, new_load)
        self.assertIs(ack.selection.owner.selected_load, new_load.selected_load)
        self.assertIs(ack.selection.frozen_job, prepared.after_job)
        self.assertIs(ack.selection.witness.job, prepared.after_job)
        self.assertIs(ack.selection.rows, ack.selection.witness.rows)

    def test_publication_per_job_value_proofs_preserve_cross_alias_context_and_selected_witness(self):
        private = self.repository.load()['settings'][prep_edits.KEY]
        private[2]['grid'][0] = private[1]['grid'][0]
        self.owned = admission.prepare_owned_queue(private, self.repository)
        self.capture = admission.capture_queue(self.owned)
        self.selection = admission.capture_selection(self.capture, self.owner)
        prepared = self.committed_recipe()
        ack = admission.bind_publication(prepared, self.owner)
        self.owned = admission.publish_prep_ack(ack, self.capture)
        root = self.owned.queue.frozen_snapshot()
        self.assertIs(root[1]['grid'][0], root[2]['grid'][0])
        self.assertIs(root[0], prepared.after_job)
        self.assertIs(root[0]['grid'], ack.selection.witness.rows)
        self.assertEqual(self.owned.queue, self.canonical())


class PrivateSelectedReuse(_IndexedFixture, unittest.TestCase):
    def configure(self, kind, alias=None):
        self.seed(3)
        job_owner = self.request().job_owner
        jobs = deepcopy(self.jobs)
        job = jobs[0]
        if kind == 'completed':
            job = jobs[0] = prep_edits.operation(job, 'grid', 'shift', 1)
        if kind in ('completed', 'terminal') or alias is not None:
            job['prepared'] = json.loads(json.dumps(self.descriptor(job)))
        if alias == 'prepared_ops':
            job['prepared']['extra_ops'] = job['operations']
        elif alias == 'grid':
            job['prepared']['extra_grid'] = job['grid']
        elif alias == 'cues':
            job['prepared']['extra_cues'] = job['cues']
        elif alias == 'prepared_nested':
            job['prepared']['extra_nested'] = job['prepared']['request']['nudges']
        elif alias == 'unknown':
            extra = {'nested': []}
            job['extra'] = [extra, extra]
        elif alias == 'distinct':
            job['prepared']['extra'] = [{'nested': []}, {'nested': []}]
        self.jobs = jobs
        self.repository.save({'settings': {prep_edits.KEY: jobs}})
        self.owned = admission.prepare_owned_queue(deepcopy(jobs), self.repository)
        self.capture = admission.capture_queue(self.owned)
        self.owner = self.owner_for(job)
        if kind in ('shift', 'cue'):
            self.selection = admission.capture_selection(self.capture, self.owner)
        if kind == 'shift':
            return self.request()
        if kind == 'cue':
            before = self.selection.frozen_job['cues']
            after = observe(prep_edits.cue_edit(before, 'hot', 0, 'add', 1234)).frozen_snapshot()
            return admission.CueRequest(self.selection, str(uuid4()), 'hot', 0, 'add', 1234,
                self.selection.predecessor_ids, before, after)
        prepared = observe(job['prepared']).frozen_snapshot() if job['prepared'] is not None else None
        return admission.SourceAckRequest(self.capture, job_owner,
            job['operations'][0]['id'], 'prepared' if kind == 'prepared' else 'completed',
            prepared, self.descriptor(job) if kind == 'prepared' else None,
            tuple(operation['id'] for operation in job['operations']))

    def capture_factory(self, request):
        original_capture, original_plain = self.repository.capture_selected_values, admission._plain
        inputs, thawed = [], []

        def capture(paths):
            proof, values = original_capture(paths)
            if KEY + (0,) in values:
                inputs.append(values[KEY + (0,)])
            return proof, values

        def plain(value):
            if inputs and value is inputs[0]:
                thawed.append(value)
            return original_plain(value)

        with mock.patch.object(self.repository, 'capture_selected_values', new=capture), \
                mock.patch.object(admission, '_plain', new=plain):
            proof, prepared = self.factory(request)
        self.assertEqual(len(inputs), 1)
        return proof, prepared, inputs[0], thawed

    def test_all_command_branches_reuse_private_tree_but_seal_patch_and_preserve_raw_wire(self):
        for kind in ('shift', 'cue', 'prepared', 'completed', 'terminal'):
            with self.subTest(kind=kind):
                request = self.configure(kind)
                before = deepcopy(self.jobs[0])
                raw_input = deepcopy(self.jobs)
                raw_bytes = json.dumps(raw_input)
                raw = admission.compose_request(request, raw_input, capture=self.capture)
                self.assertEqual(json.dumps(raw_input), raw_bytes, 'Public raw input must remain unchanged')
                proof, prepared, selected, thawed = self.capture_factory(request)
                self.assertEqual(thawed, [], 'Eligible selected input was unnecessarily thawed')
                self.assertEqual(json.dumps(prepared.before_job), json.dumps(before))
                self.assertEqual(json.dumps(prepared.queue), json.dumps(raw.queue))
                if kind == 'terminal':
                    self.assertIsNone(prepared.after_job)
                    self.assertEqual(selected['operations'], [])
                else:
                    self.assertIs(prepared.queue[0], prepared.after_job)
                    self.assertIs(type(prepared.queue[0]), FrozenDict)
                    self.assertEqual(selected, prepared.after_job)
                    self.assertIsNot(selected, prepared.after_job)
                    self.assertIs(type(raw.queue[0]), dict)
                expected = json.loads(json.dumps(prepared.queue))
                selected['grid'][0][1] += 100
                selected['operations'].clear()
                selected['error'] = 'Spied captured input mutated after factory'
                patch = self.repository.prepare_patch({KEY: prepared.queue}, base=proof)
                self.assertEqual(patch.edits()[0][KEY], expected)
                self.assertEqual(prepared.before_job, before)
                self.repository.commit_patch(patch)
                self.assertEqual(self.canonical(), expected)
                ack = admission.bind_publication(prepared, self.owner)
                if kind != 'terminal':
                    self.assertIs(ack.selection.frozen_job, prepared.after_job)
                    self.assertIs(ack.selection.witness.job, prepared.after_job)

    def test_actual_saved_aliases_keep_old_clone_without_header_or_unknown_field_coupling(self):
        examples = [('shift', 'prepared_ops'), ('cue', 'cues'), ('shift', 'grid'),
                    ('shift', 'prepared_nested'), ('completed', 'prepared_ops'),
                    ('completed', 'unknown')]
        for kind, alias in examples:
            with self.subTest(kind=kind, alias=alias):
                request = self.configure(kind, alias)
                before = deepcopy(self.jobs[0])
                raw = admission.compose_request(request, deepcopy(self.jobs), capture=self.capture)
                proof, prepared, selected, thawed = self.capture_factory(request)
                self.assertEqual(len(thawed), 1)
                self.assertIs(thawed[0], selected)
                self.assertEqual(selected, before, 'Aliased captured input must retain its old clone boundary')
                self.assertEqual(json.dumps(prepared.before_job), json.dumps(before))
                self.assertEqual(json.dumps(prepared.queue), json.dumps(raw.queue))
                self.assertIs(type(prepared.queue[0]), dict)
                if alias == 'prepared_ops':
                    self.assertIs(selected['prepared']['extra_ops'], selected['operations'])
                    if prepared.queue[0]['prepared'] is not None:
                        self.assertIsNot(prepared.queue[0]['prepared']['extra_ops'],
                                         prepared.queue[0]['operations'])
                        self.assertEqual(prepared.queue[0]['prepared']['extra_ops'], before['operations'])
                if alias == 'grid':
                    self.assertIs(selected['prepared']['extra_grid'], selected['grid'])
                    self.assertIsNot(prepared.queue[0]['prepared']['extra_grid'], prepared.queue[0]['grid'])
                expected = json.loads(json.dumps(prepared.queue))
                selected['grid'][0][1] += 50
                selected['error'] = 'Later raw input change'
                patch = self.repository.prepare_patch({KEY: prepared.queue}, base=proof)
                self.assertEqual(patch.edits()[0][KEY], expected)
                self.repository.commit_patch(patch)
                self.assertEqual(self.canonical(), expected)
                admission.bind_publication(prepared, None if alias == 'unknown' else self.owner)

    def test_distinct_equal_unknown_containers_remain_eligible_and_distinct(self):
        request = self.configure('shift', 'distinct')
        proof, prepared, selected, thawed = self.capture_factory(request)
        self.assertFalse(thawed)
        self.assertIsNot(selected['prepared']['extra'][0], selected['prepared']['extra'][1])
        self.assertIsNot(prepared.before_job['prepared']['extra'][0], prepared.before_job['prepared']['extra'][1])
        self.assertIsNot(prepared.after_job['prepared']['extra'][0], prepared.after_job['prepared']['extra'][1])
        self.assertIs(prepared.queue[0], prepared.after_job)
        self.publish(proof, prepared)

    def test_newer_gui_after_private_reuse_is_durable_attention_without_recipe_or_raw_input_leak(self):
        request = self.configure('shift')
        proof, prepared, selected, thawed = self.capture_factory(request)
        self.assertFalse(thawed)
        expected = json.loads(json.dumps(prepared.queue))
        self.owned.queue[0]['error'] = 'Newer unsaved GUI attention'
        self.owned.queue[0]['grid'][0][1] += 25
        selected['grid'][0][1] += 100
        patch = self.repository.prepare_patch({KEY: prepared.queue}, base=proof)
        self.assertEqual(patch.edits()[0][KEY], expected)
        self.repository.commit_patch(patch)
        self.assertEqual(self.canonical(), expected)
        with self.assertRaises(StateChangedError):
            admission.bind_publication(prepared, self.owner)
        self.assertEqual(self.owned.queue[0]['error'], 'Newer unsaved GUI attention')

    def test_existing_selected_schema_body_and_semantic_profile_refusals_precede_projection(self):
        for kind in ('binding', 'body', 'profile'):
            self.seed(3)
            request = self.request()
            current = deepcopy(self.jobs)
            if kind == 'binding':
                del current[0]['path']
            elif kind == 'body':
                current[0]['grid'][0][1] += 1
            else:
                current[0]['version'] = 1
            self.repository.save({'settings': {prep_edits.KEY: current}})
            with self.subTest(kind=kind), \
                    mock.patch.object(admission, 'freeze_private_json_with_alias_check',
                                      side_effect=AssertionError('Earlier refusal moved past projection')), \
                    self.assertRaises((ValueError, StateChangedError)):
                self.factory(request)
            self.assertEqual(self.canonical(), current)


class IndexedPrepWorker(_IndexedFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QFrame
        from desktop.state_commit import StateCommitter
        from desktop.tag_controller import TagEditController
        self.window = QFrame()
        w = self.window
        w.settings = {prep_edits.KEY: self.owned.queue}
        w.titles, w.overrides, w.aliases, w.removals = {}, {}, {}, {}
        w._state_publication = w._state_maintenance = w._shutting_down = False
        w._state_repository, w._prep_owned_queue = self.repository, self.owned
        w.prep_controller = SimpleNamespace(current_grid_owner=lambda _tid: self.owner)
        w.tag_controller = TagEditController(self.root, w, store_factory=lambda _: None)
        self.committer = StateCommitter(w)
        self.successes, self.failures = [], []
        self.addCleanup(self.close)

    def close(self):
        self.committer.owner.drain()
        self.window.tag_controller.owner.drain()
        self.window.deleteLater()
        self.app.processEvents()

    def wait_for(self, predicate):
        deadline = time.monotonic() + 6
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.001)
        self.assertTrue(predicate())

    def submit(self):
        self.assertTrue(self.committer.submit_prep_grid(self.request(), self.successes.append,
            self.failures.append, current=lambda: True))

    def test_actual_worker_uses_indexed_factory_original_proof_and_no_gui_patch_decode(self):
        main = threading.get_ident()
        original_capture = self.repository.capture_selected_values
        original_prepare = self.repository.prepare_prep_record_update
        original_edits = StatePatch.edits
        captures, prepared_bases = [], []

        def capture(paths):
            self.assertNotEqual(threading.get_ident(), main)
            proof, values = original_capture(paths)
            captures.append((tuple(paths), proof))
            return proof, values

        def prepare(values, *, changed_id, base):
            self.assertNotEqual(threading.get_ident(), main)
            prepared_bases.append(base)
            self.assertEqual(changed_id, self.jobs[0]['id'])
            return original_prepare(values, changed_id=changed_id, base=base)

        def edits(patch):
            self.assertNotEqual(threading.get_ident(), main, 'GUI decoded full prep patch')
            return original_edits(patch)

        with mock.patch.object(self.repository, 'capture_selected_values', side_effect=capture), \
                mock.patch.object(self.repository, 'prepare_prep_record_update', side_effect=prepare), \
                mock.patch.object(StatePatch, 'edits', new=edits):
            self.submit()
            self.wait_for(lambda: not self.committer.pending)
        self.assertEqual([paths for paths, _proof in captures], [(KEY + (0,),)])
        self.assertIs(prepared_bases[0], captures[0][1])
        self.assertFalse(self.failures)
        self.assertEqual(len(self.successes), 1)
        self.assertEqual(self.window.settings[prep_edits.KEY], self.canonical())

    def test_actual_worker_after_factory_gui_mutation_is_durable_attention_not_encoded_gui_data(self):
        original = admission.prepare_captured_request
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def factory(repository, request):
            result = original(repository, request)
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated factory hold timed out')
            return result

        with mock.patch.object(admission, 'prepare_captured_request', new=factory):
            self.submit()
            self.wait_for(entered.is_set)
            self.window.settings[prep_edits.KEY][1]['error'] = 'New GUI attention'
            release.set()
            self.wait_for(lambda: not self.committer.pending)
        self.assertFalse(self.successes)
        self.assertEqual(len(self.failures), 1)
        self.assertTrue(self.failures[0].durable)
        self.assertIsNotNone(self.failures[0].commit)
        self.assertEqual(self.canonical()[1], self.jobs[1])
        self.assertEqual(self.window.settings[prep_edits.KEY][1]['error'], 'New GUI attention')

    def test_malformed_canonical_queue_failure_keeps_nonretryable_statechange_custody(self):
        payload = json.dumps({'settings': {prep_edits.KEY: {}}}).encode()
        atomic_bytes(self.repository.path, payload)
        self.repository.load()
        self.submit()
        self.wait_for(lambda: not self.committer.pending)
        self.assertFalse(self.successes)
        self.assertEqual(len(self.failures), 1)
        failure = self.failures[0]
        self.assertIsInstance(failure, StateChangedError)
        self.assertIsInstance(failure.__cause__, ValueError)
        self.assertFalse(getattr(failure, 'durable', False))
        self.assertIsNone(getattr(failure, 'commit', None))
        self.assertIs(self.window._prep_owned_queue, self.owned)
        self.assertEqual(self.window.settings[prep_edits.KEY], self.jobs)
        self.assertEqual(self.repository.path.read_bytes(), payload)

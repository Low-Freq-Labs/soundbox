"""Exact published prep snapshots share identities without weakening durability."""
import ast
from copy import deepcopy
from dataclasses import replace
import inspect
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from uuid import uuid4

from soundbox import grid_edit_intents, prep_edits, prep_grid_admission as admission
from soundbox.mutation_domain import observe
from soundbox.state_io import StateChangedError
from soundbox.state_repository import StateRepository, read_state
from tests.test_grid_edit_intents import prep_job


class ValidationRowVisits:
    """Count actual validator row-body entries without inspecting frames."""
    def __enter__(self):
        self.rows = 0
        self.code = prep_edits.validate.__code__
        lines, first = inspect.getsourcelines(prep_edits.validate)
        grid_loops = [node for node in ast.walk(ast.parse(''.join(lines)))
                      if isinstance(node, ast.For)
                      and isinstance(node.iter, ast.Subscript)
                      and isinstance(node.iter.slice, ast.Constant)
                      and node.iter.slice.value == 'grid']
        if len(grid_loops) != 1:
            raise AssertionError('Expected exactly one grid row validation loop')
        self.line = first + grid_loops[0].body[0].lineno - 1
        self.tool = next(identity for identity in (3, 4) if sys.monitoring.get_tool(identity) is None)
        sys.monitoring.use_tool_id(self.tool, 'soundbox-selected-validation-test')
        sys.monitoring.register_callback(self.tool, sys.monitoring.events.LINE, self.visit)
        sys.monitoring.set_local_events(self.tool, self.code, sys.monitoring.events.LINE)
        return self

    def visit(self, _code, line):
        if line != self.line:
            return sys.monitoring.DISABLE
        self.rows += 1
        return None

    def __exit__(self, *_error):
        sys.monitoring.set_local_events(self.tool, self.code, 0)
        sys.monitoring.register_callback(self.tool, sys.monitoring.events.LINE, None)
        sys.monitoring.free_tool_id(self.tool)


class PublishedPrepSnapshots(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(prefix='prep-snapshot-reuse-'))
        self.repository = StateRepository(Path(directory) / 'library.json')
        self.jobs = [prep_job('selected'), prep_job('untouched')]
        self.repository.save({'settings': {prep_edits.KEY: self.jobs}})
        private = self.repository.load()['settings'][prep_edits.KEY]
        self.owned = admission.prepare_owned_queue(private, self.repository)
        self.capture = admission.capture_queue(self.owned)
        job = self.jobs[0]
        self.owner = grid_edit_intents.GridOwner(self.repository, self.repository.generation,
            self.repository.area.generation, job['source'], 'rekordbox-db', job['library_id'],
            object(), object(), job['track_id'], job['path'], job['native_id'],
            job['source_uuid'], job['native_path'])
        self.opening = admission.capture_selection(self.capture, self.owner)

    def canonical(self):
        return read_state(self.repository.path)['settings'][prep_edits.KEY]

    def shift(self):
        return admission.ShiftRequest(self.opening, str(uuid4()), 1, self.opening.predecessor_ids)

    def compose(self, request):
        path = ('settings', prep_edits.KEY)
        proof, values = self.repository.capture_selected_values((path,))
        prepared = admission.compose_request(request, values[path], capture=self.capture)
        return prepared, proof

    def publish(self, request):
        prepared, proof = self.compose(request)
        if prepared.after_job is not None:
            selected = next(job for job in prepared.publication.queue
                            if job['id'] == request.job_owner.job_id)
            self.assertIs(prepared.after_job, selected.frozen_snapshot())
        patch = self.repository.prepare_patch({('settings', prep_edits.KEY): prepared.queue}, base=proof)
        self.repository.commit_patch(patch)
        ack = admission.bind_publication(prepared, self.owner)
        self.owned = admission.publish_prep_ack(ack, self.capture)
        self.capture = admission.capture_queue(self.owned)
        if prepared.after_job is None:
            self.assertIsNone(ack.after_job)
            self.assertIsNone(ack.selection)
        else:
            selected = ack.selection
            self.assertIsNotNone(selected)
            self.assertIs(ack.after_job, prepared.after_job)
            self.assertIs(selected.frozen_job, prepared.after_job)
            self.assertIs(selected.witness.job, prepared.after_job)
            self.assertIs(selected.rows, prepared.after_job['grid'])
            self.assertIs(selected.witness.rows, selected.rows)
            self.assertTrue(self.repository.current_verification(selected.witness.verification))
            self.assertEqual(selected.frozen_job, self.canonical()[0])
        return ack

    def test_shift_reuses_actual_published_after_job_view_witness_and_root_cache(self):
        untouched = self.owned.queue[1]
        opening_frozen = self.opening.frozen_job
        request = self.shift()
        ack = self.publish(request)
        root_snapshot = self.owned.queue.frozen_snapshot()
        self.assertIs(root_snapshot[0], ack.after_job)
        self.assertIs(root_snapshot[0]['grid'], ack.selection.rows)
        self.assertIs(self.owned.queue[1], untouched)
        self.assertIs(root_snapshot[1], untouched.frozen_snapshot())
        self.assertIsNot(ack.after_job, opening_frozen)
        self.assertEqual(opening_frozen, self.jobs[0])
        self.assertEqual(ack.added_ids, (request.operation_id,))
        self.assertEqual(self.canonical()[1], self.jobs[1])

    def test_fresh_canonical_headers_earn_new_exact_snapshot_and_verification(self):
        canonical = deepcopy(self.jobs)
        canonical[0].update(error='New canonical attention', sha256='b' * 64,
                            epoch=[1, 2, 20, 4, 6], identity_pending=False)
        self.repository.save({'settings': {prep_edits.KEY: canonical}})
        self.assertFalse(self.repository.current_verification(self.opening.witness.verification))
        ack = self.publish(self.shift())
        for key in ('error', 'sha256', 'epoch', 'identity_pending'):
            self.assertEqual(ack.after_job[key], canonical[0][key])
        self.assertIsNot(ack.after_job, self.opening.frozen_job)
        self.assertIsNot(ack.selection.witness, self.opening.witness)
        self.assertIs(self.owned.queue.frozen_snapshot()[0], ack.selection.frozen_job)
        self.assertEqual(ack.before_job, canonical[0])

    def test_source_ack_snapshots_preserve_exact_suffix_then_absent_last_job(self):
        added = self.shift()
        ack = self.publish(added)
        original_head = self.jobs[0]['operations'][0]['id']
        for expected_head in (original_head, added.operation_id):
            job = self.owned.queue[0]
            descriptor = observe(dict(operation_id=expected_head, kind='grid', request=dict(
                track_id=job['native_id'], track_uuid=job['source_uuid'], revision='a' * 64,
                operation='shift', value=1, nudges=[]))).frozen_snapshot()
            owner = ack.selection.job_owner
            prefix = tuple(operation['id'] for operation in job['operations'])
            prepared_request = admission.SourceAckRequest(self.capture, owner, expected_head,
                'prepared', None, descriptor, prefix)
            prepared_ack = self.publish(prepared_request)
            self.assertEqual(prepared_ack.after_job['prepared'], descriptor)
            self.assertEqual(prepared_ack.retired_ids, ())
            completed_request = admission.SourceAckRequest(self.capture, owner, expected_head,
                'completed', prepared_ack.after_job['prepared'], None, prefix)
            ack = self.publish(completed_request)
            self.assertEqual(ack.retired_ids, (expected_head,))
            if expected_head == original_head:
                self.assertEqual([operation['id'] for operation in ack.after_job['operations']],
                                 [added.operation_id])
                self.assertEqual(ack.after_job['grid'], prepared_ack.after_job['grid'])
        self.assertEqual(self.canonical(), [self.jobs[1]])
        self.assertEqual(self.owned.queue, [self.jobs[1]])

    def test_late_canonical_drift_refuses_binding_without_replaying_or_reviving(self):
        request = self.shift()
        prepared, proof = self.compose(request)
        frozen = prepared.after_job
        patch = self.repository.prepare_patch({('settings', prep_edits.KEY): prepared.queue}, base=proof)
        self.repository.commit_patch(patch)
        newer = self.canonical()
        newer[0]['grid'][0][1] += 1
        self.repository.save({'settings': {prep_edits.KEY: newer}})
        with self.assertRaises(StateChangedError):
            admission.bind_publication(prepared, self.owner)
        self.assertEqual(self.canonical(), newer)
        self.assertEqual(self.owned.queue, self.jobs)
        self.assertIs(prepared.after_job, frozen)
        self.assertNotEqual(frozen['grid'], newer[0]['grid'])
        self.assertEqual(frozen['operations'][-1]['id'], request.operation_id)

    def commit_recipe(self, request):
        prepared, proof = self.compose(request)
        patch = self.repository.prepare_patch({('settings', prep_edits.KEY): prepared.queue}, base=proof)
        self.repository.commit_patch(patch)
        return prepared

    def assert_exact_edge_digests(self, ack, before, after):
        self.assertEqual(ack.before_grid_digest, prep_edits.digest(before['grid']))
        self.assertEqual(ack.before_cues_digest, prep_edits.digest(before['cues']))
        self.assertEqual(ack.before_body_digest, admission._body_digest(before))
        self.assertEqual(ack.after_grid_digest, prep_edits.digest((after or before)['grid']))
        self.assertEqual(ack.after_cues_digest, prep_edits.digest((after or before)['cues']))
        body = after if after is not None else {**before, 'operations': [], 'prepared': None}
        self.assertEqual(ack.after_body_digest, admission._body_digest(body))

    def test_fresh_same_object_selection_supplies_after_hashes_without_rehash(self):
        prepared = self.commit_recipe(self.shift())
        original_body = admission._body_digest
        original_component = admission._component_digest
        with mock.patch.object(admission, '_body_digest', wraps=original_body) as bodies, \
                mock.patch.object(admission, '_component_digest', wraps=original_component) as components:
            ack = admission.bind_publication(prepared, self.owner)
        self.assertIs(ack.selection.frozen_job, prepared.after_job)
        self.assertIs(ack.selection.witness.job, prepared.after_job)
        self.assertIs(ack.selection.witness.rows, prepared.after_job['grid'])
        self.assertEqual(sum(call.args[0] is prepared.after_job for call in bodies.call_args_list), 1)
        self.assertFalse(any(call.args[0] is prepared.after_job for call in components.call_args_list))
        self.assert_exact_edge_digests(ack, prepared.before_job, prepared.after_job)

    def test_absent_or_other_track_optional_view_keeps_full_after_hash_fallback(self):
        prepared = self.commit_recipe(self.shift())
        other = self.jobs[1]
        other_owner = replace(self.owner, track_id=other['track_id'], path=other['path'],
            native_id=other['native_id'], track_uuid=other['source_uuid'], native_path=other['native_path'])
        for owner in (None, other_owner):
            with self.subTest(owner=owner.track_id if owner else None), \
                    mock.patch.object(admission, '_component_digest', wraps=admission._component_digest) as components:
                ack = admission.bind_publication(prepared, owner)
            self.assertIsNone(ack.selection)
            self.assertEqual([(call.args[0] is prepared.after_job, call.args[1])
                              for call in components.call_args_list].count((True, 'grid')), 1)
            self.assertEqual([(call.args[0] is prepared.after_job, call.args[1])
                              for call in components.call_args_list].count((True, 'cues')), 1)
            self.assert_exact_edge_digests(ack, prepared.before_job, prepared.after_job)

    def test_equal_valued_fresh_selection_with_different_job_identity_does_not_reuse(self):
        prepared = self.commit_recipe(self.shift())
        private = self.repository.load()['settings'][prep_edits.KEY]
        alternate_owned = admission.prepare_owned_queue(private, self.repository)
        alternate = admission.capture_selection(admission.capture_queue(alternate_owned), self.owner)
        self.assertEqual(alternate.frozen_job, prepared.after_job)
        self.assertIsNot(alternate.frozen_job, prepared.after_job)
        with mock.patch.object(admission, 'capture_selection', return_value=alternate), \
                mock.patch.object(admission, '_component_digest', wraps=admission._component_digest) as components:
            ack = admission.bind_publication(prepared, self.owner)
        self.assertTrue(any(call.args[0] is prepared.after_job and call.args[1] == 'grid'
                            for call in components.call_args_list))
        self.assertTrue(any(call.args[0] is prepared.after_job and call.args[1] == 'cues'
                            for call in components.call_args_list))
        self.assert_exact_edge_digests(ack, prepared.before_job, prepared.after_job)

    def test_terminal_ack_hashes_original_components_and_empty_operation_body(self):
        job = self.jobs[0]
        head = job['operations'][0]['id']
        descriptor = observe(dict(operation_id=head, kind='grid', request=dict(
            track_id=job['native_id'], track_uuid=job['source_uuid'], revision='a' * 64,
            operation='shift', value=1, nudges=[]))).frozen_snapshot()
        prefix = self.opening.predecessor_ids
        ready = self.publish(admission.SourceAckRequest(self.capture, self.opening.job_owner,
            head, 'prepared', None, descriptor, prefix))
        prepared = self.commit_recipe(admission.SourceAckRequest(self.capture, ready.job_owner,
            head, 'completed', ready.after_job['prepared'], None, prefix))
        self.assertIsNone(prepared.after_job)
        ack = admission.bind_publication(prepared, self.owner)
        self.assertIsNone(ack.selection)
        self.assertEqual(ack.retired_ids, (head,))
        self.assert_exact_edge_digests(ack, prepared.before_job, None)
        self.assertNotEqual(ack.after_body_digest, ack.before_body_digest)

    def reseed(self, jobs):
        self.jobs = jobs
        self.repository.save({'settings': {prep_edits.KEY: jobs}})
        private = self.repository.load()['settings'][prep_edits.KEY]
        self.owned = admission.prepare_owned_queue(private, self.repository)
        self.capture = admission.capture_queue(self.owned)
        self.opening = admission.capture_selection(self.capture, self.owner)

    def test_composer_semantically_visits_selected_rows_only_and_public_producer_stays_full(self):
        jobs = deepcopy(self.jobs)
        base = {**jobs[1], 'grid': [[i % 4 + 1, i * 500, 120] for i in range(64)],
                'operations': [], 'prepared': None}
        jobs[1] = prep_edits.operation(base, 'grid', 'shift', 1)
        self.reseed(jobs)
        with ValidationRowVisits() as public_visits:
            admission.prepare_owned_queue(deepcopy(jobs), self.repository)
        self.assertEqual(public_visits.rows, 66)
        with ValidationRowVisits() as selected_visits:
            prepared, _proof = self.compose(self.shift())
        self.assertEqual(selected_visits.rows, 4)
        self.assertEqual(prepared.queue[1], jobs[1])
        self.assertIs(prepared.publication.queue[1], self.owned.queue[1])

    def retire_head_with_held_shift(self):
        held = self.shift()
        job = self.jobs[0]
        head = job['operations'][0]['id']
        descriptor = observe(dict(operation_id=head, kind='grid', request=dict(
            track_id=job['native_id'], track_uuid=job['source_uuid'], revision='a' * 64,
            operation='shift', value=1, nudges=[]))).frozen_snapshot()
        ready = self.publish(admission.SourceAckRequest(self.capture, held.job_owner, head,
            'prepared', None, descriptor, held.predecessor_ids))
        held = admission.rebase_request(held, ready)
        completed_request = admission.SourceAckRequest(self.capture, held.job_owner, head,
            'completed', ready.after_job['prepared'], None, (head,))
        return held, completed_request

    def test_terminal_current_is_fully_validated_and_known_resurrection_only_validates_result(self):
        held, completed_request = self.retire_head_with_held_shift()
        with ValidationRowVisits() as terminal_visits:
            prepared, proof = self.compose(completed_request)
        self.assertEqual(terminal_visits.rows, 2)
        self.assertIsNone(prepared.after_job)
        self.repository.commit_patch(self.repository.prepare_patch(
            {('settings', prep_edits.KEY): prepared.queue}, base=proof))
        retired = admission.bind_publication(prepared, self.owner)
        self.owned = admission.publish_prep_ack(retired, self.capture)
        self.capture = admission.capture_queue(self.owned)
        held = admission.rebase_request(held, retired)
        with ValidationRowVisits() as resurrection_visits:
            resurrected, proof = self.compose(held)
        self.assertEqual(resurrection_visits.rows, 2)
        self.assertEqual([op['id'] for op in resurrected.after_job['operations']], [held.operation_id])
        self.assertEqual(resurrected.queue[0], self.jobs[1])
        self.assertEqual(resurrected.queue[1]['id'], self.jobs[0]['id'])
        self.repository.commit_patch(self.repository.prepare_patch(
            {('settings', prep_edits.KEY): resurrected.queue}, base=proof))
        ack = admission.bind_publication(resurrected, self.owner)
        self.owned = admission.publish_prep_ack(ack, self.capture)
        self.capture = admission.capture_queue(self.owned)
        self.assertEqual(ack.selection.index, 1)
        self.assertIs(ack.selection.frozen_job, resurrected.after_job)
        self.assertIs(ack.selection.witness.rows, resurrected.after_job['grid'])
        self.assertEqual(self.canonical()[1], ack.selection.frozen_job)

    def test_full_capacity_known_resurrection_preserves_256_limit_and_refuses_late_extra_row(self):
        jobs = [self.jobs[0], *(prep_job('untouched-' + str(index)) for index in range(255))]
        self.reseed(jobs)
        held, completed_request = self.retire_head_with_held_shift()
        retired = self.publish(completed_request)
        held = admission.rebase_request(held, retired)
        prepared, _proof = self.compose(held)
        self.assertEqual(len(prepared.queue), 256)
        self.assertEqual(prepared.queue[-1]['id'], self.jobs[0]['id'])
        before = self.canonical()
        path = ('settings', prep_edits.KEY)
        _proof, values = self.repository.capture_selected_values((path,))
        current = values[path]
        original = prep_edits.grid_edit
        extra = prep_job('late-capacity-row')

        def altered_input(*args, **kwargs):
            result = original(*args, **kwargs)
            current.append(extra)
            return result

        with mock.patch.object(prep_edits, 'grid_edit', side_effect=altered_input), \
                self.assertRaises((ValueError, StateChangedError)):
            admission.compose_request(held, current, capture=self.capture)
        self.assertEqual(self.canonical(), before)
        self.assertEqual(len(self.owned.queue), 255)


if __name__ == '__main__':
    unittest.main()

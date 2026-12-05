"""Only exact immutable expected facts may replace the duplicate body hash."""
from copy import deepcopy
from dataclasses import replace
import json
from unittest import mock
import unittest
from uuid import uuid4

from soundbox import backup, prep_edits, prep_grid_admission as admission
from soundbox.mutation_domain import FrozenDict, observe
from soundbox.state_io import StateChangedError
from soundbox.state_repository import StateRepository
from tests.test_prep_indexed_capture import _IndexedFixture


KEY = ('settings', prep_edits.KEY)


class ExpectedPrepBody(_IndexedFixture, unittest.TestCase):
    def cue(self):
        before = self.selection.frozen_job['cues']
        after = observe(prep_edits.cue_edit(before, 'hot', 0, 'add', 1234)).frozen_snapshot()
        return admission.CueRequest(self.selection, str(uuid4()), 'hot', 0, 'add', 1234,
            self.selection.predecessor_ids, before, after)

    def measured_factory(self, request):
        original = admission._body_digest
        calls = []

        def digest(job):
            calls.append(job)
            return original(job)

        with mock.patch.object(admission, '_body_digest', new=digest):
            proof, prepared = self.factory(request)
        return proof, prepared, calls

    def assert_raw_parity(self, request, prepared):
        raw = admission.compose_request(request, self.canonical(), capture=self.capture)
        self.assertEqual(json.dumps(prepared.queue), json.dumps(raw.queue))
        self.assertEqual(prepared.before_job, raw.before_job)
        self.assertEqual(prepared.after_job, raw.after_job)

    def commit_same_job_edge(self):
        first = self.request()
        held = replace(first, operation_id=str(uuid4()), value=-1,
                       predecessor_ids=(*first.predecessor_ids, first.operation_id))
        proof, prepared = self.factory(first)
        _commit, ack = self.publish(proof, prepared)
        return admission.rebase_request(held, ack), ack

    def commit_unrelated_edge(self):
        job = self.owned.queue[1]
        owner = self.owner_for(job)
        selection = admission.capture_selection(self.capture, owner)
        request = admission.ShiftRequest(selection, str(uuid4()), 1, selection.predecessor_ids)
        proof, prepared = self.factory(request)
        _commit, ack = self.publish(proof, prepared, owner)
        return ack

    def test_origin_shift_and_cue_hash_fresh_current_once_and_keep_exact_wire_and_witness(self):
        for kind in ('shift', 'cue'):
            self.seed(3)
            request = self.request() if kind == 'shift' else self.cue()
            expected = self.selection.frozen_job
            proof, prepared, calls = self.measured_factory(request)
            self.assertEqual(len(calls), 1)
            self.assertIsNot(calls[0], expected)
            self.assertEqual(prepared.before_job, self.jobs[0])
            self.assert_raw_parity(request, prepared)
            _commit, ack = self.publish(proof, prepared)
            self.assertEqual(ack.before_body_digest, admission._body_digest(prepared.before_job))
            self.assertEqual(ack.after_body_digest, admission._body_digest(prepared.after_job))
            self.assertIs(ack.selection.frozen_job, prepared.after_job)
            self.assertIs(ack.selection.witness.job, prepared.after_job)
            self.assertIs(ack.selection.rows, ack.selection.witness.rows)

    def test_genuine_same_job_edge_and_fresh_headers_reuse_latest_expected_object(self):
        request, prior = self.commit_same_job_edge()
        current = self.canonical()
        current[0].update(error='Fresh canonical attention', sha256='b' * 64,
                          epoch=[1, 2, 20, 4, 6], identity_pending=False)
        self.repository.save({'settings': {prep_edits.KEY: current}})
        self.assertFalse(self.repository.current_verification(prior.selection.witness.verification))
        proof, prepared, calls = self.measured_factory(request)
        self.assertEqual(len(calls), 1)
        self.assertIsNot(calls[0], prior.after_job)
        self.assert_raw_parity(request, prepared)
        for key in ('error', 'sha256', 'epoch', 'identity_pending'):
            self.assertEqual(prepared.after_job[key], current[0][key])
        _commit, ack = self.publish(proof, prepared)
        self.assertIsNot(ack.selection.witness.job, prior.selection.witness.job)
        self.assertIs(ack.selection.witness.job, prepared.after_job)

    def test_unrelated_edge_keeps_origin_fact_and_mixed_edges_keep_latest_same_job_fact(self):
        for same_job_first in (False, True):
            self.seed(3)
            request = self.request()
            if same_job_first:
                request, _same_ack = self.commit_same_job_edge()
            other = self.commit_unrelated_edge()
            request = admission.rebase_request(request, other)
            proof, prepared, calls = self.measured_factory(request)
            self.assertEqual(len(calls), 1)
            self.assert_raw_parity(request, prepared)
            self.publish(proof, prepared)

    def test_raw_and_real_whole_key_fallback_keep_both_body_hashes(self):
        request = self.request()
        original = admission._body_digest
        with mock.patch.object(admission, '_body_digest', wraps=original) as bodies:
            admission.compose_request(request, self.canonical(), capture=self.capture)
        self.assertEqual(bodies.call_count, 2)
        current = self.canonical()
        current[1] = dict(reversed(list(current[1].items())))
        self.repository.save({'settings': {prep_edits.KEY: current}})
        with mock.patch.object(self.repository, 'capture_selected_values',
                               wraps=self.repository.capture_selected_values) as captures:
            _proof, _prepared, calls = self.measured_factory(request)
        self.assertEqual(len(calls), 2)
        self.assertEqual([call.args[0] for call in captures.call_args_list], [(KEY + (0,),), (KEY,)])

    def test_native_prepared_and_completed_ack_keep_both_current_and_expected_hashes(self):
        opening = self.request()
        head = self.jobs[0]['operations'][0]['id']
        descriptor = self.descriptor(self.jobs[0])
        request = admission.SourceAckRequest(self.capture, opening.job_owner, head,
            'prepared', None, descriptor, (head,))
        proof, prepared, calls = self.measured_factory(request)
        self.assertEqual(len(calls), 2)
        self.assert_raw_parity(request, prepared)
        self.publish(proof, prepared)
        request = admission.SourceAckRequest(self.capture, opening.job_owner, head,
            'completed', descriptor, None, (head,))
        proof, prepared, calls = self.measured_factory(request)
        self.assertEqual(len(calls), 2)
        self.assertIsNone(prepared.after_job)
        self.assert_raw_parity(request, prepared)
        self.publish(proof, prepared)

    def test_fresh_current_proof_does_not_authorize_grid_cue_operation_or_unknown_body_drift(self):
        for kind in ('grid', 'cue', 'operation', 'unknown'):
            self.seed(3)
            request = self.request()
            current = self.canonical()
            if kind == 'grid':
                current[0]['grid'][0][1] += 1
            elif kind == 'cue':
                current[0]['cues'] = prep_edits.cue_edit([], 'hot', 0, 'add', 1234)
            elif kind == 'operation':
                current[0]['operations'][0]['value'] += 1
            else:
                current[0]['unknown_body'] = {'preserved': [True, 1, 1.0]}
            self.repository.save({'settings': {prep_edits.KEY: current}})
            original_capture = self.repository.capture_selected_values
            proofs = []

            def capture(paths):
                proof, values = original_capture(paths)
                proofs.append(proof)
                return proof, values

            with self.subTest(kind=kind), \
                    mock.patch.object(self.repository, 'capture_selected_values', new=capture), \
                    self.assertRaises(StateChangedError):
                self.factory(request)
            self.assertTrue(self.repository.current_verification(proofs[0]))
            self.assertEqual(self.canonical(), current)

    def test_equal_new_frozen_expected_object_uses_old_hash_fallback(self):
        request = self.request()
        equal_expected = observe(deepcopy(self.jobs[0])).frozen_snapshot()
        self.assertIsNot(equal_expected, self.selection.frozen_job)
        self.assertEqual(equal_expected, self.selection.frozen_job)
        with mock.patch.object(admission, '_base_job', return_value=(equal_expected, True)):
            proof, prepared, calls = self.measured_factory(request)
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[1], equal_expected)
        self.assert_raw_parity(request, prepared)
        self.publish(proof, prepared)

    def test_old_origin_after_same_job_ack_cannot_borrow_latest_edge_body_fact(self):
        origin = self.selection.frozen_job
        request, prior = self.commit_same_job_edge()
        self.assertNotEqual(origin['grid'], prior.after_job['grid'])
        before = self.repository.path.read_bytes()
        original = admission._body_digest
        with mock.patch.object(admission, '_base_job', return_value=(origin, True)), \
                mock.patch.object(admission, '_body_digest', wraps=original) as bodies, \
                self.assertRaises(StateChangedError):
            self.factory(request)
        self.assertEqual(bodies.call_count, 2)
        self.assertEqual(self.repository.path.read_bytes(), before)

    def test_different_expected_frozen_object_uses_hash_and_refuses_instead_of_reusing_origin_fact(self):
        request = self.request()
        changed = deepcopy(self.jobs[0])
        changed['grid'][0][1] += 1
        expected = observe(changed).frozen_snapshot()
        original = admission._body_digest
        before = self.repository.path.read_bytes()
        with mock.patch.object(admission, '_base_job', return_value=(expected, True)), \
                mock.patch.object(admission, '_body_digest', wraps=original) as bodies, \
                self.assertRaises(StateChangedError):
            self.factory(request)
        self.assertEqual(bodies.call_count, 2)
        self.assertEqual(self.repository.path.read_bytes(), before)

    def test_authentic_foreign_source_occurrence_edge_cannot_authorize_cached_fact(self):
        opening = self.request()
        foreign_owner = replace(self.owner, source_session=object())
        selection = admission.capture_selection(self.capture, foreign_owner)
        foreign = admission.ShiftRequest(selection, str(uuid4()), 1, selection.predecessor_ids)
        proof, prepared = self.factory(foreign)
        _commit, ack = self.publish(proof, prepared, foreign_owner)
        candidate = replace(opening, lineage=(ack,), predecessor_ids=ack.after_ids)
        before = self.repository.path.read_bytes()
        with self.assertRaises(StateChangedError):
            self.factory(candidate)
        self.assertEqual(self.repository.path.read_bytes(), before)

    def test_authentic_noncontiguous_edge_and_reordered_prefix_refuse_without_fact_promotion(self):
        opening = self.request()
        other_owned = admission.prepare_owned_queue(deepcopy(self.jobs), self.repository)
        other_capture = admission.capture_queue(other_owned)
        selection = admission.capture_selection(other_capture, self.owner)
        foreign = admission.ShiftRequest(selection, str(uuid4()), 1, selection.predecessor_ids)
        proof, prepared = admission.prepare_captured_request(self.repository, foreign)
        self.repository.commit_patch(self.repository.prepare_patch({KEY: prepared.queue}, base=proof))
        ack = admission.bind_publication(prepared, self.owner)
        with self.assertRaises(StateChangedError):
            self.factory(replace(opening, lineage=(ack,), predecessor_ids=ack.after_ids))
        self.seed(3)
        request, ack = self.commit_same_job_edge()
        self.assertGreater(len(ack.after_ids), 1)
        with self.assertRaises(StateChangedError):
            self.factory(replace(request, predecessor_ids=tuple(reversed(ack.after_ids))))

    def test_retired_absent_template_preserves_existing_zero_compare_and_resurrected_suffix(self):
        request = self.retire_selected()
        proof, prepared, calls = self.measured_factory(request)
        self.assertEqual(calls, [], 'Absent current already had no body comparison in the original route')
        self.assertIsNone(prepared.before_job)
        self.assertEqual(prepared.after_job['operations'][0]['id'], request.operation_id)
        self.assert_raw_parity(request, prepared)
        _commit, ack = self.publish(proof, prepared)
        self.assertEqual(ack.before_body_digest, admission._body_digest(admission._base_job(request)[0]))
        self.assertEqual(ack.after_body_digest, admission._body_digest(prepared.after_job))

    def test_current_frozen_and_aliased_header_inputs_keep_fresh_hash_and_projection_compatibility(self):
        for kind in ('frozen', 'aliased'):
            self.seed(3)
            request = self.request()
            current = self.canonical()
            if kind == 'frozen':
                current[0]['error'] = 'Immutable current header'
                current[0] = observe(current[0]).frozen_snapshot()
            else:
                current[0]['prepared'] = json.loads(json.dumps(self.descriptor(current[0])))
                current[0]['prepared']['extra_ops'] = current[0]['operations']
            self.repository.save({'settings': {prep_edits.KEY: current}})
            proof, prepared, calls = self.measured_factory(request)
            self.assertEqual(len(calls), 1)
            self.assertEqual(type(calls[0]) is FrozenDict, kind == 'frozen')
            self.assert_raw_parity(request, prepared)
            self.publish(proof, prepared)

    def test_actual_current_hash_cannot_renew_original_proof_after_preference_restore_or_gui_aba(self):
        for fault in ('preference', 'gui-aba', 'restore'):
            self.seed(3)
            request = self.request()
            original = admission._body_digest
            fired = []

            def digest(job):
                value = original(job)
                if not fired:
                    fired.append(True)
                    if fault == 'preference':
                        self.repository.save({'settings': {prep_edits.KEY: self.jobs,
                                                          'theme_accent': '#abcdef'}})
                    elif fault == 'gui-aba':
                        prior = self.owned.queue[0]['error']
                        self.owned.queue[0]['error'] = 'Temporary ABA'
                        self.owned.queue[0]['error'] = prior
                    else:
                        replacement = StateRepository(self.root / 'restore/library.json')
                        replacement.save({'settings': {prep_edits.KEY: self.jobs}})
                        backup.restore_backup(self.repository.path.parent, replacement.path.parent)
                        self.repository.load()
                return value

            with self.subTest(fault=fault), mock.patch.object(admission, '_body_digest', new=digest), \
                    self.assertRaises(StateChangedError):
                self.factory(request)
            self.assertEqual(fired, [True])
            self.assertEqual(self.canonical(), self.jobs)

    def test_newer_gui_after_successful_factory_keeps_durable_attention_without_rewriting_canonical(self):
        request = self.request()
        proof, prepared, calls = self.measured_factory(request)
        self.assertEqual(len(calls), 1)
        expected = json.loads(json.dumps(prepared.queue))
        self.owned.queue[0]['error'] = 'New GUI draft attention'
        self.repository.commit_patch(self.repository.prepare_patch({KEY: prepared.queue}, base=proof))
        with self.assertRaises(StateChangedError):
            admission.bind_publication(prepared, self.owner)
        self.assertEqual(self.canonical(), expected)
        self.assertEqual(self.owned.queue[0]['error'], 'New GUI draft attention')

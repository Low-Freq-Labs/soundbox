"""Independent ownership and composition oracles for generated prep intentions."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from uuid import uuid4

from soundbox import backup, grid_edit_intents, mutation_domain, prep_edits, prep_grid_admission as admission
from soundbox.mutation_domain import FrozenDict, FrozenList, ObservedDict, ObservedList, observe
from soundbox.state_io import StateChangedError
from soundbox.state_repository import StateRepository, read_state
from soundbox.rekordbox_write import WriteProofError
from tests import test_grid_edit_intents as witness_fixtures


class PrepGridAdmission(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='prep-grid-admission-')))
        self.jobs = [witness_fixtures.prep_job('selected'), witness_fixtures.prep_job('untouched')]
        self.repository = StateRepository(self.root / 'library.json')
        self.repository.save({'settings': {prep_edits.KEY: self.jobs, 'theme_accent': 'white'}})
        self.source_session = object()
        self.selected_load = object()
        self.owner = self.owner_for(self.jobs[0])
        self.owned = admission.prepare_owned_queue(deepcopy(self.jobs), self.repository)
        self.capture = admission.capture_queue(self.owned)
        self.selection = admission.capture_selection(self.capture, self.owner)

    def owner_for(self, job):
        return grid_edit_intents.GridOwner(self.repository, self.repository.generation,
            self.repository.area.generation, job['source'], 'rekordbox-db', job['library_id'],
            self.source_session, self.selected_load, job['track_id'], job['path'],
            job['native_id'], job['source_uuid'], job['native_path'])

    def canonical(self):
        return read_state(self.repository.path)['settings'][prep_edits.KEY]

    def shift(self, value=1, *, predecessor_ids=None):
        return admission.ShiftRequest(self.selection, str(uuid4()), value,
            self.selection.predecessor_ids if predecessor_ids is None else predecessor_ids)

    def compose(self, request):
        return admission.compose_request(request, self.canonical(), capture=self.capture)

    def publish(self, prepared, *, current_owner=None):
        patch = self.repository.prepare_patch({('settings', prep_edits.KEY): prepared.queue})
        self.repository.commit_patch(patch)
        ack = admission.bind_publication(prepared, current_owner=current_owner or self.owner)
        self.owned = admission.publish_prep_ack(ack, self.capture)
        self.capture = admission.capture_queue(self.owned)
        return ack

    def test_grid_row_json_equality_preserves_exact_scalar_and_revision_rules(self):
        from soundbox.state_repository import _same_json

        class Tempo(float):
            pass

        for a, b, expected in (
                (128, 128, True), (128.0, 128.0, True), (128, 128.0, False),
                (True, 1, False), (-0.0, 0.0, False), (0.0, -0.0, False),
                (Tempo(128), 128.0, False), (Tempo(128), Tempo(128), False),
                (float('inf'), float('-inf'), False), (float('nan'), float('nan'), True)):
            # The existing JSON comparator uses float.hex() for scalar values.
            # Nonfinite values still fail validation before any publication.
            with self.subTest(a=a, b=b):
                self.assertIs(_same_json([1, 12, a], [1, 12, b]), expected)
        observed = observe([1, 12, 128.0])
        frozen = observed.frozen_snapshot()
        self.assertTrue(_same_json(frozen, observed))
        self.assertFalse(_same_json([True, 12, 128.0], observed))
        self.assertFalse(_same_json([1, 12.0, 128.0], frozen))
        with mutation_domain._changing(observed):
            self.assertFalse(_same_json(observed, frozen))
            self.assertFalse(_same_json(frozen, observed))
            self.assertFalse(_same_json(observed, observed))

    def test_cached_beat_triples_preserve_nested_aliases_and_reject_nonfinite_values(self):
        shared = [1, 10, 128.0]
        grid = observe([shared, [2, 480, 128.0], shared])
        first = grid.frozen_snapshot()
        for source in ({'grid': grid, 'alias': grid[0]}, {'alias': grid[0], 'grid': grid}):
            wrapper = observe(source)
            snap = wrapper.frozen_snapshot()
            self.assertIs(snap['alias'], snap['grid'][0])
            self.assertIs(snap['alias'], snap['grid'][2])
        grid[2][1] = 11
        self.assertEqual(first[0][1], 10)
        self.assertEqual(wrapper.frozen_snapshot()['alias'][1], 11)
        for bpm in (float('nan'), float('inf'), float('-inf')):
            row = [1, 10, bpm]
            with self.subTest(bpm=bpm):
                with self.assertRaises(ValueError):
                    observe([row])
                with self.assertRaises(ValueError):
                    mutation_domain.freeze_private_json([row])

    def test_real_owned_capture_binds_same_frozen_whole_job_and_selected_rows(self):
        selected = self.selection
        self.assertIsInstance(self.owned.queue, ObservedList)
        self.assertIsInstance(selected.observed_job, ObservedDict)
        self.assertIs(selected.observed_job, self.owned.queue[0])
        self.assertIs(type(selected.frozen_job), FrozenDict)
        self.assertIs(type(selected.rows), FrozenList)
        self.assertIs(selected.rows, selected.frozen_job['grid'])
        self.assertIs(selected.witness.job, selected.frozen_job)
        self.assertIs(selected.witness.rows, selected.rows)
        self.assertEqual(selected.frozen_job, self.jobs[0])
        self.assertEqual(selected.predecessor_ids,
                         tuple(op['id'] for op in self.jobs[0]['operations']))
        self.assertTrue(admission.selection_owners_current(selected, self.owner))

    def test_observed_copy_remains_mutable_and_later_original_alias_invalidates_capture(self):
        detached = deepcopy(self.owned.queue[0])
        self.assertIs(type(detached), dict)
        self.assertIs(type(detached['grid']), list)
        detached['grid'][0][2] = 119
        detached['operations'].clear()
        self.assertEqual(self.owned.queue[0], self.jobs[0])
        alias = self.owned.queue[0]['grid'][0]
        alias[2] = 118
        self.assertFalse(admission.selection_owners_current(self.selection, self.owner))
        with self.assertRaises((ValueError, StateChangedError)):
            self.compose(self.shift())
        self.assertEqual(self.canonical(), self.jobs)

    def test_source_occurrence_load_and_repository_fences_do_not_accept_equal_owners(self):
        for changed in (dict(source_session=object()), dict(selected_load=object()),
                        dict(track_uuid=str(uuid4())), dict(native_id='replacement'),
                        dict(native_path='/replacement/raw.wav')):
            with self.subTest(changed=tuple(changed)):
                self.assertFalse(admission.selection_owners_current(
                    self.selection, replace(self.owner, **changed)))
        other = StateRepository(self.root / 'replacement/library.json')
        other.save({'settings': {prep_edits.KEY: self.jobs}})
        self.assertFalse(admission.selection_owners_current(self.selection,
            replace(self.owner, repository=other, repository_generation=other.generation,
                    area_generation=other.area.generation)))

    def test_shift_matches_existing_arithmetic_and_preserves_unselected_full_job(self):
        request = self.shift()
        prepared = self.compose(request)
        expected = prep_edits.grid_edit(self.jobs[0]['grid'], 'shift', 1,
                                        self.jobs[0]['duration'], native=True)
        self.assertEqual(prepared.queue[0]['grid'], expected)
        self.assertEqual(prepared.queue[0]['operations'][:-1], self.jobs[0]['operations'])
        self.assertEqual(prepared.queue[0]['operations'][-1]['id'], request.operation_id)
        self.assertEqual(prepared.queue[1], self.jobs[1])
        self.assertEqual(prepared.added_ids, (request.operation_id,))
        self.assertEqual(prepared.retired_ids, ())
        self.assertEqual(self.canonical(), self.jobs)

    def test_unrelated_canonical_revision_can_reverify_exact_selected_job(self):
        request = self.shift()
        self.repository.save({'settings': {prep_edits.KEY: self.jobs, 'theme_accent': 'blue'}})
        prepared = self.compose(request)
        self.publish(prepared)
        self.assertEqual(self.canonical(), prepared.queue)
        self.assertEqual(read_state(self.repository.path)['settings']['theme_accent'], 'blue')

    def test_canonical_header_refresh_wins_and_publication_earns_a_new_full_job_witness(self):
        request = self.shift()
        canonical = deepcopy(self.jobs)
        selected = canonical[0]
        selected.update(sha256='b' * 64, epoch=[1, 2, 20, 4, 6])
        head = selected['operations'][0]
        selected['prepared'] = dict(operation_id=head['id'], kind='grid', request=dict(
            track_id=selected['native_id'], track_uuid=selected['source_uuid'],
            revision='a' * 64, operation='shift', value=1, nudges=[]))
        prep_edits.validate(canonical)
        self.repository.save({'settings': {prep_edits.KEY: canonical}})
        self.assertFalse(self.repository.current_verification(self.selection.witness.verification))
        prepared = self.compose(request)
        for key in ('sha256', 'epoch', 'prepared'):
            self.assertEqual(prepared.queue[0][key], selected[key])
        ack = self.publish(prepared)
        self.assertIsNotNone(ack.selection)
        self.assertIsNot(ack.selection.frozen_job, self.selection.frozen_job)
        self.assertIs(ack.selection.witness.job, ack.selection.frozen_job)
        self.assertIs(ack.selection.witness.rows, ack.selection.rows)
        self.assertIs(ack.selection.rows, ack.selection.frozen_job['grid'])
        self.assertEqual(ack.selection.frozen_job, self.canonical()[0])
        self.assertEqual(self.owned.queue, self.canonical())

    def test_canonical_error_and_audio_attention_are_not_overwritten_by_queued_shift(self):
        canonical = deepcopy(self.jobs)
        canonical[0].update(error='New canonical attention', sha256='b' * 64,
                            epoch=[1, 2, 20, 4, 6], identity_pending=False)
        prep_edits.validate(canonical)
        self.repository.save({'settings': {prep_edits.KEY: canonical}})
        prepared = self.compose(self.shift())
        for key in ('error', 'sha256', 'epoch', 'identity_pending'):
            self.assertEqual(prepared.queue[0][key], canonical[0][key])
        self.assertEqual(prepared.queue[1], self.jobs[1])

    def test_valid_fresh_legacy_semantic_profile_refuses_the_native_opening_request(self):
        request = self.shift()
        canonical = deepcopy(self.jobs)
        canonical[0].update(version=1, native_ready=False, identity_pending=True)
        prep_edits.validate(canonical)
        self.repository.save({'settings': {prep_edits.KEY: canonical}})
        with self.assertRaises((ValueError, StateChangedError)):
            self.compose(request)
        self.assertEqual(self.canonical(), canonical)
        self.assertEqual(self.owned.queue, self.jobs)

    def test_invalid_fresh_canonical_headers_refuse_without_replacing_saved_or_gui_state(self):
        request = self.shift()
        for changes in (dict(sha256='not-a-digest'), dict(epoch='invalid'),
                        dict(error=['not text']), dict(identity_pending='yes'),
                        dict(prepared={'unproved': 'request'})):
            canonical = deepcopy(self.jobs)
            canonical[0].update(changes)
            self.repository.save({'settings': {prep_edits.KEY: canonical}})
            with self.subTest(changes=tuple(changes)), self.assertRaises((ValueError, StateChangedError)):
                self.compose(request)
            self.assertEqual(self.canonical(), canonical)
            self.assertEqual(self.owned.queue, self.jobs)

    def test_direct_selected_musical_drift_is_not_an_admitted_rebase_edge(self):
        request = self.shift()
        for mutate in ('grid', 'operation', 'cue'):
            altered = deepcopy(self.jobs)
            if mutate == 'grid':
                altered[0]['grid'][0][2] = 119
            elif mutate == 'operation':
                altered[0]['operations'][0]['id'] = str(uuid4())
            else:
                altered[0]['cues'] = [dict(kind='hot', slot=0, position_ms=1000,
                    end_ms=-1, type='single', label='Unowned canonical cue')]
            self.repository.save({'settings': {prep_edits.KEY: altered}})
            with self.subTest(mutate=mutate), self.assertRaises((ValueError, StateChangedError)):
                self.compose(request)
        self.assertEqual(self.owned.queue, self.jobs)

    def test_unknown_or_reordered_prefix_and_replaced_selected_identity_refuse(self):
        request = self.shift()
        before = self.canonical()
        for prefix in ((), (str(uuid4()),), (*request.predecessor_ids, str(uuid4()))):
            with self.subTest(prefix=prefix), self.assertRaises((ValueError, StateChangedError)):
                self.compose(replace(request, predecessor_ids=prefix))
        for key, value in (('id', str(uuid4())), ('native_id', 'replacement')):
            changed = deepcopy(before)
            changed[0][key] = value
            self.repository.save({'settings': {prep_edits.KEY: changed}})
            with self.subTest(key=key), self.assertRaises((ValueError, StateChangedError)):
                self.compose(request)

    def test_proven_committed_edge_rebases_next_shift_without_losing_its_uuid(self):
        first = self.shift(1)
        successor = self.shift(-1, predecessor_ids=(*self.selection.predecessor_ids, first.operation_id))
        prepared = self.compose(first)
        ack = self.publish(prepared)
        rebased = admission.rebase_request(successor, ack)
        self.assertEqual(rebased.operation_id, successor.operation_id)
        self.assertEqual(rebased.value, -1)
        next_prepared = self.compose(rebased)
        expected = prep_edits.grid_edit(prepared.queue[0]['grid'], 'shift', -1,
                                        self.jobs[0]['duration'], native=True)
        self.assertEqual(next_prepared.queue[0]['grid'], expected)
        self.assertEqual([op['id'] for op in next_prepared.queue[0]['operations']],
                         [self.jobs[0]['operations'][0]['id'], first.operation_id,
                          successor.operation_id])
        self.assertEqual(next_prepared.queue[1], self.jobs[1])

    def test_prepared_and_completed_edges_retire_only_known_head_before_queued_suffix(self):
        successor = self.shift(1)
        head_id = self.jobs[0]['operations'][0]['id']
        descriptor = observe(dict(operation_id=head_id, kind='grid', request=dict(
            track_id=self.jobs[0]['native_id'], track_uuid=self.jobs[0]['source_uuid'],
            revision='a' * 64, operation='shift', value=1, nudges=[]))).frozen_snapshot()
        prepared_request = admission.SourceAckRequest(self.capture, successor.job_owner,
            head_id, 'prepared', None, descriptor, self.selection.predecessor_ids)
        prepared_ack = self.publish(self.compose(prepared_request))
        successor = admission.rebase_request(successor, prepared_ack)
        completed_request = admission.SourceAckRequest(self.capture, successor.job_owner,
            head_id, 'completed', descriptor, None, (head_id,))
        completed = self.compose(completed_request)
        self.assertEqual(completed.retired_ids, (head_id,))
        completed_ack = self.publish(completed)
        self.assertEqual(self.canonical(), [self.jobs[1]])
        successor = admission.rebase_request(successor, completed_ack)
        composed = self.compose(successor)
        selected = next(job for job in composed.queue if job['track_id'] == 'selected')
        self.assertEqual([op['id'] for op in selected['operations']], [successor.operation_id])
        self.assertEqual(selected['grid'], prep_edits.grid_edit(self.jobs[0]['grid'], 'shift', 1,
            self.jobs[0]['duration'], native=True))
        self.assertEqual(next(job for job in composed.queue if job['track_id'] == 'untouched'), self.jobs[1])

    def test_unissued_or_altered_ack_cannot_authorize_component_or_retirement_rebase(self):
        first = self.shift(1)
        successor = self.shift(-1, predecessor_ids=(*self.selection.predecessor_ids, first.operation_id))
        ack = self.publish(self.compose(first))
        with self.assertRaises((ValueError, TypeError, StateChangedError)):
            admission.rebase_request(successor, object())
        for altered in (dict(retired_ids=(str(uuid4()),)), dict(added_ids=(str(uuid4()),))):
            with self.subTest(altered=tuple(altered)), self.assertRaises(
                    (ValueError, TypeError, StateChangedError)):
                changed = replace(ack, **altered)
                admission.rebase_request(successor, changed)

    def test_genuine_ack_from_other_occurrence_cannot_be_supplied_as_request_lineage(self):
        opening = self.shift()
        foreign_owner = replace(self.owner, source_session=object())
        foreign_selection = admission.capture_selection(self.capture, foreign_owner)
        foreign = admission.ShiftRequest(foreign_selection, str(uuid4()), 1,
                                         foreign_selection.predecessor_ids)
        prepared = self.compose(foreign)
        ack = self.publish(prepared, current_owner=foreign_owner)
        before = self.canonical()
        with self.assertRaises((ValueError, StateChangedError)):
            self.compose(replace(opening, lineage=(ack,)))
        self.assertEqual(self.canonical(), before)

    def test_genuine_but_noncontiguous_capture_ack_cannot_rebase_shift_or_cue(self):
        opening = self.shift()
        before_cues = self.selection.frozen_job['cues']
        after_cues = observe(prep_edits.cue_edit(before_cues, 'hot', 0, 'add', 1234)).frozen_snapshot()
        cue = admission.CueRequest(self.selection, str(uuid4()), 'hot', 0, 'add', 1234,
            self.selection.predecessor_ids, before_cues, after_cues)
        # Same saved values and job UUID, independently captured GUI ownership.
        # A genuine commit in that other chain cannot authenticate this opening.
        other_owned = admission.prepare_owned_queue(deepcopy(self.jobs), self.repository)
        other_capture = admission.capture_queue(other_owned)
        other_selection = admission.capture_selection(other_capture, self.owner)
        other_request = admission.ShiftRequest(other_selection, str(uuid4()), 1,
                                               other_selection.predecessor_ids)
        prepared = admission.compose_request(other_request, self.canonical(), capture=other_capture)
        self.repository.commit_patch(self.repository.prepare_patch(
            {('settings', prep_edits.KEY): prepared.queue}))
        ack = admission.bind_publication(prepared, self.owner)
        other_owned = admission.publish_prep_ack(ack, other_capture)
        current = admission.capture_queue(other_owned)
        before = self.canonical()
        for request in (opening, cue):
            with self.subTest(request=type(request).__name__), self.assertRaises((ValueError, StateChangedError)):
                admission.compose_request(replace(request, lineage=(ack,)), before, capture=current)
        self.assertEqual(self.canonical(), before)

    def test_reordered_genuine_committed_edges_do_not_authorize_an_original_command(self):
        first = self.shift(1)
        second = self.shift(1, predecessor_ids=(*self.selection.predecessor_ids, first.operation_id))
        third = self.shift(-1, predecessor_ids=(*self.selection.predecessor_ids,
            first.operation_id, second.operation_id))
        first_ack = self.publish(self.compose(first))
        second = admission.rebase_request(second, first_ack)
        second_ack = self.publish(self.compose(second))
        third = admission.rebase_request(admission.rebase_request(third, first_ack), second_ack)
        valid = self.compose(third)
        self.assertEqual(valid.queue[0]['operations'][-1]['id'], third.operation_id)
        self.assertGreaterEqual(len(third.lineage), 2)
        with self.assertRaises((ValueError, StateChangedError)):
            self.compose(replace(third, lineage=tuple(reversed(third.lineage))))

    def test_old_capture_cannot_publish_over_mutated_observed_queue(self):
        prepared = self.compose(self.shift())
        self.repository.commit_patch(self.repository.prepare_patch(
            {('settings', prep_edits.KEY): prepared.queue}))
        ack = admission.bind_publication(prepared, current_owner=self.owner)
        self.owned.queue[1]['error'] = 'New GUI-owned attention'
        with self.assertRaises((ValueError, StateChangedError)):
            admission.publish_prep_ack(ack, self.capture)
        self.assertEqual(self.owned.queue[1]['error'], 'New GUI-owned attention')
        self.assertEqual(self.canonical(), prepared.queue)

    def test_invalid_semantic_and_unsupported_queue_capture_never_changes_saved_bytes(self):
        for raw in ([{'unexpected': ['retained', 1]}], [{**self.jobs[0], 'version': 99}]):
            self.repository.save({'settings': {prep_edits.KEY: raw}})
            before = self.repository.path.read_bytes()
            with self.subTest(raw=raw), self.assertRaises(admission.PrepCaptureIneligible):
                admission.prepare_owned_queue(deepcopy(raw), self.repository)
            self.assertEqual(self.repository.path.read_bytes(), before)
            self.assertEqual(self.canonical(), raw)

    def test_unselected_full_header_body_and_extra_fields_still_require_exact_provenance(self):
        variants = []
        for field, value in (('error', 'New durable attention'), ('sha256', 'b' * 64),
                             ('extra', {'unknown': ['retained']})):
            changed = deepcopy(self.jobs)
            changed[1][field] = value
            variants.append((field, changed))
        changed = deepcopy(self.jobs)
        changed[1]['grid'][0][2] = 0
        variants.append(('invalid-unselected-grid', changed))
        for field, changed in variants:
            self.repository.save({'settings': {prep_edits.KEY: changed}})
            with self.subTest(field=field), \
                    mock.patch.object(admission, 'observe', side_effect=AssertionError('Unproved publication')), \
                    self.assertRaises((ValueError, StateChangedError)):
                self.compose(self.shift())
            self.assertEqual(self.canonical(), changed)
            self.assertEqual(self.owned.queue, self.jobs)

    def test_current_queue_membership_order_types_and_duplicate_identities_refuse_before_observe(self):
        duplicate_job_id = deepcopy(self.jobs)
        duplicate_job_id[1]['id'] = duplicate_job_id[0]['id']
        duplicate_track_id = deepcopy(self.jobs)
        duplicate_track_id[1]['track_id'] = duplicate_track_id[0]['track_id']
        variants = [None, {}, [None], list(reversed(self.jobs)), self.jobs[1:],
                    duplicate_job_id, duplicate_track_id,
                    [*self.jobs, witness_fixtures.prep_job('foreign')],
                    [self.jobs[0]] * 257]
        for index, current in enumerate(variants):
            with self.subTest(index=index), \
                    mock.patch.object(admission, 'observe', side_effect=AssertionError('Unproved publication')), \
                    self.assertRaises((ValueError, StateChangedError)):
                admission.compose_request(self.shift(), deepcopy(current), capture=self.capture)
        self.assertEqual(self.canonical(), self.jobs)
        self.assertEqual(self.owned.queue, self.jobs)

    def test_unchanged_valid_legacy_unselected_profile_is_not_tightened_or_normalized(self):
        jobs = deepcopy(self.jobs)
        legacy = jobs[1]
        legacy.update(version=True, native_ready=False, source='', library_id='',
                      extra={'legacy': [True, None, -0.0]})
        for field in ('native_id', 'source_uuid', 'native_path'):
            legacy.pop(field)
        prep_edits.validate(jobs)
        self.repository.save({'settings': {prep_edits.KEY: jobs}})
        self.jobs = jobs
        self.owned = admission.prepare_owned_queue(self.repository.load()['settings'][prep_edits.KEY], self.repository)
        self.capture = admission.capture_queue(self.owned)
        self.selection = admission.capture_selection(self.capture, self.owner)
        retained = self.owned.queue[1]
        prepared = self.compose(self.shift())
        self.assertIs(prepared.publication.queue[1], retained)
        self.assertEqual(prepared.queue[1], legacy)
        ack = self.publish(prepared)
        self.assertIsNotNone(ack.selection)
        self.assertIs(self.canonical()[1]['version'], True)
        self.assertEqual(self.canonical()[1], legacy)

    def test_selected_missing_binding_fields_remain_value_errors_even_when_terminal_ack_removes_job(self):
        baseline = deepcopy(self.jobs)
        for terminal in (False, True):
            self.repository.save({'settings': {prep_edits.KEY: baseline}})
            self.owned = admission.prepare_owned_queue(deepcopy(baseline), self.repository)
            self.capture = admission.capture_queue(self.owned)
            self.selection = admission.capture_selection(self.capture, self.owner)
            request = self.shift()
            if terminal:
                job = baseline[0]
                head = job['operations'][0]['id']
                descriptor = observe(dict(operation_id=head, kind='grid', request=dict(
                    track_id=job['native_id'], track_uuid=job['source_uuid'], revision='a' * 64,
                    operation='shift', value=1, nudges=[]))).frozen_snapshot()
                self.publish(self.compose(admission.SourceAckRequest(self.capture, request.job_owner,
                    head, 'prepared', None, descriptor, (head,))))
                request = admission.SourceAckRequest(self.capture, request.job_owner, head,
                    'completed', descriptor, None, (head,))
            current = self.canonical()
            for field in ('source', 'library_id', 'path', 'sha256', 'error',
                          'native_id', 'source_uuid', 'native_path'):
                changed = deepcopy(current)
                changed[0].pop(field)
                self.repository.save({'settings': {prep_edits.KEY: changed}})
                with self.subTest(terminal=terminal, field=field), \
                        mock.patch.object(admission, 'observe', side_effect=AssertionError('Unvalidated publication')), \
                        self.assertRaises(ValueError):
                    self.compose(request)
                self.assertEqual(self.canonical(), changed)

    def test_observed_unselected_alias_aba_during_hash_cannot_issue_a_publication(self):
        current = self.canonical()
        original = prep_edits.digest
        alias = self.owned.queue[1]['grid'][0]
        starting_revision = self.owned.queue.revision

        def changed_after_digest(value):
            result = original(value)
            if value is current[1]:
                prior = alias[1]
                alias[1] = prior + 1
                alias[1] = prior
            return result

        with mock.patch.object(prep_edits, 'digest', side_effect=changed_after_digest), \
                mock.patch.object(admission, 'observe', side_effect=AssertionError('Stale owner observed')), \
                self.assertRaises(StateChangedError):
            admission.compose_request(self.shift(), current, capture=self.capture)
        self.assertGreater(self.owned.queue.revision, starting_revision)
        self.assertEqual(self.owned.queue, self.jobs)
        self.assertEqual(self.canonical(), self.jobs)

    def test_restore_during_publication_observe_cannot_resample_fresh_generations(self):
        replacement = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='prep-observe-restore-')))
        restored_repository = StateRepository(replacement / 'library.json')
        restored_repository.save({'settings': {prep_edits.KEY: [self.jobs[1]]}})
        original = admission.observe
        previous_generation = self.repository.generation
        calls = []

        def restore_after_observe(value):
            observed = original(value)
            calls.append(True)
            with self.assertRaisesRegex(ValueError, 'pending native edits'):
                backup.restore_backup(self.repository.path.parent, replacement)
            self.assertEqual(self.canonical(), self.jobs)
            # A separate canonical writer completes the head before a valid restore.
            other = StateRepository(self.repository.path)
            other.load()
            other.save({'settings': {prep_edits.KEY: [self.jobs[1]]}})
            backup.restore_backup(self.repository.path.parent, replacement)
            self.repository.load()
            return observed

        with mock.patch.object(admission, 'observe', new=restore_after_observe), \
                self.assertRaises(StateChangedError):
            self.compose(self.shift())
        self.assertEqual(calls, [True])
        self.assertGreater(self.repository.generation, previous_generation)
        self.assertEqual(self.repository.generation, self.repository.area.generation)
        self.assertEqual(self.canonical(), [self.jobs[1]])
        self.assertEqual(self.owned.queue, self.jobs)

    def test_indexed_before_projection_is_frozen_without_transient_observed_owners(self):
        current = deepcopy(self.jobs)
        current[0].update(error='Fresh canonical attention', sha256='b' * 64,
                          epoch=[1, 2, 20, 4, 6], identity_pending=False)
        current[0] = dict(reversed(list(current[0].items())))
        self.repository.save({'settings': {prep_edits.KEY: current}})
        original = admission.freeze_private_json_with_alias_check
        inputs = []

        def project(value):
            inputs.append(value)
            with mock.patch.object(mutation_domain, 'observe', side_effect=AssertionError('Transient observed owner')), \
                    mock.patch.object(mutation_domain, '_build', side_effect=AssertionError('Transient observed rows')), \
                    mock.patch.object(mutation_domain, '_Revision', side_effect=AssertionError('Transient revision')):
                frozen, alias_free = original(value)
            self.assertIs(type(frozen['grid']), FrozenList)
            for plain, immutable in zip(value['grid'], frozen['grid']):
                self.assertIs(type(immutable), FrozenList)
                self.assertIsNot(plain, immutable)
            return frozen, alias_free

        with mock.patch.object(admission, 'freeze_private_json_with_alias_check', new=project):
            proof, prepared = admission.prepare_captured_request(self.repository, self.shift())
        self.assertEqual(len(inputs), 1)
        self.assertIs(type(inputs[0]), dict)
        self.assertEqual(list(prepared.before_job), list(current[0]))
        self.assertEqual(json_bytes(prepared.before_job), json_bytes(current[0]))
        self.assertTrue(self.repository.current_verification(proof))
        self.assertIs(prepared.after_job, prepared.publication.queue[0].frozen_snapshot())

    def test_actual_repository_whole_and_nested_frozen_values_keep_original_projection_fallback(self):
        strict = admission.freeze_private_json_with_alias_check
        for nested in (False, True):
            current = deepcopy(self.jobs)
            current[0]['error'] = 'Fresh immutable canonical ' + str(nested)
            if nested:
                current[0]['grid'] = observe(current[0]['grid']).frozen_snapshot()
            else:
                current[0] = observe(current[0]).frozen_snapshot()
            self.repository.save({'settings': {prep_edits.KEY: current}})
            _proof, values = self.repository.capture_selected_values((('settings', prep_edits.KEY, 0),))
            value = values[('settings', prep_edits.KEY, 0)]
            self.assertIs(type(value['grid']), FrozenList)
            if not nested:
                self.assertIs(type(value), FrozenDict)
            with self.subTest(nested=nested), \
                    mock.patch.object(admission, 'freeze_private_json_with_alias_check', wraps=strict) as project, \
                    mock.patch.object(admission, '_frozen', wraps=admission._frozen) as fallback:
                proof, prepared = admission.prepare_captured_request(self.repository, self.shift())
            self.assertEqual(project.call_count, 1)
            self.assertEqual(fallback.call_count, 1)
            with self.assertRaises(ValueError):
                strict(project.call_args.args[0])
            self.assertEqual(json_bytes(prepared.before_job), json_bytes(current[0]))
            self.assertTrue(self.repository.current_verification(proof))

    def test_raw_composer_and_bounded_cue_projection_do_not_use_private_json_fast_projection(self):
        cue = [dict(kind='hot', slot=0, position_ms=1234, end_ms=-1, type='single', label='Retained')]
        with mock.patch.object(admission, 'freeze_private_json', side_effect=AssertionError('Wrong projection owner')), \
                mock.patch.object(admission, 'freeze_private_json_with_alias_check',
                                  side_effect=AssertionError('Wrong companion projection owner')), \
                mock.patch.object(admission, 'observe', wraps=admission.observe) as observed:
            prepared = self.compose(self.shift())
            frozen_cue = admission._frozen(cue)
        self.assertEqual(prepared.before_job, self.jobs[0])
        self.assertEqual(frozen_cue, cue)
        self.assertIs(type(frozen_cue), FrozenList)
        self.assertGreaterEqual(observed.call_count, 2)

    def test_private_projection_owner_or_custom_value_error_subtypes_never_fall_back_as_data(self):
        class SpecializedDataFailure(ValueError):
            pass

        for failure in (StateChangedError('Original owner changed'), SpecializedDataFailure('Not exact data error')):
            with self.subTest(error=type(failure).__name__), \
                    mock.patch.object(admission, 'freeze_private_json_with_alias_check', side_effect=failure), \
                    mock.patch.object(admission, '_frozen', side_effect=AssertionError('Swallowed owner/error custody')), \
                    self.assertRaises(type(failure)) as raised:
                admission.prepare_captured_request(self.repository, self.shift())
            self.assertIs(raised.exception, failure)
            self.assertEqual(self.canonical(), self.jobs)

    def test_private_projection_stale_original_proof_after_helper_cannot_be_renewed(self):
        original = admission.freeze_private_json_with_alias_check

        def changed_revision(value):
            frozen = original(value)
            self.repository.save({'settings': {prep_edits.KEY: self.jobs, 'theme_accent': '#abcdef'}})
            return frozen

        with mock.patch.object(admission, 'freeze_private_json_with_alias_check', new=changed_revision), \
                self.assertRaises(StateChangedError):
            admission.prepare_captured_request(self.repository, self.shift())
        self.assertEqual(self.canonical(), self.jobs)
        self.assertEqual(read_state(self.repository.path)['settings']['theme_accent'], '#abcdef')

    def test_zero_noop_scan_matches_old_native_transform_for_all_validated_semantic_cases(self):
        examples = []
        for first in (1, 2, 3, 4):
            for tempo in (128, 128.0, 128.01, 128.123, 128.125, 128.135, 1.005, 655.35):
                examples.append([[first, 0, tempo], [first % 4 + 1, 500, tempo]])
        examples.extend(([[3, 1, 128.0], [4, 20, 129.01], [1, 30, 127.99]],
                         [[1, 0, 128.0], [2, 0xffffffff, 128.0]]))
        for rows in examples:
            frozen = observe(rows).frozen_snapshot()
            with self.subTest(rows=rows):
                expected = prep_edits.grid_edit(frozen, 'shift', 0, 0.001, native=True) == frozen
                self.assertIs(admission._zero_shift_noop(frozen), expected)

    def test_zero_noop_precision_false_does_not_hide_later_native_continuity_error(self):
        examples = [[[1, 0, 128.123], [3, 500, 128.0]],
                    [[3, 0, 128.125], [4, 500, 128.0], [2, 1000, 128.0]],
                    [[4, 0, 128.0], [2, 500, 128.0]]]
        for rows in examples:
            frozen = observe(rows).frozen_snapshot()
            with self.subTest(rows=rows), self.assertRaises(WriteProofError) as old:
                prep_edits.grid_edit(frozen, 'shift', 0, 10, native=True)
            with self.assertRaises(WriteProofError) as new:
                admission._zero_shift_noop(frozen)
            self.assertEqual(str(new.exception), str(old.exception))

    def test_actual_selected_capture_keeps_full_schema_and_durable_proof_without_transform(self):
        with mock.patch.object(prep_edits, 'grid_edit', side_effect=AssertionError('Constructed zero transform')), \
                mock.patch.object(prep_edits, 'validate', wraps=prep_edits.validate) as validate, \
                mock.patch.object(self.repository, 'verify_selected_values',
                                  wraps=self.repository.verify_selected_values) as verify:
            selection = admission.capture_selection(self.capture, self.owner)
        self.assertTrue(validate.called)
        self.assertTrue(verify.called)
        self.assertTrue(selection.zero_shift_noop)
        self.assertIs(selection.witness.job, selection.frozen_job)
        self.assertIs(selection.witness.rows, selection.rows)
        self.owned.queue[0]['grid'][0][2] = 0
        with mock.patch.object(admission, '_zero_shift_noop', side_effect=AssertionError('Invalid row reached factscan')), \
                self.assertRaises(StateChangedError):
            admission.capture_selection(self.capture, self.owner)

    def test_fractional_saved_grid_capture_stays_eligible_but_zero_normalization_uses_original_fallback(self):
        current = deepcopy(self.jobs)
        for row in current[0]['grid']:
            row[2] = 128.123
        self.repository.save({'settings': {prep_edits.KEY: current}})
        self.owned = admission.prepare_owned_queue(deepcopy(current), self.repository)
        self.capture = admission.capture_queue(self.owned)
        with mock.patch.object(prep_edits, 'grid_edit', side_effect=AssertionError('Constructed zero transform')):
            selection = admission.capture_selection(self.capture, self.owner)
        self.assertFalse(selection.zero_shift_noop)
        self.assertEqual(admission.shift_gate(selection, 0, ()), 'fallback')


def json_bytes(value):
    import json
    return json.dumps(value, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode()


if __name__ == '__main__':
    unittest.main()

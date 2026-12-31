"""Closed prep updates preserve eager-patch limits and ordinary record recovery."""
from copy import copy, deepcopy
from dataclasses import is_dataclass, replace
import gc
import inspect
import json
import os
from pathlib import Path
import pickle
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import weakref

from soundbox import backup, prep_edits, state_io, state_records, state_repository
from soundbox.mutation_domain import FrozenDict, observe
from soundbox.prep_record_update import PrepRecordCommit, PrepRecordUpdate
from soundbox.state_io import StateChangedError
from soundbox.state_repository import InvalidState, StateCommit, StatePatch, StateRepository, read_state
from tests.test_grid_edit_intents import prep_job


KEY = ('settings', prep_edits.KEY)


def _gc_update_child(directory, boundary):
    """Force collection at actual registry allocation, in an owned child only."""
    gc.disable()
    repository = StateRepository(Path(directory) / 'library.json')
    jobs = [{'id': 'target', 'value': 0}, {'id': 'keep', 'value': 1}]
    repository.save({'settings': {prep_edits.KEY: jobs}})
    frozen = observe(jobs).frozen_snapshot()
    proof = repository.verify_selected_values({KEY + (1,): frozen[1]})
    values = [observe({'id': 'target', 'value': 2}).frozen_snapshot(), frozen[1]]
    update = repository.prepare_prep_record_update(values, changed_id='target', base=proof)
    assert type(update) is PrepRecordUpdate
    saved_bytes = repository.path.read_bytes()
    reference = weakref.ref(update)
    holder = [update]
    holder.append(holder)
    del holder, update
    assert reference() is not None
    events = []
    original_expire = repository._expire_prep_record_update

    def expire(update_id, weak):
        events.append(('callback', repository._compiled_record_lock.locked()))
        return original_expire(update_id, weak)

    repository._expire_prep_record_update = expire
    function = (StateRepository.prepare_prep_record_update if boundary == 'register'
                else StateRepository._clear_compiled_record_patches)
    lines, first = inspect.getsourcelines(function)
    pattern = (r'\{\s*update_id\s*:\s*entry\s*\}' if boundary == 'register'
               else r'replacement_updates.*=\s*\{\}\s*$')
    watched = [first + i for i, line in enumerate(lines) if re.search(pattern, line)]
    assert len(watched) == 1, 'Expected actual new registry allocation'
    fired = False

    def collect(code, line):
        nonlocal fired
        if line != watched[0]:
            return sys.monitoring.DISABLE
        if not fired:
            fired = True
            events.append(('allocation', repository._compiled_record_lock.locked()))
            gc.collect()
            events.append(('returned', reference() is None))
        return None

    previous = tuple(sys.monitoring.get_tool(value) for value in (3, 4))
    tool = next(value for value in (3, 4) if sys.monitoring.get_tool(value) is None)
    sys.monitoring.use_tool_id(tool, 'generated-prep-update-gc')
    sys.monitoring.register_callback(tool, sys.monitoring.events.LINE, collect)
    sys.monitoring.set_local_events(tool, function.__code__, sys.monitoring.events.LINE)
    try:
        if boundary == 'register':
            latest = repository.prepare_prep_record_update(values, changed_id='target', base=proof)
        else:
            repository._clear_compiled_record_patches()
    finally:
        sys.monitoring.set_local_events(tool, function.__code__, 0)
        sys.monitoring.register_callback(tool, sys.monitoring.events.LINE, None)
        sys.monitoring.free_tool_id(tool)
    assert previous == tuple(sys.monitoring.get_tool(value) for value in (3, 4))
    assert sys.monitoring.get_local_events(tool, function.__code__) == 0
    assert events == [('allocation', False), ('callback', False), ('returned', True)], events
    assert fired and reference() is None
    assert repository.path.read_bytes() == saved_bytes
    assert len(repository._prep_record_updates) == (1 if boundary == 'register' else 0)
    if boundary == 'clear':
        latest = repository.prepare_prep_record_update(values, changed_id='target', base=proof)
    result = repository.commit_prep_record_update(latest)
    assert repository.current_commit(result)
    assert read_state(repository.path)['settings'][prep_edits.KEY] == values
    assert not repository._prep_record_updates and not repository._compiled_record_patches
    print('UPDATE_GC ' + json.dumps(dict(events=events, boundary=boundary, committed=True)), flush=True)


class PrepRecordUpdates(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='prep-record-update-')))
        self.repository = StateRepository(self.root / 'live/library.json')
        self.seed()

    def seed(self, count=3):
        self.jobs = [prep_job('track-' + str(index)) for index in range(count)]
        self.repository.save({'settings': {prep_edits.KEY: self.jobs, 'theme_accent': '#1234ab'},
                              'unknown': {'ordered': [True, 1, 1.0, -0.0]}})
        self.frozen = observe(self.jobs).frozen_snapshot()
        self.proof = self.repository.verify_selected_values(
            {KEY + (i,): row for i, row in enumerate(self.frozen)}, missing=(KEY + (count,),))
        self.changed_id = self.jobs[min(1, count - 1)]['id']

    def values(self, *, remove=False):
        values = list(self.frozen)
        index = next(i for i, row in enumerate(values) if row['id'] == self.changed_id)
        if remove:
            values.pop(index)
        else:
            values[index] = observe(prep_edits.operation(self.jobs[index], 'grid', 'shift', 1)).frozen_snapshot()
        return values

    def prepare(self, values=None, *, repository=None, base=None, changed_id=None):
        return (repository or self.repository).prepare_prep_record_update(
            self.values() if values is None else values,
            changed_id=self.changed_id if changed_id is None else changed_id,
            base=self.proof if base is None else base)

    def saved(self):
        return read_state(self.repository.path)

    def registry_size(self):
        return len(self.repository._compiled_record_patches) + len(self.repository._prep_record_updates)

    def records(self):
        manifest = json.loads(self.repository.path.read_bytes())
        return {digest: (state_records.identity(state_records.record_path(self.repository.path, digest)),
                         state_records.record_path(self.repository.path, digest).read_bytes())
                for _position, digest in manifest['records'][prep_edits.KEY]['entries']}

    def test_eligible_update_avoids_full_patch_encoding_and_has_plain_future_readback(self):
        values = self.values()
        expected = json.loads(json.dumps(values))
        before = self.records()
        original_encode = state_repository._encode_patch_payload
        original_dumps = state_repository.json.dumps
        selected_encodings = []

        def only_empty_frame(rows, removed):
            self.assertEqual(rows, ((KEY, ()),))
            self.assertEqual(removed, ())
            return original_encode(rows, removed)

        def selected_only(value, *args, **kwargs):
            if type(value) is FrozenDict:
                self.assertIs(value, values[1])
                selected_encodings.append(id(value))
            return original_dumps(value, *args, **kwargs)

        with mock.patch.object(state_repository, '_encode_patch_payload', new=only_empty_frame), \
                mock.patch.object(state_repository.json, 'dumps', new=selected_only):
            update = self.prepare(values)
            self.assertIs(type(update), PrepRecordUpdate)
            self.assertEqual(selected_encodings, [id(values[1])])
            values.clear()
            commit = self.repository.commit_prep_record_update(update)
        self.assertIs(type(commit), PrepRecordCommit)
        self.assertTrue(self.repository.current_commit(commit))
        self.assertEqual(self.saved()['settings'][prep_edits.KEY], expected)
        after = self.records()
        self.assertEqual(len(before.keys() & after.keys()), 2)
        for digest in before.keys() & after.keys():
            self.assertEqual(before[digest], after[digest])
        proof, captured = self.repository.capture_selected_values((KEY + (1,),))
        self.assertTrue(self.repository.current_verification(proof))
        selected = captured[KEY + (1,)]
        self.assertIs(type(selected), dict)
        self.assertIs(type(selected['grid']), list)
        selected['grid'][0][1] += 50
        self.assertEqual(self.saved()['settings'][prep_edits.KEY], expected)
        self.assertEqual(self.registry_size(), 0)

    def test_replace_remove_and_last_job_empty_match_old_eager_intent(self):
        for count, remove in ((3, False), (3, True), (1, True)):
            self.seed(count)
            values = self.values(remove=remove)
            ordinary = self.repository.prepare_patch({KEY: values}, base=self.proof)
            expected = state_repository.apply_state_patch(self.saved(), *ordinary.edits())
            update = self.prepare(values)
            self.assertIs(type(update), PrepRecordUpdate)
            commit = self.repository.commit_prep_record_update(update)
            self.assertTrue(self.repository.current_commit(commit))
            self.assertEqual(self.saved(), expected)
            reopened = StateRepository(self.repository.path)
            self.assertEqual(reopened.load(), expected)

    def test_ordinary_patch_wire_detachment_copy_subclass_and_no_io_stay_unchanged(self):
        class DerivedPatch(StatePatch):
            pass

        values = self.values()
        expected_wire = json.dumps({'set': [[KEY, values]], 'remove': []},
                                   allow_nan=False, separators=(',', ':')).encode()
        with mock.patch.object(self.repository, '_identity', side_effect=AssertionError('Default prepare did IO')):
            patch = self.repository.prepare_patch({KEY: values})
        self.assertEqual(patch._payload, expected_wire)
        exposed = patch.edits()[0][KEY]
        exposed[0]['grid'][0][1] += 1
        self.assertEqual(patch._payload, expected_wire)
        for copier in (copy, deepcopy, replace):
            duplicate = copier(patch)
            self.assertIsNot(duplicate, patch)
            self.assertEqual(duplicate, patch)
        captured = self.repository.capture_patch_values(patch, (KEY,))
        captured[KEY].clear()
        amended = self.repository.amend_patch(patch, {('unknown',): {'ordinary': True}})
        self.assertEqual(amended.edits()[0][KEY], values)
        result = self.repository.commit_patch(DerivedPatch(amended._token, amended._payload))
        self.assertIs(type(result), StateCommit)
        self.assertIsInstance(result.patch, DerivedPatch)
        self.assertTrue(self.repository.current_commit(result))

    def test_public_old_record_patch_keeps_exact_eager_bytes_and_equal_copy_fallback(self):
        values = self.values()
        ordinary = self.repository.prepare_patch({KEY: values}, base=self.proof)
        patch = self.repository.prepare_record_list_patch(KEY, values, changed_id=self.changed_id, base=self.proof)
        self.assertIs(type(patch), StatePatch)
        self.assertEqual(patch._payload, ordinary._payload)
        self.assertEqual(patch.edits(), ordinary.edits())
        duplicate = replace(patch)
        decoded = []
        original = StatePatch.edits

        def edits(value):
            decoded.append(value)
            return original(value)

        with mock.patch.object(StatePatch, 'edits', new=edits):
            result = self.repository.commit_patch(duplicate)
        self.assertEqual(decoded, [duplicate])
        self.assertIs(result.patch, duplicate)

    def test_raw_legacy_cache_miss_and_changed_membership_keep_same_proof_eager_path(self):
        for cause in ('raw', 'observed', 'new_equal_owner', 'cache_miss', 'evicted',
                      'reordered', 'append', 'wrong_changed_id', 'legacy'):
            self.seed(36 if cause == 'evicted' else 3)
            values, repository, proof = self.values(), self.repository, self.proof
            changed_id = self.changed_id
            if cause == 'raw':
                values = json.loads(json.dumps(values))
            elif cause == 'observed':
                values = observe(values)
            elif cause == 'new_equal_owner':
                values[0] = observe(self.jobs[0]).frozen_snapshot()
            elif cause == 'cache_miss':
                repository._verification_leaves.clear()
            elif cause == 'reordered':
                values.reverse()
            elif cause == 'append':
                values.append(observe(prep_job('appended')).frozen_snapshot())
            elif cause == 'wrong_changed_id':
                changed_id = self.jobs[0]['id']
            elif cause == 'legacy':
                repository = StateRepository(self.root / 'legacy/library.json')
                repository.path.parent.mkdir(exist_ok=True)
                repository.path.write_text(json.dumps({'settings': {prep_edits.KEY: self.jobs}}))
                repository.load()
                proof = repository.verify_selected_values({KEY + (i,): row for i, row in enumerate(self.frozen)})
            with self.subTest(cause=cause):
                with mock.patch.object(repository, 'verify_selected_values',
                                       side_effect=AssertionError('Preparation renewed missing proof')):
                    update = self.prepare(values, repository=repository, base=proof, changed_id=changed_id)
                self.assertIs(type(update), StatePatch)
                self.assertIs(update._token, proof._token)
                self.assertEqual(update._payload, repository.prepare_record_list_patch(
                    KEY, values, changed_id=changed_id, base=proof)._payload)
                commit = repository.commit_prep_record_update(update)
                self.assertIs(type(commit), StateCommit)
                self.assertEqual(read_state(repository.path)['settings'][prep_edits.KEY], values)

    def test_old_patch_quota_thresholds_and_conservative_false_high_use_real_eager_limit(self):
        values = self.values()
        special = json.loads(json.dumps(values[1]))
        special['extra'] = {'unicode': '雪🎛', 'escapes': '\n\t"\\',
                            'numbers': [0, -0.0, 1, 1.0, 1e-8], 'order': {'z': 1, 'a': 2}}
        values[1] = observe(special).frozen_snapshot()
        old = self.repository.prepare_record_list_patch(KEY, values, changed_id=self.changed_id, base=self.proof)
        size = len(old._payload)
        for maximum in (size - 1, size, size + 1):
            with self.subTest(maximum=maximum), mock.patch.object(state_repository, '_MAX_STATE_BYTES', maximum):
                if maximum < size:
                    with self.assertRaises(InvalidState):
                        self.prepare(values)
                else:
                    update = self.prepare(values)
                    # Pretty canonical record costs can exceed the compact old
                    # wire at this limit; a high bound must preserve acceptance.
                    self.assertIs(type(update), StatePatch)
                    self.assertEqual(update._payload, old._payload)
                    self.assertIs(update._token, self.proof._token)
        result = self.repository.commit_prep_record_update(update)
        self.assertIs(type(result), StateCommit)
        self.assertEqual(self.saved()['settings'][prep_edits.KEY], values)
        self.assertEqual(json.dumps(self.saved()['settings'][prep_edits.KEY][1]['extra']),
                         json.dumps(special['extra']))

    def test_missing_or_untrusted_record_cost_falls_back_without_encoding_repair_or_new_proof(self):
        for bad in ('missing', 'short', 'negative', 'below_raw'):
            self.seed()
            values = self.values()
            manifest = json.loads(self.repository.path.read_bytes())
            digest = dict(manifest['records'][prep_edits.KEY]['entries'])['0']
            original = self.repository._record_epochs[digest]
            if bad == 'missing':
                del self.repository._record_epochs[digest]
            elif bad == 'short':
                self.repository._record_epochs[digest] = original[:5]
            else:
                self.repository._record_epochs[digest] = (*original[:5], -1 if bad == 'negative' else 0)
            with self.subTest(bad=bad):
                with mock.patch.object(self.repository, 'verify_selected_values',
                                       side_effect=AssertionError('Cost fallback renewed proof')):
                    update = self.prepare(values)
                self.assertIs(type(update), StatePatch)
                self.assertIs(update._token, self.proof._token)
                self.assertEqual(update.edits()[0][KEY], values)
            self.repository._record_epochs[digest] = original

    def test_bad_or_wrong_position_metadata_cannot_prove_old_wire_quota(self):
        for change in ('tuple_entries', 'wrong_position', 'missing_entry', 'invalid_digest'):
            self.seed()
            specification = self.repository._record_specs[prep_edits.KEY]
            original = deepcopy(specification)
            if change == 'tuple_entries':
                specification['entries'] = tuple(specification['entries'])
            elif change == 'wrong_position':
                specification['entries'][0][0] = '2'
            elif change == 'missing_entry':
                specification['entries'].pop()
            else:
                specification['entries'][0][1] = 'x' * 64
            with self.subTest(change=change):
                values = self.values()
                update = self.prepare(values)
                self.assertIs(type(update), StatePatch)
                self.assertIs(update._token, self.proof._token)
                self.assertEqual(update.edits()[0][KEY], values)
            self.repository._record_specs[prep_edits.KEY] = original

    def test_selected_codec_cannot_renew_a_proof_invalidated_during_preparation(self):
        original = state_repository.json.dumps
        changed = False

        def move_revision(value, *args, **kwargs):
            nonlocal changed
            result = original(value, *args, **kwargs)
            if type(value) is FrozenDict and not changed:
                changed = True
                self.repository.save({'unknown': {'newer': True}})
            return result

        with mock.patch.object(state_repository.json, 'dumps', new=move_revision), \
                self.assertRaises(StateChangedError):
            self.prepare()
        self.assertTrue(changed)
        self.assertEqual(self.registry_size(), 0)
        self.assertEqual(self.saved()['settings'][prep_edits.KEY], self.jobs)
        self.assertEqual(self.saved()['unknown'], {'newer': True})

    def test_selected_encode_refusal_preserves_old_error_shape_and_existing_live_capsule(self):
        first = self.prepare()
        values = self.values()
        selected = json.loads(json.dumps(values[1]))
        old_limit = sys.get_int_max_str_digits()
        # Bound this real JSON encoder refusal independently of interpreter
        # launch flags, restoring the process setting before any other case.
        try:
            sys.set_int_max_str_digits(640)
            selected['unknown_large_integer'] = 10 ** 1000
            values[1] = observe(selected).frozen_snapshot()
            self.assertIs(type(values[1]), FrozenDict)
            error = None
            try:
                self.prepare(values)
            except ValueError as caught:
                error = caught
        finally:
            sys.set_int_max_str_digits(old_limit)
        with self.subTest(boundary='ordinary_error_shape'):
            self.assertIsInstance(error, InvalidState)
        self.assertEqual(self.registry_size(), 1, 'Unissued preparation consumed a live capsule')
        result = self.repository.commit_prep_record_update(first)
        self.assertTrue(self.repository.current_commit(result))

    def test_selected_parse_failure_does_not_consume_existing_capsule_before_issuance(self):
        first = self.prepare()
        with mock.patch.object(state_repository.json, 'loads',
                               side_effect=ValueError('Generated private selected parse failure')), \
                self.assertRaisesRegex(ValueError, 'selected parse failure'):
            self.prepare()
        self.assertEqual(self.registry_size(), 1, 'Unissued private parse consumed a live capsule')
        result = self.repository.commit_prep_record_update(first)
        self.assertTrue(self.repository.current_commit(result))

    def test_opaque_types_are_exact_readonly_and_cannot_be_copied_or_serialized(self):
        update = self.prepare()
        self.assertFalse(is_dataclass(update))
        for name in ('patch', 'edits', 'recipe', 'values', '_payload'):
            self.assertFalse(hasattr(update, name), name)
        with self.assertRaises((TypeError, ValueError)):
            PrepRecordUpdate()
        for copier in (copy, deepcopy, pickle.dumps, replace):
            with self.subTest(copier=copier), self.assertRaises((TypeError, ValueError)):
                copier(update)
        with self.assertRaises((AttributeError, TypeError)):
            update.changed_id = 'tampered'
        commit = self.repository.commit_prep_record_update(update)
        self.assertFalse(is_dataclass(commit))
        self.assertFalse(hasattr(commit, 'patch'))
        with self.assertRaises((TypeError, ValueError)):
            PrepRecordCommit()
        for copier in (copy, deepcopy, pickle.dumps, replace):
            with self.subTest(copier=copier), self.assertRaises((TypeError, ValueError)):
                copier(commit)
        with self.assertRaises((AttributeError, TypeError)):
            commit.revision += 1

    def test_latest_shared_slot_evicts_new_capsules_but_old_victims_retain_wire_fallback(self):
        for old_first in (False, True):
            self.seed()
            if old_first:
                victim = self.repository.prepare_record_list_patch(KEY, self.values(),
                    changed_id=self.changed_id, base=self.proof)
                latest = self.prepare()
                self.assertEqual(self.registry_size(), 1)
                result = self.repository.commit_patch(victim)
                self.assertIs(result.patch, victim)
            else:
                victim = self.prepare()
                latest = self.repository.prepare_record_list_patch(KEY, self.values(),
                    changed_id=self.changed_id, base=self.proof)
                self.assertEqual(self.registry_size(), 1)
                before = self.repository.path.read_bytes()
                with self.assertRaises(StateChangedError):
                    self.repository.commit_prep_record_update(victim)
                self.assertEqual(self.repository.path.read_bytes(), before)
            self.assertEqual(self.registry_size(), 0)
            if old_first:
                with self.assertRaises(StateChangedError):
                    self.repository.commit_prep_record_update(latest)
            else:
                # Eviction removes acceleration, while ordinary wire remains
                # a complete current recipe after the rejected capsule attempt.
                result = self.repository.commit_prep_record_update(latest)
                self.assertIs(type(result), StateCommit)
        self.seed()
        victim, latest = self.prepare(), self.prepare()
        self.assertEqual(self.registry_size(), 1)
        with self.assertRaises(StateChangedError):
            self.repository.commit_prep_record_update(victim)
        with self.assertRaises(StateChangedError):
            self.repository.commit_prep_record_update(latest)

    def test_missing_consumed_and_foreign_capsules_cannot_retoken_or_consult_current_state(self):
        for action in ('missing', 'consumed', 'foreign'):
            self.seed()
            update = self.prepare()
            if action == 'missing':
                self.repository._clear_compiled_record_patches()
            elif action == 'consumed':
                self.repository.commit_prep_record_update(update)
            repository = self.repository
            if action == 'foreign':
                repository = StateRepository(self.root / 'foreign/library.json')
                repository.save({'settings': {prep_edits.KEY: self.jobs}})
            before = repository.path.read_bytes()
            with self.subTest(action=action), self.assertRaises(StateChangedError):
                repository.commit_prep_record_update(update)
            self.assertEqual(repository.path.read_bytes(), before)

    def test_unissued_exact_objects_and_issuer_or_class_tampering_refuse_without_writes(self):
        class DerivedUpdate(PrepRecordUpdate):
            __slots__ = ()

        for cause in ('unissued', 'issuer', 'class'):
            self.seed()
            update = self.prepare()
            if cause == 'unissued':
                update = object.__new__(PrepRecordUpdate)
            elif cause == 'issuer':
                object.__setattr__(update, '_issuer', object())
            else:
                object.__setattr__(update, '__class__', DerivedUpdate)
            before = self.repository.path.read_bytes()
            with self.subTest(cause=cause), self.assertRaises(StateChangedError):
                self.repository.commit_prep_record_update(update)
            self.assertEqual(self.repository.path.read_bytes(), before)
            self.assertEqual(self.registry_size(), 0)
        self.assertFalse(self.repository.current_commit(object.__new__(PrepRecordCommit)))

    def test_original_proof_revision_and_exact_affected_owner_cannot_be_renewed(self):
        values = self.values()
        proof = self.proof
        self.repository.save({'unknown': {'new_revision': True}})
        with self.assertRaises(StateChangedError):
            self.prepare(values, base=proof)
        self.seed()
        update = self.prepare()
        settings = self.repository._document['settings']
        before = settings[prep_edits.KEY]
        settings[prep_edits.KEY] = list(before)
        self.assertEqual(settings[prep_edits.KEY], before)
        saved_bytes = self.repository.path.read_bytes()
        with self.assertRaises(StateChangedError):
            self.repository.commit_prep_record_update(update)
        self.assertEqual(self.registry_size(), 0)
        self.assertEqual(self.repository.path.read_bytes(), saved_bytes)

    def test_load_save_restore_and_new_revision_fence_capsules_and_scalar_receipts(self):
        for action in ('load', 'save', 'restore'):
            self.seed()
            update = self.prepare()
            if action == 'load':
                self.repository.load()
            elif action == 'save':
                self.repository.save({'unknown': {'new': True}})
            else:
                selected = self.root / 'restore'
                selected.mkdir(exist_ok=True)
                (selected / 'library.json').write_text('{"unknown":{"restored":true}}')
                with self.assertRaisesRegex(ValueError, 'pending native edits'):
                    backup.restore_backup(self.repository.path.parent, selected)
                current = read_state(self.repository.path)
                current['unknown'] = {'restored': True}
                StateRepository(selected / 'library.json').save(current)
                backup.restore_backup(self.repository.path.parent, selected)
            with self.subTest(action=action), self.assertRaises(StateChangedError):
                self.repository.commit_prep_record_update(update)
            self.assertEqual(self.registry_size(), 0)
        self.repository.load()
        self.seed()
        result = self.repository.commit_prep_record_update(self.prepare())
        self.assertTrue(self.repository.current_commit(result))
        other = StateRepository(self.root / 'other/library.json')
        self.assertFalse(other.current_commit(result))
        self.repository.save({'unknown': {'later': True}})
        self.assertFalse(self.repository.current_commit(result))

    def test_storage_failure_consumes_capsule_but_fresh_original_request_can_retry(self):
        values = self.values()
        update = self.prepare(values)
        before = self.repository.path.read_bytes()
        with mock.patch.object(self.repository, '_save', side_effect=OSError('Generated full disk')), \
                self.assertRaisesRegex(OSError, 'full disk'):
            self.repository.commit_prep_record_update(update)
        self.assertEqual(self.registry_size(), 0)
        self.assertEqual(self.repository.path.read_bytes(), before)
        with self.assertRaises(StateChangedError):
            self.repository.commit_prep_record_update(update)
        self.assertTrue(self.repository.current_verification(self.proof))
        fresh = self.prepare(values)
        result = self.repository.commit_prep_record_update(fresh)
        self.assertTrue(self.repository.current_commit(result))
        self.assertEqual(self.saved()['settings'][prep_edits.KEY], values)

    def test_record_and_manifest_first_guards_still_refuse_without_publication(self):
        for drift in ('record', 'manifest'):
            self.seed()
            update = self.prepare()
            before = self.repository.path.read_bytes()
            record = None
            if drift == 'manifest':
                self.repository.path.write_bytes(before + b' ')
            else:
                digest = next(iter(self.records()))
                record = state_records.record_path(self.repository.path, digest)
                original = record.read_bytes()
                record.write_bytes(original + b' ')
            with self.subTest(drift=drift), self.assertRaises((ValueError, OSError)):
                self.repository.commit_prep_record_update(update)
            self.assertEqual(self.registry_size(), 0)
            self.assertEqual(self.repository.path.read_bytes(), before + (b' ' if drift == 'manifest' else b''))
            if record is not None:
                record.write_bytes(original)
            self.repository.load()

    def test_unselected_record_second_guard_is_fresh_before_publication(self):
        update = self.prepare()
        before = self.repository.path.read_bytes()
        manifest = json.loads(before)
        digest = dict(manifest['records'][prep_edits.KEY]['entries'])['0']
        record = state_records.record_path(self.repository.path, digest)
        payload = record.read_bytes()

        check = self.repository._check_existing

        def corrupt():
            check()
            self.assertGreaterEqual(guards.call_count, 1)
            record.write_bytes(payload + b' ')

        with mock.patch.object(self.repository, '_check_existing', side_effect=corrupt), \
                mock.patch.object(state_records, 'validate_epochs', wraps=state_records.validate_epochs) as guards, \
                self.assertRaises((ValueError, OSError)):
            self.repository.commit_prep_record_update(update)
        self.assertGreaterEqual(guards.call_count, 2)
        self.assertEqual(self.repository.path.read_bytes(), before)
        self.assertEqual(self.registry_size(), 0)

    def test_real_journal_failure_rolls_back_and_reload_fresh_update_recovers(self):
        values = self.values()
        update = self.prepare(values)
        before = self.saved()
        original = state_io.os.replace

        def fail(source, target):
            result = original(source, target)
            if (Path(source).parent == self.repository.area.journal
                    and Path(source).name.startswith('new-')
                    and Path(target) == self.repository.area.path('library.json')):
                raise OSError('Generated prep update publication failure')
            return result

        with mock.patch.object(state_io.os, 'replace', side_effect=fail), \
                self.assertRaisesRegex(OSError, 'publication failure'):
            self.repository.commit_prep_record_update(update)
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.registry_size(), 0)
        self.repository.load()
        with self.assertRaises(StateChangedError):
            self.repository.commit_prep_record_update(update)
        self.proof = self.repository.verify_selected_values(
            {KEY + (i,): row for i, row in enumerate(self.frozen)})
        result = self.repository.commit_prep_record_update(self.prepare(values))
        self.assertTrue(self.repository.current_commit(result))
        self.assertEqual(self.saved()['settings'][prep_edits.KEY], values)
        self.assertFalse(self.repository.area.journal.exists())
        self.assertFalse(self.repository.area.retired.exists())

    def test_backup_warning_receipt_and_postpublication_failure_keep_exact_custody(self):
        update = self.prepare()
        before = self.repository.path.read_bytes(), self.records()
        with mock.patch.object(self.repository, '_check_existing', side_effect=OSError('Generated read failure')), \
                self.assertRaisesRegex(OSError, 'Generated read failure'):
            self.repository.commit_prep_record_update(update)
        self.assertEqual((self.repository.path.read_bytes(), self.records()), before)
        self.assertEqual(self.registry_size(), 0)
        with self.assertRaises(StateChangedError):
            self.repository.commit_prep_record_update(update)
        update = self.prepare()
        with mock.patch.object(self.repository, 'backup') as snapshot:
            result = self.repository.commit_prep_record_update(update)
        snapshot.assert_not_called()
        self.assertIs(type(result), PrepRecordCommit)
        self.assertEqual(result.backup_warning, '')
        self.seed()
        values = self.values()
        update = self.prepare(values)
        with mock.patch.object(self.repository, '_published_identity',
                               side_effect=StateChangedError('Generated after-publication fault')), \
                self.assertRaisesRegex(StateChangedError, 'after-publication'):
            self.repository.commit_prep_record_update(update)
        self.assertEqual(self.registry_size(), 0)
        reopened = StateRepository(self.repository.path)
        self.assertEqual(reopened.load()['settings'][prep_edits.KEY], values)
        with self.assertRaises(StateChangedError):
            self.repository.commit_prep_record_update(update)

    def test_receipt_currentness_requires_exact_issued_type_and_does_no_io(self):
        result = self.repository.commit_prep_record_update(self.prepare())
        fake = type('Lookalike', (), dict(generation=result.generation, revision=result.revision,
                                         backup_warning=result.backup_warning))()
        with mock.patch.object(self.repository, '_identity', side_effect=AssertionError('Receipt did IO')):
            self.assertTrue(self.repository.current_commit(result))
            self.assertFalse(self.repository.current_commit(fake))
            self.assertFalse(self.repository.current_commit(None))

    def test_update_gc_and_scalar_receipt_do_not_retain_repository_or_record_graph(self):
        update = self.prepare()
        reference = weakref.ref(update)
        del update
        gc.collect()
        self.assertIsNone(reference())
        self.assertEqual(self.registry_size(), 0)
        repository = StateRepository(self.root / 'ephemeral/library.json')
        repository.save({'settings': {prep_edits.KEY: self.jobs}})
        frozen = observe(self.jobs).frozen_snapshot()
        proof = repository.verify_selected_values({KEY + (i,): row for i, row in enumerate(frozen)})
        values = list(frozen)
        values[1] = self.values()[1]
        update = repository.prepare_prep_record_update(values, changed_id=self.changed_id, base=proof)
        reference = weakref.ref(update)
        result = repository.commit_prep_record_update(update)
        repository_reference = weakref.ref(repository)
        del update, repository, values, frozen, proof
        gc.collect()
        self.assertIsNone(reference())
        self.assertIsNone(repository_reference())
        self.assertIs(type(result), PrepRecordCommit)
        self.assertEqual(set(name for name in dir(result) if not name.startswith('_')),
                         {'generation', 'revision', 'backup_warning'})
        repository = StateRepository(self.root / 'uncommitted/library.json')
        repository.save({'settings': {prep_edits.KEY: self.jobs}})
        frozen = observe(self.jobs).frozen_snapshot()
        proof = repository.verify_selected_values({KEY + (i,): row for i, row in enumerate(frozen)})
        values = list(frozen)
        values[1] = self.values()[1]
        live_update = repository.prepare_prep_record_update(values, changed_id=self.changed_id, base=proof)
        repository_reference = weakref.ref(repository)
        del repository, values, frozen, proof
        gc.collect()
        self.assertIsNone(repository_reference(), 'Opaque live update retained its owning repository')
        self.assertIs(type(live_update), PrepRecordUpdate)

    def test_gc_at_both_real_update_registry_allocations_returns_without_held_lock(self):
        project = Path(__file__).resolve().parents[1]
        command = ('from tests.test_prep_record_update import _gc_update_child; '
                   'import sys; _gc_update_child(sys.argv[1], sys.argv[2])')
        environment = {**os.environ, 'PYTHONPATH': str(project), 'PYTHONDONTWRITEBYTECODE': '1'}
        for boundary in ('register', 'clear'):
            with self.subTest(boundary=boundary):
                directory = self.root / ('gc-' + boundary)
                directory.mkdir()
                try:
                    child = subprocess.run([sys.executable, '-c', command, str(directory), boundary],
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        text=True, env=environment, cwd=project, timeout=5, check=False)
                except subprocess.TimeoutExpired:
                    self.fail('Owned generated child deadlocked at actual update registry allocation')
                self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
                rows = [json.loads(line.removeprefix('UPDATE_GC ')) for line in child.stdout.splitlines()
                        if line.startswith('UPDATE_GC ')]
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['boundary'], boundary)
                self.assertEqual(rows[0]['events'],
                                 [['allocation', False], ['callback', False], ['returned', True]])
                self.assertTrue(rows[0]['committed'])

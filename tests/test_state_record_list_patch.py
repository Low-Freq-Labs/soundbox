"""Prep record-list hints preserve ordinary eager patches and recovery guards."""
from copy import copy, deepcopy
from dataclasses import replace
import gc
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import weakref

from soundbox import backup, prep_edits, state_io, state_records, state_repository
from soundbox.mutation_domain import FrozenDict, observe
from soundbox.state_io import StateChangedError
from soundbox.state_repository import InvalidState, StatePatch, StateRepository, read_state
from tests.test_grid_edit_intents import prep_job


KEY = ('settings', prep_edits.KEY)


def _gc_registry_child(directory, boundary):
    """Collect at the real registry allocation, with an abandoned patch cycle.

    This is a bounded allocation-boundary fault, not a natural GC frequency
    claim. It watches the dictionary allocation itself rather than forcing
    collection at lock entry, which would also deadlock a corrected registry.
    """
    gc.disable()
    repository = StateRepository(Path(directory) / 'library.json')
    repository.save({'settings': {prep_edits.KEY: [{'id': 'target', 'value': 0},
                                                  {'id': 'keep', 'value': 1}]}})
    saved_bytes = repository.path.read_bytes()
    proof, captured = repository.capture_selected_values((KEY,))
    frozen = observe(captured[KEY]).frozen_snapshot()
    repository.verify_selected_values({KEY + (1,): frozen[1]})
    old_patch = repository.prepare_record_list_patch(KEY,
        [observe({'id': 'target', 'value': 2}).frozen_snapshot(), frozen[1]],
        changed_id='target', base=proof)
    assert len(repository._compiled_record_patches) == 1
    old_reference = weakref.ref(old_patch)
    holder = [old_patch]
    holder.append(holder)
    del holder, old_patch
    assert old_reference() is not None
    events = []
    original_expire = repository._expire_compiled_record_patch

    def expire(patch_id, reference):
        events.append(('callback', repository._compiled_record_lock.locked()))
        return original_expire(patch_id, reference)

    repository._expire_compiled_record_patch = expire
    function = (StateRepository.prepare_record_list_patch if boundary == 'register'
                else StateRepository._clear_compiled_record_patches)
    lines, first = inspect.getsourcelines(function)
    pattern = (r'\{\s*patch_id\s*:\s*entry\s*\}' if boundary == 'register'
               else r'^\s*replacement(?:\s*:[^=]+)?\s*=\s*\{\}\s*$')
    matches = [first + index for index, line in enumerate(lines)
               if re.search(pattern, line)]
    assert len(matches) == 1, 'Expected one actual registry dictionary allocation'
    watched = matches[0]
    fired = False

    def collect_at_allocation(code, line):
        nonlocal fired
        if line != watched:
            return sys.monitoring.DISABLE
        if not fired:
            fired = True
            events.append(('allocation', repository._compiled_record_lock.locked()))
            assert old_reference() is not None
            gc.collect()
            events.append(('returned', old_reference() is None))
        return None

    previous_tools = tuple(sys.monitoring.get_tool(value) for value in (3, 4))
    tool = next((value for value in (3, 4) if sys.monitoring.get_tool(value) is None), None)
    assert tool is not None
    sys.monitoring.use_tool_id(tool, 'generated-record-registry-gc')
    sys.monitoring.register_callback(tool, sys.monitoring.events.LINE, collect_at_allocation)
    sys.monitoring.set_local_events(tool, function.__code__, sys.monitoring.events.LINE)
    try:
        if boundary == 'register':
            new_patch = repository.prepare_record_list_patch(KEY,
                [observe({'id': 'target', 'value': 3}).frozen_snapshot(), frozen[1]],
                changed_id='target', base=proof)
        else:
            repository._clear_compiled_record_patches()
    finally:
        sys.monitoring.set_local_events(tool, function.__code__, 0)
        sys.monitoring.register_callback(tool, sys.monitoring.events.LINE, None)
        sys.monitoring.free_tool_id(tool)
    assert tuple(sys.monitoring.get_tool(value) for value in (3, 4)) == previous_tools
    assert sys.monitoring.get_local_events(tool, function.__code__) == 0
    assert fired and old_reference() is None
    assert events == [('allocation', False), ('callback', False), ('returned', True)], events
    boundary_hint_count = len(repository._compiled_record_patches)
    assert boundary_hint_count == (1 if boundary == 'register' else 0)
    assert repository.path.read_bytes() == saved_bytes
    if boundary == 'clear':
        new_patch = repository.prepare_record_list_patch(KEY,
            [observe({'id': 'target', 'value': 3}).frozen_snapshot(), frozen[1]],
            changed_id='target', base=proof)
    assert len(repository._compiled_record_patches) == 1
    assert new_patch._token is proof._token
    assert new_patch.edits()[0][KEY][0]['value'] == 3
    repository.commit_patch(new_patch)
    assert read_state(repository.path)['settings'][prep_edits.KEY][0]['value'] == 3
    assert not repository._compiled_record_patches
    print('GC_REGRESSION ' + json.dumps(dict(events=events, boundary=boundary,
        boundary_hint_count=boundary_hint_count, old_patch_retired=True,
        monitoring_released=True, pending_hint_before_commit=1, canonical_commit=True)), flush=True)


class StateRecordListPatches(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='compiled-prep-records-')))
        self.repository = StateRepository(self.root / 'live/library.json')
        self.seed()

    def seed(self, count=3):
        self.jobs = [prep_job('track-' + str(index)) for index in range(count)]
        self.repository.save({'settings': {prep_edits.KEY: self.jobs, 'theme_accent': '#1234ab'},
                              'unknown': {'ordered': [True, 1, 1.0, -0.0]}})
        self.frozen = observe(self.jobs).frozen_snapshot()
        self.proof = self.repository.verify_selected_values(
            {KEY + (index,): job for index, job in enumerate(self.frozen)},
            missing=(KEY + (count,),))
        self.changed_id = self.jobs[1]['id']

    def values(self, *, remove=False):
        result = list(self.frozen)
        if remove:
            result.pop(1)
        else:
            result[1] = observe(prep_edits.operation(self.jobs[1], 'grid', 'shift', 1)).frozen_snapshot()
        return result

    def hinted(self, values=None, *, path=KEY, changed_id=None, base=None):
        return self.repository.prepare_record_list_patch(path, self.values() if values is None else values,
            changed_id=changed_id or self.changed_id, base=base or self.proof)

    def hint_count(self):
        return len(self.repository._compiled_record_patches)

    def saved(self):
        return read_state(self.repository.path)

    def record_files(self):
        manifest = json.loads(self.repository.path.read_bytes())
        return {digest: (state_records.identity(state_records.record_path(self.repository.path, digest)),
                         state_records.record_path(self.repository.path, digest).read_bytes())
                for _key, digest in manifest['records'][prep_edits.KEY]['entries']}

    def commit_with_decode_count(self, patch):
        original = StatePatch.edits
        decoded = []

        def edits(value):
            decoded.append(value)
            return original(value)

        with mock.patch.object(StatePatch, 'edits', new=edits):
            commit = self.repository.commit_patch(patch)
        return commit, decoded

    def test_eager_wire_public_edits_capture_and_amend_are_ordinary_detached_values(self):
        values = self.values()
        ordinary = self.repository.prepare_patch({KEY: values}, base=self.proof)
        patch = self.hinted(values)
        self.assertIs(type(patch), StatePatch)
        self.assertEqual(patch._payload, ordinary._payload)
        self.assertEqual(patch.edits(), ordinary.edits())
        self.assertEqual(self.hint_count(), 1)
        exposed = patch.edits()[0][KEY]
        exposed[0]['grid'][0][1] += 100
        captured = self.repository.capture_patch_values(patch, (KEY, ('unknown',)))
        captured[KEY][0]['error'] = 'Caller mutation'
        captured[('unknown',)]['ordered'].append('caller')
        self.assertEqual(patch.edits(), ordinary.edits())
        amended = self.repository.amend_patch(patch, {('settings', 'view'): 'Added'})
        self.assertEqual(amended.edits()[0][KEY], values)
        self.assertEqual(amended.edits()[0][('settings', 'view')], 'Added')
        _commit, decoded = self.commit_with_decode_count(amended)
        self.assertTrue(decoded, 'Amendment must not borrow the old exact-object hint')
        self.assertEqual(self.saved()['unknown'], {'ordered': [True, 1, 1.0, -0.0]})

    def test_exact_hint_avoids_wire_decode_and_unselected_walks_but_checks_records(self):
        patch = self.hinted()
        before = self.record_files()
        original_same = state_repository._same_json
        unselected_walks = []

        def same(left, right):
            if (isinstance(left, dict) and left.get('id') in {self.jobs[0]['id'], self.jobs[2]['id']}
                    and left is not right):
                unselected_walks.append(left['id'])
            return original_same(left, right)

        with mock.patch.object(state_repository, '_same_json', new=same), \
                mock.patch.object(state_records, 'validate_epochs', wraps=state_records.validate_epochs) as guards:
            commit, decoded = self.commit_with_decode_count(patch)
        self.assertFalse(decoded)
        self.assertFalse(unselected_walks)
        self.assertGreaterEqual(guards.call_count, 2)
        self.assertTrue(self.repository.current_commit(commit))
        self.assertEqual(self.hint_count(), 0)
        after = self.record_files()
        for digest in before.keys() & after.keys():
            self.assertEqual(after[digest], before[digest])
        self.assertEqual(len(before.keys() - after.keys()), 1)
        self.assertEqual(len(after.keys() - before.keys()), 1)

    def test_middle_replace_and_remove_keep_exact_readback_and_plain_future_selected_capture(self):
        for remove in (False, True):
            self.seed()
            values = self.values(remove=remove)
            patch = self.hinted(values)
            self.assertEqual(self.hint_count(), 1)
            self.repository.commit_patch(patch)
            self.assertEqual(self.saved()['settings'][prep_edits.KEY], values)
            reopened = StateRepository(self.repository.path)
            self.assertEqual(reopened.load(), self.saved())
            if not remove:
                _proof, captured = self.repository.capture_selected_values((KEY + (1,),))
                selected = captured[KEY + (1,)]
                self.assertIs(type(selected), dict)
                self.assertNotIsInstance(selected, FrozenDict)
                self.assertIs(type(selected['grid']), list)
                self.assertIsNot(selected['grid'], values[1]['grid'])
                selected['grid'][0][1] += 100
                self.assertEqual(self.saved()['settings'][prep_edits.KEY], values)

    def test_equal_copies_replace_and_deepcopy_never_inherit_exact_object_sidecar(self):
        for copier in (copy, deepcopy, replace):
            self.seed()
            patch = self.hinted()
            other = copier(patch)
            self.assertIsNot(other, patch)
            self.assertEqual(other, patch)
            _commit, decoded = self.commit_with_decode_count(other)
            self.assertEqual(decoded, [other])
            self.assertEqual(self.hint_count(), 0)

    def test_active_payload_or_token_fingerprint_changes_refuse_and_drop_hint(self):
        for field in ('payload_changed', 'payload_equal_copy', 'token_foreign', 'token_equal_copy'):
            self.seed()
            patch = self.hinted()
            before = self.repository.path.read_bytes()
            if field == 'payload_changed':
                changed = self.repository.prepare_patch({('unknown',): {'tampered': True}}, base=self.proof)
                replacement = changed._payload
            elif field == 'payload_equal_copy':
                replacement = bytes(bytearray(patch._payload))
                self.assertEqual(replacement, patch._payload)
                self.assertIsNot(replacement, patch._payload)
            elif field == 'token_equal_copy':
                replacement = replace(patch._token)
                self.assertEqual(replacement, patch._token)
                self.assertIsNot(replacement, patch._token)
            else:
                other = StateRepository(self.root / 'foreign/library.json')
                other.save({'settings': {prep_edits.KEY: self.jobs}})
                replacement = other.prepare_patch({KEY: self.values()})._token
            object.__setattr__(patch, '_payload' if field.startswith('payload') else '_token', replacement)
            with self.subTest(field=field), self.assertRaises((StateChangedError, InvalidState)):
                self.repository.commit_patch(patch)
            self.assertEqual(self.hint_count(), 0)
            self.assertEqual(self.repository.path.read_bytes(), before)

    def test_copied_patch_with_different_payload_keeps_ordinary_wire_meaning(self):
        original = self.hinted()
        ordinary = self.repository.prepare_patch({('unknown',): {'copied': [1, 1.0, -0.0]}}, base=self.proof)
        changed = replace(original, _payload=ordinary._payload)
        _commit, decoded = self.commit_with_decode_count(changed)
        self.assertEqual(decoded, [changed])
        self.assertEqual(self.saved()['unknown'], {'copied': [1, 1.0, -0.0]})
        self.assertEqual(self.saved()['settings'][prep_edits.KEY], self.jobs)

    def test_active_hint_cannot_survive_change_from_exact_patch_class(self):
        class DerivedPatch(StatePatch):
            pass

        patch = self.hinted()
        before = self.repository.path.read_bytes()
        object.__setattr__(patch, '__class__', DerivedPatch)
        self.assertIs(type(patch), DerivedPatch)
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)
        self.assertEqual(self.hint_count(), 0)
        self.assertEqual(self.repository.path.read_bytes(), before)

    def test_missing_positive_cache_and_equal_new_frozen_owners_fall_back_at_same_proof(self):
        for cause in ('missing', 'equal_new_owner', 'key_order', 'eviction'):
            self.seed(36 if cause == 'eviction' else 3)
            values = self.values()
            if cause == 'missing':
                self.repository._verification_leaves.clear()
            elif cause == 'equal_new_owner':
                values[0] = observe(self.jobs[0]).frozen_snapshot()
            elif cause == 'key_order':
                values[0] = observe(dict(reversed(list(self.jobs[0].items())))).frozen_snapshot()
            with self.subTest(cause=cause):
                with mock.patch.object(self.repository, 'verify_selected_values',
                                       side_effect=AssertionError('Cache miss reverified instead of ordinary fallback')):
                    patch = self.hinted(values)
                self.assertEqual(self.hint_count(), 0)
                self.assertEqual(patch._token, self.proof._token)
                _commit, decoded = self.commit_with_decode_count(patch)
                self.assertEqual(decoded, [patch])
                self.assertEqual(self.saved()['settings'][prep_edits.KEY], values)

    def test_reorder_append_unknown_change_and_raw_rows_keep_ordinary_wire_path(self):
        for cause in ('reorder', 'append', 'wrong_id', 'raw', 'namespace'):
            self.seed()
            values = self.values()
            path, changed_id = KEY, self.changed_id
            if cause == 'reorder':
                values[0], values[2] = values[2], values[0]
            elif cause == 'append':
                values.append(observe(prep_job('new')).frozen_snapshot())
            elif cause == 'wrong_id':
                changed_id = self.jobs[0]['id']
            elif cause == 'raw':
                values = json.loads(json.dumps(values))
            else:
                path = ('settings', 'pending_metadata_edits')
            with self.subTest(cause=cause):
                patch = self.hinted(values, path=path, changed_id=changed_id)
                self.assertEqual(self.hint_count(), 0)
                self.assertEqual(patch._payload, self.repository.prepare_patch({path: values}, base=self.proof)._payload)
                _commit, decoded = self.commit_with_decode_count(patch)
                self.assertEqual(decoded, [patch])

    def test_tuple_subclass_path_keeps_ordinary_wire_but_never_receives_a_compiled_hint(self):
        class PublicPath(tuple):
            pass

        path = PublicPath(KEY)
        values = self.values()
        ordinary = self.repository.prepare_patch({path: values}, base=self.proof)
        patch = self.hinted(values, path=path)
        self.assertEqual(patch._payload, ordinary._payload)
        self.assertEqual(patch.edits(), ordinary.edits())
        self.assertEqual(self.hint_count(), 0)
        self.assertIs(patch._token, self.proof._token)
        _commit, decoded = self.commit_with_decode_count(patch)
        self.assertEqual(decoded, [patch])
        self.assertEqual(self.saved()['settings'][prep_edits.KEY], values)

    def test_gc_at_registry_allocation_retires_cyclic_patch_without_reentering_held_lock(self):
        project = Path(__file__).resolve().parents[1]
        command = ('from tests.test_state_record_list_patch import _gc_registry_child; '
                   'import sys; _gc_registry_child(sys.argv[1], sys.argv[2])')
        environment = {**os.environ, 'PYTHONPATH': str(project), 'PYTHONDONTWRITEBYTECODE': '1'}
        # subprocess.run owns, kills on timeout and reaps only this generated
        # Python child; it cannot discover or terminate another application.
        for boundary in ('register', 'clear'):
            with self.subTest(boundary=boundary):
                root = self.root / ('gc-child-' + boundary)
                root.mkdir()
                try:
                    child = subprocess.run([sys.executable, '-c', command, str(root), boundary],
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        text=True, env=environment, cwd=project, timeout=5, check=False)
                except subprocess.TimeoutExpired:
                    self.fail('Owned generated child deadlocked at actual registry allocation / weak callback')
                self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
                receipts = [json.loads(line.removeprefix('GC_REGRESSION ')) for line in child.stdout.splitlines()
                            if line.startswith('GC_REGRESSION ')]
                self.assertEqual(len(receipts), 1)
                self.assertEqual(receipts[0]['events'],
                                 [['allocation', False], ['callback', False], ['returned', True]])
                self.assertEqual(receipts[0]['boundary'], boundary)
                self.assertEqual(receipts[0]['boundary_hint_count'], 1 if boundary == 'register' else 0)
                self.assertTrue(receipts[0]['old_patch_retired'])
                self.assertTrue(receipts[0]['monitoring_released'])
                self.assertTrue(receipts[0]['canonical_commit'])
                self.assertEqual(receipts[0]['pending_hint_before_commit'], 1)

    def test_latest_eligible_hint_evicts_only_prior_acceleration_and_both_recipes_keep_wire(self):
        for latest in (False, True):
            self.seed()
            values = self.values()
            first = self.hinted(values)
            second = self.hinted(values)
            self.assertIsNot(first, second)
            self.assertEqual(first, second)
            self.assertEqual(self.hint_count(), 1)
            chosen = second if latest else first
            _commit, decoded = self.commit_with_decode_count(chosen)
            self.assertEqual(decoded, [] if latest else [first])
            self.assertEqual(self.hint_count(), 0)
            self.assertEqual(self.saved()['settings'][prep_edits.KEY], values)

    def test_patch_gc_and_repository_gc_do_not_retain_each_other(self):
        patch = self.hinted()
        reference = weakref.ref(patch)
        del patch
        gc.collect()
        self.assertIsNone(reference())
        self.assertEqual(self.hint_count(), 0)
        repository = StateRepository(self.root / 'ephemeral/library.json')
        repository.save({'settings': {prep_edits.KEY: self.jobs}})
        frozen = observe(self.jobs).frozen_snapshot()
        proof = repository.verify_selected_values({KEY + (i,): v for i, v in enumerate(frozen)})
        values = list(frozen)
        values[1] = self.values()[1]
        patch = repository.prepare_record_list_patch(KEY, values, changed_id=self.changed_id, base=proof)
        self.assertEqual(len(repository._compiled_record_patches), 1)
        repository_ref = weakref.ref(repository)
        del repository
        gc.collect()
        self.assertIsNone(repository_ref())
        self.assertIsInstance(patch, StatePatch)

    def test_load_direct_save_foreign_commit_and_restore_cannot_keep_or_renew_hint(self):
        for action in ('load', 'save', 'foreign', 'restore'):
            self.seed()
            patch = self.hinted()
            if action == 'load':
                self.repository.load()
            elif action == 'save':
                self.repository.save({'unknown': {'later': True}})
            elif action == 'foreign':
                other = StateRepository(self.repository.path)
                other.load()
                with self.assertRaises(StateChangedError):
                    other.commit_patch(patch)
                # The owning repository must still fence the attempted patch.
                self.repository.save({})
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
                self.repository.commit_patch(patch)
            self.assertEqual(self.hint_count(), 0)

    def test_early_storage_failure_discards_hint_and_same_current_patch_retries_as_ordinary(self):
        patch = self.hinted()
        before = self.repository.path.read_bytes()
        with mock.patch.object(self.repository, '_save', side_effect=OSError('Generated before-write failure')), \
                self.assertRaisesRegex(OSError, 'before-write'):
            self.repository.commit_patch(patch)
        self.assertEqual(self.hint_count(), 0)
        self.assertEqual(self.repository.path.read_bytes(), before)
        _commit, decoded = self.commit_with_decode_count(patch)
        self.assertEqual(decoded, [patch])

    def test_public_observer_and_original_outer_list_cannot_mutate_compiled_candidate(self):
        values = self.values()
        expected = json.loads(json.dumps(values))
        patch = self.hinted(values)
        exposed = patch.edits()[0][KEY]
        exposed[0]['grid'][0][1] += 200
        values.clear()
        captured = self.repository.capture_patch_values(patch, (KEY,))
        captured[KEY][1]['error'] = 'Public observer changed'
        self.assertEqual(self.hint_count(), 1)
        _commit, decoded = self.commit_with_decode_count(patch)
        self.assertFalse(decoded)
        self.assertEqual(self.saved()['settings'][prep_edits.KEY], expected)

    def test_legacy_inline_and_observed_rows_use_ordinary_patch_without_new_authority(self):
        current = self.repository
        legacy = StateRepository(self.root / 'legacy/library.json')
        legacy.path.parent.mkdir(exist_ok=True)
        legacy.path.write_text(json.dumps({'settings': {prep_edits.KEY: self.jobs}}))
        legacy.load()
        frozen = observe(self.jobs).frozen_snapshot()
        proof = legacy.verify_selected_values({KEY + (i,): row for i, row in enumerate(frozen)})
        values = list(frozen)
        values[1] = self.values()[1]
        patch = legacy.prepare_record_list_patch(KEY, values, changed_id=self.changed_id, base=proof)
        self.assertEqual(len(legacy._compiled_record_patches), 0)
        self.assertEqual(patch._payload, legacy.prepare_patch({KEY: values}, base=proof)._payload)
        self.assertTrue(legacy.current_verification(proof))
        legacy.commit_patch(patch)
        self.assertEqual(read_state(legacy.path)['settings'][prep_edits.KEY], values)
        observed = observe(self.values())
        patch = current.prepare_record_list_patch(KEY, observed,
            changed_id=self.changed_id, base=self.proof)
        self.assertEqual(self.hint_count(), 0)
        _commit, decoded = self.commit_with_decode_count(patch)
        self.assertEqual(decoded, [patch])

    def test_explicit_encoder_boundary_never_receives_private_canonical_anchors(self):
        values = self.values()
        expected = json.loads(json.dumps(values))
        private_rows = self.repository._document['settings'][prep_edits.KEY]
        original = state_repository._encode_patch_payload
        exposed = []

        def encode(rows, removed):
            self.assertEqual(tuple(path for path, _value in rows), (KEY,))
            public_rows = rows[0][1]
            self.assertEqual(len(public_rows), len(values))
            for index, row in enumerate(public_rows):
                self.assertIs(row, values[index])
                self.assertIs(type(row), FrozenDict)
                self.assertTrue(all(row is not private for private in private_rows))
            exposed.append(public_rows)
            return original(rows, removed)

        with mock.patch.object(state_repository, '_encode_patch_payload', new=encode):
            patch = self.hinted(values)
        self.assertEqual(len(exposed), 1)
        if type(exposed[0]) is list:
            exposed[0].clear()
        values.clear()
        self.repository.commit_patch(patch)
        self.assertEqual(self.saved()['settings'][prep_edits.KEY], expected)

    def test_changed_public_prepare_return_never_compiles_a_different_eager_wire_intention(self):
        original = self.repository.prepare_patch
        returned = []
        before = self.repository.path.read_bytes()

        def prepare(replacements, removals=(), *, base=None):
            ordinary = original(replacements, removals, base=base)
            different = original({('unknown',): {'public_return': [True, 1, 1.0]}}, base=base)
            changed = replace(ordinary, _payload=different._payload)
            self.assertIs(changed._token, self.proof._token)
            returned.append(changed)
            return changed

        try:
            with mock.patch.object(self.repository, 'prepare_patch', new=prepare):
                patch = self.hinted()
        except StateChangedError:
            self.assertEqual(self.repository.path.read_bytes(), before)
            self.assertEqual(self.hint_count(), 0)
        else:
            replacements, removals = patch.edits()
            expected = state_repository.apply_state_patch(self.saved(), replacements, removals)
            self.repository.commit_patch(patch)
            self.assertEqual(self.saved(), expected,
                             'A compiled candidate must never contradict its ordinary eager patch bytes')

    def test_equal_replacement_of_private_affected_namespace_cannot_use_existing_hint(self):
        patch = self.hinted()
        settings = self.repository._document['settings']
        original = settings[prep_edits.KEY]
        settings[prep_edits.KEY] = list(original)
        self.assertEqual(settings[prep_edits.KEY], original)
        self.assertIsNot(settings[prep_edits.KEY], original)
        before = self.repository.path.read_bytes()
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)
        self.assertEqual(self.hint_count(), 0)
        self.assertEqual(self.repository.path.read_bytes(), before)

    def test_real_journal_write_failure_rolls_back_and_fresh_reload_retry_preserves_records(self):
        values = self.values()
        patch = self.hinted(values)
        before = self.saved()
        original = state_io.os.replace

        def fail(source, target):
            result = original(source, target)
            if (Path(source).parent == self.repository.area.journal
                    and Path(source).name.startswith('new-')
                    and Path(target) == self.repository.area.path('library.json')):
                raise OSError('Generated record-list publication failure')
            return result

        with mock.patch.object(state_io.os, 'replace', side_effect=fail), \
                self.assertRaisesRegex(OSError, 'record-list publication'):
            self.repository.commit_patch(patch)
        self.assertEqual(self.hint_count(), 0)
        self.assertEqual(read_state(self.repository.path), before)
        self.repository.load()
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)
        proof = self.repository.verify_selected_values({KEY + (i,): v for i, v in enumerate(self.frozen)})
        retry = self.repository.prepare_record_list_patch(KEY, values, changed_id=self.changed_id, base=proof)
        self.repository.commit_patch(retry)
        self.assertEqual(self.saved()['settings'][prep_edits.KEY], values)
        self.assertFalse(self.repository.area.journal.exists())
        self.assertFalse(self.repository.area.retired.exists())

    def test_failed_state_check_and_postpublication_fault_keep_ordinary_completion_custody(self):
        patch = self.hinted()
        before = self.saved()
        with mock.patch.object(self.repository, '_check_existing', side_effect=OSError('Generated read failure')):
            with self.assertRaisesRegex(OSError, 'Generated read failure'):
                self.repository.commit_patch(patch)
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.hint_count(), 0)
        self.seed()
        values = self.values()
        patch = self.hinted(values)
        with mock.patch.object(self.repository, '_published_identity',
                               side_effect=StateChangedError('Generated after-publication fault')), \
                self.assertRaisesRegex(StateChangedError, 'after-publication'):
            self.repository.commit_patch(patch)
        self.assertEqual(self.hint_count(), 0)
        reopened = StateRepository(self.repository.path)
        self.assertEqual(reopened.load()['settings'][prep_edits.KEY], values)
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)

    def test_record_and_manifest_drift_still_refuse_before_publication(self):
        for drift in ('record', 'manifest'):
            self.seed()
            patch = self.hinted()
            if drift == 'manifest':
                self.repository.path.write_bytes(self.repository.path.read_bytes() + b' ')
            else:
                digest = next(iter(self.record_files()))
                record = state_records.record_path(self.repository.path, digest)
                record.write_bytes(record.read_bytes() + b' ')
            with self.subTest(drift=drift), self.assertRaises((ValueError, OSError)):
                self.repository.commit_patch(patch)
            self.assertEqual(self.hint_count(), 0)
            # A corrupt record belongs to this disposable test only.
            if drift == 'record':
                record.write_bytes(record.read_bytes()[:-1])
            self.repository.load()

    def test_unselected_record_drift_at_second_guard_refuses_compiled_publication(self):
        patch = self.hinted()
        before = self.repository.path.read_bytes()
        manifest = json.loads(before)
        digest = dict(manifest['records'][prep_edits.KEY]['entries'])['0']
        record = state_records.record_path(self.repository.path, digest)
        payload = record.read_bytes()
        def corrupt():
            record.write_bytes(payload + b' ')

        with mock.patch.object(self.repository, '_check_existing', side_effect=corrupt), \
                mock.patch.object(state_records, 'validate_epochs', wraps=state_records.validate_epochs) as guards, \
                self.assertRaises((ValueError, OSError)):
            self.repository.commit_patch(patch)
        self.assertGreaterEqual(guards.call_count, 2)
        self.assertEqual(self.repository.path.read_bytes(), before)
        self.assertEqual(record.read_bytes(), payload + b' ')
        self.assertEqual(self.hint_count(), 0)

    def test_default_admission_no_io_integer_path_guard_and_eager_patch_quota_are_unchanged(self):
        with mock.patch.object(self.repository.area, 'lock', None), \
                mock.patch.object(self.repository, '_identity', side_effect=AssertionError('Default admission IO')):
            ordinary = self.repository.prepare_patch({('unknown',): {'detached': [True, 1, 1.0]}})
        self.assertEqual(ordinary.edits()[0][('unknown',)], {'detached': [True, 1, 1.0]})
        with self.assertRaises(InvalidState):
            self.repository.prepare_patch({KEY + (1,): self.jobs[1]})
        before = self.repository.path.read_bytes()
        with mock.patch.object(state_repository, '_MAX_STATE_BYTES', 1), self.assertRaises(InvalidState):
            self.hinted()
        self.assertEqual(self.hint_count(), 0)
        self.assertEqual(self.repository.path.read_bytes(), before)

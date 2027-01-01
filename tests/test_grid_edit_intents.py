"""Exact immutable GUI jobs must earn their own canonical grid witness.

These proof-only tests use real disposable repositories. They neither activate
the sparse prep lane nor exercise transform math, playback or native writers.
"""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from uuid import uuid4

from soundbox import backup, grid_edit_intents as intents, prep_edits, state_records
from soundbox.mutation_domain import FrozenDict, FrozenList, observe
from soundbox.state_io import StateChangedError
from soundbox.state_repository import StateRepository, read_state


def prep_job(track='selected'):
    base = dict(version=2, id=str(uuid4()), track_id=track,
        path='/generated/' + track + '.wav', source='/generated/master.db', library_id='fixture',
        epoch=[1, 2, 20, 4, 5], sha256='a' * 64, duration=10800, native_ready=True,
        grid=[[1, 0, 120], [2, 500, 120]], cues=[], operations=[], prepared=None, error='',
        native_id=track + '-native', source_uuid=str(uuid4()), native_path='/raw/' + track + '.wav')
    return prep_edits.operation(base, 'grid', 'shift', 1)


class DurableGridWitnesses(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='grid-witness-')))
        self.job = prep_job()
        self.other = prep_job('other')
        self.repository = StateRepository(self.root / 'state/library.json')
        self.repository.save({'settings': {prep_edits.KEY: [self.job, self.other], 'theme_accent': 'white'}})
        self.frozen = observe(self.job).frozen_snapshot()
        self.owner = self.make_owner(self.repository, self.job)
        self.selector = self.make_selector(self.job)

    @staticmethod
    def make_owner(repository, job, **changes):
        values = dict(repository=repository, repository_generation=repository.generation,
            area_generation=repository.area.generation, source='/generated/master.db',
            source_kind='rekordbox-db', library_id='fixture', source_session=object(), selected_load=object(),
            track_id=job['track_id'], path=job['path'], native_id=job.get('native_id', ''),
            track_uuid=job.get('source_uuid', ''), native_path=job.get('native_path', ''))
        return intents.GridOwner(**{**values, **changes})

    @staticmethod
    def make_selector(job, index=0, **changes):
        values = dict(path=('settings', prep_edits.KEY, index), job_id=job['id'],
            track_id=job['track_id'], source=job['source'], library_id=job['library_id'],
            native_id=job.get('native_id', ''), track_uuid=job.get('source_uuid', ''),
            native_path=job.get('native_path', ''),
            operation_prefix=tuple((op['id'], op['before'], op['after']) for op in job['operations']))
        return intents.GridSelector(**{**values, **changes})

    def bind(self, *, repository=None, selector=None, job=None, owner=None):
        return intents.bind_durable_grid(repository or self.repository,
            selector or self.selector, self.frozen if job is None else job, owner or self.owner)

    def current(self, witness, *, owner=None, job=None):
        return intents.grid_witness_current(witness, owner or self.owner,
            current_job=self.frozen if job is None else job)

    def reverify(self, witness, *, owner=None, job=None):
        return intents.reverify_durable_grid(witness, current_owner=owner or self.owner,
            current_job=self.frozen if job is None else job)

    def snapshot(self):
        return {str(path.relative_to(self.root)): path.read_bytes()
            for path in self.root.rglob('*') if path.is_file()}

    def test_factory_verifies_same_whole_frozen_job_and_retains_exact_grid_reference(self):
        before = self.snapshot()
        with mock.patch.object(self.repository, 'verify_selected_values',
                               wraps=self.repository.verify_selected_values) as verified:
            witness = self.bind()
        self.assertEqual(verified.call_count, 1)
        expected = verified.call_args.args[0]
        self.assertEqual(tuple(expected), (self.selector.path,))
        self.assertIs(expected[self.selector.path], self.frozen)
        self.assertIs(witness.job, self.frozen)
        self.assertIs(witness.rows, self.frozen['grid'])
        self.assertIs(witness.selector, self.selector)
        self.assertIs(witness.owner, self.owner)
        self.assertEqual(witness.origin, 'durable')
        self.assertEqual(witness.grid_digest, prep_edits.digest(self.job['grid']))
        self.assertTrue(self.current(witness))
        self.assertTrue(self.repository.current_verification(witness.verification))
        self.assertEqual(self.snapshot(), before)

    def test_legacy_inline_json_earns_same_exact_witness_without_record_epochs(self):
        path = self.root / 'inline/library.json'
        path.parent.mkdir()
        path.write_text(json.dumps({'settings': {prep_edits.KEY: [self.job]}}))
        repository = StateRepository(path)
        repository.load()
        owner = self.make_owner(repository, self.job)
        witness = self.bind(repository=repository, owner=owner)
        self.assertTrue(self.current(witness, owner=owner))
        self.assertIs(witness.rows, self.frozen['grid'])
        self.assertEqual(repository._record_epochs, {})
        self.assertFalse((path.parent / state_records.DIRECTORY).exists())

    def test_local_v1_empty_serialized_source_keeps_actual_session_owner(self):
        local = deepcopy(self.job)
        local.update(version=1, native_ready=False, source='', library_id='')
        for key in ('native_id', 'source_uuid', 'native_path'):
            local.pop(key)
        prep_edits.validate([local])
        self.repository.save({'settings': {prep_edits.KEY: [local]}})
        frozen = observe(local).frozen_snapshot()
        selector = self.make_selector(local)
        owner = self.make_owner(self.repository, local, source='/generated/library.xml',
            source_kind='xml', library_id='')
        witness = self.bind(selector=selector, job=frozen, owner=owner)
        self.assertTrue(self.current(witness, owner=owner, job=frozen))
        self.assertEqual(witness.job['source'], '')
        self.assertEqual(witness.owner.source, '/generated/library.xml')
        departed = replace(owner, source_session=object())
        self.assertFalse(self.current(witness, owner=departed, job=frozen))

    def test_wrong_setting_index_job_and_exact_operation_prefix_cannot_issue_proof(self):
        bad = [dict(path=('settings', 'theme_accent')), dict(path=('settings', prep_edits.KEY, True)),
            dict(path=('settings', prep_edits.KEY, -1)), dict(path=('settings', prep_edits.KEY, 1)),
            dict(job_id=self.other['id']), dict(track_id='other'), dict(source='/foreign/master.db'),
            dict(library_id='foreign'), dict(native_id='same-local-different-native'),
            dict(track_uuid=str(uuid4())), dict(native_path='/other/raw.wav'),
            dict(operation_prefix=()),
            dict(operation_prefix=((str(uuid4()), 'b' * 64, 'c' * 64),))]
        before = self.snapshot()
        for changes in bad:
            with self.subTest(selector=changes), self.assertRaises((ValueError, StateChangedError)):
                self.bind(selector=replace(self.selector, **changes))
        self.assertEqual(self.snapshot(), before)

    def test_plain_observed_and_shallow_frozen_descendants_refuse_without_durable_adoption(self):
        shallow = dict.__new__(FrozenDict)
        dict.update(shallow, deepcopy(self.job))
        altered = observe({**self.job, 'grid': [[1, 1, 119], [2, 501, 119]]}).frozen_snapshot()
        invalid = [deepcopy(self.job), observe(self.job), shallow, altered]
        before = self.snapshot()
        for candidate in invalid:
            with self.subTest(type=type(candidate)), self.assertRaises((ValueError, StateChangedError)):
                self.bind(job=candidate)
        self.assertEqual(self.snapshot(), before)

    def test_later_alias_mutation_preserves_admitted_rows_but_new_gui_owner_loses_witness(self):
        raw = deepcopy(self.job)
        observed = observe(raw)
        frozen = observed.frozen_snapshot()
        witness = self.bind(job=frozen)
        raw['grid'][0][2] = 119
        observed['grid'][0][2] = 118
        self.assertEqual(witness.rows, self.job['grid'])
        self.assertTrue(self.current(witness, job=frozen))
        self.assertFalse(self.current(witness, job=observed.frozen_snapshot()))
        with self.assertRaises(TypeError):
            witness.rows[0][2] = 117
        with self.assertRaises(TypeError):
            witness.job['error'] = 'later'
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY][0], self.job)

    def test_currentness_and_reverify_require_actual_same_gui_job_and_grid_owner(self):
        witness = self.bind()
        equal_new_job = observe(self.job).frozen_snapshot()
        same_grid_new_header = dict.__new__(FrozenDict)
        dict.update(same_grid_new_header, {**self.frozen, 'error': 'newer header'})
        changed_grid = observe({**self.job, 'grid': [[1, 1, 119], [2, 501, 119]]}).frozen_snapshot()
        for job in (equal_new_job, same_grid_new_header, changed_grid, deepcopy(self.job)):
            with self.subTest(job=job['error']):
                self.assertFalse(self.current(witness, job=job))
                with self.assertRaises((ValueError, StateChangedError)):
                    self.reverify(witness, job=job)
        self.assertIs(same_grid_new_header['grid'], witness.rows)
        self.assertIsNot(equal_new_job['grid'], witness.rows)
        self.assertTrue(self.current(witness))

    def test_current_owner_check_has_no_row_walk_serialization_lock_or_filesystem_work(self):
        witness = self.bind()
        original_iter = FrozenList.__iter__
        original_item = FrozenList.__getitem__
        grids = (witness.rows, *tuple(witness.rows))

        def forbid_rows(value):
            if any(value is row for row in grids):
                raise AssertionError('GUI currentness visited a beat row')

        def iteration(value):
            forbid_rows(value)
            return original_iter(value)

        def item(value, index):
            forbid_rows(value)
            return original_item(value, index)

        class ForbiddenLock:
            def __enter__(self):
                raise AssertionError('GUI currentness took the canonical lock')
            def __exit__(self, *_args):
                pass

        with mock.patch.object(FrozenList, '__iter__', iteration), \
                mock.patch.object(FrozenList, '__getitem__', item), \
                mock.patch.object(self.repository.area, 'lock', ForbiddenLock()), \
                mock.patch.object(Path, 'open', side_effect=AssertionError('GUI IO')), \
                mock.patch.object(Path, 'stat', side_effect=AssertionError('GUI stat')), \
                mock.patch.object(Path, 'lstat', side_effect=AssertionError('GUI lstat')), \
                mock.patch.object(json, 'dumps', side_effect=AssertionError('GUI encoding')), \
                mock.patch.object(prep_edits, 'digest', side_effect=AssertionError('GUI grid hashing')):
            self.assertTrue(self.current(witness))

    def test_ordinary_revision_reverify_uses_original_exact_frozen_expectation(self):
        witness = self.bind()
        self.repository.save({'settings': {prep_edits.KEY: [self.job, self.other], 'theme_accent': 'new'}})
        self.assertFalse(self.current(witness))
        before = self.snapshot()
        with mock.patch.object(self.repository, 'verify_selected_values',
                               wraps=self.repository.verify_selected_values) as verified:
            renewed = self.reverify(witness)
        self.assertIsNot(renewed, witness)
        self.assertIs(renewed.job, witness.job)
        self.assertIs(renewed.rows, witness.rows)
        self.assertIs(renewed.selector, witness.selector)
        self.assertIs(verified.call_args.args[0][self.selector.path], witness.job)
        self.assertFalse(self.current(witness))
        self.assertTrue(self.current(renewed))
        self.assertEqual(self.snapshot(), before)

    def test_selected_grid_header_same_id_replacement_and_shifted_index_refuse_reverify(self):
        variants = []
        for changes in ({'grid': [[1, 1, 119], [2, 501, 119]]}, {'error': 'new canonical error'},
                        {'id': str(uuid4())}, {'source_uuid': str(uuid4())}, {'sha256': 'b' * 64}):
            variants.append([{**self.job, **changes}, self.other])
        reordered = deepcopy(self.job)
        reordered['operations'][0]['id'] = str(uuid4())
        variants.extend(([reordered, self.other], [self.other, self.job]))
        for jobs in variants:
            with self.subTest(jobs=jobs[0]['id']):
                self.repository.save({'settings': {prep_edits.KEY: [self.job, self.other]}})
                witness = self.bind()
                prep_edits.validate(jobs)
                self.repository.save({'settings': {prep_edits.KEY: jobs}})
                before = self.snapshot()
                self.assertFalse(self.current(witness))
                with self.assertRaises(StateChangedError):
                    self.reverify(witness)
                self.assertEqual(self.snapshot(), before)

    def test_source_session_load_and_repository_identity_are_independent_owner_fences(self):
        witness = self.bind()
        replacement = StateRepository(self.repository.path)
        replacement.load()
        changes = [dict(source_session=object()), dict(selected_load=object()), dict(repository=replacement),
            dict(repository_generation=self.owner.repository_generation + 1),
            dict(area_generation=self.owner.area_generation + 1), dict(source='/generated/B/master.db'),
            dict(source_kind='xml'), dict(library_id='B'), dict(track_id='other'),
            dict(path='/generated/replaced.wav'), dict(native_id='replacement'),
            dict(track_uuid=str(uuid4())), dict(native_path='/raw/replaced.wav')]
        before = self.snapshot()
        for fields in changes:
            with self.subTest(owner=fields):
                current = replace(self.owner, **fields)
                self.assertFalse(self.current(witness, owner=current))
                with self.assertRaises((ValueError, StateChangedError)):
                    self.reverify(witness, owner=current)
        self.assertTrue(self.current(witness))
        self.assertEqual(self.snapshot(), before)

    def test_factory_refuses_owner_from_another_repository_song_or_generation(self):
        other = StateRepository(self.repository.path)
        other.load()
        changes = (dict(repository=other), dict(repository_generation=self.owner.repository_generation + 1),
            dict(area_generation=self.owner.area_generation + 1), dict(track_id='other'),
            dict(path='/generated/other.wav'), dict(native_id='other-native'),
            dict(track_uuid=str(uuid4())), dict(native_path='/raw/other.wav'))
        before = self.snapshot()
        for fields in changes:
            with self.subTest(owner=fields), self.assertRaises((ValueError, StateChangedError)):
                self.bind(owner=replace(self.owner, **fields))
        self.assertEqual(self.snapshot(), before)

    def test_reverified_proof_and_captured_patch_expire_on_intervening_save(self):
        witness = self.bind()
        self.repository.save({'settings': {prep_edits.KEY: [self.job, self.other], 'theme_accent': 'new'}})
        renewed = self.reverify(witness)
        patch = self.repository.prepare_patch({('settings', 'theme_accent'): 'captured'})
        self.repository.save({'settings': {prep_edits.KEY: [self.job, self.other], 'theme_accent': 'newer'}})
        before = self.snapshot()
        self.assertFalse(self.current(renewed))
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)
        self.assertEqual(self.snapshot(), before)

    def test_canonical_save_between_verification_and_digest_cannot_issue_current_witness(self):
        digest = prep_edits.digest
        called = []

        def competing(rows):
            self.assertIs(rows, self.frozen['grid'])
            value = digest(rows)
            called.append(True)
            self.repository.save({'settings': {prep_edits.KEY: [self.job, self.other],
                                               'theme_accent': 'competing-save'}})
            return value

        with mock.patch.object(prep_edits, 'digest', side_effect=competing):
            with self.assertRaises(StateChangedError):
                self.bind()
        self.assertEqual(called, [True])
        saved = read_state(self.repository.path)
        self.assertEqual(saved['settings']['theme_accent'], 'competing-save')
        self.assertEqual(saved['settings'][prep_edits.KEY][0], self.job)

    def test_real_restore_and_changed_record_bytes_cannot_renew_old_proof(self):
        witness = self.bind()
        selected = self.root / 'selected'
        selected.mkdir()
        (selected / 'library.json').write_text(json.dumps({'settings': {prep_edits.KEY: [self.job]}}))
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'pending native edits'):
            backup.restore_backup(self.repository.path.parent, selected)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.current(witness))
        (selected / 'library.json').write_text(json.dumps({'settings': {prep_edits.KEY: [self.job, self.other]}}))
        backup.restore_backup(self.repository.path.parent, selected)
        before = self.snapshot()
        self.assertFalse(self.current(witness))
        with self.assertRaises(StateChangedError):
            self.reverify(witness)
        self.assertEqual(self.snapshot(), before)
        self.repository.load()
        self.owner = self.make_owner(self.repository, self.job)
        witness = self.bind()
        self.repository.save({'settings': {prep_edits.KEY: [self.job]}})
        witness = self.reverify(witness)
        physical = json.loads(self.repository.path.read_bytes())
        digest = physical['records'][prep_edits.KEY]['entries'][0][1]
        path = state_records.record_path(self.repository.path, digest)
        path.write_bytes(path.read_bytes() + b'\n')
        before = self.snapshot()
        # A GUI predicate performs no disk observation; fresh worker proof does.
        with self.assertRaises(StateChangedError):
            self.reverify(witness)
        self.assertEqual(self.snapshot(), before)

    def test_caller_cannot_attach_wrong_setting_proof_or_swapped_grid_to_witness(self):
        witness = self.bind()
        unrelated = self.repository.verify_selected_values({('settings', 'theme_accent'): 'white'})
        other_rows = observe(self.job['grid']).frozen_snapshot()
        for fields in ({'verification': unrelated}, {'rows': other_rows},
                       {'job': observe(self.job).frozen_snapshot()},
                       {'selector': replace(self.selector, path=('settings', prep_edits.KEY, 1))}):
            with self.subTest(fields=tuple(fields)):
                try:
                    forged = replace(witness, **fields)
                except (TypeError, ValueError):
                    continue
                self.assertFalse(self.current(forged))
                with self.assertRaises((ValueError, StateChangedError)):
                    self.reverify(forged)
        self.assertTrue(self.current(witness))


if __name__ == '__main__':
    unittest.main()

"""Worker-owned canonical deltas; disposable state only, no Qt/source actions."""
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import subprocess
import sys
import unittest
from unittest import mock

from soundbox import backup, libcache, state_io, state_records
from soundbox import state_repository
from soundbox.library import Library, Track
from soundbox.state_io import StateChangedError
from soundbox.state_repository import InvalidState, StateCommit, StateRepository, read_state


class StatePatches(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.repository = StateRepository(self.root / 'live/library.json')
        self.repository.save({'title_overrides': {'song': 'Original'}, 'settings': {
            'source_truth_artist_origins': {'song': {'title': 'Original'}, 'other': {'title': 'Keep'}},
            'pending_metadata_edits': [{'id': 'one', 'value': 'Original'}],
            'view': {'expanded': ['Keep']}, 'obsolete': True}, 'unknown': {'preserved': [-0.0, True]}})

    def patch(self):
        return self.repository.prepare_patch({('title_overrides', 'song'): 'Saved',
            ('settings', 'source_truth_artist_origins', 'song'): {'title': 'Saved'},
            ('settings', 'pending_metadata_edits'): []}, [('settings', 'obsolete')])

    def test_prepare_uses_no_area_lock_or_document_traversal(self):
        class ForbiddenLock:
            def __enter__(self):
                raise AssertionError('Preparation acquired the state lock')
            def __exit__(self, *_args):
                pass
        with mock.patch.object(self.repository.area, 'lock', ForbiddenLock()), mock.patch(
                'soundbox.state_repository.validate_state', side_effect=AssertionError('Full validation on admission')):
            patch = self.patch()
        replacements, removals = patch.edits()
        self.assertEqual(replacements[('title_overrides', 'song')], 'Saved')
        self.assertEqual(removals, (('settings', 'obsolete'),))

    def test_worker_commit_detaches_input_and_receipt_without_exposing_other_state(self):
        incoming = [{'id': 'two', 'value': 'Frozen'}]
        patch = self.repository.prepare_patch({('settings', 'pending_metadata_edits'): incoming})
        incoming[0]['value'] = 'Later GUI edit'
        outcomes = []
        worker = threading.Thread(target=lambda: outcomes.append(self.repository.commit_patch(patch)))
        worker.start(); worker.join()
        self.assertEqual(len(outcomes), 1)
        commit = outcomes[0]
        self.assertIsInstance(commit, StateCommit)
        self.assertEqual(commit.backup_warning, '')
        replacements, removals = commit.patch.edits()
        self.assertEqual(set(replacements), {('settings', 'pending_metadata_edits')})
        self.assertEqual(removals, ())
        replacements[('settings', 'pending_metadata_edits')][0]['value'] = 'Receipt changed'
        self.assertEqual(read_state(self.repository.path)['settings']['pending_metadata_edits'][0]['value'], 'Frozen')
        self.assertEqual(commit.patch.edits()[0][('settings', 'pending_metadata_edits')][0]['value'], 'Frozen')

    def test_owned_leaf_changes_preserve_unrelated_records_and_unknown_values(self):
        before = read_state(self.repository.path)
        physical = json.loads(self.repository.path.read_bytes())
        digest = dict(physical['records']['source_truth_artist_origins']['entries'])['other']
        record = state_records.record_path(self.repository.path, digest)
        identity = state_records.identity(record)
        self.repository.commit_patch(self.patch())
        after = read_state(self.repository.path)
        self.assertEqual(after['title_overrides'], {'song': 'Saved'})
        self.assertEqual(after['settings']['source_truth_artist_origins']['other'], {'title': 'Keep'})
        self.assertEqual(after['settings']['view'], before['settings']['view'])
        self.assertEqual(after['unknown'], before['unknown'])
        self.assertNotIn('obsolete', after['settings'])
        self.assertEqual(state_records.identity(record), identity)

    def test_top_level_removal_is_not_remerged_from_previous_document(self):
        patch = self.repository.prepare_patch({}, [('unknown',)])
        self.repository.commit_patch(patch)
        self.assertNotIn('unknown', read_state(self.repository.path))

    def test_removing_absent_nested_leaf_does_not_create_empty_owners(self):
        before = read_state(self.repository.path)
        patch = self.repository.prepare_patch({}, [('settings', 'absent', 'song')])
        self.repository.commit_patch(patch)
        self.assertEqual(read_state(self.repository.path), before)

    def test_competing_successful_save_even_noop_invalidates_patch(self):
        patch = self.patch()
        self.repository.save({})
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)

    def test_load_invalidates_patch(self):
        patch = self.patch()
        self.repository.load()
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)

    def test_lock_free_capture_during_load_is_obsolete_after_load_finishes(self):
        entered, release = threading.Event(), threading.Event()
        original = state_repository._read_document
        def delayed(path):
            entered.set()
            if not release.wait(3):raise RuntimeError('Load test timed out')
            return original(path)
        with mock.patch('soundbox.state_repository._read_document', side_effect=delayed):
            worker = threading.Thread(target=self.repository.load)
            worker.start()
            try:
                self.assertTrue(entered.wait(3))
                patch = self.patch()
            finally:
                release.set(); worker.join()
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)

    def test_other_repository_and_replay_are_rejected(self):
        patch = self.patch()
        other = StateRepository(self.repository.path); other.load()
        with self.assertRaises(StateChangedError):
            other.commit_patch(patch)
        self.repository.commit_patch(patch)
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)

    def test_delivery_fence_is_lock_free_and_rejects_newer_owner_or_generation(self):
        commit = self.repository.commit_patch(self.patch())
        other = StateRepository(self.repository.path); other.load()
        self.assertFalse(other.current_commit(commit))
        with mock.patch.object(self.repository.area, 'lock', None):
            self.assertTrue(self.repository.current_commit(commit))
        self.repository.save({})
        self.assertFalse(self.repository.current_commit(commit))
        commit = self.repository.commit_patch(self.patch())
        selected = self.root / 'selected-fence'; selected.mkdir()
        (selected / 'library.json').write_text('{}')
        backup.restore_backup(self.repository.path.parent, selected)
        self.assertFalse(self.repository.current_commit(commit))

    def test_restore_generation_invalidates_patch_and_preserves_restored_state(self):
        patch = self.patch()
        selected = self.root / 'selected'; selected.mkdir()
        (selected / 'library.json').write_text('{"title_overrides":{"song":"Restored"}}')
        with self.assertRaisesRegex(ValueError, 'pending native edits'):
            backup.restore_backup(self.repository.path.parent, selected)
        current = read_state(self.repository.path)
        current['title_overrides']['song'] = 'Restored'
        StateRepository(selected / 'library.json').save(current)
        backup.restore_backup(self.repository.path.parent, selected)
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)
        self.assertEqual(read_state(self.repository.path)['title_overrides']['song'], 'Restored')

    def test_invalid_or_overlapping_paths_and_nonfinite_values_are_rejected_before_worker(self):
        for replacements, removals in (({(): 1}, ()), ({('settings',): {}}, [('settings', 'view')]),
                ({('settings', 'view'): {}}, [('settings', 'view')]), ({('settings', 'bad'): float('nan')}, ()),
                ({}, ()), ({('settings', ''): 1}, ())):
            with self.subTest(replacements=replacements, removals=removals), self.assertRaises(InvalidState):
                self.repository.prepare_patch(replacements, removals)

    def test_non_dictionary_path_and_invalid_document_do_not_mutate_private_base(self):
        before = read_state(self.repository.path)
        for replacements in ({('settings', 'pending_metadata_edits', 'zero'): 1},
                             {('settings', 'waveform_zoom'): -1}):
            patch = self.repository.prepare_patch(replacements)
            with self.assertRaises(InvalidState):
                self.repository.commit_patch(patch)
            self.assertEqual(read_state(self.repository.path), before)
        self.repository.commit_patch(self.patch())

    def test_publication_failure_preserves_exact_state_and_same_recipe_can_retry(self):
        patch = self.patch(); before = read_state(self.repository.path)
        with mock.patch.object(self.repository.area, 'publish', side_effect=OSError('Injected full disk')):
            with self.assertRaisesRegex(OSError, 'full disk'):
                self.repository.commit_patch(patch)
        self.assertEqual(read_state(self.repository.path), before)
        self.repository.commit_patch(patch)
        self.assertEqual(read_state(self.repository.path)['title_overrides']['song'], 'Saved')

    def test_external_manifest_change_refuses_to_overwrite_it(self):
        patch = self.patch()
        original = self.repository.path.read_bytes()
        self.repository.path.write_bytes(original + b'\n')
        changed = self.repository.path.read_bytes()
        with self.assertRaises(StateChangedError):
            self.repository.commit_patch(patch)
        self.assertEqual(self.repository.path.read_bytes(), changed)

    def test_completed_save_observes_its_own_bytes_before_accepting_a_new_manifest_identity(self):
        child='''
import sys
from pathlib import Path
from soundbox.state_repository import StateRepository
repository=StateRepository(Path(sys.argv[1]))
document=repository.load()
settings=dict(document.get('settings',{}))
if sys.argv[2]=='records-retirement':
    settings['source_truth_artist_origins']={'song':{'title':'Independent'}}
repository.save({'title_overrides':{'song':'Independent'},'settings':settings})
'''
        for storage in ('legacy','records','records-retirement'):
            with self.subTest(storage=storage):
                repository=StateRepository(self.root/storage/'library.json')
                initial={'title_overrides':{'song':'Original'},'settings':{'theme':'old'}}
                if storage.startswith('records'):initial['settings']['source_truth_artist_origins']={'song':{'title':'Original'}}
                repository.save(initial)
                old_commit=repository.commit_patch(repository.prepare_patch({('settings','theme'):'baseline'}))
                old_proof=repository.verify_selected_values({('title_overrides','song'):'Original'})
                replacement={('title_overrides','song'):'Own save'}
                if storage=='records-retirement':replacement[('settings','source_truth_artist_origins','song')]={'title':'Own save'}
                patch=repository.prepare_patch(replacement);publish=repository.area.publish
                def publish_then_other_owner(changes):
                    publish(changes)
                    result=subprocess.run([sys.executable,'-c',child,str(repository.path),storage],
                        capture_output=True,text=True,timeout=20)
                    self.assertEqual(result.returncode,0,result.stderr)
                with mock.patch.object(repository.area,'publish',side_effect=publish_then_other_owner):
                    with self.assertRaises(StateChangedError):repository.commit_patch(patch)
                winner=read_state(repository.path);raw=repository.path.read_bytes()
                self.assertEqual(winner['title_overrides']['song'],'Independent')
                self.assertFalse(repository.current_commit(old_commit))
                self.assertFalse(repository.current_verification(old_proof))
                with self.assertRaises(StateChangedError):
                    repository.commit_patch(repository.prepare_patch({('settings','theme'):'stale'}))
                with self.assertRaises(StateChangedError):repository.save({'settings':{'theme':'stale full save'}})
                self.assertEqual(repository.path.read_bytes(),raw)
                self.assertFalse(repository.area.journal.exists())
                self.assertEqual(repository.load(),winner)
                repository.commit_patch(repository.prepare_patch({('settings','theme'):'after reload'}))
                self.assertEqual(read_state(repository.path)['title_overrides']['song'],'Independent')

    def test_backup_recovery_adopts_only_its_observed_replacement_bytes(self):
        repository=StateRepository(self.root/'recovery/library.json')
        repository.save({'title_overrides':{'song':'Backup'}});repository.backup()
        repository.path.write_bytes(b'invalid JSON retained as recovery evidence')
        from soundbox import backup
        selected, = repository.path.parent.glob('backups/library-*.json')
        saved = selected.read_bytes()
        damaged = repository.path.read_bytes()
        with mock.patch.object(repository.area, 'publish') as publish:
            self.assertEqual(repository.load(), {})
            publish.assert_not_called()
        self.assertFalse(repository.writable)
        self.assertEqual(repository.path.read_bytes(), damaged)
        evidence = repository.recovery.damaged
        backup.restore_backup(repository.path.parent, selected)
        self.assertEqual(repository.path.read_bytes(), saved)
        other = StateRepository(repository.path)
        self.assertEqual(other.load()['title_overrides']['song'], 'Backup')
        other.save({'title_overrides': {'song': 'Independent'}})
        winner = repository.path.read_bytes()
        self.assertFalse(repository.writable)
        with self.assertRaises(StateChangedError):
            repository.save({'title_overrides': {'song': 'Stale'}})
        self.assertEqual(repository.path.read_bytes(), winner)
        self.assertEqual(repository.load()['title_overrides']['song'], 'Independent')
        self.assertEqual(selected.read_bytes(), saved)
        self.assertEqual(evidence.read_bytes(), damaged)

    def test_fresh_record_corruption_guard_survives_async_delta(self):
        patch = self.patch(); physical = json.loads(self.repository.path.read_bytes())
        digest = physical['records']['source_truth_artist_origins']['entries'][0][1]
        record = state_records.record_path(self.repository.path, digest)
        record.write_bytes(record.read_bytes() + b'\n')
        before = self.repository.path.read_bytes()
        with self.assertRaises((ValueError, OSError)):
            self.repository.commit_patch(patch)
        self.assertEqual(self.repository.path.read_bytes(), before)

    def test_prepublication_second_record_guard_survives_async_delta(self):
        patch = self.patch(); physical = json.loads(self.repository.path.read_bytes())
        digest = physical['records']['source_truth_artist_origins']['entries'][0][1]
        record = state_records.record_path(self.repository.path, digest)
        before = self.repository.path.read_bytes()
        def corrupt():
            record.write_bytes(record.read_bytes() + b'\n')
        with mock.patch.object(self.repository, '_check_existing', side_effect=corrupt):
            with self.assertRaises((ValueError, OSError)):
                self.repository.commit_patch(patch)
        self.assertEqual(self.repository.path.read_bytes(), before)

    def test_competing_worker_commits_have_one_winner(self):
        patches = [self.repository.prepare_patch({('title_overrides', 'song'): value})
                   for value in ('First', 'Second')]
        barrier = threading.Barrier(3)
        outcomes = []
        def commit(patch):
            barrier.wait()
            try:
                outcomes.append(self.repository.commit_patch(patch))
            except StateChangedError as exc:
                outcomes.append(exc)
        workers = [threading.Thread(target=commit, args=(patch,)) for patch in patches]
        for worker in workers:worker.start()
        barrier.wait()
        for worker in workers:worker.join()
        self.assertEqual(sum(isinstance(value, StateCommit) for value in outcomes), 1)
        self.assertEqual(sum(isinstance(value, StateChangedError) for value in outcomes), 1)

    def test_changed_legacy_base_during_composition_refuses_publication(self):
        repository = StateRepository(self.root / 'legacy/library.json')
        repository.save({'custom': {'Original': []}})
        patch = repository.prepare_patch({('custom', 'Added'): ['song']})
        external = b'{"custom":{"Independent":[]}}'
        with mock.patch.object(repository, '_check_existing', side_effect=lambda: repository.path.write_bytes(external)):
            with self.assertRaises(StateChangedError):
                repository.commit_patch(patch)
        self.assertEqual(repository.path.read_bytes(), external)

    def test_malformed_or_duplicate_immutable_recipe_is_rejected(self):
        patch = self.patch()
        for payload in (b'[]', b'{"set":[],"remove":[]}', b'{"set":[[["settings"],1],[["settings"],2]],"remove":[]}',
                        b'{"set":[[["settings"],1]],"remove":[["settings","child"]]}'):
            with self.subTest(payload=payload), self.assertRaises(InvalidState):
                self.repository.commit_patch(replace(patch, _payload=payload))

    def test_candidate_capture_uses_post_patch_values_and_detaches_only_selected_inputs(self):
        patch=self.patch()
        paths=(('settings','pending_metadata_edits'),('title_overrides','song'),
               ('unknown',),('settings','missing'))
        values=self.repository.capture_patch_values(patch,paths)
        self.assertEqual(values[('settings','pending_metadata_edits')],[])
        self.assertEqual(values[('title_overrides','song')],'Saved')
        self.assertNotIn(('settings','missing'),values)
        values[('settings','pending_metadata_edits')].append({'id':'caller-owned'})
        values[('unknown',)]['preserved'].append('caller-owned')
        self.assertEqual(read_state(self.repository.path)['settings']['pending_metadata_edits'],
                         [{'id':'one','value':'Original'}])
        self.assertEqual(self.repository.capture_patch_values(patch,[('unknown',)])[('unknown',)],
                         {'preserved':[-0.0,True]})
        self.assertEqual(patch.edits()[0][('settings','pending_metadata_edits')],[])

    def test_candidate_capture_and_amendment_cannot_renew_a_stale_or_foreign_recipe(self):
        patch=self.patch();other=StateRepository(self.repository.path);other.load()
        with self.assertRaises(StateChangedError):other.capture_patch_values(patch,[('settings',)])
        with self.assertRaises(StateChangedError):other.amend_patch(patch,{('settings','prepared'):1})
        self.repository.save({})
        before=self.repository.path.read_bytes()
        with self.assertRaises(StateChangedError):self.repository.capture_patch_values(patch,[('settings',)])
        with self.assertRaises(StateChangedError):self.repository.amend_patch(patch,{('settings','prepared'):1})
        self.assertEqual(self.repository.path.read_bytes(),before)

    def test_amended_recipe_keeps_original_edits_removals_and_publication_fence(self):
        patch=self.repository.amend_patch(self.patch(),{('settings','prepared'):{'value':'detached'}})
        result=self.repository.commit_patch(patch)
        self.assertTrue(self.repository.current_commit(result))
        saved=read_state(self.repository.path)
        self.assertEqual(saved['title_overrides']['song'],'Saved')
        self.assertEqual(saved['settings']['prepared'],{'value':'detached'})
        self.assertEqual(saved['settings']['pending_metadata_edits'],[])
        self.assertNotIn('obsolete',saved['settings'])
        self.assertEqual(saved['unknown'],{'preserved':[-0.0,True]})

    def test_amendment_refuses_ancestor_overlap_and_captured_removal_conflicts(self):
        patch=self.patch()
        for changes in ({('settings',):{}},{('settings','obsolete'):True}):
            with self.subTest(changes=changes),self.assertRaises(InvalidState):
                self.repository.amend_patch(patch,changes)
        self.repository.commit_patch(patch)

    def test_full_save_recipe_preserves_unknown_roots_and_reuses_equal_settings_records(self):
        before=read_state(self.repository.path)
        changes={'settings':deepcopy(before['settings']),'title_overrides':{'song':'New'}}
        changes['settings']['view']={'expanded':['Later']}
        patch=self.repository.prepare_save_patch(changes,base=self.repository.capture_save_revision())
        replacements,removals=patch.edits()
        self.assertEqual(set(replacements),{('settings','view'),('title_overrides',)})
        self.assertEqual(removals,())
        self.repository.commit_patch(patch)
        saved=read_state(self.repository.path)
        self.assertEqual(saved['unknown'],before['unknown'])
        self.assertEqual(saved['settings']['source_truth_artist_origins'],before['settings']['source_truth_artist_origins'])

    def test_full_save_recipe_keeps_key_removal_and_order_and_can_amend_derived_leaf(self):
        changes={'settings':{'view':{'expanded':['Only']},'new':True}}
        base=self.repository.capture_save_revision()
        patch=self.repository.prepare_save_patch(changes,base=base)
        amended=self.repository.amend_patch(patch,{('settings','prepared'):{'proof':'detached'}})
        self.repository.commit_patch(amended)
        self.assertEqual(read_state(self.repository.path)['settings'],{**changes['settings'],'prepared':{'proof':'detached'}})
        self.assertEqual(changes,{'settings':{'view':{'expanded':['Only']},'new':True}})

    def test_full_save_refuses_stale_foreign_or_invalid_revision(self):
        with self.assertRaises(StateChangedError):self.repository.prepare_save_patch({},base=self.patch())
        base=self.repository.capture_save_revision()
        other=StateRepository(self.repository.path);other.load()
        with self.assertRaises(StateChangedError):other.prepare_save_patch({},base=base)
        self.repository.save({})
        with self.assertRaises(StateChangedError):self.repository.prepare_save_patch({},base=base)


class PairedLibraryCaches(unittest.TestCase):
    def cache(self, root, title):
        library = Library({'song': Track('song', title, '', 'file:///synthetic/song.wav')},
                          [], '/synthetic/master.db', source_kind='rekordbox-db', source_library_id='123')
        with tempfile.TemporaryDirectory(dir=root) as folder:
            path = Path(folder) / 'libcache.json'
            libcache.dump(library, path)
            return path.read_bytes()

    def initialize(self, root, *, records, existing_cache=True):
        repository = StateRepository(root / 'library.json')
        settings = {'waveform_zoom': 92.0, 'view': {'expanded': ['Keep']}}
        if records:
            settings['source_truth_artist_origins'] = {'song': {'title': 'Original'}}
        repository.save({'settings': settings, 'unknown': {'preserved': [-0.0, True]}})
        if existing_cache:(root / 'libcache.json').write_bytes(self.cache(root, 'Original'))
        repository.backup()
        return repository

    def patch(self, repository, *, records, unchanged=False):
        changes = {('settings', 'waveform_zoom'): 92.0 if unchanged else 184.0}
        if records and not unchanged:
            changes[('settings', 'source_truth_artist_origins', 'song')] = {'title': 'Saved'}
        return repository.prepare_patch(changes)

    def files(self, root):
        return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*') if path.is_file()}

    def test_worker_commit_pairs_cache_with_flat_or_record_backed_state_and_joined_receipt(self):
        for records in (False, True):
            for existing_cache in (False, True):
                with self.subTest(records=records, existing_cache=existing_cache), tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    repository = self.initialize(root, records=records, existing_cache=existing_cache)
                    patch = self.patch(repository, records=records)
                    payload = self.cache(root, 'Saved');outcomes = []
                    worker = threading.Thread(target=lambda: outcomes.append(
                        repository.commit_patch(patch, library_cache=payload)))
                    worker.start();worker.join()
                    self.assertEqual(len(outcomes), 1)
                    self.assertTrue(repository.current_commit(outcomes[0]))
                    saved = StateRepository(repository.path).load()
                    self.assertEqual(saved['settings']['waveform_zoom'], 184.0)
                    self.assertEqual(saved['settings']['view'], {'expanded': ['Keep']})
                    self.assertEqual(saved['unknown'], {'preserved': [-0.0, True]})
                    self.assertEqual(libcache.load(root / 'libcache.json').tracks_by_id['song'].name, 'Saved')
                    if records:
                        self.assertEqual(saved['settings']['source_truth_artist_origins']['song'], {'title': 'Saved'})
                    self.assertFalse(repository.area.journal.exists())
                    self.assertFalse(repository.area.retired.exists())

    def test_unchanged_canonical_patch_still_publishes_its_new_cache(self):
        for records in (False, True):
            with self.subTest(records=records), tempfile.TemporaryDirectory() as folder:
                root = Path(folder);repository = self.initialize(root, records=records)
                before = read_state(repository.path)
                result = repository.commit_patch(self.patch(repository, records=records, unchanged=True),
                                                 library_cache=self.cache(root, 'New cache'))
                self.assertTrue(repository.current_commit(result))
                self.assertEqual(read_state(repository.path), before)
                self.assertEqual(libcache.load(root / 'libcache.json').tracks_by_id['song'].name, 'New cache')

    def test_write_failure_restores_both_files_and_reload_allows_a_fresh_retry(self):
        for records in (False, True):
            with self.subTest(records=records), tempfile.TemporaryDirectory() as folder:
                root = Path(folder);repository = self.initialize(root, records=records)
                before = self.files(root);payload = self.cache(root, 'Saved')
                original = state_io.os.replace
                def fail(source, target):
                    result = original(source, target)
                    if (Path(source).parent == repository.area.journal
                            and Path(source).name.startswith('new-')
                            and Path(target) == repository.area.path('library.json')):
                        raise OSError('Generated paired-cache storage failure')
                    return result
                with mock.patch.object(state_io.os, 'replace', side_effect=fail):
                    with self.assertRaisesRegex(OSError, 'paired-cache'):
                        repository.commit_patch(self.patch(repository, records=records), library_cache=payload)
                self.assertEqual(self.files(root), before)
                repository.load()
                repository.commit_patch(self.patch(repository, records=records), library_cache=payload)
                self.assertEqual(read_state(repository.path)['settings']['waveform_zoom'], 184.0)
                self.assertEqual((root / 'libcache.json').read_bytes(), payload)


    def test_cold_recovery_keeps_each_pair_on_the_same_side_of_the_commit_marker(self):
        class ProcessLoss(BaseException):
            pass
        for records in (False, True):
            for existing_cache in (False, True):
                boundaries = ('library.json', 'libcache.json', 'commit') + (('record', 'retirement') if records else ())
                for boundary in boundaries:
                    with self.subTest(records=records, existing_cache=existing_cache, boundary=boundary), tempfile.TemporaryDirectory() as folder:
                        root = Path(folder)
                        repository = self.initialize(root, records=records, existing_cache=existing_cache)
                        before = self.files(root);payload = self.cache(root, 'Saved')
                        original_replace = state_io.os.replace
                        original_atomic, original_remove = state_io.atomic_bytes, state_io._remove
                        observed = []
                        def stop(label):
                            if label == boundary:
                                observed.append(label)
                                raise ProcessLoss(label)
                        def replaced(source, target):
                            result = original_replace(source, target)
                            if Path(source).parent == repository.area.journal and Path(source).name.startswith('new-'):
                                stop('record' if Path(target).parent.name == state_records.DIRECTORY else Path(target).name)
                            return result
                        def durable(target, data):
                            result = original_atomic(target, data)
                            if Path(target).name == 'committed':stop('commit')
                            return result
                        def removed(target):
                            result = original_remove(target)
                            if Path(target).parent.name == state_records.DIRECTORY:stop('retirement')
                            return result
                        with (mock.patch.object(state_io.os, 'replace', side_effect=replaced),
                              mock.patch.object(state_io, 'atomic_bytes', side_effect=durable),
                              mock.patch.object(state_io, '_remove', side_effect=removed)):
                            with self.assertRaises(ProcessLoss):
                                repository.commit_patch(self.patch(repository, records=records), library_cache=payload)
                        self.assertEqual(observed, [boundary])
                        state_io.StateArea(root)
                        if boundary == 'commit':
                            saved = StateRepository(repository.path).load()
                            self.assertEqual(saved['settings']['waveform_zoom'], 184.0)
                            self.assertEqual((root / 'libcache.json').read_bytes(), payload)
                            if records:
                                self.assertEqual(saved['settings']['source_truth_artist_origins']['song'], {'title': 'Saved'})
                        else:
                            self.assertEqual(self.files(root), before)
                        self.assertFalse(repository.area.journal.exists())
                        self.assertFalse(repository.area.retired.exists())

    def test_stale_patch_and_invalid_document_never_replace_the_cache(self):
        for records in (False, True):
            with self.subTest(records=records), tempfile.TemporaryDirectory() as folder:
                root = Path(folder);repository = self.initialize(root, records=records)
                stale = self.patch(repository, records=records);repository.save({})
                before = self.files(root);payload = self.cache(root, 'Saved')
                with self.assertRaises(StateChangedError):repository.commit_patch(stale, library_cache=payload)
                invalid = repository.prepare_patch({('settings', 'waveform_zoom'): -1})
                with self.assertRaises(InvalidState):repository.commit_patch(invalid, library_cache=payload)
                self.assertEqual(self.files(root), before)

    def test_mutable_empty_or_oversized_cache_payload_is_refused_without_publication(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder);repository = self.initialize(root, records=False)
            before = self.files(root);patch = self.patch(repository, records=False)
            for payload in (bytearray(b'cache'), 'cache', b''):
                with self.subTest(payload=payload), self.assertRaises(InvalidState):
                    repository.commit_patch(patch, library_cache=payload)
            with mock.patch.object(libcache, '_MAX_CACHE_BYTES', 3):
                with self.assertRaises(InvalidState):repository.commit_patch(patch, library_cache=b'cache')
            self.assertEqual(self.files(root), before)


    def test_restore_refuses_old_paired_payload_and_preserves_the_restored_generation(self):
        for records in (False, True):
            with self.subTest(records=records), tempfile.TemporaryDirectory() as folder:
                base = Path(folder);root = base / 'live'
                repository = self.initialize(root, records=records)
                patch = self.patch(repository, records=records);payload = self.cache(root, 'Obsolete')
                selected = base / 'selected';selected.mkdir()
                (selected / 'library.json').write_text('{"settings":{"waveform_zoom":368}}')
                backup.restore_backup(root, selected)
                before = self.files(root)
                with self.assertRaises(StateChangedError):repository.commit_patch(patch, library_cache=payload)
                self.assertEqual(self.files(root), before)
                self.assertEqual(read_state(repository.path)['settings']['waveform_zoom'], 368)

    def test_linked_cache_destination_refuses_the_pair_before_canonical_publication(self):
        for records in (False, True):
            with self.subTest(records=records), tempfile.TemporaryDirectory() as folder:
                root = Path(folder);repository = self.initialize(root, records=records, existing_cache=False)
                other = root / 'unrelated.json';other.write_bytes(b'preserved unrelated bytes')
                (root / 'libcache.json').symlink_to(other)
                before = self.files(root)
                with self.assertRaisesRegex(ValueError, 'Symlink'):
                    repository.commit_patch(self.patch(repository, records=records), library_cache=self.cache(root, 'Saved'))
                self.assertEqual(self.files(root), before)
                self.assertTrue((root / 'libcache.json').is_symlink())
                self.assertFalse(repository.area.journal.exists())

    def test_directory_cache_occupant_is_preserved_at_admission_and_before_publication(self):
        for records in (False, True):
            for late in (False, True):
                with self.subTest(records=records, late=late), tempfile.TemporaryDirectory() as folder:
                    root = Path(folder);repository = self.initialize(root, records=records, existing_cache=False)
                    original = repository.path.read_bytes();payload = self.cache(root, 'Saved')
                    destination = root / 'libcache.json'
                    def occupy(*_args, **_kwargs):
                        destination.mkdir();(destination / 'keep.txt').write_bytes(b'Preserve this occupant')
                    if not late:occupy()
                    with mock.patch.object(repository, '_check_existing', side_effect=occupy if late else None):
                        with self.assertRaisesRegex(InvalidState, 'regular file or absent'):
                            repository.commit_patch(self.patch(repository, records=records), library_cache=payload)
                    self.assertEqual(repository.path.read_bytes(), original)
                    self.assertEqual((destination / 'keep.txt').read_bytes(), b'Preserve this occupant')
                    self.assertFalse(repository.area.journal.exists())


if __name__ == '__main__':
    unittest.main()

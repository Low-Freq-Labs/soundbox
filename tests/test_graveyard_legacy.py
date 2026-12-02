"""Legacy display adoption never borrows native edit or guessed path authority."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from soundbox import graveyard, graveyard_legacy as legacy, libcache
from soundbox.library import Library, Track
from soundbox.rekordbox_removal_store import confirmation, NATIVE_VERSION
from soundbox.rekordbox_write import _digest


OPERATION = '00000000-0000-4000-8000-000000000042'
UID = '00000000-0000-4000-8000-000000000001'


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True).encode()


def evidence(*, raw=True, imported=False):
    local = 'local'; native = local if imported else '1'; uid = '' if imported else UID
    selected = dict(id=local, native_id=native, uuid=uid, path='/canonical/song.wav',
                    native_active=not imported, keep_file=False, missing=False)
    if raw:
        selected['native_path'] = '/native/song.wav'
    plan = dict(format='soundbox-native-removal-v1', operation_id=OPERATION,
        authority=dict(database='/source/master.db', library_id='123', schema_sha256='b' * 64,
            accepted_reference_sha256='c' * 64, accepted=True, application_version=NATIVE_VERSION), source_file_id=[1, 2],
        selections=[selected], targets=[] if imported else [dict(id=native, uuid=uid, path='/native/song.wav')],
        audio=[dict(path=selected['path'], size=100, sha256='a' * 64)])
    return terminal(plan)


def terminal(plan):
    raw = encoded(plan)
    result = dict(format=plan['format'], operation_id=plan['operation_id'], source='/source/master.db',
        library_id='123', source_file_id=[1, 2], outcome='committed', plan_sha256=hashlib.sha256(raw).hexdigest(),
        selection_sha256=confirmation(plan), trash={'/canonical/song.wav': '/trash/song.wav'})
    old = dict(operation_id=plan['operation_id'], path='/canonical/song.wav', trash='/trash/song.wav',
               kept=False, plan_sha256=result['plan_sha256'])
    return plan, result, old


def kept_import():
    plan, _, _ = evidence(raw=False, imported=True)
    plan['selections'][0]['keep_file'] = True; plan['audio'] = []
    uid = '00000000-0000-4000-8000-000000000009'
    plan['retained'] = [dict(path='/canonical/song.wav', references=[dict(id='9', uuid=uid,
        row=dict(ID='9', UUID=uid, FolderPath='/saved/alias/song.wav', rb_local_deleted=0))])]
    plan, result, old = terminal(plan)
    result['trash'] = {}; old.update(kept=True, trash='')
    return plan, result, old


class LegacyHistory(unittest.TestCase):
    def setUp(self):
        self.scope = dict(source='/source/master.db', kind='rekordbox-db', library_id='123')
        self.plan, self.result, self.old = evidence()
        self.history = {'local': self.old, 'unknown': {'format': 'future'}}
        self.library = Library({}, [], self.scope['source'], source_kind='rekordbox-db', source_library_id='123')

    def adopt(self, history=None, plan=None, result=None):
        return legacy.adopt(self.history if history is None else history, self.scope, [1, 2],
                            encoded(self.plan if plan is None else plan), encoded(self.result if result is None else result))

    def disposed(self, history, library=None, verified=True, settings=None, imported=None):
        return graveyard.disposed_ids(self.library if library is None else library,
            {**(settings or {}), graveyard.DISPOSAL_KEY: history}, {'local'}, verified=verified, imported=imported)

    def record(self, history):
        return next(r for r in history.values() if r.get('format') == legacy.FORMAT)

    def snapshot(self, library):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'libcache.json';libcache.dump(library,path)
            return path.read_bytes()

    def populated_library(self):
        return replace(self.library,tracks_by_id={'2':Track('2','Unrelated','',
            'file:///canonical/other.wav',source_native_id='2',source_uuid=OPERATION)})

    def test_prepared_snapshot_renews_saved_view_after_unrelated_native_import_or_history_changes(self):
        from soundbox import imports
        base=self.populated_library();history=self.adopt();original={graveyard.DISPOSAL_KEY:history}
        original[graveyard.PRESENTATION_KEY]=graveyard.prepare_presentation(
            base,base,original,{'local'},imported={})
        for change in ('native','import','history'):
            with self.subTest(change=change):
                settings=deepcopy(original);imported={};observed=deepcopy(base)
                if change=='native':
                    observed.tracks_by_id['3']=Track('3','New native','','file:///canonical/new.wav',
                        source_native_id='3',source_uuid='00000000-0000-4000-8000-000000000003')
                elif change=='import':
                    imported={'extra':{'path':'/canonical/import.wav'}}
                    imports.inject(observed,imported,repair_missing=False)
                else:settings[graveyard.DISPOSAL_KEY]['later']={'format':'future-retained-history'}
                payload=self.snapshot(observed);before=deepcopy((observed,settings,imported))
                self.assertEqual(graveyard.disposed_ids(observed,settings,{'local'},verified=False,imported=imported),set())
                with mock.patch.object(Path,'open',side_effect=AssertionError('No source IO')), \
                        mock.patch.object(Path,'stat',side_effect=AssertionError('No source observation')), \
                        mock.patch.object(Path,'resolve',side_effect=AssertionError('No inferred identity')):
                    record=graveyard.prepare_cached_presentation(observed,payload,settings,{'local'},imported=imported)
                self.assertEqual((observed,settings,imported),before)
                settings[graveyard.PRESENTATION_KEY]=record
                cold=libcache.decode(payload);imports.inject(cold,imported,repair_missing=False)
                self.assertEqual(graveyard.disposed_ids(cold,settings,{'local'},verified=False,imported=imported),{'local'})

    def test_prepared_snapshot_recreates_binding_issues_and_never_reinjects_removed_import(self):
        from soundbox import imports,shared_imports
        binding=dict(source=self.scope['source'],library_id='123',local_id='local',native_id='1',
            native_uuid=UID,canonical='/canonical/song.wav',native_path='/native/song.wav')
        settings={graveyard.DISPOSAL_KEY:self.adopt(),shared_imports.BINDINGS:[binding]}
        imported={'local':{'path':'/trash/song.wav'}}
        observed=shared_imports.project(self.populated_library(),[binding],unavailable={})
        imports.inject(observed,imported,repair_missing=False)
        payload=self.snapshot(observed);before=deepcopy((observed,settings,imported))
        cold=libcache.decode(payload)
        self.assertEqual(cold.source_binding_issues,{})
        self.assertIn('local',observed.source_binding_issues)
        with mock.patch.object(Path,'open',side_effect=AssertionError('No source IO')), \
                mock.patch.object(Path,'stat',side_effect=AssertionError('No source observation')):
            record=graveyard.prepare_cached_presentation(observed,payload,settings,{'local'},imported=imported)
        self.assertEqual((observed,settings,imported),before)
        settings[graveyard.PRESENTATION_KEY]=record
        cold=shared_imports.project(cold,[binding],unavailable={})
        imports.inject(cold,imported,repair_missing=False)
        self.assertNotIn('local',cold.tracks_by_id)
        self.assertEqual(graveyard.disposed_ids(cold,settings,{'local'},verified=False,imported=imported),{'local'})

    def test_prepared_snapshot_refuses_invalid_other_source_and_disagreeing_returned_identity(self):
        observed=self.populated_library();settings={graveyard.DISPOSAL_KEY:self.adopt()}
        returned=replace(observed,tracks_by_id={**observed.tracks_by_id,
            'alias':Track('alias','Returned','','file:///changed.wav',source_native_id='1',source_uuid=UID)})
        other=replace(observed,source='/other/master.db')
        for payload in (b'not json',self.snapshot(returned),self.snapshot(other)):
            with self.subTest(payload=payload[:80]),self.assertRaises(ValueError):
                graveyard.prepare_cached_presentation(observed,payload,settings,{'local'},imported={})
        with self.assertRaises(ValueError):
            graveyard.prepare_cached_presentation(observed,self.snapshot(observed),settings,{'local'},imported=None)

    def test_explicit_terminal_adoption_is_pure_idempotent_and_suppresses_verified_absence_without_pins(self):
        before = deepcopy(self.history)
        with mock.patch.object(Path, 'open', side_effect=AssertionError('No filesystem reads')), \
                mock.patch.object(Path, 'stat', side_effect=AssertionError('No filesystem reads')), \
                mock.patch.object(Path, 'resolve', side_effect=AssertionError('No path inference')):
            adopted = self.adopt()
            self.assertEqual(self.history, before)
            self.assertEqual(adopted['local'], self.old)
            self.assertEqual(self.adopt(history=adopted), adopted)
            self.assertEqual(self.disposed(adopted), {'local'})
            self.assertEqual(self.disposed(adopted, verified=False), set())
            self.assertEqual(self.disposed(self.history), set())
        adopted['local']['path'] = '/changed/song.wav'
        self.assertEqual(self.history, before)

    def test_absence_yields_to_native_id_or_uuid_under_any_logical_alias_and_binding_issues(self):
        adopted = self.adopt()
        for native, uid in (('1', 'different'), ('other-native', UID)):
            with self.subTest(native=native, uuid=uid):
                track = Track('alias', 'Returned', '', 'file:///elsewhere/song.wav',
                              source_native_id=native, source_uuid=uid)
                self.assertEqual(self.disposed(adopted, replace(self.library, tracks_by_id={'alias': track})), set())
        self.assertEqual(self.disposed(adopted, replace(self.library, source_binding_issues={'alias': 'unresolved'})), set())

    def test_projected_removed_binding_needs_exact_terminal_identity_and_current_import_without_new_relink(self):
        from soundbox import shared_imports, imports
        binding = dict(source=self.scope['source'], library_id='123', local_id='local', native_id='1',
                       native_uuid=UID, canonical='/canonical/song.wav', native_path='/native/song.wav')
        settings = {shared_imports.BINDINGS: [binding]}; imported = {'local': {'path': '/trash/song.wav'}}
        adopted = self.adopt(); before = deepcopy((settings, imported))
        unavailable = {}; projected = shared_imports.project(self.library, settings[shared_imports.BINDINGS], unavailable=unavailable)
        imports.inject(projected, imported, repair_missing=False)
        self.assertIn('local', projected.source_binding_issues)
        self.assertNotIn('local', projected.tracks_by_id)
        self.assertEqual(self.disposed(adopted, projected, settings=settings, imported=imported), {'local'})
        self.assertEqual(self.disposed(adopted, projected, settings=settings), set())
        self.assertEqual(self.disposed(adopted, projected, verified=False, settings=settings, imported=imported), set())
        for path in ('/new/song.wav', '/trash/unrelated.wav', None):
            self.assertEqual(self.disposed(adopted, projected, settings=settings, imported={'local': {'path': path}}), set())
        for field, value in (('native_id', '2'), ('native_uuid', OPERATION), ('canonical', '/new/song.wav'),
                             ('native_path', '/new/raw.wav'), ('source', '/other/master.db')):
            with self.subTest(field=field):
                changed = {shared_imports.BINDINGS: [{**binding, field: value}]}
                self.assertEqual(self.disposed(adopted, projected, settings=changed, imported=imported), set())
        for change in ({'source_uuid': OPERATION}, {'location_uri': 'file:///changed/song.wav'},
                       {'source_native_path': '/changed/raw.wav'}):
            track = Track('1', 'Returned', '', 'file:///canonical/song.wav',
                          source_native_id='1', source_uuid=UID, source_native_path='/native/song.wav')
            returned = replace(self.library, tracks_by_id={'1': replace(track, **change)})
            returned = shared_imports.project(returned, settings[shared_imports.BINDINGS], unavailable={})
            imports.inject(returned, imported, repair_missing=False)
            self.assertEqual(self.disposed(adopted, returned, settings=settings, imported=imported), set())
        self.assertEqual((settings, imported), before)

    def test_unrelated_issue_needs_unique_valid_disjoint_binding_and_unknown_alias_stays_visible(self):
        from soundbox import shared_imports
        adopted = self.adopt(); library = replace(self.library, source_binding_issues={'other': 'unavailable'})
        binding = dict(source=self.scope['source'], library_id='123', local_id='other', native_id='9',
                       native_uuid=OPERATION, canonical='/other/song.wav', native_path='')
        settings = {shared_imports.BINDINGS: [binding]}
        self.assertEqual(self.disposed(adopted, library, settings=settings), {'local'})
        for values in ([], [binding, binding], [{**binding, 'native_id': '1'}],
                       [{**binding, 'native_uuid': UID}], [{**binding, 'canonical': 'relative.wav'}],
                       [binding, {**binding, 'local_id': 'another'}], [None]):
            with self.subTest(values=values):
                self.assertEqual(self.disposed(adopted, library, settings={shared_imports.BINDINGS: values}), set())

    def test_other_source_kind_library_and_unknown_format_do_not_inherit_old_id_suppression(self):
        adopted = self.adopt()
        for change in ({'source': '/other/master.db'}, {'source_library_id': '456'}, {'source_kind': 'xml'}):
            self.assertEqual(self.disposed(adopted, replace(self.library, **change)), set())
        record = self.record(adopted); record['format'] = 'future'
        self.assertEqual(self.disposed(adopted), set())

    def test_prepared_saved_presentation_preserves_unverified_view_without_verifying_source(self):
        adopted=self.adopt();settings={graveyard.DISPOSAL_KEY:adopted};imported={}
        settings[graveyard.PRESENTATION_KEY]=graveyard.prepare_presentation(
            self.library,self.library,settings,{'local'},imported=imported)
        before=deepcopy(settings)
        with mock.patch.object(Path,'resolve',side_effect=AssertionError('No source observation')), \
                mock.patch.object(Path,'open',side_effect=AssertionError('No source IO')):
            self.assertEqual(self.disposed(adopted,verified=False,settings=settings,imported=imported),{'local'})
        self.assertEqual(settings,before)
        self.assertEqual(self.disposed(adopted,verified=False),set())
        self.assertEqual(self.disposed(adopted,verified=False,settings=settings),set())

    def test_saved_presentation_is_invalidated_by_changed_history_bindings_import_path_or_model(self):
        from soundbox import shared_imports
        adopted=self.adopt();settings={graveyard.DISPOSAL_KEY:adopted};imported={}
        settings[graveyard.PRESENTATION_KEY]=graveyard.prepare_presentation(
            self.library,self.library,settings,{'local'},imported=imported)
        for change in ({'source':'/other/master.db'},{'source_library_id':'456'},
                       {'source_binding_issues':{'other':'unknown'}},
                       {'tracks_by_id':{'other':Track('other','Other','','file:///other.wav')}}):
            self.assertEqual(self.disposed(adopted,replace(self.library,**change),False,settings,imported),set())
        changed=deepcopy(adopted);changed['local']['trash']='/other-trash/song.wav'
        self.assertEqual(self.disposed(changed,verified=False,settings=settings,imported=imported),set())
        changed_settings={**settings,shared_imports.BINDINGS:[{}]}
        self.assertEqual(self.disposed(adopted,verified=False,settings=changed_settings,imported=imported),set())
        self.assertEqual(self.disposed(adopted,verified=False,settings=settings,imported={'local':{'path':'/new.wav'}}),set())
        settings[graveyard.PRESENTATION_KEY]['format']='future'
        self.assertEqual(self.disposed(adopted,verified=False,settings=settings,imported=imported),set())

    def test_presentation_cannot_bridge_disagreeing_fresh_and_cached_history_views(self):
        adopted=self.adopt();settings={graveyard.DISPOSAL_KEY:adopted}
        returned=replace(self.library,tracks_by_id={'alias':Track('alias','Returned','','file:///other.wav',
            source_native_id='1',source_uuid=UID)})
        with self.assertRaisesRegex(ValueError,'differs'):
            graveyard.prepare_presentation(returned,self.library,settings,{'local'},imported={})
        with self.assertRaisesRegex(ValueError,'sources differ'):
            graveyard.prepare_presentation(replace(self.library,source='/other/master.db'),self.library,settings,{'local'},imported={})

    def test_present_native_row_needs_exact_uuid_raw_and_canonical_identity(self):
        adopted = self.adopt()
        track = Track('local', 'Returned', '', 'file:///canonical/song.wav',
                      source_native_id='1', source_uuid=UID, source_native_path='/native/song.wav')
        library = replace(self.library, tracks_by_id={'local': track})
        self.assertEqual(self.disposed(adopted, library), {'local'})
        for change in ({'source_uuid': 'changed'}, {'source_native_id': '2'}, {'imported': True},
                       {'source_native_path': '/replacement/song.wav'}, {'location_uri': 'file:///replacement/song.wav'}):
            with self.subTest(change=change):
                changed = replace(library, tracks_by_id={'local': replace(track, **change)})
                self.assertEqual(self.disposed(adopted, changed), set())

    def test_old_active_target_supplies_raw_but_inactive_missing_raw_stays_missing(self):
        plan, result, old = evidence(raw=False)
        adopted = self.adopt(history={'local': old}, plan=plan, result=result)
        self.assertEqual(self.record(adopted)['native_path'], '/native/song.wav')
        plan['targets'] = []; plan['selections'][0]['native_active'] = False
        plan, result, old = terminal(plan)
        adopted = self.adopt(history={'local': old}, plan=plan, result=result)
        self.assertIsNone(self.record(adopted)['native_path'])
        self.assertEqual(self.disposed(adopted), {'local'})
        track = Track('local', 'Returned', '', 'file:///canonical/song.wav', source_native_id='1', source_uuid=UID)
        self.assertEqual(self.disposed(adopted, replace(self.library, tracks_by_id={'local': track})), set())

    def test_unregistered_import_matches_only_its_exact_local_canonical_path_without_inventing_raw(self):
        plan, result, old = evidence(raw=False, imported=True)
        adopted = self.adopt(history={'local': old}, plan=plan, result=result)
        self.assertIsNone(self.record(adopted)['native_path'])
        track = Track('local', 'Import', '', 'file:///canonical/song.wav', imported=True)
        library = replace(self.library, tracks_by_id={'local': track})
        self.assertEqual(self.disposed(adopted, library), {'local'})
        for change in ({'location_uri': 'file:///changed/song.wav'}, {'source_native_id': 'local'},
                       {'source_native_path': '/native/song.wav'}, {'source_uuid': UID}, {'imported': False}):
            with self.subTest(change=change):
                self.assertEqual(self.disposed(adopted, replace(library, tracks_by_id={'local': replace(track, **change)})), set())

    def test_kept_import_can_use_only_original_operations_exact_shared_file_alias_without_native_raw_inference(self):
        plan, result, old = kept_import()
        adopted = self.adopt(history={'local': old}, plan=plan, result=result)
        record = self.record(adopted)
        self.assertIsNone(record['native_path'])
        self.assertEqual(record['import_aliases'], ['/saved/alias/song.wav'])
        track = Track('local', 'Kept import', '', 'file:///saved/alias/song.wav', imported=True)
        library = replace(self.library, tracks_by_id={'local': track})
        with mock.patch.object(Path, 'resolve', side_effect=AssertionError('No current alias inference')), \
                mock.patch.object(Path, 'stat', side_effect=AssertionError('No filesystem IO')):
            self.assertEqual(self.disposed(adopted, library), {'local'})
            for change in ({'location_uri': 'file:///other/alias/song.wav'}, {'imported': False},
                           {'source_native_id': 'local'}, {'source_uuid': UID}):
                self.assertEqual(self.disposed(adopted, replace(library, tracks_by_id={'local': replace(track, **change)})), set())
        plan.pop('retained'); plan, result, old = terminal(plan)
        old.update(kept=True)
        adopted = self.adopt(history={'local': old}, plan=plan, result=result)
        self.assertEqual(self.disposed(adopted, library), set())

    def test_conflicting_or_malformed_original_retention_cannot_supply_import_aliases(self):
        changes = []
        for key, value in (('ID', 'different'), ('UUID', UID), ('rb_local_deleted', 1),
                           ('rb_local_deleted', False), ('FolderPath', 'relative.wav')):
            plan, _, _ = kept_import(); plan['retained'][0]['references'][0]['row'][key] = value
            changes.append(plan)
        plan, _, _ = kept_import(); plan['retained'] *= 2; changes.append(plan)
        plan, _, _ = kept_import(); plan['retained'][0]['references'] *= 2; changes.append(plan)
        plan, _, _ = kept_import(); plan['missing'] = ['/canonical/song.wav']; changes.append(plan)
        plan, _, _ = kept_import(); plan['selections'][0]['missing'] = True; changes.append(plan)
        plan, _, _ = kept_import(); plan['audio'] = [dict(path='/canonical/song.wav', size=100, sha256='a' * 64)]; changes.append(plan)
        for plan in changes:
            plan, result, old = terminal(plan); result['trash'] = {}; old.update(kept=True, trash='')
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                self.adopt(history={'local': old}, plan=plan, result=result)

    def test_edited_or_removed_original_receipt_and_tampered_adoption_key_cannot_suppress(self):
        for field in self.old:
            adopted = self.adopt(); adopted['local'][field] = 'changed'
            self.assertEqual(self.disposed(adopted), set())
        for value in (0, 0.0):
            adopted = self.adopt(); adopted['local']['kept'] = value
            self.assertEqual(self.disposed(adopted), set())
        plan, result, old = kept_import()
        adopted = self.adopt(history={'local': old}, plan=plan, result=result)
        adopted['local']['kept'] = 1
        self.assertEqual(self.disposed(adopted), set())
        adopted = self.adopt(); adopted.pop('local')
        self.assertEqual(self.disposed(adopted), set())
        adopted = self.adopt(); self.record(adopted)['trash'] = '/other-trash/song.wav'
        self.assertEqual(self.disposed(adopted), set())

    def test_result_must_prove_original_bytes_confirmation_terminal_outcome_and_exact_source_file(self):
        for field, value in (('format', 'future'), ('operation_id', str(UID)), ('source', '/other/master.db'),
            ('library_id', '456'), ('source_file_id', [1, 3]), ('source_file_id', [True, 2]),
            ('outcome', 'rolled-back'), ('plan_sha256', 'b' * 64), ('selection_sha256', 'c' * 64), ('native_only', True)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.adopt(result={**self.result, field: value})
        with self.assertRaises(ValueError):
            self.adopt(plan={**self.plan, 'unconfirmed': True})

    def test_same_operation_receipt_path_trash_kept_or_plan_mismatch_refuses_atomically(self):
        for field, value in (('path', '/changed/song.wav'), ('trash', ''), ('kept', True), ('plan_sha256', 'd' * 64)):
            history = deepcopy(self.history); history['local'][field] = value; before = deepcopy(history)
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.adopt(history=history)
            self.assertEqual(history, before)

    def test_other_operations_and_unrecognized_legacy_records_are_never_attributed(self):
        for old in ({**self.old, 'operation_id': UID}, {**self.old, 'format': 'future'}, {'path': self.old['path']}):
            history = {'local': old}
            self.assertEqual(self.adopt(history=history), history)

    def test_incomplete_unaccepted_or_unsupported_original_authority_refuses(self):
        authorities = [dict(database='/source/master.db', library_id='123')]
        for key, value in (('accepted', False), ('accepted', 1), ('schema_sha256', 'invalid'),
                           ('application_version', 'unsupported'), ('unsynced_accepted', 1)):
            authorities.append({**self.plan['authority'], key: value})
        for authority in authorities:
            plan, result, old = terminal({**self.plan, 'authority': authority})
            with self.subTest(authority=authority), self.assertRaises(ValueError):
                self.adopt(history={'local': old}, plan=plan, result=result)

    def test_rekeyed_record_cannot_change_preserved_legacy_fields_or_original_logical_key(self):
        for field, value in (('path', '/other/song.wav'), ('trash', '/other-trash/song.wav'),
                             ('operation_id', UID), ('kept', True), ('plan_sha256', 'e' * 64),
                             ('local_id', 'other-local')):
            adopted = self.adopt(); record = self.record(adopted); record[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                legacy.record_key(record)

    def test_direct_match_independently_refuses_foreign_library(self):
        adopted = self.adopt(); record = self.record(adopted)
        self.assertFalse(legacy.matches(record, legacy.record_key(record), adopted,
            replace(self.library, source='/other/master.db'), verified=True, identities=(set(), set())))

    def test_canonical_save_refusal_preserves_old_history_and_cold_retry_round_trips_portably(self):
        from soundbox.state_repository import StateRepository, portable_state
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'library.json'; repository = StateRepository(path); repository.load()
            before = {'hidden_tracks': ['local'], 'settings': {graveyard.DISPOSAL_KEY: deepcopy(self.history)}}
            repository.save(before); original = portable_state(path)
            successor = deepcopy(before); successor['settings'][graveyard.DISPOSAL_KEY] = self.adopt()
            with mock.patch.object(repository.area, 'publish', side_effect=OSError('refused canonical save')):
                with self.assertRaises(OSError):
                    repository.save(successor)
            self.assertEqual(portable_state(path), original)
            cold = StateRepository(path); self.assertEqual(cold.load(), before)
            cold.save(successor)
            loaded = json.loads(portable_state(path)); history = loaded['settings'][graveyard.DISPOSAL_KEY]
            self.assertEqual(self.disposed(history), {'local'})
            self.assertEqual(history['local'], self.old)

    def test_duplicate_selections_targets_and_conflicting_raw_fact_refuse_even_with_fresh_confirmation(self):
        changes = []
        plan = deepcopy(self.plan); plan['selections'] *= 2; changes.append(plan)
        plan = deepcopy(self.plan); plan['targets'] *= 2; changes.append(plan)
        plan = deepcopy(self.plan); plan['selections'][0]['native_path'] = '/conflict/song.wav'; changes.append(plan)
        plan = deepcopy(self.plan); plan['targets'][0]['uuid'] = OPERATION; changes.append(plan)
        plan = deepcopy(self.plan); plan['selections'][0]['native_active'] = 1; changes.append(plan)
        plan = deepcopy(self.plan); plan['selections'][0]['keep_file'] = 0; changes.append(plan)
        for plan in changes:
            plan, result, old = terminal(plan)
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                self.adopt(history={'local': old}, plan=plan, result=result)

    def test_ambiguous_json_non_object_and_missing_terminal_bytes_refuse(self):
        for raw in (b'{}', b'[]', b'', b'{"operation_id":"a","operation_id":"b"}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                legacy.adopt(self.history, self.scope, [1, 2], raw, encoded(self.result))
        with self.assertRaises(ValueError):
            legacy.adopt(self.history, self.scope, [1, 2], encoded(self.plan), b'{}')

    def test_malformed_saved_adoption_is_read_only_and_never_breaks_row_filters(self):
        for field in ('source', 'source_kind', 'library_id', 'local_id', 'native_id', 'uuid',
                      'native_path', 'source_file_id', 'legacy_sha256'):
            for value in (None, {}, [], 42):
                adopted = self.adopt(); record = self.record(adopted); record[field] = value
                # A syntactically valid map digest alone must not grant matching.
                old_key = next(k for k, v in adopted.items() if v is record)
                adopted['legacy-terminal:' + _digest(record)] = adopted.pop(old_key)
                before = deepcopy(adopted)
                with self.subTest(field=field, value=value):
                    if field == 'native_path' and value is None:
                        # Missing raw path is valid for verified absence only.
                        self.assertEqual(self.disposed(adopted), {'local'})
                    else:
                        self.assertEqual(self.disposed(adopted), set())
                    self.assertEqual(adopted, before)

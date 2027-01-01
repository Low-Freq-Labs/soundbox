"""Copied native facts drive the default analysed Save on disposable SQLCipher DBs.

Permission JSON here is explicitly generated fixture setup, never an issuer or
an acceptance claim for a user's source. No profile selector bypass is used.
"""
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import threading
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from desktop.metadata_controller import ACKS, KEY, MetadataController
from soundbox import libcache, rekordbox_hot_cue_profile as analysed
from soundbox import rekordbox_metadata_field_store as native
from soundbox.rekordbox_write import _connect
from soundbox.state_repository import read_state
from tests import test_metadata_save_controller as fixture


class CopiedAnalysedSave(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from tests.support.native_retention import validated_field_markers
        self.markers = validated_field_markers(self)
        self.case = fixture.CompleteSaveController()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.w = self.case.w
        self.tags = self.case.tags
        self.database = Path(self.w.lib.source)
        self.audio = self.case.case.root / 'generated.wav'
        self.audio.write_bytes(b'generated audio bytes must remain exact')
        self.companions = []
        for suffix in ('.DAT', '.EXT', '.2EX'):
            path = self.audio.with_suffix(suffix)
            path.write_bytes(b'generated opaque companion ' + suffix.encode())
            self.companions.append(path)
        self.sql("UPDATE djmdContent SET Analysed=105,HotCueAutoLoad='on',FileType=11,"
                 "ServiceID=0,ContentLink=14,AlbumID='',DeliveryControl='on',FolderPath=? WHERE ID='1'",
                 (str(self.audio),))
        # The actual helper opens a read-only copied source and its real IPC
        # carries the exact prepared cells. Cache14 must carry those same cells.
        copied = self.case.case.reader.read_preview(self.database)
        cache = self.case.case.root / 'copied-library.json'
        libcache.dump(copied, cache)
        self.w.lib = libcache.load(cache)
        self.assertIsNotNone(self.w.lib)
        self.assertEqual(self.w.lib.tracks_by_id['1'].source_metadata_raw,
                         copied.tracks_by_id['1'].source_metadata_raw)
        self.grant = native.FieldAuthority(str(self.database), self.w.lib.source_library_id,
            self.case.case.schema, 'hot_cue_auto_load', analysed.PROFILE, True,
            format=native.AUTHORITY_FORMAT_V2)
        self.permission = self.tags.data_root / native.authority_filename(
            'hot_cue_auto_load', profile=analysed.PROFILE)
        self.permission.write_text(json.dumps(asdict(self.grant)))
        self.configure_production()

    def sql(self, statement, parameters=()):
        connection = _connect(self.database)
        try:
            return list(connection.execute(statement, parameters))
        finally:
            connection.close()

    def raw(self):
        connection = _connect(self.database, readonly=True)
        try:
            cursor = connection.execute("SELECT * FROM djmdContent WHERE ID='1'")
            return dict(zip((column[0] for column in cursor.description), cursor.fetchone(), strict=True))
        finally:
            connection.close()

    def counter(self):
        return self.sql("SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'")[0][0]

    def configure_production(self):
        self.tags.configure(self.w.lib, True)
        self.assertTrue(self.tags.set_native_version_observation(
            (str(self.w.lib.source), self.w.lib.source_library_id), native.APPLICATION_VERSION,
            epoch=self.tags.metadata_permission_epoch))
        old = self.case.controller
        loader = old.loader
        old.stop()
        self.controller = MetadataController(self.w, loader=loader)
        self.case.controller = self.controller
        self.case.case.controller = self.controller
        self.w.metadata_controller = self.controller
        publish = self.case.case.publish

        def completed(library, ids):
            publish(library, ids)
            self.tags.configure(library, True)

        self.w._publish_metadata_library = completed
        route = self.controller.whole_saves
        self.assertEqual(route.profile_selector, self.tags.select_metadata_save_profiles)
        self.assertEqual(route.profile_factory, self.tags.make_metadata_profile_store)
        self.assertEqual(route.profile_capabilities, self.tags.metadata_save_capabilities)
        self.w._save_state()

    def wait(self, predicate):
        self.case.wait(predicate)

    def attention(self):
        return (bool(self.controller.pending) and bool(self.controller.pending[0]['error'])
                and not self.tags.owned and not self.case.case.coordinator.pending)

    def untouched(self):
        return dict(other=self.sql("SELECT * FROM djmdContent WHERE ID!='1' ORDER BY ID"),
                    files={path: path.read_bytes() for path in
                        (self.audio, *self.companions, self.database.with_name('masterPlaylists6.xml'))})

    def verify_retirement(self, requests):
        from soundbox.native_ack import pending_acks
        from soundbox.rekordbox_metadata_store import retire_native_ack

        # The lightweight host has no MainWindow retirement dispatcher.
        repository = self.w._state_repository
        tickets = pending_acks(repository)
        self.assertCountEqual([(t.domain, t.operation_id) for t in tickets],
                              [('metadata', r['operation_id']) for r in requests])
        for ticket in tickets:
            retire_native_ack(repository, ticket)
        self.assertFalse(pending_acks(repository))
        for name in ('baseline.db', 'edit-results/*'):
            self.assertFalse(list(repository.area.root.rglob(name)))

    def test_default_prepared_selection_causal_off_on_reaches_durable_ack_and_exact_retirement(self):
        before = self.raw()
        controls = self.untouched()
        counter = self.counter()
        apply = native.SourceMetadataFieldStore.apply
        applied = []

        def admitted(store, request, **kwargs):
            saved = read_state(self.w._state_repository.path)['settings'][KEY]
            matching = [row for job in saved for row in job['request']['fields']
                        if row['request'] == request]
            self.assertEqual(len(matching), 1, 'SQL preceded durable exact request capture')
            self.assertEqual(request['profile'], analysed.PROFILE)
            applied.append(deepcopy(request))
            return apply(store, request, **kwargs)

        with mock.patch.object(native.SourceMetadataFieldStore, 'apply', admitted):
            with mock.patch.object(self.controller, 'schedule'):
                self.assertTrue(self.case.enqueue_durable('1', {'hotCueAutoLoad': 'Off'}))
                self.assertTrue(self.case.enqueue_durable('1', {'hotCueAutoLoad': 'On'}))
                successor = self.controller.pending[1]['request']['fields'][0]
                self.assertEqual(successor['value'], 'ON')
                self.assertIsNotNone(successor['predecessor'])
                self.assertIsNone(successor['request'])
            self.controller.schedule()
            self.wait(self.case.done)
        self.assertEqual([(row['expected'], row['value']) for row in applied], [('on', ''), ('', 'ON')])
        after = self.raw()
        changed = {name for name in before if before[name] != after[name]}
        self.assertEqual(changed, {'HotCueAutoLoad', 'TrackInfoUpdated', 'rb_local_usn', 'updated_at'})
        self.assertEqual(after['HotCueAutoLoad'], 'ON')
        self.assertEqual(self.counter(), counter + 4)
        self.assertEqual(self.untouched(), controls)
        saved = read_state(self.w._state_repository.path)['settings']
        self.assertEqual(saved[KEY], [])
        self.assertEqual(saved[ACKS], [])
        self.assertEqual(self.w.lib.tracks_by_id['1'].source_metadata_raw['HotCueAutoLoad'], 'ON')
        for request in applied:
            marker = self.markers[request['operation_id']]
            self.assertEqual((marker['format'], marker['profile']), (native.ACK_FORMAT_V2, analysed.PROFILE))
        self.verify_retirement(applied)

    def test_default_genuine_on_noop_keeps_lowercase_and_writes_no_native_sql(self):
        before = self.raw()
        counter = self.counter()
        with mock.patch.object(native.SourceMetadataFieldStore, 'apply',
                               side_effect=AssertionError('A noop cannot invoke native apply')):
            self.assertTrue(self.controller.enqueue('1', {'hotCueAutoLoad': 'On'}))
            self.wait(self.case.done)
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.counter(), counter)

    def test_missing_each_eligibility_cell_refuses_before_intent_or_source_io(self):
        track = self.w.lib.tracks_by_id['1']
        raw = track.source_metadata_raw
        before = read_state(self.w._state_repository.path)
        with mock.patch.object(self.controller.whole_saves, '_store',
                               side_effect=AssertionError('No gesture-time source IO')):
            for column in analysed.ELIGIBILITY_COLUMNS:
                with self.subTest(column=column):
                    track.source_metadata_raw = {key: value for key, value in raw.items() if key != column}
                    self.assertFalse(self.controller.enqueue('1', {'hotCueAutoLoad': 'Off'}))
                    self.assertFalse(self.controller.pending)
        track.source_metadata_raw = raw
        self.assertEqual(read_state(self.w._state_repository.path), before)
        self.assertEqual(self.raw()['HotCueAutoLoad'], 'on')

    def test_typed_ineligible_cached_cells_and_uppercase_on_to_off_never_gain_a_profile(self):
        track = self.w.lib.tracks_by_id['1']
        raw = track.source_metadata_raw
        cases = {'Analysed': (True, 105.0, '105', 0, None), 'FileType': ('11', False, 1),
            'ServiceID': (False, '0', None, 1), 'ContentLink': ('14', True, None, 0),
            'usn': (0, '', '0'), 'AlbumID': (0, 'album'), 'DeliveryControl': ('ON', '', None),
            'rb_data_status': (False, '0', 1), 'rb_local_data_status': (False, '0', 1),
            'rb_local_deleted': (False, '0', 1), 'rb_local_synced': (False, '0', 1),
            'HotCueAutoLoad': (None, False, 'off', 'ON')}
        before = read_state(self.w._state_repository.path)
        for column, values in cases.items():
            for value in values:
                with self.subTest(column=column, value=value):
                    track.source_metadata_raw = {**raw, column: value}
                    self.assertFalse(self.controller.enqueue('1', {'hotCueAutoLoad': 'Off'}))
                    self.assertFalse(self.controller.pending)
        track.source_metadata_raw = raw
        self.assertEqual(read_state(self.w._state_repository.path), before)

    def test_old_schema13_cache_supplies_no_eligibility_and_refuses_default_route(self):
        path = self.case.case.root / 'schema13-cache.json'
        libcache.dump(self.w.lib, path)
        old = json.loads(path.read_bytes())
        old['schema'] = 13
        old['tracks'] = [row[:26] for row in old['tracks']]
        path.write_text(json.dumps(old))
        self.w.lib = libcache.load(path)
        self.assertIsNotNone(self.w.lib)
        self.assertEqual(self.w.lib.tracks_by_id['1'].source_metadata_raw, {})
        self.tags.configure(self.w.lib, True)
        self.assertFalse(self.controller.enqueue('1', {'hotCueAutoLoad': 'Off'}))
        self.assertFalse(self.controller.pending)

    def test_coexisting_bare_permission_remains_ambiguous_without_changing_either_slot(self):
        bare = replace(self.grant, profile=native.profile_for('hot_cue_auto_load'), format=native.AUTHORITY_FORMAT)
        path = self.tags.data_root / native.authority_filename('hot_cue_auto_load')
        path.write_text(json.dumps(asdict(bare)))
        old_bytes = path.read_bytes()
        new_bytes = self.permission.read_bytes()
        self.tags.configure(self.w.lib, True)
        self.assertFalse(self.controller.enqueue('1', {'hotCueAutoLoad': 'Off'}))
        self.assertEqual((path.read_bytes(), self.permission.read_bytes()), (old_bytes, new_bytes))
        self.assertFalse(self.controller.pending)

    def test_revocation_after_durable_admission_blocks_sql_then_retry_keeps_operation(self):
        with mock.patch.object(self.controller, 'schedule'):
            self.assertTrue(self.case.enqueue_durable('1', {'hotCueAutoLoad': 'Off'}))
            original = deepcopy(self.controller.pending[0]['request'])
            self.permission.write_text(json.dumps(asdict(replace(self.grant, accepted=False))))
        self.controller.schedule()
        self.wait(self.attention)
        self.assertEqual(self.counter(), 40)
        self.assertEqual(self.raw()['HotCueAutoLoad'], 'on')
        self.assertEqual(self.controller.pending[0]['request'], original)
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][KEY][0]['request'], original)
        self.permission.write_text(json.dumps(asdict(self.grant)))
        self.tags.configure(self.w.lib, True)
        self.assertTrue(self.controller.retry())
        self.wait(self.case.done)
        self.assertEqual(self.counter(), 42)

    def test_stale_fresh_envelope_after_cached_admission_blocks_before_source_mutation(self):
        with mock.patch.object(self.controller, 'schedule'):
            self.assertTrue(self.case.enqueue_durable('1', {'hotCueAutoLoad': 'Off'}))
            self.sql("UPDATE djmdContent SET ServiceID=1 WHERE ID='1'")
        self.controller.schedule()
        self.wait(self.attention)
        self.assertEqual(self.raw()['HotCueAutoLoad'], 'on')
        self.assertEqual(self.counter(), 40)
        self.assertFalse(self.case.case.published)

    def test_failed_canonical_ack_retries_receipt_without_reapplying_native_switch(self):
        repository = self.w._state_repository
        original = repository.commit_patch
        failed = []

        def commit(patch, **kwargs):
            replacements, _ = patch.edits()
            if replacements.get(('settings', KEY)) == [] and not failed:
                failed.append(True)
                raise OSError('Generated analysed ACK storage refusal')
            return original(patch, **kwargs)

        with mock.patch.object(repository, 'commit_patch', side_effect=commit):
            self.assertTrue(self.controller.enqueue('1', {'hotCueAutoLoad': 'Off'}))
            self.wait(lambda: bool(self.controller._state_commit_error))
        self.assertEqual(self.counter(), 42)
        saved = read_state(repository.path)['settings'][KEY][0]['request']
        self.assertEqual(saved['cursor'], 0)
        request = deepcopy(saved['fields'][0]['request'])
        with mock.patch.object(native.SourceMetadataFieldStore, '_apply_rows',
                               side_effect=AssertionError('Receipt retry repeated native SQL')):
            self.assertTrue(self.controller.retry())
            self.wait(self.case.done)
        self.assertEqual(self.counter(), 42)
        self.assertEqual(self.raw()['HotCueAutoLoad'], '')
        marker = self.markers[request['operation_id']]
        self.assertEqual(marker['format'], native.ACK_FORMAT_V2)
        self.verify_retirement([request])

    def test_verification_loss_after_frozen_capture_fences_default_factory_and_sql(self):
        with mock.patch.object(self.controller, 'schedule'):
            self.assertTrue(self.case.enqueue_durable('1', {'hotCueAutoLoad': 'Off'}))
            self.controller.pump()
            self.wait(lambda: bool(self.controller.pending[0]['request']['fields'][0]['request'])
                      and not self.tags.owned and not self.case.case.coordinator.pending)
            before = deepcopy(self.controller.pending)
            self.tags.configure(self.w.lib, False)
            with mock.patch.object(self.tags, '_run_source_job') as dispatch:
                self.controller.pump()
                dispatch.assert_not_called()
            self.assertEqual(self.controller.pending, before)
            self.assertEqual(self.counter(), 40)
            self.tags.configure(self.w.lib, True)
            self.assertTrue(self.tags.set_native_version_observation(
                (str(self.w.lib.source), self.w.lib.source_library_id), native.APPLICATION_VERSION,
                epoch=self.tags.metadata_permission_epoch))
        self.controller.schedule()
        self.wait(self.case.done)

    def test_restore_generation_during_default_store_construction_fences_late_apply(self):
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        original = self.controller.whole_saves.profile_factory

        def held(lib, field, *, profile):
            store = original(lib, field, profile=profile)
            entered.set()
            if not release.wait(10):
                raise RuntimeError('Generated admission release timed out')
            return store

        with mock.patch.object(self.controller.whole_saves, 'profile_factory', held), \
                mock.patch.object(self.controller, 'schedule'):
            self.assertTrue(self.case.enqueue_durable('1', {'hotCueAutoLoad': 'Off'}))
            self.controller.pump()
            self.wait(entered.is_set)
            self.w._state_repository.area.generation += 1
            self.w._state_repository.load()
            release.set()
            self.wait(lambda: not self.tags.owned)
        self.controller.timer.stop()
        self.assertEqual(self.counter(), 40)
        self.assertEqual(self.raw()['HotCueAutoLoad'], 'on')
        self.assertTrue(self.controller.pending)
        self.assertFalse(self.case.case.published)

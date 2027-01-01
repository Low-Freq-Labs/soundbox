"""Whole metadata Saves cross real source/worker/canonical boundaries on TEMP DBs."""
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest import mock
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from desktop import metadata_save_controller as jobs
from desktop.metadata_controller import ACKS, KEY, MetadataController, _validate_queue
from desktop.metadata_batch import prefix
from soundbox import metadata_fields, metadata_save, rekordbox_db, rekordbox_cue_store as cues
from soundbox import rekordbox_hot_cue_profile as analysed
from soundbox import rekordbox_metadata_field_store as native
from soundbox.state_repository import read_state
from soundbox.library import Library, Track
from tests import test_metadata_batch as fixture


class CompleteSaveWrapperSchema(unittest.TestCase):
    def wrapper(self):
        scope = dict(source='/synthetic/master.db', kind='rekordbox-db', library_id='123')
        binding = dict(local_id='1', native_id='1', track_uuid='00000000-0000-4000-8000-000000000001',
                       path='/synthetic/song.wav')
        overlays, _ = metadata_save.capture_overlays({}, {}, '1', ('year',))
        save = metadata_save.build(scope, binding, {'year': '2026'}, {'ReleaseYear': 0},
            profiles={'year': next(iter(metadata_fields.field_contract('year').profiles))}, overlays=overlays)
        return dict(format=jobs.FORMAT, id=save['id'], source=scope['source'], library_id='123',
                    **binding, field='save', value='', request=save, retry=False, error='')

    def test_complete_wrapper_binding_and_nested_operations_share_global_fifo_identity(self):
        wrapper = self.wrapper(); _validate_queue([wrapper])
        legacy = {key: value for key, value in wrapper.items() if key != 'format'}
        legacy.update(id=wrapper['request']['fields'][0]['operation_id'], field='title', value='Title', request=None)
        for queue in ([legacy, wrapper], [wrapper, legacy], [wrapper, deepcopy(wrapper)]):
            with self.assertRaises(ValueError):_validate_queue(queue)
        for key, value in (('id', 'a' * 32), ('source', '/other/master.db'), ('native_id', '2'),
                           ('track_uuid', '00000000-0000-4000-8000-000000000002'), ('path', '/other/song.wav'),
                           ('field', 'title'), ('value', '2026'), ('format', 'unknown-save-format')):
            with self.subTest(key=key), self.assertRaises(ValueError):_validate_queue([{**wrapper, key: value}])

    def test_selected_display_never_leaks_wrapper_field_or_raw_integer_types(self):
        wrapper = self.wrapper()
        self.assertEqual(jobs.display_fields(wrapper), {'year': '2026'})
        self.assertNotIn('save', jobs.display_fields(wrapper))

    def test_changed_numeric_type_cannot_retain_a_late_complete_save_owner(self):
        wrapper = self.wrapper(); changed = deepcopy(wrapper)
        changed['request']['fields'][0]['raw_expected'] = 0.0
        self.assertEqual(wrapper, changed)
        self.assertFalse(jobs.same_job(wrapper, changed))
        self.assertIsNone(MetadataController._retains(SimpleNamespace(pending=[changed]), wrapper))

    def test_malformed_retirement_leaves_return_attention_without_attribute_errors(self):
        for entry in (None, [], 'invalid'):
            controller = SimpleNamespace(window=SimpleNamespace(settings={ACKS: [{'entry': entry, 'error': ''}]}))
            self.assertTrue(MetadataController._retirement_error(controller))

    def presentation_host(self, count=500, queued=20):
        tracks = {str(index): Track(str(index), 'Song', 'Artist', f'file:///synthetic/{index}.wav',
                    source_uuid=f'00000000-0000-4000-8000-{index:012d}') for index in range(1, count + 1)}
        pending = []
        for key, track in list(tracks.items())[:queued]:
            job = self.wrapper()
            binding = dict(local_id=key, native_id=key, track_uuid=track.source_uuid, path=str(track.path))
            job.update(binding); job['request']['binding'] = binding
            pending.append(job)
        host = SimpleNamespace(lib=Library(tracks, [], '/synthetic/master.db', source_kind='rekordbox-db',
                                           source_library_id='123'), settings={KEY: pending})
        controller = SimpleNamespace(window=host, pending=pending, _migration_error=lambda: '',
                                     _retirement_error=lambda: '', _state_commit_error='')
        def queue_error():
            _validate_queue(pending)
            return ''
        controller.queue_error = queue_error
        return controller

    def test_browser_projection_validates_only_the_selected_saves_not_every_row_times_the_fifo(self):
        controller = self.presentation_host()
        with mock.patch.object(jobs, 'validate_job', wraps=jobs.validate_job) as validate:
            rows = [MetadataController.display_fields(controller, track)
                    for track in controller.window.lib.tracks_by_id.values()]
            self.assertEqual(validate.call_count, 20)
            self.assertEqual(sum(bool(row) for row in rows), 20)
            controller.queue_error()
            self.assertEqual(validate.call_count, 40)

    def test_malformed_selected_save_never_supplies_display_but_unrelated_rows_keep_their_drafts(self):
        controller = self.presentation_host(count=2, queued=2)
        controller.pending[1]['request']['fields'][0]['raw_expected'] = 0.0
        self.assertEqual(MetadataController.display_fields(controller, controller.window.lib.tracks_by_id['1']), {'year': '2026'})
        self.assertEqual(MetadataController.display_fields(controller, controller.window.lib.tracks_by_id['2']), {})
        with self.assertRaises((ValueError, native.WriteProofError)):controller.queue_error()


class CompleteSaveController(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.case = fixture.MetadataBatch()
        self.case.canonical_data = True
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.choose_manual_mode('original'); self.case.controller.stop()
        self.w = self.case.w; self.tags = self.case.tags
        self.enterContext(mock.patch.object(cues, '_installed_version', return_value=native.APPLICATION_VERSION))
        from soundbox.rekordbox_write import _connect
        connection = _connect(self.w.lib.source)
        try:
            connection.execute("UPDATE djmdContent SET Analysed=0,TrackInfoUpdated='1',ReleaseYear=0,Rating=0,HotCueAutoLoad='' WHERE ID='1'")
        finally:connection.close()
        self.w.lib = rekordbox_db.load_live(self.w.lib.source, resolve_media_paths=False)
        self.tags.lib = self.w.lib; self.tags.verified = True
        old_loader = self.case.controller.loader
        def factory(lib, field):
            profile = native.profile_for(field)
            return native.SourceMetadataFieldStore(native.FieldAuthority(str(lib.source), lib.source_library_id,
                self.case.schema, field, profile, True), self.tags.data_root)
        self.factory = factory
        self.controller = MetadataController(self.w, loader=old_loader, field_store_factory=factory)
        self.case.controller = self.controller; self.w.metadata_controller = self.controller
        self.w._state_committer = self.case.coordinator
        self.w._save_state()

    def test_cleanup_joins_pending_ticket_inventory_before_fixture_removal(self):
        from desktop import native_ack
        from PySide6.QtCore import QTimer
        entered, release = threading.Event(), threading.Event()

        def delayed_inventory(repository):
            entered.set()
            if not release.wait(5):
                raise AssertionError('Inventory release timed out')
            return ()

        self.w._rekordbox_source_verified = True
        with mock.patch.object(native_ack, 'pending_acks', side_effect=delayed_inventory):
            native_ack.schedule_retirement(self.w, startup=True)
            dispatcher = self.w._native_ack_dispatch
            try:
                self.assertTrue(entered.wait(2))
                QTimer.singleShot(0, release.set)
                self.case.cleanup()
                self.assertFalse(dispatcher.owner.pending)
            finally:
                release.set()
                dispatcher.owner.join()

    def wait(self, predicate):self.case.wait(predicate)

    def enqueue_durable(self, *args, **kwargs):
        return self.case.enqueue_durable(*args, **kwargs)

    def configure_analysed_route(self, *, explicit=True):
        from soundbox.rekordbox_write import _connect
        connection = _connect(self.w.lib.source)
        try:
            connection.execute("UPDATE djmdContent SET Analysed=105,HotCueAutoLoad='on',"
                "FileType=11,ServiceID=0,ContentLink=14,AlbumID='',DeliveryControl='on' WHERE ID='1'")
        finally:
            connection.close()
        self.w.lib = rekordbox_db.load_live(self.w.lib.source, resolve_media_paths=False)
        self.tags.lib = self.w.lib
        permission = [True]

        def factory(lib, field, *, profile):
            if not permission[0]:
                raise native.WriteProofError('Generated profile permission revoked')
            authority = native.FieldAuthority(str(lib.source), lib.source_library_id,
                self.case.schema, field, profile, True, format=native.AUTHORITY_FORMAT_V2)
            return native.SourceMetadataFieldStore(authority, self.tags.data_root)

        route = self.controller.whole_saves
        route.profile_factory = factory
        route.profile_capabilities = lambda lib: {('hot_cue_auto_load', analysed.PROFILE): None}
        route.profile_selector = ((lambda lib, track, names, capabilities:
                                  {'hot_cue_auto_load': analysed.PROFILE}) if explicit else None)
        return permission

    def finished_or_attention(self):
        return self.done() or any(job['error'] for job in self.controller.pending) or bool(self.controller._retirement_error())

    def configure_mixed_analysed_route(self, *, revoke_after_capture=False):
        self.configure_analysed_route()
        from soundbox.rekordbox_write import _connect
        connection = _connect(self.w.lib.source)
        try:
            connection.execute("UPDATE djmdContent SET Lyricist='Unchanged lyricist' WHERE ID='1'")
        finally:
            connection.close()
        self.w.lib = rekordbox_db.load_live(self.w.lib.source, resolve_media_paths=False)
        self.tags.lib = self.w.lib
        route = self.controller.whole_saves
        hot_factory = route.profile_factory
        profiles = {'hot_cue_auto_load': analysed.PROFILE, 'lyricist': native.profile_for('lyricist')}
        route.profile_capabilities = lambda lib: {(name, profile): None for name, profile in profiles.items()}
        route.profile_selector = lambda lib, track, names, capabilities: {name: profiles[name] for name in names}
        permission = [True]

        def factory(lib, field, *, profile):
            if (revoke_after_capture and self.controller.pending
                    and self.controller.pending[0]['request']['fields'][0]['request'] is not None):
                permission[0] = False
            if field == 'lyricist':
                if not permission[0]:
                    raise native.WriteProofError('Generated later field permission revoked')
                return self.factory(lib, field)
            return hot_factory(lib, field, profile=profile)

        route.profile_factory = factory
        return permission

    def test_postcapture_later_noop_permission_revocation_blocks_first_switch_sql(self):
        self.configure_mixed_analysed_route(revoke_after_capture=True)
        counter = self.counter()
        self.assertTrue(self.enqueue_durable('1',
            {'hotCueAutoLoad': 'Off', 'lyricist': 'Unchanged lyricist'}))
        self.wait(self.finished_or_attention)
        self.assertTrue(self.controller.pending)
        self.assertIn('revoked', self.controller.pending[0]['error'])
        self.assertEqual(self.raw()['HotCueAutoLoad'], 'on')
        self.assertEqual(self.counter(), counter)

    def test_completed_analysed_prefix_envelope_drift_blocks_later_noop_ack(self):
        self.configure_mixed_analysed_route()
        original = self.controller._readback
        calls = []

        def drift(lib):
            calls.append(True)
            if len(calls) == 2:
                from soundbox.rekordbox_write import _connect
                connection = _connect(lib.source)
                try:
                    connection.execute("UPDATE djmdContent SET DeliveryControl='' WHERE ID='1'")
                finally:
                    connection.close()
            return original(lib)

        with mock.patch.object(self.controller, '_readback', drift):
            self.assertTrue(self.enqueue_durable('1',
                {'hotCueAutoLoad': 'Off', 'lyricist': 'Unchanged lyricist'}))
            self.wait(self.finished_or_attention)
        self.assertEqual(len(calls), 2)
        self.assertTrue(self.controller.pending)
        self.assertTrue(self.controller.pending[0]['error'])
        self.assertEqual(self.controller.pending[0]['request']['cursor'], 1)
        self.assertEqual(self.raw()['HotCueAutoLoad'], '')

    def test_analysed_production_route_refuses_missing_prepared_envelope_without_source_io(self):
        self.configure_analysed_route(explicit=False)
        self.w.lib.tracks_by_id['1'].source_metadata_raw.pop('ServiceID', None)
        before = read_state(self.w._state_repository.path)
        with mock.patch.object(self.controller.whole_saves, '_store', side_effect=AssertionError('Gesture read source')):
            self.assertFalse(self.enqueue_durable('1', {'hotCueAutoLoad': 'Off'}))
        self.assertEqual(read_state(self.w._state_repository.path), before)
        self.assertFalse(self.controller.pending)

    def test_analysed_generated_noop_and_causal_off_on_complete_with_exact_raw_case(self):
        self.configure_analysed_route()
        counter = self.counter()
        self.assertTrue(self.enqueue_durable('1', {'hotCueAutoLoad': 'On'}))
        self.wait(self.done)
        self.assertEqual(self.raw()['HotCueAutoLoad'], 'on')
        self.assertEqual(self.counter(), counter)
        with mock.patch.object(self.controller, 'schedule'):
            self.assertTrue(self.enqueue_durable('1', {'hotCueAutoLoad': 'Off'}))
            self.assertTrue(self.enqueue_durable('1', {'hotCueAutoLoad': 'On'}))
            second = self.controller.pending[1]['request']['fields'][0]
            self.assertEqual((second['raw_expected'], second['expected'], second['value']), ('on', 'on', 'ON'))
            self.assertIsNotNone(second['predecessor'])
            held = deepcopy(self.controller.pending)
            self.assertFalse(self.enqueue_durable('1', {'hotCueAutoLoad': 'Off'}))
            self.assertEqual(self.controller.pending, held)
        self.controller.schedule()
        self.wait(self.done)
        self.assertEqual(self.raw()['HotCueAutoLoad'], 'ON')
        self.assertEqual(self.counter(), counter + 4)

    def test_analysed_noop_reloads_permission_after_admission_before_ack(self):
        permission = self.configure_analysed_route()
        with mock.patch.object(self.controller, 'schedule'):
            self.assertTrue(self.enqueue_durable('1', {'hotCueAutoLoad': 'On'}))
            permission[0] = False
        self.controller.schedule()
        self.wait(self.finished_or_attention)
        self.assertTrue(self.controller.pending, 'Revoked no-op was acknowledged without its capability')
        self.assertIn('revoked', self.controller.pending[0]['error'])
        self.assertEqual(self.raw()['HotCueAutoLoad'], 'on')

    def test_analysed_noop_rejects_service_drift_before_fresh_ack(self):
        self.configure_analysed_route()
        with mock.patch.object(self.controller, 'schedule'):
            self.assertTrue(self.enqueue_durable('1', {'hotCueAutoLoad': 'On'}))
            from soundbox.rekordbox_write import _connect
            connection = _connect(self.w.lib.source)
            try:
                connection.execute("UPDATE djmdContent SET ServiceID=1 WHERE ID='1'")
            finally:
                connection.close()
        self.controller.schedule()
        self.wait(self.finished_or_attention)
        self.assertTrue(self.controller.pending, 'Ineligible no-op was acknowledged')
        self.assertTrue(self.controller.pending[0]['error'])

    def test_analysed_written_receipt_cannot_ack_after_final_readback_envelope_drift(self):
        self.configure_analysed_route()
        original = self.controller._readback

        def drift(lib):
            from soundbox.rekordbox_write import _connect
            connection = _connect(lib.source)
            try:
                connection.execute("UPDATE djmdContent SET ServiceID=1 WHERE ID='1'")
            finally:
                connection.close()
            return original(lib)

        with mock.patch.object(self.controller, '_readback', drift):
            self.assertTrue(self.enqueue_durable('1', {'hotCueAutoLoad': 'Off'}))
            self.wait(self.finished_or_attention)
        self.assertTrue(self.controller.pending, 'Ineligible final readback retired the queued Save')
        self.assertTrue(self.controller.pending[0]['error'])
        self.assertEqual(self.raw()['HotCueAutoLoad'], '')

    def done(self):
        return (not self.controller.admission_pending and not self.controller.pending and not self.w.settings.get(ACKS) and not self.tags.owned
                and not self.case.coordinator.pending and not self.controller.tasks.pending)

    def raw(self):
        from soundbox.rekordbox_write import _connect
        connection = _connect(self.w.lib.source, readonly=True)
        try:
            names = [row[1] for row in connection.execute('PRAGMA table_info(djmdContent)')]
            return dict(zip(names, connection.execute("SELECT * FROM djmdContent WHERE ID='1'").fetchone(), strict=True))
        finally:connection.close()

    def counter(self):
        from soundbox.rekordbox_write import _connect
        connection = _connect(self.w.lib.source, readonly=True)
        try:return connection.execute("SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'").fetchone()[0]
        finally:connection.close()

    def prepare_native_values(self, **values):
        from soundbox.rekordbox_write import _connect
        self.assertTrue(set(values) <= {'HotCueAutoLoad','Rating'})
        connection = _connect(self.w.lib.source)
        try:
            connection.execute('UPDATE djmdContent SET '+','.join('"'+key+'"=?' for key in values)
                + " WHERE ID='1'",tuple(values.values()))
        finally:connection.close()
        self.w.lib=rekordbox_db.load_live(self.w.lib.source,resolve_media_paths=False)
        self.tags.lib=self.w.lib

    def catalog_source(self):
        from soundbox.rekordbox_write import _connect
        connection = _connect(self.w.lib.source)
        try:
            for identity, scale in (('700', 'Am'), ('701', 'Em')):
                connection.execute('INSERT INTO djmdKey(ID,ScaleName,Seq,UUID,rb_local_deleted) VALUES (?,?,?,?,0)',
                                   (identity, scale, int(identity), 'key-' + identity))
            for identity, caption in (('5', 'Green'), ('7', 'Blue')):
                connection.execute('INSERT INTO djmdColor(ID,Commnt,SortKey,UUID,rb_local_deleted) VALUES (?,?,?,?,0)',
                                   (identity, caption, int(identity), 'color-' + identity))
            connection.execute("UPDATE djmdContent SET KeyID='700',ColorID='5' WHERE ID='1'")
        finally:connection.close()
        self.w.lib = rekordbox_db.load_live(self.w.lib.source, resolve_media_paths=False)
        self.tags.lib = self.w.lib

    def test_whole_three_field_save_and_all_requests_are_durable_before_first_apply(self):
        self.prepare_native_values(HotCueAutoLoad='on')
        before = self.counter(); applies = []; apply = native.SourceMetadataFieldStore.apply
        def checked(store, request, **kwargs):
            queue = read_state(self.w._state_repository.path)['settings'][KEY]
            save = queue[0]['request']
            self.assertTrue(all(row['noop'] or row['request'] is not None for row in save['fields']))
            self.assertEqual(save['fields'][save['cursor']]['request'], request)
            applies.append(request['field']); return apply(store, request, **kwargs)
        with mock.patch.object(native.SourceMetadataFieldStore, 'apply', checked):
            self.assertTrue(self.enqueue_durable('1', {'year': '2026', 'rating': '5', 'hotCueAutoLoad': 'Off'}))
            initial = read_state(self.w._state_repository.path)['settings'][KEY][0]
            self.assertTrue(jobs.is_save(initial))
            self.assertTrue(all(row['request'] is None for row in initial['request']['fields']))
            self.assertEqual(self.counter(), before)
            self.wait(self.done)
        self.assertEqual(applies, ['year', 'rating', 'hot_cue_auto_load'])
        self.assertEqual((self.raw()['ReleaseYear'], self.raw()['Rating'], self.raw()['HotCueAutoLoad']), (2026, 5, ''))
        self.assertEqual(self.counter(), before + 6)
        self.assertEqual(len(self.case.published), 3)

    def test_queued_rating_then_initial_noop_resolves_the_causal_predecessor_with_older_ack(self):
        self.prepare_native_values(Rating=3)
        c = self.controller; before = self.counter()
        self.assertTrue(self.enqueue_durable('1', {'rating': '5'}))
        self.assertTrue(self.enqueue_durable('1', {'rating': '3'}))
        second = c.pending[1]['request']['fields'][0]
        self.assertTrue(second['noop']); self.assertIsNotNone(second['predecessor'])
        self.wait(self.done)
        self.assertEqual(self.raw()['Rating'], 3)
        self.assertEqual(self.counter(), before + 4)
        self.assertEqual(self.w.lib.tracks_by_id['1'].rating, '3')

    def test_unmeasured_on_refuses_whole_mixed_gesture_before_state_or_source_admission(self):
        before=read_state(self.w._state_repository.path);raw=self.raw();counter=self.counter()
        with mock.patch.object(self.controller.whole_saves,'factory',side_effect=AssertionError('No source capture')):
            self.assertFalse(self.enqueue_durable('1',{'year':'2026','hotCueAutoLoad':'On'}))
        self.assertFalse(self.controller.pending)
        self.assertEqual(read_state(self.w._state_repository.path),before)
        self.assertEqual(self.raw(),raw);self.assertEqual(self.counter(),counter)

    def test_initial_on_noop_after_queued_off_refuses_without_stranding_older_ack(self):
        self.prepare_native_values(HotCueAutoLoad='on')
        c=self.controller;before=self.counter()
        with mock.patch.object(c,'schedule'):
            self.assertTrue(self.enqueue_durable('1',{'hotCueAutoLoad':'Off'}))
            held=deepcopy(c.pending);state=read_state(self.w._state_repository.path)
            self.assertFalse(c.enqueue('1',{'hotCueAutoLoad':'On'}))
            self.assertEqual(c.pending,held)
            self.assertEqual(read_state(self.w._state_repository.path),state)
        c.schedule();self.wait(self.done)
        self.assertEqual(self.raw()['HotCueAutoLoad'],'')
        self.assertEqual(self.counter(),before+2)

    def test_catalog_save_keeps_native_ids_with_pending_camelot_and_verified_complete_rows(self):
        self.catalog_source(); catalogs = deepcopy(self.w.lib.source_metadata_catalogs)
        self.assertTrue(self.enqueue_durable('1', {'key': '701', 'color': '7'}, catalogs=catalogs))
        self.assertEqual(self.controller.display_fields(self.w.lib.tracks_by_id['1']), {'key': '9A', 'color': '7'})
        self.wait(self.done)
        self.assertEqual((self.raw()['KeyID'], self.raw()['ColorID']), ('701', '7'))
        self.assertEqual(self.w.lib.tracks_by_id['1'].key, '9A')
        self.assertEqual(self.w.lib.source_metadata_catalogs, catalogs)
        self.assertEqual(self.counter(), 44)

    def test_catalog_meaning_changed_after_dialog_refuses_entire_mixed_capture_before_sql(self):
        from soundbox.rekordbox_write import _connect
        self.catalog_source(); catalogs = deepcopy(self.w.lib.source_metadata_catalogs)
        connection = _connect(self.w.lib.source)
        try:connection.execute("UPDATE djmdKey SET ScaleName='F#m' WHERE ID='701'")
        finally:connection.close()
        self.assertTrue(self.enqueue_durable('1', {'year': '2026', 'key': '701'}, catalogs=catalogs))
        self.wait(lambda: bool(self.controller.pending[0]['error']) and not self.tags.owned)
        self.assertEqual((self.raw()['ReleaseYear'], self.raw()['KeyID']), (0, '700'))
        self.assertEqual(self.counter(), 40)
        saved = read_state(self.w._state_repository.path)['settings'][KEY][0]['request']
        self.assertTrue(all(row['request'] is None for row in saved['fields']))

    def test_changed_opening_raw_field_refuses_the_entire_dialog_gesture_before_admission(self):
        from soundbox.rekordbox_write import _connect
        opening = jobs.raw_track(self.w.lib.tracks_by_id['1'])
        connection = _connect(self.w.lib.source)
        try:connection.execute("UPDATE djmdContent SET ReleaseYear=2025 WHERE ID='1'")
        finally:connection.close()
        self.w.lib = rekordbox_db.load_live(self.w.lib.source, resolve_media_paths=False); self.tags.lib = self.w.lib
        before = deepcopy(self.w.settings)
        self.assertFalse(self.enqueue_durable('1', {'year': '2026', 'rating': '5'}, observations=opening))
        self.assertEqual(self.w.settings, before); self.assertEqual(self.counter(), 40)
        self.assertEqual((self.raw()['ReleaseYear'], self.raw()['Rating']), (2025, 0))
        self.assertFalse(self.case.published)

    def test_unrelated_native_raw_changes_do_not_invalidate_the_dialogs_selected_fields(self):
        from soundbox.rekordbox_write import _connect
        opening = jobs.raw_track(self.w.lib.tracks_by_id['1'])
        connection = _connect(self.w.lib.source)
        try:connection.execute("UPDATE djmdContent SET Rating=5 WHERE ID='1'")
        finally:connection.close()
        self.w.lib = rekordbox_db.load_live(self.w.lib.source, resolve_media_paths=False); self.tags.lib = self.w.lib
        self.assertTrue(self.enqueue_durable('1', {'year': '2026'}, observations=opening))
        self.wait(self.done)
        self.assertEqual((self.raw()['ReleaseYear'], self.raw()['Rating']), (2026, 5))
        self.assertEqual(self.counter(), 42)

    def test_matching_analysis_precedes_capture_of_an_uncaptured_complete_save(self):
        self.assertTrue(self.enqueue_durable('1', {'year': '2026'})); self.controller.timer.stop()
        self.w.settings['native_analysis_jobs'] = [dict(source=str(self.w.lib.source), library_id='123',
                                                       local_id='1', error='', state='queued')]
        publisher = SimpleNamespace(schedule=mock.Mock()); self.w.native_analysis_controller = publisher
        with mock.patch.object(self.tags, '_run_source_job') as dispatch:
            self.controller.pump()
            dispatch.assert_not_called(); publisher.schedule.assert_called_once_with()
        self.controller.timer.stop()
        self.assertIsNone(self.controller.pending[0]['request']['fields'][0]['request'])
        self.w.settings.pop('native_analysis_jobs')
        self.w._save_state(); self.controller.schedule(); self.wait(self.done)

    def use_prepared_permissions(self, *names):
        from dataclasses import asdict
        for field in names:
            authority=self.factory(self.w.lib,field).authority
            (self.tags.data_root/native.authority_filename(field)).write_text(json.dumps(asdict(authority)))
        self.tags.configure(self.w.lib,True)
        self.tags.set_native_version_observation(
            (str(self.w.lib.source), self.w.lib.source_library_id), '6.8.8.0308')
        loader=self.controller.loader;self.controller.stop()
        self.controller=MetadataController(self.w,loader=loader)
        self.case.controller=self.controller;self.w.metadata_controller=self.controller
        publish=self.case.publish
        def completed(library,ids):
            publish(library,ids);self.tags.configure(library,True)
        self.w._publish_metadata_library=completed

    def test_normal_prepared_permissions_dispatch_mixed_save_without_injected_factory(self):
        self.use_prepared_permissions('title','artist','year')
        self.assertTrue(self.tags.metadata_fields_available(self.w.lib,('title','artist','year')))
        self.assertTrue(self.enqueue_durable('1',{'title':'Normal title','artist':'Normal artist','year':'2026'}))
        self.wait(self.done)
        self.assertEqual((self.w.lib.tracks_by_id['1'].name,self.w.lib.tracks_by_id['1'].artist,self.raw()['ReleaseYear']),
                         ('Normal title','Normal artist',2026))
        self.assertEqual(self.counter(),47)

    def test_normal_missing_permission_refuses_whole_mixed_gesture_and_keeps_legacy_text_route(self):
        self.use_prepared_permissions('year')
        before=deepcopy(self.w.settings)
        with mock.patch.object(self.controller,'_enqueue_legacy',return_value=False) as legacy:
            self.assertFalse(self.controller.enqueue('1',{'title':'Legacy title'}));legacy.assert_not_called()
        self.assertFalse(self.controller.admission_pending)
        self.assertFalse(self.enqueue_durable('1',{'title':'Unavailable title','year':'2026'}))
        self.assertEqual(self.w.settings,before);self.assertEqual(self.counter(),40)
        self.assertTrue(self.enqueue_durable('1',{'year':'2026'}));self.wait(self.done)
        self.assertEqual(self.counter(),42)

    def test_prepared_permission_admission_has_no_io_and_revocation_blocks_worker_before_sql(self):
        from soundbox import rekordbox_metadata_store as legacy
        self.use_prepared_permissions('title','year')
        with mock.patch.object(native,'load_authority',side_effect=AssertionError('Permission IO during gesture')), \
                mock.patch.object(legacy,'load_authority',side_effect=AssertionError('Legacy permission IO during gesture')):
            self.assertTrue(self.enqueue_durable('1',{'title':'Normal title','year':'2026'}))
        permission=self.tags.data_root/native.authority_filename('year')
        permission.write_text(json.dumps({**json.loads(permission.read_text()),'accepted':False}))
        self.wait(lambda:bool(self.controller.pending[0]['error']) and not self.tags.owned)
        self.assertEqual(self.counter(),40);self.assertFalse(self.case.published)
        self.assertTrue(all(row['request'] is None for row in self.controller.pending[0]['request']['fields']))

    def test_normal_prepared_permissions_clear_for_same_library_unverified_or_non_native_source(self):
        from dataclasses import replace
        self.use_prepared_permissions('year')
        self.assertTrue(self.tags.metadata_fields_available(self.w.lib,('year',)))
        lib=self.w.lib
        for selected,verified in ((lib,False),(None,False),(replace(lib,source_kind='xml'),True)):
            self.tags.configure(selected,verified)
            self.assertFalse(self.tags.metadata_fields_available(lib,('year',)))
            with self.assertRaises(native.WriteProofError):self.tags.make_metadata_field_store(lib,'year')
        self.tags.configure(lib,True)
        self.tags.set_native_version_observation(
            (str(lib.source), lib.source_library_id), '6.8.8.0308')
        self.assertTrue(self.tags.metadata_fields_available(lib,('year',)))

    def test_fourteen_field_consumer_source_roundtrip_restart_preserves_disabled_and_foreign_slots(self):
        from dataclasses import replace
        from desktop.tag_controller import TagEditController
        self.enterContext(mock.patch.object(self.tags,'_prepare_native_version'))
        names = tuple(native.AUTHORITY_FIELDS)
        self.assertEqual(len(names), 14)
        self.use_prepared_permissions(*names)
        first = self.w.lib
        pairs = {name: native.profile_for(name) for name in names}
        files = {name: self.tags.data_root / native.authority_filename(name) for name in names}
        originals = {name: path.read_bytes() for name, path in files.items()}
        other_source = self.case.root / 'other-source' / 'master.db'
        other_source.parent.mkdir()
        other_source.write_bytes(Path(first.source).read_bytes())
        other_source.with_name('masterPlaylists6.xml').write_bytes(
            Path(first.source).with_name('masterPlaylists6.xml').read_bytes())
        second = replace(first, source=other_source, tracks_by_id=deepcopy(first.tracks_by_id))
        for current, available in ((first, True), (second, False), (first, True)):
            self.tags.configure(current, True)
            self.assertTrue(self.tags.set_native_version_observation(
                (str(current.source),current.source_library_id),native.APPLICATION_VERSION))
            self.assertEqual(self.tags.metadata_fields_available(current, pairs), available)
            self.assertEqual(bool(self.tags.metadata_profile_capabilities(current)), available)
            self.assertEqual({name: path.read_bytes() for name, path in files.items()}, originals)
        disabled = {**json.loads(originals['year']), 'accepted': False}
        foreign = {**json.loads(originals['title']), 'database': str(other_source)}
        files['year'].write_text(json.dumps(disabled))
        files['title'].write_text(json.dumps(foreign))
        occupants = {name: path.read_bytes() for name, path in files.items()}
        restarted = TagEditController(self.tags.data_root, self.w)
        self.enterContext(mock.patch.object(restarted,'_prepare_native_version'))
        self.addCleanup(restarted.owner.drain)
        for current, expected in ((first, set(names) - {'title', 'year'}),
                                  (second, {'title'}), (first, set(names) - {'title', 'year'})):
            restarted.configure(current, True)
            self.assertTrue(restarted.set_native_version_observation(
                (str(current.source),current.source_library_id),native.APPLICATION_VERSION))
            self.assertEqual(set(restarted.metadata_profile_capabilities(current)),
                             {(name, pairs[name]) for name in expected})
            self.assertFalse(restarted.metadata_fields_available(current, ('year',)))
            self.assertEqual({name: path.read_bytes() for name, path in files.items()}, occupants)
            for name in set(names) - expected:
                with self.assertRaises(native.WriteProofError):
                    restarted.make_metadata_profile_store(current, name, profile=pairs[name])
        self.tags.configure(first, True)
        self.controller.timer.stop()

    def test_unverified_same_library_cannot_dispatch_a_frozen_wrapper(self):
        self.enterContext(mock.patch.object(self.tags,'_prepare_native_version'))
        with mock.patch.object(self.controller,'schedule'):
            self.assertTrue(self.enqueue_durable('1',{'year':'2026'}));self.controller.timer.stop();self.controller.pump()
            self.wait(lambda:bool(self.controller.pending[0]['request']['fields'][0]['request'])
                      and not self.tags.owned and not self.case.coordinator.pending)
        before=deepcopy(self.controller.pending)
        self.tags.configure(self.w.lib,False);self.controller.timer.stop()
        with mock.patch.object(self.tags,'_run_source_job') as dispatch:
            self.controller.pump();dispatch.assert_not_called()
        self.assertEqual(self.controller.pending,before);self.assertEqual(self.counter(),40)
        self.tags.configure(self.w.lib,True)
        self.assertTrue(self.tags.set_native_version_observation(
            (str(self.w.lib.source),self.w.lib.source_library_id),native.APPLICATION_VERSION))
        self.controller.schedule();self.wait(self.done)

    def test_verification_loss_after_store_construction_cancels_inflight_sql_and_late_ack(self):
        self.enterContext(mock.patch.object(self.tags,'_prepare_native_version'))
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        with mock.patch.object(self.controller,'schedule'):
            self.assertTrue(self.enqueue_durable('1',{'year':'2026'}));self.controller.timer.stop();self.controller.pump()
            self.wait(lambda:bool(self.controller.pending[0]['request']['fields'][0]['request'])
                      and not self.tags.owned and not self.case.coordinator.pending)
            before=deepcopy(self.controller.pending)
            def held(lib,field):
                store=self.factory(lib,field);entered.set()
                if not release.wait(10):raise RuntimeError('Generated store release timed out')
                return store
            self.controller.whole_saves.factory=held;self.controller.pump();self.wait(entered.is_set)
            self.tags.configure(self.w.lib,False);release.set();self.wait(lambda:not self.tags.owned)
            self.assertEqual(self.controller.pending,before)
            self.assertEqual(self.counter(),40);self.assertFalse(self.case.published)
            self.assertFalse(self.tags.source_ack_pending)
            self.controller.whole_saves.factory=self.factory;self.tags.configure(self.w.lib,True)
            self.assertTrue(self.tags.set_native_version_observation(
                (str(self.w.lib.source),self.w.lib.source_library_id),native.APPLICATION_VERSION))
        self.controller.schedule();self.wait(self.done);self.assertEqual(self.counter(),42)

    def test_default_guard_refuses_mixed_gesture_without_partial_admission(self):
        c = self.controller; before = deepcopy(self.w.settings); titles = dict(self.w.titles)
        c.whole_saves.factory = None
        self.assertFalse(c.enqueue('1', {'title': 'New title', 'year': '2026'}))
        self.assertEqual(self.w.settings, before); self.assertEqual(self.w.titles, titles)
        self.assertFalse(c.enqueue('1', {'year': '2026'}))
        self.assertEqual(self.w.settings, before); self.assertFalse(self.case.published)

    def test_mixed_title_artist_year_freezes_all_requests_and_preserves_raw_curation_for_reset(self):
        from soundbox import alias_intents
        raw_title=self.w.lib.tracks_by_id['1'].name; before=self.counter(); applies=[]
        apply=native.SourceMetadataFieldStore.apply
        def checked(store,request,**kwargs):
            saved=read_state(self.w._state_repository.path)
            save=saved['settings'][KEY][0]['request']
            self.assertTrue(all(row['noop'] or row['request'] is not None for row in save['fields']))
            self.assertTrue(saved['settings'][alias_intents.ORIGINS])
            applies.append(request['field']);return apply(store,request,**kwargs)
        with mock.patch.object(native.SourceMetadataFieldStore,'apply',checked):
            self.assertTrue(self.enqueue_durable('1',{'title':'Manual title','artist':'Manual artist','year':'2026'}))
            pending=self.controller.pending[0]['request']
            self.assertEqual([row['field'] for row in pending['fields']],['title','artist','year'])
            self.assertTrue(all(row['curation'] is not None for row in pending['fields'][:2]))
            self.wait(self.done)
        self.assertEqual(applies,['title','artist','year'])
        self.assertEqual((self.w.lib.tracks_by_id['1'].name,self.w.lib.tracks_by_id['1'].artist,self.raw()['ReleaseYear']),
                         ('Manual title','Manual artist',2026))
        self.assertEqual(self.counter(),before+7)
        origin=next(iter(self.w.settings[alias_intents.ORIGINS].values()))
        self.assertEqual(origin['provenance']['raw'],dict(title=raw_title,artist=''))
        self.assertEqual(set(origin['provenance']['acks']),{'title','artist'})
        self.assertNotIn('1',self.w.titles);self.assertEqual(self.w.overrides['1'],'Manual artist')
        self.assertTrue(self.enqueue_durable('1',{'title':'','year':'2027'}))
        self.wait(self.done)
        self.assertEqual((self.w.lib.tracks_by_id['1'].name,self.w.lib.tracks_by_id['1'].artist,self.raw()['ReleaseYear']),
                         (raw_title,'Manual artist',2027))
        alias_intents.validate_origins(self.w.settings[alias_intents.ORIGINS])

    def test_invalid_last_field_in_mixed_gesture_publishes_no_text_curation_or_native_write(self):
        before=deepcopy(self.w.settings);titles=self.w.titles;artists=self.w.overrides
        self.assertFalse(self.enqueue_durable('1',{'title':'Manual title','artist':'Manual artist','rating':'6'}))
        self.assertEqual(self.w.settings,before);self.assertIs(self.w.titles,titles);self.assertIs(self.w.overrides,artists)
        self.assertEqual(self.counter(),40);self.assertFalse(self.case.published)

    def test_clean_mode_artist_change_keeps_clean_title_and_frozen_raw_reset_base(self):
        from soundbox import alias_intents, engine
        self.case.choose_manual_mode('clean')
        raw_title=self.w.lib.tracks_by_id['1'].name
        before=engine.track_row(self.w.lib.tracks_by_id['1'],self.w.overrides,self.w.titles,
                                library=self.w.lib,registry=self.w.lib.artist_registry)
        self.assertTrue(self.enqueue_durable('1',{'artist':'Manual artist','year':'2026'}))
        desired={row['field']:row['value'] for row in self.controller.pending[0]['request']['fields']}
        self.assertEqual(desired,dict(title=before['title'],artist='Manual artist',year=2026))
        self.wait(self.done)
        self.assertEqual((self.w.lib.tracks_by_id['1'].name,self.w.lib.tracks_by_id['1'].artist),(before['title'],'Manual artist'))
        origin=next(iter(self.w.settings[alias_intents.ORIGINS].values()))
        self.assertEqual(origin['provenance']['raw'],dict(title=raw_title,artist=''))
        self.assertEqual(origin['title_shield'],'')
        row=engine.track_row(self.w.lib.tracks_by_id['1'],self.w.overrides,self.w.titles,
                             library=self.w.lib,registry=self.w.lib.artist_registry)
        self.assertEqual((row['title'],row['artist']),(before['title'],'Manual artist'))

    def test_mixed_artist_save_retains_required_title_shield_after_all_field_acks(self):
        from soundbox import alias_intents, engine
        self.assertTrue(self.enqueue_durable('1',{'title':'Song - Beta','artist':'Alpha'}));self.wait(self.done)
        self.case.choose_manual_mode('clean')
        self.assertTrue(self.enqueue_durable('1',{'artist':'Beta','year':'2026'}))
        self.assertEqual([row['field'] for row in self.controller.pending[0]['request']['fields']],['artist','year'])
        self.assertEqual(self.w.titles['1'],'Song - Beta')
        self.wait(self.done)
        origin=next(iter(self.w.settings[alias_intents.ORIGINS].values()))
        self.assertEqual(origin['title_shield'],'Song - Beta')
        self.assertEqual(self.w.titles['1'],'Song - Beta')
        row=engine.track_row(self.w.lib.tracks_by_id['1'],self.w.overrides,self.w.titles,
                             library=self.w.lib,registry=self.w.lib.artist_registry)
        self.assertEqual((row['title'],row['artist']),('Song - Beta','Beta'))

    def test_stale_last_mixed_field_refuses_all_requests_before_first_text_write(self):
        from soundbox.rekordbox_write import _connect
        self.assertTrue(self.enqueue_durable('1',{'title':'Manual title','artist':'Manual artist','year':'2026'}))
        conn=_connect(self.w.lib.source)
        try:conn.execute("UPDATE djmdContent SET ReleaseYear=2025 WHERE ID='1'")
        finally:conn.close()
        self.wait(lambda:bool(self.controller.pending[0]['error']) and not self.tags.owned)
        self.assertEqual((self.raw()['Title'],self.raw()['ArtistID'],self.raw()['ReleaseYear']),
                         ('Artist - Song 1 (Original Mix)','',2025))
        self.assertEqual(self.counter(),40)
        self.assertTrue(all(row['request'] is None for row in self.controller.pending[0]['request']['fields']))

    def test_failed_mixed_admission_restores_all_curation_roots_but_preserves_newer_preference(self):
        before=deepcopy(self.w.settings);titles=self.w.titles;artists=self.w.overrides
        def fail(*args,**kwargs):raise OSError('Generated mixed admission storage refusal')
        with mock.patch.object(self.w._state_repository,'commit_patch',side_effect=fail):
            self.w.settings={**self.w.settings,'newer_preference':'Keep'}
            self.assertFalse(self.enqueue_durable('1',{'title':'Manual title','artist':'Manual artist','year':'2026'}))
        self.assertEqual(self.w.settings,{**before,'newer_preference':'Keep'})
        self.assertIs(self.w.titles,titles);self.assertIs(self.w.overrides,artists)
        self.assertEqual(self.counter(),40)
        self.assertTrue(self.controller.admission_pending)
        self.assertIsNone(self.controller.admission.failure_retention_capture())
        self.assertFalse(self.controller.can_quit_with_unadmitted_metadata())

    def test_failed_mixed_text_ack_replays_exact_receipt_and_commits_curation_with_cursor(self):
        from soundbox import alias_intents
        repository=self.w._state_repository;original=repository.commit_patch;failed=[]
        def commit(patch,**kwargs):
            replacements,_=patch.edits();queue=replacements.get(('settings',KEY))
            if queue and queue[0]['request']['cursor']==1 and not failed:
                failed.append(True);raise OSError('Generated text ACK refusal')
            return original(patch,**kwargs)
        with mock.patch.object(repository,'commit_patch',side_effect=commit):
            self.assertTrue(self.enqueue_durable('1',{'title':'Manual title','year':'2026'}))
            queued=deepcopy(self.controller.pending[0]['request'])
            self.wait(lambda:bool(self.controller._state_commit_error))
        saved=read_state(repository.path)
        self.assertEqual(saved['settings'][KEY][0]['request']['cursor'],0)
        self.assertEqual(self.counter(),42);self.assertEqual(self.raw()['ReleaseYear'],0)
        origin=next(iter(saved['settings'][alias_intents.ORIGINS].values()))
        self.assertEqual(origin['provenance']['acks'],{})
        self.assertEqual(self.w.titles,saved['title_overrides'])
        self.assertFalse(self.case.published);self.assertFalse(self.tags.source_ack_pending)
        self.assertTrue(self.controller.retry());self.wait(self.done)
        self.assertEqual(self.counter(),44)
        origin=next(iter(self.w.settings[alias_intents.ORIGINS].values()))
        self.assertEqual(origin['provenance']['acks']['title']['operation'],queued['fields'][0]['operation_id'])
        self.assertEqual(origin['provenance']['raw']['title'],'Artist - Song 1 (Original Mix)')
        self.assertEqual((self.w.lib.tracks_by_id['1'].name,self.raw()['ReleaseYear']),('Manual title',2026))

    def test_older_mixed_ack_preserves_later_text_curation_and_rebases_its_raw_predecessor(self):
        from soundbox import alias_intents
        entered=threading.Event();release=threading.Event();apply=native.SourceMetadataFieldStore.apply;later_requests=[]
        self.addCleanup(release.set)
        def held(store,request,**kwargs):
            if request['field']=='title' and request['value']=='Later title':later_requests.append(deepcopy(request))
            if request['field']=='title' and request['value']=='First title':
                entered.set()
                if not release.wait(10):raise RuntimeError('Generated worker release timed out')
            return apply(store,request,**kwargs)
        with mock.patch.object(native.SourceMetadataFieldStore,'apply',held):
            self.assertTrue(self.enqueue_durable('1',{'title':'First title','year':'2026'}));self.wait(entered.is_set)
            self.assertTrue(self.controller.enqueue('1',{'title':'Later title','rating':'5'}))
            self.assertTrue(self.controller.admission_pending)
            self.assertEqual(self.controller.display_fields(self.w.lib.tracks_by_id['1'])['title'],'Later title')
            release.set();self.wait(self.done)
        self.assertEqual((self.w.lib.tracks_by_id['1'].name,self.raw()['ReleaseYear'],self.raw()['Rating']),('Later title',2026,5))
        self.assertEqual(self.counter(),48)
        origin=next(iter(self.w.settings[alias_intents.ORIGINS].values()))
        self.assertEqual(len(later_requests),1)
        self.assertEqual(origin['provenance']['acks']['title']['operation'],later_requests[0]['operation_id'])
        self.assertEqual(origin['provenance']['raw']['title'],'Artist - Song 1 (Original Mix)')

    def test_factory_cannot_redirect_complete_save_to_an_identically_keyed_database_copy(self):
        from dataclasses import replace
        from pathlib import Path
        import shutil
        clone=self.case.root/'clone';clone.mkdir()
        shutil.copy2(self.w.lib.source,clone/'master.db')
        shutil.copy2(Path(self.w.lib.source).with_name('masterPlaylists6.xml'),clone/'masterPlaylists6.xml')
        def redirected(lib,field):
            return self.factory(replace(lib,source=clone/'master.db'),field)
        self.controller.whole_saves.factory=redirected
        self.assertTrue(self.enqueue_durable('1',{'title':'Manual title','year':'2026'}))
        self.wait(lambda:bool(self.controller.pending[0]['error']) and not self.tags.owned)
        from soundbox.rekordbox_write import _connect
        conn=_connect(clone/'master.db',readonly=True)
        try:
            self.assertEqual(conn.execute("SELECT ReleaseYear FROM djmdContent WHERE ID='1'").fetchone(),(0,))
            self.assertEqual(conn.execute("SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'").fetchone(),(40,))
        finally:conn.close()
        self.assertEqual(self.counter(),40);self.assertFalse(self.case.published)

    def test_stale_last_unchanged_field_blocks_entire_capture_before_any_title_sql(self):
        from soundbox.rekordbox_write import _connect
        self.assertTrue(self.enqueue_durable('1',{'title':'Manual title','hotCueAutoLoad':'Off'}))
        conn=_connect(self.w.lib.source)
        try:conn.execute("UPDATE djmdContent SET HotCueAutoLoad='on' WHERE ID='1'")
        finally:conn.close()
        self.wait(lambda:bool(self.controller.pending[0]['error']) and not self.tags.owned)
        self.assertEqual(self.counter(),40)
        self.assertEqual(self.raw()['Title'],'Artist - Song 1 (Original Mix)')
        self.assertTrue(all(row['request'] is None for row in self.controller.pending[0]['request']['fields']))

    def test_unchanged_field_drift_after_freeze_blocks_first_sql_in_apply_transaction(self):
        from soundbox.rekordbox_write import _connect
        with mock.patch.object(self.controller,'schedule'):
            self.assertTrue(self.enqueue_durable('1',{'title':'Manual title','hotCueAutoLoad':'Off'}))
            self.controller.timer.stop();self.controller.pump()
            self.wait(lambda:bool(self.controller.pending[0]['request']['fields'][0]['request'])
                      and not self.tags.owned and not self.case.coordinator.pending)
            conn=_connect(self.w.lib.source)
            try:conn.execute("UPDATE djmdContent SET HotCueAutoLoad='on' WHERE ID='1'")
            finally:conn.close()
            self.controller.pump()
            self.wait(lambda:bool(self.controller.pending[0]['error']) and not self.tags.owned)
        self.assertEqual(self.counter(),40)
        self.assertEqual(self.raw()['Title'],'Artist - Song 1 (Original Mix)')
        self.assertEqual(self.controller.pending[0]['request']['cursor'],0)

    def test_stale_unchanged_catalog_caption_blocks_entire_capture_before_sql(self):
        from soundbox.rekordbox_write import _connect
        self.catalog_source()
        self.assertTrue(self.enqueue_durable('1',{'title':'Manual title','key':'700'}))
        conn=_connect(self.w.lib.source)
        try:conn.execute("UPDATE djmdKey SET ScaleName='F#m' WHERE ID='700'")
        finally:conn.close()
        self.wait(lambda:bool(self.controller.pending[0]['error']) and not self.tags.owned)
        self.assertEqual(self.counter(),40)
        self.assertEqual(self.raw()['Title'],'Artist - Song 1 (Original Mix)')

    def test_completed_prefix_drift_blocks_later_sql_and_preserves_unfinished_save(self):
        from soundbox.rekordbox_write import _connect
        with mock.patch.object(self.controller,'schedule'):
            self.assertTrue(self.enqueue_durable('1',{'title':'Manual title','year':'2026'}))
            self.controller.timer.stop();self.controller.pump()
            self.wait(lambda:bool(self.controller.pending[0]['request']['fields'][0]['request'])
                      and not self.tags.owned and not self.case.coordinator.pending)
            self.controller.pump()
            self.wait(lambda:self.controller.pending[0]['request']['cursor']==1 and not self.tags.owned
                      and not self.case.coordinator.pending)
            conn=_connect(self.w.lib.source)
            try:conn.execute("UPDATE djmdContent SET Title='External title' WHERE ID='1'")
            finally:conn.close()
            # Retire the already-durable first receipt, then attempt Year.
            self.controller.pump()
            self.wait(lambda:not self.w.settings.get(ACKS) and not self.tags.owned and not self.case.coordinator.pending)
            self.controller.pump()
            self.wait(lambda:bool(self.controller.pending[0]['error']) and not self.tags.owned)
        self.assertEqual(self.counter(),42);self.assertEqual(self.raw()['ReleaseYear'],0)
        self.assertEqual(self.controller.pending[0]['request']['cursor'],1)
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][KEY][0]['request']['cursor'],1)

    def test_fresh_related_uuid_replacement_refuses_ack_even_when_native_id_and_name_match(self):
        from soundbox.rekordbox_write import _connect
        loader=self.controller.loader;changed=[]
        def substituted(source):
            if not changed:
                conn=_connect(source)
                try:
                    conn.execute("UPDATE djmdArtist SET UUID='00000000-0000-4000-8000-000000009999' WHERE Name='Manual artist'")
                finally:conn.close()
                changed.append(True)
            return loader(source)
        self.controller.loader=substituted
        self.assertTrue(self.enqueue_durable('1',{'artist':'Manual artist','year':'2026'}))
        self.wait(lambda:bool(self.controller.pending[0]['error']) and not self.tags.owned)
        self.assertIn('UUID',self.controller.pending[0]['error'])
        self.assertEqual(self.counter(),43);self.assertEqual(self.raw()['ReleaseYear'],0)
        self.assertEqual(self.controller.pending[0]['request']['cursor'],0)
        self.assertFalse(self.case.published)

    def test_failed_admission_restores_owned_leaves_and_preserves_newer_independent_preference(self):
        before = deepcopy(self.w.settings)
        def fail(*args,**kwargs):raise OSError('Generated admission storage refusal')
        with mock.patch.object(self.w._state_repository, 'commit_patch', side_effect=fail):
            self.w.settings = {**self.w.settings, 'newer_preference': 'Keep'}
            self.assertFalse(self.enqueue_durable('1', {'year': '2026'}))
        self.assertEqual(self.w.settings, {**before, 'newer_preference': 'Keep'})
        self.assertEqual(self.counter(), 40); self.assertFalse(self.case.published)
        self.assertTrue(self.controller.admission_pending)
        self.assertIsNone(self.controller.admission.failure_retention_capture())
        self.assertFalse(self.controller.can_quit_with_unadmitted_metadata())

    def test_legacy_batching_stops_before_any_complete_save_wrapper(self):
        self.assertTrue(self.enqueue_durable('1', {'year': '2026'})); self.controller.timer.stop()
        wrapper = self.controller.pending[0]
        legacy = {key: value for key, value in wrapper.items() if key != 'format'}
        legacy.update(id='a' * 32, field='title', value='Manual title', request=None)
        tail = {**legacy, 'id': 'b' * 32, 'field': 'artist', 'value': 'Manual artist'}
        self.assertEqual(prefix([legacy, wrapper, tail], 8), [legacy])
        self.assertEqual(prefix([wrapper, tail], 8), [])

    def test_selected_ipod_projection_freezes_the_complete_nested_metadata_save(self):
        from desktop.ipod_export_capture import _canonical_projection
        self.assertTrue(self.enqueue_durable('1', {'year': '2026'})); self.controller.timer.stop()
        expected, _ = _canonical_projection(self.w, [], ['1'])
        path = ('settings', KEY, 0, 'request')
        self.assertEqual(expected[path], self.controller.pending[0]['request'])
        self.controller.pending[0]['request']['fields'][0]['value'] = 2027
        self.assertEqual(expected[path]['fields'][0]['value'], 2026)

    def test_failed_whole_request_freeze_writes_no_native_field_and_releases_reservation(self):
        repository = self.w._state_repository; original = repository.commit_patch; failed = []
        def commit(patch, **kwargs):
            replacements, _ = patch.edits(); queue = replacements.get(('settings', KEY))
            if queue and queue[0]['request']['fields'][0]['request'] is not None and not failed:
                failed.append(True); raise OSError('Generated request storage refusal')
            return original(patch, **kwargs)
        with mock.patch.object(repository, 'commit_patch', side_effect=commit):
            self.assertTrue(self.enqueue_durable('1', {'year': '2026'}))
            self.wait(lambda: bool(self.controller._state_commit_error))
        saved = read_state(repository.path)['settings'][KEY][0]['request']
        self.assertIsNone(saved['fields'][0]['request']); self.assertEqual(self.counter(), 40)
        self.assertFalse(self.tags.source_ack_pending); self.assertIsNone(self.controller._readback_group)
        self.assertTrue(self.controller.retry()); self.wait(self.done)
        self.assertEqual(self.counter(), 42)

    def test_source_commit_then_failed_canonical_ack_replays_without_a_second_counter_step(self):
        repository = self.w._state_repository; original = repository.commit_patch; failed = []
        def commit(patch, **kwargs):
            replacements, _ = patch.edits()
            if replacements.get(('settings', KEY)) == [] and not failed:
                failed.append(True); raise OSError('Generated ACK storage refusal')
            return original(patch, **kwargs)
        with mock.patch.object(repository, 'commit_patch', side_effect=commit):
            self.assertTrue(self.enqueue_durable('1', {'year': '2026'}))
            self.wait(lambda: bool(self.controller._state_commit_error))
        self.assertEqual(self.counter(), 42)
        self.assertEqual(read_state(repository.path)['settings'][KEY][0]['request']['cursor'], 0)
        self.assertEqual(self.w.lib.tracks_by_id['1'].year, '')
        self.assertFalse(self.tags.source_ack_pending)
        self.assertTrue(self.controller.retry()); self.wait(self.done)
        self.assertEqual(self.counter(), 42)
        self.assertEqual(self.w.lib.tracks_by_id['1'].year, '2026')

    def test_older_ack_preserves_equal_text_overlay_with_a_newer_edit_token(self):
        entered = threading.Event(); release = threading.Event(); apply = native.SourceMetadataFieldStore.apply
        self.addCleanup(release.set)
        self.w.settings['track_info'] = {'1': {'year': '2020', 'comments': 'Keep'}}
        self.w._save_state()
        def held(store, request, **kwargs):
            entered.set()
            if not release.wait(10):raise RuntimeError('Generated worker release timed out')
            return apply(store, request, **kwargs)
        with mock.patch.object(native.SourceMetadataFieldStore, 'apply', held):
            self.assertTrue(self.enqueue_durable('1', {'year': '2026'}))
            self.wait(entered.is_set)
            tokens = deepcopy(self.w.settings[jobs.TOKENS]); tokens['1']['year'] = 'f' * 32
            self.w.settings = {**self.w.settings, jobs.TOKENS: tokens,
                'track_info': {'1': {'year': '2020', 'comments': 'Newer independent comment'}}}
            self.w._save_state(); release.set(); self.wait(self.done)
        self.assertEqual(self.w.settings['track_info'], {'1': {'year': '2020', 'comments': 'Newer independent comment'}})
        self.assertEqual(self.w.settings[jobs.TOKENS]['1']['year'], 'f' * 32)

    def test_late_readback_cannot_overwrite_equal_number_with_changed_raw_type_owner(self):
        entered = threading.Event(); release = threading.Event(); loader = self.controller.loader
        self.addCleanup(release.set)
        def held(source):
            library = loader(source); entered.set()
            if not release.wait(10):raise RuntimeError('Generated readback release timed out')
            return library
        self.controller.loader = held
        self.assertTrue(self.enqueue_durable('1', {'year': '2026'})); self.wait(entered.is_set)
        changed = deepcopy(self.controller.pending)
        changed[0]['request']['fields'][0]['request']['value'] = 2026.0
        self.w.settings = {**self.w.settings, KEY: changed}; release.set()
        self.wait(lambda: not self.tags.owned)
        self.assertIs(type(self.controller.pending[0]['request']['fields'][0]['request']['value']), float)
        self.assertEqual(self.controller.pending[0]['request']['cursor'], 0)
        self.assertFalse(self.case.published)
        self.assertTrue(self.controller.queue_error())

    def test_external_same_field_conflict_stays_failed_on_retry_and_can_be_retained_for_quit(self):
        from desktop.quit_saves import QuitSaves, failed_intentions
        from soundbox.rekordbox_write import _connect
        self.assertTrue(self.enqueue_durable('1', {'year': '2026'}))
        connection = _connect(self.w.lib.source)
        try:connection.execute("UPDATE djmdContent SET ReleaseYear=2025 WHERE ID='1'")
        finally:connection.close()
        self.wait(lambda: bool(self.controller.pending[0]['error']) and not self.tags.owned)
        before = deepcopy(self.controller.pending[0]['request'])
        self.assertTrue(self.controller.retry())
        self.wait(lambda: bool(self.controller.pending[0]['error']) and not self.tags.owned)
        self.assertEqual(self.controller.pending[0]['request'], before)
        self.assertEqual(self.raw()['ReleaseYear'], 2025); self.assertEqual(self.counter(), 40)
        retained = failed_intentions(self.w.settings)
        self.assertEqual(retained[KEY], self.controller.pending)
        from desktop.app import MainWindow
        quit_saves = QuitSaves(self.w,
            pending_save_reason=lambda *, retained: MainWindow._pending_save_reason(self.w, retained=retained),
            defer_quit_for_saves=lambda: MainWindow._defer_quit_for_saves(self.w))
        self.addCleanup(quit_saves.timer.stop)
        quit_saves.defer(requested=False)
        self.wait(lambda: KEY in quit_saves.retained())
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][KEY], self.controller.pending)

    def crash_route(self, phase):
        with mock.patch.object(self.controller, 'schedule'):
            self.assertTrue(self.enqueue_durable('1', {'year': '2026'}))
            self.controller.timer.stop(); self.controller.pump()
            self.wait(lambda: bool(self.controller.pending[0]['request']['fields'][0]['request'])
                      and not self.tags.owned and not self.case.coordinator.pending)
        self.controller.timer.stop()
        job = self.controller.pending[0]; request = job['request']['fields'][0]['request']
        writer = self.factory(self.w.lib, 'year')
        script = '''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_metadata_field_store as f,rekordbox_metadata_store as m,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:f.APPLICATION_VERSION
w=f.SourceMetadataFieldStore(f.FieldAuthority(**json.loads(sys.argv[1])),Path(sys.argv[2]))
m._fault=lambda current:os._exit(73) if current==sys.argv[4] else None
w.apply(json.loads(sys.argv[3]))
'''
        result = subprocess.run([sys.executable, '-c', script, json.dumps(asdict(writer.authority)),
            str(self.tags.data_root), json.dumps(request), phase], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 73, result.stderr.decode()); self.assertTrue(writer.journal.exists())
        self.controller.pump(); self.wait(self.done)
        self.assertEqual(self.counter(), 42); self.assertFalse(writer.journal.exists())
        self.assertEqual(self.w.lib.tracks_by_id['1'].year, '2026')

    def test_controller_reconciles_owned_journal_after_process_loss_at_journal_ready(self):self.crash_route('journal-ready')
    def test_controller_reconciles_owned_journal_after_process_loss_before_commit(self):self.crash_route('before-commit')
    def test_controller_reconciles_owned_journal_after_process_loss_after_commit(self):self.crash_route('after-commit')


if __name__ == '__main__':unittest.main()

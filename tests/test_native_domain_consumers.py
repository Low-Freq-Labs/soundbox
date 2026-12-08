"""Existing desktop consumers bind generated source grants from durable intent.

The synthetic schema substitution qualifies test mechanics only. No production
library, native app, device, media-disposal action or personal grant is used.
"""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import hashlib
from types import SimpleNamespace
import unittest
from unittest import mock
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from desktop import native_permissions as bridge
from desktop.analysis import AnalysisMixin
from desktop.native_analysis import KEY as ANALYSIS_QUEUE
from desktop.native_analysis import NativeAnalysisController
from desktop.media_conversion import MediaConversionController
from desktop.shared_imports import SharedImportController
from desktop.tag_controller import TagEditController
from desktop.rekordbox_playlists import PlaylistEditController, QUEUE as PLAYLIST_QUEUE
from desktop.removal import RemovalController, REVIEW as REMOVAL_REVIEW, KEY as REMOVAL_QUEUE
from desktop.tag_creation_controller import QUEUE, TagDefinitionController
from soundbox import metadata_save_admission as source_admission
from soundbox import analysis_jobs
from soundbox import analysis
from soundbox import media_conversion_jobs as conversion_jobs
from soundbox import shared_imports as import_jobs
from soundbox import rekordbox_locator_store as locator
from soundbox import native_permission_admission as admission
from soundbox import native_permission_catalog as catalog
from soundbox import native_permission_repository as permissions
from soundbox import rekordbox_analysis_store
from soundbox import rekordbox_tag_definitions as definitions
from soundbox import rekordbox_tag_order as order
from soundbox import rekordbox_tag_rename as rename
from soundbox import rekordbox_tags as tags
from soundbox import rekordbox_playlist_xml as playlist_xml
from soundbox import rekordbox_removal_store as removal_store
from soundbox.library import Library, LibraryTag, TagCategory
from soundbox.rekordbox_write import _connect, _state
from soundbox.state_repository import StateRepository, read_state
from tests import test_rekordbox_tag_definitions as source_fixture
from tests import test_tag_creation_controller as ui_fixture
from tests import test_native_analysis_controller as analysis_fixture
from tests import test_media_conversion_controller as conversion_fixture
from tests import test_shared_import_controller as import_fixture
from tests import test_playlist_controller_rebase as playlist_fixture
from tests import test_collection_removal_controller as removal_fixture
from tests.support.audio import wave


class NativeDefinitionConsumers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / 'Alex café' / 'rekordbox' / 'master.db'
        self.source.parent.mkdir(parents=True)
        connection = source_fixture.fixture(self.source)
        self.schema = tags._schema(connection)
        connection.close()
        self.data = self.root / 'Alex café' / 'Soundbox'
        self.repository = StateRepository(self.data / 'library.json')
        self.repository.load()
        self.window = ui_fixture.Window(self.data)
        self.addCleanup(self.window.deleteLater)
        w = self.window
        w.lib = Library({}, [], self.source, source_kind='rekordbox-db',
            source_library_id='synthetic-library', source_tag_categories=[TagCategory('10', 'Genre', 'category')])
        w._state_repository = self.repository
        w._native_reconcile_source = mock.Mock()
        w._native_pending_changed = mock.Mock()
        original_save = w._save_state
        def save():
            if not original_save():
                return False
            self.repository.save({'settings': deepcopy(w.settings)})
            return True
        w._save_state = save
        self.assertTrue(w._save_state())
        t = w.tag_controller
        t.lib = w.lib
        t.metadata_permission_epoch = object()
        t._tag_intent_owner = w
        t.native_version_reason = lambda: ''
        t._write_root = lambda lib: rekordbox_analysis_store.shared_root(self.data, lib.source, lib.source_library_id)
        t.native_permission_reason = lambda domain, capability=None: bridge.reason(t, domain, capability)
        t.native_permission_intent_required = lambda lib, domain: bridge.requires_intent(t, lib, domain)
        t.capture_native_permission_intent = lambda lib, domains, values, **kwargs: bridge.capture_intent(t, lib, domains, values, **kwargs)
        self.enterContext(mock.patch.object(catalog, 'SCHEMA_SHA256', self.schema))
        self.enterContext(mock.patch.object(source_admission, '_closed'))
        self.enterContext(mock.patch.object(source_admission, 'installed_rekordbox', return_value=(
            SimpleNamespace(bundle=self.root / 'Fake Applications/rekordbox.app', version=catalog.APPLICATION_VERSION),)))
        self.enterContext(mock.patch.object(definitions, '_assert_closed'))
        self.enterContext(mock.patch.object(definitions, '_installed_version', return_value=catalog.APPLICATION_VERSION))
        self.enterContext(mock.patch('desktop.tag_creation_controller.assert_rekordbox_closed'))
        t._native_permission_candidate = admission.observe_native_permissions(self.data, self.source,
            w.lib.source_library_id, ('tag-create', 'tag-delete', 'tag-order', 'tag-rename'), guard=lambda: None)
        self.controller = TagDefinitionController(w, loader=self.readback)
        w.tag_definition_controller = self.controller
        self.addCleanup(self.controller.stop)
        self.controller.schedule = mock.Mock()
        self.controller.timer.stop()

    def readback(self, source):
        connection = _connect(source, readonly=True)
        try:
            rows = connection.execute('SELECT ID,Name,UUID,ParentID,Seq FROM djmdMyTag '
                                      'WHERE Attribute=0 AND rb_local_deleted=0 ORDER BY Seq').fetchall()
            return replace(self.window.lib, source_tags=[LibraryTag(identity, name, 'Genre', uuid,
                parent, 'category') for identity, name, uuid, parent, _seq in rows])
        finally:
            connection.close()

    def state(self):
        connection = _connect(self.source, readonly=True)
        try:
            return _state(connection)
        finally:
            connection.close()

    def request(self):
        return definitions.request_for('synthetic-library', '10', 'category', 'Independent café')

    def admit(self):
        request = self.request()
        self.assertEqual(self.controller.reason(), '')
        self.assertTrue(self.controller.enqueue(request))
        self.controller.timer.stop()
        self.assertEqual(read_state(self.repository.path)['settings'][QUEUE][0]['request'], request)
        self.controller.pump()
        self.assertEqual(len(self.window.tag_controller.admitted), 1)
        return request

    def test_first_user_creation_durable_before_grant_then_real_sql_readback_and_ack(self):
        before = self.state()
        self.assertFalse(list(self.data.rglob('authority.json')))
        request = self.admit()
        self.assertEqual(self.state(), before)
        self.assertFalse(list(self.data.rglob('authority.json')))
        self.window.tag_controller.deliver()
        self.assertEqual(self.controller.pending, [])
        self.assertEqual(read_state(self.repository.path)['settings'].get(QUEUE, []), [])
        slot = permissions.capture_slot(self.data, self.source, 'synthetic-library', 'tag-create')
        authority = permissions.authority_from_slot(slot)
        self.assertIsNotNone(authority)
        self.assertEqual(authority.protocol_profile, definitions.NATIVE_CREATE_PROFILE.profile)
        self.assertEqual({p.parent.name for p in self.data.rglob('authority.json')}, {'tag-create'})
        connection = _connect(self.source, readonly=True)
        try:
            row = connection.execute('SELECT UUID,Name,ParentID FROM djmdMyTag WHERE ID=?', (request['tag_id'],)).fetchone()
        finally:
            connection.close()
        self.assertEqual(row, (request['tag_uuid'], request['name'], '10'))
        self.assertEqual(next(tag.name for tag in self.window.lib.source_tags if tag.tag_id == request['tag_id']),
                         request['name'])
        after = self.state()
        self.assertEqual({table for table in before['tables'] if before['tables'][table] != after['tables'][table]},
                         {'djmdMyTag', 'agentRegistry'})
        self.assertEqual(after['schema'], before['schema'])
        self.assertEqual(after['metadata'], before['metadata'])

    def test_initial_storage_failure_never_grants_or_writes_source(self):
        before = self.state()
        self.window.save_ok = False
        self.assertTrue(self.controller.enqueue(self.request()))
        self.controller.pump()
        self.assertFalse(self.window.tag_controller.admitted)
        self.assertFalse(list(self.data.rglob('authority.json')))
        self.assertEqual(self.state(), before)

    def test_external_canonical_edit_after_admission_blocks_grant_sql_and_automatic_retry(self):
        before = self.state()
        request = self.admit()
        external = StateRepository(self.repository.path)
        external.load()
        external.save({'settings': {'newer-user-edit': 'retain exact'}})
        expected_bytes = self.repository.path.read_bytes()
        self.window.tag_controller.deliver()
        self.assertFalse(list(self.data.rglob('authority.json')))
        self.assertEqual(self.state(), before)
        self.assertEqual(self.repository.path.read_bytes(), expected_bytes)
        self.assertEqual(self.controller.pending[0]['request'], request)
        self.assertTrue(self.controller.reason())
        self.controller.pump()
        self.assertEqual(len(self.window.tag_controller.admitted), 1)

    def test_existing_scoped_grant_still_requires_fresh_canonical_proof(self):
        admission.prepare_native_permissions(self.data, self.source, 'synthetic-library', ('tag-create',),
            area=self.repository.area, guard=lambda: None)
        slot = permissions.capture_slot(self.data, self.source, 'synthetic-library', 'tag-create')
        preserved = slot.payload.raw, slot.descriptor.raw
        before = self.state()
        self.admit()
        self.window._state_repository = StateRepository(self.repository.path)
        self.window.tag_controller.deliver()
        self.assertEqual(self.state(), before)
        self.assertEqual((slot.payload.path.read_bytes(), slot.descriptor.path.read_bytes()), preserved)
        self.assertTrue(self.controller.pending)

    def test_revoked_scoped_grant_with_accepted_legacy_never_opens_creation(self):
        authority, = admission.prepare_native_permissions(self.data, self.source, 'synthetic-library', ('tag-create',),
            area=self.repository.area, guard=lambda: None)
        slot = permissions.capture_slot(self.data, self.source, 'synthetic-library', 'tag-create')
        slot.payload.path.write_bytes(catalog.encode_authority('tag-create', authority).replace(b'"accepted":true', b'"accepted":false'))
        legacy = self.data / 'rekordbox-tag-definition-authority.json'
        legacy.write_bytes(catalog.encode_authority('tag-create', authority))
        t = self.window.tag_controller
        t._native_permission_candidate = admission.refresh_native_permissions(self.data, t._native_permission_candidate)
        before = self.state()
        self.assertTrue(self.controller.reason())
        self.assertFalse(self.controller.enqueue(self.request()))
        self.assertFalse(self.window.tag_controller.admitted)
        self.assertEqual(self.state(), before)

    def existing_tag_intent(self, domain):
        connection = _connect(self.source)
        try:
            connection.execute("UPDATE djmdMyTag SET UUID=? WHERE ID='11'",
                               ('00000000-0000-4000-8000-000000000011',))
            connection.execute("UPDATE djmdMyTag SET UUID=? WHERE ID='12'",
                               ('00000000-0000-4000-8000-000000000012',))
            if domain == 'tag-delete':
                # The create fixture omits the existing smart-rule dependency
                # columns required by the unchanged deletion backend.
                connection.execute('ALTER TABLE djmdPlaylist ADD COLUMN Attribute INTEGER DEFAULT 0')
                connection.execute('ALTER TABLE djmdPlaylist ADD COLUMN rb_local_deleted INTEGER DEFAULT 0')
                connection.execute("INSERT INTO djmdMyTag VALUES ('30',3,'Delete local',0,'10',"
                    "'00000000-0000-4000-8000-000000000030',0,0,0,0,NULL,35,'old-created','old-updated')")
                self.enterContext(mock.patch.object(catalog, 'SCHEMA_SHA256', tags._schema(connection)))
        finally:
            connection.close()
        self.window.lib = self.readback(self.source)
        self.window.tag_controller.lib = self.window.lib
        current = self.window.lib.source_tags
        first = next(tag for tag in current if tag.tag_id == ('30' if domain == 'tag-delete' else '11'))
        if domain == 'tag-order':
            return order.request_for('synthetic-library', current, ['12', '11'])
        if domain == 'tag-rename':
            return rename.request_for('synthetic-library', '10', 'category', first.tag_id,
                first.source_uuid, first.name, 'Independent Unicode 名')
        return definitions.deletion_request_for('synthetic-library', '10', 'category', first.tag_id,
                                                first.source_uuid, first.name)

    def run_existing_tag(self, domain):
        request = self.existing_tag_intent(domain)
        before = self.state()
        self.assertTrue(self.controller.enqueue(request))
        self.controller.timer.stop()
        self.assertEqual(read_state(self.repository.path)['settings'][QUEUE][0]['request'], request)
        self.controller.pump()
        self.assertEqual(len(self.window.tag_controller.admitted), 1)
        self.window.tag_controller.deliver()
        self.assertEqual(self.controller.pending, [])
        self.assertEqual(read_state(self.repository.path)['settings'].get(QUEUE, []), [])
        self.assertEqual({p.parent.name for p in self.data.rglob('authority.json')}, {domain})
        after = self.state()
        self.assertEqual(after['schema'], before['schema'])
        self.assertEqual(after['metadata'], before['metadata'])
        self.assertTrue({table for table in before['tables'] if before['tables'][table] != after['tables'][table]}
                        <= {'djmdMyTag', 'djmdSongMyTag', 'agentRegistry'})
        self.assertNotEqual(after, before)
        return request

    def test_first_user_rename_uses_own_grant_real_sql_and_exact_readback_ack(self):
        request = self.run_existing_tag('tag-rename')
        self.assertEqual(next(tag.name for tag in self.window.lib.source_tags if tag.tag_id == request['tag_id']),
                         request['new_name'])

    def test_first_user_order_uses_own_grant_real_sql_and_exact_readback_ack(self):
        self.run_existing_tag('tag-order')
        self.assertEqual([tag.tag_id for tag in self.window.lib.source_tags], ['12', '11'])

    def test_first_user_deletion_uses_own_grant_real_sql_and_exact_readback_ack(self):
        self.run_existing_tag('tag-delete')
        self.assertEqual([tag.tag_id for tag in self.window.lib.source_tags], ['11', '12'])

    def test_unproved_synced_deletion_shape_retains_intent_and_never_mutates_source(self):
        self.existing_tag_intent('tag-delete')
        first = next(tag for tag in self.window.lib.source_tags if tag.tag_id == '11')
        request = definitions.deletion_request_for('synthetic-library', '10', 'category', first.tag_id,
            first.source_uuid, first.name)
        before = self.state()
        self.assertTrue(self.controller.enqueue(request))
        self.controller.timer.stop()
        self.controller.pump()
        self.window.tag_controller.deliver()
        self.assertEqual(self.state(), before)
        self.assertEqual(self.controller.pending[0]['request'], request)
        self.assertIn('separate native deletion reference', self.controller.pending[0]['error'])
        self.assertEqual(read_state(self.repository.path)['settings'][QUEUE], self.controller.pending)


class NativeAnalysisIntentConsumers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.case = analysis_fixture.NativeAnalysisQueue()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.window = self.case.window
        self.case.controller.stop()
        self.controller = NativeAnalysisController(self.window)
        self.case.controller = self.controller
        self.window.native_analysis_controller = self.controller
        self.controller.schedule = mock.Mock()
        self.controller.timer.stop()
        self.case.add_second()
        w = self.window
        self.repository = StateRepository(Path(self.case.area.name) / 'canonical/library.json')
        self.repository.load()
        w._state_repository = self.repository
        original_save = w._save_state
        def save():
            if not original_save():
                return False
            self.repository.save({'settings': deepcopy(w.settings)})
            return True
        w._save_state = save
        self.assertTrue(w._save_state())
        w.tag_controller.native_permission_intent_required = mock.Mock(return_value=True)
        w.tag_controller.native_permission_reason = mock.Mock(return_value='')
        w._analysis_owner = SimpleNamespace(stopping=False)
        w._state_publication = False
        w._analysis_queue = []
        w._schedule_next_analysis = mock.Mock()

    def test_missing_or_new_scoped_permission_never_cascades_into_unselected_saved_results(self):
        self.controller.discover()
        self.assertFalse(self.controller.pending)
        self.controller.discover(accepted_ids=('sb-one',))
        self.assertEqual([j['local_id'] for j in self.controller.pending], ['sb-one'])
        self.assertEqual(read_state(self.repository.path)['settings'][ANALYSIS_QUEUE], self.controller.pending)
        job = deepcopy(self.controller.pending[0])
        self.assertEqual((job['native_id'], job['uuid']), ('123', self.window.lib.tracks_by_id['sb-one'].source_uuid))
        self.controller.discover()
        self.assertEqual(self.controller.pending, [job])
        self.assertNotIn('sb-two', [j['local_id'] for j in self.controller.pending])
        self.assertFalse(list(Path(self.case.area.name).rglob('authority.json')))

    def completion(self):
        w = self.window
        track = w.lib.tracks_by_id['sb-one']
        queued = analysis_jobs.admit([], w.lib, [track], dict(bpm=True, key=True))
        queued = analysis_jobs.advance(queued, queued[0]['id'], self.case.record['sha256'])
        self.assertEqual(queued[0]['phase'], 'key')
        w.settings[analysis_jobs.KEY] = queued
        self.assertTrue(w._save_state())
        self.completed_record = {**deepcopy(self.case.record), 'key': '9A'}
        return SimpleNamespace(library=w.lib, tracks=[track], preferences=analysis_jobs.component_preferences(queued[0]),
            result={next(iter(w.settings['analysis_results'])): deepcopy(self.completed_record)},
            job_id=queued[0]['id'], stop=threading.Event())

    def test_terminal_result_and_selected_native_job_share_one_durable_checkpoint_and_restart(self):
        worker = self.completion()
        checkpoints = []
        save = self.window._save_state
        def inspect_save():
            checkpoints.append(deepcopy(self.window.settings))
            return save()
        with mock.patch.object(self.window, '_save_state', side_effect=inspect_save):
            AnalysisMixin._analysis_retired(self.window, worker)
        self.assertEqual(len(checkpoints), 1)
        self.assertEqual(checkpoints[0][analysis_jobs.KEY], [])
        self.assertEqual([j['local_id'] for j in checkpoints[0][ANALYSIS_QUEUE]], ['sb-one'])
        durable = read_state(self.repository.path)['settings']
        self.assertEqual(durable, checkpoints[0])
        expected = {**self.completed_record, 'confidence': None, 'tempo_policy': None,
                    'grid_engine': self.case.record['engine']}
        self.assertEqual(durable[ANALYSIS_QUEUE][0]['record'], expected)
        self.assertEqual(durable['analysis_results'][next(iter(worker.result))], expected)
        self.window.settings = deepcopy(durable)
        self.controller.discover()
        self.assertEqual(self.controller.pending, durable[ANALYSIS_QUEUE])
        self.assertEqual([j['local_id'] for j in self.controller.pending], ['sb-one'])

    def test_terminal_save_failure_restores_result_local_job_prep_and_native_queue_exactly(self):
        worker = self.completion()
        w = self.window
        before = deepcopy(w.settings)
        bytes_before = self.repository.path.read_bytes()
        self.case.save_ok = False
        AnalysisMixin._analysis_retired(w, worker)
        self.assertEqual(w.settings.get('analysis_results'), before.get('analysis_results'))
        self.assertEqual(w.settings[analysis_jobs.KEY], before[analysis_jobs.KEY])
        self.assertEqual(w.settings.get('pending_prep_edits', []), before.get('pending_prep_edits', []))
        self.assertEqual(w.settings.get(ANALYSIS_QUEUE), before.get(ANALYSIS_QUEUE))
        self.assertEqual(self.repository.path.read_bytes(), bytes_before)
        self.assertTrue(w._flash_status.called)

    def test_stage_exception_rolls_back_native_job_and_result_before_recording_local_failure(self):
        worker = self.completion()
        w = self.window
        before = deepcopy(w.settings)
        stage = self.controller.stage_accepted
        def fail_after_staging(ids):
            self.assertTrue(stage(ids))
            raise OSError('generated failure after paired native staging')
        with mock.patch.object(self.controller, 'stage_accepted', side_effect=fail_after_staging):
            AnalysisMixin._analysis_retired(w, worker)
        durable = read_state(self.repository.path)['settings']
        self.assertEqual(durable.get(ANALYSIS_QUEUE), before.get(ANALYSIS_QUEUE))
        self.assertEqual(durable['analysis_results'], before['analysis_results'])
        self.assertEqual(durable.get('pending_prep_edits', []), before.get('pending_prep_edits', []))
        self.assertEqual(durable[analysis_jobs.KEY][0]['id'], worker.job_id)
        self.assertEqual(durable[analysis_jobs.KEY][0]['state'], 'failed')
        self.assertIn('paired native staging', durable[analysis_jobs.KEY][0]['error'])


class NativeConversionIntentConsumers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.case = conversion_fixture.BackgroundConversion()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.window = self.case.window
        self.case.controller.stop()
        self.controller = MediaConversionController(self.window)
        self.case.controller = self.controller
        self.window.media_controller = self.controller
        self.controller.schedule = mock.Mock()
        self.controller.timer.stop()
        self.window._isolated = False
        self.repository = StateRepository(self.window.state)
        self.repository.load()
        self.window._state_repository = self.repository
        self.window.tag_controller._prepare_native_version = mock.Mock()
        def save():
            if self.window.fail_save:
                return False
            self.repository.save({'settings': deepcopy(self.window.settings), 'imported': deepcopy(self.window.imported)})
            return True
        self.window._save_state = save
        self.assertTrue(save())
        self.enterContext(mock.patch.object(source_admission, '_closed'))
        self.enterContext(mock.patch.object(source_admission, 'installed_rekordbox', return_value=(
            SimpleNamespace(bundle=self.case.root / 'Fake Applications/rekordbox.app', version=catalog.APPLICATION_VERSION),)))

    def qualify(self):
        connection = _connect(Path(self.window.lib.source), readonly=True)
        try:
            schema = tags._schema(connection)
        finally:
            connection.close()
        return mock.patch.object(catalog, 'SCHEMA_SHA256', schema)

    def job(self, path=None, *, identity='1'):
        track = self.window.lib.tracks_by_id[identity]
        return dict(id=str(uuid4()), source=str(self.window.lib.source), library_id='123',
            path=str(path or track.path), ids=[identity], native=[dict(id=track.native_id, uuid=track.source_uuid)], error='')

    def persist(self, job):
        self.window.settings[conversion_jobs.KEY] = [job]
        self.assertTrue(self.window._save_state())
        self.assertEqual(read_state(self.repository.path)['settings'][conversion_jobs.KEY], [job])

    def test_explicit_saved_wave_job_binds_only_conversion_then_preserves_entire_source_and_original_audio(self):
        w = self.window
        original = self.case.audio.read_bytes()
        database = Path(w.lib.source).read_bytes()
        xml = Path(w.lib.source).with_name('masterPlaylists6.xml').read_bytes()
        job = self.job()
        self.persist(job)
        with self.qualify():
            self.controller.pump()
            self.case.wait(lambda: not self.controller.pending and bool(w.settings.get(conversion_jobs.DONE)))
        self.assertEqual({p.parent.name for p in w.tag_controller.data_root.rglob('authority.json')}, {'conversion'})
        receipt = w.settings[conversion_jobs.DONE][str(self.case.audio)]
        self.assertEqual(Path(receipt['original']).read_bytes(), original)
        self.assertNotEqual(self.case.audio.read_bytes(), original)
        self.assertEqual(Path(w.lib.source).read_bytes(), database)
        self.assertEqual(Path(w.lib.source).with_name('masterPlaylists6.xml').read_bytes(), xml)
        self.assertEqual(read_state(self.repository.path)['settings'][conversion_jobs.DONE], w.settings[conversion_jobs.DONE])

    def test_scoped_grant_never_enables_whole_library_scan_or_queues_from_inflight_format_result(self):
        w = self.window
        with self.qualify():
            admission.prepare_native_permissions(w.tag_controller.data_root, w.lib.source, '123', ('conversion',),
                area=self.repository.area, guard=lambda: None)
        self.controller.discover()
        self.assertFalse(self.controller.scan_again)
        self.assertFalse(self.controller.scan_timer.isActive())
        before = self.case.audio.read_bytes(), Path(w.lib.source).read_bytes()
        # A pre-existing technical scan may finish after permission changes;
        # its facts can be shown, but its callback may not create consent.
        self.controller.scan_again = True
        self.controller.scan()
        self.case.wait(lambda: self.controller._cache_identity is not None and not self.controller.tasks.pending)
        self.assertFalse(self.controller.pending)
        self.assertEqual((self.case.audio.read_bytes(), Path(w.lib.source).read_bytes()), before)
        self.assertFalse(read_state(self.repository.path)['settings'].get(conversion_jobs.KEY))

    def test_external_canonical_edit_blocks_conversion_before_audio_and_grants(self):
        job = self.job()
        self.persist(job)
        external = StateRepository(self.repository.path)
        external.load()
        external.save({'settings': {'newer canonical edit': 'retain'}})
        canonical = self.repository.path.read_bytes()
        before = self.case.audio.read_bytes(), Path(self.window.lib.source).read_bytes()
        with self.qualify():
            self.controller.pump()
            self.case.wait(lambda: self.controller._permission_attention is not None)
        self.assertEqual((self.case.audio.read_bytes(), Path(self.window.lib.source).read_bytes()), before)
        self.assertEqual(self.repository.path.read_bytes(), canonical)
        self.assertFalse(list(self.window.tag_controller.data_root.rglob('authority.json')))
        self.assertEqual(self.controller.pending, [job])
        with mock.patch.object(self.window.tag_controller, 'run_media_job') as run:
            self.controller.pump()
        run.assert_not_called()

    def test_registered_flac_first_job_binds_conversion_and_locator_then_real_sql_readback_ack(self):
        path, binding, repository, _ = self.case.registered_flac_binding()
        self.repository = repository
        self.window._state_repository = repository
        legacy = self.window.tag_controller.data_root / 'rekordbox-media-locator-authority.json'
        legacy.unlink()
        original = path.read_bytes()
        before = self.case.writer.database.with_name('masterPlaylists6.xml').read_bytes()
        connection = _connect(Path(self.window.lib.source), readonly=True)
        try:
            source_before = _state(connection)
            row_before = locator.encoded_row(connection, 'djmdContent', '1')
        finally:
            connection.close()
        job = self.job(path, identity=binding['local_id'])
        self.persist(job)
        with self.qualify():
            self.controller.pump()
            self.case.wait(lambda: not self.controller.pending and bool(self.window.settings.get(conversion_jobs.DONE)))
        self.assertEqual({p.parent.name for p in self.window.tag_controller.data_root.rglob('authority.json')},
                         {'conversion', 'locator'})
        target = path.with_suffix('.wav')
        self.assertEqual(str(self.window.lib.tracks_by_id[binding['local_id']].path), str(target))
        self.assertEqual(read_state(repository.path)['settings'][import_jobs.BINDINGS][0]['canonical'], str(target))
        receipt = self.window.settings[conversion_jobs.DONE][str(path)]
        self.assertEqual(Path(receipt['original']).read_bytes(), original)
        connection = _connect(Path(self.window.lib.source), readonly=True)
        try:
            source_after = _state(connection)
            row_after = locator.encoded_row(connection, 'djmdContent', '1')
        finally:
            connection.close()
        self.assertEqual((row_after['FolderPath'], row_after['UUID']), (str(target), row_before['UUID']))
        self.assertEqual({k: v for k, v in row_before.items() if k not in locator.FIELDS},
                         {k: v for k, v in row_after.items() if k not in locator.FIELDS})
        self.assertEqual({table: rows for table, rows in source_before['tables'].items()
                          if table not in ('djmdContent', 'agentRegistry')},
                         {table: rows for table, rows in source_after['tables'].items()
                          if table not in ('djmdContent', 'agentRegistry')})
        self.assertEqual(self.case.writer.database.with_name('masterPlaylists6.xml').read_bytes(), before)


class NativeImportIntentConsumers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(mock.patch.object(TagEditController, '_prepare_native_version'))
        self.case = import_fixture.SharedImports()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.window = self.case.window
        self.case.controller.stop()
        self.controller = SharedImportController(self.window, loader=self.case.load)
        self.case.controller = self.controller
        self.window.shared_import_controller = self.controller
        self.repository = StateRepository(self.window.tag_controller.data_root / 'library.json')
        self.repository.load()
        self.window._state_repository = self.repository
        old_save = self.window._save_state
        self.checkpoints = []
        def save():
            if not old_save():
                return False
            self.repository.save({'settings': deepcopy(self.window.settings), 'imported': deepcopy(self.window.imported)})
            self.checkpoints.append(deepcopy(self.window.settings))
            return True
        self.window._save_state = save
        self.assertTrue(save())
        self.enterContext(mock.patch.object(catalog, 'SCHEMA_SHA256', self.case.schema))
        self.enterContext(mock.patch.object(source_admission, '_closed'))
        self.enterContext(mock.patch.object(source_admission, 'installed_rekordbox', return_value=(
            SimpleNamespace(bundle=self.case.root / 'Fake Applications/rekordbox.app', version=catalog.APPLICATION_VERSION),)))
        t = self.window.tag_controller
        self.assertTrue(t.set_native_version_observation((str(self.window.lib.source), '123'), catalog.APPLICATION_VERSION))
        t._native_permission_candidate = admission.observe_native_permissions(t.data_root, self.window.lib.source,
            '123', catalog.DOMAINS, guard=lambda: None)
        self.publisher = NativeAnalysisController(self.window)
        self.window.native_analysis_controller = self.publisher
        self.publisher.schedule = mock.Mock()
        self.addCleanup(self.publisher.stop)

    def test_actual_default_first_import_binds_registration_and_membership_then_native_readback_ack(self):
        tracks = self.case.admit(('independent',), native=True)
        original_audio = tracks[0].path.read_bytes()
        self.assertTrue(self.window._save_state())
        self.assertFalse(list(self.window.tag_controller.data_root.rglob('authority.json')))
        self.controller.schedule()
        self.case.wait(lambda: not self.controller.pending and not self.window.tag_controller.owned)
        self.assertEqual(self.window.lib.playlists[0].keys, ['sb-independent'])
        self.assertFalse(self.window.lib.tracks_by_id['sb-independent'].imported)
        binding, = self.window.settings[import_jobs.BINDINGS]
        self.assertEqual(binding['local_id'], 'sb-independent')
        connection = _connect(self.case.database, readonly=True)
        try:
            row = connection.execute('SELECT UUID,FolderPath FROM djmdContent WHERE ID=?', (binding['native_id'],)).fetchone()
            membership = connection.execute('SELECT ContentID FROM djmdSongPlaylist WHERE PlaylistID=? '
                                            'AND rb_local_deleted=0', ('1000',)).fetchall()
        finally:
            connection.close()
        self.assertEqual(row, (binding['native_uuid'], str(tracks[0].path)))
        self.assertEqual(membership, [(binding['native_id'],)])
        self.assertEqual(tracks[0].path.read_bytes(), original_audio)
        durable = read_state(self.repository.path)['settings']
        self.assertEqual(durable[import_jobs.BINDINGS], self.window.settings[import_jobs.BINDINGS])
        self.assertEqual(durable[import_jobs.KEY], [])
        self.assertFalse(durable.get(ANALYSIS_QUEUE))
        self.assertEqual({p.parent.name for p in self.window.tag_controller.data_root.rglob('authority.json')},
                         {'registration', 'playlists'})

    def test_import_ack_atomically_stages_only_selected_result_under_projected_logical_id(self):
        track, = self.case.admit(('paired-publication',), native=False)
        wave(track.path, seconds=4)
        self.window.imported[track.track_id]['size'] = track.path.stat().st_size
        record = dict(engine=analysis.ENGINE, path=str(track.path), size=track.path.stat().st_size,
            sha256=hashlib.sha256(track.path.read_bytes()).hexdigest(), epoch=analysis.identity(track.path.stat()),
            duration=4.0, bpm=120.0, key='8A', beats=[[i % 4 + 1, i * 500, 120.0] for i in range(8)], first_cue=None)
        self.window.settings['analysis_results'] = {analysis.result_key(track.path): record}
        self.assertTrue(self.window._save_state())
        self.controller.schedule()
        self.case.wait(lambda: not self.controller.pending and not self.window.tag_controller.owned)
        durable = read_state(self.repository.path)['settings']
        self.assertEqual([j['local_id'] for j in durable[ANALYSIS_QUEUE]], [track.track_id])
        native_job = durable[ANALYSIS_QUEUE][0]
        binding, = durable[import_jobs.BINDINGS]
        self.assertEqual((native_job['native_id'], native_job['uuid']), (binding['native_id'], binding['native_uuid']))
        self.assertEqual(native_job['record'], record)
        complete = [state for state in self.checkpoints if state.get(import_jobs.BINDINGS)
                    and not state.get(import_jobs.KEY)]
        self.assertTrue(complete)
        self.assertTrue(all([j['local_id'] for j in state.get(ANALYSIS_QUEUE, [])] == [track.track_id]
                            for state in complete))
        self.window.settings = deepcopy(durable)
        self.publisher.discover()
        self.assertEqual(self.publisher.pending, [native_job])
        self.assertFalse(list(self.window.tag_controller.data_root.rglob('wav-analysis/authority.json')))


class NativePlaylistIntentConsumers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.case = playlist_fixture.PlaylistControllerRebase()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.window = self.case.window
        self.case.controller.stop()
        self.controller = PlaylistEditController(self.window)
        self.case.controller = self.controller
        self.window.playlist_controller = self.controller
        self.controller.schedule = mock.Mock()
        self.window.tag_controller.data_root = self.window.tag_controller.data_root.resolve()
        self.repository = StateRepository(self.window.tag_controller.data_root / 'library.json')
        self.repository.load()
        self.window._state_repository = self.repository
        old_save = self.window._save_state
        def save():
            if not old_save():
                return False
            self.repository.save({'settings': deepcopy(self.window.settings)})
            return True
        self.window._save_state = save
        self.assertTrue(save())
        t = self.window.tag_controller
        t.lib = self.window.lib
        t.metadata_permission_epoch = object()
        t._tag_intent_owner = self.window
        t.native_version_reason = lambda: ''
        t.native_permission_reason = lambda domain, capability=None: bridge.reason(t, domain, capability)
        t.native_permission_intent_required = lambda lib, domain: bridge.requires_intent(t, lib, domain)
        t.capture_native_permission_intent = lambda lib, domains, values: bridge.capture_intent(t, lib, domains, values)
        t._write_root = lambda lib: rekordbox_analysis_store.shared_root(t.data_root, lib.source, lib.source_library_id)
        self.enterContext(mock.patch.object(catalog, 'SCHEMA_SHA256', self.case.writer.authority.schema_sha256))
        self.enterContext(mock.patch.object(source_admission, '_closed'))
        self.enterContext(mock.patch.object(source_admission, 'installed_rekordbox', return_value=(
            SimpleNamespace(bundle=t.data_root / 'Fake Applications/rekordbox.app', version=catalog.APPLICATION_VERSION),)))
        t._native_permission_candidate = admission.observe_native_permissions(t.data_root, self.window.lib.source,
            self.window.lib.source_library_id, ('playlists',), guard=lambda: None)

    def test_first_default_playlist_rename_uses_saved_request_new_grant_real_sql_xml_and_ack(self):
        before, xml = self.case.writer.snapshot(), self.case.writer.xml.read_bytes()
        request = self.case.rename('Independent first-user playlist')
        self.assertTrue(self.controller.enqueue(request))
        self.assertEqual(read_state(self.repository.path)['settings'][PLAYLIST_QUEUE][0]['request'], request)
        self.assertEqual(self.case.writer.snapshot(), before)
        self.controller.pump()
        self.window.tag_controller.deliver()
        self.assertEqual(self.controller.pending, [])
        self.assertEqual(self.case.native_name(), request['name'])
        self.assertEqual(self.case.writer.xml.read_bytes(),
                         playlist_xml.touch(xml, request['playlist_id'], request['xml_timestamp']))
        self.assertEqual(self.window.lib.playlists[0].name, request['name'])
        self.assertEqual(read_state(self.repository.path)['settings'][PLAYLIST_QUEUE], [])
        self.assertEqual({p.parent.name for p in self.window.tag_controller.data_root.rglob('authority.json')}, {'playlists'})

    def test_original_narrow_playlist_grant_does_not_acquire_reorder_or_smart_capabilities(self):
        authority = self.case.writer.authority
        legacy = self.window.tag_controller.data_root / 'rekordbox-playlist-authority.json'
        legacy.write_bytes(catalog.encode_authority('playlists', authority))
        before = legacy.read_bytes(), self.case.writer.database.read_bytes(), self.case.writer.xml.read_bytes()
        self.assertEqual(self.controller.reason(), '')
        self.assertTrue(self.controller.reorder_reason())
        self.assertTrue(self.controller.smart_reason())
        self.assertFalse(list(self.window.tag_controller.data_root.rglob('authority.json')))
        self.assertEqual((legacy.read_bytes(), self.case.writer.database.read_bytes(), self.case.writer.xml.read_bytes()), before)


class NativeRemovalReviewConsumers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        removal_fixture.NativeOnlyController.setUpClass()

    def setUp(self):
        self.enterContext(mock.patch.object(TagEditController, '_prepare_native_version'))
        self.case = removal_fixture.NativeOnlyController()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp(prepare_native_support=False)
        self.window = self.case.w
        self.case.c.stop()
        # Existing test-only native Collection review flag; production's false
        # default and the separate held Restore requirement remain unchanged.
        self.controller = RemovalController(self.window, review=mock.Mock(return_value=False),
            collection_enabled=True, collection_loader=self.case.loader)
        self.window.removal_controller = self.controller
        self.case.c = self.controller
        self.controller.schedule = mock.Mock()
        self.enterContext(mock.patch.object(catalog, 'SCHEMA_SHA256', self.case.source.authority.schema_sha256))
        self.enterContext(mock.patch.object(source_admission, '_closed'))
        self.enterContext(mock.patch.object(source_admission, 'installed_rekordbox', return_value=(
            SimpleNamespace(bundle=self.case.source.root / 'Fake Applications/rekordbox.app', version=catalog.APPLICATION_VERSION),)))
        tags = self.window.tag_controller
        self.assertTrue(tags.set_native_version_observation((str(self.window.lib.source), '123'), catalog.APPLICATION_VERSION))
        tags._native_permission_candidate = admission.observe_native_permissions(tags.data_root, self.window.lib.source,
            '123', ('removal',), guard=lambda: None)

    def test_clicked_durable_review_binds_permission_but_cancel_never_mutates_native_source_or_media(self):
        before = self.case.source.state()
        media = self.case.source.audio.read_bytes(), self.case.source.resource.read_bytes()
        captured = self.controller.capture_collection(['chosen'])
        self.assertTrue(self.controller.request_collection(captured))
        self.controller.timer.stop()
        self.case.wait(lambda:not self.controller.admission.pending)
        self.assertEqual(read_state(self.window._data_file)['settings'][REMOVAL_REVIEW][0]['entries'], captured['entries'])
        self.assertFalse(list(self.window.tag_controller.data_root.rglob('authority.json')))
        with mock.patch.object(removal_store.RemovalStore, 'apply', side_effect=AssertionError('Cancel must never apply')), \
                mock.patch('desktop.removal.move_to_trash', side_effect=AssertionError('No real Trash access')):
            self.controller.pump()
            self.case.wait(lambda: self.controller.review.called and not self.window.settings.get(REMOVAL_REVIEW))
        self.assertFalse(self.window.settings.get(REMOVAL_QUEUE))
        self.assertEqual(self.case.source.state(), before)
        self.assertEqual((self.case.source.audio.read_bytes(), self.case.source.resource.read_bytes()), media)
        self.assertEqual({p.parent.name for p in self.window.tag_controller.data_root.rglob('authority.json')}, {'removal'})

    def test_changed_canonical_owner_preserves_review_and_blocks_even_readonly_preparation(self):
        captured = self.controller.capture_collection(['chosen'])
        self.assertTrue(self.controller.request_collection(captured))
        self.controller.timer.stop()
        self.case.wait(lambda:not self.controller.admission.pending)
        expected = deepcopy(self.window.settings[REMOVAL_REVIEW])
        external = StateRepository(self.window._data_file)
        data = external.load()
        external.save({'settings': {**data['settings'], 'newer external edit': 'retain'}})
        canonical = self.window._data_file.read_bytes()
        before = self.case.source.state()
        with mock.patch.object(removal_store.RemovalStore, 'prepare', side_effect=AssertionError('No stale review preparation')):
            self.controller.pump()
            self.case.wait(lambda: self.controller._permission_attention is not None)
        self.assertEqual(self.window.settings[REMOVAL_REVIEW], expected)
        self.assertEqual(self.window._data_file.read_bytes(), canonical)
        self.assertEqual(self.case.source.state(), before)
        self.assertFalse(list(self.window.tag_controller.data_root.rglob('authority.json')))
        self.controller.review.assert_not_called()


if __name__ == '__main__':
    unittest.main()

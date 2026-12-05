"""Existing desktop first-use paths on disposable encrypted user libraries.

Only the known generated schema and isolated installation observations replace
qualification facts. Default controllers/stores, SQL, readback and ACK run.
"""
from copy import deepcopy
import json
import shutil
import threading
import unittest
from unittest import mock
import wave

from soundbox import native_permission_catalog as catalog
from soundbox import native_permission_repository as permissions
from soundbox import prep_edits
from soundbox import metadata_cleanup_policy
from soundbox import native_permission_admission as admission
from soundbox.rekordbox_cue_store import load_cue_authority
from soundbox.rekordbox_write import _connect, WriteProofError
from soundbox.state_repository import StateRepository, read_state
from tests import test_metadata_editing_parity as fixture


class NativeFirstUse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.DefaultMetadataEditing.setUpClass()

    def setUp(self):
        self.case = fixture.DefaultMetadataEditing()
        self.addCleanup(self.case.doCleanups)
        populate = fixture.DefaultMetadataEditing._populate

        def generated_audio(source):
            populate(source)
            connection = _connect(source)
            try:
                from soundbox.rekordbox_tags import _schema
                schema = _schema(connection)
                self.case.enterContext(mock.patch.object(catalog, 'SCHEMA_SHA256', schema))
                # The metadata fixture seeds a 24-second cue independently of
                # its generated songs. This two-second cue fixture starts empty.
                connection.execute('DELETE FROM djmdCue')
                connection.execute('DELETE FROM contentCue')
                for index in (1, 2):
                    path = source.parent / f'Generated 音楽 {index}.wav'
                    with wave.open(str(path), 'wb') as output:
                        output.setnchannels(2)
                        output.setsampwidth(2)
                        output.setframerate(44100)
                        output.writeframes(b'\0' * (44100 * 4 * 2))
                    connection.execute('UPDATE djmdContent SET FolderPath=?,Length=2,CueUpdated=? WHERE ID=?',
                                       (str(path), '0', str(index)))
            finally:
                connection.close()

        self.case.enterContext(mock.patch.object(fixture.DefaultMetadataEditing, '_populate',
                                                side_effect=generated_audio))
        self.case.enterContext(mock.patch('desktop.prep_controller.assert_rekordbox_closed'))
        self.case.setUp()
        self.w = self.case.w
        self.source = self.case.source
        self.data = self.w.tag_controller.data_root
        self.w.player_bar._dur = 2000
        self.case.wait(lambda: self.w.tag_controller._native_permission_candidate is not None)

    def cue_rows(self):
        connection = _connect(self.source, readonly=True)
        try:
            return list(connection.execute('SELECT ContentID,Kind,InMsec FROM djmdCue ORDER BY ID'))
        finally:
            connection.close()

    def cue_idle(self):
        controller = self.w.prep_controller
        return (not controller.pending and not controller.admission_pending
                and not controller.busy and not self.w.tag_controller.owned
                and not getattr(self.w._state_committer, 'pending', False))

    def grant(self):
        return load_cue_authority(self.data / 'rekordbox-cue-authority.json', self.source, '123')

    def request_cue(self, slot=1, position=500):
        with mock.patch.object(self.w, '_flash_status', wraps=self.w._flash_status) as status:
            accepted = self.w.prep_controller.request_cue('1', 'hot', slot, 'add', position)
        self.assertTrue(accepted, repr(status.call_args_list))

    def test_browse_support_is_readonly_and_first_cue_persists_before_grant_sql_and_ack(self):
        self.assertIsNone(self.grant())
        self.assertFalse((self.data / permissions.NAMESPACE).exists())
        self.assertFalse(self.cue_rows())
        self.assertTrue(self.w.tag_controller._requires_cue_authority)
        self.assertIs(self.w.tag_controller._cue_store_factory.__self__, self.w.tag_controller)
        before = self.case.rows(self.source)
        original = self.w.tag_controller.capture_native_permission_intent
        observed = []

        def capture(lib, domains, selected_values, **kwargs):
            prepare = original(lib, domains, selected_values, **kwargs)
            def verify_and_prepare():
                saved = read_state(self.w._state_repository.path)
                pending = saved['settings'][prep_edits.KEY]
                self.assertTrue(pending[0]['operations'])
                self.assertFalse(self.cue_rows())
                observed.append(deepcopy(pending[0]['operations'][0]))
                return prepare()
            return verify_and_prepare

        with mock.patch.object(self.w.tag_controller, 'capture_native_permission_intent', side_effect=capture):
            self.request_cue()
            self.case.wait(self.cue_idle)
        self.assertTrue(observed)
        self.assertEqual(len(self.cue_rows()), 1)
        self.assertEqual(self.cue_rows()[0], ('1', 2, 500))
        authority = self.grant()
        self.assertIsNotNone(authority)
        self.assertEqual((authority.database, authority.library_id, authority.schema_sha256),
                         (str(self.source), '123', self.case.schema))
        self.assertFalse((self.data / 'rekordbox-cue-authority.json').exists())
        self.assertEqual(self.case.rows(self.source)['djmdContent'][1], before['djmdContent'][1])
        self.assertFalse(read_state(self.w._state_repository.path)['settings'].get(prep_edits.KEY))
        self.assertTrue(self.w.lib.tracks_by_id['1'].source_cues)

    def test_subsequent_cue_and_restart_reuse_same_grant_bytes(self):
        self.request_cue()
        self.case.wait(self.cue_idle)
        slot = permissions.capture_slot(self.data, self.source, '123', 'cues')
        original = slot.payload.raw, slot.descriptor.raw
        self.request_cue(slot=2, position=1000)
        self.case.wait(self.cue_idle)
        self.assertEqual(len(self.cue_rows()), 2)
        current = permissions.capture_slot(self.data, self.source, '123', 'cues')
        self.assertEqual((current.payload.raw, current.descriptor.raw), original)
        root = self.w._state_repository.path.parent
        self.w.shutdown()
        restarted = self.case.open_window(root)
        self.case.select_source(restarted, self.source)
        self.case.wait(lambda: restarted.tag_controller._native_permission_candidate is not None, restarted)
        self.assertIsNotNone(load_cue_authority(restarted.tag_controller.data_root /
                            'rekordbox-cue-authority.json', self.source, '123'))
        self.assertEqual(len(restarted.lib.tracks_by_id['1'].source_cues), 2)

    def test_completed_external_canonical_writer_blocks_first_grant_and_native_sql(self):
        original = self.w.tag_controller.capture_native_permission_intent
        other = StateRepository(self.w._state_repository.path)
        external_saved = []

        def capture(lib, domains, selected_values, **kwargs):
            prepare = original(lib, domains, selected_values, **kwargs)
            def publish_external_then_prepare():
                value = other.load()
                value['settings']['foreign-completed-writer'] = 'preserve me'
                other.save(value)
                external_saved.append(read_state(self.w._state_repository.path))
                return prepare()
            return publish_external_then_prepare

        with mock.patch.object(self.w.tag_controller, 'capture_native_permission_intent', side_effect=capture):
            self.request_cue()
            self.case.wait(lambda: self.w.prep_controller.errors or self.w.prep_controller.queue_error())
        self.assertTrue(external_saved, repr(self.w.prep_controller.errors))
        self.assertEqual(external_saved[-1]['settings']['foreign-completed-writer'], 'preserve me')
        self.assertIsNone(self.grant())
        self.assertFalse(self.cue_rows())
        self.assertEqual(read_state(self.w._state_repository.path)['settings']['foreign-completed-writer'],
                         'preserve me')

    def test_onboarding_cleanup_status_runs_off_gui_without_publishing(self):
        from desktop.onboarding import cleaning_status
        result = []
        errors = []
        def observe():
            try:
                result.append(cleaning_status(self.data, self.w.lib))
            except Exception as error:
                errors.append(error)
        worker = threading.Thread(target=observe)
        worker.start()
        worker.join(timeout=10)
        self.assertFalse(worker.is_alive())
        self.assertFalse(errors)
        self.assertEqual(result, [(True, '')])
        self.assertFalse((self.data / permissions.NAMESPACE).exists())

    def test_first_artist_alias_uses_existing_legacy_metadata_domain_and_native_ack(self):
        from soundbox.rekordbox_metadata_store import load_authority
        controller = self.w.metadata_controller
        self.assertIsNone(controller.factory)
        self.assertTrue(controller.change_alias('Shared Artist', 'First-user Artist'))
        self.case.wait(lambda: self.case.idle() and not controller.migration_pending
                       and all(track.artist == 'First-user Artist'
                               for track in self.w.lib.tracks_by_id.values()))
        authority = load_authority(self.data / 'rekordbox-metadata-authority.json', self.source, '123')
        self.assertIsNotNone(authority)
        self.assertFalse((self.data / 'rekordbox-metadata-authority.json').exists())
        rows = self.case.rows(self.source)
        artists = {row['ID']: row['Name'] for row in rows['djmdArtist']}
        self.assertEqual([artists[row['ArtistID']] for row in rows['djmdContent']],
                         ['First-user Artist', 'First-user Artist'])
        saved = read_state(self.w._state_repository.path)
        self.assertEqual(saved['artist_aliases']['Shared Artist'], 'First-user Artist')

    def test_revoked_cue_slot_blocks_new_intent_without_legacy_fallback(self):
        self.request_cue()
        self.case.wait(self.cue_idle)
        slot = permissions.capture_slot(self.data, self.source, '123', 'cues')
        disabled = json.loads(slot.payload.raw)
        disabled['accepted'] = False
        with self.w._state_repository.area.lock:
            self.w._state_repository.area.publish({str(slot.payload.path.relative_to(self.data)):
                                                   json.dumps(disabled).encode()})
        self.w.tag_controller.configure(self.w.lib, verified=True)
        before = self.cue_rows()
        self.assertFalse(self.w.prep_controller.request_cue('1', 'hot', 2, 'add', 1000))
        self.assertEqual(self.cue_rows(), before)
        self.assertIsNone(self.grant())

    def test_version_seven_cannot_admit_first_cue_or_publish_grants(self):
        self.case.versions = ('7.0.0',)
        other = self.case.open_window(self.case.root / '別ユーザー 7')
        self.case.select_source(other, self.source)
        self.assertEqual(other.tag_controller.observed_native_version, '7.0.0')
        self.assertFalse(other.prep_controller.request_cue('1', 'hot', 1, 'add', 500))
        self.assertFalse(self.cue_rows())
        self.assertFalse((other.tag_controller.data_root / permissions.NAMESPACE).exists())

    def test_unknown_schema_browse_cannot_enable_cue_editing(self):
        source = self.case.root / 'Unqualified schema' / 'master.db'
        source.parent.mkdir()
        shutil.copy2(self.source, source)
        shutil.copy2(self.source.with_name('masterPlaylists6.xml'), source.with_name('masterPlaylists6.xml'))
        connection = _connect(source)
        try:
            connection.execute('CREATE TABLE unqualified_extension(ID INTEGER PRIMARY KEY)')
        finally:
            connection.close()
        before = source.read_bytes()
        other = self.case.open_window(self.case.root / '別ユーザー schema')
        self.case.select_source(other, source)
        self.assertEqual(other.tag_controller.observed_native_version, '6.8.8.0308')
        self.assertIsNone(other.tag_controller._native_permission_candidate)
        self.assertFalse(other.prep_controller.request_cue('1', 'hot', 1, 'add', 500))
        self.assertEqual(source.read_bytes(), before)
        self.assertFalse((other.tag_controller.data_root / permissions.NAMESPACE).exists())

    def test_explicit_same_source_refresh_retries_failed_support_without_grant_or_ack_recopy(self):
        other = self.case.open_window(self.case.root / 'Transient support user')
        observe = admission.observe_native_permissions
        attempts = []
        gui_thread = threading.get_ident()

        def transient(*args, **kwargs):
            self.assertNotEqual(threading.get_ident(), gui_thread)
            attempts.append(args)
            if len(attempts) == 1:
                raise WriteProofError('Generated temporary native source owner')
            return observe(*args, **kwargs)

        before = self.source.read_bytes()
        with mock.patch.object(admission, 'observe_native_permissions', side_effect=transient):
            self.case.select_source(other, self.source)
            tags = other.tag_controller
            self.assertEqual(tags.observed_native_version, '6.8.8.0308')
            self.assertIsNone(tags._native_permission_candidate)
            self.assertEqual(len(attempts), 1)
            self.assertFalse(other.prep_controller.request_cue('1', 'hot', 1, 'add', 500))
            tags.configure(other.lib, True)
            self.assertTrue(other._on_refresh_done(other.lib, metadata_changed_ids=()))
            self.case.wait(lambda: not tags.owner.pending and
                not getattr(other._state_committer, 'pending', False), other)
            self.assertEqual(len(attempts), 1)
            self.assertEqual(tags.observed_native_version, '6.8.8.0308')
            self.assertIsNone(tags._native_permission_candidate)
            # This runs the actual RefreshWorker, its private reader, and the
            # real completion hook; direct ACK/configure above did not retry.
            other._start_rekordbox_refresh(self.source)
            self.case.wait(lambda: other._refresh_worker is None and
                tags._native_permission_candidate is not None and not tags.owner.pending, other)
            self.assertEqual(len(attempts), 2)
            self.assertEqual(tags._native_permission_candidate.facts.database, str(self.source))
            self.assertEqual(tags._native_permission_candidate.facts.schema_sha256, self.case.schema)
            self.assertEqual(other.prep_controller.reason('1'), '')
            tags.configure(other.lib, True)
            self.assertTrue(other._on_refresh_done(other.lib, metadata_changed_ids=()))
            self.case.wait(lambda: not tags.owner.pending and
                not getattr(other._state_committer, 'pending', False), other)
            self.assertEqual(len(attempts), 2)
        self.assertFalse((tags.data_root / permissions.NAMESPACE).exists())
        self.assertIsNone(load_cue_authority(tags.data_root / 'rekordbox-cue-authority.json', self.source, '123'))
        self.assertEqual(self.source.read_bytes(), before)
        self.assertFalse(self.cue_rows())

    def test_refresh_epoch_rejects_inflight_observation_and_only_accepts_fresh_worker_result(self):
        other = self.case.open_window(self.case.root / 'Held support user')
        observe = admission.observe_native_permissions
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        calls = []

        def held(*args, **kwargs):
            candidate = observe(*args, **kwargs)
            calls.append(candidate)
            if len(calls) == 1:
                entered.set()
                if not release.wait(10):
                    raise AssertionError('Generated source observation was not released')
            return candidate

        with mock.patch.object(admission, 'observe_native_permissions', side_effect=held):
            library = other.native_reader.read_preview(self.source)
            other.settings = metadata_cleanup_policy.with_choice(other.settings, library, 'original')
            self.assertTrue(other._on_refresh_done(library, selection_path=str(self.source)))
            tags = other.tag_controller
            self.case.wait(entered.is_set, other)
            self.assertIsNotNone(tags._native_version_task)
            old_epoch = tags._native_support_refresh_epoch
            with mock.patch.object(tags, 'set_native_version_observation',
                    wraps=tags.set_native_version_observation) as accept:
                # Simulate the public notification from an already completed
                # source refresh while the older observation still delivers.
                tags.retry_native_support_after_refresh()
                self.assertIsNot(tags._native_support_refresh_epoch, old_epoch)
                release.set()
                self.case.wait(lambda: tags._native_permission_candidate is not None
                    and not tags.owner.pending, other)
                self.assertEqual(len(calls), 2)
                self.assertEqual(accept.call_count, 1)
                self.assertIs(tags._native_permission_candidate, calls[1])
            self.assertEqual(tags.observed_native_version, '6.8.8.0308')
        self.assertFalse((tags.data_root / permissions.NAMESPACE).exists())
        self.assertFalse(self.cue_rows())

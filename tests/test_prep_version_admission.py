"""Generated cue compatibility/admission; no real apps or live source files.

Cross-patch fixtures prove unchanged exact-source protocol enforcement, not a
new native UI acceptance campaign or permission for a different library.
"""
from copy import deepcopy
from dataclasses import asdict, replace
import json
import threading
import unittest
from unittest import mock
from uuid import uuid4

from PySide6.QtCore import QTimer

from soundbox import prep_edits, rekordbox_db
from soundbox import rekordbox_compatibility as compatibility
from soundbox import rekordbox_cue_store as cue_store
from soundbox.rekordbox_write import ConflictError, WriteProofError
from soundbox.rekordbox_cues import CueEdit
from soundbox.state_repository import StateRepository, read_state
from tests import test_rekordbox_cue_store as encrypted_fixture
from tests import test_deferred_prep as prep_fixture


class RekordboxSixCompatibility(unittest.TestCase):
    def test_supported_six_patch_versions_are_symmetric_without_changing_the_witness(self):
        versions = ('6.0.0', '6.1.2.1', '6.8.7.0303', '6.8.8.0308', '6.99.99.9999')
        for accepted in versions:
            for observed in versions:
                with self.subTest(accepted=accepted, observed=observed):
                    self.assertTrue(compatibility.native_versions_compatible(accepted, observed))

    def test_unknown_malformed_and_seven_versions_never_gain_compatibility(self):
        invalid = (None, False, 6, '', 'unknown', '7.0.0', '7.2.1.0001', '16.8.8.0308',
                   '06.8.8.0308', '6', '6.8', '6.8.8.0308.1', ' 6.8.8.0308',
                   '6.8.8.0308\n', 'v6.8.8', '６.８.８', '6.8.x', '6.8.8-beta')
        for version in invalid:
            with self.subTest(version=version):
                self.assertFalse(compatibility.native_versions_compatible('6.8.7.0303', version))
                self.assertFalse(compatibility.native_versions_compatible(version, '6.8.8.0308'))


class ExactEncryptedCueVersionGuard(unittest.TestCase):
    def setUp(self):
        self.case = encrypted_fixture.PilotCueTransactions()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.observed = self.enterContext(mock.patch.object(cue_store, '_installed_version',
                                                           return_value='6.8.8.0308'))

    def test_accepted_six_authority_writes_same_schema_on_another_six_patch_without_restamping(self):
        authority = asdict(self.case.authority)
        self.assertEqual(authority['application_version'], '6.8.7.0303')
        persisted = self.case.root / 'unchanged-accepted-authority.json'
        persisted.write_text(json.dumps(authority, indent=2))
        original_permission = persisted.read_bytes()
        before = self.case.state()
        request = self.case.request()
        self.assertTrue(self.case.store.apply(request))
        after = self.case.state()
        self.assertEqual({table for table in before['tables']
                          if before['tables'][table] != after['tables'][table]},
                         {'djmdContent', 'djmdCue', 'contentCue', 'agentRegistry'})
        fresh = cue_store.PilotCueStore(self.case.authority, self.case.store.root).snapshot()
        self.assertEqual((fresh.cues[0]['ContentID'], fresh.cues[0]['InMsec']), ('2', 9449))
        self.assertEqual(asdict(self.case.authority), authority)
        self.assertEqual(persisted.read_bytes(), original_permission)
        self.assertFalse(self.case.source.read_bytes().startswith(b'SQLite format 3'))
        self.assertFalse(self.case.store.journal.exists())

    def test_seven_or_unknown_version_refuses_before_database_connection(self):
        original = self.case.source.read_bytes()
        for version in ('7.0.0.0001', '', 'unknown', None):
            with self.subTest(version=version):
                self.observed.return_value = version
                with mock.patch('sqlcipher3.dbapi2.connect',
                                side_effect=AssertionError('Unsupported version reached SQL')) as connect:
                    with self.assertRaises(WriteProofError):
                        self.case.store.snapshot()
                connect.assert_not_called()
                self.assertEqual(self.case.source.read_bytes(), original)

    def test_same_family_does_not_bypass_exact_source_schema_or_database_identity(self):
        for changed in ('schema', 'database-id'):
            with self.subTest(changed=changed):
                connection = self.case.connect()
                try:
                    if changed == 'schema':
                        connection.execute('CREATE TABLE unaccepted_extension(id INTEGER)')
                    else:
                        connection.execute("UPDATE djmdProperty SET DBID='different-library'")
                finally:
                    connection.close()
                before = self.case.state()
                with self.assertRaises(ConflictError):
                    self.case.store.snapshot()
                self.assertEqual(self.case.state(), before)
                self.assertFalse(self.case.store.journal.exists())
                connection = self.case.connect()
                try:
                    if changed == 'schema':
                        connection.execute('DROP TABLE unaccepted_extension')
                    else:
                        connection.execute("UPDATE djmdProperty SET DBID='synthetic-library'")
                finally:
                    connection.close()


class PreparedCueVersionAdmission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        prep_fixture.DurablePrep.setUpClass()

    def setUp(self):
        self.version_provider = self.enterContext(mock.patch(
            'soundbox.rekordbox_installations.installed_version', return_value='6.8.8.0308'))
        self.case = prep_fixture.DurablePrep()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.window = self.case.window
        self.controller = self.case.controller
        self.tags = self.case.native.shared
        # Match the production canonical AppData root; macOS temp aliases use
        # /var while keyed temporary-copy guards require its /private spelling.
        self.tags.data_root = self.tags.data_root.resolve()
        self.addCleanup(setattr, self.tags, 'busy', False)
        self.authority_path = self.tags.data_root / 'rekordbox-cue-authority.json'
        self.tags._requires_cue_authority = True
        self.tags._cue_store_factory = self.tags._make_cue_store
        self.authority = cue_store.CueLibraryAuthority(str(self.window.lib.source),
            self.window.lib.source_library_id, 'a' * 64, True)
        self.persist_authority(self.authority)
        self.tags.configure(self.window.lib, True)
        self.observe('6.8.8.0308')

    def persist_authority(self, authority):
        self.authority_path.write_text(json.dumps(asdict(authority), indent=2))

    def observe(self, version):
        identity = (str(self.window.lib.source), self.window.lib.source_library_id)
        self.assertTrue(self.tags.set_native_version_observation(identity, version,
            epoch=self.tags.metadata_permission_epoch))

    def encrypted_source(self):
        self.case.enable_native_repository()
        source = self.tags.data_root / 'real-native-source' / 'master.db'
        source.parent.mkdir()
        connection = encrypted_fixture.fixture(source)
        track = self.window.lib.tracks_by_id[self.case.tid]
        uuid = '22222222-2222-4222-8222-222222222222'
        connection.execute('ALTER TABLE djmdContent ADD COLUMN BPM INTEGER DEFAULT 0')
        connection.execute("UPDATE djmdContent SET UUID=?,FolderPath=? WHERE ID='2'",
                           (uuid, str(track.path)))
        self.authority = cue_store.CueLibraryAuthority(str(source), 'synthetic-library',
            encrypted_fixture.tags._schema(connection), True)
        connection.close()
        self.persist_authority(self.authority)
        self.fresh_version = self.enterContext(mock.patch.object(cue_store, '_installed_version',
                                                               return_value='6.8.8.0308'))
        self.enterContext(mock.patch.object(cue_store, '_closed'))
        library = replace(self.window.lib, source=source, source_library_id='synthetic-library')
        store = cue_store.PilotCueStore(self.authority.bind('2'), self.tags._write_root(library))
        current = replace(track, source_native_id='2', source_uuid=uuid, source_analysis_path='',
                          **rekordbox_db.cue_snapshot_fields(store.snapshot()))
        self.window.lib = replace(library, tracks_by_id={self.case.tid: current})
        self.tags.configure(self.window.lib, True)
        self.observe('6.8.8.0308')
        self.window.player_bar._analysis_parts['beats'] = []
        self.enterContext(mock.patch.object(self.window.grid_controller, '_store_for',
                                           side_effect=AssertionError('Cue requested grid/DAT')))
        return source, store

    def test_unsupported_or_unknown_prepared_version_blocks_before_lane_private_analysis_or_overlay(self):
        for version in ('7.0.0.0001', ''):
            with self.subTest(version=version):
                self.observe(version)
                saved = deepcopy(self.window.settings)
                track = deepcopy(self.window.lib.tracks_by_id[self.case.tid].source_cues)
                with mock.patch.object(self.controller.state_lane, 'admit',
                                       side_effect=AssertionError('Unsupported cue entered lane')), \
                        mock.patch.object(self.controller, '_new',
                                          side_effect=AssertionError('Unsupported cue prepared local state')), \
                        mock.patch.object(self.window, '_analysis_result',
                                          side_effect=AssertionError('Unsupported cue touched private analysis')), \
                        mock.patch.object(self.window, '_save_state') as save, \
                        mock.patch('soundbox.rekordbox_installations.installed_version',
                                   side_effect=AssertionError('Pad input performed version discovery')):
                    self.assertFalse(self.controller.request_cue(self.case.tid, 'hot', 0, 'add', 777))
                    self.assertFalse(self.tags.request_cue(self.case.tid, 'hot', 0, 'add', 777))
                save.assert_not_called()
                self.assertEqual(self.window.settings, saved)
                self.assertEqual(self.window.lib.tracks_by_id[self.case.tid].source_cues, track)
                self.assertFalse(self.controller.state_lane.queue)
                self.assertFalse(self.controller.state_lane.overlays)
                self.assertFalse(self.controller.pending)
                self.assertFalse(self.tags._cue_queue)
                self.window.player_bar.refresh_live_cues.assert_not_called()

    def test_earlier_durable_cue_intention_survives_later_unsupported_version_exactly(self):
        self.tags.busy = True
        self.assertTrue(self.controller.request_cue(self.case.tid, 'hot', 0, 'add', 777))
        pending = deepcopy(self.controller.pending)
        state = self.tags.data_root / 'state.json'
        durable = state.read_bytes()
        self.observe('7.0.0.0001')
        self.assertFalse(self.controller.request_cue(self.case.tid, 'hot', 1, 'add', 888))
        self.assertEqual(self.controller.pending, pending)
        self.assertEqual(state.read_bytes(), durable)
        self.assertEqual(self.controller.pending[0]['cues'][0]['position_ms'], 777)
        self.assertFalse(self.case.writes)

    def test_default_production_cue_factory_reaches_encrypted_source_with_six_patch_compatibility(self):
        source, store = self.encrypted_source()
        original_permission = self.authority_path.read_bytes()
        track = self.window.lib.tracks_by_id[self.case.tid]
        original_audio = track.path.read_bytes()
        self.assertEqual(self.tags.cue_authority_reason(), '')
        self.assertTrue(self.controller.request_cue(self.case.tid, 'hot', 0, 'add', 777))
        self.case.wait(lambda: not self.controller.pending and not self.tags.busy,
                       timeout_seconds=20)
        fresh = cue_store.PilotCueStore(self.authority.bind('2'), store.root).snapshot()
        self.assertEqual((fresh.cues[0]['ContentID'], fresh.cues[0]['InMsec']), ('2', 777))
        self.assertEqual(self.authority_path.read_bytes(), original_permission)
        self.assertEqual(self.authority.application_version, '6.8.7.0303')
        self.assertEqual(track.path.read_bytes(), original_audio)
        self.assertFalse(source.read_bytes().startswith(b'SQLite format 3'))
        self.assertTrue(self.window._cache_library.called)

    def test_version_change_after_durable_admission_still_hits_fresh_guard_and_keeps_intent(self):
        source, _store = self.encrypted_source()
        self.tags.busy = True
        self.assertTrue(self.controller.request_cue(self.case.tid, 'hot', 0, 'add', 777))
        job = deepcopy(self.controller.pending[0])
        original = source.read_bytes()
        # The prepared observation remains6; the transaction must discover7 freshly.
        self.fresh_version.return_value = '7.0.0.0001'
        self.tags.busy = False
        self.controller.timer.stop()
        self.controller.pump()
        self.case.wait(lambda: bool(self.controller.pending and self.controller.pending[0]['error'])
                       and not self.controller.busy and not self.tags.busy, timeout_seconds=20)
        pending = self.controller.pending[0]
        self.assertEqual((pending['id'], pending['operations'], pending['cues']),
                         (job['id'], job['operations'], job['cues']))
        self.assertIn('version', pending['error'])
        self.assertEqual(source.read_bytes(), original)
        durable = json.loads((self.tags.data_root / 'state.json').read_bytes())
        self.assertEqual(durable[prep_edits.KEY][0]['id'], job['id'])
        self.assertEqual(durable[prep_edits.KEY][0]['cues'], job['cues'])

    def test_injected_grid_route_retains_its_separate_readiness_when_cue_version_is_unsupported(self):
        self.observe('7.0.0.0001')
        self.assertTrue(self.controller.reason(self.case.tid))
        self.assertEqual(self.controller.reason(self.case.tid, grid=True), '')
        self.tags.busy = True
        self.assertTrue(self.controller.request_grid(self.case.tid, 'shift', 1))
        self.assertEqual(self.controller.pending[0]['operations'][0]['kind'], 'grid')

    def test_stale_source_away_and_back_observation_cannot_replace_current_prepared_version(self):
        original = self.window.lib
        identity = (str(original.source), original.source_library_id)
        old_epoch = self.tags.metadata_permission_epoch
        self.tags.configure(replace(original, source='/different-user/master.db'), True)
        self.tags.configure(original, True)
        self.assertIsNone(self.tags.observed_native_version)
        self.assertFalse(self.tags.set_native_version_observation(identity, '7.0.0.0001', epoch=old_epoch))
        self.observe('6.8.8.0308')
        self.assertEqual(self.tags.observed_native_version, '6.8.8.0308')
        self.tags.configure(original, False)
        self.assertFalse(self.tags.set_native_version_observation(identity, '6.8.8.0308'))
        self.assertIsNone(self.tags.observed_native_version)

    def test_version_worker_joins_before_retirement_and_late_result_cannot_cross_source_epoch(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def delayed_version():
            entered.set()
            release.wait(5)
            return '7.0.0.0001'

        self.version_provider.side_effect = delayed_version
        original = self.window.lib
        self.tags.configure(original, False)
        self.tags.configure(original, True)
        self.case.wait(entered.is_set)
        self.assertGreater(self.tags.owner.pending, 0)
        self.tags.configure(replace(original, source='/different-user/master.db'), True)
        self.tags.configure(original, True)
        self.observe('6.8.8.0308')
        release.set()
        self.case.wait(lambda: self.tags._native_version_task is None and not self.tags.owner.pending)
        self.assertEqual(self.tags.observed_native_version, '6.8.8.0308')
        self.assertEqual(self.tags.cue_authority_reason(), '')

    def test_shutdown_drains_held_version_worker_without_accepting_its_result(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def delayed_version():
            entered.set()
            release.wait(5)
            return '6.8.8.0308'

        self.version_provider.side_effect = delayed_version
        self.tags.configure(self.window.lib, False)
        self.tags.configure(self.window.lib, True)
        self.case.wait(entered.is_set)
        self.assertGreater(self.tags.owner.pending, 0)
        QTimer.singleShot(0, release.set)
        self.tags.shutdown()
        self.assertTrue(self.tags.owner.stopping)
        self.assertEqual(self.tags.owner.pending, 0)
        self.assertIsNone(self.tags.observed_native_version)

    def obsolete_cue(self):
        self.tags.busy = True
        self.assertTrue(self.controller.request_cue(self.case.tid, 'hot', 0, 'add', 777))
        self.controller.timer.stop()
        job = deepcopy(self.controller.pending[0])
        job['error'] = 'This rekordbox version has no cue-write authority'
        self.window.settings[prep_edits.KEY] = [job]
        self.controller.errors[self.case.tid] = job['error']
        self.assertTrue(self.window._save_state())
        self.tags.busy = False
        return job

    def test_targeted_obsolete_retry_preserves_unrelated_failed_intentions_and_runtime_errors(self):
        selected = self.obsolete_cue()
        unrelated = {**deepcopy(selected), 'id': str(uuid4()), 'track_id': 'unrelated',
                     'error': 'Unrelated storage conflict'}
        self.window.settings[prep_edits.KEY].append(unrelated)
        self.controller.errors['unrelated'] = unrelated['error']
        self.assertTrue(self.window._save_state())
        original_permission = self.authority_path.read_bytes()
        self.assertTrue(self.controller.retry(obsolete_version_only=True))
        self.controller.timer.stop()
        self.assertEqual(self.controller.pending[0], {**selected, 'error': ''})
        self.assertEqual(self.controller.pending[1], unrelated)
        self.assertNotIn(self.case.tid, self.controller.errors)
        self.assertEqual(self.controller.errors['unrelated'], unrelated['error'])
        self.assertEqual(self.authority_path.read_bytes(), original_permission)
        durable = json.loads((self.tags.data_root / 'state.json').read_bytes())
        self.assertEqual(durable[prep_edits.KEY], [{**selected, 'error': ''}, unrelated])

    def test_targeted_retry_does_not_clear_unsupported_version_or_foreign_source_errors(self):
        selected = self.obsolete_cue()
        original = (deepcopy(self.controller.pending), dict(self.controller.errors),
                    (self.tags.data_root / 'state.json').read_bytes())
        self.observe('7.0.0.0001')
        self.assertFalse(self.controller.retry(obsolete_version_only=True))
        self.assertEqual((self.controller.pending, self.controller.errors,
                          (self.tags.data_root / 'state.json').read_bytes()), original)
        self.observe('6.8.8.0308')
        self.window.settings[prep_edits.KEY] = [{**selected, 'source': '/foreign/master.db'}]
        before = deepcopy(self.controller.pending)
        self.assertFalse(self.controller.retry(obsolete_version_only=True))
        self.assertEqual(self.controller.pending, before)
        self.assertEqual(self.controller.errors, original[1])

    def test_targeted_retry_storage_failure_preserves_old_error_and_exact_cue(self):
        self.obsolete_cue()
        original = (deepcopy(self.controller.pending), dict(self.controller.errors),
                    (self.tags.data_root / 'state.json').read_bytes())
        with mock.patch.object(self.window, '_save_state', return_value=False):
            self.assertFalse(self.controller.retry(obsolete_version_only=True))
        self.assertEqual((self.controller.pending, self.controller.errors,
                          (self.tags.data_root / 'state.json').read_bytes()), original)

    def test_old_version_error_retries_original_cue_through_default_encrypted_write_and_readback(self):
        _source, store = self.encrypted_source()
        selected = self.obsolete_cue()
        original_permission = self.authority_path.read_bytes()
        self.controller.pump()
        self.case.wait(lambda: not self.controller.pending and not self.tags.busy,
                       timeout_seconds=20)
        fresh = cue_store.PilotCueStore(self.authority.bind('2'), store.root).snapshot()
        self.assertEqual(fresh.cues[0]['InMsec'], selected['cues'][0]['position_ms'])
        self.assertEqual(self.authority_path.read_bytes(), original_permission)
        self.assertNotIn(self.case.tid, self.controller.errors)
        durable = json.loads((self.tags.data_root / 'state.json').read_bytes())
        self.assertFalse(durable[prep_edits.KEY])

    def test_targeted_retry_preserves_already_prepared_request_and_grid_operation(self):
        selected = self.obsolete_cue()
        track = self.window.lib.tracks_by_id[self.case.tid]
        request = CueEdit(track.native_id, track.source_uuid, track.source_cue_revision,
                          'hot', 0, 'add', 777)
        prepared = {**deepcopy(selected), 'prepared': dict(operation_id=selected['operations'][0]['id'],
                    kind='cue', request=asdict(request))}
        prep_edits.validate([prepared])
        self.window.settings[prep_edits.KEY] = [prepared]
        self.assertFalse(self.controller.retry(obsolete_version_only=True))
        self.assertEqual(self.controller.pending, [prepared])
        grid = self.controller._new(track, kind='grid')
        grid = prep_edits.operation(grid, 'grid', 'shift', 1)
        grid['error'] = selected['error']
        prep_edits.validate([grid])
        self.window.settings[prep_edits.KEY] = [grid]
        self.assertFalse(self.controller.retry(obsolete_version_only=True))
        self.assertEqual(self.controller.pending, [grid])

    def test_state_lane_retry_failure_keeps_canonical_and_runtime_error_until_durable_success(self):
        selected = self.obsolete_cue()
        repository = StateRepository(self.tags.data_root / 'canonical-retry' / 'library.json')
        repository.save({'settings': {prep_edits.KEY: [selected]}})
        self.window._state_repository = repository
        before = self.controller.pending
        errors = dict(self.controller.errors)

        def fail_commit(_replacements, _deletes, _committed, failed, *, current):
            self.assertTrue(current())
            failed(OSError('generated canonical publication failure'))
            return True

        self.window._commit_tag_state = fail_commit
        self.assertTrue(self.controller.state_lane.enabled)
        self.assertTrue(self.controller.retry(obsolete_version_only=True))
        self.controller.timer.stop()
        self.assertIs(self.controller.pending, before)
        self.assertEqual(self.controller.errors, errors)
        self.assertEqual(read_state(repository.path)['settings'][prep_edits.KEY], [selected])
        self.assertFalse(self.controller.state_lane.pending)
        self.assertFalse(self.controller.busy)

    def test_same_source_refresh_reprobes_unsupported_version_but_keeps_compatible_cache_stable(self):
        self.observe('7.0.0.0001')
        epoch = self.tags.metadata_permission_epoch
        original_permission = self.authority_path.read_bytes()
        self.version_provider.reset_mock()
        self.version_provider.return_value = '6.8.8.0308'
        self.tags.configure(self.window.lib, True)
        self.assertIsNone(self.tags.observed_native_version)
        self.assertIs(self.tags.metadata_permission_epoch, epoch)
        self.case.wait(lambda: self.tags.observed_native_version == '6.8.8.0308'
                       and self.tags._native_version_task is None and not self.tags.owner.pending)
        self.version_provider.assert_called_once_with()
        self.assertEqual(self.tags.cue_authority_reason(), '')
        self.assertEqual(self.authority_path.read_bytes(), original_permission)
        self.version_provider.reset_mock()
        self.tags.configure(self.window.lib, True)
        self.case.app.processEvents()
        self.assertEqual(self.tags.observed_native_version, '6.8.8.0308')
        self.assertIs(self.tags.metadata_permission_epoch, epoch)
        self.version_provider.assert_not_called()


if __name__ == '__main__':
    unittest.main()

"""Raw gestures remain responsive while real canonical/source owners are held."""
from copy import deepcopy
from dataclasses import replace
import threading
import unittest
from unittest import mock

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desktop.metadata_controller import KEY
from desktop.metadata_save_controller import raw_track
from soundbox import metadata_fields
from soundbox import rekordbox_ordinary_related as related
from soundbox import rekordbox_ordinary_scalar as scalar
from soundbox import rekordbox_metadata_field_store as native
from soundbox.state_repository import read_state
from tests import test_metadata_save_controller as fixtures


class MetadataAdmission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = fixtures.CompleteSaveController()
        self.host.setUp()
        self.addCleanup(self.host.doCleanups)
        self.w = self.host.w
        self.controller = self.host.controller
        self.tags = self.host.tags
        self.admission = self.controller.admission
        self.coordinator = self.host.case.coordinator
        self.controller.timer.blockSignals(True)

    def wait(self, predicate):
        self.host.wait(predicate)

    def test_every_ordinary_field_accepts_during_source_and_canonical_progress_without_io(self):
        self.host.catalog_source()
        self.w.lib.tracks_by_id['1'].source_metadata_raw['AlbumID'] = ''
        self.w.lib.tracks_by_id['1'].source_metadata_raw['ReleaseDate'] = '2025-12-07'
        self.w.lib.tracks_by_id['1'].source_metadata_raw['DJPlayCount'] = 0
        profiles = {field.name: native.profile_for(field.name) for field in metadata_fields.FIELDS}
        for field in ('album', 'genre', 'label'):
            profiles[field] = related.PROFILE
        for field in scalar.FIELDS:
            profiles[field] = scalar.PROFILE
        route = self.controller.whole_saves
        route.profile_factory = mock.Mock(side_effect=AssertionError('No native preparation during gesture'))
        route.profile_capabilities = lambda library: {(field, profile): None for field, profile in profiles.items()}
        route.profile_selector = lambda library, track, names, capabilities: {name: profiles[name] for name in names}
        changes = dict(title='Pending title', artist='Pending artist', album='Pending album',
            genre='Pending genre', label='Pending label', year='2026', releaseDate='2026-12-07',
            comments='  Pending comment\n', playCount='2', rating='5', color='5',
            key='701', hotCueAutoLoad='Off', lyricist='Pending lyricist')
        self.assertEqual(set(changes), {field.editor for field in metadata_fields.FIELDS})
        before = read_state(self.w._state_repository.path)
        settings = self.w.settings
        self.tags.busy = True
        self.w._state_publication = True
        with mock.patch.object(self.w, '_save_state', side_effect=AssertionError('No GUI save')), \
                mock.patch.object(self.w._state_repository, 'prepare_patch', side_effect=AssertionError('No gesture encoding')), \
                mock.patch.object(self.tags, '_run_source_job', side_effect=AssertionError('No source before local durability')):
            for editor, value in changes.items():
                with self.subTest(editor=editor):
                    self.assertTrue(self.controller.enqueue('1', {editor: value}))
            QTest.qWait(30)
        self.assertIs(self.w.settings, settings)
        self.assertEqual(read_state(self.w._state_repository.path), before)
        self.assertEqual(len(self.admission.staged), 14)
        pending = self.controller.display_fields(self.w.lib.tracks_by_id['1'])
        for editor, value in changes.items():
            self.assertEqual(pending[editor], '9A' if editor == 'key' else value)
        self.assertEqual(self.admission.editor_values(self.w.lib.tracks_by_id['1']), {'key': '701', 'color': '5'})
        self.tags.busy = False
        self.w._state_publication = False

    def test_held_commit_accepts_cross_track_successors_and_publishes_only_after_durability(self):
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        repository = self.w._state_repository
        commit = repository.commit_patch
        threads = []
        def held(patch, **kwargs):
            threads.append(threading.get_ident())
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated canonical hold timed out')
            return commit(patch, **kwargs)
        before = read_state(repository.path)
        with mock.patch.object(repository, 'commit_patch', side_effect=held), \
                mock.patch.object(self.w, '_save_state', side_effect=AssertionError('No GUI save')):
            self.assertTrue(self.controller.enqueue('1', {'year': '2026'}))
            self.wait(entered.is_set)
            self.assertTrue(self.w._state_publication)
            self.assertTrue(self.controller.enqueue('2', {'comments': 'Next track'}))
            self.assertTrue(self.controller.enqueue('1', {'year': '2027'}))
            self.assertEqual(self.controller.display_fields(self.w.lib.tracks_by_id['1'])['year'], '2027')
            self.assertEqual(read_state(repository.path), before)
            self.assertFalse(self.controller.pending)
            self.assertFalse(self.controller.can_quit_with_unadmitted_metadata())
            release.set()
            self.wait(lambda: not self.controller.admission_pending or bool(self.controller.admission_error))
        self.assertFalse(self.controller.admission_error)
        self.assertEqual(len(self.controller.pending), 3)
        self.assertEqual(self.controller.pending[2]['request']['fields'][0]['predecessor']['operation_id'],
            self.controller.pending[0]['request']['fields'][0]['operation_id'])
        self.assertEqual(read_state(repository.path)['settings'][KEY], self.controller.pending)
        self.assertTrue(threads)
        self.assertTrue(all(thread != threading.get_ident() for thread in threads))
        self.assertEqual(self.host.counter(), 40)

    def test_failed_local_admission_retains_exact_plan_feedback_and_retries_without_new_operations(self):
        repository = self.w._state_repository
        before = read_state(repository.path)
        with mock.patch.object(repository, 'commit_patch', side_effect=OSError('Generated disk refusal')):
            self.assertTrue(self.controller.enqueue('1', {'year': '2026'}))
            self.wait(lambda: bool(self.controller.admission_error))
        plan = deepcopy(self.admission.plan)
        self.assertEqual(read_state(repository.path), before)
        self.assertFalse(self.controller.pending)
        self.assertEqual(self.controller.display_fields(self.w.lib.tracks_by_id['1'])['year'], '2026')
        self.assertIsNone(self.admission.failure_retention_capture())
        self.assertFalse(self.controller.can_quit_with_unadmitted_metadata())
        self.assertFalse(self.controller.flush_admission())
        self.assertTrue(self.controller.retry())
        self.wait(lambda: not self.controller.admission_pending or bool(self.controller.admission_error))
        self.assertFalse(self.controller.admission_error)
        self.assertEqual(self.controller.pending, plan['after_queue'])
        self.assertEqual(read_state(repository.path)['settings'][KEY], plan['after_queue'])
        self.assertEqual(self.host.counter(), 40)

    def test_full_ram_queue_refuses_only_next_gesture_without_losing_accepted_values(self):
        self.tags.busy = True
        for index in range(256):
            self.assertTrue(self.controller.enqueue('1', {'year': str(2000 + index)}))
        identities = tuple(gesture.identity for gesture in self.admission.staged)
        self.assertFalse(self.controller.enqueue('2', {'rating': '5'}))
        self.assertEqual(tuple(gesture.identity for gesture in self.admission.staged), identities)
        self.assertEqual(self.controller.display_fields(self.w.lib.tracks_by_id['1'])['year'], '2255')
        self.assertEqual(self.controller.display_fields(self.w.lib.tracks_by_id['2']), {})
        self.tags.busy = False

    def test_source_and_restore_epoch_changes_retain_bound_ram_gesture_without_publication(self):
        self.tags.busy = True
        self.assertTrue(self.controller.enqueue('1', {'year': '2026'}))
        gesture = self.admission.staged[0]
        library = self.w.lib
        self.w.lib = replace(library, source=library.source.with_name('other.db'))
        self.tags.busy = False
        self.admission.pump()
        self.assertTrue(self.controller.admission_error)
        self.assertIs(self.admission.staged[0], gesture)
        self.assertFalse(self.controller.pending)
        self.assertFalse(self.controller.retry())
        self.w.lib = library
        repository = self.w._state_repository
        repository.generation += 1
        self.assertFalse(self.controller.retry())
        self.assertFalse(self.controller.flush_admission())

    def test_external_selected_raw_change_is_not_an_own_causal_ack(self):
        self.tags.busy = True
        opening = deepcopy(raw_track(self.w.lib.tracks_by_id['1']))
        self.assertTrue(self.controller.enqueue('1', {'year': '2026'}, observations=opening))
        self.w.lib.tracks_by_id['1'].source_metadata_raw['ReleaseYear'] = 2025
        self.tags.busy = False
        self.admission.pump()
        self.assertTrue(self.controller.admission_error)
        self.assertTrue(self.controller.admission_pending)
        self.assertFalse(self.controller.pending)
        self.assertEqual(self.host.counter(), 40)

    def test_permission_epoch_change_cannot_retarget_an_accepted_native_gesture(self):
        self.tags.busy = True
        self.assertTrue(self.controller.enqueue('1', {'year': '2026'}))
        self.tags.metadata_permission_epoch = object()
        self.tags.busy = False
        self.admission.pump()
        self.assertTrue(self.controller.admission_error)
        self.assertTrue(self.controller.admission_pending)
        self.assertFalse(self.controller.pending)
        self.assertFalse(self.controller.retry())
        self.assertEqual(self.host.counter(), 40)

    def test_registry_error_retains_feedback_until_explicit_retry_prepares_current_registry(self):
        self.w._metadata_registry_pending = mock.Mock(return_value=True)
        self.w._metadata_registry_error = 'Generated registry preparation refusal'
        self.w._retry_metadata_registry = mock.Mock()
        self.assertTrue(self.controller.enqueue('1', {'year': '2026'}))
        self.admission.pump()
        self.assertIn('registry preparation refusal', self.controller.admission_error)
        self.assertFalse(self.admission.timer.isActive())
        self.assertTrue(self.controller.retry())
        self.w._retry_metadata_registry.assert_called_once_with()
        self.w._metadata_registry_error = ''
        self.w._metadata_registry_pending.return_value = False
        self.wait(lambda: not self.controller.admission_pending or bool(self.controller.admission_error))
        self.assertFalse(self.controller.admission_error)

    def test_local_fields_and_blank_revert_use_same_background_durability_without_native_job(self):
        self.w.lib = replace(self.w.lib, source_kind='rekordbox-xml')
        self.tags.verified = False
        self.w.titles = {'1': 'Existing title'}
        self.w._save_state()
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        commit = self.w._state_repository.commit_patch
        def held(patch, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated local field hold timed out')
            return commit(patch, **kwargs)
        original_info = {}
        self.w.lib.info_overrides = original_info
        with mock.patch.object(self.w._state_repository, 'commit_patch', side_effect=held), \
                mock.patch.object(self.w, '_save_state', side_effect=AssertionError('No GUI local save')):
            self.assertTrue(self.admission.enqueue_local('1', {'title': '', 'artist': '  Local artist  '}, allow_revert=True))
            self.wait(entered.is_set)
            self.assertTrue(self.admission.enqueue_local('2', {'comments': '  Local comment\n', 'year': '2026'}))
            self.assertFalse(self.admission.enqueue_local('2', {'title': ''}))
            self.assertIs(self.w.lib.info_overrides, original_info)
            self.assertEqual(self.w.titles, {'1': 'Existing title'})
            self.assertFalse(self.controller.pending)
            release.set()
            self.wait(lambda: not self.controller.admission_pending or bool(self.controller.admission_error))
        self.assertFalse(self.controller.admission_error)
        self.assertNotIn('1', self.w.titles)
        self.assertEqual(self.w.overrides['1'], 'Local artist')
        self.assertEqual(self.w.lib.info_overrides['2'], {'comments': '  Local comment\n', 'year': '2026'})
        saved = read_state(self.w._state_repository.path)
        self.assertEqual(saved['settings']['track_info']['2'], self.w.lib.info_overrides['2'])
        self.assertFalse(saved['settings'].get(KEY))
        self.assertEqual(self.host.counter(), 40)

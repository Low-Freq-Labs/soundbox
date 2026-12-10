"""Real desktop edit admission survives held Delete checkpoints and retry.

The deletion/native-text adapters are deterministic owned fixtures, not SQL or
Trash implementations. Real source transaction/SQL recovery has separate tests;
these cases exercise actual RemovalController, PrepStateLane, MetadataController,
StateCommitter, private cache workers and durable local data together.
"""
from copy import deepcopy
from dataclasses import replace
import hashlib
from threading import Event
import time
import unittest
from unittest import mock

from PySide6.QtTest import QTest

from soundbox import analysis, imports, local_cues, local_grid
from soundbox import rekordbox_metadata_store as native_metadata
from soundbox.state_repository import read_state
from desktop.metadata_controller import KEY as METADATA, MetadataController
from desktop.removal import KEY as REMOVAL, DONE
from tests import test_graveyard_ui as fixture


class RemovalEditConcurrency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.GraveyardUI.setUpClass()

    def setUp(self):
        # This owned unregistered audio fixture has no persistent bookmark.
        # Keep unrelated startup location repair outside the editing scenario.
        self.enterContext(mock.patch('desktop.app.MainWindow._repair_import_locations'))
        self.ui = fixture.GraveyardUI()
        self.ui.setUp()
        self.addCleanup(self.ui.doCleanups)
        self.w = w = self.ui.w
        self.c = w.removal_controller
        self.ui.confirm.return_value = True
        self.source_calls = []
        raw_metadata = self.raw_metadata = {track.native_id: dict(title=track.name, artist=track.artist)
                                           for track in w.lib.tracks_by_id.values()}
        self.metadata_gate = None
        outer = self
        class TextStore:
            def capture_request(self, identity, uuid, path, field, value, *, operation_id):
                return native_metadata.request_for(w.lib.source_library_id, identity, uuid,
                    path, field, value, raw_metadata[identity][field], operation_id=operation_id)
            def apply(self, request):
                if outer.metadata_gate is not None:
                    outer.metadata_gate(request)
                outer.source_calls.append(deepcopy(request))
                raw_metadata[request['track_id']][request['field']] = request['value']
            def retry_request(self, request):
                return deepcopy(request)
        w.metadata_controller.stop()
        def metadata_readback(_source):
            tracks = {identity: replace(track, name=raw_metadata[track.native_id]['title'],
                       artist=raw_metadata[track.native_id]['artist']) if track.native_id in raw_metadata else track
                      for identity, track in w.lib.tracks_by_id.items()}
            return replace(w.lib, tracks_by_id=tracks)
        w.metadata_controller = MetadataController(w, store_factory=lambda _lib: TextStore(), loader=metadata_readback)
        self.enterContext(mock.patch('desktop.metadata_controller.assert_rekordbox_closed'))
        # Keep source planners queued: this regression proves durable local
        # intentions, never substitutes this adapter for native SQL evidence.
        w.metadata_controller.timer.blockSignals(True)
        w.prep_controller.timer.blockSignals(True)
        audio = self.audio = self.ui.root / 'other-local-prep.wav'
        audio.write_bytes(b'generated local prep identity; never played or decoded')
        self.prep_id = 'sb-other-prep'
        w.imported[self.prep_id] = dict(path=str(audio), time=1.0, size=audio.stat().st_size, name='Local prep')
        imports.inject(w.lib, w.imported, repair_missing=False)
        record = dict(engine=analysis.ENGINE, path=str(audio), epoch=analysis.identity(audio.stat()),
            size=audio.stat().st_size, sha256=hashlib.sha256(audio.read_bytes()).hexdigest(),
            duration=20, bpm=120, key='8A', first_cue=None,
            beats=[[(index % 4) + 1, index * 500, 120] for index in range(40)])
        analysis.validate_result(record)
        w.settings['analysis_results'] = {analysis.result_key(audio): record}
        w._build_artist_registry()
        w._apply_settings_to_lib()
        self.assertTrue(w._accept_source_curation(w.lib, verified=True, force_save=True))
        self.baseline = deepcopy(w.lib)
        self.removed = False
        self.c.collection_loader = lambda _source: replace(self.baseline,
            tracks_by_id={identity: replace(track, name=raw_metadata[track.native_id]['title'],
                          artist=raw_metadata[track.native_id]['artist'])
                          if track.native_id in raw_metadata else track
                          for identity, track in self.baseline.tracks_by_id.items()
                          if not self.removed or identity != 'chosen'})
        def apply(*_args):
            self.removed = True
            return {key: value for key, value in self.ui.store.apply.return_value.items() if key != 'library'}
        self.ui.store.apply.side_effect = apply
        pb = w.player_bar
        pb._track_id = self.prep_id; pb._src_path = str(audio)
        pb._pending_autoplay = False; pb._native_error = ''; pb._dur = 20000
        pb.cue_panel._loaded = True
        pb._analysis_parts = analysis.playback_data({}, record, audio)
        w.grid_controller.configure()

    def wait(self, predicate):
        self.ui.wait(predicate)

    def edit_other_tracks(self, *, later=False):
        w = self.w
        self.assertTrue(w.prep_controller.request_grid(self.prep_id, 'shift', -5 if later else 15))
        if not later:
            self.assertTrue(w.prep_controller.request_grid(self.prep_id, 'bpm', 12500))
        self.assertTrue(w.prep_controller.request_cue(self.prep_id,
            'memory' if later else 'hot', 0, 'add', 1234 if later else 777))
        self.assertTrue(w.metadata_controller.enqueue('untouched',
            {'title': 'Latest pending title' if later else 'Pending during Delete'}))
        view = w.prep_controller.grid_view(self.prep_id)
        self.assertEqual(view[0][0][1], 10 if later else 15)
        self.assertEqual(view[1], 125)
        self.assertEqual(w.metadata_controller.display_fields(w.lib.tracks_by_id['untouched'])['title'],
                         'Latest pending title' if later else 'Pending during Delete')
        self.assertEqual(self.source_calls, [])

    def settled_edits(self):
        w = self.w
        return (not w.prep_controller.admission_pending and not w.metadata_controller.admission_pending
                and not w._state_committer.pending)

    def check_durable_edits(self):
        w = self.w
        self.wait(self.settled_edits)
        self.assertFalse(w.prep_controller.admission_error)
        self.assertFalse(w.metadata_controller.admission_error)
        saved = read_state(w._state_repository.path)
        record = saved['settings']['analysis_results'][analysis.result_key(self.audio)]
        self.assertEqual(local_grid.effective_result(record)['beats'][0], [1, 10, 125])
        self.assertEqual(sorted((row['kind'], row['position_ms']) for row in local_cues.cues(record)),
                         [('hot', 777), ('memory', 1234)])
        self.assertEqual(saved['settings'][METADATA], w.metadata_controller.pending)
        self.assertTrue(w.metadata_controller.pending)
        self.assertEqual(w.metadata_controller.pending[-1]['value'], 'Latest pending title')
        self.assertEqual(self.source_calls, [])
        self.assertIn(self.prep_id, w.lib.tracks_by_id)
        self.assertNotIn(REMOVAL, saved['settings'])
        self.assertTrue(saved['settings'][DONE])

    def test_held_confirmation_and_ack_preserve_other_track_cue_grid_bpm_and_metadata(self):
        w = self.w; repository = w._state_repository
        confirm_entered, confirm_release, ack_entered, ack_release = Event(), Event(), Event(), Event()
        self.addCleanup(confirm_release.set); self.addCleanup(ack_release.set)
        original = repository.commit_patch
        def held(patch, **options):
            replacements, removals = patch.edits()
            if ('settings', REMOVAL) in replacements:
                confirm_entered.set()
                if not confirm_release.wait(8):raise RuntimeError('Generated confirmation hold expired')
            if ('settings', REMOVAL) in removals:
                ack_entered.set()
                if not ack_release.wait(8):raise RuntimeError('Generated ACK hold expired')
            return original(patch, **options)
        with mock.patch.object(repository, 'commit_patch', side_effect=held), \
                mock.patch.object(w, '_save_state', side_effect=AssertionError('No synchronous save during approved Delete')), \
                mock.patch.object(w, '_save_verified_state', side_effect=AssertionError('No joined verified save during approved Delete')):
            self.c.request(); self.wait(confirm_entered.is_set)
            self.ui.store.apply.assert_not_called()
            self.edit_other_tracks()
            self.assertTrue(w.tag_controller.source_ack_pending)
            confirm_release.set(); self.wait(ack_entered.is_set)
            self.edit_other_tracks(later=True)
            self.assertIn(REMOVAL, read_state(repository.path)['settings'])
            ack_release.set()
            self.wait(lambda: self.c._prepared_turn is None and not w._removal_checkpoint.pending)
            self.check_durable_edits()
        self.ui.store.prepare.assert_called_once(); self.ui.store.apply.assert_called_once()
        self.assertFalse(w.tag_controller.source_ack_pending)

    def test_failed_final_ack_keeps_same_delete_and_other_track_edits_for_exact_retry(self):
        w = self.w; repository = w._state_repository
        ack_entered, release = Event(), Event(); self.addCleanup(release.set)
        original = repository.commit_patch; refused = []
        def fail_once(patch, **options):
            _replacements, removals = patch.edits()
            if ('settings', REMOVAL) in removals and not refused:
                refused.append(True); ack_entered.set()
                if not release.wait(8):raise RuntimeError('Generated failed ACK hold expired')
                raise OSError('Generated final ACK disk refusal')
            return original(patch, **options)
        with mock.patch.object(repository, 'commit_patch', side_effect=fail_once), \
                mock.patch.object(w, '_save_state', side_effect=AssertionError('No synchronous save during approved Delete')), \
                mock.patch.object(w, '_save_verified_state', side_effect=AssertionError('No joined verified save during approved Delete')):
            self.c.request(); self.wait(ack_entered.is_set)
            self.edit_other_tracks(); self.edit_other_tracks(later=True)
            release.set(); self.wait(lambda: bool(self.c.admission_error))
            operation = deepcopy(w.settings[REMOVAL])
            self.assertTrue(w.tag_controller.source_ack_pending)
            self.assertIn('chosen', self.c.pending_delete_ids)
            self.ui.store.apply.assert_called_once()
            prep_commands = tuple(w.prep_controller.state_lane.queue)
            metadata_gestures = tuple(w.metadata_controller.admission.staged)
            self.c.retry_admission()
            # Retry starts while other-track edits are still pending. Observe
            # each captured command's actual admission retirement separately
            # from the final Delete ACK, retaining five seconds per phase.
            for command in prep_commands:
                self.wait(lambda command=command: not any(
                    current is command for current in w.prep_controller.state_lane.queue))
            for gesture in metadata_gestures:
                self.wait(lambda gesture=gesture: not any(
                    current is gesture for current in w.metadata_controller.admission.staged))
            self.wait(lambda: not w.prep_controller.admission_pending)
            self.wait(lambda: not w.metadata_controller.admission.pending)
            self.wait(lambda: REMOVAL not in w.settings)
            self.wait(lambda: self.c._prepared_turn is None and not w._removal_checkpoint.pending)
            self.check_durable_edits()
            receipt = next(row for row in read_state(repository.path)['settings'][DONE].values()
                           if row.get('local_id') == 'chosen')
            self.assertEqual(receipt['plan_sha256'], operation['sha256'])
        self.ui.store.prepare.assert_called_once(); self.ui.store.apply.assert_called_once()

    def test_previously_accepted_selected_metadata_finishes_before_delete_preparation(self):
        w = self.w; repository = w._state_repository
        local_entered, local_release = Event(), Event()
        native_entered, native_release = Event(), Event()
        self.addCleanup(local_release.set); self.addCleanup(native_release.set)
        original = repository.commit_patch; held_local = []
        def held_metadata(patch, **options):
            replacements, _removals = patch.edits()
            queue = replacements.get(('settings', METADATA), [])
            if not held_local and any(row.get('local_id') == 'chosen' for row in queue):
                held_local.append(True); local_entered.set()
                if not local_release.wait(8):raise RuntimeError('Generated older metadata admission hold expired')
            return original(patch, **options)
        def held_source(request):
            if request['track_id'] == '1':
                native_entered.set()
                if not native_release.wait(8):raise RuntimeError('Generated older metadata source hold expired')
        self.metadata_gate = held_source
        old_operations = []
        def prepare_after_selected_ack(*_args, **_kwargs):
            canonical = read_state(repository.path)['settings'].get(METADATA, [])
            self.assertFalse(any(row['local_id'] == 'chosen' for row in canonical))
            applied = [row['operation_id'] for row in self.source_calls if row['track_id'] == '1']
            self.assertEqual(applied, old_operations)
            self.assertEqual(self.raw_metadata['1']['title'], 'Older selected title')
            return self.ui.prepared
        self.ui.store.prepare.side_effect = prepare_after_selected_ack
        w.metadata_controller.timer.blockSignals(False)
        with mock.patch.object(repository, 'commit_patch', side_effect=held_metadata), \
                mock.patch.object(w, '_save_state', side_effect=AssertionError('No synchronous save during queued-edit Delete')), \
                mock.patch.object(w, '_save_verified_state', side_effect=AssertionError('No joined save during queued-edit Delete')):
            self.assertTrue(w.metadata_controller.enqueue('chosen', {'title': 'Older selected title'}))
            self.wait(local_entered.is_set)
            old_operations[:] = [row['id'] for row in w.metadata_controller.admission.plan['after_queue']
                                  if row['local_id'] == 'chosen']
            self.assertTrue(old_operations)
            self.c.request()
            self.assertIn('chosen', self.c.pending_delete_ids)
            from desktop.settings_page import _GRAVE_ROLE
            selected_row = next(w._grave.topLevelItem(index) for index in range(w._grave.topLevelItemCount())
                                if w._grave.topLevelItem(index).data(0, _GRAVE_ROLE)[1] == 'chosen')
            self.assertTrue(selected_row.isHidden())
            self.assertFalse(w.metadata_controller.enqueue('chosen', {'title': 'Unapproved later edit'}))
            self.assertEqual(w.metadata_controller.display_fields(w.lib.tracks_by_id['chosen'])['title'],
                             'Older selected title')
            self.ui.store.prepare.assert_not_called(); self.ui.store.apply.assert_not_called()
            self.assertIsNone(self.c._prepared_turn)
            self.edit_other_tracks()
            local_release.set()
            # Each durable phase has the fixture's unchanged five-second
            # bound. Source apply follows the canonical captured request, not
            # just RAM admission of the earlier metadata intention.
            self.wait(lambda: not w.metadata_controller.admission.pending)
            self.wait(lambda: any(row['local_id'] == 'chosen' and row['request'] is not None
                                  for row in w.metadata_controller.pending))
            self.wait(native_entered.is_set)
            self.assertTrue(any(row['local_id'] == 'chosen' for row in w.metadata_controller.pending))
            self.ui.store.prepare.assert_not_called(); self.ui.store.apply.assert_not_called()
            self.assertIsNone(self.c._prepared_turn)
            self.edit_other_tracks(later=True)
            native_release.set()
            self.wait(lambda: not w.tag_controller.busy)
            self.wait(lambda: not w.prep_controller.admission_pending)
            self.wait(lambda: not w.metadata_controller.admission.pending)
            self.wait(lambda: not any(row['local_id'] == 'chosen'
                                     for row in w.metadata_controller.pending))
            self.wait(lambda: self.ui.store.prepare.call_count == 1)
            self.wait(lambda: self.ui.store.apply.call_count == 1)
            self.wait(lambda: REMOVAL not in w.settings)
            self.wait(lambda: self.c._prepared_turn is None and not w._removal_checkpoint.pending)
            # Native text may continue after Delete releases its source turn.
            # Its pending intention or its exact applied value must survive.
            self.wait(self.settled_edits)
            saved = read_state(repository.path)
            self.assertFalse(any(row['local_id'] == 'chosen' for row in saved['settings'].get(METADATA, [])))
            self.assertFalse(any(gesture.binding[0] == 'chosen' for gesture in w.metadata_controller.admission.staged))
            shown = w.metadata_controller.display_fields(w.lib.tracks_by_id['untouched']).get(
                'title', w.lib.tracks_by_id['untouched'].name)
            self.assertEqual(shown, 'Latest pending title')
            record = saved['settings']['analysis_results'][analysis.result_key(self.audio)]
            self.assertEqual(local_grid.effective_result(record)['beats'][0], [1, 10, 125])
            self.assertEqual(sorted((row['kind'], row['position_ms']) for row in local_cues.cues(record)),
                             [('hot', 777), ('memory', 1234)])
            self.assertNotIn(REMOVAL, saved['settings'])
            receipt = next(row for row in saved['settings'][DONE].values() if row.get('local_id') == 'chosen')
            self.assertEqual(receipt['plan_sha256'], self.ui.sha)
        self.ui.confirm.assert_called_once()
        self.ui.store.prepare.assert_called_once(); self.ui.store.apply.assert_called_once()

    def test_selected_metadata_wait_is_bounded_and_lane_release_wakes_promptly(self):
        w = self.w
        self.assertTrue(w.metadata_controller.enqueue('chosen', {'title': 'Accepted before Delete'}))
        self.wait(lambda: not w.metadata_controller.admission.pending)
        self.assertTrue(any(row['local_id'] == 'chosen' for row in w.metadata_controller.pending))
        # Keep the real accepted source intention pending without owning a
        # worker: its scheduler is already blocked by this fixture.
        self.assertFalse(w.tag_controller.busy)
        calls = []
        original = self.c._prepare_review
        def observe(job):
            calls.append(time.monotonic())
            return original(job)
        with mock.patch.object(self.c, '_prepare_review', side_effect=observe):
            self.c.request()
            self.wait(lambda: bool(calls))
            before = len(calls)
            QTest.qWait(100)
            self.assertLessEqual(len(calls) - before, 1,
                'A selected predecessor must not cause a zero-delay review loop')
            self.assertGreater(self.c.timer.remainingTime(), 0)
            # Lane notifications supersede the bounded contention poll. The
            # next attempt still checks the actual selected metadata queue.
            w.tag_controller.idle.emit()
            self.assertEqual(self.c.timer.remainingTime(), 0)
            self.wait(lambda: len(calls) > before)
            self.assertTrue(any(row['local_id'] == 'chosen' for row in w.metadata_controller.pending))
        self.ui.store.prepare.assert_not_called()
        self.ui.store.apply.assert_not_called()

    def test_known_canonical_writer_during_confirmation_amend_retries_before_exactly_one_delete(self):
        from desktop.removal_checkpoint import prepare_cache_patch
        from soundbox.state_io import StateChangedError
        w = self.w
        repository = w._state_repository
        entered, release, obsolete, saved_other = Event(), Event(), Event(), Event()
        self.addCleanup(release.set)
        original = repository.amend_patch
        held = []
        def hold_confirmation_amend(patch, replacements):
            changes, _removals = patch.edits()
            if ('settings', REMOVAL) in changes and not held:
                held.append(patch)
                entered.set()
                if not release.wait(8):
                    raise RuntimeError('Generated confirmation amendment hold expired')
                try:
                    return original(patch, replacements)
                except StateChangedError:
                    obsolete.set()
                    raise
            return original(patch, replacements)
        def cold_cache(*args, **options):
            # Exercise the supported cold disposable-cache path, retaining its
            # actual worker/IPC preparation and original canonical patch proof.
            return prepare_cache_patch(*args, **{**options, 'retain': False})
        other_failed = mock.Mock()
        with mock.patch.object(repository, 'amend_patch', side_effect=hold_confirmation_amend), \
                mock.patch('desktop.removal_checkpoint.prepare_cache_patch', side_effect=cold_cache), \
                mock.patch.object(w, '_save_state', side_effect=AssertionError('No synchronous Delete save')), \
                mock.patch.object(w, '_save_verified_state', side_effect=AssertionError('No joined Delete save')):
            self.c.request()
            self.wait(entered.is_set)
            self.ui.store.prepare.assert_called_once()
            self.ui.store.apply.assert_not_called()
            revision = repository.capture_save_revision()
            self.wait(lambda: not w._state_committer._active and not w._state_publication)
            self.assertTrue(w._state_committer.submit(
                {('settings', 'concurrent_checkpoint_witness'): 'durable unrelated value'}, (),
                saved_other.set, other_failed))
            self.wait(saved_other.is_set)
            other_failed.assert_not_called()
            self.assertNotEqual(repository.capture_save_revision(), revision)
            release.set()
            self.wait(lambda: self.ui.store.apply.call_count == 1 and self.c._prepared_turn is None
                      and not w._removal_checkpoint.pending)
        self.assertTrue(obsolete.is_set(), 'Known canonical writer did not exercise stale amendment refusal')
        self.assertEqual(len(held), 1)
        self.ui.confirm.assert_called_once()
        self.ui.store.prepare.assert_called_once()
        self.ui.store.apply.assert_called_once()
        self.assertFalse(self.c.admission_error)
        self.assertFalse(w.tag_controller.source_ack_pending)
        saved = read_state(repository.path)
        self.assertEqual(saved['settings']['concurrent_checkpoint_witness'], 'durable unrelated value')
        self.assertNotIn(REMOVAL, saved['settings'])
        receipt = next(row for row in saved['settings'][DONE].values() if row.get('local_id') == 'chosen')
        self.assertEqual(receipt['plan_sha256'], self.ui.sha)

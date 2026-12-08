"""Pending metadata preserves authored duplicate occurrences on the real window."""
from copy import deepcopy
from dataclasses import replace
import threading
import unittest

from PySide6.QtCore import QItemSelectionModel

from desktop.metadata_controller import MetadataController
from soundbox import metadata_cleanup_policy
from soundbox.library import Playlist
from tests import test_cue_gesture_hotpath as fixture


class MetadataOccurrenceAdmission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.CueGestureHotpath.setUpClass()

    def setUp(self):
        self.case = fixture.CueGestureHotpath()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_held_writer_pending_cells_preserve_each_membership_seat_cursor_and_art(self):
        from unittest import mock

        w = self.case.window
        original = w.lib.tracks_by_id['A']
        track = replace(original, source_uuid='00000000-0000-4000-8000-000000000001')
        playlist = Playlist('Repeated', [], ['A', 'A'], '100')
        w.lib.tracks_by_id['A'] = track
        w.lib.playlists = [playlist]
        w.lib.source_playlist_catalog = dict(nodes=[dict(ID='100',
            UUID='00000000-0000-4000-8000-000000000100', Attribute=0)], members=[
                dict(ID=str(201 + index), UUID=f'00000000-0000-4000-8000-{201 + index:012d}',
                     PlaylistID='100', ContentID='1', TrackNo=index + 1, rb_local_deleted=0)
                for index in range(2)])
        w.settings = metadata_cleanup_policy.with_choice(w.settings, w.lib, 'original')
        w.lib.metadata_cleanup_enabled = False
        w.tag_controller.lib = w.lib
        w.tag_controller.verified = True
        w.metadata_controller.stop()
        def no_native_source(_library):
            raise AssertionError('Pending occurrence feedback dispatched native SQL')
        controller = MetadataController(w, store_factory=no_native_source)
        w.metadata_controller = controller
        controller.timer.blockSignals(True)  # Only the actual canonical admission is released here.
        self.addCleanup(controller.stop)
        w._state_repository.save(dict(settings=w.settings, title_overrides=w.titles,
            artist_overrides=w.overrides, artist_aliases=w.aliases))
        w._metadata_registry_prepared_roots = w._metadata_registry_roots()
        rows = w._native_membership_rows(playlist, [w._row_for(track), w._row_for(track)],
                                         presentation=w.lib)
        for index, row in enumerate(rows):
            row['_native_occurrence'] = ('authored-occurrence', index)
            row['art'] = ('avatar', 'cover')[index]
        w._view_key = ('rb', 'Repeated')
        w.stack.setCurrentIndex(0)
        w.model.set_rows(rows)
        selection = w.table.selectionModel()
        for index in range(2):
            selection.select(w.model.index(index, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        w.table.setCurrentIndex(w.model.index(1, 0))
        seat = w._browser_seat()
        identities = [w._native_row_identity(row) for row in w.model._all_rows]
        memberships = [deepcopy(row['_native_membership']) for row in w.model._all_rows]
        art = [row['art'] for row in w.model._all_rows]
        order = w._browser_playback_order()
        navigation = w._navigation()
        navigation.committed = order.cursor(0)
        navigation.requested = order.cursor(1)
        committed, requested = navigation.committed, navigation.requested

        def unchanged_occurrences(title):
            self.assertEqual([row['title'] for row in w.model._all_rows], [title, title])
            self.assertEqual([w._native_row_identity(row) for row in w.model._all_rows], identities)
            self.assertEqual([row['_native_membership'] for row in w.model._all_rows], memberships)
            self.assertEqual([row['art'] for row in w.model._all_rows], art)
            self.assertEqual(w._browser_seat(), seat)
            self.assertIs(navigation.committed, committed)
            self.assertIs(navigation.requested, requested)
            self.assertTrue(committed.order.valid(w.lib, committed.index))
            self.assertTrue(requested.order.valid(w.lib, requested.index))
            self.assertEqual([entry.token for entry in w._browser_playback_order().entries],
                             [entry.token for entry in order.entries])

        entered, release = threading.Event(), threading.Event()
        original_commit = w._state_repository.commit_patch
        def held(patch):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated duplicate-occurrence storage hold timed out')
            return original_commit(patch)
        with mock.patch.object(w._state_repository, 'commit_patch', side_effect=held):
            try:
                self.assertTrue(controller.enqueue('A', {'title': 'First pending name'}))
                unchanged_occurrences('First pending name')
                self.case.wait(entered.is_set)
                self.assertTrue(controller.enqueue('A', {'title': 'Latest pending name'}))
                self.assertFalse(release.is_set(), 'A metadata gesture waited for the canonical writer')
                unchanged_occurrences('Latest pending name')
            finally:
                release.set()
                self.case.wait(lambda: not controller.admission.active)
        self.case.wait(lambda: not controller.admission_pending or bool(controller.admission_error))
        self.assertFalse(controller.admission_error)


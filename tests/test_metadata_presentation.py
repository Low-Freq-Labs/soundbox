"""Prepared curation presentation stays off input and rejects stale owners."""
from copy import deepcopy
from dataclasses import replace
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtTest import QTest

from desktop.app import MainWindow
from desktop.metadata_presentation import prepare_registry
from soundbox import engine, metadata, metadata_cleanup_policy
from tests import test_cue_gesture_hotpath as fixture


class MetadataPresentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.CueGestureHotpath.setUpClass()

    def setUp(self):
        self.case = fixture.CueGestureHotpath()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def expected_registry(self, window):
        host = SimpleNamespace(lib=deepcopy(window.lib), settings=deepcopy(window.settings),
                               titles=dict(window.titles), overrides=dict(window.overrides),
                               aliases=dict(window.aliases))
        MainWindow._build_artist_registry(host, invalidate_rows=False)
        return host.lib.artist_registry

    def test_admitted_curation_prepares_global_registry_without_waiting_on_input(self):
        w = self.case.window
        previous = w.lib.artist_registry
        w.overrides = {'A': 'A Prepared Manual Artist'}
        expected = self.expected_registry(w)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def held(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Prepared registry fixture timed out')
            return prepare_registry(*args, **kwargs)
        with mock.patch('desktop.app.prepare_metadata_registry', side_effect=held):
            try:
                self.assertTrue(w._metadata_registry_pending())
                self.case.wait(entered.is_set)
                self.assertIs(w.lib.artist_registry, previous)
                self.assertTrue(w._metadata_registry_pending())
                self.assertEqual(w._metadata_registry_tasks.pending, 1)
            finally:
                release.set()
            self.case.wait(lambda: not w._metadata_registry_tasks.pending)
        self.assertFalse(w._metadata_registry_pending())
        self.assertTrue(metadata.registry_context_equal(w.lib.artist_registry, expected))

    def test_source_replacement_rejects_held_registry_and_prepares_current_source(self):
        w = self.case.window
        w.overrides = {'A': 'Original Source Manual Artist'}
        original = w.lib
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        calls = []
        def held(library, *args, **kwargs):
            calls.append(library)
            if library is original:
                entered.set()
                if not release.wait(5):
                    raise RuntimeError('Old source registry fixture timed out')
            return prepare_registry(library, *args, **kwargs)
        with mock.patch('desktop.app.prepare_metadata_registry', side_effect=held):
            try:
                self.assertTrue(w._metadata_registry_pending())
                self.case.wait(entered.is_set)
                w.lib = replace(original, source='/synthetic/replacement.db', artist_registry=None)
                w.overrides = {'A': 'Replacement Source Manual Artist'}
                expected = self.expected_registry(w)
            finally:
                release.set()
            self.case.wait(lambda: not w._metadata_registry_tasks.pending
                           and not w._metadata_registry_pending())
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[0], original)
        self.assertIs(calls[1], w.lib)
        self.assertTrue(metadata.registry_context_equal(w.lib.artist_registry, expected))

    def test_inline_artwork_retry_waits_for_latest_durable_name_and_prepared_registry(self):
        w = self.case.window
        w.lib = replace(w.lib, source_kind='rekordbox-xml', source_library_id='')
        w.settings['auto_artwork'] = True
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = w._state_repository.commit_patch
        def held(patch):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Metadata artwork fixture writer timed out')
            return original(patch)
        with mock.patch.object(w._state_repository, 'commit_patch', side_effect=held), \
                mock.patch.object(w.art_cache, 'status_kind', return_value='avatar'), \
                mock.patch.object(w, '_art_fetch_one') as fetch:
            try:
                self.assertTrue(w._on_cell_edited('artist', 'A', 'First Manual Artist'))
                self.case.wait(entered.is_set)
                self.assertTrue(w._on_cell_edited('artist', 'A', 'Final Manual Artist'))
                # Dispatch the deferred Artists refresh while the actual shared
                # canonical lock is held; pending feedback must remain usable.
                QTest.qWait(40)
                self.assertFalse(w.metadata_controller.admission_error)
                self.assertFalse(release.is_set())
                self.assertEqual(w.metadata_controller.display_fields(w.lib.tracks_by_id['A'])['artist'],
                                 'Final Manual Artist')
                fetch.assert_not_called()
            finally:
                release.set()
            try:
                self.case.wait(lambda: not w.metadata_controller.admission_pending
                               and not w._metadata_registry_pending()
                               and not w._metadata_registry_tasks.pending)
            except AssertionError as error:
                raise AssertionError(dict(admission_error=w.metadata_controller.admission_error,
                    staged=len(w.metadata_controller.admission.staged),
                    registry_error=getattr(w, '_metadata_registry_error', ''),
                    registry_workers=w._metadata_registry_tasks.pending,
                    publication=w._state_publication, source_busy=w.tag_controller.busy,
                    commit_owned=w.tag_controller.state_commit_owned)) from error
            fetch.assert_called_once_with('A')
        self.assertEqual(w.overrides['A'], 'Final Manual Artist')
        self.assertFalse(w._metadata_artwork_owners)

    def test_scalar_artists_update_without_search_keeps_visibility_and_refreshes_navigation(self):
        w = self.case.window
        w._prepare_artists()
        self.assertFalse(w._search_terms())
        before = {key: w._artists_browser._tracks[key] for key in w._artists_rows}
        w.settings['track_info'] = {'A': {'comments': 'Fresh scalar cell'}}
        w._invalidate_rows(('A',))
        with mock.patch.object(w, '_filter_artists') as filtered, \
                mock.patch.object(w, '_update_player_navigation') as navigation, \
                mock.patch.object(w.art_cache, 'status_kinds',
                                  side_effect=AssertionError('Scalar artist refresh queried locked artwork')):
            w._prepare_artists()
            filtered.assert_not_called()
            navigation.assert_called_once_with()
        self.assertEqual(w._artists_rows['A']['comments'], 'Fresh scalar cell')
        self.assertEqual(before, w._artists_browser._tracks)
        self.assertTrue(all(not item.isHidden() for item in before.values()))

    def test_global_lookup_change_prepares_every_affected_row_on_worker_and_keeps_unaffected_cache(self):
        w = self.case.window
        original = w.lib.tracks_by_id['A']
        tracks = {'A': original,
                  'B': replace(original, track_id='B', name='Toma - DEXTER', artist='',
                               source_native_id='2', source_uuid='uuid-B'),
                  'C': replace(original, track_id='C', name='Unrelated', artist='Other Artist',
                               source_native_id='3', source_uuid='uuid-C')}
        w.lib = replace(w.lib, tracks_by_id=tracks, artist_registry=None)
        w.settings = metadata_cleanup_policy.with_choice(w.settings, w.lib, 'clean')
        w._apply_loaded_library()
        for track in tracks.values():
            w._row_for(track)
        before = {identity: dict(row) for identity, row in w._row_cache.items()}
        unaffected = w._row_cache['C']
        w.overrides = {'A': 'DEXTER'}
        registry = self.expected_registry(w)
        expected = {identity: engine.track_row(track, w.overrides, w.titles, registry=registry,
                    junk=w._title_junk(), cleanup=True, library=w.lib)
                    for identity, track in tracks.items()}
        self.assertNotEqual(before['B']['artist'], expected['B']['artist'])
        self.assertEqual(expected['B']['artist'], 'DEXTER')
        main = threading.get_ident()
        calls = []
        derive = engine.track_row
        def worker_row(*args, **kwargs):
            self.assertNotEqual(threading.get_ident(), main, 'Global row derivation returned to the GUI')
            calls.append(args[0].track_id)
            return derive(*args, **kwargs)
        with mock.patch('desktop.metadata_presentation.engine.track_row', side_effect=worker_row), \
                mock.patch.object(w, '_reload_current_view') as reload_view:
            self.assertTrue(w._metadata_registry_pending())
            self.case.wait(lambda: not w._metadata_registry_tasks.pending and not w._metadata_registry_pending())
            reload_view.assert_not_called()
        self.assertEqual(set(calls), set(tracks))
        self.assertEqual(w._row_cache, expected)
        self.assertIs(w._row_cache['C'], unaffected)
        self.assertEqual(w._artists_rows['B']['artist'], 'DEXTER')
        self.assertEqual({row['id']: row['artist'] for row in w.model._all_rows},
                         {identity: row['artist'] for identity, row in expected.items()})

    def test_inplace_display_and_title_changes_reject_already_prepared_old_worker_rows(self):
        w = self.case.window
        w.overrides = {'A': 'DEXTER'}
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        calls = []
        def held(*args, **kwargs):
            result = prepare_registry(*args, **kwargs)
            calls.append(result)
            if len(calls) == 1:
                entered.set()
                if not release.wait(5):
                    raise RuntimeError('Generated prepared-row guard timed out')
            return result
        painted = []
        publish = w._metadata_admission_changed
        def observe(identities):
            painted.append(w._row_cache.get('A', {}).get('title'))
            return publish(identities)
        with mock.patch('desktop.app.prepare_metadata_registry', side_effect=held), \
                mock.patch.object(w, '_metadata_admission_changed', side_effect=observe):
            try:
                self.assertTrue(w._metadata_registry_pending())
                self.case.wait(entered.is_set)
                w.lib.tracks_by_id['A'].name = 'Fresh native name'
                w.titles = {'A': 'Latest accepted title'}
                w._invalidate_rows(('A',))
            finally:
                release.set()
            self.case.wait(lambda: not w._metadata_registry_tasks.pending and not w._metadata_registry_pending())
        self.assertEqual(len(calls), 2)
        self.assertTrue(painted)
        self.assertEqual(set(painted), {'Latest accepted title'})
        self.assertEqual(w._row_cache['A']['title'], 'Latest accepted title')

    def test_failed_preparation_does_not_spin_and_explicit_retry_rebuilds(self):
        w = self.case.window
        w.overrides = {'A': 'Prepared After Retry'}
        with mock.patch('desktop.app.prepare_metadata_registry', side_effect=OSError('Generated preparation fault')) as build:
            self.assertTrue(w._metadata_registry_pending())
            self.case.wait(lambda: not w._metadata_registry_tasks.pending)
            self.assertTrue(w._metadata_registry_pending())
            self.assertTrue(w._metadata_registry_pending())
            self.assertEqual(build.call_count, 1)
            self.assertIn('Generated preparation fault', w._metadata_registry_error)
        w._retry_metadata_registry()
        self.case.wait(lambda: not w._metadata_registry_tasks.pending)
        self.assertFalse(w._metadata_registry_pending())
        self.assertFalse(w._metadata_registry_error)

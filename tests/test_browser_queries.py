"""Owned query results preserve the newest browser/source and request owners."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame

from desktop.app import MainWindow
from desktop.artists_browser import ArtistsBrowser
from desktop.browser_queries import BrowserQueries
from desktop.model import TrackModel
from desktop.trees import ArtistsTree, TrackTable
from soundbox.browser_views import BrowserViews
from soundbox.library import Library, Playlist, Track
from soundbox.state_repository import StateRepository


class _Service:
    """A held worker service: no process, AppData, discovery or source access."""
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.hold = None
        self.failure = None
        self.calls = []
        self.generation = None

    def replace(self, generation, rows, views, columns):
        self.generation = generation
        self.rows = deepcopy(rows)
        self.views = deepcopy(views)
        self.columns = columns

    def query(self, generation, text, sorting):
        self.calls.append((generation, text, sorting))
        if text == self.hold:
            self.entered.set()
            if not self.release.wait(4):
                raise RuntimeError('Disposable held query fixture timed out')
        if self.failure is not None:
            raise self.failure
        if generation != self.generation:
            raise AssertionError('The controller queried an unindexed generation')
        accepted = {'alpha': {'A', 'B'}, 'gamma': {'C'}, 'absent': set(), '': {'A', 'B', 'C'}}[text]
        matches = [index for index, row in enumerate(self.rows) if row['id'] in accepted]
        matching = set(matches)
        selected = {key: [offset for offset, index in enumerate(order) if index in matching]
                    for key, order in self.views.items()}
        if sorting is not None:
            column, descending = sorting
            for key, offsets in selected.items():
                offsets.sort(key=lambda offset: self.rows[self.views[key][offset]][self.columns[column]],
                             reverse=descending)
        return matches, selected


class _Window(QFrame):
    _browser_seat = MainWindow._browser_seat
    _restore_browser_seat = MainWindow._restore_browser_seat
    _native_row_identity = staticmethod(MainWindow._native_row_identity)

    def __init__(self, root):
        super().__init__()
        self._data_file = root / 'library.json'
        self._state_repository = StateRepository(self._data_file)
        self._shutting_down = self._state_maintenance = False
        self._selection_revision = 0
        self._view_key = 'sb:Collection'
        self.table = TrackTable(self)
        self.model = TrackModel()
        self.model.setParent(self)
        self.table.setModel(self.model)
        self.artists_view = ArtistsTree(self)
        self._artists_browser = ArtistsBrowser(self.artists_view)
        self._flash_status = mock.Mock()
        self._update_player_navigation = mock.Mock()
        self.lib = Library({identity: Track(identity, title, 'Artist', 'file:///never-open/'+identity+'.wav')
            for identity, title in (('A', 'Alpha'), ('B', 'Alpha beta'), ('C', 'Gamma'))},
            [Playlist('Set', [], ['A', 'B', 'A'], 'p')], '/synthetic/source.xml',
            source_kind='rekordbox-xml')
        self.rows = {identity: track.to_row() for identity, track in self.lib.tracks_by_id.items()}
        self._artists_browser.replace(list(self.rows.values()))
        self._browser_views = self.views()
        self._browser_views_owner = self.lib
        self.model.set_projection(self._browser_views.collection)

    def views(self):
        return BrowserViews(self.lib, 1, self.rows, ['A', 'B', 'C'], {'Local': ['C', 'A']},
                            sort_keys={identity: (0, row['title']) for identity, row in self.rows.items()})


class BrowserQueryOwners(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.area = tempfile.TemporaryDirectory()
        self.addCleanup(self.area.cleanup)
        self.window = _Window(Path(self.area.name))
        self.service = _Service()
        with mock.patch('desktop.browser_queries.BrowserQueryProcess', return_value=self.service):
            self.controller = BrowserQueries(self.window)
        self.addCleanup(self.close)
        self.window.model.query_request = self.controller.request
        self.controller.configure(self.window._browser_views)
        self.until(lambda: self.controller.indexed == self.controller.generation and not self.controller.active)

    def close(self):
        self.service.release.set()
        self.controller.close()
        self.window.deleteLater()
        self.app.processEvents()

    def until(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(1)
        self.assertTrue(predicate(), 'Owned browser query did not reach its expected boundary')

    def held(self, text='alpha', sorting=None):
        self.service.hold = text
        self.window.model._filter = text
        self.window.model._sort = sorting
        self.assertTrue(self.controller.request(text, sorting))
        self.until(self.service.entered.is_set)

    def finish(self):
        self.service.release.set()
        self.until(lambda: not self.controller.pending and not self.controller.owner.pending)

    def visible_artists(self):
        return {identity for identity in self.window.rows
                if not self.window._artists_browser._tracks[identity].isHidden()}

    def test_newer_selection_survives_held_search_result(self):
        w = self.window
        w.table.setCurrentIndex(w.model.index(0, 0))
        self.held()
        w.table.setCurrentIndex(w.model.index(1, 1))
        self.finish()
        self.assertEqual([row['id'] for row in w.model._rows], ['A', 'B'])
        self.assertEqual(w.model._rows[w.table.currentIndex().row()]['id'], 'B')
        self.assertEqual(w.table.currentIndex().column(), 1)
        self.assertEqual(self.visible_artists(), {'A', 'B'})

    def test_latest_query_replaces_held_old_query_without_old_publication(self):
        self.held()
        w = self.window
        w.model._filter = 'gamma'
        self.assertTrue(self.controller.request('gamma', None))
        self.finish()
        self.assertEqual([row['id'] for row in w.model._rows], ['C'])
        self.assertEqual(self.visible_artists(), {'C'})
        self.assertEqual([call[1] for call in self.service.calls], ['alpha', 'gamma'])

    def test_clearing_search_before_old_result_keeps_all_artists_visible(self):
        self.held()
        self.window.model.set_filter('')
        self.window._artists_browser.filter([])
        self.finish()
        self.assertEqual([row['id'] for row in self.window.model._rows], ['A', 'B', 'C'])
        self.assertEqual(self.visible_artists(), {'A', 'B', 'C'})

    def test_source_replacement_discards_held_result_before_paint_or_navigation(self):
        self.held()
        w = self.window
        before = w.model._rows
        w.lib = replace(w.lib, source='/synthetic/replacement.xml')
        self.service.release.set()
        self.until(lambda: not self.controller.active and not self.controller.owner.pending)
        self.assertIs(w.model._rows, before)
        self.assertEqual(self.visible_artists(), {'A', 'B', 'C'})
        w._update_player_navigation.assert_not_called()

    def test_restore_epoch_and_shutdown_reject_held_results(self):
        for boundary in ('restore', 'shutdown'):
            with self.subTest(boundary=boundary):
                if boundary == 'shutdown':
                    self.controller.configure(self.window._browser_views)
                    self.until(lambda: self.controller.indexed == self.controller.generation)
                    self.service.entered.clear()
                    self.service.release.clear()
                self.held()
                before = self.window.model._rows
                if boundary == 'restore':
                    self.window._state_repository.area.generation += 1
                else:
                    self.window._shutting_down = True
                self.service.release.set()
                self.until(lambda: not self.controller.active and not self.controller.owner.pending)
                self.assertIs(self.window.model._rows, before)
                self.assertEqual(self.visible_artists(), {'A', 'B', 'C'})
                self.window._update_player_navigation.assert_not_called()

    def test_duplicate_projection_gets_complete_ordered_query_cache(self):
        self.held(sorting=('title', True))
        self.finish()
        projection = self.window._browser_views.playlist('Set', 'p')
        self.assertEqual([row['id'] for row in projection.filtered['alpha', ('title', True)]], ['B', 'A', 'A'])
        self.assertEqual([row['id'] for row in projection.rows], ['A', 'B', 'A'])

    def test_small_playlist_uses_configured_library_query_owner(self):
        # The configured owner represents a large library even when this view
        # has few rows. Its result also supplies the complete Artists search.
        w = self.window
        w.model.set_projection(w._browser_views.custom['Local'])
        self.service.hold = 'alpha'
        w.model.set_filter('alpha')
        self.assertTrue(w.model.query_pending)
        self.until(self.service.entered.is_set)
        self.finish()
        self.assertEqual([row['id'] for row in w.model._rows], ['A'])
        self.assertEqual(self.visible_artists(), {'A', 'B'})

    def test_closed_owner_joins_held_work_and_refuses_new_requests(self):
        self.held()
        before = self.window.model._rows
        self.service.release.set()
        self.controller.close()
        self.assertFalse(self.controller.owner.pending)
        self.assertFalse(self.controller.request('gamma', None))
        self.assertIs(self.window.model._rows, before)
        self.assertEqual(self.visible_artists(), {'A', 'B', 'C'})

    def test_query_failure_is_attention_and_next_request_reindexes_before_retry(self):
        self.service.failure = OSError('Generated query failure')
        self.assertTrue(self.controller.request('alpha', None))
        self.until(lambda: self.controller.error is not None)
        self.assertFalse(self.window.model.query_pending)
        self.assertEqual([row['id'] for row in self.window.model._rows], ['A', 'B', 'C'])
        self.window._flash_status.assert_called_once()
        before = self.controller.generation
        self.service.failure = None
        self.window.model._filter = 'gamma'
        self.assertTrue(self.controller.request('gamma', None))
        self.until(lambda: not self.controller.pending and not self.controller.owner.pending)
        self.assertGreater(self.controller.generation, before)
        self.assertEqual([row['id'] for row in self.window.model._rows], ['C'])


if __name__ == '__main__':
    unittest.main()

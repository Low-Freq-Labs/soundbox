"""A new query view publishes only complete results, retaining the prior frame."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import Qt

from desktop.app import MainWindow
from soundbox.browser_views import ViewProjection
from tests import test_browser_queries as fixtures


class PendingBrowserPublication(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.BrowserQueryOwners.setUpClass()

    def setUp(self):
        case = fixtures.BrowserQueryOwners()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case
        self.window, self.service, self.controller = case.window, case.service, case.controller
        self.window.lib.playlists[0].keys = ['A', 'C', 'B', 'A']
        self.window._browser_views = self.window.views()
        self.window._browser_views_owner = self.window.lib
        self.controller.configure(self.window._browser_views)
        self.views = self.window._browser_views
        self.model = self.window.model
        self.model.set_projection(self.views.custom['Local'], view_key='sb:Local')
        case.until(lambda: self.controller.indexed == self.controller.generation and not self.controller.active)

    def ids(self):
        return [row['id'] for row in self.model._rows]

    def hold(self, text='alpha'):
        self.service.hold = text
        self.model.set_filter(text)
        self.case.until(self.service.entered.is_set)

    def test_uncached_playlist_query_keeps_prior_complete_rows_projection_and_positions(self):
        self.hold()
        previous = self.model._rows
        projection = self.model._projection
        positions = self.model.prepared_positions()
        self.model.set_projection(self.views.native['p'])
        self.assertTrue(self.model.query_pending)
        self.assertIs(self.model._rows, previous)
        self.assertIs(self.model._projection, projection)
        self.assertIs(self.model._all_rows, projection.rows)
        self.assertIs(self.model.prepared_positions(), positions)
        self.assertEqual(self.ids(), ['C', 'A'])
        self.case.finish()
        self.assertIs(self.model._projection, self.views.native['p'])
        self.assertEqual(self.ids(), ['A', 'B', 'A'])
        self.assertFalse(self.model.query_pending)

    def test_latest_browse_target_wins_while_older_complete_frame_stays_visible(self):
        self.hold()
        prior = self.model._rows
        seen = []
        self.model.modelReset.connect(lambda: seen.append(self.ids()))
        for projection in (self.views.native['p'], self.views.custom['Local'], self.views.collection):
            self.model.set_projection(projection)
            self.assertIs(self.model._rows, prior)
            self.assertEqual(self.ids(), ['C', 'A'])
        self.case.finish()
        self.assertIs(self.model._projection, self.views.collection)
        self.assertEqual(self.ids(), ['A', 'B'])
        self.assertTrue(all(ids in (['C', 'A'], ['A', 'B']) for ids in seen))

    def test_clearing_filter_commits_latest_complete_authored_order_without_old_query_flash(self):
        self.hold()
        self.model.set_projection(self.views.native['p'])
        self.model.set_filter('')
        self.assertIs(self.model._projection, self.views.native['p'])
        self.assertIs(self.model._rows, self.views.native['p'].rows)
        self.assertEqual(self.ids(), ['A', 'C', 'B', 'A'])
        self.case.finish()
        self.assertEqual(self.ids(), ['A', 'C', 'B', 'A'])
        self.assertIs(self.model._projection, self.views.native['p'])

    def test_source_replacement_cannot_publish_old_pending_projection_or_query(self):
        self.hold()
        self.model.set_projection(self.views.native['p'])
        previous = self.model._rows
        self.window.lib = replace(self.window.lib, source='/synthetic/replacement.xml')
        fresh = self.window.views()
        self.window._browser_views = fresh
        self.window._browser_views_owner = self.window.lib
        self.controller.configure(fresh)
        self.model.set_projection(fresh.collection)
        self.assertIs(self.model._rows, previous)
        self.case.finish()
        self.assertIs(self.model._projection, fresh.collection)
        self.assertEqual(self.ids(), ['A', 'B'])
        self.assertEqual(self.controller.scope, self.controller._scope())

    def test_uncached_sorted_visit_preserves_complete_frame_then_authored_reset_wins(self):
        self.service.hold = ''
        self.model.sort(0, Qt.DescendingOrder)
        self.case.until(self.service.entered.is_set)
        previous = self.model._rows
        self.model.set_projection(self.views.native['p'])
        self.assertIs(self.model._rows, previous)
        self.assertEqual(self.ids(), ['C', 'A'])
        self.model.set_projection(self.views.native['p'], reset_sort=True)
        self.assertIs(self.model._projection, self.views.native['p'])
        self.assertEqual(self.ids(), ['A', 'C', 'B', 'A'])
        self.case.finish()
        self.assertIsNone(self.model._sort)
        self.assertEqual(self.ids(), ['A', 'C', 'B', 'A'])

    def test_pending_view_keeps_visible_playback_supply_identity_until_complete_publication(self):
        self.hold()
        self.window._view_key = 'rb:Set'
        self.model.set_projection(self.views.native['p'], view_key='rb:Set')
        host = SimpleNamespace(lib=self.window.lib, model=self.model,
            _view_key='rb:Set', _browser_views=self.views, _browser_views_owner=self.window.lib,
            _cache_gen=self.views.generation, artists_view=object(),
            stack=SimpleNamespace(currentWidget=lambda: None, currentIndex=lambda: 0),
            _native_row_identity=MainWindow._native_row_identity)
        self.assertEqual(self.model.view_key, 'sb:Local')
        captured = MainWindow._browser_playback_rows(host)
        self.assertEqual(captured.view, ('table', 'sb:Local'))
        self.assertIs(captured.rows, self.model._rows)
        self.case.finish()
        self.assertEqual(self.model.view_key, 'rb:Set')
        captured = MainWindow._browser_playback_rows(host)
        self.assertEqual(captured.view, ('table', 'rb:Set'))
        self.assertEqual([row['id'] for row in captured.rows], ['A', 'B', 'A'])

    def prepare_view_memory(self):
        window = self.window
        window._view_key = 'sb:Local'
        window._view_memory = {'rb:Set': ('B', 0), 'sb:Collection': ('B', 0)}
        window._restore_view = MainWindow._restore_view.__get__(window)
        window.table.selectionModel().currentChanged.connect(
            lambda index, previous: MainWindow._remember_current(window, index, previous))
        window.table.setCurrentIndex(self.model.index(0, 0))
        self.hold()
        self.model.set_projection(self.views.native['p'], view_key='rb:Set')
        window._restore_view('rb:Set')
        self.assertEqual(self.ids(), ['C', 'A'])
        return window

    def selected(self):
        index = self.window.table.currentIndex()
        return self.model._rows[index.row()]['id'] if index.isValid() else None

    def test_saved_target_seat_restores_after_complete_query_without_touching_old_frame(self):
        window = self.prepare_view_memory()
        self.assertEqual(self.selected(), 'C')
        self.assertEqual(window._pending_view_restore[0], 'rb:Set')
        self.case.finish()
        self.assertEqual(self.ids(), ['A', 'B', 'A'])
        self.assertEqual(self.selected(), 'B')
        self.assertNotIn('_pending_view_restore', vars(window))

    def test_newer_user_selection_wins_over_saved_pending_target_seat(self):
        window = self.prepare_view_memory()
        window.table.setCurrentIndex(self.model.index(1, 1))
        self.assertEqual(self.selected(), 'A')
        self.case.finish()
        self.assertEqual(self.selected(), 'A')
        self.assertEqual(window.table.currentIndex().column(), 1)
        self.assertNotIn('_pending_view_restore', vars(window))

    def test_latest_browse_restore_scope_wins_over_older_pending_saved_seat(self):
        window = self.prepare_view_memory()
        window._view_memory['sb:Collection'] = ('A', 0)
        self.model.set_projection(self.views.collection, view_key='sb:Collection')
        window._restore_view('sb:Collection')
        self.assertEqual(window._pending_view_restore[0], 'sb:Collection')
        self.case.finish()
        self.assertEqual(self.model.view_key, 'sb:Collection')
        self.assertEqual(self.selected(), 'A')

    def test_pending_switch_stashes_the_visible_view_seat_without_overwriting_desired_memory(self):
        window = self.prepare_view_memory()
        before = window._view_memory['rb:Set']
        MainWindow._stash_view(window)
        self.assertEqual(window._view_memory['rb:Set'], before)
        self.assertEqual(window._view_memory['sb:Local'][0], 'C')
        self.case.finish()

    def test_selected_stamp_uses_visible_supply_and_bounded_reads_for_10000_occurrences(self):
        class CountedRows:
            def __init__(self, values):
                self.values, self.reads, self.forbid_walk = values, 0, False
            def __len__(self):
                return len(self.values)
            def __getitem__(self, index):
                self.reads += 1
                return self.values[index]
            def __iter__(self):
                if self.forbid_walk:
                    raise AssertionError('Selection stamp walked the complete supplying inventory')
                return iter(self.values)
        projection = ViewProjection([self.window.rows['A']]*10_000)
        projection.complete = True
        rows = CountedRows(projection.rows)
        projection.rows = rows
        self.model.set_projection(projection, view_key='sb:Long')
        window = self.window
        window._cache_gen = self.views.generation
        window._view_key = 'rb:Pending'
        window.stack = SimpleNamespace(currentWidget=lambda: None, currentIndex=lambda: 0)
        window.search = SimpleNamespace(text=lambda: 'alpha')
        window._browser_playback_rows = MainWindow._browser_playback_rows.__get__(window)
        window.table.setCurrentIndex(self.model.index(9999, 1))
        rows.reads, rows.forbid_walk = 0, True
        stamp = MainWindow._playback_selection_stamp(window)
        self.assertEqual(stamp[1], ('table', 'sb:Long'))
        self.assertEqual(stamp[3], ('track', 'A', 9999))
        self.assertLess(rows.reads, 20)

    def test_removal_menu_cannot_mutate_either_playlist_during_pending_browse(self):
        from PySide6.QtWidgets import QMenu
        window = self.window
        self.hold()
        self.model.set_projection(self.views.native['p'], view_key='rb:Set')
        window._view_key = 'sb:Other'
        window.custom = {'Local': ['C', 'A'], 'Other': ['A', 'B']}
        window._track_menu_action = MainWindow._track_menu_action.__get__(window)
        window._playlist_menu_action = MainWindow._playlist_menu_action.__get__(window)
        window._remove_from_custom = mock.Mock()
        window._delete_tracks = mock.Mock()
        menu = QMenu(window)
        MainWindow._add_track_removal_actions(window, menu, ['A'])
        self.assertEqual(menu.actions()[0].text(), 'Remove from Playlist')
        self.assertFalse(menu.actions()[0].isEnabled())
        menu.actions()[0].trigger()
        window._remove_from_custom.assert_not_called()
        window._delete_tracks.assert_not_called()
        self.case.finish()


if __name__ == '__main__':
    unittest.main()

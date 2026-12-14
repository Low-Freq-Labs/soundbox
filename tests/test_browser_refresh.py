"""Joined native refreshes preserve current complete rows, custody and drafts."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import threading
import time
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame, QLineEdit, QStackedWidget

from desktop.app import MainWindow
from desktop.browser_refresh import BrowserRefresh
from desktop.browser_queries import BrowserQueries
from desktop.trees import CellEditDelegate, TrackTable
from desktop.model import TrackModel
from soundbox.browser_views import prepare_views
from soundbox.library import Track
from tests import test_browser_preparation as fixtures
from tests import test_prepared_native_publication as native_fixtures


class _QueryService:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.hold = True

    def replace(self, generation, rows, views, columns):
        self.generation = generation
        self.rows, self.views, self.columns = deepcopy(rows), deepcopy(views), columns

    def patch(self, _before, generation, changes):
        for index, cells in changes.items():
            self.rows[index] = dict(cells)
        self.generation = generation

    def query(self, generation, text, sorting):
        if generation != self.generation:
            raise AssertionError('Queried an unindexed display generation')
        matches = [index for index, row in enumerate(self.rows) if text in row['title'].lower()]
        matching = set(matches)
        selected = {key: [offset for offset, index in enumerate(order) if index in matching]
                    for key, order in self.views.items()}
        if self.hold:
            self.hold = False
            self.entered.set()
            if not self.release.wait(10):
                raise RuntimeError('Disposable query hold timed out')
        return matches, selected


class _Window(QFrame):
    _prepare_browser_views = MainWindow._prepare_browser_views
    _publish_browser_views = MainWindow._publish_browser_views
    _activate_prepared_view = MainWindow._activate_prepared_view
    _reload_current_view = MainWindow._reload_current_view
    _browser_seat = MainWindow._browser_seat
    _restore_browser_seat = MainWindow._restore_browser_seat
    _native_row_identity = staticmethod(MainWindow._native_row_identity)
    _visible_collection_tracks = MainWindow._visible_collection_tracks

    def __init__(self):
        super().__init__()
        self._state_repository = SimpleNamespace(generation=1, area=SimpleNamespace(generation=1))
        self._data_file = Path('/synthetic/no-io/library.json')
        self._prep_source_session = object()
        self._shutting_down = self._state_maintenance = False
        self._cache_gen = self._browser_structure_revision = 1
        self._selection_revision = 0
        self.lib, rows, _keys = fixtures.source(10_000)
        self._artists_rows = rows
        self._artists_browser = mock.Mock()
        self._browser_refresh = None
        self.art_cache = object()
        self._playback_preparation = mock.Mock()
        self._browser_queries = mock.Mock()
        self._browser_queries.request.return_value = True
        self.custom = {'All Local': list(rows) + ['0']}
        self.hidden = set()
        self.removals = self.playlist_additions = {}
        self.settings = {}
        self._landed_cache = {str(track.path): 0 for track in self.lib.tracks_by_id.values()}
        self._native_occurrence_aliases = {}
        self._flash_status = mock.Mock()
        self._update_player_navigation = mock.Mock()
        self._activate_browser_columns = mock.Mock()
        self._view_key = 'sb:Collection'
        self._active_native_playlist_id = 'p'
        self.stack = QStackedWidget(self)
        self.stack.addWidget(QFrame())
        self.body_stack = QStackedWidget(self)
        self.body_stack.addWidget(QFrame())
        self.table = TrackTable(self)
        self.table.setGeometry(0, 0, 900, 500)
        self.model = TrackModel()
        self.model.setParent(self)
        self.table.setModel(self.model)
        self.table.setItemDelegate(CellEditDelegate(self.table))
        baseline = prepare_views(self.lib, 1, rows, list(self.lib.tracks_by_id.values()), self.custom,
            landed_cache=self._landed_cache, capture_signature=True,
            occurrence_aliases=self._native_occurrence_aliases)
        self._publish_browser_views(baseline.views, baseline.inputs, baseline.collection_sort_keys)
        self.model.set_projection(baseline.views.collection)
        self._browser_refresh = BrowserRefresh(self)

    def _prep_source_occurrence(self):
        return self._prep_source_session

    def _native_presentation(self):
        return self.lib

    def _render_current_view(self):
        if self._view_key.startswith('rb:'):
            self._activate_prepared_view(self._view_key, path=self._view_key[3:])
        else:
            self._activate_prepared_view('sb:Collection')


class BrowserRefreshPublication(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = _Window()
        self.release = threading.Event()
        self.entered = threading.Event()
        self.addCleanup(self.close)
        self.original_prepare = prepare_views
        self.calls = []

        def held(*args, **kwargs):
            self.calls.append(threading.get_ident())
            self.entered.set()
            if not self.release.wait(10):
                raise RuntimeError('Disposable held browser refresh timed out')
            return self.original_prepare(*args, **kwargs)
        self.enterContext(mock.patch('soundbox.browser_views.prepare_views', side_effect=held))

    def close(self):
        self.release.set()
        self.window._browser_refresh.close()
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def until(self, predicate):
        deadline = time.monotonic() + 15
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(1)
        self.assertTrue(predicate(), 'Browser refresh did not reach its joined boundary')

    def start(self, *, raw_change=False):
        w = self.window
        old = w._browser_views
        w.lib = deepcopy(w.lib)
        if raw_change:
            w.lib.source_playlist_catalog['members'][0]['UUID'] = 'new-physical-UUID'
        w._cache_gen += 1
        w._artists_rows = {identity: {**row, 'comments': 'Fresh complete snapshot'}
                          for identity, row in w._artists_rows.items()}
        w._browser_refresh_compatible = True
        try:
            w._prepare_browser_views(list(w.lib.tracks_by_id.values()))
        finally:
            w._browser_refresh_compatible = False
        self.until(self.entered.is_set)
        return old

    def finish(self):
        self.release.set()
        self.until(lambda: not self.window._browser_refresh.pending)
        self.until(lambda: not self.window._browser_refresh.preparation.retirement.pending)
        self.assertIsNone(self.window._browser_refresh.preparation.error)

    def test_held_same_source_snapshot_reuses_exact_occurrences_only_after_join(self):
        w = self.window
        original = self.start()
        identities = tuple(map(id, original.native['p'].rows))
        self.assertIs(w._browser_views, original)
        self.assertEqual(original.rows_by_id['0']['comments'], 'old')
        w.table.setCurrentIndex(w.model.index(original.collection.positions['1'], 1))
        changed = mock.Mock()
        w.model.dataChanged.connect(changed)
        self.finish()
        self.assertIs(w._browser_views, original)
        self.assertEqual(tuple(map(id, original.native['p'].rows)), identities)
        self.assertEqual(original.rows_by_id['0']['comments'], 'Fresh complete snapshot')
        self.assertIs(original.library, w.lib)
        self.assertEqual(w.model._rows[w.table.currentIndex().row()]['id'], '1')
        self.assertEqual(w.table.currentIndex().column(), 1)
        self.assertTrue(all(value != threading.get_ident() for value in self.calls))
        w._browser_queries.configure.assert_called_with(original)
        changed.assert_called()

    def test_changed_raw_native_catalog_does_not_reuse_old_physical_occurrence(self):
        w = self.window
        original = self.start(raw_change=True)
        old = original.native['p'].rows[0]
        self.assertNotEqual(old['_native_membership']['UUID'], 'new-physical-UUID')
        self.finish()
        self.assertIsNot(w._browser_views, original)
        self.assertIsNot(w._browser_views.native['p'].rows[0], old)
        self.assertEqual(w._browser_views.native['p'].rows[0]['_native_membership']['UUID'], 'new-physical-UUID')
        self.assertNotEqual(old['_native_membership']['UUID'], 'new-physical-UUID')

    def test_scalar_edit_during_held_raw_catalog_refresh_keeps_complete_refresh_debt(self):
        w = self.window
        self.start(raw_change=True)
        w._cache_gen += 1
        w._artists_rows['1'] = {**w._artists_rows['1'], 'comments': 'Latest scalar edit'}
        w._prepare_browser_views(list(w.lib.tracks_by_id.values()), updates={'1': w._artists_rows['1']})
        self.finish()
        self.assertEqual(w._browser_views.native['p'].rows[0]['_native_membership']['UUID'], 'new-physical-UUID')
        self.assertEqual(w._browser_views.rows_by_id['1']['comments'], 'Latest scalar edit')
        self.assertFalse(w._browser_refresh.owes())

    def test_hidden_untracked_custom_only_dirty_rows_refresh_without_enrolling_artists(self):
        w = self.window
        extra = Track('extra', 'Original custom title', 'Custom artist',
                      'file:///never-open/custom-only.wav', bpm='', key='')
        w.lib.tracks_by_id['extra'] = extra
        w.lib.hide_untracked = True
        self.assertTrue(extra.is_untracked())
        self.assertNotIn(extra, w._visible_collection_tracks())
        w.custom['All Local'].extend(['extra', 'extra'])
        w._row_cache = {}
        w.overrides = {};w.titles = {}
        w._analysis_result = lambda _track: None
        w._title_junk = lambda: None
        w._waveform_bpm = lambda _track: None
        w._row_for = MainWindow._row_for.__get__(w)
        w._rows_for = MainWindow._rows_for.__get__(w)
        w._annotate_art = MainWindow._annotate_art.__get__(w)
        w.art_cache = SimpleNamespace(status_kinds=lambda identities: {identity: 'cover' for identity in identities})
        rows = {**w._artists_rows, 'extra': w._row_for(extra)}
        baseline = self.original_prepare(w.lib, w._cache_gen, rows, w._visible_collection_tracks(), w.custom,
            landed_cache=w._landed_cache)
        w._publish_browser_views(baseline.views, baseline.inputs, baseline.collection_sort_keys)
        retained = w._browser_views
        extra_rows = [row for row in retained.custom['All Local'].rows if row['id'] == 'extra']
        self.assertEqual(len(extra_rows), 2)
        self.assertIs(extra_rows[0], extra_rows[1])
        artists = w._artists_rows
        w._artists_library = w.lib
        w._artists_dirty_ids = set()
        w._schedule_artists_refresh = MainWindow._schedule_artists_refresh.__get__(w)
        w._warm_timer = mock.Mock()
        w.sb_tree = mock.Mock();w.sb_tree.topLevelItemCount.return_value = 0
        w._artists_browser.children = {}
        extra.name = 'Updated custom title'
        w.settings['track_info'] = {'extra': {'comments': 'Updated custom note', 'rating': '4'}}
        MainWindow._invalidate_rows(w, ('extra',))
        self.assertIsNone(w._browser_views)
        with mock.patch('soundbox.browser_views.prepare_views', side_effect=AssertionError('unnecessary organization rebuild')):
            MainWindow._prepare_artists(w)
        self.assertIs(w._browser_views, retained)
        self.assertEqual(extra_rows[0]['title'], 'Updated custom title')
        self.assertEqual(extra_rows[1]['comments'], 'Updated custom note')
        self.assertEqual(extra_rows[0]['rating'], '4')
        self.assertEqual(extra_rows[0]['art'], 'cover')
        self.assertNotIn('extra', w._artists_rows)
        self.assertEqual(w._artists_rows, artists)
        self.assertNotIn('extra', retained.collection.positions)
        w._browser_queries.update_rows.assert_called_with(retained, {'extra': dict(extra_rows[0])})

    def test_source_departure_and_restore_refuse_held_result(self):
        for changed in ('source', 'restore'):
            with self.subTest(changed=changed):
                self.release.clear()
                self.entered.clear()
                original = self.start()
                if changed == 'source':
                    self.window.lib = deepcopy(self.window.lib)
                    self.window.lib.source = '/replacement/source.db'
                else:
                    self.window._state_repository.generation += 1
                    self.window._state_repository.area.generation += 1
                self.finish()
                self.assertIs(self.window._browser_views, original)
                self.assertEqual(original.rows_by_id['0']['comments'], 'old')

    def test_same_library_object_source_departure_reentry_refuses_old_session(self):
        w = self.window
        original = self.start()
        same_library = w.lib
        w.lib = deepcopy(same_library)
        w.lib.source = '/other/source.db'
        w._prep_source_session = object()
        w.lib = same_library
        w._prep_source_session = object()
        self.finish()
        self.assertIs(w._browser_views, original)
        self.assertEqual(original.rows_by_id['0']['comments'], 'old')

    def test_pending_collection_visit_reuses_complete_projection_without_preparation(self):
        w = self.window
        original = self.start()
        w.model.set_projection(original.custom['All Local'])
        count = len(self.calls)
        MainWindow._show_collection(w)
        self.assertIs(w.model._rows, original.collection.rows)
        self.assertTrue(w.model._projection.complete)
        self.assertEqual(len(self.calls), count)
        self.finish()

    def test_held_refresh_preserves_actual_modified_editor_and_latest_selection(self):
        w = self.window
        w.resize(900, 500)
        w.show()
        original = self.start()
        index = w.model.index(original.collection.positions['1'], 0)
        w.table.setCurrentIndex(index)
        w.table.edit(index)
        self.until(lambda: len(w.table.findChildren(QLineEdit)) == 1)
        editor = w.table.findChildren(QLineEdit)[0]
        editor.selectAll()
        QTest.keyClicks(editor, 'Unsaved typed draft')
        editor.setSelection(3, 6)
        position = (editor.cursorPosition(), editor.selectionStart(), editor.selectionLength())
        commits = mock.Mock()
        w.model.cell_edited.connect(commits)
        self.finish()
        editors = w.table.findChildren(QLineEdit)
        self.assertEqual(len(editors), 1)
        self.assertEqual(editors[0].text(), 'Unsaved typed draft')
        self.assertTrue(editors[0].isModified())
        self.assertEqual((editors[0].cursorPosition(), editors[0].selectionStart(), editors[0].selectionLength()), position)
        self.assertEqual(w.model._rows[w.table.currentIndex().row()]['id'], '1')
        commits.assert_not_called()

    def test_close_drains_accepted_builder_and_retirement_without_publication(self):
        original = self.start()
        QTimer.singleShot(5, self.release.set)
        self.window._browser_refresh.close()
        self.assertFalse(self.window._browser_refresh.pending)
        self.assertFalse(self.window._browser_refresh.preparation.retirement.pending)
        self.assertIs(self.window._browser_views, original)
        self.assertEqual(original.rows_by_id['0']['comments'], 'old')

    def test_maintenance_suspend_joins_then_resumes_complete_refresh_debt(self):
        w = self.window
        original = self.start(raw_change=True)
        w._state_maintenance = True
        QTimer.singleShot(5, self.release.set)
        w._browser_refresh.suspend()
        self.assertFalse(w._browser_refresh.pending)
        self.assertIs(w._browser_views, original)
        self.assertNotEqual(original.native['p'].rows[0]['_native_membership']['UUID'], 'new-physical-UUID')
        self.assertTrue(w._browser_refresh.owes())
        w._stop_pulse = mock.Mock()
        w._maintenance_resume_art = False
        w._maintenance_resume_waveforms = False
        w._maintenance_resume_locations = False
        MainWindow._end_state_maintenance(w)
        self.until(lambda: len(self.calls) >= 2)
        self.finish()
        self.assertEqual(w._browser_views.native['p'].rows[0]['_native_membership']['UUID'], 'new-physical-UUID')

    def test_old_held_query_cannot_replace_refreshed_complete_results(self):
        w = self.window
        service = _QueryService()
        with mock.patch('desktop.browser_queries.BrowserQueryProcess', return_value=service):
            queries = BrowserQueries(w)
        self.addCleanup(queries.close)
        self.addCleanup(service.release.set)
        w._browser_queries = queries
        w._browser_views.patch_rows({'0': {**w._artists_rows['0'], 'title': 'Needle old'}})
        w.model.query_request = queries.request
        queries.configure(w._browser_views)
        self.until(lambda: queries.indexed == queries.generation and not queries.active)
        w.model.set_filter('needle')
        self.until(service.entered.is_set)
        w._artists_rows['1'] = {**w._artists_rows['1'], 'title': 'Needle latest'}
        self.start()
        self.finish()
        service.release.set()
        self.until(lambda: not queries.pending and not queries.owner.pending)
        self.assertIsNone(queries.error)
        self.assertEqual([row['id'] for row in w.model._rows], ['1'])
        self.assertEqual(w.model._rows[0]['title'], 'Needle latest')


class NativeRefreshLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        native_fixtures.PreparedPublication.setUpClass()

    def setUp(self):
        fixture = native_fixtures.PreparedPublication()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.window = fixture.window

    def test_prepared_native_compatible_flag_is_cleared_after_artist_preparation_error(self):
        w = self.window
        w.lib = deepcopy(w.lib)
        flags = []

        def prepare(**_kwargs):
            flags.append(w._browser_refresh_compatible)
            raise RuntimeError('Disposable Artists preparation failure')

        with mock.patch.object(w, '_prepare_artists', side_effect=prepare):
            with self.assertRaisesRegex(RuntimeError, 'Disposable Artists'):
                w._apply_loaded_library(already_projected=True, prepared_native_ids=('1',))
        self.assertEqual(flags, [True])
        self.assertFalse(w._browser_refresh_compatible)

    def test_actual_shutdown_closes_refresh_after_admission_and_before_queries(self):
        w = self.window
        order = []
        refresh = mock.Mock()
        query = mock.Mock()
        refresh.close.side_effect = lambda: order.append(('refresh', w._shutting_down))
        query.close.side_effect = lambda: order.append(('queries', w._shutting_down))
        w._browser_refresh = refresh
        w._browser_queries = query
        w.shutdown()
        self.assertEqual(order, [('refresh', True), ('queries', True)])

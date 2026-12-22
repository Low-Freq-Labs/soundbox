"""Clearing a search retains the selected occurrence's visible row."""
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractItemView, QFrame

from desktop.app import MainWindow
from desktop.browser_queries import BrowserQueries
from desktop.model import COLUMNS, TrackModel
from desktop.trees import TrackTable
from soundbox.browser_views import ViewProjection
from soundbox.library import Library, Track
from soundbox.state_repository import StateRepository


class _Window(QFrame):
    _browser_seat = MainWindow._browser_seat
    _restore_browser_seat = MainWindow._restore_browser_seat
    _on_search = MainWindow._on_search
    _reseat_selection = MainWindow._reseat_selection
    _native_row_identity = staticmethod(MainWindow._native_row_identity)


class _QueryService:
    def __init__(self):
        self.hold_clear = False
        self.entered = threading.Event()
        self.release = threading.Event()

    def replace(self, generation, rows, views, columns):
        self.rows, self.views, self.columns = rows, views, columns

    def query(self, generation, text, sorting):
        if self.hold_clear and not text:
            self.entered.set()
            if not self.release.wait(5):
                raise RuntimeError('Held clear fixture timed out')
        matches = [i for i, row in enumerate(self.rows) if text in row['title'].lower()]
        accepted = set(matches)
        selected = {key: [i for i, entry in enumerate(order) if entry in accepted]
                    for key, order in self.views.items()}
        if sorting is not None:
            column, descending = sorting
            for key, offsets in selected.items():
                offsets.sort(key=lambda at: self.rows[self.views[key][at]][self.columns[column]],
                             reverse=descending)
        return matches, selected


class SearchClearPosition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.area = tempfile.TemporaryDirectory()
        self.addCleanup(self.area.cleanup)
        w = self.window = _Window()
        self.addCleanup(self.close)
        w.resize(900, 360)
        w.table = TrackTable(w)
        w.table.resize(880, 340)
        w.table.setVerticalScrollMode(QAbstractItemView.ScrollPerItem)
        w.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        w.model = TrackModel()
        w.table.setModel(w.model)
        w._selection_revision = 0
        w._view_key = 'sb:Collection'
        w._browser_queries = None
        w._filter_artists = mock.Mock()
        w._filter_graveyard = mock.Mock()
        w._update_player_navigation = mock.Mock()
        w._artists_browser = mock.Mock()
        w._shutting_down = w._state_maintenance = False
        w._flash_status = mock.Mock()
        w._data_file = Path(self.area.name) / 'library.json'
        w._state_repository = StateRepository(w._data_file)
        tracks = [Track(str(i), f'{i:03d} ' + ('needle' if i in (50, 70, 90) else 'ordinary'),
                        'Generated', f'file:///never-open/{i}.wav') for i in range(160)]
        w.lib = Library({t.track_id: t for t in tracks}, [], 'synthetic')
        self.rows = [t.to_row() for t in tracks]
        w.model.set_rows(self.rows)
        self.render()

    def render(self):
        self.window.table.render(QPixmap(self.window.table.size()))
        self.app.processEvents()

    def close(self):
        controller = self.window._browser_queries
        if controller is not None:
            self.service.release.set()
            controller.close()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def until(self, condition):
        end = time.monotonic() + 5
        while not condition() and time.monotonic() < end:
            QTest.qWait(2)
        self.assertTrue(condition())

    def asynchronous(self):
        from types import SimpleNamespace
        w = self.window
        projection = ViewProjection(self.rows)
        w._browser_views = SimpleNamespace(collection=projection, custom={}, native={},
                                          rows_by_id={r['id']: r for r in self.rows})
        w._browser_views_owner = w.lib
        w.model.set_projection(projection)
        self.service = _QueryService()
        with mock.patch('desktop.browser_queries.BrowserQueryProcess', return_value=self.service):
            w._browser_queries = BrowserQueries(w)
        w.model.query_request = w._browser_queries.request
        w._browser_queries.configure(w._browser_views)
        self.until(lambda: not w._browser_queries.pending and not w._browser_queries.owner.pending)

    def settle(self):
        controller = self.window._browser_queries
        if controller is not None:
            self.until(lambda: not controller.pending and not controller.owner.pending)
        self.render()

    def select_result(self, row=2):
        w = self.window
        w._on_search('needle')
        self.settle()
        w.table.setCurrentIndex(w.model.index(row, 1))
        self.render()
        return (w._native_row_identity(w.model._rows[row]),
                w.table.visualRect(w.table.currentIndex()).top())

    def assert_retained(self, identity, y):
        w = self.window
        index = w.table.currentIndex()
        self.assertTrue(index.isValid())
        self.assertEqual(w._native_row_identity(w.model._rows[index.row()]), identity)
        self.assertEqual(index.column(), 1)
        self.assertEqual(w.table.visualRect(index).top(), y)
        self.assertEqual([i.row() for i in w.table.selectionModel().selectedRows()], [index.row()])

    def test_clear_preserves_selected_screen_row_and_playlist_neighbors(self):
        identity, y = self.select_result()
        self.window._on_search('')
        self.settle()
        self.assert_retained(identity, y)
        row = self.window.table.currentIndex().row()
        self.assertEqual([r['id'] for r in self.window.model._rows[row-2:row+3]],
                         ['88', '89', '90', '91', '92'])

    def test_clear_preserves_screen_pixel_and_column_sort_order(self):
        w = self.window
        w.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        w.model.sort(next(i for i, c in enumerate(COLUMNS) if c[0] == 'title'), Qt.DescendingOrder)
        identity, y = self.select_result(1)
        w._on_search('')
        self.settle()
        self.assert_retained(identity, y)
        row = w.table.currentIndex().row()
        self.assertEqual([r['id'] for r in w.model._rows[row-1:row+2]], ['71', '70', '69'])

    def test_async_blank_publication_preserves_selected_screen_row(self):
        self.asynchronous()
        identity, y = self.select_result()
        self.window._on_search('')
        self.settle()
        self.assert_retained(identity, y)

    def test_async_sorted_clear_preserves_newer_selection_while_query_waits(self):
        self.asynchronous()
        w = self.window
        w.model.sort(next(i for i, c in enumerate(COLUMNS) if c[0] == 'title'), Qt.DescendingOrder)
        self.settle()
        self.select_result(1)
        self.service.hold_clear = True
        w._on_search('')
        self.until(self.service.entered.is_set)
        w.table.setCurrentIndex(w.model.index(2, 1))
        identity = w._native_row_identity(w.model._rows[2])
        y = w.table.visualRect(w.table.currentIndex()).top()
        self.service.release.set()
        self.settle()
        self.assert_retained(identity, y)

    def test_clear_retains_exact_duplicate_occurrence(self):
        self.rows[90] = {**self.rows[70], '_native_occurrence': ('fixture-entry', 90)}
        self.rows[70] = {**self.rows[70], '_native_occurrence': ('fixture-entry', 70)}
        self.window.model.set_rows(self.rows)
        identity, y = self.select_result()
        self.window._on_search('')
        self.settle()
        self.assert_retained(identity, y)
        self.assertEqual(self.window.table.currentIndex().row(), 90)

    def test_async_hidden_native_occurrence_returns_only_if_still_present(self):
        w = self.window
        self.rows[90] = {**self.rows[70], '_native_occurrence': ('fixture-entry', 90)}
        self.rows[70] = {**self.rows[70], '_native_occurrence': ('fixture-entry', 70)}
        w.table.selectionModel().currentChanged.connect(
            lambda index, previous: MainWindow._remember_current(w, index, previous))
        self.asynchronous()
        w.table.setCurrentIndex(w.model.index(90, 1))
        w._on_search('ordinary')
        self.settle()
        self.assertFalse(w.table.currentIndex().isValid())
        w._on_search('')
        self.settle()
        self.assertEqual(w.table.currentIndex(), w.model.index(90, 1))
        w._on_search('ordinary')
        self.settle()
        self.rows[90]['_native_occurrence'] = ('replacement', 90)
        self.asynchronous_replacement = ViewProjection(self.rows)
        w._browser_views.collection = self.asynchronous_replacement
        w.model.set_projection(self.asynchronous_replacement)
        w._browser_queries.configure(w._browser_views)
        self.settle()
        w._on_search('')
        self.settle()
        self.assertFalse(w.table.currentIndex().isValid())

    def test_xml_duplicate_rows_share_cells_without_sharing_focus(self):
        w = self.window
        w.lib.source_kind = 'rekordbox-xml'
        w._view_key = 'rb:List'
        self.rows[90] = self.rows[70]
        w.model.set_rows(self.rows)
        w.table.selectionModel().currentChanged.connect(
            lambda index, previous: MainWindow._remember_current(w, index, previous))
        w.table.setCurrentIndex(w.model.index(70, 1))
        w._on_search('needle')
        self.assertEqual(w.table.currentIndex(), w.model.index(1, 1))
        w.table.setCurrentIndex(w.model.index(2, 1))
        w._on_search('ordinary')
        w._on_search('')
        self.assertEqual(w.table.currentIndex(), w.model.index(90, 1))

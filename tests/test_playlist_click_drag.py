"""Cocoa sidebar clicks and explicit playlist drags use separate gestures."""
import json
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QApplication, QTreeWidgetItem

from desktop.trees import (COLLECTION_ROLE, CUSTOM_FOLDER_ROLE, CUSTOM_ROLE,
                           NATIVE_BINDING_ROLE, NATIVE_PLAYLIST_MIME, NATIVE_TREE_ROLE,
                           PATH_ROLE, RB_NODE_KIND_ROLE, RB_NODE_ROLE, UnifiedPlaylistTree)


class _TracedPlaylistTree(UnifiedPlaylistTree):
    def __init__(self):
        super().__init__()
        self.events = []

    def record(self, label, event):
        origin = getattr(self, '_folder_position', None)
        press = getattr(self, '_playlist_press', None)
        self.events.append(dict(label=label, event=event.type().name,
            point=[event.position().x(), event.position().y()], buttons=event.buttons().value,
            origin=None if origin is None else [origin.x(), origin.y()],
            playlist_press=None if press is None else press.data(), state=self.state().name))

    def mousePressEvent(self, event):
        self.record('before_press', event)
        super().mousePressEvent(event)
        self.record('after_press', event)

    def mouseDoubleClickEvent(self, event):
        self.record('before_double_click', event)
        super().mouseDoubleClickEvent(event)
        self.record('after_double_click', event)

    def mouseMoveEvent(self, event):
        self.record('before_move', event)
        super().mouseMoveEvent(event)
        self.record('after_move', event)

    def mouseReleaseEvent(self, event):
        self.record('before_release', event)
        super().mouseReleaseEvent(event)
        self.record('after_release', event)


class PlaylistClickDragCocoa(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != 'cocoa':
            raise AssertionError('Playlist click/drag regression requires Cocoa')

    def setUp(self):
        self.tree = _TracedPlaylistTree()
        self.tree.setHeaderHidden(True)
        self.tree.resize(300, 300)
        self.collection = QTreeWidgetItem(self.tree, ['Collection'])
        self.collection.setData(0, COLLECTION_ROLE, True)
        self.local = QTreeWidgetItem(self.tree, ['All Local'])
        for role, value in ((NATIVE_TREE_ROLE, True), (PATH_ROLE, 'All Local'),
                            (RB_NODE_ROLE, '7'), (RB_NODE_KIND_ROLE, 0)):
            self.local.setData(0, role, value)
        self.binding = dict(source='/synthetic/master.db', library_id='synthetic', id='7',
                            uuid='00000000-0000-4000-8000-000000000007', alias=None)
        self.local.setData(0, NATIVE_BINDING_ROLE, self.binding)
        self.favorite = QTreeWidgetItem(self.tree, ['Favorites'])
        self.favorite.setData(0, CUSTOM_ROLE, 'Favorites')
        self.folder = QTreeWidgetItem(self.tree, ['Sets'])
        self.folder.setData(0, CUSTOM_FOLDER_ROLE, '00000000-0000-4000-8000-000000000008')
        self.folder.setFlags(self.folder.flags() & ~Qt.ItemIsSelectable)
        nested = QTreeWidgetItem(self.folder, ['Nested'])
        nested.setData(0, CUSTOM_ROLE, 'Nested')
        self.tree.show()
        self.app.processEvents()
        self.tree.setCurrentItem(self.collection)
        self.collection.setSelected(True)
        self.drag = self.enterContext(mock.patch('desktop.trees._start_chip_drag'))
        self.navigation = []
        self.tree.currentItemChanged.connect(lambda item, _previous: self.navigation.append(item.text(0)))
        self.addCleanup(self.retire)

    def retire(self):
        self.tree.close()
        self.tree.deleteLater()
        self.app.processEvents()

    def point(self, item):
        rect = self.tree.visualItemRect(item)
        return QPoint(100, rect.center().y())

    def move(self, point, buttons=Qt.NoButton):
        event = QMouseEvent(QEvent.MouseMove, QPointF(point),
                            QPointF(self.tree.viewport().mapToGlobal(point)),
                            Qt.NoButton, buttons, Qt.NoModifier)
        QApplication.sendEvent(self.tree.viewport(), event)

    def test_immediate_collection_then_all_local_clicks_navigate_without_drag(self):
        for _ in range(3):
            QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, pos=self.point(self.collection), delay=0)
            QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, pos=self.point(self.local), delay=0)
            self.assertIs(self.tree.currentItem(), self.local)
            self.assertEqual(self.tree.selectedItems(), [self.local])
        self.assertEqual(self.navigation, ['All Local', 'Collection', 'All Local', 'Collection', 'All Local'])
        self.drag.assert_not_called()

    def test_rapid_second_click_on_different_row_keeps_its_own_drag_origin(self):
        QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, pos=self.point(self.collection), delay=0)
        QTest.mouseDClick(self.tree.viewport(), Qt.LeftButton, pos=self.point(self.local), delay=0)
        self.move(self.point(self.local) + QPoint(1, 0), Qt.LeftButton)
        QTest.mouseRelease(self.tree.viewport(), Qt.LeftButton, pos=self.point(self.local), delay=0)
        self.move(self.point(self.local) + QPoint(40, 0))
        self.assertIs(self.tree.currentItem(), self.local)
        self.assertEqual(self.drag.call_count, 0, repr(self.tree.events))

    def test_ordinary_second_click_with_one_pixel_motion_never_uses_the_previous_row(self):
        QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, pos=self.point(self.collection), delay=0)
        point = self.point(self.local)
        QTest.mousePress(self.tree.viewport(), Qt.LeftButton, pos=point, delay=0)
        self.move(point + QPoint(1, 0), Qt.LeftButton)
        QTest.mouseRelease(self.tree.viewport(), Qt.LeftButton, pos=point + QPoint(1, 0), delay=0)
        self.assertIs(self.tree.currentItem(), self.local)
        self.assertEqual(self.tree.selectedItems(), [self.local])
        self.assertEqual(self.drag.call_count, 0, repr(self.tree.events))

    def test_pointer_motion_between_completed_clicks_never_drags(self):
        QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, pos=self.point(self.collection), delay=0)
        self.move(self.point(self.local))
        QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, pos=self.point(self.local), delay=0)
        self.move(self.point(self.collection))
        self.assertIs(self.tree.currentItem(), self.local)
        self.drag.assert_not_called()

    def drag_from(self, item):
        point = self.point(item)
        distance = QApplication.startDragDistance()
        self.assertGreater(distance, 1)
        QTest.mousePress(self.tree.viewport(), Qt.LeftButton, pos=point, delay=0)
        self.move(point + QPoint(distance - 1, 0), Qt.LeftButton)
        self.drag.assert_not_called()
        self.move(point + QPoint(distance, 0), Qt.LeftButton)
        self.drag.assert_called_once()
        QTest.mouseRelease(self.tree.viewport(), Qt.LeftButton, pos=point + QPoint(distance, 0), delay=0)
        return self.drag.call_args.args[1]

    def test_explicit_native_playlist_drag_keeps_active_collection_and_exact_payload(self):
        self.assertIs(self.tree.currentItem(), self.collection)
        mime = self.drag_from(self.local)
        self.assertIs(self.tree.currentItem(), self.collection)
        self.assertEqual(self.tree.selectedItems(), [self.collection])
        self.assertEqual(self.navigation, [])
        self.assertEqual(mime.text(), 'rb\tAll Local')
        self.assertEqual(json.loads(bytes(mime.data(NATIVE_PLAYLIST_MIME))), [self.binding])

    def test_explicit_collection_and_local_playlist_drags_preserve_native_selection(self):
        self.tree.setCurrentItem(self.local)
        for item, payload in ((self.collection, 'sbview\tcollection'),
                              (self.favorite, 'cust\tFavorites')):
            with self.subTest(payload=payload):
                self.drag.reset_mock()
                mime = self.drag_from(item)
                self.assertEqual(mime.text(), payload)
                self.assertIs(self.tree.currentItem(), self.local)
                self.assertEqual(self.tree.selectedItems(), [self.local])

    def test_selected_playlist_multidrag_keeps_selection_and_native_local_payloads(self):
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setCurrentItem(self.local)
        self.favorite.setSelected(True)
        expected = self.tree.selectedItems()
        mime = self.drag_from(self.local)
        self.assertEqual(self.tree.selectedItems(), expected)
        self.assertIs(self.tree.currentItem(), self.local)
        self.assertEqual(mime.text().splitlines(), ['cust\tFavorites', 'rb\tAll Local'])
        self.assertEqual(json.loads(bytes(mime.data(NATIVE_PLAYLIST_MIME))), [self.binding])

    def test_folder_drag_keeps_folder_navigation_expansion_and_descendant_export_payload(self):
        self.tree.setCurrentItem(self.local)
        self.assertFalse(self.folder.isExpanded())
        mime = self.drag_from(self.folder)
        self.assertFalse(self.folder.isExpanded())
        self.assertIs(self.tree.currentItem(), self.folder)
        self.assertEqual(self.tree.selectedItems(), [])
        self.assertEqual(mime.text().splitlines(),
                         ['sbfolder\t00000000-0000-4000-8000-000000000008', 'cust\tNested'])

    def test_removed_pressed_playlist_cannot_drag_the_previous_selection(self):
        point = self.point(self.local)
        QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, pos=self.point(self.collection), delay=0)
        QTest.mousePress(self.tree.viewport(), Qt.LeftButton, pos=point, delay=0)
        removed = self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(self.local))
        self.assertIs(removed, self.local)
        self.move(point + QPoint(QApplication.startDragDistance() + 1, 0), Qt.LeftButton)
        QTest.mouseRelease(self.tree.viewport(), Qt.LeftButton, pos=point, delay=0)
        self.assertIs(self.tree.currentItem(), self.collection)
        self.drag.assert_not_called()


class PlaylistClickWindowCocoa(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests import test_window_geometry as geometry
        geometry.WindowGeometryLifecycle.setUpClass()
        cls.app = geometry.WindowGeometryLifecycle.app

    def setUp(self):
        from tests import test_window_geometry as geometry
        from soundbox.library import Library, Track
        self.fixture = geometry.WindowGeometryLifecycle()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window = self.fixture.open_prepared()
        tracks = {identity: Track(identity, name, 'Synthetic Artist',
                    (self.fixture.root / (identity + '.wav')).as_uri(), added_ts=timestamp)
                  for identity, name, timestamp in (('one', 'One', 1.0), ('two', 'Two', 2.0))}
        self.window.lib = Library(tracks, [], self.fixture.root / 'source-disabled.xml')
        self.window.custom = {'All Local': ['one', 'two', 'one']}
        self.window._build_artist_registry()
        self.window._apply_settings_to_lib()
        self.window._refresh_custom()
        tree = self.window.tree
        self.collection = next(tree.topLevelItem(index) for index in range(tree.topLevelItemCount())
                               if tree.topLevelItem(index).data(0, COLLECTION_ROLE))
        self.local = next(tree.topLevelItem(index) for index in range(tree.topLevelItemCount())
                          if tree.topLevelItem(index).data(0, CUSTOM_ROLE) == 'All Local')
        tree.setCurrentItem(self.collection)
        self.collection.setSelected(True)
        self.app.processEvents()

    def test_collection_then_all_local_simple_click_preserves_real_navigation_and_occurrences(self):
        tree = self.window.tree
        with mock.patch('desktop.trees._start_chip_drag') as drag:
            for _ in range(3):
                collection = QPoint(100, tree.visualItemRect(self.collection).center().y())
                local = QPoint(100, tree.visualItemRect(self.local).center().y())
                QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=collection, delay=0)
                self.assertEqual(self.window._view_key, 'sb:Collection')
                QTest.mousePress(tree.viewport(), Qt.LeftButton, pos=local, delay=0)
                moved = local + QPoint(1, 0)
                event = QMouseEvent(QEvent.MouseMove, QPointF(moved),
                    QPointF(tree.viewport().mapToGlobal(moved)), Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
                QApplication.sendEvent(tree.viewport(), event)
                QTest.mouseRelease(tree.viewport(), Qt.LeftButton, pos=moved, delay=0)
                self.assertEqual(self.window._view_key, 'sb:All Local')
                self.assertEqual([row['id'] for row in self.window.model._rows], ['one', 'two', 'one'])
                self.assertEqual(tree.selectedItems(), [self.local])
            drag.assert_not_called()


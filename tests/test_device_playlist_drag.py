"""Device parent drags save one exact order without retargeting songs or Videos."""
from dataclasses import replace
import json
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QDrag, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTreeWidgetItem

from desktop.stock_device_view import CompositeDeviceData, StockIpodPages
from soundbox.manifest import COMPOSITE_EXPORT_PROFILE
from soundbox.stock_ipod_info import StockIpodTrackSnapshot
from tests.test_stock_first_export_actions import FAVORITES, VIDEOS, snapshot


class Drop:
    def __init__(self, tree, mime, position, *, source=None):
        self.tree, self.mime, self.point = tree, mime, QPointF(position)
        self.origin = tree if source is None else source
        self.accepted = False

    def source(self):return self.origin
    def mimeData(self):return self.mime
    def position(self):return self.point
    def acceptProposedAction(self):self.accepted = True
    def ignore(self):self.accepted = False


class DevicePlaylistDrag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.pages = StockIpodPages(); self.tree = self.pages.playlist_tree
        self.saved = []; self.pages.playlist_order_requested.connect(self.saved.append)
        self.first = replace(FAVORITES, playlist_id=2**63 + 17, title='First')
        self.second = replace(FAVORITES, playlist_id=22, title='Second')
        self.third = replace(FAVORITES, playlist_id=33, title='Third')
        self.snapshot = snapshot(self.first, self.second, self.third, VIDEOS)
        self.pages.set_snapshot(self.snapshot)
        self.pages.set_page(2); self.pages.resize(650, 500); self.pages.show()
        self.app.processEvents()
        self.addCleanup(self.pages.deleteLater); self.addCleanup(self.pages.close)

    def drop(self, source, target, *, after=False, mime=None):
        rect = self.tree.visualItemRect(target)
        event = Drop(self.tree, mime or self.tree._order_mime(source),
                     QPoint(rect.left() + 100, rect.bottom() - 1 if after else rect.top() + 1))
        self.tree.dropEvent(event)
        return event

    def test_click_cmd_shift_arrow_and_group_drag(self):
        first, second, third = (self.tree.topLevelItem(i) for i in range(3))
        song = QTreeWidgetItem(first, ['Song'])
        self.app.processEvents()

        def click(item, modifiers=Qt.NoModifier):
            QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, modifiers, self.tree.visualItemRect(item).center())

        for item in (first, second, third):
            self.assertFalse(item.flags() & Qt.ItemIsUserCheckable)
            self.assertFalse(item.icon(0).isNull())
        click(first)
        self.assertFalse(first.isExpanded())
        self.assertEqual(self.tree.selectedItems(), [first])
        click(third, Qt.ControlModifier)
        self.assertCountEqual(self.tree.selectedItems(), [first, third])
        click(third, Qt.ControlModifier)
        self.assertEqual(self.tree.selectedItems(), [first])
        arrow = QPoint(self.tree.indentation() // 2, self.tree.visualItemRect(first).center().y())
        QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, pos=arrow)
        self.assertTrue(first.isExpanded())
        click(first)
        self.assertTrue(first.isExpanded())
        click(third, Qt.ShiftModifier)
        self.assertCountEqual(self.tree.selectedItems(), [first, second, third])
        self.assertFalse(song.isSelected())
        click(second, Qt.ControlModifier)
        def execute(tree, mime, label, actions):
            self.assertTrue(self.drop(third, second, mime=mime).accepted)

        grip = self.tree.visualItemRect(third).center()
        grip.setX(self.tree.visualItemRect(third).left() + 12)
        with mock.patch('desktop.stock_device_view._start_chip_drag', side_effect=execute) as drag:
            QTest.mousePress(self.tree.viewport(), Qt.LeftButton, pos=grip)
            moved = QPointF(grip + QPoint(0, -20))
            QApplication.sendEvent(self.tree.viewport(), QMouseEvent(
                QEvent.MouseMove, moved, moved, Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
            drag.assert_called_once()
            QTest.mouseRelease(self.tree.viewport(), Qt.LeftButton, pos=grip)
        self.assertEqual(self.pages._managed_playlist_order(), (str(2**63 + 17), '33', '22'))
        self.assertCountEqual(self.tree.selectedItems(), [first, third])
        requests = []
        self.pages.delete_playlists_requested.connect(requests.append)
        self.pages.delete_playlist_button.click()
        self.assertEqual(requests, [((str(2**63 + 17), 'First'), ('33', 'Third'))])
        QTest.mouseClick(self.tree.viewport(), Qt.LeftButton, pos=arrow)
        self.assertFalse(first.isExpanded())

    def test_stock_drop_stages_unsigned_ids_and_save_writes_only_final_order_once(self):
        first, second = self.tree.topLevelItem(0), self.tree.topLevelItem(1)
        self.assertEqual([button.text() for button in (self.pages.sync_playlist_button,
            self.pages.save_playlist_button,self.pages.delete_playlist_button)],['Export','Save','Delete'])
        self.assertFalse(self.pages.save_playlist_button.isEnabled())
        self.assertFalse(self.pages.delete_playlist_button.isEnabled())
        self.assertTrue(self.drop(first, second, after=True).accepted)
        order = ('22', str(2**63 + 17), '33')
        self.assertEqual(self.saved, []);self.assertEqual(self.pages._managed_playlist_order(), order)
        self.assertTrue(self.pages._playlist_order_ready());self.assertTrue(self.pages.save_playlist_button.isEnabled())
        self.assertTrue(self.drop(second, first, after=True).accepted)
        self.assertEqual(self.pages._managed_playlist_order(),self.pages._committed_playlist_order)
        self.assertFalse(self.pages.save_playlist_button.isEnabled());self.assertEqual(self.saved,[])
        self.assertTrue(self.drop(first, second, after=True).accepted)
        self.pages.save_playlist_button.click()
        self.assertEqual(self.saved,[order]);self.assertFalse(self.pages._playlist_order_ready())
        self.assertFalse(self.pages.save_playlist_button.isEnabled())
        self.pages.save_playlist_button.click();self.assertEqual(self.saved,[order])
        first.setSelected(True)
        self.assertTrue(self.pages.delete_playlist_button.isEnabled())
        first.setSelected(False)
        self.assertFalse(self.pages.delete_playlist_button.isEnabled())

    def test_reorder_and_refusal_preserve_selection_expansion_song_current_and_system_slots(self):
        first, second = self.tree.topLevelItem(0), self.tree.topLevelItem(1)
        videos = self.tree.takeTopLevelItem(3); self.tree.insertTopLevelItem(1, videos)
        song = QTreeWidgetItem(first, ['A selected song'])
        first.setExpanded(True)
        self.tree.setCurrentItem(song); song.setSelected(True)
        first.setSelected(True)
        self.app.processEvents()
        self.assertTrue(self.drop(first, second, after=True).accepted)
        self.assertIs(self.tree.topLevelItem(1), videos)
        self.assertTrue(first.isExpanded()); self.assertTrue(first.isSelected())
        self.assertIs(self.tree.currentItem(), song); self.assertCountEqual(self.tree.selectedItems(), [song, first])
        self.pages.restore_playlist_order()
        self.assertEqual(self.pages._managed_playlist_order(), (str(2**63 + 17), '22', '33'))
        self.assertIs(self.tree.topLevelItem(1), videos)
        self.assertIs(self.tree.currentItem(), song); self.assertCountEqual(self.tree.selectedItems(), [song, first])
        self.assertTrue(self.pages._playlist_order_ready())

    def test_system_song_external_ambiguous_busy_and_stale_drags_never_save(self):
        first, second, videos = self.tree.topLevelItem(0), self.tree.topLevelItem(1), self.tree.topLevelItem(3)
        self.assertFalse(self.drop(first, videos).accepted)
        self.assertFalse(self.drop(videos, first).accepted)
        song = QTreeWidgetItem(first, ['Song']); first.setExpanded(True)
        self.assertFalse(self.drop(song, second).accepted)
        mime = self.tree._order_mime(first)
        event = Drop(self.tree, mime, self.tree.visualItemRect(second).center(), source=object())
        self.tree.dropEvent(event); self.assertFalse(event.accepted)
        self.pages.set_playlist_actions_available(False, 'Busy')
        self.assertFalse(self.drop(first, second).accepted)
        self.pages.set_playlist_actions_available(True)
        self.assertFalse(self.drop(first, second, mime=mime).accepted)
        duplicate = QTreeWidgetItem(self.tree, ['Duplicate'])
        duplicate.setData(0, Qt.UserRole + 3, '22')
        self.assertFalse(self.drop(first, second).accepted)
        self.assertEqual(self.saved, [])

    def test_snapshot_refresh_invalidates_a_drag_and_settles_a_published_order(self):
        first, second = self.tree.topLevelItem(0), self.tree.topLevelItem(1)
        mime = self.tree._order_mime(first)
        self.pages.set_snapshot(self.snapshot)
        first, second = self.tree.topLevelItem(0), self.tree.topLevelItem(1)
        self.assertFalse(self.drop(first, second, mime=mime).accepted)
        self.drop(first, second, after=True)
        self.pages.set_snapshot(snapshot(self.second, self.first, self.third, VIDEOS))
        self.pages.restore_playlist_order()
        self.assertEqual(self.pages._managed_playlist_order(), ('22', str(2**63 + 17), '33'))
        self.assertTrue(self.pages._playlist_order_ready())

    def test_fresh_order_snapshot_preserves_exact_song_selection_and_expansion_after_positional_restore(self):
        track = StockIpodTrackSnapshot(1, 7, 'Song', 'Artist', '', '', 'WAV', 100, 1000, 1411,
                                      44100, 0, 0, 0, 0, 0, ':iPod_Control:Music:Song.wav', 0, 0)
        original = snapshot(self.first, self.second, self.third, VIDEOS, tracks=(track,))
        self.pages.set_snapshot(original)
        first, second = self.tree.topLevelItem(0), self.tree.topLevelItem(1)
        first.setExpanded(True)
        self.tree.setCurrentItem(first.child(0)); first.child(0).setSelected(True)
        first.setSelected(True)
        self.app.processEvents()
        self.drop(first, second, after=True)
        self.pages.save_playlist_button.click()
        fresh = replace(original, playlists=(self.second, self.first, self.third, VIDEOS))
        self.pages.set_snapshot(fresh)
        moved = self.tree.topLevelItem(1)
        self.assertTrue(moved.isSelected()); self.assertTrue(moved.isExpanded())
        self.assertIs(self.tree.currentItem(), moved.child(0))
        # The controller's older saved row positions are reapplied first.
        self.tree.setCurrentItem(self.tree.topLevelItem(0)); moved.setExpanded(False)
        self.pages.restore_playlist_order_seat()
        self.assertIs(self.tree.currentItem(), moved.child(0))
        self.assertCountEqual(self.tree.selectedItems(), [moved, moved.child(0)]); self.assertTrue(moved.isExpanded())

    def test_equivalent_drop_is_a_noop_and_blank_end_drop_keeps_videos_anchored(self):
        first, second = self.tree.topLevelItem(0), self.tree.topLevelItem(1)
        self.assertFalse(self.drop(first, second).accepted); self.assertEqual(self.saved, [])
        event = Drop(self.tree, self.tree._order_mime(first), QPoint(100, self.tree.viewport().height() - 2))
        self.tree.dropEvent(event)
        self.assertTrue(event.accepted)
        self.assertEqual(self.saved, [])
        self.pages.save_playlist_button.click()
        self.assertEqual(self.saved, [('22', '33', str(2**63 + 17))])
        self.assertEqual(self.tree.topLevelItem(3).text(0), 'Videos')

    def test_composite_payload_uses_source_keys_and_foreign_rows_are_not_draggable(self):
        composite = CompositeDeviceData(dict(schema=3, profile=COMPOSITE_EXPORT_PROFILE, files={}, playlists={
            'a': dict(name='First', folder_path=[], tracks=[]),
            'b': dict(name='Second', folder_path=[], tracks=[])}, playlist_order=['a', 'b']), {})
        self.pages.set_snapshot(self.snapshot, composite)
        first, second, foreign = self.tree.topLevelItem(0), self.tree.topLevelItem(1), self.tree.topLevelItem(2)
        self.assertFalse(self.drop(foreign, first).accepted)
        self.assertTrue(self.drop(second, first).accepted)
        self.assertEqual(self.saved, [])
        self.pages.save_playlist_button.click()
        self.assertEqual(self.saved, [('b', 'a')])

    def test_incoming_row_drag_moves_preview_without_saving_or_enabling_delete(self):
        from types import SimpleNamespace
        from desktop.ipod_playlist_preview import include
        from soundbox.library import Playlist
        path = str(self.snapshot.target)
        host = SimpleNamespace(stock_ipod_pages=self.pages, _current_device_path=path, _current_device_role='',
            _stock_view_cache={path: (self.snapshot, None)}, _device_profiles={path: SimpleNamespace(kind='stock_ipod')},
            lib=SimpleNamespace(source='demo', source_kind='test', source_library_id='test'))
        request = dict(method='_begin_stock_ipod_sync', kwargs={}, source=('demo', 'test', 'test'))
        target = SimpleNamespace(current=lambda: True, request=request, path=path, host=host, _cancelling=False)
        include(target, [Playlist('New', [], ['song'], pid='new'), Playlist('Second', [], ['song'], pid='second')])
        self.app.processEvents()
        self.assertEqual(self.tree.topLevelItemCount(), 5)
        incoming = self.tree.findItems('New', Qt.MatchExactly)[0]
        self.assertFalse(incoming.flags() & Qt.ItemIsUserCheckable)
        first = self.tree.topLevelItem(0)
        point = self.tree.visualItemRect(incoming).center()

        def execute(tree, mime, label, actions):
            self.assertTrue(self.drop(incoming, first, mime=mime).accepted)

        with mock.patch('desktop.stock_device_view._start_chip_drag', side_effect=execute) as drag:
            QTest.mousePress(self.tree.viewport(), Qt.LeftButton, pos=point)
            event = QMouseEvent(QEvent.MouseMove, QPointF(point + QPoint(20, 0)), QPointF(point + QPoint(20, 0)),
                                Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(self.tree.viewport(), event)
            drag.assert_called_once()
            QTest.mouseRelease(self.tree.viewport(), Qt.LeftButton, pos=point)
        self.assertEqual(request['playlist_preview'].order, ('source:new', str(2**63 + 17), 'source:second', '33'))
        self.assertEqual(self.saved, [])
        self.assertTrue(self.pages.save_playlist_button.isEnabled())
        self.assertEqual(request['playlist_preview'].saved_order, ())
        self.assertFalse(self.pages.delete_playlist_button.isEnabled())
        request['playlist_preview'].finish(False)
        self.assertEqual(self.pages._managed_playlist_order(), self.pages._committed_playlist_order)

    def test_actual_parent_press_and_motion_start_drag_without_toggling_or_losing_song_focus(self):
        first, second = self.tree.topLevelItem(0), self.tree.topLevelItem(1)
        song = QTreeWidgetItem(first, ['Selected song']); first.setExpanded(True)
        self.tree.setCurrentItem(song); song.setSelected(True); self.app.processEvents()
        point = self.tree.visualItemRect(first).center()
        def execute(tree, mime, _label, actions):
            self.assertIs(tree, self.tree); self.assertEqual(actions, Qt.MoveAction)
            self.assertEqual(json.loads(bytes(mime.data(tree.MIME)))['identity'], str(2**63 + 17))
            self.assertTrue(self.drop(first, second, after=True, mime=mime).accepted)
        with mock.patch('desktop.stock_device_view._start_chip_drag', side_effect=execute) as drag:
            QTest.mousePress(self.tree.viewport(), Qt.LeftButton, pos=point)
            event = QMouseEvent(QEvent.MouseMove, QPointF(point + QPoint(20, 0)), QPointF(point + QPoint(20, 0)),
                                Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(self.tree.viewport(), event)
            drag.assert_called_once()
            QTest.mouseRelease(self.tree.viewport(), Qt.LeftButton, pos=point)
        self.assertTrue(first.isExpanded()); self.assertIs(self.tree.currentItem(), song)
        self.assertEqual(self.tree.selectedItems(), [song]); self.assertEqual(self.saved, [])
        self.pages.save_playlist_button.click();self.assertEqual(len(self.saved),1)

    def test_actual_shared_drag_helper_admits_device_order_payload_and_stages_until_save(self):
        first,second=self.tree.topLevelItem(0),self.tree.topLevelItem(1)
        self.app.processEvents();point=self.tree.visualItemRect(first).center()
        started=[]
        def execute(drag,actions,default_action):
            started.append(drag)
            self.assertIs(drag.parent(),self.tree)
            self.assertEqual(actions,Qt.MoveAction)
            mime=drag.mimeData()
            self.assertTrue(mime.hasFormat(self.tree.MIME));self.assertFalse(mime.hasText())
            self.assertFalse(drag.pixmap().isNull())
            self.assertTrue(self.drop(first,second,after=True,mime=mime).accepted)
            return Qt.MoveAction
        with mock.patch.object(QDrag,'exec',new=execute):
            QTest.mousePress(self.tree.viewport(),Qt.LeftButton,pos=point)
            event=QMouseEvent(QEvent.MouseMove,QPointF(point+QPoint(20,0)),QPointF(point+QPoint(20,0)),
                Qt.NoButton,Qt.LeftButton,Qt.NoModifier)
            QApplication.sendEvent(self.tree.viewport(),event)
            QTest.mouseRelease(self.tree.viewport(),Qt.LeftButton,pos=point)
            self.assertEqual(len(started),1)
        self.assertEqual(self.saved,[])
        self.assertEqual(self.pages._managed_playlist_order(),('22',str(2**63+17),'33'))
        self.assertTrue(self.pages.save_playlist_button.isEnabled())
        self.pages.save_playlist_button.click()
        self.assertEqual(self.saved,[('22',str(2**63+17),'33')])

    def test_read_only_loading_error_and_preserved_snapshot_refusal_close_drag_admission(self):
        self.pages.set_snapshot(snapshot(self.first, self.second, writable=False))
        self.assertFalse(self.pages._playlist_order_ready())
        self.pages.set_snapshot(self.snapshot)
        first, second = self.tree.topLevelItem(0), self.tree.topLevelItem(1)
        self.drop(first, second, after=True)
        self.pages.set_error('Rejected', preserve_snapshot=True)
        self.assertEqual(self.pages._managed_playlist_order(), ('22', str(2**63 + 17), '33'))
        self.assertEqual(self.pages._draft_playlist_order, ('22', str(2**63 + 17), '33'))
        self.assertTrue(self.pages.save_playlist_button.isEnabled())
        self.pages.set_loading(); self.assertFalse(self.pages._playlist_order_ready())

    def test_late_refusal_cannot_restore_a_newer_order_gesture(self):
        first, second = self.tree.topLevelItem(0), self.tree.topLevelItem(1)
        self.drop(first, second, after=True)
        self.pages.save_playlist_button.click()
        previous = self.pages.playlist_order_token
        self.pages.restore_playlist_order(previous)
        self.drop(first, second, after=True)
        self.pages.save_playlist_button.click()
        current = self.pages.playlist_order_token
        self.assertIsNot(previous, current)
        self.pages.restore_playlist_order(previous)
        self.assertIs(self.pages.playlist_order_token, current)
        self.assertEqual(self.pages._managed_playlist_order(), ('22', str(2**63 + 17), '33'))
        self.pages.restore_playlist_order(current)
        self.assertEqual(self.pages._managed_playlist_order(), (str(2**63 + 17), '22', '33'))

    def test_unsaved_order_survives_loading_and_unrelated_refresh_but_not_authoritative_order_change(self):
        first,second=self.tree.topLevelItem(0),self.tree.topLevelItem(1)
        first.setSelected(True);first.setExpanded(True)
        self.drop(first,second,after=True)
        draft=self.pages._managed_playlist_order()
        self.pages.set_loading(preserve_page=True)
        refreshed=replace(self.snapshot,free_bytes=self.snapshot.free_bytes-123,
            sync_detail='Unrelated fresh comparison',artwork_database_sha256='New artwork observation')
        self.pages.set_snapshot(refreshed)
        self.assertEqual(self.pages._managed_playlist_order(),draft)
        self.assertTrue(self.pages.save_playlist_button.isEnabled());self.assertEqual(self.saved,[])
        moved=self.tree.topLevelItem(1)
        self.assertTrue(moved.isSelected());self.assertTrue(moved.isExpanded())
        self.pages.set_snapshot(replace(refreshed,playlists=(self.third,self.second,self.first,VIDEOS)))
        self.assertFalse(self.pages.save_playlist_button.isEnabled());self.assertEqual(self.saved,[])
        self.assertEqual(self.pages._managed_playlist_order(),('33','22',str(2**63+17)))

    def test_numbered_native_titles_use_explicit_clean_mapping_without_duplicate_or_blind_stripping(self):
        first=replace(self.first,title='2. First')
        second=replace(self.second,title='1. 1. Intro')
        composite=CompositeDeviceData(dict(schema=3,profile=COMPOSITE_EXPORT_PROFILE,files={},playlists={
            'a':dict(name='First',device_name='First',native_device_name='2. First',tracks=[]),
            'b':dict(name='1. Intro',device_name='1. Intro',native_device_name='1. 1. Intro',tracks=[])},
            playlist_order=['b','a']),{})
        self.pages.set_snapshot(snapshot(first,second,VIDEOS),composite)
        rows=[self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        self.assertEqual([row.text(0) for row in rows],['1. Intro','First'])
        self.assertEqual([row.text(2) for row in rows],['iTunes/Rockbox']*2)

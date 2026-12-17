"""Device Info opens from the exact presented occurrence without device I/O."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget, QTreeWidgetItem, QLabel

from desktop.device_track_info import current, selection
from desktop.stock_device_view import StockIpodPages, DeviceSongRow
from desktop.track_info import TrackInfoMixin
from desktop.usb_device_view import UsbDevicePages, UsbSnapshot
from desktop.devices import DeviceFacts
from soundbox.cdj_usb import CdjSong
from soundbox.device_operations import DeviceSessionIdentity


class Host(TrackInfoMixin, QWidget):
    def __init__(self, surface):
        super().__init__()
        self.stack = SimpleNamespace(currentIndex=lambda:1)
        self.device_content_stack = SimpleNamespace(currentIndex=lambda:surface)
        self._current_device_path = '/generated/device'
        self._current_device_role = 'ipod_usb' if surface == 2 else 'dual_boot'
        self._device_coordinator = SimpleNamespace(mounts={self._current_device_path:
            DeviceSessionIdentity(self._current_device_path, 7)})
        self.messages = []
        self._flash_status = self.messages.append
        self._device_operation_owned = lambda *_:True


class DeviceLocalInfo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def stock_host(self):
        host = Host(1)
        self.addCleanup(host.deleteLater)
        pages = StockIpodPages(host)
        host.stock_ipod_pages = pages
        pages._presented_snapshot = SimpleNamespace(target=Path(host._current_device_path))
        song = DeviceSongRow('A long set', 'Artist', 'FLAC', 1000, 3_723_000, 2, 0,
                             '/Music/set.flac', 0, 'Rockbox')
        pages.music_model.tracks = (song,)
        pages.stack.setCurrentIndex(1)
        pages.music_table.setCurrentIndex(pages.music_model.index(0, 0))
        return host, pages, song

    def open_locally(self, host):
        seen = []
        def inspect(dialog):
            seen.append(dialog)
            dialog.prepare_artwork()
            self.assertIsNone(dialog.save_callback)
            self.assertEqual(dialog._owner.pending, 0)
            self.assertTrue(any(label.text() == 'Artwork not cached'
                                for label in dialog.findChildren(QLabel)))
            dialog.deleteLater()
        with mock.patch('desktop.track_info._exec_info', side_effect=inspect), \
             mock.patch('soundbox.cdj_usb.read_artwork', side_effect=AssertionError('device read on Info')), \
             mock.patch('desktop.track_info.ArtworkWorker.start', side_effect=AssertionError('decode on Info')), \
             mock.patch.object(Path, 'open', side_effect=AssertionError('file read on Info')):
            host._open_track_info()
        self.assertEqual(len(seen), 1)
        return seen[0]

    def test_busy_stock_song_info_is_complete_without_io(self):
        host, _pages, _song = self.stock_host()
        dialog = self.open_locally(host)
        self.assertEqual(dialog.row['time'], '01:02:03')
        self.assertEqual(dialog.row['location'], '/generated/device/Music/set.flac')

    def test_stock_duplicate_occurrences_have_distinct_owners(self):
        host, pages, song = self.stock_host()
        parent = QTreeWidgetItem(pages.playlist_tree, ['Set'])
        parent.setData(0, Qt.UserRole, 'managed:set')
        children = [QTreeWidgetItem(parent, ['A long set']) for _ in range(2)]
        for child in children:
            child.setData(0, Qt.UserRole + 5, song)
        pages.stack.setCurrentIndex(2)
        pages.playlist_tree.setCurrentItem(children[0])
        scope = selection(host)[4]
        pages.playlist_tree.setCurrentItem(children[1])
        self.assertFalse(current(host, scope))
        self.open_locally(host)

    def test_busy_usb_song_uses_snapshot_and_refuses_retargeted_callbacks(self):
        host = Host(2)
        self.addCleanup(host.deleteLater)
        pages = UsbDevicePages(host)
        host.usb_device_pages = pages
        snapshot = UsbSnapshot(Path(host._current_device_path), 7, DeviceFacts())
        pages._snapshot = snapshot
        pages.set_page(1)
        song = CdjSong('17', '/Contents/set.wav', 'USB set')
        item = QTreeWidgetItem(pages.playlist_tree, ['USB set'])
        item.setData(0, Qt.UserRole, song)
        pages.playlist_tree.setCurrentItem(item)
        pages._display_rows[song.id] = dict(title=song.title, time='01:02:03')
        dialog = self.open_locally(host)
        self.assertEqual(dialog.row['title'], 'USB set')
        pages.set_page(0)
        self.assertIsNone(selection(host))
        pages.set_page(1)
        scope = selection(host)[4]
        host._device_coordinator.mounts[host._current_device_path] = object()
        self.assertFalse(current(host, scope))
        with mock.patch('desktop.track_info._exec_info') as show:
            host._open_usb_track_info(UsbSnapshot(snapshot.target, 8, DeviceFacts()), song, {})
        show.assert_not_called()

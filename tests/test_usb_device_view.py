"""USB dashboard reads only disposable playlist text; no live volume discovery."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest import mock

from desktop.devices import DeviceFacts
from desktop.usb_device_view import UsbSnapshot, read_usb_snapshot


class UsbPlaylistSnapshot(unittest.TestCase):
    def setUp(self):
        self.area = tempfile.TemporaryDirectory()
        self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name)
        self.token = self.root.stat().st_dev
        self.facts = DeviceFacts(capacity_bytes=1000, free_bytes=400)

    def read(self):
        return read_usb_snapshot(str(self.root), self.token, self.facts)

    def test_nested_playlists_have_titles_without_opening_media_or_pioneer(self):
        folder = self.root/'Playlists/CRATES'
        folder.mkdir(parents=True)
        (self.root/'PIONEER').mkdir()
        playlist = folder/'SET ONE.m3u8'
        data = ('#EXTM3U\n#EXTINF:12,Artist – Title\n../../Music/a.wav\n'
                '/Music/b.mp3\n/PiOnEeR/never.wav\n../../../outside.wav\nhttps://invalid/test.mp3\n').encode()
        playlist.write_bytes(data)
        original = os.open
        opened = []
        def guarded(path, *args, **kwargs):
            opened.append(str(path))
            if str(path).casefold() == 'pioneer' or str(path).endswith(('.wav', '.mp3')):
                raise AssertionError('Reader opened protected content or media')
            return original(path, *args, **kwargs)
        with mock.patch('desktop.usb_device_view.os.open', side_effect=guarded):
            result = self.read()
        self.assertFalse(result.error, result.error)
        self.assertEqual(len(result.playlists), 1)
        row = result.playlists[0]
        self.assertEqual(row.entries, (('Artist – Title', '/Music/a.wav'), ('b', '/Music/b.mp3')))
        self.assertEqual(row.skipped, 3)
        self.assertEqual(playlist.read_bytes(), data)
        self.assertNotIn('PIONEER', opened)

    def test_absent_folder_is_empty_but_redirects_and_bad_mounts_are_errors(self):
        self.assertEqual(self.read().playlists, ())
        self.assertFalse(self.read().error)
        outside = self.root/'elsewhere'
        outside.mkdir()
        (self.root/'Playlists').symlink_to(outside, target_is_directory=True)
        result = self.read()
        self.assertTrue(result.error)
        self.assertEqual(result.playlists, ())
        self.assertTrue(read_usb_snapshot(str(self.root), self.token + 1, self.facts).error)

    def test_linked_child_and_oversize_payload_fail_without_partial_rows(self):
        folder = self.root/'Playlists'
        folder.mkdir()
        (folder/'A.m3u8').write_text('/Music/a.wav\n')
        (folder/'B.m3u8').symlink_to(folder/'A.m3u8')
        self.assertTrue(self.read().error)
        (folder/'B.m3u8').unlink()
        with mock.patch('desktop.usb_device_view._MAX_BYTES', 4):
            result = self.read()
        self.assertTrue(result.error)
        self.assertEqual(result.playlists, ())
        with mock.patch('desktop.usb_device_view._MAX_TOTAL_BYTES', 4):
            self.assertTrue(self.read().error)

    def test_cached_facts_do_not_probe_an_unknown_mount_or_io_registry(self):
        from desktop import devices
        target = '/Volumes/NO-REAL-PROBE'
        with mock.patch.dict(devices._INFO_CACHE, {}, clear=True),                 mock.patch.object(devices, '_is_external', side_effect=AssertionError('diskutil probe')),                 mock.patch.object(devices, '_classic_ipod_facts', side_effect=AssertionError('IORegistry probe')):
            self.assertEqual(devices.device_facts(target, cached_only=True), DeviceFacts())
            devices._INFO_CACHE[target] = {'MediaType':'iPod','BusProtocol':'USB'}
            self.assertEqual(devices.device_facts(target, cached_only=True).protocol, 'USB')

    def test_periodic_device_scan_reuses_snapshot_and_explicit_refresh_reads_once(self):
        from desktop.workers import DeviceScanWorker
        from soundbox.device_profile import DeviceProfile
        from soundbox.cdj_usb import metadata_stamp
        target = str(self.root)
        facts=DeviceFacts(capacity_bytes=1000,free_bytes=400,volume_uuid='generated',writable=True)
        cached = UsbSnapshot(self.root, self.token, facts,native_stamp=metadata_stamp(self.root,self.token))
        profile = DeviceProfile('generic_usb','USB','exfat',False,False,False,False,False)
        def worker(requests=()):
            return DeviceScanWorker(None, known_paths={target}, known_mount_tokens={target:self.token},
                                    usb_views={target:cached}, usb_requests=requests,
                                    usb_setup_known={(target,self.token,facts.volume_uuid,'generic_usb')})
        with mock.patch('desktop.workers.list_devices', return_value=[('USB',target,400)]), \
                mock.patch('desktop.workers.device_profile', return_value=profile), \
                mock.patch('desktop.workers.device_facts', return_value=facts) as cached_facts, \
                mock.patch('soundbox.cdj_usb.setup_readiness',side_effect=AssertionError('Repeated setup probe')), \
                mock.patch('desktop.usb_device_view.read_usb_snapshot', return_value=cached) as reader:
            first = worker();first.run()
            self.assertIs(first.usb_snapshots[target], cached)
            reader.assert_not_called();cached_facts.assert_called_once_with(target,cached_only=True)
            cached_facts.reset_mock()
            refresh = worker({target});refresh.run()
            reader.assert_called_once_with(target, self.token, facts)
            self.assertEqual(cached_facts.call_args_list,[mock.call(target,cached_only=True)]*2)


class UsbPlaybackReferences(unittest.TestCase):
    def test_selected_audio_and_analysis_are_usb_paths_and_redirects_fail(self):
        from soundbox.cdj_usb import CdjSong, prepare_playback
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            (root/'Contents').mkdir()
            (root/'Contents/track.wav').write_bytes(b'captured fixture')
            analysis = root/'PIONEER/USBANLZ/A'
            analysis.mkdir(parents=True)
            (analysis/'ANLZ0000.DAT').write_bytes(b'fixture metadata')
            song = CdjSong('1','/Contents/track.wav','Fixture',analysis='/PIONEER/USBANLZ/A/ANLZ0000.DAT')
            audio,dat = prepare_playback(root,root.stat().st_dev,song)
            self.assertEqual(audio,root/'Contents/track.wav')
            self.assertEqual(dat,analysis/'ANLZ0000.DAT')
            (analysis/'ANLZ0000.EXT').symlink_to(analysis/'ANLZ0000.DAT')
            with self.assertRaises(ValueError):
                prepare_playback(root,root.stat().st_dev,song)
            (analysis/'ANLZ0000.EXT').unlink()
            (root/'Contents/track.wav').unlink()
            (root/'Contents/track.wav').symlink_to(analysis/'ANLZ0000.DAT')
            with self.assertRaises(ValueError):
                prepare_playback(root,root.stat().st_dev,song)


class UsbViewScrollState(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QTreeWidgetItem
        from desktop.usb_device_view import UsbDevicePages, UsbPlaylist
        self.pages = UsbDevicePages()
        self.pages._restoring = True
        parent = QTreeWidgetItem(self.pages.playlist_tree, ['Fixture'])
        parent.setData(0, Qt.UserRole, UsbPlaylist('Fixture', 'Playlists/Fixture.m3u8', ()))
        for index in range(600):
            QTreeWidgetItem(parent, [f'Track {index}'])
        parent.setExpanded(True)
        self.pages.resize(800, 400)
        self.pages.set_page(1)
        self.pages.show()
        self.app.processEvents()
        self.pages._restoring = False
        self.pages._view_key = 'fixture'
        self.pages._remember_view()
        self.events = []
        self.pages.view_changed.connect(lambda: self.events.append(1))
        self.addCleanup(self.close)

    def close(self):
        self.pages.close()
        self.pages.deleteLater()
        self.app.processEvents()

    def test_wheel_ticks_capture_latest_position_without_traversing_the_tree(self):
        from PySide6.QtTest import QTest
        bar = self.pages.playlist_tree.verticalScrollBar()
        before = dict(self.pages._states['fixture'])
        with mock.patch('desktop.usb_device_view.QTreeWidgetItemIterator',
                        side_effect=AssertionError('Scroll traversed the expanded tree')):
            for index in range(1, 101):
                bar.setValue(index)
                self.assertEqual(self.pages._states['fixture']['scroll'], index)
            self.assertEqual(self.events, [])
            QTest.qWait(180)
        self.assertEqual(self.events, [1])
        for key in ('page', 'expanded', 'selected'):
            self.assertEqual(self.pages._states['fixture'][key], before[key])

    def test_explicit_capture_flushes_pending_scroll_before_snapshot_switch_or_shutdown(self):
        from PySide6.QtTest import QTest
        bar = self.pages.playlist_tree.verticalScrollBar()
        bar.setValue(200)
        self.assertTrue(self.pages._view_save_timer.isActive())
        self.pages._remember_view()
        self.assertFalse(self.pages._view_save_timer.isActive())
        self.assertEqual(self.pages._states['fixture']['scroll'], 200)
        self.assertEqual(self.events, [1])
        self.pages._view_key = 'other-device'
        QTest.qWait(180)
        self.assertEqual(self.events, [1])
        self.assertNotIn('other-device', self.pages._states)

    def test_first_scroll_builds_one_complete_state_and_restore_does_not_record(self):
        self.pages._states.clear()
        bar = self.pages.playlist_tree.verticalScrollBar()
        bar.setValue(100)
        self.assertEqual(self.events, [1])
        self.assertEqual(self.pages._states['fixture']['scroll'], 100)
        self.assertEqual(self.pages._states['fixture']['expanded'], ['m3u:Playlists/Fixture.m3u8'])
        self.pages._restoring = True
        bar.setValue(200)
        self.assertEqual(self.pages._states['fixture']['scroll'], 100)
        self.assertFalse(self.pages._view_save_timer.isActive())

    def test_deferred_restore_preserves_both_saved_scroll_positions(self):
        playlist = self.pages.playlist_tree.verticalScrollBar()
        overview = self.pages.overview_scroll.verticalScrollBar()
        self.pages.overview_scroll.widget().setMinimumHeight(3000)
        self.pages.set_page(0)
        self.app.processEvents()
        self.assertGreater(playlist.maximum(), 200)
        self.assertGreater(overview.maximum(), 300)
        self.events.clear()
        self.pages._restoring = True
        playlist.setValue(0)
        overview.setValue(0)
        saved = self.pages._states['fixture']
        saved.update(scroll=200, overview_scroll=300)
        self.pages._restore_view()
        self.pages._restoring = False
        self.app.processEvents()
        self.assertEqual((playlist.value(), overview.value()), (200, 300))
        self.assertEqual((saved['scroll'], saved['overview_scroll']), (200, 300))
        self.assertFalse(self.pages._restoring)
        self.assertFalse(self.pages._view_save_timer.isActive())
        self.assertEqual(self.events, [])

    def queue_restore(self, value=200):
        bar = self.pages.playlist_tree.verticalScrollBar()
        self.assertGreater(bar.maximum(), value)
        self.pages._states['fixture']['scroll'] = value
        self.pages._restoring = True
        self.pages._restore_view()
        self.pages._restoring = False
        return bar

    def test_newer_real_keyboard_scroll_wins_over_queued_restore(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        bar = self.queue_restore()
        QTest.keyClick(bar, Qt.Key_End)
        chosen = bar.value()
        self.assertGreater(chosen, 200)
        self.app.processEvents()
        self.assertEqual(bar.value(), chosen)
        self.assertEqual(self.pages._states['fixture']['scroll'], chosen)

    def test_keyboard_at_existing_boundary_still_retires_queued_restore(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        bar = self.pages.playlist_tree.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.pages._remember_view()
        self.queue_restore()
        chosen = bar.value()
        QTest.keyClick(bar, Qt.Key_End)
        self.assertEqual(bar.value(), chosen)
        self.app.processEvents()
        self.assertEqual(bar.value(), chosen)

    def test_newer_keyboard_selection_and_its_scroll_survive_queued_restore(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        tree = self.pages.playlist_tree
        tree.setCurrentItem(tree.topLevelItem(0).child(0))
        bar = self.queue_restore()
        QTest.keyClick(tree, Qt.Key_End)
        chosen = tree.currentItem()
        chosen_scroll = bar.value()
        self.assertIs(chosen, tree.topLevelItem(0).child(599))
        self.assertGreater(chosen_scroll, 200)
        self.app.processEvents()
        self.assertIs(tree.currentItem(), chosen)
        self.assertEqual(bar.value(), chosen_scroll)

    def test_selection_capture_then_newer_keyboard_scroll_keep_new_state_owner(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        tree = self.pages.playlist_tree
        bar = self.queue_restore()
        old_state = self.pages._states['fixture']
        selected = tree.topLevelItem(0).child(100)
        tree.setCurrentItem(selected)
        self.assertIsNot(self.pages._states['fixture'], old_state)
        QTest.keyClick(bar, Qt.Key_End)
        chosen = bar.value()
        self.assertGreater(chosen, 200)
        self.app.processEvents()
        self.assertIs(tree.currentItem(), selected)
        self.assertEqual(bar.value(), chosen)

    def test_newer_tab_choice_survives_and_cancels_old_scroll_callback(self):
        bar = self.queue_restore()
        self.pages.set_page(0)
        chosen_scroll = bar.value()
        self.app.processEvents()
        self.assertEqual(self.pages.stack.currentIndex(), 0)
        self.assertEqual(bar.value(), chosen_scroll)

    def test_newer_restore_for_same_view_wins_without_tree_walk_at_delivery(self):
        bar = self.queue_restore(200)
        self.queue_restore(400)
        with mock.patch('desktop.usb_device_view.QTreeWidgetItemIterator',
                        side_effect=AssertionError('Deferred restore traversed rows')):
            self.app.processEvents()
        self.assertEqual(bar.value(), 400)

    def test_compatible_layout_value_change_does_not_cancel_saved_restore(self):
        bar = self.queue_restore(200)
        self.pages._restoring = True
        bar.setValue(50)
        self.pages._restoring = False
        self.app.processEvents()
        self.assertEqual(bar.value(), 200)

    def test_real_wheel_gesture_wins_over_pending_restore(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        bar = self.queue_restore(200)
        viewport = self.pages.playlist_tree.viewport()
        position = QPointF(viewport.rect().center())
        wheel = QWheelEvent(position, position, QPoint(), QPoint(0, -120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(viewport, wheel)
        chosen = bar.value()
        self.assertNotEqual(chosen, 200)
        self.app.processEvents()
        self.assertEqual(bar.value(), chosen)

    def test_replaced_state_root_cancels_old_restore_even_with_equal_view_key(self):
        from copy import deepcopy
        bar = self.queue_restore(200)
        self.pages._states = deepcopy(self.pages._states)
        chosen = bar.value()
        self.app.processEvents()
        self.assertEqual(bar.value(), chosen)

    def test_layout_scroll_signal_keeps_frozen_saved_offset(self):
        bar = self.queue_restore(200)
        bar.setValue(50)
        self.assertEqual(self.pages._states['fixture']['scroll'], 50)
        self.app.processEvents()
        self.assertEqual(bar.value(), 200)

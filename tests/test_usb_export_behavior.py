"""CDJ USB connections are passive export destinations, never sync inventories."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from desktop.devices import DeviceFacts
from desktop.usb_device_view import UsbDevicePages, UsbSnapshot
from desktop.workers import DeviceScanWorker
from soundbox.device_profile import DeviceProfile


class PassiveUsbDiscovery(unittest.TestCase):
    def setUp(self):
        self.area = tempfile.TemporaryDirectory()
        self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name)
        self.target = str(self.root)
        self.token = self.root.stat().st_dev
        self.profile = DeviceProfile('generic_usb', 'USB', 'exfat', False, False,
                                     False, False, False)
        self.enterContext(mock.patch('desktop.workers.list_devices', return_value=[('USB', self.target, 400)]))
        self.enterContext(mock.patch('desktop.workers.device_profile', return_value=self.profile))
        self.enterContext(mock.patch('desktop.devices.discovery_needs_retry', return_value=False))

    def test_usb_connection_needs_no_source_capture_or_native_catalog_read(self):
        worker = DeviceScanWorker(object(), defer_playlists=True)
        capture = mock.Mock()
        worker.playlists_requested.connect(capture, Qt.DirectConnection)
        with mock.patch('soundbox.cdj_export.status_hint', side_effect=AssertionError('USB source comparison')), \
                mock.patch('soundbox.cdj_usb.metadata_stamp', side_effect=AssertionError('USB metadata polling')), \
                mock.patch('desktop.usb_device_view.read_native_usb_snapshot', side_effect=AssertionError('Unrequested catalog')):
            worker.run()
        capture.assert_not_called()
        self.assertIsNone(worker.results[0][3])
        self.assertEqual(worker.usb_snapshots, {})

    def test_browser_request_reads_once_and_idle_scan_reuses_even_error_snapshot(self):
        snapshot = UsbSnapshot(self.root, self.token, DeviceFacts(), error='fixture stale catalog')
        worker = DeviceScanWorker(None, known_paths={self.target},
                                  known_mount_tokens={self.target: self.token}, usb_requests={self.target})
        with mock.patch('desktop.usb_device_view.read_native_usb_snapshot', return_value=snapshot) as read:
            worker.run()
        read.assert_called_once()
        idle = DeviceScanWorker(None, known_paths={self.target}, known_mount_tokens={self.target: self.token},
                                usb_views=worker.usb_snapshots)
        with mock.patch('soundbox.cdj_usb.metadata_stamp', side_effect=AssertionError('Idle catalog stat')), \
                mock.patch('desktop.usb_device_view.read_native_usb_snapshot', side_effect=AssertionError('Idle catalog read')):
            idle.run()
        self.assertIs(idle.usb_snapshots[self.target], snapshot)

    def test_cancelled_discovery_stops_before_catalog_or_source_work(self):
        worker = DeviceScanWorker(None, usb_requests={self.target})
        worker.discovered.connect(lambda _: worker.cancel(), Qt.DirectConnection)
        with mock.patch('desktop.usb_device_view.read_native_usb_snapshot') as read:
            worker.run()
        read.assert_not_called()
        self.assertIsNone(worker.results)


class SimpleEject(unittest.TestCase):
    def test_eject_cancels_idle_discovery_then_runs_macos_eject_without_a_final_read(self):
        from desktop.app import MainWindow
        from desktop.device_browser import DeviceBrowserMixin
        from soundbox.device_operations import DeviceCommand,DeviceOperationCoordinator,DeviceSessionIdentity,Phase
        class Signal:
            def __init__(self): self.callbacks = []
            def connect(self, callback): self.callbacks.append(callback)
            def emit(self):
                for callback in self.callbacks: callback()
        scan = SimpleNamespace(finished=Signal(), cancel=mock.Mock(), deleteLater=mock.Mock())
        coordinator = DeviceOperationCoordinator()
        identity=DeviceSessionIdentity('/synthetic/USB',1)
        coordinator.observe(identity)
        command=DeviceCommand(identity,'discover')
        coordinator.begin(command,scan,Phase.DISCOVERING)
        scan.device_command=command
        host = SimpleNamespace(_dev_scan_worker=scan,
            _EJECT_BLOCKING_WORKERS=DeviceBrowserMixin._EJECT_BLOCKING_WORKERS,
            _device_coordinator=coordinator, _stock_view_pending={}, _exporting=False,
            _shutting_down=False, _update_device_action_state=mock.Mock(),
            _pending_device_operation=None, _start_pulse=mock.Mock(), _begin_macos_eject=mock.Mock())
        host._eject = lambda target: DeviceBrowserMixin._eject(host, target)
        with mock.patch('desktop.app.QTimer.singleShot', side_effect=lambda _delay, callback: callback()), \
                mock.patch('soundbox.cdj_usb.read_library', side_effect=AssertionError('Final USB read')), \
                mock.patch('soundbox.cdj_export.verify', side_effect=AssertionError('Eject verification')):
            host._eject('/synthetic/USB')
            scan.cancel.assert_called_once()
            host._begin_macos_eject.assert_not_called()
            self.assertIs(coordinator.state_for(scan).worker,scan)
            self.assertEqual(scan.finished.callbacks, [])
            MainWindow._finish_worker(host, '_dev_scan_worker', scan)
        host._begin_macos_eject.assert_called_once_with('/synthetic/USB')


class UsbPresentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_generic_usb_never_renders_sync_or_pending_status_including_exfat(self):
        pages = UsbDevicePages()
        self.addCleanup(pages.deleteLater)
        profile = SimpleNamespace(kind='generic_usb', label='USB', cdj_export=True, rockbox_export=False)
        snapshot = UsbSnapshot(Path('/synthetic/USB'), 1, DeviceFacts(filesystem_name='exFAT', writable=True))
        for drift in (None, 0, 42):
            pages.set_snapshot(snapshot, name='USB', profile=profile, free=400, drift=drift)
            tree = pages.detail_trees['SoundBox']
            text = '\n'.join(tree.topLevelItem(i).text(column)
                             for i in range(tree.topLevelItemCount()) for column in (0, 1))
            self.assertNotIn('Sync', text)
            self.assertNotIn('pending', text.lower())
            self.assertNotIn('FAT32 required', text)
            self.assertIn('Ready', text)

    def test_usb_labels_ignore_all_drift_values(self):
        from desktop.app import MainWindow
        profile = SimpleNamespace(kind='generic_usb')
        for drift in (None, 0, 42):
            label = MainWindow._device_label(None, 'TEST-1', 1000, drift, 'exfat', profile)
            self.assertNotIn('Sync', label)
            self.assertNotIn('pending', label)
            self.assertIn('TEST-1', label)

    def test_idle_usb_poll_does_not_touch_the_mounted_usb(self):
        from desktop.app import MainWindow
        calls = []
        host = SimpleNamespace(_volume_directory_stamp=10, _device_mount_refresh_pending=False,
            _eject_ready_device='', _device_retry_at=float('inf'), _usb_view_requests=set(),
            _device_profiles={'/synthetic/USB': SimpleNamespace(kind='generic_usb')},
            _refresh_devices=lambda **kwargs: calls.append(kwargs))
        with mock.patch('desktop.app.os.stat', return_value=SimpleNamespace(st_mtime_ns=10)) as stat:
            for _ in range(100):
                MainWindow._poll_devices(host)
        self.assertEqual(calls, [])
        self.assertEqual({call.args[0] for call in stat.call_args_list}, {'/Volumes'})
        host._usb_view_requests.add('/synthetic/USB')
        with mock.patch('desktop.app.os.stat', return_value=SimpleNamespace(st_mtime_ns=10)):
            MainWindow._poll_devices(host)
        self.assertEqual(calls, [{}])

    def completion_host(self, target, snapshot):
        profile = SimpleNamespace(kind='generic_usb', label='USB', cdj_export=True, rockbox_export=False)
        pages = UsbDevicePages()
        self.addCleanup(pages.deleteLater)
        pages.set_snapshot(snapshot, name='USB', profile=profile, free=400, drift=None)
        host = SimpleNamespace(_exporting=True, _cancelling=False,
            _stop_pulse=mock.Mock(), cancel_btn=mock.Mock(), progress=mock.Mock(),
            _sync_cue_editing=mock.Mock(), _flash_status=mock.Mock(),
            _usb_view_cache={target: snapshot}, _usb_view_requests={target},
            _current_device_path=target, _device_mount_tokens={target: 1},
            _current_device_role='', _device_profiles={target:profile},
            _refresh_devices=mock.Mock(side_effect=AssertionError('Completion scanned USB')),
            _update_device_action_state=mock.Mock(), usb_device_pages=pages)
        host._present_usb_device = lambda dev: pages.set_snapshot(host._usb_view_cache[dev],
            name='USB', profile=profile, free=400, drift=None)
        return host

    def test_export_completion_retains_complete_last_good_rows_and_drafts_without_a_usb_read(self):
        from desktop.cdj import CdjDeviceMixin
        from soundbox.cdj_usb import CdjLibrary,CdjPlaylist,CdjSong
        target = '/synthetic/USB'
        song=CdjSong('17','/Contents/old.wav','Old')
        native = CdjLibrary((CdjPlaylist('1', '0', 'Old playlist', False, (('Old', song.path),)),),
                            'Before export', 0, 0, (), 0, (),songs=(song,))
        snapshot = UsbSnapshot(Path(target), 1, DeviceFacts(volume_uuid='fixture'), native=native)
        host = self.completion_host(target, snapshot)
        edit = host.usb_device_pages.controls['device_name']
        edit.setText('Newer unsaved name')
        tree=host.usb_device_pages.playlist_tree
        previous_item=tree.topLevelItem(0)
        previous_item.setExpanded(True)
        tree.setCurrentItem(previous_item.child(0))
        previous_selection=tree.currentItem()
        with mock.patch('desktop.cdj.device_facts', side_effect=AssertionError('Unrequested facts read')), \
                mock.patch.object(host.usb_device_pages.my_settings, 'set_profile',
                                  side_effect=AssertionError('Drafts reset')):
            CdjDeviceMixin._finish_cdj(host, target, None)
        self.assertFalse(host._exporting)
        self.assertTrue(host._usb_view_cache[target].notice)
        self.assertNotIn(target, host._usb_view_requests)
        self.assertIs(host.usb_device_pages.controls['device_name'], edit)
        self.assertEqual(edit.text(), 'Newer unsaved name')
        self.assertEqual(tree.topLevelItemCount(), 1)
        self.assertIs(tree.topLevelItem(0),previous_item)
        self.assertEqual(previous_item.text(0),'Old playlist')
        self.assertTrue(previous_item.isExpanded())
        self.assertIs(tree.currentItem(),previous_selection)
        self.assertNotIn('Reading', tree.topLevelItem(0).text(0))
        self.assertEqual(host.usb_device_pages._songs,{song.path:song})
        self.assertIs(host._usb_view_cache[target].native,native)
        self.assertIn('USB updated',host._usb_view_cache[target].notice)
        host._refresh_devices.assert_not_called()

    def test_notice_keeps_real_catalog_view_state_until_explicit_browsing_reloads_rows(self):
        from desktop.cdj import CdjDeviceMixin
        from soundbox.cdj_usb import CdjLibrary, CdjPlaylist, CdjSong
        target = '/synthetic/USB'
        song = CdjSong('17', '/Contents/track.wav', 'Fixture')
        native = CdjLibrary((CdjPlaylist('1', '0', 'Playlist', False, (('Fixture', song.path),)),),
                            'USB', 0, 0, (), 0, (), songs=(song,))
        snapshot = UsbSnapshot(Path(target), 1, DeviceFacts(volume_uuid='fixture'), native=native)
        host = self.completion_host(target, snapshot)
        pages = host.usb_device_pages
        item = pages.playlist_tree.topLevelItem(0)
        item.setExpanded(True)
        pages.playlist_tree.setCurrentItem(item.child(0))
        pages._remember_view()
        before = dict(pages._states['fixture'])
        CdjDeviceMixin._finish_cdj(host, target, None)
        pages.set_page(1)  # user browses the notice before the read finishes
        self.assertEqual(pages._states['fixture']['expanded'], before['expanded'])
        self.assertEqual(pages._states['fixture']['selected'], before['selected'])
        self.assertEqual(pages._states['fixture']['page'], 1)
        pages.set_snapshot(snapshot, name='USB', profile=SimpleNamespace(kind='generic_usb', cdj_export=True),
                           free=400, drift=None)
        self.assertTrue(pages.playlist_tree.topLevelItem(0).isExpanded())
        self.assertEqual(pages._token(pages.playlist_tree.currentItem()), before['selected'])
        self.assertEqual(pages.stack.currentIndex(), 1)

    def test_failed_cancelled_and_unchanged_exports_retain_snapshot_and_drafts(self):
        from desktop.cdj import CdjDeviceMixin
        target = '/synthetic/USB'
        snapshot = UsbSnapshot(Path(target), 1, DeviceFacts(volume_uuid='fixture'))
        for result, flags in ((ValueError('Preparation failed'), {}), (None, {'unchanged': True}),
                              (None, {'cancelled': True})):
            with self.subTest(result=result, flags=flags):
                host = self.completion_host(target, snapshot)
                with mock.patch('desktop.cdj.QMessageBox.warning'):
                    CdjDeviceMixin._finish_cdj(host, target, result, **flags)
                self.assertIs(host._usb_view_cache[target], snapshot)
                self.assertIs(host.usb_device_pages._snapshot, snapshot)

    def test_source_only_refresh_skips_known_usb_but_user_requests_mounts_and_retries_proceed(self):
        from desktop.app import MainWindow
        from desktop.device_connections import DeviceConnections
        from PySide6.QtWidgets import QWidget
        from soundbox.device_operations import DeviceCommand,DeviceOperationCoordinator,DeviceSessionIdentity,Phase
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        target=str(root);identity=DeviceSessionIdentity(target,root.stat().st_dev)
        host=QWidget();self.addCleanup(host.deleteLater)
        host._device_profiles={target:SimpleNamespace(kind='generic_usb')}
        host._usb_view_requests=set();host._device_retry_at=float('inf')
        host._device_coordinator=DeviceOperationCoordinator();host._device_coordinator.observe(identity)
        writer=object();host._device_coordinator.begin(DeviceCommand(identity,'commit-cdj',domain='cdj'),
                                                     writer,Phase.EXECUTING)
        host._device_mount_tokens={target:identity.mount_token}
        host._usb_device_rows={};host._usb_view_cache={};host._drift_cache={};host._shutting_down=False
        host._state_maintenance=False;host._device_mount_refresh_pending=False;host._eject_ready_device=''
        host._mount_snapshot=((target,identity.mount_token,root.stat().st_ino,'generated'),)
        host._current_device_path=target
        connections=DeviceConnections(host);host._device_connections=connections
        self.addCleanup(connections.close)
        self.addCleanup(host._device_coordinator.finished,writer)
        host._schedule_device_connections=connections.schedule
        host._release_eject_ready=lambda:setattr(host,'_eject_ready_device','')
        host._update_device_action_state=mock.Mock()
        host._on_devices_scanned=mock.Mock()
        # A skipped source refresh never even consults operation/discovery state.
        with mock.patch('desktop.device_connections.DeviceScanWorker', side_effect=AssertionError('Busy USB was probed')), \
                mock.patch.object(connections,'refresh',wraps=connections.refresh) as refresh:
            MainWindow._refresh_devices(host)
            refresh.assert_not_called()
            host._usb_view_requests.add(target)
            MainWindow._refresh_devices(host)
            self.assertEqual(refresh.call_count,1)
            host._usb_view_requests.clear();host._device_retry_at=0
            MainWindow._refresh_devices(host)
            self.assertEqual(refresh.call_count,2)
            host._device_retry_at=float('inf')
            MainWindow._refresh_devices(host,force=True)
            self.assertEqual(refresh.call_count,3)
        self.assertIs(host._device_coordinator.state_for(writer).worker,writer)
        self.assertFalse(connections.discovery);self.assertFalse(connections.reads)

    def test_explicit_usb_tabs_refresh_even_cached_errors_but_internal_restoration_does_not(self):
        from desktop.app import MainWindow
        target = '/synthetic/USB'
        host = SimpleNamespace(device_content_stack=SimpleNamespace(currentIndex=lambda: 2),
            usb_device_pages=SimpleNamespace(stack=SimpleNamespace(count=lambda: 7), set_page=mock.Mock()),
            device_tab_buttons=[mock.Mock() for _ in range(7)], _current_device_path=target,
            _dev_scan_worker=None, _usb_view_requests=set(),
            _usb_view_cache={target: UsbSnapshot(Path(target), 1, DeviceFacts(), error='Old read error')},
            _refresh_devices=mock.Mock())
        MainWindow._set_device_tab(host, 1)
        host._refresh_devices.assert_not_called()
        MainWindow._set_device_tab(host, 1, refresh=True)
        self.assertEqual(host._usb_view_requests, {target})
        host._refresh_devices.assert_called_once()
        # More clicks during the same requested read do not queue duplicate work.
        host._usb_view_requests.clear()
        host._dev_scan_worker = SimpleNamespace(usb_requests={target})
        MainWindow._set_device_tab(host, 1, refresh=True)
        host._refresh_devices.assert_called_once()
        self.assertEqual(host._usb_view_requests, set())

    def test_successful_eject_retires_only_its_own_rows_and_caches_without_scanning(self):
        from desktop.app import MainWindow
        from desktop.device_browser import DeviceBrowserMixin
        from desktop.trees import DEVPATH_ROLE
        from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem
        target, other = '/synthetic/USB', '/synthetic/OTHER'
        tree = QTreeWidget()
        self.addCleanup(tree.deleteLater)
        for path in (target, other):
            item = QTreeWidgetItem(tree, [path]); item.setData(0, DEVPATH_ROLE, path)
        names = ('_device_profiles', '_device_mount_tokens', '_drift_cache', '_usb_device_rows',
                 '_usb_view_cache', '_stock_view_cache', '_stock_catalog_witness_cache',
                 '_stock_view_failures', '_stock_view_pending',
                 '_dual_sync_queue')
        attachment = object()
        coordinator = SimpleNamespace(mounts={target: attachment, other: object()}, disconnect=mock.Mock())
        host = SimpleNamespace(device_tree=tree, _device_coordinator=coordinator,
            _device_export_footer=mock.Mock(),
            _usb_view_requests={target, other}, _stock_view_warming={target, other},
            _current_device_path=target, _stock_snapshot=object(), stack=mock.Mock(),
            _stock_view_callbacks={},
            _set_device_poll_interval=mock.Mock(), _update_device_action_state=mock.Mock(),
            _refresh_devices=mock.Mock(side_effect=AssertionError('Eject caused a device scan')),
            **{name: {target: object(), other: object()} for name in names})
        host.stack.currentIndex.return_value=0
        host._discard_stock_view_callbacks = lambda dev, message: MainWindow._discard_stock_view_callbacks(host,dev,message)
        with mock.patch('desktop.devices.forget_device_mount') as forget, \
                mock.patch('desktop.device_browser.os.stat', side_effect=AssertionError('Eject stat')):
            DeviceBrowserMixin._retire_ejected_device(host, target)
        forget.assert_called_once_with(target)
        coordinator.disconnect.assert_called_once_with(target)
        host._device_export_footer.retire_attachment.assert_called_once_with(attachment)
        self.assertEqual(tree.topLevelItemCount(), 1)
        self.assertEqual(tree.topLevelItem(0).data(0, DEVPATH_ROLE), other)
        for name in names:
            self.assertEqual(set(getattr(host, name)), {other})
        self.assertEqual(host._usb_view_requests, {other})
        self.assertEqual(host._stock_view_warming, {other})
        self.assertEqual(host._current_device_path, '')
        host.stack.setCurrentIndex.assert_not_called()
        host._refresh_devices.assert_not_called()


if __name__ == '__main__':
    unittest.main()

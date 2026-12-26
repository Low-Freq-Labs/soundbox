"""Discovery/read workers retain target exclusion and retry ownership."""
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QWidget

from desktop.device_connections import DeviceConnections
from desktop.devices import DeviceFacts
from desktop.usb_device_view import UsbSnapshot
from soundbox.device_operations import DeviceCommand, DeviceOperationCoordinator, DeviceSessionIdentity, Phase
from soundbox.operation_control import CancellationReason


class ConnectionHost(QWidget):
    def __init__(self,path):
        super().__init__()
        self._shutting_down=False;self._state_maintenance=False
        self._device_coordinator=DeviceOperationCoordinator()
        self._device_mount_refresh_pending=False;self._mount_snapshot=((str(path),1,1,'generated'),)
        self._usb_device_rows={};self._device_mount_tokens={str(path):path.stat().st_dev}
        self._device_profiles={str(path):SimpleNamespace(kind='generic_usb',has_stock_ipod=False)}
        self._drift_cache={};self._usb_view_requests=set();self._usb_view_cache={}
        self._current_device_path=str(path);self.scans=[];self.presentations=[]
    def _on_devices_scanned(self, rows, *, mount_tokens):
        self.scans.append((rows, mount_tokens))
        self._usb_device_rows = {path: (name, free, drift, profile)
                                 for name, path, free, drift, profile in rows}
        self._device_profiles = {row[1]: row[4] for row in rows}
        for _name, path, _free, _drift, _profile in rows:
            token = mount_tokens.get(path, 0)
            if token:
                self._device_mount_tokens[path] = token
                self._device_coordinator.observe(DeviceSessionIdentity(path, token))
    def _present_usb_device(self,path):self.presentations.append(path)
    def _update_device_action_state(self):pass


class IndependentDeviceConnections(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        area=self.enterContext(tempfile.TemporaryDirectory());self.path=Path(area)/'USB';self.path.mkdir()
        self.host=ConnectionHost(self.path);self.connections=DeviceConnections(self.host)
        self.identity=DeviceSessionIdentity(str(self.path),self.path.stat().st_dev)
        self.host._device_coordinator.observe(self.identity)
        self.addCleanup(self.dispose)

    def dispose(self):
        self.connections.close();self.connections.tasks.join()
        self.host.close();self.host.deleteLater();self.app.processEvents()

    def until(self,predicate):
        deadline=monotonic()+3
        while not predicate():
            self.app.processEvents();self.assertLess(monotonic(),deadline);sleep(.001)

    def test_write_failure_suspends_only_failed_attachment_probes_until_remount(self):
        path = str(self.path)
        self.host._ipod_write_failures = {path: self.identity}
        with mock.patch.object(self.connections, '_start_probe') as start:
            self.connections.refresh()
            self.connections.refresh()
            start.assert_not_called()
            self.assertFalse(self.host._device_coordinator.owned(path))
            self.host._device_coordinator.disconnect(path)
            replacement = DeviceSessionIdentity(path, self.identity.mount_token)
            self.host._device_coordinator.observe(replacement)
            self.connections.refresh()
            start.assert_called_once_with(path, self.host._mount_snapshot[0][1:])

    def test_connection_probe_claim_blocks_writer_until_real_join(self):
        entered=Event();release=Event();self.addCleanup(release.set)
        def probe(**_kwargs):
            entered.set()
            if not release.wait(3):raise AssertionError('Generated probe not released')
            return []
        with mock.patch('desktop.devices.list_devices',side_effect=probe), \
                mock.patch('desktop.devices.discovery_needs_retry',return_value=False):
            self.connections._discover();self.assertTrue(entered.wait(1))
            try:
                with self.assertRaises(RuntimeError):
                    self.host._device_coordinator.begin(DeviceCommand(self.identity,'commit-cdj',domain='cdj'),
                        object(),Phase.EXECUTING,independent=True)
            finally:release.set()
            self.until(lambda:self.connections.tasks.pending==0)
        worker=object()
        self.host._device_coordinator.begin(DeviceCommand(self.identity,'commit-cdj',domain='cdj'),
            worker,Phase.EXECUTING,independent=True)
        self.host._device_coordinator.finished(worker)

    def test_busy_mount_removal_revokes_export_without_probing_busy_volume(self):
        coordinator=self.host._device_coordinator;worker=object()
        state=coordinator.begin(DeviceCommand(self.identity,'commit-cdj',domain='cdj'),worker,
                                Phase.EXECUTING,independent=True)
        self.host._usb_device_rows[str(self.path)]=('USB',100,None,self.host._device_profiles[str(self.path)])
        from desktop.app import MainWindow
        self.host._on_volume_mount_changed=lambda:self.connections.schedule()
        with mock.patch('desktop.app.mounted_volume_snapshot',return_value=()), \
                mock.patch('desktop.devices.list_devices',return_value=[]), \
                mock.patch('desktop.devices.discovery_needs_retry',return_value=False):
            MainWindow._poll_mount_table(self.host)
            self.until(lambda:self.connections.tasks.pending==0)
        self.assertTrue(state.cancellation.is_set())
        self.assertEqual(state.cancellation.reason,CancellationReason.DISCONNECTED)
        self.assertNotIn(str(self.path),coordinator.mounts)
        self.assertFalse(any(row[1]==str(self.path) for rows,_tokens in self.host.scans for row in rows))
        coordinator.finished(worker)

    def test_transient_read_error_retains_good_snapshot_and_schedules_retry(self):
        path=str(self.path);facts=DeviceFacts(volume_uuid='fixture',capacity_bytes=1000,writable=True)
        previous=UsbSnapshot(self.path,self.identity.mount_token,facts)
        self.host._usb_view_cache[path]=previous;self.host._usb_view_requests.add(path)
        failed=UsbSnapshot(self.path,self.identity.mount_token,facts,error='Generated transient read')
        with mock.patch('desktop.devices.device_facts',return_value=facts), \
                mock.patch('desktop.devices.device_target_profile',return_value=self.host._device_profiles[path]), \
                mock.patch('desktop.usb_device_view.read_native_usb_snapshot',return_value=failed) as read:
            self.connections.schedule();self.until(lambda:self.connections.tasks.pending==0)
            self.assertEqual(read.call_count,1)
        retained=self.host._usb_view_cache[path]
        self.assertEqual(retained.facts,previous.facts)
        self.assertIn('transient',retained.refresh_status)
        self.assertIn(path,self.host._usb_view_requests)
        self.assertTrue(self.connections.retry.isActive())

    def test_remount_during_read_cannot_replace_new_attachments_cached_snapshot(self):
        entered=Event();release=Event();self.addCleanup(release.set)
        path=str(self.path);facts=DeviceFacts(volume_uuid='old')
        old=UsbSnapshot(self.path,self.identity.mount_token,facts)
        newer=UsbSnapshot(self.path,self.identity.mount_token+1,DeviceFacts(volume_uuid='new'))
        def read(*_args):
            entered.set()
            if not release.wait(3):raise AssertionError('Generated read not released')
            return old
        with mock.patch('desktop.devices.device_facts',return_value=facts), \
                mock.patch('desktop.devices.device_target_profile',return_value=self.host._device_profiles[path]), \
                mock.patch('desktop.usb_device_view.read_native_usb_snapshot',side_effect=read):
            self.host._usb_view_requests.add(path);self.connections.schedule()
            self.assertTrue(entered.wait(1))
            self.host._device_coordinator.observe(DeviceSessionIdentity(path,self.identity.mount_token+1))
            self.host._usb_view_cache[path]=newer
            release.set();self.until(lambda:self.connections.tasks.pending==0)
        self.assertIs(self.host._usb_view_cache[path],newer)

    def _second_mount(self):
        second = self.path.parent / 'SECOND'
        second.mkdir()
        self.host._mount_snapshot += ((str(second), 2, 2, 'second-generated'),)
        return second

    def _probe_services(self, discover):
        from soundbox.device_profile import DeviceProfile
        profile = DeviceProfile('generic_usb', 'USB', 'msdos', False, False, False, False, False)
        self.enterContext(mock.patch('desktop.devices.list_devices', side_effect=discover))
        self.enterContext(mock.patch('desktop.devices.discovery_needs_retry', return_value=False))
        self.enterContext(mock.patch('desktop.workers.device_profile', return_value=profile))
        self.enterContext(mock.patch('desktop.workers.device_facts', return_value=DeviceFacts()))

    def test_repeated_ipod_scans_reuse_only_device_input_until_a_writer_or_source_change(self):
        from soundbox import engine
        from soundbox.device_profile import DeviceProfile
        from soundbox.library import Library
        path = str(self.path)
        state = self.path / '.soundbox'
        state.mkdir()
        (state / 'manifest.json').write_bytes(b'{"playlists": {}}')
        profile = DeviceProfile('rockbox', 'Rockbox', 'msdos', True, False, True, False, False)
        self.host._device_profiles[path] = profile
        self.host._usb_device_rows[path] = ('Rockbox', 100, 0, profile)
        self.host.lib = Library({}, [], self.path.parent / 'generated.xml')
        self.host._provide_device_scan_playlists = lambda worker: worker.provide_playlists(
            [], lib=self.host.lib, artist_overrides={}, title_overrides={})
        self._probe_services(lambda **_: [('Rockbox', path, 100)])
        self.enterContext(mock.patch('desktop.workers.device_profile', return_value=profile))
        snapshot = UsbSnapshot(self.path, self.identity.mount_token, DeviceFacts())
        self.enterContext(mock.patch('desktop.usb_device_view.read_usb_snapshot', return_value=snapshot))
        def refresh():
            self.connections.refresh()
            self.until(lambda: self.connections.tasks.pending == 0)
        with mock.patch.object(engine, 'capture_device_drift_manifest',
                               wraps=engine.capture_device_drift_manifest) as read, \
                mock.patch.object(engine, 'device_drift', wraps=engine.device_drift) as compare:
            refresh()
            refresh()
            self.assertEqual((read.call_count, compare.call_count), (1, 2))
            owner = object()
            coordinator = self.host._device_coordinator
            other_path = str(self.path.parent / 'another')
            other = DeviceSessionIdentity(other_path, 2)
            coordinator.observe(other)
            epoch = coordinator.observation_epoch(path)
            coordinator.begin(DeviceCommand(other, 'export'), owner, Phase.EXECUTING)
            self.assertEqual(coordinator.observation_epoch(path), epoch)
            coordinator.finished(owner)
            coordinator.disconnect(other_path)
            coordinator.begin(DeviceCommand(self.identity, 'export'), owner, Phase.EXECUTING)
            refresh()
            self.assertEqual(compare.call_count, 2)
            coordinator.finished(owner)
            refresh()
            self.assertEqual(read.call_count, 2)
            self.host.lib = Library({}, [], self.path.parent / 'different.xml')
            refresh()
            self.assertEqual((read.call_count, compare.call_count), (3, 4))

    def test_initial_catalog_precedes_first_row_and_idle_poll_reuses_it(self):
        path = str(self.path)
        self.host._device_coordinator.disconnect(path)
        self.host._device_profiles.clear()
        self._probe_services(lambda **_: [('USB', path, 100)])
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        snapshot = UsbSnapshot(self.path, self.identity.mount_token, DeviceFacts(volume_uuid='test'))

        def read(*_args):
            entered.set()
            if not release.wait(3):
                raise AssertionError('Held initial read timed out')
            return snapshot

        with mock.patch('desktop.usb_device_view.read_native_usb_snapshot', side_effect=read) as reader:
            self.connections.refresh()
            self.assertTrue(entered.wait(1))
            self.assertNotIn(path, self.host._usb_device_rows)
            release.set()
            self.until(lambda: self.connections.tasks.pending == 0)
            self.assertIn(path, self.host._usb_device_rows)
            self.assertIs(self.host._usb_view_cache[path], snapshot)
            self.connections.refresh()
            self.until(lambda: self.connections.tasks.pending == 0)
            reader.assert_called_once()

    def test_fast_mount_publishes_and_admits_its_writer_before_slow_mount_joins(self):
        second = self._second_mount()
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        calls = []
        def discover(*, only_paths, skip_paths=()):
            self.assertEqual(len(only_paths), 1)
            path = next(iter(only_paths))
            calls.append(path)
            if path == str(self.path):
                entered.set()
                if not release.wait(3):
                    raise AssertionError('Generated slow probe was never released')
            return [(Path(path).name, path, 123)]
        self._probe_services(discover)
        self.host._device_mount_refresh_pending = True
        self.connections.schedule()
        self.assertTrue(entered.wait(1))
        self.until(lambda:any(row[1] == str(second) for rows, _tokens in self.host.scans for row in rows))
        coordinator = self.host._device_coordinator
        self.assertIn(str(self.path), coordinator.probe_claims)
        self.assertNotIn(str(second), coordinator.probe_claims)
        self.assertEqual(self.connections.tasks.pending, 1)
        identity = coordinator.mounts[str(second)]
        writer = object()
        state = coordinator.begin(DeviceCommand(identity, 'commit-cdj', domain='cdj'), writer,
                                  Phase.EXECUTING, independent=True)
        self.connections.schedule()
        self.assertEqual(calls.count(str(second)), 1)
        self.assertFalse(state.cancellation.is_set())
        release.set()
        self.until(lambda:self.connections.tasks.pending == 0)
        first_publication = next(index for index, (rows, _tokens) in enumerate(self.host.scans)
                                 if any(row[1] == str(second) for row in rows))
        self.assertTrue(all(any(row[1] == str(second) for row in rows)
                            for rows, _tokens in self.host.scans[first_publication:]))
        coordinator.finished(writer)

    def test_new_status_refresh_reprobes_healthy_sibling_while_slow_owner_remains_held(self):
        second = self._second_mount()
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        calls = []
        def discover(*, only_paths, skip_paths=()):
            path = next(iter(only_paths))
            calls.append(path)
            if path == str(self.path):
                entered.set()
                if not release.wait(3):
                    raise AssertionError('Generated slow status probe was never released')
            return [(Path(path).name, path, 100 + calls.count(path))]
        self._probe_services(discover)
        self.host._device_mount_refresh_pending = True
        self.connections.schedule()
        self.assertTrue(entered.wait(1))
        self.until(lambda:str(second) in self.host._usb_device_rows
                   and str(second) not in self.connections.discovery)
        held = self.connections.discovery[str(self.path)]
        self.assertEqual(self.host._usb_device_rows[str(second)][1], 101)
        for _ in range(3):
            self.connections.schedule()
            self.app.processEvents()
        self.assertEqual(calls.count(str(second)), 1, 'Internal continuations must not spin a fresh probe')
        self.connections.refresh()
        self.until(lambda:calls.count(str(second)) == 2 and str(second) not in self.connections.discovery)
        self.assertIs(self.connections.discovery[str(self.path)], held)
        self.assertTrue(held.isRunning())
        self.assertEqual(self.host._usb_device_rows[str(second)][1], 102, 'The new pass must publish fresh facts')
        self.assertNotIn(str(second), self.host._device_coordinator.probe_claims)
        for _ in range(3):
            self.connections.schedule()
            self.app.processEvents()
        self.assertEqual(calls.count(str(second)), 2)
        release.set()
        self.until(lambda:self.connections.tasks.pending == 0)
        self.assertEqual(self.host._usb_device_rows[str(second)][1], 102)

    def test_failed_slow_probe_keeps_successful_sibling_and_releases_only_its_claim(self):
        second = self._second_mount()
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        def discover(*, only_paths, skip_paths=()):
            path = next(iter(only_paths))
            if path == str(self.path):
                entered.set()
                if not release.wait(3):
                    raise AssertionError('Generated failing probe was never released')
                raise OSError('Generated unreadable volume')
            return [('Healthy', path, 321)]
        self._probe_services(discover)
        self.host._device_mount_refresh_pending = True
        self.connections.schedule()
        self.assertTrue(entered.wait(1))
        self.until(lambda:any(row[1] == str(second) for rows, _tokens in self.host.scans for row in rows))
        identity = self.host._device_coordinator.mounts[str(second)]
        release.set()
        self.until(lambda:self.connections.tasks.pending == 0)
        self.assertNotIn(str(self.path), self.host._device_coordinator.probe_claims)
        self.assertIn(str(self.path), self.connections._probe_retry_at)
        self.assertNotIn(str(second), self.connections._probe_retry_at)
        self.assertTrue(any(row[1] == str(second) for row in self.host.scans[-1][0]))
        writer = object()
        self.host._device_coordinator.begin(DeviceCommand(identity, 'commit-cdj', domain='cdj'), writer,
                                            Phase.EXECUTING, independent=True)
        self.host._device_coordinator.finished(writer)

    def test_removing_held_probe_does_not_cancel_or_invalidate_healthy_sibling(self):
        second = self._second_mount()
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        def discover(*, only_paths, skip_paths=()):
            path = next(iter(only_paths))
            if path == str(self.path):
                entered.set()
                if not release.wait(3):
                    raise AssertionError('Generated removed probe was never released')
            return [(Path(path).name, path, 123)]
        self._probe_services(discover)
        self.host._device_mount_refresh_pending = True
        self.connections.schedule()
        self.assertTrue(entered.wait(1))
        self.until(lambda:any(row[1] == str(second) for rows, _tokens in self.host.scans for row in rows))
        worker = self.connections.discovery[str(self.path)]
        self.host._mount_snapshot = (self.host._mount_snapshot[1],)
        self.connections.schedule()
        self.assertTrue(worker.cancellation.is_set())
        self.assertEqual(worker.cancellation.reason, CancellationReason.DISCONNECTED)
        self.assertIn(str(self.path), self.host._device_coordinator.probe_claims,
                      'Removed readers retain their own exclusion until actual join')
        release.set()
        self.until(lambda:self.connections.tasks.pending == 0)
        self.assertTrue(any(row[1] == str(second) for row in self.host.scans[-1][0]))
        self.assertFalse(any(row[1] == str(self.path) for row in self.host.scans[-1][0]))

    def test_aggregate_five_device_admission_retains_busy_mount_and_fills_a_nonexternal_slot(self):
        extra = []
        for index in range(6):
            path = self.path.parent / f'CAP-{index}'
            path.mkdir()
            extra.append(path)
            self.host._mount_snapshot += ((str(path), index + 30, index + 30,
                                          f'/dev/disk{index + 30}s1'),)
        coordinator = self.host._device_coordinator
        writer = object()
        state = coordinator.begin(DeviceCommand(self.identity, 'commit-cdj', domain='cdj'), writer,
                                  Phase.EXECUTING, independent=True)
        self.addCleanup(lambda:coordinator.finished(writer))
        calls = []
        def discover(*, only_paths, skip_paths=()):
            self.assertEqual(len(only_paths), 1)
            path = next(iter(only_paths))
            calls.append(path)
            self.assertIn(str(self.path), skip_paths)
            return [] if path == str(extra[0]) else [(Path(path).name, path, 123)]
        self._probe_services(discover)
        self.host._device_mount_refresh_pending = True
        self.connections.schedule()
        self.until(lambda:self.connections.tasks.pending == 0
                   and not self.host._device_mount_refresh_pending)
        expected = {str(self.path), *(str(path) for path in extra[1:5])}
        self.assertEqual(set(self.host._usb_device_rows), expected)
        self.assertEqual(set(calls), {str(path) for path in extra[:5]})
        self.assertEqual(len(self.host._usb_device_rows), 5)
        self.assertFalse(state.cancellation.is_set())
        self.assertIs(coordinator.state_for(writer), state)
        self.assertNotIn(str(extra[-1]), coordinator.mounts)


class IdleRootConnectionIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests import test_ipod_target_integration as support
        support.NativeTargetIntegration.setUpClass()

    @classmethod
    def tearDownClass(cls):
        from tests import test_ipod_target_integration as support
        support.NativeTargetIntegration.tearDownClass()

    def test_idle_root_refresh_allows_B_actual_native_export_before_failed_A_probe_joins(self):
        from tests import test_ipod_target_integration as support
        case = support.NativeTargetIntegration()
        case.setUp()
        self.addCleanup(case.doCleanups)
        first, second = case.paths
        entered, release = Event(), Event()
        case.releases.append(release)
        calls = []
        def discovered(*, only_paths, skip_paths=()):
            self.assertEqual(len(only_paths), 1)
            path = next(iter(only_paths))
            calls.append(path)
            if path == first:
                entered.set()
                if not release.wait(8):
                    raise AssertionError('Generated first connection was never released')
                raise OSError('Generated unavailable first connection')
            return [(Path(path).name, path, case.facts[path].free_bytes)]
        case.window._mount_snapshot = tuple((path, index, index, 'generated')
                                            for index, path in enumerate(case.paths, 1))
        case.window._device_mount_refresh_pending = True
        with mock.patch('desktop.devices.list_devices', side_effect=discovered), \
                mock.patch('desktop.devices.discovery_needs_retry', return_value=False):
            case.window._isolated = False
            try:
                support._REAL_DEVICE_REFRESH(case.window, force=True)
            finally:
                case.window._isolated = True
            self.assertTrue(entered.wait(1))
            connections = vars(case.window)['_device_connections']
            case.until(lambda:second in case.window._stock_view_cache
                       and second not in case.window._device_coordinator.probe_claims
                       and case.manager.get(second)._stock_view_worker is None)
            self.assertIn(first, case.window._device_coordinator.probe_claims)
            case.window._begin_stock_ipod_sync(second, [case.fixture.playlist])
            target = case.manager.get(second)
            case.until(lambda:target.request is None and not target.busy and target.result is not None)
            self.assertNotIsInstance(target.result, Exception, case.messages)
            self.assertEqual(target.result.copied_tracks, 1)
            self.assertEqual(connections.tasks.pending, 1)
            self.assertEqual(calls.count(second), 1)
            database = Path(second) / 'iPod_Control/iTunes/iTunesDB'
            committed = database.read_bytes()
            release.set()
            case.until(lambda:connections.tasks.pending == 0)
        self.assertEqual(database.read_bytes(), committed)
        self.assertIn(second, case.window._usb_device_rows)
        self.assertNotIn(second, connections._probe_retry_at)

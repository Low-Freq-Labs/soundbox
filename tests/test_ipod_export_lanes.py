"""Independent generated native target owners; no mounted devices or live state."""
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
import tempfile
from unittest import mock

from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget

from desktop.ipod_exports import IpodExports
from desktop.workers import OneShotTask
from soundbox.device_operations import DeviceSessionIdentity, DeviceOperationCoordinator
from soundbox.operation_control import OperationCancelled, checkpoint


class _NativeFixture:
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.host = host = QWidget()
        host._device_coordinator = DeviceOperationCoordinator()
        host._device_mount_tokens = {}
        host._device_profiles = {}
        host._stock_view_cache = {}
        host._current_device_path = ''
        host._current_device_role = ''
        host._shutting_down = False
        host._state_maintenance = False
        host._update_device_action_state = mock.Mock()
        host._status_footer_layout = QHBoxLayout(host)
        host._legacy_status_panel = QWidget(host)
        host._status_footer_layout.addWidget(host._legacy_status_panel)
        host.lib = SimpleNamespace(source=Path('/generated/source'), source_kind='fixture', source_library_id='library')
        host._usb_format_device = ''
        host._usb_format_volumes = ()
        self.manager = IpodExports(host)
        self.releases = []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for event in self.releases:
            event.set()
        self.manager.close()
        self.manager.drain()
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()

    def target(self, path):
        directory = self.root / Path(path).name
        directory.mkdir(exist_ok=True)
        path = str(directory)
        identity = DeviceSessionIdentity(path, directory.stat().st_dev)
        self.host._device_coordinator.observe(identity)
        self.host._device_mount_tokens[path] = identity.mount_token
        self.host._device_profiles[path] = SimpleNamespace(kind='stock_ipod')
        return self.manager.get(path)

    def until(self, predicate):
        deadline = monotonic() + 4
        while not predicate():
            self.app.processEvents()
            self.assertLess(monotonic(), deadline, 'Generated native owner did not settle')
            sleep(.001)
        self.app.processEvents()

    def start(self, target, completed):
        entered, release = Event(), Event()
        self.releases.append(release)
        def operation():
            entered.set()
            if not release.wait(3):
                raise AssertionError('Generated native worker was never released')
            checkpoint()
            return 'generated-success'
        worker = OneShotTask(operation)
        target._stock_commit_worker = worker
        worker.finished.connect(lambda: target._finish_device_result_worker(
            '_stock_commit_worker', worker, lambda result: completed.append(result)))
        target._start_device_worker(worker, target.path, 'commit')
        return entered, release, worker

class NativeTargetLanes(_NativeFixture, unittest.TestCase):
    def test_two_native_targets_run_together_and_one_cancel_does_not_stop_the_other(self):
        first = self.target('/generated/IPOD-A')
        second = self.target('/generated/IPOD-B')
        a, b = [], []
        entered_a, release_a, worker_a = self.start(first, a)
        entered_b, release_b, worker_b = self.start(second, b)
        self.until(lambda: entered_a.is_set() and entered_b.is_set())
        self.assertIs(first._device_coordinator.active.worker, worker_a)
        self.assertIs(second._device_coordinator.active.worker, worker_b)
        self.assertEqual(len(self.host._device_coordinator.operations), 2)
        self.assertIsNone(self.host._device_coordinator.primary)
        first._device_coordinator.cancel(worker=worker_a)
        self.assertTrue(worker_a.cancellation.is_set())
        self.assertFalse(worker_b.cancellation.is_set())
        release_a.set()
        self.until(lambda: bool(a))
        self.assertIsInstance(a[0], OperationCancelled)
        self.assertIs(second._device_coordinator.active.worker, worker_b)
        release_b.set()
        self.until(lambda: bool(b))
        self.assertEqual(b, ['generated-success'])
        self.assertFalse(self.host._device_coordinator.operations)

    def test_target_fields_and_callbacks_do_not_overwrite_other_target_or_root(self):
        first = self.target('/generated/IPOD-A')
        second = self.target('/generated/IPOD-B')
        root_marker = object()
        self.host._dual_sync_queue = {'root': root_marker}
        second._dual_sync_queue[second.path] = ['retained']
        first._dual_sync_queue[first.path] = ['cancelled']
        first._set_status_text('First only')
        second._set_status_text('Second only')
        first._dual_sync_queue.clear()
        self.assertEqual(second._dual_sync_queue, {second.path: ['retained']})
        self.assertEqual(second.status_label.text(), 'Second only')
        self.assertEqual(self.host._dual_sync_queue, {'root': root_marker})
        self.assertNotIn('_stock_commit_worker', vars(self.host))

    def test_same_path_new_attachment_keeps_old_callbacks_on_the_old_owner(self):
        first = self.target('/generated/IPOD-A')
        old_results = []
        entered, release, worker = self.start(first, old_results)
        self.until(entered.is_set)
        self.host._device_coordinator.disconnect(first.path)
        self.host._device_coordinator.observe(DeviceSessionIdentity(first.path, first.identity.mount_token))
        replacement = self.manager.get(first.path)
        replacement._set_status_text('Replacement Ready')
        release.set()
        self.until(lambda: first._stock_commit_worker is None)
        self.assertEqual(old_results, [])
        self.assertEqual(replacement.status_label.text(), 'Replacement Ready')
        self.assertIsNone(replacement._device_coordinator.active)


class _CanonicalAdmission:
    def __init__(self, host):
        self.host = host
        self.accepted = []

    def submit(self, replacements, removals, committed, failed, *, current):
        self.accepted.append((replacements, removals, committed, failed, current))
        return True

    def publish(self):
        replacements, removals, committed, _failed, current = self.accepted.pop(0)
        if not current():
            raise AssertionError('Generated source admission unexpectedly lost its owner')
        for path, value in replacements.items():
            container = self.host.settings
            for key in path[1:-1]:
                container = container.setdefault(key, {})
            container[path[-1]] = value
        for path in removals:
            self.host.settings[path[1]].pop(path[2], None)
        committed()


class NativeIntentionCustody(_NativeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        from soundbox.library import Library, Playlist, Track
        self.track = Track('song', 'Original', 'Artist', (self.root / 'song.wav').as_uri(),
                           source_native_id='song-native', source_uuid='song-uuid')
        self.playlist = Playlist('Original', [], ['song'], pid='playlist-native')
        self.host.lib = Library({'song': self.track}, [self.playlist], self.root / 'source.db',
                                source_kind='rekordbox-db', source_library_id='source-id')
        self.host.lib.source_playlist_catalog = {'nodes': [dict(ID='playlist-native', UUID='playlist-uuid', rb_local_deleted=0)]}
        self.host.settings = {}
        self.host._state_committer = _CanonicalAdmission(self.host)
        self.host._export_playlists = lambda: [self.playlist]
        self.target_owner = self.target('/generated/IPOD-CUSTODY')
        self.host._stock_view_cache[self.target_owner.path] = (SimpleNamespace(identity_key='observed-native-id'), None)
        self.facts = SimpleNamespace(volume_uuid='stable-volume', writable=True)
        self.patch = self.enterContext(mock.patch('desktop.ipod_exports.device_facts', return_value=self.facts))

    def capture(self):
        return SimpleNamespace(require_current=mock.Mock(), source=(str(self.host.lib.source), 'rekordbox-db', 'source-id'),
            manifest_profile='stock', selection=b'[{"name":"Original","folder_path":[],"keys":["song"],"pid":"playlist-native"}]',
            playlist_bindings=(('playlist-native', 'playlist-uuid'),),
            track_bindings=(('song', self.track.native_id, self.track.source_uuid, str(self.track.path), str(self.track.native_path)),))

    def test_engine_continuation_waits_for_durable_request_and_zero_song_cancel_retains_it(self):
        from desktop.ipod_exports import PENDING
        target = self.target_owner
        continued = []
        target._admit_intention(self.capture(), lambda: continued.append('engine'))
        self.assertEqual(continued, [])
        self.assertNotIn(PENDING, self.host.settings)
        self.assertTrue(target.busy)
        target.cancel()
        self.host._state_committer.publish()
        self.assertEqual(continued, [])
        records = self.host.settings[PENDING]
        self.assertEqual(len(records), 1)
        record = next(iter(records.values()))
        self.assertEqual(record['selection'][0]['keys'], ['song'])
        self.assertTrue(self.manager.needs_sync(target.path))
        self.host._device_coordinator.disconnect(target.path)
        self.host._device_coordinator.observe(DeviceSessionIdentity(target.path, target.identity.mount_token))
        self.assertTrue(self.manager.needs_sync(target.path))

    def test_later_explicit_sync_uses_current_membership_with_exact_native_identity(self):
        from desktop.ipod_exports import PENDING
        target = self.target_owner
        target._admit_intention(self.capture(), lambda: None)
        self.host._state_committer.publish()
        frozen = next(iter(self.host.settings[PENDING].values()))
        self.playlist.keys = ['newer-song', 'song', 'newer-song']
        resumed = self.manager.resume_selection(target.path)
        self.assertEqual(resumed[0].keys, ['newer-song', 'song', 'newer-song'])
        self.assertEqual(frozen['selection'][0]['keys'], ['song'])
        self.host.lib.source_playlist_catalog['nodes'][0]['UUID'] = 'foreign-native-uuid'
        with self.assertRaisesRegex(ValueError, 'identity changed'):
            self.manager.resume_selection(target.path)


    def test_successful_current_sync_ack_retires_only_exact_superseded_requests(self):
        from desktop.ipod_exports import PENDING
        target = self.target_owner
        target._admit_intention(self.capture(), lambda: None)
        self.host._state_committer.publish()
        first = target._custody_id
        self.manager.finished(target)
        target._admit_intention(self.capture(), lambda: None)
        self.host._state_committer.publish()
        second = target._custody_id
        self.assertNotEqual(first, second)
        self.assertEqual(target._custody_record['supersedes'][0]['id'], first)
        target._ack_intention()
        self.assertEqual(len(self.host.settings[PENDING]), 2)
        self.host._state_committer.publish()
        self.assertEqual(self.host.settings[PENDING], {})

    def test_retained_catalog_bindings_do_not_keep_or_ack_unrequested_playlists(self):
        from desktop.ipod_exports import PENDING
        target = self.target_owner
        capture = self.capture()
        capture.playlist_bindings += (('retained', 'retained-uuid'),)
        target._admit_intention(capture, lambda: None)
        self.host._state_committer.publish()
        first = target._custody_id
        self.manager.finished(target)
        other = self.capture()
        other.selection = other.selection.replace(b'playlist-native', b'retained')
        other.playlist_bindings = capture.playlist_bindings
        target._admit_intention(other, lambda: None)
        self.host._state_committer.publish()
        unrelated = target._custody_id
        self.assertEqual(target._custody_record['supersedes'], [])
        self.manager.finished(target)
        target._admit_intention(capture, lambda: None)
        self.host._state_committer.publish()
        self.assertEqual([row['id'] for row in target._custody_record['supersedes']], [first])
        target._ack_intention()
        self.host._state_committer.publish()
        self.assertEqual(set(self.host.settings[PENDING]), {unrelated})

    def test_custom_request_uses_durable_registry_id_across_source_rename(self):
        from desktop.ipod_exports import PENDING
        from desktop.browser_columns import KEY
        from soundbox.library import Playlist
        self.host.custom = {'Local': ['song']}
        self.host._view_playlist = lambda _view: None
        local = Playlist('Local', [], ['song'])
        self.host._export_playlists = lambda: [local]
        capture = self.capture()
        capture.selection = b'[{"name":"Local","folder_path":[],"keys":["song"]}]'
        capture.playlist_bindings = ()
        self.target_owner._admit_intention(capture, lambda: None)
        self.host._state_committer.publish()
        record = next(iter(self.host.settings[PENDING].values()))
        _key, namespace, identity = record['local_playlist_bindings'][0]
        self.assertEqual(self.host.settings[KEY]['local_ids'][namespace]['Local'], identity)
        self.host.settings[KEY]['local_ids'][namespace]['Renamed'] = self.host.settings[KEY]['local_ids'][namespace].pop('Local')
        self.host.custom = {'Renamed': ['song', 'newer-song']}
        local.name = 'Renamed'
        local.keys = ['song', 'newer-song']
        resumed = self.manager.resume_selection(self.target_owner.path)
        self.assertEqual(resumed[0].name, 'Renamed')
        self.assertEqual(resumed[0].keys, ['song', 'newer-song'])

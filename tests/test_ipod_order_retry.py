"""A failed order Save preserves the user's exact arrangement for Retry."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from desktop.app import MainWindow
from desktop.stock_device_view import StockIpodPages
from desktop.stock_playlist_order import OrderRequest, _failed
from tests.test_stock_first_export_actions import FAVORITES, snapshot


class IpodOrderRetry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.pages = StockIpodPages()
        self.addCleanup(self.pages.deleteLater)
        self.snapshot = snapshot(*(replace(FAVORITES, playlist_id=identity, title=name)
            for identity, name in ((11, 'First'), (22, 'Second'), (33, 'Third'))))
        self.pages.set_snapshot(self.snapshot)
        self.pages.set_page(2)
        self.saved = []
        self.pages.playlist_order_requested.connect(self.saved.append)
        self.order = ('33', '11', '22')
        self.pages._drop_playlist_order(self.order)
        self.pages._save_playlist_order()
        self.token = self.pages.playlist_order_token
        self.host = SimpleNamespace(stock_ipod_pages=self.pages,
            _device_coordinator=SimpleNamespace(active=None), _exporting=True, _cancelling=False,
            _shutting_down=False, _stop_pulse=mock.Mock(), progress=mock.Mock(), cancel_btn=mock.Mock(),
            _update_device_action_state=mock.Mock(), _flash_status=mock.Mock(),
            _playlist_order_drop=(str(self.snapshot.target), self.token))

    def assert_retryable(self):
        self.assertEqual(self.pages._managed_playlist_order(), self.order)
        self.assertEqual(self.pages._draft_playlist_order, self.order)
        self.assertIsNone(self.pages._pending_playlist_order)
        self.assertTrue(self.pages.save_playlist_button.isEnabled())
        self.assertEqual(self.pages._committed_playlist_order, ('11', '22', '33'))

    def test_stock_planning_failure_retains_exact_draft_and_retry_uses_new_token(self):
        request = OrderRequest(str(self.snapshot.target), (33, 11, 22), object(), self.snapshot, self.token)
        with mock.patch('desktop.stock_playlist_order.QMessageBox.warning'):
            _failed(self.host, request, ValueError('Export the pending playlist changes before saving their order'))
        self.assert_retryable()
        self.pages._save_playlist_order()
        new_token = self.pages.playlist_order_token
        self.assertIsNot(new_token, self.token)
        self.assertEqual(self.saved, [self.order, self.order])
        self.pages.restore_playlist_order(self.token)
        self.assertIs(self.pages.playlist_order_token, new_token)
        self.assertEqual(self.pages._managed_playlist_order(), self.order)
        self.assertEqual(self.pages._pending_playlist_order, self.order)

    def test_dual_planning_failure_retains_user_order_and_unrelated_refresh_does_not_erase_it(self):
        MainWindow._restore_playlist_order_drop(self.host, str(self.snapshot.target))
        self.assert_retryable()
        self.pages.set_snapshot(replace(self.snapshot, free_bytes=self.snapshot.free_bytes - 1))
        self.assert_retryable()
        self.pages._save_playlist_order()
        self.assertEqual(self.saved[-1], self.order)

    def test_old_attachment_failure_cannot_reorder_or_clear_new_target_draft(self):
        replacement = replace(self.snapshot, target=self.snapshot.target.with_name('OTHER'),
                              volume_uuid='another-volume', identity_key='another-native-identity')
        self.pages.set_snapshot(replacement)
        newer_order = ('22', '33', '11')
        self.pages._drop_playlist_order(newer_order)
        self.pages._save_playlist_order()
        newer_token = self.pages.playlist_order_token
        MainWindow._restore_playlist_order_drop(self.host, str(self.snapshot.target))
        self.assertEqual(self.pages._managed_playlist_order(), newer_order)
        self.assertEqual(self.pages._pending_playlist_order, newer_order)
        self.assertIs(self.pages.playlist_order_token, newer_token)


class DurableIpodOrderIntentions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from tests import test_state_commit as state_support
        from soundbox.device_operations import DeviceOperationCoordinator, DeviceSessionIdentity
        self.case = state_support.QtStateCommits()
        self.case.app = self.app
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.host = host = self.case.window
        host.lib = SimpleNamespace(source=self.case.root / 'generated-source.db',
            source_kind='rekordbox-db', source_library_id='generated-source')
        host._state_committer = self.case.committer
        host._current_device_path = '/generated/no-device-io'
        host._current_device_role = ''
        host._device_coordinator = DeviceOperationCoordinator()
        host._device_coordinator.observe(DeviceSessionIdentity(host._current_device_path, 7))
        host._device_profiles = {host._current_device_path:SimpleNamespace(kind='stock_ipod')}
        self.snapshot = snapshot(*(replace(FAVORITES, playlist_id=identity, title=name)
            for identity, name in ((11, 'First'), (22, 'Second'), (33, 'Third'))))
        host._stock_view_cache = {host._current_device_path:(self.snapshot, None)}
        host.stock_ipod_pages = self.pages = StockIpodPages(host)
        self.pages.set_snapshot(self.snapshot)
        self.pages.set_page(2)
        host._flash_status = mock.Mock()
        host._update_device_action_state = mock.Mock()
        self.order = ('33', '11', '22')
        self.ready = []

    def save_order(self, order=None):
        from desktop.ipod_order_intentions import admit
        order = order or self.order
        self.pages._drop_playlist_order(order)
        self.pages._save_playlist_order()
        token = self.pages.playlist_order_token
        before = len(self.ready)
        admit(self.host, order, token, lambda:self.ready.append(token))
        self.assertEqual(len(self.ready), before, 'Device worker started before durable local admission')
        self.case.events_until(lambda:len(self.ready) == before + 1)
        return token

    def persisted(self):
        from soundbox.state_repository import read_state
        return read_state(self.case.root / 'state/library.json')['settings']

    def test_order_is_durable_before_ready_and_restores_after_state_reopen_and_reconnect(self):
        from copy import deepcopy
        from desktop.ipod_order_intentions import KEY, pending, present
        from desktop.state_commit import StateCommitter
        from soundbox.device_operations import DeviceSessionIdentity
        from soundbox.state_repository import StateRepository
        self.save_order()
        saved = self.persisted()
        record = next(iter(saved[KEY].values()))
        self.assertEqual(record['order'], list(self.order))
        self.case.committer.owner.drain()
        reopened = StateRepository(self.case.root / 'state/library.json')
        reopened.load()
        self.host._state_repository = reopened
        self.host.settings = deepcopy(saved)
        self.host._state_committer = StateCommitter(self.host)
        self.addCleanup(self.host._state_committer.owner.drain)
        self.host._device_coordinator.disconnect(self.host._current_device_path)
        self.host._device_coordinator.observe(DeviceSessionIdentity(self.host._current_device_path, 7))
        self.pages.set_snapshot(self.snapshot)
        self.assertIsNotNone(pending(self.host, self.host._current_device_path))
        self.assertTrue(present(self.host, self.host._current_device_path, self.pages))
        self.assertEqual(self.pages._managed_playlist_order(), self.order)
        self.assertTrue(self.pages.save_playlist_button.isEnabled())
        self.assertEqual(self.persisted()[KEY][record['id']]['order'], list(self.order))

    def test_duplicate_connected_identity_refuses_adoption_without_deleting_saved_intention(self):
        from desktop.ipod_order_intentions import KEY, pending, present
        from soundbox.device_operations import DeviceSessionIdentity
        self.save_order()
        path = '/generated/CLONED'
        self.host._device_coordinator.observe(DeviceSessionIdentity(path, 8))
        self.host._stock_view_cache[path] = (replace(self.snapshot, target=self.snapshot.target.with_name('CLONED')), None)
        self.assertIsNone(pending(self.host, self.host._current_device_path))
        self.assertFalse(present(self.host, self.host._current_device_path, self.pages))
        self.assertEqual(len(self.persisted()[KEY]), 1)

    def test_stale_acknowledgement_cannot_remove_a_newer_durable_order(self):
        from copy import deepcopy
        from desktop.ipod_order_intentions import KEY, acknowledge, pending
        self.save_order()
        old = deepcopy(pending(self.host, self.host._current_device_path))
        # Resolve only the GUI's in-flight token; the saved intention stays durable.
        self.pages._pending_playlist_order = None
        self.pages._pending_playlist_order_token = None
        newer_order = ('22', '33', '11')
        self.save_order(newer_order)
        newer = pending(self.host, self.host._current_device_path)
        self.assertNotEqual(newer['revision'], old['revision'])
        acknowledge(self.host, self.host._current_device_path, old)
        self.assertEqual(self.persisted()[KEY][newer['id']]['order'], list(newer_order))

    def test_cached_actual_native_readback_retires_only_the_exact_satisfied_order(self):
        from desktop.ipod_order_intentions import KEY, present
        self.save_order()
        by_id = {str(row.playlist_id):row for row in self.snapshot.playlists}
        observed = replace(self.snapshot, playlists=tuple(by_id[key] for key in self.order), database_sha256='fresh-readback')
        self.host._stock_view_cache[self.host._current_device_path] = (observed, None)
        self.pages.set_snapshot(observed)
        self.assertFalse(present(self.host, self.host._current_device_path, self.pages))
        self.case.events_until(lambda:not self.host.settings.get(KEY))
        self.assertEqual(self.persisted().get(KEY, {}), {})

    def test_correct_dual_manifest_with_wrong_native_order_retains_durable_intention(self):
        from desktop.ipod_order_intentions import KEY, pending, present
        from desktop.stock_device_view import CompositeDeviceData
        from soundbox.manifest import COMPOSITE_EXPORT_PROFILE
        self.host._device_profiles[self.host._current_device_path].kind = 'dual_boot'
        manifest = dict(schema=3, profile=COMPOSITE_EXPORT_PROFILE, files={},
            playlists={str(row.playlist_id):dict(name=row.title,
                native_device_name=row.title, folder_path=[], tracks=[])
                for row in self.snapshot.playlists}, playlist_order=['11', '22', '33'])
        composite = CompositeDeviceData(manifest, {})
        self.host._stock_view_cache[self.host._current_device_path] = (self.snapshot, composite)
        self.pages.set_snapshot(self.snapshot, composite)
        self.save_order()
        record = pending(self.host, self.host._current_device_path)
        manifest['playlist_order'] = list(self.order)
        self.assertTrue(present(self.host, self.host._current_device_path, self.pages))
        self.assertEqual(self.pages._managed_playlist_order(), self.order)
        self.assertEqual(self.persisted()[KEY][record['id']]['revision'], record['revision'])
        self.assertFalse(self.case.committer.pending)

    def test_attachment_replaced_during_durable_admission_keeps_old_intention_without_continuation(self):
        from desktop.ipod_order_intentions import KEY, admit, pending
        from soundbox.device_operations import DeviceSessionIdentity
        self.pages._drop_playlist_order(self.order)
        self.pages._save_playlist_order()
        token = self.pages.playlist_order_token
        path = self.host._current_device_path
        with self.case.held_commit() as (entered, release, _threads):
            admit(self.host, self.order, token, lambda:self.ready.append(token))
            self.assertTrue(entered.wait(2))
            self.host._device_coordinator.disconnect(path)
            self.host._device_coordinator.observe(DeviceSessionIdentity(path, 99))
            replacement = replace(self.snapshot, identity_key='replacement-native-identity',
                volume_uuid='replacement-volume', database_sha256='replacement-catalog')
            self.host._stock_view_cache[path] = (replacement, None)
            self.pages.set_snapshot(replacement)
            release.set()
        self.assertEqual(self.ready, [])
        record = next(iter(self.persisted()[KEY].values()))
        self.assertEqual(record['identity']['key'], self.snapshot.identity_key)
        self.assertEqual(record['order'], list(self.order))
        self.assertIsNone(pending(self.host, path))

    def test_source_changed_while_admission_waits_does_not_write_stale_intention(self):
        from desktop.ipod_order_intentions import KEY, admit
        self.pages._drop_playlist_order(self.order)
        self.pages._save_playlist_order()
        token = self.pages.playlist_order_token
        callbacks = []
        with mock.patch.object(self.case.committer, 'submit', return_value=False), \
                mock.patch('desktop.ipod_order_intentions.QTimer.singleShot',
                           side_effect=lambda _delay, _host, callback:callbacks.append(callback)):
            admit(self.host, self.order, token, lambda:self.ready.append(token))
        self.assertEqual(len(callbacks), 1)
        self.host.lib.source_library_id = 'different-generated-source'
        with mock.patch.object(self.host._state_repository, 'commit_patch') as commit:
            callbacks.pop()()
            commit.assert_not_called()
        self.assertEqual(self.ready, [])
        self.assertNotIn(KEY, self.persisted())
        self.assertEqual(self.pages._draft_playlist_order, self.order)

    def test_invalid_admitted_playlist_identities_never_write_a_new_record(self):
        from desktop.ipod_order_intentions import KEY, admit
        self.pages._drop_playlist_order(self.order)
        self.pages._save_playlist_order()
        token = self.pages.playlist_order_token
        for order in (('33', '33', '22'), ('33', '11'), ('33', '11', 'missing')):
            with self.subTest(order=order), \
                    mock.patch.object(self.host._state_repository, 'commit_patch') as commit:
                admit(self.host, order, token, lambda:self.ready.append(token))
                self.app.processEvents()
                commit.assert_not_called()
        self.assertEqual(self.ready, [])
        self.assertNotIn(KEY, self.persisted())
        self.assertEqual(self.pages._draft_playlist_order, self.order)

    def test_malformed_saved_records_are_ignored_without_rewriting_their_durable_bytes(self):
        from copy import deepcopy
        from desktop.ipod_order_intentions import KEY, pending, present
        self.save_order()
        original = deepcopy(pending(self.host, self.host._current_device_path))
        changes = ({'order':None}, {'order':'33,11,22'}, {'order':['33', '33', '22']},
            {'order':[33, 11, 22]}, {'order':[]}, {'id':''}, {'revision':''}, {'kind':'unknown'})
        malformed = []
        for change in changes:
            malformed.append({**original, **change})
        for missing in ('order', 'id', 'revision'):
            row = deepcopy(original)
            row.pop(missing)
            malformed.append(row)
        for index, row in enumerate(malformed):
            with self.subTest(index=index):
                self.host.settings[KEY] = {original['id']:row}
                self.host._save_state()
                before = self.host._state_repository.path.read_bytes()
                with mock.patch.object(self.host._state_repository, 'commit_patch') as commit:
                    self.assertIsNone(pending(self.host, self.host._current_device_path))
                    self.assertFalse(present(self.host, self.host._current_device_path, self.pages))
                    commit.assert_not_called()
                self.assertEqual(self.host._state_repository.path.read_bytes(), before)


class TypedDualOrderFallback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from tests import test_ipod_export_capture as capture_support
        from desktop.ipod_export_capture import request_ipod_export
        from soundbox.library import Playlist
        self.case = capture_support.IpodExportCaptureTests()
        self.case.app = self.app
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.host = host = self.case.w
        self.device = '/generated/ipod'
        host.lib.playlists.extend((Playlist('Second', [], ['one'], '43'),
                                   Playlist('Third', [], ['other'], '44')))
        host.lib.source_playlist_catalog['nodes'].extend((
            dict(ID='43', UUID='second-playlist', rb_local_deleted=0),
            dict(ID='44', UUID='third-playlist', rb_local_deleted=0)))
        self.manifest = dict(schema=3, playlists={row.pid:dict(name=row.name,
            folder_path=[], tracks=list(row.keys), pid=row.pid) for row in host.lib.playlists},
            playlist_order=['42', '43', '44'])
        host._stock_view_cache[self.device] = (SimpleNamespace(identity_key='device'),
                                               SimpleNamespace(manifest=self.manifest))
        self.case.save()
        selected = [host.lib.playlists[index] for index in (2, 0, 1)]
        request_ipod_export(host, 'dual', self.device, selected,
            options=dict(action='order', expected_manifest=self.manifest),
            ready=self.case.ready, failed=self.case.failed)
        self.case.until(lambda:self.case.ready.called or self.case.failed.called)
        self.case.failed.assert_not_called()
        self.capture = self.case.ready.call_args.args[0]
        selected.reverse()
        host._dual_active_action = 'order'
        host._dual_active_preconfirmed = False
        host._dual_active_confirmed = True
        host._dual_active_device = self.device
        host._dual_active_playlist_keys = {'42', '43', '44'}
        host._dual_active_track_total = 2
        host._dual_sync_queue = {}
        host._dual_batch_results = []
        host._begin_dual_ipod_sync = mock.Mock()
        host._export_target_result = mock.Mock()
        host._set_status_count = mock.Mock()
        host._set_status_text = mock.Mock()
        host._refresh_devices = mock.Mock()
        host._device_completion_message = mock.Mock()
        host._finalize_ipod_operation = mock.Mock()
        host.rockbox_media_cache = mock.Mock()
        self.failure = self.enterContext(mock.patch('desktop.export_dialog.present_ipod_failure'))

    def deliver(self):
        from soundbox.dual_playlist_order import PlaylistOrderNeedsSync
        MainWindow._on_dual_ipod_plan(self.host, self.device,
            PlaylistOrderNeedsSync('Pending media membership must be synced'),
            _export_capture=self.capture)

    def test_typed_pending_changes_restart_guarded_full_sync_with_immutable_requested_order(self):
        self.deliver()
        self.host._begin_dual_ipod_sync.assert_called_once()
        call = self.host._begin_dual_ipod_sync.call_args
        self.assertEqual(call.args[0], self.device)
        self.assertEqual([row.pid for row in call.args[1]], ['44', '42', '43'])
        self.assertEqual(call.kwargs, dict(reconcile=True, respect_selected_order=True,
            confirmed=True, action='sync', expected_manifest=self.manifest,
            expected_playlist_rows=self.manifest['playlists'], _export_capture=self.capture))
        self.host._export_target_result.assert_not_called()
        self.host._device_completion_message.assert_not_called()
        self.host._finalize_ipod_operation.assert_not_called()
        self.host.progress.setValue.assert_not_called()
        self.failure.assert_not_called()

    def assert_stale_capture_refused(self):
        self.deliver()
        self.host._begin_dual_ipod_sync.assert_not_called()
        self.host._device_completion_message.assert_not_called()
        self.host.progress.setValue.assert_not_called()
        self.host._export_target_result.assert_called_once()
        self.assertIn('connected iPod changed', str(self.host._export_target_result.call_args.args[1]))
        self.failure.assert_called_once()

    def test_source_changed_before_fallback_cannot_start_sync(self):
        self.host.lib.source_library_id = 'changed-source'
        self.assert_stale_capture_refused()

    def test_attachment_changed_before_fallback_cannot_start_sync(self):
        self.host._device_mount_tokens[self.device] += 1
        self.assert_stale_capture_refused()


class ActualDualOrderSave(unittest.TestCase):
    """Actual desktop Save gestures over generated native/composite catalogs."""
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from pathlib import Path
        from tests import test_ipod_target_integration as support
        from soundbox.library import Playlist
        from soundbox.stock_ipod_info import read_stock_ipod_header
        self.case = case = support.NativeTargetIntegration()
        case.app = self.app
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.host = host = case.window
        self.device = case.paths[0]
        (Path(self.device) / '.rockbox').mkdir()
        host._device_profiles[self.device] = replace(host._device_profiles[self.device],
            kind='dual_boot', has_rockbox=True, rockbox_export=True,
            library_persistent_id=read_stock_ipod_header(self.device).library_persistent_id)
        host.lib.playlists.append(Playlist('Second order fixture', [], ['old'], pid='order-second'))
        host._sync_playlists_cache = None
        self.assertTrue(host._save_state(invalidate_views=False))
        host._begin_dual_ipod_sync(self.device, list(host.lib.playlists), confirmed=True, preconfirmed=True)
        self.target = case.manager.get(self.device)
        case.until(lambda:self.target.request is None and not self.target.busy and self.target.result is not None)
        self.assertNotIsInstance(self.target.result, Exception, case.messages)
        host._current_device_path = self.device
        host._current_device_role = ''
        host.stack.setCurrentIndex(1)
        host.device_content_stack.setCurrentIndex(1)
        self.pages = host.stock_ipod_pages
        self.pages.set_snapshot(*host._stock_view_cache[self.device])
        self.pages.set_page(2)
        host._update_device_action_state()
        self.original = self.pages._managed_playlist_order()
        self.order = tuple(reversed(self.original))
        self.assertEqual(len(self.order), 2)
        self.assertTrue(self.pages._playlist_order_ready())

    def _assert_durable_acknowledgement(self):
        from desktop.ipod_order_intentions import KEY
        from soundbox.state_repository import read_state
        # An idle device can still have a local state publication in flight.
        self.case.until(lambda: not self.host._state_committer.pending)
        with self.host._state_repository.area.lock:
            self.assertEqual(read_state(self.host._data_file)['settings'].get(KEY, {}), {})

    def test_two_save_clicks_while_first_writer_is_held_publish_once_without_stale_error(self):
        from threading import Event
        from soundbox import dual_ipod
        from soundbox.manifest import load_composite
        from soundbox.state_repository import read_state
        from desktop.ipod_order_intentions import KEY, admit
        from clickwheel.ipod import read_ipod
        entered, release = Event(), Event()
        self.case.releases.append(release)
        actual = dual_ipod.commit_dual_ipod_sync
        commits = []
        def commit(plan, **options):
            commits.append(plan)
            entered.set()
            if not release.wait(5):
                raise AssertionError('Generated order writer was not released')
            return actual(plan, **options)
        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=commit):
            self.pages._drop_playlist_order(self.order)
            self.pages.save_playlist_button.click()
            self.case.until(entered.is_set)
            try:
                records = read_state(self.host._data_file)['settings'][KEY]
                self.assertEqual(next(iter(records.values()))['order'], list(self.order))
                enabled_while_owned = self.pages.save_playlist_button.isEnabled()
                # An already queued signal must coalesce the same intention
                # even when it reached admission before the button disabled.
                duplicate_ready = mock.Mock()
                self.pages._pending_playlist_order = self.order
                duplicate_token = self.pages._pending_playlist_order_token = object()
                admit(self.host, self.order, duplicate_token, duplicate_ready)
                duplicate_ready.assert_not_called()
                self.assertEqual(read_state(self.host._data_file)['settings'][KEY], records)
                self.assertFalse(self.target.requests)
                self.pages.save_playlist_button.click()
                self.app.processEvents()
            finally:
                release.set()
            self.case.until(lambda:self.target.request is None and not self.target.busy
                and not self.target.requests and not self.host.settings.get(KEY))
        self.assertNotIsInstance(self.target.result, Exception, self.target.status_label.text())
        self.assertFalse(enabled_while_owned, 'Save was re-enabled by the capture refresh')
        self.assertEqual(len(commits), 1)
        manifest = load_composite(self.device)
        self.assertEqual(tuple(manifest['playlist_order']), self.order)
        wanted = [manifest['playlists'][key]['native_device_name'] for key in self.order]
        observed = [row['Title'] for row in read_ipod(self.device)['mhlp'] if row['Title'] in wanted]
        self.assertEqual(observed, wanted)
        self._assert_durable_acknowledgement()
        self.assertNotIn('playlist selection changed', self.target.status_label.text())

    def test_newer_different_intention_survives_older_save_then_uses_fresh_baseline(self):
        from copy import deepcopy
        from threading import Event
        from soundbox import dual_ipod
        from soundbox.manifest import load_composite
        from soundbox.state_repository import read_state
        from desktop.ipod_order_intentions import KEY, admit, acknowledge, pending, present
        entered, release = Event(), Event()
        self.case.releases.append(release)
        actual = dual_ipod.commit_dual_ipod_sync
        commits, newer_ready = [], mock.Mock()
        def commit(plan, **options):
            commits.append(plan)
            entered.set()
            if not release.wait(5):
                raise AssertionError('Generated order writer was not released')
            return actual(plan, **options)
        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=commit):
            self.pages._drop_playlist_order(self.order)
            self.pages.save_playlist_button.click()
            self.case.until(entered.is_set)
            try:
                previous = deepcopy(pending(self.host, self.device))
                # A different intention already delivered before the busy UI
                # gate must survive the older writer and its acknowledgement.
                self.assertTrue(self.pages._set_playlist_order(self.original))
                self.pages._pending_playlist_order = self.original
                token = self.pages._pending_playlist_order_token = object()
                admit(self.host, self.original, token, newer_ready)
                self.case.until(lambda:pending(self.host, self.device)['revision'] != previous['revision'])
                newer = deepcopy(pending(self.host, self.device))
                self.assertEqual(newer['order'], list(self.original))
                newer_ready.assert_not_called()
                self.assertTrue(present(self.host, self.device, self.pages),
                    'The pre-write cache acknowledged a future order too early')
                acknowledge(self.host, self.device, previous)
                self.app.processEvents()
                self.assertEqual(read_state(self.host._data_file)['settings'][KEY][newer['id']], newer)
                self.assertEqual(self.pages._draft_playlist_order, self.original)
                self.assertFalse(self.pages.save_playlist_button.isEnabled())
            finally:
                release.set()
            self.case.until(lambda:self.target.request is None and not self.target.busy)
            self.assertEqual(tuple(load_composite(self.device)['playlist_order']), self.order)
            self.assertEqual(pending(self.host, self.device)['revision'], newer['revision'])
            self.assertEqual(self.pages._draft_playlist_order, self.original)
            self.assertTrue(self.pages.save_playlist_button.isEnabled())
            self.pages.save_playlist_button.click()
            self.case.until(lambda:self.target.request is None and not self.target.busy
                and not self.host.settings.get(KEY))
        self.assertNotIsInstance(self.target.result, Exception, self.target.status_label.text())
        self.assertEqual(len(commits), 2)
        self.assertEqual(commits[1].manifest_payload_before, commits[0].manifest_payload)
        self.assertEqual(commits[1].generation, commits[0].generation + 1)
        self.assertTrue(all(not plan.stock.copies and not plan.media_copies for plan in commits))
        self.assertEqual(tuple(load_composite(self.device)['playlist_order']), self.original)
        self._assert_durable_acknowledgement()

    def test_stale_manifest_guard_keeps_durable_order_and_fresh_save_retries_without_audio(self):
        from copy import deepcopy
        from pathlib import Path
        from soundbox import dual_ipod
        from soundbox.manifest import load_composite
        from soundbox.state_repository import read_state
        from desktop.ipod_order_intentions import KEY, pending
        from desktop.ipod_export_fences import SelectedExportError
        old = deepcopy(self.host._cached_composite_manifest(self.device))
        old['generation'] -= 1
        native = Path(self.device) / 'iPod_Control/iTunes/iTunesDB'
        before = native.read_bytes()
        with mock.patch.object(self.host, '_cached_composite_manifest', return_value=old), \
                mock.patch.object(dual_ipod, 'commit_dual_ipod_sync') as commit:
            self.pages._drop_playlist_order(self.order)
            self.pages.save_playlist_button.click()
            self.case.until(lambda:self.target.request is None and not self.target.busy
                and isinstance(self.target.result, Exception))
            commit.assert_not_called()
        self.assertIsInstance(self.target.result, SelectedExportError)
        self.assertIn('playlist selection changed', str(self.target.result))
        record = pending(self.host, self.device)
        self.assertIsNotNone(record)
        # Device retirement and canonical state publication have separate
        # owners. Read one complete on-disk generation under the writer lock.
        with self.host._state_repository.area.lock:
            saved = read_state(self.host._data_file)['settings'][KEY][record['id']]
        self.assertEqual(saved['order'], list(self.order))
        self.assertEqual(native.read_bytes(), before)
        self.assertEqual(self.pages._draft_playlist_order, self.order)
        self.assertTrue(self.pages.save_playlist_button.isEnabled())
        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', wraps=dual_ipod.commit_dual_ipod_sync) as commit:
            self.pages.save_playlist_button.click()
            self.case.until(lambda:self.target.request is None and not self.target.busy
                and not self.host.settings.get(KEY))
        self.assertNotIsInstance(self.target.result, Exception, self.target.status_label.text())
        self.assertEqual(commit.call_count, 1)
        plan = commit.call_args.args[0]
        self.assertFalse(plan.stock.copies)
        self.assertFalse(plan.media_copies)
        self.assertEqual(tuple(load_composite(self.device)['playlist_order']), self.order)
        self._assert_durable_acknowledgement()

    def test_changed_native_capture_before_commit_cannot_ack_a_newer_order(self):
        from pathlib import Path
        from threading import Event
        import struct
        from soundbox import dual_ipod, stock_ipod_capture
        from soundbox.manifest import load_composite
        from soundbox.stock_ipod_native_preserve import _datasets, _list, _rebuilt_dataset
        from soundbox.state_repository import read_state
        from desktop.ipod_order_intentions import KEY, admit, pending
        entered, release = Event(), Event()
        self.case.releases.append(release)
        actual_capture = stock_ipod_capture.capture_stock_ipod_native
        actual_commit = dual_ipod.commit_dual_ipod_sync
        captures, commits = [], []
        def capture(*args, **options):
            if not captures:
                entered.set()
                if not release.wait(5):
                    raise AssertionError('Generated precommit capture was not released')
            result = actual_capture(*args, **options)
            captures.append(result)
            return result
        def commit(plan, **options):
            commits.append(plan)
            return actual_commit(plan, **options)
        with mock.patch.object(stock_ipod_capture, 'capture_stock_ipod_native', side_effect=capture), \
                mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=commit):
            self.pages._drop_playlist_order(self.order)
            self.pages.save_playlist_button.click()
            self.case.until(entered.is_set)
            try:
                self.assertFalse(self.target._device_finalization_refreshing)
                previous = pending(self.host, self.device)
                self.assertTrue(self.pages._set_playlist_order(self.original))
                self.pages._pending_playlist_order = self.original
                token = self.pages._pending_playlist_order_token = object()
                ready = mock.Mock()
                admit(self.host, self.original, token, ready)
                self.case.until(lambda:pending(self.host, self.device)['revision'] != previous['revision'])
                newer = pending(self.host, self.device)
                ready.assert_not_called()
                # Model a valid independent native history change on this
                # generated device before the actual reader takes its bytes.
                # Playlist identity/order and the composite catalog stay fixed.
                database = Path(self.device) / 'iPod_Control/iTunes/iTunesDB'
                root, datasets = _datasets(database.read_bytes())
                changed = []
                for kind, dataset in datasets.items():
                    if kind not in (2, 3):
                        changed.append(dataset)
                        continue
                    rows = []
                    for row in _list(dataset)[1]:
                        if struct.unpack_from('<Q', row, 0x1c)[0] == 202:
                            row = bytearray(row)
                            for offset in (0x18, 0x58):
                                struct.pack_into('<I', row, offset, 0xa1234567)
                            row = bytes(row)
                        rows.append(row)
                    changed.append(_rebuilt_dataset(dataset, dataset, rows))
                database.write_bytes(root + b''.join(changed))
            finally:
                release.set()
            self.case.until(lambda:self.target.request is None and not self.target.busy)
            self.assertNotIsInstance(self.target.result, Exception, self.target.status_label.text())
            self.assertEqual(len(commits), 1)
            self.assertNotEqual(captures[0].database_sha256, newer['baseline'])
            self.assertEqual(tuple(load_composite(self.device)['playlist_order']), self.order)
            retained = pending(self.host, self.device)
            self.assertIsNotNone(retained, 'Precommit native refresh acknowledged a future order')
            self.assertEqual(retained['revision'], newer['revision'])
            self.assertEqual(read_state(self.host._data_file)['settings'][KEY][newer['id']]['order'], list(self.original))
            self.assertEqual(self.pages._draft_playlist_order, self.original)
            self.pages.save_playlist_button.click()
            self.case.until(lambda:self.target.request is None and not self.target.busy
                and not self.host.settings.get(KEY))
        self.assertEqual(len(commits), 2)
        self.assertEqual(tuple(load_composite(self.device)['playlist_order']), self.original)
        self._assert_durable_acknowledgement()

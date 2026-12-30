"""USB order gestures and joined saves against disposable native catalog pairs."""
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desktop.cdj_order import preorder
from desktop.devices import DeviceFacts, device_target_profile
from desktop.usb_device_view import UsbDevicePages, read_native_usb_snapshot
from soundbox import cdj_export, cdj_transaction
from soundbox.device_operations import DeviceOperationCoordinator, DeviceSessionIdentity
from soundbox.library import Playlist
from tests import test_cdj_delete_ui as ui
from tests import test_cdj_integration as fixtures


class UsbReorder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        fixtures.CdjIntegrationTests.setUpClass()

    def setUp(self):
        self.fixture = case = fixtures.CdjIntegrationTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        playlists = [Playlist('One', ['Folder'], ['17'], pid='a'),
                     Playlist('Two', ['Folder'], ['17'], pid='b'),
                     Playlist('Three', [], ['17'], pid='c'),
                     Playlist('Four', [], ['17'], pid='d')]
        case.lib.playlists = playlists
        cdj_transaction.commit(case.selected(playlists))
        self.facts = DeviceFacts(writable=True, volume_uuid=case.volume)
        self.enterContext(mock.patch('desktop.cdj.device_facts', return_value=self.facts))
        self.plan = self.enterContext(mock.patch('soundbox.cdj_export.plan_playlist_reorder',
                                                 wraps=cdj_export.plan_playlist_reorder))

    def host(self, role='generic_usb'):
        case = self.fixture
        host = self.window = ui.Host(case.root, role)
        host._refresh_devices = mock.Mock()
        profile = device_target_profile(host._device_profiles[host.dev], host._current_device_role)
        host.dev = host._current_device_path = str(case.target)
        host._device_profiles = {host.dev: next(iter(host._device_profiles.values()))}
        host._device_mount_tokens = {host.dev: case.token}
        host._device_coordinator = DeviceOperationCoordinator()
        self.mount = DeviceSessionIdentity(host.dev, case.token)
        host._device_coordinator.observe(self.mount)
        host.stack = SimpleNamespace(currentIndex=lambda: 1)
        host.device_content_stack = SimpleNamespace(currentIndex=lambda: 2)
        host._usb_view_cache[host.dev] = self.read()
        host.usb_device_pages = pages = UsbDevicePages()
        self.addCleanup(pages.deleteLater)
        self.addCleanup(pages.close)
        host._present_usb_device = lambda dev: pages.set_snapshot(
            host._usb_view_cache[dev], name='Fixture', profile=profile,
            free=0, drift=None, attachment=host._device_coordinator.mounts[dev])
        host._present_usb_device(host.dev)
        pages.playlist_order_requested.connect(host._on_usb_playlist_order)
        pages.resize(780, 460)
        pages.set_page(1)
        pages.show()
        self.tree = pages.playlist_tree
        self.app.processEvents()
        self.item('Folder').setExpanded(True)
        self.app.processEvents()
        return host

    def item(self, title):
        return next(item for item in self.tree.pages._playlist_items.values() if item.text(0) == title)

    def read(self):
        return read_native_usb_snapshot(self.fixture.target, self.fixture.token, self.facts)

    def move(self, source, anchor, after=True, before_drop=None):
        tree = self.tree
        viewport = tree.viewport()
        start = tree.visualItemRect(self.item(source)).center()
        hit = tree.visualItemRect(self.item(anchor))
        position = hit.center() + QPoint(0, 4 if after else -4)
        accepted = []
        def drag(view, mime, label, actions):
            if before_drop is not None:
                before_drop()
            event = SimpleNamespace(position=lambda: QPointF(position), source=lambda: view,
                mimeData=lambda: mime, ignore=lambda: None, acceptProposedAction=lambda: accepted.append(True))
            tree.dropEvent(event)
        with mock.patch('desktop.cdj_order._start_chip_drag', side_effect=drag) as chip:
            QTest.mousePress(viewport, Qt.LeftButton, pos=start)
            QTest.mouseMove(viewport, start + QPoint(QApplication.startDragDistance()+2, 0))
            QTest.mouseRelease(viewport, Qt.LeftButton, pos=start)
            chip.assert_called_once()
        return bool(accepted)

    def save(self):
        job = self.window._usb_orders[self.window.dev]
        job.timer.stop()
        job.start()
        return self.window._cdj_worker

    def deliver(self, worker):
        worker.run()
        worker.finished.emit()
        worker.deleteLater()

    def test_failure_during_order_debounce_stops_before_planning(self):
        host = self.host()
        self.assertTrue(self.move('One', 'Two'))
        host._cdj_write_failures = {host.dev: self.mount}
        self.assertIsNone(self.save())
        self.plan.assert_not_called()
        host._refresh_devices.assert_not_called()
        self.assertFalse(host._usb_order_pending())

    def test_nested_and_root_moves_coalesce_while_device_is_polled(self):
        host = self.host()
        self.item('One').setSelected(True)
        self.item('One').setExpanded(True)
        before = self.tree.order()
        self.assertFalse(self.move('One', 'Three'))
        self.assertEqual(self.tree.order(), before)
        probe = object()
        host._device_coordinator.reserve_probes([host.dev], probe)
        self.tree.pages.set_playlist_deletion_available(False)
        self.assertTrue(self.move('One', 'Two'))
        self.assertIsNone(self.save())
        self.assertTrue(self.move('Folder', 'Four'))
        self.assertTrue(self.item('Folder').isExpanded())
        self.assertTrue(self.item('One').isExpanded())
        first, one, two, three, four = before
        expected = (three, four, first, two, one)
        self.assertEqual(self.tree.order(), expected)
        host._device_coordinator.release_probes(probe)
        worker = self.save()
        self.plan.assert_not_called()
        self.deliver(worker)
        self.plan.assert_called_once()
        self.assertEqual(self.plan.call_args.args, (host.dev, expected))
        self.assertEqual(self.plan.call_args.kwargs['target_role'], 'generic_usb')
        self.assertEqual(preorder(self.read().native.playlists), expected)
        self.assertFalse(host._usb_order_pending())
        self.assertTrue(self.item('One').isSelected())
        self.assertTrue(self.item('One').isExpanded())

    def test_selected_sibling_group_saves_automatically_in_visual_order(self):
        self.host()
        folder, one, two, three, four = self.tree.order()
        self.item('Four').setSelected(True)
        self.item('Three').setSelected(True)
        self.assertTrue(self.move('Four', 'Folder', after=False))
        expected = (three, four, folder, one, two)
        self.assertEqual(self.tree.order(), expected)
        self.assertCountEqual(self.tree.selectedItems(), [self.item('Three'), self.item('Four')])
        self.deliver(self.save())
        self.assertEqual(preorder(self.read().native.playlists), expected)
        self.assertFalse(self.window._usb_order_pending())

    def test_usb_newer_drag_uses_the_first_readback(self):
        host = self.host('generic_usb')
        self.assertTrue(self.move('Four', 'Three', False))
        first = self.save()
        tentative = self.tree.order()
        self.tree.pages.set_snapshot(None, name='Other', profile=None, free=0, drift=None)
        host._present_usb_device(host.dev)
        self.app.processEvents()
        self.assertEqual(self.tree.order(), tentative)
        self.assertTrue(self.move('One', 'Two'))
        desired = self.tree.order()
        self.deliver(first)
        self.assertTrue(host._usb_order_pending(host.dev))
        self.assertEqual(self.tree.order(), desired)
        updated = dict(self.read().native.files)
        self.deliver(self.save())
        self.assertEqual(self.plan.call_count, 2)
        self.assertEqual(self.plan.call_args.kwargs['target_role'], 'generic_usb')
        self.assertEqual(self.plan.call_args.kwargs['expected_catalog_files'], updated)
        self.assertEqual(preorder(self.read().native.playlists), desired)
        self.assertFalse(host._usb_order_pending())

    def test_remount_during_debounce_drops_no_data_on_replacement(self):
        host = self.host()
        before = self.tree.order()
        self.assertTrue(self.move('One', 'Two'))
        host._device_coordinator.mounts[host.dev] = DeviceSessionIdentity(host.dev, self.mount.mount_token)
        self.assertIsNone(self.save())
        self.plan.assert_not_called()
        self.assertFalse(host._usb_order_pending())
        self.assertEqual(preorder(self.read().native.playlists), before)

    def test_readback_during_new_drag_does_not_invalidate_the_insert_point(self):
        host = self.host()
        self.assertTrue(self.move('One', 'Two'))
        worker = self.save()
        worker.run()
        self.assertTrue(self.move('Four', 'Three', False, before_drop=worker.finished.emit))
        worker.deleteLater()
        latest = self.tree.order()
        self.deliver(self.save())
        self.assertFalse(host._usb_order_pending())
        self.assertEqual(preorder(self.read().native.playlists), latest)
        self.assertEqual(self.plan.call_count, 2)

    def test_failure_restores_last_verified_tree(self):
        host = self.host()
        before = self.tree.order()
        self.assertTrue(self.move('One', 'Two'))
        self.plan.side_effect = ValueError('catalog changed')
        self.deliver(self.save())
        self.assertEqual(self.tree.order(), before)
        self.assertFalse(host._usb_order_pending())
        self.assertIn('catalog changed', host._flash_status.call_args.args[0])

    def test_newer_catalog_during_debounce_is_not_replaced(self):
        host = self.host()
        self.assertTrue(self.move('One', 'Two'))
        before = host._usb_view_cache[host.dev]
        ids = preorder(before.native.playlists)
        external = (*ids[:3], ids[4], ids[3])
        plan = cdj_export.plan_playlist_reorder(
            host.dev, external, token=self.fixture.token, volume_uuid=self.fixture.volume,
            expected_catalog_files=before.native.files, recovery_root=self.fixture.recovery)
        self.addCleanup(plan.close)
        cdj_transaction.commit(plan)
        newer = self.read()
        host._usb_view_cache[host.dev] = newer
        self.assertIsNone(self.save())
        self.assertEqual(self.plan.call_count, 1)
        self.assertIs(host._usb_view_cache[host.dev], newer)
        self.assertEqual(self.tree.order(), external)

    def test_read_failure_after_publication_requests_refresh_without_saving_twice(self):
        host = self.host()
        self.assertTrue(self.move('One', 'Two'))
        desired = self.tree.order()
        worker = self.save()
        with mock.patch('desktop.usb_device_view.read_native_usb_snapshot',
                        side_effect=OSError('reader unavailable')):
            self.deliver(worker)
        self.assertTrue(worker.result.committed)
        self.assertEqual(preorder(self.read().native.playlists), desired)
        self.assertIn(host.dev, host._usb_view_requests)
        host._refresh_devices.assert_called_once()
        self.assertIn('reader unavailable', host._usb_view_cache[host.dev].refresh_status)
        self.assertFalse(host._usb_order_pending())

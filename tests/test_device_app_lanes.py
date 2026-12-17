"""The desktop separates role actions from physical-device Eject ownership."""
from types import MethodType, SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QPushButton

from desktop.app import MainWindow
from desktop.device_browser import DeviceBrowserMixin
from soundbox.device_operations import DeviceCommand, DeviceOperationCoordinator, DeviceSessionIdentity, Phase


class DeviceAppLanes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def host(self):
        coordinator = DeviceOperationCoordinator()
        first = DeviceSessionIdentity('/generated/ipod', 7)
        second = DeviceSessionIdentity('/generated/usb', 8)
        coordinator.observe(first)
        coordinator.observe(second)
        host = SimpleNamespace(_device_coordinator=coordinator,
            _device_profiles={first.path:SimpleNamespace(kind='dual_boot'),
                              second.path:SimpleNamespace(kind='generic_usb')},
            _current_device_path=first.path, _current_device_role='ipod_usb',
            _EJECT_BLOCKING_WORKERS=(), _exporting=False, _deleting=False,
            _stock_view_warming=set(), _stock_view_pending={}, _pending_device_operation=None,
            _shutting_down=False, _state_maintenance=False, device_sync_btn=None,
            _begin_macos_eject=mock.Mock(), _flash_status=mock.Mock(),
            _update_device_action_state=mock.Mock())
        host._device_operation_owned = MethodType(MainWindow._device_operation_owned, host)
        return host, first, second

    def test_other_role_can_export_while_physical_eject_remains_blocked(self):
        host, identity, _other = self.host()
        coordinator = host._device_coordinator
        worker = object()
        coordinator.begin(DeviceCommand(identity, 'export', domain='ipod'), worker, Phase.EXECUTING)
        self.assertFalse(host._device_operation_owned(identity.path, domain='cdj'))
        self.assertTrue(host._device_operation_owned(identity.path, domain='device'))
        host.eject_btn = QPushButton('Eject')
        self.addCleanup(host.eject_btn.deleteLater)
        MainWindow._update_device_action_state(host)
        self.assertFalse(host.eject_btn.isEnabled())
        coordinator.finished(worker)
        MainWindow._update_device_action_state(host)
        self.assertTrue(host.eject_btn.isEnabled())

    def test_physical_eject_remains_blocked_until_both_role_owners_join(self):
        host, identity, _other = self.host()
        coordinator = host._device_coordinator
        ipod, cdj = object(), object()
        coordinator.begin(DeviceCommand(identity, 'export', domain='ipod'), ipod, Phase.EXECUTING)
        coordinator.begin(DeviceCommand(identity, 'export', domain='cdj'), cdj, Phase.PLANNING, independent=True)
        coordinator.finished(cdj)
        with mock.patch('desktop.device_browser.QMessageBox.warning') as warning:
            DeviceBrowserMixin._eject(host, identity.path)
        host._begin_macos_eject.assert_not_called()
        warning.assert_called_once()

    def test_eject_unrelated_usb_does_not_wait_for_ipod_export(self):
        host, first, second = self.host()
        host._device_coordinator.begin(DeviceCommand(first, 'export', domain='ipod'), object(), Phase.EXECUTING)
        host._exporting = True
        host._ipod_export_device = first.path
        with mock.patch('desktop.device_browser.QMessageBox.warning') as warning:
            DeviceBrowserMixin._eject(host, second.path)
        warning.assert_not_called()
        host._begin_macos_eject.assert_called_once_with(second.path)

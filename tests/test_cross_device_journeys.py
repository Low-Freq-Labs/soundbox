"""Start, cancel and finish two independent CDJ writers in every distinct order."""
from dataclasses import replace
from itertools import product
from pathlib import Path
from threading import Event
import unittest
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from desktop.trees import DEVPATH_ROLE
from desktop.usb_device_view import UsbSnapshot
from soundbox import cdj_transaction as transaction
from soundbox.cdj_usb import read_library
from soundbox.device_profile import DeviceProfile
from soundbox.operation_control import OperationCancelled
from tests import test_cdj_reorder as usb
from tests import test_ipod_target_integration as targets


class CrossDeviceJourneys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        targets.NativeTargetIntegration.setUpClass()
        cls.addClassCleanup(targets.NativeTargetIntegration.tearDownClass)
        usb.CdjPlaylistOrder.setUpClass()

    def setUp(self):
        self.host = host = targets.NativeTargetIntegration()
        self.addCleanup(host.doCleanups)
        host.setUp()
        self.drive = drive = usb.CdjPlaylistOrder()
        host.addCleanup(drive.doCleanups)
        drive.setUp()
        self.window = w = host.window
        w.resize(1300, 850)
        w.show()
        self.playlist = host._shared_generated_native_source().playlist
        ipod, self.spare = host.paths
        self.export = str(host.fixture.base.resolve() / 'Export USB')
        Path(self.export).mkdir()
        host.facts[self.export] = replace(host.facts[ipod], usb_family='', model_number='')
        self.delete = str(drive.target)
        host.facts[self.delete] = replace(host.facts[self.export], volume_uuid=drive.case.volume,
            device_identifier='disk98s1', usb_family='', model_number='')
        host.facts[self.export] = replace(host.facts[self.export], device_identifier='disk97s1')
        for module in ('desktop.cdj', 'desktop.workers', 'desktop.usb_settings'):
            host.enterContext(mock.patch(module + '.device_facts',
                side_effect=lambda path, **kwargs: host.facts[str(path)]))
        self.confirm = host.enterContext(mock.patch('desktop.cdj.QMessageBox.question', return_value=QMessageBox.Yes))
        self.info = host.enterContext(mock.patch('desktop.cdj.QMessageBox.information'))
        profile = DeviceProfile('generic_usb', 'USB', 'msdos', False, False, False, False, False)
        names = {self.export: 'Export USB', self.delete: 'USB', self.spare: 'Other'}
        w._mount_snapshot = tuple((path, Path(path).stat().st_dev, 0, '/dev/' + host.facts[path].device_identifier)
                                  for path in names)
        w._on_devices_scanned([(name, path, 6000, 0, profile if path != self.spare else w._device_profiles[path])
                               for path, name in names.items()],
                              mount_tokens={path: Path(path).stat().st_dev for path in names})
        w._usb_view_cache[self.delete] = UsbSnapshot(drive.target, drive.case.token,
                                                    host.facts[self.delete], native=drive.initial)
        self.paths = {'export': self.export, 'delete': self.delete}
        self.entered = {path: Event() for path in self.paths.values()}
        self.release = {path: Event() for path in self.paths.values()}
        commit = transaction.commit

        def held(plan, **kwargs):
            path = next(p for p in self.paths.values() if Path(p).resolve() == plan.target.resolve())
            self.entered[path].set()
            if not self.release[path].wait(30):
                raise TimeoutError('Writer never released')
            return commit(plan, **kwargs)

        host.enterContext(mock.patch.object(transaction, 'commit', side_effect=held))
        for event in self.release.values():
            self.addCleanup(event.set)

    def select(self, path):
        tree = self.window.device_tree
        item = next(row for row in map(tree.topLevelItem, range(tree.topLevelItemCount()))
                    if row.data(0, DEVPATH_ROLE) == path)
        tree.scrollToItem(item)
        self.host.app.processEvents()
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(item).center())
        self.host.until(lambda: self.window._current_device_path == path)
        self.window._set_device_tab(1)
        self.host.app.processEvents()

    def start(self, action):
        path = self.paths[action]
        self.select(path)
        if action == 'delete':
            pages = self.window.usb_device_pages
            row = next(item for item in pages._playlist_items.values() if item.text(0) == 'Other')
            row.setCheckState(0, Qt.Checked)
            self.assertTrue(pages.delete_playlist_button.isEnabled())
            QTest.mouseClick(pages.delete_playlist_button, Qt.LeftButton)
        else:
            self.assertTrue(self.window._begin_cdj_export(path, [self.playlist], target_role='generic_usb'))
        self.host.until(self.entered[path].is_set)

    def test_cancel_both_reconnect_and_retry_in_reverse_order(self):
        from soundbox.device_operations import DeviceSessionIdentity

        self.exercise(('export', 'delete'), ('delete', 'export'), ('export', 'delete'))
        w = self.window
        for path in self.paths.values():
            w._device_coordinator.disconnect(path)
            w._device_coordinator.observe(DeviceSessionIdentity(path, Path(path).stat().st_dev))
            self.entered[path].clear()
            self.release[path].clear()
        self.confirm.reset_mock()
        self.exercise(('delete', 'export'), (), ('delete', 'export'))
        self.assertFalse(self.host.errors)

    def exercise(self, start, cancel, finish):
        for action in start:
            self.start(action)
        self.confirm.assert_called_once()
        self.assertIn('Other', self.confirm.call_args.args[2])
        self.select(self.spare)
        self.window._show_collection()
        self.host.app.processEvents()
        footer = self.window._device_export_footer
        panels = {key[0]: panel for key, panel in footer.live.items()}
        self.assertEqual(set(panels), set(self.paths.values()))
        for panel in panels.values():
            self.assertTrue(panel.cancel.isVisible() and panel.cancel.isEnabled())
        for action in cancel:
            QTest.mouseClick(panels[self.paths[action]].cancel, Qt.LeftButton)
        for index, action in enumerate(finish):
            path = self.paths[action]
            self.release[path].set()
            self.host.until(lambda: not self.window._device_operation_owned(path, domain='cdj'))
            if index == 0:
                remaining = self.paths[finish[1]]
                self.assertTrue(self.window._device_operation_owned(remaining, domain='cdj'))
                self.assertIn(remaining, {key[0] for key in footer.live})
            self.select(self.spare)
            self.select(self.delete)
            self.select(self.export)
        self.assertFalse(footer.live)
        self.assertFalse(self.host.messages)
        self.info.assert_not_called()
        original = self.drive.initial
        actual = self.drive.read()
        self.assertEqual(list(actual.playlists), [p for p in original.playlists
                                                  if p.title != 'Other' or 'delete' in cancel])
        self.assertEqual(actual.songs, original.songs)
        identity = self.window._device_coordinator.mounts[self.export]
        lane = self.window._cdj_exports.lanes[self.export, 'generic_usb', identity.mount_epoch]
        native = read_library(self.export, Path(self.export).stat().st_dev, check_pair=True)
        if 'export' in cancel:
            self.assertIsInstance(lane.result, OperationCancelled)
            self.assertFalse(native and native.songs)
        else:
            self.assertNotIsInstance(lane.result, Exception)
            self.assertEqual([song.source_id for song in native.songs], ['17'])
        for path in self.paths.values():
            self.assertFalse((Path(path) / transaction.JOURNAL).exists())


def _scenario(start, cancel, finish):
    def run(self):
        self.exercise(start, cancel, finish)
    return run


# Cancellation order only varies when both buttons are clicked.
_ORDERS = (('export', 'delete'), ('delete', 'export'))
for _start, _cancel, _finish in product(_ORDERS, ((), ('export',), ('delete',), *_ORDERS), _ORDERS):
    _name = f"test_start_{_start[0]}_cancel_{'_'.join(_cancel) or 'none'}_finish_{_finish[0]}"
    setattr(CrossDeviceJourneys, _name, _scenario(_start, _cancel, _finish))

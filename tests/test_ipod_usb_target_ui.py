"""iPod and USB actions stay bound to distinct devices."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QMimeData, QPoint, QPointF, QTimer
from PySide6.QtWidgets import QApplication

from desktop.devices import DeviceFacts
from desktop.trees import DEVPATH_ROLE, DEVROLE_ROLE
from desktop.usb_device_view import UsbDevicePages, UsbSnapshot
from soundbox.cdj_usb import CdjLibrary, CdjPlaylist
from soundbox.device_operations import DeviceCommand, Phase
from soundbox.device_profile import DeviceProfile
from soundbox.library import Playlist
from tests import test_device_navigation_publication as navigation
from tests.test_stock_first_export_actions import FAVORITES, snapshot


class IpodUsbTargets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.case=navigation.DeviceNavigationPublication();self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.w=self.case.window
        for timer in self.w.findChildren(QTimer):timer.stop()
        self.root=self.w._data_file.parent/'generated-ipod';self.root.mkdir()
        self.dev=str(self.root)
        self.native=snapshot(FAVORITES,target=self.root,volume_uuid='generated-volume')
        self.profile=DeviceProfile('stock_ipod','iTunes','fat32',False,True,False,True,True,
            model='MA446',library_persistent_id=2,stock_format=self.native.stock_format)
        self.facts=DeviceFacts(volume_uuid='generated-volume',filesystem_name='fat32',writable=True,
            capacity_bytes=100000,device_identifier='generated')
        self.enterContext(mock.patch('desktop.app.device_facts',return_value=self.facts))
        self.enterContext(mock.patch('desktop.app.device_fs',return_value='fat32'))
        w=self.w;w.lib.playlists=[Playlist('Favorites',[],['1'],'1000')]
        w.lib.source_playlist_catalog={'nodes':[dict(ID='1000',UUID='00000000-0000-4000-8000-000000001000',
            rb_local_deleted=0)],'members':[]}
        w._stock_view_cache={self.dev:(self.native,None)};w._stock_snapshot=self.native
        self.token=self.root.stat().st_dev
        self.usb_root=self.root.parent/'generated-usb'
        self.usb_root.mkdir()
        self.usb=str(self.usb_root)
        self.usb_profile=DeviceProfile('generic_usb','USB','fat32',False,False,False,False,False)
        self.scan()

    def scan(self,*,token=None):
        self.w._on_devices_scanned([('Generated',self.dev,50000,3,self.profile),
            ('External',self.usb,50000,0,self.usb_profile)],
            mount_tokens={self.dev:self.token if token is None else token,self.usb:self.token})

    def rows(self):
        tree=self.w.device_tree
        return {tree.topLevelItem(i).data(0,DEVPATH_ROLE):tree.topLevelItem(i)
                for i in range(tree.topLevelItemCount())}

    def select(self,role):
        self.w._on_device_click(self.rows()[self.usb if role else self.dev],0)
        return self.w.usb_device_pages if role else self.w.stock_ipod_pages

    def test_one_row_per_device_and_no_ipod_cdj_request(self):
        rows=self.rows()
        self.assertEqual(self.w.device_tree.topLevelItemCount(),2)
        self.assertEqual(set(rows),{self.dev,self.usb})
        for item in rows.values():
            self.assertEqual(item.data(0,DEVROLE_ROLE),'')
        self.select('')
        self.assertEqual(self.w.device_content_stack.currentIndex(),1)
        self.assertNotIn(self.dev,self.w._usb_view_requests)
        self.assertEqual(self.w._drift_cache[self.dev],3)
        self.scan()
        self.assertIs(self.rows()[self.dev],rows[self.dev])
        self.assertIs(self.w._device_profiles[self.dev],self.profile)

    def test_usb_overview_stays_ready_during_probe_and_keeps_format_space(self):
        w = self.w
        w._native_device_exports().get(self.dev)
        self.select('')
        native = CdjLibrary((), 'Generated USB', 0, 0, (), 0, ())
        w._usb_view_cache[self.usb] = UsbSnapshot(self.usb_root, self.token, self.facts, native=native)
        pages = self.select('usb')
        footer = w._device_export_footer
        self.assertEqual(footer.stack.visible_panels, (footer.legacy,))
        self.assertFalse(pages.reformat_usb_button.isHidden())
        self.assertFalse(pages.reformat_footer.isHidden())
        self.assertTrue(pages.reformat_usb_button.sizePolicy().retainSizeWhenHidden())
        probe = object()
        coordinator = w._device_coordinator
        coordinator.reserve_probes([self.usb], probe)
        try:
            self.assertTrue(coordinator.owned(self.usb, 'cdj'))
            self.scan()
            self.assertEqual(pages.detail_trees['Playlists'].topLevelItem(2).text(1), 'Ready')
        finally:
            coordinator.release_probes(probe)

    def test_usb_export_never_retries_a_native_playlist_order(self):
        self.select('usb')
        with (mock.patch('desktop.ipod_order_intentions.pending', return_value={'order': ['one']}),
              mock.patch.object(self.w, '_sync_device') as sync,
              mock.patch.object(self.w, '_show_export_dialog') as chooser):
            self.w._device_primary_action()
            chooser.assert_called_once_with(self.usb)
            sync.assert_not_called()

    def test_primary_action_and_drop_pin_explicit_role_instead_of_current_selection(self):
        w=self.w;self.select('usb')
        with mock.patch.object(w,'_show_export_dialog') as chooser:
            w._device_primary_action();chooser.assert_called_once_with(self.usb)
        self.select('')
        with (mock.patch.object(w,'_begin_cdj_export') as cdj,
              mock.patch.object(w,'_begin_stock_ipod_sync') as stock):
            w._on_device_drop(self.dev,[('rb','Favorites')],role='ipod_usb')
            cdj.assert_not_called();stock.assert_not_called()
            w._on_device_drop(self.usb,[('rb','Favorites')])
            cdj.assert_called_once();self.assertEqual(cdj.call_args.kwargs,{'from_drop':True,'target_role':'generic_usb'})
            stock.assert_not_called();cdj.reset_mock()
            with mock.patch('desktop.ipod_playlist_preview._export_choice', return_value='both') as ask:
                w._on_device_drop(self.dev,[('rb','Favorites')])
                ask.assert_called_once_with(w, self.dev, [])
            stock.assert_called_once();cdj.assert_not_called()
        with mock.patch.object(w,'_on_device_drop') as drop:
            mime=QMimeData();mime.setText('rb\tFavorites')
            event=SimpleNamespace(position=lambda:QPointF(0,0),mimeData=lambda:mime,
                acceptProposedAction=mock.Mock(),ignore=mock.Mock())
            with mock.patch.object(w.device_tree,'itemAt',return_value=self.rows()[self.usb]):w.device_tree.dropEvent(event)
            drop.assert_called_once_with(self.usb,[('rb','Favorites')])
            event.acceptProposedAction.assert_called_once()

    def test_usb_menu_has_cdj_actions_and_physical_maintenance(self):
        w=self.w;seen=[]
        def choose(menu,_pos):
            seen.extend(action.text() for action in menu.actions());menu.actions()[1].trigger()
        with (mock.patch.object(w.device_tree,'itemAt',return_value=self.rows()[self.usb]),
              mock.patch('desktop.app.exec_transient_menu',side_effect=choose),
              mock.patch.object(w,'_begin_cdj_delete',create=True) as remove):
            w._device_menu(QPoint(0,0))
        self.assertEqual(seen,['Export…','Delete playlists…','Reformat USB…','Eject'])
        remove.assert_called_once_with(self.usb,target_role='generic_usb')

    def test_stock_background_publication_preserves_selected_usb_surface(self):
        w=self.w;self.select('');w._set_device_tab(2)
        self.assertEqual((w.device_tab_group.checkedId(),w.stock_ipod_pages.stack.currentIndex()),(2,2))
        pages=self.select('usb');position=w.device_content_stack.currentIndex()
        self.assertEqual((w.device_tab_group.checkedId(),pages.stack.currentIndex()),(0,0))
        w._set_device_tab(1)
        w._set_stock_device_tab(0)
        self.assertEqual((w.device_tab_group.checkedId(),pages.stack.currentIndex()),(1,1))
        stock=w.stock_ipod_pages
        with mock.patch.object(stock,'set_snapshot',side_effect=AssertionError('Hidden stock page replaced USB')):
            w._on_stock_device_view(self.dev,(replace(self.native,sync_state='local_changes',sync_local_changes=9),None))
        self.assertEqual(w.device_content_stack.currentIndex(),position)
        self.assertIs(w.device_content_stack.currentWidget(),pages)
        self.assertEqual(w._current_device_role,'')
        self.assertEqual(w.device_sync_btn.text(),'Export')
        self.assertEqual((w.device_tab_group.checkedId(),pages.stack.currentIndex()),(1,1))
        self.select('')
        self.assertEqual(w.device_tab_group.checkedId(),w.stock_ipod_pages.stack.currentIndex())

    def test_busy_eject_and_remount_retire_usb_row(self):
        w=self.w;self.select('usb');mount=w._device_coordinator.mounts[self.usb]
        native=CdjLibrary((CdjPlaylist('checked','0','Checked',False,()),),'Generated USB',0,0,(),0,())
        w._usb_view_cache[self.usb]=UsbSnapshot(self.usb_root,self.token,self.facts,native=native)
        w._present_usb_device(self.usb)
        w.usb_device_pages._playlist_items['checked'].setSelected(True)
        w._update_device_action_state()
        self.assertTrue(w.usb_device_pages.delete_playlist_button.isEnabled())
        worker=object();w._device_coordinator.begin(DeviceCommand(mount,'commit-cdj'),worker,Phase.EXECUTING)
        try:
            w._update_device_action_state();self.assertTrue(w.device_sync_btn.isEnabled())
            self.assertFalse(w.eject_btn.isEnabled())
            self.assertFalse(w.usb_device_pages.delete_playlist_button.isEnabled())
            with mock.patch('desktop.device_browser.QMessageBox.warning') as warning:w._eject(self.usb)
            warning.assert_called_once();self.assertFalse(w._device_coordinator.eject_pending)
        finally:w._device_coordinator.finished(worker)
        w._on_devices_scanned([('External',self.usb,50000,0,self.usb_profile)],
            mount_tokens={self.usb:self.token+1})
        self.assertEqual(w._current_device_path,'');self.assertEqual(w._current_device_role,'')
        self.assertNotEqual(w._device_coordinator.mounts[self.usb],mount)
        self.assertEqual(set(self.rows()),{self.usb})
        w._retire_ejected_device(self.usb)
        self.assertEqual(w.device_tree.topLevelItemCount(),0)
        self.assertNotIn(self.usb,w._device_profiles);self.assertNotIn(self.usb,w._device_coordinator.mounts)

    def test_usb_delete_accepts_other_drive_export_and_rejects_same_catalog(self):
        from soundbox.device_operations import DeviceSessionIdentity
        w = self.w
        pages = self.select('usb')
        coordinator = w._device_coordinator
        other = DeviceSessionIdentity('other', 1)
        coordinator.observe(other)
        for mount in (other, coordinator.mounts[self.usb]):
            worker = object()
            coordinator.begin(DeviceCommand(mount, 'commit-cdj', domain='cdj'), worker,
                              Phase.EXECUTING, independent=True)
            try:
                with mock.patch.object(w, '_begin_cdj_delete') as remove:
                    pages.delete_requested.emit(['42'])
                    if mount == other:
                        remove.assert_called_once_with(self.usb, ['42'], target_role='generic_usb')
                    else:
                        remove.assert_not_called()
            finally:
                coordinator.finished(worker)

    def test_usb_delete_signal_refuses_hidden_stock_page_and_pins_visible_role(self):
        w=self.w;pages=self.select('usb')
        with mock.patch.object(w,'_begin_cdj_delete',create=True) as remove:
            pages.delete_requested.emit(['42'])
            remove.assert_called_once_with(self.usb,['42'],target_role='generic_usb')
            remove.reset_mock();self.select('');pages.delete_requested.emit(['42']);remove.assert_not_called()

    def test_retired_stock_and_async_generic_usb_restore_keep_header_and_body_on_the_same_tab(self):
        w=self.w;self.select('');w._set_device_tab(2)
        w._retire_ejected_device(self.dev)
        target=self.root.parent/'ordinary-usb';target.mkdir();dev=str(target)
        profile=DeviceProfile('generic_usb','USB','fat32',False,False,True,False,False)
        rows=[('Ordinary USB',dev,50000,0,profile)];tokens={dev:target.stat().st_dev}
        w._on_devices_scanned(rows,mount_tokens=tokens)
        w._on_device_click(w.device_tree.topLevelItem(0),0)
        pages=w.usb_device_pages
        self.assertEqual((w.device_tab_group.checkedId(),pages.stack.currentIndex()),(0,0))
        # The requested worker now supplies this device's saved playlist tab.
        # Page restoration must not leave the old Overview header checked.
        facts=replace(self.facts,volume_uuid='ordinary-usb-uuid')
        native=CdjLibrary((),'Ordinary',0,0,(),0,())
        pages._states[facts.volume_uuid]=dict(page=1,expanded=[],selected='')
        w._usb_view_cache[dev]=UsbSnapshot(target,tokens[dev],facts,native=native)
        w._on_devices_scanned(rows,mount_tokens=tokens)
        self.assertEqual((w.device_tab_group.checkedId(),pages.stack.currentIndex()),(1,1))


class UsbPlaylistDeleteSelection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.pages=UsbDevicePages();self.addCleanup(self.pages.deleteLater)
        self.first=CdjPlaylist('1','0','First',False,())
        self.second=CdjPlaylist('2','0','Second',False,())
        self.folder=CdjPlaylist('3','0','Folder',True,())
        native=CdjLibrary((self.first,self.second,self.folder),'Generated USB',0,0,(),0,())
        self.snapshot=UsbSnapshot(Path('/generated/no-device-io'),7,
            DeviceFacts(volume_uuid='generated',writable=True),native=native)
        self.profile=SimpleNamespace(kind='generic_usb',label='USB',cdj_export=True)
        self.pages.set_snapshot(self.snapshot,name='Generated',profile=self.profile,free=0,drift=629)
        self.deleted=[];self.pages.delete_requested.connect(self.deleted.append)

    def test_checked_leaves_and_explicit_empty_folder_delete_exact_ids_and_reject_stale_menu(self):
        tree=self.pages.playlist_tree;first,second,folder=(tree.topLevelItem(i) for i in range(3))
        first.setSelected(True);second.setSelected(True)
        self.assertEqual(self.pages._selected_playlist_ids(),('1','2'))
        with mock.patch.object(tree,'itemAt',return_value=first),mock.patch('desktop.usb_device_view.exec_transient_menu',
                side_effect=lambda menu,_pos:menu.actions()[0].trigger()):self.pages._playlist_context_menu(QPoint(0,0))
        self.assertEqual(self.deleted,[['1','2']])
        first.setSelected(False);second.setSelected(False)
        folder.setSelected(True)
        self.assertEqual(self.pages._selected_playlist_ids(),('3',))
        with mock.patch.object(tree,'itemAt',return_value=folder),mock.patch('desktop.usb_device_view.exec_transient_menu',
                side_effect=lambda menu,_pos:menu.actions()[0].trigger()):self.pages._playlist_context_menu(QPoint(0,0))
        self.assertEqual(self.deleted,[['1','2'],['3']])
        folder.setSelected(False)
        first.setSelected(True)
        def replaced(menu,_pos):
            self.pages.set_snapshot(replace(self.snapshot),name='Generated',profile=self.profile,free=0,drift=0)
            menu.actions()[0].trigger()
        with mock.patch.object(tree,'itemAt',return_value=first),mock.patch('desktop.usb_device_view.exec_transient_menu',side_effect=replaced):
            self.pages._playlist_context_menu(QPoint(0,0))
        self.assertEqual(self.deleted,[['1','2'],['3']])
        self.pages.playlist_tree.topLevelItem(0).setSelected(True)
        self.pages.set_playlist_deletion_available(False)
        self.assertFalse(self.pages._selected_playlist_ids())

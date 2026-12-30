"""Quiet settings retain exact user gestures through real MainWindow routing."""
from copy import deepcopy
from dataclasses import replace
from threading import Event
from time import monotonic
import unittest
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton
from shiboken6 import isValid

from desktop.devices import DeviceFacts
from desktop.usb_settings import QUEUE,UsbSettingsController
from soundbox import my_settings
from soundbox.device_operations import DeviceSessionIdentity
from soundbox.state_repository import read_state
from tests import test_device_navigation_publication as fixture


class UsbSettingsUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixture.DeviceNavigationPublication.setUpClass()

    def setUp(self):
        self.case=fixture.DeviceNavigationPublication();self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.w=self.case.window;w=self.w
        _item,self.pages,_tree=self.case.select_device('generic_usb')
        self.dev=w._current_device_path;self.app=self.case.app
        self.facts=DeviceFacts(volume_uuid='device-uuid',writable=True)
        w._device_coordinator.observe(DeviceSessionIdentity(self.dev,7))
        native=w._usb_view_cache[self.dev].native
        slots=[(1,4,'genre',0,True),(2,17,'artist',1,True),(3,19,'album',2,True)]
        native=replace(native,preferences=dict(categories=deepcopy(slots),sorts=deepcopy(slots),
            sub_column=4,colors=[(1,'Pink')]),files=tuple(my_settings.new_files({}).items()))
        w._usb_view_cache[self.dev]=replace(w._usb_view_cache[self.dev],facts=self.facts,native=native)
        w._present_usb_device(self.dev)
        self.started=[];self.written=[];self.entered=[];self.holds=[]
        self.controller=UsbSettingsController(w,operation_factory=self.operation,
                                             facts_factory=lambda _dev:self.facts)
        vars(w)['usb_settings_controller']=self.controller
        self.addCleanup(self.release_workers)
        w.resize(1100,900);w.show();self.app.processEvents()

    def release_workers(self):
        for release in self.holds:release.set()
        self.controller.stop()
        worker=getattr(self.w,'_usb_settings_worker',None)
        if worker is not None:worker.cancel();worker.wait();self.app.processEvents()

    def wait(self,condition):
        end=monotonic()+7
        while not condition() and monotonic()<end:self.app.processEvents();QTest.qWait(1)
        self.assertTrue(condition(),'Generated settings fixture did not settle')

    def hold(self,index):
        while len(self.holds)<=index:
            event=Event();event.set();self.holds.append(event)
        self.holds[index].clear()

    def operation(self,job,_sources,guard):
        index=len(self.started);self.started.append(deepcopy(job))
        while len(self.holds)<=index:
            event=Event();event.set();self.holds.append(event)
        entered=Event();self.entered.append(entered)
        def run(cancel,_progress):
            queue=read_state(self.w._state_repository.path)['settings'][QUEUE]
            self.assertTrue(any(row['operation_id']==job['operation_id'] for row in queue))
            entered.set()
            if not self.holds[index].wait(6):raise RuntimeError('Owned writer fixture timed out')
            if cancel() or not guard():raise RuntimeError('Owned settings session changed')
            current=self.w._usb_view_cache[job['device']];native=current.native
            changes=job['changes'];preferences=deepcopy(native.preferences)
            for domain in ('categories','sorts'):
                if domain in changes:
                    order=changes[domain]
                    preferences[domain]=[(identity,menu,name,order.index(menu) if menu in order else seq,
                        menu in order) for identity,menu,name,seq,_visible in preferences[domain]]
            if 'sub_column' in changes:preferences['sub_column']=changes['sub_column']
            profile=my_settings.values(native.files)
            for name,fields in changes.get('my_settings',{}).items():profile.setdefault(name,{}).update(fields)
            result=replace(native,preferences=preferences,files=tuple(my_settings.new_files(profile).items()),
                name=changes.get('device_name',native.name),
                background_plus=changes.get('background_plus',native.background_plus))
            self.written.append(deepcopy(changes))
            return replace(current,native=result)
        return run

    def name(self,value,*,flush=True):
        edit=self.pages.controls['device_name'];edit.selectAll();QTest.keyClicks(edit,value)
        if flush:self.pages.flush_auto_settings()

    def settled(self):
        c=self.controller
        return not c.pending and not c.admission_pending and not self.pages._unadmitted_settings

    def choose(self,control,index):
        control.showPopup();self.app.processEvents()
        QTest.mouseClick(control.view().viewport(),Qt.LeftButton,
                         pos=control.view().visualRect(control.model().index(index,0)).center())

    def player_choice(self):
        self.w._set_device_tab(6)
        return next((pair,control) for pair,control in self.pages.my_settings.controls.items()
                    if control.isEnabled() and control.count()>1)

    def test_failed_cdj_baseline_blocks_queued_settings(self):
        import errno
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from desktop.cdj import suspend_cdj_failure
        from soundbox import cdj_transaction as tx

        mount = self.w._device_coordinator.mounts[self.dev]
        self.name('Queued')
        self.assertTrue(self.controller.pending)
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / 'catalog').write_bytes(b'old')
            session = tx.CdjSession(root, [], token=root.stat().st_dev, volume_uuid='device-uuid')
            with mock.patch.object(tx, '_hash_file', side_effect=OSError(errno.EIO, 'lost catalog')):
                with self.assertRaises(OSError) as caught:
                    tx._check_baseline(session, tx.Change('catalog', tx.digest(b'old'), None))
        suspend_cdj_failure(self.w, mount, caught.exception)
        self.controller._not_before = 0
        self.controller.pump()
        self.wait(lambda: bool(self.started or any(job['error'] for job in self.controller.pending)))
        self.assertEqual(self.started, [])
        self.assertIn('USB mount', self.controller.pending[0]['error'])

    def test_first_open_during_profile_replacement_keeps_current_options_and_drafts(self):
        from desktop.usb_preferences import MySettingsEditor
        editor = MySettingsEditor(deferred=True, auto_apply=True)
        self.addCleanup(editor.deleteLater)
        applied = []
        editor.auto_apply_requested.connect(applied.append)
        original = my_settings.values(tuple(my_settings.new_files({}).items()))
        editor.set_profile(original)
        while not editor.prepared and len(editor.controls) < 2:
            editor.prepare_step(0)
        self.assertFalse(editor.prepared)
        first, second = editor.controls.items()
        (name, key), control = first
        (other, field), unavailable = second
        self.assertGreater(control.count(), 1)
        index = (control.currentIndex() + 1) % control.count()
        desired = control.itemData(index)
        control.setCurrentIndex(index)
        replacement = deepcopy(original)
        del replacement[other][field]
        editor.set_profile(replacement, preserve_edits=True)
        editor.finish_preparation()
        self.assertEqual(control.currentData(), desired)
        self.assertFalse(unavailable.isEnabled())
        self.assertIsNone(unavailable.currentData())
        self.assertEqual(editor.delta(), {name: {key: desired}})
        editor.set_profile(original, preserve_edits=True)
        self.assertTrue(unavailable.isEnabled())
        self.assertEqual(unavailable.currentData(), original[other][field])
        registry = my_settings.catalogue()['formats']
        for (filename, setting), combo in editor.controls.items():
            options = registry[filename]['fields'][setting]['values']
            self.assertEqual([combo.itemData(i) for i in range(combo.count())], list(options))
        self.assertEqual(applied, [])
        editor.set_profile(original)
        self.assertEqual(editor.current(), original)
        self.assertEqual(editor.delta(), {})
        self.assertEqual(applied, [])

    def test_same_attachment_refresh_retains_name_selection_and_updates_color_without_activation(self):
        pages = self.pages
        name = pages.controls['device_name']
        color = pages.controls['background_plus']
        changed = (color.currentIndex() + 1) % 9
        activated = []
        color.activated.connect(activated.append)
        self.hold(0)
        self.name('Night Club', flush=False)
        name.setSelection(2, 4)
        original = pages._snapshot
        replacement = replace(original, native=replace(original.native, background_plus=changed))
        pages.set_snapshot(replacement, name='Device', profile=pages._delete_profile,
                           free=None, drift=None, attachment=pages._presentation_attachment)
        self.assertIs(pages.controls['device_name'], name)
        self.assertIs(pages.controls['background_plus'], color)
        self.assertEqual(name.text(), 'Night Club')
        self.assertEqual(name.selectedText(), 'ght ')
        self.assertEqual(color.currentIndex(), changed)
        self.assertEqual(activated, [])
        self.wait(lambda: bool(self.started))
        self.holds[0].set()
        self.wait(self.settled)
        self.assertEqual(self.written, [{'device_name': 'Night Club'}])

    def test_usb_overview_replaces_unavailable_choices_and_resets_on_reattachment(self):
        pages = self.pages
        original = pages._snapshot

        def publish(value, token=original.mount_token):
            native = replace(original.native, display=(('waveform_color', value),))
            pages.set_snapshot(replace(original, mount_token=token, native=native),
                               name='Device', profile=pages._delete_profile, free=None, drift=None,
                               attachment=pages._presentation_attachment)
            return pages.controls['waveform_color']

        control = publish('RGB')
        self.assertTrue(control.isEnabled())
        self.assertEqual(control.currentText(), 'RGB')
        updated = publish('BLUE')
        self.assertIs(control, updated)
        self.assertEqual(updated.currentText(), 'BLUE')
        missing = publish('Unknown mode')
        self.assertFalse(missing.isEnabled())
        self.assertEqual(missing.currentText(), 'Unknown mode')
        restored = publish('3Band')
        self.assertTrue(restored.isEnabled())
        self.assertEqual(restored.currentText(), '3Band')
        self.assertEqual(restored.findText('Unknown mode'), -1)
        restored.setCurrentIndex(restored.findText('BLUE'))
        remounted = publish('3Band', original.mount_token + 1)
        self.assertIsNot(remounted, restored)
        self.assertEqual(remounted.currentText(), '3Band')
        self.assertFalse(self.started)
        self.assertFalse(self.written)

    def test_waiting_library_keeps_visible_failure_on_retry_and_clears_on_usb_switch(self):
        w, pages, controller = self.w, self.pages, self.controller
        original = w.lib
        with mock.patch.object(controller, 'factory', side_effect=RuntimeError('source A details')):
            self.name('First')
            self.wait(lambda: controller.pending and controller.pending[0]['error']
                      and not controller.admission_pending)
        self.assertEqual(pages.settings_error.text(), 'source A details')
        w.lib = replace(original, source_library_id='library-B')
        self.addCleanup(setattr, w, 'lib', original)
        controller.pump()
        self.assertTrue(pages.settings_attention.isHidden())
        self.name('Waiting')
        self.wait(lambda: len(controller.pending) == 2 and not controller.admission_pending)
        controller.pump()
        before = read_state(w._state_repository.path)['settings'][QUEUE]
        message = pages.settings_error.text()
        self.assertIn('waiting', message)
        self.assertNotIn('source A details', message)
        self.assertFalse(pages.settings_attention.isHidden())
        QTest.mouseClick(pages.settings_retry, Qt.LeftButton)
        self.app.processEvents()
        self.assertEqual(pages.settings_error.text(), message)
        self.assertEqual(controller.pending, before)
        current = pages._snapshot
        other = replace(current, target=current.target.with_name('USB-B'), mount_token=8,
                        facts=replace(current.facts, volume_uuid='other'))
        pages.set_snapshot(other, name='Other', profile=pages._delete_profile, free=None, drift=None,
                           attachment=DeviceSessionIdentity(str(other.target), 8))
        controller.pump()
        self.assertTrue(pages.settings_attention.isHidden())
        self.assertIsNone(pages._settings_error_binding)
        w._present_usb_device(self.dev)
        controller.pump()
        self.assertEqual(pages.settings_error.text(), message)
        self.assertIs(pages._settings_error_binding[0], pages._snapshot)
        self.assertEqual(read_state(w._state_repository.path)['settings'][QUEUE], before)
        self.assertFalse(self.started)
        self.assertFalse(self.written)

    def test_foreign_failure_cannot_clear_a_local_unsaved_draft(self):
        w, pages, controller = self.w, self.pages, self.controller
        original = w.lib
        with mock.patch.object(controller, 'factory', side_effect=RuntimeError('other library')):
            self.name('First')
            self.wait(lambda: controller.pending and controller.pending[0]['error']
                      and not controller.admission_pending)
        w.lib = replace(original, source_library_id='library-B')
        self.addCleanup(setattr, w, 'lib', original)
        binding = pages._settings_binding()
        draft = {'device_name': 'Unsaved'}
        scope = w._usb_settings_scope()
        pages.retain_unadmitted_settings(binding, draft, scope)
        message = pages.settings_error.text()
        controller.pump()
        self.assertTrue(message)
        self.assertEqual(pages.settings_error.text(), message)
        self.assertFalse(pages.settings_discard.isHidden())
        self.assertEqual(pages._unadmitted_settings, [(binding, draft, scope)])
        self.assertFalse(self.written)

    def _failed_local_save_after_page_switch(self, *, acknowledgement):
        w, pages, controller = self.w, self.pages, self.controller
        original = w._state_repository.commit_patch

        def fail(patch):
            changes, _ = patch.edits()
            queue = changes.get(('settings', QUEUE))
            if queue is not None and (queue == []) == acknowledgement:
                raise OSError('local storage unavailable' + ('' if acknowledgement else 'x' * 4500))
            return original(patch)

        with mock.patch.object(w._state_repository, 'commit_patch', side_effect=fail):
            self.name('Chosen')
            self.wait(lambda: bool(controller.admission_error))
        self.assertIn('local storage unavailable', pages.settings_error.text())
        self.assertLessEqual(len(pages.settings_error.text()), 4096)
        self.assertFalse(controller.queue_error())
        current = pages._snapshot
        other = replace(current, target=current.target.with_name('USB-B'), mount_token=8,
                        facts=replace(current.facts, volume_uuid='other'))
        pages.set_snapshot(other, name='Other', profile=pages._delete_profile, free=None, drift=None,
                           attachment=DeviceSessionIdentity(str(other.target), 8))
        controller.pump()
        self.assertTrue(pages.settings_attention.isHidden())
        if acknowledgement:
            w._device_coordinator.disconnect(self.dev)
            w._device_coordinator.observe(DeviceSessionIdentity(self.dev, 9))
            w._device_mount_tokens[self.dev] = 9
            current = replace(current, mount_token=9)
            w._usb_view_cache[self.dev] = current
        w._present_usb_device(self.dev)
        controller.pump()
        self.assertFalse(pages.settings_attention.isHidden())
        self.assertIn('local storage unavailable', pages.settings_error.text())
        self.assertIs(pages._settings_error_binding[0], current)
        self.assertEqual(len(self.written), int(acknowledgement))
        QTest.mouseClick(pages.settings_retry, Qt.LeftButton)
        self.wait(self.settled)
        self.assertTrue(pages.settings_attention.isHidden())
        self.assertEqual(self.written, [{'device_name': 'Chosen'}])
        self.assertEqual(read_state(w._state_repository.path)['settings'][QUEUE], [])
        if acknowledgement:
            self.assertIs(w._usb_view_cache[self.dev], current)

    def test_remounted_usb_restores_local_ack_retry_without_another_write(self):
        self._failed_local_save_after_page_switch(acknowledgement=True)

    def test_returned_usb_restores_failed_admission_before_dispatch(self):
        self._failed_local_save_after_page_switch(acknowledgement=False)

    def test_failed_ack_keeps_newer_return_to_baseline_through_each_publication(self):
        w,p,c=self.w,self.pages,self.controller
        pair,control=self.player_choice();baseline=control.currentData()
        first_index=(control.currentIndex()+1)%control.count()
        self.assertNotEqual(control.itemData(first_index),baseline)
        original=w._state_repository.commit_patch
        def fail_ack(patch):
            changes,_=patch.edits()
            if changes.get(('settings',QUEUE))==[]:raise OSError('Generated ACK storage failure')
            return original(patch)
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=fail_ack):
            self.choose(control,first_index);self.wait(lambda:bool(c.ack.error))
            self.choose(control,control.findData(baseline))
            self.assertEqual(len(p._unadmitted_settings),1)
            self.assertEqual(control.currentData(),baseline)
        self.hold(1);observed=[];present=w._present_usb_device
        def publish(*args,**kwargs):
            present(*args,**kwargs);observed.append(control.currentData())
        with mock.patch.object(w,'_present_usb_device',side_effect=publish):
            QTest.mouseClick(p.settings_retry,Qt.LeftButton)
            self.wait(lambda:len(self.entered)>1 and self.entered[1].is_set())
        self.assertTrue(observed)
        self.assertEqual(observed,[baseline]*len(observed))
        self.assertEqual(control.currentData(),baseline)
        self.holds[1].set();self.wait(self.settled)
        self.assertEqual(my_settings.values(w._usb_view_cache[self.dev].native.files)[pair[0]][pair[1]],baseline)
        self.assertEqual(read_state(w._state_repository.path)['settings'][QUEUE],[])

    def test_global_save_preserves_pending_usb_choice_and_both_durable_profiles(self):
        w=self.w
        pair,control=self.player_choice();baseline=control.currentData()
        chosen_index=(control.currentIndex()+1)%control.count()
        chosen=control.itemData(chosen_index)
        self.assertNotEqual(chosen,baseline);self.hold(0)
        self.choose(control,chosen_index)
        self.wait(lambda:bool(self.entered and self.entered[0].is_set()))
        profile=my_settings.values(my_settings.new_files({}).items())
        global_pair,global_control=next((key,widget) for key,widget in self.pages.my_settings.controls.items()
                                       if key!=pair and widget.isEnabled() and widget.count()>1)
        global_choice=global_control.itemData((global_control.currentIndex()+1)%global_control.count())
        profile[global_pair[0]][global_pair[1]]=global_choice
        self.assertNotEqual(profile[pair[0]][pair[1]],chosen)
        self.assertNotEqual(profile,w.settings['cdj_my_settings'])
        w._save_global_my_settings(profile)
        self.assertEqual(read_state(w._state_repository.path)['settings']['cdj_my_settings'],profile)
        self.assertEqual(control.currentData(),chosen)
        self.holds[0].set();self.wait(self.settled)
        self.assertEqual(my_settings.values(w._usb_view_cache[self.dev].native.files)[pair[0]][pair[1]],chosen)
        self.assertEqual(control.currentData(),chosen)
        self.assertEqual(read_state(w._state_repository.path)['settings']['cdj_my_settings'],profile)
        self.assertEqual(read_state(w._state_repository.path)['settings'][QUEUE],[])

    def test_newer_name_during_failed_ack_retries_through_production_router(self):
        c=self.controller;w=self.w;p=self.pages
        original=w._state_repository.commit_patch
        def fail_ack(patch):
            changes,_=patch.edits()
            if changes.get(('settings',QUEUE))==[]:raise OSError('Generated ACK storage failure')
            return original(patch)
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=fail_ack):
            self.name('First');self.wait(lambda:bool(c.ack.error))
            self.name('Newer')
            self.assertEqual(len(p._unadmitted_settings),1)
            self.assertIn('USB',w._pending_save_reason())
            self.assertEqual(self.written,[{'device_name':'First'}])
        QTest.mouseClick(p.settings_retry,Qt.LeftButton)
        self.wait(self.settled)
        self.assertEqual(w._usb_view_cache[self.dev].native.name,'Newer')
        self.assertEqual(p.controls['device_name'].text(),'Newer')
        self.assertEqual(read_state(w._state_repository.path)['settings'][QUEUE],[])
        self.assertEqual(self.written,[{'device_name':'First'},{'device_name':'Newer'}])

    def test_eject_waits_for_accepted_settings_before_worker_and_through_ack(self):
        c=self.controller;w=self.w;self.hold(0);observed=[]
        def eject_transport(_dev):
            observed.append((self.settled(),read_state(w._state_repository.path)['settings'][QUEUE],
                             w._usb_settings_worker))
        with mock.patch.object(w,'_begin_macos_eject',side_effect=eject_transport) as eject:
            self.name('Before Eject')
            self.assertTrue(c.busy);self.assertIsNone(getattr(w,'_usb_settings_worker',None))
            w._eject(self.dev)
            self.assertFalse(w._device_coordinator.eject_pending);eject.assert_not_called()
            self.wait(lambda:bool(self.entered and self.entered[0].is_set()))
            eject.assert_not_called();self.holds[0].set()
            self.wait(lambda:eject.called)
            eject.assert_called_once_with(self.dev)
        self.assertEqual(observed,[(True,[],None)])
        self.assertEqual(self.written,[{'device_name':'Before Eject'}])
        w._device_coordinator.eject_pending='';w._exporting=False
        w._eject_owner=None;w._eject_session=None

    def test_remount_closes_old_popup_and_cannot_borrow_a_new_attachment(self):
        w=self.w;p=self.pages;c=self.controller
        for token in (8,8):
            with self.subTest(token=token):
                original=p._settings_binding();old_mount=p._presentation_attachment
                control=p.controls['background_plus'];control.showPopup();self.app.processEvents()
                popup=control.view();self.assertTrue(popup.isVisible())
                w._device_coordinator.disconnect(self.dev)
                fresh=DeviceSessionIdentity(self.dev,token)
                w._device_coordinator.observe(fresh);w._device_mount_tokens[self.dev]=token
                self.assertNotEqual(old_mount,fresh)
                w._usb_view_cache.pop(self.dev)
                self.assertFalse(c.enqueue(original,{'background_plus':1}))
                snapshot=replace(original[0],mount_token=token)
                w._usb_view_cache[self.dev]=snapshot;w._present_usb_device(self.dev)
                self.app.processEvents()
                self.assertFalse(isValid(popup) and popup.isVisible())
                w._on_auto_usb_settings(original,{'background_plus':1})
                self.assertFalse(c.pending);self.assertEqual(self.written,[])
                self.assertEqual(len(p._unadmitted_settings),1)
                w._discard_unadmitted_usb_settings()

    def test_unadmitted_input_blocks_quit_restore_and_discard_cancels_debounce(self):
        w=self.w;p=self.pages;c=self.controller
        with mock.patch.object(c,'enqueue',return_value=False), \
                mock.patch.object(w,'_flash_status') as footer:
            self.name('Unadmitted')
            footer.assert_not_called()
        self.assertEqual(len(p._unadmitted_settings),1)
        self.assertIn('USB',w._pending_save_reason())
        with mock.patch.object(w,'_flash_status'):
            self.assertFalse(w._begin_state_maintenance(restoring=True))
            self.assertFalse(w._begin_state_maintenance(restoring=False))
        self.name('Newer debounce',flush=False)
        w._discard_unadmitted_usb_settings()
        QTest.qWait(400);self.app.processEvents()
        self.assertFalse(p._unadmitted_settings);self.assertFalse(c.pending)
        self.assertEqual(self.written,[])
        self.wait(lambda:not getattr(w._state_committer,'pending',False))
        with mock.patch.object(w,'_flash_status'):
            self.assertTrue(w._begin_state_maintenance(restoring=True))
        w._end_state_maintenance()

    def test_older_ack_keeps_newer_order_column_and_player_choices_until_tail_ack(self):
        w=self.w;p=self.pages;c=self.controller;self.hold(0);self.hold(1)
        w._set_device_tab(2);categories=p.categories
        up=next(button for button in categories.findChildren(QPushButton) if button.text()=='Up')
        categories.active.setCurrentRow(1);QTest.mouseClick(up,Qt.LeftButton)
        self.wait(lambda:bool(self.entered and self.entered[0].is_set()))
        categories.active.setCurrentRow(2);QTest.mouseClick(up,Qt.LeftButton)
        desired_order=categories.order()
        w._set_device_tab(4);column=p.column.column
        self.choose(column,column.findData(19));self.assertEqual(column.currentData(),19)
        w._set_device_tab(6);editor=p.my_settings
        self.assertTrue(editor.prepared)
        pair,control=next((pair,control) for pair,control in editor.controls.items()
                          if control.isEnabled() and control.count()>1)
        index=(control.currentIndex()+1)%control.count();chosen=control.itemData(index)
        self.choose(control,index);self.assertEqual(control.currentData(),chosen)
        self.wait(lambda:not c.admission_pending)
        self.holds[0].set();self.wait(lambda:len(self.entered)>1 and self.entered[1].is_set())
        self.assertEqual(categories.order(),desired_order)
        self.assertEqual(column.currentData(),19)
        self.assertEqual(editor.controls[pair].currentData(),chosen)
        self.assertNotEqual(w._usb_view_cache[self.dev].native.preferences['categories'],p._preferences['categories'])
        self.holds[1].set();self.wait(self.settled)
        final=w._usb_view_cache[self.dev].native
        actual_order=[row[1] for row in sorted(final.preferences['categories'],key=lambda row:row[3]) if row[4]]
        self.assertEqual(actual_order,desired_order)
        self.assertEqual(final.preferences['sub_column'],19)
        self.assertEqual(my_settings.values(final.files)[pair[0]][pair[1]],chosen)
        self.assertEqual(categories.order(),desired_order)
        self.assertEqual(column.currentData(),19)
        self.assertEqual(editor.controls[pair].currentData(),chosen)
        self.assertEqual(len(self.written),2)

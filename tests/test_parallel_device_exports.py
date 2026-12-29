"""Independent native and CDJ exports on separate disposable devices."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from queue import Queue
from threading import Barrier, Event, Thread
import unittest
from unittest import mock
import uuid

from clickwheel.ipod import get_ipod_tracks, read_ipod
from soundbox import cdj_export, cdj_transaction, dual_ipod
from soundbox.cdj_partial_export import PartialExportCommitted
from soundbox.cdj_usb import DATABASE_FILES, read_library
from soundbox.device_operations import DeviceCommand, DeviceOperationCoordinator, DeviceSessionIdentity, Phase, adapter_result
from soundbox.operation_control import CancellationReason, operation_scope
from tests import test_cdj_integration as cdj_builders
from tests import test_dual_ipod as dual_builders


class ParallelActualDeviceExports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cdj_builders.CdjIntegrationTests.setUpClass()

    def setUp(self):
        self.dual=dual_builders.DualIpodSyncTests();self.dual.setUp()
        self.addCleanup(self.dual.doCleanups)
        self.cdj=cdj_builders.CdjIntegrationTests();self.cdj.setUp()
        self.addCleanup(self.cdj.doCleanups)
        self.cdj.extra_track('18');self.cdj.playlist.keys=['17','18','17']
        self.ipod=self.dual.ipod.resolve()
        self.usb=self.cdj.root/'second-usb'
        self.usb.mkdir()
        self.other=self.cdj.target
        self.coordinator=DeviceOperationCoordinator(serialize_copies=False)
        self.identities={}
        for path in (self.ipod,self.usb,self.other):
            identity=DeviceSessionIdentity(str(path),path.stat().st_dev)
            self.coordinator.observe(identity);self.identities[path]=identity
        source_paths={self.dual.safe,self.dual.unsafe}
        source_paths.update(Path(row['source_path']) for row in self.cdj.request['tracks'])
        self.sources={path:path.read_bytes() for path in source_paths}
        self.threads={};self.states={};self.commands={};self.releases={};self.entered={}
        self.outcomes=Queue();self.results={};self.barriers=[]
        self.addCleanup(self.join_all)

    def join_all(self):
        for release in self.releases.values():release.set()
        for barrier in self.barriers:barrier.abort()
        for thread in self.threads.values():
            thread.join(12)
            self.assertFalse(thread.is_alive(),'Generated writer did not join')

    def cdj_plan(self,target,role):
        case=self.cdj
        def captured(_library,tracks,**_kwargs):
            value=deepcopy(case.request);ids={int(track.track_id) for track in tracks}
            value['tracks']=[row for row in value['tracks'] if int(row['id']) in ids]
            value['track_extras']=[row for row in value['track_extras'] if int(row['source_id']) in ids]
            return value
        # Only source SQL is replaced by the fixture's explicit captured native
        # DTO. Acquisition, renderer, writer, guards and readback are production.
        with mock.patch('soundbox.cdj_source.capture_metadata',side_effect=captured):
            plan=cdj_export.plan_export(case.lib,[case.playlist],target,token=target.stat().st_dev,
                volume_uuid=str(uuid.uuid4()),target_role=role,additive=True,recovery_root=case.recovery)
        case.plans.append(plan)
        return plan

    def start(self,name,target,domain,operation,barrier):
        entered=Event();release=Event();self.entered[name]=entered;self.releases[name]=release
        first=True
        def progress(done,total,label):
            nonlocal first
            if first and done and label:
                first=False;entered.set();barrier.wait(10)
                if not release.wait(10):raise AssertionError('Generated writer was not released')
        def run():
            try:
                with operation_scope(self.states[name].cancellation):
                    result=operation(progress)
            except BaseException as error:
                result=error
            self.outcomes.put((name,result))
        thread=Thread(target=run,name='generated-'+name)
        command=DeviceCommand(self.identities[target],'commit-'+domain,domain=domain)
        self.threads[name]=thread;self.commands[name]=command
        self.states[name]=self.coordinator.begin(command,thread,Phase.EXECUTING,independent=True)
        thread.start()

    def await_entered(self):
        for name,event in self.entered.items():
            self.assertTrue(event.wait(10),'No actual write reached barrier: '+name)

    def finish(self,name):
        self.releases[name].set();self.threads[name].join(12)
        self.assertFalse(self.threads[name].is_alive(),'Writer remained active: '+name)
        while name not in self.results:
            key,value=self.outcomes.get(timeout=2);self.results[key]=value
        result=self.results[name]
        self.coordinator.publish(self.threads[name],adapter_result(self.commands[name],result))
        self.assertIsNotNone(self.coordinator.state_for(self.threads[name]))
        self.coordinator.finished(self.threads[name])
        return result

    def assert_eject_blocked(self):
        with self.assertRaises(RuntimeError):
            self.coordinator.begin(DeviceCommand(self.identities[self.ipod],'eject'),object(),Phase.EJECTING)

    def assert_sources_unchanged(self):
        for path,before in self.sources.items():self.assertEqual(path.read_bytes(),before)

    def assert_dual_readback(self):
        manifest=json.loads((self.ipod/'.soundbox/manifest.json').read_bytes())
        self.assertEqual(manifest['schema'],dual_ipod.DUAL_MANIFEST_SCHEMA)
        for path,row in manifest['files'].items():
            actual=self.ipod/path.lstrip('/')
            self.assertTrue(actual.is_file(),path)
            if row.get('sha256'):
                self.assertEqual(hashlib.sha256(actual.read_bytes()).hexdigest(),row['sha256'],path)
        native=get_ipod_tracks(read_ipod(self.ipod))
        for row in native:
            self.assertTrue((self.ipod/row['location'].lstrip(':').replace(':','/')).is_file())
        self.assertTrue(any(row.get('title')=='Safe' for row in native))
        return {path.relative_to(self.ipod).as_posix():path.read_bytes()
                for directory in ('iPod_Control','Music','Playlists','.rockbox')
                for path in (self.ipod/directory).rglob('*') if path.is_file()}

    def assert_cdj_readback(self,target,expected):
        native=read_library(target,target.stat().st_dev,check_pair=True)
        self.assertIsNotNone(native)
        self.assertEqual({song.source_id for song in native.songs},set(expected))
        for song in native.songs:
            self.assertTrue((target/song.path.lstrip('/')).is_file())
        return {path:(target/path).read_bytes() for path in DATABASE_FILES}

    def test_dual_and_two_usb_drives_publish_concurrently(self):
        dual=self.dual._plan();cdj=self.cdj_plan(self.usb,'generic_usb')
        other=self.cdj_plan(self.other,'generic_usb');barrier=Barrier(3);self.barriers.append(barrier)
        self.start('dual',self.ipod,'ipod',lambda progress:dual_ipod.commit_dual_ipod_sync(dual,progress),barrier)
        self.start('cdj',self.usb,'cdj',lambda progress:cdj_transaction.commit(cdj,on_progress=progress),barrier)
        self.start('other',self.other,'cdj',lambda progress:cdj_transaction.commit(other,on_progress=progress),barrier)
        self.await_entered();self.assert_eject_blocked()
        self.assertNotIsInstance(self.finish('other'),BaseException)
        self.assert_cdj_readback(self.other,{'17','18'});self.assert_eject_blocked()
        self.assertNotIsInstance(self.finish('cdj'),BaseException)
        cdj_bytes=self.assert_cdj_readback(self.usb,{'17','18'});self.assert_eject_blocked()
        self.assertNotIsInstance(self.finish('dual'),BaseException)
        self.assert_dual_readback()
        for path,raw in cdj_bytes.items():self.assertEqual((self.usb/path).read_bytes(),raw)
        eject=object();self.coordinator.begin(DeviceCommand(self.identities[self.ipod],'eject'),eject,Phase.EJECTING)
        self.coordinator.finished(eject);self.assert_sources_unchanged()

    def test_cdj_failure_rolls_back_its_namespace_while_dual_finishes(self):
        dual=self.dual._plan();cdj=self.cdj_plan(self.usb,'generic_usb')
        barrier=Barrier(2);self.barriers.append(barrier)
        def failed(progress):
            def fault(done,total,label):
                progress(done,total,label)
                raise OSError('Generated independent CDJ publication fault')
            return cdj_transaction.commit(cdj,on_progress=fault)
        self.start('dual',self.ipod,'ipod',lambda progress:dual_ipod.commit_dual_ipod_sync(dual,progress),barrier)
        self.start('cdj',self.usb,'cdj',failed,barrier)
        self.await_entered();self.assertIsInstance(self.finish('cdj'),OSError)
        self.assertFalse((self.usb/cdj_transaction.MANIFEST).exists())
        self.assertFalse((self.usb/cdj_transaction.JOURNAL).exists())
        self.assert_eject_blocked();self.assertNotIsInstance(self.finish('dual'),BaseException)
        self.assert_dual_readback();self.assert_sources_unchanged()

    def test_cdj_partial_cancel_retains_usable_catalog_without_cancelling_dual(self):
        from soundbox.cdj_incremental import referenced_files
        dual=self.dual._plan();cdj=self.cdj_plan(self.usb,'generic_usb')
        barrier=Barrier(2);self.barriers.append(barrier)
        first=next(row for row in cdj.manifest['view']['track_rows'] if str(row['source_id'])=='17')
        needed=referenced_files({'track_rows':[first]})
        seen=set(cdj.manifest['files'])-{change.path for change in cdj.changes}
        def cancelled(progress):
            def observe(done,total,label):
                progress(done,total,label);seen.add(label)
                if needed<=seen:self.coordinator.cancel(worker=self.threads['cdj'],reason=CancellationReason.USER_CANCEL)
            return cdj_transaction.commit(cdj,on_progress=observe)
        self.start('dual',self.ipod,'ipod',lambda progress:dual_ipod.commit_dual_ipod_sync(dual,progress),barrier)
        self.start('cdj',self.usb,'cdj',cancelled,barrier)
        self.await_entered();result=self.finish('cdj')
        self.assertIsInstance(result,PartialExportCommitted);self.assertEqual(result.saved,1)
        cdj_bytes=self.assert_cdj_readback(self.usb,{'17'})
        self.assertFalse(self.states['dual'].cancellation.is_set());self.assert_eject_blocked()
        self.assertNotIsInstance(self.finish('dual'),BaseException);self.assert_dual_readback()
        for path,raw in cdj_bytes.items():self.assertEqual((self.usb/path).read_bytes(),raw)
        self.assert_sources_unchanged()


class ParallelManagerActualWriters(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])
        cdj_builders.CdjIntegrationTests.setUpClass()

    def test_real_cdj_controller_keeps_legacy_dual_owner_and_actual_results_separate(self):
        from time import monotonic,sleep
        from desktop.cdj_exports import CdjExports
        from desktop.devices import DeviceFacts
        from soundbox.device_profile import DeviceProfile
        from tests.test_cdj_export_lanes import LaneHost
        case=ParallelActualDeviceExports();case.setUp();self.addCleanup(case.doCleanups)
        host=LaneHost(case.cdj.root);controller=CdjExports(host)
        self.addCleanup(lambda:(controller.close(),controller.tasks.join(),host.close(),host.deleteLater(),self.app.processEvents()))
        host.lib=case.cdj.lib
        host.lib.source = str(case.cdj.root / 'db' / 'master.db')
        host.tag_controller.data_root = case.cdj.root / 'state'
        host.tag_controller.data_root.mkdir(exist_ok=True)
        host.lib.source_playlist_catalog={'nodes':[{'ID':case.cdj.playlist.pid,
            'UUID':'generated-playlist-uuid','rb_local_deleted':0}]}
        host._device_coordinator=case.coordinator
        host._device_mount_tokens={str(path):identity.mount_token for path,identity in case.identities.items()}
        host._device_profiles[str(case.ipod)]=DeviceProfile('dual_boot','iPod','fat32',True,True,False,True,True)
        host._device_profiles[str(case.usb)]=DeviceProfile('generic_usb','USB','fat32',False,False,False,False,False)
        host._current_device_path=str(case.usb);host._current_device_role=''
        host._exporting=True;host.titles={};host.overrides={};host.art_cache=None
        host._data_file=case.cdj.root/'state'/'library.json'
        host._flash_status=lambda *_args:None
        facts=DeviceFacts(volume_uuid=str(uuid.uuid4()),writable=True,filesystem_name='fat32')
        dual=case.dual._plan();barrier=Barrier(2);case.barriers.append(barrier)
        cdj_entered=Event();cdj_release=Event();self.addCleanup(cdj_release.set)
        actual_commit=cdj_transaction.commit
        def observed_commit(plan,**kwargs):
            original=kwargs.get('on_progress',lambda *_args:None);first=True
            def progress(done,total,label):
                nonlocal first
                if first and done and label:
                    first=False;cdj_entered.set();barrier.wait(10)
                    if not cdj_release.wait(10):raise AssertionError('Controller writer was not released')
                original(done,total,label)
            return actual_commit(plan,**{**kwargs,'on_progress':progress})
        def captured(_library,tracks,**_kwargs):
            value=deepcopy(case.cdj.request);ids={int(track.track_id) for track in tracks}
            value['tracks']=[row for row in value['tracks'] if int(row['id']) in ids]
            value['track_extras']=[row for row in value['track_extras'] if int(row['source_id']) in ids]
            return value
        case.start('dual',case.ipod,'ipod',lambda progress:dual_ipod.commit_dual_ipod_sync(dual,progress),barrier)
        with mock.patch('desktop.cdj_exports.device_facts',return_value=facts), \
                mock.patch('soundbox.cdj_source.capture_metadata',side_effect=captured), \
                mock.patch.object(cdj_transaction,'commit',side_effect=observed_commit):
            self.assertFalse(controller.enqueue(str(case.ipod),[case.cdj.playlist],target_role='ipod_usb'))
            self.assertFalse(controller.enqueue(str(case.ipod),[case.cdj.playlist]))
            self.assertTrue(controller.enqueue(str(case.usb),[case.cdj.playlist],target_role='generic_usb'))
            deadline=monotonic()+12
            while not cdj_entered.is_set():
                self.app.processEvents();self.assertLess(monotonic(),deadline);sleep(.001)
            self.assertTrue(case.entered['dual'].is_set());case.assert_eject_blocked()
            cdj_release.set()
            lane=controller.lanes[(str(case.usb),'generic_usb',case.identities[case.usb].mount_epoch)]
            deadline=monotonic()+12
            while controller.tasks.pending or lane.request is not None:
                self.app.processEvents();self.assertLess(monotonic(),deadline);sleep(.001)
            self.assertNotIsInstance(lane.result,BaseException)
        cdj_bytes=case.assert_cdj_readback(case.usb,{'17','18'})
        case.assert_eject_blocked()
        self.assertFalse(case.states['dual'].cancellation.is_set())
        self.assertNotIsInstance(case.finish('dual'),BaseException);case.assert_dual_readback()
        for path,raw in cdj_bytes.items():self.assertEqual((case.usb/path).read_bytes(),raw)
        case.assert_sources_unchanged()

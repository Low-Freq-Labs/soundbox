"""Actual window review/selection/durable acknowledgement without real disposal."""
from copy import deepcopy
from dataclasses import replace
import json
import hashlib
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock
from uuid import uuid4

from PySide6.QtCore import QObject,QPoint,Qt,Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QAbstractItemView

from soundbox.library import Library,Track
from soundbox import graveyard
from soundbox import analysis
from soundbox.state_repository import read_state
from desktop.removal import KEY,DONE,REVIEW


class GraveyardStartupPresentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_delayed_background_preparation_refuses_a_destroyed_window(self):
        from PySide6.QtCore import QCoreApplication,QEvent,QTimer
        from desktop.app import MainWindow
        from soundbox.providers import Providers
        with tempfile.TemporaryDirectory() as area, \
                mock.patch.object(MainWindow,'_refresh_devices'), \
                mock.patch('soundbox.rekordbox_db.db_available',return_value=False):
            window=MainWindow(providers=Providers('public'),isolated_dir=Path(area))
            window.lib=Library({},[],'retired-fixture')
            callback=window._maybe_fill_waveforms
            self.assertIsNot(window.shutdown(),False)
            self.assertTrue(window._shutdown_complete)
            window.close();window.deleteLater()
            QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
            errors=[]
            with mock.patch.object(window,'_analysis_priority_pending',side_effect=AssertionError('Retired preparation reached services')), \
                    mock.patch('desktop.app.WaveformFillWorker') as worker, \
                    mock.patch('sys.excepthook',side_effect=lambda _kind,error,_trace:errors.append(error)):
                QTimer.singleShot(0,callback)
                self.app.processEvents()
            self.assertEqual(errors,[])
            worker.assert_not_called()

    def test_helper_preparation_and_paired_commit_preserve_first_frame_after_identity_changes(self):
        from desktop.app import MainWindow
        from desktop.settings_page import _GRAVE_ROLE
        from soundbox import graveyard_legacy,imports,libcache,shared_imports
        from soundbox.cache_process import CacheProcess
        from soundbox.state_repository import StateRepository
        from test_graveyard_legacy import evidence,encoded,UID,OPERATION
        plan,result,old=evidence()
        scope=dict(source='/source/master.db',kind='rekordbox-db',library_id='123')
        history=graveyard_legacy.adopt({'local':old},scope,[1,2],encoded(plan),encoded(result))
        base=Library({'2':Track('2','Unrelated','','file:///canonical/other.wav',
            source_native_id='2',source_uuid=OPERATION)},[],scope['source'],
            source_kind='rekordbox-db',source_library_id='123')
        settings={'rekordbox_db_path':scope['source'],DONE:history}
        settings[graveyard.PRESENTATION_KEY]=graveyard.prepare_presentation(
            base,base,settings,{'local','visible'},imported={})
        with tempfile.TemporaryDirectory() as folder:
            state=Path(folder).resolve()
            repository=StateRepository(state/'library.json');repository.load()
            repository.save(dict(hidden_tracks={'local':'2026-11-30','visible':'2026-11-30'},settings=settings,imported={}))
            libcache.dump(base,state/'libcache.json')
            binding=dict(source=scope['source'],library_id='123',local_id='local',native_id='1',
                native_uuid=UID,canonical='/canonical/song.wav',native_path='/native/song.wav')
            imported={'local':{'path':'/trash/song.wav'}}
            incoming=replace(base,tracks_by_id={**base.tracks_by_id,
                '3':Track('3','Later native','','file:///canonical/later.wav',source_native_id='3',
                    source_uuid='00000000-0000-4000-8000-000000000003')})
            observed=shared_imports.project(incoming,[binding],unavailable={})
            imports.inject(observed,imported,repair_missing=False)
            candidate={**settings,shared_imports.BINDINGS:[binding]}
            service=CacheProcess(state)
            try:
                service.start();payload=service.prepare(observed)
            finally:service.close()
            record=graveyard.prepare_cached_presentation(observed,payload,candidate,{'local','visible'},imported=imported)
            repository.commit_patch(repository.prepare_patch({
                ('settings',shared_imports.BINDINGS):[binding],
                ('settings',graveyard.PRESENTATION_KEY):record,
                ('imported','local'):imported['local']}),library_cache=payload)
            with mock.patch.object(MainWindow,'_refresh_devices'), \
                    mock.patch('soundbox.rekordbox_db.db_available',return_value=False), \
                    mock.patch('soundbox.rekordbox_db.load_live',side_effect=AssertionError('No real source read')):
                window=MainWindow(isolated_dir=state)
                try:
                    # No queued work may repair the constructor's first frame.
                    self.assertFalse(window.tag_controller.verified)
                    self.assertIn('3',window.lib.tracks_by_id)
                    self.assertIn('local',window.lib.source_binding_issues)
                    self.assertNotIn('local',window.lib.tracks_by_id)
                    self.assertEqual(window.graveyard_controller.ids(),{'visible'})
                    self.assertEqual(window._grave.topLevelItemCount(),1)
                    self.assertEqual(window._grave.topLevelItem(0).data(0,_GRAVE_ROLE),('del','visible',None))
                finally:
                    window.shutdown();window.close();window.deleteLater();self.app.processEvents()

    def test_native_scoped_saved_view_is_complete_before_first_frame_without_source_verification(self):
        from desktop.app import MainWindow
        from soundbox import graveyard_legacy,libcache
        from soundbox.rekordbox_removal_store import confirmation
        from soundbox.state_repository import StateRepository
        from desktop.settings_page import _GRAVE_ROLE
        from test_graveyard_legacy import evidence,encoded
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();state=root/'state';state.mkdir()
            source=root/'source/master.db';audio=root/'missing-song.wav'
            plan,result,old=evidence();plan['authority']['database']=str(source)
            plan['selections'][0].update(path=str(audio),native_path=str(audio))
            plan['targets'][0]['path']=str(audio);plan['audio'][0]['path']=str(audio)
            raw=encoded(plan);result.update(source=str(source),plan_sha256=hashlib.sha256(raw).hexdigest(),
                selection_sha256=confirmation(plan),trash={str(audio):str(root/'trash/song.wav')})
            old.update(path=str(audio),trash=result['trash'][str(audio)],plan_sha256=result['plan_sha256'])
            scope=dict(source=str(source),kind='rekordbox-db',library_id='123')
            history=graveyard_legacy.adopt({'local':old},scope,[1,2],raw,encoded(result))
            library=Library({'2':Track('2','Other','',(root/'missing-other.wav').as_uri(),
                source_native_id='2',source_uuid='00000000-0000-4000-8000-000000000002')},[],source,
                source_kind='rekordbox-db',source_library_id='123')
            settings=dict(rekordbox_db_path=str(source));settings[DONE]=history
            settings[graveyard.PRESENTATION_KEY]=graveyard.prepare_presentation(
                library,library,settings,{'local','visible'},imported={})
            repository=StateRepository(state/'library.json');repository.load()
            repository.save(dict(hidden_tracks={'local':'2026-11-30','visible':'2026-11-30'},settings=settings,imported={}))
            libcache.dump(library,state/'libcache.json')
            with mock.patch.object(MainWindow,'_refresh_devices'), \
                    mock.patch('soundbox.rekordbox_db.db_available',return_value=False), \
                    mock.patch('soundbox.rekordbox_db.load_live',side_effect=AssertionError('No real source read')):
                window=MainWindow(isolated_dir=state)
                try:
                    # Assert directly after construction: no events, fresh read,
                    # settings click or later callback can repair this frame.
                    self.assertFalse(window.tag_controller.verified)
                    self.assertEqual(window.lib.source_kind,'rekordbox-db')
                    self.assertEqual(window.graveyard_controller.ids(),{'visible'})
                    self.assertEqual(window._grave.topLevelItemCount(),1)
                    self.assertEqual(window._grave.topLevelItem(0).data(0,_GRAVE_ROLE),('del','visible',None))
                finally:
                    window.shutdown();window.close();window.deleteLater();self.app.processEvents()


class GraveyardUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        from desktop.app import MainWindow
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name).resolve()
        with mock.patch('soundbox.rekordbox_db.db_available',return_value=False),mock.patch.object(MainWindow,'_refresh_devices'):
            self.w=MainWindow(isolated_dir=self.root/'state')
        self.w._ensure_settings_page()
        self.addCleanup(self.close);w=self.w
        self.path=self.root/'chosen.wav';self.path.write_bytes(b'private synthetic audio')
        self.uuid='00000000-0000-4000-8000-000000000001'
        tracks={tid:Track(tid,tid,'Artist',self.path.as_uri(),source_native_id=str(index),
            source_uuid='00000000-0000-4000-8000-'+f'{index:012d}')
            for index,tid in enumerate(('chosen','untouched'),1)}
        w.lib=Library(tracks,[],self.root/'master.db',source_kind='rekordbox-db',source_library_id='123')
        w.hidden={'chosen','numeric'};w.hidden_dates={'chosen':'2026-11-01','numeric':'2026-11-01'}
        w.tag_controller.configure(w.lib,True);w._state_maintenance=False
        w.graveyard_controller.timer.stop();w.graveyard_controller.schedule=lambda *_:None
        self.entries={'chosen':dict(id='chosen',native_id='1',native=dict(uuid=self.uuid,active=True),path=str(self.path),canonical=str(self.path),
            display=dict(title='Recovered name',artist='Artist'),exists=True,size=self.path.stat().st_size,
            allocated=4096,epoch=analysis.identity(self.path.stat())),
            'numeric':dict(id='numeric',path='',error='No verified file path is available')}
        w.graveyard_controller.entries=deepcopy(self.entries);w._refresh_graveyard()
        self.confirm=mock.Mock(return_value=False);w.removal_controller.review=self.confirm
        self.plan=dict(authority=dict(database=str(w.lib.source),library_id=w.lib.source_library_id),
            selections=[dict(id='chosen',native_id='1',uuid=self.uuid,path=str(self.path),native_path=str(self.path),
                                      title='Recovered name',native_active=True,missing=False)],
            targets=[dict(id='1',uuid=self.uuid,path=str(self.path))],
            audio=[dict(path=str(self.path),size=self.path.stat().st_size,
                epoch=analysis.identity(self.path.stat()),sha256=hashlib.sha256(self.path.read_bytes()).hexdigest())],playlists=['2'])
        self.folder=self.root/'prepared';self.folder.mkdir();(self.folder/'plan.json').write_text(json.dumps(self.plan))
        self.sha=hashlib.sha256((self.folder/'plan.json').read_bytes()).hexdigest()
        self.prepared=dict(folder=str(self.folder),sha256=self.sha,plan=self.plan)
        self.store=mock.Mock();self.store.prepare.return_value=self.prepared
        self.store.apply.return_value=dict(outcome='committed',operation_id='test-operation',plan_sha256=self.sha,
            trash={str(self.path):'/private/fake-trash/chosen.wav'},library=deepcopy(w.lib))
        w.removal_controller.factory=lambda _lib:self.store
        w.removal_controller.collection_loader=lambda _source:deepcopy(w.lib)
        self.enterContext(mock.patch.object(w.tag_controller,'_recover_pending'))
        self.enterContext(mock.patch.object(w,'_device_operation_owned',return_value=False))
        self.enterContext(mock.patch.object(w,'_after_track_edit'))
        self.enterContext(mock.patch.object(w,'_flash_status'))
        w._grave.selectAll()

    def close(self):
        result=self.w.shutdown()
        self.assertIsNot(result,False,'Fixture shutdown refused: '+self.w.status_label.text())
        self.assertTrue(self.w._shutdown_complete,'Fixture workers did not finish before window deletion')
        self.w.close();self.w.deleteLater();self.app.processEvents()
    def wait(self,predicate):
        until=time.monotonic()+5
        while not predicate() and time.monotonic()<until:QTest.qWait(5)
        self.assertTrue(predicate())

    def disposal_receipts(self,tid,settings=None):
        settings=self.w.settings if settings is None else settings
        return [row for row in settings.get(DONE,{}).values() if isinstance(row,dict)
                and row.get('format')==graveyard.DISPOSAL_FORMAT and row.get('local_id')==tid]

    def test_storage_history_write_stays_off_gui_and_cannot_clear_active_delete_feedback(self):
        import threading
        from PySide6.QtCore import QTimer
        from desktop.graveyard import atomic_bytes
        w=self.w;controller=w.graveyard_controller
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        written=[];beats=[];gui=threading.get_ident()
        def hold(path,payload):
            written.append(threading.get_ident());entered.set()
            if not release.wait(4):raise RuntimeError('Generated archive writer was not released')
            atomic_bytes(path,payload)
        timer=QTimer();timer.setInterval(2);timer.timeout.connect(lambda:beats.append(time.perf_counter()))
        archive=graveyard.archive_path(w.tag_controller.data_root,w.lib.source,w.lib.source_library_id)
        with mock.patch('soundbox.graveyard.catalog',return_value=deepcopy(self.entries)), \
                mock.patch('desktop.graveyard.atomic_bytes',side_effect=hold):
            w.removal_controller._set_phase('Deleting tracks…')
            controller.scan();self.wait(entered.is_set);timer.start()
            try:
                self.wait(lambda:len(beats)>=5)
                self.assertGreater(beats[-1]-beats[0],.01)
                self.assertFalse(archive.exists())
                controller.status('Checking storage…');controller.selection_changed()
                self.assertEqual(w._grave_storage.text(),'Deleting tracks…')
                self.assertFalse(w._grave_delete.isEnabled())
            finally:timer.stop();release.set()
            self.wait(lambda:not controller.tasks.pending)
        self.assertTrue(written);self.assertTrue(all(owner!=gui for owner in written))
        self.assertEqual(json.loads(archive.read_bytes())['tracks']['chosen']['uuid'],self.uuid)

    def test_stale_storage_scan_never_publishes_history_into_new_generation(self):
        import threading
        w=self.w;controller=w.graveyard_controller
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        def catalog(*_args,**_kwargs):
            entered.set()
            if not release.wait(4):raise RuntimeError('Generated scan was not released')
            return deepcopy(self.entries)
        archive=graveyard.archive_path(w.tag_controller.data_root,w.lib.source,w.lib.source_library_id)
        with mock.patch('soundbox.graveyard.catalog',side_effect=catalog):
            controller.scan();self.wait(entered.is_set)
            controller.prepare_library();release.set()
            self.wait(lambda:not controller.tasks.pending)
        self.assertFalse(archive.exists())

    def test_storage_scan_cannot_overwrite_a_concurrently_retained_history_row(self):
        import threading
        from desktop.graveyard import _retain_archive
        w=self.w;controller=w.graveyard_controller;area=w._state_repository.area
        archive=graveyard.archive_path(w.tag_controller.data_root,w.lib.source,w.lib.source_library_id)
        relative=archive.relative_to(w.tag_controller.data_root)
        row=dict(id='1',uuid=self.uuid,path=str(self.path),source=str(w.lib.source),library_id='123',
            display={'title':'Original'},proof={})
        before=dict(format=graveyard.RECOVERED_FORMAT,source=str(w.lib.source),library_id='123',tracks={'chosen':row})
        _retain_archive(area,relative,before)
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        def catalog(*_args,**_kwargs):
            entered.set()
            if not release.wait(4):raise RuntimeError('Generated scan hold expired')
            return deepcopy(self.entries)
        later={**before,'tracks':{**before['tracks'],'concurrent':{**row,'id':'9','uuid':'new-uuid',
            'path':str(self.root/'new-history.wav'),'display':{'title':'Concurrent native removal'}}}}
        errors=[]
        def publish():
            try:_retain_archive(area,relative,later)
            except Exception as error:errors.append(error)
        with mock.patch('soundbox.graveyard.catalog',side_effect=catalog):
            controller.scan();self.wait(entered.is_set)
            writer=threading.Thread(target=publish);writer.start();writer.join(2)
            self.assertFalse(writer.is_alive());self.assertEqual(errors,[])
            expected=archive.read_bytes();release.set()
            self.wait(lambda:not controller.tasks.pending)
        self.assertEqual(archive.read_bytes(),expected)
        self.assertEqual(json.loads(expected),later)
        self.assertIn('newer identities were kept',controller._notice)

    def test_selected_legacy_cue_and_grid_queues_are_scoped_without_waiting_for_other_tracks(self):
        from desktop.cue_session import CueIntent
        from desktop.grid_controller import _Group
        w=self.w;c=w.removal_controller;tags=w.tag_controller;grid=w.grid_controller
        original=(tags._cue_queue,grid._queue,grid._identity)
        self.addCleanup(lambda:setattr(tags,'_cue_queue',original[0]))
        self.addCleanup(lambda:setattr(grid,'_queue',original[1]))
        self.addCleanup(lambda:setattr(grid,'_identity',original[2]))
        tags._cue_queue=[CueIntent('chosen',self.uuid,str(self.path),'hot',0,'add',20,'earlier')]
        self.assertEqual(c._selected_prior_work({'chosen'}),(True,''))
        self.assertEqual(c._selected_prior_work({'untouched'}),(False,''))
        tags._cue_queue=[];grid._identity=(str(w.lib.source),w.lib.source_library_id)
        grid._queue=[_Group('chosen',self.uuid,str(self.path),'shift',value=1)]
        self.assertEqual(c._selected_prior_work({'chosen'}),(True,''))
        self.assertEqual(c._selected_prior_work({'untouched'}),(False,''))
        grid._identity=(str(self.root/'foreign/master.db'),'foreign')
        self.assertEqual(c._selected_prior_work({'chosen'}),(False,''))

    def known_disposal_sources(self):
        from soundbox import source_truth
        w=self.w
        w.hidden=set();w.hidden_dates={};w.titles={};w.overrides={};w.aliases={}
        w.custom={};w.removals={};w.playlist_additions={}
        w.settings.pop(source_truth.CURATION,None)
        libraries=[]
        for name,uid,library_id in (('A','00000000-0000-4000-8000-000000000001','123'),
                                    ('B','00000000-0000-4000-8000-000000000002','456')):
            path=self.root/(name+'.wav');path.write_bytes(('generated '+name).encode())
            track=Track('1',name,'Artist',path.as_uri(),source_native_id='1',source_uuid=uid)
            libraries.append(Library({'1':track},[],self.root/name/'master.db',
                source_kind='rekordbox-db',source_library_id=library_id))
        first,second=libraries
        self.switch_disposal_source(first,bootstrap=True)
        self.switch_disposal_source(second)  # both sources become known before either owns ID1 curation
        w.hidden={'1'};w.hidden_dates={'1':'B hidden'}
        self.assertTrue(w._accept_source_curation(second,force_save=True))
        self.switch_disposal_source(first)
        w.hidden={'1'};w.hidden_dates={'1':'A hidden'}
        self.assertTrue(w._accept_source_curation(first,force_save=True))
        return first,second

    def switch_disposal_source(self,library,*,bootstrap=False):
        self.assertTrue(self.w._accept_source_curation(library,bootstrap=bootstrap,force_save=True))
        self.w.lib=library;self.w.tag_controller.configure(library,True)
        self.w.graveyard_controller.prepare_library();self.w._refresh_graveyard()

    def acknowledge_source_disposal(self,library):
        from soundbox.rekordbox_removal_store import confirmation
        track=library.tracks_by_id['1'];folder=self.root/('prepared-'+library.source_library_id);folder.mkdir()
        selected=dict(id='1',native_id='1',uuid=track.source_uuid,path=str(track.path),
            native_path=str(track.native_path),title=track.name,native_active=True)
        plan=dict(selections=[selected],targets=[dict(id='1',uuid=track.source_uuid,path=str(track.native_path))],
            audio=[dict(path=str(track.path),size=track.path.stat().st_size,sha256=hashlib.sha256(track.path.read_bytes()).hexdigest())],
            playlists=[])
        raw=json.dumps(plan).encode();(folder/'plan.json').write_bytes(raw);sha=hashlib.sha256(raw).hexdigest()
        job=dict(folder=str(folder),sha256=sha,selection_sha256=confirmation(plan),source=str(library.source),
                 library_id=library.source_library_id,ids=['1'],error='')
        result=dict(outcome='committed',operation_id='generated-'+library.source_library_id,
            plan_sha256=sha,trash={str(track.path):'/generated/trash/'+track.path.name},library=deepcopy(library))
        self.w.settings[KEY]=job;self.assertTrue(self.w._save_state())
        self.w.removal_controller.acknowledge(job,result)
        self.w._refresh_graveyard()

    def test_disposal_in_one_known_library_does_not_hide_another_librarys_reused_id(self):
        first,second=self.known_disposal_sources();self.acknowledge_source_disposal(first)
        self.assertEqual(self.w.graveyard_controller.ids(),set())
        self.switch_disposal_source(second)
        self.assertEqual(self.w.hidden,{'1'})
        self.assertEqual(self.w.graveyard_controller.ids(),{'1'})
        self.assertEqual(self.w._grave.topLevelItemCount(),1)
        item=self.w._grave.topLevelItem(0);item.setSelected(True)
        self.assertTrue(item.isSelected());self.assertEqual(item.text(0),'B')
        self.switch_disposal_source(first)
        self.assertEqual(self.w.graveyard_controller.ids(),set())

    def test_two_sources_retain_independent_receipts_and_legacy_path_never_acquires_a_source(self):
        first,second=self.known_disposal_sources();legacy=dict(path=str(second.tracks_by_id['1'].path),operation_id='legacy')
        self.w.settings[DONE]={'1':deepcopy(legacy)};self.assertTrue(self.w._save_state())
        self.acknowledge_source_disposal(first);self.switch_disposal_source(second)
        self.assertEqual(self.w.graveyard_controller.ids(),{'1'})
        self.assertEqual(self.w._grave.topLevelItemCount(),1)
        self.acknowledge_source_disposal(second)
        receipts=self.disposal_receipts('1')
        self.assertEqual({(row['source'],row['library_id']) for row in receipts},
            {(str(first.source),'123'),(str(second.source),'456')})
        self.assertEqual(len(receipts),2);self.assertEqual(self.w.settings[DONE]['1'],legacy)
        self.assertEqual(read_state(self.w._data_file)['settings'][DONE],self.w.settings[DONE])
        self.switch_disposal_source(first);self.assertEqual(self.w.graveyard_controller.ids(),set())
        self.switch_disposal_source(second);self.assertEqual(self.w.graveyard_controller.ids(),set())

    def fixture_ack(self,plan):
        from soundbox.rekordbox_removal_store import confirmation
        raw=json.dumps(plan).encode();(self.folder/'plan.json').write_bytes(raw);sha=hashlib.sha256(raw).hexdigest()
        job=dict(folder=str(self.folder),sha256=sha,selection_sha256=confirmation(plan),source=str(self.w.lib.source),
                 library_id='123',ids=['chosen'],error='')
        self.w.settings[KEY]=job;self.assertTrue(self.w._save_state())
        result={**self.store.apply.return_value,'plan_sha256':sha}
        self.w.removal_controller.acknowledge(job,result)
        return job

    def test_older_active_plan_retains_scoped_receipt_using_its_captured_target_raw_path(self):
        plan=deepcopy(self.plan);plan['selections'][0].pop('native_path')
        self.fixture_ack(plan)
        self.assertNotIn(KEY,self.w.settings);rows=self.disposal_receipts('chosen')
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['uuid'],rows[0]['native_path']),(self.uuid,str(self.path)))
        self.assertNotIn('chosen',self.w.graveyard_controller.ids())

    def test_unproved_older_historical_alias_does_not_retire_its_pending_ack(self):
        plan=deepcopy(self.plan);plan['selections'][0].pop('native_path')
        plan['selections'][0]['native_active']=False;plan['targets']=[]
        job=self.fixture_ack(plan);pending=self.w.settings[KEY]
        self.assertEqual({**pending,'error':''},job);self.assertIn('reconciliation',pending['error'])
        self.assertNotIn(DONE,self.w.settings)
        self.assertEqual(read_state(self.w._data_file)['settings'][KEY],pending)
        self.assertTrue((self.folder/'plan.json').is_file())

    def test_refused_absence_receipt_save_restores_exact_prior_history_and_review_owners(self):
        w=self.w;job=dict(id='generated-review',source=str(w.lib.source),library_id='123',ids=['numeric'],error='')
        entry=dict(id='numeric',native_id='42',proof=dict(kind='native-absent-snapshot',database_sha256='a'*64))
        history={'legacy':{'path':str(self.path)}};reviews=[job]
        w.settings[DONE]=history;w.settings[REVIEW]=reviews;self.confirm.return_value=True
        self.assertTrue(w._save_state());before=w._data_file.read_bytes()
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=OSError('generated scoped history refusal')):
            w.removal_controller._dismiss_unresolved(job,w.lib,dict(dismiss=[entry],skipped=['numeric'],library=deepcopy(w.lib)))
        self.assertIs(w.settings[DONE],history);self.assertIs(w.settings[REVIEW],reviews)
        self.assertEqual(w._data_file.read_bytes(),before);self.assertIn('numeric',w.graveyard_controller.ids())

    def test_delete_menu_is_selection_scoped_and_cancel_never_saves_or_applies_disposal(self):
        w=self.w;menu=mock.Mock();actions=[];menu.addAction.side_effect=lambda title,*_:actions.append(title)
        with mock.patch('desktop.settings_page.QMenu',return_value=menu):w._grave_menu(QPoint())
        self.assertIn('Delete from Collection and disk…',actions)
        w.removal_controller.request();self.wait(lambda:self.confirm.called)
        self.assertEqual(self.confirm.call_args.args[1],['numeric']);self.store.apply.assert_not_called();self.assertNotIn(KEY,w.settings)
        self.assertTrue(self.path.exists());self.assertEqual(w.hidden,{'chosen','numeric'})

    def test_existing_confirmation_opens_before_any_storage_or_source_preparation(self):
        w=self.w;before=w._data_file.read_bytes() if w._data_file.exists() else None
        def confirmation(result,skipped):
            self.assertIn('selection_approval',result)
            self.assertEqual(skipped,['numeric'])
            self.store.prepare.assert_not_called();self.store.apply.assert_not_called()
            self.assertFalse(w.removal_controller.admission_pending)
            return False
        self.confirm.side_effect=confirmation
        with mock.patch.object(Path,'stat',side_effect=AssertionError('No gesture-time stat')), \
                mock.patch.object(Path,'resolve',side_effect=AssertionError('No gesture-time resolution')), \
                mock.patch.object(w,'_save_state',side_effect=AssertionError('No save before confirmation')):
            w.removal_controller.request()
        self.confirm.assert_called_once()
        self.assertFalse(w.removal_controller.admission_pending)
        self.assertEqual(w._data_file.read_bytes() if w._data_file.exists() else None,before)

    def test_held_admission_and_final_ack_deliver_real_queued_input_without_sync_save(self):
        import threading
        from PySide6.QtCore import QCoreApplication,QEvent
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QLineEdit
        w=self.w;c=w.removal_controller;self.confirm.return_value=True
        admission_entered=threading.Event();admission_release=threading.Event()
        ack_entered=threading.Event();ack_release=threading.Event()
        self.addCleanup(admission_release.set);self.addCleanup(ack_release.set)
        real_commit=w._state_repository.commit_patch
        def commit(patch,*args,**kwargs):
            replacements,removals=patch.edits()
            if ('settings',KEY) in removals:
                ack_entered.set()
                if not ack_release.wait(4):raise RuntimeError('Generated ACK hold expired')
            elif ('settings',REVIEW) in replacements and not admission_entered.is_set():
                admission_entered.set()
                if not admission_release.wait(4):raise RuntimeError('Generated admission hold expired')
            return real_commit(patch,*args,**kwargs)
        editor=QLineEdit(w);editor.show()
        def input_letter(key,text):
            # Posted keyboard input is excluded by a nested
            # ExcludeUserInputEvents loop; a timer calling sendEvent is not.
            QCoreApplication.postEvent(editor,QKeyEvent(QEvent.KeyPress,key,Qt.NoModifier,text))
            QCoreApplication.postEvent(editor,QKeyEvent(QEvent.KeyRelease,key,Qt.NoModifier,text))
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=commit), \
                mock.patch.object(w,'_save_state',side_effect=AssertionError('Approved deletion cannot join a synchronous full save')):
            c.request()
            self.assertTrue(c.admission_pending)
            self.assertEqual(c.pending_delete_ids,{'chosen','numeric'})
            self.wait(admission_entered.is_set)
            self.assertFalse(self.store.prepare.called)
            input_letter(Qt.Key_X,'x');self.wait(lambda:editor.text()=='x')
            self.assertEqual(c.footer_status_text,'Deleting tracks…')
            admission_release.set();self.wait(ack_entered.is_set)
            self.assertEqual(self.store.apply.call_count,1)
            self.assertIn(KEY,read_state(w._data_file)['settings'])
            self.assertIn('chosen',c.pending_delete_ids)
            input_letter(Qt.Key_Y,'y');self.wait(lambda:editor.text()=='xy')
            ack_release.set();self.wait(lambda:bool(self.disposal_receipts('chosen')))
        self.assertEqual(editor.text(),'xy')
        self.assertEqual(self.store.apply.call_count,1)
        self.assertNotIn(KEY,read_state(w._data_file)['settings'])
        self.assertEqual(c.pending_delete_ids,set())
        self.assertIn('numeric',c.pending_delete_errors)

    def test_discard_failed_or_uncertain_ram_approval_preserves_unrelated_durable_review(self):
        w=self.w;c=w.removal_controller;self.confirm.return_value=True
        other=dict(id=str(uuid4()),source=str(self.root/'another/master.db'),
            library_id='foreign',ids=['foreign-song'],error='Unrelated prior failure')
        w.settings[REVIEW]=[other];self.assertTrue(w._save_state())
        commit=w._state_repository.commit_patch
        for uncertain in (False,True):
            with self.subTest(durable_before_error=uncertain):
                w._grave.selectAll();attempts=[]
                def refuse(patch,*args,**kwargs):
                    attempts.append(patch)
                    if uncertain:commit(patch,*args,**kwargs)
                    raise OSError('Generated approval publication refusal')
                with mock.patch.object(w._state_repository,'commit_patch',side_effect=refuse):
                    c.request();self.wait(lambda:bool(c.admission.error))
                self.assertTrue(c.admission.pending);self.assertEqual(len(attempts),1)
                self.assertEqual(c.pending_delete_ids,set())
                self.assertEqual(set(c.pending_delete_errors),{'chosen','numeric'})
                self.store.prepare.assert_not_called();self.store.apply.assert_not_called()
                canonical=read_state(w._data_file)['settings'][REVIEW]
                self.assertEqual(canonical[0],other)
                self.assertEqual(len(canonical),2 if uncertain else 1)
                self.assertTrue(c.discard_admission())
                self.wait(lambda:not c.admission_pending)
                self.assertEqual(w.settings[REVIEW],[other])
                self.assertEqual(read_state(w._data_file)['settings'][REVIEW],[other])
                self.assertTrue(self.path.exists());self.assertNotIn(KEY,w.settings)

    def grave_menu(self,during,*,identity='chosen',action='Load Track'):
        from desktop.settings_page import _GRAVE_ROLE
        w=self.w;errors=[]
        item=next(w._grave.topLevelItem(index) for index in range(w._grave.topLevelItemCount())
            if w._grave.topLevelItem(index).data(0,_GRAVE_ROLE)[1]==identity)
        position=w._grave.visualItemRect(item).center()
        self.assertIs(w._grave.itemAt(position),item)
        def execute(menu,_position):
            try:
                during(item)
                next(entry for entry in menu.actions() if entry.text()==action).trigger()
            finally:menu.deleteLater()
        with mock.patch('desktop.settings_page.exec_transient_menu',side_effect=execute),mock.patch('sys.excepthook',side_effect=lambda _kind,error,_trace:errors.append(error)):
            w._grave_menu(position)
        if errors:raise errors[0]

    def test_load_menu_survives_playlist_rename_row_rebuild_and_keeps_clicked_track(self):
        from shiboken6 import isValid
        from soundbox.library import Playlist
        w=self.w;track=w.lib.tracks_by_id['chosen']
        w.lib.playlists=[Playlist('Before',[],['chosen'],pid='removed')]
        w.removals={'removed':{'chosen':'2026-11-01'}};w._refresh_graveyard()
        def rename(item):
            w.lib.playlists[0].name='After';w._refresh_graveyard()
            self.assertFalse(isValid(item))
        with mock.patch.object(w,'_open_track') as load:self.grave_menu(rename)
        load.assert_called_once_with(track,autoplay=None,capture_autoplay=False,audition=True)

    def test_load_menu_keeps_clicked_track_when_graveyard_selection_moves(self):
        from desktop.settings_page import _GRAVE_ROLE
        w=self.w;track=w.lib.tracks_by_id['chosen']
        def select_other(_item):
            w._grave.clearSelection()
            other=next(w._grave.topLevelItem(index) for index in range(w._grave.topLevelItemCount())
                if w._grave.topLevelItem(index).data(0,_GRAVE_ROLE)[1]=='numeric')
            w._grave.setCurrentItem(other);other.setSelected(True)
        with mock.patch.object(w,'_open_track') as load:self.grave_menu(select_other)
        load.assert_called_once_with(track,autoplay=None,capture_autoplay=False,audition=True)

    def test_load_menu_refuses_replaced_source_song_paths_and_removed_track(self):
        w=self.w;library=w.lib;track=library.tracks_by_id['chosen']
        changes=[('source',lambda:setattr(w,'lib',replace(library,source=self.root/'other.db'))),
            ('library-id',lambda:setattr(w,'lib',replace(library,source_library_id='456'))),
            ('native-id',lambda:library.tracks_by_id.update(chosen=replace(track,source_native_id='99'))),
            ('uuid',lambda:library.tracks_by_id.update(chosen=replace(track,source_uuid='replacement-uuid'))),
            ('audio',lambda:library.tracks_by_id.update(chosen=replace(track,location_uri=(self.root/'replacement.wav').as_uri()))),
            ('raw-native-path',lambda:library.tracks_by_id.update(chosen=replace(track,source_native_path=str(self.root/'alias.wav')))),
            ('removed',lambda:library.tracks_by_id.pop('chosen'))]
        for label,change in changes:
            with self.subTest(label=label):
                w.lib=library;library.tracks_by_id['chosen']=track;w._refresh_graveyard()
                with mock.patch.object(w,'_open_track') as load:
                    self.grave_menu(lambda _item:change())
                load.assert_not_called()
                self.assertIn('changed',w._flash_status.call_args.args[0])
        w.lib=library;library.tracks_by_id['chosen']=track

    def test_direct_graveyard_load_preserves_audition_arguments(self):
        from desktop.settings_page import _GRAVE_ROLE
        w=self.w
        item=next(w._grave.topLevelItem(index) for index in range(w._grave.topLevelItemCount())
            if w._grave.topLevelItem(index).data(0,_GRAVE_ROLE)[1]=='chosen')
        with mock.patch.object(w,'_open_track') as load:w._grave_load(item)
        load.assert_called_once_with(w.lib.tracks_by_id['chosen'],autoplay=None,capture_autoplay=False,audition=True)

    def queued_grave_source(self):
        w=self.w
        for name in ('_refresh_devices','_cache_library','_resume_analysis_jobs','_arm_waveform_rechecks',
                     '_schedule_stock_artwork','_maybe_fill_waveforms'):
            self.enterContext(mock.patch.object(w,name))
        for controller,method in ((w.tag_definition_controller,'schedule'),(w.metadata_controller,'schedule'),
                (w.shared_import_controller,'schedule'),(w.native_analysis_controller,'discover'),
                (w.media_controller,'discover'),(w.unification_controller,'schedule'),
                (w.removal_controller,'schedule'),(w.removal_controller,'pump')):
            self.enterContext(mock.patch.object(controller,method))
        first,second=self.known_disposal_sources();w._refresh_graveyard();w._grave.selectAll()
        readers=[]
        class Reader(QObject):
            finished=Signal()
            def __init__(self,_path):
                super().__init__();self.result=second;self.error='';self.metadata_changed_ids=();readers.append(self)
            def start(self):pass
        self.enterContext(mock.patch('desktop.app.RefreshWorker',Reader))
        w._start_rekordbox_refresh(second.source,selection=True)
        self.assertIs(w.lib,first);self.assertEqual(len(readers),1)
        self.assertIs(w._refresh_worker,readers[0])
        def publish(_item):
            from soundbox import source_truth
            readers[0].finished.emit()
            self.assertIsNone(w._refresh_worker)
            self.assertEqual((w.lib.source,w.lib.source_library_id),(second.source,second.source_library_id))
            self.assertTrue(w._rekordbox_source_verified)
            self.assertEqual(w.hidden,{'1'});self.assertEqual(w.hidden_dates,{'1':'B hidden'})
            state=read_state(w._data_file)
            self.assertEqual(set(state['hidden_tracks']),{'1'})
            self.assertEqual(state['settings'][source_truth.CURATION]['active']['scope']['source'],str(second.source))
            self.assertEqual(len(w._grave.selectedItems()),1)
        return publish,second

    def test_retained_restore_menu_cannot_unhide_newly_published_known_source(self):
        w=self.w;publish,second=self.queued_grave_source()
        self.grave_menu(publish,identity='1',action='Restore')
        self.assertEqual(w.lib.source,second.source)
        self.assertEqual(w.hidden,{'1'});self.assertEqual(w.hidden_dates,{'1':'B hidden'})
        self.assertEqual(set(read_state(w._data_file)['hidden_tracks']),{'1'})

    def test_retained_delete_menu_cannot_queue_newly_published_known_source(self):
        w=self.w;publish,second=self.queued_grave_source()
        self.grave_menu(publish,identity='1',action='Delete from Collection and disk…')
        self.assertEqual(w.lib.source,second.source);self.assertEqual(w.hidden,{'1'})
        self.assertFalse(w.settings.get(REVIEW));self.assertNotIn(KEY,w.settings)
        self.assertFalse(read_state(w._data_file)['settings'].get(REVIEW))
        self.store.prepare.assert_not_called();self.store.apply.assert_not_called()

    def select_grave(self,identity):
        from desktop.settings_page import _GRAVE_ROLE
        self.w._grave.clearSelection()
        item=next(self.w._grave.topLevelItem(index) for index in range(self.w._grave.topLevelItemCount())
            if self.w._grave.topLevelItem(index).data(0,_GRAVE_ROLE)[1]==identity)
        self.w._grave.setCurrentItem(item);item.setSelected(True)

    def rebuild_grave_and_select_numeric(self,_item):
        w=self.w;w.lib.tracks_by_id['chosen'].name='Fresh same-source title'
        w.settings['generated_unrelated_preference']='saved during menu'
        self.assertTrue(w._save_state());w._refresh_graveyard();self.select_grave('numeric')

    def test_retained_restore_menu_uses_latest_same_source_selection_after_rebuild_and_save(self):
        w=self.w;self.select_grave('chosen')
        with mock.patch.object(w,'_maybe_fill_waveforms'):
            self.grave_menu(self.rebuild_grave_and_select_numeric,action='Restore')
        self.assertEqual(w.hidden,{'chosen'});state=read_state(w._data_file)
        self.assertEqual(set(state['hidden_tracks']),{'chosen'})
        self.assertEqual(state['settings']['generated_unrelated_preference'],'saved during menu')

    def test_retained_delete_menu_uses_latest_same_source_selection_after_rebuild_and_save(self):
        w=self.w;self.select_grave('chosen');self.confirm.return_value=True
        with mock.patch.object(w.removal_controller,'pump'),mock.patch.object(w.removal_controller,'schedule'):
            self.grave_menu(self.rebuild_grave_and_select_numeric,action='Delete from Collection and disk…')
            self.assertEqual(w.removal_controller.admission.staged[0]['ids'],['numeric'])
            self.wait(lambda:bool(w.settings.get(REVIEW)))
        self.assertEqual(w.hidden,{'chosen','numeric'})
        job=w.settings[REVIEW][0];self.assertEqual(job['ids'],['numeric'])
        self.assertEqual((job['source'],job['library_id']),(str(w.lib.source),w.lib.source_library_id))
        self.assertEqual(read_state(w._data_file)['settings'][REVIEW],[job])
        self.store.prepare.assert_not_called();self.store.apply.assert_not_called()

    def test_retained_restore_menu_refuses_source_round_trip_with_original_library_object(self):
        w=self.w;publish,second=self.queued_grave_source();first=w.lib
        def round_trip(item):
            publish(item)
            self.assertTrue(w._on_refresh_done(first,selection_path=str(first.source)))
            self.assertEqual(w.lib.source,first.source);self.assertEqual(w.hidden_dates,{'1':'A hidden'})
        self.grave_menu(round_trip,identity='1',action='Restore')
        self.assertEqual(w.hidden,{'1'});self.assertEqual(w.hidden_dates,{'1':'A hidden'})
        self.assertEqual(set(read_state(w._data_file)['hidden_tracks']),{'1'})
        self.assertNotEqual(first.source,second.source)

    def test_retained_graveyard_actions_refuse_repository_restore_publication_and_lifecycle_changes(self):
        from soundbox.state_repository import StateRepository
        w=self.w;repository=w._state_repository
        self.assertTrue(w._save_state());before=w._data_file.read_bytes()
        for action in ('Restore','Delete from Collection and disk…','Load Track'):
            for changed in ('repository','repository-generation','restore-generation','source-publication','maintenance','shutdown'):
                with self.subTest(action=action,changed=changed):
                    self.select_grave('chosen')
                    generation=repository.generation;area_generation=repository.area.generation
                    def change(_item):
                        if changed=='repository':w._state_repository=StateRepository(self.root/'other-state'/'library.json')
                        elif changed=='repository-generation':repository.generation+=1
                        elif changed=='restore-generation':repository.area.generation+=1
                        elif changed=='source-publication':w.graveyard_controller.prepare_library()
                        elif changed=='maintenance':w._state_maintenance=True
                        else:w._shutting_down=True
                    try:
                        with mock.patch.object(w,'_save_state',wraps=w._save_state) as save, \
                                mock.patch.object(w,'_open_track') as load:
                            self.grave_menu(change,action=action)
                        save.assert_not_called();load.assert_not_called()
                        self.assertEqual(w.hidden,{'chosen','numeric'})
                        self.assertFalse(w.settings.get(REVIEW));self.assertNotIn(KEY,w.settings)
                        self.assertEqual(w._data_file.read_bytes(),before)
                        self.assertIn('reopen',w._flash_status.call_args.args[0])
                    finally:
                        w._state_repository=repository;repository.generation=generation
                        repository.area.generation=area_generation
                        w._state_maintenance=False;w._shutting_down=False

    def test_confirmation_persists_before_apply_then_only_committed_receipt_removes_presentation(self):
        w=self.w;self.confirm.return_value=True;w.titles['chosen']='Curated'
        record=dict(engine=analysis.ENGINE,path=str(self.path),epoch=analysis.identity(self.path.stat()),size=self.path.stat().st_size,
            sha256='a'*64,duration=4,bpm=120,key='8A',beats=[[1,0,120],[2,500,120],[3,1000,120]],first_cue=None)
        saved={analysis.result_key(self.path):record};w.settings['analysis_results']=deepcopy(saved)
        def check(*_):
            state=read_state(w._data_file);self.assertEqual(state['settings'][KEY]['sha256'],self.sha)
            return self.store.apply.return_value
        self.store.apply.side_effect=check;w.removal_controller.request()
        self.wait(lambda:self.disposal_receipts('chosen'))
        self.assertNotIn(KEY,w.settings);self.assertEqual(w.settings['analysis_results'],saved)
        self.assertEqual(w.titles['chosen'],'Curated');self.assertEqual(w.graveyard_controller.ids(),{'numeric'})
        self.assertTrue(self.path.exists());w._after_track_edit.assert_called_once()
        self.assertEqual(w._after_track_edit.call_args.kwargs,dict(persist=False,refresh_devices=False))
        self.assertEqual(self.disposal_receipts('chosen',read_state(w._data_file)['settings']),self.disposal_receipts('chosen'))

    def test_failed_review_admission_never_prepares_and_prior_selected_prep_drains_after_confirmation(self):
        w=self.w;c=w.removal_controller;self.confirm.return_value=True
        w.settings['analysis_jobs']=[dict(track_id='untouched')]
        self.assertEqual(w.removal_controller.reason(['chosen']),'')
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=OSError('Generated review refusal')):
            c.request();self.wait(lambda:bool(c.admission.error))
        self.confirm.assert_called_once();self.store.prepare.assert_not_called()
        self.store.apply.assert_not_called();self.assertNotIn(KEY,w.settings)
        self.assertTrue(c.discard_admission());self.wait(lambda:not c.admission_pending)
        w.settings['pending_prep_edits']=[dict(track_id='chosen',source=str(w.lib.source),library_id='123',error='')]
        self.assertEqual(w.removal_controller.reason(['chosen']),'')
        w._grave.selectAll()
        c.request();self.wait(lambda:bool(w.settings.get(REVIEW)))
        self.store.prepare.assert_not_called()
        self.assertEqual(self.confirm.call_count,2)
        w.settings['pending_prep_edits']=[]
        w.prep_controller.pump()  # Notify the actual owner of this controlled queue retirement.
        c.pump();self.wait(lambda:self.store.prepare.called)
        self.wait(lambda:bool(self.disposal_receipts('chosen')) and not c.admission_pending)

    def test_delete_confirms_immediately_during_conversion_then_saves_and_deletes_without_another_click(self):
        import threading
        w=self.w;self.confirm.return_value=True
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        def converting():entered.set();release.wait(4)
        self.assertTrue(w.tag_controller.run_media_job(converting,lambda _job:None));self.wait(entered.is_set)
        w.removal_controller.request();self.assertEqual(w.removal_controller.reason(['chosen']),'')
        self.assertTrue(w.tag_controller.foreground_waiting);self.store.prepare.assert_not_called()
        self.confirm.assert_called_once()
        self.assertEqual(set(w.removal_controller.admission.staged[0]['ids']),{'chosen','numeric'})
        w._grave.clearSelection();release.set();self.wait(lambda:bool(self.disposal_receipts('chosen')))
        self.assertFalse(w.settings.get(REVIEW));self.store.apply.assert_called_once()
        self.assertFalse(w.tag_controller.foreground_waiting)

    def test_unrelated_active_analysis_does_not_block_confirmation_and_cancel_preserves_failed_retry(self):
        from types import SimpleNamespace
        from uuid import uuid4
        w=self.w;worker=SimpleNamespace(tracks=[w.lib.tracks_by_id['untouched']],cancel=mock.Mock())
        w._analysis_worker=worker
        # A failed old confirmation must not hijack a different current selection.
        w.settings[KEY]=dict(ids=['old-selection'],error='previous Trash failure')
        w.settings[REVIEW]=[dict(id=str(uuid4()),source=str(w.lib.source),library_id='123',ids=['old-selection'],error='old prepare failure')]
        previous=deepcopy(w.settings[KEY])
        w.removal_controller.request();self.confirm.assert_called_once()
        self.store.prepare.assert_not_called();self.assertEqual(w.settings[KEY],previous)
        self.store.completed.assert_not_called();worker.cancel.assert_not_called()
        w._analysis_worker=None

    def test_context_delete_for_new_selection_never_retries_an_older_valid_failed_key(self):
        from soundbox.rekordbox_removal_store import confirmation
        w=self.w;c=w.removal_controller
        original=dict(folder=str(self.folder),sha256=self.sha,selection_sha256=confirmation(self.plan),
            source=str(w.lib.source),library_id=w.lib.source_library_id,ids=['chosen'],error='Prior native failure')
        w.settings[KEY]=deepcopy(original);self.assertTrue(w._save_state())
        before=w._data_file.read_bytes();self.select_grave('numeric')
        with mock.patch.object(c,'pump') as pump:
            self.grave_menu(lambda _item:None,identity='numeric',action='Delete from Collection and disk…')
            pump.assert_not_called();self.confirm.assert_not_called()
            self.assertEqual(w.settings[KEY],original)
            self.assertEqual(w._data_file.read_bytes(),before)
            self.assertIn('Retry Delete',w._flash_status.call_args.args[0])
            c.button_clicked();pump.assert_called_once_with(retry=True)
        self.store.prepare.assert_not_called();self.store.apply.assert_not_called()

    def test_context_delete_cannot_retarget_failed_ram_approval_but_existing_retry_button_is_explicit(self):
        w=self.w;c=w.removal_controller;self.confirm.return_value=True;self.select_grave('chosen')
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=OSError('Generated unsaved approval')):
            c.request();self.wait(lambda:bool(c.admission.error))
        original=deepcopy(c.admission.staged);self.select_grave('numeric')
        with mock.patch.object(c,'retry_admission') as retry:
            self.grave_menu(lambda _item:None,identity='numeric',action='Delete from Collection and disk…')
            retry.assert_not_called();self.assertEqual(c.admission.staged,original)
            self.assertEqual(self.confirm.call_count,1)
            c.button_clicked();retry.assert_called_once_with()
        self.assertTrue(c.discard_admission());self.wait(lambda:not c.admission_pending)
        self.store.prepare.assert_not_called();self.store.apply.assert_not_called()

    def test_unmarked_legacy_queued_review_still_resolves_metadata_before_its_confirmation(self):
        w=self.w;w.graveyard_controller.entries={}
        job=dict(id=str(uuid4()),source=str(w.lib.source),library_id='123',ids=['chosen','numeric'],error='')
        w.settings[REVIEW]=[job];self.assertTrue(w._save_state())
        with mock.patch('soundbox.graveyard.catalog',return_value=deepcopy(self.entries)) as catalog:
            w.removal_controller.pump();self.wait(lambda:self.confirm.called)
        catalog.assert_called_once();self.store.apply.assert_not_called()

    def test_confirmed_delete_cancels_only_selected_analysis_and_keeps_other_jobs_and_saved_data(self):
        from types import SimpleNamespace
        w=self.w;self.confirm.return_value=True;cancel=mock.Mock(side_effect=lambda:setattr(w,'_analysis_worker',None))
        w._analysis_worker=SimpleNamespace(tracks=[w.lib.tracks_by_id['chosen']],cancel=cancel)
        self.addCleanup(lambda:setattr(w,'_analysis_worker',None))
        # This caller test controls its detector double directly; complete
        # durable queue/restart custody is exercised in source_jobs/removal tests.
        current=[dict(source=str(w.lib.source),library_id=w.lib.source_library_id,track_id=tid)
                 for tid in ('chosen','untouched')]
        foreign={**deepcopy(current[0]),'id':str(uuid4()),'source':str(self.root/'foreign/master.db'),'library_id':'foreign'}
        w.settings['analysis_jobs']=[*current,foreign]
        w._analysis_queue=[(w.lib,w.lib.tracks_by_id[tid],{},tid) for tid in ('chosen','untouched')]
        w._analysis_queue.append((replace(w.lib,source_library_id='foreign'),w.lib.tracks_by_id['chosen'],{},'foreign'))
        w.removal_controller.request();self.wait(lambda:self.disposal_receipts('chosen'))
        cancel.assert_called_once();self.assertEqual(w.settings['analysis_jobs'],[current[1],foreign])
        self.assertEqual([item[1].track_id for item in w._analysis_queue],['untouched','chosen'])

    def test_stats_use_selected_files_and_disposed_rows_stay_out_without_purging_curation(self):
        w=self.w;w.graveyard_controller.selection_changed()
        self.assertIn('1 files',w._grave_storage.text());self.assertIn('1 paths unresolved',w._grave_storage.text())
        self.assertEqual(graveyard.totals(self.entries)['size'],self.path.stat().st_size)
        record=dict(format=graveyard.DISPOSAL_FORMAT,kind='track-disposal',source=str(w.lib.source),
            source_kind='rekordbox-db',library_id='123',local_id='chosen',native_id='1',uuid=self.uuid,
            path=str(self.path),native_path=str(self.path),operation_id='stats-fixture',trash='',kept=False,plan_sha256=self.sha)
        w.settings[DONE]=graveyard.remember_disposal({},record);w._refresh_graveyard()
        self.assertEqual(w._grave.topLevelItemCount(),1);self.assertIn('chosen',w.hidden)

    def test_confirmed_absent_unresolved_entry_can_be_cleared_without_a_source_writer_or_file_operation(self):
        w=self.w;self.confirm.return_value=True
        w.graveyard_controller.entries['numeric'].update(native_absent=True,native_id='42',
            proof=dict(kind='native-absent-snapshot',database_sha256='a'*64))
        w._grave.clearSelection()
        from desktop.settings_page import _GRAVE_ROLE
        for i in range(w._grave.topLevelItemCount()):
            item=w._grave.topLevelItem(i)
            if item.data(0,_GRAVE_ROLE)[1]=='numeric':item.setSelected(True)
        original=self.path.read_bytes();w.removal_controller.request()
        # Fresh absence is rechecked after the early cached-selection prompt.
        with mock.patch('soundbox.graveyard.catalog',return_value=deepcopy(w.graveyard_controller.entries)):
            self.wait(lambda:self.disposal_receipts('numeric'))
        self.store.prepare.assert_not_called();self.store.apply.assert_not_called()
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(w.graveyard_controller.ids(),{'chosen'})
        self.assertIn('numeric',w.hidden)
        self.assertEqual(self.disposal_receipts('numeric')[0]['kind'],'unresolved-entry-dismissal')

    def _immediate_disposal_reopen(self,registered):
        from desktop.app import MainWindow
        from soundbox import shared_imports,source_truth,libcache
        w=self.w;self.confirm.return_value=True
        self.assertNotIn(source_truth.CURATION,w.settings)
        if registered:
            w.imported={'chosen':{'path':str(self.path)}}
            w.settings[shared_imports.BINDINGS]=[dict(source=str(w.lib.source),library_id='123',local_id='chosen',
                native_id='1',native_uuid=self.uuid,canonical=str(self.path))]
        self.assertTrue(w._save_state());removed=False;seen=[]
        baseline=deepcopy(w.lib)
        if registered:
            baseline=replace(baseline,tracks_by_id={track.native_id:replace(track,track_id=track.native_id)
                for track in baseline.tracks_by_id.values()})
        def readback(_source):
            return replace(deepcopy(baseline),tracks_by_id={key:deepcopy(track) for key,track in baseline.tracks_by_id.items()
                if not removed or track.native_id!='1'})
        def apply(*_args):
            nonlocal removed
            saved=read_state(w._data_file)
            self.assertEqual(saved['settings'][source_truth.CURATION]['active']['pins']['chosen'],
                             dict(native_id='1',uuid=self.uuid,path=str(self.path)))
            self.assertIn(KEY,saved['settings']);seen.append(True);removed=True
            return {**self.store.apply.return_value,'library':readback(w.lib.source)}
        self.store.apply.side_effect=apply;w.removal_controller.collection_loader=readback
        w.removal_controller.request();self.wait(lambda:bool(self.disposal_receipts('chosen')))
        self.assertEqual(seen,[True]);self.assertNotIn('chosen',w.lib.tracks_by_id)
        self.assertEqual(w.graveyard_controller.ids(),{'numeric'})
        saved=read_state(w._data_file);cached=libcache.load(w._data_file.parent/'libcache.json')
        cached=shared_imports.project(cached,saved['settings'].get(shared_imports.BINDINGS,[]),unavailable={})
        self.assertEqual(graveyard.disposed_ids(cached,saved['settings'],{'chosen'},imported=saved['imported']),{'chosen'})
        # Close without allowing another verified observation to repair the pair.
        w.shutdown();w.close()
        with mock.patch.object(MainWindow,'_refresh_devices'),mock.patch('soundbox.rekordbox_db.db_available',return_value=False), \
                mock.patch('soundbox.rekordbox_db.load_live',side_effect=AssertionError('No source read on cold paint')):
            cold=MainWindow(isolated_dir=w._data_file.parent)
            try:
                self.assertFalse(cold.tag_controller.verified)
                self.assertIn('chosen',cold.hidden);self.assertEqual(cold.graveyard_controller.ids(),{'numeric'})
                self.assertEqual(cold._grave.topLevelItemCount(),1)
            finally:cold.shutdown();cold.close();cold.deleteLater();self.app.processEvents()

    def test_immediate_hide_delete_saves_observed_identity_before_apply_and_preserves_cold_view(self):
        self._immediate_disposal_reopen(False)

    def test_registered_import_disposal_keeps_binding_and_complete_cold_view(self):
        self._immediate_disposal_reopen(True)

    def test_completed_absent_disposal_without_original_pin_keeps_intention_for_reconciliation(self):
        w=self.w;job=dict(folder=str(self.folder),sha256=self.sha,selection_sha256='x',source=str(w.lib.source),
                         library_id='123',ids=['chosen'],error='')
        w.settings[KEY]=deepcopy(job);self.assertTrue(w._save_state())
        fresh=replace(deepcopy(w.lib),tracks_by_id={'untouched':deepcopy(w.lib.tracks_by_id['untouched'])})
        w.removal_controller.acknowledge(job,{**self.store.apply.return_value,'library':fresh})
        self.assertNotIn(DONE,w.settings);self.assertIn(KEY,w.settings)
        self.assertIn('reconciliation',w.settings[KEY]['error'])
        self.assertEqual({**w.settings[KEY],'error':''},job)
        self.assertEqual(read_state(w._data_file)['settings'][KEY],w.settings[KEY])

    def test_absence_review_refuses_a_native_id_that_reappeared_in_complete_readback(self):
        w=self.w;job=dict(id='returned-review',source=str(w.lib.source),library_id='123',ids=['numeric'],error='')
        entry=dict(id='numeric',native_id='42',proof=dict(kind='native-absent-snapshot',database_sha256='a'*64))
        w.settings[REVIEW]=[job];self.assertTrue(w._save_state());self.confirm.return_value=True
        returned=replace(w.lib.tracks_by_id['chosen'],track_id='42',source_native_id='42')
        library=replace(deepcopy(w.lib),tracks_by_id={**w.lib.tracks_by_id,'42':returned})
        w.removal_controller._dismiss_unresolved(job,w.lib,dict(dismiss=[entry],skipped=['numeric'],library=library))
        self.assertNotIn(DONE,w.settings);self.assertIn('numeric',w.graveyard_controller.ids())
        self.assertIn('no longer proves',w.settings[REVIEW][0]['error'])
        self.assertEqual(read_state(w._data_file)['settings'][REVIEW],w.settings[REVIEW])

    def test_failed_receipt_save_preserves_durable_intent_for_idempotent_retry(self):
        w=self.w;job=dict(folder=str(self.folder),sha256=self.sha,selection_sha256='x',source=str(w.lib.source),library_id='123',ids=['chosen'],error='')
        w.settings[KEY]=deepcopy(job)
        with mock.patch.object(w,'_save_state',return_value=False):w.removal_controller.acknowledge(job,self.store.apply.return_value)
        self.assertEqual(w.settings[KEY],job);self.assertNotIn(DONE,w.settings)
        w.removal_controller.acknowledge(job,self.store.apply.return_value)
        self.assertEqual(len(self.disposal_receipts('chosen')),1);self.assertNotIn(KEY,w.settings)

    def test_late_committed_receipt_cannot_retire_a_replacement_delete(self):
        w=self.w
        job=dict(folder=str(self.folder),sha256=self.sha,selection_sha256='a'*64,
                 source=str(w.lib.source),library_id='123',ids=['chosen'],error='')
        replacement={**job,'folder':str(self.root/'different-plan'),'ids':['untouched']}
        w.settings[KEY]=deepcopy(replacement)
        hidden=set(w.hidden)
        with mock.patch.object(w,'_save_state') as save:
            w.removal_controller.acknowledge(job,self.store.apply.return_value)
        self.assertEqual(w.settings[KEY],replacement)
        self.assertEqual(w.hidden,hidden);self.assertNotIn(DONE,w.settings)
        save.assert_not_called();w._after_track_edit.assert_not_called()

    def test_original_library_commit_is_retained_without_publishing_into_switched_source(self):
        from dataclasses import replace
        w=self.w
        job=dict(folder=str(self.folder),sha256=self.sha,selection_sha256='a'*64,
                 source=str(w.lib.source),library_id='123',ids=['chosen'],error='')
        w.settings[KEY]=deepcopy(job)
        switched=replace(w.lib,source=self.root/'other/master.db',source_library_id='other')
        w.lib=switched;w.hidden=set()
        w.removal_controller.acknowledge(job,self.store.apply.return_value)
        self.assertIs(w.lib,switched);self.assertEqual(w.hidden,set())
        self.assertNotIn(DONE,w.settings);self.assertTrue(w.settings[KEY]['error'])
        self.assertEqual(w.settings[KEY]['folder'],job['folder'])
        self.assertEqual(w.graveyard_controller.entries,self.entries)
        w._after_track_edit.assert_not_called()

    def test_source_worker_failure_cannot_replace_a_newer_confirmed_delete(self):
        from types import SimpleNamespace
        w=self.w
        job=dict(folder=str(self.folder),sha256=self.sha,selection_sha256='a'*64,
                 source=str(w.lib.source),library_id='123',ids=['chosen'],error='')
        w.settings[KEY]=deepcopy(job);callbacks=[]
        def capture(_work,finished,**_options):callbacks.append(finished);return True
        with mock.patch.object(w.tag_controller,'run_removal_job',side_effect=capture):
            w.removal_controller.pump()
        self.assertEqual(len(callbacks),1)
        turn=w.removal_controller._prepared_turn
        self.assertIsNotNone(turn)
        # This fixture captured a callback without starting a physical task.
        # Retire its logical turn only after testing stale-result custody.
        self.addCleanup(w.removal_controller._release_turn)
        replacement={**job,'folder':str(self.root/'different-plan'),'ids':['untouched']}
        w.settings[KEY]=deepcopy(replacement)
        with mock.patch.object(w,'_save_state') as save, mock.patch.object(w,'_resume_analysis_jobs') as resume:
            callbacks[0](SimpleNamespace(error='late original worker failure'))
        self.assertEqual(w.settings[KEY],replacement)
        save.assert_not_called();resume.assert_not_called()
        self.assertIs(w.removal_controller._prepared_turn,turn)
        self.assertFalse(w.removal_controller.flush_admission())

    def test_global_search_matches_graveyard_metadata_and_clears_invisible_selection(self):
        w=self.w;w.overrides['chosen']='Custom Artist';self.entries['chosen']['display']['bpm']='140.00'
        w.graveyard_controller.entries=deepcopy(self.entries)
        w.search.setText('custom 140');self.app.processEvents()
        items={item.data(0,Qt.UserRole+11)[1]:item for item in (w._grave.topLevelItem(i) for i in range(w._grave.topLevelItemCount()))}
        self.assertFalse(items['chosen'].isHidden());self.assertTrue(items['numeric'].isHidden())
        self.assertFalse(items['numeric'].isSelected())
        w.search.setText('unfindable');self.assertTrue(all(item.isHidden() for item in items.values()))
        w.search.clear();self.assertFalse(any(item.isHidden() for item in items.values()))

    def test_empty_search_reveals_rows_without_projecting_historical_metadata(self):
        w=self.w;g=w._grave
        w.search.setText('unfindable')
        self.assertTrue(all(g.topLevelItem(i).isHidden() for i in range(g.topLevelItemCount())))
        with mock.patch.object(w.graveyard_controller,'info',side_effect=AssertionError('unneeded metadata copy')):
            w.search.clear()
        self.assertTrue(all(not g.topLevelItem(i).isHidden() for i in range(g.topLevelItemCount())))
        self.assertEqual(g.selectedItems(),[])

    def test_graveyard_titles_only_resolve_history_when_live_and_curated_titles_are_absent(self):
        w=self.w;w.titles['numeric']='Curated historical title'
        w.hidden.add('absent');original=w.graveyard_controller.info
        with mock.patch.object(w.graveyard_controller,'info',wraps=original) as info:
            w._refresh_graveyard()
        self.assertEqual(info.call_args_list,[mock.call('absent')])
        rows={w._grave.topLevelItem(i).data(0,Qt.UserRole+11)[1]:w._grave.topLevelItem(i).text(0)
              for i in range(w._grave.topLevelItemCount())}
        self.assertEqual(rows,{'chosen':'chosen','numeric':'Curated historical title','absent':'track absent'})

    def test_unchanged_refresh_keeps_exact_items_selection_and_current_column(self):
        w=self.w;g=w._grave
        items=[g.topLevelItem(i) for i in range(g.topLevelItemCount())]
        g.setCurrentItem(items[0],1);g.selectAll()
        selected=set(g.selectedItems());current=g.currentItem()
        changed=mock.Mock();g.currentItemChanged.connect(changed)
        with mock.patch.object(g,'clear',side_effect=AssertionError('unchanged rows rebuilt')):
            w._refresh_graveyard();w._refresh_graveyard()
        self.assertEqual([g.topLevelItem(i) for i in range(g.topLevelItemCount())],items)
        self.assertEqual(set(g.selectedItems()),selected)
        self.assertIs(g.currentItem(),current);self.assertEqual(g.currentColumn(),1)
        changed.assert_not_called()

    def test_reuse_reads_current_paths_and_rejects_unsettled_source_metadata(self):
        w=self.w;c=w.graveyard_controller;g=w._grave
        c._source_identity=(str(w.lib.source),w.lib.source_kind,w.lib.source_library_id)
        c._settled_key=c._key();w._refresh_graveyard()
        item=next(g.topLevelItem(i) for i in range(g.topLevelItemCount())
                  if g.topLevelItem(i).data(0,Qt.UserRole+11)[1]=='chosen')
        self.assertEqual(item.toolTip(0),str(self.path))
        newer=str(self.root/'new verified path.wav')
        c.entries['chosen']['canonical']=newer
        with mock.patch.object(g,'clear',side_effect=AssertionError('same rows rebuilt')):
            w._refresh_graveyard()
        self.assertEqual(item.toolTip(0),newer)
        c._settled_key=None;w._refresh_graveyard()
        self.assertEqual(item.toolTip(0),'')
        self.assertEqual(c.prepared_paths(),{})

    def test_source_restore_and_metadata_generations_cannot_reuse_old_item_owners(self):
        from dataclasses import replace
        w=self.w;g=w._grave;c=w.graveyard_controller
        original_lib=w.lib;repository=w._state_repository
        changes=(lambda:setattr(w,'lib',replace(w.lib,source=self.root/'other/master.db')),
                 lambda:setattr(c,'_generation',c._generation+1),
                 lambda:setattr(repository.area,'generation',repository.area.generation+1))
        for change in changes:
            with self.subTest(change=change):
                old=[g.topLevelItem(i) for i in range(g.topLevelItemCount())]
                change()
                with mock.patch.object(g,'clear',wraps=g.clear) as clear:w._refresh_graveyard()
                clear.assert_called_once()
                self.assertTrue(all(g.topLevelItem(i) is not old[i] for i in range(len(old))))
        w.lib=original_lib;repository.area.generation=repository.generation

    def test_changed_dates_titles_and_membership_still_rebuild_exact_fresh_rows(self):
        w=self.w;g=w._grave
        g.setCurrentItem(g.topLevelItem(0),1)
        w.titles['chosen']='New curated title';w.hidden_dates['chosen']='2026-11-21'
        w.hidden.remove('numeric')
        with mock.patch.object(g,'clear',wraps=g.clear) as clear:w._refresh_graveyard()
        clear.assert_called_once();self.assertEqual(g.topLevelItemCount(),1)
        self.assertEqual([g.topLevelItem(0).text(i) for i in (0,1)],['New curated title','2026-11-21'])
        self.assertEqual(g.currentColumn(),1)

    def test_restore_keeps_viewport_anchor_for_middle_and_first_visible_rows(self):
        w=self.w;g=w._grave
        tracks={f't{i:03}':Track(f't{i:03}',f'Track {i:03}','Artist',self.path.as_uri()) for i in range(200)}
        w.lib.tracks_by_id.update(tracks);w.hidden=set(tracks);w.hidden_dates={tid:'2026-11-01' for tid in tracks}
        w._refresh_graveyard();g.sortByColumn(0,Qt.AscendingOrder);g.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        w.show();w._open_settings()
        for i in range(w._settings_tabs.count()):
            if w._settings_tabs.tabText(i)=='Graveyard':w._settings_tabs.setCurrentIndex(i)
        self.app.processEvents();g.scrollToItem(g.topLevelItem(80),QAbstractItemView.PositionAtTop)
        selected=g.topLevelItem(85);g.setCurrentItem(selected);self.app.processEvents()
        anchor=g.itemAt(1,1).data(0,Qt.UserRole+11)[1];before=g.verticalScrollBar().value()
        with mock.patch.object(w,'_maybe_fill_waveforms'):w._grave_restore_selected()
        self.app.processEvents();self.assertEqual(g.itemAt(1,1).data(0,Qt.UserRole+11)[1],anchor)
        self.assertEqual(g.verticalScrollBar().value(),before)
        first=g.itemAt(1,1);following=g.itemBelow(first).data(0,Qt.UserRole+11)[1];g.setCurrentItem(first)
        with mock.patch.object(w,'_maybe_fill_waveforms'):w._grave_restore_selected()
        self.app.processEvents();self.assertEqual(g.itemAt(1,1).data(0,Qt.UserRole+11)[1],following)

    def test_restore_save_failure_preserves_exact_state_rows_and_audition_until_retry(self):
        from desktop.app import MainWindow
        from desktop.settings_page import _GRAVE_ROLE
        w=self.w;g=w._grave
        w.removals={'playlist':{'chosen':'2026-11-03','untouched':'2026-11-04'},
                    'other':{'untouched':'2026-11-05'}}
        w._refresh_graveyard();g.clearSelection()
        rows=[g.topLevelItem(i) for i in range(g.topLevelItemCount())]
        for item in rows:item.setSelected(item.data(0,_GRAVE_ROLE)[1]=='chosen')
        selected={tuple(item.data(0,_GRAVE_ROLE)) for item in g.selectedItems()}
        owners=(w.hidden,w.hidden_dates,w.removals,w.removals['playlist'],w.removals['other'])
        values=deepcopy((w.hidden,w.hidden_dates,w.removals))
        w._cue_audition_track='chosen';self.assertTrue(w._save_state())
        canonical=read_state(w._data_file);w._flash_status.reset_mock()
        with mock.patch.object(w,'_after_track_edit',MainWindow._after_track_edit.__get__(w)), \
                mock.patch.object(w._state_repository,'save',side_effect=OSError('generated storage failure')), \
                mock.patch.object(w,'_refresh_devices') as devices, \
                mock.patch.object(w,'_maybe_fill_waveforms') as prepare, \
                mock.patch.object(w,'_sync_cue_editing') as cues, \
                mock.patch.object(w,'_apply_settings_to_lib') as publish:
            w._grave_restore_selected()
        self.assertEqual(read_state(w._data_file),canonical)
        self.assertEqual((w.hidden,w.hidden_dates,w.removals),values)
        self.assertTrue(all(actual is expected for actual,expected in zip(
            (w.hidden,w.hidden_dates,w.removals,w.removals['playlist'],w.removals['other']),owners)))
        self.assertEqual(w._cue_audition_track,'chosen')
        self.assertEqual([g.topLevelItem(i) for i in range(g.topLevelItemCount())],rows)
        self.assertEqual({tuple(item.data(0,_GRAVE_ROLE)) for item in g.selectedItems()},selected)
        prepare.assert_not_called();cues.assert_not_called();publish.assert_not_called();devices.assert_not_called()
        self.assertTrue(any('NOT saved' in call.args[0] for call in w._flash_status.call_args_list))
        self.assertFalse(any('Restored' in call.args[0] for call in w._flash_status.call_args_list))
        w._after_track_edit.reset_mock()
        with mock.patch.object(w,'_maybe_fill_waveforms') as prepare, \
                mock.patch.object(w,'_sync_cue_editing') as cues:
            w._grave_restore_selected()
        saved=read_state(w._data_file)
        self.assertNotIn('chosen',saved['hidden_tracks'])
        self.assertEqual(saved['playlist_removals']['playlist'],{'untouched':'2026-11-04'})
        self.assertEqual(saved['playlist_removals']['other'],{'untouched':'2026-11-05'})
        self.assertIn('numeric',saved['hidden_tracks']);self.assertIsNone(w._cue_audition_track)
        w._after_track_edit.assert_called_once_with('Restored 2 ✓',persist=False)
        prepare.assert_called_once_with();cues.assert_called_once_with()

    def test_playlist_only_restore_is_durable_before_publication_without_analysis(self):
        from desktop.settings_page import _GRAVE_ROLE
        w=self.w;g=w._grave
        w.removals={'playlist':{'chosen':'2026-11-03','untouched':'2026-11-04'}}
        w._refresh_graveyard();g.clearSelection()
        for index in range(g.topLevelItemCount()):
            item=g.topLevelItem(index)
            item.setSelected(tuple(item.data(0,_GRAVE_ROLE))==('rem','chosen','playlist'))
        self.assertTrue(w._save_state());before=read_state(w._data_file)
        def published(*_args,**_kwargs):
            saved=read_state(w._data_file)
            self.assertEqual(saved['playlist_removals'],{'playlist':{'untouched':'2026-11-04'}})
            self.assertEqual(saved['hidden_tracks'],before['hidden_tracks'])
        w._after_track_edit.side_effect=published
        with mock.patch.object(w,'_maybe_fill_waveforms') as prepare:
            w._grave_restore_selected()
        w._after_track_edit.assert_called_once_with('Restored 1 ✓',persist=False)
        prepare.assert_not_called()

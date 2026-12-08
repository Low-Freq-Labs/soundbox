"""Dormant native-only removal uses real TEMP SQL and owned source callbacks."""
from copy import deepcopy
from dataclasses import replace
import json
import hashlib
from pathlib import Path
import time
import unittest
from unittest import mock

from PySide6.QtTest import QTest

from desktop.removal import RemovalController,KEY,REVIEW,DONE
from soundbox import analysis,graveyard,rekordbox_removal_store as store
from soundbox.library import Library,Track
from soundbox.state_repository import read_state
from tests import test_graveyard_ui as ui_fixture,test_removal_store as source_fixture


class NativeOnlyController(unittest.TestCase):
    @classmethod
    def setUpClass(cls):ui_fixture.GraveyardUI.setUpClass()

    def setUp(self,*,prepare_native_support=True):
        self.source=source_fixture.RemovalStore();self.source.setUp();self.addCleanup(self.source.doCleanups)
        self.enterContext(mock.patch('soundbox.rekordbox_installations.installed_version',
            return_value=source_fixture.tags.NATIVE_VERSION))
        self.ui=ui_fixture.GraveyardUI();self.ui.setUp();self.addCleanup(self.ui.doCleanups)
        self.w=self.ui.w;self.c=self.w.removal_controller
        track=Track('chosen','Current title','Artist',self.source.audio.as_uri(),source_native_id='1',source_uuid=source_fixture.UUID)
        self.w.lib=Library({'chosen':track},[],self.source.writer.database,source_kind='rekordbox-db',source_library_id='123')
        self.w.hidden=set();self.w.hidden_dates={};self.w.graveyard_controller.entries={}
        self.w.tag_controller.configure(self.w.lib,True)
        self.writer=store.RemovalStore(self.source.authority,self.w.tag_controller.data_root)
        self.c.factory=lambda _lib:self.writer;self.c.collection_enabled=True
        self.c.review=mock.Mock(return_value=False)
        class SelectedReadback(dict):
            def values(self):raise AssertionError('No complete Collection traversal during acknowledgement')
        def load(_source):return replace(self.w.lib,tracks_by_id=SelectedReadback(),playlists=[])
        self.c.collection_loader=load;self.loader=load
        self.enterContext(mock.patch.object(self.w,'_publish_created_library',side_effect=lambda library:setattr(self.w,'lib',library)))
        self.enterContext(mock.patch.object(store,'_audio_regular',side_effect=AssertionError('No audio inspection')))
        self.enterContext(mock.patch.object(store,'acquire_source',side_effect=AssertionError('No audio reads')))
        self.enterContext(mock.patch.object(self.writer,'_guard_trash',side_effect=AssertionError('No Trash access')))
        if prepare_native_support:
            self.wait(lambda:self.w.tag_controller.observed_native_version is not None
                and not self.w.tag_controller.owner.pending)

    def wait(self,predicate):
        until=time.monotonic()+30
        while time.monotonic()<until:
            self.ui.app.processEvents()
            if predicate():return
            for worker in tuple(self.w.tag_controller.owner._workers):
                self.assertTrue(worker.wait(30_000),'Source worker did not join')
            self.ui.app.processEvents();QTest.qWait(1)
        self.fail('Native-only controller did not settle: '+repr(self.w.settings.get(KEY)))

    def test_production_default_keeps_native_only_request_disabled_until_restore_is_proven(self):
        self.c.collection_enabled=False;before=self.source.state()
        captured=self.c.capture_collection(['chosen'])
        self.assertFalse(self.c.request_collection(captured));self.assertFalse(self.w.settings.get(REVIEW))
        self.assertEqual(self.source.state(),before);self.assertTrue(self.source.audio.exists())

    def test_selection_is_durable_before_review_and_cancel_never_applies_native_removal(self):
        captured=self.c.capture_collection(['chosen']);before=self.source.state()
        saved=[];prepare=self.writer.prepare
        def durable_prepare(*args,**kwargs):
            persisted=read_state(self.w._data_file)['settings'][REVIEW][0]
            self.assertEqual(persisted['entries'],captured['entries']);self.assertTrue(persisted['native_only'])
            saved.append(persisted)
            return prepare(*args,**kwargs)
        with mock.patch.object(self.writer,'apply',wraps=self.writer.apply) as apply, \
                mock.patch.object(self.writer,'prepare',side_effect=durable_prepare):
            self.assertTrue(self.c.request_collection(captured))
            self.assertTrue(self.c.admission.pending)
            self.c.pump();self.wait(lambda:self.c.review.called and not self.w.settings.get(REVIEW))
            apply.assert_not_called()
        self.assertEqual(len(saved),1)
        self.assertEqual(self.source.state(),before);self.assertFalse(self.w.hidden)
        self.assertTrue(self.source.audio.exists());self.assertTrue(self.source.resource.exists())

    def test_success_ack_retains_history_and_all_private_curation_without_disposal_receipts(self):
        self.c.review.return_value=True;self.w.titles={'chosen':'My curated title'}
        self.w.overrides={'chosen':'My curated artist'}
        audio=self.source.audio;data=audio.read_bytes()
        record=dict(engine=analysis.ENGINE,path=str(audio),epoch=analysis.identity(audio.stat()),size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),duration=4,bpm=120,key='8A',first_cue=None,
            beats=[[1,0,120],[2,500,120],[3,1000,120]])
        self.w.settings['analysis_results']={analysis.result_key(audio):record}
        preserved=deepcopy(self.w.settings['analysis_results'])
        raw=(self.source.audio.read_bytes(),self.source.resource.read_bytes())
        self.assertTrue(self.c.request_collection(self.c.capture_collection(['chosen'])))
        self.c.pump();self.wait(lambda:'chosen' in self.w.hidden and KEY not in self.w.settings)
        self.assertEqual((self.source.audio.read_bytes(),self.source.resource.read_bytes()),raw)
        self.assertFalse(self.w.settings.get(DONE));self.assertEqual(self.w.titles,{'chosen':'My curated title'})
        self.assertEqual(self.w.overrides,{'chosen':'My curated artist'})
        self.assertEqual(self.w.settings['analysis_results'],preserved)
        archive=json.loads(graveyard.archive_path(self.w.tag_controller.data_root,self.writer.database,'123').read_bytes())
        remembered=archive['tracks']['chosen']
        self.assertEqual((remembered['id'],remembered['uuid'],remembered['path']),('1',source_fixture.UUID,str(self.source.audio)))
        self.assertEqual(remembered['display']['title'],'My curated title')

    def test_native_removal_retires_only_exact_source_analysis_with_reused_local_ids(self):
        from tests.test_source_jobs import jobs
        current=jobs(self.w.lib);foreign=jobs(replace(self.w.lib,source_library_id='foreign'))
        for key in ('analysis_jobs','native_analysis_jobs'):
            current[key][0]['error']='Prior failed detection'
            if key=='analysis_jobs':current[key][0]['state']='failed'
            self.w.settings[key]=[current[key][0],foreign[key][0]]
        self.assertTrue(self.w._save_state());self.c.review.return_value=True
        self.assertTrue(self.c.request_collection(self.c.capture_collection(['chosen'])))
        self.c.pump();self.wait(lambda:'chosen' in self.w.hidden and KEY not in self.w.settings)
        for key in ('analysis_jobs','native_analysis_jobs'):
            self.assertEqual(self.w.settings[key],foreign[key])
            self.assertEqual(read_state(self.w._data_file)['settings'][key],foreign[key])
        self.assertFalse(self.w.lib.tracks_by_id)
        self.w._after_track_edit.assert_called_once_with('Removed 1 from native Collection; files kept',
            persist=False,refresh_devices=False)
        self.assertIn('chosen',read_state(self.w._data_file)['hidden_tracks'])

    def test_source_uuid_or_path_changes_before_click_cannot_retarget_the_selection(self):
        captured=self.c.capture_collection(['chosen']);original=self.w.lib;track=original.tracks_by_id['chosen']
        for library in (replace(original,source=Path('/synthetic/other.db')),
                        replace(original,tracks_by_id={'chosen':replace(track,source_uuid='00000000-0000-4000-8000-000000000099')}),
                        replace(original,tracks_by_id={'chosen':replace(track,source_native_path='/synthetic/other.wav')})):
            with self.subTest(source=library.source):
                self.w.lib=library;self.assertFalse(self.c.request_collection(captured))
                self.assertFalse(self.w.settings.get(REVIEW));self.assertFalse(self.w.hidden)
        self.w.lib=original

    def test_worker_retains_canonical_alias_only_for_exact_unique_surviving_native_identity(self):
        old=Track('logical-survivor','Keep','Artist','file:///canonical/keep.wav',source_native_id='2',
                  source_uuid='00000000-0000-4000-8000-000000000002',source_native_path='/raw/keep.wav')
        stale=Track('old-replaced','Replace','Artist','file:///canonical/replaced.wav',source_native_id='3',
                    source_uuid='00000000-0000-4000-8000-000000000003',source_native_path='/raw/replaced.wav')
        self.w.lib=replace(self.w.lib,tracks_by_id={**self.w.lib.tracks_by_id,old.track_id:old,stale.track_id:stale})
        fresh=replace(old,track_id='2',location_uri='file:///raw/keep.wav',source_native_path='')
        replaced=replace(stale,track_id='3',source_uuid='00000000-0000-4000-8000-000000000099',
                         location_uri='file:///raw/replaced.wav',source_native_path='')
        library=replace(self.w.lib,tracks_by_id={'2':fresh,'3':replaced},playlists=[])
        self.c.collection_loader=lambda _source:library;self.c.review.return_value=True
        self.assertTrue(self.c.request_collection(self.c.capture_collection(['chosen'])))
        self.c.pump();self.wait(lambda:'chosen' in self.w.hidden and KEY not in self.w.settings)
        self.assertEqual((str(fresh.path),fresh.source_native_path),('/canonical/keep.wav','/raw/keep.wav'))
        self.assertEqual((str(replaced.path),replaced.source_native_path),('/raw/replaced.wav',''))

    def test_failed_ack_restart_replays_committed_native_removal_without_another_sql_write(self):
        self.c.review.return_value=True;save=self.w._save_state
        def fail_ack(**options):
            return False if 'chosen' in self.w.hidden and KEY not in self.w.settings else save(**options)
        with mock.patch.object(store,'_apply',wraps=store._apply) as apply:
            with mock.patch.object(self.w,'_save_state',side_effect=fail_ack):
                self.assertTrue(self.c.request_collection(self.c.capture_collection(['chosen'])))
                self.c.pump();self.wait(lambda:bool(self.w.settings.get(KEY,{}).get('error')))
                self.assertFalse(self.w.hidden);self.assertTrue(self.source.audio.exists())
                old=deepcopy(self.w.settings[KEY]);writes=apply.call_count;source_bytes=self.writer.database.read_bytes()
            self.c.stop();self.w.settings=deepcopy(read_state(self.w._data_file)['settings'])
            self.c=RemovalController(self.w,factory=lambda _lib:self.writer,review=mock.Mock(),collection_enabled=True,
                                     collection_loader=self.loader)
            self.w.removal_controller=self.c;self.c.pump()
            self.assertEqual(self.w.settings[KEY],old);self.assertFalse(self.w.hidden)
            self.c.pump(retry=True)
            self.wait(lambda:'chosen' in self.w.hidden and KEY not in self.w.settings)
            self.assertEqual(apply.call_count,writes);self.assertEqual(self.writer.database.read_bytes(),source_bytes)
            self.assertEqual(old['source'],str(self.writer.database));self.c.review.assert_not_called()


class ApprovedGraveyardNativeController(unittest.TestCase):
    """New approval flow uses a real disposable SQLCipher source and fake Trash."""
    @classmethod
    def setUpClass(cls):ui_fixture.GraveyardUI.setUpClass()

    def setUp(self):
        self.source=source_fixture.RemovalStore();self.source.setUp();self.addCleanup(self.source.doCleanups)
        self.enterContext(mock.patch('soundbox.rekordbox_installations.installed_version',
            return_value=source_fixture.tags.NATIVE_VERSION))
        self.ui=ui_fixture.GraveyardUI();self.ui.setUp();self.addCleanup(self.ui.doCleanups)
        self.w=self.ui.w;self.c=self.w.removal_controller
        self.kept=self.source.root/'kept.wav';source_fixture.wave(self.kept)
        conn=store._connect(self.source.writer.database)
        try:
            cursor=conn.execute("SELECT * FROM djmdContent WHERE ID='1'")
            row=dict(zip((column[0] for column in cursor.description),cursor.fetchone(),strict=True))
            row.update(ID='9',UUID='00000000-0000-4000-8000-000000000009',
                Title='Kept',FolderPath=str(self.kept))
            conn.execute('INSERT INTO djmdContent ('+','.join('"'+key+'"' for key in row)+') VALUES ('+
                ','.join('?' for _ in row)+')',tuple(row.values()))
        finally:conn.close()
        self.trash=mock.Mock(wraps=source_fixture.fake_trash(self.source.trash))
        self.writer=store.RemovalStore(self.source.authority,self.w.tag_controller.data_root,
            trash=self.trash,trash_root=self.source.trash)
        def readback(source):
            self.assertEqual(Path(source),self.writer.database)
            connection=store._connect(Path(source),readonly=True)
            try:
                rows=connection.execute('SELECT ID,UUID,Title,FolderPath,rb_local_deleted FROM djmdContent').fetchall()
            finally:connection.close()
            tracks={('chosen' if native=='1' else 'kept'):Track('chosen' if native=='1' else 'kept',title,
                'Artist',Path(path).as_uri(),source_native_id=native,source_uuid=uid,source_native_path=path)
                for native,uid,title,path,deleted in rows if not deleted}
            return Library(tracks,[],Path(source),source_kind='rekordbox-db',source_library_id='123')
        self.c.collection_loader=readback;self.c.factory=lambda _library:self.writer
        self.w.lib=readback(self.writer.database);self.w.tag_controller.configure(self.w.lib,True)
        self.w.hidden={'chosen'};self.w.hidden_dates={'chosen':'2026-11-01'}
        self.w.graveyard_controller.entries={'chosen':dict(id='chosen',native_id='1',
            native=dict(uuid=source_fixture.UUID,active=True),path=str(self.source.audio),
            canonical=str(self.source.audio),exists=True,size=self.source.audio.stat().st_size,
            allocated=4096,epoch=analysis.identity(self.source.audio.stat()),display=dict(title='Chosen',artist='Artist'))}
        self.assertTrue(self.w._accept_source_curation(self.w.lib,bootstrap=True,force_save=True,verified=True))
        self.w._refresh_graveyard();self.w._grave.selectAll();self.c.review=mock.Mock(return_value=True)
        self.wait(lambda:self.w.tag_controller.observed_native_version is not None
            and not self.w.tag_controller.owner.pending)

    def wait(self,predicate):
        until=time.monotonic()+15
        while not predicate() and time.monotonic()<until:
            self.ui.app.processEvents()
            # Yield Python execution between the native worker's filesystem calls.
            time.sleep(.005)
        if predicate():return
        c=self.c;w=self.w;tags=w.tag_controller;turn=c._prepared_turn
        checkpoint=getattr(w,'_removal_checkpoint',None);committer=getattr(w,'_state_committer',None)
        from desktop.settings_page import _GRAVE_ROLE
        detail=dict(test=self.id(),phase=c._phase,confirmation_calls=c.review.call_count,
            preparing=c.preparing,
            native_prepare_calls=getattr(self.writer.prepare,'call_count',None),
            native_apply_calls=getattr(self.writer.apply,'call_count',None),
            current_selection=[item.data(0,_GRAVE_ROLE) for item in w._grave.selectedItems()],
            inline_errors=c.pending_delete_errors,admission_error=c.admission_error,
            review=w.settings.get(REVIEW),confirmed=w.settings.get(KEY),
            tags={key:getattr(tags,key,None) for key in ('busy','checking','state_commit_owned','source_ack_pending',
                'prep_priority','grid_waiting','_busy_kind','observed_native_version')},
            tag_workers=tags.owner.pending,native_version_worker=tags._native_version_task is not None,
            worker_states=[dict(running=worker.isRunning(),finished=worker.isFinished(),
                error=getattr(worker,'error',None),result_type=type(getattr(worker,'result',None)).__name__,
                result_keys=sorted(worker.result) if isinstance(getattr(worker,'result',None),dict) else None,
                operation=getattr(worker,'operation',None),
                started_at=getattr(getattr(worker,'timing',None),'started_at',None),
                finished_at=getattr(getattr(worker,'timing',None),'finished_at',None))
                for worker in tuple(tags.owner._workers)],
            cache_workers=w._cache_tasks.pending,
            library_cache_worker=w._libcache_worker is not None,refresh_worker=w._refresh_worker is not None,
            state_maintenance=w._state_maintenance,shutting_down=w._shutting_down,
            state_publication=w._state_publication,committer_pending=committer.pending if committer else False,
            checkpoint=None if checkpoint is None else dict(pending=checkpoint.pending,active=checkpoint.active,
                tasks=checkpoint.tasks.pending,error=str(checkpoint.error),prepared=checkpoint.prepared is not None),
            turn=None if turn is None else {key:turn.get(key) for key in ('confirmed','checkpoint_active','failure_message','ack_saved')},
            source_audio_exists=self.source.audio.exists(),trash_calls=self.trash.call_count,
            last_status=str(w._flash_status.call_args))
        self.fail(json.dumps(detail,sort_keys=True,default=str))

    def refuse_replaced_approval(self,*,missing):
        before=self.source.state();xml=self.writer.xml.read_bytes();kept=self.kept.read_bytes()
        original=self.source.audio.read_bytes();saved_original=self.source.root/'preserved-original.wav'
        if missing:
            self.source.audio.rename(saved_original)
            self.w.graveyard_controller.entries['chosen'].update(exists=False,epoch=None)
        with mock.patch.object(self.writer,'prepare',wraps=self.writer.prepare) as prepare, \
                mock.patch.object(self.writer,'apply',wraps=self.writer.apply) as apply:
            self.c.request();self.c.review.assert_called_once()
            if not missing:self.source.audio.rename(saved_original)
            replacement=b'new disposable same-path audio; not approved'
            self.source.audio.write_bytes(replacement)
            self.wait(lambda:bool(self.c.pending_delete_errors) and not self.c.ack.pending)
            prepare.assert_not_called();apply.assert_not_called();self.trash.assert_not_called()
        self.assertEqual(self.source.audio.read_bytes(),replacement)
        self.assertEqual(saved_original.read_bytes(),original)
        self.assertEqual(self.source.state(),before);self.assertEqual(self.writer.xml.read_bytes(),xml)
        self.assertEqual(self.kept.read_bytes(),kept)
        self.assertEqual(self.c.pending_delete_ids,set());self.assertIn('chosen',self.c.pending_delete_errors)
        self.assertNotIn(KEY,self.w.settings)
        self.assertFalse(self.w._grave.topLevelItem(0).isHidden())

    def test_same_path_replacement_is_refused_before_capture_trash_or_sql(self):
        self.refuse_replaced_approval(missing=False)

    def test_missing_file_appearing_after_approval_is_refused_without_touching_either_file(self):
        self.refuse_replaced_approval(missing=True)

    def test_unchanged_missing_raw_alias_removes_native_rows_without_new_file_authority(self):
        saved=self.source.root/'preserved-missing-original.wav';self.source.audio.rename(saved)
        original=saved.read_bytes();raw=str(self.source.audio.parent)+'/./'+self.source.audio.name
        conn=store._connect(self.writer.database)
        try:conn.execute("UPDATE djmdContent SET FolderPath=? WHERE ID='1'",(raw,))
        finally:conn.close()
        self.w.lib=self.c.collection_loader(self.writer.database);self.w.tag_controller.configure(self.w.lib,True)
        entry=self.w.graveyard_controller.entries['chosen']
        entry.update(path=raw,canonical=str(self.source.audio),exists=False,epoch=None)
        self.assertTrue(self.w._accept_source_curation(self.w.lib,force_save=True,verified=True))
        self.c.request();self.wait(lambda:KEY not in self.w.settings and not self.c.pending_delete_ids
            and bool(self.w.settings.get(DONE)))
        self.trash.assert_not_called();self.assertEqual(saved.read_bytes(),original)
        receipt=next(iter(self.w.settings[DONE].values()))
        self.assertEqual((receipt['native_path'],receipt['path']),(raw,str(self.source.audio)))
        self.assertNotIn('chosen',self.w.lib.tracks_by_id)

    def test_committed_native_trash_then_failed_ack_keeps_pending_and_retries_without_repeating_effects(self):
        original=self.source.audio.read_bytes();kept=self.kept.read_bytes()
        commit=self.w._state_repository.commit_patch
        def fail_ack(patch,*args,**kwargs):
            _replacements,removals=patch.edits()
            if ('settings',KEY) in removals:raise OSError('Generated postcommit ACK failure')
            return commit(patch,*args,**kwargs)
        with mock.patch.object(self.writer,'apply',wraps=self.writer.apply) as apply, \
                mock.patch.object(store,'_apply',wraps=store._apply) as native_sql:
            with mock.patch.object(self.w._state_repository,'commit_patch',side_effect=fail_ack):
                self.c.request()
                self.wait(lambda:bool(self.c._confirmation_error))
                self.assertEqual(apply.call_count,1);self.assertEqual(self.trash.call_count,1)
                self.assertFalse(self.source.audio.exists())
                self.assertEqual((self.source.trash/self.source.audio.name).read_bytes(),original)
                self.assertEqual(self.c.pending_delete_ids,{'chosen'})
                self.assertNotIn('chosen',self.c.pending_delete_errors)
                self.assertIn(KEY,read_state(self.w._data_file)['settings'])
                self.assertTrue(self.w._grave.topLevelItem(0).isHidden())
                sql_calls=native_sql.call_count;source_bytes=self.writer.database.read_bytes()
            self.assertTrue(self.c.retry_admission())
            self.wait(lambda:KEY not in self.w.settings and not self.c.pending_delete_ids)
            self.assertEqual(apply.call_count,1);self.assertEqual(self.trash.call_count,1)
            self.assertEqual(native_sql.call_count,sql_calls)
            self.assertEqual(self.writer.database.read_bytes(),source_bytes)
        self.assertEqual(self.kept.read_bytes(),kept)
        self.assertIn('kept',self.w.lib.tracks_by_id);self.assertNotIn('chosen',self.w.lib.tracks_by_id)
        receipts=list(read_state(self.w._data_file)['settings'][DONE].values())
        self.assertEqual(len(receipts),1);self.assertEqual(receipts[0]['local_id'],'chosen')

    def test_failed_native_turn_has_durable_key_custody_for_normal_quit_without_waiving_new_ram_error(self):
        from uuid import uuid4
        from desktop.quit_saves import QuitSaves
        from soundbox import rekordbox_removal_plan
        w=self.w;c=self.c;source_before=self.source.state();audio=self.source.audio.read_bytes()
        with mock.patch.object(self.writer,'apply',side_effect=OSError('Generated native refusal')), \
                mock.patch.object(w,'_save_state',side_effect=AssertionError('Native error custody must stay asynchronous')):
            c.request()
            self.wait(lambda:bool(w.settings.get(KEY,{}).get('error')) and c._prepared_turn is None)
        self.assertEqual(read_state(w._data_file)['settings'][KEY],w.settings[KEY])
        self.assertFalse(c.admission_pending);self.assertFalse(c.admission_error)
        self.assertTrue(c.flush_admission())
        self.assertEqual(c.pending_delete_ids,{'chosen'})
        guard=QuitSaves(w,pending_save_reason=lambda *,retained:w._pending_save_reason(retained=retained),
            defer_quit_for_saves=lambda:w._defer_quit_for_saves())
        w._quit_saves=guard;guard.defer(requested=False)
        self.wait(lambda:KEY in guard.retained())
        self.assertEqual(w._pending_save_reason(retained=guard.retained()),'')
        # A distinct failed RAM review cannot borrow the durable KEY's proof.
        entry=dict(id='kept',native_id='9',native=dict(uuid='00000000-0000-4000-8000-000000000009',active=True),
            path=str(self.kept),canonical=str(self.kept),exists=True,size=self.kept.stat().st_size,
            epoch=analysis.identity(self.kept.stat()),display=dict(title='Kept'))
        approval=rekordbox_removal_plan.selection_approval(w.lib,['kept'],{'kept':entry})
        job=dict(id=str(uuid4()),source=str(w.lib.source),library_id='123',ids=['kept'],error='',approval=approval)
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=OSError('Generated new RAM refusal')):
            self.assertTrue(c.admission.stage(job))
            self.wait(lambda:bool(c.admission.error))
        self.assertIn('Generated new RAM refusal',w._pending_save_reason(retained=(KEY,)))
        self.assertFalse(c.flush_admission());self.assertFalse(w._shutting_down)
        self.assertTrue(c.discard_admission());self.wait(lambda:not c.admission_pending)
        guard.defer(requested=False);self.wait(lambda:KEY in guard.retained())
        self.assertFalse(w._defer_quit_for_saves())
        self.assertEqual(self.source.state(),source_before)
        self.assertEqual(self.source.audio.read_bytes(),audio);self.trash.assert_not_called()
        self.assertIsNot(w.shutdown(),False)
        self.assertEqual(read_state(w._data_file)['settings'][KEY]['error'],'Generated native refusal')


if __name__=='__main__':unittest.main()

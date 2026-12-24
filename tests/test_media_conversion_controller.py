"""Real background lane/queue/ack tests on private TEMP audio and native DBs."""
from copy import deepcopy
from dataclasses import asdict,replace
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest import mock
from uuid import uuid4

from PySide6.QtCore import QObject,QEventLoop,QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from test_media_conversion_store import fixture,UUID
from desktop.media_conversion import MediaConversionController,_load_format_cache,_save_format_cache
from desktop.tag_controller import TagEditController
from soundbox import analysis,media_conversion_store as store,media_conversion_jobs as jobs,shared_imports,imports
from soundbox import rekordbox_cue_store as cues,rekordbox_tags as tags
from soundbox.library import Library,Track
from soundbox.rekordbox_write import WriteProofError,_connect,_rows


class Host(QObject):
    def __init__(self,root,source,audio):
        super().__init__();self.settings={};self.imported={};self.hidden=set();self.removals={}
        self._shutting_down=False;self._state_maintenance=False;self._isolated=True;self._refresh_worker=None
        self.lib=Library({'1':Track('1','Song','',audio.as_uri(),source_uuid=UUID)},[],str(source/'master.db'),
                         source_kind='rekordbox-db',source_library_id='123')
        data=root/'data';data.mkdir();self.state=data/'library.json';self.fail_save=False
        self.tag_controller=TagEditController(data,self,
            loader=self.load_readback)
        self.tag_controller.lib=self.lib;self.tag_controller.verified=True
        self._device_operation_owned=lambda:False;self._prepare_grid_cache=mock.Mock();self._flash_status=mock.Mock()
        self._native_reconcile_source=mock.Mock()
        self._native_pending_changed=mock.Mock()
        self._analysis_queue=[];self._resume_analysis_jobs=mock.Mock()
        self._rebind_playback_path=mock.Mock()
        self.player_bar=SimpleNamespace(current_track=lambda:None,refresh_audio_detail=mock.Mock())
    @staticmethod
    def load_readback(source):
        # This synthetic schema intentionally omits the native reader's optional
        # musical tables. Read its complete current inventory independently.
        conn=_connect(source,readonly=True)
        try:rows=_rows(conn,'djmdContent')
        finally:conn.close()
        tracks={row['ID']:Track(row['ID'],row['Title'] or '','',Path(row['FolderPath']).as_uri(),
            source_uuid=row['UUID'],source_native_id=row['ID']) for row in rows if not row['rb_local_deleted']}
        return Library(tracks,[],str(source),source_kind='rekordbox-db',source_library_id='123')
    def _save_state(self):
        if self.fail_save:return False
        self.state.write_text(json.dumps(dict(settings=self.settings,imported=self.imported)));return True
    def _on_refresh_done(self,library,**_options):
        self.lib=shared_imports.project(library,self.settings.get(shared_imports.BINDINGS,[]),unavailable={})
        imports.inject(self.lib,self.imported,repair_missing=False)
        self.tag_controller.configure(self.lib,True)


class ConversionFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name).resolve()
        self.source,self.audio,schema=fixture(self.root);self.window=Host(self.root,self.source,self.audio)
        import numpy as np
        from test_wave_conversion import wave
        wave(self.audio,np.zeros(44100*2*5,dtype='<f4'))
        for obj,key in ((cues,'_closed'),(tags,'_assert_closed')):self.enterContext(mock.patch.object(obj,key,return_value=None))
        for obj in (cues,tags):self.enterContext(mock.patch.object(obj,'_installed_version',return_value=tags.NATIVE_VERSION))
        self.enterContext(mock.patch('desktop.media_conversion.assert_rekordbox_closed',return_value=None))
        authority=store.ConversionAuthority(str(self.source/'master.db'),'123',schema,'0'*64,True)
        self.writer=store.ConversionStore(authority,self.root/'data')
        self.controller=MediaConversionController(self.window,factory=lambda _:self.writer)
        self.addCleanup(self.cleanup)
    def cleanup(self):
        self.controller.stop();self.window.tag_controller.owner.drain();self.window.deleteLater();self.app.processEvents()
    def wait(self,predicate,*,timeout=30):
        # Native event-loop waiting lets the Python source worker run; repeated
        # QTest.qWait calls can starve cold imports/conversion and ACK delivery.
        loop=QEventLoop();poll=QTimer();limit=QTimer();failure=None
        def check():
            nonlocal failure
            try:
                if predicate():loop.quit()
            except Exception as exc:
                failure=exc;loop.quit()
        poll.setInterval(10);poll.timeout.connect(check)
        limit.setSingleShot(True);limit.timeout.connect(loop.quit)
        poll.start();limit.start(int(timeout*1000))
        try:
            if not predicate():loop.exec()
        finally:poll.stop();limit.stop()
        if failure is not None:raise failure
        self.assertTrue(predicate(),repr(self.controller.pending))

    def cache_compatible_audio(self):
        import numpy as np
        import soundfile as sf
        from soundbox import cdj_compatibility
        sf.write(self.audio,np.zeros((44100*5,2)),44100,subtype='PCM_16')
        facts=cdj_compatibility.inspect(self.audio)
        self.assertEqual(facts['status'],'compatible')
        entries={str(self.audio):dict(epoch=analysis.identity(self.audio.stat()),facts=facts,
                                      tracks=[dict(id='stale-other-library-id',path='/never/open/stale.wav',native=None)])}
        cache=self.root/'data/media-format-cache.json'
        _save_format_cache(cache,str(self.window.lib.source),self.window.lib.source_library_id,entries)
        return cache,entries

    def held_format_scan(self):
        cache,_entries=self.cache_compatible_audio();cache.unlink()
        self.controller.cache={};self.controller._cache_identity=None
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        inspect=self.controller_compatibility_inspect()
        def held(path):
            entered.set()
            if not release.wait(10):raise AssertionError('Private format scan was not released')
            return inspect(path)
        probe=self.enterContext(mock.patch('desktop.media_conversion.compatibility.inspect',side_effect=held))
        self.controller.discover();self.wait(entered.is_set)
        return release,probe

    @staticmethod
    def controller_compatibility_inspect():
        from soundbox import cdj_compatibility
        return cdj_compatibility.inspect

    def check_flac_import(self,*,legacy):
        import numpy as np
        import soundfile as sf
        from desktop.shared_imports import SharedImportController
        from soundbox import shared_imports
        from soundbox.media_probe import read_media_header
        path=self.audio.with_name('new-song.flac');sf.write(path,np.zeros((44100*5,2)),44100,subtype='PCM_24')
        before=path.read_bytes()
        w=self.window;tid='sb-new-flac';track=Track(tid,'New song','',path.as_uri(),imported=True)
        w.lib.tracks_by_id[tid]=track;w.imported[tid]=dict(path=str(path),size=path.stat().st_size,file_bookmark='old',added='keep')
        config=dict(format=store.AUTHORITY_FORMAT,**asdict(self.writer.authority))
        (self.root/'data/rekordbox-media-conversion-authority.json').write_text(json.dumps(config))
        prepared=[]
        class Registration:
            def convert_imports(self,*_args,**_kwargs):return []
            def prepare(self,tracks,**_kwargs):
                header=read_media_header(Path(tracks[0]['path']));prepared.append((tracks[0],header))
                raise RuntimeError('compatible preparation reached')
        controller=SharedImportController(w,registration_factory=lambda _:Registration());self.addCleanup(controller.stop)
        destination=dict(kind='custom',name='Keep my destination')
        w.settings[shared_imports.KEY]=shared_imports.admit([],w.lib,[track],destination,{})
        with mock.patch('desktop.shared_imports.assert_rekordbox_closed',return_value=None):
            controller.schedule();self.wait(lambda:bool(prepared) and not w.tag_controller.owned)
        if not legacy:
            self.assertEqual(path.read_bytes(),before)
            self.assertFalse(path.with_suffix('.wav').exists())
            self.assertEqual(w.imported[tid]['file_bookmark'],'old')
            self.assertEqual(w.settings[shared_imports.KEY][0]['destination'],destination)
            self.assertEqual(prepared[0][0]['path'],str(path))
            self.assertEqual(prepared[0][1].family,'flac')
            w._rebind_playback_path.assert_not_called()
            return
        target=path.with_suffix('.wav');self.assertEqual(w.imported[tid]['path'],str(target));self.assertNotIn('file_bookmark',w.imported[tid])
        self.assertEqual(w.settings[shared_imports.KEY][0]['destination'],destination)
        self.assertEqual(prepared[0][0]['path'],str(target));self.assertEqual(prepared[0][1].bits,24)
        self.assertFalse(path.exists());self.assertEqual(w.lib.tracks_by_id[tid].path,target)
        w._rebind_playback_path.assert_called_once_with(tid,str(path),str(target),previous=(
            (str(w.lib.source),w.lib.source_kind,w.lib.source_library_id),
            (tid,tid,'',str(path),str(path),'')))
        self.assertEqual(json.loads(w.state.read_text())['imported'][tid]['path'],str(target))



class CollectionPreservation(ConversionFixture):
    def test_float_scan_and_queued_job_leave_source_untouched(self):
        before=self.audio.read_bytes()
        self.controller.discover()
        self.wait(lambda:self.controller._cache_identity is not None and not self.controller.tasks.pending)
        self.assertFalse(self.controller.pending)
        job=dict(id=str(uuid4()),source=str(self.source/'master.db'),library_id='123',
                 path=str(self.audio),ids=['1'],native=[dict(id='1',uuid=UUID)],error='')
        self.window.settings[jobs.KEY]=[job]
        self.controller.pump()
        self.wait(lambda:not self.controller.pending and not self.window.tag_controller.owned)
        self.assertFalse(self.writer._folder(job['id']).exists())
        self.assertEqual(self.audio.read_bytes(),before)

    def test_background_scan_skips_full_scale_high_rate_extended_pcm(self):
        import numpy as np
        import soundfile as sf
        sf.write(self.audio,np.tile([[-1.,1.]],(96000,1)),96000,format='WAVEX',subtype='PCM_24')
        before=self.audio.read_bytes()
        self.controller.discover()
        self.wait(lambda:self.controller._cache_identity is not None and not self.controller.tasks.pending)
        self.assertFalse(self.controller.pending)
        self.assertEqual(self.audio.read_bytes(),before)
        self.writer.convert(self.audio,str(uuid4()),resume_only=True)
        self.assertEqual(self.audio.read_bytes(),before)

    def test_new_flac_keeps_path_bookmark_and_destination_before_native_registration(self):
        self.check_flac_import(legacy=False)


class BackgroundConversion(ConversionFixture):
    """Exercise the historical writer and its recovery/ACK oracles on TEMP libraries."""
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(store.compatibility,'COLLECTION_RECOVERY_ONLY',False))

    def test_foreign_head_and_reused_detection_id_do_not_starve_current_conversion(self):
        from soundbox import analysis_jobs
        w=self.window
        foreign=dict(id=str(uuid4()),source=str(self.root/'foreign/master.db'),library_id='other',
            path=str(self.root/'foreign.wav'),ids=['1'],native=[],error='')
        original=deepcopy(foreign);w.settings[jobs.KEY]=[foreign]
        detection=analysis_jobs.admit([],w.lib,list(w.lib.tracks_by_id.values()),{'bpm':True})
        w.settings[analysis_jobs.KEY]=[{**detection[0],'source':foreign['source'],'library_id':foreign['library_id']}]
        before=deepcopy(w.settings[analysis_jobs.KEY]);self.assertTrue(w._save_state())
        self.controller.discover();self.wait(lambda:len(self.controller.pending)==1 and bool(w.settings.get(jobs.DONE)))
        self.assertEqual(self.controller.pending,[original])
        self.assertEqual(w.settings[analysis_jobs.KEY],before)
        self.assertEqual(json.loads(w.state.read_bytes())['settings'][jobs.KEY],[original])
        self.controller.pump();self.assertFalse(self.controller.active)
        self.assertEqual(self.controller.pending,[original])

    def test_foreign_receipt_error_is_not_cleared_by_selected_scan_and_global_path_stays_owned(self):
        self.cache_compatible_audio();w=self.window
        foreign=dict(id=str(uuid4()),source=str(self.root/'foreign/master.db'),library_id='other',
            path=str(self.audio),ids=['1'],native=[],error='Foreign locator still pending')
        folder=self.root/'data/media-conversion-originals'/foreign['id'];folder.mkdir(parents=True)
        (folder/'receipt.json').write_text('{}')
        w.settings[jobs.KEY]=[foreign];before=deepcopy(foreign);self.assertTrue(w._save_state())
        self.controller.discover();self.wait(lambda:self.controller._cache_identity is not None and not self.controller.tasks.pending)
        self.assertEqual(self.controller.pending,[before])
        with self.assertRaises(ValueError):jobs.validate([foreign,{**foreign,'id':str(uuid4())}])
        with self.assertRaises(ValueError):jobs.validate([foreign,{**foreign,'path':str(self.root/'different.wav')}])

    def test_foreign_output_owner_refuses_shared_path_but_disjoint_selected_work_progresses(self):
        w=self.window
        foreign=dict(id=str(uuid4()),source=str(self.root/'foreign/master.db'),library_id='other',
            path=str(self.audio.with_suffix('.flac')),ids=['1'],native=[],error='')
        w.settings[jobs.KEY]=[foreign];before=deepcopy(foreign)
        with mock.patch.object(self.writer,'convert',wraps=self.writer.convert) as convert:
            self.controller.discover();self.wait(lambda:self.controller._cache_identity is not None and not self.controller.tasks.pending)
            self.controller.pump();self.assertEqual(self.controller.pending,[before]);convert.assert_not_called()
            other=self.audio.with_name('disjoint.wav');other.write_bytes(self.audio.read_bytes())
            w.lib.tracks_by_id['2']=replace(w.lib.tracks_by_id['1'],track_id='2',location_uri=other.as_uri(),source_uuid='')
            self.controller.discover();self.wait(lambda:bool(w.settings.get(jobs.DONE)))
            self.assertEqual(convert.call_count,1);self.assertEqual(convert.call_args.args[0],str(other))
        self.assertEqual(self.controller.pending,[before])

    def test_overlap_attention_waits_for_maintenance_publication_and_source_owner(self):
        w=self.window
        current=dict(id=str(uuid4()),source=str(w.lib.source),library_id=w.lib.source_library_id,
            path=str(self.audio),ids=['1'],native=[],error='')
        foreign={**current,'id':str(uuid4()),'source':str(self.root/'foreign/master.db'),
            'library_id':'foreign','path':str(self.audio.with_suffix('.flac'))}
        queue=[foreign,current];w.settings[jobs.KEY]=queue;before=deepcopy(queue)
        for owner,field,value in ((w,'_state_maintenance',True),(w,'_state_publication',True),
                (w,'_refresh_worker',object()),(w.tag_controller,'_state_commit_token',object()),
                (w.tag_controller,'busy',True),(w.tag_controller,'verified',False)):
            with self.subTest(field=field),mock.patch.object(owner,field,value,create=True),mock.patch.object(w,'_save_state') as save:
                self.controller.pump();self.assertIs(w.settings[jobs.KEY],queue)
                self.assertEqual(queue,before);save.assert_not_called()
        self.controller.pump();self.assertIn('overlaps another library',self.controller.pending[1]['error'])
        self.assertEqual(self.controller.pending[0],foreign)

    def test_metadata_replacement_accepts_one_in_flight_scan_without_restarting_inventory(self):
        release,probe=self.held_format_scan();w=self.window;previous=w.lib
        incoming=replace(previous,tracks_by_id={'1':replace(previous.tracks_by_id['1'],name='Saved title',artist='Saved artist')})
        self.assertTrue(self.controller.rebind_prepared_library(previous,incoming))
        w.lib=incoming
        with mock.patch.object(self.controller,'discover',side_effect=AssertionError('Metadata restarted the format scan')):
            release.set();self.wait(lambda:self.controller._cache_identity is not None and not self.controller.tasks.pending)
        self.assertEqual(probe.call_count,1)
        self.assertEqual(self.controller.facts('1')['facts']['sample_rate'],44100)
        self.assertEqual(w.lib.tracks_by_id['1'].name,'Saved title')
        self.assertEqual(self.controller.facts('1')['epoch'],analysis.identity(self.audio.stat()))
        self.assertFalse(self.controller.pending)

    def test_prepared_facts_rebind_without_track_traversal_file_access_or_fact_copy(self):
        self.cache_compatible_audio();self.controller.discover()
        self.wait(lambda:self.controller._cache_identity is not None and not self.controller.tasks.pending)
        previous=self.window.lib;facts=previous.media_facts
        class ReadyInventory(dict):
            def values(self):raise AssertionError('Prepared handoff traversed the library')
            def items(self):raise AssertionError('Prepared handoff traversed the library')
        incoming=replace(previous,tracks_by_id=ReadyInventory(previous.tracks_by_id))
        with mock.patch.object(Path,'stat',side_effect=AssertionError('Prepared handoff touched media')):
            self.assertTrue(self.controller.rebind_prepared_library(previous,incoming))
        self.assertIs(incoming.media_facts,facts)
        self.window.lib=incoming
        self.assertEqual(self.controller.facts('1')['path'],str(self.audio))

    def test_changed_media_native_inventory_or_visibility_rejects_in_flight_scan(self):
        baseline=self.window.lib
        for changed in ('path','size','native','source','added','hidden','removal'):
            with self.subTest(changed=changed):
                self.window.lib=replace(baseline,tracks_by_id={tid:replace(track) for tid,track in baseline.tracks_by_id.items()})
                self.window.hidden=set();self.window.removals={}
                release,_probe=self.held_format_scan();current=self.window.lib
                if changed=='path':current.tracks_by_id['1'].location_uri=self.audio.with_name('elsewhere.wav').as_uri()
                elif changed=='size':current.tracks_by_id['1'].size+=1
                elif changed=='native':current.tracks_by_id['1'].source_native_id='99'
                elif changed=='source':current.source=str(self.source/'other.db')
                elif changed=='added':current.tracks_by_id['new']=replace(current.tracks_by_id['1'],track_id='new')
                elif changed=='hidden':self.window.hidden.add('1')
                else:self.window.removals={'playlist':{'1':'saved'}}
                with mock.patch.object(self.controller,'discover') as restart:
                    release.set();self.wait(lambda:not self.controller.tasks.pending)
                restart.assert_called_once_with()
                self.assertIsNone(self.controller._cache_identity)
                self.assertFalse(self.controller.pending)

    def test_visibility_and_source_changes_drop_prepared_format_hints(self):
        self.cache_compatible_audio();self.controller.discover()
        self.wait(lambda:self.controller._cache_identity is not None and not self.controller.tasks.pending)
        previous=self.window.lib
        for changed in ('hidden','removal','source'):
            with self.subTest(changed=changed):
                self.window.hidden={'1'} if changed=='hidden' else set()
                self.window.removals={'playlist':{'1':'saved'}} if changed=='removal' else {}
                incoming=replace(previous,source=str(self.source/'other.db') if changed=='source' else previous.source)
                self.assertFalse(self.controller.rebind_prepared_library(previous,incoming))
                self.assertEqual(incoming.media_facts,{})

    def test_persisted_technical_cache_reuses_exact_source_epoch_and_rebinds_current_tracks(self):
        cache,entries=self.cache_compatible_audio();w=self.window
        audio_sha=hashlib.sha256(self.audio.read_bytes()).hexdigest();database_sha=hashlib.sha256((self.source/'master.db').read_bytes()).hexdigest()
        with mock.patch('desktop.media_conversion.compatibility.inspect',side_effect=AssertionError('unchanged header reread')), \
                mock.patch.object(self.writer,'convert') as convert, \
                mock.patch.object(w,'_save_state',wraps=w._save_state) as save:
            self.controller.discover();self.wait(lambda:self.controller._cache_identity is not None)
            self.assertEqual(self.controller.facts('1')['facts'],entries[str(self.audio)]['facts'])
            self.assertEqual(set(w.lib.media_facts),{'1'})
            self.assertEqual(self.controller.cache[str(self.audio)]['tracks'][0]['id'],'1')
            convert.assert_not_called();save.assert_not_called()
        self.assertEqual(hashlib.sha256(self.audio.read_bytes()).hexdigest(),audio_sha)
        self.assertEqual(hashlib.sha256((self.source/'master.db').read_bytes()).hexdigest(),database_sha)
        self.assertEqual(w.settings,{})
        self.assertEqual(_load_format_cache(cache,str(w.lib.source),'other-library'),{})

    def test_each_epoch_field_and_changed_cache_bytes_force_header_reinspection(self):
        from soundbox import cdj_compatibility
        inspect=cdj_compatibility.inspect
        for field in range(5):
            cache,entries=self.cache_compatible_audio();entries[str(self.audio)]['epoch'][field]+=1
            _save_format_cache(cache,str(self.window.lib.source),self.window.lib.source_library_id,entries)
            self.controller.cache={};self.controller._cache_identity=None
            with mock.patch('desktop.media_conversion.compatibility.inspect',side_effect=inspect) as probe:
                self.controller.discover();self.wait(lambda:self.controller._cache_identity is not None)
                self.assertEqual(probe.call_count,1,field)
        cache,entries=self.cache_compatible_audio();body=json.loads(cache.read_bytes())
        body['entries'][str(self.audio)]['facts']['sample_rate']=48000;cache.write_text(json.dumps(body))
        self.controller.cache={};self.controller._cache_identity=None
        with mock.patch('desktop.media_conversion.compatibility.inspect',side_effect=inspect) as probe:
            self.controller.discover();self.wait(lambda:self.controller._cache_identity is not None)
            self.assertEqual(probe.call_count,1)
            self.assertEqual(self.controller.facts('1')['facts']['sample_rate'],44100)

    def test_dataless_file_stays_deferred_even_with_a_matching_compatible_cache(self):
        self.cache_compatible_audio();original=Path.stat;audio=self.audio
        def placeholder(path,*args,**kwargs):
            info=original(path,*args,**kwargs)
            if path!=audio:return info
            return SimpleNamespace(st_dev=info.st_dev,st_ino=info.st_ino,st_size=info.st_size,
                st_mtime_ns=info.st_mtime_ns,st_ctime_ns=info.st_ctime_ns,st_flags=0x40000000)
        with mock.patch.object(Path,'stat',placeholder), \
                mock.patch('desktop.media_conversion.compatibility.inspect',side_effect=AssertionError('placeholder opened')):
            self.controller.discover();self.wait(lambda:self.controller._cache_identity is not None)
            self.assertEqual(self.controller.cache[str(self.audio)]['facts']['status'],'deferred')
            self.assertEqual(self.window.lib.media_facts,{})

    def test_invalid_or_foreign_cache_and_cache_write_failure_do_not_block_current_facts(self):
        cache,entries=self.cache_compatible_audio();w=self.window
        for source,library in ((str(w.lib.source)+'-foreign',w.lib.source_library_id),(str(w.lib.source),'foreign')):
            _save_format_cache(cache,source,library,entries)
            self.assertEqual(_load_format_cache(cache,str(w.lib.source),w.lib.source_library_id),{})
        cache.write_text('{broken')
        self.assertEqual(_load_format_cache(cache,str(w.lib.source),w.lib.source_library_id),{})
        with mock.patch('desktop.media_conversion.atomic_bytes',side_effect=OSError('cache disk unavailable')), \
                self.assertLogs('soundbox',level='WARNING'):
            self.controller.discover();self.wait(lambda:self.controller._cache_identity is not None)
        self.assertEqual(self.controller.facts('1')['facts']['sample_rate'],44100)
        self.assertEqual(w.settings,{})

    def test_queue_precedes_admission_and_latest_manual_grid_cue_and_curation_survive_conversion(self):
        w=self.window;key=analysis.result_key(self.audio);raw=self.audio.read_bytes();before_db=(self.source/'master.db').read_bytes()
        record=dict(engine=analysis.ENGINE,path=str(self.audio),epoch=analysis.identity(self.audio.stat()),size=len(raw),
                    sha256=hashlib.sha256(raw).hexdigest(),duration=5,bpm=120,key='8A',first_cue=None,
                    beats=[[1,0,120],[2,500,120],[3,1000,120]])
        w.settings['analysis_results']={key:record};w.imported['1']=dict(path=str(self.audio),size=len(raw),added='keep')
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        original=self.writer.convert
        def held(*args,**kwargs):entered.set();release.wait(5);return original(*args,**kwargs)
        with mock.patch.object(self.writer,'convert',side_effect=held):
            self.controller.discover();self.wait(entered.is_set)
            persisted=json.loads(w.state.read_text());self.assertEqual(len(persisted['settings'][jobs.KEY]),1)
            self.assertEqual(self.audio.read_bytes(),raw)
            latest=w.settings['analysis_results'][key]
            latest['grid_draft']=dict(origin='manual',base_sha256=record['sha256'],revision=2,bpm=120,
                                      beats=[[1,1,120],[2,501,120]])
            latest['cue_draft']=dict(origin='manual',base_sha256=record['sha256'],revision=3,
                                     cues=[dict(kind='hot',slot=0,position_ms=25,type='single',end_ms=-1,label='')])
            grid=deepcopy(latest['grid_draft']['beats']);cue=deepcopy(latest['cue_draft']['cues'])
            w.settings['new_user_preference']='keep';w._save_state();release.set()
            self.wait(lambda:not self.controller.pending and not w.tag_controller.owned)
        after=w.settings['analysis_results'][key]
        self.assertEqual(after['grid_draft']['beats'],grid);self.assertEqual(after['cue_draft']['cues'],cue)
        self.assertEqual((after['bpm'],after['key'],after['beats']),(120,'8A',record['beats']))
        self.assertEqual(w.settings['new_user_preference'],'keep');self.assertEqual(w.imported['1']['added'],'keep')
        self.assertEqual(w.imported['1']['size'],self.audio.stat().st_size)
        self.assertEqual((self.source/'master.db').read_bytes(),before_db)
        self.assertEqual(json.loads(w.state.read_text())['settings']['analysis_results'][key],after)

    def test_queue_save_failure_never_admits_a_conversion(self):
        raw=self.audio.read_bytes();self.window.fail_save=True
        with mock.patch.object(self.writer,'convert') as convert:
            self.controller.discover();self.wait(lambda:self.window._flash_status.called)
            self.assertFalse(self.controller.pending);self.assertEqual(self.audio.read_bytes(),raw);convert.assert_not_called()

    def test_native_app_open_defers_without_error_then_uses_the_same_durable_intent(self):
        with mock.patch('desktop.media_conversion.assert_rekordbox_closed',side_effect=WriteProofError('Close rekordbox and its background agent before editing')):
            self.controller.discover();self.wait(lambda:bool(self.controller.pending));job=deepcopy(self.controller.pending[0])
            QTest.qWait(1200);self.assertEqual(self.controller.pending[0],job)
            self.assertEqual(self.controller.cache[str(self.audio)]['facts']['status'],'convert')
        self.controller.pump();self.wait(lambda:not self.controller.pending and not self.window.tag_controller.owned)
        self.assertEqual(self.window.settings[jobs.DONE][str(self.audio)]['operation_id'],job['id'])

    def test_new_high_rate_wave_becomes_compatible_before_registration_preparation(self):
        import numpy as np
        import soundfile as sf
        from desktop.shared_imports import SharedImportController
        from soundbox import shared_imports
        from soundbox.media_probe import read_media_header
        sf.write(self.audio,np.zeros((96000*5,2)),96000,subtype='FLOAT')
        w=self.window;w._native_pending_changed=mock.Mock();w._analysis_worker=None
        w.imported['1']=dict(path=str(self.audio),size=self.audio.stat().st_size,added='keep')
        config=dict(format=store.AUTHORITY_FORMAT,**asdict(self.writer.authority))
        (self.root/'data/rekordbox-media-conversion-authority.json').write_text(json.dumps(config))
        prepared=[];saved=[]
        original_save=w._save_state
        def save():
            saved.append(deepcopy(w.settings));return original_save()
        w._save_state=save
        class Registration:
            def convert_imports(self,*_args,**_kwargs):return []
            def prepare(self,tracks,**_kwargs):
                header=read_media_header(Path(tracks[0]['path']))
                prepared.append((header.bits,header.sample_rate,tracks[0]['sha256']))
                raise RuntimeError('compatible preparation reached')
        controller=SharedImportController(w,registration_factory=lambda _:Registration())
        self.addCleanup(controller.stop)
        w.settings[shared_imports.KEY]=shared_imports.admit([],w.lib,[w.lib.tracks_by_id['1']],dict(kind='collection'),{})
        with mock.patch('desktop.shared_imports.assert_rekordbox_closed',return_value=None):
            # Real encrypted recovery/identity proofs take ~25s in isolation;
            # leave room for the other required release workers' CPU demand.
            controller.schedule();self.wait(lambda:bool(prepared) and not w.tag_controller.owned,timeout=60)
        self.assertEqual(prepared[0][:2],(24,48000))
        self.assertTrue(any(state.get(shared_imports.KEY) and state[shared_imports.KEY][0].get('media_ready')
            and state[shared_imports.KEY][0]['request'] is None for state in saved))
        self.assertFalse(w.settings.get('analysis_results'))
        receipt=w.settings[jobs.DONE][str(self.audio)]
        self.assertEqual(prepared[0][2],receipt['after_sha256'])
        self.assertEqual(w.imported['1']['size'],self.audio.stat().st_size)

    def test_legacy_flac_rebinds_path_bookmark_and_destination_before_native_registration(self):
        self.check_flac_import(legacy=True)

    def registered_flac_binding(self,*,refuse_ack=False,alias=False):
        import numpy as np
        import soundfile as sf
        from soundbox import rekordbox_locator_store as locator,shared_imports
        from soundbox.native_identity import Binding
        from soundbox.rekordbox_write import _connect
        from soundbox.state_repository import StateRepository
        path=self.audio.with_name('registered.flac')
        sf.write(path,np.zeros((44100,2)),44100,subtype='PCM_24')
        raw=str(path)
        if alias:
            directory=self.root/'native-alias';directory.symlink_to(path.parent,target_is_directory=True)
            raw=str(directory/path.name)
        conn=_connect(self.source/'master.db')
        try:
            columns={r[1] for r in conn.execute('PRAGMA table_info(djmdContent)')}
            for name in ('FileNameL','rb_file_id','usn','rb_local_synced','rb_local_usn','updated_at'):
                if name not in columns:conn.execute('ALTER TABLE djmdContent ADD COLUMN '+name+' TEXT')
            conn.execute("UPDATE djmdContent SET FolderPath=?,FileType=5,FileNameL=?,rb_local_synced=0 WHERE ID='1'",
                         (raw,path.name))
            schema=tags._schema(conn)
        finally:conn.close()
        self.writer=store.ConversionStore(store.ConversionAuthority(str(self.source/'master.db'),
            '123',schema,'0'*64,True),self.root/'data')
        authority=locator.LocatorAuthority(str(self.source/'master.db'),'123',schema,'1'*64,('1',))
        (self.root/'data/rekordbox-media-locator-authority.json').write_text(json.dumps(
            dict(format=locator.AUTHORITY_FORMAT,**asdict(authority))))
        w=self.window;tid='sb-registered';track=replace(w.lib.tracks_by_id['1'],track_id=tid,
            source_native_id='1',location_uri=path.as_uri(),source_native_path=raw if alias else '')
        w.lib.tracks_by_id={tid:track}
        binding=asdict(Binding(tid,str(w.lib.source),'123','1',UUID,str(path),raw if alias else ''))
        w.settings[shared_imports.BINDINGS]=[binding]
        w.imported[tid]=dict(path=str(path),size=path.stat().st_size,file_bookmark='old',added='keep')
        repository=StateRepository(w.state);refused=[]
        def save():
            if refuse_ack and not refused and w.settings[shared_imports.BINDINGS][0]['canonical']!=str(path):
                refused.append(True);return False
            repository.save(dict(settings=w.settings,imported=w.imported));return True
        w._save_state=save;self.assertTrue(w._save_state())
        return path,binding,repository,refused

    def seed_pending_metadata(self,binding):
        from soundbox import alias_intents,metadata_provenance,source_truth
        w=self.window;tid=binding['local_id'];raw=binding['native_path'] or binding['canonical']
        scope=dict(source=binding['source'],kind='rekordbox-db',library_id=binding['library_id'])
        origin=dict(scope=scope,local_id=tid,native_id=binding['native_id'],uuid=binding['native_uuid'],path=raw,
            automatic='Original artist',native_artist='',automatic_title='Original title',native_title='Song',title_shield='')
        origin=metadata_provenance.seed(origin,title='Song',artist='',display_artist='Original artist')
        origin=metadata_provenance.edit(origin,('title','artist'))
        w.settings[alias_intents.ORIGINS]={alias_intents.key(scope,origin):origin}
        w.settings[jobs.METADATA]=[dict(id='1'*32,source=scope['source'],library_id=scope['library_id'],local_id=tid,
            native_id=binding['native_id'],track_uuid=binding['native_uuid'],path=raw,field='title',value='Newest title',
            request=None,retry=False,error='',curation=metadata_provenance.snapshot(origin,'title',{tid:'Newest title'}))]
        w.settings[source_truth.CURATION]=dict(format=source_truth._FORMAT,active=dict(scope=scope,
            pins={tid:dict(native_id=binding['native_id'],uuid=binding['native_uuid'],path=raw)},unbound=[],
            playlist_pins={},unbound_playlists=[]),partitions={})
        self.assertTrue(w._save_state())
        return origin

    def generation_controller(self):
        from desktop.metadata_controller import MetadataController
        w=self.window;w.media_controller=self.controller
        w.titles={};w.overrides={};w.aliases={};w._title_junk=lambda:None
        w._build_artist_registry=mock.Mock();w._invalidate_rows=mock.Mock()
        self.enterContext(mock.patch.object(MetadataController,'schedule'))
        controller=MetadataController(w,store_factory=lambda _:None);w.metadata_controller=controller
        self.addCleanup(controller.stop)
        return controller

    def check_generation_during_conversion(self,*,policy=False):
        from soundbox import alias_intents,source_truth
        self.registered_flac_binding();w=self.window;metadata=self.generation_controller()
        def gesture():
            return metadata.change_title_policy({'title_words':['Unused Policy Marker']}) if policy else metadata.change_alias('Unused Artist','Another Artist')
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set);convert=self.writer.convert
        def held(*args,**kwargs):
            entered.set()
            if not release.wait(10):raise AssertionError('Held conversion was not released')
            return convert(*args,**kwargs)
        with mock.patch.object(self.writer,'convert',side_effect=held):
            self.controller.discover();self.wait(entered.is_set)
            settings=w.settings;aliases=w.aliases
            try:
                self.assertFalse(gesture())
                self.assertIs(w.settings,settings);self.assertIs(w.aliases,aliases)
                self.assertNotIn(alias_intents.NEXT,w.settings)
            finally:release.set()
            self.wait(lambda:not self.controller.pending and not w.tag_controller.owned)
        self.assertTrue(gesture())
        metadata._resume_alias_build()
        self.wait(lambda:w.settings[alias_intents.NEXT]['state']=='ready' and not metadata.tasks.pending)
        self.assertTrue(metadata._promote_alias())
        self.assertEqual(w.settings[source_truth.MIGRATION]['order'],[])
        self.assertEqual(w.settings[source_truth.MIGRATION]['unresolved'],[])
        self.assertFalse(metadata.pending)

    def test_held_conversion_refuses_new_alias_generation_before_admission_then_retry_drains(self):
        self.check_generation_during_conversion()

    def test_held_conversion_refuses_new_cleanup_policy_before_admission_then_retry_drains(self):
        self.check_generation_during_conversion(policy=True)

    def test_failed_conversion_ack_retains_generation_and_native_dispatch_fences_but_accepts_newer_fifo_edit(self):
        from soundbox import alias_intents
        path,binding,repository,_refused=self.registered_flac_binding(refuse_ack=True)
        w=self.window;metadata=self.generation_controller()
        self.controller.discover()
        self.wait(lambda:self.controller.pending and self.controller.pending[0]['error'] and not w.tag_controller.owned)
        before=w.settings;aliases=w.aliases
        self.assertFalse(metadata.change_alias('Unused Artist','Other Artist'))
        self.assertIs(w.settings,before);self.assertIs(w.aliases,aliases);self.assertNotIn(alias_intents.NEXT,w.settings)
        self.assertTrue(metadata.enqueue(binding['local_id'],{'title':'Newest title during ACK retry'}))
        pending=deepcopy(metadata.pending)
        metadata.pump()
        self.assertEqual(metadata.pending,pending)
        self.assertIsNone(metadata.pending[0]['request']);self.assertFalse(w.tag_controller.owned)
        job=self.controller.pending[0];w.settings[jobs.KEY]=[{**job,'error':''}];self.assertTrue(w._save_state())
        self.controller.schedule();self.wait(lambda:not self.controller.pending and not w.tag_controller.owned)
        self.assertEqual(metadata.pending,[{**pending[0],'path':str(path.with_suffix('.wav'))}])
        self.assertEqual(repository.load()['settings'][jobs.METADATA],metadata.pending)

    def test_unstarted_failed_policy_observation_prepares_before_artist_gestures(self):
        from uuid import uuid4
        path,binding,_repository,_refused=self.registered_flac_binding()
        w=self.window;metadata=self.generation_controller()
        w.settings[jobs.KEY]=[dict(id=str(uuid4()),source=str(w.lib.source),library_id='123',path=str(path),
            ids=[binding['local_id']],native=[dict(id='1',uuid=UUID)],error='Unsupported policy before any file change')]
        self.assertTrue(w._save_state())
        self.controller.schedule()
        self.wait(lambda:self.controller.path_changes.observed is not None and not w.tag_controller.owned)
        self.assertTrue(metadata.change_alias('Unused Artist','Other Artist'))

    def test_transition_observation_covers_more_than_256_failed_jobs_in_one_prepared_snapshot(self):
        from uuid import uuid4
        self.registered_flac_binding();w=self.window;metadata=self.generation_controller()
        w.settings[jobs.KEY]=[dict(id=str(uuid4()),source=str(w.lib.source),library_id='123',
            path=str(self.audio.parent/f'unstarted-{n}.flac'),ids=[f'local-{n}'],native=[dict(id='1',uuid=UUID)],
            error='Unsupported before any file change') for n in range(257)]
        self.assertTrue(w._save_state());self.controller.schedule()
        self.wait(lambda:self.controller.path_changes.observed is not None and not w.tag_controller.owned)
        self.assertFalse(self.controller.path_changes.observed[2])
        self.assertTrue(metadata.change_alias('Unused Artist','Other Artist'))

    def test_readonly_transition_observation_waits_through_maintenance_publication_and_shutdown(self):
        from uuid import uuid4
        path,binding,_repository,_refused=self.registered_flac_binding()
        w=self.window
        w.settings[jobs.KEY]=[dict(id=str(uuid4()),source=str(w.lib.source),library_id='123',path=str(path),
            ids=[binding['local_id']],native=[dict(id='1',uuid=UUID)],error='No physical transition')]
        for flag in ('_state_maintenance','_state_publication','_shutting_down'):
            with self.subTest(flag=flag),mock.patch.object(w.tag_controller,'run_media_job') as admission:
                setattr(w,flag,True)
                try:
                    self.assertTrue(self.controller.path_change_pending())
                    self.controller._prepare_path_observation();admission.assert_not_called()
                finally:setattr(w,flag,False)
        self.controller._prepare_path_observation()
        self.wait(lambda:self.controller.path_changes.observed is not None and not w.tag_controller.owned)
        self.assertFalse(self.controller.path_change_pending())

    def test_staged_ack_queue_removal_keeps_its_transition_reservation_until_save_returns(self):
        from soundbox import shared_imports,alias_intents
        path,binding,_repository,_refused=self.registered_flac_binding()
        w=self.window;metadata=self.generation_controller();save=w._save_state;attempts=[]
        def reentrant_save():
            if w.settings[shared_imports.BINDINGS][0]['canonical']==str(path.with_suffix('.wav')) and not attempts:
                self.assertFalse(w.settings[jobs.KEY])
                attempts.append(metadata.change_alias('Unused Artist','Other Artist'))
                self.assertNotIn(alias_intents.NEXT,w.settings)
            return save()
        w._save_state=reentrant_save
        self.controller.discover();self.wait(lambda:bool(attempts) and not self.controller.pending and not w.tag_controller.owned)
        self.assertEqual(attempts,[False])

    def test_inflight_derived_worker_keeps_dirty_row_until_native_path_transition_ack(self):
        from soundbox import alias_intents,metadata as names,metadata_provenance
        path,binding,_repository,_refused=self.registered_flac_binding()
        w=self.window;metadata=self.generation_controller();tid=binding['local_id']
        w.lib.tracks_by_id[tid].name='Artist - Song (Original Mix)'
        # Conversion now publishes an independent readback. Keep the fixture's
        # actual native title equal to the observed title being derived.
        conn=_connect(self.source/'master.db')
        try:conn.execute("UPDATE djmdContent SET Title=? WHERE ID='1'",(w.lib.tracks_by_id[tid].name,))
        finally:conn.close()
        context=tuple(names.freeze_registry(names.build_registry(['Artist'],['Artist'],{})) for _ in range(2))
        derived=threading.Event();release_derived=threading.Event();converting=threading.Event();release_conversion=threading.Event()
        self.addCleanup(release_derived.set);self.addCleanup(release_conversion.set)
        derive=metadata_provenance.derive;convert=self.writer.convert
        def held_derive(*args,**kwargs):
            result=derive(*args,**kwargs);derived.set()
            if not release_derived.wait(10):raise AssertionError('Held derivation not released')
            return result
        def held_conversion(*args,**kwargs):
            converting.set()
            if not release_conversion.wait(10):raise AssertionError('Held conversion not released')
            return convert(*args,**kwargs)
        with mock.patch.object(metadata_provenance,'derive',side_effect=held_derive),mock.patch.object(self.writer,'convert',side_effect=held_conversion):
            self.assertTrue(metadata.publish_derived(w.lib,changed_ids=[tid],context=context))
            self.assertTrue(metadata._resume_derived());self.wait(derived.is_set)
            self.controller.discover();self.wait(converting.is_set)
            release_derived.set();self.wait(lambda:not metadata.tasks.pending)
            self.assertNotIn(alias_intents.NEXT,w.settings);self.assertIn(tid,metadata._derived_dirty)
            release_conversion.set();self.wait(lambda:not self.controller.pending and not w.tag_controller.owned)
        self.assertTrue(metadata._resume_derived());self.wait(lambda:not metadata.tasks.pending)
        self.assertTrue(w.settings[alias_intents.TARGETS])
        self.assertTrue(all(row['path']==str(path.with_suffix('.wav')) for row in w.settings[alias_intents.TARGETS].values()))

    def test_actual_storage_obstruction_retains_latest_metadata_and_restart_replays_unacknowledged_locator(self):
        from soundbox import shared_imports,rekordbox_locator_store as locator
        from soundbox.rekordbox_write import _connect
        from soundbox.state_repository import StateRepository
        path,binding,repository,_refused=self.registered_flac_binding(alias=True)
        self.seed_pending_metadata(binding);w=self.window;errors=[]
        def save():
            try:repository.save(dict(settings=w.settings,imported=w.imported));return True
            except OSError as error:errors.append(str(error));return False
        w._save_state=save;entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        convert=self.writer.convert
        def held(*args,**kwargs):
            entered.set()
            if not release.wait(10):raise AssertionError('Held conversion not released')
            return convert(*args,**kwargs)
        with mock.patch.object(self.writer,'convert',side_effect=held):
            self.controller.discover();self.wait(entered.is_set)
            w.settings[jobs.METADATA][0]['value']='Latest durable title before storage failure'
            self.assertTrue(w._save_state());before=repository.load();manifest=w.state.read_bytes()
            obstruction=repository.area.journal;obstruction.write_bytes(b'Generated non-directory state obstruction')
            release.set();self.wait(lambda:self.controller.pending and self.controller.pending[0]['error'] and not w.tag_controller.owned)
        self.assertTrue(errors);self.assertEqual(w.state.read_bytes(),manifest)
        self.assertTrue(path.with_suffix('.wav').is_file());self.assertFalse(path.exists())
        self.assertEqual(obstruction.read_bytes(),b'Generated non-directory state obstruction')
        obstruction.unlink()  # Remove only the generated failure, then reopen durable state.
        reopened=StateRepository(w.state);saved=reopened.load();self.assertEqual(saved,before)
        w.settings=saved['settings'];w.imported=saved['imported']
        conn=_connect(self.source/'master.db',readonly=True)
        try:row=locator.encoded_row(conn,'djmdContent','1')
        finally:conn.close()
        fresh=Library({'1':Track('1',row['Title'],'',Path(row['FolderPath']).as_uri(),source_uuid=UUID)},[],
            str(w.lib.source),source_kind='rekordbox-db',source_library_id='123')
        unavailable={};w.lib=shared_imports.project(fresh,w.settings[shared_imports.BINDINGS],unavailable=unavailable)
        self.assertIn(binding['local_id'],unavailable)
        w.tag_controller.lib=w.lib;self.controller.stop()
        self.controller=MediaConversionController(w,factory=lambda _:store.ConversionStore(self.writer.authority,self.root/'data'))
        self.controller.schedule();self.wait(lambda:not self.controller.pending and not w.tag_controller.owned)
        final=reopened.load();target=str(path.with_suffix('.wav'))
        self.assertEqual(final['settings'][jobs.METADATA][0]['path'],target)
        self.assertEqual(final['settings'][jobs.METADATA][0]['value'],'Latest durable title before storage failure')
        self.assertEqual(final['settings'][shared_imports.BINDINGS][0]['canonical'],target)
        self.assertEqual(str(w.lib.tracks_by_id[binding['local_id']].path),target)

    def test_loaded_player_refresh_rejects_later_track_wrong_path_and_replaced_native_identity(self):
        from desktop.media_conversion import refresh_conversion_player
        from uuid import uuid4
        path,binding,_repository,_refused=self.registered_flac_binding()
        w=self.window;tid=binding['local_id'];target=path.with_suffix('.wav')
        job=dict(source=str(w.lib.source),library_id='123',path=str(path),ids=[tid],native=[dict(id='1',uuid=UUID)])
        receipt=dict(path=str(path),target=str(target));track=w.lib.tracks_by_id[tid]
        w.lib.tracks_by_id[tid]=replace(track,location_uri=target.as_uri(),source_native_path=str(target))
        for changed in ('track','path','uuid','source'):
            with self.subTest(changed=changed):
                w.player_bar=SimpleNamespace(current_track=lambda:'later-song' if changed=='track' else tid,
                    _src_path='/independent/new.wav' if changed=='path' else str(path),refresh_audio_detail=mock.Mock())
                current=w.lib.tracks_by_id[tid]
                if changed=='uuid':w.lib.tracks_by_id[tid]=replace(current,source_uuid=str(uuid4()))
                source=w.lib.source
                if changed=='source':w.lib.source=str(self.root/'different.db')
                prior=w.player_bar._src_path
                refresh_conversion_player(w,job,receipt)
                self.assertEqual(w.player_bar._src_path,prior);w.player_bar.refresh_audio_detail.assert_not_called()
                w.lib.source=source;w.lib.tracks_by_id[tid]=current

    def test_registered_distinct_raw_alias_keeps_metadata_origins_and_native_music_through_conversion_and_replay(self):
        from soundbox import alias_intents,source_truth,rekordbox_locator_store as locator
        from soundbox.rekordbox_write import _connect,_state
        path,binding,repository,_refused=self.registered_flac_binding(alias=True)
        original=path.read_bytes();w=self.window;origin=self.seed_pending_metadata(binding)
        pending=deepcopy(w.settings[jobs.METADATA]);target=path.with_suffix('.wav')
        conn=_connect(self.source/'master.db',readonly=True)
        try:before=_state(conn);row_before=locator.encoded_row(conn,'djmdContent','1')
        finally:conn.close()
        xml=self.writer.database.with_name('masterPlaylists6.xml').read_bytes()
        self.controller.discover()
        self.wait(lambda:not self.controller.pending and not w.tag_controller.owned and bool(w.settings.get(jobs.DONE)))
        saved=repository.load();settings=saved['settings']
        self.assertEqual(settings[jobs.METADATA],[{**pending[0],'path':str(target)}])
        relocated={**origin,'path':str(target)}
        self.assertEqual(settings[alias_intents.ORIGINS],{alias_intents.key(origin['scope'],relocated):relocated})
        self.assertEqual(settings[source_truth.CURATION]['active']['pins'][binding['local_id']]['path'],str(target))
        self.assertEqual(str(w.lib.tracks_by_id[binding['local_id']].path),str(target))
        self.assertEqual(w.lib.tracks_by_id[binding['local_id']].source_native_path,str(target))
        operation=settings[jobs.DONE][str(path)]['operation_id']
        result=store.ConversionStore(self.writer.authority,self.root/'data').convert(path,operation,native=[dict(id='1',uuid=UUID)])
        self.assertEqual(result['native_paths'],{'1':binding['native_path']})
        self.assertEqual(Path(result['original']).read_bytes(),original)
        authority=locator.load_authority(self.root/'data/rekordbox-media-locator-authority.json',w.lib.source,'123')
        self.assertIsNotNone(authority)
        locator.LocatorStore(authority,self.root/'data').relocate_conversion(result)
        conn=_connect(self.source/'master.db',readonly=True)
        try:after=_state(conn);row_after=locator.encoded_row(conn,'djmdContent','1')
        finally:conn.close()
        self.assertEqual(row_after['FolderPath'],str(target));self.assertEqual(row_after['UUID'],UUID)
        self.assertEqual({k:v for k,v in row_before.items() if k not in locator.FIELDS},
                         {k:v for k,v in row_after.items() if k not in locator.FIELDS})
        self.assertEqual({k:v for k,v in before['tables'].items() if k not in ('djmdContent','agentRegistry')},
                         {k:v for k,v in after['tables'].items() if k not in ('djmdContent','agentRegistry')})
        self.assertEqual(self.writer.database.with_name('masterPlaylists6.xml').read_bytes(),xml)

    def test_registered_codec_ack_preserves_logical_identity_on_fresh_native_readback(self):
        from soundbox import shared_imports,rekordbox_locator_store as locator
        from soundbox.rekordbox_write import _connect
        path,binding,repository,_refused=self.registered_flac_binding()
        stages=[];convert=self.writer.convert;relocate=locator.LocatorStore.relocate_conversion
        def converted(*args,**kwargs):
            stages.append('conversion-start')
            try:result=convert(*args,**kwargs)
            except Exception as exc:stages.append(repr(exc));raise
            stages.append('conversion-done');return result
        def relocated(owner,receipt):
            stages.append('locator-start')
            try:result=relocate(owner,receipt)
            except Exception as exc:stages.append(repr(exc));raise
            stages.append('locator-done');return result
        with mock.patch.object(self.writer,'convert',side_effect=converted), \
                mock.patch.object(locator.LocatorStore,'relocate_conversion',relocated):
            self.controller.discover()
            try:self.wait(lambda:not self.controller.pending and not self.window.tag_controller.owned
                and bool(self.window.settings.get(jobs.DONE)))
            except AssertionError:
                self.fail(repr(dict(stages=stages,busy=self.window.tag_controller.busy,
                    verified=self.window.tag_controller.verified,active=self.controller.active,
                    notice=self.window._flash_status.call_args,pending=self.controller.pending)))
        saved=repository.load();target=path.with_suffix('.wav')
        self.assertEqual(saved['settings'][shared_imports.BINDINGS],[{**binding,'canonical':str(target)}])
        conn=_connect(self.source/'master.db',readonly=True)
        try:row=locator.encoded_row(conn,'djmdContent','1')
        finally:conn.close()
        fresh=Library({'1':Track('1',row['Title'],'',Path(row['FolderPath']).as_uri(),source_uuid=row['UUID'])},[],
            str(self.source/'master.db'),source_kind='rekordbox-db',source_library_id='123')
        projected=shared_imports.project(fresh,saved['settings'][shared_imports.BINDINGS],unavailable={})
        self.assertEqual(projected.source_binding_issues,{})
        self.assertEqual(str(projected.tracks_by_id[binding['local_id']].path),saved['imported'][binding['local_id']]['path'])
        self.assertEqual(row['FileType'],11);self.assertEqual(row['UUID'],UUID)
        self.assertTrue(target.is_file());self.assertFalse(path.exists())

    def test_registered_reimport_finishes_locator_before_ack_and_next_registration(self):
        self.check_registered_reimport(alias=False)

    def test_registered_alias_reimport_finishes_locator_before_ack_and_next_registration(self):
        self.check_registered_reimport(alias=True)

    def reimport_controller(self,binding):
        from desktop.shared_imports import SharedImportController
        from soundbox import shared_imports
        w=self.window
        config=dict(format=store.AUTHORITY_FORMAT,**asdict(self.writer.authority))
        (self.root/'data/rekordbox-media-conversion-authority.json').write_text(json.dumps(config))
        class Registration:
            def convert_imports(self,*_args,**_kwargs):return []
            def prepare(self,*_args,**_kwargs):raise RuntimeError('Registration preparation reached after media ACK')
        controller=SharedImportController(w,registration_factory=lambda _:Registration())
        w.shared_import_controller=controller;self.addCleanup(controller.stop)
        w.settings[shared_imports.KEY]=shared_imports.admit([],w.lib,[w.lib.tracks_by_id[binding['local_id']]],dict(kind='collection'),{})
        self.assertTrue(w._save_state())
        self.enterContext(mock.patch('desktop.shared_imports.assert_rekordbox_closed',return_value=None))
        return controller

    def test_failed_reimport_media_ack_cannot_discard_its_native_transition_even_from_another_source(self):
        from soundbox import shared_imports
        path,binding,repository,refused=self.registered_flac_binding(refuse_ack=True,alias=True)
        self.seed_pending_metadata(binding);w=self.window;controller=self.reimport_controller(binding)
        controller.schedule();self.wait(lambda:controller.pending and controller.pending[0]['error'] and not w.tag_controller.owned)
        self.assertEqual(refused,[True]);before=repository.load();queue=deepcopy(controller.pending)
        with mock.patch('desktop.shared_imports.QMessageBox.question') as question:
            controller.discard();question.assert_not_called()
            original=w.lib;w.lib=replace(w.lib,source=str(self.root/'other.db'),source_library_id='456')
            try:controller.discard();question.assert_not_called()
            finally:w.lib=original
        self.assertEqual(controller.pending,queue);self.assertEqual(repository.load(),before)
        controller.retry()
        self.wait(lambda:w.settings[shared_imports.BINDINGS][0]['canonical']==str(path.with_suffix('.wav')) and not w.tag_controller.owned)
        self.assertEqual(repository.load()['settings'][jobs.METADATA][0]['path'],str(path.with_suffix('.wav')))

    def test_finished_unretired_reimport_worker_retains_discard_barrier_through_joined_ack(self):
        from soundbox import shared_imports
        path,binding,repository,_refused=self.registered_flac_binding(alias=True)
        w=self.window;controller=self.reimport_controller(binding);before=repository.load()
        controller.pump();worker=next(iter(w.tag_controller.owner._workers))
        self.assertTrue(worker.wait(30000));self.assertTrue(worker.isFinished())
        self.assertTrue(w.tag_controller.owned)
        self.assertTrue(path.with_suffix('.wav').is_file());self.assertFalse(path.exists())
        with mock.patch('desktop.shared_imports.QMessageBox.question') as question:
            controller.discard();question.assert_not_called()
        self.assertEqual(repository.load(),before)
        self.wait(lambda:w.settings[shared_imports.BINDINGS][0]['canonical']==str(path.with_suffix('.wav')) and not w.tag_controller.owned)

    def test_reimport_restart_reconciles_existing_conversion_before_unavailable_binding_guard(self):
        from desktop.shared_imports import SharedImportController
        from soundbox import shared_imports,rekordbox_locator_store as locator
        from soundbox.rekordbox_write import _connect
        path,binding,repository,_refused=self.registered_flac_binding(refuse_ack=True,alias=True)
        self.seed_pending_metadata(binding);w=self.window;old=self.reimport_controller(binding)
        old.schedule();self.wait(lambda:old.pending and old.pending[0]['error'] and not w.tag_controller.owned)
        old.stop();saved=repository.load();w.settings=saved['settings'];w.imported=saved['imported']
        conn=_connect(self.source/'master.db',readonly=True)
        try:row=locator.encoded_row(conn,'djmdContent','1')
        finally:conn.close()
        fresh=Library({'1':Track('1',row['Title'],'',Path(row['FolderPath']).as_uri(),source_uuid=UUID)},[],
            str(w.lib.source),source_kind='rekordbox-db',source_library_id='123')
        unavailable={};w.lib=shared_imports.project(fresh,w.settings[shared_imports.BINDINGS],unavailable=unavailable)
        self.assertIn(binding['local_id'],unavailable);w.tag_controller.lib=w.lib
        controller=SharedImportController(w,registration_factory=old.registration_factory)
        w.shared_import_controller=controller;self.addCleanup(controller.stop)
        controller.retry();target=str(path.with_suffix('.wav'))
        self.wait(lambda:w.settings[shared_imports.BINDINGS][0]['canonical']==target and not w.tag_controller.owned)
        self.assertEqual(repository.load()['settings'][jobs.METADATA][0]['path'],target)
        self.assertEqual(str(w.lib.tracks_by_id[binding['local_id']].path),target)

    def check_registered_reimport(self,*,alias):
        from desktop.shared_imports import SharedImportController
        from soundbox import shared_imports,rekordbox_locator_store as locator
        from soundbox.rekordbox_write import _connect
        path,binding,repository,_refused=self.registered_flac_binding(alias=alias)
        w=self.window;tid=binding['local_id'];target=path.with_suffix('.wav');observed=[]
        self.seed_pending_metadata(binding)
        config=dict(format=store.AUTHORITY_FORMAT,**asdict(self.writer.authority))
        (self.root/'data/rekordbox-media-conversion-authority.json').write_text(json.dumps(config))
        class Registration:
            def convert_imports(self,*_args,**_kwargs):return []
            def prepare(inner,tracks,**_kwargs):
                conn=_connect(self.source/'master.db',readonly=True)
                try:row=locator.encoded_row(conn,'djmdContent','1')
                finally:conn.close()
                observed.append((tracks[0]['path'],row['FolderPath'],str(w.lib.tracks_by_id[tid].path),
                                 repository.load()['settings'][shared_imports.BINDINGS][0]['canonical']))
                raise RuntimeError('Compatible registered reimport reached')
        controller=SharedImportController(w,registration_factory=lambda _:Registration())
        self.addCleanup(controller.stop)
        w.settings[shared_imports.KEY]=shared_imports.admit([],w.lib,[w.lib.tracks_by_id[tid]],dict(kind='collection'),{})
        self.assertTrue(w._save_state())
        with mock.patch('desktop.shared_imports.assert_rekordbox_closed',return_value=None):
            controller.schedule();self.wait(lambda:bool(observed) and not w.tag_controller.owned)
        self.assertEqual(observed,[(str(target),)*4])
        self.assertTrue(target.is_file());self.assertFalse(path.exists())
        self.assertEqual(repository.load()['imported'][tid]['path'],str(target))
        self.assertEqual(repository.load()['settings'][jobs.METADATA][0]['path'],str(target))

    def test_refused_registered_codec_ack_keeps_old_canonical_binding_and_pending_receipt(self):
        from soundbox import shared_imports,alias_intents
        path,binding,repository,refused=self.registered_flac_binding(refuse_ack=True,alias=True)
        self.seed_pending_metadata(binding)
        metadata_owner=self.window.settings[jobs.METADATA];origin_owner=self.window.settings[alias_intents.ORIGINS]
        self.controller.discover();self.wait(lambda:self.controller.pending and self.controller.pending[0]['error']
            and not self.window.tag_controller.owned)
        self.assertEqual(refused,[True]);saved=repository.load()
        self.assertEqual(saved['settings'][shared_imports.BINDINGS],[binding])
        self.assertEqual(saved['imported'][binding['local_id']]['path'],str(path))
        self.assertEqual(self.window.settings[shared_imports.BINDINGS],[binding])
        self.assertIs(self.window.settings[jobs.METADATA],metadata_owner)
        self.assertIs(self.window.settings[alias_intents.ORIGINS],origin_owner)
        pending=self.controller.pending[0]
        self.assertEqual(saved['settings'][jobs.KEY],[pending])
        self.assertIn('local receipt could not be saved',pending['error'])
        self.assertTrue(path.with_suffix('.wav').is_file())
        self.assertTrue((self.root/'data/media-conversion-originals'/pending['id']/'receipt.json').is_file())
        self.window.settings[jobs.KEY]=[{**pending,'error':''}];self.assertTrue(self.window._save_state())
        self.controller.schedule()
        self.wait(lambda:not self.controller.pending and not self.window.tag_controller.owned)
        self.assertEqual(repository.load()['settings'][jobs.METADATA],[{**metadata_owner[0],'path':str(path.with_suffix('.wav'))}])

    def test_captured_metadata_settles_before_path_changing_conversion_without_rewriting_its_request(self):
        from uuid import uuid4
        path,binding,repository,_refused=self.registered_flac_binding()
        self.seed_pending_metadata(binding);w=self.window
        request={'immutable':'owned by the metadata controller'}
        w.settings[jobs.METADATA][0]['request']=request
        pending=dict(id=str(uuid4()),source=str(w.lib.source),library_id='123',path=str(path),
            ids=[binding['local_id']],native=[dict(id='1',uuid=UUID)],error='')
        w.settings[jobs.KEY]=[pending];self.assertTrue(w._save_state())
        w.metadata_controller=SimpleNamespace(schedule=mock.Mock())
        original=path.read_bytes();database=(self.source/'master.db').read_bytes()
        with mock.patch.object(self.writer,'convert',wraps=self.writer.convert) as convert:
            self.controller.pump();convert.assert_not_called()
        self.assertIs(w.settings[jobs.METADATA][0]['request'],request)
        self.assertEqual(path.read_bytes(),original);self.assertEqual((self.source/'master.db').read_bytes(),database)
        self.assertEqual(repository.load()['settings'][jobs.KEY],[pending])
        w.metadata_controller.schedule.assert_called_once()
        # The ordinary metadata owner finishes its immutable work; conversion
        # then resumes the same durable identity through the existing idle lane.
        w.settings[jobs.METADATA]=[];self.assertTrue(w._save_state());self.controller.schedule()
        self.wait(lambda:not self.controller.pending and not w.tag_controller.owned)
        self.assertEqual(w.settings[jobs.DONE][str(path)]['operation_id'],pending['id'])

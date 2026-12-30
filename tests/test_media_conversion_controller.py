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
from PySide6.QtWidgets import QApplication

from test_media_conversion_store import fixture,UUID
from desktop.media_conversion import MediaConversionController,_load_format_cache,_save_format_cache
from desktop.tag_controller import TagEditController
from soundbox import analysis,media_conversion_jobs as jobs,shared_imports,imports
from soundbox import rekordbox_cue_store as cues,rekordbox_tags as tags
from soundbox.library import Library,Track
from soundbox.rekordbox_write import _connect,_rows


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
        self.controller=MediaConversionController(self.window,factory=lambda _:self.fail('legacy writer'))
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

    def check_flac_import(self):
        import numpy as np
        import soundfile as sf
        from desktop.shared_imports import SharedImportController
        from soundbox import shared_imports
        from soundbox.media_probe import read_media_header
        path=self.audio.with_name('new-song.flac');sf.write(path,np.zeros((44100*5,2)),44100,subtype='PCM_24')
        before=path.read_bytes()
        w=self.window;tid='sb-new-flac';track=Track(tid,'New song','',path.as_uri(),imported=True)
        w.lib.tracks_by_id[tid]=track;w.imported[tid]=dict(path=str(path),size=path.stat().st_size,file_bookmark='old',added='keep')
        prepared=[]
        class Registration:
            def prepare(self,tracks,**_kwargs):
                header=read_media_header(Path(tracks[0]['path']));prepared.append((tracks[0],header))
                raise RuntimeError('compatible preparation reached')
        controller=SharedImportController(w,registration_factory=lambda _:Registration());self.addCleanup(controller.stop)
        destination=dict(kind='custom',name='Keep my destination')
        w.settings[shared_imports.KEY]=shared_imports.admit([],w.lib,[track],destination,{})
        with mock.patch('desktop.shared_imports.assert_rekordbox_closed',return_value=None):
            controller.schedule();self.wait(lambda:bool(prepared) and not w.tag_controller.owned)
        self.assertEqual(path.read_bytes(),before)
        self.assertFalse(path.with_suffix('.wav').exists())
        self.assertEqual(w.imported[tid]['file_bookmark'],'old')
        self.assertEqual(w.settings[shared_imports.KEY][0]['destination'],destination)
        self.assertEqual(prepared[0][0]['path'],str(path))
        self.assertEqual(prepared[0][1].family,'flac')
        w._rebind_playback_path.assert_not_called()


class CollectionPreservation(ConversionFixture):
    def test_delayed_inventory_cannot_read_an_ineligible_replacement(self):
        w=self.window
        first=w.lib
        w._isolated=False
        self.controller.factory=None
        with mock.patch('desktop.native_permissions.has_legacy_authority',side_effect=lambda tags,lib,domain:lib is first), \
                mock.patch('desktop.media_conversion._media_inventory') as inventory:
            for replacement in (replace(first,source_library_id='other'),None):
                w.lib=first
                self.controller.discover()
                self.assertTrue(self.controller.scan_again)
                w.lib=replacement
                self.controller.scan()
                self.assertFalse(self.controller.scan_again)
                self.assertFalse(self.controller.tasks.pending)
                inventory.assert_not_called()
            w.lib=first


    def test_float_scan_and_queued_job_leave_source_untouched(self):
        before=self.audio.read_bytes()
        self.controller.discover()
        self.wait(lambda:self.controller._cache_identity is not None and not self.controller.tasks.pending)
        self.assertFalse(self.controller.pending)
        job=dict(id=str(uuid4()),source=str(self.source/'master.db'),library_id='123',
                 path=str(self.audio),ids=['1'],native=[dict(id='1',uuid=UUID)],error='')
        self.window.settings[jobs.KEY]=[job]

        before_job=deepcopy(job)
        self.controller._cache_identity=None
        self.controller.discover()
        self.wait(lambda:self.controller._cache_identity is not None and not self.controller.tasks.pending)
        self.assertEqual(self.controller.pending,[before_job])
        self.assertFalse((self.root/'data/media-conversion-originals').exists())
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

    def test_new_flac_keeps_path_bookmark_and_destination_before_native_registration(self):
        self.check_flac_import()


class BackgroundConversion(ConversionFixture):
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
                mock.patch.object(w,'_save_state',wraps=w._save_state) as save:
            self.controller.discover();self.wait(lambda:self.controller._cache_identity is not None)
            self.assertEqual(self.controller.facts('1')['facts'],entries[str(self.audio)]['facts'])
            self.assertEqual(set(w.lib.media_facts),{'1'})
            self.assertEqual(self.controller.cache[str(self.audio)]['tracks'][0]['id'],'1')
            save.assert_not_called()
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

    def generation_controller(self):
        from desktop.metadata_controller import MetadataController
        w=self.window;w.media_controller=self.controller
        w.titles={};w.overrides={};w.aliases={};w._title_junk=lambda:None
        w._build_artist_registry=mock.Mock();w._invalidate_rows=mock.Mock()
        self.enterContext(mock.patch.object(MetadataController,'schedule'))
        controller=MetadataController(w,store_factory=lambda _:None);w.metadata_controller=controller
        self.addCleanup(controller.stop)
        return controller

    def test_unstarted_failed_policy_observation_prepares_before_artist_gestures(self):
        from uuid import uuid4
        path,binding,_repository,_refused=self.registered_flac_binding()
        w=self.window;metadata=self.generation_controller()
        w.settings[jobs.KEY]=[dict(id=str(uuid4()),source=str(w.lib.source),library_id='123',path=str(path),
            ids=[binding['local_id']],native=[dict(id='1',uuid=UUID)],error='Unsupported policy before any file change')]
        self.assertTrue(w._save_state())
        self.controller._prepare_path_observation()
        self.wait(lambda:self.controller.path_changes.observed is not None and not w.tag_controller.owned)
        self.assertTrue(metadata.change_alias('Unused Artist','Other Artist'))

    def test_transition_observation_covers_more_than_256_failed_jobs_in_one_prepared_snapshot(self):
        from uuid import uuid4
        self.registered_flac_binding();w=self.window;metadata=self.generation_controller()
        w.settings[jobs.KEY]=[dict(id=str(uuid4()),source=str(w.lib.source),library_id='123',
            path=str(self.audio.parent/f'unstarted-{n}.flac'),ids=[f'local-{n}'],native=[dict(id='1',uuid=UUID)],
            error='Unsupported before any file change') for n in range(257)]
        self.assertTrue(w._save_state());self.controller._prepare_path_observation()
        self.wait(lambda:self.controller.path_changes.observed is not None and not w.tag_controller.owned)
        self.assertFalse(self.controller.path_changes.observed[2])
        self.assertTrue(metadata.change_alias('Unused Artist','Other Artist'))

    def test_observer_failure_keeps_ownership_without_an_idle_retry_loop(self):
        w = self.window
        w.settings[jobs.KEY] = [dict(id=str(uuid4()), source=str(w.lib.source), library_id='123',
            path=str(self.audio), ids=['1'], native=[dict(id='1', uuid=UUID)], error='')]
        callbacks = []
        def admit(work, finished):
            callbacks.append(finished)
            return True
        with mock.patch.object(w.tag_controller, 'run_media_job', side_effect=admit):
            self.controller._prepare_path_observation()
            callbacks[0](SimpleNamespace(error='Worker unavailable', result=None))
            w.tag_controller.idle.emit()
            self.app.processEvents()
            self.assertTrue(self.controller.path_change_pending())
            self.assertEqual(len(callbacks), 1)
            w.settings[jobs.KEY][0]['id'] = str(uuid4())
            self.controller._prepare_path_observation()
            self.assertEqual(len(callbacks), 2)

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

"""Actual manual relink assembly on owned audio, canonical state and windows."""
from copy import deepcopy
from dataclasses import replace
import hashlib
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest import mock
from uuid import uuid4
import wave

from PySide6.QtWidgets import QApplication,QMessageBox
from PySide6.QtTest import QTest

from soundbox import imports,file_locations,analysis,analysis_jobs,local_grid,local_cues,prep_edits,shared_imports
from soundbox.library import Library
from soundbox.state_repository import StateRepository


class ManualRelinkController(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        from desktop.app import MainWindow
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        with mock.patch('soundbox.rekordbox_db.db_available',return_value=False), \
                mock.patch.object(MainWindow,'_refresh_devices'):
            self.window=MainWindow(isolated_dir=self.root/'state')
        self.addCleanup(self.close)
        original=self.root/'set.wav'
        with wave.open(str(original),'wb') as stream:
            stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(8000)
            stream.writeframes(b'\x00\x00'*16000)
        self.tid='sb-owned-relink'
        record=dict(path=str(original),size=original.stat().st_size,time=2,
                    added='2026-11-26',audio_sha256=hashlib.sha256(original.read_bytes()).hexdigest())
        self.bookmark=file_locations.create_bookmark(original)
        self.window.imported={self.tid:record}
        self.window.lib=Library({self.tid:imports.make_track(self.tid,record)},[],str(self.root/'source.xml'),
                               source_kind='rekordbox-xml',source_library_id='owned-relink')
        self.window._refresh_custom=mock.Mock();self.window._reload_current_view=mock.Mock()
        self.window._arm_waveform_rechecks=mock.Mock();self.window._maybe_fill_waveforms=mock.Mock()
        self.window._flash_status=mock.Mock();self.window._start_pulse=mock.Mock();self.window._stop_pulse=mock.Mock()
        self.assertTrue(self.window._save_state())
        self.candidate=self.root/'moved/set.wav';self.candidate.parent.mkdir();original.rename(self.candidate)
        self.old=str(original)

    def close(self):
        self.window.shutdown();self.window.close();self.window.deleteLater();self.app.processEvents()

    def capture(self):
        scope=self.window._capture_relink_scope(imports.missing(self.window.imported))
        self.window._relink_search=scope
        result=imports.find_moved(scope['records'],[self.candidate.parent])
        return scope,result

    def locate(self, *, answer=QMessageBox.Yes, confirm=None, selection=None):
        with mock.patch('desktop.import_locations.QFileDialog.getOpenFileName',
                        return_value=(str(self.candidate) if selection is None else selection,'')), \
                mock.patch.object(QMessageBox,'question',side_effect=confirm,return_value=answer) as question:
            self.window._locate_import_file(self.tid)
            deadline=time.monotonic()+5
            while getattr(getattr(self.window,'_import_tasks',None),'pending',0) and time.monotonic()<deadline:
                QTest.qWait(5)
            self.assertEqual(getattr(getattr(self.window,'_import_tasks',None),'pending',0),0)
        return question

    def saved_music(self):
        old=Path(self.old);self.candidate.rename(old)
        with wave.open(str(old),'wb') as stream:
            stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(8000)
            stream.writeframes(b'\x00\x00'*32000)
        record=dict(engine=analysis.ENGINE,path=self.old,epoch=analysis.identity(old.stat()),
            size=old.stat().st_size,sha256=hashlib.sha256(old.read_bytes()).hexdigest(),
            duration=4,bpm=120,key='8A',first_cue=None,
            beats=[[(i%4)+1,i*500,120] for i in range(8)])
        record=local_grid.edit(record,'shift',1)
        record=local_cues.edit(record,'hot',0,'add',500)
        w=self.window;w.lib.source_library_id='123'
        w.imported[self.tid].update(time=4,size=record['size'],audio_sha256=record['sha256'])
        w.lib.tracks_by_id[self.tid]=imports.make_track(self.tid,w.imported[self.tid])
        w.settings['analysis_results']={analysis.result_key(self.old):record}
        self.assertTrue(w._save_state());old.rename(self.candidate)
        return record

    def prep_job(self, record):
        job=dict(version=1,id=str(uuid4()),track_id=self.tid,source=str(self.window.lib.source),
            library_id=self.window.lib.source_library_id,path=self.old,sha256=record['sha256'],epoch=record['epoch'],
            duration=4,native_ready=False,grid=record['beats'],cues=[],operations=[],prepared=None,error='')
        return prep_edits.operation(job,'grid','shift',1)

    def test_exact_file_picker_transfers_saved_grid_key_and_cue_drafts_by_proved_audio_identity(self):
        record=self.saved_music();self.locate().assert_not_called()
        w=self.window;results=StateRepository(w._data_file).load()['settings']['analysis_results']
        moved=results[analysis.result_key(self.candidate)]
        self.assertNotIn(analysis.result_key(self.old),results)
        self.assertEqual(moved['path'],str(self.candidate))
        self.assertEqual(moved['epoch'],analysis.identity(self.candidate.stat()))
        for key in ('sha256','bpm','key','grid_draft','cue_draft','beats'):
            self.assertEqual(moved[key],record[key])
        self.assertEqual(w._analysis_result(w.lib.tracks_by_id[self.tid]),moved)
        self.assertIs(w.settings['analysis_results'][analysis.result_key(self.candidate)]['beats'],record['beats'])

    def test_folder_search_also_transfers_saved_music_with_its_imported_record(self):
        record=self.saved_music();scope,result=self.capture()
        self.window._on_links_found(result,expected=scope)
        saved=self.window._analysis_result(self.window.lib.tracks_by_id[self.tid])
        self.assertIsNotNone(saved);self.assertEqual(saved['cue_draft'],record['cue_draft'])
        self.assertEqual(saved['grid_draft'],record['grid_draft'])
        self.assertEqual(saved['path'],str(self.candidate))

    def test_legacy_picker_does_not_transfer_saved_music_to_different_audio(self):
        self.saved_music();w=self.window;w.imported[self.tid].pop(imports.AUDIO_SHA256_KEY)
        data=bytearray(self.candidate.read_bytes());data[-1]=1;self.candidate.write_bytes(data)
        previous=w.settings['analysis_results']
        with mock.patch.object(w,'_save_state') as save:self.locate().assert_called_once()
        save.assert_not_called();self.assertIs(w.settings['analysis_results'],previous);self.assert_not_published()

    def test_failed_relink_save_rolls_back_music_but_preserves_unrelated_joined_drafts(self):
        record=self.saved_music();w=self.window;previous=w.settings['analysis_results']
        newer={**record,'path':str(self.root/'other.wav')}
        def failed():
            w.settings['theme_choice']='newer preference'
            w.settings['analysis_results']={**w.settings['analysis_results'],'unrelated':newer}
            return False
        with mock.patch.object(w,'_save_state',side_effect=failed):self.locate()
        self.assertIs(w.settings['analysis_results'][analysis.result_key(self.old)],record)
        self.assertNotIn(analysis.result_key(self.candidate),w.settings['analysis_results'])
        self.assertIs(w.settings['analysis_results']['unrelated'],newer)
        self.assertEqual(w.settings['theme_choice'],'newer preference')
        self.assertEqual(previous,{analysis.result_key(self.old):record});self.assert_not_published()

    def test_relink_transfers_only_uncaptured_matching_source_local_intentions(self):
        record=self.saved_music();w=self.window;track=w.lib.tracks_by_id[self.tid]
        w.settings[analysis_jobs.KEY]=analysis_jobs.admit([],w.lib,[track],{},rebuild_waveform=True)
        w.settings[shared_imports.KEY]=shared_imports.admit([],w.lib,[track],dict(kind='collection'),{})
        w.settings[prep_edits.KEY]=[self.prep_job(record)]
        previous=deepcopy(w.settings);self.assertTrue(w._save_state())
        with mock.patch.object(w,'_resume_analysis_jobs') as resume, \
                mock.patch.object(w.shared_import_controller,'schedule') as registration, \
                mock.patch.object(w.prep_controller,'schedule') as prep:
            self.locate().assert_not_called()
            QTest.qWait(1)
        resume.assert_called();registration.assert_called();prep.assert_called()
        disk=StateRepository(w._data_file).load()['settings']
        for key in (analysis_jobs.KEY,shared_imports.KEY,prep_edits.KEY):
            row=disk[key][0];old=previous[key][0]
            self.assertEqual(row['id'],old['id'])
            self.assertEqual(row['tracks'][0]['path'] if key==shared_imports.KEY else row['path'],str(self.candidate))
            self.assertEqual(old['tracks'][0]['path'] if key==shared_imports.KEY else old['path'],self.old)
        self.assertIsNone(disk[shared_imports.KEY][0]['request'])
        self.assertFalse(disk[shared_imports.KEY][0]['media_ready'])
        self.assertEqual(disk[prep_edits.KEY][0]['operations'],previous[prep_edits.KEY][0]['operations'])
        self.assertEqual(disk[prep_edits.KEY][0]['epoch'],analysis.identity(self.candidate.stat()))

    def test_prepared_prep_request_keeps_exact_owners_and_refuses_local_relink(self):
        record=self.saved_music();w=self.window;job=self.prep_job(record);op=job['operations'][0]
        job['prepared']=dict(operation_id=op['id'],kind='grid',request=dict(track_id='42',
            track_uuid='00000000-0000-4000-8000-000000000042',revision='a'*64,
            operation=op['operation'],value=op['value'],nudges=[]))
        prep_edits.validate([job]);w.settings[prep_edits.KEY]=[job]
        before=deepcopy(w.settings)
        with mock.patch.object(w,'_save_state') as save:self.locate().assert_not_called()
        save.assert_not_called();self.assertEqual(w.settings,before)
        self.assertIs(w.settings[prep_edits.KEY][0],job);self.assert_not_published()

    def test_foreign_source_intention_refuses_relink_without_rewriting_its_evidence(self):
        self.saved_music();w=self.window;track=w.lib.tracks_by_id[self.tid]
        foreign=Library({self.tid:track},[],str(self.root/'foreign.db'),source_library_id='456')
        queue=analysis_jobs.admit([],foreign,[track],{})
        w.settings[analysis_jobs.KEY]=queue;before=deepcopy(queue)
        with mock.patch.object(w,'_save_state') as save:self.locate().assert_not_called()
        save.assert_not_called();self.assertIs(w.settings[analysis_jobs.KEY],queue)
        self.assertEqual(queue,before);self.assert_not_published()

    def test_active_selected_analysis_retains_its_original_input_until_retirement(self):
        self.saved_music();w=self.window;worker=SimpleNamespace(tracks=[w.lib.tracks_by_id[self.tid]])
        with mock.patch.object(w,'_analysis_worker',worker,create=True),mock.patch.object(w,'_save_state') as save:
            self.locate().assert_not_called()
        save.assert_not_called();self.assert_not_published()

    def test_owned_waveform_first_worker_also_retains_its_single_track_input(self):
        from desktop.analysis_priority import AnalysisWaveformWorker
        self.saved_music();w=self.window;track=w.lib.tracks_by_id[self.tid]
        job=analysis_jobs.admit([],w.lib,[track],{})[0]
        worker=AnalysisWaveformWorker(w.lib,track,job,self.root/'analysis',lambda _tid:None)
        self.addCleanup(worker.deleteLater)
        self.assertFalse(hasattr(worker,'tracks'))
        with mock.patch.object(w,'_analysis_worker',worker,create=True),mock.patch.object(w,'_save_state') as save:
            self.locate().assert_not_called()
        save.assert_not_called();self.assert_not_published()

    def test_shared_import_destination_collision_is_guarded_without_callback_exception(self):
        self.saved_music();w=self.window;track=w.lib.tracks_by_id[self.tid]
        other=imports.make_track('sb-other',dict(path=str(self.candidate),time=4,size=self.candidate.stat().st_size))
        queue=shared_imports.admit([],w.lib,[track,other],dict(kind='collection'),{})
        w.settings[shared_imports.KEY]=queue;before=deepcopy(queue)
        with mock.patch.object(w,'_save_state') as save:self.locate().assert_not_called()
        save.assert_not_called();self.assertIs(w.settings[shared_imports.KEY],queue)
        self.assertEqual(queue,before);self.assert_not_published()

    def test_malformed_shared_import_queue_is_preserved_with_actionable_refusal(self):
        self.saved_music();w=self.window;queue=[{'unknown-future-work':['preserve']}]
        w.settings[shared_imports.KEY]=queue
        with mock.patch.object(w,'_save_state') as save:self.locate().assert_not_called()
        save.assert_not_called();self.assertIs(w.settings[shared_imports.KEY],queue);self.assert_not_published()

    def test_unprepared_import_with_actual_wave_conversion_receipt_keeps_its_physical_identity(self):
        import numpy as np
        from soundbox import wave_conversion
        from tests.test_wave_conversion import wave as float_wave
        w=self.window;old=Path(self.old);self.candidate.rename(old);w.lib.source_library_id='123'
        float_wave(old,np.zeros(44100*2*5,dtype='<f4'))
        w.imported[self.tid].update(size=old.stat().st_size,time=5)
        track=imports.make_track(self.tid,w.imported[self.tid]);w.lib.tracks_by_id[self.tid]=track
        queue=shared_imports.admit([],w.lib,[track],dict(kind='collection'),{})
        w.settings[shared_imports.KEY]=queue
        from tests.test_wave_conversion import historical_receipt
        receipt=historical_receipt(old,queue[0]['id'],self.tid)
        w.settings[wave_conversion.KEY]=[receipt]
        w.imported[self.tid][imports.AUDIO_SHA256_KEY]=receipt['after_sha256']
        self.assertEqual(wave_conversion.acknowledged(w.settings,queue[0]),{self.tid:receipt['after_sha256']})
        self.assertTrue(w._save_state());old.rename(self.candidate);before=deepcopy(w.settings)
        with mock.patch.object(w,'_save_state') as save:self.locate().assert_not_called()
        save.assert_not_called();self.assertEqual(w.settings,before)
        self.assertIs(w.settings[shared_imports.KEY],queue);self.assert_not_published()


    def test_historical_media_pin_cannot_be_detached_or_adopted_by_relink(self):
        from uuid import UUID, uuid5
        from soundbox import media_conversion_jobs
        w=self.window
        w.lib.source_library_id='123'
        queue=shared_imports.admit([],w.lib,[w.lib.tracks_by_id[self.tid]],dict(kind='collection'),{})
        w.settings[shared_imports.KEY]=queue
        operation=UUID(queue[0]['id'])
        def pin(source,target,owner):
            identity=str(uuid5(owner,str(source)))
            backup=w.tag_controller.data_root/'media-conversion-originals'/identity/('original'+source.suffix)
            return {str(source):dict(operation_id=identity,target=str(target),original=str(backup),
                before_sha256='a'*64,after_sha256=w.imported[self.tid][imports.AUDIO_SHA256_KEY],
                epoch=analysis.identity(self.candidate.stat()),facts={})}
        old=Path(self.old)
        for source,target in ((old.with_suffix('.flac'),old),(old,old),
                              (self.candidate.with_suffix('.flac'),self.candidate)):
            with self.subTest(source=source):
                w.settings[media_conversion_jobs.DONE]=pin(source,target,operation)
                self.assertTrue(w._save_state())
                before=deepcopy(w.settings)
                with mock.patch.object(w,'_save_state',return_value=False) as save:
                    self.locate().assert_not_called()
                save.assert_not_called()
                self.assertEqual(w.settings,before)
                self.assert_not_published()
        w.settings[media_conversion_jobs.DONE]=pin(old.with_suffix('.flac'),old,uuid4())
        self.assertTrue(w._save_state())
        self.locate().assert_not_called()
        self.assertEqual(w.imported[self.tid]['path'],str(self.candidate))
        self.assertEqual(w.settings[shared_imports.KEY][0]['tracks'][0]['path'],str(self.candidate))

    def test_folded_overlap_keeps_original_key_without_gui_samefile(self):
        from soundbox import media_conversion_jobs
        w=self.window
        w.lib.source_library_id='123'
        queue=shared_imports.admit([],w.lib,[w.lib.tracks_by_id[self.tid]],dict(kind='collection'),{})
        w.settings[shared_imports.KEY]=queue
        legacy=dict(id=str(uuid4()),path=str(Path(self.old).with_name('SET.flac')),
                    ids=['other'],native=[],source=str(w.lib.source),library_id='123',error='')
        w.settings[media_conversion_jobs.KEY]=[legacy]
        folder=w.tag_controller.data_root/'media-conversion-originals'/legacy['id']
        folder.mkdir(parents=True)
        self.assertTrue(w._save_state())
        with mock.patch('soundbox.media_transition.os.path.samefile',side_effect=AssertionError('GUI file comparison')) as compare, \
                mock.patch.object(w,'_save_state') as save:
            self.locate().assert_not_called()
        save.assert_not_called()
        self.assertIs(w.settings[shared_imports.KEY],queue)
        compare.assert_not_called()
        self.assertTrue(folder.is_dir())
        self.assert_not_published()

    def test_pending_wave_backup_preserves_old_key_and_missing_location(self):
        w=self.window
        w.lib.source_library_id='123'
        queue=shared_imports.admit([],w.lib,[w.lib.tracks_by_id[self.tid]],dict(kind='collection'),{})
        w.settings[shared_imports.KEY]=queue
        folder=w.tag_controller.data_root/'wave-conversion-originals'/queue[0]['id']/analysis.result_key(self.old)
        folder.mkdir(parents=True)
        backup=folder/'original.wav'
        backup.write_bytes(b'generated original')
        self.assertTrue(w._save_state())
        with mock.patch.object(w,'_save_state') as save:self.locate().assert_not_called()
        save.assert_not_called()
        self.assertEqual(backup.read_bytes(),b'generated original')
        self.assertEqual(queue[0]['tracks'][0]['path'],self.old)
        self.assert_not_published()

    def test_relink_refuses_independent_destination_music_instead_of_overwriting_it(self):
        record=self.saved_music();w=self.window
        independent=local_cues.edit({**record,'path':str(self.candidate),
            'epoch':analysis.identity(self.candidate.stat())},'hot',1,'add',1000)
        w.settings['analysis_results'][analysis.result_key(self.candidate)]=independent
        before=deepcopy(w.settings['analysis_results'])
        with mock.patch.object(w,'_save_state') as save:self.locate().assert_not_called()
        save.assert_not_called();self.assertEqual(w.settings['analysis_results'],before)
        self.assertIs(w.settings['analysis_results'][analysis.result_key(self.candidate)],independent)
        self.assert_not_published()

    def test_shared_old_path_analysis_survives_one_alias_and_moves_after_both_aliases_relink(self):
        record=self.saved_music();w=self.window;other='sb-other-local'
        w.imported[other]=dict(w.imported[self.tid]);w.lib.tracks_by_id[other]=imports.make_track(other,w.imported[other])
        self.locate().assert_not_called()
        self.assertIs(w.settings['analysis_results'][analysis.result_key(self.old)],record)
        scope,result=self.capture()
        self.assertEqual(result,{other:self.candidate})
        w._on_links_found(result,expected=scope)
        self.assertNotIn(analysis.result_key(self.old),w.settings['analysis_results'])
        self.assertEqual(w._analysis_result(w.lib.tracks_by_id[other])['grid_draft'],record['grid_draft'])

    def test_exact_file_picker_confirms_legacy_record_and_saves_observed_identity_before_track(self):
        w=self.window;record=w.imported[self.tid]
        record.pop(imports.AUDIO_SHA256_KEY);record.update(time=0,size=0,added_ts=123)
        w.custom={'Keep':[self.tid]};w.titles[self.tid]='Curated recording'
        self.assertTrue(w._save_state());save=w._save_state
        def durable():
            self.assertEqual(w.lib.tracks_by_id[self.tid].path,Path(self.old))
            return save()
        with mock.patch.object(w,'_save_state',side_effect=durable):
            question=self.locate()
        question.assert_called_once()
        saved=StateRepository(w._data_file).load()
        self.assertEqual(saved['imported'][self.tid]['path'],str(self.candidate))
        self.assertEqual(saved['imported'][self.tid]['audio_sha256'],hashlib.sha256(self.candidate.read_bytes()).hexdigest())
        self.assertEqual(saved['imported'][self.tid]['size'],self.candidate.stat().st_size)
        self.assertEqual(saved['imported'][self.tid]['time'],2)
        self.assertEqual(saved['imported'][self.tid]['added_ts'],123)
        self.assertEqual(saved['custom'],{'Keep':[self.tid]})
        self.assertEqual(saved['title_overrides'][self.tid],'Curated recording')
        self.assertEqual(w.lib.tracks_by_id[self.tid].path,self.candidate)

    def test_exact_file_picker_matches_known_original_without_legacy_confirmation(self):
        self.locate().assert_not_called()
        self.assertEqual(self.window.lib.tracks_by_id[self.tid].path,self.candidate)

    def test_exact_file_picker_refuses_a_known_different_recording(self):
        data=bytearray(self.candidate.read_bytes());data[-1]=1;self.candidate.write_bytes(data)
        with mock.patch.object(self.window,'_save_state') as save:
            self.locate().assert_not_called()
        save.assert_not_called();self.assert_not_published()

    def test_exact_file_picker_cancel_and_declined_confirmation_preserve_all_owners(self):
        self.window.imported[self.tid].pop(imports.AUDIO_SHA256_KEY)
        previous=self.window.imported;record=previous[self.tid]
        with mock.patch.object(self.window,'_save_state') as save:
            self.locate(selection='').assert_not_called()
            self.locate(answer=QMessageBox.No).assert_called_once()
        self.assertIs(self.window.imported,previous);self.assertIs(previous[self.tid],record)
        save.assert_not_called();self.assert_not_published()

    def test_exact_file_picker_false_save_retains_exact_records_and_canonical_state(self):
        self.window.imported[self.tid].pop(imports.AUDIO_SHA256_KEY)
        self.assertTrue(self.window._save_state())
        previous=self.window.imported;record=previous[self.tid];canonical=self.window._data_file.read_bytes()
        with mock.patch.object(self.window,'_save_state',return_value=False):self.locate()
        self.assertIs(self.window.imported,previous);self.assertIs(previous[self.tid],record)
        self.assertEqual(self.window._data_file.read_bytes(),canonical);self.assert_not_published()

    def test_exact_file_picker_rechecks_file_and_song_after_legacy_confirmation(self):
        self.window.imported[self.tid].pop(imports.AUDIO_SHA256_KEY)
        def replace(*_args):
            other=self.root/'other.wav';other.write_bytes(self.candidate.read_bytes())
            other.replace(self.candidate)
            return QMessageBox.Yes
        with mock.patch.object(self.window,'_save_state') as save:self.locate(confirm=replace)
        save.assert_not_called();self.assert_not_published()

    def test_exact_file_picker_cannot_publish_after_a_source_change_inside_confirmation(self):
        self.window.imported[self.tid].pop(imports.AUDIO_SHA256_KEY)
        def replace_source(*_args):
            self.window.lib=Library({},[],str(self.root/'new.xml'))
            return QMessageBox.Yes
        with mock.patch.object(self.window,'_save_state') as save:self.locate(confirm=replace_source)
        save.assert_not_called();self.assertEqual(self.window.imported[self.tid]['path'],self.old)

    def test_exact_file_picker_never_offers_local_repair_for_native_bound_import(self):
        self.window.lib.tracks_by_id[self.tid].source_native_id='42'
        with mock.patch('desktop.import_locations.QFileDialog.getOpenFileName') as picker:
            self.window._locate_import_file(self.tid)
        picker.assert_not_called();self.assert_not_published()

    def test_missing_row_menu_binds_exact_file_picker_to_its_original_song(self):
        w=self.window
        # The fixture installs its imported source directly after MainWindow
        # construction. Complete the ordinary prepared filesystem hint before
        # opening a menu; the gesture itself must only consume joined results.
        # Qt dispatch also admits the ordinary startup repair. Its busy menu
        # deliberately defers the exact-file picker until that owner joins.
        observations=w._browser_observations
        observations.schedule()
        deadline=time.monotonic()+5
        while (observations.owner.pending or observations.requested
                or self.tid not in observations.missing()
                or w._import_location_worker is not None) and time.monotonic()<deadline:
            QTest.qWait(5)
        self.assertEqual(observations.owner.pending,0)
        self.assertFalse(observations.requested)
        self.assertEqual(observations.missing(),{self.tid})
        self.assertIsNone(w._import_location_worker)
        w.model.set_rows([w.lib.tracks_by_id[self.tid].to_row()])
        position=w.table.visualRect(w.model.index(0,0)).center()
        for changed in (False,True):
            with self.subTest(source_changed=changed):
                def execute(menu,_position):
                    action=next(item for item in menu.actions() if item.text()=='Locate this file…')
                    if changed:w.lib=Library({},[],str(self.root/'new.xml'))
                    action.trigger()
                with mock.patch('desktop.app.exec_transient_menu',side_effect=execute), \
                        mock.patch.object(w,'_locate_import_file') as locate:
                    w._table_context(position)
                if changed:locate.assert_not_called()
                else:locate.assert_called_once_with(self.tid)

    def assert_not_published(self):
        self.assertEqual(self.window.imported[self.tid]['path'],self.old)
        self.assertEqual(str(self.window.lib.tracks_by_id[self.tid].path),self.old)
        self.window._refresh_custom.assert_not_called();self.window._reload_current_view.assert_not_called()
        self.window._arm_waveform_rechecks.assert_not_called();self.window._maybe_fill_waveforms.assert_not_called()
        self.assertFalse(any('✓' in str(call) for call in self.window._flash_status.call_args_list))

    def test_real_canonical_save_precedes_library_preparation_and_success(self):
        scope,result=self.capture();self.assertEqual(result,{self.tid:self.candidate})
        save=self.window._save_state;before=deepcopy(self.window.imported)
        def durably_saved():
            self.assertEqual(str(self.window.lib.tracks_by_id[self.tid].path),self.old)
            self.window._arm_waveform_rechecks.assert_not_called()
            return save()
        with mock.patch.object(self.window,'_save_state',side_effect=durably_saved), \
                mock.patch('desktop.app.QTimer.singleShot') as preparation:
            self.window._on_links_found(result,expected=scope)
        saved=StateRepository(self.window._state_repository.path).load()['imported']
        self.assertEqual(saved[self.tid]['path'],str(self.candidate))
        self.assertEqual(self.window.imported,saved)
        self.assertEqual(self.window.lib.tracks_by_id[self.tid].path,self.candidate)
        self.assertEqual(saved[self.tid]['audio_sha256'],before[self.tid]['audio_sha256'])
        self.window._arm_waveform_rechecks.assert_called_once();preparation.assert_called_once()
        self.window._flash_status.assert_called_with('Relinked 1 ✓',15)

    def test_false_save_restores_exact_records_and_canonical_state_without_prep_or_success(self):
        scope,result=self.capture();previous=self.window.imported;before=deepcopy(previous)
        canonical=self.window._state_repository.path.read_bytes()
        with mock.patch.object(self.window,'_save_state',return_value=False), \
                mock.patch('desktop.app.QMessageBox.question',side_effect=AssertionError('False success prompted retry')):
            self.window._on_links_found(result,expected=scope)
        self.assertIs(self.window.imported,previous);self.assertEqual(self.window.imported,before)
        self.assertEqual(self.window._state_repository.path.read_bytes(),canonical)
        self.assert_not_published()
        self.assertIn('NOT saved',self.window._flash_status.call_args.args[0])

    def test_real_storage_failure_preserves_previous_ui_and_records(self):
        scope,result=self.capture();before=deepcopy(self.window.imported)
        with mock.patch.object(self.window._state_repository,'save',side_effect=OSError('owned fixture full')):
            self.window._on_links_found(result,expected=scope)
        self.assertEqual(self.window.imported,before);self.assert_not_published()

    def test_late_search_cannot_overwrite_newer_accepted_record_or_song(self):
        scope,result=self.capture()
        newer=self.root/'accepted.wav';newer.write_bytes(b'newer explicit selection')
        self.window.imported[self.tid]['path']=str(newer)
        self.window.lib.tracks_by_id[self.tid]=imports.make_track(self.tid,self.window.imported[self.tid])
        self.assertTrue(self.window._save_state())
        with mock.patch.object(self.window,'_save_state') as save:
            self.window._on_links_found(result,expected=scope)
        save.assert_not_called()
        self.assertEqual(self.window.imported[self.tid]['path'],str(newer))
        self.assertEqual(self.window.lib.tracks_by_id[self.tid].path,newer)
        self.window._arm_waveform_rechecks.assert_not_called()

    def test_source_replacement_and_restore_epoch_expire_captured_search(self):
        scope,result=self.capture();owner=self.window.lib;repository=self.window._state_repository
        for change in ('source','generation','area'):
            with self.subTest(change=change),mock.patch.object(self.window,'_save_state') as save:
                if change=='source':
                    self.window.lib=replace(owner)
                    self.window._on_links_found(result,expected=scope);self.window.lib=owner
                else:
                    target=repository if change=='generation' else repository.area
                    with mock.patch.object(target,'generation',getattr(target,'generation')+1):
                        self.window._on_links_found(result,expected=scope)
                save.assert_not_called();self.assert_not_published()

    def test_replaced_candidate_and_changed_song_binding_expire_worker_proof(self):
        scope,result=self.capture()
        replacement=self.root/'replacement.wav';replacement.write_bytes(self.candidate.read_bytes())
        replacement.replace(self.candidate)
        with mock.patch.object(self.window,'_save_state') as save, \
                mock.patch.object(QMessageBox,'question',return_value=QMessageBox.No):
            self.window._on_links_found(result,expected=scope)
        save.assert_not_called();self.assert_not_published()
        scope,result=self.capture()
        self.window.lib.tracks_by_id[self.tid].source_uuid='new song identity'
        with mock.patch.object(self.window,'_save_state') as save:
            self.window._on_links_found(result,expected=scope)
        save.assert_not_called();self.assert_not_published()

    def test_native_binding_and_binding_issue_never_become_local_relink_success(self):
        scope,result=self.capture()
        self.window.lib.tracks_by_id[self.tid].imported=False
        self.window.lib.tracks_by_id[self.tid].source_native_id='42'
        with mock.patch.object(self.window,'_save_state') as save:
            self.window._on_links_found(result,expected=scope)
        save.assert_not_called();self.assert_not_published()
        self.assertEqual(self.window._capture_relink_scope(imports.missing(self.window.imported))['records'],{})
        self.window.lib.tracks_by_id[self.tid]=imports.make_track(self.tid,self.window.imported[self.tid])
        self.window.lib.source_binding_issues[self.tid]='native target missing'
        self.assertEqual(self.window._capture_relink_scope(imports.missing(self.window.imported))['records'],{})

    def test_legacy_suggestion_and_incomplete_search_do_not_claim_relink_success(self):
        self.window.imported[self.tid].pop(imports.AUDIO_SHA256_KEY)
        scope,result=self.capture()
        self.assertEqual(result,{});self.assertEqual(result.suggestions,{self.tid:self.candidate})
        with mock.patch.object(QMessageBox,'question',return_value=QMessageBox.No), \
                mock.patch.object(self.window,'_save_state') as save:
            self.window._on_links_found(result,expected=scope)
        save.assert_not_called();self.assert_not_published()
        result.complete=False
        self.window._on_links_found(result,expected=scope)
        self.assertIn('could not finish',self.window._flash_status.call_args.args[0])
        self.assert_not_published()

    def test_format_owner_refuses_new_search_and_rejects_manual_and_startup_path_publication(self):
        scope,result=self.capture();startup_scope,startup=self.startup_capture()
        with mock.patch.object(self.window,'_usb_format_device','/synthetic/formatting'), \
                mock.patch.object(self.window,'_save_state') as save, \
                mock.patch('desktop.app.QFileDialog.getExistingDirectory') as picker, \
                mock.patch('desktop.workers.OneShotTask') as task:
            self.window._fix_links()
            self.window._fix_links([self.candidate.parent])
            picker.assert_not_called();task.assert_not_called()
            self.assertFalse(self.window._relink_scope_current(scope))
            self.window._on_links_found(result,expected=scope)
            self.window._on_import_locations_repaired(startup,expected=startup_scope)
        save.assert_not_called();self.assert_not_published()

    def test_startup_location_repair_deferred_by_format_resumes_to_real_durable_bookmark_move(self):
        from PySide6.QtTest import QTest
        self.assertTrue(self.bookmark)
        self.window.imported[self.tid][file_locations.BOOKMARK_KEY]=self.bookmark
        with mock.patch.object(self.window,'_usb_format_device','/synthetic/formatting'), \
                mock.patch('desktop.workers.OneShotTask') as task:
            self.window._repair_import_locations();self.window._repair_import_locations()
            self.assertTrue(self.window._usb_format_import_repair_pending)
            self.assertIsNone(self.window._import_location_worker);task.assert_not_called()
        with mock.patch.object(self.window,'_refresh_devices'):
            self.window._finish_usb_format('/synthetic/formatting',None,cancelled=True)
            remaining=2000
            while (self.window.imported[self.tid]['path']==self.old
                   or self.window._import_location_worker is not None) and remaining>0:
                QTest.qWait(10);remaining-=10
        self.assertFalse(self.window._usb_format_import_repair_pending)
        self.assertIsNone(self.window._import_location_worker)
        self.assertEqual(self.window.imported[self.tid]['path'],str(self.candidate))
        self.assertEqual(self.window.lib.tracks_by_id[self.tid].path,self.candidate)
        self.assertEqual(StateRepository(self.window._state_repository.path).load()['imported'],self.window.imported)

    def test_actual_async_search_ignores_a_superseded_delivery(self):
        from PySide6.QtTest import QTest
        self.window._fix_links([self.candidate.parent])
        expected=self.window._relink_search
        self.assertEqual(expected['records'][self.tid]['path'],self.old)
        self.window._relink_search=dict(expected)
        deadline=1000
        while self.window._oneshots and deadline>0:QTest.qWait(10);deadline-=10
        self.assertFalse(self.window._oneshots)
        self.assert_not_published()

    def test_picker_cannot_retarget_records_captured_before_it_opened(self):
        def newer_link(*_args):
            self.window.imported[self.tid]['path']=str(self.root/'newer accepted.wav')
            return str(self.candidate.parent)
        with mock.patch('desktop.app.QFileDialog.getExistingDirectory',side_effect=newer_link), \
                mock.patch('desktop.workers.OneShotTask',side_effect=AssertionError('Stale picker started search')):
            self.window._fix_links()
        self.assertEqual(self.window.imported[self.tid]['path'],str(self.root/'newer accepted.wav'))
        self.window._start_pulse.assert_not_called()

    def test_candidate_replacement_during_bookmark_capture_does_not_reach_canonical_save(self):
        scope,result=self.capture()
        def replaced(_path):
            self.candidate.write_bytes(b'another song')
            return 'wrong new locator'
        with mock.patch('desktop.app.file_locations.create_bookmark',side_effect=replaced), \
                mock.patch.object(QMessageBox,'question',return_value=QMessageBox.No), \
                mock.patch.object(self.window,'_save_state') as save:
            self.window._on_links_found(result,expected=scope)
        save.assert_not_called();self.assert_not_published()

    def startup_capture(self):
        self.assertTrue(self.bookmark,'Owned macOS fixture requires actual Core Foundation bookmarks')
        self.window.imported[self.tid][file_locations.BOOKMARK_KEY]=self.bookmark
        scope=self.window._capture_relink_scope(self.window.imported)
        with mock.patch.object(file_locations,'spotlight_matches',side_effect=AssertionError('Same-entity bookmark searched')):
            result=file_locations.repair_locations(scope['records'])
        self.assertEqual(result.moved_count,1)
        return scope,result

    def test_startup_same_entity_bookmark_saves_before_publishing_and_retains_curation(self):
        scope,result=self.startup_capture()
        self.window.titles[self.tid]='Saved manual title';self.window.custom['Owned set']=[self.tid]
        save=self.window._save_state
        def before_publication():
            self.assertEqual(str(self.window.lib.tracks_by_id[self.tid].path),self.old)
            self.window._refresh_custom.assert_not_called()
            return save()
        with mock.patch.object(self.window,'_save_state',side_effect=before_publication), \
                mock.patch.object(self.window,'_build_artist_registry'):
            self.window._on_import_locations_repaired(result,expected=scope)
        saved=StateRepository(self.window._state_repository.path).load()
        self.assertEqual(saved['imported'][self.tid]['path'],str(self.candidate))
        self.assertEqual(self.window.lib.tracks_by_id[self.tid].path,self.candidate)
        self.assertEqual(saved['title_overrides'][self.tid],'Saved manual title')
        self.assertEqual(saved['custom']['Owned set'],[self.tid])
        self.window._flash_status.assert_called_with('Relinked 1 moved file(s) ✓',15)

    def test_startup_false_save_restores_exact_records_without_track_refresh_or_success(self):
        scope,result=self.startup_capture();previous=self.window.imported;before=deepcopy(previous)
        with mock.patch.object(self.window,'_save_state',return_value=False), \
                mock.patch.object(self.window,'_build_artist_registry') as registry:
            self.window._on_import_locations_repaired(result,expected=scope)
        self.assertIs(self.window.imported,previous);self.assertEqual(self.window.imported,before)
        registry.assert_not_called();self.assert_not_published()

    def test_startup_same_entity_move_keeps_original_bookmark_if_refresh_is_unavailable(self):
        self.assertTrue(self.bookmark)
        self.window.imported[self.tid][file_locations.BOOKMARK_KEY]=self.bookmark
        scope=self.window._capture_relink_scope(self.window.imported)
        with mock.patch.object(file_locations,'create_bookmark',return_value=None):
            result=file_locations.repair_locations(scope['records'])
        self.assertEqual(result.moved_count,1)
        self.window._on_import_locations_repaired(result,expected=scope)
        self.assertEqual(self.window.imported[self.tid]['path'],str(self.candidate))
        self.assertEqual(self.window.imported[self.tid][file_locations.BOOKMARK_KEY],self.bookmark)

    def test_startup_source_aba_restore_and_newer_record_expire_exact_capture(self):
        scope,result=self.startup_capture();owner=self.window.lib;repository=self.window._state_repository
        for change in ('source-aba','restore','record','binding'):
            self.window.lib=owner
            record=deepcopy(self.window.imported[self.tid])
            with self.subTest(change=change),mock.patch.object(self.window,'_save_state') as save:
                if change=='source-aba':
                    self.window.lib=replace(owner,source='other source');self.window.lib=replace(owner)
                    self.window._on_import_locations_repaired(result,expected=scope)
                elif change=='restore':
                    with mock.patch.object(repository.area,'generation',repository.area.generation+1):
                        self.window._on_import_locations_repaired(result,expected=scope)
                elif change=='record':
                    self.window.imported[self.tid]['time']=999
                    self.window._on_import_locations_repaired(result,expected=scope)
                else:
                    owner.tracks_by_id[self.tid].source_native_id='42'
                    self.window._on_import_locations_repaired(result,expected=scope)
                    owner.tracks_by_id[self.tid].source_native_id=''
                save.assert_not_called()
            self.window.imported[self.tid]=record;self.window.lib=owner
        self.assert_not_published()

    def test_startup_legacy_spotlight_suggestion_and_replaced_bookmark_target_never_publish(self):
        scope=self.window._capture_relink_scope(self.window.imported)
        with mock.patch.object(file_locations,'spotlight_matches',return_value={self.tid:self.candidate}):
            result=file_locations.repair_locations(scope['records'])
        self.assertEqual(result.updates,{})
        with mock.patch.object(self.window,'_save_state') as save:
            self.window._on_import_locations_repaired(result,expected=scope)
        save.assert_not_called();self.assert_not_published()

        scope,result=self.startup_capture()
        replacement=self.root/'replacement.wav';replacement.write_bytes(self.candidate.read_bytes())
        replacement.replace(self.candidate)
        with mock.patch.object(self.window,'_save_state') as save:
            self.window._on_import_locations_repaired(result,expected=scope)
        save.assert_not_called();self.assert_not_published()

    def test_startup_actual_async_owner_rejects_source_aba(self):
        from PySide6.QtTest import QTest
        self.assertTrue(self.bookmark)
        self.window.imported[self.tid][file_locations.BOOKMARK_KEY]=self.bookmark
        owner=self.window.lib
        with mock.patch.object(self.window,'_save_state') as save:
            self.window._repair_import_locations()
            self.assertIsNotNone(self.window._import_location_worker)
            self.window.lib=replace(owner,source='other source');self.window.lib=replace(owner)
            remaining=1000
            while self.window._import_location_worker is not None and remaining>0:QTest.qWait(10);remaining-=10
            self.assertIsNone(self.window._import_location_worker)
        save.assert_not_called();self.assert_not_published()

    def test_startup_healthy_bookmark_backfill_is_durable_and_false_save_does_not_leak_locator(self):
        self.window.imported[self.tid]['path']=str(self.candidate)
        self.window.lib.tracks_by_id[self.tid]=imports.make_track(self.tid,self.window.imported[self.tid])
        scope=self.window._capture_relink_scope(self.window.imported)
        result=file_locations.repair_locations(scope['records'])
        self.assertEqual(result.moved_count,0)
        self.assertEqual(result.updates[self.tid].identity,'existing-path')
        before=deepcopy(self.window.imported)
        with mock.patch.object(self.window,'_save_state',return_value=False):
            self.window._on_import_locations_repaired(result,expected=scope)
        self.assertEqual(self.window.imported,before)
        self.window._flash_status.assert_not_called();self.window._reload_current_view.assert_not_called()
        self.window._on_import_locations_repaired(result,expected=scope)
        self.assertTrue(self.window.imported[self.tid][file_locations.BOOKMARK_KEY])
        saved=StateRepository(self.window._state_repository.path).load()['imported']
        self.assertEqual(saved,self.window.imported)
        self.window._flash_status.assert_not_called();self.window._reload_current_view.assert_not_called()


if __name__=='__main__':unittest.main()

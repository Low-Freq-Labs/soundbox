"""Selected-source progress and whole-namespace canonical Quit custody."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import unittest
import threading
from unittest import mock
from uuid import uuid4

from desktop.app import MainWindow
from desktop import source_jobs
from desktop.native_analysis import KEY as NATIVE
from soundbox import analysis,analysis_jobs,media_conversion_jobs
from soundbox.library import Library,Track
from soundbox.state_repository import StateRepository,read_state
from tests import test_tag_async_state as fixture


def jobs(library):
    track=next(iter(library.tracks_by_id.values()))
    local=analysis_jobs.admit([],library,[track],{'bpm':True})[0]
    record=dict(engine=analysis.ENGINE,path=str(track.path),size=100,sha256='0'*64,epoch=[1,2,100,3,4],
        duration=4.0,bpm=120.0,key='8B',beats=[[1,0,120.0],[2,500,120.0],[3,1000,120.0]],first_cue=None)
    native=dict(id=str(uuid4()),source=str(library.source),library_id=library.source_library_id,
        local_id=track.track_id,native_id=track.native_id,uuid=track.source_uuid,record=record,error='')
    media=dict(id=str(uuid4()),source=str(library.source),library_id=library.source_library_id,
        path=str(track.path),ids=[track.track_id],native=[],error='')
    return {analysis_jobs.KEY:[local],NATIVE:[native],media_conversion_jobs.KEY:[media]}


class SourceJobLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixture.TagAsyncState.setUpClass()

    def setUp(self):
        self.case=fixture.TagAsyncState();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.w=w=self.case.w
        track=Track('1','One','',Path('/synthetic/one.wav').as_uri(),source_native_id='1',
            source_uuid='00000000-0000-4000-8000-000000000001')
        w.lib=Library({'1':track},[],Path('/synthetic/a/master.db'),source_kind='rekordbox-db',source_library_id='a')
        w.tag_controller.lib=w.lib;w._flash_status=mock.Mock()
        w._device_operation_owned=lambda:False
        self.first=w.lib;self.other=replace(w.lib,source=Path('/synthetic/b/master.db'),source_library_id='b',
            tracks_by_id={'1':replace(track,location_uri=Path('/synthetic/two.wav').as_uri())})
        self.saved=jobs(self.first)
        self.closed=self.enterContext(mock.patch.object(w,'close',return_value=True))

    def save_foreign(self):
        self.w.settings.update(deepcopy(self.saved));self.w.lib=self.other
        self.assertTrue(self.w._save_state())

    def test_foreign_queues_quit_only_after_exact_checkpoint_and_resume_values_survive_restart(self):
        self.save_foreign();w=self.w;before=deepcopy(w.settings)
        self.assertTrue(MainWindow._defer_quit_for_saves(w,auto_close=True))
        self.assertFalse(self.closed.called)
        self.case.wait(lambda:self.closed.called)
        self.assertEqual(set(w._quit_saves.retained()),set(self.saved))
        self.assertEqual(w.settings,before)
        restarted=StateRepository(w._state_repository.path).load()
        self.assertEqual(restarted['settings'],before)
        w.lib=self.first
        self.assertEqual(w._quit_saves.retained(),())
        self.assertIn('Finishing saves',MainWindow._pending_save_reason(w))

    def test_foreign_error_cannot_retain_current_runnable_tail_during_quit(self):
        w=self.w;self.save_foreign()
        current=jobs(self.other)
        for key,queue in self.saved.items():
            foreign=deepcopy(queue[0]);foreign['error']='Foreign failure preserved'
            if key==analysis_jobs.KEY:foreign['state']='failed'
            w.settings[key]=[foreign,*current[key]]
        self.assertTrue(w._save_state())
        self.assertEqual(source_jobs.retained_intentions(w),{})
        self.assertTrue(MainWindow._defer_quit_for_saves(w,auto_close=True))
        self.assertIsNone(w._quit_saves.checkpoint)
        self.assertFalse(self.closed.called)
        self.assertTrue(w._quit_saves.requested)
        # Simulate the ordinary durable current-source ACK. The foreign failed
        # rows alone then obtain their own canonical checkpoint before closing.
        for key in self.saved:w.settings[key]=w.settings[key][:1]
        self.assertTrue(w._save_state());w._quit_saves.poll()
        self.case.wait(lambda:self.closed.called)
        self.assertEqual(set(w._quit_saves.retained()),set(self.saved))

    def test_restore_newer_queue_and_source_kind_invalidate_retention(self):
        self.save_foreign();w=self.w
        MainWindow._defer_quit_for_saves(w,auto_close=True);self.case.wait(lambda:self.closed.called)
        proof=w._quit_saves.verified
        w.lib=replace(self.other,source_kind='rekordbox-xml')
        self.assertEqual(w._quit_saves.retained(),())
        w.lib=self.other;w._quit_saves.verified=proof
        w.settings[media_conversion_jobs.KEY][0]['error']='Newer failure'
        self.assertEqual(w._quit_saves.retained(),())
        w.settings[media_conversion_jobs.KEY][0]['error']='';w._quit_saves.verified=proof
        w._state_repository=StateRepository(w._state_repository.path);w._state_repository.load()
        self.assertEqual(w._quit_saves.retained(),())

    def test_checkpoint_storage_failure_keeps_all_rows_and_window_open(self):
        self.save_foreign();w=self.w;before=deepcopy(w.settings)
        with mock.patch.object(w._state_repository,'verify_selected_values',side_effect=OSError('Generated checkpoint failure')):
            MainWindow._defer_quit_for_saves(w,auto_close=True)
            self.case.wait(lambda:w._quit_saves.error is not None)
        self.closed.assert_not_called();self.assertEqual(w.settings,before)
        self.assertEqual(read_state(w._state_repository.path)['settings'],before)
        self.assertEqual(w._quit_saves.retained(),())

    def test_return_to_source_during_checkpoint_cannot_close_using_foreign_queue_proof(self):
        self.save_foreign();w=self.w;entered=threading.Event();release=threading.Event()
        self.addCleanup(release.set);verify=w._state_repository.verify_selected_values
        def held(*args,**kwargs):
            entered.set()
            if not release.wait(5):raise RuntimeError('Generated checkpoint release missing')
            return verify(*args,**kwargs)
        with mock.patch.object(w._state_repository,'verify_selected_values',side_effect=held):
            MainWindow._defer_quit_for_saves(w,auto_close=True);self.case.wait(entered.is_set)
            w.lib=self.first;release.set()
            self.case.wait(lambda:not w._state_committer.pending)
        self.closed.assert_not_called();self.assertIsNotNone(w._quit_saves.error)
        self.assertIsNone(w._quit_saves.verified)
        self.assertEqual({key:w.settings[key] for key in self.saved},self.saved)

    def test_active_source_or_import_owner_still_blocks_foreign_retention(self):
        from types import SimpleNamespace
        self.save_foreign();w=self.w
        w._import_tasks=SimpleNamespace(pending=1)
        MainWindow._defer_quit_for_saves(w,auto_close=True)
        self.assertIsNone(w._quit_saves.checkpoint);self.closed.assert_not_called()
        w._import_tasks.pending=0;w._quit_saves.poll();self.case.wait(lambda:self.closed.called)

    def test_departure_drains_current_native_media_even_if_failed_and_allows_foreign_return(self):
        w=self.w
        for key in (NATIVE,media_conversion_jobs.KEY):
            for error in ('','Generated failure'):
                with self.subTest(key=key,error=error):
                    w.settings={key:[{**deepcopy(self.saved[key][0]),'error':error}]}
                    self.assertIn('Finish pending',source_jobs.departure_reason(w))
                    w.lib=self.other;self.assertEqual(source_jobs.departure_reason(w),'');w.lib=self.first
        w.settings={analysis_jobs.KEY:self.saved[analysis_jobs.KEY]}
        self.assertEqual(source_jobs.departure_reason(w),'')
        w.settings[NATIVE]=[{'unknown':'preserved'}]
        self.assertIn('attention',source_jobs.departure_reason(w))
        self.assertEqual(source_jobs.retained_intentions(w),{})

    def test_same_path_changed_dbid_cannot_publish_over_current_accepted_writes(self):
        w=self.w;w.settings.update(deepcopy(self.saved));original=w.lib
        replacement=replace(original,source_library_id='replacement')
        with mock.patch.object(w,'_save_state') as save:
            self.assertFalse(MainWindow._accept_source_curation(w,replacement,force_save=True))
        save.assert_not_called();self.assertIs(w.lib,original)
        self.assertEqual({key:w.settings[key] for key in self.saved},self.saved)

    def test_unknown_library_or_invalid_foreign_namespace_never_grants_quit_proof(self):
        self.save_foreign();w=self.w;w.lib=None
        self.assertEqual(source_jobs.retained_intentions(w),{})
        w.lib=self.other;w.settings[NATIVE][0]['record']={'broken':'preserved'}
        self.assertEqual(source_jobs.retained_intentions(w),{})
        self.assertIn('attention',MainWindow._pending_save_reason(w))

    def test_current_physical_conflict_can_quit_with_exact_saved_attention(self):
        from desktop.media_conversion import MediaConversionController
        w=self.w;current=self.saved[media_conversion_jobs.KEY][0]
        current={**current,'path':'/synthetic/shared.aif'}
        foreign={**jobs(self.other)[media_conversion_jobs.KEY][0],'path':'/synthetic/shared.flac'}
        w.settings[media_conversion_jobs.KEY]=[foreign,current];self.assertTrue(w._save_state())
        controller=MediaConversionController(w);self.addCleanup(controller.stop)
        controller.pump()
        self.assertEqual(w.settings[media_conversion_jobs.KEY][0],foreign)
        failed=w.settings[media_conversion_jobs.KEY][1]
        self.assertIn('overlaps another library',failed['error'])
        self.assertEqual({**failed,'error':''},current)
        self.assertTrue(MainWindow._defer_quit_for_saves(w,auto_close=True))
        self.case.wait(lambda:self.closed.called)
        self.assertEqual(read_state(w._state_repository.path)['settings'][media_conversion_jobs.KEY],[foreign,failed])

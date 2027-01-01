"""Automatic verified-refresh snapshots use disposable canonical state only."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from threading import Event,get_ident
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest import mock

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QFrame

from desktop.app import MainWindow
from desktop.graveyard_presentation import GraveyardPresentation
from desktop.state_commit import StateCommitter
from desktop.tag_controller import TagEditController
from desktop.task_owner import TaskOwner
from desktop.workers import OneShotTask
from soundbox import browser_cache,graveyard,graveyard_legacy,imports,libcache
from soundbox.cache_process import CacheProcess
from soundbox.library import Library,Track
from soundbox.state_repository import StateRepository,read_state
from test_graveyard_legacy import evidence,encoded,OPERATION


def saved_fixture(root):
    plan,result,old=evidence()
    scope=dict(source='/source/master.db',kind='rekordbox-db',library_id='123')
    history=graveyard_legacy.adopt({'local':old},scope,[1,2],encoded(plan),encoded(result))
    library=Library({'2':Track('2','Unrelated','','file:///canonical/other.wav',
        source_native_id='2',source_uuid=OPERATION)},[],scope['source'],
        source_kind='rekordbox-db',source_library_id='123')
    settings={'rekordbox_db_path':scope['source'],graveyard.DISPOSAL_KEY:history}
    settings[graveyard.PRESENTATION_KEY]=graveyard.prepare_presentation(
        library,library,settings,{'local','visible'},imported={})
    repository=StateRepository(root/'library.json')
    repository.save({'settings':settings,'imported':{},'hidden_tracks':{'visible':'hidden'}})
    libcache.dump(library,root/'libcache.json')
    return library,settings,repository


class AutomaticGraveyardSnapshots(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.window=QFrame();w=self.window
        self.base,w.settings,w._state_repository=saved_fixture(self.root)
        w.lib=self.base;w.imported={}
        w.custom={};w.titles={};w.overrides={};w.aliases={};w.removals={};w.playlist_additions={}
        w.hidden={'visible'};w.hidden_dates={'visible':'hidden'};w._last_xml=''
        w._state_committer=None;w._state_publication=False
        w._state_maintenance=False;w._shutting_down=False;w._rekordbox_source_verified=True
        w._refresh_worker=None;w._libcache_worker=None;w._libcache_pending=None
        w._cache_tasks=TaskOwner(w);w._oneshots=[]
        w.tag_controller=TagEditController(self.root,w,store_factory=lambda _:None)
        w.tag_controller.verified=True
        w._cache_gen=w._display_input_generation=1
        w._display_inputs=w._browser_cache_inputs=(frozenset({('2','Unrelated','')}),'policy','[]')
        w._browser_cache_key=browser_cache.fingerprint(w._display_inputs)
        w._row_cache={'2':self.base.tracks_by_id['2'].to_row()}
        self.service=CacheProcess(self.root);self.service.start();w._cache_process=self.service
        self.controller=GraveyardPresentation(w);w.graveyard_presentation=self.controller
        for name in ('_cache_library','_start_library_cache','_save_state','_save_verified_state',
                     '_commit_metadata_state','_commit_verified_metadata_state'):
            setattr(w,name,getattr(MainWindow,name).__get__(w))
        w._flash_status=mock.Mock()
        self.addCleanup(self.close)

    def close(self):
        self.controller.stop()
        committer=self.window._state_committer
        if committer is not None:committer.owner.drain()
        self.controller.tasks.drain()
        self.window._cache_tasks.drain();self.window.tag_controller.owner.drain()
        self.service.close();self.window.deleteLater();self.app.processEvents()

    def wait(self,predicate):
        deadline=time.monotonic()+4
        while not predicate() and time.monotonic()<deadline:QTest.qWait(5)
        self.assertTrue(predicate())

    def incoming(self):
        library=replace(self.base,tracks_by_id={**self.base.tracks_by_id,
            '3':Track('3','New source row','','file:///canonical/new.wav',source_native_id='3',
                source_uuid='00000000-0000-4000-8000-000000000003')})
        self.window.lib=library
        return library

    def settled(self):
        committer=self.window._state_committer
        return (self.controller.requested is None and not self.controller.active and not self.controller.tasks.pending
                and committer is not None and not committer.pending)

    def test_automatic_verified_refresh_pairs_receipt_and_keeps_prepared_browser_rows(self):
        w=self.window;library=self.incoming();w._cache_library()
        self.assertNotIn('3',libcache.load(self.root/'libcache.json').tracks_by_id)
        self.wait(self.settled)
        saved=read_state(w._state_repository.path);cold=libcache.load(self.root/'libcache.json')
        self.assertIn('3',cold.tracks_by_id)
        self.assertEqual(graveyard.disposed_ids(cold,saved['settings'],{'local'},imported={}),{'local'})
        self.assertEqual(w.settings[graveyard.PRESENTATION_KEY],saved['settings'][graveyard.PRESENTATION_KEY])
        self.assertEqual(browser_cache.load(self.root/'browsercache.json',w._browser_cache_key),w._row_cache)
        self.assertIs(w.lib,library)
        self.assertFalse(w.tag_controller.state_commit_owned)
        # Visibility is not a receipt dependency; a newly hidden historical
        # identity must already be covered by this verified presentation.
        w._state_repository.save({'hidden_tracks':{'local':'later','visible':'hidden'}})
        self.assertEqual(graveyard.disposed_ids(cold,read_state(w._state_repository.path)['settings'],
            {'local'},imported={}),{'local'})

    def test_browser_checkpoint_preserves_rows_across_replacement_and_clear(self):
        w = self.window
        self.incoming()
        base = w._row_cache['2']
        original = deepcopy(w._row_cache)
        key = w._browser_cache_key
        w._browser_cache_key = None  # The helper must use current display inputs.
        entered, release = Event(), Event()
        captured = []
        write = self.service.write_browser

        def hold(inputs, rows, **options):
            captured.append(rows)
            entered.set()
            if not release.wait(5):
                raise AssertionError('Checkpoint was never released')
            return write(inputs, rows, **options)

        with mock.patch.object(self.service, 'write_browser', side_effect=hold):
            try:
                w._cache_library()
                # The presentation timer has not yet started the checkpoint.
                w._row_cache['2'] = {**base, 'title': 'Later'}
                self.wait(entered.is_set)
                self.assertIsNot(captured[0], w._row_cache)
                self.assertIsNot(captured[0]['2'], base)
                w._row_cache.clear()
                self.assertEqual(captured[0], original)
            finally:
                release.set()
            self.wait(self.settled)
        self.assertEqual(browser_cache.load(self.root/'browsercache.json', key), original)

    def test_invalidated_browser_skips_checkpoint_but_preserves_cold_pair(self):
        w = self.window
        self.incoming()
        w._cache_gen += 1
        w._browser_cache_key = None
        with mock.patch.object(w._cache_process, 'write_browser') as checkpoint:
            w._cache_library()
            self.wait(self.settled)
            checkpoint.assert_not_called()
        cold = libcache.load(self.root / 'libcache.json')
        saved = read_state(w._state_repository.path)
        self.assertIn('3', cold.tracks_by_id)
        self.assertEqual(graveyard.disposed_ids(
            cold, saved['settings'], {'local'}, imported={}), {'local'})
        self.assertEqual(w.settings[graveyard.PRESENTATION_KEY],
                         saved['settings'][graveyard.PRESENTATION_KEY])

    def test_metadata_only_ack_retains_snapshot_without_helper_encoding(self):
        w=self.window;before=(self.root/'libcache.json').read_bytes();done=mock.Mock();failed=mock.Mock()
        library=deepcopy(w.lib);library.tracks_by_id['2'].name='New musical title'
        with mock.patch.object(self.service,'prepare',side_effect=AssertionError('Identity-preserving ACK encoded a snapshot')):
            self.assertTrue(w._commit_verified_metadata_state(library,{('title_overrides','2'):'New musical title'},(),done,failed))
            self.wait(lambda:not w._state_committer.pending)
        failed.assert_not_called();done.assert_called_once()
        self.assertEqual((self.root/'libcache.json').read_bytes(),before)
        self.assertEqual(read_state(w._state_repository.path)['title_overrides']['2'],'New musical title')

    def test_receipt_retention_repairs_missing_corrupt_and_other_source_cache_before_ack(self):
        w=self.window;path=self.root/'libcache.json';done=mock.Mock();failed=mock.Mock()
        for state in ('missing','corrupt','xml'):
            with self.subTest(cache=state):
                if state=='missing':path.unlink()
                elif state=='corrupt':path.write_bytes(b'not a snapshot')
                else:libcache.dump(replace(self.base,source='/other/library.xml',source_kind='xml'),path)
                with mock.patch.object(self.service,'prepare',wraps=self.service.prepare) as prepare:
                    self.assertTrue(w._commit_verified_metadata_state(self.base,{('title_overrides','2'):state},(),done,failed))
                    self.wait(lambda:not w._state_committer.pending)
                    prepare.assert_called_once()
                self.assertEqual(libcache.load(path).source_kind,'rekordbox-db')
                self.assertEqual(graveyard.disposed_ids(libcache.load(path),w.settings,{'local'},imported={}),{'local'})
        failed.assert_not_called();self.assertEqual(done.call_count,3)

    def test_ack_after_owner_stop_still_prepares_off_gui_and_finishes_durable_pair(self):
        w=self.window;library=self.incoming();w.lib=self.base
        w._state_committer=StateCommitter(w);w._state_committer.owner.stop();w._shutting_down=True
        done=mock.Mock();failed=mock.Mock();threads=[];prepare=self.service.prepare
        def checked(model):threads.append(get_ident());return prepare(model)
        with mock.patch.object(self.service,'prepare',side_effect=checked):
            self.assertTrue(w._commit_verified_metadata_state(library,{('title_overrides','2'):'ACK'},(),done,failed))
        done.assert_called_once();failed.assert_not_called()
        self.assertNotIn(get_ident(),threads);self.assertTrue(threads)
        self.assertIn('3',libcache.load(self.root/'libcache.json').tracks_by_id)
        self.assertFalse(w._oneshots);self.assertFalse(w.tag_controller.state_commit_owned)

    def test_metadata_ack_pairs_changed_identity_before_durable_callback(self):
        w=self.window;library=self.incoming();w.lib=self.base;failed=mock.Mock();seen=[]
        def completed():
            saved=read_state(w._state_repository.path);cold=libcache.load(self.root/'libcache.json')
            self.assertIn('3',cold.tracks_by_id)
            self.assertEqual(graveyard.disposed_ids(cold,saved['settings'],{'local'},imported={}),{'local'})
            self.assertTrue(w.tag_controller.state_commit_owned);seen.append(saved)
        self.assertTrue(w._commit_verified_metadata_state(library,{('title_overrides','2'):'ACK'},(),completed,failed))
        self.wait(lambda:not w._state_committer.pending)
        failed.assert_not_called();self.assertEqual(len(seen),1)
        self.assertIs(w.lib,self.base)

    def test_ack_joins_old_cache_publisher_and_discards_its_stale_pending_request(self):
        w=self.window;library=self.incoming();w.lib=self.base
        entered=Event();release=Event();self.addCleanup(release.set)
        def old():
            entered.set()
            if not release.wait(3):raise AssertionError('Old cache publisher did not retire')
            self.service.write(self.base,None,{},key=None)
        worker=OneShotTask(old);w._libcache_worker=worker
        w._cache_tasks.adopt(worker,lambda _job:setattr(w,'_libcache_worker',None));worker.start()
        self.assertTrue(entered.wait(2));failed=mock.Mock()
        with mock.patch.object(self.service,'prepare',wraps=self.service.prepare) as prepare:
            self.assertTrue(w._commit_verified_metadata_state(library,{('title_overrides','2'):'ACK'},(),
                lambda:setattr(w,'lib',library),failed))
            MainWindow._start_library_cache(w,self.base);QTest.qWait(5)
            self.assertTrue(w._state_publication);prepare.assert_not_called()
            release.set();self.wait(lambda:not w._state_committer.pending and w._libcache_pending is None)
            prepare.assert_called_once()
        failed.assert_not_called();self.assertEqual(w._cache_tasks.pending,0)
        self.assertIn('3',libcache.load(self.root/'libcache.json').tracks_by_id)

    def test_verified_empty_native_save_preserves_complete_history_and_stable_source(self):
        w=self.window;empty=replace(self.base,tracks_by_id={})
        self.assertTrue(w._save_verified_state(empty))
        cold=libcache.load(self.root/'libcache.json');saved=read_state(w._state_repository.path)
        self.assertEqual(cold.tracks_by_id,{})
        self.assertEqual((cold.source_kind,cold.source_library_id),('rekordbox-db','123'))
        self.assertEqual(graveyard.disposed_ids(cold,saved['settings'],{'local'},imported={}),{'local'})
        self.wait(lambda:not w._state_committer.pending)

    def test_failed_ack_preparation_preserves_old_pair_and_exact_gui_owners(self):
        w=self.window;library=self.incoming();w.lib=self.base
        before=(w._state_repository.path.read_bytes(),(self.root/'libcache.json').read_bytes())
        settings=w.settings;done=mock.Mock();failed=mock.Mock()
        with mock.patch.object(self.service,'prepare',side_effect=OSError('Generated preparation failure')):
            self.assertTrue(w._commit_verified_metadata_state(library,{('title_overrides','2'):'ACK'},(),done,failed))
            self.wait(lambda:not w._state_committer.pending)
        failed.assert_called_once();done.assert_not_called()
        self.assertEqual((w._state_repository.path.read_bytes(),(self.root/'libcache.json').read_bytes()),before)
        self.assertIs(w.settings,settings);self.assertEqual(w.titles,{})
        self.assertFalse(w.tag_controller.state_commit_owned)

    def test_shutdown_keeps_cache_available_until_deferred_verified_save_succeeds(self):
        w = self.window
        self.incoming()
        w._state_committer = StateCommitter(w)
        w._state_committer.defer_save()
        w._shutting_down = w._shutdown_waiting = True
        w._set_status_text = mock.Mock()
        w.titles['3'] = 'Deferred edit'
        with mock.patch.object(self.service, 'prepare', side_effect=OSError('snapshot failed')) as prepare:
            self.assertIs(MainWindow._finish_shutdown(w), False)
            prepare.assert_called_once()
        self.assertTrue(w._state_committer.deferred_save)
        self.assertTrue(self.service.available)
        self.assertNotIn('3', libcache.load(self.root / 'libcache.json').tracks_by_id)
        self.assertTrue(w.tag_controller.state_commit_owned)
        self.assertIs(MainWindow.shutdown(w), False)
        self.assertNotIn('3', read_state(w._state_repository.path).get('title_overrides', {}))
        self.wait(lambda: not w.tag_controller.state_commit_owned)
        MainWindow.shutdown(w)
        self.assertTrue(w._shutdown_complete)
        self.assertFalse(self.service.available)
        self.assertFalse(w._state_committer.deferred_save)
        cold = libcache.load(self.root / 'libcache.json')
        saved = read_state(w._state_repository.path)
        self.assertIn('3', cold.tracks_by_id)
        self.assertEqual(saved['title_overrides']['3'], 'Deferred edit')
        self.assertEqual(graveyard.disposed_ids(cold, saved['settings'], {'local'}, imported={}), {'local'})

    def test_verified_full_save_pairs_incoming_model_before_current_library_changes(self):
        w=self.window;library=self.incoming();w.lib=self.base;w.imported={'new':{'path':'/canonical/import.wav'}}
        threads=[];prepare=self.service.prepare
        def checked(model):threads.append(get_ident());return prepare(model)
        with mock.patch.object(self.service,'prepare',side_effect=checked):self.assertTrue(w._save_verified_state(library))
        self.assertTrue(threads);self.assertNotIn(get_ident(),threads)
        cold=libcache.load(self.root/'libcache.json');saved=read_state(w._state_repository.path)
        self.assertIn('3',cold.tracks_by_id);self.assertIn('new',cold.tracks_by_id)
        self.assertEqual(graveyard.disposed_ids(cold,saved['settings'],{'local'},imported=saved['imported']),{'local'})
        self.assertIs(w.lib,self.base)
        self.wait(lambda:not w._state_committer.pending)

    def test_full_save_inside_joined_ack_borrows_exact_continuation_without_waiting_outer_owner(self):
        w=self.window;w._state_committer=StateCommitter(w);library=self.incoming();w.lib=self.base
        done=[];failed=mock.Mock()
        def committed():
            token=w._state_committer.token
            self.assertTrue(w._state_committer.owner.pending)
            w.imported={'nested':{'path':'/canonical/nested.wav'}}
            self.assertTrue(w._save_verified_state(library))
            self.assertIs(w.tag_controller._state_commit_token,token)
            self.assertIs(w._state_committer.token,token);done.append(True)
        self.assertTrue(w._state_committer.submit({('title_overrides','2'):'ACK'},(),committed,failed))
        self.wait(lambda:not w._state_committer.pending)
        failed.assert_not_called();self.assertEqual(done,[True])
        self.assertIn('nested',libcache.load(self.root/'libcache.json').tracks_by_id)
        self.assertFalse(w.tag_controller.state_commit_owned)

    def test_timer_preference_during_full_pair_keeps_its_newer_queued_value(self):
        w=self.window;library=self.incoming();w.lib=self.base
        w.settings['theme_accent']='old';w._settings_dirty_keys={'theme_accent'}
        prepare=self.service.prepare;seen=[]
        def checked(model):
            time.sleep(.03);return prepare(model)
        def update():
            self.assertTrue(w._state_publication)
            w.settings['theme_accent']='new';w._state_committer.queue_preferences({'theme_accent':'new'});seen.append(True)
        QTimer.singleShot(0,update)
        with mock.patch.object(self.service,'prepare',side_effect=checked):self.assertTrue(w._save_verified_state(library))
        self.assertEqual(seen,[True]);self.assertEqual(w.settings['theme_accent'],'new')
        self.assertIn('theme_accent',w._settings_dirty_keys)
        self.wait(lambda:not w._state_committer.pending)
        self.assertEqual(read_state(w._state_repository.path)['settings']['theme_accent'],'new')

    def test_unverified_cache_never_supplies_renewal(self):
        w=self.window;self.incoming();w._rekordbox_source_verified=False
        before=(self.root/'libcache.json').read_bytes();w._cache_library();self.app.processEvents()
        self.assertIsNone(w._state_committer)
        self.assertEqual((self.root/'libcache.json').read_bytes(),before)

    def test_existing_refresh_and_old_cache_owner_retire_before_pair_admission(self):
        w=self.window;self.incoming();w._refresh_worker=object();w._cache_library();self.app.processEvents()
        self.assertIsNone(w._state_committer)
        entered=Event();release=Event();self.addCleanup(release.set)
        def old():entered.set();release.wait(3)
        worker=OneShotTask(old);w._libcache_worker=worker
        w._cache_tasks.adopt(worker,lambda _job:setattr(w,'_libcache_worker',None));worker.start()
        self.assertTrue(entered.wait(2));w._refresh_worker=None
        self.controller.schedule();self.app.processEvents();self.assertIsNone(w._state_committer)
        release.set();self.wait(self.settled)
        self.assertEqual(w._cache_tasks.pending,0)

    def test_storage_failure_keeps_old_pair_and_next_explicit_cache_request_retries(self):
        w=self.window;self.incoming()
        before=(w._state_repository.path.read_bytes(),(self.root/'libcache.json').read_bytes())
        with mock.patch.object(w._state_repository.area,'publish',side_effect=OSError('Generated storage refusal')):
            w._cache_library();self.wait(lambda:bool(self.controller.error) and not self.controller.active)
        self.assertEqual((w._state_repository.path.read_bytes(),(self.root/'libcache.json').read_bytes()),before)
        w._cache_library();self.wait(self.settled)
        self.assertIn('3',libcache.load(self.root/'libcache.json').tracks_by_id)

    def test_serialized_preference_commit_during_preparation_retries_fresh_without_error_logging(self):
        w=self.window;self.incoming();entered=Event();release=Event();self.addCleanup(release.set)
        prepare=self.service.prepare;calls=[]
        def held(library):
            calls.append(get_ident())
            if len(calls)==1:
                entered.set()
                if not release.wait(3):raise AssertionError('Preparation release was not delivered')
            return prepare(library)
        with mock.patch.object(self.service,'prepare',side_effect=held), \
                mock.patch('desktop.workers.LOG.exception') as logged, \
                mock.patch('desktop.graveyard_presentation.LOG.warning') as warned:
            w._cache_library();self.wait(entered.is_set)
            w.settings['waveform_zoom']=184.0
            self.assertTrue(w._state_committer.queue_preferences({'waveform_zoom':184.0}))
            self.wait(lambda:not w._state_committer.pending)
            self.assertEqual(read_state(w._state_repository.path)['settings']['waveform_zoom'],184.0)
            release.set();self.wait(self.settled)
        logged.assert_not_called();warned.assert_not_called()
        self.assertEqual(len(calls),2);self.assertNotIn(get_ident(),calls)
        self.assertEqual(self.controller.error,'')
        saved=read_state(w._state_repository.path);cold=libcache.load(self.root/'libcache.json')
        self.assertEqual(saved['settings']['waveform_zoom'],184.0)
        self.assertIn('3',cold.tracks_by_id)
        self.assertEqual(graveyard.disposed_ids(cold,saved['settings'],{'local'},imported={}),{'local'})

    def test_prepared_recipe_stale_before_commit_retries_fresh_on_the_serialized_lane(self):
        w=self.window;self.incoming();w._state_committer=StateCommitter(w)
        submit=w._state_committer.submit_prepared_cache;calls=[]
        def competing(patch,payload,committed,failed,**options):
            calls.append(patch)
            if len(calls)==1:
                settings=read_state(w._state_repository.path)['settings']
                w._state_repository.save({'settings':{**settings,'theme_accent':'newer'}})
                w.settings['theme_accent']='newer'
            return submit(patch,payload,committed,failed,**options)
        with mock.patch.object(w._state_committer,'submit_prepared_cache',side_effect=competing), \
                mock.patch('desktop.graveyard_presentation.LOG.warning') as warned:
            w._cache_library();self.wait(self.settled)
        self.assertEqual(len(calls),2);warned.assert_not_called()
        self.assertEqual(self.controller.error,'')
        self.assertEqual(read_state(w._state_repository.path)['settings']['theme_accent'],'newer')
        self.assertIn('3',libcache.load(self.root/'libcache.json').tracks_by_id)
        self.assertFalse(w.tag_controller.state_commit_owned)

    def test_stale_preparation_cannot_rebase_across_restore_or_repository_replacement(self):
        w=self.window;before=(self.root/'libcache.json').read_bytes()
        for change in ('restore','repository'):
            with self.subTest(owner=change):
                repository=StateRepository(self.root/'library.json');repository.load();w._state_repository=repository
                self.incoming();entered=Event();release=Event();self.addCleanup(release.set)
                prepare=self.service.prepare;calls=[]
                def held(library):
                    calls.append(True);entered.set()
                    if not release.wait(3):raise AssertionError('Preparation release was not delivered')
                    return prepare(library)
                with mock.patch.object(self.service,'prepare',side_effect=held):
                    w._cache_library();self.wait(entered.is_set)
                    settings=read_state(repository.path)['settings']
                    repository.save({'settings':{**settings,'owner_change':change}})
                    if change=='restore':
                        with repository.area.lock:repository.area.generation+=1
                    else:
                        replacement=StateRepository(repository.path);replacement.load();w._state_repository=replacement
                    release.set();self.wait(lambda:not self.controller.tasks.pending)
                    self.app.processEvents()
                self.assertEqual(calls,[True]);self.assertIsNone(self.controller.requested)
                self.assertFalse(self.controller.active);self.assertEqual(self.controller.error,'')
                self.assertEqual((self.root/'libcache.json').read_bytes(),before)

    def test_browser_checkpoint_failure_does_not_withhold_durable_gui_receipt(self):
        w=self.window;self.incoming()
        w._cache_process=SimpleNamespace(available=True,prepare=self.service.prepare,
            write_browser=mock.Mock(side_effect=OSError('Generated row-cache refusal')))
        w._cache_library();self.wait(self.settled)
        cold=libcache.load(self.root/'libcache.json');saved=read_state(w._state_repository.path)
        self.assertEqual(graveyard.disposed_ids(cold,saved['settings'],{'local'},imported={}),{'local'})
        self.assertEqual(w.settings[graveyard.PRESENTATION_KEY],saved['settings'][graveyard.PRESENTATION_KEY])
        self.assertEqual(self.controller.error,'')

    def test_preparation_uses_canonical_inputs_and_preserves_unadmitted_gui_drafts(self):
        w=self.window;self.incoming()
        w.imported={'draft':{'path':'/not-yet-admitted.wav'}}
        w.settings[graveyard.DISPOSAL_KEY]={**w.settings[graveyard.DISPOSAL_KEY],'draft':{'format':'future'}}
        drafts=deepcopy((w.imported,w.settings[graveyard.DISPOSAL_KEY]))
        w._cache_library();self.wait(self.settled)
        self.assertEqual((w.imported,w.settings[graveyard.DISPOSAL_KEY]),drafts)
        saved=read_state(w._state_repository.path);cold=libcache.load(self.root/'libcache.json')
        self.assertNotIn('draft',saved['settings'][graveyard.DISPOSAL_KEY])
        self.assertNotIn('draft',cold.tracks_by_id)
        self.assertEqual(graveyard.disposed_ids(cold,saved['settings'],{'local'},imported={}),{'local'})

    def test_shutdown_drains_admitted_preparation_and_receipt_before_final_save(self):
        w=self.window;self.incoming();entered=Event();release=Event();self.addCleanup(release.set)
        commit=w._state_repository.commit_patch;threads=[]
        def held(*args,**kwargs):
            self.assertFalse(w._state_repository.area.lock._is_owned())
            threads.append(get_ident());entered.set();release.wait(3)
            return commit(*args,**kwargs)
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=held):
            w._cache_library();self.wait(entered.is_set)
            self.assertTrue(w._state_publication)
            w._shutting_down=True;self.controller.stop();QTimer.singleShot(0,release.set)
            w._state_committer.owner.drain()
        self.assertTrue(all(thread!=get_ident() for thread in threads))
        w._state_repository.save({'settings':w.settings})
        saved=read_state(w._state_repository.path);cold=libcache.load(self.root/'libcache.json')
        self.assertEqual(graveyard.disposed_ids(cold,saved['settings'],{'local'},imported={}),{'local'})
        self.assertEqual(w._state_committer.owner.pending,0)

    def test_accepted_import_save_retries_refresh_using_current_canonical_inputs(self):
        w=self.window;self.incoming();entered=Event();release=Event();self.addCleanup(release.set)
        prepare=self.service.prepare
        def held(library):
            self.assertFalse(w._state_repository.area.lock._is_owned())
            entered.set();release.wait(3);return prepare(library)
        before=(self.root/'libcache.json').read_bytes()
        with mock.patch.object(self.service,'prepare',side_effect=held):
            w._cache_library();self.wait(entered.is_set)
            self.assertFalse(w._state_publication)
            self.assertFalse(w._state_committer.pending)
            w.imported={'new-import':{'path':'/canonical/imported.wav'}}
            QTimer.singleShot(0,release.set)
            self.assertTrue(MainWindow._save_state(w))
            imports.inject(w.lib,w.imported,repair_missing=False)
            release.set();self.wait(self.settled)
        self.assertEqual(read_state(w._state_repository.path)['imported'],w.imported)
        self.assertNotEqual((self.root/'libcache.json').read_bytes(),before)
        saved=read_state(w._state_repository.path)
        self.assertEqual(graveyard.disposed_ids(libcache.load(self.root/'libcache.json'),saved['settings'],
            {'local'},imported=saved['imported']),{'local'})
        self.assertEqual(self.controller.error,'')
        self.assertIn('new-import',libcache.load(self.root/'libcache.json').tracks_by_id)

    def test_source_work_start_during_preparation_discards_the_old_observation(self):
        w=self.window;self.incoming();entered=Event();release=Event();self.addCleanup(release.set)
        prepare=self.service.prepare;before=(self.root/'libcache.json').read_bytes()
        def held(library):entered.set();release.wait(3);return prepare(library)
        with mock.patch.object(self.service,'prepare',side_effect=held):
            w._cache_library();self.wait(entered.is_set)
            w.tag_controller.busy=True;w.tag_controller.changed.emit()
            release.set();self.wait(lambda:not self.controller.tasks.pending)
            w.tag_controller.busy=False;w.tag_controller.changed.emit()
        self.assertIsNone(self.controller.requested)
        self.assertFalse(self.controller.active)
        self.assertEqual((self.root/'libcache.json').read_bytes(),before)

    def test_accepted_synchronous_edit_finishes_short_pair_without_dropping_its_staged_input(self):
        w=self.window;self.incoming();entered=Event();release=Event();self.addCleanup(release.set)
        commit=w._state_repository.commit_patch
        def held(*args,**kwargs):entered.set();release.wait(3);return commit(*args,**kwargs)
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=held):
            w._cache_library();self.wait(entered.is_set)
            self.assertTrue(self.controller.active)
            w.imported={'kept-input':{'path':'/canonical/kept.wav'}}
            QTimer.singleShot(0,release.set)
            self.assertTrue(MainWindow._save_state(w))
        self.assertEqual(read_state(w._state_repository.path)['imported'],w.imported)
        self.assertFalse(w._state_publication)
        self.assertFalse(self.controller.active)

    def test_waiting_direct_save_precedes_queued_preferences_and_checkpoint(self):
        w=self.window;self.incoming();entered=Event();release=Event();self.addCleanup(release.set)
        commit=w._state_repository.commit_patch;completed=[];failed=[]
        def held(*args,**kwargs):entered.set();release.wait(3);return commit(*args,**kwargs)
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=held):
            w._cache_library();self.wait(entered.is_set)
            w.settings['waveform_zoom']=184.0
            self.assertTrue(w._state_committer.queue_preferences({'waveform_zoom':184.0}))
            w._state_committer.queue_checkpoint(lambda:('captured',{},(('settings','absent'),)),
                completed.append,failed.append,current=lambda:True)
            w.imported={'keep-queued-input':{'path':'/canonical/queued.wav'}}
            QTimer.singleShot(0,release.set)
            self.assertTrue(MainWindow._save_state(w))
            self.assertEqual(read_state(w._state_repository.path)['imported'],w.imported)
            self.assertEqual(read_state(w._state_repository.path)['settings']['waveform_zoom'],184.0)
            self.wait(lambda:not w._state_committer.pending)
        self.assertEqual(completed,['captured']);self.assertEqual(failed,[])

    def test_maintenance_cancellation_retires_pure_worker_without_a_late_pair(self):
        w=self.window;self.incoming();entered=Event();release=Event();self.addCleanup(release.set)
        prepare=self.service.prepare;before=(self.root/'libcache.json').read_bytes()
        def held(library):entered.set();release.wait(3);return prepare(library)
        with mock.patch.object(self.service,'prepare',side_effect=held):
            w._cache_library();self.wait(entered.is_set)
            self.assertEqual(len(w._oneshots),1)
            w._state_maintenance=True
            for worker in list(w._oneshots):worker.cancel()
            release.set();self.wait(lambda:not self.controller.tasks.pending)
        self.assertEqual(w._oneshots,[])
        self.assertIsNone(self.controller.requested)
        self.assertFalse(w._state_publication)
        self.assertEqual((self.root/'libcache.json').read_bytes(),before)
        w._state_maintenance=False

    def test_deferred_explicit_source_selection_survives_later_ordinary_refresh(self):
        w=self.window;self.incoming();entered=Event();release=Event();self.addCleanup(release.set)
        prepare=self.service.prepare;delivered=[]
        w._on_refresh_done=lambda library,**options:delivered.append((library,options))
        def held(library):entered.set();release.wait(3);return prepare(library)
        with mock.patch.object(self.service,'prepare',side_effect=held):
            w._cache_library();self.wait(entered.is_set)
            selected=replace(self.base,source='/selected/master.db',source_library_id='456')
            self.controller.defer_refresh(selected,{'selection_path':'/selected/master.db'})
            self.controller.defer_refresh(self.base,{'selection_path':None})
            release.set();self.wait(self.settled)
        self.assertEqual(delivered,[(selected,{'selection_path':'/selected/master.db'})])


class AutomaticGraveyardWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_xml_round_trip_pairs_each_source_selection_before_cache_refresh_callbacks(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();base,_settings,repository=saved_fixture(root)
            repository.save({'hidden_tracks':{'local':'disposed','visible':'hidden'}})
            with mock.patch.object(MainWindow,'_refresh_devices'), \
                    mock.patch('soundbox.rekordbox_db.db_available',return_value=False), \
                    mock.patch('soundbox.rekordbox_db.load_live',side_effect=AssertionError('No live source')):
                window=MainWindow(isolated_dir=root)
                try:
                    for controller,method in ((window.graveyard_controller,'prepare_library'),
                            (window.native_analysis_controller,'discover'),(window.media_controller,'discover')):
                        self.enterContext(mock.patch.object(controller,method))
                    self.enterContext(mock.patch.object(window,'_resume_analysis_jobs'))
                    xml=Library({},[],'/other/library.xml',source_kind='xml')
                    with mock.patch('desktop.app.engine.load_library',return_value=xml):
                        self.assertTrue(window.open_library('/other/library.xml'))
                    self.assertEqual(libcache.load(root/'libcache.json').source_kind,'xml')
                    self.assertEqual(libcache.load(root/'libcache.json').tracks_by_id,{})
                    self.assertEqual(read_state(window._data_file)['last_xml'],'/other/library.xml')
                    self.app.processEvents()
                    self.assertTrue(window._on_refresh_done(base,selection_path=str(base.source),prepared_native_ids=()))
                    cold=libcache.load(root/'libcache.json');saved=read_state(window._data_file)
                    self.assertEqual(cold.source_kind,'rekordbox-db')
                    self.assertEqual(graveyard.disposed_ids(cold,saved['settings'],{'local'},imported=saved['imported']),{'local'})
                finally:window.shutdown();window.close();window.deleteLater();self.app.processEvents()
                cold=MainWindow(isolated_dir=root)
                try:
                    self.assertFalse(cold.tag_controller.verified)
                    self.assertIn('local',cold.hidden);self.assertEqual(cold.graveyard_controller.ids(),{'visible'})
                    self.assertEqual(cold._grave.topLevelItemCount(),1)
                finally:cold.shutdown();cold.close();cold.deleteLater();self.app.processEvents()

    def test_real_verified_refresh_renews_pair_and_cold_constructor_keeps_complete_history(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();base,_settings,repository=saved_fixture(root)
            repository.save({'hidden_tracks':{'local':'disposed','visible':'hidden'}})
            with mock.patch.object(MainWindow,'_refresh_devices'), \
                    mock.patch('soundbox.rekordbox_db.db_available',return_value=False), \
                    mock.patch('soundbox.rekordbox_db.load_live',side_effect=AssertionError('No live source')):
                window=MainWindow(isolated_dir=root)
                try:
                    self.assertIn('local',window.hidden)
                    self.assertEqual(window.graveyard_controller.ids(),{'visible'})
                    for controller,method in ((window.graveyard_controller,'prepare_library'),
                                              (window.native_analysis_controller,'discover'),
                                              (window.media_controller,'discover')):
                        self.enterContext(mock.patch.object(controller,method))
                    self.enterContext(mock.patch.object(window,'_resume_analysis_jobs'))
                    incoming=replace(base,tracks_by_id={**base.tracks_by_id,
                        '3':Track('3','New native','','file:///canonical/new.wav',source_native_id='3',
                            source_uuid='00000000-0000-4000-8000-000000000003')})
                    self.assertTrue(window._on_refresh_done(incoming,prepared_native_ids=()))
                    deadline=time.monotonic()+5
                    while (window.graveyard_presentation.requested is not None
                           or window.graveyard_presentation.active
                           or window.graveyard_presentation.tasks.pending
                           or window._state_committer is not None and window._state_committer.pending):
                        if time.monotonic()>=deadline:self.fail('Automatic snapshot did not settle')
                        QTest.qWait(5)
                    self.assertEqual(window.graveyard_presentation.error,'')
                    self.assertIn('3',libcache.load(root/'libcache.json').tracks_by_id)
                finally:
                    window.shutdown();window.close();window.deleteLater();self.app.processEvents()
                cold=MainWindow(isolated_dir=root)
                try:
                    # Inspect directly after construction, before queued repairs.
                    self.assertFalse(cold.tag_controller.verified)
                    self.assertIn('local',cold.hidden)
                    self.assertIn('3',cold.lib.tracks_by_id)
                    self.assertEqual(cold.graveyard_controller.ids(),{'visible'})
                    self.assertEqual(cold._grave.topLevelItemCount(),1)
                finally:
                    cold.shutdown();cold.close();cold.deleteLater();self.app.processEvents()


if __name__=='__main__':unittest.main()

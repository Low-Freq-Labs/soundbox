"""Import Discard/failure preserves metadata dependencies and normal Quit proof."""
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
from uuid import uuid4

from PySide6.QtWidgets import QApplication, QMessageBox

from desktop.app import MainWindow
from desktop.metadata_controller import IMPORT_REGISTRATION_CANCELLED, KEY
from desktop.quit_saves import failed_intentions
from soundbox import alias_intents, shared_imports, rekordbox_metadata_store as metadata
from soundbox.library import Library, Track
from soundbox.native_identity import Binding
from soundbox.native_media import MediaIdentity
from soundbox.native_registration_plan import REQUEST_FORMAT, make_claim
from soundbox.state_repository import StateRepository


class ImportMetadataCancellation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.area=self.enterContext(tempfile.TemporaryDirectory());self.root=Path(self.area).resolve()
        # Hold signal-connected scheduling before controllers capture the slots.
        self.enterContext(mock.patch('desktop.metadata_controller.MetadataController.schedule'))
        self.enterContext(mock.patch('desktop.shared_imports.SharedImportController.schedule'))
        with mock.patch('soundbox.rekordbox_db.db_available',return_value=False), \
                mock.patch.object(MainWindow,'_refresh_devices'):
            self.w=MainWindow(isolated_dir=self.root/'state')
            # Finish empty-window startup before admitting fixture imports;
            # an initial bookmark repair must not race a simulated Quit proof.
            self.app.processEvents()
        self.addCleanup(self.close)
        # No source work runs. Admission and canonical persistence use the real
        # default controllers; only the later source scheduling is held here.
        for controller in (self.w.shared_import_controller,self.w.metadata_controller):
            controller.timer.stop()
        self.enterContext(mock.patch('desktop.metadata_controller.native.load_authority',return_value=object()))
        self.w.lib=Library({},[],str(self.root/'master.db'),source_kind='rekordbox-db',source_library_id='123')
        self.w.tag_controller.configure(self.w.lib,True)
        self.assertTrue(self.w.tag_controller.set_native_version_observation(
            (str(self.w.lib.source), self.w.lib.source_library_id), metadata.NATIVE_VERSION))
        # This dependency fixture already supplies a fake legacy authority and
        # holds source dispatch. Model its corresponding prepared GUI fact;
        # this is no qualification or grant for an actual native database.
        tags=self.w.tag_controller
        prepared=(str(self.w.lib.source),self.w.lib.source_library_id,tags.metadata_permission_epoch)
        permission_reason=tags.native_permission_reason
        def prepared_reason(domain,capability=None):
            library=self.w.lib;authority=metadata.load_authority
            if (domain=='metadata' and capability is None and library is not None
                    and library.source_kind=='rekordbox-db' and tags.verified
                    and (str(library.source),library.source_library_id,tags.metadata_permission_epoch)==prepared
                    and not tags.native_version_reason() and isinstance(authority,mock.Mock)
                    and authority.return_value is not None):
                return ''
            return permission_reason(domain,capability)
        self.enterContext(mock.patch.object(tags,'native_permission_reason',side_effect=prepared_reason))
        self.path=self.root/'import.wav';self.path.write_bytes(b'generated import identity')
        self.track=Track('sb-import','Original','Artist',self.path.as_uri(),imported=True)
        self.w.lib.tracks_by_id[self.track.track_id]=self.track
        self.w.imported={self.track.track_id:dict(path=str(self.path),size=self.path.stat().st_size,time=0)}
        self.w.settings['analysis']=dict(automatic=False)
        self.assertTrue(self.w._queue_shared_import([self.track],dict(kind='collection')))
        self.assertTrue(self.enqueue_durable(self.track.track_id,dict(title='Kept title')))
        self.before=deepcopy(StateRepository(self.w._data_file).load())

    def close(self):
        self.w.shutdown();self.w.close();self.w.deleteLater();self.app.processEvents()

    def enqueue_durable(self,*args,**kwargs):
        """Seed the real canonical dependency while native scheduling is held."""
        controller=self.w.metadata_controller
        blocked=controller.timer.blockSignals(True)
        try:
            accepted=controller.enqueue(*args,**kwargs)
            controller.timer.stop()
            if accepted and controller.admission_pending:
                self.wait_for(lambda:not controller.admission_pending or bool(controller.admission_error))
            self.assertFalse(controller.admission_error)
            if accepted:
                self.wait_for(lambda:not self.w._metadata_registry_pending()
                    and not self.w._metadata_registry_tasks.pending)
            return bool(accepted)
        finally:
            controller.timer.stop();controller.timer.blockSignals(blocked)

    def discard(self,*,confirm=None):
        with mock.patch('desktop.shared_imports.QMessageBox.question',
                side_effect=confirm if confirm else lambda *_:QMessageBox.Yes):
            self.w.shared_import_controller.discard()
            self.wait_for(lambda: not self.w.shared_import_controller.cancelling
                          and not self.w.tag_controller.owned)

    def test_discard_marks_only_dependent_metadata_and_quit_can_verify_its_retention(self):
        self.discard();saved=StateRepository(self.w._data_file).load()
        self.assertEqual(saved['settings'][shared_imports.KEY],[])
        pending=saved['settings'][KEY]
        self.assertTrue(pending[0]['error'])
        self.assertIn('Import this file again',pending[0]['error'])
        self.assertEqual({**pending[0],'error':''},self.before['settings'][KEY][0])
        self.assertEqual(saved['title_overrides'],self.before['title_overrides'])
        self.assertEqual(saved['settings'][alias_intents.ORIGINS],self.before['settings'][alias_intents.ORIGINS])
        self.assertEqual(saved['imported'],self.before['imported'])
        retained=failed_intentions(self.w.settings)
        self.assertEqual(retained[KEY],pending)
        self.assertEqual(self.w._pending_save_reason(retained=retained),'')
        # Exercise normal Quit's canonical checkpoint and auto-close continuation.
        from PySide6.QtTest import QTest
        with mock.patch.object(self.w,'close',return_value=True) as close:
            self.assertTrue(self.w._defer_quit_for_saves(auto_close=True))
            for _ in range(200):
                if close.called:break
                QTest.qWait(5)
            close.assert_called_once()
        self.assertIsNone(self.w._quit_saves.error)
        self.assertIn(KEY,self.w._quit_saves.retained())
        self.assertEqual(StateRepository(self.w._data_file).load(),saved)

    def test_retry_waits_for_exact_runnable_reimport_then_preserves_the_intention(self):
        self.discard();w=self.w;controller=w.metadata_controller
        original=deepcopy(controller.pending[0]);before=w._data_file.read_bytes();owner=controller.pending
        with mock.patch.object(w,'_save_state') as save,mock.patch.object(w,'_flash_status') as status:
            self.assertFalse(controller.retry())
        save.assert_not_called();self.assertIs(controller.pending,owner)
        self.assertEqual(w._data_file.read_bytes(),before)
        self.assertIn('Import this file again',status.call_args.args[0])
        for change in ('source','library_id','local_id','path','failed'):
            with self.subTest(change=change):
                rows=shared_imports.admit([],w.lib,[self.track],dict(kind='collection'),{})
                if change=='source':rows[0]['source']=str(self.root/'other.db')
                elif change=='library_id':rows[0]['library_id']='456'
                elif change=='local_id':rows[0]['tracks'][0]['id']='sb-other'
                elif change=='path':rows[0]['tracks'][0]['path']=str(self.root/'other.wav')
                else:rows[0]['error']='Independent registration failure'
                w.settings[shared_imports.KEY]=rows
                with mock.patch.object(w,'_save_state') as save:self.assertFalse(controller.retry())
                save.assert_not_called();self.assertEqual(controller.pending,[original])
        w.settings[shared_imports.KEY]=[]
        self.assertTrue(w._queue_shared_import([self.track],dict(kind='collection')))
        self.assertTrue(controller.retry())
        self.assertEqual(controller.pending,[{**original,'error':'','retry':True}])
        self.assertEqual(StateRepository(w._data_file).load()['settings'][KEY],controller.pending)

    def test_cancellation_save_failure_restores_exact_metadata_queue_and_curation(self):
        w=self.w;owner=w.settings[KEY];origins=w.settings[alias_intents.ORIGINS]
        before=w._data_file.read_bytes()
        with mock.patch.object(w,'_save_state',return_value=False) as save:
            self.discard()
            save.assert_called()
        self.assertIs(w.settings[KEY],owner);self.assertIs(w.settings[alias_intents.ORIGINS],origins)
        self.assertEqual(w._data_file.read_bytes(),before)
        self.assertTrue(w.shared_import_controller.pending)
        self.assertFalse(w.tag_controller.admission_paused)

    def test_later_exact_producer_survives_confirmation_even_when_it_needs_attention(self):
        w=self.w;original=deepcopy(w.settings[KEY])
        def confirm(*_):
            self.assertTrue(w.tag_controller.admission_paused)
            self.assertTrue(w._queue_shared_import([self.track],dict(kind='collection')))
            rows=w.settings[shared_imports.KEY]
            w.settings[shared_imports.KEY]=[rows[0],{**rows[1],'error':'Independent registration failure'}]
            self.assertTrue(w._save_state())
            return QMessageBox.Yes
        self.discard(confirm=confirm)
        self.assertEqual(len(w.shared_import_controller.pending),1)
        self.assertEqual(w.settings[KEY],original)
        self.assertEqual(StateRepository(w._data_file).load()['settings'][KEY],original)

    def test_cancellation_preserves_foreign_bound_captured_and_independently_failed_rows(self):
        w=self.w;base=w.settings[KEY][0];rows=[base]
        for change in ('source','library_id','local_id','path','bound','captured','error'):
            row={**deepcopy(base),'id':uuid4().hex}
            if change=='source':row['source']=str(self.root/'other.db')
            elif change=='library_id':row['library_id']='456'
            elif change=='local_id':row['local_id']='sb-other'
            elif change=='path':row['path']=str(self.root/'other.wav')
            elif change=='error':row['error']='Independent metadata error'
            else:
                row.update(native_id='42',track_uuid='00000000-0000-4000-8000-000000000042')
                if change=='captured':
                    row['request']=metadata.request_for(row['library_id'],row['native_id'],row['track_uuid'],
                        row['path'],row['field'],row['value'],'Original',operation_id=row['id'])
            rows.append(row)
        w.settings[KEY]=rows;self.assertTrue(w._save_state());before=deepcopy(rows)
        self.discard()
        self.assertEqual(w.settings[KEY],[{**before[0],'error':IMPORT_REGISTRATION_CANCELLED},*before[1:]])
        for prior,current in zip(rows[1:],w.settings[KEY][1:],strict=True):self.assertIs(current,prior)

    def bind_native(self,*,uuid='00000000-0000-4000-8000-000000000042',alias=''):
        binding=Binding(self.track.track_id,str(self.w.lib.source),'123','42',uuid,str(self.path),alias)
        self.w.settings[shared_imports.BINDINGS]=[asdict(binding)]
        track=replace(self.track,imported=False,source_native_id='42',source_uuid=uuid,source_native_path=alias)
        self.w.lib=replace(self.w.lib,tracks_by_id={track.track_id:track})
        self.w.tag_controller.configure(self.w.lib,True)
        return track

    def test_verified_native_binding_allows_completed_reuse_and_recovery_retry(self):
        self.discard();original=deepcopy(self.w.settings[KEY][0])
        self.bind_native(alias=str(self.root/'native-alias.wav'))
        self.assertTrue(self.w.metadata_controller.retry())
        self.assertEqual(self.w.settings[KEY],[{**original,'error':'','retry':True}])
        # A fresh unstarted registration can be discarded without failing an
        # intention whose exact native identity is already verified.
        self.assertTrue(self.w._queue_shared_import([self.track],dict(kind='collection')))
        self.discard();self.assertFalse(self.w.settings[KEY][0]['error'])

    def test_saved_binding_without_matching_verified_native_row_cannot_revive_retry(self):
        self.discard()
        self.assertIn('Import this file again', self.w.settings[KEY][0]['error'])
        self.bind_native();owner=self.w.settings[KEY]
        track=self.w.lib.tracks_by_id[self.track.track_id]
        for change in ('uuid','path','alias','imported','unverified','issue'):
            with self.subTest(change=change):
                altered=track;issues={};self.w.tag_controller.verified=True
                if change=='uuid':altered=replace(track,source_uuid=str(uuid4()))
                elif change=='path':altered=replace(track,location_uri=(self.root/'other.wav').as_uri())
                elif change=='alias':altered=replace(track,source_native_path=str(self.root/'other.wav'))
                elif change=='imported':altered=replace(track,imported=True)
                elif change=='unverified':self.w.tag_controller.verified=False
                else:issues={track.track_id:'Unresolved identity'}
                self.w.lib=replace(self.w.lib,tracks_by_id={track.track_id:altered},source_binding_issues=issues)
                with mock.patch.object(self.w,'_save_state') as save:
                    self.assertFalse(self.w.metadata_controller.retry())
                save.assert_not_called();self.assertIs(self.w.settings[KEY],owner)

    def test_prepared_cancellation_reconciles_native_binding_before_dependency_save(self):
        w=self.w;controller=w.shared_import_controller
        uid='00000000-0000-4000-8000-000000000042'
        binding=asdict(Binding(self.track.track_id,str(w.lib.source),'123','42',uid,str(self.path)))
        before=deepcopy(w.settings[KEY]);job=deepcopy(controller.pending[0])
        audio=MediaIdentity(str(self.path),(1,42,100,1,1),'a'*64,3,'wav','pcm_s16le',3,1,1)
        job['request']=dict(format=REQUEST_FORMAT,operation_id=job['id'],source=str(w.lib.source),
            library_id='123',schema_sha256='a'*64,tracks=[make_claim(self.track.track_id,audio,
                native_id='42',native_uuid=uid,timestamp='2026-01-01 00:00:00.000 +00:00',day='2026-01-01')])
        w.settings[shared_imports.KEY]=[job];self.assertTrue(w._save_state())
        native=replace(self.track,track_id='42',imported=False,source_native_id='42',source_uuid=uid)
        fresh=replace(w.lib,tracks_by_id={'42':native})
        publications=[]
        def publish(library,**_):
            saved=StateRepository(w._data_file).load()['settings']
            self.assertEqual(saved[KEY],before)
            self.assertEqual(saved[shared_imports.BINDINGS],[binding])
            self.assertEqual(saved[shared_imports.KEY],[])
            publications.append(library)
        store=SimpleNamespace(committed_bindings=mock.Mock(return_value=[binding]),
                              acknowledgement=mock.Mock(return_value=None))
        with mock.patch.object(w.tag_controller,'_recover_pending'), \
                mock.patch.object(controller,'_registration',return_value=store), \
                mock.patch.object(controller,'loader',return_value=fresh), \
                mock.patch.object(w,'_on_refresh_done',side_effect=publish):
            self.discard()
            from PySide6.QtTest import QTest
            for _ in range(200):
                if not w.tag_controller.owned:break
                QTest.qWait(5)
            self.assertFalse(w.tag_controller.owned)
        self.assertEqual(publications,[fresh]);store.committed_bindings.assert_called_once_with(job['request'])
        store.acknowledgement.assert_called_once_with(job['request'], renewed=False, cancelled=True)
        self.assertEqual(w.settings[KEY],before)
        self.assertEqual(w.settings[shared_imports.KEY],[])

    def fail_registration(self,*,durable=True,error='Generated registration failed before native admission'):
        w=self.w;producer=deepcopy(w.shared_import_controller.pending[0]);metadata_before=deepcopy(w.settings[KEY])
        with mock.patch.object(w,'_native_pending_changed'),mock.patch.object(w,'_native_reconcile_source'):
            if durable:w.shared_import_controller.fail(error,producer['id'])
            else:
                with mock.patch.object(w,'_save_state',return_value=False):
                    w.shared_import_controller.fail(error,producer['id'])
        self.assertTrue(w.shared_import_controller.pending[0]['error'])
        self.assertEqual(w.settings[KEY],metadata_before)

    def test_quit_parks_queued_registration_with_exact_dependent_title(self):
        w = self.w
        self.assertIsNone(w.metadata_controller.import_failure_retention_capture())
        self.assertFalse(w.shared_import_controller.pending[0]['error'])
        with mock.patch.object(w, 'close', return_value=True) as close, \
                mock.patch.object(w.tag_controller, 'run_registration_job') as registration:
            self.assertTrue(w._defer_quit_for_saves(auto_close=True))
            self.wait_for(lambda: close.called)
            close.assert_called_once()
            registration.assert_not_called()
        self.assertTrue({KEY, shared_imports.KEY} <= set(w._quit_saves.retained()))
        self.assertEqual(StateRepository(w._data_file).load(), self.before)
        w.imported[self.track.track_id]['path'] += '.changed'
        self.assertFalse(w._quit_saves.retained())

    def test_explicit_quit_proves_import_dependencies_alongside_a_native_title(self):
        w = self.w
        self.fail_registration()
        native = Track('other', 'Other song', 'Artist', (self.root/'other.wav').as_uri(),
                       source_native_id='42', source_uuid=str(uuid4()))
        w.lib.tracks_by_id[native.track_id] = native
        self.assertTrue(self.enqueue_durable(native.track_id, dict(title='Another title')))
        before = StateRepository(w._data_file).load()
        self.assertIsNone(w.metadata_controller.import_failure_retention_capture())
        with mock.patch.object(w, 'close', return_value=True) as close:
            self.assertTrue(w._defer_quit_for_saves(auto_close=True))
            self.wait_for(lambda: close.called)
        self.assertTrue({KEY, shared_imports.KEY} <= set(w._quit_saves.retained()))
        self.assertEqual(StateRepository(w._data_file).load(), before)
        w.lib.source_binding_issues[self.track.track_id] = 'Changed binding'
        self.assertFalse(w._quit_saves.retained())

    def test_failed_registration_retains_unchanged_dependent_metadata_for_verified_normal_quit(self):
        from PySide6.QtTest import QTest
        self.fail_registration();w=self.w;saved=StateRepository(w._data_file).load()
        self.assertEqual(saved['settings'][KEY],self.before['settings'][KEY])
        self.assertFalse(saved['settings'][KEY][0]['error'])
        self.assertEqual(saved['title_overrides'],self.before['title_overrides'])
        self.assertEqual(saved['settings'][alias_intents.ORIGINS],self.before['settings'][alias_intents.ORIGINS])
        self.assertEqual(saved['imported'],self.before['imported'])
        with mock.patch.object(w,'close',return_value=True) as close, \
                mock.patch.object(w.tag_controller,'_run_source_job') as source, \
                mock.patch.object(w.tag_controller,'run_registration_job') as registration:
            self.assertTrue(w._defer_quit_for_saves(auto_close=True))
            for _ in range(200):
                if close.called:break
                QTest.qWait(5)
            close.assert_called_once();source.assert_not_called();registration.assert_not_called()
        self.assertIsNone(w._quit_saves.error)
        previous=w._quit_saves._metadata_retention[1]
        self.assertTrue(w.metadata_controller.import_failure_retention_current(previous),'Dependency capture changed after close continuation')
        self.assertIn(KEY,w._quit_saves.retained())
        self.assertIn(shared_imports.KEY,w._quit_saves.retained())
        self.assertEqual(StateRepository(w._data_file).load(),saved)

    def wait_for(self,predicate):
        from PySide6.QtTest import QTest
        for _ in range(500):
            if predicate():return
            QTest.qWait(5)
        self.fail('Generated Quit dependency proof did not settle')

    def test_all_uncaptured_fields_behind_failed_producer_are_retained_without_new_errors(self):
        w=self.w
        self.assertTrue(self.enqueue_durable(self.track.track_id,dict(artist='Kept artist')))
        self.fail_registration();saved=StateRepository(w._data_file).load()
        self.assertEqual(len(w.metadata_controller.pending),2)
        self.assertIsNotNone(w.metadata_controller.import_failure_retention_capture())
        with mock.patch.object(w,'close',return_value=True) as close:
            self.assertTrue(w._defer_quit_for_saves(auto_close=True));self.wait_for(lambda:close.called)
            close.assert_called_once()
        self.assertEqual(StateRepository(w._data_file).load(),saved)
        self.assertTrue(all(not row['error'] and row['request'] is None for row in w.metadata_controller.pending))

    def test_ram_only_producer_error_never_authorizes_quit_or_changes_canonical_values(self):
        self.fail_registration(durable=False);w=self.w
        before=StateRepository(w._data_file).load();self.assertEqual(before,self.before)
        with mock.patch.object(w,'close',return_value=True) as close:
            self.assertTrue(w._defer_quit_for_saves(auto_close=True))
            self.wait_for(lambda:w._quit_saves.error is not None)
            close.assert_not_called()
        self.assertEqual(StateRepository(w._data_file).load(),before)
        self.assertEqual(w.metadata_controller.pending,before['settings'][KEY])

    def test_retry_import_expires_quit_proof_and_preserves_original_metadata_intentions(self):
        self.fail_registration();w=self.w;metadata_before=deepcopy(w.metadata_controller.pending)
        producer_before=deepcopy(w.shared_import_controller.pending[0])
        with mock.patch.object(w,'close',return_value=True) as close:
            self.assertTrue(w._defer_quit_for_saves(auto_close=True));self.wait_for(lambda:close.called)
        self.assertIn(KEY,w._quit_saves.retained())
        w.shared_import_controller.retry()
        self.assertEqual(w._quit_saves.retained(),())
        self.assertIsNone(w.metadata_controller.import_failure_retention_capture())
        self.assertEqual(w.metadata_controller.pending,metadata_before)
        self.assertEqual(w.shared_import_controller.pending[0]['id'],producer_before['id'])
        self.assertFalse(w.shared_import_controller.pending[0]['error'])
        self.assertTrue(w.shared_import_controller.pending[0]['retry'])
        self.assertEqual(StateRepository(w._data_file).load()['settings'][KEY],metadata_before)

    def test_historical_pcm_failure_is_retained_without_automatic_retry(self):
        w = self.w
        error = 'Only integer PCM WAVE is supported'
        self.fail_registration(error=error)
        saved = StateRepository(w._data_file).load()
        self.assertEqual(saved['settings'][shared_imports.KEY][0]['error'], error)
        self.assertEqual(saved['settings'][KEY], self.before['settings'][KEY])
        with mock.patch.object(w.tag_controller, 'run_registration_job') as registration, \
                mock.patch.object(w, 'close', return_value=True) as close:
            w.shared_import_controller.pump()
            self.assertIsNotNone(w.metadata_controller.import_failure_retention_capture())
            self.assertTrue(w._defer_quit_for_saves(auto_close=True))
            self.wait_for(lambda: close.called)
            registration.assert_not_called()
        self.assertTrue({KEY, shared_imports.KEY} <= set(w._quit_saves.retained()))
        self.assertEqual(StateRepository(w._data_file).load(), saved)

    def test_failed_producer_and_metadata_classification_requires_every_exact_dependency(self):
        self.fail_registration();w=self.w;controller=w.metadata_controller
        imports=w.settings[shared_imports.KEY];pending=w.settings[KEY];before=w._data_file.read_bytes()
        for change in ('source','library_id','local_id','path','runnable-exact','runnable-other'):
            with self.subTest(change=change):
                rows=deepcopy(imports)
                if change=='source':rows[0]['source']=str(self.root/'other.db')
                elif change=='library_id':rows[0]['library_id']='456'
                elif change=='local_id':rows[0]['tracks'][0]['id']='sb-other'
                elif change=='path':rows[0]['tracks'][0]['path']=str(self.root/'other.wav')
                else:
                    later={**deepcopy(rows[0]),'id':str(uuid4()),'error':''}
                    if change=='runnable-other':later['tracks'][0]['id']='sb-other'
                    rows.append(later)
                w.settings[shared_imports.KEY]=rows
                self.assertEqual(w.shared_import_controller.queue_error(),'')
                self.assertIsNone(controller.import_failure_retention_capture())
        w.settings[shared_imports.KEY]=imports
        for change in ('source','library_id','local_id','path','bound','captured','unrelated-tail','error'):
            with self.subTest(change=change):
                rows=deepcopy(pending);row=rows[0]
                if change=='source':row['source']=str(self.root/'other.db')
                elif change=='library_id':row['library_id']='456'
                elif change=='local_id':row['local_id']='sb-other'
                elif change=='path':row['path']=str(self.root/'other.wav')
                elif change=='error':row['error']='Independent metadata failure'
                elif change=='unrelated-tail':rows.append({**deepcopy(row),'id':uuid4().hex,'local_id':'sb-other'})
                else:
                    row.update(native_id='42',track_uuid='00000000-0000-4000-8000-000000000042')
                    if change=='captured':row['request']=metadata.request_for(row['library_id'],row['native_id'],
                        row['track_uuid'],row['path'],row['field'],row['value'],'Original',operation_id=row['id'])
                w.settings[KEY]=rows;self.assertIsNone(controller.import_failure_retention_capture())
        w.settings[KEY]=pending
        self.assertEqual(w._data_file.read_bytes(),before)
        self.assertIsNotNone(controller.import_failure_retention_capture())

    def test_dependency_proof_expires_after_source_track_binding_or_restore_owner_changes(self):
        self.fail_registration();w=self.w;controller=w.metadata_controller
        captured=controller.import_failure_retention_capture();self.assertIsNotNone(captured)
        repository=w._state_repository;library=w.lib;original=library.tracks_by_id[self.track.track_id]
        for change in ('library-owner','source','uuid','path','raw-path','imported','native-id','binding-issue',
                       'unverified','repository','restore-generation','controller-owner','producer-owner'):
            with self.subTest(change=change):
                epoch=repository.area.generation;verified=w.tag_controller.verified
                imports=w.shared_import_controller
                try:
                    if change=='library-owner':w.lib=replace(library)
                    elif change=='source':w.lib=replace(library,source=str(self.root/'other.db'))
                    elif change=='uuid':original.source_uuid='00000000-0000-4000-8000-000000000042'
                    elif change=='path':original.location_uri=(self.root/'other.wav').as_uri()
                    elif change=='raw-path':original.source_native_path=str(self.root/'other-native.wav')
                    elif change=='imported':original.imported=False
                    elif change=='native-id':original.source_native_id='42'
                    elif change=='binding-issue':library.source_binding_issues={self.track.track_id:'Changed identity'}
                    elif change=='unverified':w.tag_controller.verified=False
                    elif change=='repository':w._state_repository=StateRepository(self.root/'other-state'/'library.json')
                    elif change=='restore-generation':repository.area.generation+=1
                    elif change=='controller-owner':w.metadata_controller=SimpleNamespace()
                    else:w.shared_import_controller=SimpleNamespace(failed_dependency_queue=lambda:imports.pending)
                    self.assertFalse(controller.import_failure_retention_current(captured))
                finally:
                    w.lib=library;w._state_repository=repository;repository.area.generation=epoch
                    w.tag_controller.verified=verified;w.metadata_controller=controller;w.shared_import_controller=imports
                    original.source_uuid='';original.location_uri=self.path.as_uri();original.source_native_path=''
                    original.imported=True;original.source_native_id='';library.source_binding_issues={}
        self.bind_native();self.assertIsNone(controller.import_failure_retention_capture())

    def test_checkpoint_token_exception_never_relaxes_source_admission_or_other_ownership(self):
        self.fail_registration();w=self.w;controller=w.metadata_controller;tags=w.tag_controller
        captured=controller.import_failure_retention_capture();self.assertIsNotNone(captured)
        token=object();self.assertTrue(tags.reserve_state_commit(token))
        try:
            self.assertTrue(tags.owned);self.assertTrue(tags.source_job_owned)
            self.assertFalse(tags.state_commit_only(None));self.assertFalse(tags.state_commit_only(object()))
            self.assertTrue(tags.state_commit_only(token))
            self.assertIsNone(controller.import_failure_retention_capture())
            self.assertFalse(controller.import_failure_retention_current(captured,checkpoint_token=object()))
            self.assertTrue(controller.import_failure_retention_current(captured,checkpoint_token=token))
            work=mock.Mock();completed=mock.Mock()
            self.assertFalse(tags._run_source_job('metadata',work,completed));work.assert_not_called();completed.assert_not_called()
            tags.admission_paused=True
            self.assertFalse(tags.state_commit_only(token))
            self.assertFalse(controller.import_failure_retention_current(captured,checkpoint_token=token))
        finally:tags.admission_paused=False;tags.release_state_commit(token)
        self.assertTrue(controller.import_failure_retention_current(captured))

    def test_runnable_native_metadata_tail_cannot_share_failed_import_retention(self):
        self.fail_registration();w=self.w;controller=w.metadata_controller
        native=Track('native-other','Native song','Artist',(self.root/'native.wav').as_uri(),
            source_native_id='42',source_uuid='00000000-0000-4000-8000-000000000042')
        w.lib.tracks_by_id[native.track_id]=native
        self.assertTrue(self.enqueue_durable(native.track_id,dict(title='Independent native edit')))
        self.assertEqual(controller.pending[-1]['native_id'],'42')
        self.assertFalse(controller.pending[-1]['error']);self.assertIsNone(controller.pending[-1]['request'])
        self.assertEqual(controller.queue_error(),'')
        self.assertIsNone(controller.import_failure_retention_capture())

    def test_other_metadata_holds_and_falsey_malformed_descriptors_refuse_retention(self):
        from desktop.metadata_controller import ACKS
        from soundbox import source_truth
        self.fail_registration();w=self.w;controller=w.metadata_controller
        self.assertIsNotNone(controller.import_failure_retention_capture())
        for key in (source_truth.MIGRATION,alias_intents.NEXT,ACKS):
            for value in ({},[],False,'',0):
                if key==ACKS and value==[]:continue  # an empty retirement ledger is valid
                with self.subTest(key=key,value=value):
                    w.settings[key]=value
                    self.assertIsNone(controller.import_failure_retention_capture())
            w.settings.pop(key,None)
        for attribute in ('_state_commit_pending','_state_commit_error','_readback_group','_retirement_ack','_retirement_group_ack'):
            with self.subTest(attribute=attribute):
                previous=getattr(controller,attribute)
                try:
                    setattr(controller,attribute,True if attribute=='_state_commit_pending' else 'Generated owned hold')
                    self.assertIsNone(controller.import_failure_retention_capture())
                finally:setattr(controller,attribute,previous)
        self.assertIsNotNone(controller.import_failure_retention_capture())

    def test_finished_source_callback_keeps_dependency_retention_held_until_owner_retires(self):
        self.fail_registration();w=self.w;observed=[]
        captured=w.metadata_controller.import_failure_retention_capture();self.assertIsNotNone(captured)
        def completed(_worker):
            tags=w.tag_controller;before=w.metadata_controller.import_failure_retention_capture() is None
            token=object();accepted=tags.reserve_state_commit(token)
            try:
                observed.append((tags.busy,tags.owner.pending,before,accepted,tags.state_commit_only(token),
                    w.metadata_controller.import_failure_retention_current(captured,checkpoint_token=token)))
            finally:
                if accepted:tags.release_state_commit(token)
        self.assertTrue(w.tag_controller.run_registration_job(lambda:None,completed))
        self.wait_for(lambda:not w.tag_controller.owner.pending)
        self.assertEqual(observed,[(False,1,True,True,False,False)])
        self.assertIsNotNone(w.metadata_controller.import_failure_retention_capture())

    def test_changed_runtime_dependency_during_canonical_verification_refuses_old_close(self):
        import threading
        self.fail_registration();w=self.w;saved=StateRepository(w._data_file).load()
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        verify=w._state_repository.verify_selected_values
        def held(*args,**kwargs):
            entered.set()
            if not release.wait(5):raise RuntimeError('Generated dependency checkpoint was not released')
            return verify(*args,**kwargs)
        with mock.patch.object(w._state_repository,'verify_selected_values',side_effect=held), \
                mock.patch.object(w,'close',return_value=True) as close:
            self.assertTrue(w._defer_quit_for_saves(auto_close=True));self.wait_for(entered.is_set)
            w.lib.tracks_by_id[self.track.track_id].source_uuid='00000000-0000-4000-8000-000000000042'
            release.set();self.wait_for(lambda:w._quit_saves.error is not None)
            close.assert_not_called()
        self.assertEqual(StateRepository(w._data_file).load(),saved)
        self.assertEqual(w._quit_saves.retained(),())


if __name__=='__main__':unittest.main()

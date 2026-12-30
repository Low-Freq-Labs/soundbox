"""Actual controller additions extend one export while its copy worker runs."""
from copy import deepcopy
from pathlib import Path
from threading import Event
from time import monotonic,sleep
import unittest
from unittest import mock
import uuid

from PySide6.QtWidgets import QApplication, QMessageBox

from desktop.cdj_exports import CdjExports
from desktop.devices import DeviceFacts
from soundbox import cdj_export,cdj_incremental,cdj_transaction as tx
from soundbox.cdj_usb import read_library
from soundbox.device_operations import DeviceSessionIdentity
from soundbox.export_session import SessionPhase
from soundbox.library import Playlist
from soundbox.device_profile import DeviceProfile
from tests import test_cdj_integration as builders
from tests.test_cdj_export_lanes import LaneHost


class ExpandableCdjController(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        builders.CdjIntegrationTests.setUpClass()

    def setUp(self):
        self.case=case=builders.CdjIntegrationTests();case.setUp();self.addCleanup(case.doCleanups)
        case.extra_track('18');case.extra_track('19')
        self.collection=Playlist('Collection',[],keys=['17','18','19'],pid='collection')
        self.overlap=Playlist('Overlap',[],keys=['18','19','17','18'],pid='overlap')
        case.lib.playlists.extend((self.collection,self.overlap))
        case.lib.source_playlist_catalog={'nodes':[dict(ID=row.pid,UUID='uuid-'+row.pid,rb_local_deleted=0)
            for row in case.lib.playlists]}
        self.host=host=LaneHost(case.root);host.lib=case.lib
        case.lib.source = str(case.root / 'db' / 'master.db')
        host.tag_controller.data_root = case.root / 'state'
        host.tag_controller.data_root.mkdir(exist_ok=True)
        host.titles={};host.overrides={};host.art_cache=None;host._exporting=False
        host._current_device_path=str(case.target);host._current_device_role='generic_usb'
        host._data_file=case.root/'state'/'library.json';host._flash_status=lambda *_:None
        identity=DeviceSessionIdentity(str(case.target),case.token);host._device_coordinator.observe(identity)
        host._device_mount_tokens[str(case.target)]=case.token
        host._device_profiles[str(case.target)]=DeviceProfile('generic_usb','USB','fat32',False,False,False,False,False)
        self.controller=CdjExports(host);self.key=(str(case.target),'generic_usb',identity.mount_epoch)
        self.facts=DeviceFacts(volume_uuid=str(uuid.uuid4()),writable=True,filesystem_name='fat32')
        self.calls=[];self.target_reads=[];self.entered=Event();self.release=Event();self.addCleanup(self.dispose)
        self.enterContext(mock.patch('desktop.cdj_exports.device_facts',return_value=self.facts))
        self.enterContext(mock.patch('soundbox.cdj_source.capture_metadata',side_effect=self.capture))

    def dispose(self):
        self.release.set();self.controller.close();self.controller.tasks.join()
        self.host.close();self.host.deleteLater();self.app.processEvents()

    def capture(self,_library,tracks,**_kwargs):
        ids={int(track.native_id) for track in tracks};self.calls.append(ids)
        value=deepcopy(self.case.request)
        value['tracks']=[row for row in value['tracks'] if row['id'] in ids]
        value['track_extras']=[row for row in value['track_extras'] if row['source_id'] in ids]
        return value

    def until(self,predicate):
        deadline=monotonic()+15
        while not predicate():
            self.app.processEvents();self.assertLess(monotonic(),deadline,'Actual export did not settle');sleep(.001)

    def hold_base_commit(self):
        commit=tx.commit;calls=[]
        def observed(plan,**kwargs):
            calls.append(plan)
            original=kwargs['on_progress']
            def progress(done,total,path):
                original(done,total,path)
                if len(calls)==1 and done and path.startswith('Contents/') and not self.entered.is_set():
                    self.entered.set()
                    if not self.release.wait(15):raise AssertionError('Base copy was not released')
            return commit(plan,**{**kwargs,'on_progress':progress})
        self.enterContext(mock.patch.object(tx,'commit',side_effect=observed))
        return calls

    def test_cue_and_grid_edit_during_copy_reaches_only_the_next_export(self):
        from dataclasses import replace
        import shutil
        from desktop.tag_controller import device_blocks_library_work
        from soundbox.rekordbox_analysis import read_beats, read_cues
        from soundbox.rekordbox_grid import read_grid, replace_grid

        case = self.case
        dto = case.request['tracks'][0]
        source = Path(dto['analysis_source'])
        analysis = case.root/'mutable'/source.name
        analysis.parent.mkdir()
        for ext in ('.DAT', '.EXT', '.2EX'):
            shutil.copyfile(source.with_suffix(ext), analysis.with_suffix(ext))
        dto['analysis_source'] = str(analysis)
        case.lib.tracks_by_id['17'].source_analysis_path = str(analysis)
        self.host._cdj_exports = self.controller
        self.host._device_operation_owned = self.controller.owned
        calls = self.hold_base_commit()
        self.enterContext(mock.patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes))
        self.assertTrue(self.controller.enqueue(str(case.target), [self.collection]))
        lane = self.controller.lanes[self.key]
        self.assertTrue(device_blocks_library_work(self.host))
        self.until(self.entered.is_set)
        self.assertFalse(device_blocks_library_work(self.host))
        beats = read_grid(analysis.read_bytes())
        analysis.write_bytes(replace_grid(analysis.read_bytes(), tuple(
            replace(beat, time_ms=beat.time_ms + 4) for beat in beats)))
        dto['cues'][0]['time_ms'] += 7
        extra = case.request['track_extras'][0]
        extra['cue_update_count'] += 1
        extra['analysis_data_update_count'] += 1
        case.request['source_revision'] = 'edited'
        self.release.set()

        def verify(shift):
            self.until(lambda: lane.request is None)
            self.assertNotIsInstance(lane.result, Exception)
            catalog = read_library(case.target, case.token, check_pair=True)
            row = next(song for song in catalog.songs if str(song.source_id) == '17')
            dat = case.target/row.analysis.lstrip('/')
            self.assertEqual(read_beats(dat)[0][1], beats[0].time_ms + 4 * shift)
            self.assertIn(12345 + 7 * shift, [cue['position_ms'] for cue in read_cues(dat)])
            audio = case.target/row.path.lstrip('/')
            return audio.stat().st_ino, audio.stat().st_mtime_ns

        original = verify(0)
        self.assertTrue(self.controller.enqueue(str(case.target), [self.collection]))
        self.assertEqual(original, verify(1))
        self.assertFalse(any(change.path.startswith('Contents/') for change in calls[1].changes))

    def test_finalizing_hides_cancel_before_worker_returns(self):
        self.host.show()
        progress = tx.phase_progress

        def held(stage, *args):
            progress(stage, *args)
            if stage == 'CDJ finalizing':
                self.entered.set()
                if not self.release.wait(10):
                    raise AssertionError('Finalization was never released')

        with mock.patch.object(tx, 'phase_progress', side_effect=held):
            self.assertTrue(self.controller.enqueue(str(self.case.target), [self.collection]))
            panel = self.controller.panels[self.key]
            lane = self.controller.lanes[self.key]
            self.until(lambda: self.entered.is_set() and lane.finalizing)
            self.assertIsNotNone(lane.worker)
            self.assertTrue(panel.cancel.isHidden())
            self.assertFalse(panel.cancel.isEnabled())
            self.assertEqual(panel.counter.text(), '3/3')
            self.controller.cancel_selected()
            self.assertFalse(lane.state.cancellation.is_set())
            self.release.set()
            self.until(lambda: lane.request is None)
            self.assertNotIsInstance(lane.result, Exception)
            self.assertEqual(panel.caption.text(), 'Playlist Export Completed')

    def test_repeated_export_has_selection_at_confirmation_then_retires_to_idle(self):
        path = str(self.case.target)
        self.host.show()
        self.assertTrue(self.controller.enqueue(path, [self.collection]))
        lane = self.controller.lanes[self.key]
        panel = self.controller.panels[self.key]
        self.assertEqual(panel.counter.text(), '0/3')
        self.assertEqual(panel.progress.text(), '0%')
        self.assertFalse(panel.progress._timer.isActive())
        self.until(lambda: lane.request is None)
        self.assertNotIsInstance(lane.result, Exception)
        footer = self.controller.footer
        old = footer.completions[self.key]
        cached = self.host._usb_view_cache[path]
        observations = []

        def confirm(*_args):
            self.controller.present()
            self.app.processEvents()
            observations.append((panel.counter.text(), panel.progress.text(),
                                 panel.progress._timer.isActive(), panel.cancel.isVisible()))
            return QMessageBox.Yes

        with mock.patch.object(QMessageBox, 'question', side_effect=confirm), \
                mock.patch.object(tx, 'commit', side_effect=AssertionError('Rewrote unchanged catalog')):
            self.assertTrue(self.controller.enqueue(path, [self.collection]))
            footer._retire_completion(self.key, old)
            self.assertTrue(panel.progress.isVisible())
            self.until(lambda: lane.request is None)
        self.assertEqual(observations, [('0/3', '0%', False, True)])
        self.assertIs(self.host._usb_view_cache[path], cached)
        self.assertNotIsInstance(lane.result, Exception)
        self.assertEqual(panel.progress.session_view.counter, '3/3')
        self.assertEqual(panel.caption.text(), 'Playlist Export Completed')
        self.assertTrue(panel.caption.isVisible())
        self.assertTrue(panel.cancel.isHidden())
        self.assertTrue(panel.progress.isVisible())
        self.assertEqual(panel.counter.text(), '3/3')
        self.until(lambda: panel.counter.isHidden() and panel.progress.isHidden())
        self.until(lambda: footer.stack.currentWidget() is footer.legacy)
        self.controller.select_device(path, 'generic_usb')
        self.assertTrue(panel.isHidden())

    def test_collection_overlap_and_duplicate_extend_one_session_without_old_work(self):
        plans=self.hold_base_commit();reader=cdj_export.read_library
        def reads(target,*args,**kwargs):
            if Path(target)==self.case.target:self.target_reads.append(target)
            return reader(target,*args,**kwargs)
        self.enterContext(mock.patch.object(cdj_export,'read_library',side_effect=reads))
        self.enterContext(mock.patch.object(cdj_incremental,'read_library',side_effect=reads))
        self.assertTrue(self.controller.enqueue(str(self.case.target),[self.case.playlist]))
        self.until(self.entered.is_set)
        lane=self.controller.lanes[self.key];operation=lane.session.operation_id
        before=lane.session.snapshot();self.assertTrue(before.current_filename)
        self.assertTrue(self.controller.enqueue(str(self.case.target),[self.collection]))
        self.assertTrue(self.controller.enqueue(str(self.case.target),[self.overlap]))
        self.assertTrue(self.controller.enqueue(str(self.case.target),[self.collection]))
        pending=lane.session.snapshot()
        self.assertEqual(pending.operation_id,operation);self.assertIsNone(pending.total)
        self.assertEqual(pending.current_filename,before.current_filename)
        self.assertTrue(self.controller.progress.session_view.uncertain)
        self.assertEqual(self.controller.progress.session_view.counter, '1/8')
        self.until(lambda:lane.delta_worker is None and bool(lane.ready_plans))
        prepared=lane.session.snapshot()
        self.assertEqual(prepared.total,3);self.assertEqual(prepared.completed,0)
        self.assertEqual(prepared.current_filename,before.current_filename)
        self.assertEqual(self.calls,[{17},{17},{18,19},{18,19}])
        self.assertEqual(len(self.target_reads),1)
        self.assertNotEqual(self.controller.progress.value(),1000)
        self.release.set();self.until(lambda:lane.request is None and self.controller.tasks.pending==0)
        self.assertNotIsInstance(lane.result,Exception)
        final=lane.session.snapshot();self.assertEqual(final.operation_id,operation)
        self.assertEqual(final.phase,SessionPhase.COMPLETE);self.assertEqual((final.completed,final.total),(3,3))
        self.assertEqual(len(plans),2);self.assertEqual(self.controller.progress.value(),1000)
        native=read_library(self.case.target,self.case.token,check_pair=True)
        self.assertEqual({song.source_id for song in native.songs},{'17','18','19'})
        self.assertEqual(len(next(row for row in native.playlists if row.title=='Overlap').entries),4)

    def test_cancel_rejects_immediate_resubmission_until_worker_joins(self):
        self.hold_base_commit()
        path = str(self.case.target)
        self.host._flash_status = mock.Mock()
        self.assertTrue(self.controller.enqueue(path, [self.case.playlist]))
        self.until(self.entered.is_set)
        lane = self.controller.lanes[self.key]
        self.controller.cancel_target(self.key)
        for playlist in (self.case.playlist, self.collection):
            self.assertFalse(self.controller.enqueue(path, [playlist]))
        self.assertIn('retry', self.host._flash_status.call_args.args[0].lower())
        self.release.set()
        self.until(lambda: lane.request is None and not self.controller.tasks.pending)
        self.assertTrue(self.controller.enqueue(path, [self.collection]))
        self.until(lambda: lane.request is None)
        self.assertNotIsInstance(lane.result, Exception)
        native = read_library(path, self.case.token, check_pair=True)
        self.assertEqual([row.title for row in native.playlists], ['Collection'])

    def test_failed_addition_can_be_reselected_alongside_new_playlist_during_copy(self):
        self.hold_base_commit()
        path = str(self.case.target)
        self.assertTrue(self.controller.enqueue(path, [self.case.playlist]))
        self.until(self.entered.is_set)
        lane = self.controller.lanes[self.key]
        with mock.patch.object(cdj_export, 'extend_export', side_effect=ValueError('Temporary error')):
            self.assertTrue(self.controller.enqueue(path, [self.collection]))
            self.until(lambda: bool(lane.session.snapshot().errors))
        self.assertTrue(self.controller.enqueue(path, [self.collection, self.overlap]))
        self.release.set()
        self.until(lambda: lane.request is None and not self.controller.tasks.pending)
        self.assertNotIsInstance(lane.result, Exception)
        native = read_library(path, self.case.token, check_pair=True)
        self.assertCountEqual([row.title for row in native.playlists if not row.folder],
                              [self.case.playlist.name, self.collection.name, self.overlap.name])
        self.assertEqual(len(native.songs), 3)

    def test_reselect_after_capture_failure_replaces_only_failed_capture(self):
        self.hold_base_commit()
        path = str(self.case.target)
        self.assertTrue(self.controller.enqueue(path, [self.case.playlist]))
        self.until(self.entered.is_set)
        lane = self.controller.lanes[self.key]
        base = lane.request.capture
        with mock.patch('desktop.cdj_exports.capture_export', side_effect=OSError('Read interrupted')):
            self.assertTrue(self.controller.enqueue(path, [self.collection]))
            self.until(lambda: bool(lane.session.snapshot().errors))
        self.assertTrue(self.controller.enqueue(path, [self.collection]))
        self.assertIs(lane.request.capture, base)
        self.release.set()
        self.until(lambda: lane.request is None and not self.controller.tasks.pending)
        self.assertNotIsInstance(lane.result, Exception)
        native = read_library(path, self.case.token, check_pair=True)
        self.assertIn(self.collection.name, [row.title for row in native.playlists])

    def test_overwrite_answer_cannot_finish_a_disconnected_request_twice(self):
        from soundbox.operation_control import OperationCancelled
        import sys
        path = str(self.case.target)
        self.assertTrue(self.controller.enqueue(path, [self.collection]))
        lane = self.controller.lanes[self.key]
        self.until(lambda: lane.request is None)
        before = read_library(path, self.case.token, check_pair=True)
        def detach(*_):
            self.host._device_coordinator.disconnect(path)
            self.controller.kick()
            return QMessageBox.Yes
        with mock.patch.object(QMessageBox, 'question', side_effect=detach) as question, \
                mock.patch.object(sys, 'excepthook') as uncaught:
            self.assertTrue(self.controller.enqueue(path, [self.collection]))
            self.until(lambda: lane.request is None and not self.controller.tasks.pending)
            question.assert_called_once()
            uncaught.assert_not_called()
        self.assertIsInstance(lane.result, OperationCancelled)
        self.assertFalse(self.controller.owned(path))
        self.assertEqual(read_library(path, self.case.token, check_pair=True).files, before.files)

    def test_addition_after_unchanged_repeat_uses_the_actual_published_manifest(self):
        path = str(self.case.target)
        self.assertTrue(self.controller.enqueue(path, [self.case.playlist]))
        lane = self.controller.lanes[self.key]
        self.until(lambda: lane.request is None)
        original = cdj_export.plan_export
        def hold(*args, **kwargs):
            plan = original(*args, **kwargs)
            self.entered.set()
            if not self.release.wait(10):
                raise AssertionError('Unchanged plan was not released')
            return plan
        with mock.patch.object(cdj_export, 'plan_export', side_effect=hold), \
                mock.patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes), \
                mock.patch.object(tx, 'commit', wraps=tx.commit) as commits:
            self.assertTrue(self.controller.enqueue(path, [self.case.playlist]))
            self.until(self.entered.is_set)
            self.assertTrue(self.controller.enqueue(path, [self.overlap]))
            self.release.set()
            self.until(lambda: lane.request is None and not self.controller.tasks.pending)
            self.assertNotIsInstance(lane.result, Exception)
            commits.assert_called_once()
        native = read_library(path, self.case.token, check_pair=True)
        self.assertEqual(len(next(row for row in native.playlists if row.title == 'Overlap').entries), 4)
        self.assertEqual({row.source_id for row in native.songs}, {'17', '18', '19'})

    def test_addition_destination_failure_stops_copy_and_keeps_recovery(self):
        self.hold_base_commit()
        self._fail_addition_before_gui_join()

    def test_addition_failure_during_catalog_readback_keeps_manifest_unpublished(self):
        verify = tx._verify_published

        def hold_catalog(session, relative, expected):
            result = verify(session, relative, expected)
            if relative == tx.DATABASE_FILES[-1]:
                self.entered.set()
                if not self.release.wait(15):
                    raise AssertionError('Catalog readback was not released')
            return result

        with mock.patch.object(tx, '_verify_published', side_effect=hold_catalog):
            self._fail_addition_before_gui_join()

    def _fail_addition_before_gui_join(self):
        import errno
        from soundbox.device_staging import DestinationWriteError

        failure = DestinationWriteError(errno.EIO, 'USB read failed')
        path = str(self.case.target)
        self.assertTrue(self.controller.enqueue(path, [self.case.playlist]))
        self.until(self.entered.is_set)
        lane = self.controller.lanes[self.key]
        identity = lane.request.identity
        session = lane.session
        with mock.patch.object(cdj_export, 'extend_export', side_effect=failure), \
                mock.patch.object(tx, 'recover', wraps=tx.recover) as recover:
            self.assertTrue(self.controller.enqueue(path, [self.collection]))
            self.controller.kick()
            # Hold GUI retirement until both workers have returned.
            self.assertTrue(lane.delta_worker.wait(5000))
            self.assertTrue(lane.state.cancellation.is_set())
            self.release.set()
            self.assertTrue(lane.worker.wait(5000))
            self.until(lambda: lane.request is None and not self.controller.tasks.pending)
            recover.assert_not_called()
        self.assertIn('reconnect', lane.caption)
        self.assertEqual(vars(self.host).get('_cdj_write_failures'), {path: identity})
        self.assertTrue((self.case.target / tx.JOURNAL).is_file())
        self.assertFalse((self.case.target / tx.MANIFEST).exists())
        self.assertEqual(session.snapshot().phase, SessionPhase.FAILED)
        self.assertIn(self.key, self.controller.footer.failures)
        self.assertNotIn(self.key, self.controller.footer.completions)
        self.assertNotIsInstance(lane.result, tx.OperationCancelled)
        self.assertEqual(len(session.intents), 2)
        self.assertIn(str(failure), session.snapshot().errors)
        self.assertFalse(self.host._device_coordinator.owned(path))

    def test_failed_addition_reports_attention_after_base_success_without_stopping_copy(self):
        self.hold_base_commit()
        self.assertTrue(self.controller.enqueue(str(self.case.target),[self.case.playlist]))
        self.until(self.entered.is_set);lane=self.controller.lanes[self.key]
        worker=lane.worker
        with mock.patch.object(cdj_export,'extend_export',side_effect=ValueError('Generated addition failure')):
            self.assertTrue(self.controller.enqueue(str(self.case.target),[self.collection]))
            self.until(lambda:bool(lane.session.snapshot().errors))
        self.assertIs(lane.worker,worker)
        self.assertFalse(lane.state.cancellation.is_set())
        self.release.set();self.until(lambda:lane.request is None and self.controller.tasks.pending==0)
        self.assertTrue(lane.result.committed)
        self.assertIn('additions need attention',str(lane.result))
        self.assertNotEqual(self.controller.progress.value(),1000)
        native=read_library(self.case.target,self.case.token,check_pair=True)
        self.assertEqual([song.source_id for song in native.songs],['17'])
        self.assertEqual(self.collection.keys,['17','18','19'])

    def test_cancel_waiting_addition_keeps_committed_playlist_and_releases_mount(self):
        self.hold_base_commit()
        path = str(self.case.target)
        self.assertTrue(self.controller.enqueue(path, [self.case.playlist]))
        self.until(self.entered.is_set)
        lane = self.controller.lanes[self.key]
        self.host.tag_controller.owned = True
        self.assertTrue(self.controller.enqueue(path, [self.collection]))
        self.assertFalse(lane.waiting_for_source)
        self.release.set()
        self.until(lambda: lane.waiting_for_source)
        self.assertTrue(self.host._device_coordinator.owned(path))
        self.assertTrue(self.controller.cancel.isEnabled())
        self.controller.cancel.click()
        self.until(lambda: lane.request is None)
        self.assertFalse(self.host._device_coordinator.owned(path))
        self.assertTrue(lane.result.committed)
        self.assertEqual(lane.session.snapshot().phase, SessionPhase.CANCELLED)
        native = read_library(path, self.case.token, check_pair=True)
        self.assertEqual([song.source_id for song in native.songs], ['17'])
        self.assertNotIn(self.collection.name, [row.title for row in native.playlists])

    def test_cancel_joins_active_background_addition_before_releasing_target(self):
        self.hold_base_commit();delta_entered=Event();delta_release=Event();self.addCleanup(delta_release.set)
        extend=cdj_export.extend_export
        def held(*args,**kwargs):
            delta_entered.set()
            if not delta_release.wait(15):raise AssertionError('Addition planner was not released')
            return extend(*args,**kwargs)
        self.assertTrue(self.controller.enqueue(str(self.case.target),[self.case.playlist]))
        self.until(self.entered.is_set);lane=self.controller.lanes[self.key]
        with mock.patch.object(cdj_export,'extend_export',side_effect=held):
            self.assertTrue(self.controller.enqueue(str(self.case.target),[self.collection]))
            self.until(delta_entered.is_set)
            self.controller.cancel_selected();self.release.set()
            self.until(lambda:lane.worker is None)
            self.assertIsNotNone(lane.request)
            self.assertIsNotNone(lane.delta_worker)
            self.assertTrue(self.host._device_coordinator.owned(str(self.case.target)))
            delta_release.set()
            self.until(lambda:lane.request is None and self.controller.tasks.pending==0)
        self.assertEqual(lane.session.snapshot().phase,SessionPhase.CANCELLED)
        self.assertFalse(self.host._device_coordinator.owned(str(self.case.target)))
        self.assertNotEqual(self.controller.progress.value(),1000)
        self.assertEqual(self.collection.keys,['17','18','19'])

    def test_late_captured_addition_survives_unrelated_source_error_during_final_readback(self):
        from soundbox.cdj_usb import DATABASE_FILES
        verify=tx._verify_published;at_readback=Event();finish_readback=Event();self.addCleanup(finish_readback.set)
        held=False
        def readback(session,path,expected):
            nonlocal held
            result=verify(session,path,expected)
            if path==DATABASE_FILES[-1] and not held:
                held=True;at_readback.set()
                if not finish_readback.wait(15):raise AssertionError('Final readback was not released')
            return result
        with mock.patch.object(tx,'_verify_published',side_effect=readback):
            self.assertTrue(self.controller.enqueue(str(self.case.target),[self.case.playlist]))
            self.until(at_readback.is_set);lane=self.controller.lanes[self.key]
            operation=lane.session.operation_id
            self.assertEqual(lane.session.snapshot().completed,1)
            self.assertTrue(self.controller.enqueue(str(self.case.target),[self.collection]))
            self.assertIsNone(lane.session.snapshot().total)
            with mock.patch('desktop.cdj_exports._source_edits_error',return_value='Unrelated later source error'):
                self.until(lambda:bool(lane.ready_plans))
                self.assertFalse(lane.session.snapshot().errors)
                self.assertNotEqual(self.controller.progress.value(),1000)
                finish_readback.set()
                self.until(lambda:lane.request is None and self.controller.tasks.pending==0)
        self.assertEqual(lane.session.operation_id,operation)
        self.assertEqual(lane.session.snapshot().phase,SessionPhase.COMPLETE)
        native=read_library(self.case.target,self.case.token,check_pair=True)
        self.assertEqual({song.source_id for song in native.songs},{'17','18','19'})

    def test_preparation_moves_before_first_copy_without_claiming_a_song(self):
        self.host.show()
        path = str(self.case.target)
        original = cdj_export.run_renderer

        def hold_render(command, *args, **kwargs):
            if command == 'render':
                self.entered.set()
                if not self.release.wait(10):
                    raise AssertionError('Render was not released')
            return original(command, *args, **kwargs)

        self.enterContext(mock.patch.object(cdj_export, 'run_renderer', side_effect=hold_render))
        self.assertTrue(self.controller.enqueue(path, [self.collection]))
        panel = self.controller.panels[self.key]
        lane = self.controller.lanes[self.key]
        self.until(self.entered.is_set)
        self.app.processEvents()
        self.assertGreaterEqual(panel.progress.value(), 10)
        self.assertLess(panel.progress.value(), 1000)
        self.assertNotEqual(panel.progress.text(), '0%')
        self.assertEqual(panel.counter.text(), '0/3')
        self.assertFalse(panel.progress.session_view.uncertain)
        self.assertFalse((self.case.target / 'Contents').exists())
        self.release.set()
        self.until(lambda: lane.request is None)
        self.assertNotIsInstance(lane.result, Exception)
        self.assertEqual(panel.progress.value(), 1000)
        self.assertEqual(self.host._usb_view_cache[path].native.playlists[0].title, self.collection.name)

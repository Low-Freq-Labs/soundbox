"""Independent lane lifecycle assertions over real Qt workers/coordinator."""
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QHBoxLayout, QMessageBox, QWidget

from desktop.cdj_exports import CdjExports, CdjLane, CdjRequest
from soundbox.device_operations import DeviceOperationCoordinator, DeviceSessionIdentity, Phase
from soundbox.device_profile import DeviceProfile
from soundbox.operation_control import OperationCancelled


class LaneHost(QWidget):
    def __init__(self, root):
        super().__init__()
        self._status_footer_layout=QHBoxLayout(self)
        self.lib=SimpleNamespace(source=root/'source.db',source_kind='xml',source_library_id='42')
        self.tag_controller=SimpleNamespace(owned=False,pending=[],queue_error=lambda:'')
        self.settings={};self._shutting_down=False;self._state_maintenance=False
        self._device_coordinator=DeviceOperationCoordinator()
        self._device_mount_tokens={};self._usb_view_cache={};self._device_profiles={}
        self._current_device_path='';self._current_device_role=''
        self.updates=0

    def _update_device_action_state(self):self.updates+=1
    def _present_usb_device(self,path):pass


class CapturedPlan:
    def __init__(self, *, overwrite=False):
        self.overwritten_playlists=('Existing',) if overwrite else ()
        self.requires_commit=False;self.manifest={};self.closed=False
    def close(self):self.closed=True


class CdjExportLaneLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        area=self.enterContext(tempfile.TemporaryDirectory());self.root=Path(area)
        self.host=LaneHost(self.root);self.controller=CdjExports(self.host)
        self.addCleanup(self.dispose)

    def dispose(self):
        self.controller.close();self.controller.tasks.join()
        self.host.close();self.host.deleteLater();self.app.processEvents()

    def lane(self,name='USB'):
        path=self.root/name;path.mkdir()
        identity=DeviceSessionIdentity(str(path),path.stat().st_dev)
        self.host._device_coordinator.observe(identity)
        request=CdjRequest(identity,'generic_usb',
            (str(self.host.lib.source),'xml','42'),(),(),{},capture=object())
        lane=CdjLane(str(path),'generic_usb',request=request)
        key=(str(path),'generic_usb',identity.mount_epoch);self.controller.lanes[key]=lane
        self.controller.footer.register(key,name,self.controller.panel)
        self.controller.footer.select(key)
        return lane

    def until(self,predicate):
        deadline=monotonic()+3
        while not predicate():
            self.app.processEvents();self.assertLess(monotonic(),deadline)
            sleep(.001)

    def test_modal_review_cannot_reenter_plan_for_the_same_request(self):
        lane=self.lane();plan=CapturedPlan(overwrite=True);replanned=[]
        def review(*_args):
            self.controller.kick()
            return QMessageBox.Cancel
        # Only the planner boundary and user's dialog response are replaced;
        # lane admission, coordinator, real worker and joined delivery execute.
        with mock.patch.object(self.controller,'_plan',side_effect=lambda value:replanned.append(value)), \
                mock.patch('desktop.cdj_exports.QMessageBox.question',side_effect=review):
            self.controller._start(lane,lambda *_:plan,Phase.PLANNING,
                lambda result:self.controller._review(lane,result))
            self.until(lambda:self.controller.tasks.pending==0)
        self.assertEqual(replanned,[])
        self.assertTrue(plan.closed)

    def test_cancel_after_plan_result_before_delivery_prevents_publication(self):
        lane=self.lane();plan=CapturedPlan()
        self.controller._start(lane,lambda *_:plan,Phase.PLANNING,
            lambda result:self.controller._review(lane,result))
        self.assertTrue(lane.worker.wait(3000))
        self.controller.cancel_selected()
        self.until(lambda:self.controller.tasks.pending==0)
        self.assertIsInstance(lane.result,OperationCancelled)
        self.assertTrue(plan.closed)
        self.assertNotEqual(lane.value,1000)

    def test_queued_export_stops_before_planning_after_another_writer_fails(self):
        lane = self.lane()
        controller = self.controller
        with mock.patch.object(controller, '_plan') as plan:
            with mock.patch.object(self.host._device_coordinator, 'owned', return_value=True):
                controller.kick()
                self.assertEqual(lane.caption, 'Waiting for USB ownership')
            self.host._cdj_write_failures = {lane.path: lane.request.identity}
            controller.kick()
            plan.assert_not_called()
        self.assertIsNone(lane.request)
        self.assertIn('reconnect', lane.caption)

    def test_suspension_keeps_pending_device_failure_when_addition_retires(self):
        import errno
        from soundbox.device_staging import DestinationWriteError
        lane = self.lane()
        lane.session = mock.Mock()
        lane.delta_worker = mock.Mock()
        failure = DestinationWriteError(errno.EIO, 'offline')
        self.controller._finish(lane, failure)
        self.assertIs(lane.pending_terminal, failure)
        lane.delta_worker = None
        with mock.patch.object(self.controller, 'present'):
            self.controller.kick()
        self.assertIs(lane.result, failure)
        self.assertIn('reconnect', lane.caption)

    def test_prior_commit_keeps_interrupted_successor_recovery(self):
        from soundbox.export_session import ExportSession
        lane = self.lane()
        lane.session = ExportSession(lane.request.source, (lane.path, lane.request.identity.mount_token), 'cdj')
        lane.last_manifest = {'db_id': 42, 'view': {'track_rows': []}, 'files': {}}
        lane.request.destination_failed.set()
        self.host._cdj_write_failures = {lane.path: lane.request.identity}
        stopped = OperationCancelled('USB failed while publishing next playlist')
        stopped.recovery_status = 'recovery required'
        self.controller._start(lane, lambda *_: stopped, Phase.EXECUTING,
                               lambda result: self.controller._finish(lane, result))
        self.until(lambda: self.controller.tasks.pending == 0)
        outcome = self.host._device_coordinator.last_results[lane.path, 'cdj']
        self.assertTrue(outcome.committed)
        self.assertFalse(outcome.cancelled)
        self.assertEqual(outcome.recovery, 'recovery required')
        self.assertIs(lane.result.result, lane.last_manifest)

    def test_failing_mount_stays_suspended_after_join(self):
        import errno
        from soundbox.device_staging import DestinationWriteError
        lane = self.lane()
        identity = lane.request.identity
        failure = DestinationWriteError(errno.EIO, 'flush failed')
        self.controller._start(lane, lambda *_: failure, Phase.EXECUTING,
            lambda result: self.controller._finish(lane, result))
        self.until(lambda: self.controller.tasks.pending == 0)
        self.assertEqual(self.host._cdj_write_failures, {lane.path: identity})
        self.assertIn('reconnect', lane.caption)
        self.assertFalse(self.host._device_coordinator.owned(lane.path))
        self.host._flash_status = mock.Mock()
        with mock.patch('desktop.cdj_exports.device_facts', side_effect=AssertionError('probe')):
            self.assertFalse(self.controller.enqueue(lane.path))
        self.host._flash_status.assert_called_once()

    def test_one_lane_failure_does_not_cancel_other_real_worker(self):
        from threading import Event
        first=self.lane('First');second=self.lane('Second');entered=Event();release=Event()
        self.addCleanup(release.set)
        def hold(cancel,_progress):
            entered.set()
            if not release.wait(3):raise AssertionError('Generated lane was not released')
            return {'saved':True}
        self.controller._start(second,hold,Phase.EXECUTING,
            lambda result:self.controller._finish(second,result,unchanged=True))
        self.assertTrue(entered.wait(1))
        self.controller._start(first,lambda *_:RuntimeError('First failed'),Phase.EXECUTING,
            lambda result:self.controller._finish(first,result))
        self.until(lambda:first.result is not None)
        state=self.host._device_coordinator.state_for(second.worker)
        self.assertIsNotNone(state);self.assertFalse(state.cancellation.is_set())
        release.set();self.until(lambda:self.controller.tasks.pending==0)
        self.assertEqual(second.result,{'saved':True})

    def test_sidebar_footer_selection_cancels_only_its_exact_attachment_lane(self):
        from threading import Event
        first=self.lane('First');second=self.lane('Second')
        release=Event();self.addCleanup(release.set)
        entered={lane.path:Event() for lane in (first,second)}
        def hold(lane):
            def run(_cancel,_progress):
                entered[lane.path].set()
                if not release.wait(3):raise AssertionError('Selected lane was not released')
                return {'saved':True}
            return run
        for lane in (first,second):
            self.host._device_profiles[lane.path]=DeviceProfile('generic_usb','USB','msdos',
                False,False,False,False,False)
            self.controller._start(lane,hold(lane),Phase.EXECUTING,
                lambda result,lane=lane:self.controller._finish(lane,result,unchanged=True))
        self.until(lambda:all(event.is_set() for event in entered.values()))
        first_state=self.host._device_coordinator.state_for(first.worker)
        second_state=self.host._device_coordinator.state_for(second.worker)
        self.controller.select_device(second.path,'')
        self.assertEqual(self.controller.footer.current_key,
            (second.path,'generic_usb',second.request.identity.mount_epoch))
        self.assertIs(self.controller.footer.stack.currentWidget(),self.controller.panel)
        self.controller.cancel_selected()
        self.assertTrue(second_state.cancellation.is_set())
        self.assertFalse(first_state.cancellation.is_set())
        self.controller.select_device(first.path,'ipod_usb')
        self.assertIsNone(self.controller.footer.current_key)
        self.controller.cancel_selected()
        self.assertFalse(first_state.cancellation.is_set())
        release.set();self.until(lambda:self.controller.tasks.pending==0)

    def test_stale_retirement_cannot_clear_live_successor(self):
        from threading import Event
        lane=self.lane();callbacks=[];start=self.controller.tasks.start
        def record(worker,callback):
            callbacks.append((worker,callback))
            return start(worker,callback)
        with mock.patch.object(self.controller.tasks,'start',side_effect=record):
            self.controller._start(lane,lambda *_:RuntimeError('Old failure'),Phase.PLANNING,
                lambda result:self.controller._finish(lane,result))
            old_worker,retire=callbacks[0]
            self.until(lambda:self.controller.tasks.pending==0)
            successor=CdjRequest(self.host._device_coordinator.mounts[lane.path],'generic_usb',
                (str(self.host.lib.source),'xml','42'),(),(),{},capture=object())
            lane.request=successor;entered=Event();release=Event();self.addCleanup(release.set)
            def hold(*_args):
                entered.set()
                if not release.wait(3):raise AssertionError('Successor was not released')
                return {}
            self.controller._start(lane,hold,Phase.EXECUTING,
                lambda result:self.controller._finish(lane,result,unchanged=True))
            self.assertTrue(entered.wait(1));worker=lane.worker
            try:
                retire(old_worker)
                self.assertIs(lane.worker,worker)
                self.assertIs(lane.request,successor)
                self.assertIsNotNone(self.host._device_coordinator.state_for(worker))
            finally:release.set()
            self.until(lambda:self.controller.tasks.pending==0)

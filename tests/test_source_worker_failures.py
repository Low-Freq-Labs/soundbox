"""Isolated source owners must retire failed launches without losing intentions."""
from copy import deepcopy
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from desktop.tag_controller import TagEditController, _TagTask
from tests import test_tag_async_state as tag_fixture
from soundbox.state_repository import read_state
from desktop.state_commit import _CheckpointTask


class SourceWorkerFailures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, predicate):
        for _ in range(500):
            if predicate():return
            QTest.qWait(2)
        self.fail('Source owner did not retire')

    def controller(self):
        area = self.enterContext(tempfile.TemporaryDirectory())
        tags = TagEditController(Path(area),store_factory=lambda _:None)
        def close():
            # The original implementation leaves a never-started adopted
            # worker behind. Reconcile only that synthetic failed-launch owner.
            for worker in tuple(tags.owner._workers):
                if not worker.isRunning() and not worker.isFinished():
                    worker.error = 'Generated launch cleanup'
                    tags.owner._retire_worker(worker)
            tags.shutdown();tags.deleteLater()
        self.addCleanup(close)
        return tags

    def test_empty_worker_exception_remains_an_explicit_failure(self):
        worker = _TagTask(lambda: (_ for _ in ()).throw(RuntimeError()))
        self.addCleanup(worker.deleteLater)
        worker.run()
        self.assertEqual(worker.error, 'RuntimeError')
        self.assertIsNone(worker.result)

    def test_each_shared_source_job_retires_a_failed_launch_and_accepts_later_work(self):
        for kind in ('tags','cues','grid','prep','playlists','analysis','registration',
                     'registration-cancel','removal','media','tag-definitions','metadata'):
            with self.subTest(kind=kind):
                tags = self.controller()
                callbacks, work, idle = [], mock.Mock(), []
                tags.idle.connect(lambda:idle.append(True))
                with mock.patch.object(_TagTask,'start',side_effect=OSError('Generated launch failure')):
                    self.assertTrue(tags._run_source_job(kind,work,
                        lambda task:callbacks.append((task.error,threading.get_ident()))))
                    self.assertTrue(tags.busy)
                    self.assertFalse(callbacks)
                    self.wait(lambda:not tags.owner.pending)
                work.assert_not_called()
                self.assertEqual(callbacks,[('Generated launch failure',threading.get_ident())])
                self.assertFalse(tags.busy)
                self.assertEqual(tags._busy_kind,'')
                self.assertTrue(idle)
                self.assertTrue(tags._run_source_job(kind,lambda:'later',
                    lambda task:callbacks.append(task.result)))
                self.wait(lambda:not tags.owner.pending)
                self.assertEqual(callbacks[-1],'later')

    def test_tag_launch_failure_retains_exact_durable_request_for_retry(self):
        tag_fixture.TagAsyncState.setUpClass()
        case = tag_fixture.TagAsyncState();case.setUp()
        self.addCleanup(case.doCleanups)
        tags, w = case.tags, case.w
        tags.prep_priority = True
        self.assertTrue(tags.request(['one'],'11',True))
        case.wait(lambda:not tags.tag_state_lane.pending)
        saved = deepcopy(tags.pending[0])
        tags.prep_priority = False
        def cleanup_launch():
            for worker in tuple(tags.owner._workers):
                if not worker.isRunning() and not worker.isFinished():
                    worker.error='Generated launch failure';tags.owner._retire_worker(worker)
        self.addCleanup(cleanup_launch)
        with mock.patch.object(_TagTask,'start',side_effect=OSError('Generated launch failure')):
            tags._pump_tag_intent()
            case.settled()
        self.assertEqual(case.writes,[])
        durable = read_state(w._state_repository.path)['settings']['pending_tag_assignments'][0]
        self.assertEqual(durable['request'],saved['request'])
        self.assertIn('launch failure',durable['error'])
        self.assertTrue(tags.retry())
        case.settled()
        self.assertEqual(len(case.writes),1)
        self.assertEqual(case.writes[0].operation_id,saved['request']['operation_id'])
        self.assertFalse(tags.pending)

    def test_checkpoint_launch_failure_releases_source_and_canonical_owners(self):
        tag_fixture.TagAsyncState.setUpClass()
        case=tag_fixture.TagAsyncState();case.setUp()
        self.addCleanup(case.doCleanups)
        w=case.w;committer=w._state_committer;completed=[];failed=[]
        def cleanup_launch():
            for worker in tuple(committer.owner._workers):
                if not worker.isRunning() and not worker.isFinished():
                    worker.result=OSError('Generated checkpoint launch failure')
                    committer.owner._retire_worker(worker)
        self.addCleanup(cleanup_launch)
        committer.queue_checkpoint(lambda:({}, {}, ()),completed.append,failed.append,current=lambda:True)
        with mock.patch.object(_CheckpointTask,'start',side_effect=OSError('Generated checkpoint launch failure')):
            committer._pump_checkpoints()
            case.wait(lambda:not committer.owner.pending)
        self.assertEqual(completed,[])
        self.assertEqual(len(failed),1)
        self.assertIsInstance(failed[0],OSError)
        self.assertFalse(w._state_publication)
        self.assertFalse(case.tags.state_commit_owned)
        self.assertFalse(committer.pending)
        self.assertTrue(committer.queue_preferences({'quantize':True}))
        case.wait(lambda:not committer.pending)
        self.assertTrue(read_state(w._state_repository.path)['settings']['quantize'])

    def test_empty_exception_after_native_commit_retains_request_and_retries_receipt_once(self):
        tag_fixture.TagAsyncState.setUpClass()
        case=tag_fixture.TagAsyncState();self.addCleanup(case.doCleanups);case.setUp()
        apply=case.store.apply
        def committed_then_failed(request):
            apply(request)
            raise RuntimeError()
        case.store.apply=committed_then_failed
        self.assertTrue(case.tags.request(['one'],'11',True))
        case.settled()
        self.assertEqual(len(case.writes),1)
        self.assertEqual(case.saved,[])
        saved=read_state(case.w._state_repository.path)['settings']['pending_tag_assignments'][0]
        self.assertEqual(saved['error'],'RuntimeError')
        self.assertEqual(saved['request']['operation_id'],case.writes[0].operation_id)
        case.store.apply=apply
        self.assertTrue(case.tags.retry());case.settled()
        self.assertEqual(len(case.writes),1)
        self.assertEqual(len(case.saved),1)
        self.assertFalse(case.tags.pending)


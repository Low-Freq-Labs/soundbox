"""Quit retains verified durable tags without starting another source write."""
from copy import deepcopy
from dataclasses import asdict
import json
import threading
import unittest
from unittest import mock

from PySide6.QtTest import QTest

from desktop.app import MainWindow
from desktop.tag_assignment_intents import KEY
from soundbox.state_repository import read_state
from tests import test_tag_async_state as fixture


class TagQuit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixture.TagAsyncState.setUpClass()

    def setUp(self):
        self.case=fixture.TagAsyncState()
        self.addCleanup(self.case.doCleanups);self.case.setUp()
        self.w=self.case.w;self.tags=self.case.tags
        self.w._flash_status=mock.Mock()
        self.closed=self.enterContext(mock.patch.object(self.w,'close',return_value=True))

    def test_idle_durable_queue_quits_without_source_write_and_new_gesture_resumes_it(self):
        tags=self.tags;tags.prep_priority=True
        self.assertTrue(tags.request(['one'],'11',True))
        self.case.wait(lambda:not tags.tag_state_lane.pending)
        saved=deepcopy(tags.pending)
        tags.prep_priority=False
        self.assertTrue(MainWindow._defer_quit_for_saves(self.w,auto_close=True))
        self.case.wait(lambda:self.closed.called)
        self.assertTrue(tags.quit_requested)
        self.assertEqual(self.case.writes,[])
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][KEY],saved)
        self.assertEqual(self.w._quit_saves.retained(),(KEY,))
        self.assertTrue(tags.request(['two'],'11',True))
        successor=tags.tag_state_lane.queue[0]['request']
        successor_job=dict(source=saved[0]['source'],library_id=successor.library_id,
            request=json.loads(json.dumps(asdict(successor))),error='')
        self.case.expected_publication_queues=[[successor_job],[]]
        self.assertFalse(tags.quit_requested)
        self.assertFalse(self.w._quit_saves.requested)
        self.case.settled()
        self.assertEqual(len(self.case.writes),2)
        self.assertEqual(self.case.writes[0].operation_id,saved[0]['request']['operation_id'])
        self.assertEqual(self.case.writes[1],successor)
        self.assertEqual(self.case.expected_publication_queues,[])
        self.closed.assert_called_once_with()

    def test_quit_finishes_active_ack_and_ram_admission_but_retains_unstarted_successor(self):
        entered,release=threading.Event(),threading.Event()
        self.addCleanup(release.set)
        apply=self.case.store.apply
        def held(request):
            entered.set()
            if not release.wait(5):raise RuntimeError('Generated active tag hold expired')
            return apply(request)
        self.case.store.apply=held
        self.assertTrue(self.tags.request(['one'],'11',True));self.case.wait(entered.is_set)
        self.assertTrue(self.tags.request(['two'],'11',True))
        successor=self.tags.tag_state_lane.queue[0]['request'].operation_id
        self.assertTrue(MainWindow._defer_quit_for_saves(self.w,auto_close=True))
        QTest.qWait(20);self.closed.assert_not_called()
        release.set();self.case.wait(lambda:self.closed.called)
        self.assertEqual(len(self.case.writes),1)
        self.assertEqual(len(self.case.saved),1)
        saved=read_state(self.w._state_repository.path)['settings'][KEY]
        self.assertEqual(len(saved),1)
        self.assertEqual(saved[0]['request']['operation_id'],successor)
        self.assertEqual(saved,self.tags.pending)
        self.assertFalse(self.tags.tag_ack_pending)
        self.assertFalse(self.tags.tag_state_lane.pending)

    def test_failed_ram_admission_still_requires_attention_and_preserves_the_gesture(self):
        with mock.patch.object(self.w._state_repository,'commit_patch',side_effect=OSError('Generated full disk')):
            self.assertTrue(self.tags.request(['one'],'11',True))
            self.case.wait(lambda:bool(self.tags.tag_state_lane.failed))
        captured=self.tags.tag_state_lane.failed[0][0]['request']
        self.assertTrue(MainWindow._defer_quit_for_saves(self.w,auto_close=True))
        self.assertFalse(self.w._quit_saves.requested)
        self.closed.assert_not_called()
        self.assertEqual(self.tags.tag_state_lane.failed[0][0]['request'],captured)
        self.assertEqual(self.case.writes,[])


"""Prepared removal ownership cannot deadlock behind newly queued source edits."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from desktop.tag_controller import TagEditController as TagController


class RemovalSourceTurn(unittest.TestCase):
    def host(self,token):
        host=SimpleNamespace(_source_ack_tokens={token},source_ack_pending=True,
            busy=False,checking=False,admission_paused=False,state_commit_owned=False,
            assignment_reserved=False,tag_ack_pending=False,owner=SimpleNamespace(stopping=False),
            _closing=False,prep_priority=True,_cue_queue=[object()],grid_waiting=True)
        host.removal_turn_ready=lambda value:TagController.removal_turn_ready(host,value)
        host._fair_source_turn=lambda _kind:False
        return host

    def test_owned_prepared_turn_proceeds_while_other_track_edits_wait(self):
        token=object();host=self.host(token);calls=[]
        host._run_source_job=lambda *args,**kwargs:calls.append((args,kwargs)) or True
        work=lambda:None;done=lambda worker:None
        self.assertTrue(TagController.run_removal_job(host,work,done,source_ack_token=token))
        self.assertEqual(calls,[(('removal',work,done),dict(source_ack_token=token))])
        self.assertEqual(len(host._cue_queue),1)
        self.assertTrue(host.grid_waiting)

    def test_foreign_or_multiple_reservations_never_take_removal_turn(self):
        token=object();host=self.host(token)
        host._run_source_job=lambda *args,**kwargs:self.fail('Foreign removal reached native dispatch')
        self.assertFalse(TagController.run_removal_job(host,lambda:None,lambda _:None,source_ack_token=object()))
        host._source_ack_tokens.add(object())
        self.assertFalse(TagController.run_removal_job(host,lambda:None,lambda _:None,source_ack_token=token))

    def test_unreserved_removal_retains_existing_cue_grid_priority(self):
        host=self.host(object());host._source_ack_tokens.clear();host.source_ack_pending=False
        host._run_source_job=lambda *args,**kwargs:self.fail('Unreserved removal bypassed queued edits')
        self.assertFalse(TagController.run_removal_job(host,lambda:None,lambda _:None))

    def test_own_reservation_never_bypasses_active_or_closing_owners(self):
        for field in ('busy','checking','admission_paused','state_commit_owned','assignment_reserved','tag_ack_pending','_closing'):
            with self.subTest(field=field):
                token=object();host=self.host(token);setattr(host,field,True)
                self.assertFalse(TagController.removal_turn_ready(host,token))
        token=object();host=self.host(token);host.owner.stopping=True
        self.assertFalse(TagController.removal_turn_ready(host,token))

    def test_owned_turn_finishes_before_newly_queued_analysis_native_work(self):
        token=object();host=self.host(token);started=[]
        host._analysis_blocks_source=lambda:True
        host._source_admitted=lambda:started.append('admitted')
        host.changed=SimpleNamespace(emit=lambda:None)
        def start(worker,done,*,priority):
            started.append('adopted')
            worker.start(priority)
        host._start_source_task=start
        class Task:
            def __init__(self,*args,**kwargs):pass
            def start(self,*args):started.append('started')
        with patch('desktop.tag_controller._TagTask',Task):
            self.assertTrue(TagController._run_source_job(host,'removal',lambda:None,lambda _:None,source_ack_token=token))
        self.assertEqual(started,['admitted','adopted','started'])
        self.assertTrue(host.busy)
        self.assertEqual(host._busy_kind,'removal')

    def test_a_grid_job_cannot_use_the_removal_reservation(self):
        host=self.host(object())
        self.assertFalse(TagController._run_source_job(host,'grid',lambda:None,lambda _:None,source_ack_token=next(iter(host._source_ack_tokens))))

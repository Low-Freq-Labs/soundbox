"""Measured Label creation/replacement and recovery use generated encrypted TEMP data."""
from dataclasses import asdict,replace
import hashlib
import json
from tests.support.native_retention import journal_baseline
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock
from uuid import uuid4

from soundbox import rekordbox_label_pilot as label,rekordbox_album_pilot as album
from soundbox import rekordbox_genre_pilot as genre,rekordbox_scalar_pilot as scalar
from sqlcipher3 import dbapi2 as sqlcipher
from soundbox import rekordbox_metadata_pilot as pilot,rekordbox_metadata_store as metadata
from soundbox import rekordbox_cue_store as cues,rekordbox_tags as tags
from soundbox.rekordbox_write import _connect,_digest,ConflictError,RecoveryRequired,WriteProofError
from tests import test_rekordbox_metadata_store as fixture


class LabelPilot(unittest.TestCase):
    def setUp(self):
        raw=(Path(__file__).parent/'fixtures/native-label-pilot-688.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'96c43e071f11aeece7ec6e79b3e37dd65d885be8df21df8b9702a7850c75d595')
        self.refs=json.loads(raw);self.ref=self.refs['replacement'];self.case=fixture.NativeMetadataStore();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.root=self.case.root;self.database=self.case.database;self.data=self.root/'data'
        self.enterContext(mock.patch.object(cues,'_installed_version',return_value=pilot.PILOT_VERSION))
        self.case.mutate('''CREATE TABLE djmdLabel(ID TEXT PRIMARY KEY,Name TEXT,UUID TEXT,
            rb_data_status INTEGER,rb_local_data_status INTEGER,rb_local_deleted INTEGER,rb_local_synced INTEGER,
            usn INTEGER,rb_local_usn INTEGER,created_at TEXT,updated_at TEXT)''')
        conn=_connect(self.database,readonly=True)
        try:self.schema=tags._schema(conn)
        finally:conn.close()
        self.audio=self.root/'pilot.wav';self.audio.write_bytes(b'generated source bytes retained exactly')
        self.case.mutate("INSERT INTO djmdContent(ID,Title,UUID,FolderPath,rb_local_deleted) VALUES ('2','Unselected','other','/synthetic/other.wav',0)")
        prior=self.ref['target_before']
        self.case.mutate('UPDATE djmdContent SET '+','.join(k+'=?' for k in prior)+' WHERE ID=?',(*prior.values(),'1'))
        self.case.mutate('UPDATE djmdContent SET FolderPath=? WHERE ID=?',(str(self.audio),'1'))
        self.case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'",(self.ref['counter_before'],))
        self.insert(self.ref['label_before'])

    def insert(self,row):
        self.case.mutate('INSERT INTO djmdLabel ('+','.join(row)+') VALUES ('+','.join('?' for _ in row)+')',tuple(row.values()))

    def request(self):
        seed={k:self.ref['label_after'][k] for k in ('ID','UUID')};seed['timestamp']=self.ref['label_after']['created_at']
        return dict(operation_id=uuid4().hex,library_id='123',track_id='1',track_uuid=fixture.UUID,path=str(self.audio),
            field='label',expected=self.ref['label_before']['Name'] if self.ref['label_before'] else '',value=self.ref['label_after']['Name'],timestamp=self.ref['target_after']['updated_at'],
            label_seed=seed,label_pins={**({self.ref['label_before']['ID']:self.ref['label_before']['UUID']} if self.ref['label_before'] else {}),seed['ID']:seed['UUID']})

    def authority(self,request):
        info=self.database.stat()
        return pilot.MetadataPilotAuthority(str(self.database),'123',self.schema,str(self.case.writer.root),
            (info.st_dev,info.st_ino),((request['operation_id'],_digest(request)),),
            ((request['operation_id'],_digest(self.case.state())),),label.PROFILE,True)

    def writer(self,request,**kwargs):return label.SourceLabelPilotStore(self.authority(request),self.data,**kwargs)

    def snapshot(self,request):
        conn=_connect(self.database,readonly=True)
        try:return label.snapshot(conn,request)
        finally:conn.close()

    def creation(self):
        self.ref=self.refs['creation'];prior=self.ref['target_before']
        self.case.mutate('DELETE FROM djmdLabel WHERE ID=?',('600',))
        self.case.mutate('UPDATE djmdContent SET '+','.join(k+'=?' for k in prior)+' WHERE ID=?',(*prior.values(),'1'))
        self.case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'",(self.ref['counter_before'],))

    def test_creation_matches_complete_native_reference_and_preserves_other_rows(self):
        self.creation();request=self.request();before=self.snapshot(request);state=self.case.state()
        changes,after=label.plan(before,request);self.assertEqual(after['labels'],[self.ref['label_after']])
        expected=dict(before['target'],**self.ref['target_after']);self.assertEqual(after['target'],expected)
        self.assertEqual(after['counter'],dict(before['counter'],int_1=self.ref['counter_after']))
        self.assertEqual([(r['table'],r['key']) for r in changes],[('djmdLabel','600'),('djmdContent','1'),('agentRegistry','localUpdateCount')])
        other=self.case.mutate("SELECT * FROM djmdContent WHERE ID='2'");writer=self.writer(request);xml=writer.xml.read_bytes()
        self.assertEqual(writer.apply(request),expected);self.assertEqual(self.snapshot(request),after)
        self.assertEqual(self.case.mutate("SELECT * FROM djmdContent WHERE ID='2'"),other)
        current=self.case.state();self.assertEqual(state['schema'],current['schema']);self.assertEqual(state['metadata'],current['metadata'])
        self.assertEqual({t for t in state['tables'] if state['tables'][t]!=current['tables'][t]},{'djmdLabel','djmdContent','agentRegistry'})
        self.assertEqual(writer.xml.read_bytes(),xml);self.assertEqual(self.audio.read_bytes(),b'generated source bytes retained exactly')

    def test_creation_requires_null_predecessor_and_no_dangling_seed_reference(self):
        self.creation();request=self.request()
        for invalid in ('','0'):
            self.case.mutate("UPDATE djmdContent SET LabelID=? WHERE ID='1'",(invalid,));before=self.case.state()
            with self.assertRaises(ConflictError):self.writer(request).apply(request)
            self.assertEqual(self.case.state(),before)
        self.case.mutate("UPDATE djmdContent SET LabelID=NULL WHERE ID='1'")
        self.case.mutate("UPDATE djmdContent SET LabelID='600' WHERE ID='2'");before=self.case.state()
        with self.assertRaises(ConflictError):self.writer(request).apply(request)
        self.assertEqual(self.case.state(),before)

    def test_entity_clock_must_follow_its_independently_frozen_content_clock(self):
        request=self.request()
        for stamp in (request['timestamp'],'2026-12-01 00:00:00.000 +00:00'):
            with self.assertRaises(WriteProofError):label.validate_request({**request,'label_seed':{**request['label_seed'],'timestamp':stamp}})

    def test_sql_authorizer_refuses_other_entity_tables_and_unselected_columns(self):
        conn=_connect(self.database);before=self.case.state();conn.set_authorizer(label._authorizer)
        try:
            for sql in ("UPDATE djmdContent SET GenreID='9' WHERE ID='1'",
                        "UPDATE djmdLabel SET Name='Forbidden' WHERE ID='600'",
                        "INSERT INTO djmdArtist(ID,Name) VALUES ('999','Forbidden')",
                        "UPDATE agentRegistry SET updated_at='Forbidden' WHERE registry_id='localUpdateCount'"):
                with self.subTest(sql=sql):
                    with self.assertRaisesRegex(sqlcipher.DatabaseError,'not authorized'):conn.execute(sql)
        finally:conn.set_authorizer(None);conn.close()
        self.assertEqual(self.case.state(),before)

    def test_complete_native_reference_clocks_rows_and_counter_preserve_all_other_state(self):
        request=self.request();before=self.snapshot(request);changes,after=label.plan(before,request)
        self.assertLess(request['timestamp'],request['label_seed']['timestamp'])
        self.assertEqual({k:after['target'][k] for k in self.ref['target_after']},self.ref['target_after'])
        self.assertEqual(after['labels'],[self.ref['label_after']])
        self.assertEqual(after['counter'],dict(before['counter'],int_1=self.ref['counter_after']))
        expected=dict(before['target'],**self.ref['target_after']);self.assertEqual(after['target'],expected)
        self.assertEqual([(r['table'],r['key']) for r in changes],
                         [('djmdLabel','601'),('djmdLabel','600'),('djmdContent','1'),('agentRegistry','localUpdateCount')])
        other=self.case.mutate("SELECT * FROM djmdContent WHERE ID='2'");state=self.case.state()
        writer=self.writer(request);xml=writer.xml.read_bytes();saved=writer.apply(request)
        self.assertEqual(saved,expected);self.assertEqual(self.snapshot(request),after)
        self.assertEqual(self.case.mutate("SELECT * FROM djmdContent WHERE ID='2'"),other)
        current=self.case.state()
        self.assertEqual({t for t in state['tables'] if state['tables'][t]!=current['tables'][t]},
                         {'djmdLabel','djmdContent','agentRegistry'})
        self.assertEqual(state['schema'],current['schema']);self.assertEqual(state['metadata'],current['metadata'])
        self.assertEqual(writer.xml.read_bytes(),xml);self.assertEqual(self.audio.read_bytes(),b'generated source bytes retained exactly')
        with mock.patch.object(writer,'_apply_rows',side_effect=AssertionError('replay SQL')):
            self.assertEqual(writer.apply(writer.retry_request(request)),saved)
        self.assertEqual(self.case.state(),current);self.assertFalse(writer.journal.exists())

    def test_independent_default_off_and_other_domains_never_admit_label(self):
        request=self.request();authority=self.authority(request)
        for changes in ({'accepted':False},{'profile':album.PROFILE}):
            with self.assertRaises(WriteProofError):label.SourceLabelPilotStore(replace(authority,**changes),self.data)
        for constructor in (pilot.SourceMetadataPilotStore,metadata.SourceMetadataStore,album.SourceAlbumPilotStore,genre.SourceGenrePilotStore,scalar.SourceScalarPilotStore):
            with self.assertRaises(WriteProofError):constructor(authority,self.data)
        path=self.root/'authority.json';path.write_text(json.dumps(asdict(authority)))
        self.assertIsNone(metadata.load_authority(path,self.database,'123'))
        writer=self.writer(request)
        with mock.patch.object(writer.lease,'_connect') as connection:
            for fn in (lambda:writer.capture_request(),lambda:writer.retirement_entry(request),writer.lease.snapshot,writer.lease.grid_snapshot):
                with self.assertRaises(WriteProofError):fn()
            connection.assert_not_called()

    def test_request_clock_value_target_and_seed_changes_refuse_before_connection(self):
        request=self.request();writer=self.writer(request);before=self.case.state();variants=[]
        for key,value in dict(field='artist',library_id='456',track_id='2',value='Other',expected='Other',
                              path='/synthetic/other.wav',timestamp='2026-12-02 02:00:00.000 +00:00').items():
            variants.append({**request,key:value})
        for key,value in dict(ID='602',UUID='00000000-0000-4000-8000-000000000602',timestamp='2026-12-02 02:00:00.000 +00:00').items():
            variants.append({**request,'label_seed':{**request['label_seed'],key:value}})
        with mock.patch.object(writer.lease,'_connect') as connection:
            for changed in variants:
                with self.subTest(changed=changed):
                    with self.assertRaises(WriteProofError):writer.apply(changed)
                    with self.assertRaises(WriteProofError):writer.retry_request(changed)
            connection.assert_not_called()
        self.assertEqual(self.case.state(),before)

    def test_collision_and_dangling_seed_references_never_attach_unselected_songs(self):
        request=self.request()
        variants=(dict(ID='999',Name='Label after',UUID='00000000-0000-4000-8000-000000000999'),
                  dict(ID='999',Name='Label after',UUID='00000000-0000-4000-8000-000000000999',rb_local_deleted=1),
                  dict(ID='601',Name='Different'),dict(ID='999',Name='Different'))
        for changes in variants:
            row=dict(self.ref['label_after'],**changes);self.insert(row);before=self.case.state();writer=self.writer(request)
            with self.subTest(changes=changes):
                with self.assertRaises(ConflictError):writer.apply(request)
                self.assertEqual(self.case.state(),before);self.assertFalse(writer.journal.exists())
            self.case.mutate('DELETE FROM djmdLabel WHERE ID=?',(row['ID'],))
        self.case.mutate("UPDATE djmdContent SET LabelID='601' WHERE ID='2'");before=self.case.state();writer=self.writer(request)
        self.assertEqual(self.snapshot(request)['references']['601'],1)
        with self.assertRaises(ConflictError):writer.apply(request)
        self.assertEqual(self.case.state(),before);self.assertFalse(writer.journal.exists())

    def test_shared_historical_and_synced_predecessors_refuse_without_native_cleanup(self):
        request=self.request()
        for deleted in (0,1):
            self.case.mutate("UPDATE djmdContent SET LabelID='600',rb_local_deleted=? WHERE ID='2'",(deleted,));before=self.case.state()
            with self.assertRaises(ConflictError):self.writer(request).apply(request)
            self.assertEqual(self.case.state(),before)
        self.case.mutate("UPDATE djmdContent SET LabelID=NULL,rb_local_deleted=0 WHERE ID='2'")
        self.case.mutate("UPDATE djmdLabel SET rb_local_synced=1 WHERE ID='600'");before=self.case.state()
        with self.assertRaises(WriteProofError):self.writer(request).apply(request)
        self.assertEqual(self.case.state(),before)

    def test_unrelated_unused_and_deleted_entities_are_preserved(self):
        for identity,deleted in (('998',1),('999',0)):
            self.insert(dict(self.ref['label_before'],ID=identity,Name='Unrelated '+identity,
                UUID='00000000-0000-4000-8000-000000000'+identity,rb_local_deleted=deleted))
        before=self.case.mutate("SELECT * FROM djmdLabel WHERE ID IN ('998','999') ORDER BY ID")
        request=self.request();self.writer(request).apply(request)
        self.assertEqual(self.case.mutate("SELECT * FROM djmdLabel WHERE ID IN ('998','999') ORDER BY ID"),before)

    def test_unsupported_clear_unicode_revision_remote_and_counter_states_refuse(self):
        request=self.request()
        for changes in ({'value':''},{'value':'東京'}):
            with self.assertRaises(WriteProofError):label.validate_request({**request,**changes})
        for sql,restore in (("UPDATE djmdContent SET TrackInfoUpdated=NULL WHERE ID='1'","UPDATE djmdContent SET TrackInfoUpdated='9' WHERE ID='1'"),
            ("UPDATE djmdContent SET Analysed=105 WHERE ID='1'","UPDATE djmdContent SET Analysed=0 WHERE ID='1'"),
            ("UPDATE djmdContent SET rb_local_synced=1 WHERE ID='1'","UPDATE djmdContent SET rb_local_synced=0 WHERE ID='1'"),
            ("UPDATE agentRegistry SET int_1=2147483647 WHERE registry_id='localUpdateCount'","UPDATE agentRegistry SET int_1=383216 WHERE registry_id='localUpdateCount'")):
            self.case.mutate(sql);before=self.case.state()
            with self.assertRaises(WriteProofError):self.writer(request).apply(request)
            self.assertEqual(self.case.state(),before);self.case.mutate(restore)

    def test_fresh_version_process_root_and_inside_transaction_preconditions(self):
        request=self.request();authority=self.authority(request)
        with self.assertRaises(WriteProofError):label.SourceLabelPilotStore(authority,self.root/'foreign-root')
        writer=self.writer(request)
        for patch in (mock.patch.object(cues,'_installed_version',return_value='6.8.7.0303'),
                      mock.patch.object(cues,'_closed',side_effect=WriteProofError('Native process active'))):
            with patch,mock.patch.object(writer.lease,'_connect') as connection:
                with self.assertRaises(WriteProofError):writer.apply(request)
                connection.assert_not_called()
        self.case.mutate("UPDATE djmdContent SET Title='Newer' WHERE ID='2'");before=self.case.state()
        with self.assertRaises(ConflictError):writer.apply(request)
        self.assertEqual(self.case.state(),before);self.assertFalse(list(writer.root.rglob('baseline.db')))
        def refuse(_request):raise OSError('Generated changed audio')
        writer=self.writer(request,before_write=refuse)
        with self.assertRaisesRegex(OSError,'changed audio'):writer.apply(request)
        self.assertEqual(self.case.state(),before);self.assertFalse(list(writer.root.rglob('baseline.db')))

    def test_uuid_replacement_and_same_name_retarget_refuse_saved_receipt_replay(self):
        request=self.request();writer=self.writer(request);writer.apply(request)
        self.case.mutate("UPDATE djmdLabel SET UUID='00000000-0000-4000-8000-000000000999' WHERE ID='601'");before=self.case.state()
        with self.assertRaises(RecoveryRequired):writer.apply(request)
        self.assertEqual(self.case.state(),before)
        self.case.mutate('UPDATE djmdLabel SET UUID=? WHERE ID=?',(request['label_seed']['UUID'],'601'))
        self.insert(dict(self.ref['label_after'],ID='999',UUID='00000000-0000-4000-8000-000000000999'))
        self.case.mutate("UPDATE djmdContent SET LabelID='999' WHERE ID='1'");before=self.case.state()
        with self.assertRaises(RecoveryRequired):writer.apply(request)
        self.assertEqual(self.case.state(),before)

    def _crash(self,phase):
        request=self.request();authority=self.authority(request);writer=self.writer(request);before=self.case.state()
        script='''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_label_pilot as g,rekordbox_metadata_pilot as p,rekordbox_metadata_store as m,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:p.PILOT_VERSION
body=json.loads(sys.argv[1]);body['source_file_id']=tuple(body['source_file_id'])
body['request_hashes']=tuple(tuple(x) for x in body['request_hashes'])
body['source_state_hashes']=tuple(tuple(x) for x in body['source_state_hashes'])
w=g.SourceLabelPilotStore(p.MetadataPilotAuthority(**body),Path(sys.argv[2]))
m._fault=lambda current:os._exit(73) if current==sys.argv[4] else None
w.apply(json.loads(sys.argv[3]))
'''
        result=subprocess.run([sys.executable,'-c',script,json.dumps(asdict(authority)),str(self.data),json.dumps(request),phase],capture_output=True,timeout=30)
        self.assertEqual(result.returncode,73,result.stderr.decode())
        self.assertEqual(writer.recover(),'committed' if phase=='after-commit' else 'rolled-back')
        if phase!='after-commit':self.assertEqual(self.case.state(),before)
        writer.apply(writer.retry_request(request));after=self.case.state()
        with mock.patch.object(writer,'_apply_rows',side_effect=AssertionError('duplicate SQL')):writer.apply(request)
        self.assertEqual(self.case.state(),after);self.assertEqual(self.snapshot(request)['counter']['int_1'],self.ref['counter_after'])
        self.assertFalse(writer.journal.exists())

    def test_real_process_loss_at_journal_ready(self):self._crash('journal-ready')
    def test_real_process_loss_before_commit(self):self._crash('before-commit')
    def test_real_process_loss_after_commit(self):self._crash('after-commit')

    def test_creation_process_loss_at_journal_ready(self):self.creation();self._crash('journal-ready')
    def test_creation_process_loss_before_commit(self):self.creation();self._crash('before-commit')
    def test_creation_process_loss_after_commit(self):self.creation();self._crash('after-commit')

    def test_wrong_protocol_and_damaged_encrypted_baseline_preserve_recovery(self):
        request=self.request();writer=self.writer(request);before=self.case.state()
        class Interrupted(BaseException):pass
        def stop(phase):
            if phase=='journal-ready':raise Interrupted()
        with mock.patch.object(metadata,'_fault',side_effect=stop):
            with self.assertRaises(Interrupted):writer.apply(request)
        raw=writer.journal.read_bytes();record=json.loads(raw);record['format']=album.FORMAT;writer.journal.write_text(json.dumps(record))
        with mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(RecoveryRequired):writer.recover()
            connection.assert_not_called()
        writer.journal.write_bytes(raw);baseline=journal_baseline(writer)[0];original=baseline.read_bytes();broken=bytearray(original);broken[0]^=1;baseline.write_bytes(broken)
        with mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(RecoveryRequired):writer.recover()
            connection.assert_not_called()
        self.assertTrue(writer.journal.exists());self.assertEqual(self.case.state(),before)
        baseline.write_bytes(original);self.assertEqual(writer.recover(),'rolled-back')

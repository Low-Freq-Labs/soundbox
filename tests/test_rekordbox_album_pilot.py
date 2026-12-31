"""Independent native Album references and encrypted generated recovery cases."""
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

from soundbox import rekordbox_album_pilot as album
from soundbox import rekordbox_metadata_pilot as pilot,rekordbox_metadata_store as metadata
from soundbox import rekordbox_cue_store as cues,rekordbox_tags as tags
from soundbox.rekordbox_write import _connect,_digest,ConflictError,RecoveryRequired,WriteProofError
from tests import test_rekordbox_metadata_store as fixture


class AlbumPilot(unittest.TestCase):
    def setUp(self):
        raw=(Path(__file__).parent/'fixtures/native-album-pilot-688.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'beae969aaed24fdcfb8c9096dd349f06df37be6fe91d4826521f4eb23463769f')
        self.references=json.loads(raw)['cases']
        self.case=fixture.NativeMetadataStore();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.root=self.case.root;self.database=self.case.database;self.data=self.root/'data'
        self.enterContext(mock.patch.object(cues,'_installed_version',return_value=pilot.PILOT_VERSION))
        self.case.mutate('DROP TABLE djmdAlbum')
        self.case.mutate('''CREATE TABLE djmdAlbum(ID TEXT PRIMARY KEY,Name TEXT,AlbumArtistID TEXT,
            ImagePath TEXT,Compilation INTEGER,SearchStr TEXT,UUID TEXT,rb_data_status INTEGER,
            rb_local_data_status INTEGER,rb_local_deleted INTEGER,rb_local_synced INTEGER,usn INTEGER,
            rb_local_usn INTEGER,created_at TEXT,updated_at TEXT)''')
        conn=_connect(self.database,readonly=True)
        try:self.schema=tags._schema(conn)
        finally:conn.close()
        self.audio=self.root/'pilot.wav';self.audio.write_bytes(b'unchanged generated source audio')
        self.case.mutate("INSERT INTO djmdContent(ID,Title,UUID,FolderPath,rb_local_deleted) VALUES ('2','Unselected','other','/synthetic/other.wav',0)")

    def insert(self,row):
        self.case.mutate('INSERT INTO djmdAlbum ('+','.join(row)+') VALUES ('
                         +','.join('?' for _ in row)+')',tuple(row.values()))

    def prepare(self,index=0):
        ref=self.references[index]
        prior=ref['target_before']
        self.case.mutate('UPDATE djmdContent SET '+','.join(k+'=?' for k in prior)+' WHERE ID=?',(*prior.values(),'1'))
        self.case.mutate('UPDATE djmdContent SET FolderPath=? WHERE ID=?',(str(self.audio),'1'))
        self.case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'",(ref['counter_before'],))
        if ref['album_before']:self.insert(ref['album_before'])
        seed={k:ref['album_after'][k] for k in ('ID','UUID','created_at','updated_at')}
        pins={seed['ID']:seed['UUID']}
        if ref['album_before']:pins['600']=ref['album_before']['UUID']
        return dict(operation_id=uuid4().hex,library_id='123',track_id='1',track_uuid=fixture.UUID,
            path=str(self.audio),field='album',expected='Album before' if index else '',value='Album after',
            timestamp=ref['target_after']['updated_at'],album_seed=seed,album_pins=pins)

    def authority(self,request):
        info=self.database.stat()
        return pilot.MetadataPilotAuthority(str(self.database),'123',self.schema,str(self.case.writer.root),
            (info.st_dev,info.st_ino),((request['operation_id'],_digest(request)),),
            ((request['operation_id'],_digest(self.case.state())),),album.PROFILE,True)

    def writer(self,request,**kwargs):
        return album.SourceAlbumPilotStore(self.authority(request),self.data,**kwargs)

    def snapshot(self,request):
        conn=_connect(self.database,readonly=True)
        try:return album.snapshot(conn,request)
        finally:conn.close()

    def assert_reference(self,index):
        request=self.prepare(index);ref=self.references[index]
        unrelated=dict(ref['album_after'],ID='999',Name='Unrelated unused',
                       UUID='00000000-0000-4000-8000-000000000999',rb_local_usn=1)
        self.insert(unrelated)
        old=self.snapshot(request);changes,after=album.plan(old,request)
        self.assertEqual({k:after['target'][k] for k in ref['target_after']},ref['target_after'])
        self.assertEqual(after['albums'],[ref['album_after']])
        self.assertEqual(after['counter'],dict(old['counter'],int_1=ref['counter_after']))
        writer=self.writer(request);before_state=self.case.state();xml=writer.xml.read_bytes()
        saved=writer.apply(request);committed=self.case.state()
        self.assertEqual(saved,after['target']);self.assertEqual(self.snapshot(request),after)
        self.assertEqual(self.case.mutate("SELECT Name,UUID FROM djmdAlbum WHERE ID='999'"),[(unrelated['Name'],unrelated['UUID'])])
        self.assertEqual({t for t in before_state['tables'] if before_state['tables'][t]!=committed['tables'][t]},
                         {'djmdAlbum','djmdContent','agentRegistry'})
        self.assertEqual(before_state['schema'],committed['schema']);self.assertEqual(before_state['metadata'],committed['metadata'])
        self.assertEqual(writer.xml.read_bytes(),xml);self.assertEqual(self.audio.read_bytes(),b'unchanged generated source audio')
        self.assertEqual(len(changes),4 if index else 3)
        self.assertFalse(writer.journal.exists());self.assertEqual(writer.apply(request),saved)
        self.assertEqual(self.case.state(),committed)

    def test_creation_matches_independent_native_reference_and_preserves_unrelated_rows(self):self.assert_reference(0)
    def test_replacement_matches_independent_native_reference_and_preserves_unrelated_rows(self):self.assert_reference(1)

    def test_independent_profile_default_off_and_ordinary_metadata_cannot_admit_album(self):
        request=self.prepare();authority=self.authority(request)
        with self.assertRaises(WriteProofError):album.SourceAlbumPilotStore(replace(authority,accepted=False),self.data)
        with self.assertRaises(WriteProofError):pilot.SourceMetadataPilotStore(authority,self.data)
        with self.assertRaises(WriteProofError):metadata.SourceMetadataStore(authority,self.data)
        with self.assertRaises(WriteProofError):album.SourceAlbumPilotStore(replace(authority,profile=metadata.ALBUM_PROFILE),self.data)
        path=self.root/'authority.json';path.write_text(json.dumps(asdict(authority)))
        self.assertIsNone(metadata.load_authority(path,self.database,'123'))
        writer=self.writer(request)
        with mock.patch.object(writer.lease,'_connect') as connection:
            for fn in (lambda:writer.capture_request(),lambda:writer.retirement_entry(request),writer.lease.snapshot):
                with self.assertRaises(WriteProofError):fn()
            connection.assert_not_called()

    def test_changed_request_seed_clock_identity_and_target_refuse_before_connection(self):
        request=self.prepare();writer=self.writer(request);before=self.case.state()
        variants=[]
        for field,value in dict(field='title',value='Unapproved',expected='Other',path='/synthetic/other.wav',
                library_id='456',track_id='2',timestamp='2026-12-02 02:00:00.000 +00:00').items():
            variants.append({**request,field:value})
        for key,value in dict(ID='602',UUID='00000000-0000-4000-8000-000000000602',
                              created_at='2026-12-02 01:00:00.000 +00:00').items():
            variants.append({**request,'album_seed':{**request['album_seed'],key:value}})
        with mock.patch.object(writer.lease,'_connect') as connection:
            for changed in variants:
                with self.subTest(changed=changed):
                    with self.assertRaises(WriteProofError):writer.apply(changed)
                    with self.assertRaises(WriteProofError):writer.retry_request(changed)
            connection.assert_not_called()
        self.assertEqual(writer.retry_request(request),request);self.assertEqual(self.case.state(),before)

    def test_existing_names_including_history_ids_and_uuids_are_never_reused(self):
        request=self.prepare();ref=self.references[0]['album_after']
        for variation in (dict(ID='999',rb_local_deleted=0),dict(ID='999',rb_local_deleted=1),
                          dict(ID='601',Name='Different'),dict(ID='999',Name='Different')):
            with self.subTest(variation=variation):
                row=dict(ref,**variation)
                if variation.get('Name')!='Different':row['UUID']='00000000-0000-4000-8000-000000000999'
                self.insert(row);before=self.case.state();writer=self.writer(request)
                with self.assertRaises(ConflictError):writer.apply(request)
                self.assertEqual(self.case.state(),before);self.assertFalse(writer.journal.exists())
                self.case.mutate('DELETE FROM djmdAlbum WHERE ID=?',(row['ID'],))

    def test_shared_synced_and_complex_predecessors_are_refused_without_deleting_any_row(self):
        request=self.prepare(1);original=self.references[1]['album_before']
        self.case.mutate("UPDATE djmdContent SET AlbumID='600' WHERE ID='2'")
        before=self.case.state()
        with self.assertRaises(ConflictError):self.writer(request).apply(request)
        self.assertEqual(self.case.state(),before)
        self.case.mutate("UPDATE djmdContent SET AlbumID=NULL WHERE ID='2'")
        for field,value in dict(rb_local_synced=1,AlbumArtistID='900',Compilation=1,ImagePath='opaque',SearchStr='opaque').items():
            with self.subTest(field=field):
                self.case.mutate('UPDATE djmdAlbum SET '+field+'=? WHERE ID=?',(value,'600'));before=self.case.state()
                with self.assertRaises(WriteProofError):self.writer(request).apply(request)
                self.assertEqual(self.case.state(),before)
                self.case.mutate('UPDATE djmdAlbum SET '+field+'=? WHERE ID=?',(original[field],'600'))

    def test_dangling_unselected_seed_reference_refuses_creation_without_attaching_the_song(self):
        request=self.prepare()
        self.case.mutate('UPDATE djmdContent SET AlbumID=? WHERE ID=?',(request['album_seed']['ID'],'2'))
        self.assertEqual(self.case.mutate("SELECT AlbumID FROM djmdContent WHERE ID='2'"),[('601',)])
        before=self.case.state();writer=self.writer(request)
        with self.assertRaises(ConflictError):writer.apply(request)
        self.assertEqual(self.case.state(),before);self.assertFalse(writer.journal.exists())

    def test_unsupported_clear_unicode_analyzed_remote_and_counter_overflow_are_guarded(self):
        request=self.prepare()
        for value in ('','東京',' whitespace '):
            with self.subTest(value=value):
                with self.assertRaises(WriteProofError):album.validate_request({**request,'value':value})
        for sql,restore in (("UPDATE djmdContent SET Analysed=105 WHERE ID='1'","UPDATE djmdContent SET Analysed=0 WHERE ID='1'"),
                    ("UPDATE djmdContent SET rb_local_synced=1 WHERE ID='1'","UPDATE djmdContent SET rb_local_synced=0 WHERE ID='1'"),
                    ("UPDATE agentRegistry SET int_1=2147483647 WHERE registry_id='localUpdateCount'",
                     "UPDATE agentRegistry SET int_1=383198 WHERE registry_id='localUpdateCount'")):
            self.case.mutate(sql);before=self.case.state()
            with self.assertRaises(WriteProofError):self.writer(request).apply(request)
            self.assertEqual(self.case.state(),before)
            self.case.mutate(restore)

    def test_transaction_precondition_and_external_audio_check_precede_backup(self):
        request=self.prepare();writer=self.writer(request);self.case.mutate("UPDATE djmdContent SET Title='Newer' WHERE ID='2'")
        before=self.case.state()
        with self.assertRaises(ConflictError):writer.apply(request)
        self.assertEqual(self.case.state(),before);self.assertFalse(list(writer.root.rglob('baseline.db')))
        def refuse(_request):raise OSError('Generated audio changed')
        writer=self.writer(request,before_write=refuse)
        with self.assertRaisesRegex(OSError,'audio changed'):writer.apply(request)
        self.assertEqual(self.case.state(),before);self.assertFalse(list(writer.root.rglob('baseline.db')))

    def test_saved_album_uuid_replacement_and_same_name_retarget_refuse_replay(self):
        request=self.prepare();writer=self.writer(request);writer.apply(request)
        self.case.mutate("UPDATE djmdAlbum SET UUID='00000000-0000-4000-8000-000000000999' WHERE ID='601'")
        before=self.case.state()
        with self.assertRaises(RecoveryRequired):writer.apply(request)
        self.assertEqual(self.case.state(),before)
        self.case.mutate('UPDATE djmdAlbum SET UUID=? WHERE ID=?',(request['album_seed']['UUID'],'601'))
        other=dict(self.references[0]['album_after'],ID='999',UUID='00000000-0000-4000-8000-000000000999')
        self.insert(other);self.case.mutate("UPDATE djmdContent SET AlbumID='999' WHERE ID='1'");before=self.case.state()
        with self.assertRaises(RecoveryRequired):writer.apply(request)
        self.assertEqual(self.case.state(),before)

    def _crash(self,phase):
        request=self.prepare(1);authority=self.authority(request);writer=self.writer(request);before=self.case.state()
        script='''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_album_pilot as a,rekordbox_metadata_pilot as p,rekordbox_metadata_store as m,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:p.PILOT_VERSION
body=json.loads(sys.argv[1]);body['source_file_id']=tuple(body['source_file_id'])
body['request_hashes']=tuple(tuple(x) for x in body['request_hashes'])
body['source_state_hashes']=tuple(tuple(x) for x in body['source_state_hashes'])
w=a.SourceAlbumPilotStore(p.MetadataPilotAuthority(**body),Path(sys.argv[2]))
m._fault=lambda current:os._exit(73) if current==sys.argv[4] else None
w.apply(json.loads(sys.argv[3]))
'''
        result=subprocess.run([sys.executable,'-c',script,json.dumps(asdict(authority)),str(self.data),json.dumps(request),phase],
                              capture_output=True,timeout=30)
        self.assertEqual(result.returncode,73,result.stderr.decode())
        self.assertEqual(writer.recover(),'committed' if phase=='after-commit' else 'rolled-back')
        if phase!='after-commit':self.assertEqual(self.case.state(),before)
        writer.apply(writer.retry_request(request));after=self.case.state();writer.apply(request)
        self.assertEqual(self.case.state(),after);self.assertEqual(self.snapshot(request)['counter']['int_1'],383207)
        self.assertFalse(writer.journal.exists())

    def test_real_process_loss_at_journal_ready(self):self._crash('journal-ready')
    def test_real_process_loss_before_commit(self):self._crash('before-commit')
    def test_real_process_loss_after_commit(self):self._crash('after-commit')

    def test_tampered_pending_protocol_and_damaged_baseline_preserve_recovery(self):
        request=self.prepare();writer=self.writer(request);before=self.case.state()
        class Interrupted(BaseException):pass
        def stop(phase):
            if phase=='journal-ready':raise Interrupted()
        with mock.patch.object(metadata,'_fault',side_effect=stop):
            with self.assertRaises(Interrupted):writer.apply(request)
        journal=writer.journal.read_bytes();record=json.loads(journal);record['format']=metadata.FORMAT
        writer.journal.write_text(json.dumps(record))
        with mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(RecoveryRequired):writer.recover()
            connection.assert_not_called()
        writer.journal.write_bytes(journal);baseline=journal_baseline(writer)[0];original=baseline.read_bytes()
        broken=bytearray(original);broken[0]^=1;baseline.write_bytes(broken)
        with mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(RecoveryRequired):writer.recover()
            connection.assert_not_called()
        self.assertTrue(writer.journal.exists());self.assertEqual(self.case.state(),before)
        baseline.write_bytes(original);self.assertEqual(writer.recover(),'rolled-back')

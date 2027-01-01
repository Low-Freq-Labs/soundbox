"""Frozen metadata pilot admission/recovery on generated encrypted TEMP DBs."""
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
from tests.support.native_retention import journal_baseline
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from soundbox import rekordbox_metadata_pilot as pilot
from soundbox import rekordbox_metadata_store as metadata, rekordbox_cue_store as cues
from soundbox.rekordbox_write import ConflictError, RecoveryRequired, WriteProofError, _digest
from tests import test_rekordbox_metadata_store as fixture


class MetadataPilot(unittest.TestCase):
    def setUp(self):
        self.case = fixture.NativeMetadataStore();self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.root = self.case.root;self.database = self.case.database
        self.data = self.root/'data'
        self.enterContext(mock.patch.object(cues, '_installed_version', return_value=pilot.PILOT_VERSION))
        self.case.mutate('UPDATE djmdContent SET Analysed=0,TrackInfoUpdated=NULL WHERE ID=?', ('1',))

    def authority(self, requests, **changes):
        info = self.database.stat()
        values = dict(database=str(self.database), library_id='123', schema_sha256=self.case.schema,
                      recovery_root=str(self.case.writer.root), source_file_id=(info.st_dev,info.st_ino),
                      request_hashes=tuple((r['operation_id'],_digest(r)) for r in requests),
                      source_state_hashes=tuple((r['operation_id'],_digest(self.case.state())) for r in requests),
                      profile=metadata.RETIREMENT_PROFILE, accepted=True)
        values.update(changes)
        return pilot.MetadataPilotAuthority(**values)

    def writer(self, request, **changes):
        return pilot.SourceMetadataPilotStore(self.authority([request], **changes), self.data)

    def test_default_off_normal_loader_and_other_domains_cannot_admit_pilot(self):
        request=self.case.request();authority=self.authority([request])
        with self.assertRaises(WriteProofError):
            pilot.SourceMetadataPilotStore(replace(authority,accepted=False),self.data)
        for supplied in (self.case.authority,object()):
            with self.assertRaises(WriteProofError):pilot.SourceMetadataPilotStore(supplied,self.data)
        with self.assertRaises(WriteProofError):metadata.SourceMetadataStore(authority,self.data)
        path=self.root/'pilot.json';path.write_text(json.dumps(asdict(authority)))
        self.assertIsNone(metadata.load_authority(path,self.database,'123'))
        with self.assertRaises(WriteProofError):
            replace(self.case.authority,application_version='7.0.0')
        with self.assertRaises(WriteProofError):
            cues.CueWriteAuthority(str(self.database),'123',self.case.schema,'1','7.0.0')
        normal = replace(self.case.authority, application_version=pilot.PILOT_VERSION)
        cue = cues.CueWriteAuthority(str(self.database), '123', self.case.schema, '1', pilot.PILOT_VERSION)
        self.assertEqual(normal.application_version, pilot.PILOT_VERSION)
        self.assertEqual(normal.format, self.case.authority.format)
        self.assertEqual(cue.application_version, pilot.PILOT_VERSION)
        writer=self.writer(request)
        with mock.patch.object(writer.lease,'_connect') as connection:
            for invoke in (lambda:writer.lease.apply(None),writer.lease.snapshot,writer.lease.grid_snapshot,
                           lambda:writer.capture_request('1',fixture.UUID,'/synthetic/song.wav','title','Other')):
                with self.assertRaises(WriteProofError):invoke()
            connection.assert_not_called()

    def test_authority_shape_and_every_changed_request_field_refuse_before_connection(self):
        request=self.case.request();authority=self.authority([request]);writer=self.writer(request)
        for changes in ({'request_hashes':()}, {'request_hashes':(authority.request_hashes[0],)*2},
                        {'application_version':'6.8.9'}, {'profile':metadata.ALBUM_PROFILE},
                        {'schema_sha256':'x'*64}, {'source_file_id':(True,1)}):
            with self.subTest(authority=changes):
                with self.assertRaises(WriteProofError):replace(authority,**changes)
        stamp='2026-11-12 12:01:00.000 +00:00'
        altered=dict(operation_id='a'*32,library_id='456',track_id='2',
                     track_uuid='00000000-0000-4000-8000-000000000002',path='/synthetic/other.wav',
                     field='artist',value='Unapproved',expected='Different',timestamp=stamp,
                     artist_pins={'2':'uuid'},artist_seed={'ID':'2'})
        before=self.case.state()
        with mock.patch.object(writer.lease,'_connect') as connection:
            for key,value in altered.items():
                with self.subTest(field=key):
                    changed=deepcopy(request);changed[key]=value
                    with self.assertRaises(WriteProofError):writer.apply(changed)
                    with self.assertRaises(WriteProofError):writer.retry_request(changed)
            connection.assert_not_called()
        self.assertEqual(self.case.state(),before)
        self.assertEqual(writer.retry_request(request),request)
        copied=writer.retry_request(request);copied['value']='Unapproved'
        with self.assertRaises(WriteProofError):writer.apply(copied)

    def test_source_root_file_version_library_and_schema_guards_stay_fresh(self):
        request=self.case.request();authority=self.authority([request])
        with self.assertRaises(WriteProofError):
            pilot.SourceMetadataPilotStore(authority,self.root/'second-writer-root')
        with self.assertRaises(WriteProofError):
            pilot.SourceMetadataPilotStore(replace(authority,source_file_id=(1,2)),self.data)
        writer=self.writer(request);before=self.case.state()
        with mock.patch.object(cues,'_installed_version',return_value='6.8.7.0303'), \
                mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(WriteProofError):writer.apply(request)
            connection.assert_not_called()
        for changes in ({'schema_sha256':'0'*64},{'library_id':'456'}):
            with self.subTest(binding=changes):
                # A different library selects a different shared root too.
                selected=replace(authority,**changes)
                selected_request=request
                if 'library_id' in changes:
                    from soundbox.rekordbox_analysis_store import shared_root
                    selected_request={**request,'library_id':'456'}
                    selected=replace(selected,recovery_root=str(shared_root(self.data,self.database,'456')),
                                     request_hashes=((request['operation_id'],_digest(selected_request)),))
                candidate=pilot.SourceMetadataPilotStore(selected,self.data)
                with self.assertRaises(ConflictError):candidate.apply(selected_request)
        self.assertEqual(self.case.state(),before)

    def test_bare_title_first_revision_and_replay_preserve_all_other_tables_and_xml(self):
        request=self.case.request();writer=self.writer(request);before=self.case.state()
        xml=writer.xml.read_bytes();saved=writer.apply(request);after=self.case.state()
        self.assertEqual((saved['Title'],saved['TrackInfoUpdated'],saved['rb_local_usn']),('After','1',42))
        self.assertEqual({t for t in before['tables'] if before['tables'][t]!=after['tables'][t]},
                         {'djmdContent','agentRegistry'})
        self.assertEqual(before['schema'],after['schema']);self.assertEqual(before['metadata'],after['metadata'])
        self.assertEqual(writer.xml.read_bytes(),xml);self.assertFalse(writer.journal.exists())
        self.assertEqual(writer.apply(request),saved);self.assertEqual(self.case.state(),after)

    def test_artist_replacement_preserves_unrelated_unused_and_tombstoned_rows(self):
        old='00000000-0000-4000-8000-000000000600';new='00000000-0000-4000-8000-000000000601'
        rows=[('600','Old',None,old,0,0,0,0,None,12,fixture.CLOCK,fixture.CLOCK),
              ('900','Unrelated tombstone',None,'old-unused',2,0,1,1,None,11,fixture.CLOCK,fixture.CLOCK),
              ('901','Unrelated unused',None,'local-unused',0,0,0,0,None,11,fixture.CLOCK,fixture.CLOCK)]
        for row in rows:self.case.mutate('INSERT INTO djmdArtist VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',row)
        self.case.mutate("UPDATE djmdContent SET ArtistID='600',AlbumID='',TrackInfoUpdated='2' WHERE ID='1'")
        seed=dict(ID='601',UUID=new,timestamp=fixture.CLOCK)
        request=metadata.request_for('123','1',fixture.UUID,'/synthetic/song.wav','artist','New','Old',
            artist_seed=seed,artist_pins={'600':old,'601':new},now=datetime(2026,11,12,12,tzinfo=timezone.utc))
        writer=self.writer(request);before=self.case.state();saved=writer.apply(request);after=self.case.state()
        self.assertEqual((saved['ArtistID'],saved['TrackInfoUpdated'],saved['rb_local_usn']),('601','3',44))
        self.assertEqual(self.case.mutate("SELECT * FROM djmdArtist WHERE ID IN ('900','901') ORDER BY ID"),rows[1:])
        self.assertEqual(self.case.mutate("SELECT * FROM djmdArtist WHERE ID='600'"),[])
        self.assertEqual({t for t in before['tables'] if before['tables'][t]!=after['tables'][t]},
                         {'djmdContent','djmdArtist','agentRegistry'})
        writer.apply(request);self.assertEqual(self.case.state(),after)

    def test_actual_shared_lock_and_foreign_or_request_tampered_journal_refuse_before_connection(self):
        request=self.case.request();writer=self.writer(request)
        self.assertEqual(writer.root,self.case.writer.root)
        with mock.patch.object(cues,'_installed_version',return_value=self.case.authority.application_version):
            with self.case.writer.lease._lock():
                with mock.patch.object(cues,'_installed_version',return_value=pilot.PILOT_VERSION), \
                        mock.patch.object(writer.lease,'_connect') as connection:
                    with self.assertRaises(WriteProofError):writer.apply(request)
                    connection.assert_not_called()
        writer.journal.write_text('{"format":"foreign-domain"}')
        with mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(RecoveryRequired):writer.apply(request)
            connection.assert_not_called()
        writer.journal.unlink()
        class Interrupted(BaseException):pass
        def stop(phase):
            if phase=='journal-ready':raise Interrupted()
        with mock.patch.object(metadata,'_fault',side_effect=stop):
            with self.assertRaises(Interrupted):writer.apply(request)
        original=writer.journal.read_bytes();record=json.loads(original)
        record['request']['value']='Same operation, unapproved payload'
        writer.journal.write_text(json.dumps(record))
        with mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(RecoveryRequired):writer.recover()
            connection.assert_not_called()
        writer.journal.write_bytes(original)
        self.assertEqual(writer.recover(),'rolled-back')

    def test_real_process_loss_recovers_same_frozen_capability_without_recapture_or_double_increment(self):
        script='''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_metadata_pilot as p,rekordbox_metadata_store as m,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:p.PILOT_VERSION
body=json.loads(sys.argv[1]);body['source_file_id']=tuple(body['source_file_id'])
body['request_hashes']=tuple(tuple(pin) for pin in body['request_hashes'])
body['source_state_hashes']=tuple(tuple(pin) for pin in body['source_state_hashes'])
w=p.SourceMetadataPilotStore(p.MetadataPilotAuthority(**body),Path(sys.argv[2]))
m._fault=lambda phase:os._exit(73) if phase==sys.argv[4] else None
w.apply(json.loads(sys.argv[3]))
'''
        for phase,outcome in (('journal-ready','rolled-back'),('before-commit','rolled-back'),('after-commit','committed')):
            with self.subTest(phase=phase):
                expected=self.case.mutate("SELECT Title FROM djmdContent WHERE ID='1'")[0][0]
                request=self.case.request(value=phase,expected=expected);authority=self.authority([request])
                writer=pilot.SourceMetadataPilotStore(authority,self.data);before=self.case.state()
                result=subprocess.run([sys.executable,'-c',script,json.dumps(asdict(authority)),str(self.data),
                                       json.dumps(request),phase],capture_output=True,timeout=30)
                self.assertEqual(result.returncode,73,result.stderr.decode())
                self.assertEqual(writer.recover(),outcome)
                if outcome=='rolled-back':self.assertEqual(self.case.state(),before)
                with mock.patch.object(writer,'capture_request',side_effect=AssertionError('recapture forbidden')):
                    writer.apply(writer.retry_request(request));after=self.case.state()
                    writer.apply(request);self.assertEqual(self.case.state(),after)

    def test_tampered_receipt_preserves_source_and_frozen_request(self):
        request=self.case.request();writer=self.writer(request);writer.apply(request)
        before=self.case.state();path=writer._receipt_path(request['operation_id'])
        record=json.loads(path.read_text());record['request']['timestamp']='2026-11-12 12:01:00.000 +00:00'
        path.write_text(json.dumps(record))
        with self.assertRaises(RecoveryRequired):writer.apply(request)
        self.assertEqual(self.case.state(),before)

    def test_replaced_source_and_new_native_process_refuse_before_connection(self):
        request=self.case.request();writer=self.writer(request);before=self.case.state()
        with mock.patch.object(cues,'_closed',side_effect=WriteProofError('Generated native process active')), \
                mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(WriteProofError):writer.apply(request)
            connection.assert_not_called()
        replacement=self.database.with_name('replacement.db')
        shutil.copyfile(self.database,replacement);replacement.replace(self.database)
        with mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(ConflictError):writer.apply(request)
            connection.assert_not_called()
        self.assertEqual(self.case.state(),before)

    def test_damaged_encrypted_pending_baseline_blocks_recovery_before_connection(self):
        request=self.case.request();writer=self.writer(request);before=self.case.state()
        class Interrupted(BaseException):pass
        def stop(phase):
            if phase=='journal-ready':raise Interrupted()
        with mock.patch.object(metadata,'_fault',side_effect=stop):
            with self.assertRaises(Interrupted):writer.apply(request)
        path,_,_=journal_baseline(writer);original=path.read_bytes()
        broken=bytearray(original);broken[0]^=1;path.write_bytes(broken)
        with mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(RecoveryRequired):writer.recover()
            connection.assert_not_called()
        self.assertTrue(writer.journal.exists());self.assertEqual(self.case.state(),before)
        path.write_bytes(original);self.assertEqual(writer.recover(),'rolled-back')

    def test_intervening_unselected_change_refuses_inside_transaction_before_mutation(self):
        request=self.case.request();writer=self.writer(request)
        self.case.mutate('INSERT INTO djmdArtist VALUES (?,?,NULL,?,0,0,0,0,NULL,1,?,?)',
                         ('999','Newer unrelated row','unrelated',fixture.CLOCK,fixture.CLOCK))
        changed=self.case.state()
        with self.assertRaisesRegex(ConflictError,'Whole native library changed'):writer.apply(request)
        self.assertEqual(self.case.state(),changed);self.assertFalse(writer.journal.exists())
        self.assertFalse(list(writer.root.rglob('baseline.db')))

    def test_external_precondition_runs_inside_sql_transaction_before_any_pilot_mutation(self):
        request=self.case.request();events=[]
        def reject(_request):
            events.append('checked');raise OSError('Generated fresh container precondition failure')
        writer=pilot.SourceMetadataPilotStore(self.authority([request]),self.data,before_write=reject)
        original=writer._before_apply
        def check(conn,held):
            self.assertTrue(conn.in_transaction)
            return original(conn,held)
        before=self.case.state()
        with mock.patch.object(writer,'_before_apply',side_effect=check):
            with self.assertRaisesRegex(OSError,'fresh container'):writer.apply(request)
        self.assertEqual(events,['checked']);self.assertEqual(self.case.state(),before)
        self.assertFalse(writer.journal.exists());self.assertFalse(list(writer.root.rglob('baseline.db')))

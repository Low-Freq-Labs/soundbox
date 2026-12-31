"""Independent scalar native references and encrypted TEMP transaction recovery."""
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
from sqlcipher3 import dbapi2 as sqlcipher

from soundbox import rekordbox_scalar_pilot as scalar,rekordbox_metadata_pilot as pilot
from soundbox import rekordbox_metadata_store as metadata,rekordbox_cue_store as cues
from soundbox import rekordbox_album_pilot as album,rekordbox_genre_pilot as genre,rekordbox_label_pilot as label
from soundbox.rekordbox_write import _connect,_digest,ConflictError,RecoveryRequired,WriteProofError
from soundbox.rekordbox_tags import _schema
from tests import test_rekordbox_metadata_store as fixture


class ScalarPilot(unittest.TestCase):
    FIELD='year'
    COLUMN='ReleaseYear'
    PROFILE=pilot.YEAR_FIELD_PROFILE
    FIXTURE='native-scalar-pilot-688.json'
    SHA='4bce67c65785a12995acd750a638c187fabdb4299384069a28ccaa4784eecd78'

    def setUp(self):
        raw=(Path(__file__).parent/('fixtures/'+self.FIXTURE)).read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),self.SHA)
        self.ref=json.loads(raw)['cases'][0]
        self.case=fixture.NativeMetadataStore();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.root=self.case.root;self.database=self.case.database;self.data=self.root/'data'
        self.enterContext(mock.patch.object(cues,'_installed_version',return_value=pilot.PILOT_VERSION))
        self.audio=self.root/'pilot.wav';self.audio.write_bytes(b'generated scalar pilot source audio')
        self.case.mutate("INSERT INTO djmdContent(ID,Title,UUID,FolderPath,rb_local_deleted) VALUES ('2','Other','other','/synthetic/other.wav',0)")
        prior=self.ref['target_before']
        self.case.mutate('UPDATE djmdContent SET '+','.join(k+'=?' for k in prior)+' WHERE ID=?',(*prior.values(),'1'))
        self.case.mutate('UPDATE djmdContent SET FolderPath=? WHERE ID=?',(str(self.audio),'1'))
        self.case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'",(self.ref['counter_before'],))

    def request(self):
        return dict(operation_id=uuid4().hex,library_id='123',track_id='1',track_uuid=fixture.UUID,path=str(self.audio),
            field=self.FIELD,expected=self.ref['target_before'][self.COLUMN],value=self.ref['target_after'][self.COLUMN],
            timestamp=self.ref['target_after']['updated_at'])

    def authority(self,request):
        info=self.database.stat()
        return pilot.MetadataPilotAuthority(str(self.database),'123',self.case.schema,str(self.case.writer.root),
            (info.st_dev,info.st_ino),((request['operation_id'],_digest(request)),),
            ((request['operation_id'],_digest(self.case.state())),),self.PROFILE,True)

    def writer(self,request,**kwargs):return scalar.SourceScalarPilotStore(self.authority(request),self.data,**kwargs)

    def test_native_rows_exact_and_whole_other_rows_schema_audio_xml_preserved(self):
        request=self.request();writer=self.writer(request);before=self.case.state()
        old=self.case.mutate("SELECT * FROM djmdContent WHERE ID='2'");xml=writer.xml.read_bytes()
        conn=writer.lease._connect()
        try:prior=scalar.snapshot(conn,request)
        finally:conn.close()
        changes,planned=scalar.plan(prior,request,profile=self.PROFILE)
        self.assertEqual(planned['target'],dict(prior['target'],**self.ref['target_after']))
        self.assertEqual(planned['counter'],dict(prior['counter'],int_1=self.ref['counter_after']))
        self.assertEqual([(r['table'],r['key']) for r in changes],[('djmdContent','1'),('agentRegistry','localUpdateCount')])
        saved=writer.apply(request);self.assertEqual(saved,planned['target']);current=self.case.state()
        self.assertEqual({t for t in before['tables'] if before['tables'][t]!=current['tables'][t]},
                         {'djmdContent','agentRegistry'})
        self.assertEqual(before['schema'],current['schema']);self.assertEqual(before['metadata'],current['metadata'])
        self.assertEqual(self.case.mutate("SELECT * FROM djmdContent WHERE ID='2'"),old)
        self.assertEqual(writer.xml.read_bytes(),xml);self.assertEqual(self.audio.read_bytes(),b'generated scalar pilot source audio')
        with mock.patch.object(writer,'_apply_rows',side_effect=AssertionError('duplicate SQL')):
            self.assertEqual(writer.apply(writer.retry_request(request)),saved)
        self.assertEqual(self.case.state(),current);self.assertFalse(writer.journal.exists())

    def test_default_off_other_domains_and_unmeasured_fields_cannot_admit(self):
        request=self.request();authority=self.authority(request)
        for changes in ({'accepted':False},{'profile':genre.PROFILE}):
            with self.assertRaises(WriteProofError):scalar.SourceScalarPilotStore(replace(authority,**changes),self.data)
        for constructor in (metadata.SourceMetadataStore,pilot.SourceMetadataPilotStore,album.SourceAlbumPilotStore,genre.SourceGenrePilotStore,label.SourceLabelPilotStore):
            with self.assertRaises(WriteProofError):constructor(authority,self.data)
        path=self.root/'authority.json';path.write_text(json.dumps(asdict(authority)))
        self.assertIsNone(metadata.load_authority(path,self.database,'123'))
        writer=self.writer(request)
        with mock.patch.object(writer.lease,'_connect') as connection:
            for field in ('comments','play_count','rating','color','hot_cue_auto_load','key','lyricist','release_date','year','album','genre','title'):
                if field==self.FIELD:continue
                with self.assertRaises(WriteProofError):writer.apply({**request,'field':field})
            for fn in (lambda:writer.capture_request(),lambda:writer.retirement_entry(request),writer.lease.snapshot):
                with self.assertRaises(WriteProofError):fn()
            connection.assert_not_called()

    def bad_values(self):return (True,False,None,'2026','',2026.0,2026.5,-1,10000)

    def clearing_value(self):return 0

    def test_raw_values_and_unmeasured_clearing_refuse(self):
        request=self.request()
        for bad in self.bad_values():
            for key in ('value','expected'):
                with self.subTest(key=key,bad=bad):
                    with self.assertRaises(WriteProofError):scalar.validate_request({**request,key:bad})
        with self.assertRaises(WriteProofError):scalar.validate_request({**request,'value':self.clearing_value()})
        self.case.mutate("UPDATE djmdContent SET "+self.COLUMN+"=NULL WHERE ID='1'");before=self.case.state()
        with self.assertRaises(ConflictError):self.writer(request).apply(request)
        self.assertEqual(self.case.state(),before)

    def test_full_request_target_value_timestamp_and_field_pins_refuse_before_connection(self):
        request=self.request();writer=self.writer(request);before=self.case.state()
        expected,value={'year':(2024,2025),'release_date':('2026-11-30','2026-12-03'),
                        'comments':('other old','other new'),'play_count':(1,2),'rating':(1,3),'color':('5','5'),
                        'hot_cue_auto_load':('','on'),'key':('702','702'),
                        'lyricist':('Other old lyricist','Other new lyricist')}[self.FIELD]
        changes=dict(operation_id='b'*32,library_id='456',track_id='2',track_uuid='00000000-0000-4000-8000-000000000002',
            path='/synthetic/other.wav',expected=expected,value=value,timestamp='2026-12-02 03:00:00.000 +00:00',field={'rating':'year','color':'comments'}.get(self.FIELD,'rating'))
        with mock.patch.object(writer.lease,'_connect') as connection:
            for key,value in changes.items():
                with self.subTest(field=key):
                    changed={**request,key:value}
                    with self.assertRaises(WriteProofError):writer.apply(changed)
                    with self.assertRaises(WriteProofError):writer.retry_request(changed)
            connection.assert_not_called()
        self.assertEqual(self.case.state(),before);self.assertEqual(writer.retry_request(request),request)

    def test_fresh_process_version_root_and_whole_predecessor_fences(self):
        request=self.request();authority=self.authority(request)
        with self.assertRaises(WriteProofError):scalar.SourceScalarPilotStore(authority,self.root/'wrong-root')
        with self.assertRaises(WriteProofError):scalar.SourceScalarPilotStore(replace(authority,source_file_id=(1,2)),self.data)
        writer=self.writer(request)
        for patch in (mock.patch.object(cues,'_installed_version',return_value='6.8.7.0303'),
                      mock.patch.object(cues,'_closed',side_effect=WriteProofError('Native process active'))):
            with patch,mock.patch.object(writer.lease,'_connect') as connection:
                with self.assertRaises(WriteProofError):writer.apply(request)
                connection.assert_not_called()
        self.case.mutate("UPDATE djmdContent SET Title='Newer' WHERE ID='2'");before=self.case.state()
        with self.assertRaises(ConflictError):writer.apply(request)
        self.assertEqual(self.case.state(),before);self.assertFalse(list(writer.root.rglob('baseline.db')))

    def test_unmeasured_analyzed_remote_null_revision_and_counter_overflow_refuse(self):
        request=self.request()
        variants=(("UPDATE djmdContent SET Analysed=105 WHERE ID='1'","UPDATE djmdContent SET Analysed=0 WHERE ID='1'"),
                  ("UPDATE djmdContent SET rb_local_synced=1 WHERE ID='1'","UPDATE djmdContent SET rb_local_synced=0 WHERE ID='1'"),
                  ("UPDATE djmdContent SET TrackInfoUpdated=NULL WHERE ID='1'","UPDATE djmdContent SET TrackInfoUpdated='11' WHERE ID='1'"),
                  ("UPDATE agentRegistry SET int_1=2147483647 WHERE registry_id='localUpdateCount'","UPDATE agentRegistry SET int_1=383224 WHERE registry_id='localUpdateCount'"))
        for sql,restore in variants:
            self.case.mutate(sql);before=self.case.state()
            with self.assertRaises(WriteProofError):self.writer(request).apply(request)
            self.assertEqual(self.case.state(),before);self.case.mutate(restore)

    def test_sql_authorizer_refuses_unselected_content_columns(self):
        request=self.request();conn=self.writer(request).lease._connect()
        try:
            prior=scalar.snapshot(conn,request)
            others=[{k:v} for k,v in {'ReleaseDate':'2026-12-03','ReleaseYear':2026,'Commnt':'Forbidden','DJPlayCount':2,'Rating':3,'ColorID':'5','HotCueAutoLoad':'on','KeyID':'702','Lyricist':'Forbidden','DeliveryControl':'off'}.items() if k!=self.COLUMN]
            for forbidden in ({'Title':'Forbidden'},*others):
                with self.subTest(columns=forbidden):
                    changed=dict(prior['target'],**forbidden)
                    with self.assertRaises(sqlcipher.DatabaseError):scalar.apply_rows(conn,[dict(table='djmdContent',key='1',before=prior['target'],after=changed)],self.FIELD,profile=self.PROFILE)
                    self.assertEqual(scalar.snapshot(conn,request),prior)
        finally:conn.close()

    def test_external_guard_runs_in_transaction_before_backup_or_mutation(self):
        request=self.request();calls=[]
        def refuse(_request):calls.append('checked');raise OSError('Generated audio drift')
        writer=self.writer(request,before_write=refuse);original=writer._before_apply
        def checked(conn,held):self.assertTrue(conn.in_transaction);return original(conn,held)
        before=self.case.state()
        with mock.patch.object(writer,'_before_apply',side_effect=checked):
            with self.assertRaisesRegex(OSError,'audio drift'):writer.apply(request)
        self.assertEqual(calls,['checked']);self.assertEqual(self.case.state(),before)
        self.assertFalse(list(writer.root.rglob('baseline.db')));self.assertFalse(writer.journal.exists())

    def _crash(self,phase):
        request=self.request();authority=self.authority(request);writer=self.writer(request);before=self.case.state()
        script='''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_scalar_pilot as s,rekordbox_metadata_pilot as p,rekordbox_metadata_store as m,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:p.PILOT_VERSION
body=json.loads(sys.argv[1]);body['source_file_id']=tuple(body['source_file_id'])
body['request_hashes']=tuple(tuple(x) for x in body['request_hashes']);body['source_state_hashes']=tuple(tuple(x) for x in body['source_state_hashes'])
w=s.SourceScalarPilotStore(p.MetadataPilotAuthority(**body),Path(sys.argv[2]))
m._fault=lambda current:os._exit(73) if current==sys.argv[4] else None
w.apply(json.loads(sys.argv[3]))
'''
        result=subprocess.run([sys.executable,'-c',script,json.dumps(asdict(authority)),str(self.data),json.dumps(request),phase],capture_output=True,timeout=30)
        self.assertEqual(result.returncode,73,result.stderr.decode())
        self.assertEqual(writer.recover(),'committed' if phase=='after-commit' else 'rolled-back')
        if phase!='after-commit':self.assertEqual(self.case.state(),before)
        writer.apply(writer.retry_request(request));after=self.case.state()
        with mock.patch.object(writer,'_apply_rows',side_effect=AssertionError('duplicate SQL')):writer.apply(request)
        self.assertEqual(self.case.state(),after);self.assertFalse(writer.journal.exists())

    def test_real_process_loss_at_journal_ready(self):self._crash('journal-ready')
    def test_real_process_loss_before_commit(self):self._crash('before-commit')
    def test_real_process_loss_after_commit(self):self._crash('after-commit')

    def test_tampered_receipt_and_damaged_pending_baseline_preserve_evidence(self):
        request=self.request();writer=self.writer(request)
        class Interrupted(BaseException):pass
        def stop(phase):
            if phase=='journal-ready':raise Interrupted()
        before=self.case.state()
        with mock.patch.object(metadata,'_fault',side_effect=stop):
            with self.assertRaises(Interrupted):writer.apply(request)
        baseline=journal_baseline(writer)[0];raw=baseline.read_bytes();broken=bytearray(raw);broken[0]^=1;baseline.write_bytes(broken)
        with mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(RecoveryRequired):writer.recover()
            connection.assert_not_called()
        self.assertTrue(writer.journal.exists());self.assertEqual(self.case.state(),before)
        baseline.write_bytes(raw);self.assertEqual(writer.recover(),'rolled-back');writer.apply(request)
        path=writer._receipt_path(request['operation_id']);record=json.loads(path.read_text())
        record['request']['value']={'year':2025,'play_count':2,'rating':3,'color':'5','hot_cue_auto_load':'on','key':'701','lyricist':'Other lyricist'}.get(self.FIELD,'2026-12-03');path.write_text(json.dumps(record))
        before=self.case.state()
        with self.assertRaises(RecoveryRequired):writer.apply(request)
        self.assertEqual(self.case.state(),before)


class ReleaseDatePilot(ScalarPilot):
    FIELD='release_date'
    COLUMN='ReleaseDate'
    PROFILE=pilot.RELEASE_DATE_FIELD_PROFILE
    FIXTURE='native-release-date-pilot-688.json'
    SHA='7473cea29fef23ac5fe48dcf7f1bec9731e2a2d1993d6391f0310fb73d1bc8c7'

    def bad_values(self):
        from datetime import date,datetime
        return (True,False,None,20261201,2026.0,date(2026,12,1),datetime(2026,12,1),
                '', '2026', '2026-12', '2026-2-01','20261201','2026-W49-2','2026-02-29',
                '2026-13-01','2026-12-32',' 2026-12-01','2026-12-01 ',
                '2026-12-01T00:00:00','2026-12-01Z')

    def clearing_value(self):return ''

    def test_calendar_date_validity_and_raw_predecessors_stay_distinct(self):
        request=self.request()
        scalar.validate_request({**request,'value':'2024-02-29'})
        scalar.validate_request({**request,'value':'0001-01-01'})
        for prior in ('',None,'2026-12-02'):
            self.case.mutate("UPDATE djmdContent SET ReleaseDate=? WHERE ID='1'",(prior,));before=self.case.state()
            with self.assertRaises(ConflictError):self.writer(request).apply(request)
            self.assertEqual(self.case.state(),before)

    def test_year_profile_and_date_profile_cannot_exchange_requests(self):
        request=self.request();authority=self.authority(request)
        writer=scalar.SourceScalarPilotStore(replace(authority,profile=pilot.YEAR_FIELD_PROFILE),self.data)
        with mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(WriteProofError):writer.apply(request)
            connection.assert_not_called()
        wrong={**request,'field':'year','expected':2025,'value':2026}
        with self.assertRaises(WriteProofError):self.writer(wrong).apply(wrong)

    def test_old_year_receipt_replay_after_date_save_keeps_new_date_without_sql(self):
        self.case.mutate("UPDATE djmdContent SET ReleaseYear=2025 WHERE ID='1'")
        year={**self.request(),'field':'year','expected':2025,'value':2026}
        year_writer=scalar.SourceScalarPilotStore(replace(self.authority(year),profile=pilot.YEAR_FIELD_PROFILE),self.data)
        year_writer.apply(year);request=self.request();self.writer(request).apply(request);after=self.case.state()
        with mock.patch.object(year_writer,'_apply_rows',side_effect=AssertionError('Old Year replay wrote SQL')):
            self.assertEqual(year_writer.apply(year)['ReleaseYear'],2026)
        self.assertEqual(self.case.state(),after)
        self.assertEqual(self.case.mutate("SELECT ReleaseDate FROM djmdContent WHERE ID='1'"),[(request['value'],)])


class CommentsPilot(ScalarPilot):
    FIELD='comments'
    COLUMN='Commnt'
    PROFILE=pilot.COMMENTS_FIELD_PROFILE
    FIXTURE='native-comments-pilot-688.json'
    SHA='20b5fb689bbe1759be7e09a5b0a341b50757e9b9c459d01173590fc4784bf0c5'

    def bad_values(self):
        return (True,False,None,2026,2026.0,'\0','line\nline','tab\ttext','café',' leading','trailing ','x'*256)

    def clearing_value(self):return ''

    def test_native_nonempty_replacement_matches_its_independent_reference(self):
        raw=(Path(__file__).parent/('fixtures/'+self.FIXTURE)).read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),self.SHA)
        self.ref=json.loads(raw)['cases'][1];prior=self.ref['target_before']
        self.case.mutate('UPDATE djmdContent SET '+','.join(k+'=?' for k in prior)+' WHERE ID=?',(*prior.values(),'1'))
        self.case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'",(self.ref['counter_before'],))
        request=self.request();writer=self.writer(request);saved=writer.apply(request)
        self.assertEqual({k:saved[k] for k in self.ref['target_after']},self.ref['target_after'])
        self.assertEqual(self.case.mutate("SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'"),[(self.ref['counter_after'],)])

    def test_comments_capability_cannot_exchange_year_or_date_profiles(self):
        request=self.request();authority=self.authority(request)
        for profile in (pilot.YEAR_FIELD_PROFILE,pilot.RELEASE_DATE_FIELD_PROFILE):
            writer=scalar.SourceScalarPilotStore(replace(authority,profile=profile),self.data)
            with mock.patch.object(writer.lease,'_connect') as connection:
                with self.assertRaises(WriteProofError):writer.apply(request)
                connection.assert_not_called()

    def test_old_date_receipt_replay_preserves_later_comment_without_sql(self):
        self.case.mutate("UPDATE djmdContent SET ReleaseDate='2026-12-01' WHERE ID='1'")
        date_request={**self.request(),'field':'release_date','expected':'2026-12-01','value':'2026-12-02'}
        date_writer=scalar.SourceScalarPilotStore(replace(self.authority(date_request),profile=pilot.RELEASE_DATE_FIELD_PROFILE),self.data)
        date_writer.apply(date_request);request=self.request();self.writer(request).apply(request);after=self.case.state()
        with mock.patch.object(date_writer,'_apply_rows',side_effect=AssertionError('Old Date replay wrote SQL')):
            self.assertEqual(date_writer.apply(date_request)['ReleaseDate'],'2026-12-02')
        self.assertEqual(self.case.state(),after)
        self.assertEqual(self.case.mutate("SELECT Commnt FROM djmdContent WHERE ID='1'"),[(request['value'],)])


class PlayCountPilot(ScalarPilot):
    FIELD='play_count'
    COLUMN='DJPlayCount'
    PROFILE=pilot.PLAY_COUNT_FIELD_PROFILE
    FIXTURE='native-play-count-pilot-688.json'
    SHA='5c1e33801619dd329273e2a5b8ed07b36c49040a5092429e3eb45a76a627dc1b'

    def bad_values(self):return (True,False,None,'1','',1.0,1.5,-1,3,2**31)

    def clearing_value(self):return 0

    def test_nonzero_count_to_approved_two_uses_a_new_frozen_request(self):
        first=self.request();saved=self.writer(first).apply(first)
        request={**first,'operation_id':uuid4().hex,'expected':1,'value':2,'timestamp':'2026-12-02 03:00:00.000 +00:00'}
        writer=self.writer(request);before=self.case.state();other=self.case.mutate("SELECT * FROM djmdContent WHERE ID='2'")
        after=writer.apply(request)
        self.assertEqual(after,dict(saved,DJPlayCount=2,TrackInfoUpdated=str(int(saved['TrackInfoUpdated'])+1),rb_local_usn=saved['rb_local_usn']+2,updated_at=request['timestamp']))
        self.assertEqual(self.case.mutate("SELECT * FROM djmdContent WHERE ID='2'"),other)
        current=self.case.state();self.assertEqual(before['schema'],current['schema']);self.assertEqual(before['metadata'],current['metadata'])
        self.assertEqual({k:v for k,v in before['tables'].items() if k not in ('djmdContent','agentRegistry')},
                         {k:v for k,v in current['tables'].items() if k not in ('djmdContent','agentRegistry')})

    def test_other_valid_scalar_payloads_still_require_their_own_profile(self):
        for field,expected,value in (('year',2025,2026),('release_date','2026-12-01','2026-12-02'),('comments','old','new')):
            request={**self.request(),'field':field,'expected':expected,'value':value};writer=self.writer(request)
            with mock.patch.object(writer.lease,'_connect') as connection:
                with self.assertRaises(WriteProofError):writer.apply(request)
                connection.assert_not_called()


class RatingPilot(ScalarPilot):
    FIELD='rating'
    COLUMN='Rating'
    PROFILE=pilot.RATING_FIELD_PROFILE
    FIXTURE='native-rating-pilot-688.json'
    SHA='f03d8863afd97a68eddcbce57fb21543401dbe69b0d76eba61c5f0f2c78120a7'

    def bad_values(self):return (True,False,None,'3','3 stars','',3.0,3.5,-1,6,102,153,255)

    def clearing_value(self):return 0

    def test_raw_stars_and_other_valid_profiles_remain_distinct(self):
        request=self.request()
        for stars in (1,3,5):scalar.validate_request({**request,'value':stars})
        for field,expected,value in (('year',2025,2026),('release_date','2026-12-01','2026-12-02'),('comments','old','new'),('play_count',0,1)):
            held={**request,'field':field,'expected':expected,'value':value};writer=self.writer(held)
            with mock.patch.object(writer.lease,'_connect') as connection:
                with self.assertRaises(WriteProofError):writer.apply(held)
                connection.assert_not_called()

    def test_old_count_receipt_replay_preserves_later_rating_without_sql(self):
        self.case.mutate("UPDATE djmdContent SET DJPlayCount=0 WHERE ID='1'")
        count={**self.request(),'field':'play_count','expected':0,'value':1}
        count_writer=scalar.SourceScalarPilotStore(replace(self.authority(count),profile=pilot.PLAY_COUNT_FIELD_PROFILE),self.data)
        count_writer.apply(count);request=self.request();self.writer(request).apply(request);after=self.case.state()
        with mock.patch.object(count_writer,'_apply_rows',side_effect=AssertionError('Old Count replay wrote SQL')):
            self.assertEqual(count_writer.apply(count)['DJPlayCount'],1)
        self.assertEqual(self.case.state(),after)
        self.assertEqual(self.case.mutate("SELECT Rating FROM djmdContent WHERE ID='1'"),[(request['value'],)])


class ColorPilot(ScalarPilot):
    FIELD='color'
    COLUMN='ColorID'
    PROFILE=pilot.COLOR_FIELD_PROFILE
    FIXTURE='native-color-pilot-688.json'
    SHA='4edb20a7af2207a08ab722d9ed01635e8d13f079f4227ebe6529462c190dbb53'

    def setUp(self):
        super().setUp()
        self.case.mutate('''CREATE TABLE djmdColor(ID TEXT PRIMARY KEY,ColorCode INTEGER,SortKey INTEGER,Commnt TEXT,UUID TEXT,
            rb_data_status INTEGER,rb_local_data_status INTEGER,rb_local_deleted INTEGER,rb_local_synced INTEGER,
            usn INTEGER,rb_local_usn INTEGER,created_at TEXT,updated_at TEXT)''')
        self.colors={}
        for index in range(1,9):
            row=dict(ID=str(index),ColorCode=None,SortKey=index-1,Commnt='Preserve caption '+str(index),
                UUID='00000000-0000-4000-8000-'+str(index).zfill(12),rb_data_status=0,rb_local_data_status=0,
                rb_local_deleted=0,rb_local_synced=0,usn=None,rb_local_usn=0,
                created_at='2026-01-01 00:00:00.000 +00:00',updated_at='2026-01-01 00:00:00.000 +00:00')
            self.colors[row['ID']]=row;self.insert_color(row)
        conn=_connect(self.database,readonly=True)
        try:self.case.schema=_schema(conn)
        finally:conn.close()

    def insert_color(self,row):
        self.case.mutate('INSERT INTO djmdColor ('+','.join(row)+') VALUES ('+','.join('?' for _ in row)+')',tuple(row.values()))

    def bad_values(self):return (True,False,None,0,1,5,7,7.0,'','00','01','9','Blue','Green','-1')

    def clearing_value(self):return '0'

    def test_native_green_replacement_matches_reference_and_keeps_full_catalog(self):
        raw=(Path(__file__).parent/('fixtures/'+self.FIXTURE)).read_bytes();self.assertEqual(hashlib.sha256(raw).hexdigest(),self.SHA)
        self.ref=json.loads(raw)['cases'][1];prior=self.ref['target_before']
        self.case.mutate('UPDATE djmdContent SET '+','.join(k+'=?' for k in prior)+' WHERE ID=?',(*prior.values(),'1'))
        self.case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'",(self.ref['counter_before'],))
        before=self.case.mutate('SELECT * FROM djmdColor ORDER BY ID');request=self.request();writer=self.writer(request)
        saved=writer.apply(request)
        self.assertEqual({k:saved[k] for k in self.ref['target_after']},self.ref['target_after'])
        self.assertEqual(self.case.mutate('SELECT * FROM djmdColor ORDER BY ID'),before)
        self.assertEqual(self.case.mutate("SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'"),[(self.ref['counter_after'],)])

    def test_selected_catalog_must_exist_and_remain_active(self):
        request=self.request();self.case.mutate("DELETE FROM djmdColor WHERE ID='7'");before=self.case.state()
        with self.assertRaises(ConflictError):self.writer(request).apply(request)
        self.assertEqual(self.case.state(),before)
        self.insert_color(self.colors['7']);self.case.mutate("UPDATE djmdColor SET rb_local_deleted=1 WHERE ID='7'");before=self.case.state()
        with self.assertRaises(WriteProofError):self.writer(request).apply(request)
        self.assertEqual(self.case.state(),before)

    def test_catalog_change_invalidates_whole_frozen_predecessor_before_backup(self):
        request=self.request();writer=self.writer(request)
        self.case.mutate("UPDATE djmdColor SET Commnt='Newer caption' WHERE ID='5'");before=self.case.state()
        with self.assertRaises(ConflictError):writer.apply(request)
        self.assertEqual(self.case.state(),before);self.assertFalse(list(writer.root.rglob('baseline.db')))

    def test_saved_catalog_identity_or_caption_change_refuses_replay_without_sql(self):
        request=self.request();writer=self.writer(request);writer.apply(request)
        for column,value in (('UUID','00000000-0000-4000-8000-000000000999'),('Commnt','Newer caption'),('SortKey',0),('ColorCode',0x123456)):
            self.case.mutate('UPDATE djmdColor SET '+column+"=? WHERE ID='7'",(value,));before=self.case.state()
            with mock.patch.object(writer,'_apply_rows',side_effect=AssertionError('Catalog replay wrote SQL')):
                with self.assertRaises(RecoveryRequired):writer.apply(request)
            self.assertEqual(self.case.state(),before)
            self.case.mutate('UPDATE djmdColor SET '+column+"=? WHERE ID='7'",(self.colors['7'][column],))

    def test_catalog_rows_are_never_writable_by_color_authorizer(self):
        before=self.case.state();conn=_connect(self.database)
        conn.set_authorizer(lambda *args:scalar._authorizer(*args,field='color'))
        try:
            for sql in ("UPDATE djmdColor SET Commnt='Forbidden' WHERE ID='7'",
                        "DELETE FROM djmdColor WHERE ID='7'","INSERT INTO djmdColor(ID) VALUES ('9')"):
                with self.subTest(sql=sql):
                    with self.assertRaisesRegex(sqlcipher.DatabaseError,'not authorized'):conn.execute(sql)
        finally:conn.set_authorizer(None);conn.close()
        self.assertEqual(self.case.state(),before)


class HotCueAutoLoadPilot(ScalarPilot):
    FIELD='hot_cue_auto_load'
    COLUMN='HotCueAutoLoad'
    PROFILE=pilot.HOT_CUE_AUTO_LOAD_FIELD_PROFILE
    FIXTURE='native-hot-cue-auto-load-pilot-688.json'
    SHA='9168e95d38707d0dbfa9eeed2906d7ed7ba9a4a014afa0b2812895845ea2c8bd'

    def bad_values(self):return (True,False,None,0,1,1.0,'off','Off','On','ON',' on','on ','true','false','0')

    def clearing_value(self):return None

    def test_valid_reversed_switch_request_still_needs_new_complete_authority(self):
        request=self.request();reversed_request={**request,'expected':'','value':'on'}
        scalar.validate_request(reversed_request);writer=self.writer(request)
        with mock.patch.object(writer.lease,'_connect') as connection:
            with self.assertRaises(WriteProofError):writer.apply(reversed_request)
            with self.assertRaises(WriteProofError):writer.retry_request(reversed_request)
            connection.assert_not_called()

    def test_raw_empty_off_to_on_preserves_publish_and_every_other_row(self):
        first=self.request();saved=self.writer(first).apply(first)
        self.assertEqual(saved['HotCueAutoLoad'],'');self.assertEqual(saved['DeliveryControl'],'on')
        request={**first,'operation_id':uuid4().hex,'expected':'','value':'on','timestamp':'2026-12-02 05:00:00.000 +00:00'}
        writer=self.writer(request);before=self.case.state();other=self.case.mutate("SELECT * FROM djmdContent WHERE ID='2'")
        after=writer.apply(request)
        self.assertEqual(after,dict(saved,HotCueAutoLoad='on',TrackInfoUpdated=str(int(saved['TrackInfoUpdated'])+1),rb_local_usn=saved['rb_local_usn']+2,updated_at=request['timestamp']))
        self.assertEqual(self.case.mutate("SELECT * FROM djmdContent WHERE ID='2'"),other)
        current=self.case.state();self.assertEqual(before['schema'],current['schema']);self.assertEqual(before['metadata'],current['metadata'])
        self.assertEqual({k:v for k,v in before['tables'].items() if k not in ('djmdContent','agentRegistry')},
                         {k:v for k,v in current['tables'].items() if k not in ('djmdContent','agentRegistry')})

    def test_switch_profile_cannot_be_exchanged_with_any_earlier_scalar_profile(self):
        request=self.request();authority=self.authority(request)
        for profile in (pilot.YEAR_FIELD_PROFILE,pilot.RELEASE_DATE_FIELD_PROFILE,pilot.COMMENTS_FIELD_PROFILE,
                        pilot.PLAY_COUNT_FIELD_PROFILE,pilot.RATING_FIELD_PROFILE,pilot.COLOR_FIELD_PROFILE):
            writer=scalar.SourceScalarPilotStore(replace(authority,profile=profile),self.data)
            with mock.patch.object(writer.lease,'_connect') as connection:
                with self.assertRaises(WriteProofError):writer.apply(request)
                connection.assert_not_called()

    def test_switch_authorizer_denies_cue_rows_and_publish_column(self):
        self.case.mutate('CREATE TABLE IF NOT EXISTS djmdCue(ID TEXT PRIMARY KEY)')
        before=self.case.state();conn=_connect(self.database)
        conn.set_authorizer(lambda *args:scalar._authorizer(*args,field=self.FIELD))
        try:
            for sql in ("DELETE FROM djmdCue","UPDATE djmdContent SET DeliveryControl='off' WHERE ID='1'"):
                with self.assertRaisesRegex(sqlcipher.DatabaseError,'not authorized'):conn.execute(sql)
        finally:conn.set_authorizer(None);conn.close()
        self.assertEqual(self.case.state(),before)


class KeyPilot(ScalarPilot):
    FIELD='key'
    COLUMN='KeyID'
    PROFILE=pilot.KEY_FIELD_PROFILE
    FIXTURE='native-key-pilot-688.json'
    SHA='906c6a4c5b2369899c59a07c406876bd20540cc1f257f04b8b1d1b4e64b957e3'

    def setUp(self):
        super().setUp()
        self.case.mutate('''CREATE TABLE djmdKey(ID TEXT PRIMARY KEY,ScaleName TEXT,Seq INTEGER,UUID TEXT,
            rb_data_status INTEGER,rb_local_data_status INTEGER,rb_local_deleted INTEGER,rb_local_synced INTEGER,
            usn INTEGER,rb_local_usn INTEGER,created_at TEXT,updated_at TEXT)''')
        self.keys={}
        # Musical aliases and historical entries deliberately have different IDs.
        # A selected catalog ID is exact; display equivalence cannot retarget it.
        for identity,name,deleted in (('700','8A',0),('701','9A',0),('702','Em',0),('703','9A',1)):
            row=dict(ID=identity,ScaleName=name,Seq=int(identity)-700,
                UUID='00000000-0000-4000-8000-'+identity.zfill(12),rb_data_status=0,rb_local_data_status=0,
                rb_local_deleted=deleted,rb_local_synced=1,usn=None,rb_local_usn=0,
                created_at='2026-01-01 00:00:00.000 +00:00',updated_at='2026-01-01 00:00:00.000 +00:00')
            self.keys[identity]=row;self.insert_key(row)
        conn=_connect(self.database,readonly=True)
        try:self.case.schema=_schema(conn)
        finally:conn.close()

    def insert_key(self,row):
        self.case.mutate('INSERT INTO djmdKey ('+','.join(row)+') VALUES ('+','.join('?' for _ in row)+')',tuple(row.values()))

    def bad_values(self):return (True,False,None,0,700,700.0,'','00','0700','-1','4294967296','8A','9A','Am','Em',' 700','700 ')

    def clearing_value(self):return '0'

    def test_native_camelot_replacement_preserves_aliases_and_full_catalog(self):
        self.ref=json.loads((Path(__file__).parent/('fixtures/'+self.FIXTURE)).read_bytes())['cases'][1]
        prior=self.ref['target_before']
        self.case.mutate('UPDATE djmdContent SET '+','.join(k+'=?' for k in prior)+' WHERE ID=?',(*prior.values(),'1'))
        self.case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'",(self.ref['counter_before'],))
        before=self.case.mutate('SELECT * FROM djmdKey ORDER BY ID');request=self.request();saved=self.writer(request).apply(request)
        self.assertEqual({k:saved[k] for k in self.ref['target_after']},self.ref['target_after'])
        self.assertEqual(saved['KeyID'],'701');self.assertEqual(self.case.mutate('SELECT * FROM djmdKey ORDER BY ID'),before)
        self.assertEqual(self.case.mutate("SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'"),[(self.ref['counter_after'],)])

    def test_missing_or_inactive_selected_catalog_row_cannot_fall_back_to_alias(self):
        request=self.request();self.case.mutate("DELETE FROM djmdKey WHERE ID='700'");before=self.case.state()
        with self.assertRaises(ConflictError):self.writer(request).apply(request)
        self.assertEqual(self.case.state(),before)
        self.insert_key(self.keys['700']);self.case.mutate("UPDATE djmdKey SET rb_local_deleted=1 WHERE ID='700'");before=self.case.state()
        with self.assertRaises(WriteProofError):self.writer(request).apply(request)
        self.assertEqual(self.case.state(),before)

    def test_catalog_drift_refuses_frozen_predecessor_before_backup(self):
        request=self.request();writer=self.writer(request)
        self.case.mutate("UPDATE djmdKey SET ScaleName='Changed' WHERE ID='700'");before=self.case.state()
        with self.assertRaises(ConflictError):writer.apply(request)
        self.assertEqual(self.case.state(),before);self.assertFalse(list(writer.root.rglob('baseline.db')))

    def test_saved_catalog_scale_uuid_sequence_and_activity_drift_refuse_replay(self):
        request=self.request();writer=self.writer(request);writer.apply(request)
        for column,value in (('ScaleName','Am'),('UUID','00000000-0000-4000-8000-000000000999'),('Seq',99),('rb_local_deleted',1)):
            self.case.mutate('UPDATE djmdKey SET '+column+"=? WHERE ID='700'",(value,));before=self.case.state()
            with mock.patch.object(writer,'_apply_rows',side_effect=AssertionError('Catalog replay wrote SQL')):
                with self.assertRaises(RecoveryRequired):writer.apply(request)
            self.assertEqual(self.case.state(),before)
            self.case.mutate('UPDATE djmdKey SET '+column+"=? WHERE ID='700'",(self.keys['700'][column],))

    def test_key_authorizer_denies_catalog_and_analysis_writes(self):
        before=self.case.state();conn=_connect(self.database)
        conn.set_authorizer(lambda *args:scalar._authorizer(*args,field=self.FIELD))
        try:
            for sql in ("UPDATE djmdKey SET ScaleName='Forbidden' WHERE ID='700'","DELETE FROM djmdKey WHERE ID='700'",
                        "INSERT INTO djmdKey(ID) VALUES ('704')","UPDATE djmdContent SET Analysed=105 WHERE ID='1'",
                        "UPDATE contentFile SET Hash='Forbidden' WHERE ID='absent'"):
                with self.subTest(sql=sql):
                    with self.assertRaisesRegex(sqlcipher.DatabaseError,'not authorized'):conn.execute(sql)
        finally:conn.set_authorizer(None);conn.close()
        self.assertEqual(self.case.state(),before)

    def test_replacement_requires_both_exact_catalog_rows_even_with_equivalent_alias(self):
        self.case.mutate("UPDATE djmdContent SET KeyID='700' WHERE ID='1'")
        request={**self.request(),'expected':'700','value':'701'}
        for identity in ('700','701'):
            self.case.mutate('DELETE FROM djmdKey WHERE ID=?',(identity,));before=self.case.state()
            with self.assertRaises(ConflictError):self.writer(request).apply(request)
            self.assertEqual(self.case.state(),before);self.insert_key(self.keys[identity])
            self.case.mutate('UPDATE djmdKey SET rb_local_deleted=1 WHERE ID=?',(identity,));before=self.case.state()
            with self.assertRaises(WriteProofError):self.writer(request).apply(request)
            self.assertEqual(self.case.state(),before)
            self.case.mutate('UPDATE djmdKey SET rb_local_deleted=0 WHERE ID=?',(identity,))

    def test_replacement_two_catalog_rows_survive_all_real_recovery_prefixes(self):
        self.ref=json.loads((Path(__file__).parent/('fixtures/'+self.FIXTURE)).read_bytes())['cases'][1]
        for phase in ('journal-ready','before-commit','after-commit'):
            prior=self.ref['target_before']
            self.case.mutate('UPDATE djmdContent SET '+','.join(k+'=?' for k in prior)+' WHERE ID=?',(*prior.values(),'1'))
            self.case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'",(self.ref['counter_before'],))
            before=self.case.mutate('SELECT * FROM djmdKey ORDER BY ID');self._crash(phase)
            self.assertEqual(self.case.mutate('SELECT * FROM djmdKey ORDER BY ID'),before)

    def test_old_year_receipt_keeps_later_key_and_original_snapshot_shape(self):
        self.case.mutate("UPDATE djmdContent SET ReleaseYear=2025 WHERE ID='1'")
        year={**self.request(),'field':'year','expected':2025,'value':2026}
        writer=scalar.SourceScalarPilotStore(replace(self.authority(year),profile=pilot.YEAR_FIELD_PROFILE),self.data)
        writer.apply(year);request=self.request();self.writer(request).apply(request);before=self.case.state()
        receipt=json.loads(writer._receipt_path(year['operation_id']).read_text())
        self.assertEqual(set(receipt['after']),{'target','counter'})
        with mock.patch.object(writer,'_apply_rows',side_effect=AssertionError('Old Year wrote SQL')):
            self.assertEqual(writer.apply(year)['ReleaseYear'],2026)
        self.assertEqual(self.case.state(),before)
        self.assertEqual(self.case.mutate("SELECT KeyID FROM djmdContent WHERE ID='1'"),[(request['value'],)])


class LyricistPilot(ScalarPilot):
    FIELD='lyricist'
    COLUMN='Lyricist'
    PROFILE=pilot.LYRICIST_FIELD_PROFILE
    FIXTURE='native-lyricist-pilot-688.json'
    SHA='d2c8b26e76b5fc70fdc0fff61ac0eb2ea4450e58daf608217a9d32d2ee71b67b'

    def bad_values(self):
        return (True,False,None,2026,2026.0,'\0','line\nline','tab\ttext','café',' leading','trailing ','x'*256)

    def clearing_value(self):return ''

    def test_nonempty_native_replacement_and_recovery_preserve_unrelated_text_and_roles(self):
        self.ref=json.loads((Path(__file__).parent/('fixtures/'+self.FIXTURE)).read_bytes())['cases'][1]
        self.case.mutate("UPDATE djmdContent SET ArtistID='600',ComposerID='601',OrgArtistID='602',RemixerID='603',Commnt='Keep comment',KeyID='700' WHERE ID='1'")
        for identity in ('600','601','602','603'):
            self.case.mutate('INSERT INTO djmdArtist(ID,Name,UUID,rb_local_deleted) VALUES (?,?,?,0)',
                (identity,'Preserve artist '+identity,'00000000-0000-4000-8000-'+identity.zfill(12)))
        artists=self.case.mutate('SELECT * FROM djmdArtist ORDER BY ID')
        for phase in ('journal-ready','before-commit','after-commit'):
            prior=self.ref['target_before']
            self.case.mutate('UPDATE djmdContent SET '+','.join(k+'=?' for k in prior)+' WHERE ID=?',(*prior.values(),'1'))
            self.case.mutate("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount'",(self.ref['counter_before'],))
            self._crash(phase)
            fields=('ArtistID','ComposerID','OrgArtistID','RemixerID','Commnt','KeyID')
            self.assertEqual(self.case.mutate("SELECT "+','.join(fields)+" FROM djmdContent WHERE ID='1'"),[('600','601','602','603','Keep comment','700')])
            self.assertEqual(self.case.mutate('SELECT * FROM djmdArtist ORDER BY ID'),artists)
            self.assertEqual(self.case.mutate("SELECT Lyricist,TrackInfoUpdated,rb_local_usn FROM djmdContent WHERE ID='1'"),
                [tuple(self.ref['target_after'][k] for k in ('Lyricist','TrackInfoUpdated','rb_local_usn'))])

    def test_lyricist_profile_cannot_exchange_any_prior_scalar_profile(self):
        request=self.request();authority=self.authority(request)
        for profile in (pilot.YEAR_FIELD_PROFILE,pilot.RELEASE_DATE_FIELD_PROFILE,pilot.COMMENTS_FIELD_PROFILE,
                        pilot.PLAY_COUNT_FIELD_PROFILE,pilot.RATING_FIELD_PROFILE,pilot.COLOR_FIELD_PROFILE,
                        pilot.HOT_CUE_AUTO_LOAD_FIELD_PROFILE,pilot.KEY_FIELD_PROFILE):
            writer=scalar.SourceScalarPilotStore(replace(authority,profile=profile),self.data)
            with mock.patch.object(writer.lease,'_connect') as connection:
                with self.assertRaises(WriteProofError):writer.apply(request)
                connection.assert_not_called()

    def test_lyricist_authorizer_denies_artist_catalog_and_role_changes(self):
        before=self.case.state();conn=_connect(self.database)
        conn.set_authorizer(lambda *args:scalar._authorizer(*args,field=self.FIELD))
        try:
            for sql in ("UPDATE djmdArtist SET Name='Forbidden' WHERE ID='600'","DELETE FROM djmdArtist",
                        "INSERT INTO djmdArtist(ID) VALUES ('600')","UPDATE djmdContent SET ArtistID='600' WHERE ID='1'",
                        "UPDATE djmdContent SET ComposerID='600' WHERE ID='1'"):
                with self.subTest(sql=sql):
                    with self.assertRaisesRegex(sqlcipher.DatabaseError,'not authorized'):conn.execute(sql)
        finally:conn.set_authorizer(None);conn.close()
        self.assertEqual(self.case.state(),before)

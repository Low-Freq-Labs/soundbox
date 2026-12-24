"""Ordinary registration transport is tested only on synthetic encrypted TEMP DBs."""
from dataclasses import asdict,replace
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from uuid import uuid4

from tests.support.native_library import source_fixture
from tests.support.audio import wave
from soundbox import native_media as media,native_registration_plan as plan,rekordbox_registration_store as store
from soundbox import rekordbox_cue_store as cues,rekordbox_tags as tags
from soundbox.native_paths import capture_aliases
from soundbox.rekordbox_write import _connect,_state,ConflictError,RecoveryRequired,WriteProofError
from research.cdj_export.playlist_transaction import _inventory


class RegistrationStore(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()
        self.source=self.root/'source';source_fixture(self.source)
        self.audio=self.root/'new.wav';wave(self.audio)
        for obj,name,value in ((cues,'_installed_version',lambda:tags.NATIVE_VERSION),(cues,'_closed',lambda:None),
                (tags,'_installed_version',lambda:tags.NATIVE_VERSION),(tags,'_assert_closed',lambda:None)):
            p=mock.patch.object(obj,name,value);p.start();self.addCleanup(p.stop)
        conn=_connect(self.source/'master.db')
        try:schema=tags._schema(conn)
        finally:conn.close()
        self.authority=store.RegistrationAuthority(str(self.source/'master.db'),'123',schema,'0'*64,True)
        self.writer=store.RegistrationStore(self.authority,self.root/'recovery')
        self.facts=media.capture_media(self.audio,self.root/'scratch');self.request=self.make_request()

    def make_request(self,*,facts=None,local='sb-original',identity='2'):
        return dict(format=plan.REQUEST_FORMAT,operation_id=str(uuid4()),source=str(self.source/'master.db'),
            library_id='123',schema_sha256=self.authority.schema_sha256,
            tracks=[plan.make_claim(local,facts or self.facts,native_id=identity,native_uuid=str(uuid4()),
                timestamp='2026-10-31 04:00:00.123 +00:00',day='2026-10-31')])

    def test_corrupt_retention_cannot_delete_the_latest_pair_or_reach_source_sql(self):
        self.writer.apply(self.request)
        pointer=self.writer.root/'registration-latest.json'
        value=json.loads(pointer.read_bytes());value['retiring']=value['current']
        pointer.write_text(json.dumps(value));before=_inventory(self.writer.database)
        archive=self.writer.root/value['current']['archive']
        hashes={name:store._sha(archive/name) for name in ('before.db','after.db')}
        with mock.patch.object(self.writer.lease,'_connect',side_effect=AssertionError('No source SQL before retention validation')):
            with self.assertRaises(RecoveryRequired):self.writer.apply(self.make_request())
        self.assertEqual(_inventory(self.writer.database),before)
        self.assertEqual({name:store._sha(archive/name) for name in hashes},hashes)

    def test_separate_explicit_authority_and_domain_format_are_mandatory(self):
        with self.assertRaises(WriteProofError):replace(self.authority,accepted=False)
        with self.assertRaises(WriteProofError):replace(self.authority,file_types=(19,))
        path=self.root/'authority.json';path.write_text(json.dumps(asdict(self.authority)))
        self.assertIsNone(store.load_authority(path,self.source/'master.db','123'))
        path.write_text(json.dumps(dict(format=store.AUTHORITY_FORMAT,**asdict(self.authority))))
        self.assertEqual(store.load_authority(path,self.source/'master.db','123'),self.authority)

    def test_real_registration_commit_replay_and_later_native_metadata_preserve_the_song(self):
        audio=self.audio.read_bytes();xml=self.writer.xml.read_bytes();before=_inventory(self.writer.database)
        bindings=self.writer.apply(self.request)
        self.assertEqual(bindings[0]['local_id'],'sb-original');self.assertEqual(bindings[0]['native_id'],'2')
        self.assertTrue(bindings[0]['registered']);self.assertFalse(self.writer.journal.exists())
        after=_inventory(self.writer.database)
        self.assertEqual([t for t in before['tables'] if before['tables'][t]!=after['tables'][t]],['agentRegistry','djmdContent'])
        self.assertEqual(self.writer.apply(self.request),bindings)
        conn=_connect(self.writer.database)
        try:conn.execute("UPDATE djmdContent SET Title='Native edit',BPM=12300 WHERE ID='2'")
        finally:conn.close()
        edited=_inventory(self.writer.database);self.assertEqual(self.writer.apply(self.request),bindings)
        self.assertEqual(_inventory(self.writer.database),edited)
        self.assertEqual(self.audio.read_bytes(),audio);self.assertEqual(self.writer.xml.read_bytes(),xml)

    def test_native_removal_after_commit_never_resurrects_a_song(self):
        self.writer.apply(self.request);conn=_connect(self.writer.database)
        try:conn.execute("DELETE FROM djmdContent WHERE ID='2'")
        finally:conn.close()
        current=_inventory(self.writer.database)
        with self.assertRaises(ConflictError):self.writer.apply(self.request)
        self.assertEqual(_inventory(self.writer.database),current)

    def test_completed_receipt_replay_rechecks_the_enabled_library_and_schema(self):
        self.writer.apply(self.request)
        conn=_connect(self.writer.database)
        try:conn.execute("UPDATE djmdProperty SET DBID='another-library'")
        finally:conn.close()
        changed=_inventory(self.writer.database)
        for reconcile in (self.writer.apply,self.writer.prepare_retry,self.writer.committed_bindings):
            with self.subTest(reconcile=reconcile.__name__):
                with self.assertRaisesRegex(ConflictError,'library/schema changed'):
                    reconcile(self.request)
                self.assertEqual(_inventory(self.writer.database),changed)
        conn=_connect(self.writer.database)
        try:
            conn.execute("UPDATE djmdProperty SET DBID='123'")
            conn.execute('CREATE TABLE unrelated_native_schema_change (value TEXT)')
        finally:conn.close()
        changed=_inventory(self.writer.database)
        for reconcile in (self.writer.apply,self.writer.prepare_retry,self.writer.committed_bindings):
            with self.subTest(reconcile=reconcile.__name__,scope='schema'):
                with self.assertRaisesRegex(ConflictError,'library/schema changed'):
                    reconcile(self.request)
                self.assertEqual(_inventory(self.writer.database),changed)

    def test_alias_reuse_is_read_only_and_rechecks_the_alias_before_source_sql(self):
        alias=self.root/'legacy';alias.symlink_to(self.root,target_is_directory=True)
        raw=str(alias/self.audio.name)
        conn=_connect(self.writer.database)
        try:
            conn.execute("UPDATE djmdContent SET FolderPath=?,UUID=?,MasterDBID='123',FileType=11 WHERE ID='1'",(raw,str(uuid4())))
            cursor=conn.execute('SELECT * FROM djmdContent');names=[c[0] for c in cursor.description]
            rows=[dict(zip(names,r,strict=True)) for r in cursor.fetchall()]
        finally:conn.close()
        request=self.make_request();request['tracks'][0]['aliases']=capture_aliases(rows,self.facts)
        before=_inventory(self.writer.database);bindings=self.writer.apply(request)
        self.assertEqual(bindings[0]['native_id'],'1');self.assertEqual(bindings[0]['native_path'],raw)
        self.assertEqual(_inventory(self.writer.database),before)
        alias.unlink();alias.symlink_to(self.source,target_is_directory=True)
        with mock.patch.object(self.writer.lease,'_connect') as c:
            with self.assertRaises((ConflictError,OSError)):self.writer.apply(request)
            c.assert_not_called()

    def test_native_app_open_and_audio_drift_block_before_source_sql(self):
        with mock.patch.object(cues,'_closed',side_effect=WriteProofError('native open')),mock.patch.object(self.writer.lease,'_connect') as c:
            with self.assertRaises(WriteProofError):self.writer.apply(self.request)
            c.assert_not_called()
        os.utime(self.audio,ns=(self.audio.stat().st_atime_ns,self.audio.stat().st_mtime_ns+1))
        with mock.patch.object(self.writer.lease,'_connect') as c:
            with self.assertRaises(ConflictError):self.writer.apply(self.request)
            c.assert_not_called()

    def test_mid_write_audio_drift_rolls_back_without_full_database_restore(self):
        initial=_inventory(self.writer.database);inode=self.writer.database.stat().st_ino
        def drift(phase):
            if phase=='sql-applied':os.utime(self.audio,ns=(self.audio.stat().st_atime_ns,self.audio.stat().st_mtime_ns+1))
        with mock.patch.object(store,'_fault',side_effect=drift),self.assertRaises(ConflictError):self.writer.apply(self.request)
        self.assertEqual(self.writer.recover(),'rolled-back');self.assertEqual(_inventory(self.writer.database),initial)
        self.assertEqual(self.writer.database.stat().st_ino,inode)

    def test_unknown_shared_domain_or_changed_payload_preserves_recovery_and_blocks_sql(self):
        self.writer.journal.write_text('{"format":"foreign"}')
        with mock.patch.object(self.writer.lease,'_connect') as c:
            with self.assertRaises(RecoveryRequired):self.writer.apply(self.request)
            c.assert_not_called()
        self.writer.journal.unlink()
        def fail(phase):
            if phase=='sql-applied':raise RuntimeError('interrupted')
        with mock.patch.object(store,'_fault',side_effect=fail),self.assertRaises(RuntimeError):self.writer.apply(self.request)
        archive=self.writer.root/('registration-'+self.request['operation_id']);(archive/'after.db').write_bytes(b'bad')
        with mock.patch.object(self.writer.lease,'_connect') as c:
            with self.assertRaises(RecoveryRequired):self.writer.recover()
            c.assert_not_called()
        self.assertTrue(self.writer.journal.exists())

    def test_recovery_memo_reuses_only_exact_verified_pairs_after_fresh_payload_hashes(self):
        self.writer.apply(self.request)
        archive=self.writer.root/('registration-'+self.request['operation_id'])
        original=(archive/'operation.json').read_bytes();record=json.loads(original)
        writer=store.RegistrationStore(self.authority,self.writer.root)
        with (mock.patch.object(writer,'_plan',wraps=writer._plan) as reconstruct,
              mock.patch.object(store,'_integrity',wraps=store._integrity) as integrity,
              mock.patch.object(store,'_sha',wraps=store._sha) as hashes):
            writer._validate_record(record);writer._validate_record(deepcopy(record))
            self.assertEqual(reconstruct.call_count,1);self.assertEqual(integrity.call_count,2)
            self.assertEqual(hashes.call_count,8)
            with (mock.patch.object(cues,'_closed',side_effect=WriteProofError('native open')),
                  mock.patch.object(writer.lease,'_connect') as source_sql,self.assertRaises(WriteProofError)):
                writer.apply(self.request)
            source_sql.assert_not_called()
            changed=deepcopy(record);changed['changes'][0]['after']['Title']='unplanned title'
            (archive/'operation.json').write_text(json.dumps(changed))
            writer.journal.write_text(json.dumps(changed))
            with mock.patch.object(writer.lease,'_connect') as source_sql,self.assertRaises(RecoveryRequired):writer.recover()
            source_sql.assert_not_called();writer.journal.unlink()
            self.assertEqual(reconstruct.call_count,2)
            (archive/'operation.json').write_bytes(original)
            payload=archive/'after.db';before=payload.read_bytes();payload.write_bytes(before+b'unknown')
            with self.assertRaises(RecoveryRequired):writer._validate_record(record)
            self.assertEqual(reconstruct.call_count,2);payload.write_bytes(before)
            writer.authority=replace(self.authority,accepted_reference_sha256='1'*64)
            writer._validate_record(record);self.assertEqual(reconstruct.call_count,3)
            writer.authority=replace(self.authority,file_types=(1,))
            with self.assertRaises(WriteProofError):writer._validate_record(record)
            self.assertEqual(reconstruct.call_count,3)
            writer.authority=self.authority
            replacement=self.root/'replaced.db';replacement.write_bytes(writer.database.read_bytes())
            os.replace(replacement,writer.database)
            with self.assertRaises(RecoveryRequired):writer._validate_record(record)
            self.assertEqual(reconstruct.call_count,3)

    def test_non_wave_import_conversion_is_a_noop_without_a_native_snapshot(self):
        before=_inventory(self.writer.database)
        tracks=[dict(id='mp3',path=str(self.root/'not-opened.mp3')),
                dict(id='m4a',path=str(self.root/'not-opened.m4a'))]
        with (mock.patch.object(self.writer.lease,'_lock',side_effect=AssertionError('no conversion action')),
              mock.patch.object(store,'encrypted_backup',side_effect=AssertionError('no conversion snapshot'))):
            self.assertEqual(self.writer.convert_imports(tracks,self.root/'originals',str(uuid4())),[])
        self.assertEqual(_inventory(self.writer.database),before)
        self.assertFalse((self.root/'originals').exists())

    def test_integer_wave_conversion_noop_leaves_fresh_registration_capture_responsible_for_bytes(self):
        from test_wave_conversion import wave as float_wave
        tracks=[dict(id='new',path=str(self.audio))];before=self.audio.read_bytes()
        with (mock.patch.object(self.writer.lease,'_lock',side_effect=AssertionError('no conversion action')),
              mock.patch.object(store,'encrypted_backup',side_effect=AssertionError('no conversion snapshot'))):
            self.assertEqual(self.writer.convert_imports(tracks,self.root/'originals',str(uuid4())),[])
        self.assertEqual(self.audio.read_bytes(),before)
        self.assertFalse((self.root/'originals').exists())
        # A float replacement after the header-only no-op cannot inherit that
        # observation as registration permission or bypass fresh byte capture.
        float_wave(self.audio)
        with mock.patch.object(self.writer,'_apply_sql',side_effect=AssertionError('no source SQL')):
            with self.assertRaisesRegex(ValueError,'Only integer PCM WAVE'):
                self.writer.prepare(tracks)

    def test_import_recovery_only_reads_existing_receipts_and_never_starts_a_float_conversion(self):
        from test_wave_conversion import wave as float_wave
        float_wave(self.audio)
        before=self.audio.read_bytes()
        tracks=[dict(id='new',path=str(self.audio))]
        recovery=self.root/'originals'
        operation=str(uuid4())
        self.assertEqual(self.writer.convert_imports(tracks,recovery,operation,resume_only=True),[])
        self.assertEqual(self.audio.read_bytes(),before)
        self.assertFalse(recovery.exists())
        receipt=self.writer.convert_imports(tracks,recovery,operation)
        self.assertEqual(self.writer.convert_imports(tracks,recovery,operation,resume_only=True),receipt)

    def test_integer_wave_with_conversion_receipt_still_reconciles_and_checks_original(self):
        from test_wave_conversion import wave as float_wave
        from soundbox import wave_conversion
        float_wave(self.audio);original=self.audio.read_bytes();operation=str(uuid4())
        tracks=[dict(id='new',path=str(self.audio))];recovery=self.root/'originals'
        first=self.writer.convert_imports(tracks,recovery,operation)
        self.assertEqual(len(first),1)
        self.assertEqual(self.writer.convert_imports(tracks,recovery,operation),first)
        saved=recovery/operation/wave_conversion.result_key(self.audio)/'original.wav'
        self.assertEqual(saved.read_bytes(),original);saved.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'Original WAVE recovery bytes changed'):
            self.writer.convert_imports(tracks,recovery,operation)

    def test_malformed_conversion_receipt_and_uncertain_header_keep_guarded_pipeline(self):
        from soundbox import wave_conversion
        operation=str(uuid4());recovery=self.root/'originals'
        receipt=recovery/operation/wave_conversion.result_key(self.audio)/'receipt.json'
        receipt.parent.mkdir(parents=True);receipt.write_text('{}')
        tracks=[dict(id='new',path=str(self.audio))]
        with self.assertRaisesRegex(ValueError,'Unknown WAVE conversion receipt'):
            self.writer.convert_imports(tracks,recovery,operation)
        receipt.unlink();receipt.symlink_to(self.root/'absent-receipt')
        with mock.patch.object(self.writer.lease,'_lock',side_effect=WriteProofError('guard reached')):
            with self.assertRaisesRegex(WriteProofError,'guard reached'):
                self.writer.convert_imports(tracks,recovery,operation)
        receipt.unlink();alias=self.root/'alias.wav';alias.symlink_to(self.audio)
        with mock.patch.object(self.writer.lease,'_lock',side_effect=WriteProofError('guard reached')):
            with self.assertRaisesRegex(WriteProofError,'guard reached'):
                self.writer.convert_imports([dict(id='new',path=str(alias))],recovery,operation)
        self.audio.write_bytes(b'unknown WAVE')
        with mock.patch.object(self.writer.lease,'_lock',side_effect=WriteProofError('guard reached')):
            with self.assertRaisesRegex(WriteProofError,'guard reached'):
                self.writer.convert_imports(tracks,recovery,operation)

    def test_desktop_legacy_permission_preserves_registration_scope_and_enables_rotation(self):
        path=self.root/'rekordbox-registration-authority.json'
        raw=json.dumps(dict(format=store.AUTHORITY_FORMAT,**asdict(replace(self.authority,retain_full_backups=True))))
        path.write_text(raw)
        loaded=store.load_authority(path,self.source/'master.db','123')
        self.assertEqual(loaded,self.authority)
        self.assertEqual(path.read_text(),raw)
        self.assertIsNone(store.load_authority(path,self.source/'master.db','another'))

    def test_bounded_retention_keeps_latest_pair_and_all_operation_receipts(self):
        self.writer.apply(self.request);first=self.writer.root/('registration-'+self.request['operation_id'])
        other=self.root/'second.wav';wave(other);facts=media.capture_media(other,self.root/'scratch')
        request=self.make_request(facts=facts,local='sb-second',identity='3');self.writer.apply(request)
        second=self.writer.root/('registration-'+request['operation_id'])
        self.assertFalse((first/'before.db').exists());self.assertFalse((first/'after.db').exists())
        for name in ('operation.json','result.json','before.xml','after.xml','retired.json'):self.assertTrue((first/name).exists())
        self.assertTrue((second/'before.db').exists());self.assertTrue((second/'after.db').exists())
        self.assertEqual(self.writer.apply(self.request)[0]['native_id'],'2')
        self.assertTrue((second/'before.db').exists())

    def test_registration_holds_the_existing_tag_lane_and_pending_domain_blocks_its_sql(self):
        tag=tags.LiveTagStore(tags.TagWriteAuthority(str(self.writer.database),'123',self.authority.schema_sha256),self.writer.root)
        with self.writer.lease._lock(),self.assertRaises(WriteProofError):tag.check_ready()
        def fail(phase):
            if phase=='sql-applied':raise RuntimeError('interrupted')
        with mock.patch.object(store,'_fault',side_effect=fail),self.assertRaises(RuntimeError):self.writer.apply(self.request)
        with mock.patch.object(tag,'_connect') as c:
            with self.assertRaises(RecoveryRequired):tag.check_ready()
            c.assert_not_called()

    def test_native_acceptance_pairs_are_excluded_from_ordinary_payload_retirement(self):
        writer=store.RegistrationStore(replace(self.authority,retain_full_backups=True),self.writer.root)
        writer.apply(self.request);archive=writer.root/('registration-'+self.request['operation_id'])
        self.assertTrue((archive/'before.db').exists());self.assertTrue((archive/'after.db').exists())
        self.assertFalse((writer.root/'registration-latest.json').exists())

    def test_actual_process_exit_recovers_journal_wal_spill_and_receipt_boundaries(self):
        child='''import os,json,sys
from pathlib import Path
from soundbox import rekordbox_registration_store as s,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:'6.8.7.0303'
a=json.loads(Path(sys.argv[1]).read_text());a['file_types']=tuple(a['file_types'])
w=s.RegistrationStore(s.RegistrationAuthority(**a),Path(sys.argv[2]));mode=sys.argv[4]
original=w.lease._connect
def connect():
 conn=original()
 if mode=='wal':conn.execute('PRAGMA journal_mode=WAL')
 if mode=='spill':conn.execute('PRAGMA cache_size=1');conn.execute('PRAGMA cache_spill=1')
 return conn
w.lease._connect=connect
def fault(phase):
 if phase==sys.argv[3]:os._exit(73)
s._fault=fault
w.apply(json.loads(Path(sys.argv[5]).read_text()))
'''
        phases=[('payload-ready','delete'),('journal-ready','delete'),('sql-applied','delete'),('sql-committed','delete'),
                ('receipt-ready','delete'),('journal-retired','delete'),('sql-applied','wal'),('sql-committed','wal'),('sql-applied','spill')]
        for i,(phase,mode) in enumerate(phases):
            with self.subTest(phase=phase,mode=mode):
                area=self.root/str(i);source=area/'source';source_fixture(source)
                conn=_connect(source/'master.db')
                try:schema=tags._schema(conn);initial=_state(conn)
                finally:conn.close()
                authority=replace(self.authority,database=str(source/'master.db'),schema_sha256=schema)
                req={**self.request,'operation_id':str(uuid4()),'source':str(source/'master.db'),'schema_sha256':schema}
                (area/'authority.json').write_text(json.dumps(asdict(authority)));(area/'request.json').write_text(json.dumps(req))
                r=subprocess.run([sys.executable,'-c',child,str(area/'authority.json'),str(area/'recovery'),phase,mode,str(area/'request.json')],
                                 capture_output=True,text=True,timeout=60)
                self.assertEqual(r.returncode,73,r.stderr)
                w=store.RegistrationStore(authority,area/'recovery');committed=phase in ('sql-committed','receipt-ready','journal-retired')
                expected=None if phase in ('payload-ready','journal-retired') else 'committed' if committed else 'rolled-back'
                self.assertEqual(w.recover(),expected)
                if not committed:self.assertEqual(_inventory(w.database),initial)
                if not committed and phase!='payload-ready':req={**req,'operation_id':str(uuid4())}
                self.assertEqual(w.apply(req)[0]['native_id'],'2');self.assertFalse(w.journal.exists())

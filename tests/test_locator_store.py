"""Existing-record relocation proofs on encrypted TEMP libraries only."""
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

from tests.support.native_library import source_fixture
from tests.support.audio import wave
from soundbox import rekordbox_locator_store as locator,rekordbox_cue_store as cues,rekordbox_tags as tags
from soundbox.rekordbox_write import _connect,_state,ConflictError,RecoveryRequired,WriteProofError


class LocatorWrites(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name).resolve()
        self.source=self.root/'source';source_fixture(self.source)
        self.original=self.root/'original.flac';self.original.write_bytes(b'verified original fixture')
        self.target=self.root/'song.wav';wave(self.target)
        conn=_connect(self.source/'master.db')
        try:
            conn.execute("UPDATE djmdContent SET UUID='uuid-one',FileType=5,FileNameL='song.flac',rb_local_synced=1,usn=NULL WHERE ID='1'")
            schema=tags._schema(conn)
        finally:conn.close()
        for obj,key in ((cues,'_closed'),(tags,'_assert_closed')):self.enterContext(mock.patch.object(obj,key,return_value=None))
        for obj in (cues,tags):self.enterContext(mock.patch.object(obj,'_installed_version',return_value=tags.NATIVE_VERSION))
        self.authority=locator.LocatorAuthority(str(self.source/'master.db'),'123',schema,'0'*64,('1',))
        self.writer=locator.LocatorStore(self.authority,self.root/'data')
        old, media = self.missing_recording()
        self.tracks=[dict(id='1',uuid='uuid-one',before_path=str(old),target=media.path,
                          reconnect=asdict(media),sample_rate=self.writer._sample_rate(media))]

    def missing_recording(self):
        from soundbox.native_media import capture_media
        old = self.root / 'old name.wav'
        db = _connect(self.source / 'master.db')
        try:
            db.execute("UPDATE djmdContent SET FileType=11, Length=1, FolderPath=? WHERE ID='1'", (str(old),))
        finally:
            db.close()
        return old, capture_media(self.target, self.root)

    def test_reconnect_retires_only_current_pair_and_replay_requires_current_receipt(self):
        plan = self.writer.prepare(self.tracks)
        folder = self.writer.root / plan['archive']
        previous = self.writer.root / 'media-locator-previous'
        previous.mkdir(mode=0o700)
        old_receipt = self.writer.root / 'last-result.json'
        old_receipt.write_bytes(b'{"legacy":true}')
        backup = previous / 'before.db'
        backup.write_bytes(b'prior recovery')
        self.assertEqual(self.writer.apply(plan), 'committed')
        self.assertFalse(folder.exists())
        self.assertEqual(backup.read_bytes(), b'prior recovery')
        self.assertEqual(old_receipt.read_bytes(), b'{"legacy":true}')
        writer = locator.LocatorStore(self.authority, self.root/'data')
        before = self.snapshot()
        self.assertEqual(writer.apply(plan), 'committed')
        (writer.root/'current-result.json').write_bytes(b'{}')
        with self.assertRaises(RecoveryRequired):
            writer.apply(plan)
        self.assertFalse(writer.journal.exists())
        self.assertEqual(self.snapshot(), before)

    def test_lost_prepared_marker_refuses_reconnect_before_native_mutation(self):
        plan = self.writer.prepare(self.tracks)
        folder = self.writer.root / plan['archive']
        (folder/'.sealed').rename(self.root/'retained-marker')
        before = self.snapshot()
        evidence = {p: p.read_bytes() for p in folder.iterdir()}
        with self.assertRaises(RecoveryRequired):
            self.writer.apply(plan)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.writer.journal.exists())
        self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, evidence)

    def test_reconnect_cleanup_resumes_after_partial_retirement(self):
        plan = self.writer.prepare(self.tracks)
        folder = self.writer.root / plan['archive']
        unlink = os.unlink
        def interrupt(name, *args, **kwargs):
            unlink(name, *args, **kwargs)
            if name == 'after.db' and kwargs.get('dir_fd') is not None:
                raise OSError('interrupted cleanup')
        with mock.patch.object(os, 'unlink', interrupt), self.assertRaisesRegex(OSError, 'interrupted cleanup'):
            self.writer.apply(plan)
        self.assertFalse((folder/'after.db').exists())
        self.assertTrue((folder/'before.db').is_file())
        self.assertTrue(self.writer.journal.is_file())
        writer = locator.LocatorStore(self.authority, self.root/'data')
        self.assertEqual(writer.recover(), 'committed')
        self.assertFalse(folder.exists())
        self.assertFalse(writer.journal.exists())
        self.assertIsNone(writer.recover())
        self.assertEqual(self.snapshot(), plan['after'])

    def test_reconnect_different_uuid_at_same_path_refuses_acknowledgement(self):
        plan = self.writer.prepare(self.tracks)
        folder = self.writer.root / plan['archive']
        def replace_row(phase):
            if phase == 'receipt':
                conn = _connect(self.source/'master.db')
                try:
                    conn.execute("UPDATE djmdContent SET UUID='other' WHERE ID='1'")
                finally:
                    conn.close()
        with mock.patch.object(locator, '_fault', replace_row), self.assertRaises(RecoveryRequired):
            self.writer.apply(plan)
        self.assertNotIn('ack_sha256', json.loads(self.writer.journal.read_bytes()))
        with self.assertRaises(RecoveryRequired):
            locator.LocatorStore(self.authority, self.root/'data').recover()
        for name in locator.PAYLOADS:
            self.assertEqual(locator._sha(folder/name), plan['payload_sha256'][name])

    def test_reconnect_incomplete_receipt_blocks_cleanup(self):
        plan = self.writer.prepare(self.tracks)
        folder = self.writer.root / plan['archive']
        def damage_receipt(phase):
            if phase == 'receipt':
                (self.writer.root/'current-result.json').write_bytes(b'{}')
        with mock.patch.object(locator, '_fault', damage_receipt), self.assertRaises(RecoveryRequired):
            self.writer.apply(plan)
        self.assertEqual(json.loads(self.writer.journal.read_bytes()), plan)
        for name in locator.PAYLOADS:
            self.assertEqual(locator._sha(folder/name), plan['payload_sha256'][name])

    def test_reconnect_same_bytes_replaced_after_ack_preserves_journal(self):
        plan = self.writer.prepare(self.tracks)
        folder = self.writer.root / plan['archive']
        payload = folder / 'before.db'
        def interrupt(phase):
            if phase == 'ack':
                raise RuntimeError('durable ack')
        with mock.patch.object(locator, '_fault', interrupt), self.assertRaisesRegex(RuntimeError, 'durable ack'):
            self.writer.apply(plan)
        replacement = self.root/'copy.db'
        replacement.write_bytes(payload.read_bytes())
        replacement.replace(payload)
        original = {p: (p.stat().st_ino, p.read_bytes()) for p in [*folder.iterdir(), self.writer.journal]}
        with self.assertRaises(RecoveryRequired):
            locator.LocatorStore(self.authority, self.root/'data').recover()
        for path, evidence in original.items():
            self.assertEqual((path.stat().st_ino, path.read_bytes()), evidence)

    def test_reconnect_journal_before_retention_keeps_historical_pair(self):
        plan = self.writer.prepare(self.tracks)
        folder = self.writer.root / plan['archive']
        plan.pop('temporary_id', None)
        (folder/'.sealed').unlink(missing_ok=True)
        (folder/'operation.json').write_bytes(locator._json(plan))
        original = {path: (path.stat().st_ino, path.read_bytes()) for path in folder.iterdir()}
        self.writer.journal.write_bytes(locator._json(plan))
        self.assertEqual(locator.LocatorStore(self.authority, self.root/'data').recover(), 'rolled-back')
        for path, evidence in original.items():
            self.assertEqual((path.stat().st_ino, path.read_bytes()), evidence)

    def test_reconnect_renamed_recording_preserves_native_row_and_recovers_commit(self):
        old, media = self.missing_recording()
        before = self.snapshot()
        def fail(phase):
            if phase == 'committed':
                raise RuntimeError('interrupted')
        with mock.patch.object(locator, '_fault', fail), self.assertRaisesRegex(RuntimeError, 'interrupted'):
            self.writer.reconnect('1', 'uuid-one', str(old), media)
        self.assertEqual(locator.LocatorStore(self.authority, self.root/'data').recover(), 'committed')
        db = _connect(self.source/'master.db', readonly=True)
        try:
            row = locator.encoded_row(db, 'djmdContent', '1')
            self.assertEqual((row['FolderPath'], row['FileNameL'], row['UUID'], row['FileType']),
                             (str(self.target), self.target.name, 'uuid-one', 11))
        finally:
            db.close()
        after = self.snapshot()
        for table, value in before['tables'].items():
            if table not in ('agentRegistry', 'djmdContent'):
                self.assertEqual(after['tables'][table], value)
        self.assertFalse(old.exists())

    def test_reconnect_refuses_private_stages_before_preparing_sql(self):
        from soundbox.native_media import capture_media
        from uuid import uuid4
        snapshot = self.snapshot()
        for kind in ('media', 'wave'):
            with self.subTest(kind=kind):
                stage = self.root / f'.soundbox-{kind}-{uuid4()}.wav'
                stage.write_bytes(self.target.read_bytes())
                media = capture_media(stage, self.root)
                track = dict(self.tracks[0], target=str(stage), reconnect=asdict(media))
                with self.assertRaisesRegex(ConflictError, 'Recovery audio'):
                    self.writer.prepare([track])
                self.assertFalse(self.writer.journal.exists())
                self.assertEqual(self.snapshot(), snapshot)
                self.assertEqual(stage.read_bytes(), self.target.read_bytes())

    def test_returned_original_and_replaced_candidate_block_reconnect(self):
        old, media = self.missing_recording()
        before = self.snapshot()
        wave(old)
        with self.assertRaises(ConflictError):
            self.writer.reconnect('1', 'uuid-one', str(old), media)
        old.unlink()
        wave(self.target, seconds=4)
        with self.assertRaises(ConflictError):
            self.writer.reconnect('1', 'uuid-one', str(old), media)
        self.assertEqual(self.snapshot(), before)

    def test_reconnect_rejects_sample_rate_drift_and_wrong_duration_before_sql(self):
        from soundbox.native_media import capture_media
        old, media = self.missing_recording()
        db = _connect(self.source/'master.db')
        try:
            db.execute("UPDATE djmdContent SET SampleRate=44100 WHERE ID='1'")
        finally:
            db.close()
        before = self.snapshot()
        for facts in (dict(rate=48000), dict(seconds=2)):
            wave(self.target, **facts)
            media = capture_media(self.target, self.root)
            with self.assertRaisesRegex(ConflictError, 'sample rate'):
                self.writer.reconnect('1', 'uuid-one', str(old), media)
            self.assertEqual(self.snapshot(), before)

    def test_original_returns_during_reconnect_and_rollback_can_retire(self):
        old, media = self.missing_recording()
        before = self.snapshot()
        def returned(phase):
            if phase == 'sql':
                wave(old)
        with mock.patch.object(locator, '_fault', returned), self.assertRaises(ConflictError):
            self.writer.reconnect('1', 'uuid-one', str(old), media)
        self.assertTrue(self.writer.journal.exists())
        self.assertEqual(locator.LocatorStore(self.authority, self.root/'data').recover(), 'rolled-back')
        self.assertFalse(self.writer.journal.exists())
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(old.is_file())
        media.revalidate()

    def snapshot(self):
        conn=_connect(self.source/'master.db',readonly=True)
        try:return _state(conn)
        finally:conn.close()

    def test_legacy_locator_is_neither_prepared_nor_replayed(self):
        legacy=dict(id='1',uuid='uuid-one',before_path='/never/open.wav',target=str(self.target),
                    original=str(self.original),before_sha256=locator._sha(self.original),
                    after_sha256=locator._sha(self.target))
        before=self.snapshot()
        original=self.original.read_bytes()
        target=self.target.read_bytes()
        with self.assertRaises(RecoveryRequired):
            self.writer.prepare([legacy])
        record=dict(format=locator.FORMAT,tracks=[legacy])
        self.writer.journal.write_text(json.dumps(record))
        with mock.patch.object(self.writer.lease,'_connect') as sql:
            with self.assertRaisesRegex(RecoveryRequired,'Legacy conversion'):
                self.writer.recover()
            sql.assert_not_called()
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(self.original.read_bytes(),original)
        self.assertEqual(self.target.read_bytes(),target)
        self.assertEqual(self.writer.journal.read_bytes(),json.dumps(record).encode())

    def test_changed_source_row_is_preserved_and_sql_cannot_touch_musical_fields(self):
        plan=self.writer.prepare(self.tracks);conn=_connect(self.source/'master.db')
        try:conn.execute("UPDATE djmdContent SET Title='new user title' WHERE ID='1'")
        finally:conn.close()
        before=self.snapshot()
        with self.assertRaises(ConflictError):self.writer.apply(plan)
        self.assertEqual(self.snapshot(),before)
        conn=_connect(self.source/'master.db')
        try:
            conn.set_authorizer(locator._authorizer)
            with self.assertRaises(Exception):conn.execute("UPDATE djmdContent SET BPM=999 WHERE ID='1'")
        finally:conn.close()

    def test_process_exit_before_and_after_sql_commit_recovers_exactly_including_wal(self):
        for phase,mode in (('journal','delete'),('sql','delete'),('committed','delete'),('receipt','delete'),
                           ('sql','wal'),('committed','wal'),('sealed','delete'),('ack','wal'),('retired','delete')):
            with self.subTest(phase=phase,mode=mode):
                conn=_connect(self.source/'master.db')
                try:conn.execute("UPDATE djmdContent SET FolderPath=?,FileType=11,FileNameL='song.flac',rb_file_id=NULL WHERE ID='1'",(self.tracks[0]['before_path'],))
                finally:conn.close()
                plan=self.writer.prepare(self.tracks);before=self.snapshot()
                path=self.root/'child.json';path.write_text(json.dumps(dict(authority=asdict(self.authority),data=str(self.root/'data'),plan=plan,phase=phase,mode=mode)))
                code='''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_locator_store as s,rekordbox_cue_store as c,rekordbox_tags as t
b=json.loads(Path(sys.argv[1]).read_bytes());c._closed=lambda:None;t._assert_closed=lambda:None
c._installed_version=t._installed_version=lambda:t.NATIVE_VERSION
a=b['authority'];a['track_ids']=tuple(a['track_ids']);w=s.LocatorStore(s.LocatorAuthority(**a),b['data'])
old=w.lease._connect
def connect():
 conn=old()
 if b['mode']=='wal':conn.execute('PRAGMA journal_mode=WAL')
 return conn
w.lease._connect=connect;s._fault=lambda p:os._exit(73) if p==b['phase'] else None
w.apply(b['plan'])
'''
                result=subprocess.run([sys.executable,'-c',code,str(path)],capture_output=True,text=True)
                self.assertEqual(result.returncode,73,result.stderr)
                committed=phase in ('committed','sealed','receipt','ack','retired')
                self.assertEqual(self.writer.recover(),'committed' if committed else 'rolled-back')
                self.assertEqual(self.snapshot(),plan['after'] if committed else before)
                self.assertFalse(self.writer.journal.exists())
                self.assertFalse((self.writer.root/plan['archive']).exists())

    def test_unknown_journal_or_changed_backup_never_opens_source_connection(self):
        plan=self.writer.prepare(self.tracks);self.writer.journal.write_text('{"format":"unknown"}')
        with mock.patch.object(self.writer.lease,'_connect') as connection,self.assertRaises(RecoveryRequired):self.writer.apply(plan)
        connection.assert_not_called();self.writer.journal.unlink()
        (self.writer.root/plan['archive']/'after.db').write_bytes(b'bad')
        with mock.patch.object(self.writer.lease,'_connect') as connection,self.assertRaises(RecoveryRequired):self.writer.apply(plan)
        connection.assert_not_called()

    def test_recovery_memo_keeps_fresh_hashes_and_revalidates_changed_intentions(self):
        record=self.writer.prepare(self.tracks);folder=self.writer.root/record['archive']
        # Restart has no successful preparation proof to reuse.
        self.writer=locator.LocatorStore(self.authority,self.root/'data')
        original=(folder/'operation.json').read_bytes()
        with (mock.patch.object(locator,'_state',wraps=locator._state) as inventory,
              mock.patch.object(self.writer,'_plan',wraps=self.writer._plan) as reconstruct,
              mock.patch.object(locator,'_sha',wraps=locator._sha) as hashes):
            self.writer._validate(record);self.writer._validate(deepcopy(record))
            self.assertEqual(inventory.call_count,2);self.assertEqual(reconstruct.call_count,1)
            self.assertEqual(hashes.call_count,8)
            with (mock.patch.object(cues,'_closed',side_effect=WriteProofError('native open')),
                  mock.patch.object(self.writer.lease,'_connect') as source_sql,self.assertRaises(WriteProofError)):
                self.writer.apply(record)
            source_sql.assert_not_called()
            changed=deepcopy(record);changed['timestamp']='2100-01-01 00:00:00.123 +00:00'
            (folder/'operation.json').write_text(json.dumps(changed))
            self.writer.journal.write_text(json.dumps(changed))
            with mock.patch.object(self.writer.lease,'_connect') as source_sql,self.assertRaises(RecoveryRequired):self.writer.recover()
            source_sql.assert_not_called();self.writer.journal.unlink()
            self.assertEqual(reconstruct.call_count,2)
            (folder/'operation.json').write_bytes(original)
            payload=folder/'after.db';before=payload.read_bytes();payload.write_bytes(before+b'unknown')
            count=inventory.call_count
            with self.assertRaises(RecoveryRequired):self.writer._validate(record)
            self.assertEqual(inventory.call_count,count);payload.write_bytes(before)
            self.writer.authority=replace(self.authority,authorization_sha256='1'*64)
            with self.assertRaises(RecoveryRequired):self.writer._validate(record)
            self.assertEqual(inventory.call_count,count)
            self.writer.authority=self.authority
            replacement=self.root/'replaced.db';replacement.write_bytes(self.writer.database.read_bytes())
            os.replace(replacement,self.writer.database)
            with self.assertRaises(RecoveryRequired):self.writer._validate(record)
            self.assertEqual(inventory.call_count,count)

    def test_prepared_pair_reuses_its_semantics_but_hashes_all_payloads_before_sql(self):
        record=self.writer.prepare(self.tracks);folder=self.writer.root/record['archive']
        with (mock.patch.object(locator,'_state',wraps=locator._state) as inventory,
              mock.patch.object(self.writer,'_plan',wraps=self.writer._plan) as reconstruct,
              mock.patch.object(locator,'_sha',wraps=locator._sha) as hashes):
            self.writer._validate(deepcopy(record));self.writer._validate(record)
            self.assertEqual(inventory.call_count,0);self.assertEqual(reconstruct.call_count,0)
            self.assertEqual(hashes.call_count,8)
            payload=folder/'after.db';stat=payload.stat();raw=payload.read_bytes()
            payload.write_bytes(raw[:-1]+bytes((raw[-1]^1,)))
            os.utime(payload,ns=(stat.st_atime_ns,stat.st_mtime_ns))
            with mock.patch.object(self.writer.lease,'_connect') as source_sql,self.assertRaises(RecoveryRequired):
                self.writer.apply(record)
            source_sql.assert_not_called();self.assertEqual(inventory.call_count,0)

    def test_unexpected_staged_target_cannot_seed_preparation_proof(self):
        before=self.snapshot();apply=locator._apply
        def unexpected_target(conn,changes):
            apply(conn,changes)
            conn.execute("UPDATE djmdContent SET Title='unexpected staging edit' WHERE ID='1'")
        with mock.patch.object(locator,'_apply',side_effect=unexpected_target),self.assertRaises(WriteProofError):
            self.writer.prepare(self.tracks)
        self.assertIsNone(self.writer._verified_recovery_record_key)
        self.assertEqual(self.snapshot(),before)
        self.assertFalse(any(self.writer.root.glob('media-locator-*/operation.json')))

    def test_changed_prepared_record_misses_seed_and_reconstructs_its_scope(self):
        record=self.writer.prepare(self.tracks);changed=deepcopy(record)
        changed['timestamp']='2100-01-01 00:00:00.123 +00:00'
        (self.writer.root/record['archive']/'operation.json').write_text(json.dumps(changed))
        with (mock.patch.object(locator,'_state',wraps=locator._state) as inventory,
              mock.patch.object(self.writer,'_plan',wraps=self.writer._plan) as reconstruct,
              mock.patch.object(self.writer.lease,'_connect') as source_sql,self.assertRaises(RecoveryRequired)):
            self.writer.apply(changed)
        self.assertGreater(inventory.call_count,0);reconstruct.assert_called_once();source_sql.assert_not_called()

    def test_corruption_during_archive_creation_cannot_seed_or_publish_a_prepared_pair(self):
        before=self.snapshot();copy=locator.copy_state;atomic=locator.atomic_bytes
        for name in locator.PAYLOADS:
            with self.subTest(payload=name):
                def corrupt(path):
                    if path.name==name:
                        with path.open('r+b') as handle:
                            first=handle.read(1);handle.seek(0);handle.write(bytes((first[0]^1,)))
                def corrupt_copy(src,dst):
                    copy(src,dst);corrupt(dst)
                def corrupt_atomic(path,payload):
                    atomic(path,payload);corrupt(path)
                with (mock.patch.object(locator,'copy_state',side_effect=corrupt_copy),
                      mock.patch.object(locator,'atomic_bytes',side_effect=corrupt_atomic),
                      mock.patch.object(self.writer.lease,'_connect') as source_sql,
                      self.assertRaisesRegex(WriteProofError,'archive differs')):
                    self.writer.prepare(self.tracks)
                source_sql.assert_not_called()
                self.assertIsNone(self.writer._verified_recovery_record_key)
                self.assertFalse(self.writer.journal.exists())
                self.assertFalse(any(self.writer.root.glob('media-locator-*/operation.json')))
                self.assertEqual(self.snapshot(),before)

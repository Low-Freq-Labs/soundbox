"""Ordinary registration transport is tested only on synthetic encrypted TEMP DBs."""
from dataclasses import asdict,replace
from copy import deepcopy
import errno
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
from soundbox import shared_imports
from soundbox.native_ack import pending_acks
from soundbox.rekordbox_analysis_store import shared_root
from soundbox.state_repository import StateRepository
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
        first=self.writer.root/('registration-'+self.request['operation_id'])
        value=dict(format='soundbox-registration-retention-v1', source=self.authority.database,
                   library_id='123', schema_sha256=self.authority.schema_sha256,
                   application_version=self.authority.application_version,
                   current=dict(archive=first.name,operation_sha256=store._sha(first/'operation.json')))
        value['retiring']=value['current']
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
            from soundbox.media_transition import require_original_import
            require_original_import(self.root,dict(id=str(uuid4()),tracks=tracks),[])
        self.assertEqual(_inventory(self.writer.database),before)
        self.assertFalse((self.root/'originals').exists())

    def test_integer_wave_conversion_noop_leaves_fresh_registration_capture_responsible_for_bytes(self):
        from test_wave_conversion import wave as float_wave
        tracks=[dict(id='new',path=str(self.audio))];before=self.audio.read_bytes()
        with (mock.patch.object(self.writer.lease,'_lock',side_effect=AssertionError('no conversion action')),
              mock.patch.object(store,'encrypted_backup',side_effect=AssertionError('no conversion snapshot'))):
            from soundbox.media_transition import require_original_import
            require_original_import(self.root,dict(id=str(uuid4()),tracks=tracks),[])
        self.assertEqual(self.audio.read_bytes(),before)
        self.assertFalse((self.root/'originals').exists())
        # A float replacement after the header-only no-op cannot inherit that
        # observation as registration permission or bypass fresh byte capture.
        float_wave(self.audio)
        with mock.patch.object(self.writer,'_apply_sql',side_effect=AssertionError('no source SQL')):
            with self.assertRaisesRegex(ValueError,'Only integer PCM WAVE'):
                self.writer.prepare(tracks)

    def test_desktop_legacy_permission_preserves_registration_scope_and_enables_rotation(self):
        path=self.root/'rekordbox-registration-authority.json'
        raw=json.dumps(dict(format=store.AUTHORITY_FORMAT,**asdict(replace(self.authority,retain_full_backups=True))))
        path.write_text(raw)
        loaded=store.load_authority(path,self.source/'master.db','123')
        self.assertEqual(loaded,self.authority)
        self.assertEqual(path.read_text(),raw)
        self.assertIsNone(store.load_authority(path,self.source/'master.db','another'))

    def test_later_registration_never_retires_unacknowledged_pairs(self):
        self.writer.apply(self.request);first=self.writer.root/('registration-'+self.request['operation_id'])
        other=self.root/'second.wav';wave(other);facts=media.capture_media(other,self.root/'scratch')
        request=self.make_request(facts=facts,local='sb-second',identity='3');self.writer.apply(request)
        second=self.writer.root/('registration-'+request['operation_id'])
        for name in ('operation.json','result.json','before.xml','after.xml','before.db','after.db'):
            self.assertTrue((first/name).exists())
        self.assertFalse((self.writer.root/'registration-latest.json').exists())
        self.assertTrue((second/'before.db').exists());self.assertTrue((second/'after.db').exists())
        self.assertEqual(self.writer.apply(self.request)[0]['native_id'],'2')
        self.assertTrue((second/'before.db').exists())

    def _desktop(self):
        data = self.root/'app'
        repo = StateRepository(data/'library.json')
        writer = store.RegistrationStore(self.authority, shared_root(data, self.authority.database, '123'))
        job = dict(id=self.request['operation_id'], source=self.authority.database, library_id='123',
                   tracks=[dict(id='sb-original', path=str(self.audio))], destination=dict(kind='collection'),
                   preferences=shared_imports.import_preferences({}), request=deepcopy(self.request), bindings=[],
                   membership=None, error='', retry=False)
        shared_imports.validate([job])
        repo.save({'settings': {shared_imports.KEY: [job]}})
        return writer, repo, writer.root/('registration-'+job['id']), job

    def test_registration_retires_after_durable_ack_and_rejects_stale_replay(self):
        writer, repo, archive, job = self._desktop()
        audio = self.audio.read_bytes()
        first = writer.apply(self.request)
        self.assertTrue((archive/'before.db').is_file())
        writer = store.RegistrationStore(self.authority, writer.root)
        self.assertEqual(writer.apply(self.request), first)
        ticket = writer.acknowledgement(self.request)
        self.assertIsNotNone(ticket)
        self.assertFalse(pending_acks(repo))
        bindings = [{k:v for k,v in b.items() if k!='registered'} for b in first]
        repo.save({'settings': {shared_imports.KEY: [], shared_imports.BINDINGS: bindings}}, native_acks=(ticket,))
        self.assertTrue((archive/'after.db').is_file())
        self.assertEqual(pending_acks(repo), (ticket,))
        store.retire_native_ack(repo, ticket)
        self.assertFalse(archive.exists())
        self.assertFalse(pending_acks(repo))
        current = json.loads((writer.root/'current-result.json').read_bytes())
        self.assertEqual(set(current), {'format', 'source', 'library_id', 'source_file_id', 'outcome',
                                        'inactive_sqlite_journal', 'operation_id'})
        self.assertEqual(current['operation_id'], ticket.operation_id)
        before = _inventory(writer.database)
        with self.assertRaises(RecoveryRequired):
            writer.apply(job['request'])
        self.assertEqual(_inventory(writer.database), before)
        self.assertEqual(self.audio.read_bytes(), audio)

    def _acknowledged_registration(self):
        writer, repo, archive, _ = self._desktop()
        bindings = [{k: v for k, v in b.items() if k != 'registered'} for b in writer.apply(self.request)]
        ticket = writer.acknowledgement(self.request)
        repo.save({'settings': {shared_imports.KEY: [], shared_imports.BINDINGS: bindings}}, native_acks=(ticket,))
        return repo, archive, ticket

    def test_registration_retirement_requires_unambiguous_library_bindings(self):
        repo, archive, ticket = self._acknowledged_registration()
        before = {p: p.read_bytes() for p in archive.iterdir()}
        document = repo.load()
        row, = document['settings'][shared_imports.BINDINGS]
        conflict = dict(row, native_id='3')
        for rows in ([conflict, row], [row, conflict], [row, {}]):
            with self.subTest(rows=rows):
                document['settings'][shared_imports.BINDINGS] = rows
                repo.save(document)
                with self.assertRaisesRegex(ValueError, 'registration binding'):
                    store.retire_native_ack(repo, ticket)
                self.assertEqual({p: p.read_bytes() for p in archive.iterdir()}, before)
                self.assertEqual(pending_acks(repo), (ticket,))
        document['settings'][shared_imports.BINDINGS] = [row, dict(conflict, library_id='456')]
        repo.save(document)
        store.retire_native_ack(repo, ticket)
        self.assertFalse(archive.exists())
        self.assertFalse(pending_acks(repo))

    def test_late_historical_pointer_protects_even_a_sealed_registration(self):
        repo, archive, ticket = self._acknowledged_registration()
        pointer = archive.parent / 'registration-latest.json'
        row = dict(archive=archive.name, operation_sha256=store._sha(archive/'operation.json'))
        pointer.write_text(json.dumps(dict(current=row, retiring=None)))
        before = {p: p.read_bytes() for p in archive.iterdir()}
        with self.assertRaisesRegex(RecoveryRequired, 'historical'):
            store.retire_native_ack(repo, ticket)
        self.assertEqual({p: p.read_bytes() for p in archive.iterdir()}, before)
        self.assertEqual(pending_acks(repo), (ticket,))

    def test_restart_after_removing_receipt_finishes_only_the_sealed_registration(self):
        repo, archive, ticket = self._acknowledged_registration()
        unlink = os.unlink

        def stop_after_receipt(name, **kwargs):
            unlink(name, **kwargs)
            if name == 'result.json':
                raise OSError('interrupted after receipt')

        with mock.patch.object(os, 'unlink', stop_after_receipt), self.assertRaisesRegex(OSError, 'after receipt'):
            store.retire_native_ack(repo, ticket)
        self.assertFalse((archive/'result.json').exists())
        repo = StateRepository(repo.path)
        self.assertEqual(pending_acks(repo), (ticket,))
        store.retire_native_ack(repo, ticket)
        self.assertFalse(archive.exists())
        self.assertFalse(pending_acks(repo))

    def test_unreadable_rollback_receipt_cannot_admit_a_second_write(self):
        writer, _, archive, _ = self._desktop()

        def interrupt(phase):
            if phase == 'sql-applied':
                raise RuntimeError('interrupted')

        with mock.patch.object(store, '_fault', interrupt), self.assertRaisesRegex(RuntimeError, 'interrupted'):
            writer.apply(self.request)
        self.assertEqual(writer.recover(), 'rolled-back')
        before = _inventory(writer.database)
        receipt = archive / 'result.json'
        evidence = receipt.read_bytes()
        failed = False

        def inject_once(original):
            def inspect(path, **kwargs):
                nonlocal failed
                if path == receipt and not failed:
                    failed = True
                    raise OSError(errno.EIO, 'registration receipt unavailable')
                return original(path, **kwargs)
            return inspect

        with (mock.patch.object(os, 'stat', inject_once(os.stat)),
              mock.patch.object(os, 'lstat', inject_once(os.lstat)),
              self.assertRaisesRegex(OSError, 'receipt unavailable')):
            writer.apply(self.request)
        self.assertTrue(failed)
        self.assertEqual(_inventory(writer.database), before)
        self.assertEqual(receipt.read_bytes(), evidence)

    def test_missing_archive_with_retirement_evidence_cannot_look_unstarted(self):
        writer, repo, archive, job = self._desktop()
        self.assertIsNone(writer.acknowledgement(self.request, cancelled=True))
        marker = archive.with_name(archive.name + '.retiring')
        marker.write_bytes(b'interrupted retirement')
        with self.assertRaises(RecoveryRequired):
            writer.acknowledgement(self.request, cancelled=True)
        self.assertEqual(marker.read_bytes(), b'interrupted retirement')
        self.assertFalse(pending_acks(repo))

    def test_registration_rollback_ticket_requires_absent_insertions_in_mixed_import(self):
        other = self.root/'existing.wav'
        wave(other)
        facts = media.capture_media(other, self.root/'scratch')
        self.writer.apply(self.make_request(facts=facts, local='previous', identity='3'))
        writer, repo, archive, job = self._desktop()
        reuse = self.make_request(facts=facts, local='reuse', identity='4')
        self.request['tracks'].extend(reuse['tracks'])
        job['tracks'].append(dict(id='reuse', path=str(other)))
        job['request'] = deepcopy(self.request)
        shared_imports.validate([job])
        repo.save({'settings': {shared_imports.KEY: [job]}})
        rows = writer.apply(self.request)
        self.assertEqual({row['native_id']: row['registered'] for row in rows}, {'2': True, '3': False})
        before = _inventory(writer.database)
        result = archive/'result.json'
        changed = dict(json.loads(result.read_bytes()), outcome='rolled-back')
        result.write_bytes(store._json(changed))
        evidence = {p.name:p.read_bytes() for p in archive.iterdir()}
        for flags in ({'renewed': True}, {'cancelled': True}):
            with self.subTest(flags=flags), self.assertRaisesRegex(RecoveryRequired, 'registration rows'):
                writer.acknowledgement(self.request, **flags)
        self.assertEqual(_inventory(writer.database), before)
        self.assertEqual({p.name:p.read_bytes() for p in archive.iterdir()}, evidence)
        self.assertFalse(pending_acks(repo))

    def test_registration_replacement_request_retires_only_proved_rollback(self):
        writer, repo, archive, job = self._desktop()
        def interrupt(phase):
            if phase == 'sql-applied':
                raise RuntimeError('interrupted')
        with mock.patch.object(store, '_fault', interrupt), self.assertRaisesRegex(RuntimeError, 'interrupted'):
            writer.apply(self.request)
        self.assertEqual(writer.recover(), 'rolled-back')
        successor = writer.prepare_retry(self.request)
        self.assertNotEqual(successor['operation_id'], self.request['operation_id'])
        ticket = writer.acknowledgement(self.request, renewed=True)
        self.assertTrue((archive/'after.db').exists())
        job['request'] = successor
        repo.save({'settings': {shared_imports.KEY: [job]}}, native_acks=(ticket,))
        store.retire_native_ack(repo, ticket)
        self.assertFalse(archive.exists())
        self.assertTrue(writer.apply(successor))

    def test_pre_marker_legacy_payload_ready_replays_exact_registration_without_retirement(self):
        def stop(phase):
            if phase == 'payload-ready':
                raise RuntimeError('legacy preparation interrupted')
        with mock.patch.object(store, '_fault', side_effect=stop), self.assertRaises(RuntimeError):
            self.writer.apply(self.request)
        archive = self.writer.root/('registration-'+self.request['operation_id'])
        record_path = archive/'operation.json'
        record = json.loads(record_path.read_bytes())
        self.assertFalse(record['retain_full_backups'])
        record.pop('archive_format')
        record['retention_predecessor_sha256'] = None
        record_path.write_bytes(store._json(record))
        with self.assertRaises(RecoveryRequired):
            store.RegistrationStore(self.authority, self.writer.root).apply(self.request)
        (archive/'.sealed').unlink()
        backups = {name: store._sha(archive/name) for name in ('before.db', 'after.db')}
        audio = self.audio.read_bytes()
        fresh = store.RegistrationStore(self.authority, self.writer.root)
        self.assertEqual(fresh.apply(self.request), record['bindings'])
        self.assertEqual({name: store._sha(archive/name) for name in backups}, backups)
        self.assertEqual(self.audio.read_bytes(), audio)
        self.assertFalse((archive/'.sealed').exists())

    def test_pre_journal_registration_cancellation_retires_only_after_durable_ack(self):
        writer, repo, archive, job = self._desktop()
        before = _inventory(writer.database)
        audio = self.audio.read_bytes()
        current = writer.root/'current-result.json'
        prior_result = store._json(dict(format=store.FORMAT, source=str(writer.database),
                                        library_id='123', source_file_id=list(writer.file_id),
                                        operation_id=str(uuid4()), outcome='committed',
                                        inactive_sqlite_journal=None))
        current.write_bytes(prior_result)
        def stop(phase):
            if phase == 'payload-ready':
                raise RuntimeError('pre-journal preparation interrupted')
        with mock.patch.object(store, '_fault', side_effect=stop), self.assertRaises(RuntimeError):
            writer.apply(self.request)
        self.assertEqual(writer.committed_bindings(self.request), [])
        ticket = writer.acknowledgement(self.request, cancelled=True)
        self.assertEqual(json.loads((archive/'result.json').read_bytes())['outcome'], 'rolled-back')
        self.assertEqual(current.read_bytes(), prior_result)
        self.assertTrue((archive/'before.db').exists())
        self.assertEqual(_inventory(writer.database), before)
        self.assertFalse(pending_acks(repo))
        writer = store.RegistrationStore(self.authority, writer.root)
        self.assertEqual(writer.acknowledgement(self.request, cancelled=True), ticket)
        repo.save({'settings': {shared_imports.KEY: []}}, native_acks=(ticket,))
        self.assertEqual(pending_acks(repo), (ticket,))
        store.retire_native_ack(repo, ticket)
        self.assertFalse(archive.exists())
        self.assertFalse(pending_acks(repo))
        self.assertEqual(_inventory(writer.database), before)
        self.assertEqual(self.audio.read_bytes(), audio)

    def test_cancelled_registration_retirement_reads_a_verified_snapshot(self):
        from soundbox import rekordbox_write
        writer, repo, archive, job = self._desktop()
        before = _inventory(writer.database)
        original_audio = self.audio.read_bytes()

        def stop(phase):
            if phase == 'payload-ready':
                raise RuntimeError('generated pre-journal interruption')

        with mock.patch.object(store, '_fault', side_effect=stop), self.assertRaises(RuntimeError):
            writer.apply(job['request'])
        ticket = writer.acknowledgement(job['request'], cancelled=True)
        repo.save({'settings': {shared_imports.KEY: []}}, native_acks=(ticket,))
        real_connect = store._connect
        snapshots = []

        def only_snapshot(path, *args, **kwargs):
            # Model a normal library outside the temporary-path admission of
            # _connect while retaining the portable generated fixture.
            if Path(path) == writer.database:
                raise AssertionError('Cleanup attempted direct source connection')
            self.assertTrue(kwargs.get('readonly'))
            snapshots.append(Path(path))
            return real_connect(path, *args, **kwargs)

        with mock.patch.object(store, '_connect', side_effect=only_snapshot), \
                mock.patch.object(rekordbox_write, '_connect', side_effect=only_snapshot):
            store.retire_native_ack(StateRepository(repo.path), ticket)
        self.assertTrue(snapshots)
        self.assertTrue(all(path != writer.database for path in snapshots))
        self.assertFalse(archive.exists())
        self.assertFalse(pending_acks(StateRepository(repo.path)))
        self.assertEqual(_inventory(writer.database), before)
        self.assertEqual(self.audio.read_bytes(), original_audio)

    def test_unstarted_registration_renewal_retains_pair_until_queue_replacement(self):
        writer, repo, archive, job = self._desktop()
        def stop(phase):
            if phase == 'payload-ready':
                raise RuntimeError('pre-journal preparation interrupted')
        with mock.patch.object(store, '_fault', side_effect=stop), self.assertRaises(RuntimeError):
            writer.apply(self.request)
        successor = writer.prepare_retry(self.request)
        ticket = writer.acknowledgement(self.request, renewed=True)
        self.assertTrue((archive/'after.db').exists())
        job['request'] = successor
        repo.save({'settings': {shared_imports.KEY: [job]}}, native_acks=(ticket,))
        self.assertEqual(pending_acks(repo), (ticket,))
        store.retire_native_ack(repo, ticket)
        self.assertFalse(archive.exists())
        self.assertTrue(writer.apply(successor))

    def test_unstarted_registration_receipt_and_seal_restart_boundaries(self):
        writer, repo, archive, _ = self._desktop()
        def stop(phase):
            if phase in ('payload-ready', 'receipt-ready'):
                raise RuntimeError(phase)
        with mock.patch.object(store, '_fault', side_effect=stop), self.assertRaisesRegex(RuntimeError, 'payload-ready'):
            writer.apply(self.request)
        with mock.patch.object(store, '_fault', side_effect=stop), self.assertRaisesRegex(RuntimeError, 'receipt-ready'):
            writer.acknowledgement(self.request, cancelled=True)
        first = (archive/'result.json').read_bytes()
        self.assertFalse(pending_acks(repo))
        writer = store.RegistrationStore(self.authority, writer.root)
        ticket = writer.acknowledgement(self.request, cancelled=True)
        self.assertEqual((archive/'result.json').read_bytes(), first)
        writer = store.RegistrationStore(self.authority, writer.root)
        self.assertEqual(writer.acknowledgement(self.request, cancelled=True), ticket)
        repo.save({'settings': {shared_imports.KEY: []}}, native_acks=(ticket,))
        store.retire_native_ack(repo, ticket)
        self.assertFalse(archive.exists())
        self.assertFalse(pending_acks(repo))

    def test_unstarted_cancellation_process_exits_at_result_and_seal(self):
        writer, repo, archive, _ = self._desktop()
        def stop(phase):
            if phase == 'payload-ready':
                raise RuntimeError('pre-journal preparation interrupted')
        with mock.patch.object(store, '_fault', side_effect=stop), self.assertRaises(RuntimeError):
            writer.apply(self.request)
        authority = self.root/'registration-authority-child.json'
        request = self.root/'registration-request-child.json'
        authority.write_bytes(store._json(asdict(self.authority)))
        request.write_bytes(store._json(self.request))
        child = '''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_registration_store as s,rekordbox_cue_store as c
c._closed=lambda:None;c._installed_version=lambda:'6.8.7.0303'
a=json.loads(Path(sys.argv[1]).read_bytes());a['file_types']=tuple(a['file_types'])
w=s.RegistrationStore(s.RegistrationAuthority(**a),Path(sys.argv[2]))
if sys.argv[4]=='result':
 s._fault=lambda phase:os._exit(73) if phase=='receipt-ready' else None
else:
 original=s.native_retirement.seal_archive
 def after_seal(*args,**kwargs):
  original(*args,**kwargs);os._exit(74)
 s.native_retirement.seal_archive=after_seal
w.acknowledgement(json.loads(Path(sys.argv[3]).read_bytes()),cancelled=True)
'''
        for phase, exit_code in (('result', 73), ('seal', 74)):
            run = subprocess.run([sys.executable, '-B', '-P', '-c', child, str(authority),
                                  str(writer.root), str(request), phase], check=False,
                                 env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])))
            self.assertEqual(run.returncode, exit_code)
            self.assertFalse(pending_acks(repo))
        writer = store.RegistrationStore(self.authority, writer.root)
        ticket = writer.acknowledgement(self.request, cancelled=True)
        repo.save({'settings': {shared_imports.KEY: []}}, native_acks=(ticket,))
        store.retire_native_ack(repo, ticket)
        self.assertFalse(archive.exists())
        self.assertFalse(pending_acks(repo))

    def test_sealed_registration_with_missing_result_cannot_invent_new_rollback(self):
        writer, repo, archive, _ = self._desktop()
        def stop(phase):
            if phase == 'payload-ready':
                raise RuntimeError('pre-journal preparation interrupted')
        with mock.patch.object(store, '_fault', side_effect=stop), self.assertRaises(RuntimeError):
            writer.apply(self.request)
        ticket = writer.acknowledgement(self.request, cancelled=True)
        self.assertEqual(ticket.operation_id, self.request["operation_id"])
        evidence = (archive/'.sealed').read_bytes()
        (archive/'result.json').unlink()
        with self.assertRaises(RecoveryRequired):
            writer.acknowledgement(self.request, cancelled=True)
        self.assertEqual((archive/'.sealed').read_bytes(), evidence)
        self.assertFalse((archive/'result.json').exists())
        self.assertFalse(pending_acks(repo))

    def test_cancelled_registration_does_not_retire_if_planned_row_appears_later(self):
        writer, repo, archive, _ = self._desktop()
        def stop(phase):
            if phase == 'payload-ready':
                raise RuntimeError('pre-journal preparation interrupted')
        with mock.patch.object(store, '_fault', side_effect=stop), self.assertRaises(RuntimeError):
            writer.apply(self.request)
        ticket = writer.acknowledgement(self.request, cancelled=True)
        repo.save({'settings': {shared_imports.KEY: []}}, native_acks=(ticket,))
        record = json.loads((archive/'operation.json').read_bytes())
        conn = _connect(writer.database)
        try:
            conn.execute('BEGIN IMMEDIATE')
            writer._apply_sql(conn, record['changes'])
            conn.commit()
        finally:
            conn.close()
        changed = _inventory(writer.database)
        with self.assertRaisesRegex(RecoveryRequired, 'rollback rows changed'):
            store.retire_native_ack(repo, ticket)
        self.assertEqual(_inventory(writer.database), changed)
        self.assertTrue((archive/'before.db').exists())
        self.assertEqual(pending_acks(repo), (ticket,))

    def test_unstarted_registration_with_published_sql_cannot_claim_cancellation(self):
        writer, repo, archive, _ = self._desktop()
        def stop(phase):
            if phase == 'payload-ready':
                raise RuntimeError('pre-journal preparation interrupted')
        with mock.patch.object(store, '_fault', side_effect=stop), self.assertRaises(RuntimeError):
            writer.apply(self.request)
        record = json.loads((archive/'operation.json').read_bytes())
        conn = _connect(writer.database)
        try:
            conn.execute('BEGIN IMMEDIATE')
            writer._apply_sql(conn, record['changes'])
            conn.commit()
        finally:
            conn.close()
        changed = _inventory(writer.database)
        with self.assertRaisesRegex(RecoveryRequired, 'Unreceipted registration rows'):
            writer.acknowledgement(self.request, cancelled=True)
        self.assertEqual(_inventory(writer.database), changed)
        self.assertFalse((archive/'result.json').exists())
        self.assertTrue((archive/'before.db').exists())
        self.assertFalse(pending_acks(repo))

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

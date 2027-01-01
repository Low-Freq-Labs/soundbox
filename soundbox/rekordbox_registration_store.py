"""Accepted bare registrations with encrypted evidence and shared source ownership.

This domain inserts new content rows and advances only the local native counter.
Exact-path reuse never edits an existing song. Registration SQL preserves audio,
cues, analysis, playlists and XML. The desktop reconciles earlier WAV
conversion receipts before registration. A library/version authority is
required; Cue transport supplies guards/locking, never registration permission.
"""
from dataclasses import dataclass,asdict,replace
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import secrets
from datetime import datetime, timezone
from uuid import uuid4

from . import native_registration_plan as planner, native_retirement
from .native_media import MediaIdentity, capture_media,epoch as media_epoch
from .native_paths import AliasProof, capture_aliases
from .rekordbox_cue_store import CueWriteAuthority,PilotCueStore
from .rekordbox_tags import NATIVE_VERSION,_schema
from .rekordbox_write import (ConflictError,RecoveryRequired,WriteProofError,_connect,_digest,_identity,
    _evidence_present,_inactive_journal_proof,_integrity,_json,_quote,_regular,encrypted_backup)
from .rekordbox_playlist_store import _sha
from .state_io import atomic_bytes,copy_state,sync_dir
from .native_transaction import hash_evidence

FORMAT='soundbox-native-registration-v1'
AUTHORITY_FORMAT='soundbox-registration-authority-v1'
ARCHIVE_FORMAT = 'soundbox-registration-archive-v1'
PAYLOADS=('before.db','after.db','before.xml','after.xml')


@dataclass(frozen=True)
class RegistrationAuthority:
    database: str
    library_id: str
    schema_sha256: str
    accepted_reference_sha256: str
    accepted: bool
    application_version: str = NATIVE_VERSION
    file_types: tuple[int,...] = (1,4,5,6,11,12)
    retain_full_backups: bool = False

    def __post_init__(self):
        if self.accepted is not True:raise WriteProofError('Registration requires separate native acceptance')
        CueWriteAuthority(self.database,self.library_id,self.schema_sha256,'registration-authority',self.application_version)
        if (not isinstance(self.accepted_reference_sha256,str) or len(self.accepted_reference_sha256)!=64
                or any(c not in '0123456789abcdef' for c in self.accepted_reference_sha256)
                or not isinstance(self.file_types,tuple) or not self.file_types
                or any(type(v) is not int or v not in (1,4,5,6,11,12) for v in self.file_types)
                or tuple(sorted(set(self.file_types)))!=self.file_types or type(self.retain_full_backups) is not bool):
            raise WriteProofError('Unknown registration authority profile')


def load_authority(path,source,library_id):
    try:
        from .native_permission_repository import read_authority_payload
        data=json.loads(read_authority_payload(path,source,library_id,'registration'))
        if data.pop('format',None)!=AUTHORITY_FORMAT:return None
        data['file_types']=tuple(data.get('file_types',()))
        authority=RegistrationAuthority(**data)
        if authority.database!=str(source) or authority.library_id!=library_id:return None
        # Full-pair retention belongs to explicitly constructed acceptance
        # stores. Desktop imports retire temporary pairs only after acknowledgement.
        return replace(authority,retain_full_backups=False) if authority.retain_full_backups else authority
    except (OSError,TypeError,ValueError,KeyError,WriteProofError):return None


def _authorizer(action,table,column,database,trigger):
    if action in (sqlite3.SQLITE_INSERT,sqlite3.SQLITE_UPDATE,sqlite3.SQLITE_DELETE):
        if trigger or database!='main':return sqlite3.SQLITE_DENY
        if action==sqlite3.SQLITE_INSERT and table=='djmdContent':return sqlite3.SQLITE_OK
        if action==sqlite3.SQLITE_UPDATE and table=='agentRegistry' and column=='int_1':return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    if action in (sqlite3.SQLITE_READ,sqlite3.SQLITE_SELECT,sqlite3.SQLITE_TRANSACTION,sqlite3.SQLITE_FUNCTION,
                  sqlite3.SQLITE_SAVEPOINT,sqlite3.SQLITE_RECURSIVE):return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _affected(changes):
    first: dict[tuple[str,str],dict|None]={}
    final: dict[tuple[str,str],dict|None]={}
    for c in changes:
        key=(c['table'],c['id']);first.setdefault(key,c['before']);final[key]=c['after']
    return first,final


def _matches(conn,rows):
    return all(planner.encoded_row(conn,table,key)==row for (table,key),row in rows.items())


class _Lease(PilotCueStore):
    def __init__(self,store):
        self.store=store;a=store.authority
        super().__init__(CueWriteAuthority(a.database,a.library_id,a.schema_sha256,'registration',a.application_version),store.root)

    def _record(self):return self.store._record()

    def _guard(self):
        super()._guard();s=self.store.database.stat()
        if (s.st_dev,s.st_ino)!=self.store.file_id:raise ConflictError('Registration database was replaced')
        self.store._guard_xml()


class RegistrationStore:
    def __init__(self,authority:RegistrationAuthority,recovery_root):
        if not isinstance(authority,RegistrationAuthority):raise WriteProofError('Separate registration authority required')
        self.authority=authority;self.database=Path(authority.database);self.root=Path(recovery_root).absolute()
        if (self.root!=self.root.resolve() or self.root.is_relative_to(self.database.parent)
                or self.database.is_relative_to(self.root)):
            raise WriteProofError('Registration recovery redirects or overlaps the source')
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.xml=self.database.with_name('masterPlaylists6.xml');self.journal=self.root/'transaction.json'
        s=self.database.stat();self.file_id=(s.st_dev,s.st_ino);self.lease=_Lease(self)
        self._verified_recovery_record_key: tuple[str,RegistrationAuthority]|None=None

    def _guard_xml(self):
        _regular(self.xml)
        if self.xml!=self.xml.resolve() or self.xml.stat().st_uid!=os.getuid():raise WriteProofError('Registration XML redirects')

    def _scope(self,request):
        planner.validate_request(request);a=self.authority
        if (request['source']!=a.database or request['library_id']!=a.library_id or request['schema_sha256']!=a.schema_sha256
                or any(MediaIdentity.from_dict(c['audio']).file_type not in a.file_types for c in request['tracks'])):
            raise WriteProofError('Registration request exceeds its accepted library/format scope')

    def _plan(self,conn,request):
        self._scope(request)
        if _identity(conn)!=(self.authority.library_id,'6000') or _schema(conn)!=self.authority.schema_sha256:
            raise ConflictError('Registration library/schema changed')
        return planner.build_plan(conn,request)

    def _apply_sql(self,conn,changes):
        conn.set_authorizer(_authorizer)
        try:
            for c in changes:
                if c['table']=='djmdContent' and c['before'] is None:
                    row=c['after']
                    if (row['ID']!=c['id'] or conn.execute('SELECT COUNT(*) FROM djmdContent WHERE ID=? OR UUID=? OR FolderPath=?',
                        (row['ID'],row['UUID'],row['FolderPath'])).fetchone()!=(0,)):
                        raise ConflictError('Native registration identity/path is occupied')
                    columns=list(row)
                    conn.execute('INSERT INTO djmdContent ('+','.join(_quote(k) for k in columns)+') VALUES ('+
                                 ','.join('?' for _ in columns)+')',[row[k] for k in columns])
                elif c['table']=='agentRegistry' and c['id']=='localUpdateCount':
                    if (planner.encoded_row(conn,'agentRegistry','localUpdateCount')!=c['before']
                            or {k:v for k,v in c['before'].items() if k!='int_1'}!={k:v for k,v in c['after'].items() if k!='int_1'}
                            or c['after']['int_1']!=c['before']['int_1']+1):
                        raise ConflictError('Native registration counter changed')
                    if conn.execute("UPDATE agentRegistry SET int_1=? WHERE registry_id='localUpdateCount' AND int_1=?",
                                    (c['after']['int_1'],c['before']['int_1'])).rowcount!=1:
                        raise ConflictError('Native registration counter changed during publication')
                else:raise WriteProofError('Registration cannot update or delete existing musical data')
        finally:conn.set_authorizer(None)

    def _validate_record(self,record):
        a=self.authority;s=self.database.stat()
        if (record['format']!=FORMAT or record['source']!=str(self.database) or record['library_id']!=a.library_id
                or record['schema_sha256']!=a.schema_sha256 or record['application_version']!=a.application_version
                or record['source_file_id']!=[s.st_dev,s.st_ino] or set(record['payload_sha256'])!=set(PAYLOADS)):
            raise RecoveryRequired('Unknown registration recovery identity')
        self._scope(record['request']);archive=self.root/record['archive']
        if (archive.parent!=self.root or archive!=archive.resolve() or archive.name!='registration-'+record['request']['operation_id']
                or archive.stat().st_mode&0o077):raise RecoveryRequired('Registration archive redirects')
        digests=hash_evidence((archive/name for name in PAYLOADS),_sha)
        if digests!=[record['payload_sha256'][name] for name in PAYLOADS]:
            raise RecoveryRequired('Registration backup changed')
        if record['payload_sha256']['before.xml']!=record['payload_sha256']['after.xml']:
            raise RecoveryRequired('Registration cannot change XML')
        _regular(archive/'operation.json')
        if json.loads((archive/'operation.json').read_bytes())!=record:raise RecoveryRequired('Registration archive identity differs')
        semantic_key=(_digest(record),a)
        if semantic_key==self._verified_recovery_record_key:return record
        with tempfile.TemporaryDirectory(prefix='soundbox-registration-recovery-') as tmp:
            root=Path(tmp).resolve();shutil.copyfile(archive/'before.db',root/'before.db')
            shutil.copyfile(archive/'after.db',root/'after.db')
            before=_connect(root/'before.db',readonly=True);after=_connect(root/'after.db',readonly=True)
            try:
                plan=self._plan(before,record['request'])
                if plan!={k:record[k] for k in ('changes','bindings','guards')}:
                    raise RecoveryRequired('Registration recovery differs from its durable intention')
                _integrity(before);_integrity(after);first,final=_affected(plan['changes'])
                if not _matches(before,first) or not _matches(after,final):raise RecoveryRequired('Registration paired targets differ')
            finally:before.close();after.close()
        # Reuse only this completed immutable-pair reconstruction. Every call
        # above still verifies current source/authority, request scope, archive
        # identity and payload digests under the native lease's evidence rules.
        self._verified_recovery_record_key=semantic_key
        return record

    def _record(self):
        try:
            _regular(self.journal);return self._validate_record(json.loads(self.journal.read_bytes()))
        except (OSError,ValueError,KeyError,TypeError) as exc:
            raise RecoveryRequired('Registration recovery is incomplete; evidence preserved') from exc

    def _recover_locked(self):
        try:
            self.journal.lstat()
        except FileNotFoundError:
            return None
        record=self._record();self._guard_xml();xml_sha=_sha(self.xml)
        if xml_sha!=record['payload_sha256']['before.xml']:raise RecoveryRequired('Registration XML changed after interruption')
        conn=self.lease._connect()
        try:
            conn.execute('BEGIN IMMEDIATE');first,final=_affected(record['changes']);self.lease._guard()
            if _sha(self.xml)!=xml_sha:raise RecoveryRequired('XML changed during registration recovery')
            if _matches(conn,final):outcome='committed'
            elif _matches(conn,first):outcome='rolled-back'
            else:raise RecoveryRequired('Registration is outside its exact affected recovery pair')
            conn.rollback()
        finally:conn.close()
        self.lease._guard()
        self._publish_result(record, outcome)
        self.journal.unlink();sync_dir(self.root);_fault('journal-retired')
        return outcome

    def _publish_result(self, record, outcome, *, publish_current=True):
        receipt={**record,'outcome':outcome,'inactive_sqlite_journal':_inactive_journal_proof(self.database)}
        archive=self.root/record['archive'];atomic_bytes(archive/'result.json',_json(receipt))
        if publish_current:
            current = {key: receipt[key] for key in ('format', 'source', 'library_id', 'source_file_id',
                                                     'outcome', 'inactive_sqlite_journal')}
            current['operation_id'] = record['request']['operation_id']
            atomic_bytes(self.root/'current-result.json', _json(current))
        _fault('receipt-ready')
        return receipt

    def recover(self):
        with self.lease._lock():return self._recover_locked()

    def _bindings_current(self,bindings):
        # A later native metadata edit is normal. Replay checks identity/path,
        # never rolls a completed song back to its original bare fields.
        with encrypted_backup(self.database) as snapshot:
            conn=_connect(snapshot,readonly=True)
            try:
                if (_identity(conn)!=(self.authority.library_id,'6000')
                        or _schema(conn)!=self.authority.schema_sha256):
                    raise ConflictError('Completed registration library/schema changed')
                for b in bindings:
                    row=planner.encoded_row(conn,'djmdContent',b['native_id'])
                    if not row or row['UUID']!=b['native_uuid'] or row['FolderPath']!=b.get('native_path',b['canonical']) or row['rb_local_deleted']!=0:
                        raise ConflictError('A completed registration was removed or rebound; do not recreate it automatically')
                    if b.get('native_path') and Path(b['native_path']).resolve(strict=True)!=Path(b['canonical']):
                        raise ConflictError('A completed native media alias changed; preserve both identities')
            finally:conn.close()
        return bindings

    def _media_current(self,request):
        for claim in request['tracks']:
            MediaIdentity.from_dict(claim['audio']).revalidate()
            for value in claim.get('aliases',[]):AliasProof.from_dict(value).revalidate()

    def media_metadata_drift_only(self,request):
        """Eligibility for a new exact capture, never permission to use old facts."""
        self._scope(request);changed=False
        for claim in request['tracks']:
            audio=MediaIdentity.from_dict(claim['audio']);path=Path(audio.path)
            if path!=path.resolve(strict=True) or path.is_symlink():return False
            current=media_epoch(path.stat())
            if current[:4]!=audio.epoch[:4]:return False
            changed=changed or current!=audio.epoch
        return changed

    def prepare(self, tracks, *, operation_id=None):
        """Capture an intention without source mutation; persist it before apply."""
        from .rekordbox_write import _rows
        with self.lease._lock():
            self._recover_locked();self.lease._guard()
            with encrypted_backup(self.database) as snapshot:
                conn=_connect(snapshot,readonly=True)
                try:
                    rows=_rows(conn,'djmdContent');occupied={r['ID'] for r in rows};claims=[]
                    with tempfile.TemporaryDirectory(prefix='soundbox-import-capture-') as scratch:
                        for track in tracks:
                            audio=capture_media(Path(track['path']),scratch,expected_sha256=track.get('sha256'))
                            native_id=str(secrets.randbelow(2**32-1)+1)
                            while native_id in occupied:native_id=str(secrets.randbelow(2**32-1)+1)
                            occupied.add(native_id);now=datetime.now(timezone.utc)
                            claims.append(planner.make_claim(track['id'],audio,native_id=native_id,native_uuid=str(uuid4()),
                                timestamp=now.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]+' +00:00',day=now.strftime('%Y-%m-%d'),
                                aliases=capture_aliases(rows,audio)))
                    request=dict(format=planner.REQUEST_FORMAT,operation_id=operation_id or str(uuid4()),
                        source=str(self.database),library_id=self.authority.library_id,
                        schema_sha256=self.authority.schema_sha256,tracks=claims)
                    self._plan(conn,request)
                finally:conn.close()
            self.lease._guard()
            try:self._media_current(request)
            except ConflictError:
                if not self.media_metadata_drift_only(request):raise
                # One refresh only, pinned to the exact captured audio. SeaDrive
                # can finish a metadata update just after a successful stream.
                with tempfile.TemporaryDirectory(prefix='soundbox-import-refresh-') as scratch:
                    for claim in claims:
                        before=claim['audio']
                        audio=asdict(capture_media(Path(before['path']),scratch,expected_sha256=before['sha256']))
                        audio['epoch']=list(audio['epoch'])
                        if {k:v for k,v in audio.items() if k!='epoch'}!={k:v for k,v in before.items() if k!='epoch'}:
                            raise ConflictError('Captured media facts changed during metadata refresh')
                        claim['audio']=audio
                        for alias in claim.get('aliases',[]):
                            alias['epoch']=audio['epoch']
                            AliasProof.from_dict(alias).revalidate()
                self.lease._guard();self._media_current(request)
            return request

    def prepare_retry(self, request, *, preserve_audio=False):
        """Keep committed receipts; renew only a proven uncommitted intention."""
        self._scope(request)
        with self.lease._lock():
            self._recover_locked();self.lease._guard()
            archive=self.root/('registration-'+request['operation_id'])
            if _evidence_present(archive):
                _regular(archive/'operation.json');record=json.loads((archive/'operation.json').read_bytes())
                if _digest(record['request'])!=_digest(request):raise RecoveryRequired('Registration retry identity changed')
                result=archive/'result.json'
                if _evidence_present(result):
                    _regular(result);receipt=json.loads(result.read_bytes())
                    if {k:receipt.get(k) for k in record}!=record:raise RecoveryRequired('Registration retry receipt differs')
                    if receipt.get('outcome')=='committed':
                        self._bindings_current(record['bindings']);return request
                    if receipt.get('outcome')!='rolled-back':raise RecoveryRequired('Unknown registration retry outcome')
                else:self._validate_record(record)
        return self.prepare([dict(id=c['local_id'],path=c['audio']['path'],
            **({'sha256':c['audio']['sha256']} if preserve_audio else {})) for c in request['tracks']])

    def committed_bindings(self, request):
        """Reconcile cancellation without publishing a new registration."""
        self._scope(request)
        with self.lease._lock():
            self._recover_locked();self.lease._guard()
            archive=self.root/('registration-'+request['operation_id'])
            if not _evidence_present(archive):return []
            _regular(archive/'operation.json');record=json.loads((archive/'operation.json').read_bytes())
            if _digest(record['request'])!=_digest(request):raise RecoveryRequired('Registration cancellation identity changed')
            result=archive/'result.json'
            if _evidence_present(result):
                _regular(result);receipt=json.loads(result.read_bytes())
                if {k:receipt.get(k) for k in record}!=record:raise RecoveryRequired('Registration cancellation receipt differs')
                if receipt.get('outcome')=='committed':
                    return self._bindings_current(record['bindings'])
                if receipt.get('outcome')=='rolled-back':return []
                raise RecoveryRequired('Unknown registration cancellation outcome')
            self._require_unpublished(record)
            return []

    def _require_unpublished(self, record):
        """A payload-ready archive alone cannot prove that no SQL was published."""
        self._validate_record(record)
        self.lease._guard()
        self._guard_xml()
        if _sha(self.xml) != record['payload_sha256']['before.xml']:
            raise RecoveryRequired('Registration XML changed before cancellation')
        first, _ = _affected(record['changes'])
        inserted = {key: row for key, row in first.items() if key[0] == 'djmdContent'}
        if not inserted:
            raise RecoveryRequired('Registration has no planned insertion to cancel')
        with encrypted_backup(self.database) as snapshot:
            conn=_connect(snapshot,readonly=True)
            try:
                conn.execute('PRAGMA query_only=ON')
                conn.execute('BEGIN')
                if (_identity(conn)!=(self.authority.library_id,'6000')
                        or _schema(conn)!=self.authority.schema_sha256
                        or not _matches(conn, inserted)):
                    raise RecoveryRequired('Unreceipted registration rows block cancellation')
            finally:conn.close()
        self.lease._guard()

    def apply(self,request):
        request=json.loads(_json(request));self._scope(request)
        with self.lease._lock():
            self._recover_locked();self._guard_xml()
            self._require_pending(request)
            archive=self.root/('registration-'+request['operation_id'])
            record=None
            if _evidence_present(archive):
                _regular(archive/'operation.json');record=json.loads((archive/'operation.json').read_bytes())
                if _digest(record['request'])!=_digest(request):raise RecoveryRequired('Registration operation identity was reused')
                result=archive/'result.json'
                if _evidence_present(result):
                    _regular(result);receipt=json.loads(result.read_bytes())
                    if {k:receipt.get(k) for k in record}!=record:raise RecoveryRequired('Registration receipt identity differs')
                    if receipt.get('outcome')!='committed':raise ConflictError('Refresh captured media and renew the rolled-back registration intent')
                    return self._bindings_current(record['bindings'])
                # A crash after staging but before journal publication can only
                # resume after complete evidence validation and exact live BEFORE.
                self._validate_record(record)
            self._media_current(request)
            if record is None:
                xml_bytes=self.xml.read_bytes()
                with encrypted_backup(self.database) as snapshot:
                    conn=_connect(snapshot,readonly=True)
                    try:plan=self._plan(conn,request)
                    finally:conn.close()
                    if not plan['changes']:return self._bindings_current(plan['bindings'])
                    if self.authority.retain_full_backups:
                        archive.mkdir(mode=0o700)
                    else:
                        native_retirement.create_archive(archive, request['operation_id'])
                    copy_state(snapshot,archive/'before.db')
                    atomic_bytes(archive/'before.xml',xml_bytes);atomic_bytes(archive/'after.xml',xml_bytes)
                    with tempfile.TemporaryDirectory(prefix='soundbox-registration-stage-') as tmp:
                        after=Path(tmp).resolve()/'after.db';shutil.copyfile(snapshot,after);conn=_connect(after)
                        try:
                            conn.execute('BEGIN IMMEDIATE');self._apply_sql(conn,plan['changes']);conn.commit();_integrity(conn)
                            if not _matches(conn,_affected(plan['changes'])[1]):raise WriteProofError('Staged registration readback differs')
                        finally:conn.close()
                        copy_state(after,archive/'after.db')
                a=self.authority;s=self.database.stat()
                record=dict(format=FORMAT,source=str(self.database),source_file_id=[s.st_dev,s.st_ino],library_id=a.library_id,
                    schema_sha256=a.schema_sha256,application_version=a.application_version,archive=archive.name,request=request,
                    **plan,retain_full_backups=a.retain_full_backups,
                    payload_sha256=dict(zip(PAYLOADS,hash_evidence((archive/n for n in PAYLOADS),_sha),strict=True)))
                if not a.retain_full_backups:
                    record['archive_format'] = ARCHIVE_FORMAT
                atomic_bytes(archive/'operation.json',_json(record));sync_dir(archive);sync_dir(self.root);_fault('payload-ready')
            if type(record.get('retain_full_backups')) is not bool:
                raise RecoveryRequired('Unknown registration backup policy')
            if record['retain_full_backups'] is False:
                if 'archive_format' in record:
                    if record['archive_format'] != ARCHIVE_FORMAT:
                        raise RecoveryRequired('Unknown registration archive format')
                    native_retirement.require_unsealed(archive, request['operation_id'])
                elif ('retention_predecessor_sha256' not in record
                        or _evidence_present(archive/'.sealed')):
                    raise RecoveryRequired('Unresolved historical registration requires reconciliation')
                else:
                    native_retirement.require_not_retiring(archive)
            conn=self.lease._connect()
            try:
                conn.execute('BEGIN IMMEDIATE');self.lease._guard();first,final=_affected(record['changes'])
                if not _matches(conn,first) or _sha(self.xml)!=record['payload_sha256']['before.xml']:
                    raise ConflictError('Native registration base changed before save')
                if any(planner.encoded_row(conn,'djmdContent',g['id'])!=g['row'] for g in record['guards']):
                    raise ConflictError('An existing native path changed before reuse')
                self._media_current(request)
                self._require_pending(request)
                atomic_bytes(self.journal,_json(record));_fault('journal-ready')
                self._apply_sql(conn,record['changes'])
                if not _matches(conn,final):raise WriteProofError('Registration live readback differs')
                _fault('sql-applied');self.lease._guard()
                self._media_current(request)
                if _sha(self.xml)!=record['payload_sha256']['before.xml']:raise ConflictError('XML changed before registration commit')
                conn.commit();_fault('sql-committed')
            except BaseException:conn.rollback();raise
            finally:conn.close()
            if self._recover_locked()!='committed':raise RecoveryRequired('Registration completion did not verify')
            return record['bindings']

    def _retention(self):
        path=self.root/'registration-latest.json'
        if not _evidence_present(path):return None
        _regular(path);r=json.loads(path.read_bytes());a=self.authority
        if (set(r)!={'format','source','library_id','schema_sha256','application_version','current','retiring'}
                or r.get('format')!='soundbox-registration-retention-v1' or r.get('source')!=str(self.database)
                or r.get('library_id')!=a.library_id or r.get('schema_sha256')!=a.schema_sha256
                or r.get('application_version')!=a.application_version):raise RecoveryRequired('Unknown registration retention identity')
        return r

    def _receipt(self,entry):
        archive=self.root/entry['archive']
        if archive.parent!=self.root or archive!=archive.resolve() or not archive.name.startswith('registration-'):
            raise RecoveryRequired('Registration retention redirects')
        if _sha(archive/'operation.json')!=entry['operation_sha256']:raise RecoveryRequired('Registration retained operation changed')
        record=json.loads((archive/'operation.json').read_bytes());_regular(archive/'result.json')
        result=json.loads((archive/'result.json').read_bytes());a=self.authority
        if (record.get('format')!=FORMAT or record.get('source')!=str(self.database) or record.get('library_id')!=a.library_id
                or record.get('schema_sha256')!=a.schema_sha256 or record.get('application_version')!=a.application_version
                or archive.name!='registration-'+record['request']['operation_id']
                or {k:result.get(k) for k in record}!=record or result.get('outcome')!='committed'):
            raise RecoveryRequired('Registration retention lacks a committed receipt')
        return archive,record

    def _require_pending(self, request):
        # Old pointers are evidence, never a source of disposal authority.
        pointer = self._retention()
        if pointer:
            self._receipt(pointer['current'])
            if pointer['retiring'] == pointer['current']:
                raise RecoveryRequired('Latest registration backup cannot retire itself')
            if pointer['retiring'] is not None:
                self._receipt(pointer['retiring'])
        if self.root.parent.name != 'tag-writes' or self.root.parent.parent.name != 'rekordbox_recovery':
            return
        from .native_ack import pending_document
        from .shared_imports import KEY, validate
        jobs = pending_document(self.root.parents[2])['settings'].get(KEY, [])
        validate(jobs)
        if not jobs or _json(jobs[0]['request']) != _json(request):
            raise RecoveryRequired('Registration needs the exact durable import queue head')

    def acknowledgement(self, request, *, renewed=False, cancelled=False):
        """Prepare the ticket alongside durable bindings or an explicit replacement intention."""
        from .native_ack import NativeAck
        self._scope(request)
        operation = request['operation_id']
        archive = self.root / ('registration-' + operation)
        with self.lease._lock():
            if _evidence_present(self.journal):
                raise RecoveryRequired('Resolve native recovery before acknowledging an import')
            native_retirement.require_not_retiring(archive)
            if not _evidence_present(archive):
                return None  # Exact path reuse can finish without a registration write.
            self._require_pending(request)
            _regular(archive / 'operation.json')
            record = json.loads((archive / 'operation.json').read_bytes())
            if (_json(record.get('request')) != _json(request) or record['archive'] != archive.name
                    or record['source_file_id'] != list(self.file_id)
                    or record['format'] != FORMAT or record['source'] != str(self.database)
                    or record['library_id'] != self.authority.library_id
                    or record['schema_sha256'] != self.authority.schema_sha256
                    or record['application_version'] != self.authority.application_version
                    or set(record['payload_sha256']) != set(PAYLOADS)):
                raise RecoveryRequired('Registration operation differs from its acknowledgement')
            if record.get('retain_full_backups') is not False:
                return None
            if 'archive_format' not in record:
                native_retirement.require_not_retiring(archive)
                if 'retention_predecessor_sha256' not in record or _evidence_present(archive/'.sealed'):
                    raise RecoveryRequired('Unknown registration archive format')
                return None  # Historical pair is not enrolled for retirement.
            if record['archive_format'] != ARCHIVE_FORMAT:
                raise RecoveryRequired('Unknown registration archive format')
            result = archive / 'result.json'
            try:
                _regular(result)
            except FileNotFoundError:
                if renewed or cancelled:
                    native_retirement.require_unsealed(archive, operation)
                    self._require_unpublished(record)
                    self._require_pending(request)
                    self._publish_result(record, 'rolled-back', publish_current=False)
                    _regular(result)
                else:
                    raise
            receipt = json.loads(result.read_bytes())
            rolled_back = renewed or (cancelled and receipt.get('outcome') == 'rolled-back')
            outcome = 'rolled-back' if rolled_back else 'committed'
            if receipt.get('outcome') != outcome or any(receipt.get(k) != v for k, v in record.items()):
                raise RecoveryRequired('Registration receipt differs from the expected outcome')
            if rolled_back:
                # Only new rows must be absent. Reused songs remain and another
                # writer turn may already have advanced the shared counter.
                self._validate_record(record)
                first, _ = _affected(record['changes'])
                inserted = {key: row for key, row in first.items() if key[0] == 'djmdContent'}
                conn = self.lease._connect()
                try:
                    conn.execute('PRAGMA query_only=ON')
                    conn.execute('BEGIN')
                    if not inserted or not _matches(conn, inserted):
                        raise RecoveryRequired('Current registration rows contradict the rollback')
                finally:
                    conn.close()
                self.lease._guard()
            digest = _digest(receipt)
            seal = native_retirement.seal_archive(archive, operation, {
                **record['payload_sha256'], 'operation.json': _digest(record), 'result.json': digest})
            if seal is None:
                raise RecoveryRequired('Registration lacks its archive ownership proof')
            return NativeAck('registration', str(self.database), self.authority.library_id, operation,
                             digest, archive_seal=seal, source_file_id=self.file_id)


def retire_native_ack(repository, ack):
    from .native_ack import checked_root, registration_bindings, retire_ack
    from .rekordbox_analysis_store import shared_root
    if ack.domain != 'registration' or not ack.archive_seal:
        raise RecoveryRequired('Invalid registration acknowledgement')
    planner._uuid(ack.operation_id)
    root = shared_root(checked_root(repository), ack.source, ack.library_id)
    archive = root / ('registration-' + ack.operation_id)
    with native_retirement.retirement_lease(root, ack) as owner:
        pointer = root / 'registration-latest.json'
        if _evidence_present(pointer):
            _regular(pointer)
            prior = json.loads(pointer.read_bytes())
            if any(row is not None and row['archive'] == archive.name
                   for row in (prior['current'], prior['retiring'])):
                raise RecoveryRequired('Registration archive is historical evidence')
        prepared = native_retirement.prepare_retirement(archive, ack.operation_id,
            ack.archive_seal, receipt_sha256=ack.receipt_sha256)
        required = []
        absent = {}
        if prepared is not None and 'result.json' in prepared.epochs:
            receipt = json.loads((archive / 'result.json').read_bytes())
            if _digest(receipt) != ack.receipt_sha256:
                raise RecoveryRequired('Registration receipt changed during retirement')
            if receipt['outcome'] == 'committed':
                required = [{k: v for k, v in row.items() if k != 'registered'} for row in receipt['bindings']]
            elif receipt['outcome'] == 'rolled-back':
                first, _ = _affected(receipt['changes'])
                absent = {key: row for key, row in first.items() if key[0] == 'djmdContent'}
                if not absent:
                    raise RecoveryRequired('Registration rollback lacks planned insertions')
            else:
                raise RecoveryRequired('Unknown registration retirement outcome')

        def confirmed(ticket, document):
            bindings = registration_bindings(document['settings'], (ticket.source, ticket.library_id))
            return all(bindings.get(row['local_id']) == row for row in required)

        def retire(ticket):
            owner.verify()
            if absent:
                conn = _connect(Path(ticket.source), readonly=True)
                try:
                    conn.execute('PRAGMA query_only=ON')
                    conn.execute('BEGIN')
                    if (_identity(conn) != (ticket.library_id, '6000')
                            or _schema(conn) != receipt['schema_sha256']
                            or not _matches(conn, absent)):
                        raise RecoveryRequired('Registration rollback rows changed before retirement')
                finally:
                    conn.close()
            native_retirement.retire_prepared(prepared)

        retire_ack(repository, ack, validate=confirmed, retire=retire)


def _fault(_phase):
    """Synthetic TEMP-source crash tests only; never fault-inject a real library."""

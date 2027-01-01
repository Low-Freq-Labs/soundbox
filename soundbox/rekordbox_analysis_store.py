"""Accepted saved grid/key/waveform publication on the shared source worker lane.

A separate library/profile authority is required. Audio, gain, cues, playlists and
XML remain unchanged. Exact paired encrypted evidence and directory ownership
support restart recovery; the fixed research pilots keep their original limits.
"""
from datetime import datetime, timedelta, timezone
from dataclasses import asdict, dataclass
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from uuid import uuid4

from .rekordbox_cue_store import CueWriteAuthority, PilotCueStore
from .rekordbox_tags import NATIVE_VERSION, _installed_version, _schema
from .rekordbox_write import (_evidence_present, ConflictError, RecoveryRequired, WriteProofError, _connect, _identity,
    _inactive_journal_proof, _json, _quote, _regular, _state, _rows, _cell, _backup,
    assert_rekordbox_closed, encrypted_backup)
from .state_io import atomic_bytes, copy_state, sync_dir
from .device_staging import exclusive_rename
from .rekordbox_playlist_store import _sha
from . import native_analysis_plan as planner
from .native_registration_plan import _uuid
from .analysis import validate_result
from .local_grid import effective_result
from .native_media import MediaIdentity, epoch
from .source_acquisition import SourceContract, acquire_source
from .media_probe import read_media_header
from .cdj_usb import run_renderer
from .immutable_plan_proof import verify_once
from .native_transaction import hash_evidence
from . import native_retirement
from .rekordbox_compatibility import is_rekordbox_6, native_versions_compatible

FORMAT = 'soundbox-native-analysis-v1'
PLAN_FORMAT = 'soundbox-native-analysis-plan-v1'
AUTHORITY_FORMAT='soundbox-analysis-authority-v1'
# The v1 authority was accepted for this profile only. Keep its serialized fields
# unchanged so existing plans and recovery receipts remain exactly replayable.
INITIAL_WAV_PROFILE='initial-stereo-pcm16-24-wav-44100-48000-v1'
NAMES=('ANLZ0000.DAT','ANLZ0000.EXT','ANLZ0000.2EX')
PAYLOADS=('before.db','after.db','before.xml','after.xml',*NAMES)
TABLES=('djmdContent','agentRegistry','contentFile','djmdMixerParam')

@dataclass(frozen=True)
class AnalysisAuthority:
    database: str
    library_id: str
    schema_sha256: str
    accepted_reference_sha256: str
    accepted: bool
    application_version: str = NATIVE_VERSION

    @property
    def profile(self):
        return INITIAL_WAV_PROFILE

    def __post_init__(self):
        if self.accepted is not True:raise WriteProofError('Native analysis requires separate accepted authority')
        CueWriteAuthority(self.database,self.library_id,self.schema_sha256,'analysis',self.application_version)
        if (not isinstance(self.accepted_reference_sha256,str) or len(self.accepted_reference_sha256)!=64
                or any(c not in '0123456789abcdef' for c in self.accepted_reference_sha256)):
            raise WriteProofError('Unknown native analysis acceptance')


def load_authority(path,source,library_id):
    try:
        from .native_permission_repository import read_authority_payload
        body=json.loads(read_authority_payload(path,source,library_id,'wav-analysis'))
        if body.pop('format',None)!=AUTHORITY_FORMAT:return None
        a=AnalysisAuthority(**body)
        return a if (a.database,a.library_id)==(str(source),library_id) else None
    except (OSError,ValueError,TypeError,KeyError,WriteProofError):return None


def _require_profile(authority,audio,technical):
    """Bind legacy authority independently of renderer/planner capabilities."""
    if (not isinstance(authority,AnalysisAuthority) or authority.profile!=INITIAL_WAV_PROFILE
            or audio.family!='wav' or audio.codec not in ('pcm_s16le','pcm_s24le')
            or audio.wave_format_tag!=1 or set(technical)!={'sample_rate','channels','bits'}
            or technical['channels']!=2 or technical['sample_rate'] not in (44100,48000)
            or technical['bits']!={'pcm_s16le':16,'pcm_s24le':24}.get(audio.codec)):
        raise WriteProofError('Native analysis authority accepts only stereo PCM16/24 WAV at44.1/48kHz')


def shared_root(data_root,source,library_id):
    key=hashlib.sha256((str(source)+'\0'+library_id).encode()).hexdigest()[:24]
    return Path(data_root)/'rekordbox_recovery/tag-writes'/key


def _paths(source,output,data_root):
    for path in (source,output,data_root):
        if not path.is_absolute() or path!=path.resolve() or path.is_relative_to('/Volumes'):
            raise WriteProofError('Explicit canonical desktop analysis paths required')
    if (output.parent!=data_root/'native-analysis-plans' or source.name!='master.db' or output.is_relative_to(source.parent) or source.is_relative_to(output)
            or data_root.is_relative_to(source.parent) or source.is_relative_to(data_root)):
        raise WriteProofError('Analysis paths overlap the source')


def _fault(_phase):
    """Synthetic TEMP crash tests only."""


def _encoded(row):return {k:_cell(v) for k,v in row.items()}


def _select_rows(conn,table,*,columns=(),field=None,value=None):
    selected=','.join(_quote(name) for name in columns) if columns else '*'
    sql='SELECT '+selected+' FROM '+_quote(table)
    if field is not None:sql+=' WHERE '+_quote(field)+'=?'
    cursor=conn.execute(sql,() if field is None else (value,))
    names=[item[0] for item in cursor.description]
    return [dict(zip(names,row,strict=True)) for row in cursor]


def _base(conn,tid):
    tracks=[_encoded(row) for row in _select_rows(conn,'djmdContent',field='ID',value=tid)]
    counters=[_encoded(row) for row in _select_rows(conn,'agentRegistry',field='registry_id',value='localUpdateCount')]
    if len(tracks)!=1 or len(counters)!=1:raise ConflictError('Analysis track/counter is ambiguous')
    # Keep every historical identity for collision checks, including other songs,
    # while avoiding materializing their unrelated file/mixer metadata. Complete
    # paired inventories still prove every row and field during verification.
    identities=('ID','UUID','ContentID')
    return dict(track=tracks[0],counter=counters[0],keys=_rows(conn,'djmdKey'),
        files=_select_rows(conn,'contentFile',columns=identities),
        mixers=_select_rows(conn,'djmdMixerParam',columns=identities),
        cues=_select_rows(conn,'djmdCue',field='ContentID',value=tid),
        aggregates=_select_rows(conn,'contentCue',field='ContentID',value=tid))


def _scope(audio,track,result):
    audio.validate();validate_result(result)
    if audio.path!=result['path'] or audio.sha256!=result['sha256'] or track['FolderPath']!=audio.path:
        raise WriteProofError('Analysis must retain its exact captured audio identity')


def _verify_pair(before,after,changes,*,expected_before=None):
    left,right=_state(before),_state(after)
    if expected_before is not None and left!=expected_before:
        raise WriteProofError('Analysis before-state differs from its exact paired proof')
    if left['schema']!=right['schema'] or left['metadata']!=right['metadata']:
        raise WriteProofError('Analysis changed schema/metadata')
    for table in left['tables'].keys()|right['tables'].keys():
        if table not in TABLES and left['tables'].get(table)!=right['tables'].get(table):
            raise WriteProofError('Analysis changed unrelated data')
    for table in TABLES:
        key='registry_id' if table=='agentRegistry' else 'ID'
        old=[_encoded(r) for r in _rows(before,table)];current=[_encoded(r) for r in _rows(after,table)]
        expected={r[key]:r for r in old}
        if len(expected)!=len(old):raise WriteProofError('Ambiguous analysis row')
        for c in changes:
            if c['table']!=table:continue
            if expected.get(c['id'])!=c['before']:raise ConflictError('Stale analysis proposal')
            expected[c['id']]=c['after']
        if len(current)!=len(expected) or {r[key]:r for r in current}!=expected:
            raise WriteProofError('Analysis changed unplanned rows')
    return left,right


def _verify(before,after,changes,*,expected_before=None):
    return _verify_pair(before,after,changes,expected_before=expected_before)[1]


def _copy_backup(source,destination):
    _backup(source,destination);conn=_connect(destination)
    try:
        if conn.execute('PRAGMA journal_mode=DELETE').fetchone()[0]!='delete':
            raise WriteProofError('Cannot normalize disposable analysis copy')
    finally:conn.close()


def _execute(conn,changes):
    conn.set_authorizer(_authorizer)
    try:
        for c in changes:
            table=c['table'];key='registry_id' if table=='agentRegistry' else 'ID'
            cursor=conn.execute('SELECT * FROM '+_quote(table)+' WHERE '+_quote(key)+'=?',(c['id'],))
            columns=[v[0] for v in cursor.description]
            actual=[_encoded(dict(zip(columns,row,strict=True))) for row in cursor]
            if actual!=([] if c['before'] is None else [c['before']]):raise ConflictError('Stale analysis row')
            row=c['after']
            if set(row)!=set(columns) or row[key]!=c['id']:raise WriteProofError('Analysis schema changed')
            if c['before'] is None:
                conn.execute('INSERT INTO '+_quote(table)+' ('+','.join(_quote(k) for k in columns)+') VALUES ('+
                    ','.join('?' for _ in columns)+')',[row[k] for k in columns])
            else:
                changed=[k for k in columns if row[k]!=c['before'][k]]
                conn.execute('UPDATE '+_quote(table)+' SET '+','.join(_quote(k)+'=?' for k in changed)+' WHERE '+_quote(key)+'=?',
                             [row[k] for k in changed]+[c['id']])
    finally:conn.set_authorizer(None)


def _native_directory(path):
    info = path.lstat()
    if path != path.resolve() or not path.is_dir() or path.is_symlink() or info.st_uid != os.getuid():
        raise RecoveryRequired('Native analysis directory redirects or changed owner')


def _seeds():
    now = datetime.now(timezone.utc)
    def stamp(offset):
        return (now+timedelta(milliseconds=offset)).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]+' +00:00'
    return dict(track_stamp=stamp(1),
        file_uuids={ext:str(uuid4()) for ext in planner.FILE_ORDER},
        file_stamps={ext:stamp(i) for i,ext in enumerate(planner.FILE_ORDER,2)})


def _verify_legacy(folder, expected):
    _native_directory(folder)
    info = folder.lstat()
    if (native_retirement.enrolled(folder) or info.st_mode & 0o077
            or set(os.listdir(folder)) != set(expected)):
        raise RecoveryRequired('Unknown historical analysis evidence')
    for name, digest in expected.items():
        path = folder / name
        _regular(path)
        if path.lstat().st_uid != os.getuid() or _sha(path) != digest:
            raise RecoveryRequired('Historical analysis evidence changed')
    return info


def _preserve_legacy(folder, expected):
    """Keep the original directory intact. Never grant a new ACK custody of it."""
    original = _verify_legacy(folder, expected)
    parent = os.open(folder.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if not os.path.samestat(original, os.stat(folder.name, dir_fd=parent, follow_symlinks=False)):
            raise RecoveryRequired('Historical analysis directory changed')
        exclusive_rename(parent, folder.name, parent, folder.name + '.legacy')
        os.fsync(parent)
    finally:
        os.close(parent)


def begin_preparation(output, intent):
    """Retry an exact intent only while there are no unverified payloads."""
    operation = intent['operation_id']
    path = output / 'intent.json'
    try:
        output.lstat()
    except FileNotFoundError:
        pass
    else:
        if native_retirement.enrolled(output):
            native_retirement.require_unsealed(output, operation)
            if set(os.listdir(output)) != {'.sealed', 'intent.json'}:
                raise RecoveryRequired('Interrupted analysis payloads need verification')
            _regular(path)
            if path.read_bytes() != _json(intent):
                raise RecoveryRequired('Interrupted analysis intent changed')
            return
        _preserve_legacy(output, {'intent.json': hashlib.sha256(_json(intent)).hexdigest()})
    native_retirement.create_archive(output, operation)
    atomic_bytes(path, _json(intent))


def prepare(authority, track_id, track_uuid, result, output, *, data_root, operation_id, renderer=None):
    """Capture/render/validate on copies. Native SQL is admitted only by apply()."""
    if not isinstance(authority,AnalysisAuthority):raise WriteProofError('Separate analysis authority required')
    _uuid(operation_id);_uuid(track_uuid);validate_result(result)
    result=json.loads(json.dumps(result));source=Path(authority.database)
    output=Path(output).absolute();data_root=Path(data_root).absolute();_paths(source,output,data_root)
    if output.name!=operation_id:raise WriteProofError('Analysis plan must retain its durable operation identity')
    assert_rekordbox_closed();_regular(source)
    if not native_versions_compatible(authority.application_version, _installed_version()):
        raise WriteProofError('Analysis application version changed')
    root=shared_root(data_root,source,authority.library_id)
    if _evidence_present(root/'transaction.json') or _evidence_present(root/'grid-transaction'):raise RecoveryRequired('Pending native edit')
    xml=source.with_name('masterPlaylists6.xml');_regular(xml);xml_bytes=xml.read_bytes()
    share=source.parent/'share';_native_directory(share)
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    intent=dict(format=PLAN_FORMAT,operation_id=operation_id,track_id=track_id,track_uuid=track_uuid,result=result)
    begin_preparation(output, intent)
    with tempfile.TemporaryDirectory(prefix='soundbox-native-analysis-') as area:
        scratch=Path(area).resolve();before=scratch/'before.db';after=scratch/'after.db'
        with encrypted_backup(source) as copied:_copy_backup(copied,before)
        conn=_connect(before,readonly=True)
        try:
            if _identity(conn)!=(authority.library_id,'6000') or _schema(conn)!=authority.schema_sha256:
                raise ConflictError('Analysis library/schema changed')
            base=_base(conn,track_id)
            if base['track']['UUID']!=track_uuid or conn.execute('SELECT COUNT(*) FROM djmdContent WHERE UUID=?',(track_uuid,)).fetchone()!=(1,):
                raise ConflictError('Analysis native identity changed')
        finally:conn.close()
        with acquire_source(SourceContract(Path(result['path']),result['size'],result['sha256']),scratch/'audio') as captured:
            header=read_media_header(captured.path);duration=header.duration
            audio=MediaIdentity(result['path'],epoch(captured.observation),captured.sha256,int(duration),header.family,
                header.codec,duration.numerator,duration.denominator,header.wave_format_tag)
            technical=dict(sample_rate=header.sample_rate,channels=header.channels,bits=header.bits)
            _require_profile(authority,audio,technical)
            effective=effective_result(result)
            request=scratch/'request.json';atomic_bytes(request,_json(dict(audio=str(captured.path),original_name=Path(audio.path).name,
                beats=[dict(number=b[0],time_ms=b[1],tempo=round(b[2]*100)) for b in effective['beats']])))
            if renderer:images=renderer(scratch,request)
            else:
                run_renderer('saved-analysis',scratch,request)
                images={Path(n).suffix:(scratch/'packet'/n).read_bytes() for n in NAMES}
        seeds=_seeds();candidate=planner.plan(base,audio,images,share_root=str(share),seeds=seeds,result=result,technical=technical,native_length=True)
        shutil.copyfile(before,after);conn=_connect(after)
        try:
            conn.execute('BEGIN IMMEDIATE');_execute(conn,candidate['changes']);conn.commit()
            left=_connect(before,readonly=True)
            try:before_state,after_state=_verify_pair(left,conn,candidate['changes'])
            finally:left.close()
        finally:conn.close()
        for src,name in ((before,'before.db'),(after,'after.db')):shutil.copyfile(src,output/name)
        plan=dict(format=PLAN_FORMAT,operation_id=operation_id,source=str(source),source_file_id=[source.stat().st_dev,source.stat().st_ino],
            library_id=authority.library_id,schema_sha256=authority.schema_sha256,application_version=authority.application_version,
            data_root=str(data_root),recovery_root=str(root),share=str(share),share_file_id=[share.stat().st_dev,share.stat().st_ino],
            audio=asdict(audio),seeds=seeds,track_id=track_id,track_uuid=track_uuid,result=result,technical=technical,
            authority=asdict(authority),before=before_state,after=after_state,candidate=candidate,source_write_authority=False)
    for name in ('before.xml','after.xml'):atomic_bytes(output/name,xml_bytes)
    for name in NAMES:atomic_bytes(output/name,images[Path(name).suffix])
    plan['payload_sha256']=dict(zip(PAYLOADS,hash_evidence((output/n for n in PAYLOADS),_sha),strict=True))
    atomic_bytes(output/'plan.json',_json(plan))
    audio.revalidate();assert_rekordbox_closed()
    if xml.read_bytes()!=xml_bytes:raise ConflictError('Native XML changed during analysis preparation')
    return load_plan(output)


def load_plan(folder):
    folder = Path(folder).absolute()
    if folder != folder.resolve() or folder.stat().st_mode & 0o077:
        raise WriteProofError('Private original saved-components plan required')
    for name in (*PAYLOADS,'plan.json'): _regular(folder/name)
    raw_plan = (folder/'plan.json').read_bytes()
    record = json.loads(raw_plan)
    if (record['format'] != PLAN_FORMAT or not is_rekordbox_6(record['application_version'])
            or record.get('source_write_authority') is not False):
        raise WriteProofError('Unknown saved-components plan/version')
    _uuid(record['operation_id']); _paths(Path(record['source']),folder,Path(record['data_root']))
    authority=AnalysisAuthority(**record['authority'])
    if (authority.database,authority.library_id,authority.schema_sha256,authority.application_version)!=(
            record['source'],record['library_id'],record['schema_sha256'],record['application_version']):
        raise WriteProofError('Analysis plan exceeds its accepted source authority')
    if (shared_root(record['data_root'],record['source'],record['library_id']) != Path(record['recovery_root'])
            or Path(record['share']) != Path(record['source']).parent/'share'):
        raise WriteProofError('Saved component must use its exact native share/recovery root')
    if set(record['payload_sha256']) != set(PAYLOADS): raise WriteProofError('Unknown analysis payloads')
    if hash_evidence((folder/name for name in PAYLOADS),_sha)!=[record['payload_sha256'][name] for name in PAYLOADS]:
        raise RecoveryRequired('Saved-component payload changed')
    if (folder/'before.xml').read_bytes() != (folder/'after.xml').read_bytes():
        raise WriteProofError('Saved component cannot change playlist XML')
    audio = MediaIdentity.from_dict(record['audio'])
    _require_profile(authority,audio,record['technical'])
    verify_once(folder,raw_plan,authority=_json(asdict(authority)),profile=INITIAL_WAV_PROFILE,
                verify=lambda:_verify_plan_reconstruction(folder,record,audio))
    return record


def _verify_plan_reconstruction(folder,record,audio):
    """Pure proof on freshly hash-verified immutable inputs; never a live guard."""
    with tempfile.TemporaryDirectory(prefix='soundbox-analysis-plan-check-') as area:
        scratch = Path(area).resolve()
        for name in ('before.db','after.db'): shutil.copyfile(folder/name,scratch/name)
        before = _connect(scratch/'before.db',readonly=True); after = _connect(scratch/'after.db',readonly=True)
        try:
            base = _base(before,record['track_id']); _scope(audio,base['track'],record['result'])
            if (base['track']['UUID'] != record['track_uuid'] or before.execute(
                    'SELECT COUNT(*) FROM djmdContent WHERE UUID=?',(record['track_uuid'],)).fetchone() != (1,)):
                raise WriteProofError('Saved component UUID changed or is ambiguous')
            expected = planner.plan(base,audio,{Path(n).suffix:(folder/n).read_bytes() for n in NAMES},
                                    share_root=record['share'],seeds=record['seeds'],result=record['result'],technical=record['technical'],native_length=True)
            if (_schema(before) != record['schema_sha256'] or _identity(before)[0] != record['library_id']
                    or expected != record['candidate']
                    or _verify(before,after,expected['changes'],expected_before=record['before']) != record['after']):
                raise WriteProofError('Saved-component plan no longer proves its exact full delta')
        finally: before.close(); after.close()



def _authorizer(action,table,column,database,trigger):
    if action in (sqlite3.SQLITE_INSERT,sqlite3.SQLITE_UPDATE,sqlite3.SQLITE_DELETE):
        if trigger or database!='main': return sqlite3.SQLITE_DENY
        if action==sqlite3.SQLITE_INSERT and table=='contentFile': return sqlite3.SQLITE_OK
        if action==sqlite3.SQLITE_UPDATE:
            if table=='agentRegistry' and column=='int_1': return sqlite3.SQLITE_OK
            if table=='djmdContent' and column in ('BPM','Length','BitRate','BitDepth','SampleRate','KeyID','AnalysisDataPath',
                    'ContentLink','Analysed','AnalysisUpdated','TrackInfoUpdated','rb_local_usn','updated_at'):
                return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_READ,sqlite3.SQLITE_SELECT,sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_TRANSACTION,sqlite3.SQLITE_RECURSIVE) else sqlite3.SQLITE_DENY

class _Lease(PilotCueStore):
    def __init__(self, owner):
        self.owner = owner; p = owner.plan
        super().__init__(CueWriteAuthority(p['source'],p['library_id'],p['schema_sha256'],
            'analysis:'+p['track_id'],p['application_version']),Path(p['recovery_root']))

    def _guard(self):
        self.owner._approved(); super()._guard(); self.owner._source_identity()

    def _record(self): return self.owner._record()


class AnalysisStore:
    def __init__(self, authority, folder):
        if not isinstance(authority,AnalysisAuthority):raise WriteProofError('Separate analysis authority required')
        self.authority=authority;self.folder=Path(folder).absolute();self.plan=load_plan(self.folder)
        self.plan_sha=_sha(self.folder/'plan.json');self.database=Path(self.plan['source'])
        self.xml=self.database.with_name('masterPlaylists6.xml');self.root=Path(self.plan['recovery_root'])
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.journal=self.root/'transaction.json';self.archive=self.root/('analysis-'+self.plan['operation_id'])
        self.share=Path(self.plan['share']);self._approved();self.lease=_Lease(self)

    def _approved(self):
        if (self.folder!=self.folder.resolve() or _sha(self.folder/'plan.json')!=self.plan_sha
                or json.loads((self.folder/'plan.json').read_bytes())!=self.plan
                or self.plan['authority']!=asdict(self.authority)
                or (self.authority.database,self.authority.library_id,self.authority.schema_sha256)!=(
                    self.plan['source'],self.plan['library_id'],self.plan['schema_sha256'])):
            raise WriteProofError('Analysis plan/authority changed')
        _require_profile(self.authority,MediaIdentity.from_dict(self.plan['audio']),self.plan['technical'])

    def recover(self):
        with self.lease._lock():return self._recover()

    def _snapshot(self):
        with encrypted_backup(self.database) as captured:
            # Capture, integrity/identity and source/process guards remain fresh.
            # Only the pure inventory of an identical just-captured private image
            # may be reused, with one entry per store and detached return values.
            digest=_sha(captured)
            prior=getattr(self,'_verified_snapshot_state',None)
            if prior is not None and prior[0]==digest:return deepcopy(prior[1])
            conn=_connect(captured,readonly=True)
            try:state=_state(conn)
            finally:conn.close()
            self._verified_snapshot_state=(digest,deepcopy(state))
            return state

    def discard_unstarted(self):
        """Renew only a verified copy plan that has never published anything."""
        with self.lease._lock():
            stage,target=self._locations()
            for path in (self.journal, self.archive, stage, target):
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
                return False
            operation = self.plan['operation_id']
            if not native_retirement.enrolled(self.folder):
                self.lease._guard()
                _preserve_legacy(self.folder, _plan_hashes(self))
                return True
            native_retirement.require_unsealed(self.folder, operation)
            seal = _seal_plan(self)
            if not seal:
                raise RecoveryRequired('Unverified unstarted analysis plan')
            native_retirement.retire_prepared(
                native_retirement.prepare_retirement(self.folder, operation, seal))
            return True

    def _source_identity(self):
        info=self.database.stat()
        if [info.st_dev,info.st_ino]!=self.plan['source_file_id']:raise ConflictError('Analysis source was replaced')
        _regular(self.xml)
        if self.xml!=self.xml.resolve() or self.xml.stat().st_uid!=os.getuid():raise WriteProofError('Native XML redirects')
        _native_directory(self.share)
        if [self.share.stat().st_dev,self.share.stat().st_ino] != self.plan['share_file_id']:
            raise RecoveryRequired('Native share was replaced')
        self._locations()

    def _manifest(self):
        return dict(format=FORMAT,plan_sha256=self.plan_sha,operation_id=self.plan['operation_id'],
            source=self.plan['source'],source_file_id=self.plan['source_file_id'],library_id=self.plan['library_id'],
            schema_sha256=self.plan['schema_sha256'],payloads=self.archive.name,payload_sha256=self.plan['payload_sha256'],
            before=self.plan['before'],after=self.plan['after'],candidate=self.plan['candidate'],
            share=self.plan['share'],share_file_id=self.plan['share_file_id'],plan_folder=str(self.folder))

    def _payloads(self):
        _native_directory(self.archive)
        if self.archive.stat().st_mode & 0o077: raise RecoveryRequired('Analysis archive is not private')
        if not {p.name for p in self.archive.iterdir()} <= {*PAYLOADS,'operation.json','result.json','.sealed'}:
            raise RecoveryRequired('Unknown analysis archive payload')
        for name in (*PAYLOADS,'operation.json'): _regular(self.archive/name)
        if _evidence_present(self.archive/'result.json'):
            _regular(self.archive/'result.json')
            receipt = json.loads((self.archive/'result.json').read_bytes())
            if ({k:receipt.get(k) for k in self._manifest()} != self._manifest()
                    or receipt.get('outcome') not in ('committed','rolled-back')
                    or receipt.get('native_acceptance') is not False):
                raise RecoveryRequired('Unknown saved-components receipt; preserved')
        if json.loads((self.archive/'operation.json').read_bytes()) != self._manifest():
            raise RecoveryRequired('Analysis archive identity changed')
        if hash_evidence((self.archive/name for name in PAYLOADS),_sha)!=[self.plan['payload_sha256'][name] for name in PAYLOADS]:
            raise RecoveryRequired('Analysis archive bytes changed')

    def _install_payloads(self):
        if not _evidence_present(self.archive):
            native_retirement.create_archive(self.archive, self.plan['operation_id'])
            atomic_bytes(self.archive/'operation.json',_json(self._manifest()))
            for name in PAYLOADS: copy_state(self.folder/name,self.archive/name)
            sync_dir(self.archive); sync_dir(self.root)
        self._payloads()

    def _record(self):
        self._approved(); _regular(self.journal); record = json.loads(self.journal.read_bytes())
        self._validate_record(record)
        self._payloads(); return record

    def _validate_record(self, record):
        if ({k:record.get(k) for k in self._manifest()} != self._manifest()
                or set(record) != {*self._manifest(),'directory_id','cleanup_started'}
                or type(record['cleanup_started']) is not bool
                or (record['directory_id'] is not None and (not isinstance(record['directory_id'],list)
                    or len(record['directory_id']) != 2 or any(type(n) is not int or n < 0 for n in record['directory_id'])))):
            raise RecoveryRequired('Unknown domain or saved-components journal identity')

    def _locations(self):
        uuid = self.plan['track_uuid']
        target = self.share/'PIONEER'/'USBANLZ'/uuid[:3]/uuid[3:]
        stage = self.share/('.soundbox-analysis-'+self.plan['operation_id'])
        for path in (stage,target,*target.parents):
            if not path.is_relative_to(self.share): continue
            if _evidence_present(path): _native_directory(path)
        return stage,target

    def _files(self, directory, *, complete=False):
        _native_directory(directory)
        names = {p.name for p in directory.iterdir()}
        if not names <= set(NAMES) or complete and names != set(NAMES):
            raise RecoveryRequired('Unknown or missing saved-components file')
        for path in directory.iterdir():
            _regular(path)
            if _sha(path) != self.plan['payload_sha256'][path.name]:
                raise RecoveryRequired('Owned saved-components bytes changed; preserved')

    def _finish(self, record, outcome):
        self.lease._guard()
        if (self._snapshot() != self.plan['after' if outcome=='committed' else 'before']
                or _sha(self.xml) != self.plan['payload_sha256']['before.xml']):
            raise RecoveryRequired('Saved-component DB/XML changed before recovery completion')
        receipt = {**record,'outcome':outcome,'native_acceptance':False,
                   'inactive_sqlite_journal':_inactive_journal_proof(self.database)}
        atomic_bytes(self.archive/'result.json', _json(receipt))
        current = {key: receipt[key] for key in ('format', 'operation_id', 'source', 'source_file_id',
                    'library_id', 'outcome', 'inactive_sqlite_journal')}
        atomic_bytes(self.root/'current-result.json', _json(current))
        _fault('receipt-ready'); self.lease._guard(); self.journal.unlink(); sync_dir(self.root); _fault('journal-retired')
        self._retire_inactive(receipt)
        return outcome

    def _retire_inactive(self, receipt):
        proof = receipt['inactive_sqlite_journal']; journal = self.database.with_name('master.db-journal')
        if proof is not None and _evidence_present(journal):
            self.lease._guard()
            if _inactive_journal_proof(self.database) != proof: raise RecoveryRequired('Inactive analysis journal changed')
            journal.unlink(); sync_dir(self.database.parent)

    def _recover(self):
        if not _evidence_present(self.journal):
            if not _evidence_present(self.archive/'result.json'): return None
            self._payloads(); receipt = json.loads((self.archive/'result.json').read_bytes())
            if ({k:receipt.get(k) for k in self._manifest()} != self._manifest()
                    or receipt.get('outcome') not in ('committed','rolled-back')):
                raise RecoveryRequired('Unknown saved-components completion receipt')
            self._retire_inactive(receipt)
            return receipt['outcome']
        record = self._record(); stage,target = self._locations()
        if _sha(self.xml) != self.plan['payload_sha256']['before.xml']:
            raise RecoveryRequired('Native XML changed; saved-components recovery preserved')
        conn = self.lease._connect()
        try: conn.execute('BEGIN IMMEDIATE'); current = self._snapshot()
        finally: conn.rollback(); conn.close()
        if current not in (self.plan['before'],self.plan['after']):
            raise RecoveryRequired('Native DB is outside the exact saved-components recovery pair')
        existing = [p for p in (stage,target) if _evidence_present(p)]
        if len(existing) > 1: raise RecoveryRequired('Impossible saved-components directory prefix')
        identity = record['directory_id']
        if current == self.plan['after']:
            if existing != [target] or [target.stat().st_dev,target.stat().st_ino] != identity:
                raise RecoveryRequired('Committed analysis directory missing or replaced')
            self._files(target,complete=True); return self._finish(record,'committed')
        if existing:
            directory = existing[0]; self._files(directory)
            if identity is None:
                if directory != stage or any(directory.iterdir()): raise RecoveryRequired('Unowned analysis stage')
            elif [directory.stat().st_dev,directory.stat().st_ino] != identity:
                raise RecoveryRequired('Owned analysis directory was replaced')
            self.lease._guard(); record['cleanup_started'] = True; atomic_bytes(self.journal,_json(record))
            for path in list(directory.iterdir()):
                self.lease._guard(); self._files(directory); path.unlink(); sync_dir(directory)
            self.lease._guard(); directory.rmdir(); sync_dir(directory.parent)
        elif identity is not None and not record['cleanup_started']:
            raise RecoveryRequired('Owned analysis directory disappeared unexpectedly')
        return self._finish(record,'rolled-back')

    def apply(self):
        with self.lease._lock():
            recovered = self._recover()
            if recovered == 'committed': return 'already-completed'
            MediaIdentity.from_dict(self.plan['audio']).revalidate()
            if self._snapshot() != self.plan['before'] or _sha(self.xml) != self.plan['payload_sha256']['before.xml']:
                raise ConflictError('Saved-component source changed since review')
            stage,target = self._locations()
            if any(_evidence_present(p) for p in (stage,target)):
                raise ConflictError('Saved-component destination is occupied')
            if recovered == 'rolled-back' and not native_retirement.enrolled(self.archive):
                self.lease._guard()
                _verify_legacy(self.folder, _plan_hashes(self))
                self._payloads()
                receipt = json.loads((self.archive / 'result.json').read_bytes())
                record = dict(receipt)
                if (record.pop('outcome', None) != 'rolled-back'
                        or record.pop('native_acceptance', None) is not False
                        or 'inactive_sqlite_journal' not in record):
                    raise RecoveryRequired('Historical analysis rollback changed')
                proof = record.pop('inactive_sqlite_journal')
                if proof is not None and (
                        not isinstance(proof, dict) or set(proof) != {'identity', 'sha256'}
                        or not isinstance(proof['identity'], list) or len(proof['identity']) != 5
                        or any(type(n) is not int for n in proof['identity'])
                        or not isinstance(proof['sha256'], str) or len(proof['sha256']) != 64
                        or any(c not in '0123456789abcdef' for c in proof['sha256'])):
                    raise RecoveryRequired('Unknown historical analysis journal proof')
                self._validate_record(record)
                # Recovery consumes only an exact inactive sidecar. A new transaction
                # must not claim any remaining journal as its own.
                if _evidence_present(self.database.with_name('master.db-journal')):
                    raise RecoveryRequired('Unresolved SQLite journal before analysis retry')
                _preserve_legacy(self.archive, {
                    **self.plan['payload_sha256'],
                    'operation.json': hashlib.sha256(_json(self._manifest())).hexdigest(),
                    'result.json': hashlib.sha256(_json(receipt)).hexdigest()})
            self._install_payloads(); _fault('payload-ready')
            native_retirement.require_unsealed(self.archive, self.plan['operation_id'])
            record = {**self._manifest(),'directory_id':None,'cleanup_started':False}
            atomic_bytes(self.journal,_json(record)); _fault('journal-ready')
            self.lease._guard(); stage.mkdir(mode=0o700); sync_dir(self.share); _fault('stage-created')
            record['directory_id'] = [stage.stat().st_dev,stage.stat().st_ino]
            atomic_bytes(self.journal,_json(record))
            for name in NAMES:
                self.lease._guard(); atomic_bytes(stage/name,(self.archive/name).read_bytes()); _fault('file-'+name)
            self._files(stage,complete=True)
            chain=[]; parent=target.parent
            while parent != self.share: chain.append(parent); parent=parent.parent
            for parent in reversed(chain):
                self.lease._guard()
                if not _evidence_present(parent): parent.mkdir(mode=0o700); sync_dir(parent.parent)
            self.lease._guard(); self._locations()
            if _evidence_present(target): raise ConflictError('Analysis target appeared before publication')
            os.rename(stage,target); sync_dir(target.parent); sync_dir(self.share); _fault('files-published')
            conn = self.lease._connect()
            try:
                conn.execute('BEGIN IMMEDIATE')
                if self._snapshot() != self.plan['before']: raise ConflictError('Analysis source changed before SQL')
                self._apply_sql(conn); _fault('sql-applied'); self.lease._guard()
                MediaIdentity.from_dict(self.plan['audio']).revalidate(); self._files(target,complete=True)
                if _sha(self.xml) != self.plan['payload_sha256']['before.xml']: raise ConflictError('Native XML changed')
                conn.commit(); _fault('sql-committed')
            except BaseException: conn.rollback(); raise
            finally: conn.close()
            if self._recover() != 'committed': raise RecoveryRequired('Saved-component publication did not verify')
            return self.plan['track_id']

    def _apply_sql(self, conn):
        databases = conn.execute('PRAGMA database_list').fetchall()
        if len(databases) != 1 or Path(databases[0][2]) != self.database:
            raise WriteProofError('Saved-component SQL belongs only to its explicitly approved source')
        conn.set_authorizer(_authorizer)
        try:
            for change in self.plan['candidate']['changes']:
                table=change['table']; key='registry_id' if table=='agentRegistry' else 'ID'
                cursor=conn.execute('SELECT * FROM '+_quote(table)+' WHERE '+_quote(key)+'=?',(change['id'],))
                columns=[c[0] for c in cursor.description]
                actual=[_encoded(dict(zip(columns,row,strict=True))) for row in cursor]
                if actual != ([] if change['before'] is None else [change['before']]): raise ConflictError('Stale analysis row')
                row=change['after']
                if set(columns) != set(row) or row[key] != change['id']: raise WriteProofError('Analysis row/schema changed')
                if change['before'] is None:
                    conn.execute('INSERT INTO '+_quote(table)+' ('+','.join(_quote(c) for c in columns)+') VALUES ('+
                                 ','.join('?' for _ in columns)+')',[row[c] for c in columns])
                else:
                    cols=[c for c in columns if row[c] != change['before'][c]]
                    conn.execute('UPDATE '+_quote(table)+' SET '+','.join(_quote(c)+'=?' for c in cols)+' WHERE '+_quote(key)+'=?',
                                 [row[c] for c in cols]+[change['id']])
                check=conn.execute('SELECT * FROM '+_quote(table)+' WHERE '+_quote(key)+'=?',(change['id'],)).fetchall()
                if [_encoded(dict(zip(columns,r,strict=True))) for r in check] != [row]:
                    raise WriteProofError('Analysis source row readback differs')
        finally: conn.set_authorizer(None)




def _plan_hashes(store):
    plan = store.plan
    intent = {key: plan[key] for key in ('format', 'operation_id', 'track_id', 'track_uuid', 'result')}
    return {
        **plan['payload_sha256'], 'plan.json': store.plan_sha,
        'intent.json': hashlib.sha256(_json(intent)).hexdigest()}


def _seal_plan(store):
    return native_retirement.seal_archive(store.folder, store.plan['operation_id'], _plan_hashes(store))


def completion_evidence(store):
    """Seal both copies after independent readback, before durable acknowledgement."""
    with store.lease._lock():
        if _evidence_present(store.journal) or store._recover() != 'committed':
            raise RecoveryRequired('Analysis publication has not completed')
        plan = store.plan
        operation = plan['operation_id']
        new_plan = native_retirement.enrolled(store.folder)
        if not native_retirement.enrolled(store.archive):
            if new_plan:
                raise RecoveryRequired('Missing analysis archive ownership')
            return None  # Legacy evidence remains intact even after acknowledgement.
        receipt = store.archive / 'result.json'
        receipt_sha = _sha(receipt)
        archive_seal = native_retirement.seal_archive(store.archive, operation, {
            **plan['payload_sha256'], 'result.json': receipt_sha,
            'operation.json': hashlib.sha256(_json(store._manifest())).hexdigest()})
        # An older preparation can be committed for the first time after upgrade.
        plan_seal = _seal_plan(store) if new_plan else None
        if not archive_seal or (new_plan and not plan_seal):
            raise RecoveryRequired('Analysis publication evidence changed')
        return dict(receipt_sha256=receipt_sha, source_file_id=tuple(plan['source_file_id']),
                    archive_seal=archive_seal, plan_seal=plan_seal)


def retire_native_ack(repository, ack):
    """Retire private plan and recovery copies only, never the published analysis."""
    from .native_ack import checked_root, retire_ack

    if (ack.domain not in ('analysis', 'cbr-analysis') or not ack.completion_key
            or not ack.archive_seal or not ack.source_file_id):
        raise RecoveryRequired('Incomplete analysis acknowledgement')
    _uuid(ack.operation_id)
    source = Path(ack.source)
    data_root = checked_root(repository)
    plan = data_root / 'native-analysis-plans' / ack.operation_id
    _paths(source, plan, data_root)
    root = shared_root(data_root, source, ack.library_id)
    archive = root / (ack.domain + '-' + ack.operation_id)

    def confirmed(ticket, document):
        settings = document['settings']
        jobs = settings.get('native_analysis_jobs', [])
        return (isinstance(jobs, list)
                and all(isinstance(job, dict) and job.get('id') and job['id'] != ticket.operation_id
                        for job in jobs)
                and settings['native_analysis_published'].get(ticket.completion_key) == ticket.completion_digest)

    def retire(ticket):
        owner.verify()
        native_retirement.retire_prepared(prepared_plan, prepared_archive)

    with native_retirement.retirement_lease(root, ack) as owner:
        prepared_archive = native_retirement.prepare_retirement(
            archive, ack.operation_id, ack.archive_seal, receipt_sha256=ack.receipt_sha256)
        if ack.plan_seal is None:
            if native_retirement.enrolled(plan):
                raise RecoveryRequired('Missing new analysis plan acknowledgement')
            prepared_plan = None
        else:
            prepared_plan = native_retirement.prepare_retirement(plan, ack.operation_id, ack.plan_seal)
        if prepared_plan is not None and (prepared_archive is None or prepared_archive.resuming):
            raise RecoveryRequired('Analysis archive disappeared before preparation retirement')
        retire_ack(repository, ack, validate=confirmed, retire=retire)

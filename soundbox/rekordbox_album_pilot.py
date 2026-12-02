"""Frozen Album-field pilots for the separately measured local bare protocol.

This does not activate desktop editing or the historical Artist-with-album
profile. Name reuse, clearing, shared/synced albums and native orphan sweeps
remain unadmitted. Transaction ordering belongs to the shared metadata store.
"""
from copy import deepcopy
from uuid import UUID
import sqlite3

from . import native_metadata_plan as text_plan
from . import rekordbox_metadata_store as metadata
from .rekordbox_metadata_pilot import (
    ALBUM_FIELD_PROFILE, MetadataPilotAuthority, PILOT_VERSION, SourceMetadataPilotStore,
)
from .rekordbox_write import ConflictError, RecoveryRequired, WriteProofError, _digest, _quote

FORMAT = 'soundbox-native-album-pilot-v1'
PROFILE = ALBUM_FIELD_PROFILE
_REQUEST = frozenset(('operation_id','library_id','track_id','track_uuid','path','field',
                      'expected','value','timestamp','album_seed','album_pins'))
_ALBUM_COLUMNS = frozenset(('ID','Name','AlbumArtistID','ImagePath','Compilation','SearchStr','UUID',
    'rb_data_status','rb_local_data_status','rb_local_deleted','rb_local_synced','usn',
    'rb_local_usn','created_at','updated_at'))


def _uuid(value):
    try:return type(value) is str and str(UUID(value))==value and UUID(value).version==4
    except (ValueError,TypeError,AttributeError):return False


def validate_request(request):
    if type(request) is not dict or set(request)!=_REQUEST or request.get('field')!='album':
        raise WriteProofError('Unknown independently scoped Album request')
    # Reuse the established target/path/operation/clock validation only.
    target={k:v for k,v in request.items() if k not in ('album_seed','album_pins')}
    target.update(field='title',artist_seed=None,artist_pins={})
    metadata.validate_request(target)
    text_plan._text(request['value']);text_plan._text(request['expected'],empty=True)
    if request['value']==request['expected']:
        raise WriteProofError('Album pilot requires its measured distinct new name')
    seed=request['album_seed'];pins=request['album_pins']
    if (type(seed) is not dict or set(seed)!={'ID','UUID','created_at','updated_at'}
            or type(pins) is not dict or not 1<=len(pins)<=2):
        raise WriteProofError('Album pilot requires bounded frozen identities and clocks')
    metadata._native_id(seed['ID'])
    if not _uuid(seed['UUID']):raise WriteProofError('Invalid Album seed UUID')
    for key in ('created_at','updated_at'):text_plan._clock(seed[key])
    if not seed['created_at']<=seed['updated_at']<=request['timestamp']:
        raise WriteProofError('Album clocks are out of their measured order')
    for identity,uuid in pins.items():
        metadata._native_id(identity)
        if not _uuid(uuid):raise WriteProofError('Invalid Album UUID pin')
    if len(set(pins.values()))!=len(pins) or pins.get(seed['ID'])!=seed['UUID']:
        raise WriteProofError('Album seed/pins conflict')
    return request


def snapshot(conn,request):
    validate_request(request)
    pins=request['album_pins'];ids=tuple(pins);uuids=tuple(pins.values())
    albums=metadata._rows(conn,'djmdAlbum',
        ' WHERE Name=? OR ID IN ('+','.join('?' for _ in ids)+') OR UUID IN ('
        +','.join('?' for _ in uuids)+') ORDER BY ID LIMIT 9',
        (request['value'],*ids,*uuids))
    if len(albums)>8:raise ConflictError('Album lookup exceeds its bounded pilot profile')
    references={}
    # A missing entity can still have dangling Content references. Inserting
    # that ID must never silently attach an unselected song to the pilot album.
    for identity in sorted(set(pins)|{row['ID'] for row in albums}):
        count=conn.execute('SELECT count(*) FROM djmdContent WHERE AlbumID=?',(identity,)).fetchone()[0]
        if count:references[identity]=count
    return dict(target=metadata._one(conn,'djmdContent',request['track_id']),
        counter=metadata._one(conn,'agentRegistry','localUpdateCount'),albums=albums,references=references,
        name_matches=[r['ID'] for r in albums if r['Name']==request['value']],
        uuid_matches={identity:[r['ID'] for r in albums if r['UUID']==uuid] for identity,uuid in pins.items()})


def value(snapshot,field):
    if field!='album':raise WriteProofError('Album pilot has no other field API')
    identity=snapshot['target']['AlbumID']
    if not identity:return ''
    matches=[r for r in snapshot['albums'] if r['ID']==identity]
    if len(matches)!=1:raise ConflictError('Selected Album identity is unavailable')
    return matches[0]['Name']


def _local(row,counter):
    return (all(type(row.get(k)) is int and row[k]==0 for k in
                ('rb_data_status','rb_local_data_status','rb_local_deleted','rb_local_synced'))
            and row.get('usn') is None and type(row.get('rb_local_usn')) is int
            and 0<=row['rb_local_usn']<=counter)


def plan(snapshot,request,*,profile=PROFILE):
    before=snapshot
    validate_request(request)
    if profile!=PROFILE:raise WriteProofError('Unmeasured Album-field protocol')
    target=before['target'];counter=before['counter']
    if (not target or target['UUID']!=request['track_uuid'] or target['FolderPath']!=request['path']
            or value(before,'album')!=request['expected']):
        raise ConflictError('Album pilot target or expected value changed')
    count=counter['int_1']
    if (type(count) is not int or not 0<=count<=2**31-6 or not _local(target,count)
            or type(target.get('Analysed')) is not int or target['Analysed']!=0):
        raise WriteProofError('Album pilot requires its measured bare local row/counter')
    revision=text_plan._revision(target.get('TrackInfoUpdated'),expanded=True)
    seed=request['album_seed'];pins=request['album_pins'];old_id=target['AlbumID']
    if (before['name_matches'] or any(r['ID']==seed['ID'] for r in before['albums'])
            or before['uuid_matches'][seed['ID']] or before['references'].get(seed['ID'])):
        raise ConflictError('Album creation collides with an existing name, ID or UUID')
    if set(pins)!={seed['ID']}|({old_id} if old_id else set()):
        raise ConflictError('Album pins differ from the exact selected predecessor')
    old=next((r for r in before['albums'] if r['ID']==old_id),None)
    if old_id:
        if (not old or old['UUID']!=pins[old_id] or before['uuid_matches'][old_id]!=[old_id]
                or before['references'].get(old_id)!=1):
            raise ConflictError('Old Album is shared, missing or has an ambiguous identity')
        if (set(old)!=_ALBUM_COLUMNS or not _local(old,count) or old['AlbumArtistID']!=''
                or old['Compilation']!=0 or old['ImagePath'] is not None or old['SearchStr'] is not None):
            raise WriteProofError('Old Album is outside the measured local replacement profile')
    elif old_id!='' or request['expected']:
        raise WriteProofError('Only the observed empty-string Album predecessor is admitted')
    created=dict(ID=seed['ID'],Name=request['value'],AlbumArtistID='',ImagePath=None,Compilation=0,
        SearchStr=None,UUID=seed['UUID'],rb_data_status=0,rb_local_data_status=0,rb_local_deleted=0,
        rb_local_synced=0,usn=None,rb_local_usn=count+3,created_at=seed['created_at'],updated_at=seed['updated_at'])
    final_count=count+(5 if old else 4)
    changed=dict(target,AlbumID=seed['ID'],TrackInfoUpdated=str(revision+1),
                 rb_local_usn=final_count,updated_at=request['timestamp'])
    changed_counter=dict(counter,int_1=final_count)
    changes=[dict(table='djmdAlbum',key=created['ID'],before=None,after=created)]
    if old:changes.append(dict(table='djmdAlbum',key=old_id,before=old,after=None))
    changes.extend((dict(table='djmdContent',key=target['ID'],before=target,after=changed),
                    dict(table='agentRegistry',key='localUpdateCount',before=counter,after=changed_counter)))
    after=deepcopy(before);after.update(target=changed,counter=changed_counter)
    after['albums']=[r for r in after['albums'] if r['ID']!=old_id]+[created]
    after['albums'].sort(key=lambda r:r['ID'])
    after['references'].pop(old_id,None);after['references'][created['ID']]=1
    after['name_matches']=[created['ID']]
    after['uuid_matches']={identity:([identity] if identity==created['ID'] else []) for identity in pins}
    return changes,after


def _authorizer(action,table,column,database,trigger):
    if action in (sqlite3.SQLITE_INSERT,sqlite3.SQLITE_UPDATE,sqlite3.SQLITE_DELETE):
        if trigger or database!='main':return sqlite3.SQLITE_DENY
        if table=='djmdAlbum' and action in (sqlite3.SQLITE_INSERT,sqlite3.SQLITE_DELETE):return sqlite3.SQLITE_OK
        if table=='djmdContent' and action==sqlite3.SQLITE_UPDATE and column in (
                'AlbumID','TrackInfoUpdated','rb_local_usn','updated_at'):return sqlite3.SQLITE_OK
        if table=='agentRegistry' and action==sqlite3.SQLITE_UPDATE and column=='int_1':return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_READ,sqlite3.SQLITE_SELECT,sqlite3.SQLITE_TRANSACTION,
        sqlite3.SQLITE_FUNCTION,sqlite3.SQLITE_SAVEPOINT,sqlite3.SQLITE_RECURSIVE) else sqlite3.SQLITE_DENY


def apply_rows(conn,changes,field,*,profile=PROFILE):
    if field!='album' or profile!=PROFILE:raise WriteProofError('Album SQL exceeds its independent scope')
    conn.set_authorizer(_authorizer)
    try:
        for change in changes:
            table,key=change['table'],change['key'];before,after=change['before'],change['after']
            if metadata._one(conn,table,key)!=before:raise ConflictError('Album row changed before save')
            if before is None:
                columns=list(after)
                conn.execute('INSERT INTO '+_quote(table)+' ('+','.join(map(_quote,columns))+') VALUES ('
                    +','.join('?' for _ in columns)+')',tuple(after[c] for c in columns))
            elif after is None:conn.execute('DELETE FROM '+_quote(table)+' WHERE ID=?',(key,))
            else:
                columns=[c for c in after if after[c]!=before[c]]
                pk='registry_id' if table=='agentRegistry' else 'ID'
                conn.execute('UPDATE '+_quote(table)+' SET '+','.join(_quote(c)+'=?' for c in columns)
                    +' WHERE '+_quote(pk)+'=?',(*[after[c] for c in columns],key))
    finally:conn.set_authorizer(None)


class SourceAlbumPilotStore(SourceMetadataPilotStore):
    _format=FORMAT
    _snapshot_for=staticmethod(snapshot)
    _plan_for=staticmethod(plan)
    _value_for=staticmethod(value)
    _apply_rows=staticmethod(apply_rows)

    def _accepted(self):
        if (type(self.authority) is not MetadataPilotAuthority or self.authority.accepted is not True
                or self.authority.profile!=PROFILE or self.authority.application_version!=PILOT_VERSION
                or self.file_id!=self.authority.source_file_id
                or str(self.root)!=self.authority.recovery_root):
            raise WriteProofError('Album pilot lost its independently accepted exact binding')

    def _scope(self,request):
        self._accepted();validate_request(request)
        if (request['library_id']!=self.authority.library_id
                or dict(self.authority.request_hashes).get(request['operation_id'])!=_digest(request)):
            raise WriteProofError('Album request differs from its complete frozen approval')

    def _verify_saved_identity(self,current,after,request):
        identity=after['target']['AlbumID']
        old=next((r for r in after['albums'] if r['ID']==identity),None)
        new=next((r for r in current['albums'] if r['ID']==identity),None)
        if (current['target']['AlbumID']!=identity or not old or not new or old['UUID']!=new['UUID']
                or new['rb_local_deleted']!=0 or current['uuid_matches'][identity]!=[identity]
                or current['name_matches']!=[identity]):
            raise RecoveryRequired('Saved Album identity changed; preserve its receipt')

    def _acknowledged(self,*args):
        raise RecoveryRequired('Album pilot cannot consume ordinary metadata ACK markers')

    def retirement_entry(self,request):
        raise WriteProofError('Album pilot is separate from desktop metadata ACK admission')

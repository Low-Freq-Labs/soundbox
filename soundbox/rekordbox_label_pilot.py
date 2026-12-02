"""Independently measured bare/local Label creation and exclusive replacement.

Related-row identities, clocks and counter rules belong to this Label profile;
ordinary metadata permissions and the independently accepted Genre protocol do
not admit it. The common writer still owns source locking, journal and recovery.
"""
from copy import deepcopy
import sqlite3

from . import native_metadata_plan as text_plan
from . import rekordbox_metadata_store as metadata
from .rekordbox_album_pilot import _local, _uuid
from .rekordbox_metadata_pilot import (
    LABEL_FIELD_PROFILE, MetadataPilotAuthority, PILOT_VERSION, SourceMetadataPilotStore,
)
from .rekordbox_write import ConflictError, RecoveryRequired, WriteProofError, _digest, _quote

FORMAT='soundbox-native-label-pilot-v1'
PROFILE=LABEL_FIELD_PROFILE
_REQUEST=frozenset(('operation_id','library_id','track_id','track_uuid','path','field',
                    'expected','value','timestamp','label_seed','label_pins'))
_COLUMNS=frozenset(('ID','Name','UUID','rb_data_status','rb_local_data_status','rb_local_deleted',
                    'rb_local_synced','usn','rb_local_usn','created_at','updated_at'))


def validate_request(request):
    if type(request) is not dict or set(request)!=_REQUEST or request.get('field')!='label':
        raise WriteProofError('Unknown independently scoped Label request')
    target={k:v for k,v in request.items() if k not in ('label_seed','label_pins')}
    target.update(field='title',artist_seed=None,artist_pins={});metadata.validate_request(target)
    text_plan._text(request['value']);text_plan._text(request['expected'],empty=True)
    if request['value']==request['expected']:raise WriteProofError('Label pilot requires its measured distinct replacement')
    seed=request['label_seed'];pins=request['label_pins']
    if (type(seed) is not dict or set(seed)!={'ID','UUID','timestamp'}
            or type(pins) is not dict or not 1<=len(pins)<=2):
        raise WriteProofError('Label pilot requires frozen identities and independent clocks')
    metadata._native_id(seed['ID']);text_plan._clock(seed['timestamp'])
    # Native Content.updated_at precedes Label.created_at in this protocol.
    # These are explicit independently frozen clocks, not Album clock ordering.
    if request['timestamp']>=seed['timestamp']:
        raise WriteProofError('Label requires its measured later entity clock')
    if not _uuid(seed['UUID']):raise WriteProofError('Invalid Label seed UUID')
    for identity,uuid in pins.items():
        metadata._native_id(identity)
        if not _uuid(uuid):raise WriteProofError('Invalid Label UUID pin')
    if len(set(pins.values()))!=len(pins) or pins.get(seed['ID'])!=seed['UUID']:
        raise WriteProofError('Label seed/pins conflict')
    return request


def snapshot(conn,request):
    validate_request(request);pins=request['label_pins']
    slots=','.join('?' for _ in pins)
    labels=metadata._rows(conn,'djmdLabel',
        ' WHERE Name=? OR ID IN ('+slots+') OR UUID IN ('+slots+') ORDER BY ID LIMIT 9',
        (request['value'],*pins,*pins.values()))
    if len(labels)>8:raise ConflictError('Label lookup exceeds its bounded pilot profile')
    references={}
    for identity in sorted(set(pins)|{row['ID'] for row in labels}):
        count=conn.execute('SELECT count(*) FROM djmdContent WHERE LabelID=?',(identity,)).fetchone()[0]
        if count:references[identity]=count
    return dict(target=metadata._one(conn,'djmdContent',request['track_id']),
        counter=metadata._one(conn,'agentRegistry','localUpdateCount'),labels=labels,references=references,
        name_matches=[r['ID'] for r in labels if r['Name']==request['value']],
        uuid_matches={identity:[r['ID'] for r in labels if r['UUID']==uuid] for identity,uuid in pins.items()})


def value(snapshot,field):
    if field!='label':raise WriteProofError('Label pilot has no other field API')
    identity=snapshot['target']['LabelID']
    if not identity:return ''
    matches=[r for r in snapshot['labels'] if r['ID']==identity]
    if len(matches)!=1:raise ConflictError('Selected Label identity is unavailable')
    return matches[0]['Name']


def plan(snapshot,request,*,profile=PROFILE):
    validate_request(request)
    if profile!=PROFILE:raise WriteProofError('Unmeasured Label-field protocol')
    target=snapshot['target'];counter=snapshot['counter']
    if (not target or target['UUID']!=request['track_uuid'] or target['FolderPath']!=request['path']
            or value(snapshot,'label')!=request['expected']):
        raise ConflictError('Label pilot target or expected value changed')
    count=counter['int_1']
    if (type(count) is not int or not 0<=count<=2**31-5 or not _local(target,count)
            or type(target.get('Analysed')) is not int or target['Analysed']!=0
            or target.get('TrackInfoUpdated') is None):
        raise WriteProofError('Label pilot requires its measured bare local row/revision/counter')
    revision=text_plan._revision(target['TrackInfoUpdated'],expanded=True)
    seed=request['label_seed'];pins=request['label_pins'];old_id=target['LabelID']
    if (snapshot['name_matches'] or any(r['ID']==seed['ID'] for r in snapshot['labels'])
            or snapshot['uuid_matches'][seed['ID']] or snapshot['references'].get(seed['ID'])):
        raise ConflictError('Label replacement collides with an existing name, ID, UUID or reference')
    old=None
    if old_id is None:
        if request['expected']!='' or set(pins)!={seed['ID']}:
            raise ConflictError('Label creation requires its exact NULL predecessor and one seed pin')
    else:
        if not old_id or set(pins)!={seed['ID'],old_id}:
            raise ConflictError('Label pins differ from the exact selected predecessor')
        old=next((r for r in snapshot['labels'] if r['ID']==old_id),None)
        if (not old or old['UUID']!=pins[old_id] or snapshot['uuid_matches'][old_id]!=[old_id]
                or snapshot['references'].get(old_id)!=1):
            raise ConflictError('Old Label is shared, missing or has an ambiguous identity')
        if set(old)!=_COLUMNS or not _local(old,count):
            raise WriteProofError('Old Label is outside the measured local replacement profile')
    increment=4 if old is not None else 3
    created=dict(ID=seed['ID'],Name=request['value'],UUID=seed['UUID'],rb_data_status=0,
        rb_local_data_status=0,rb_local_deleted=0,rb_local_synced=0,usn=None,rb_local_usn=count+1,
        created_at=seed['timestamp'],updated_at=seed['timestamp'])
    changed=dict(target,LabelID=seed['ID'],TrackInfoUpdated=str(revision+1),rb_local_usn=count+increment,updated_at=request['timestamp'])
    changed_counter=dict(counter,int_1=count+increment)
    changes=[dict(table='djmdLabel',key=created['ID'],before=None,after=created)]
    if old is not None:changes.append(dict(table='djmdLabel',key=old_id,before=old,after=None))
    changes += [dict(table='djmdContent',key=target['ID'],before=target,after=changed),
        dict(table='agentRegistry',key='localUpdateCount',before=counter,after=changed_counter)]
    after=deepcopy(snapshot);after.update(target=changed,counter=changed_counter)
    after['labels']=sorted([r for r in after['labels'] if r['ID']!=old_id]+[created],key=lambda r:r['ID'])
    if old is not None:after['references'].pop(old_id)
    after['references'][created['ID']]=1
    after['name_matches']=[created['ID']]
    after['uuid_matches']={identity:([identity] if identity==created['ID'] else []) for identity in pins}
    return changes,after


def _authorizer(action,table,column,database,trigger):
    if action in (sqlite3.SQLITE_INSERT,sqlite3.SQLITE_UPDATE,sqlite3.SQLITE_DELETE):
        if trigger or database!='main':return sqlite3.SQLITE_DENY
        if table=='djmdLabel' and action in (sqlite3.SQLITE_INSERT,sqlite3.SQLITE_DELETE):return sqlite3.SQLITE_OK
        if table=='djmdContent' and action==sqlite3.SQLITE_UPDATE and column in (
                'LabelID','TrackInfoUpdated','rb_local_usn','updated_at'):return sqlite3.SQLITE_OK
        if table=='agentRegistry' and action==sqlite3.SQLITE_UPDATE and column=='int_1':return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_READ,sqlite3.SQLITE_SELECT,sqlite3.SQLITE_TRANSACTION,
        sqlite3.SQLITE_FUNCTION,sqlite3.SQLITE_SAVEPOINT,sqlite3.SQLITE_RECURSIVE) else sqlite3.SQLITE_DENY


def apply_rows(conn,changes,field,*,profile=PROFILE):
    if field!='label' or profile!=PROFILE:raise WriteProofError('Label SQL exceeds its independent scope')
    conn.set_authorizer(_authorizer)
    try:
        for change in changes:
            table,key=change['table'],change['key'];before,after=change['before'],change['after']
            if metadata._one(conn,table,key)!=before:raise ConflictError('Label row changed before save')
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


class SourceLabelPilotStore(SourceMetadataPilotStore):
    _format=FORMAT
    _snapshot_for=staticmethod(snapshot)
    _plan_for=staticmethod(plan)
    _value_for=staticmethod(value)
    _apply_rows=staticmethod(apply_rows)

    def _accepted(self):
        if (type(self.authority) is not MetadataPilotAuthority or self.authority.accepted is not True
                or self.authority.profile!=PROFILE or self.authority.application_version!=PILOT_VERSION
                or self.file_id!=self.authority.source_file_id or str(self.root)!=self.authority.recovery_root):
            raise WriteProofError('Label pilot lost its independently accepted exact binding')

    def _scope(self,request):
        self._accepted();validate_request(request)
        if (request['library_id']!=self.authority.library_id
                or dict(self.authority.request_hashes).get(request['operation_id'])!=_digest(request)):
            raise WriteProofError('Label request differs from its complete frozen approval')

    def _verify_saved_identity(self,current,after,request):
        identity=after['target']['LabelID'];old=next((r for r in after['labels'] if r['ID']==identity),None)
        new=next((r for r in current['labels'] if r['ID']==identity),None)
        if (current['target']['LabelID']!=identity or not old or not new or old['UUID']!=new['UUID']
                or new['rb_local_deleted']!=0 or current['uuid_matches'][identity]!=[identity]
                or current['name_matches']!=[identity]):
            raise RecoveryRequired('Saved Label identity changed; preserve its receipt')

    def _acknowledged(self,*args):raise RecoveryRequired('Label pilot cannot consume ordinary metadata ACK markers')
    def retirement_entry(self,request):raise WriteProofError('Label pilot is separate from desktop metadata ACK admission')

"""Independently measured scalar metadata pilots; no normal UI admission.

Only measured fields belong in the fixed protocol catalog. Raw native values
stay distinct from display strings, and new fields need their own references,
profile and validation rather than inheriting Year semantics.
"""
from copy import deepcopy
from datetime import date
import sqlite3

from . import native_metadata_plan as text_plan,rekordbox_metadata_store as metadata
from .rekordbox_album_pilot import _local
from .rekordbox_metadata_pilot import (
    MetadataPilotAuthority,PILOT_VERSION,SourceMetadataPilotStore,YEAR_FIELD_PROFILE,RELEASE_DATE_FIELD_PROFILE,
    COMMENTS_FIELD_PROFILE,PLAY_COUNT_FIELD_PROFILE,RATING_FIELD_PROFILE,COLOR_FIELD_PROFILE,
    HOT_CUE_AUTO_LOAD_FIELD_PROFILE,KEY_FIELD_PROFILE,LYRICIST_FIELD_PROFILE,
)
from .rekordbox_write import ConflictError,RecoveryRequired,WriteProofError,_digest,_quote

FORMAT='soundbox-native-scalar-pilot-v1'
_REQUEST=frozenset(('operation_id','library_id','track_id','track_uuid','path','field','expected','value','timestamp'))


def _year(value,*,expected=False):
    if type(value) is not int or not (0 if expected else 1)<=value<=9999:
        raise WriteProofError('Year pilot requires an exact native integer; clearing is unmeasured')


def _release_date(value,*,expected=False):
    # Native empty and NULL are different predecessors. Neither is admitted by
    # the complete-date replacement profile, and no display normalization runs.
    if type(value) is not str or len(value)!=10:
        raise WriteProofError('Release Date pilot requires a complete native calendar date')
    try:parsed=date.fromisoformat(value)
    except ValueError as exc:raise WriteProofError('Invalid native Release Date') from exc
    if parsed.isoformat()!=value:
        raise WriteProofError('Release Date pilot requires canonical YYYY-MM-DD')


def _comments(value,*,expected=False):
    if type(value) is not str:raise WriteProofError('Comments pilot requires exact native text')
    # Only the measured bare-local printable ASCII slice is admitted here.
    # Multiline/Unicode and clearing need their own native references.
    text_plan._text(value,empty=expected)


def _play_count(value,*,expected=False):
    if type(value) is not int or not (0 if expected else 1)<=value<=2:
        raise WriteProofError('DJ Play Count pilot admits only exact approved small integers; reset is unmeasured')


def _rating(value,*,expected=False):
    if type(value) is not int or not (0 if expected else 1)<=value<=5:
        raise WriteProofError('Rating pilot requires exact native star integers; clearing is unmeasured')


def _color_id(value,*,expected=False):
    if type(value) is not str or value not in tuple(str(x) for x in range(0 if expected else 1,9)):
        raise WriteProofError('Color pilot requires a native catalog ID string; clearing is unmeasured')


def _hot_cue_auto_load(value,*,expected=False):
    # Native Off is the empty string, not "off", NULL or a boolean.
    if type(value) is not str or value not in ('','on'):
        raise WriteProofError('Hot Cue Auto Load requires its exact native switch strings')


def _key_id(value,*,expected=False):
    if expected and type(value) is str and value=='0':return
    metadata._native_id(value)


def _lyricist(value,*,expected=False):
    if type(value) is not str:raise WriteProofError('Lyricist pilot requires exact native text')
    # This independently measured ASCII text field has no related artist row.
    text_plan._text(value,empty=expected)


# Column, independently admitted profile, native counter increment, raw validator.
_FIELDS={'year':('ReleaseYear',YEAR_FIELD_PROFILE,2,_year),
         'release_date':('ReleaseDate',RELEASE_DATE_FIELD_PROFILE,2,_release_date),
         'comments':('Commnt',COMMENTS_FIELD_PROFILE,2,_comments),
         'play_count':('DJPlayCount',PLAY_COUNT_FIELD_PROFILE,2,_play_count),
         'rating':('Rating',RATING_FIELD_PROFILE,2,_rating),
         'color':('ColorID',COLOR_FIELD_PROFILE,2,_color_id),
         'hot_cue_auto_load':('HotCueAutoLoad',HOT_CUE_AUTO_LOAD_FIELD_PROFILE,2,_hot_cue_auto_load),
         'key':('KeyID',KEY_FIELD_PROFILE,2,_key_id),
         'lyricist':('Lyricist',LYRICIST_FIELD_PROFILE,2,_lyricist)}
_CATALOG_TABLES={'color':'djmdColor','key':'djmdKey'}


def _field(field):
    if type(field) is not str or field not in _FIELDS:
        raise WriteProofError('This scalar field has no measured pilot protocol')
    return _FIELDS[field]


def validate_request(request):
    if type(request) is not dict or set(request)!=_REQUEST:raise WriteProofError('Unknown scalar pilot request')
    _column,_profile,_increment,validate=_field(request['field'])
    # Validate only the established target/operation/path/clock framing here.
    # Actual scalar types and values belong to their independently measured field.
    framing={**request,'field':'title','expected':'framing','value':'framing','artist_seed':None,'artist_pins':{}}
    metadata.validate_request(framing)
    validate(request['expected'],expected=True);validate(request['value'])
    if request['value']==request['expected']:raise WriteProofError('Scalar pilot requires its measured distinct value')
    return request


def snapshot(conn,request):
    validate_request(request)
    result=dict(target=metadata._one(conn,'djmdContent',request['track_id']),
                counter=metadata._one(conn,'agentRegistry','localUpdateCount'))
    table=_CATALOG_TABLES.get(request['field'])
    if table:
        ids=_catalog_ids(request)
        result['catalog']=metadata._rows(conn,table,' WHERE ID IN ('+','.join('?' for _ in ids)+') ORDER BY ID LIMIT 3',tuple(ids))
    return result


def _catalog_ids(request):return sorted({request['expected'],request['value']}-{'0'})


def _require_catalog(snapshot,request):
    rows=snapshot.get('catalog');ids=_catalog_ids(request)
    if (type(rows) is not list or len(rows)!=len(ids) or any(type(row) is not dict for row in rows)
            or [row.get('ID') for row in rows]!=ids):
        raise ConflictError('Selected native catalog identities are missing or ambiguous')
    if any(type(row.get('rb_local_deleted')) is not int or row['rb_local_deleted']!=0 for row in rows):
        raise WriteProofError('Selected native catalog rows must remain active')


def value(snapshot,field):return snapshot['target'][_field(field)[0]]


def plan(snapshot,request,*,profile=YEAR_FIELD_PROFILE):
    validate_request(request);column,required,increment,validate=_field(request['field'])
    if profile!=required:raise WriteProofError('Scalar request exceeds its independently measured profile')
    target=snapshot['target'];counter=snapshot['counter']
    if (not target or target['UUID']!=request['track_uuid'] or target['FolderPath']!=request['path']
            or value(snapshot,request['field'])!=request['expected']):
        raise ConflictError('Scalar pilot target/path/raw expected value changed')
    validate(target[column],expected=True);count=counter['int_1']
    if request['field'] in _CATALOG_TABLES:_require_catalog(snapshot,request)
    if (type(count) is not int or not 0<=count<2**31-increment or not _local(target,count)
            or type(target.get('Analysed')) is not int or target['Analysed']!=0
            or target.get('TrackInfoUpdated') is None):
        raise WriteProofError('Scalar pilot requires its measured bare local row/revision/counter')
    revision=text_plan._revision(target['TrackInfoUpdated'],expanded=True)
    changed=dict(target,**{column:request['value']},TrackInfoUpdated=str(revision+1),
                 rb_local_usn=count+increment,updated_at=request['timestamp'])
    updated=dict(counter,int_1=count+increment)
    changes=[dict(table='djmdContent',key=target['ID'],before=target,after=changed),
             dict(table='agentRegistry',key='localUpdateCount',before=counter,after=updated)]
    after=deepcopy(snapshot);after.update(target=changed,counter=updated)
    return changes,after


def _authorizer(action,table,column,database,trigger,*,field):
    if action in (sqlite3.SQLITE_INSERT,sqlite3.SQLITE_UPDATE,sqlite3.SQLITE_DELETE):
        if trigger or database!='main' or action!=sqlite3.SQLITE_UPDATE:return sqlite3.SQLITE_DENY
        if table=='djmdContent' and column in (_field(field)[0],'TrackInfoUpdated','rb_local_usn','updated_at'):
            return sqlite3.SQLITE_OK
        if table=='agentRegistry' and column=='int_1':return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_READ,sqlite3.SQLITE_SELECT,sqlite3.SQLITE_TRANSACTION,
        sqlite3.SQLITE_FUNCTION,sqlite3.SQLITE_SAVEPOINT,sqlite3.SQLITE_RECURSIVE) else sqlite3.SQLITE_DENY


def apply_rows(conn,changes,field,*,profile=YEAR_FIELD_PROFILE):
    if _field(field)[1]!=profile:raise WriteProofError('Scalar SQL exceeds its independent field/profile')
    conn.set_authorizer(lambda *args:_authorizer(*args,field=field))
    try:
        for change in changes:
            table,key=change['table'],change['key'];before,after=change['before'],change['after']
            if not before or not after or metadata._one(conn,table,key)!=before:
                raise ConflictError('Scalar row changed before its exact update')
            columns=[c for c in after if after[c]!=before[c]];pk='registry_id' if table=='agentRegistry' else 'ID'
            conn.execute('UPDATE '+_quote(table)+' SET '+','.join(_quote(c)+'=?' for c in columns)
                         +' WHERE '+_quote(pk)+'=?',(*[after[c] for c in columns],key))
    finally:conn.set_authorizer(None)


class SourceScalarPilotStore(SourceMetadataPilotStore):
    _format=FORMAT
    _snapshot_for=staticmethod(snapshot)
    _plan_for=staticmethod(plan)
    _value_for=staticmethod(value)
    _apply_rows=staticmethod(apply_rows)

    def _accepted(self):
        if (type(self.authority) is not MetadataPilotAuthority or self.authority.accepted is not True
                or self.authority.profile not in {spec[1] for spec in _FIELDS.values()}
                or self.authority.application_version!=PILOT_VERSION or self.file_id!=self.authority.source_file_id
                or str(self.root)!=self.authority.recovery_root):
            raise WriteProofError('Scalar pilot lost its independently accepted exact binding')

    def _scope(self,request):
        self._accepted();validate_request(request)
        if (request['library_id']!=self.authority.library_id or _field(request['field'])[1]!=self.authority.profile
                or dict(self.authority.request_hashes).get(request['operation_id'])!=_digest(request)):
            raise WriteProofError('Scalar request differs from its complete frozen approval')

    def _verify_saved_identity(self,current,after,request):
        # Catalog selections carry their complete related rows in the receipt.
        # Other scalar profiles retain their original two-key snapshot format.
        if request['field'] in _CATALOG_TABLES and current.get('catalog')!=after.get('catalog'):
            raise RecoveryRequired('Selected native catalog identity changed; preserve its receipt')

    def _acknowledged(self,*args):raise RecoveryRequired('Scalar pilot cannot consume ordinary metadata ACK markers')
    def retirement_entry(self,request):raise WriteProofError('Scalar pilot is separate from desktop metadata ACK admission')

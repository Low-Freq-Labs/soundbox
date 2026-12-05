"""Bounded analysed105 switch protocol, separate from historical scalar pilots.

The reference proves two directed scalar windows. Additional local WAV/service/
album restrictions conservatively bound generated source routing; they do not
activate an authority or establish a broader native eligibility envelope.
"""
from copy import deepcopy
import sqlite3

from . import native_metadata_plan, rekordbox_metadata_store as metadata
from .rekordbox_write import ConflictError, WriteProofError, _digest, _quote

PROFILE = 'rekordbox-6.8.8.0308-local-analysed105-hot-cue-auto-load-v1'
REQUEST_FORMAT = 'soundbox-native-metadata-field-request-v2'
FIELD = 'hot_cue_auto_load'
COLUMN = 'HotCueAutoLoad'
_REQUEST = frozenset(('operation_id', 'library_id', 'track_id', 'track_uuid',
                      'path', 'field', 'expected', 'value', 'timestamp'))
_UPDATES = frozenset((COLUMN, 'TrackInfoUpdated', 'rb_local_usn', 'updated_at'))
_ZERO_FLAGS = ('rb_data_status', 'rb_local_data_status', 'rb_local_deleted', 'rb_local_synced')
ELIGIBILITY_COLUMNS = ('Analysed', 'FileType', 'ServiceID', 'ContentLink',
                       'AlbumID', 'usn', 'DeliveryControl', *_ZERO_FLAGS, COLUMN)


def validate_value(value):
    if type(value) is not str or value not in ('on', '', 'ON'):
        raise WriteProofError('Analysed Hot Cue Auto Load requires an exact observed raw switch')


def validate_transition(expected, value, *, allow_noop=False):
    validate_value(expected)
    validate_value(value)
    if allow_noop and expected == value:
        return
    if (expected, value) not in (('on', ''), ('', 'ON')):
        raise WriteProofError('This analysed Hot Cue Auto Load direction is unmeasured')


def encode_switch(editor_value, raw_predecessor):
    validate_value(raw_predecessor)
    if type(editor_value) is not str or editor_value not in ('On', 'Off'):
        raise WriteProofError('Invalid Hot Cue Auto Load display value')
    value = '' if editor_value == 'Off' else raw_predecessor if raw_predecessor else 'ON'
    validate_transition(raw_predecessor, value, allow_noop=True)
    return value


def validate_eligibility(target):
    """Require actual prepared/live cells; missing cells never become defaults."""
    if type(target) is not dict:
        raise WriteProofError('Analysed Hot Cue Auto Load eligibility is unavailable')
    required = dict(Analysed=105, FileType=11, ServiceID=0, ContentLink=14,
                    **dict.fromkeys(_ZERO_FLAGS, 0))
    if any(type(target.get(key)) is not int or target[key] != value for key, value in required.items()):
        raise WriteProofError('Analysed Hot Cue Auto Load requires its bounded local WAV row')
    if ('usn' not in target or target['usn'] is not None or 'AlbumID' not in target
            or target['AlbumID'] is not None and (type(target['AlbumID']) is not str or target['AlbumID'] != '')
            or type(target.get('DeliveryControl')) is not str or target['DeliveryControl'] != 'on'):
        raise WriteProofError('Analysed Hot Cue Auto Load exceeds its local service/album/Publish envelope')
    validate_value(target.get(COLUMN))


def validate_request(request):
    if type(request) is not dict or set(request) != _REQUEST or request['field'] != FIELD:
        raise WriteProofError('Unknown analysed Hot Cue Auto Load protocol request')
    framing = dict(request, field='title', expected='framing', value='framing', artist_seed=None, artist_pins={})
    metadata.validate_request(framing)
    validate_transition(request['expected'], request['value'])
    return request


def snapshot(conn, request):
    validate_request(request)
    return dict(target=metadata._one(conn, 'djmdContent', request['track_id']),
                counter=metadata._one(conn, 'agentRegistry', 'localUpdateCount'))


def value(snapshot, field):
    if field != FIELD:
        raise WriteProofError('Analysed Hot Cue Auto Load has no other field API')
    return snapshot['target'][COLUMN]


def plan(snapshot, request, *, profile):
    if profile != PROFILE:
        raise WriteProofError('Unmeasured analysed Hot Cue Auto Load profile')
    validate_request(request)
    target = snapshot['target']
    counter = snapshot['counter']
    if (not target or any(type(target.get(key)) is not str or target[key] != request[request_key]
            for key, request_key in (('ID', 'track_id'), ('UUID', 'track_uuid'), ('FolderPath', 'path')))
            or type(target.get(COLUMN)) is not str or target[COLUMN] != request['expected']):
        raise ConflictError('Analysed Hot Cue Auto Load target or raw predecessor changed')
    validate_eligibility(target)
    count = counter['int_1']
    if (type(count) is not int or not 0 < count < 2**31 - 2
            or type(target.get('rb_local_usn')) is not int or not 0 <= target['rb_local_usn'] <= count
            or type(target.get('TrackInfoUpdated')) is not str):
        raise WriteProofError('Analysed Hot Cue Auto Load requires exact local counter/revision facts')
    revision = native_metadata_plan._revision(target['TrackInfoUpdated'], expanded=True)
    if str(revision) != target['TrackInfoUpdated']:
        raise WriteProofError('Analysed Hot Cue Auto Load requires a canonical revision string')
    changed = dict(target, HotCueAutoLoad=request['value'], TrackInfoUpdated=str(revision + 1),
                   rb_local_usn=count + 2, updated_at=request['timestamp'])
    updated_counter = dict(counter, int_1=count + 2)
    changes = [dict(table='djmdContent', key=target['ID'], before=target, after=changed),
               dict(table='agentRegistry', key='localUpdateCount', before=counter, after=updated_counter)]
    after = deepcopy(snapshot)
    after.update(target=changed, counter=updated_counter)
    return changes, after


def _authorizer(action, table, column, database, trigger):
    if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
        if action != sqlite3.SQLITE_UPDATE or database != 'main' or trigger:
            return sqlite3.SQLITE_DENY
        if table == 'djmdContent' and column in _UPDATES:
            return sqlite3.SQLITE_OK
        if table == 'agentRegistry' and column == 'int_1':
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_READ, sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_SAVEPOINT,
        sqlite3.SQLITE_RECURSIVE) else sqlite3.SQLITE_DENY


def apply_rows(conn, changes, field, *, profile):
    if field != FIELD or profile != PROFILE:
        raise WriteProofError('Analysed switch SQL exceeds its exact field/profile')
    conn.set_authorizer(_authorizer)
    try:
        for change in changes:
            table, key = change['table'], change['key']
            before, after = change['before'], change['after']
            if not before or not after or _digest(metadata._one(conn, table, key)) != _digest(before):
                raise ConflictError('Analysed switch row changed before its exact update')
            columns = [name for name in after if _digest(after[name]) != _digest(before[name])]
            primary_key = 'registry_id' if table == 'agentRegistry' else 'ID'
            conn.execute('UPDATE ' + _quote(table) + ' SET ' + ','.join(_quote(name) + '=?' for name in columns)
                         + ' WHERE ' + _quote(primary_key) + '=?', (*[after[name] for name in columns], key))
    finally:
        conn.set_authorizer(None)

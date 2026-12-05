"""Ordinary local metadata scalars, separate from frozen pilot protocols.

The native setters share the selected-cell/revision/local-counter SQL law.
This parameterized candidate preserves analysed data and local sync history;
it grants no library authority or new native UI/reopen acceptance.
"""
from copy import deepcopy
import sqlite3

from . import native_metadata_plan, rekordbox_metadata_store as metadata
from .rekordbox_write import ConflictError, WriteProofError, _digest, _quote

PROFILE = 'rekordbox-6.8.8.0308-ordinary-local-scalar-v1'
REQUEST_FORMAT = 'soundbox-native-ordinary-scalar-request-v1'
FIELDS = ('year', 'comments', 'rating', 'color', 'key')
COLUMNS = dict(year='ReleaseYear', comments='Commnt', rating='Rating',
               color='ColorID', key='KeyID')
CATALOG_TABLES = {'color': 'djmdColor', 'key': 'djmdKey'}
ELIGIBILITY_COLUMNS = ('Analysed', 'rb_data_status', 'rb_local_data_status',
                       'rb_local_deleted', 'rb_local_synced', 'usn')
_REQUEST = frozenset(('operation_id', 'library_id', 'track_id', 'track_uuid',
                      'path', 'field', 'expected', 'value', 'timestamp'))


def validate_value(field, value, *, expected=False):
    if field not in FIELDS:
        raise WriteProofError('This field has no ordinary scalar profile')
    if field == 'comments':
        if expected and value is None:
            return
        maximum = 4096 if expected else 255
        if (type(value) is not str or len(value) > maximum or '\0' in value
                or any(0xD800 <= ord(character) <= 0xDFFF for character in value)):
            raise WriteProofError('Comments require bounded exact Unicode text')
    elif field in ('year', 'rating'):
        maximum = 9999 if field == 'year' else 5
        if type(value) is not int or not 0 <= value <= maximum:
            raise WriteProofError('Ordinary metadata requires an exact bounded native integer')
    elif field == 'color':
        if type(value) is not str or value not in tuple(str(index) for index in range(9)):
            raise WriteProofError('Color requires an exact native catalog ID or zero sentinel')
    elif type(value) is not str or value != '0':
        metadata._native_id(value)


def validate_eligibility(target):
    """Validate actual cells without turning missing observations into defaults."""
    if (type(target) is not dict or type(target.get('Analysed')) is not int
            or target['Analysed'] not in (0, 105)
            or any(type(target.get(key)) is not int or target[key] != 0 for key in
                   ('rb_data_status', 'rb_local_data_status', 'rb_local_deleted'))
            or type(target.get('rb_local_synced')) is not int
            or target['rb_local_synced'] not in (0, 1)
            or 'usn' not in target or target['usn'] is not None):
        raise WriteProofError('Ordinary scalar metadata requires its active local source row')


def validate_request(request):
    if type(request) is not dict or set(request) != _REQUEST or request['field'] not in FIELDS:
        raise WriteProofError('Unknown ordinary scalar request')
    framing = dict(request, field='title', expected='framing', value='framing',
                   artist_seed=None, artist_pins={})
    metadata.validate_request(framing)
    validate_value(request['field'], request['expected'], expected=True)
    validate_value(request['field'], request['value'])
    if type(request['expected']) is type(request['value']) and request['expected'] == request['value']:
        raise WriteProofError('Unchanged ordinary metadata requires readback acknowledgement')
    return request


def catalog_ids(request):
    return sorted({request['expected'], request['value']} - {'0'})


def require_catalog(snapshot, request):
    ids = catalog_ids(request)
    rows = snapshot.get('catalog')
    if (type(rows) is not list or len(rows) != len(ids)
            or any(type(row) is not dict for row in rows)
            or [row.get('ID') for row in rows] != ids
            or any(type(row.get('rb_local_deleted')) is not int
                   or row['rb_local_deleted'] != 0 for row in rows)):
        raise ConflictError('Selected native catalog rows are missing, inactive or ambiguous')


def snapshot(conn, request):
    validate_request(request)
    result = dict(target=metadata._one(conn, 'djmdContent', request['track_id']),
                  counter=metadata._one(conn, 'agentRegistry', 'localUpdateCount'))
    table = CATALOG_TABLES.get(request['field'])
    if table:
        ids = catalog_ids(request)
        result['catalog'] = metadata._rows(conn, table,
            ' WHERE ID IN (' + ','.join('?' for _ in ids) + ') ORDER BY ID LIMIT 3', tuple(ids)) if ids else []
    return result


def value(observation, field):
    if field not in FIELDS:
        raise WriteProofError('This field has no ordinary scalar value')
    return observation['target'][COLUMNS[field]]


def plan(observation, request, *, profile):
    if profile != PROFILE:
        raise WriteProofError('Ordinary scalar planning requires its explicit profile')
    validate_request(request)
    target = observation['target']
    counter = observation['counter']
    if (not target or any(type(target.get(column)) is not str or target[column] != request[key]
            for column, key in (('ID', 'track_id'), ('UUID', 'track_uuid'), ('FolderPath', 'path')))
            or type(value(observation, request['field'])) is not type(request['expected'])
            or value(observation, request['field']) != request['expected']):
        raise ConflictError('Ordinary scalar source identity or raw predecessor changed')
    validate_eligibility(target)
    count = counter['int_1']
    if (counter.get('registry_id') != 'localUpdateCount'
            or type(count) is not int or not 0 <= count < 2**31 - 2
            or type(target.get('rb_local_usn')) is not int
            or not 0 <= target['rb_local_usn'] <= count or 'TrackInfoUpdated' not in target):
        raise WriteProofError('Ordinary metadata requires exact bounded counter/revision facts')
    revision = native_metadata_plan._revision(target['TrackInfoUpdated'], expanded=True)
    if request['field'] in CATALOG_TABLES:
        require_catalog(observation, request)
    changed = dict(target, **{COLUMNS[request['field']]: request['value']},
                   TrackInfoUpdated=str(revision + 1), rb_local_usn=count + 2,
                   updated_at=request['timestamp'])
    changed_counter = dict(counter, int_1=count + 2)
    changes = [dict(table='djmdContent', key=target['ID'], before=target, after=changed),
               dict(table='agentRegistry', key='localUpdateCount', before=counter, after=changed_counter)]
    after = deepcopy(observation)
    after.update(target=changed, counter=changed_counter)
    return changes, after


def _authorizer(action, table, column, database, trigger, *, field):
    if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
        if action != sqlite3.SQLITE_UPDATE or database != 'main' or trigger:
            return sqlite3.SQLITE_DENY
        if table == 'djmdContent' and column in (COLUMNS[field], 'TrackInfoUpdated', 'rb_local_usn', 'updated_at'):
            return sqlite3.SQLITE_OK
        if table == 'agentRegistry' and column == 'int_1':
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_READ, sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_SAVEPOINT,
        sqlite3.SQLITE_RECURSIVE) else sqlite3.SQLITE_DENY


def apply_rows(conn, changes, field, *, profile):
    if profile != PROFILE or field not in FIELDS:
        raise WriteProofError('Ordinary scalar SQL requires its exact field/profile')
    conn.set_authorizer(lambda *args: _authorizer(*args, field=field))
    try:
        for change in changes:
            table = change['table']
            key = change['key']
            before = change['before']
            after = change['after']
            if not before or not after or _digest(metadata._one(conn, table, key)) != _digest(before):
                raise ConflictError('Ordinary scalar row changed before its exact update')
            columns = [column for column in after
                       if type(after[column]) is not type(before[column]) or after[column] != before[column]]
            primary_key = 'registry_id' if table == 'agentRegistry' else 'ID'
            conn.execute('UPDATE ' + _quote(table) + ' SET '
                + ','.join(_quote(column) + '=?' for column in columns)
                + ' WHERE ' + _quote(primary_key) + '=?', (*[after[column] for column in columns], key))
    finally:
        conn.set_authorizer(None)

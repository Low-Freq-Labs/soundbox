"""Ordinary Album/Genre/Label identity changes on the existing metadata lane.

Retained field-specific creation/cleanup laws combine with the accepted common
Content bookkeeping law. Old pilot protocols stay independent. Shared/synced or
nontrivial predecessors survive unchanged; no name-only rename is performed.
"""
from copy import deepcopy
import sqlite3
from uuid import UUID

from . import native_metadata_plan as text
from . import rekordbox_metadata_store as metadata
from . import rekordbox_ordinary_scalar as scalar
from .rekordbox_write import ConflictError, WriteProofError, _digest, _quote

PROFILE = 'rekordbox-6-ordinary-local-related-v1'
REQUEST_FORMAT = 'soundbox-native-ordinary-related-request-v1'
FIELDS = ('album', 'genre', 'label')
COLUMNS = dict(album='AlbumID', genre='GenreID', label='LabelID')
TABLES = dict(album='djmdAlbum', genre='djmdGenre', label='djmdLabel')
ROWS = dict(album='albums', genre='genres', label='labels')
CLEAR = dict(album='', genre='0', label='0')
ELIGIBILITY_COLUMNS = scalar.ELIGIBILITY_COLUMNS
_BASE = frozenset(('operation_id', 'library_id', 'track_id', 'track_uuid', 'path',
                   'field', 'expected', 'raw_expected', 'value', 'timestamp'))
_REQUEST = _BASE | {'related_action', 'related_id', 'related_seed',
                    'related_pins', 'related_expected'}
_ENTITY_COLUMNS = frozenset(('ID', 'Name', 'UUID', 'rb_data_status',
    'rb_local_data_status', 'rb_local_deleted', 'rb_local_synced', 'usn',
    'rb_local_usn', 'created_at', 'updated_at'))
_ALBUM_COLUMNS = _ENTITY_COLUMNS | {'AlbumArtistID', 'ImagePath', 'Compilation', 'SearchStr'}


def _uuid(value):
    try:
        return type(value) is str and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def empty_raw(field, raw):
    if field not in FIELDS:
        raise WriteProofError('Unknown ordinary related field')
    return raw is None or type(raw) is str and raw in (('',) if field == 'album' else ('', '0'))


def validate_value(field, value, *, expected=False):
    if field not in FIELDS:
        raise WriteProofError('Unknown ordinary related field')
    text._text(value, empty=True, unicode=True)


def validate_predecessor(field, expected, raw):
    validate_value(field, expected, expected=True)
    if empty_raw(field, raw):
        if expected != '':
            raise WriteProofError('Empty related raw identity differs from its captured name')
    else:
        metadata._native_id(raw)
        if not expected:
            raise WriteProofError('A nonempty related identity needs its exact captured name')


def validate_eligibility(target):
    scalar.validate_eligibility(target)


def _base(request):
    if type(request) is not dict or not _BASE <= set(request) or request['field'] not in FIELDS:
        raise WriteProofError('Unknown ordinary related request')
    framing = {key: request[key] for key in _BASE - {'raw_expected'}}
    framing.update(field='title', expected='framing', value='framing', artist_seed=None, artist_pins={})
    metadata.validate_request(framing)
    validate_predecessor(request['field'], request['expected'], request['raw_expected'])
    validate_value(request['field'], request['value'])
    if request['value'] == request['expected']:
        raise WriteProofError('Unchanged related metadata needs readback acknowledgement')


def validate_request(request):
    _base(request)
    if set(request) != _REQUEST or request['related_action'] not in ('create', 'reuse', 'clear'):
        raise WriteProofError('Unknown ordinary related identity framing')
    field = request['field']
    pins = request['related_pins']
    if (type(pins) is not dict or len(pins) > 2
            or len(set(pins.values())) != len(pins)):
        raise WriteProofError('Ordinary related identities need bounded unique UUID pins')
    for identity, uuid in pins.items():
        metadata._native_id(identity)
        if not _uuid(uuid):
            raise WriteProofError('Invalid ordinary related UUID pin')
    if not empty_raw(field, request['raw_expected']) and request['raw_expected'] not in pins:
        raise WriteProofError('The related predecessor lost its exact UUID pin')
    seed = request['related_seed']
    if request['related_action'] == 'clear':
        if request['value'] != '' or request['related_id'] != CLEAR[field] or seed is not None:
            raise WriteProofError('Related clearing lost its field-specific raw sentinel')
    else:
        metadata._native_id(request['related_id'])
        if not request['value'] or request['related_id'] not in pins:
            raise WriteProofError('Related assignment needs its captured identity and name')
        if request['related_action'] == 'reuse':
            if seed is not None:
                raise WriteProofError('Existing related identity cannot consume a new seed')
        else:
            if (type(seed) is not dict or set(seed) != {'ID', 'UUID', 'created_at', 'updated_at'}
                    or seed['ID'] != request['related_id'] or pins.get(seed['ID']) != seed['UUID']
                    or not _uuid(seed['UUID']) or UUID(seed['UUID']).version != 4):
                raise WriteProofError('Related creation requires its exact identity and clocks')
            text._clock(seed['created_at'])
            text._clock(seed['updated_at'])
            if (seed['created_at'] != seed['updated_at']
                    or field == 'album' and seed['updated_at'] > request['timestamp']
                    or field != 'album' and seed['created_at'] < request['timestamp']):
                raise WriteProofError('Related creation clocks exceed the field-specific native order')
    frozen = request['related_expected']
    if (type(frozen) is not dict or set(frozen) != {'rows', 'references', 'name_matches', 'uuid_matches'}
            or type(frozen['rows']) is not list or len(frozen['rows']) > 8
            or any(type(row) is not dict for row in frozen['rows'])
            or type(frozen['references']) is not dict or type(frozen['name_matches']) is not list
            or type(frozen['uuid_matches']) is not dict):
        raise WriteProofError('Related capture needs its complete bounded row/reference inventory')
    _digest(frozen)
    return request


def _inventory(observation, field):
    return dict(rows=observation[ROWS[field]], references=observation['references'],
                name_matches=observation['name_matches'], uuid_matches=observation['uuid_matches'])


def project_album_bookkeeping(observation, changes):
    """Copy one exact preceding Artist Album update without touching SQL.

    Artist bookkeeping retains the Album identity/name and Content references.
    Only its approved metadata cells may enter a later Album-field inventory.
    """
    if type(changes) not in (tuple, list) or len(changes) > 1:
        raise WriteProofError('The Artist/Album dependency exceeds its single-row scope')
    result = deepcopy(observation)
    for change in changes:
        if (type(change) is not dict or set(change) != {'table', 'key', 'before', 'after'}
                or change['table'] != 'djmdAlbum' or type(change['before']) is not dict
                or type(change['after']) is not dict):
            raise WriteProofError('Artist dependency must be an existing Album-row update')
        before, after = change['before'], change['after']
        if (set(before) != set(after) or before.get('ID') != change['key']
                or any(type(before.get(key)) is not type(after.get(key)) or before.get(key) != after.get(key)
                       for key in ('ID', 'UUID', 'Name'))):
            raise ConflictError('Artist bookkeeping changed the Album identity or name')
        changed = {key for key in before if type(before[key]) is not type(after[key]) or before[key] != after[key]}
        if changed - {'AlbumArtistID', 'Compilation', 'rb_local_usn', 'updated_at'}:
            raise WriteProofError('Artist bookkeeping exceeds its approved Album cells')
        matches = [at for at, row in enumerate(result['albums']) if row['ID'] == change['key']]
        if len(matches) != 1 or _digest(result['albums'][matches[0]]) != _digest(before):
            raise ConflictError('The preceding Artist Album row differs from the captured Album inventory')
        result['albums'][matches[0]] = deepcopy(after)
    return result


def _snapshot(conn, request):
    field = request['field']
    pins = request['related_pins']
    ids = tuple(pins)
    uuids = tuple(pins.values())
    where = ' WHERE Name=?'
    arguments = (request['value'],)
    if ids:
        where += ' OR ID IN (' + ','.join('?' for _ in ids) + ') OR UUID IN (' + ','.join('?' for _ in uuids) + ')'
        arguments += (*ids, *uuids)
    rows = metadata._rows(conn, TABLES[field], where + ' ORDER BY ID LIMIT 9', arguments)
    if len(rows) > 8:
        raise ConflictError('Related lookup exceeds its bounded identity profile')
    references = {}
    for identity in sorted(set(pins) | {row['ID'] for row in rows}):
        references[identity] = conn.execute('SELECT count(*) FROM djmdContent WHERE '
            + _quote(COLUMNS[field]) + '=?', (identity,)).fetchone()[0]
    return dict(target=metadata._one(conn, 'djmdContent', request['track_id']),
        counter=metadata._one(conn, 'agentRegistry', 'localUpdateCount'),
        **{ROWS[field]: rows}, references=references,
        name_matches=[row['ID'] for row in rows if row['Name'] == request['value']
                      and type(row.get('rb_local_deleted')) is int and row['rb_local_deleted'] == 0],
        uuid_matches={identity: [row['ID'] for row in rows if row['UUID'] == uuid]
                      for identity, uuid in pins.items()})


def snapshot(conn, request):
    validate_request(request)
    return _snapshot(conn, request)


def value(observation, field):
    raw = observation['target'][COLUMNS[field]]
    if empty_raw(field, raw):
        return ''
    matches = [row for row in observation[ROWS[field]] if row['ID'] == raw]
    if len(matches) != 1:
        raise ConflictError('The selected related identity is unavailable')
    return matches[0]['Name']


def capture_request(conn, base_request, *, seed, album_bookkeeping=()):
    """Freeze identity selection using only the caller's owned native connection."""
    _base(base_request)
    field = base_request['field']
    request = deepcopy(base_request)
    pins = {}
    raw = request['raw_expected']
    if not empty_raw(field, raw):
        old = metadata._one(conn, TABLES[field], raw)
        if (not old or old['Name'] != request['expected'] or not _uuid(old['UUID'])
                or type(old.get('rb_local_deleted')) is not int or old['rb_local_deleted'] != 0):
            raise ConflictError('The related predecessor changed before capture')
        pins[raw] = old['UUID']
    matches = metadata._rows(conn, TABLES[field],
        ' WHERE Name=? AND rb_local_deleted=0 ORDER BY ID LIMIT 3', (request['value'],))
    if len(matches) > 1:
        raise ConflictError('The desired related name has ambiguous active identities')
    if not request['value']:
        if field != 'album' and matches:
            raise ConflictError('Empty-name native related identity prevents exact clearing')
        action, identity, selected_seed = 'clear', CLEAR[field], None
    elif matches:
        selected = matches[0]
        if not _uuid(selected['UUID']):
            raise ConflictError('The desired related identity has an invalid UUID')
        action, identity, selected_seed = 'reuse', selected['ID'], None
        pins[identity] = selected['UUID']
    else:
        action, identity, selected_seed = 'create', seed['ID'], deepcopy(seed)
        pins[identity] = seed['UUID']
    request.update(related_action=action, related_id=identity, related_seed=selected_seed,
                   related_pins=pins)
    observation = _snapshot(conn, request)
    if album_bookkeeping:
        if field != 'album':
            raise WriteProofError('Only Album can consume the preceding Artist bookkeeping')
        observation = project_album_bookkeeping(observation, album_bookkeeping)
    request['related_expected'] = deepcopy(_inventory(observation, field))
    validate_request(request)
    return request


def result_raw(request):
    validate_request(request)
    return request['related_id']


def result_uuid(request):
    validate_request(request)
    return None if request['related_action'] == 'clear' else request['related_pins'][request['related_id']]


def _can_remove(row, references, field, count):
    columns = _ALBUM_COLUMNS if field == 'album' else _ENTITY_COLUMNS
    if (not row or set(row) != columns or references != 1
            or any(type(row.get(key)) is not int or row[key] != 0 for key in
                   ('rb_data_status', 'rb_local_data_status', 'rb_local_deleted', 'rb_local_synced'))
            or row.get('usn') is not None or type(row.get('rb_local_usn')) is not int
            or not 0 <= row['rb_local_usn'] <= count):
        return False
    return field != 'album' or (row['AlbumArtistID'] == ''
        and type(row['Compilation']) is int and row['Compilation'] == 0
        and row['ImagePath'] is None and row['SearchStr'] is None)


def plan(observation, request, *, profile):
    if profile != PROFILE:
        raise WriteProofError('Related planning requires its explicit ordinary profile')
    validate_request(request)
    field = request['field']
    target, counter = observation['target'], observation['counter']
    if (not target or any(type(target.get(column)) is not str or target[column] != request[key]
            for column, key in (('ID', 'track_id'), ('UUID', 'track_uuid'), ('FolderPath', 'path')))
            or type(target.get(COLUMNS[field])) is not type(request['raw_expected'])
            or target[COLUMNS[field]] != request['raw_expected'] or value(observation, field) != request['expected']
            or _digest(_inventory(observation, field)) != _digest(request['related_expected'])):
        raise ConflictError('Related raw target, identity or complete captured inventory changed')
    validate_eligibility(target)
    count = counter['int_1']
    if (counter.get('registry_id') != 'localUpdateCount' or type(count) is not int
            or not 0 <= count < 2**31 - 5 or type(target.get('rb_local_usn')) is not int
            or not 0 <= target['rb_local_usn'] <= count or 'TrackInfoUpdated' not in target):
        raise WriteProofError('Related metadata requires exact bounded counter/revision facts')
    revision = text._revision(target['TrackInfoUpdated'], expanded=True)
    rows = observation[ROWS[field]]
    old_id, new_id = request['raw_expected'], request['related_id']
    old = next((row for row in rows if row['ID'] == old_id), None)
    for identity, uuid in request['related_pins'].items():
        if identity == new_id and request['related_action'] == 'create':
            if (any(row['ID'] == identity for row in rows) or observation['uuid_matches'][identity]
                    or observation['references'][identity]):
                raise ConflictError('The new related identity has a row, UUID or dangling reference collision')
        elif observation['uuid_matches'][identity] != [identity]:
            raise ConflictError('The related UUID is missing or ambiguous')
    if old is not None and observation['references'][old_id] < 1:
        raise ConflictError('The predecessor lost its complete Content reference inventory')
    created = None
    increment = 2
    if request['related_action'] == 'reuse':
        if observation['name_matches'] != [new_id]:
            raise ConflictError('The desired active related name changed')
    elif request['related_action'] == 'create':
        if observation['name_matches']:
            raise ConflictError('The desired name now has an existing active identity')
        seed = request['related_seed']
        increment = 4 if field == 'album' else 3
        created = dict(ID=new_id, Name=request['value'], UUID=seed['UUID'],
            rb_data_status=0, rb_local_data_status=0, rb_local_deleted=0, rb_local_synced=0,
            usn=None, rb_local_usn=count + (3 if field == 'album' else 1),
            created_at=seed['created_at'], updated_at=seed['updated_at'])
        if field == 'album':
            created.update(AlbumArtistID='', ImagePath=None, Compilation=0, SearchStr=None)
    elif field != 'album' and observation['name_matches']:
        raise ConflictError('An active empty-name identity prevents exact native clearing')
    remove = bool(old_id != new_id and _can_remove(old, observation['references'].get(old_id), field, count))
    if remove:
        increment += 1
    changed = dict(target, **{COLUMNS[field]: new_id}, TrackInfoUpdated=str(revision + 1),
                   rb_local_usn=count + increment, updated_at=request['timestamp'])
    changed_counter = dict(counter, int_1=count + increment)
    changes = []
    if created is not None:
        changes.append(dict(table=TABLES[field], key=new_id, before=None, after=created))
    if remove:
        changes.append(dict(table=TABLES[field], key=old_id, before=old, after=None))
    changes.extend((dict(table='djmdContent', key=target['ID'], before=target, after=changed),
                    dict(table='agentRegistry', key='localUpdateCount', before=counter, after=changed_counter)))
    after = deepcopy(observation)
    after.update(target=changed, counter=changed_counter)
    after_rows = [row for row in after[ROWS[field]] if not remove or row['ID'] != old_id]
    if created is not None:
        after_rows.append(created)
    after[ROWS[field]] = sorted(after_rows, key=lambda row: row['ID'])
    if not empty_raw(field, old_id):
        after['references'][old_id] -= 1
    if request['related_action'] != 'clear':
        after['references'][new_id] += 1
    after['name_matches'] = [row['ID'] for row in after[ROWS[field]]
                            if row['Name'] == request['value'] and row['rb_local_deleted'] == 0]
    after['uuid_matches'] = {identity: [row['ID'] for row in after[ROWS[field]] if row['UUID'] == uuid]
                             for identity, uuid in request['related_pins'].items()}
    return changes, after


def _authorizer(action, table, column, database, trigger, *, field):
    if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
        if database != 'main' or trigger:
            return sqlite3.SQLITE_DENY
        if table == TABLES[field] and action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_DELETE):
            return sqlite3.SQLITE_OK
        if table == 'djmdContent' and action == sqlite3.SQLITE_UPDATE and column in (
                COLUMNS[field], 'TrackInfoUpdated', 'rb_local_usn', 'updated_at'):
            return sqlite3.SQLITE_OK
        if table == 'agentRegistry' and action == sqlite3.SQLITE_UPDATE and column == 'int_1':
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_READ, sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_SAVEPOINT,
        sqlite3.SQLITE_RECURSIVE) else sqlite3.SQLITE_DENY


def apply_rows(conn, changes, field, *, profile):
    if profile != PROFILE or field not in FIELDS:
        raise WriteProofError('Related SQL requires its exact field/profile')
    conn.set_authorizer(lambda *args: _authorizer(*args, field=field))
    try:
        for change in changes:
            table, key = change['table'], change['key']
            before, after = change['before'], change['after']
            if _digest(metadata._one(conn, table, key)) != _digest(before):
                raise ConflictError('Related row changed before its exact SQL transition')
            if before is None:
                columns = list(after)
                conn.execute('INSERT INTO ' + _quote(table) + ' (' + ','.join(map(_quote, columns))
                    + ') VALUES (' + ','.join('?' for _ in columns) + ')', tuple(after[key] for key in columns))
            elif after is None:
                conn.execute('DELETE FROM ' + _quote(table) + ' WHERE ID=?', (key,))
            else:
                columns = [key for key in after if type(after[key]) is not type(before[key]) or after[key] != before[key]]
                primary = 'registry_id' if table == 'agentRegistry' else 'ID'
                conn.execute('UPDATE ' + _quote(table) + ' SET ' + ','.join(_quote(key) + '=?' for key in columns)
                    + ' WHERE ' + _quote(primary) + '=?', (*[after[key] for key in columns], key))
    finally:
        conn.set_authorizer(None)

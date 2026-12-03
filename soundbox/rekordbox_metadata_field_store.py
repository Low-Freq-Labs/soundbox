"""Default-guarded ordinary metadata fields on the shared native transaction lane.

Each instance binds one independently accepted field/profile and exact source.
Strict permission readers never create enrollment or adopt old/pilot formats. Measured protocol helpers
keep their original requests/journals; this path owns its raw-CAS extension and
separate records/ACKs. No audio, catalog definition or broader row-state authority.
"""
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
from threading import RLock
from uuid import uuid4

from . import metadata_catalog, metadata_fields as fields
from . import rekordbox_album_pilot as album, rekordbox_genre_pilot as genre
from . import rekordbox_label_pilot as label, rekordbox_scalar_pilot as scalar
from . import rekordbox_metadata_store as metadata
from .native_transaction import NativeTransactionLease
from .rekordbox_analysis_store import shared_root
from .rekordbox_tags import _file_sha
from .rekordbox_write import ConflictError, RecoveryRequired, WriteProofError, _digest, _json, _regular
from .state_io import atomic_bytes, sync_dir
from .state_repository import StateRepository, StateVerification

FORMAT = 'soundbox-native-metadata-field-v1'
ACK_FORMAT = 'soundbox-native-metadata-field-ack-v1'
AUTHORITY_FORMAT = 'soundbox-native-metadata-field-authority-v1'
RETIREMENT_FORMAT = 'soundbox-native-metadata-field-retirement-v1'
APPLICATION_VERSION = '6.8.8.0308'
_RELATED = {'album': (album, 'djmdAlbum', 'albums'),
            'genre': (genre, 'djmdGenre', 'genres'),
            'label': (label, 'djmdLabel', 'labels')}
_MISSING = object()
_TEXT = frozenset(('title', 'artist'))
AUTHORITY_FIELDS = tuple(field.name for field in fields.FIELDS)


def _ascii(value, *, empty=False):
    if (type(value) is not str or not empty and not value or len(value) > 4096
            or any(not 32 <= ord(char) <= 126 for char in value)):
        raise WriteProofError('Ordinary text metadata requires measured printable ASCII')


class _TextProtocol:
    snapshot = staticmethod(metadata._snapshot)
    value = staticmethod(metadata._value)
    apply_rows = staticmethod(metadata._apply)

    @staticmethod
    def validate_request(request):
        metadata.validate_request(request)
        if set(request) != metadata._REQUEST:
            raise WriteProofError('Ordinary text cannot consume expanded retirement or album context')
        _ascii(request['expected'], empty=request['field'] == 'artist')
        _ascii(request['value'])
        if request['field'] == 'artist' and request['artist_seed'] is None:
            raise WriteProofError('Ordinary Artist requires a new explicitly seeded identity')
        if request['value'] == request['expected']:
            raise WriteProofError('Ordinary text no-ops require readback acknowledgement')

    @staticmethod
    def plan(snapshot, request, *, profile):
        if profile != metadata.RETIREMENT_PROFILE:
            raise WriteProofError('Ordinary text requires its explicit measured retirement profile')
        target = snapshot['target']; counter = snapshot['counter']
        if (not target or any(type(target.get(key)) is not int or target[key] != 0 for key in
                ('rb_local_deleted', 'rb_local_synced', 'rb_data_status', 'rb_local_data_status', 'Analysed'))
                or target.get('usn') is not None or target.get('AlbumID') not in (None, '')):
            raise WriteProofError('Ordinary text requires its measured bare local source row')
        if request['field'] == 'artist':
            seed = request['artist_seed']; old = target.get('ArtistID')
            expected_pins = {seed['ID']: seed['UUID']}
            for actor in snapshot['artists']:
                if actor['ID'] != old or actor['Name'] == request['value']:
                    raise WriteProofError('Ordinary Artist cannot reuse an existing identity')
                _ascii(actor['Name'])
                if (any(type(actor.get(key)) is not int or actor[key] != 0 for key in
                        ('rb_local_deleted', 'rb_local_synced', 'rb_data_status', 'rb_local_data_status'))
                        or actor.get('usn') is not None or type(actor.get('rb_local_usn')) is not int
                        or not 0 <= actor['rb_local_usn'] <= counter['int_1']
                        or type(snapshot['references'].get(old)) is not int or snapshot['references'][old] != 1):
                    raise WriteProofError('Ordinary Artist cannot retire shared or unmeasured source identities')
                expected_pins[old] = actor['UUID']
            if request['artist_pins'] != expected_pins:
                raise ConflictError('Ordinary Artist pins differ from its exact bounded actors')
        return metadata._plan(snapshot, request, profile=profile)


_text_protocol = _TextProtocol()


def protocol_for(field):
    if type(field) is not str or field not in {row.name for row in fields.FIELDS}:
        raise WriteProofError('This field has no ordinary measured metadata protocol')
    return _text_protocol if field in _TEXT else _RELATED[field][0] if field in _RELATED else scalar


def _profile(field):
    protocol_for(field)
    return metadata.RETIREMENT_PROFILE if field in _TEXT else next(iter(fields.field_contract(field).profiles))


def _sha(value):
    return type(value) is str and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def profile_for(field):
    """The independently bounded ordinary protocol marker, never permission."""
    return _profile(field)


@dataclass(frozen=True)
class FieldAuthority:
    database: str
    library_id: str
    schema_sha256: str
    field: str
    profile: str
    accepted: bool = False
    application_version: str = APPLICATION_VERSION
    format: str = AUTHORITY_FORMAT

    def __post_init__(self):
        if (type(self.field) is not str or type(self.profile) is not str or self.profile != _profile(self.field)
                or any(type(value) is not str or not value or len(value) > 4096 or '\0' in value
                       for value in (self.database, self.library_id))
                or not Path(self.database).is_absolute() or Path(self.database).name != 'master.db'
                or not _sha(self.schema_sha256) or type(self.accepted) is not bool
                or self.application_version != APPLICATION_VERSION or self.format != AUTHORITY_FORMAT):
            raise WriteProofError('Invalid independent native field authority')

    @property
    def pilot_operation_ids(self):
        return ()


def authority_filename(field):
    protocol_for(field)
    return 'rekordbox-metadata-field-'+field+'-authority.json'


def load_authority(path, source, library_id, field):
    """Read only this new permission; never infer enrollment from old pilots."""
    try:
        data=metadata._read_json(Path(path),65536)
        if type(data) is not dict or set(data)!=set(FieldAuthority.__dataclass_fields__):return None
        authority=FieldAuthority(**data)
        return authority if (authority.accepted and authority.field==field
            and (authority.database,authority.library_id)==(str(source),library_id)) else None
    except (OSError,ValueError,TypeError,KeyError,AttributeError,WriteProofError):return None


def load_authorities(data_root, source, library_id):
    """Prepare a closed field catalog; this function never creates permissions."""
    return {field:authority for field in AUTHORITY_FIELDS
            if (authority:=load_authority(Path(data_root)/authority_filename(field),source,library_id,field)) is not None}


def _raw_predecessor(field, expected, raw):
    fields.raw_value(field, {fields.field_contract(field).column: raw})
    if field not in _RELATED and field != 'artist':
        if not fields.same_raw(expected, raw):
            raise WriteProofError('Scalar expected value differs from its exact raw predecessor')
    else:
        if raw not in (None, ''):
            metadata._native_id(raw)
        if (field == 'album' and raw is None or field == 'genre' and raw in (None, '')
                or field == 'label' and raw == ''):
            raise WriteProofError('Related raw predecessor exceeds its measured profile')
        if raw in (None, '') and expected != '':
            raise WriteProofError('Empty related identity differs from its expected name')


def validate_request(request, *, field=None, profile=None):
    if type(request) is not dict or 'raw_expected' not in request:
        raise WriteProofError('Native field request requires its captured raw predecessor')
    name = request.get('field')
    protocol = protocol_for(name)
    if field is not None and name != field or profile is not None and profile != _profile(name):
        raise WriteProofError('Native field request exceeds its independent field/profile')
    protocol.validate_request(_inner(request))
    if name == 'hot_cue_auto_load' and request['value'] != '':
        raise WriteProofError('Ordinary Hot Cue Auto Load admits its measured Off transition only')
    if name in scalar._CATALOG_TABLES:
        rows = request.get('catalog_expected')
        if type(rows) is not list or any(type(row) is not dict for row in rows):
            raise WriteProofError('Native catalog selection requires its complete captured rows')
        scalar._require_catalog({'catalog': rows}, _inner(request))
        _digest(rows)
    elif 'catalog_expected' in request:
        raise WriteProofError('This field cannot consume native catalog selection evidence')
    _raw_predecessor(name, request['expected'], request['raw_expected'])
    if name in (*_RELATED, 'artist') and request['raw_expected'] not in (None, ''):
        pins = request[name + '_pins']
        if request['raw_expected'] not in pins:
            raise WriteProofError('Related raw predecessor lacks its exact identity pin')
    return request


def _inner(request):
    return {key: value for key, value in request.items() if key not in ('raw_expected', 'catalog_expected')}


def _snapshot(conn, request):
    validate_request(request)
    return protocol_for(request['field']).snapshot(conn, _inner(request))


def _plan(snapshot, request, *, profile=None):
    if profile is None:raise WriteProofError('Native field planning requires an explicit profile')
    validate_request(request, profile=profile)
    target = snapshot['target']
    column = fields.field_contract(request['field']).column
    if target is None or not fields.same_raw(target.get(column, _MISSING), request['raw_expected']):
        raise ConflictError('The exact raw metadata predecessor changed')
    if request['field'] in scalar._CATALOG_TABLES and _digest(snapshot.get('catalog')) != _digest(request['catalog_expected']):
        raise ConflictError('The captured native catalog selection changed')
    return protocol_for(request['field']).plan(snapshot, _inner(request), profile=profile)


def _sequence_requests(requests):
    if type(requests) not in (list, tuple) or not requests or len(requests) > len(fields.FIELDS):
        raise WriteProofError('Native metadata sequence requires a bounded frozen request list')
    names = set(); operations = set(); binding = None
    for request in requests:
        validate_request(request)
        current = tuple(request[key] for key in ('library_id', 'track_id', 'track_uuid', 'path'))
        if binding is None:binding = current
        if current != binding or request['field'] in names or request['operation_id'] in operations:
            raise WriteProofError('Native metadata sequence changed source/song or repeated a field/operation')
        names.add(request['field']); operations.add(request['operation_id'])
    if {'artist', 'album'} <= names:
        raise WriteProofError('Artist and Album require a separately proved combined dependency sequence')
    return requests


def _assertion_shapes(assertions, request_fields=()):
    if type(assertions) not in (list, tuple) or len(assertions) + len(request_fields) > len(fields.FIELDS):
        raise WriteProofError('Native metadata assertions exceed their bounded sequence')
    names = set(request_fields)
    for assertion in assertions:
        required = {'field', 'raw_expected', 'expected', 'value', 'catalog'}
        if (type(assertion) is not dict or not required <= set(assertion)
                or set(assertion) - required - {'related_uuid'}):
            raise WriteProofError('Unknown native metadata observation assertion')
        name = assertion['field']; profile = _profile(name)
        if name in names:raise WriteProofError('Native metadata assertion repeats a sequence field')
        names.add(name)
        if not fields.same_raw(assertion['expected'], assertion['value']):
            raise WriteProofError('Read-only metadata assertions cannot carry a changed value')
        fields.validate_value(name, assertion['expected'], profile=profile, expected=True)
        _raw_predecessor(name, assertion['expected'], assertion['raw_expected'])
        if 'related_uuid' in assertion:
            uuid = assertion['related_uuid']
            if (name not in (*_RELATED, 'artist') or assertion['raw_expected'] in (None, '')
                    or type(uuid) is not str or not uuid or len(uuid) > 4096 or '\0' in uuid):
                raise WriteProofError('Related UUID assertions require an exact nonempty related identity')
        if name in metadata_catalog.TABLES:
            selected = metadata_catalog.selected({name:assertion['catalog']}, name,
                assertion['raw_expected'], assertion['value'])
            if not metadata_catalog.same_rows(selected, assertion['catalog']):
                raise WriteProofError('Native metadata assertion exceeds its selected catalog')
        elif assertion['catalog'] is not None:
            raise WriteProofError('This metadata assertion has no catalog facts')
    return assertions


def _assert_observations(conn, request, assertions, *, target=None):
    if not assertions:return
    target = metadata._one(conn, 'djmdContent', request['track_id']) if target is None else target
    identity = dict(ID=request['track_id'], UUID=request['track_uuid'], FolderPath=request['path'])
    if (not target or any(not fields.same_raw(target.get(key), value) for key, value in identity.items())
            or type(target.get('rb_local_deleted')) is not int or target['rb_local_deleted'] != 0):
        raise ConflictError('Native metadata assertion changed its source/song identity')
    for assertion in assertions:
        name = assertion['field']; column = fields.field_contract(name).column
        if not fields.same_raw(target.get(column, _MISSING), assertion['raw_expected']):
            raise ConflictError('An unchanged metadata field differs from its exact raw predecessor')
        if name in (*_RELATED, 'artist'):
            raw = assertion['raw_expected']
            related = metadata._one(conn, 'djmdArtist' if name == 'artist' else _RELATED[name][1], raw) if raw else None
            if raw and (not related or type(related.get('rb_local_deleted')) is not int or related['rb_local_deleted'] != 0):
                raise ConflictError('Unchanged related metadata identity is unavailable')
            if not fields.same_raw(related['Name'] if related else '', assertion['expected']):
                raise ConflictError('Unchanged related metadata name changed')
            if 'related_uuid' in assertion and (related is None or not fields.same_raw(related['UUID'], assertion['related_uuid'])):
                raise ConflictError('The confirmed related metadata UUID changed')
        elif name in metadata_catalog.TABLES:
            ids = scalar._catalog_ids(assertion)
            rows = metadata._rows(conn, metadata_catalog.TABLES[name],
                ' WHERE ID IN ('+','.join('?' for _ in ids)+') ORDER BY ID LIMIT 3', tuple(ids)) if ids else []
            scalar._require_catalog({'catalog':rows}, assertion)
            if not metadata_catalog.same_rows(rows, assertion['catalog']):
                raise ConflictError('An unchanged native catalog selection changed')


def plan_sequence(snapshots, requests):
    """Pure closed composition; dependency rows never cross field boundaries.

    Snapshots must come from one transaction on the caller's exact source. Only
    the Content row and update counter are shared by these distinct protocols;
    each field retains its own fresh related/catalog inventory and raw CAS.
    """
    _sequence_requests(requests)
    if type(snapshots) not in (list, tuple) or len(snapshots) != len(requests):
        raise WriteProofError('Native metadata sequence requires every exact field snapshot')
    projected = None; plans = []; original = None
    for snapshot, request in zip(snapshots, requests, strict=True):
        observed = {key: snapshot[key] for key in ('target', 'counter')}
        if original is None:original = observed
        elif _digest(observed) != _digest(original):
            raise ConflictError('Native metadata sequence snapshots differ from one source observation')
        selected = deepcopy(snapshot)
        if projected is not None:
            selected.update(target=deepcopy(projected['target']), counter=deepcopy(projected['counter']))
        changes, projected = _plan(selected, request, profile=_profile(request['field']))
        plans.append((changes, projected))
    return plans


def _sequence_plan(conn, requests, assertions=()):
    _sequence_requests(requests)
    _assertion_shapes(assertions, [request['field'] for request in requests])
    _assert_observations(conn, requests[0], assertions)
    plans = plan_sequence([_snapshot(conn, request) for request in requests], requests)
    _assert_observations(conn, requests[0], assertions, target=plans[-1][1]['target'])
    return plans


def _evidence(snapshot, request):
    name = request['field']; target = snapshot['target']
    column = fields.field_contract(name).column
    if not target or column not in target:
        raise RecoveryRequired('Native field evidence is unavailable')
    result = {'raw': target[column]}
    if name in _RELATED:
        rows = snapshot[_RELATED[name][2]]
        selected = [row for row in rows if row['ID'] == target[column]]
        if len(selected) != 1 or selected[0].get('rb_local_deleted') != 0:
            raise RecoveryRequired('Saved related metadata identity is unavailable')
        result['related'] = deepcopy(selected[0])
        result['name_matches'] = deepcopy(snapshot['name_matches'])
        result['uuid_matches'] = deepcopy(snapshot['uuid_matches'])
    elif name == 'artist':
        selected = [row for row in snapshot['artists'] if row['ID'] == target[column]]
        if len(selected) != 1 or type(selected[0].get('rb_local_deleted')) is not int or selected[0]['rb_local_deleted'] != 0:
            raise RecoveryRequired('Saved Artist identity is unavailable')
        result['related'] = deepcopy(selected[0])
        result['name_matches'] = [row['ID'] for row in snapshot['artists'] if row['Name'] == request['value']]
        result['uuid_matches'] = [row['ID'] for row in snapshot['artists'] if row['UUID'] == selected[0]['UUID']]
    elif name in scalar._CATALOG_TABLES:
        result['catalog'] = deepcopy(snapshot['catalog'])
    return result


class _FieldLease(metadata._Lease):
    def __init__(self, store):
        self.store = store
        NativeTransactionLease.__init__(self, store.authority, store.root)

    def grid_snapshot(self):
        raise WriteProofError('Native field infrastructure has no grid API')


class SourceMetadataFieldStore(metadata.SourceMetadataStore):
    authority: FieldAuthority
    _format = FORMAT
    _ack_format = ACK_FORMAT
    _snapshot_for = staticmethod(_snapshot)
    _plan_for = staticmethod(_plan)

    @staticmethod
    def _same_snapshot(left, right):return _digest(left) == _digest(right)

    def __init__(self, authority, data_root):
        if type(authority) is not FieldAuthority:
            raise WriteProofError('Native field saves require their own independent authority')
        self.authority = authority
        self._accepted()
        self.database = Path(authority.database)
        self.root = shared_root(Path(data_root).absolute(), self.database, authority.library_id)
        self.xml = self.database.with_name('masterPlaylists6.xml')
        self.journal = self.root / 'transaction.json'
        info = self.database.stat(); self.file_id = info.st_dev, info.st_ino
        self._verified_before = None
        self._sequence_lock = RLock()
        self._following = ()
        self._assertions = ()
        self.lease = _FieldLease(self)

    def _accepted(self):
        if (type(self.authority) is not FieldAuthority or self.authority.accepted is not True
                or self.authority.profile != _profile(self.authority.field)
                or self.authority.application_version != APPLICATION_VERSION):
            raise WriteProofError('Native metadata field requires independent exact-library acceptance')

    def _scope(self, request):
        self._accepted()
        validate_request(request, field=self.authority.field, profile=self.authority.profile)
        if request['library_id'] != self.authority.library_id:
            raise WriteProofError('Native field request belongs to another library')

    @staticmethod
    def _value_for(snapshot, field):
        return protocol_for(field).value(snapshot, field)

    @staticmethod
    def _apply_rows(conn, changes, field, *, profile=None):
        if profile is None:raise WriteProofError('Native field SQL requires an explicit profile')
        return protocol_for(field).apply_rows(conn, changes, field, profile=profile)

    def capture_request(self, track_id, track_uuid, path, field, value, expected=_MISSING,
                        *, raw_expected=_MISSING, operation_id=None, now=None, expected_catalog=_MISSING,
                        preceding=(), assertions=()):
        """Plan one explicit predecessor without source writes or recapture."""
        self._accepted()
        if type(preceding) not in (list, tuple):
            raise WriteProofError('Native metadata capture requires an exact frozen prefix')
        preceding = deepcopy(preceding)
        if preceding:_sequence_requests(preceding)
        assertions = deepcopy(assertions)
        _assertion_shapes(assertions, [item['field'] for item in preceding]+[field])
        if field != self.authority.field or expected is _MISSING:
            raise WriteProofError('An exact field and explicit predecessor are required')
        if raw_expected is _MISSING:
            if field in _RELATED or field in _TEXT:
                raise WriteProofError('Related capture requires the independently observed raw ID')
            raw_expected = expected
        _raw_predecessor(field, expected, raw_expected)
        fields.validate_value(field, expected, profile=self.authority.profile, expected=True)
        fields.validate_value(field, value, profile=self.authority.profile)
        if expected_catalog is not _MISSING and field not in scalar._CATALOG_TABLES:
            raise WriteProofError('This field has no native catalog capture')
        clock = datetime.now(timezone.utc) if now is None else now
        if not isinstance(clock, datetime):raise WriteProofError('Native field capture requires an aware clock')
        timestamp = metadata._stamp(clock)
        request = dict(operation_id=uuid4().hex if operation_id is None else operation_id,
            library_id=self.authority.library_id,
            track_id=track_id, track_uuid=track_uuid, path=str(path), field=field,
            expected=expected, raw_expected=raw_expected, value=value, timestamp=timestamp)
        framing = _inner(request)
        framing.update(field='title', expected='framing', value='framing', artist_seed=None, artist_pins={})
        metadata.validate_request(framing)
        if field in _RELATED:
            seed = dict(ID=str(secrets.randbelow(2**32 - 1) + 1), UUID=str(uuid4()))
            if field == 'album':
                seed.update(created_at=timestamp, updated_at=timestamp)
                request['timestamp'] = metadata._stamp(clock + timedelta(milliseconds=1))
            else:
                seed['timestamp'] = metadata._stamp(clock + timedelta(milliseconds=1))
            request[field + '_seed'] = seed
            request[field + '_pins'] = {seed['ID']: seed['UUID']}
        elif field not in scalar._CATALOG_TABLES:
            if field in _TEXT:
                request.update(artist_seed=None, artist_pins={})
                if field == 'artist':
                    seed = metadata.new_artist_seed(now=clock)
                    request.update(artist_seed=seed, artist_pins={seed['ID']: seed['UUID']})
                    request['timestamp'] = metadata._stamp(clock + timedelta(milliseconds=1))
            if field != 'artist':self._scope(request)
        with self.lease._lock():
            conn = self.lease._connect()
            try:
                self._recover(conn); conn.execute('BEGIN')
                if field in scalar._CATALOG_TABLES:
                    catalog = scalar.snapshot(conn, _inner(request))['catalog']
                    request['catalog_expected'] = deepcopy(catalog if expected_catalog is _MISSING else expected_catalog)
                if field in (*_RELATED, 'artist') and raw_expected not in (None, ''):
                    old = metadata._one(conn, 'djmdArtist' if field == 'artist' else _RELATED[field][1], raw_expected)
                    if not old or old['Name'] != expected:
                        raise ConflictError('The related predecessor name or identity changed')
                    request[field + '_pins'][raw_expected] = old['UUID']
                self._scope(request)
                _sequence_plan(conn, [*preceding, request], assertions)
                self.lease._guard()
                return request
            finally:
                conn.close()

    def _before_apply(self, conn, request):
        _sequence_plan(conn, [request, *self._following], self._assertions)

    def apply(self, request, *, following=(), assertions=()):
        """Preflight all remaining frozen effects before this field's SQL only.

        Following requests supply planning evidence, never authority to publish
        another field. Replays retain the original receipt-only semantics.
        """
        if type(following) not in (list, tuple):
            raise WriteProofError('Native metadata apply requires an exact frozen suffix')
        request = deepcopy(request); frozen = deepcopy(following)
        _sequence_requests([request, *frozen])
        assertions = deepcopy(assertions)
        _assertion_shapes(assertions, [item['field'] for item in [request, *frozen]])
        with self._sequence_lock:
            previous = self._following, self._assertions
            self._following, self._assertions = frozen, assertions
            try:return super().apply(request)
            finally:self._following, self._assertions = previous

    def retry_request(self, request):
        """Keep frozen identity/seeds/CAS; a changed predecessor needs a new Save."""
        self._scope(request)
        self.apply_check(request)
        return deepcopy(request)

    def apply_check(self, request):
        """Reconcile receipts or validate unchanged BEFORE without publishing SQL."""
        self._scope(request)
        with self.lease._lock():
            conn = self.lease._connect()
            try:
                self._recover(conn)
                path = self._receipt_path(request['operation_id'])
                if path.exists():
                    record = metadata._read_json(path)
                    if record.get('format') == ACK_FORMAT:
                        self._acknowledged(conn, record, request)
                    else:
                        _compact_marker(record, self._retirement(request, path, record))
                        self._verify_saved_identity(self._snapshot_for(conn, request), record['after'], request)
                else:
                    self._plan_for(self._snapshot_for(conn, request), request, profile=self.authority.profile)
                self.lease._guard()
            finally:
                conn.close()

    def _verify_saved_identity(self, current, after, request):
        target = current['target']
        if (not target or target['UUID'] != request['track_uuid'] or target['FolderPath'] != request['path']
                or type(target['rb_local_deleted']) is not int or target['rb_local_deleted'] != 0
                or not fields.same_raw(self._value_for(current, request['field']), request['value'])
                or type(current['counter']['int_1']) is not int
                or current['counter']['int_1'] < after['counter']['int_1']
                or _digest(_evidence(current, request)) != _digest(_evidence(after, request))):
            raise RecoveryRequired('The exact saved raw/catalog/related field identity changed')

    def _retirement(self, request, path, record):
        proof = record.get('proof_sha256') if record.get('format') == ACK_FORMAT else _file_sha(path)
        entry = dict(format=RETIREMENT_FORMAT, source=str(self.database), library_id=self.authority.library_id,
                     request=deepcopy(request), proof_sha256=proof, marker_sha256='0' * 64)
        marker = record if record.get('format') == ACK_FORMAT else _compact_marker(record, entry)
        self._check_marker(marker, request)
        entry['marker_sha256'] = _digest(marker)
        validate_retirement(entry)
        return entry

    def retirement_entry(self, request):
        self._scope(request); path = self._receipt_path(request['operation_id'])
        if not path.exists():return None
        record = metadata._read_json(path)
        if record.get('format') == ACK_FORMAT:self._check_marker(record, request)
        return self._retirement(request, path, record)

    def _check_marker(self, marker, request):
        expected = {'format', 'source', 'library_id', 'schema_sha256', 'application_version', 'source_file_id',
                    'profile', 'operation_id', 'request_sha256', 'track_id', 'track_uuid', 'path', 'field',
                    'value', 'identity', 'counter_floor', 'proof_sha256'}
        if (type(marker) is not dict or set(marker) != expected or marker['format'] != ACK_FORMAT
                or marker['source'] != str(self.database) or marker['library_id'] != self.authority.library_id
                or marker['schema_sha256'] != self.authority.schema_sha256
                or marker['application_version'] != self.authority.application_version
                or marker['source_file_id'] != list(self.file_id) or marker['profile'] != self.authority.profile
                or marker['request_sha256'] != _digest(request)
                or any(not fields.same_raw(marker[key], request[key]) for key in
                       ('operation_id', 'track_id', 'track_uuid', 'path', 'field', 'value'))
                or type(marker['counter_floor']) is not int or marker['counter_floor'] < 0
                or not _sha(marker['proof_sha256'])):
            raise RecoveryRequired('Native field marker differs from its exact request/authority')

    def _acknowledged(self, conn, marker, request):
        self._check_marker(marker, request)
        current = self._snapshot_for(conn, request); target = current['target']
        if (not target or target['UUID'] != request['track_uuid'] or target['FolderPath'] != request['path']
                or type(target['rb_local_deleted']) is not int or target['rb_local_deleted'] != 0
                or not fields.same_raw(self._value_for(current, request['field']), request['value'])
                or type(current['counter']['int_1']) is not int
                or current['counter']['int_1'] < marker['counter_floor']
                or _digest(_evidence(current, request)) != _digest(marker['identity'])):
            raise RecoveryRequired('Acknowledged native field changed; preserve its marker')
        self.lease._guard()
        return target


def validate_retirement(entry):
    if (type(entry) is not dict or set(entry) != {'format', 'source', 'library_id', 'request', 'proof_sha256', 'marker_sha256'}
            or entry['format'] != RETIREMENT_FORMAT or type(entry['source']) is not str
            or not Path(entry['source']).is_absolute() or not _sha(entry['proof_sha256'])
            or not _sha(entry['marker_sha256'])):
        raise RecoveryRequired('Invalid native field retirement intention')
    validate_request(entry['request'])
    if entry['library_id'] != entry['request']['library_id']:
        raise RecoveryRequired('Native field retirement library changed')
    return entry


def _compact_marker(record, entry):
    request = entry['request']; name = request['field']
    if (record.get('format') != FORMAT or record.get('source') != entry['source']
            or record.get('library_id') != entry['library_id'] or _digest(record.get('request')) != _digest(request)
            or record.get('profile') != _profile(name) or record.get('application_version') != APPLICATION_VERSION
            or record.get('outcome') != 'committed'):
        raise RecoveryRequired('Native field retirement differs from its committed proof')
    changes, after = _plan(record['before'], request, profile=record['profile'])
    if _digest(changes) != _digest(record['changes']) or _digest(after) != _digest(record['after']):
        raise RecoveryRequired('Native field semantic retirement proof changed')
    return dict(format=ACK_FORMAT, source=record['source'], library_id=record['library_id'],
        schema_sha256=record['schema_sha256'], application_version=record['application_version'],
        source_file_id=record['source_file_id'], profile=record['profile'], operation_id=request['operation_id'],
        request_sha256=_digest(request), track_id=request['track_id'], track_uuid=request['track_uuid'],
        path=request['path'], field=name, value=request['value'], identity=_evidence(after, request),
        counter_floor=after['counter']['int_1'], proof_sha256=entry['proof_sha256'])


def retire_acknowledged_receipt(data_root, entry, *, repository, verification, acknowledgement_path):
    """Compact private proof only while a freshly verified exact canonical ACK owns it."""
    validate_retirement(entry)
    if (not isinstance(repository, StateRepository) or not isinstance(verification, StateVerification)
            or not repository.current_verification(verification)):
        raise RecoveryRequired('Native field retirement requires current canonical ACK verification')
    fresh = repository.verify_selected_values({acknowledgement_path: entry})
    if fresh != verification:
        raise RecoveryRequired('Canonical ACK owner changed before native field retirement')
    with repository.area.lock:
        if not repository.current_verification(fresh):
            raise RecoveryRequired('Canonical ACK changed before native field retirement')
        request = entry['request']
        root = shared_root(Path(data_root).absolute(), entry['source'], entry['library_id'])
        folder = root / 'metadata-receipts'; path = folder / (request['operation_id'] + '.json')
        if folder.is_symlink() or folder != folder.resolve():
            raise RecoveryRequired('Native field receipts redirect')
        _regular(path); record = metadata._read_json(path)
        if record.get('format') == ACK_FORMAT:
            if (_digest(record) != entry['marker_sha256'] or record.get('proof_sha256') != entry['proof_sha256']
                    or record.get('request_sha256') != _digest(request)):
                raise RecoveryRequired('Compacted native field receipt differs from its canonical ACK')
            return
        if _file_sha(path) != entry['proof_sha256']:
            raise RecoveryRequired('Native field proof changed before retirement')
        marker = _compact_marker(record, entry)
        if _digest(marker) != entry['marker_sha256']:
            raise RecoveryRequired('Native field marker differs from its canonical fingerprint')
        atomic_bytes(path, _json(marker)); sync_dir(folder)

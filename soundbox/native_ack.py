"""Local proof of an acknowledged native write, never a portable write grant."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from .state_io import StateChangedError
from .state_records import capture_file

_DIRECTORY = '.native-acks'
_HEX = re.compile('[0-9a-f]{64}')


@dataclass(frozen=True)
class NativeAck:
    domain: str
    source: str
    library_id: str
    operation_id: str
    receipt_sha256: str
    baseline_id: str | None = None
    baseline_sha256: str | None = None
    baseline_seal: str | None = None
    archive_seal: str | None = None
    plan_seal: str | None = None
    completion_key: str | None = None
    completion_digest: str | None = None
    queue_id: str | None = None
    source_file_id: tuple[int, int] | None = None
    plan_sha256: str | None = None
    selection_sha256: str | None = None

    def __post_init__(self):
        for value in (self.domain, self.source, self.library_id, self.operation_id, self.receipt_sha256):
            if type(value) is not str or not value or len(value) > 4096 or '\0' in value:
                raise ValueError('Invalid native acknowledgement identity')
        if not Path(self.source).is_absolute():
            raise ValueError('Expected absolute native source')
        for digest in (self.receipt_sha256, self.baseline_sha256, self.baseline_seal,
                      self.archive_seal, self.plan_seal, self.completion_digest,
                      self.plan_sha256, self.selection_sha256):
            if digest is not None and (type(digest) is not str or not _HEX.fullmatch(digest)):
                raise ValueError('Invalid acknowledgement digest')
        if len({x is None for x in (self.baseline_id, self.baseline_sha256, self.baseline_seal)}) != 1:
            raise ValueError('Incomplete baseline proof')
        for identifier in (self.queue_id, self.baseline_id):
            if identifier is not None and (type(identifier) is not str or not identifier or len(identifier) > 256):
                raise ValueError('Invalid queue or baseline identity')
        if (self.completion_key is None) != (self.completion_digest is None):
            raise ValueError('Incomplete analysis proof')
        if self.completion_key is not None and (type(self.completion_key) is not str or
                not re.fullmatch('source-bound:[0-9a-f]{64}', self.completion_key)):
            raise ValueError('Invalid analysis completion key')
        pair = self.source_file_id
        if pair is not None and (type(pair) is not tuple or len(pair) != 2 or
                                 any(type(n) is not int or n < 0 for n in pair)):
            raise ValueError('Invalid source file identity')

    def name(self):
        identity = [self.domain, self.source, self.library_id, self.operation_id]
        return _DIRECTORY + '/' + hashlib.sha256(json.dumps(identity).encode()).hexdigest() + '.json'

    def encode(self):
        return json.dumps(dict(version=1, **asdict(self)), sort_keys=True).encode()


def _read(path):
    if path.lstat().st_size > 65536:
        raise ValueError('Oversize native acknowledgement')
    payload, _ = capture_file(path)
    row = json.loads(payload)
    if type(row) is not dict or row.pop('version', None) != 1:
        raise ValueError('Invalid native acknowledgement')
    if isinstance(row.get('source_file_id'), list):
        row['source_file_id'] = tuple(row['source_file_id'])
    ack = NativeAck(**row)
    if ack.encode() != payload or path.name != Path(ack.name()).name:
        raise ValueError('Mismatched native acknowledgement')
    return ack


def _check_journal(area):
    try:
        area.journal.lstat()
    except FileNotFoundError:
        return
    raise StateChangedError('State recovery is pending')


def pending_document(data_root):
    """Fresh worker-side read. Domain owners still compare the entire request."""
    from .state_io import state_area
    from .state_repository import read_state
    area = state_area(data_root)
    with area.lock:
        _check_journal(area)
        return read_state(area.path('library.json'))


def _owner_path(repository, data_root=None):
    """Permit parent aliases only while they name the same locked state area."""
    from .state_io import state_area
    area = repository.area
    if ((data_root is not None and Path(data_root).resolve(strict=True) != area.root)
            or repository.path.parent.resolve(strict=True) != area.root
            or repository.path.name != 'library.json' or state_area(area.root) is not area):
        raise StateChangedError('Native acknowledgement owner changed')
    return area.path('library.json')


def checked_root(repository, data_root=None):
    """Bind recovery paths to the original state area before acquiring a writer."""
    return _owner_path(repository, data_root).parent


def pending_queue(data_root, name, *, repository=None):
    """Read one persisted queue for preparation or My Tag admission."""
    if name not in ('pending_prep_edits', 'pending_tag_assignments', 'pending_tag_definitions'):
        raise ValueError('Unsupported native admission queue')
    if repository is None:
        settings = pending_document(data_root)['settings']
    else:
        area = repository.area
        with area.lock:
            _check_journal(area)
            path = _owner_path(repository, data_root)
            if (repository.generation != area.generation or not repository.writable
                    or repository._publication_stale or repository._saved_payload is None):
                raise StateChangedError('Native admission owner changed')
            if repository._storage_active:
                settings = _queue_settings(repository, path)
            else:
                raw, identity = capture_file(path)
                if raw != repository._saved_payload or identity != repository._saved_identity:
                    raise StateChangedError('Standalone library changed during native admission')
                settings = json.loads(raw).get('settings')
            _owner_path(repository, data_root)
    if not isinstance(settings, dict) or not isinstance(settings.get(name, []), list):
        raise StateChangedError('Invalid native admission queue')
    return settings.get(name, [])


def pending_acks(repository):
    return _tickets(repository.area, strict=False)


def _tickets(area, *, strict):
    with area.lock:
        directory = area.path(_DIRECTORY)
        _check_journal(area)
        try:
            paths = sorted(directory.iterdir())
        except FileNotFoundError:
            return ()
        result = []
        for path in paths:
            if re.fullmatch(r'[0-9a-f]{64}\.json', path.name):
                try:
                    result.append(_read(area.path(_DIRECTORY + '/' + path.name)))
                except (ValueError, TypeError, OSError, RecursionError) as exc:
                    if strict:
                        raise ValueError('Reconcile unreadable native acknowledgement before restore') from exc
                    logging.getLogger(__name__).exception('Unreadable native acknowledgement preserved')
        return tuple(result)


def metadata_ack_pending(repository, ack):
    """A preceding member of a metadata batch can retire the entire group."""
    area = repository.area
    with area.lock:
        _check_journal(area)
        path = area.path(ack.name())
        try:
            path.lstat()
        except FileNotFoundError:
            return False
        if _read(path) != ack:
            raise StateChangedError('Metadata acknowledgement changed')
        return True


def metadata_group(ack: NativeAck) -> tuple:
    return (ack.domain, ack.source, ack.library_id, ack.source_file_id,
            ack.baseline_id, ack.baseline_sha256, ack.baseline_seal)


_QUEUE_ONLY = frozenset(('cue', 'grid', 'playlist', 'tag_assignment', 'tag_definition',
                         'tag_deletion', 'tag_order', 'tag_rename'))


def retire_ack(repository, ack, *, validate=None, retire, companions=()):
    """Caller holds source lease. A failed proof or cleanup retains the tickets."""
    from .state_repository import read_state
    area = repository.area
    tickets = (ack, *companions)
    removals = {ticket.name(): None for ticket in tickets}
    if len(tickets) > 1:
        group = metadata_group(ack)
        if (ack.domain != 'metadata' or not ack.baseline_id or len(removals) != len(tickets)
                or any(metadata_group(ticket) != group for ticket in tickets[1:])):
            raise StateChangedError('Invalid metadata acknowledgement group')

    def unchanged():
        return all(_read(area.path(ticket.name())) == ticket for ticket in tickets)

    with area.lock:
        _check_journal(area)
        if repository.generation != area.generation or not repository.writable or not unchanged():
            raise StateChangedError('Native acknowledgement owner changed')
        # Domain callbacks always receive a complete, freshly read document.
        path = _owner_path(repository)
        document = read_state(path) if validate is not None else None
        settings = document.get('settings') if document is not None else _queue_settings(repository, path)
        if (ack.domain not in _QUEUES or not ack.source_file_id or not isinstance(settings, dict)
                or any(any(matches(settings, ticket)) for ticket in tickets)
                or (validate is None and ack.domain not in _QUEUE_ONLY)
                or (validate is not None and validate(ack, document) is not True)):
            raise StateChangedError('Native completion no longer verified')
        _owner_path(repository)
        if retire(ack) is False or not unchanged():
            raise StateChangedError('Native retirement incomplete')
        area.publish(removals)


_QUEUES = {
    'analysis': 'native_analysis_jobs', 'cbr-analysis': 'native_analysis_jobs',
    'cue': 'pending_prep_edits', 'grid': 'pending_prep_edits',
    'tag_assignment': 'pending_tag_assignments',
    'tag_definition': 'pending_tag_definitions', 'tag_deletion': 'pending_tag_definitions',
    'tag_order': 'pending_tag_definitions', 'tag_rename': 'pending_tag_definitions',
    'metadata': 'pending_metadata_edits', 'playlist': 'rekordbox_playlist_edits',
    'registration': 'shared_import_jobs', 'removal': 'graveyard_delete_intent',
}


def _queue_settings(repository, path):
    """Read native intents under the state lock from an exact validated manifest."""
    from . import state_records
    from .state_repository import read_state
    if not repository._storage_active:
        return read_state(path).get('settings')

    revision = repository._revision
    raw, identity = state_records.capture_file(path)
    if (repository._publication_stale or not repository.writable
            or repository.generation != repository.area.generation
            or identity != repository._saved_identity or raw != repository._saved_payload):
        raise StateChangedError('Canonical library changed before queue verification')

    # Preserve global drift checks. Re-read every queue shard even at an
    # unchanged epoch, without materializing unrelated maps or beat arrays.
    physical = json.loads(raw)
    specs = physical['records']
    if state_records.references(specs) != repository._record_epochs.keys():
        raise StateChangedError('Canonical record ownership changed')
    state_records.validate_epochs(path, repository._record_epochs)
    physical['records'] = {key: spec for key, spec in specs.items() if key in _QUEUES.values()}
    document, _, _ = state_records.expand(path, physical)
    if (state_records.capture_file(path) != (raw, identity) or revision != repository._revision
            or repository.generation != repository.area.generation):
        raise StateChangedError('Library changed while checking native intents')
    return document['settings']


def matches(settings, ack):
    name = _QUEUES[ack.domain]
    rows = settings.get(name, [])
    if ack.domain == 'removal' and name in settings:
        if not isinstance(rows, dict):
            raise StateChangedError('Invalid pending removal intent')
        rows = [rows]
    elif not isinstance(rows, list):
        raise StateChangedError('Invalid pending native queue')
    if ack.domain == 'playlist':
        jobs = settings.get('shared_import_jobs', [])
        if not isinstance(jobs, list):
            raise StateChangedError('Invalid shared import queue')
        for job in jobs:
            if ((job.get('source'), job.get('library_id')) == (ack.source, ack.library_id)
                    and (job.get('membership') or {}).get('operation_id') == ack.operation_id):
                yield job
    for row in rows:
        if (row.get('source'), row.get('library_id')) != (ack.source, ack.library_id):
            continue
        if ack.domain in ('cue', 'grid'):
            if any(op['id'] == ack.queue_id for op in row['operations']):
                yield row
        elif ack.domain in ('tag_assignment','tag_definition','tag_order','tag_rename','tag_deletion',
                            'playlist','registration'):
            if (row.get('request') or {}).get('operation_id') == ack.operation_id:
                yield row
        elif ack.domain == 'removal':
            if Path(row['folder']).name == ack.operation_id:
                yield row
        elif ack.domain == 'metadata' and row.get('field') == 'save':
            request = row['request']
            cursor = request['cursor']
            if type(cursor) is not int or not 0 <= cursor < len(request['fields']):
                raise ValueError('Invalid pending metadata cursor')
            if request['fields'][cursor]['operation_id'] == ack.operation_id:
                yield row
        elif row.get('id') == ack.operation_id:
            yield row


def _replacement_removal(prior, successor, plans):
    if not isinstance(successor, dict):
        return False
    from uuid import UUID
    try:
        folder = Path(successor['folder'])
        ids, selected = prior['ids'], successor['ids']
        return (successor['folder'] == str(plans / str(UUID(folder.name)))
                and successor['folder'] != prior['folder']
                and successor['source'] == prior['source'] and successor['library_id'] == prior['library_id']
                and successor.get('native_only', False) is prior.get('native_only', False)
                and isinstance(ids, list) and isinstance(selected, list) and bool(ids)
                and len(set(ids)) == len(ids) == len(selected) and set(ids) == set(selected)
                and all(_HEX.fullmatch(successor[key]) for key in ('sha256', 'selection_sha256')))
    except (KeyError, TypeError, ValueError):
        return False


def stage_acks(repository, tickets, document):
    """Bind new local cleanup authority to removal of an exact native intent."""
    if not tickets:
        return {}
    if type(tickets) is not tuple or repository._identity() != repository._saved_identity:
        raise StateChangedError('Unverified native acknowledgement owner')
    path = _owner_path(repository)
    prior = _queue_settings(repository, path)
    if not isinstance(prior, dict):
        raise StateChangedError('Missing canonical native intents')
    after = document.get('settings', {})
    writes = {}
    for ticket in tickets:
        if (type(ticket) is not NativeAck or ticket.domain not in _QUEUES
                or ticket.source_file_id is None or len(list(matches(prior, ticket))) != 1
                or any(matches(after, ticket))):
            raise StateChangedError('Native acknowledgement lacks an exact queue transition')
        if ticket.domain == 'removal':
            from uuid import UUID
            intent = prior['graveyard_delete_intent']
            expected = path.parent / 'native-removal-plans' / str(UUID(ticket.operation_id))
            if (intent['folder'] != str(expected) or not ticket.plan_sha256 or not ticket.selection_sha256
                    or (intent['sha256'], intent['selection_sha256']) != (ticket.plan_sha256, ticket.selection_sha256)):
                raise StateChangedError('Removal acknowledgement changed selection or plan')
            successor = after.get('graveyard_delete_intent')
            if ticket.queue_id == 'rolled-back':
                if not _replacement_removal(intent, successor, expected.parent):
                    raise StateChangedError('Removal retry changed its selected tracks or source')
            elif ticket.queue_id is not None or successor is not None:
                raise StateChangedError('Unexpected replacement removal')
        if ticket.domain in ('analysis', 'cbr-analysis') and (
                not ticket.completion_key or
                after.get('native_analysis_published', {}).get(ticket.completion_key) != ticket.completion_digest):
            raise StateChangedError('Missing analysis completion')
        name = ticket.name()
        payload = ticket.encode()
        if name in writes or len(payload) > 65536:
            raise ValueError('Duplicate or oversized acknowledgement')
        try:
            repository.area.path(name).lstat()
        except FileNotFoundError:
            writes[name] = payload
        else:
            raise StateChangedError('Native acknowledgement already exists')
    _owner_path(repository)
    return writes


def registration_bindings(settings, scope):
    result = {}
    rows = settings.get('native_track_bindings', [])
    if not isinstance(rows, list):
        raise ValueError('Invalid registration bindings')
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get('source'), str) or not row['source']
                or not isinstance(row.get('library_id'), str) or not row['library_id']):
            raise ValueError('Invalid registration binding')
        if (row.get('source'), row.get('library_id')) == scope:
            key = row.get('local_id')
            if not isinstance(key, str) or not key or key in result:
                raise ValueError('Ambiguous registration binding')
            result[key] = row
    return result


def _removal_proof(document, ticket):
    from .source_truth import CURATION, scope_key
    settings = document.get('settings', {})
    scope = dict(source=ticket.source, kind='rekordbox-db', library_id=ticket.library_id)
    header = settings.get(CURATION, {})
    active = header.get('active', {})
    if active.get('scope') == scope:
        top = document
    else:
        active = header.get('partitions', {}).get(scope_key(scope), {})
        top = active.get('curation', {}).get('top', {})
    if active.get('scope') != scope:
        raise ValueError('Missing source scope for pending removal')
    hidden = top.get('hidden_tracks', {})
    pins = active.get('pins', {})
    receipts = {key: row for key, row in settings.get('graveyard_disposals', {}).items()
                if isinstance(row, dict) and row.get('source') == ticket.source
                and row.get('library_id') == ticket.library_id
                and row.get('operation_id') == ticket.operation_id}
    # Native-only removals have no disposal row. Keep existing hidden
    # identities in this partition until the local transaction is retired.
    ids = {row['local_id'] for row in receipts.values()} if receipts else set(hidden)
    if not ids <= set(hidden):
        raise ValueError('Missing hidden identity for pending removal')
    return receipts, {identity: pins.get(identity) for identity in ids}


def guard_restore(area, current, selected):
    """A portable snapshot cannot admit, cancel or replace a native operation."""
    from .state_repository import _same_json
    old, new = (current or {}).get('settings', {}), selected.get('settings', {})
    for key in set(_QUEUES.values()):
        default: list[str] | None = None if key == 'graveyard_delete_intent' else []
        if not _same_json(old.get(key, default), new.get(key, default)):
            raise ValueError('Restore would change pending native edits. Finish or reconcile them first.')

    # A completed operation may already be absent from both queues. Keep
    # the evidence required by its local retirement worker across restart.
    registrations = set()
    for ticket in _tickets(area, strict=True):
        if ticket.domain in ('analysis', 'cbr-analysis'):
            published = new.get('native_analysis_published', {})
            if (not ticket.completion_key or not isinstance(published, dict)
                    or published.get(ticket.completion_key) != ticket.completion_digest):
                raise ValueError('Restore would lose an unretired analysis completion')
        elif ticket.domain == 'removal' and ticket.queue_id != 'rolled-back':
            if current is None:
                raise ValueError('Missing current removal evidence')
            try:
                receipts, pins = _removal_proof(current, ticket)
                restored, retained = _removal_proof(selected, ticket)
            except (AttributeError, TypeError, KeyError) as error:
                raise ValueError('Invalid pending removal evidence') from error
            if receipts != restored or any(key not in retained or retained[key] != pin
                                            for key, pin in pins.items()):
                raise ValueError('Restore would lose pending removal evidence')
        elif ticket.domain == 'registration':
            registrations.add((ticket.source, ticket.library_id))
    for scope in registrations:
        before, after = registration_bindings(old, scope), registration_bindings(new, scope)
        if current is None or any(after.get(key) != row for key, row in before.items()):
            raise ValueError('Restore would change pending registration evidence')


def has_damaged_intents(raw):
    """A missing unrelated shard must never authorize replacement of a queue."""
    from .state_records import MARKER
    try:
        physical = json.loads(raw)
    except (ValueError, UnicodeError):
        # Explicit recovery still preserves the entire unreadable original.
        return False
    if not isinstance(physical, dict):
        return False
    records = physical.get('records', {}) if MARKER in physical else {}
    body = physical.get('document') if MARKER in physical else physical
    settings = body.get('settings') if isinstance(body, dict) else None
    for key in set(_QUEUES.values()):
        if isinstance(settings, dict) and settings.get(key):
            return True
        if isinstance(records, dict) and key in records:
            spec = records[key]
            if not isinstance(spec, dict) or spec.get('entries') != []:
                return True
    return False

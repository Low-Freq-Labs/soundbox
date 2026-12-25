"""Qt-free expandable export intentions and an operation-local verified ledger.

This model owns no source/device authority and performs no I/O. Backends supply
immutable delta proofs and verified callbacks under their own publication guards.
"""
from collections import deque
from collections.abc import Set
from dataclasses import dataclass
from enum import StrEnum
from threading import RLock
from uuid import uuid4


class SessionPhase(StrEnum):
    OPEN = 'open'
    PUBLISHING = 'publishing'
    COMPLETE = 'complete'
    CANCELLED = 'cancelled'
    FAILED = 'failed'


@dataclass(frozen=True)
class SessionBinding:
    source: tuple
    attachment: tuple
    domain: str


@dataclass(frozen=True)
class ExportIntent:
    key: str
    payload: bytes
    logical_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExportAsset:
    key: str
    logical_ids: tuple[str, ...]
    kind: str = 'audio'
    size: int = 0
    fingerprint: str = ''
    requires_transfer: bool = True


@dataclass(frozen=True)
class KnownIdentities(Set):
    """Stable read-only membership without copying the old ledger per addition."""
    _admissions: dict
    _cutoff: int
    _size: int

    @classmethod
    def _from_iterable(cls, values):
        return frozenset(values)

    def __contains__(self, key):
        admission = self._admissions.get(key)
        return admission is not None and admission <= self._cutoff

    def __len__(self):
        return self._size

    def __iter__(self):
        # Backends normally query delta identities by membership. An explicit
        # enumeration pays for its own detached snapshot, never the UI path.
        return (key for key, generation in tuple(self._admissions.items()) if generation <= self._cutoff)

    def __eq__(self, other):
        if not isinstance(other, Set):
            return NotImplemented
        return len(self) == len(other) and all(key in other for key in self)


@dataclass(frozen=True)
class DeltaTicket:
    operation_id: str
    sequence: int
    revision: int
    binding: SessionBinding
    intents: tuple[ExportIntent, ...]
    known_logical_ids: KnownIdentities
    known_asset_ids: KnownIdentities


@dataclass(frozen=True)
class PublicationSeal:
    operation_id: str
    revision: int
    sequence: int


@dataclass(frozen=True)
class SessionSnapshot:
    operation_id: str
    binding: SessionBinding
    revision: int
    event_sequence: int
    phase: SessionPhase
    completed: int
    active_ordinal: int
    active_work_done: int
    active_work_total: int
    known_total: int
    total: int | None
    pending_additions: int
    planning: bool
    current_filename: str
    errors: tuple[str, ...]
    pending_tracks: int = 0
    has_plan: bool = False
    retained_tracks: int = 0


def _immutable_identity(value):
    return (type(value) in (str, int, bool, type(None))
            or type(value) is tuple and all(_immutable_identity(item) for item in value))


class ExportSession:
    def __init__(self, source, attachment, domain, *, operation_id=None,
                 max_intents=None, max_assets=None, max_payload_bytes=None):
        if (type(source) is not tuple or type(attachment) is not tuple
                or not _immutable_identity(source) or not _immutable_identity(attachment)
                or type(domain) is not str or not domain):
            raise ValueError('An export session requires immutable exact source/attachment/domain bindings')
        self.binding = SessionBinding(source, attachment, domain)
        self.operation_id = operation_id or uuid4().hex
        self._lock = RLock()
        self._intents: dict[str, ExportIntent] = {}
        self._status: dict[str, str] = {}
        self._pending_intents: deque[str] = deque()
        self._assets: dict[str, ExportAsset] = {}
        self._logical_ids: set[str] = set()
        self._logical_admissions: dict[str, int] = {}
        self._asset_admissions: dict[str, int] = {}
        self._ledger_sequence = 0
        self._verified: set[str] = set()
        self._errors: dict[str, str] = {}
        self._ticket: DeltaTicket | None = None
        self._seal: PublicationSeal | None = None
        self._publishing: PublicationSeal | None = None
        self._active_asset: str | None = None
        self._filename = ''
        self._audio_total = 0
        self._audio_done = 0
        self._retained_tracks = 0
        self._active_work = (0, 0)
        self._unresolved = 0
        self._planning_count = 0
        self._pending_tracks = 0
        self._revision = 0
        self._events = 0
        self._sequence = 0
        self._phase = SessionPhase.OPEN
        self._payload_bytes = 0
        self._limits = max_intents, max_assets, max_payload_bytes

    @property
    def intents(self):
        with self._lock:
            return tuple(self._intents.values())

    def accept(self, intents, *, source, attachment, domain):
        """Acknowledge exact intentions immediately; metrics await their delta proof."""
        incoming = tuple(intents)
        with self._lock:
            if self._phase not in {SessionPhase.OPEN, SessionPhase.PUBLISHING}:
                raise RuntimeError('This export session no longer accepts additions')
            if (not _immutable_identity(source) or not _immutable_identity(attachment)
                    or SessionBinding(source, attachment, domain) != self.binding):
                raise ValueError('Export addition belongs to another source, attachment or domain')
            additions: dict[str, ExportIntent] = {}
            for intent in incoming:
                if (not isinstance(intent, ExportIntent) or not intent.key or type(intent.payload) is not bytes
                        or type(intent.logical_ids) is not tuple
                        or any(type(identity) is not str or not identity for identity in intent.logical_ids)):
                    raise ValueError('Export additions require immutable captured identities and bytes')
                previous = self._intents.get(intent.key) or additions.get(intent.key)
                if previous is not None and previous != intent:
                    raise ValueError('An admitted intention changed; retain its original capture')
                if previous is None:
                    additions[intent.key] = intent
            added_bytes = sum(len(intent.payload) for intent in additions.values())
            if (self._limits[0] is not None and len(self._intents) + len(additions) > self._limits[0]
                    or self._limits[2] is not None and self._payload_bytes + added_bytes > self._limits[2]):
                raise ValueError('Export session capture limit exceeded')
            if not additions:
                return 0
            self._intents.update(additions)
            self._status.update((key, 'pending') for key in additions)
            self._pending_intents.extend(additions)
            for intent in additions.values():
                self._logical_ids.update(intent.logical_ids)
                self._pending_tracks += len(intent.logical_ids)
            self._payload_bytes += added_bytes
            self._unresolved += len(additions)
            self._planning_count += len(additions)
            self._revision += 1
            self._events += 1
            return len(additions)

    def take_delta(self, *, keys=None):
        """Take only new/coalesced requests; a running copy remains independent."""
        with self._lock:
            if self._phase not in {SessionPhase.OPEN, SessionPhase.PUBLISHING} or self._ticket is not None:
                return None
            selected = tuple(self._intents[key] for key in self._pending_intents
                             if keys is None or key in keys)
            self._pending_intents = deque(key for key in self._pending_intents
                                          if keys is not None and key not in keys)
            if not selected:
                return None
            self._sequence += 1
            ticket = DeltaTicket(self.operation_id, self._sequence, self._revision, self.binding,
                selected, KnownIdentities(self._logical_admissions, self._ledger_sequence, len(self._logical_admissions)),
                KnownIdentities(self._asset_admissions, self._ledger_sequence, len(self._asset_admissions)))
            for intent in selected:
                self._status[intent.key] = 'planning'
            self._ticket = ticket
            self._events += 1
            return ticket

    def _require_ticket(self, ticket: DeltaTicket | None):
        if ticket is None or self._ticket is not ticket or ticket.operation_id != self.operation_id:
            raise ValueError('Delta result has no current planning owner')
        if self._phase not in {SessionPhase.OPEN, SessionPhase.PUBLISHING}:
            raise RuntimeError('Export session stopped before delta publication')

    def resolve_delta(self, ticket, assets, *, omitted_ids=(), verified_ids=()):
        """Atomically admit exact new asset proofs; return only uncopied new assets.

        verified_ids names explicit backend-proved retained assets. It is not a
        request to verify media, nor does this ledger grant publication authority.
        """
        assets, omitted_ids, verified_ids = tuple(assets), frozenset(omitted_ids), frozenset(verified_ids)
        with self._lock:
            self._require_ticket(ticket)
            selected = {identity for intent in ticket.intents for identity in intent.logical_ids}
            new_assets: dict[str, ExportAsset] = {}
            covered = set(omitted_ids) | {identity for identity in selected if identity in ticket.known_logical_ids}
            if not omitted_ids <= selected:
                raise ValueError('Delta omissions name another captured intention')
            for asset in assets:
                if (not isinstance(asset, ExportAsset) or not asset.key or not asset.fingerprint
                        or asset.kind not in {'audio', 'artwork', 'analysis'}
                        or type(asset.size) is not int or asset.size < 0 or type(asset.requires_transfer) is not bool
                        or type(asset.logical_ids) is not tuple
                        or not all(identity in selected or identity in ticket.known_logical_ids for identity in asset.logical_ids)):
                    raise ValueError('Delta asset has no bounded exact captured proof')
                previous = self._assets.get(asset.key) or new_assets.get(asset.key)
                if previous is not None and (previous.kind, previous.size, previous.fingerprint) != (
                        asset.kind, asset.size, asset.fingerprint):
                    raise ValueError('An admitted physical asset changed during export')
                if previous is None:
                    new_assets[asset.key] = asset
                covered.update(asset.logical_ids)
            if not selected <= covered:
                raise ValueError('Delta did not account for every captured logical song')
            if not all(key in self._assets or key in new_assets for key in verified_ids):
                raise ValueError('Verified delta receipt names an unknown physical asset')
            if any(key in self._assets and key not in self._verified for key in verified_ids):
                raise ValueError('A delta cannot acknowledge another active transfer')
            if any(not asset.requires_transfer and key not in verified_ids for key, asset in new_assets.items()):
                raise ValueError('Reusable assets require the backend retained-proof receipt')
            if self._limits[1] is not None and len(self._assets) + len(new_assets) > self._limits[1]:
                raise ValueError('Export session asset limit exceeded')
            self._assets.update(new_assets)
            self._verified.update(verified_ids)
            self._retained_tracks += sum(asset.kind == 'audio' and not asset.requires_transfer
                                         for asset in new_assets.values())
            self._audio_total += sum(asset.kind == 'audio' and asset.requires_transfer for asset in new_assets.values())
            self._audio_done += sum(asset.kind == 'audio' and asset.requires_transfer and key in verified_ids
                                    for key, asset in new_assets.items())
            self._unresolved -= len(ticket.intents)
            self._planning_count -= len(ticket.intents)
            self._pending_tracks -= sum(len(intent.logical_ids) for intent in ticket.intents)
            self._ledger_sequence += 1
            for identity in selected:
                self._logical_admissions.setdefault(identity, self._ledger_sequence)
            self._asset_admissions.update((key, self._ledger_sequence) for key in new_assets)
            for intent in ticket.intents:
                self._status[intent.key] = 'ready'
                self._errors.pop(intent.key, None)
            self._ticket = None
            self._events += 1
            return tuple(asset for key, asset in new_assets.items() if key not in verified_ids)

    def reject_delta(self, ticket, error):
        with self._lock:
            self._require_ticket(ticket)
            for intent in ticket.intents:
                self._status[intent.key] = 'failed'
                self._errors[intent.key] = str(error) or 'Export addition could not be prepared'
            self._ticket = None
            self._planning_count -= len(ticket.intents)
            self._pending_tracks -= sum(len(intent.logical_ids) for intent in ticket.intents)
            self._events += 1

    def retry_failed(self, keys=None):
        """Requeue only the failed selections requested by this retry."""
        with self._lock:
            if self._phase not in {SessionPhase.OPEN, SessionPhase.PUBLISHING}:
                raise RuntimeError('This export session has stopped')
            selected = tuple(self._errors) if keys is None else tuple(
                key for key in dict.fromkeys(keys) if key in self._errors)
            if not selected:
                return ()
            self._planning_count += len(selected)
            for key in selected:
                self._pending_tracks += len(self._intents[key].logical_ids)
                self._status[key] = 'pending'
                self._pending_intents.append(key)
                del self._errors[key]
            self._events += 1
            return selected

    def start_asset(self, key, filename):
        with self._lock:
            if self._phase not in {SessionPhase.OPEN, SessionPhase.PUBLISHING} or key not in self._assets:
                raise ValueError('Copy callback has no current admitted asset')
            if key in self._verified:
                return False
            if self._active_asset not in (None, key):
                raise RuntimeError('A different asset still owns this session copy turn')
            if self._active_asset == key:
                return False
            self._active_asset = key
            self._active_work = (0, 0)
            if self._assets[key].kind == 'audio':
                self._filename = str(filename)
            self._events += 1
            return True

    def verify_asset(self, key):
        with self._lock:
            if self._phase not in {SessionPhase.OPEN, SessionPhase.PUBLISHING} or key not in self._assets:
                raise ValueError('Verification callback has no current admitted asset')
            if key in self._verified:
                return False
            if self._active_asset != key:
                raise ValueError('Verification callback does not own the active physical asset')
            self._verified.add(key)
            asset = self._assets[key]
            self._audio_done += int(asset.kind == 'audio' and asset.requires_transfer)
            self._active_asset = None
            self._active_work = (0, 0)
            self._events += 1
            return True

    def observe_work(self, key, done, total):
        with self._lock:
            if (self._phase not in {SessionPhase.OPEN, SessionPhase.PUBLISHING}
                    or self._active_asset != key or type(done) is not int or type(total) is not int
                    or total <= 0 or done < 0 or done > total):
                return False
            if (done, total) == self._active_work:
                return False
            self._active_work = (done, total)
            self._events += 1
            return True

    def seal(self):
        with self._lock:
            if (self._phase != SessionPhase.OPEN or self._ticket is not None or self._active_asset is not None
                    or any(value != 'ready' for value in self._status.values())
                    or set(self._assets) != self._verified):
                return None
            if self._seal is not None and self._seal.revision == self._revision:
                return self._seal
            self._sequence += 1
            self._seal = PublicationSeal(self.operation_id, self._revision, self._sequence)
            return self._seal

    def begin_publication(self, seal: PublicationSeal | None):
        with self._lock:
            if (seal is None or self._phase != SessionPhase.OPEN or self._seal is not seal
                    or seal.revision != self._revision or seal.operation_id != self.operation_id):
                raise ValueError('Catalog publication seal was superseded by an addition')
            self._publishing = seal
            self._phase = SessionPhase.PUBLISHING
            self._events += 1

    def finish_publication(self, seal: PublicationSeal | None):
        """Call only after backend durable ACK/readback and owned worker joins."""
        with self._lock:
            if seal is None or self._publishing is not seal or self._phase != SessionPhase.PUBLISHING:
                raise ValueError('Catalog result has no current publication owner')
            self._publishing = None
            self._seal = None
            self._phase = SessionPhase.COMPLETE if seal.revision == self._revision else SessionPhase.OPEN
            self._events += 1
            return self._phase == SessionPhase.COMPLETE

    def stop(self, *, cancelled=False, error=''):
        with self._lock:
            if self._phase == SessionPhase.COMPLETE:
                return
            self._phase = SessionPhase.CANCELLED if cancelled else SessionPhase.FAILED
            if error:
                self._errors['session'] = str(error)
            self._events += 1

    def snapshot(self):
        with self._lock:
            active = self._assets.get(self._active_asset) if self._active_asset is not None else None
            ordinal = self._audio_done + int(active is not None and active.kind == 'audio'
                                            and active.requires_transfer)
            return SessionSnapshot(self.operation_id, self.binding, self._revision, self._events,
                self._phase, self._audio_done, ordinal, *self._active_work, self._audio_total,
                None if self._unresolved else self._audio_total, self._unresolved,
                self._planning_count > 0 and self._phase in {SessionPhase.OPEN, SessionPhase.PUBLISHING},
                self._filename, tuple(dict.fromkeys(self._errors.values())),
                self._pending_tracks, self._ledger_sequence > 0, self._retained_tracks)

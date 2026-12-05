"""Exact-source metadata slots with permanent scoped precedence over legacy files.

Pair directories are durable no-fallback markers. Permission publication uses
an injected canonical StateArea; this module never constructs or recovers one.
Only absent slots may be published by the Save owner. Existing
accepted permissions and unknown occupants remain independently owned.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Callable, Iterator

from .rekordbox_write import WriteProofError
from .state_io import StateArea, sync_dir

NAMESPACE = 'metadata-permissions-v1'
SCOPE_FORMAT = 'soundbox-metadata-permission-scope-v1'
MAX_BYTES = 65536
FileEpoch = tuple[int, int, int, int, int]


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _encode(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _epoch(value: os.stat_result) -> FileEpoch:
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise WriteProofError('Metadata permission contains a duplicate JSON key')
        result[key] = value
    return result


def decode_authority(raw: bytes):
    from .rekordbox_metadata_field_store import FieldAuthority
    value = json.loads(raw, object_pairs_hook=_unique)
    if type(value) is not dict or set(value) != set(FieldAuthority.__dataclass_fields__):
        raise WriteProofError('Metadata permission has an unknown authority format')
    return FieldAuthority(**value)


@dataclass(frozen=True)
class DirectoryObservation:
    path: Path
    identity: tuple[int, int] | None


@dataclass(frozen=True)
class PermissionFile:
    path: Path
    raw: bytes | None
    epoch: FileEpoch | None


@dataclass(frozen=True)
class PermissionSlot:
    data_root: Path
    source: str
    library_id: str
    field: str
    profile: str
    directories: tuple[DirectoryObservation, ...]
    descriptor: PermissionFile
    scoped: PermissionFile
    legacy: PermissionFile | None
    pair_entries: tuple[str, ...]

    @property
    def scoped_precedence(self) -> bool:
        return self.directories[-1].identity is not None

    @property
    def active_file(self) -> PermissionFile:
        if self.scoped_precedence:
            return self.scoped
        if self.legacy is None:
            raise WriteProofError('The legacy metadata permission was not observed')
        return self.legacy

    @property
    def signature(self) -> str:
        return _digest(repr(self).encode())


@dataclass(frozen=True)
class PermissionCatalog:
    slots: tuple[PermissionSlot, ...]
    signature: str

    @property
    def authorities(self) -> dict:
        result = {}
        for slot in self.slots:
            authority = authority_from_slot(slot)
            if authority is not None:
                result[slot.field, slot.profile] = authority
        return result


def pair_directory(data_root: Path, source, library_id: str, field: str, profile: str) -> Path:
    from .rekordbox_metadata_field_store import validate_profile
    validate_profile(field, profile)
    scope = _digest((str(source) + '\0' + library_id).encode())
    pair = _digest((field + '\0' + profile).encode())
    return Path(data_root) / NAMESPACE / scope / pair


def _directory(path: Path, *, private: bool) -> DirectoryObservation:
    try:
        value = path.lstat()
    except FileNotFoundError:
        return DirectoryObservation(path, None)
    if (not stat.S_ISDIR(value.st_mode) or value.st_uid != os.getuid()
            or private and value.st_mode & 0o077 or path != path.resolve()):
        raise WriteProofError('Metadata permission directory is unowned, public or redirected')
    return DirectoryObservation(path, (value.st_dev, value.st_ino))


def read_permission_file(path: Path, *, parent_exists: bool = True) -> PermissionFile:
    if not parent_exists:
        return PermissionFile(path, None, None)
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return PermissionFile(path, None, None)
    try:
        value = os.fstat(descriptor)
        if (not stat.S_ISREG(value.st_mode) or value.st_uid != os.getuid()
                or value.st_nlink != 1 or not 0 < value.st_size <= MAX_BYTES):
            raise WriteProofError('Metadata permission is not a bounded owned single-link file')
        before = _epoch(value)
        with os.fdopen(descriptor, 'rb', closefd=False) as source:
            raw = source.read(MAX_BYTES + 1)
        current = path.lstat()
        if (len(raw) != value.st_size or _epoch(os.fstat(descriptor)) != before
                or _epoch(current) != before or not stat.S_ISREG(current.st_mode)
                or current.st_uid != os.getuid() or current.st_nlink != 1):
            raise WriteProofError('Metadata permission changed while reading its slot')
        return PermissionFile(path, raw, before)
    finally:
        os.close(descriptor)


def capture_permission_slot(data_root, source, library_id, field, profile, *, include_legacy=True) -> PermissionSlot:
    from .rekordbox_metadata_field_store import authority_filename
    data_root = Path(data_root)
    if not data_root.is_absolute() or not library_id or type(library_id) is not str:
        raise WriteProofError('Metadata permission needs an exact local source scope')
    pair = pair_directory(data_root, source, library_id, field, profile)
    paths = (data_root, data_root / NAMESPACE, pair.parent, pair)
    observed = []
    missing = False
    for index, path in enumerate(paths):
        item = DirectoryObservation(path, None) if missing else _directory(path, private=index > 0)
        observed.append(item)
        missing = missing or item.identity is None
    if observed[0].identity is None:
        raise WriteProofError('The application metadata permission directory is absent')
    exists = observed[-1].identity is not None
    descriptor = read_permission_file(pair / 'scope.json', parent_exists=exists)
    scoped = read_permission_file(pair / 'authority.json', parent_exists=exists)
    legacy = None
    if include_legacy or not exists:
        legacy = read_permission_file(data_root / authority_filename(field, profile=profile))
    entries: tuple[str, ...] = ()
    if exists:
        names = []
        for entry in pair.iterdir():
            names.append(entry.name)
            if len(names) > 8:
                raise WriteProofError('The scoped metadata permission contains too many retained entries')
        entries = tuple(sorted(names))
    after = tuple(_directory(item.path, private=index > 0) if item.identity is not None
                  else DirectoryObservation(item.path, None) for index, item in enumerate(observed))
    # Positive absence is rechecked too; a newly appearing directory is not ours.
    for item in observed:
        if item.identity is None and os.path.lexists(item.path):
            raise WriteProofError('Metadata permission namespace appeared during observation')
    if tuple(observed) != after:
        raise WriteProofError('Metadata permission namespace changed during observation')
    return PermissionSlot(data_root, str(source), library_id, field, profile,
                          tuple(observed), descriptor, scoped, legacy, entries)


def _source_binding(source: str) -> dict:
    path = Path(source)
    info = path.lstat()
    parent = path.parent.lstat()
    if (path != path.resolve() or not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid() or info.st_nlink != 1
            or not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid()):
        raise WriteProofError('The metadata permission source was replaced or redirects')
    return dict(source_identity=[info.st_dev, info.st_ino],
                parent_identity=[parent.st_dev, parent.st_ino])


def _scope_value(slot: PermissionSlot, authority):
    from .metadata_protocol_catalog import qualification_for
    return dict(format=SCOPE_FORMAT, database=slot.source, library_id=slot.library_id,
                field=slot.field, profile=slot.profile,
                application_version=authority.application_version,
                schema_sha256=authority.schema_sha256,
                qualification_sha256=qualification_for(slot.field, slot.profile).digest,
                **_source_binding(slot.source))


def authority_from_slot(slot: PermissionSlot):
    try:
        selected = slot.active_file
        if selected.raw is None:
            return None
        authority = decode_authority(selected.raw)
        if ((authority.database, authority.library_id, authority.field, authority.profile)
                != (slot.source, slot.library_id, slot.field, slot.profile)):
            return None
        if slot.scoped_precedence:
            if slot.pair_entries != ('authority.json', 'scope.json') or slot.descriptor.raw is None:
                return None
            descriptor = json.loads(slot.descriptor.raw, object_pairs_hook=_unique)
            if type(descriptor) is not dict or _encode(descriptor) != _encode(_scope_value(slot, authority)):
                return None
        return authority if authority.accepted else None
    except (OSError, ValueError, TypeError, KeyError, WriteProofError):
        return None


def permission_slot_state(slot: PermissionSlot) -> str:
    if authority_from_slot(slot) is not None:
        return 'enabled'
    file = slot.active_file
    if file.raw is None:
        return 'incomplete' if slot.scoped_precedence else 'absent'
    try:
        authority = decode_authority(file.raw)
    except (OSError, ValueError, TypeError, WriteProofError):
        return 'needs-attention'
    if (authority.database, authority.library_id) != (slot.source, slot.library_id):
        return 'other-library'
    return 'disabled' if not authority.accepted else 'needs-attention'


def load_current_authority(data_root, source, library_id, field, profile):
    try:
        slot = capture_permission_slot(data_root, source, library_id, field, profile, include_legacy=False)
        return authority_from_slot(slot)
    except (OSError, ValueError, TypeError, WriteProofError):
        return None


def capture_permission_catalog(data_root, source, library_id) -> PermissionCatalog:
    from .rekordbox_metadata_field_store import PROFILE_PAIRS
    slots = tuple(capture_permission_slot(data_root, source, library_id, field, profile,
                                         include_legacy=False) for field, profile in PROFILE_PAIRS)
    signature = _digest(_encode([slot.signature for slot in slots]))
    return PermissionCatalog(slots, signature)


@contextmanager
def permission_mutation_lock(data_root: Path, identity: tuple[int, int]) -> Iterator[int]:
    descriptor = os.open(data_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        current = os.fstat(descriptor)
        if ((current.st_dev, current.st_ino) != identity
                or _directory(data_root, private=False).identity != identity):
            raise WriteProofError('The metadata permission directory changed')
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise WriteProofError('Another metadata permission operation is finishing') from error
        yield descriptor
    finally:
        os.close(descriptor)


def _check_slot_for_publication(slot: PermissionSlot, authority) -> None:
    if (authority.database, authority.library_id, authority.field, authority.profile) != (
            slot.source, slot.library_id, slot.field, slot.profile) or not authority.accepted:
        raise WriteProofError('The proposed permission does not match its selected slot')
    # A scoped marker records deliberate revocation or an incomplete operation.
    # Reopening Save never re-enables it or borrows an older legacy permission.
    if slot.scoped_precedence:
        raise WriteProofError('The scoped metadata permission needs attention before saving')
    state = permission_slot_state(slot)
    if state not in ('absent', 'other-library'):
        raise WriteProofError('The existing metadata permission must remain unchanged')


def publish_permission_slots(slots: tuple[PermissionSlot, ...], authorities: tuple,
                             *, area: StateArea, guard: Callable[[], None]) -> tuple:
    """Publish new independent permissions; no native database operation occurs."""
    if not slots or len(slots) != len(authorities):
        raise WriteProofError('Metadata permission publication lost its selected profiles')
    data_root = slots[0].data_root
    identity = slots[0].directories[0].identity
    if area.root != data_root or identity is None or any(slot.data_root != data_root for slot in slots):
        raise WriteProofError('Metadata permission publication lost its actual state area')
    with permission_mutation_lock(data_root, identity):
        with area.lock:
            guard()
            for name in ('.state-transaction', '.state-retired'):
                if os.path.lexists(data_root / name):
                    raise WriteProofError('Finish canonical publication recovery before enabling metadata permissions')
            for slot in slots:
                fresh = capture_permission_slot(data_root, slot.source, slot.library_id,
                                                slot.field, slot.profile)
                if fresh != slot:
                    raise WriteProofError('The observed metadata permission slot changed before publication')
            changes: dict[str, bytes | Path | None] = {}
            selected = []
            for slot, authority in zip(slots, authorities, strict=True):
                if authority_from_slot(slot) == authority:
                    selected.append(authority)
                    continue
                _check_slot_for_publication(slot, authority)
                pair = slot.scoped.path.parent
                for directory in (data_root / NAMESPACE, pair.parent, pair):
                    if not os.path.lexists(directory):
                        directory.mkdir(mode=0o700)
                        sync_dir(directory.parent)
                    _directory(directory, private=True)
                # Creating this owned pair marker intentionally survives a later
                # failed transaction: legacy fallback must not resurrect it.
                changes[str((pair / 'scope.json').relative_to(data_root))] = _encode(_scope_value(slot, authority))
                changes[str((pair / 'authority.json').relative_to(data_root))] = _encode(asdict(authority))
                selected.append(authority)
            expected_slots = tuple(capture_permission_slot(data_root, slot.source, slot.library_id,
                slot.field, slot.profile) for slot in slots)
            guard()
            for slot, expected in zip(slots, expected_slots, strict=True):
                if capture_permission_slot(data_root, slot.source, slot.library_id,
                                           slot.field, slot.profile) != expected:
                    raise WriteProofError('The metadata permission slot changed before durable publication')
            if changes:
                area.publish(changes)
            guard()
            for slot, authority in zip(slots, selected, strict=True):
                actual = load_current_authority(data_root, slot.source, slot.library_id,
                                               slot.field, slot.profile)
                if actual != authority:
                    raise WriteProofError('Published metadata permission failed independent durable readback')
            return tuple(selected)

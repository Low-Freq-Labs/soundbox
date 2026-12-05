"""Qualify the actual user library for an explicit existing metadata Save.

Package semantics and a fresh copied-source observation issue only missing
source-scoped field permissions. No source SQL, recovery replay, UI or native
acceptance flag is exposed. Song eligibility, request capture and durable native
ACK remain with the existing shared writer after this operation returns.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import stat
import tempfile
from typing import Callable, Iterator

from . import metadata_protocol_catalog as catalog
from . import metadata_permission_repository as permissions
from .native_recovery_scope import pending_read_scopes
from .native_source_ownership import source_writer_ownership
from .rekordbox_analysis_store import shared_root
from .rekordbox_installations import installed_rekordbox
from .rekordbox_tags import _schema
from .rekordbox_write import RecoveryRequired, WriteProofError, _connect
from .rekordbox_compatibility import native_versions_compatible
from .state_io import StateArea


@dataclass(frozen=True)
class MetadataSourceFacts:
    database: str
    library_id: str
    property_version: str
    schema_sha256: str
    source_epoch: permissions.FileEpoch
    source_parent_identity: tuple[int, int]
    installations: tuple[tuple[str, str], ...]
    recovery_root: str
    recovery_identity: tuple[int, int] | None


@dataclass(frozen=True)
class _SourceAccess:
    facts: MetadataSourceFacts
    connection: object
    verify: Callable[[], None]


def _epoch(value: os.stat_result) -> permissions.FileEpoch:
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _closed() -> None:
    from .rekordbox_write import assert_rekordbox_closed
    assert_rekordbox_closed()


def _refuse_state_recovery(data_root: Path) -> None:
    for name in ('.state-transaction', '.state-retired'):
        if os.path.lexists(data_root / name):
            raise RecoveryRequired('Finish canonical publication recovery before changing metadata permissions')


def _recovery_identity(root: Path) -> tuple[int, int] | None:
    try:
        info = root.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or root != root.resolve()):
        raise RecoveryRequired('The exact native recovery directory redirects or has unsafe ownership')
    return info.st_dev, info.st_ino


def _pending_recovery(data_root: Path, source: Path, root: Path, source_owner) -> None:
    if pending_read_scopes(source, data_root, source_owner=source_owner):
        raise RecoveryRequired('Finish pending native recovery before changing metadata permissions')
    for name in ('transaction.json', 'grid-transaction'):
        if os.path.lexists(root / name):
            raise RecoveryRequired('Finish pending native recovery before changing metadata permissions')


@contextmanager
def metadata_source_owner(data_root, source, library_id: str, *, guard: Callable[[], None]) -> Iterator[_SourceAccess]:
    """Read-only exact-source owner, also usable for disabling stale grants.

    No accepted FieldAuthority, field store, source SQL write or recovery replay
    belongs here. The source's logical DBID/property version remain mandatory.
    """
    from .rekordbox_db import _copy_stable_snapshot
    data_root = Path(data_root)
    source = Path(source)
    if (type(library_id) is not str or not library_id or '\0' in library_id
            or data_root != data_root.resolve() or not data_root.is_absolute()):
        raise WriteProofError('Metadata permission needs its current explicit native source')
    data_info = data_root.lstat()
    if not stat.S_ISDIR(data_info.st_mode) or data_info.st_uid != os.getuid():
        raise WriteProofError('Metadata permission lost its application data owner')
    root = shared_root(data_root, source, library_id)
    if root.is_relative_to(source.parent) or source.is_relative_to(root):
        raise WriteProofError('Metadata recovery overlaps the native source')
    guard()
    _refuse_state_recovery(data_root)
    _closed()
    with source_writer_ownership(source) as owner:
        guard()
        owner.verify()
        _pending_recovery(data_root, source, root, owner)
        recovery_id = _recovery_identity(root)
        recovery_fd = None
        source_fd = None
        try:
            # Existing root locks are joined without creating observation state.
            # The physical source owner also excludes a newly created root.
            if recovery_id is not None and os.path.lexists(root / 'writer.lock'):
                recovery_fd = os.open(root / 'writer.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                info = os.fstat(recovery_fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
                    raise WriteProofError('The shared native writer lock changed ownership')
                try:
                    fcntl.flock(recovery_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise WriteProofError('Another native source operation is finishing') from error
            before = source.lstat()
            source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            opened = os.fstat(source_fd)
            if _epoch(before) != _epoch(opened):
                raise WriteProofError('The native source changed before metadata observation')
            installations = tuple((str(item.bundle), item.version) for item in installed_rekordbox())
            with tempfile.TemporaryDirectory(prefix='soundbox-metadata-admission-') as directory:
                copy = Path(directory).resolve() / 'master.db'
                _copy_stable_snapshot(source, copy)
                connection = _connect(copy, readonly=True)
                try:
                    rows = list(connection.execute('SELECT DBID,DBVersion FROM djmdProperty'))
                    if (len(rows) != 1 or type(rows[0][0]) is not str or rows[0][0] != library_id
                            or type(rows[0][1]) is not str or rows[0][1] != catalog.PROPERTY_VERSION):
                        raise WriteProofError('The actual native library identity or property version changed')
                    facts = MetadataSourceFacts(str(source), library_id, rows[0][1], _schema(connection),
                        _epoch(opened), (source.parent.stat().st_dev, source.parent.stat().st_ino),
                        installations, str(root), recovery_id)
                    if (_epoch(os.fstat(source_fd)) != facts.source_epoch
                            or _epoch(source.lstat()) != facts.source_epoch):
                        raise WriteProofError('The native source changed during copied observation')
                    owner.verify()
                    guard()
                    _closed()
                    _pending_recovery(data_root, source, root, owner)
                    def verify():
                        guard()
                        owner.verify()
                        _closed()
                        _pending_recovery(data_root, source, root, owner)
                        if (_epoch(os.fstat(source_fd)) != facts.source_epoch
                                or _epoch(source.lstat()) != facts.source_epoch
                                or _recovery_identity(root) != recovery_id
                                or tuple((str(item.bundle), item.version) for item in installed_rekordbox())
                                   != facts.installations):
                            raise WriteProofError('The native source or recovery owner changed during permission publication')
                    verify()
                    yield _SourceAccess(facts, connection, verify)
                    verify()
                finally:
                    connection.close()
        finally:
            if source_fd is not None:
                os.close(source_fd)
            if recovery_fd is not None:
                os.close(recovery_fd)


def prepare_save_permissions(data_root, source, library_id, pairs, *, area: StateArea,
                             guard: Callable[[], None]) -> tuple:
    """Bind package-qualified fields to this Save's actual source on its worker.

    Existing accepted grants remain untouched. Revoked, malformed or incomplete
    slots are never re-enabled by Save. Every eventual song write still performs
    its own exact eligibility, value, raw predecessor and full-row comparisons.
    """
    from .rekordbox_metadata_field_store import FieldAuthority, profile_formats
    if type(pairs) not in (tuple, list) or not pairs or len(set(pairs)) != len(pairs):
        raise WriteProofError('Metadata admission needs distinct selected field profiles')
    qualifications = tuple(catalog.qualification_for(field, profile) for field, profile in pairs)
    data_root = Path(data_root)
    if area.root != data_root:
        raise WriteProofError('Metadata admission lost its selected canonical state owner')
    with metadata_source_owner(data_root, source, library_id, guard=guard) as access:
        facts = access.facts
        versions = {version for _bundle, version in facts.installations}
        if (not versions or not all(native_versions_compatible(catalog.APPLICATION_VERSION, version)
                                    for version in versions)
                or facts.schema_sha256 != catalog.SCHEMA_SHA256):
            raise WriteProofError('This rekordbox version or database schema is not supported for metadata saves')
        slots = tuple(permissions.capture_permission_slot(data_root, source, library_id, field, profile)
                      for field, profile in pairs)
        observed_version = max(versions, key=lambda value: (tuple(int(part) for part in value.split('.')), value))
        authorities = tuple(FieldAuthority(str(source), library_id, facts.schema_sha256,
            item.field, item.profile, True, application_version=observed_version,
            format=profile_formats(item.profile)[2])
            for item in qualifications)
        missing_slots = []
        missing_authorities = []
        selected_authorities = []
        for slot, authority in zip(slots, authorities, strict=True):
            current = permissions.authority_from_slot(slot)
            if current is not None:
                if ((current.database, current.library_id, current.schema_sha256, current.field,
                     current.profile, current.format) !=
                    (authority.database, authority.library_id, authority.schema_sha256, authority.field,
                     authority.profile, authority.format)
                        or not native_versions_compatible(current.application_version, observed_version)):
                    raise WriteProofError('The existing metadata permission belongs to another source binding')
                selected_authorities.append(current)
                continue
            if permissions.permission_slot_state(slot) not in ('absent', 'other-library'):
                raise WriteProofError('This metadata permission needs attention before saving')
            missing_slots.append(slot)
            missing_authorities.append(authority)
            selected_authorities.append(authority)
        access.verify()
        if missing_slots:
            permissions.publish_permission_slots(tuple(missing_slots), tuple(missing_authorities),
                                                 area=area, guard=access.verify)
        access.verify()
        return tuple(selected_authorities)



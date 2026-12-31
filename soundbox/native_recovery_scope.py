"""Find unfinished native recovery in the normal shared-root namespace.

Physical aliases retain separate lexical authorities and recovery roots. A
pending transaction in another spelling's root blocks the selected source; this
module never adopts that transaction or grants its recovery permission. Exact
selected-source scopes return to the existing authority-bound domain dispatcher.
Arbitrary recovery roots and an uninterrupted lease through a later reader
snapshot remain outside this normal-layout guard.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Iterator

from .native_source_ownership import NativeSourceOwnership, source_writer_ownership
from .rekordbox_write import RecoveryRequired


MAX_SHARED_ROOTS = 4096
_FORMATS = frozenset((
    'soundbox-native-cues-v1',
    'soundbox-native-mytag-v1',
    'soundbox-native-tag-definitions-v1',
    'soundbox-native-tag-definition-delete-v1',
    'soundbox-native-tag-definition-rename-v1',
    'soundbox-native-tag-order-v1',
    'soundbox-native-metadata-v1', 'soundbox-native-metadata-batch-v1',
    'soundbox-native-metadata-field-v1',
    'soundbox-native-metadata-field-v2',
    'soundbox-native-metadata-field-v3',
    'soundbox-native-metadata-field-v4',
    'soundbox-native-metadata-field-v5',
    'soundbox-native-playlists-v1',
    'soundbox-native-grid-v1',
    'soundbox-native-registration-v1',
    'soundbox-native-analysis-v1',
    'soundbox-native-cbr-analysis-v1',
    'soundbox-native-removal-v1',
    'soundbox-native-media-conversion-v1',
    'soundbox-native-media-locator-v1',
))


@dataclass(frozen=True)
class PendingNativeRecovery:
    """Routing facts only; the original domain must validate its full evidence."""

    source: str
    library_id: str
    root: Path


def _root_key(source: str, library_id: str) -> str:
    return hashlib.sha256((source + '\0' + library_id).encode()).hexdigest()[:24]


def _physical_identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _directory_epoch(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid,
            info.st_mtime_ns, info.st_ctime_ns)


def _file_epoch(info: os.stat_result) -> tuple[int, ...]:
    return (*_directory_epoch(info), info.st_nlink, info.st_size)


def _owned_directory(info: os.stat_result, *, private: bool) -> bool:
    return (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and (not private or not info.st_mode & 0o077))


def _owned_file(info: os.stat_result) -> bool:
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and info.st_uid == os.getuid())


@contextmanager
def _directory(path: Path, *, private: bool) -> Iterator[int]:
    before = path.lstat()
    if path != path.resolve() or not _owned_directory(before, private=private):
        raise RecoveryRequired('Shared native recovery directory is unproved; evidence preserved')
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if _directory_epoch(os.fstat(descriptor)) != _directory_epoch(before):
            raise RecoveryRequired('Shared native recovery directory changed before capture')
        yield descriptor
        if (_directory_epoch(os.fstat(descriptor)) != _directory_epoch(before)
                or _directory_epoch(path.lstat()) != _directory_epoch(before)
                or path != path.resolve()):
            raise RecoveryRequired('Shared native recovery directory changed during capture')
    finally:
        os.close(descriptor)


def _entry(directory: int, name: str) -> os.stat_result | None:
    try:
        return os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _read_record(directory: int, name: str, before: os.stat_result) -> dict:
    if not _owned_file(before):
        raise RecoveryRequired('Shared native recovery record is unproved; evidence preserved')
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(descriptor, 'rb') as stream:
        if _file_epoch(os.fstat(stream.fileno())) != _file_epoch(before):
            raise RecoveryRequired('Shared native recovery record changed before capture')
        # Legacy playlist and other domain readers have no generic JSON-byte
        # ceiling. Process unfinished records sequentially without introducing
        # one here; work can be proportional to those existing journal bytes.
        body = stream.read()
        after = _entry(directory, name)
        if (after is None or _file_epoch(after) != _file_epoch(before)
                or _file_epoch(os.fstat(stream.fileno())) != _file_epoch(before)):
            raise RecoveryRequired('Shared native recovery record changed during capture')
    record = json.loads(body)
    if type(record) is not dict:
        raise RecoveryRequired('Shared native recovery record has no known scope')
    return record


def _pending_record(directory: int) -> dict | None:
    journal = _entry(directory, 'transaction.json')
    if journal is not None:
        return _read_record(directory, 'transaction.json', journal)
    payloads = _entry(directory, 'grid-transaction')
    if payloads is None:
        return None
    if not _owned_directory(payloads, private=True):
        raise RecoveryRequired('Unproved native grid retirement is preserved')
    name = 'current-grid.json'
    completed = _entry(directory, name)
    if completed is None:
        name = 'grid-completed.json'
        completed = _entry(directory, name)
    if completed is None:
        raise RecoveryRequired('Unfinished native grid retirement has no scoped receipt')
    record = _read_record(directory, name, completed)
    if record.get('format') != 'soundbox-native-grid-v1':
        raise RecoveryRequired('Unrecognized native grid retirement is preserved')
    return record


def _scope(record: dict, root: Path) -> PendingNativeRecovery:
    source = record.get('source')
    library_id = record.get('library_id')
    file_id = record.get('source_file_id')
    if (record.get('format') not in _FORMATS
            or type(source) is not str or not source or len(source) > 4096 or '\0' in source
            or type(library_id) is not str or not library_id or len(library_id) > 4096 or '\0' in library_id
            or type(file_id) is not list or len(file_id) != 2
            or any(type(value) is not int or value < 0 for value in file_id)):
        raise RecoveryRequired('Unrecognized shared native recovery scope; evidence preserved')
    database = Path(source)
    if (not database.is_absolute() or database.name != 'master.db'
            or database.is_relative_to('/Volumes') or database != database.resolve()
            or root.name != _root_key(source, library_id)):
        raise RecoveryRequired('Shared native recovery lost its original source/root binding')
    info = database.lstat()
    if not _owned_file(info) or list(_physical_identity(info)) != file_id:
        raise RecoveryRequired('Shared native recovery source identity is stale or replaced')
    return PendingNativeRecovery(source, library_id, root)


def _scan(database: Path, data_root: Path, *, writer_root: Path | None = None) -> tuple[PendingNativeRecovery, ...]:
    container = data_root / 'rekordbox_recovery' / 'tag-writes'
    if not data_root.is_absolute() or container != container.resolve():
        raise RecoveryRequired('The shared native recovery namespace redirects')
    try:
        container.lstat()
    except FileNotFoundError:
        return ()
    selected_identity = _physical_identity(database.stat())
    pending = []
    with _directory(container, private=False) as directory:
        with os.scandir(directory) as entries:
            names: list[str] = []
            for entry in entries:
                if len(names) >= MAX_SHARED_ROOTS:
                    raise RecoveryRequired('Shared native recovery exceeds its scoped root bound')
                names.append(entry.name)
        for name in sorted(names):
            # Only these names belong to the normal shared-root layout.
            # Arbitrary pilot/recovery roots retain their separate contracts.
            if len(name) != 24 or any(char not in '0123456789abcdef' for char in name):
                continue
            root = container / name
            if root == writer_root:
                continue  # The original domain freshly validates its own root.
            with _directory(root, private=True) as scope_directory:
                record = _pending_record(scope_directory)
                if record is None:
                    continue
                scope = _scope(record, root)
                recorded_identity = _physical_identity(Path(scope.source).lstat())
                if recorded_identity != selected_identity:
                    continue  # Only an exact current foreign identity is disjoint.
                if scope.source != str(database):
                    raise RecoveryRequired('Another spelling of this native source has unfinished recovery; use its original scope')
                if writer_root is not None:
                    raise RecoveryRequired('Another original library scope has unfinished native recovery')
                pending.append(scope)
    return tuple(pending)


def _read_observation(database: Path) -> tuple:
    """Observe reader identity without imposing the native writer path policy."""
    info = database.stat()
    return (str(database.resolve()), info.st_dev, info.st_ino,
            info.st_mode, info.st_nlink, info.st_uid)


def _writer_shape(database: Path) -> bool:
    if (not database.is_absolute() or database != database.resolve()
            or database.name != 'master.db' or database.is_relative_to('/Volumes')):
        return False
    return (_owned_file(database.lstat())
            and _owned_directory(database.parent.lstat(), private=False))


def pending_read_scopes(database: Path, data_root: Path, *,
                        source_owner: NativeSourceOwnership | None = None) -> tuple[PendingNativeRecovery, ...]:
    """Worker preflight before snapshot: route exact scopes, refuse aliases.

    Ordinary reader filenames, ownership and redirects retain their independent
    read policy. Eligible native writer shapes use a short physical mutex for
    capture only; other reader targets use stable stat/resolve observation. The
    caller dispatches original-scope recovery with its fresh permission before
    copying. This return value is neither authority nor a continuous read lease.
    """
    database = Path(database)
    data_root = Path(data_root)
    if source_owner is not None:
        if type(source_owner) is not NativeSourceOwnership or source_owner.database != database:
            raise RecoveryRequired('Recovery observation lost its exact physical source owner')
        source_owner.verify()
    try:
        container = data_root / 'rekordbox_recovery' / 'tag-writes'
        try:
            container.lstat()
        except FileNotFoundError:
            # A reader's ordinary /var spelling needs no native namespace
            # policy when none exists. A redirected recovery parent, including
            # a dangling one, is existing evidence rather than proved absence.
            try:
                recovery_parent = (data_root / 'rekordbox_recovery').lstat()
            except FileNotFoundError:
                return ()
            if stat.S_ISLNK(recovery_parent.st_mode):
                raise RecoveryRequired('The shared native recovery namespace redirects')
            return ()
        if not data_root.is_absolute() or container != container.resolve():
            raise RecoveryRequired('The shared native recovery namespace redirects')
        before = _read_observation(database)
        if source_owner is not None:
            pending = _scan(database, data_root)
            source_owner.verify()
        elif _writer_shape(database):
            with source_writer_ownership(database) as owner:
                pending = _scan(database, data_root)
                owner.verify()
        else:
            pending = _scan(database, data_root)
        if _read_observation(database) != before:
            raise RecoveryRequired('The selected source changed during recovery observation')
        return pending
    except (OSError, ValueError, TypeError, MemoryError, RecursionError) as exc:
        raise RecoveryRequired('Shared native recovery cannot be proved; evidence preserved') from exc


def guard_writer_recovery(database: Path, recovery_root: Path, library_id: str) -> None:
    """Under the physical writer owner, refuse unfinished sibling scopes.

    Keep arbitrary roots supported without claiming they can discover each
    other. Normal shared roots retain their exact source/DBID-derived names.
    """
    database = Path(database)
    recovery_root = Path(recovery_root)
    if (recovery_root.parent.name != 'tag-writes'
            or recovery_root.parent.parent.name != 'rekordbox_recovery'
            or recovery_root.name != _root_key(str(database), library_id)):
        return
    try:
        _scan(database, recovery_root.parents[2], writer_root=recovery_root)
    except (OSError, ValueError, TypeError, MemoryError, RecursionError) as exc:
        raise RecoveryRequired('Shared native recovery cannot be proved; evidence preserved') from exc

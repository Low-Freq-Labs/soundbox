"""Private, flat recovery archives under the domain's exclusive source lease.

Only the creating writer enrolls an archive. The digest belongs in its native
receipt and the independent durable ACK. Call retirement only after validating
both, under the same lease, with a domain-derived path outside user backups.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat

from .device_staging import exclusive_rename
from .rekordbox_write import RecoveryRequired
from .native_source_ownership import source_writer_ownership
from .native_recovery_scope import guard_writer_recovery
from .state_io import atomic_bytes, sync_dir

_SEAL = '.sealed'
_RETIRING = '.retiring'
# A removal may have several analysis and artwork resources per selection.
_MAX_SEAL_BYTES = 64 * 1024 * 1024


def _require(condition: bool) -> None:
    if not condition:
        raise RecoveryRequired('Private transaction evidence changed; preserve for recovery')


def _identity(info: os.stat_result) -> list[int]:
    return [info.st_dev, info.st_ino, getattr(info, 'st_birthtime_ns', 0)]


def _owner(folder: Path, operation_id: str) -> dict:
    info = folder.lstat()
    _require(folder == folder.resolve() and stat.S_ISDIR(info.st_mode)
             and info.st_uid == os.getuid() and not info.st_mode & 0o077 and bool(operation_id))
    return dict(format='soundbox-private-archive-v1', operation=operation_id,
                directory=_identity(info), path=str(folder))


def _encode(value: dict) -> bytes:
    raw = json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
    _require(len(raw) <= _MAX_SEAL_BYTES)
    return raw


def _present(path: Path, parent: int | None = None) -> bool:
    try:
        os.stat(path if parent is None else path.name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def require_not_retiring(folder: Path) -> None:
    """The sibling proof survives removal of the last payload and directory."""
    _require(not _present(folder.with_name(folder.name + _RETIRING)))


def create_archive(folder: Path, operation_id: str) -> None:
    """Require a new directory even if an existing one appears empty."""
    _require(folder.parent.resolve() == folder.parent and bool(operation_id))
    require_not_retiring(folder)
    folder.mkdir(mode=0o700)
    atomic_bytes(folder / _SEAL, _encode(_owner(folder, operation_id)))
    sync_dir(folder.parent)


def _epoch(info: os.stat_result) -> list[int]:
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid())
    return [*_identity(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _check_file(directory: int, name: str, digest: str) -> list[int]:
    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    epoch = _epoch(info)
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory), 'rb') as stream:
        _require(_epoch(os.fstat(stream.fileno())) == epoch)
        _require(hashlib.file_digest(stream, 'sha256').hexdigest() == digest)
        _require(_epoch(os.fstat(stream.fileno())) == epoch)
    return epoch


def _read(path: Path) -> bytes:
    info = path.lstat()
    epoch = _epoch(info)
    limit = _MAX_SEAL_BYTES if path.name == _SEAL or path.name.endswith(_RETIRING) else 1024 * 1024
    _require(info.st_size <= limit)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        _require(_epoch(os.fstat(stream.fileno())) == epoch)
        data = stream.read(info.st_size + 1)
        _require(len(data) == info.st_size)
        _require(_epoch(os.fstat(stream.fileno())) == epoch and _epoch(path.lstat()) == epoch)
        return data


def check_archive(folder: Path, operation_id: str, expected: dict[str, str], seal_sha256: str) -> None:
    """Validate a sealed baseline without enrolling or mutating evidence."""
    _require(isinstance(seal_sha256, str) and len(seal_sha256) == 64)
    _require(_seal(folder, operation_id, expected, publish=False) == seal_sha256)


def seal_archive(folder: Path, operation_id: str, expected: dict[str, str]) -> str | None:
    return _seal(folder, operation_id, expected, publish=True)


def _seal(folder: Path, operation_id: str, expected: dict[str, str], *, publish: bool) -> str | None:
    """Bind only the exact evidence already verified by the domain. Legacy stays untouched."""
    owner = _owner(folder, operation_id)
    require_not_retiring(folder)
    names = set(os.listdir(folder))
    _require(_RETIRING not in names)
    if _SEAL not in names:
        return None
    _require(bool(expected) and names - {_SEAL} == set(expected))
    marker = folder / _SEAL
    original = _read(marker)
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _require(_identity(os.fstat(directory)) == owner['directory'])
        files = {name: [_check_file(directory, name, digest)[:3], digest]
                 for name, digest in expected.items()}
    finally:
        os.close(directory)
    sealed = _encode(dict(owner, files=files))
    _require(_owner(folder, operation_id) == owner and _read(marker) == original)
    if original != sealed:
        _require(publish and original == _encode(owner))
        atomic_bytes(marker, sealed)
    return hashlib.sha256(sealed).hexdigest()


def retire_archive(folder: Path, operation_id: str, seal_sha256: str) -> None:
    """For a single archive whose independent durable ACK has been checked."""
    prepared = prepare_retirement(folder, operation_id, seal_sha256)
    retire_prepared(prepared)


def prepare_retirement(folder: Path, operation_id: str, seal_sha256: str, *,
                       receipt_sha256: str | None = None, proof_last: str | None = None) -> Prepared | None:
    """Under the source lease, verify expensive hashes before acquiring the state lock."""
    _require(isinstance(seal_sha256, str) and len(seal_sha256) == 64 and bool(operation_id))
    _require(folder.parent.resolve(strict=True) == folder.parent)
    pending = folder.with_name(folder.name + _RETIRING)
    present = _present(folder)
    resuming = _present(pending)
    if not present and not resuming:
        return None
    if present:
        _owner(folder, operation_id)
    marker = pending if resuming else folder / _SEAL
    _require(_present(marker))
    raw = _read(marker)
    _require(hashlib.sha256(raw).hexdigest() == seal_sha256)
    record = json.loads(raw)
    files = record.pop('files', None)
    _require(record.get('operation') == operation_id and record.get('path') == str(folder))
    _require(isinstance(files, dict) and bool(files))
    if receipt_sha256 is not None:
        _require('result.json' in files and files['result.json'][1] == receipt_sha256)
    epochs = {}
    if present:
        _require(record == _owner(folder, operation_id))
        directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            _require(_identity(os.fstat(directory)) == record['directory'])
            names = set(os.listdir(directory))
            remaining = names if resuming else names - {_SEAL}
            _require(remaining <= files.keys() if resuming else remaining == files.keys())
            for name in sorted(remaining):
                identity, digest = files[name]
                epochs[name] = _check_file(directory, name, digest)
                _require(epochs[name][:3] == identity)
        finally:
            os.close(directory)
    proofs: tuple[str, ...] = ()
    if epochs and proof_last is not None:
        _require(proof_last in epochs)
        proofs = (proof_last,)
        if receipt_sha256 is not None and proof_last != 'result.json' and len(epochs) > 1:
            _require('result.json' in epochs)
            proofs = ('result.json', proof_last)
    return Prepared(folder, marker, raw, present, epochs, proofs)


@dataclass(frozen=True)
class Prepared:
    folder: Path
    marker: Path
    raw: bytes
    present: bool
    epochs: dict[str, list[int]]
    proofs: tuple[str, ...] = ()

    @property
    def resuming(self) -> bool:
        return self.marker.name != _SEAL

    def recheck(self) -> None:
        _require(self.folder.parent.resolve(strict=True) == self.folder.parent)
        _require(_present(self.folder) == self.present)
        _require(_read(self.marker) == self.raw)
        if self.present:
            record = json.loads(self.raw)
            record.pop('files')
            _require(record == _owner(self.folder, record['operation']))
            expected = set(self.epochs)
            if not self.resuming:
                expected.add(_SEAL)
            _require(set(os.listdir(self.folder)) == expected)
            for name in self.epochs:
                _require(_epoch((self.folder / name).lstat()) == self.epochs[name])


def retire_prepared(*archives: Prepared | None) -> None:
    """Recheck the entire group under both locks before touching any member."""
    for archive in archives:
        if archive is not None:
            archive.recheck()
    for archive in archives:
        if archive is not None:
            _remove(archive)


def _remove(archive: Prepared) -> None:
    folder = archive.folder
    pending = folder.with_name(folder.name + _RETIRING)
    record = json.loads(archive.raw)
    record.pop('files')
    parent = os.open(folder.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        archive.recheck()
        if archive.present:
            directory = os.open(folder.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            try:
                _require(_identity(os.fstat(directory)) == record['directory'])
                # Keep the seal until even removal of the empty directory is durable.
                if not archive.resuming:
                    exclusive_rename(directory, _SEAL, parent, pending.name)
                    os.fsync(parent)
                    os.fsync(directory)
                # A restart must still be able to validate the operation until
                # every payload deletion is durable, even on a resumed cleanup.
                payloads = sorted(archive.epochs.keys() - archive.proofs)
                for name in (*payloads, *archive.proofs):
                    if name in archive.proofs:
                        os.fsync(directory)
                    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    _require(_epoch(info) == archive.epochs[name])
                    os.unlink(name, dir_fd=directory)
                os.fsync(directory)
                _require(_owner(folder, record['operation']) == record)
                os.rmdir(folder.name, dir_fd=parent)
                os.fsync(parent)
            finally:
                os.close(directory)
        _require(_read(pending) == archive.raw)
        _require(_identity(os.fstat(parent)) == _identity(folder.parent.lstat()))
        os.unlink(pending.name, dir_fd=parent)
        os.fsync(parent)
    finally:
        os.close(parent)


def enrolled(folder: Path) -> bool:
    """A seal moved for retirement is never evidence of a legacy directory."""
    _require(folder.resolve(strict=True) == folder)
    require_not_retiring(folder)
    return _present(folder / _SEAL)


def require_unsealed(folder: Path, operation_id: str) -> None:
    """An unstarted preparation can only be renewed by its original owner."""
    marker = folder / _SEAL
    owner = _owner(folder, operation_id)
    _require(enrolled(folder) and _read(marker) == _encode(owner))


@contextmanager
def retirement_lease(root: Path, ack):
    """Match native writer lock order without creating a missing recovery root."""
    source = Path(ack.source)
    with source_writer_ownership(source) as owner:
        info = source.stat()
        _require((info.st_dev, info.st_ino) == ack.source_file_id)
        guard_writer_recovery(source, root, ack.library_id)
        _owner(root, ack.operation_id)
        lock = root / 'writer.lock'
        epoch = _epoch(lock.lstat())
        fd = os.open(lock, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            _require(_epoch(os.fstat(fd)) == epoch)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _require(_epoch(lock.lstat()) == epoch)
            for name in ('transaction.json', 'grid-transaction'):
                _require(not _present(root / name))
            owner.verify()
            yield owner
        finally:
            os.close(fd)


def verify_native_rows(ack, validate):
    """Check a private snapshot under the source lease, then fence cleanup under both locks."""
    from .rekordbox_write import _connect, _identity as library_identity, encrypted_backup

    source = Path(ack.source)

    def epochs():
        database = _epoch(source.lstat())
        _require(tuple(database[:2]) == ack.source_file_id)
        result: list[list[int] | None] = [database]
        for suffix in ('-wal', '-journal'):
            try:
                info = source.with_name(source.name + suffix).lstat()
            except FileNotFoundError:
                result.append(None)
            else:
                result.append(_epoch(info))
        return result

    before = epochs()

    def recheck():
        _require(epochs() == before)

    with encrypted_backup(source) as snapshot:
        conn = _connect(snapshot, readonly=True)
        try:
            _require(library_identity(conn) == (ack.library_id, '6000'))
            validate(conn)
        finally:
            conn.close()
    recheck()
    return recheck


def read_seal(folder: Path) -> str:
    """Read a sealed receipt digest. Callers must separately prove its contents."""
    _require(folder.resolve(strict=True) == folder)
    raw = _read(folder / _SEAL)
    record = json.loads(raw)
    _require(isinstance(record, dict) and bool(record.pop('files', None)))
    _require(record == _owner(folder, record.get('operation')))
    return hashlib.sha256(raw).hexdigest()

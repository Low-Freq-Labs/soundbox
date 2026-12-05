"""Disable one existing exact-source field/profile permission, never issue one.

The desktop source owner supplies its existing physical/recovery-root lease and
canonical lifecycle guard. Exact slot comparisons use that cooperating-app
discipline; they do not provide a kernel conditional rename against an arbitrary
external writer. A failed publication never authorizes restoring an old grant.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
from typing import Callable

from . import rekordbox_metadata_field_store as permissions
from . import metadata_permission_repository as repository
from .rekordbox_write import WriteProofError

_MAX_PERMISSION_BYTES = 65536
FileEpoch = tuple[int, int, int, int, int]


@dataclass(frozen=True)
class PermissionRevocation:
    """Exact observed accepted slot; source admission remains the caller's job."""

    data_root: Path
    authority: permissions.FieldAuthority
    raw: bytes
    epoch: FileEpoch
    parent_identity: tuple[int, int]
    namespace: repository.PermissionSlot | None = None


@dataclass(frozen=True)
class RevokedPermission:
    authority: permissions.FieldAuthority
    previous_sha256: str
    disabled_sha256: str


def _epoch(info: os.stat_result) -> FileEpoch:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _parent_identity(data_root: Path) -> tuple[int, int]:
    info = data_root.lstat()
    if (not data_root.is_absolute() or data_root != data_root.resolve()
            or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()):
        raise WriteProofError('Metadata permission directory changed or redirects')
    return info.st_dev, info.st_ino


def _read_slot(data_root: Path, authority: permissions.FieldAuthority):
    slot = _capture_slot(data_root, authority)
    selected = slot.active_file
    if selected.raw is None or selected.epoch is None or len(selected.raw) > _MAX_PERMISSION_BYTES:
        raise WriteProofError('The selected metadata permission is unavailable')
    parent = _parent_identity(selected.path.parent)
    expected = slot.directories[-1 if slot.scoped_precedence else 0].identity
    if parent != expected:
        raise WriteProofError('The selected metadata permission parent changed')
    return selected.raw, selected.epoch, parent


def _capture_slot(data_root: Path, authority: permissions.FieldAuthority):
    return repository.capture_permission_slot(data_root, authority.database,
        authority.library_id, authority.field, authority.profile)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise WriteProofError('Metadata permission contains duplicate keys')
        result[key] = value
    return result


def _authority(raw: bytes) -> permissions.FieldAuthority:
    value = json.loads(raw, object_pairs_hook=_unique_object)
    if type(value) is not dict or set(value) != set(permissions.FieldAuthority.__dataclass_fields__):
        raise WriteProofError('Metadata permission has an unknown authority shape')
    return permissions.FieldAuthority(**value)


def capture_permission(data_root: Path, authority: permissions.FieldAuthority) -> PermissionRevocation:
    """Capture only a currently accepted slot matching the prepared exact grant.

    Disabled, foreign, malformed and replaced occupants are never adopted. This
    reads one resolved slot and validates its existing namespace/source binding.
    It never opens source SQL or creates permission.
    """
    if type(authority) is not permissions.FieldAuthority or authority.accepted is not True:
        raise WriteProofError('Revocation requires an existing accepted metadata permission')
    data_root = Path(data_root)
    namespace = _capture_slot(data_root, authority)
    if repository.authority_from_slot(namespace) != authority:
        raise WriteProofError('The selected metadata permission namespace changed')
    raw, epoch, parent = _read_slot(data_root, authority)
    if _authority(raw) != authority:
        raise WriteProofError('The selected metadata permission changed; refresh its prepared grants')
    capture = PermissionRevocation(data_root, authority, raw, epoch, parent, namespace)
    _verify_namespace(capture, namespace)
    return capture


def _verify_namespace(capture: PermissionRevocation, expected: repository.PermissionSlot,
                      *, stage=None) -> None:
    namespace = capture.namespace
    if namespace is None:
        raise WriteProofError('The selected metadata permission namespace is unavailable')
    fresh = _capture_slot(capture.data_root, capture.authority)
    if stage is not None:
        _verify_stage(fresh.active_file.path.parent, stage)
        name = stage[0]
        if fresh.scoped_precedence:
            fresh = replace(fresh, pair_entries=tuple(entry for entry in fresh.pair_entries if entry != name))
    if fresh != expected or repository.authority_from_slot(namespace) != capture.authority:
        raise WriteProofError('The selected metadata permission namespace or source binding changed')


def _verify_stage(parent, stage):
    name, descriptor, epoch, payload = stage
    path = parent / name
    current = path.lstat()
    opened = os.fstat(descriptor)
    if (not stat.S_ISREG(current.st_mode) or current.st_uid != os.getuid()
            or current.st_nlink != 1 or _epoch(current) != epoch or _epoch(opened) != epoch
            or os.pread(descriptor, len(payload) + 1, 0) != payload
            or _epoch(os.fstat(descriptor)) != epoch or _epoch(path.lstat()) != epoch):
        raise WriteProofError('The owned metadata revocation stage changed')


def _verify_capture(capture: PermissionRevocation, *, stage=None) -> None:
    raw, epoch, parent = _read_slot(capture.data_root, capture.authority)
    if (raw != capture.raw or epoch != capture.epoch or parent != capture.parent_identity
            or _authority(raw) != capture.authority):
        raise WriteProofError('The observed metadata permission slot changed before revocation')
    if capture.namespace is not None:
        _verify_namespace(capture, capture.namespace, stage=stage)
    elif stage is not None:
        _verify_stage(capture.data_root, stage)


@contextmanager
def _permission_mutation_lock(capture: PermissionRevocation):
    """All permission publishers share this actual AppData directory lock."""
    identity = (capture.namespace.directories[0].identity if capture.namespace is not None
                else capture.parent_identity)
    if identity is None:
        raise WriteProofError('The metadata permission directory is absent')
    with repository.permission_mutation_lock(capture.data_root, identity) as descriptor:
        yield descriptor


def _publish_disabled(capture: PermissionRevocation, disabled: permissions.FieldAuthority,
                      payload: bytes, guard: Callable[[], None]) -> None:
    """Stage first, then compare the exact slot under continuous app ownership."""
    with _permission_mutation_lock(capture):
        guard()
        _verify_capture(capture)
        path = (capture.namespace.active_file.path if capture.namespace is not None else
                capture.data_root / permissions.authority_filename(disabled.field, profile=disabled.profile))
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if (_parent_identity(path.parent) != capture.parent_identity
                    or (os.fstat(directory).st_dev, os.fstat(directory).st_ino) != capture.parent_identity):
                raise WriteProofError('The selected metadata permission directory changed')
            _publish_disabled_in_parent(capture, disabled, payload, guard, path.name, directory)
        finally:
            os.close(directory)


def _publish_disabled_in_parent(capture, disabled, payload, guard, filename, directory):
    """The AppData mutex and pinned active parent outlive the staged entity."""
    stage = '.' + filename + '.revoke-' + secrets.token_hex(16)
    descriptor = os.open(stage, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, 'wb', closefd=False) as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(descriptor)
        staged = os.fstat(descriptor)
        current_stage = os.stat(stage, dir_fd=directory, follow_symlinks=False)
        if (_epoch(current_stage) != _epoch(staged) or not stat.S_ISREG(current_stage.st_mode)
                or current_stage.st_nlink != 1 or current_stage.st_uid != os.getuid()):
            raise WriteProofError('The staged disabled metadata permission changed')
        guard()
        _verify_capture(capture, stage=(stage, descriptor, _epoch(staged), payload))
        os.replace(stage, filename, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
        current, epoch, parent = _read_slot(capture.data_root, disabled)
        if (current != payload or parent != capture.parent_identity
                or epoch[:2] != (staged.st_dev, staged.st_ino)
                or _authority(current) != disabled):
            raise WriteProofError('Disabled metadata permission could not be independently read back')
        if capture.namespace is not None:
            active = replace(capture.namespace.active_file, raw=payload, epoch=epoch)
            expected = (replace(capture.namespace, scoped=active) if capture.namespace.scoped_precedence
                        else replace(capture.namespace, legacy=active))
            _verify_namespace(capture, expected)
    finally:
        try:
            remaining = os.stat(stage, dir_fd=directory, follow_symlinks=False)
            owned = os.fstat(descriptor)
            if (remaining.st_dev, remaining.st_ino) == (owned.st_dev, owned.st_ino):
                os.unlink(stage, dir_fd=directory)
        except FileNotFoundError:
            pass
        finally:
            os.close(descriptor)


def revoke_permission(capture: PermissionRevocation, *, guard: Callable[[], None]) -> RevokedPermission:
    """Durably write accepted=False under the caller's continuous source owner.

    The guard refuses stale source/Restore/repository ownership and unsettled
    native request/readback/ACK/retirement/recovery. It runs before publication;
    the caller must invalidate prepared capabilities even if publication raises.
    """
    if (type(capture) is not PermissionRevocation
            or type(capture.authority) is not permissions.FieldAuthority
            or capture.namespace is not None and type(capture.namespace) is not repository.PermissionSlot
            or capture.authority.accepted is not True or _authority(capture.raw) != capture.authority):
        raise WriteProofError('Revocation lost its exact accepted permission capture')
    disabled = replace(capture.authority, accepted=False)
    value = json.loads(capture.raw, object_pairs_hook=_unique_object)
    value['accepted'] = False
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                         allow_nan=False).encode('utf-8') + b'\n'
    _publish_disabled(capture, disabled, payload, guard)
    return RevokedPermission(disabled, hashlib.sha256(capture.raw).hexdigest(),
                             hashlib.sha256(payload).hexdigest())

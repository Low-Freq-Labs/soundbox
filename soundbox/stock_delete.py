"""File identity guards for device copy custody and confirmed removal.

These primitives prove current file entities; callers independently admit their
retirement. Native deletion requires its indexed selection. Rockbox playlist
retirement separately requires exact manifest ownership and text-byte proof.
No audio payload is read here.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import os
from pathlib import Path
import stat
from typing import TYPE_CHECKING
import unicodedata

from .device_staging import (
    PublicationOwnershipLost, _owned, claim_descriptor, claim_epoch as _epoch, destination_io, destination_write_failed,
    unlink_unchanged_claim,
    exclusive_rename,
)

if TYPE_CHECKING:
    from .sync import DeviceSession, VerifiedCopyReceipt


class IndexedDeleteError(RuntimeError):
    pass


def path_key(value: str | Path) -> str:
    return unicodedata.normalize('NFD', str(value).replace('\\', '/')).casefold()


def _regular(info: os.stat_result, device: int) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_dev == device


@dataclass(frozen=True)
class IndexedFile:
    relative_path: Path
    epoch: tuple[int, ...]
    parent_identity: tuple[int, int]
    dbids: tuple[int, ...] = ()

    @property
    def size(self) -> int:
        return self.epoch[2]


def capture(session: DeviceSession, relative: Path, *,
            dbids: tuple[int, ...] = ()) -> IndexedFile | None:
    """Capture a no-follow native entity without opening its audio payload."""
    try:
        with session.parent_fd(relative) as (parent, name):
            parent_stat = os.fstat(parent)
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if not _regular(info, session.mount_identity[0]):
                raise IndexedDeleteError(f'Indexed deletion target is not a regular file with one link: {relative}')
            return IndexedFile(relative, _epoch(info),
                               (parent_stat.st_dev, parent_stat.st_ino), dbids)
    except FileNotFoundError:
        session.revalidate()
        return None


def capture_verified_copy(session: DeviceSession, relative: Path, receipt: VerifiedCopyReceipt,
                          *, size: int, sha256: str) -> IndexedFile:
    """Establish cleanup custody while the original verified descriptor is live."""
    destination = session.target / relative
    with destination_io(destination, 'identity'):
        item = capture(session, relative)
        receipt.require_current(session, destination, size=size, sha256=sha256)
        if item is None:
            raise PublicationOwnershipLost('Verified new media disappeared before ownership capture')
        return item


def verify(session: DeviceSession, item: IndexedFile) -> None:
    current = capture(session, item.relative_path, dbids=item.dbids)
    if current != item:
        raise IndexedDeleteError(f'Indexed file changed after confirmation: {item.relative_path}')


def _exclusive_move(parent: int, name: str, holding: int, claim_name: str, *,
                    expected: tuple[int, tuple[int, ...]] | None = None) -> None:
    if expected is not None:
        handle, epoch = expected
        if _epoch(os.fstat(handle)) != epoch or not _owned(parent, name, handle):
            raise IndexedDeleteError(f'File changed before exclusive move: {name}')
    exclusive_rename(parent, name, holding, claim_name)


def retire(session: DeviceSession, item: IndexedFile, claim: Path, *,
           before_unlink: Callable[[], None] | None = None,
           protect_claim: bool = False) -> None:
    """Claim without replacement, prove the original open entity, then unlink.

    Rockbox checks custody at each move and stops on any disputed claim,
    including an ambiguous first observation. Other callers keep their
    existing exclusive restoration policy.
    """
    with session.parent_fd(item.relative_path) as (parent, name):
        parent_info = os.fstat(parent)
        if (parent_info.st_dev, parent_info.st_ino) != item.parent_identity:
            raise IndexedDeleteError(f'Indexed parent changed: {item.relative_path}')
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with claim_descriptor(handle):
            info = os.fstat(handle)
            if not _regular(info, session.mount_identity[0]) or _epoch(info) != item.epoch:
                raise IndexedDeleteError(f'Indexed file changed before cleanup: {item.relative_path}')
            with session.parent_fd(claim, create=True) as (holding, claim_name):
                session.revalidate()
                if protect_claim:
                    _exclusive_move(parent, name, holding, claim_name, expected=(handle, item.epoch))
                else:
                    _exclusive_move(parent, name, holding, claim_name)
                verified = False
                try:
                    with destination_io(item.relative_path, 'retirement'):
                        moved = os.fstat(handle)
                        if (not _owned(holding, claim_name, handle)
                                or moved.st_size != info.st_size
                                or moved.st_mtime_ns != info.st_mtime_ns
                                or moved.st_mode != info.st_mode):
                            raise IndexedDeleteError(f'Indexed file was replaced during cleanup: {item.relative_path}')
                        verified = True
                        if before_unlink is not None:
                            before_unlink()
                            if (not _owned(holding, claim_name, handle)
                                    or _epoch(os.fstat(handle)) != _epoch(moved)):
                                raise IndexedDeleteError(f'Claimed file changed during cleanup admission: {item.relative_path}')
                        with session.parent_fd(item.relative_path) as (current, _):
                            current_info = os.fstat(current)
                            if (current_info.st_dev, current_info.st_ino) != item.parent_identity:
                                raise IndexedDeleteError(f'Indexed parent changed during cleanup: {item.relative_path}')
                        session.revalidate()
                        if unlink_unchanged_claim(holding, claim_name, handle, moved):
                            return
                except Exception as error:
                    if destination_write_failed(error):
                        raise
                    try:
                        with destination_io(item.relative_path, 'restore'):
                            if protect_claim:
                                if not verified or isinstance(error, IndexedDeleteError):
                                    raise IndexedDeleteError(
                                        f'Cleanup stopped. Inspect {item.relative_path} and {claim}') from error
                                _exclusive_move(holding, claim_name, parent, name, expected=(handle, _epoch(moved)))
                                restored = os.fstat(handle)
                                if (not _owned(parent, name, handle)
                                        or restored.st_size != moved.st_size
                                        or restored.st_mtime_ns != moved.st_mtime_ns
                                        or restored.st_mode != moved.st_mode):
                                    raise IndexedDeleteError(
                                        f'File changed during restoration. Inspect {item.relative_path} and {claim}') from error
                            else:
                                _exclusive_move(holding, claim_name, parent, name)
                    except OSError as restore_error:
                        raise IndexedDeleteError(
                            f'{error}; claimed file retained at {claim}: {restore_error}') from restore_error
                    raise
                # A later replacement has no authority to take the original name.
                raise IndexedDeleteError(f'Claim changed during final cleanup. Evidence retained at {claim}')

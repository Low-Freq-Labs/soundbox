"""Cooperating native writers share the actual source directory's mutex.

Authority strings and recovery roots retain their exact lexical identities. This
owner only excludes concurrent writers across physical aliases; it does not
discover, authorize or recover another root's unfinished transaction. The parent
directory is locked because a database-file flock conflicts with SQLCipher on
the supported host. The database descriptor pins identity without locking it.
"""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat
from typing import Iterator

from .rekordbox_write import ConflictError, WriteProofError


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _owned_directory(info: os.stat_result) -> bool:
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()


def _owned_database(info: os.stat_result) -> bool:
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and info.st_uid == os.getuid())


class NativeSourceOwnership:
    """Descriptor identity remains valid only during source_writer_ownership."""

    def __init__(self, database: Path, parent_descriptor: int, database_descriptor: int):
        self.database = database
        self._parent_descriptor = parent_descriptor
        self._database_descriptor = database_descriptor
        self._parent_identity = _identity(os.fstat(parent_descriptor))
        self._database_identity = _identity(os.fstat(database_descriptor))
        self._active = True

    def verify(self) -> None:
        """Refuse renamed/replaced source paths before another guarded action."""
        if not self._active:
            raise WriteProofError('The native source writer owner has retired')
        try:
            parent = os.fstat(self._parent_descriptor)
            database = os.fstat(self._database_descriptor)
            current_parent = self.database.parent.lstat()
            current_database = self.database.lstat()
            if (self.database != self.database.resolve()
                    or not _owned_directory(parent)
                    or not _owned_directory(current_parent)
                    or not _owned_database(database)
                    or not _owned_database(current_database)
                    or _identity(parent) != self._parent_identity
                    or _identity(current_parent) != self._parent_identity
                    or _identity(database) != self._database_identity
                    or _identity(current_database) != self._database_identity):
                raise ConflictError('The owned native source directory or database changed')
        except OSError as exc:
            raise ConflictError('The owned native source is unavailable') from exc

    def _retire(self) -> None:
        self._active = False


@contextmanager
def source_writer_ownership(database: Path) -> Iterator[NativeSourceOwnership]:
    """Pin parent/file identity and hold a nonblocking physical directory lock.

    Hold this outside the existing recovery-root lock until every SQLCipher
    connection has closed. No source payload, sidecar, registry or authority is
    written. Closing the directory descriptor releases only this actual owner.
    """
    database = Path(database)
    if (not database.is_absolute() or database != database.resolve()
            or database.name != 'master.db' or database.is_relative_to('/Volumes')):
        raise WriteProofError('Native source ownership requires the explicit local database')
    parent_descriptor = os.open(database.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if not _owned_directory(os.fstat(parent_descriptor)):
            raise WriteProofError('The native source directory is not owned by the current user')
        try:
            fcntl.flock(parent_descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise WriteProofError('Another rekordbox operation is finishing') from exc
        database_descriptor = os.open(database.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                      dir_fd=parent_descriptor)
        try:
            owner = NativeSourceOwnership(database, parent_descriptor, database_descriptor)
            try:
                owner.verify()
                yield owner
                owner.verify()
            finally:
                owner._retire()
        finally:
            os.close(database_descriptor)
    finally:
        os.close(parent_descriptor)

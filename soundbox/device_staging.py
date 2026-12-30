"""Descriptor-pinned temporary publication; callers retain device authority."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import ctypes
import errno
import hashlib
from functools import lru_cache
import os
from pathlib import Path
import secrets
import stat
import sys
from typing import BinaryIO, Callable, ContextManager, Iterator, Literal, cast

from .operation_control import cancellation_enabled, checkpoint, measure_io, record_metric


@contextmanager
def open_parent(
    root: Path, identity: tuple[int, int], relative: Path, *, create: bool = False,
    require_destination: Callable[[], None] = lambda: None,
    observe: Callable[[Path, str], ContextManager[None]] | None = None,
) -> Iterator[tuple[int, str]]:
    """Walk only real directories on the pinned filesystem, without path reopens."""
    observe = observe or destination_io
    if relative.is_absolute() or not relative.parts or '..' in relative.parts:
        raise RuntimeError('Invalid device publication path')
    fd = os.open(root, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) != identity:
            raise RuntimeError('Device root changed before publication')
        for component in relative.parts[:-1]:
            if create:
                require_destination()
                try:
                    os.mkdir(component, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(
                component, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY,
                dir_fd=fd)
            # A failed close can still release the number for another thread.
            previous, fd = fd, child
            with observe(root, 'close'):
                os.close(previous)
            if os.fstat(fd).st_dev != identity[0]:
                raise RuntimeError('Device publication crosses the mount boundary')
        yield fd, relative.name
    finally:
        with observe(root, 'close'):
            os.close(fd)


ParentContext = Callable[..., ContextManager[tuple[int, str]]]


def _owned(fd: int, name: str, handle: int) -> bool:
    # FAT derives a regular file's inode from its allocated first cluster; the
    # identity captured for a new empty file can change after our own write.
    # Compare the current name with the still-open original, never that stale ID.
    opened = os.fstat(handle)
    if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
        return False
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    after = os.fstat(handle)
    identity = (opened.st_dev, opened.st_ino)
    return all(stat.S_ISREG(row.st_mode) and row.st_nlink == 1
               and (row.st_dev, row.st_ino) == identity
               for row in (info, after))


def claim_epoch(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, info.st_mode, info.st_nlink)


def unlink_unchanged_claim(parent: int, name: str, handle: int, moved: os.stat_result,
                           *, require_destination: Callable[[], None] = lambda: None) -> bool:
    """Check the post-move descriptor and name after all caller admission work."""
    if claim_epoch(os.fstat(handle)) != claim_epoch(moved) or not _owned(parent, name, handle):
        return False
    require_destination()
    os.unlink(name, dir_fd=parent)
    return True


@contextmanager
def _publication_parent(destination: Path, parent_fd: ParentContext, *, require_absent: bool = False,
                        ) -> Iterator[tuple[int, str, tuple[int, int]]]:
    # The caller may read a source while holding this directory. Attribute
    # only the directory operations to the destination.
    with ExitStack() as stack:
        with destination_io(destination, 'open'):
            parent, name = stack.enter_context(parent_fd(destination, create=True))
            info = os.fstat(parent)
            if require_absent:
                try:
                    os.stat(name, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    raise FileExistsError(errno.EEXIST, 'New media destination is occupied', name)
        yield parent, name, (info.st_dev, info.st_ino)


def _require_parent(destination: Path, parent_fd: ParentContext, identity: tuple[int, int],
                    name: str) -> None:
    with parent_fd(destination) as (current, leaf):
        info = os.fstat(current)
        if (info.st_dev, info.st_ino) != identity or leaf != name:
            raise RuntimeError('Device parent changed before publication')


def _require_stage(destination: Path, parent_fd: ParentContext, identity: tuple[int, int],
                   parent: int, name: str, temporary: str, handle: int) -> None:
    with destination_io(destination, 'identity'):
        _require_parent(destination, parent_fd, identity, name)
        if not _owned(parent, temporary, handle):
            raise RuntimeError('Device temporary file changed before publication')


def _open_stage(parent: int, destination: Path, mode: int) -> tuple[str, int]:
    temporary = '.soundbox-' + secrets.token_hex(16) + '.sbpart'
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with destination_io(destination, 'open'):
        return temporary, os.open(temporary, flags, mode, dir_fd=parent)


class _DeviceOutput:
    """Keep full-write semantics without a buffer that retries EIO on close."""

    def __init__(self, raw: BinaryIO, destination: Path, require_destination: Callable[[], None]):
        self.require_destination = require_destination
        self.raw = raw
        self.destination = destination

    def __getattr__(self, name: str):
        return getattr(self.raw, name)

    def write(self, data: bytes | memoryview) -> int:
        remaining = memoryview(data).cast('B')
        size = len(remaining)
        with destination_io(self.destination, 'write'):
            while remaining:
                self.require_destination()
                count = self.raw.write(remaining)
                if type(count) is not int or not 0 < count <= len(remaining):
                    raise OSError(errno.EIO, 'Invalid device write count')
                remaining = remaining[count:]
            self.require_destination()
        return size


@contextmanager
def device_output(handle: int, destination: Path, mode: Literal['w+b', 'r+b'], *, closefd: bool,
                  require_destination: Callable[[], None] = lambda: None) -> Iterator[BinaryIO]:
    with os.fdopen(handle, mode, buffering=0, closefd=closefd) as raw:
        yield cast(BinaryIO, _DeviceOutput(raw, destination, require_destination))


@contextmanager
def staged_output(
    destination: Path, parent_fd: ParentContext, revalidate: Callable[[], None],
    *, before_publish: Callable[[], None] | None = None,
    verify_previous: Callable[[int, os.stat_result], None] | None = None,
    after_publish: Callable[[int], None] | None = None, mode: int = 0o666,
    expected_previous: os.stat_result | None = None,
    replace: bool = True, destination_failed: Callable[[], bool] = lambda: False,
) -> Iterator[BinaryIO]:
    """Keep one exclusively created file open through publication and cleanup.

    Old deterministic .sbpart files belong to neither this operation nor cleanup.
    Recheck both the parent and temporary inode before publishing; cleanup uses
    the original directory descriptor even if a mount/path has been replaced.
    """
    def require_destination() -> None:
        if destination_failed():
            raise DestinationWriteError('USB failed during concurrent export planning')

    with _publication_parent(destination, parent_fd) as (fd, name, identity):
        require_destination()
        temporary, handle = _open_stage(fd, destination, mode)
        try:
            # Keep the raw descriptor through cleanup too, including exceptions
            # raised while writing or flushing the file.
            with device_output(handle, destination, 'w+b', closefd=False,
                               require_destination=require_destination) as output:
                yield output
                with destination_io(destination, 'flush'), measure_io('device_file_flush'):
                    require_destination()
                    output.flush()
                    require_destination()
                    os.fsync(output.fileno())
                revalidate()
                if before_publish is not None:
                    before_publish()
                checkpoint()
                _require_stage(destination, parent_fd, identity, fd, name, temporary, handle)
                with destination_io(destination, 'rename'):
                    if verify_previous is not None:
                        def check_parent() -> None:
                            revalidate()
                            _require_parent(destination, parent_fd, identity, name)
                        _replace_verified(fd, name, temporary, handle, verify_previous, check_parent,
                                          require_destination)
                    elif replace:
                        if expected_previous is not None:
                            current = os.stat(name, dir_fd=fd, follow_symlinks=False)
                            if (claim_epoch(current) != claim_epoch(expected_previous)
                                    or current.st_uid != expected_previous.st_uid):
                                raise OSError(f'Destination changed before replacement: {name}')
                        require_destination()
                        os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
                    else:
                        require_destination()
                        _rename_new(fd, temporary, name)
                    record_metric('device_publication_renames')
                if after_publish is not None:
                    with destination_io(destination, 'directory_flush'):
                        after_publish(fd)
        except BaseException as error:
            if not destination_write_failed(error) and not destination_failed():
                try:
                    with destination_io(destination, 'cleanup'):
                        if _owned(fd, temporary, handle):
                            require_destination()
                            os.unlink(temporary, dir_fd=fd)
                except DestinationWriteError:
                    raise
                except OSError:
                    pass  # An inaccessible mount retains only our own stage.
            raise
        finally:
            with destination_io(destination, 'close'):
                os.close(handle)


class PublicationOwnershipLost(RuntimeError):
    """A new unindexed file cannot be proved ours for safe cleanup."""
    recovery_status = 'recovery required'


@lru_cache(maxsize=1)
def _exclusive_rename_call() -> Callable[[int, bytes, int, bytes, int], int]:
    if sys.platform != 'darwin':
        raise OSError('Exclusive device publication requires macOS')
    call = ctypes.CDLL(None, use_errno=True).renameatx_np
    call.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    call.restype = ctypes.c_int
    return cast(Callable[[int, bytes, int, bytes, int], int], call)


def exclusive_rename(source_parent: int, source: str,
                     destination_parent: int, destination: str) -> None:
    """Move one leaf between already pinned parents without replacing a name.

    Callers own path admission, entity verification and interruption recovery.
    This syscall alone grants no authority over either file or directory.
    """
    if (not source or not destination or source in ('.', '..') or destination in ('.', '..')
            or '/' in source or '/' in destination):
        raise ValueError('Exclusive publication requires single leaf names')
    if _exclusive_rename_call()(source_parent, os.fsencode(source), destination_parent,
                                os.fsencode(destination), 4):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), destination)


def exclusive_rename_from_path(source: Path, destination_parent: int,
                               destination: str) -> None:
    """Restore an exact admitted path without opening its privacy-owned parent.

    Protected macOS Trash permits an exact tagged-file operation while refusing
    directory access. Its caller must verify source ownership and revalidate the
    pinned destination; the syscall never replaces a concurrently arriving leaf.
    """
    source = Path(source)
    if (not source.is_absolute() or '..' in source.parts or not destination
            or destination in ('.', '..') or '/' in destination):
        raise ValueError('Exclusive restoration requires an absolute source and destination leaf')
    if _exclusive_rename_call()(-2, os.fsencode(source), destination_parent,
                                os.fsencode(destination), 4):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), destination)


def _rename_new(parent: int, temporary: str, name: str) -> None:
    # Darwin RENAME_EXCL=4. No replacing fallback: a new media payload has no
    # authority over an occupant which appeared after planning.
    exclusive_rename(parent, temporary, parent, name)


def previous_claim(name: str) -> str:
    """Bounded recovery lookup only. Its name grants no custody."""
    return '.soundbox-' + hashlib.sha256(os.fsencode(name)).hexdigest() + '.previous'


@contextmanager
def claim_descriptor(handle: int) -> Iterator[None]:
    """Classify a destination fault before a close error can mask it."""
    try:
        with destination_io(None, 'claim'):
            yield
    finally:
        with destination_io(None, 'close'):
            os.close(handle)


def _replace_verified(parent: int, name: str, temporary: str, handle: int,
                      verify: Callable[[int, os.stat_result], None], revalidate: Callable[[], None],
                      require_destination: Callable[[], None]) -> None:
    """Keep the prior occupant until the flushed replacement owns the live name."""
    # A retry can locate a prior claim without scanning the directory. The
    # name is only a lookup key. The manifest must still prove its identity.
    claim = previous_claim(name)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        old = os.open(name, flags, dir_fd=parent)
        resume = False
    except FileNotFoundError:
        try:
            old = os.open(claim, flags, dir_fd=parent)
        except FileNotFoundError:
            require_destination()
            _rename_new(parent, temporary, name)
            return
        resume = True
    with claim_descriptor(old):
        before = os.fstat(old)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise OSError(f'Unsafe previous file at {name}')
        verify(old, before)
        if not resume:
            revalidate()
            require_destination()
            _rename_new(parent, name, claim)
            record_metric('device_claim_renames')

        def require_claim() -> os.stat_result:
            revalidate()
            moved = os.fstat(old)
            if (not _owned(parent, claim, old) or moved.st_size != before.st_size
                    or moved.st_mtime_ns != before.st_mtime_ns):
                raise OSError(f'Previous file changed during publication at {claim}')
            verify(old, before)
            revalidate()
            if claim_epoch(os.fstat(old)) != claim_epoch(moved) or not _owned(parent, claim, old):
                raise OSError(f'Previous file changed during verification at {claim}')
            return moved

        try:
            with destination_io(None, 'rename'):
                require_claim()
                if not _owned(parent, temporary, handle):
                    raise OSError(f'Staged file changed before publishing {name}')
                require_destination()
                _rename_new(parent, temporary, name)
        except Exception as error:
            # On a failed device retain both leaves for recovery. Otherwise
            # restore without taking the name from a later arrival.
            if destination_write_failed(error):
                raise
            try:
                require_claim()
                require_destination()
                _rename_new(parent, claim, name)
                record_metric('device_restore_renames')
            except DestinationWriteError:
                raise
            except OSError as restore:
                raise OSError(restore.errno, f'Previous file retained at {claim}') from error
            raise
        moved = require_claim()
        if not _owned(parent, name, handle) or not unlink_unchanged_claim(
                parent, claim, old, moved, require_destination=require_destination):
            raise OSError(f'Publication changed. Previous file retained at {claim}')


class DestinationWriteError(OSError):
    """The mounted destination rejected a payload write or durability barrier."""


def destination_write_failed(error: BaseException) -> bool:
    # A failed cleanup or close can mask the original destination fsync.
    seen: set[int] = set()
    while id(error) not in seen:
        if isinstance(error, DestinationWriteError):
            return True
        seen.add(id(error))
        previous = error.__cause__ or error.__context__
        if previous is None:
            break
        error = previous
    return False


@contextmanager
def destination_io(path: Path | None, stage: str = 'publication') -> Iterator[None]:
    """Limit EIO attribution to operations on the destination descriptor."""
    try:
        yield
    except DestinationWriteError:
        raise
    except OSError as error:
        if error.errno != errno.EIO:
            raise
        if not destination_write_failed(error):
            record_metric('device_eio_' + stage)
        failure = DestinationWriteError(errno.EIO, f'Device {stage} failed ({error.strerror})', path)
        raise failure from error


class NewFilePublication:
    """One live descriptor for an unindexed, exclusively published new file.

    It is operation-local and valid only inside new_file_output. File-level
    publication precedes the caller's actual FD readback; the caller must not
    publish an index or accept this output until that readback succeeds.
    """
    def __init__(self, destination, parent_fd, revalidate, parent, name, temporary, handle, output, identity):
        self.destination = destination
        self.parent_fd = parent_fd
        self.revalidate = revalidate
        self.parent = parent
        self.name = name
        self.temporary = temporary
        self.handle = handle
        self.output = output
        self.parent_identity = identity
        self.published = False
        self.accepted = False
        self.submitted_bytes = 0
        self.active = True

    def require_current(self) -> os.stat_result:
        if not self.active or not self.published:
            raise PublicationOwnershipLost('New media publication no longer owns its descriptor')
        self.revalidate()
        with destination_io(self.destination, 'identity'):
            with self.parent_fd(self.destination) as (current, name):
                info = os.fstat(current)
                if ((info.st_dev, info.st_ino) != self.parent_identity or name != self.name
                        or not _owned(current, name, self.handle)):
                    raise PublicationOwnershipLost('Published media changed before verification; replacement retained')
            return os.fstat(self.handle)

    def write(self, block: memoryview) -> int:
        with destination_io(self.destination, 'write'):
            written = cast(int, self.output.write(block))
            if type(written) is int and 0 < written <= len(block):
                self.submitted_bytes += written
                record_metric('device_new_submitted_bytes', written)
            return written

    def publish(self) -> None:
        if not self.active or self.published:
            raise RuntimeError('New media publication cannot be repeated')
        with destination_io(self.destination, 'flush'), measure_io('device_file_flush'):
            self.output.flush()
            os.fsync(self.handle)
            record_metric('device_new_flushed_bytes', self.submitted_bytes)
        self.revalidate()
        checkpoint()
        _require_stage(self.destination, self.parent_fd, self.parent_identity,
                       self.parent, self.name, self.temporary, self.handle)
        try:
            with destination_io(self.destination, 'rename'):
                _rename_new(self.parent, self.temporary, self.name)
        except DestinationWriteError:
            raise  # The journal and fresh attachment must resolve an uncertain rename.
        except Exception:
            # A filesystem/error boundary may report failure after moving the
            # entry. Reconcile against our still-open entity before cleanup.
            if _owned(self.parent, self.name, self.handle):
                self.published = True
            elif not _owned(self.parent, self.temporary, self.handle):
                raise PublicationOwnershipLost('New media publication outcome is uncertain; evidence retained')
            raise
        self.published = True
        self.require_current()

    def accept(self) -> None:
        self.require_current()
        self.accepted = True

    def cleanup(self) -> None:
        if self.published and not self.accepted:
            claim = '.soundbox-rejected-' + secrets.token_hex(16) + '.sbpart'
            claimed = False
            try:
                with destination_io(self.destination, 'cleanup'):
                    self.require_current()
                    # First claim the current leaf without replacing anything.
                    # A late foreign leaf is restored or retained, never disposed
                    # merely because our original entity was valid earlier.
                    _rename_new(self.parent, self.name, claim)
                    claimed = True
                    moved = os.fstat(self.handle)
                    if not _owned(self.parent, claim, self.handle):
                        raise PublicationOwnershipLost('New media was replaced during cleanup')
                    self.revalidate()
                    with self.parent_fd(self.destination) as (current, _name):
                        info = os.fstat(current)
                        if (info.st_dev, info.st_ino) != self.parent_identity:
                            raise PublicationOwnershipLost('New media parent changed during cleanup')
                    if unlink_unchanged_claim(self.parent, claim, self.handle, moved):
                        return
            except Exception as exc:
                if claimed and not destination_write_failed(exc):
                    try:
                        with destination_io(self.destination, 'cleanup'):
                            _rename_new(self.parent, claim, self.name)
                    except OSError as restore_error:
                        raise PublicationOwnershipLost(
                            f'New media cleanup is uncertain; claimed evidence retained at '
                            f'{self.destination.parent / claim}: {restore_error}') from restore_error
                raise PublicationOwnershipLost(
                    'New media could not be safely retired; replacement and recovery retained') from exc
            raise PublicationOwnershipLost(
                f'Claim changed during final cleanup. Evidence retained at {self.destination.parent / claim}')
        elif not self.published:
            with destination_io(self.destination, 'cleanup'):
                if _owned(self.parent, self.temporary, self.handle):
                    os.unlink(self.temporary, dir_fd=self.parent)


@contextmanager
def new_file_output(destination: Path, parent_fd: ParentContext,
                    revalidate: Callable[[], None]) -> Iterator[NewFilePublication]:
    """Keep a new file's original FD through exclusive rename and verification.

    No existing destination may be replaced. An exception after publication
    retires only the currently proved own unindexed entity; uncertainty retains
    evidence with an explicit recovery-required outcome. Default staged_output
    replacement and its prepublication verification semantics are unchanged.
    """
    with _publication_parent(destination, parent_fd, require_absent=True) as (parent, name, identity):
        temporary, handle = _open_stage(parent, destination, 0o666)
        publication = None
        try:
            with device_output(handle, destination, 'w+b', closefd=False) as output:
                publication = NewFilePublication(destination, parent_fd, revalidate, parent,
                                                 name, temporary, handle, output, identity)
                try:
                    yield publication
                except BaseException as error:
                    # A rejected payload normally needs retirement. After EIO
                    # keep the executing journal and avoid another rename/unlink.
                    if not destination_write_failed(error):
                        publication.cleanup()
                    raise
                else:
                    publication.cleanup()
        except Exception as exc:
            if publication is not None and publication.accepted:
                raise PublicationOwnershipLost(
                    'Verified new media finalization failed; payload and recovery retained') from exc
            raise
        finally:
            if publication is not None:
                publication.active = False
            elif _owned(parent, temporary, handle):
                os.unlink(temporary, dir_fd=parent)
            try:
                with destination_io(destination, 'close'):
                    os.close(handle)
            except OSError as exc:
                if publication is not None and publication.published:
                    raise PublicationOwnershipLost(
                        'New media descriptor retirement failed; recovery retained') from exc
                raise


def copy_stream(source: BinaryIO, output: BinaryIO, *, allow_native: bool = True) -> None:
    """Bound cancellable copies; retain native copy when cancellation is disabled."""
    # The pinned macOS Python exposes the same fcopyfile entry used by shutil.
    # Unlike shutil.copyfile, it accepts our already-open, exclusive destination.
    import posix
    fast_copy = getattr(posix, '_fcopyfile', None)
    data_only = getattr(posix, '_COPYFILE_DATA', None)
    if allow_native and not cancellation_enabled() and fast_copy is not None and data_only is not None:
        try:
            fast_copy(source.fileno(), output.fileno(), data_only)
            return
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
            source.seek(0)
            output.seek(0)
            output.truncate()
    while True:
        checkpoint()
        block = source.read(1024 * 1024)
        if not block:
            return
        checkpoint()
        with destination_io(None, 'write'):
            output.write(block)

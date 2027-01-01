"""Copy tracks and write Rockbox playlists to a target folder.

SAFETY CONTRACT (read every comment near a write):
  * Device changes stay under `target`. An explicitly provided local media
    cache can retain staging data and non-authoritative interruption evidence.
  * `dry_run=True` (the default for the `dry-run` command) performs NO writes
    at all: no mkdir, no copy, no playlist files. It only plans and reports.
  * Source files are only ever READ (copied via a temp file + atomic rename;
    see _safe_copy). They are never modified, moved, renamed, or deleted.
  * A guard refuses to run if `target` overlaps the source music library, so
    we can never write into the library.
  * Existing target files are never overwritten when their content differs;
    that is reported as a conflict and skipped.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
import os
import re
import shutil
import stat as stat_mod
import tempfile
import time
from contextlib import ExitStack, contextmanager
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, ContextManager, Iterator, TypedDict, cast

from . import artencode
from . import playlists as pl_mod
from . import metadata
from . import manifest
from . import rockbox_config
from .library import Library, Playlist
from .paths import device_music_path, is_external_device_path, is_within
from .report import PlaylistReport, SyncReport
from .operation_control import (OperationCancelled, cancellation_disabled,
    cancellation_enabled, checkpoint, phase_progress, record_metric, user_cancelled)
from .rockbox_media import RockboxMediaError
from .source_acquisition import SourceContract, SourceAcquisitionError, acquire_source
from .device_staging import (
    DestinationWriteError, NewFilePublication, PublicationOwnershipLost, copy_stream, destination_io,
    destination_write_failed, device_output, new_file_output, open_parent, staged_output,
)
from .export_snapshot import source_paths
from .ipod_export_metadata import freeze_display_rows, frozen_pair


class NotEnoughSpace(RuntimeError):
    """Raised before any write when the new files won't fit on the target device."""


class _ManifestPrecondition(TypedDict, total=False):
    expected_payload: bytes | None


def _require_copy_space(destination: Path, handle: int, size: int) -> None:
    with destination_io(destination, 'space'):
        space = os.fstatvfs(handle)
    if space.f_bavail * space.f_frsize < size:
        raise OSError(f'Insufficient device space for {destination.name}')


def _copy_metadata(destination: Path, handle: int, source: os.stat_result) -> None:
    """FAT metadata is optional, but a failing destination cannot be published."""
    try:
        with destination_io(destination, 'metadata'):
            os.fchmod(handle, stat_mod.S_IMODE(source.st_mode))
            os.utime(handle, ns=(source.st_atime_ns, source.st_mtime_ns))
    except (OSError, RuntimeError) as error:
        if destination_write_failed(error):
            raise


def _copy_epoch(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            info.st_mode, info.st_nlink, info.st_uid)


class VerifiedCopyReceipt:
    """Immediate new-copy proof, never valid outside its live FD context."""
    def __init__(self, session: DeviceSession, destination: Path, size: int, sha256: str,
                 publication: NewFilePublication, epoch: tuple[int, ...]):
        self.session = session
        self.destination = destination
        self.size = size
        self.sha256 = sha256
        self.publication = publication
        self.epoch = epoch
        self.active = True

    def require_current(self, session: DeviceSession, destination: Path, *,
                        size: int, sha256: str) -> bool:
        if (not self.active or session is not self.session or destination != self.destination
                or size != self.size or sha256 != self.sha256):
            raise PublicationOwnershipLost('Verified copy receipt no longer owns this media copy')
        if _copy_epoch(self.publication.require_current()) != self.epoch:
            raise PublicationOwnershipLost('Verified new media changed before acknowledgement')
        return True


def _sha256(path: Path, *, expected: os.stat_result | None = None) -> str:
    digest = hashlib.sha256()
    stream = (path.open("rb") if expected is None else
              os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb'))
    with stream as handle:
        if expected is not None and _copy_epoch(os.fstat(handle.fileno())) != _copy_epoch(expected):
            raise OSError(f"Media destination changed: {path}")
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            checkpoint()
            digest.update(chunk)
    return digest.hexdigest()


def _destination_stat(path: Path) -> os.stat_result | None:
    """Only absence permits a new exclusive install. Never suppress I/O failure."""
    with destination_io(path, 'identity'):
        try:
            return path.stat(follow_symlinks=False)
        except FileNotFoundError:
            return None


def _require_install(path: Path, published: os.stat_result) -> None:
    with destination_io(path, 'readback'):
        current = path.stat(follow_symlinks=False)
        if current.st_nlink != 1 or _copy_epoch(current) != _copy_epoch(published):
            raise OSError(f"Copied payload failed verification: {path}")


def _destination_payload(path: Path, size: int, digest: str) -> tuple[os.stat_result | None, bool]:
    """Return the observed occupant and exact match for a regular destination leaf."""
    existing = _destination_stat(path)
    if existing is None:
        return None, False
    if not stat_mod.S_ISREG(existing.st_mode) or existing.st_nlink != 1:
        raise OSError(f"Invalid media destination: {path}")
    with destination_io(path, 'readback'):
        matches = existing.st_size == size and _sha256(path, expected=existing) == digest
        if _copy_epoch(path.stat(follow_symlinks=False)) != _copy_epoch(existing):
            raise OSError(f"Media destination changed: {path}")
        return existing, matches


def _destination_key(path: str) -> str:
    """FAT-safe identity: slash-normalized, Unicode-normalized, case-folded."""
    normalized = "/" + "/".join(
        part for part in str(path).replace("\\", "/").split("/") if part)
    return unicodedata.normalize("NFD", normalized).casefold()


@contextmanager
def _create_absent_export_root(
        requested: Path, expected: Path, sources: list[Path],
) -> Iterator[os.stat_result]:
    """Create only absent components, retaining the first opened root identity.

    mkdir has no returned entity descriptor. A replacement before its first
    no-follow open remains an unresolved boundary; later observations must not
    repin the root or remove an uncertain occupant.
    """
    assert_target_safe(requested, sources)
    if requested.resolve() != expected:
        raise RuntimeError('Export target changed before root creation')
    parent = expected
    missing = []
    while True:
        try:
            observed = parent.lstat()
        except FileNotFoundError:
            missing.append(parent.name)
            parent = parent.parent
            continue
        if not stat_mod.S_ISDIR(observed.st_mode):
            raise RuntimeError('Export root parent is not a real directory')
        break
    if not missing:
        raise RuntimeError(f'Device target appeared during export planning: {expected}')
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    descriptor = os.open(parent, flags)
    try:
        opened = os.fstat(descriptor)
        if (opened.st_dev, opened.st_ino) != (observed.st_dev, observed.st_ino):
            raise RuntimeError('Export root parent changed before creation')
        for component in reversed(missing):
            current = parent.lstat()
            if (not stat_mod.S_ISDIR(current.st_mode)
                    or (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino)):
                raise RuntimeError('Export root parent changed during creation')
            if requested.resolve() != expected:
                raise RuntimeError('Export target alias changed during root creation')
            # EEXIST is a conflict, including an arriving link or directory.
            os.mkdir(component, dir_fd=descriptor)
            child = os.open(component, flags, dir_fd=descriptor)
            try:
                created = os.fstat(child)
                named = os.stat(component, dir_fd=descriptor, follow_symlinks=False)
                if (not stat_mod.S_ISDIR(created.st_mode)
                        or not stat_mod.S_ISDIR(named.st_mode)
                        or created.st_dev != opened.st_dev
                        or (created.st_dev, created.st_ino) != (named.st_dev, named.st_ino)):
                    raise RuntimeError('Created export directory changed before identity pin')
            except BaseException:
                os.close(child)
                raise
            os.close(descriptor)
            descriptor = child
            opened = created
            parent = parent / component
        yield opened
    finally:
        os.close(descriptor)


class DeviceSession:
    """Pinned, revalidated authority for one mounted export target."""

    def __init__(
            self, target: Path, sources: list[Path], *, create: bool = True,
            allow_external_roots: bool = False, require_absent: bool = False,
            expected_target: Path | None = None):
        requested = target.expanduser()
        self._allow_external_roots = bool(allow_external_roots)
        if require_absent:
            if not create:
                raise ValueError('Absent export root admission requires creation')
            expected = expected_target if expected_target is not None else requested.resolve()
            with _create_absent_export_root(requested, expected, sources) as created:
                self.target = expected
                self._device = created.st_dev
                self._inode = created.st_ino
                assert_target_safe(requested, sources)
                if requested.resolve(strict=True) != self.target:
                    raise RuntimeError('Export target alias changed after root creation')
                self.revalidate()
            return
        # A generic explicit export folder may not exist yet. Creating exactly
        # that target is the session's first and only pre-identity write.
        if create:
            assert_target_safe(requested, sources)
            requested.mkdir(parents=True, exist_ok=True)
        # This session also pins local recovery directories. Only callers
        # admitting a mounted destination may classify these reads as USB I/O.
        try:
            self.target = requested.resolve(strict=True)
            assert_target_safe(self.target, sources)
            stat = self.target.stat()
        except FileNotFoundError as error:
            raise RuntimeError(f"Device target is no longer mounted: {requested}") from error
        if not stat_mod.S_ISDIR(stat.st_mode):
            raise RuntimeError(f"Device target is no longer mounted: {requested}")
        self._device = stat.st_dev
        self._inode = stat.st_ino

    @property
    def mount_identity(self) -> tuple[int, int]:
        """Pinned filesystem/inode identity used across plan/confirm/commit."""
        return self._device, self._inode

    @staticmethod
    def _observe(path: Path, stage: str) -> ContextManager[None]:
        return destination_io(path, stage)

    def revalidate(self) -> None:
        with self._observe(self.target, 'identity'):
            current = self.target.resolve(strict=True)
            stat = current.stat()
            if (current != self.target or stat.st_dev != self._device
                    or stat.st_ino != self._inode):
                raise RuntimeError(
                    f"Device target changed or was remounted: {self.target}")

    def guard(self, path: Path) -> Path:
        self.revalidate()
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = self.target / candidate
        try:
            relative = candidate.relative_to(self.target)
        except ValueError:
            relative = candidate
        if (
            not self._allow_external_roots
            and is_external_device_path(relative)
        ):
            raise RuntimeError(
                f"REFUSING external device tree reserved for rekordbox/CDJ: "
                f"{candidate}")
        # New leaves and parents can be absent. All other lookup failures
        # must reach the transaction before it attempts another device write.
        with self._observe(candidate, 'identity'):
            effective_candidate = Path(os.path.realpath(candidate, strict=os.path.ALLOW_MISSING))
        if not effective_candidate.is_relative_to(self.target):
            raise RuntimeError(
                f"REFUSING path outside device target: {candidate}")
        if (
            not self._allow_external_roots
            and is_external_device_path(
                effective_candidate.relative_to(self.target))
        ):
            raise RuntimeError(
                f"REFUSING external device tree reserved for rekordbox/CDJ: "
                f"{candidate}")
        return candidate

    def _require_destination(self) -> None:
        """Sessions with concurrent writers can veto further device mutations."""

    @contextmanager
    def parent_fd(self, path: Path, *, create: bool = False) -> Iterator[tuple[int, str]]:
        target = self.guard(path)
        relative = target.relative_to(self.target)
        with open_parent(self.target, self.mount_identity, relative, create=create,
                         observe=self._observe, require_destination=self._require_destination) as parent:
            self.revalidate()
            yield parent

    def _staged_output(self, destination: Path, *, replace: bool = True):
        return staged_output(destination, self.parent_fd, self.revalidate, replace=replace)

    def atomic_copy(self, source: Path, destination: Path, *, expected_sha256: str = '',
                    replace: bool = True, expected_previous: os.stat_result | None = None) -> os.stat_result:
        return _safe_copy(source, self.guard(destination), session=self,
                          expected_sha256=expected_sha256, replace=replace, expected_previous=expected_previous)

    @contextmanager
    def atomic_copy_verified(self, source: Path, destination: Path, *,
                             expected_size: int, expected_sha256: str,
                             on_progress: Callable[[str, int, int], None] | None = None,
                             ) -> Iterator[VerifiedCopyReceipt]:
        """New/unindexed files only: expected copy plus one postrename FD readback.

        The returned receipt stays live only inside this context. No native
        index may publish or progress acknowledge this file before consumption.
        Rewrites and ordinary atomic_copy retain their original semantics.
        """
        if (type(expected_size) is not int or expected_size < 0
                or type(expected_sha256) is not str
                or re.fullmatch('[0-9a-f]{64}', expected_sha256) is None):
            raise ValueError('A verified new copy requires its exact captured size and SHA-256')
        destination = self.guard(destination)
        canonical = source.expanduser().resolve(strict=True)
        before = canonical.lstat()
        if not stat_mod.S_ISREG(before.st_mode) or before.st_size != expected_size:
            raise OSError('Source payload changed before verified copy')
        descriptor = os.open(canonical, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        reported = {'copying': time.monotonic(), 'verifying': time.monotonic()}
        def progress(phase, done, *, force=False):
            now = time.monotonic()
            if on_progress is not None and (force or now - reported[phase] >= 0.2):
                on_progress(phase, done, expected_size)
                reported[phase] = now
        with os.fdopen(descriptor, 'rb') as input_file, \
                new_file_output(destination, self.parent_fd, self.revalidate) as publication:
            opened = os.fstat(input_file.fileno())
            if _copy_epoch(opened) != _copy_epoch(before):
                raise OSError('Source payload changed before verified copy')
            _require_copy_space(destination, publication.handle, expected_size)
            output = publication.output
            copy_started = time.monotonic_ns()
            phase_progress('Copying to device', 0, expected_size, destination.name)
            progress('copying', 0, force=True)
            digest = hashlib.sha256()
            size = 0
            while True:
                checkpoint()
                block = input_file.read(1024 * 1024)
                if not block:
                    break
                checkpoint()
                remaining = memoryview(block)
                while remaining:
                    written = publication.write(remaining)
                    if type(written) is not int or written <= 0 or written > len(remaining):
                        raise OSError('Device copy did not write its payload bytes')
                    digest.update(remaining[:written])
                    size += written
                    remaining = remaining[written:]
                    if size > expected_size:
                        raise OSError('Source payload changed during verified copy')
                    progress('copying', size)
            progress('copying', size, force=True)
            closed = os.fstat(input_file.fileno())
            after = canonical.lstat()
            source_epoch = _copy_epoch(before)
            if (size != expected_size or digest.hexdigest() != expected_sha256
                    or source_epoch != _copy_epoch(closed) or source_epoch != _copy_epoch(after)
                    or source.resolve(strict=True) != canonical):
                raise OSError('Source payload changed during verified copy')
            record_metric('device_bytes_written', size)
            _copy_metadata(destination, publication.handle, after)
            if (source_epoch != _copy_epoch(os.fstat(input_file.fileno()))
                    or source_epoch != _copy_epoch(canonical.lstat())
                    or source.resolve(strict=True) != canonical):
                raise OSError('Source payload changed before verified publication')
            publish_started = time.monotonic_ns()
            publication.publish()
            verify_started = time.monotonic_ns()
            record_metric('device_copy_elapsed_ns', publish_started - copy_started)
            record_metric('device_publish_elapsed_ns', verify_started - publish_started)
            verified_before = publication.require_current()
            phase_progress('Verifying device copy', 0, expected_size, destination.name)
            progress('verifying', 0, force=True)
            with destination_io(destination, 'readback'):
                output.seek(0)
            copied_hash = hashlib.sha256()
            verified_size = 0
            while True:
                checkpoint()
                with destination_io(destination, 'readback'):
                    block = output.read(1024 * 1024)
                if not block:
                    break
                copied_hash.update(block)
                verified_size += len(block)
                if verified_size < expected_size:
                    progress('verifying', verified_size)
            verified_after = publication.require_current()
            if (verified_size != expected_size or copied_hash.hexdigest() != expected_sha256
                    or _copy_epoch(verified_before) != _copy_epoch(verified_after)):
                raise OSError('Published new media failed verification')
            if (source_epoch != _copy_epoch(os.fstat(input_file.fileno()))
                    or source_epoch != _copy_epoch(canonical.lstat())
                    or source.resolve(strict=True) != canonical):
                raise OSError('Source payload changed during device verification')
            # Close the read-only source before yielding a successful receipt.
            # A provider close error must still retire our unindexed output.
            input_file.close()
            record_metric('device_verify_elapsed_ns', time.monotonic_ns() - verify_started)
            record_metric('device_bytes_verified', verified_size)
            record_metric('device_new_verified_bytes', verified_size)
            progress('verifying', verified_size, force=True)
            receipt = VerifiedCopyReceipt(self, destination, expected_size, expected_sha256,
                                           publication, _copy_epoch(verified_after))
            try:
                yield receipt
                receipt.require_current(self, destination, size=expected_size, sha256=expected_sha256)
                publication.accept()
            finally:
                receipt.active = False

    def atomic_write(self, destination: Path, data: bytes, *, replace: bool = True,
                     before_publish: Callable[[], None] | None = None,
                     verify_previous: Callable[[int, os.stat_result], None] | None = None) -> os.stat_result | None:
        if replace and before_publish is None and verify_previous is None:
            with self._staged_output(destination) as output:
                output.write(data)
            return None
        # Capture the inode we actually published, never a later path occupant.
        published = None
        def capture(_parent):
            nonlocal published
            published = os.fstat(output.fileno())
        with staged_output(destination, self.parent_fd, self.revalidate, replace=replace,
                           before_publish=before_publish, verify_previous=verify_previous,
                           after_publish=capture) as output:
            output.write(data)
        return published

    def atomic_concat(self, sources: list[Path], destination: Path) -> None:
        """Concatenate verified local payloads into one atomic device file."""
        with self._staged_output(destination) as output:
            for source in sources:
                checkpoint()
                with source.open("rb") as input_file:
                    copy_stream(input_file, output, allow_native=False)

    def write_verified_range(
        self,
        source: Path,
        destination: Path,
        *,
        offset: int,
        size: int,
        sha256: str,
    ) -> None:
        """Write and verify one caller-proven unreferenced device-file range."""
        target = self.guard(destination)
        if offset < 0 or size < 0 or source.stat().st_size != size:
            raise RuntimeError(f"Invalid range write for {target}")
        with source.open("rb") as input_file:
            payload = input_file.read()
        if len(payload) != size or hashlib.sha256(payload).hexdigest() != sha256:
            raise RuntimeError(f"Range source changed before write: {source}")
        with destination_io(target, 'range'), self.parent_fd(target) as (parent, name):
            fd = os.open(name, os.O_RDWR | os.O_NOFOLLOW, dir_fd=parent)
            with device_output(fd, target, 'r+b', closefd=True) as handle:
                info = os.fstat(handle.fileno())
                if (not stat_mod.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or info.st_dev != self.mount_identity[0]):
                    raise RuntimeError(f"Range target is not a regular device file: {target}")
                if offset > info.st_size:
                    raise RuntimeError(
                        f"Range write would create a hole in {target}: {offset}>{info.st_size}")
                self.revalidate()
                handle.seek(offset)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
                handle.seek(offset)
                landed = handle.read(size)
                if len(landed) != size or hashlib.sha256(landed).hexdigest() != sha256:
                    raise RuntimeError(f"Range write failed verification: {target}@{offset}")
                current = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
                    raise RuntimeError(f"Range target changed during write: {target}")
            with self.parent_fd(target) as (current_parent, _):
                current = os.fstat(current_parent)
                original = os.fstat(parent)
                if (current.st_dev, current.st_ino) != (original.st_dev, original.st_ino):
                    raise RuntimeError(f"Range parent changed during write: {target}")
        self.revalidate()


def _fmt_size(n: int) -> str:
    """Human bytes in decimal units (matches Finder), for space messages."""
    f = float(n)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if f < 1000 or u == "TB":
            return f"{f:.1f} {u}"
        f /= 1000
    return f"{f:.1f} TB"


@dataclass
class PlannedFile:
    source: Path
    device_path: str          # '/Music/Artist/Track/Track.flac'
    target_path: Path
    size: int
    track_id: str = ""        # to look up this track's cover art
    title: str = ""
    artist: str = ""
    source_mtime_ns: int = 0
    # Canonical library file when ``source`` is a disposable Rockbox-safe
    # derivative.  Source audio itself is never modified.
    original_source: Path | None = None
    payload_profile: str = ""
    removed_embedded_images: int = 0

    @property
    def canonical_source(self) -> Path:
        return self.original_source or self.source


@dataclass(frozen=True)
class DeviceDeleteReport:
    """Exact outcome of one explicitly confirmed browser deletion."""

    deleted: int
    total: int
    errors: tuple[str, ...] = ()
    cancelled: bool = False


def _delete_device_tree(session: DeviceSession, relative: Path) -> None:
    """Delete one guarded device entry without following directory symlinks."""
    path = session.guard(relative)
    session.revalidate()
    if path.is_symlink():
        path.unlink()
        return
    if path.is_dir():
        for child in list(path.iterdir()):
            _delete_device_tree(session, child.relative_to(session.target))
        session.revalidate()
        session.guard(relative).rmdir()
        return
    path.unlink()


def delete_device_paths(
    session: DeviceSession,
    relatives: list[Path],
    *,
    on_progress: Callable[[int, int, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> DeviceDeleteReport:
    """Delete a confirmed set of paths through an already pinned session.

    The UI creates ``session`` before showing its confirmation dialog. A
    same-name remount while that dialog is open therefore fails revalidation
    instead of granting authority over the replacement volume.
    """
    normalized: list[Path] = []
    for raw in relatives:
        relative = Path(raw)
        if relative.is_absolute() or relative in {Path(), Path(".")}:
            raise RuntimeError(
                f"REFUSING non-relative device deletion path: {relative}")
        guarded = session.guard(relative)
        canonical = guarded.relative_to(session.target)
        if any(parent == canonical or parent in canonical.parents
               for parent in normalized):
            continue
        normalized = [
            item for item in normalized if canonical not in item.parents]
        normalized.append(canonical)

    total = len(normalized)
    deleted = 0
    errors: list[str] = []
    for relative in normalized:
        if should_cancel is not None and should_cancel():
            return DeviceDeleteReport(
                deleted, total, tuple(errors), cancelled=True)
        try:
            _delete_device_tree(session, relative)
            deleted += 1
        except OSError as exc:
            errors.append(f"{relative.name}: {exc}")
        if on_progress is not None:
            on_progress(deleted + len(errors), total, relative.name)
    session.revalidate()
    return DeviceDeleteReport(deleted, total, tuple(errors))


def _dirs_up_to(start_dir: Path, root: Path) -> list[Path]:
    """`start_dir` and each parent up to and including `root` (assumes start_dir is
    inside root — true for our constructed device paths)."""
    out, p = [], start_dir
    while True:
        out.append(p)
        if p == root or p.parent == p:
            break
        p = p.parent
    return out


def _clean_dir(session: DeviceSession, directory: Path, *, recursive: bool = False) -> int:
    """Inspect real device directories; unlink clutter by the same pinned parent."""
    removed = 0
    try:
        with destination_io(directory, 'cleanup'), session.parent_fd(directory / '.soundbox-clean') as (fd, _):
            parent = os.fstat(fd)
            with os.scandir(fd) as scan:
                entries = list(scan)
            for entry in entries:
                if recursive and entry.is_dir(follow_symlinks=False):
                    removed += _clean_dir(session, directory / entry.name, recursive=True)
                elif entry.name.removeprefix('._').casefold().startswith('.soundbox-rejected-'):
                    # A failed restore can leave a foreign arrival under this name.
                    continue
                elif ((entry.name.startswith('._') or entry.name.endswith('.sbpart'))
                      and entry.is_file(follow_symlinks=False)):
                    observed = entry.stat(follow_symlinks=False)
                    with session.parent_fd(directory / entry.name) as (current_fd, name):
                        current_parent = os.fstat(current_fd)
                        current = os.stat(name, dir_fd=current_fd, follow_symlinks=False)
                        if ((current_parent.st_dev, current_parent.st_ino)
                                != (parent.st_dev, parent.st_ino)
                                or (current.st_dev, current.st_ino)
                                != (observed.st_dev, observed.st_ino)
                                or not stat_mod.S_ISREG(current.st_mode)):
                            continue
                        session.revalidate()
                        os.unlink(name, dir_fd=current_fd)
                        removed += 1
    except (OSError, RuntimeError, ValueError) as error:
        if destination_write_failed(error):
            raise
        pass  # Optional clutter cleanup never follows a redirected directory.
    return removed


@destination_io(None, 'cleanup')
def clean_applefiles(
        target: Path, dirs=None, *, session: DeviceSession | None = None,
        expected_mount_identity: tuple[int, int] | None = None,
) -> int:
    """Remove AppleDouble/partial files only in real Music and Playlists trees.

    Export finalization scans only the supplied written directories, shallowly.
    An explicit manual clean recursively visits those two roots without following
    directory links. Neither mode opens or unlinks another product/source tree.
    """
    target = Path(target)
    if session is not None:
        session.revalidate()
        if target.expanduser().resolve(strict=True) != session.target:
            raise RuntimeError("Cleanup target differs from the captured device")
    if not target.is_dir():
        return 0
    if session is None:
        session = DeviceSession(target, [], create=False)
    if (expected_mount_identity is not None
            and session.mount_identity != expected_mount_identity):
        raise RuntimeError('Device target changed after export; cleanup refused')
    if dirs is None:
        removed = sum(_clean_dir(session, session.target / name, recursive=True)
                      for name in ('Music', 'Playlists'))
        session.revalidate()
        return removed
    removed = 0
    for directory in {Path(value) for value in dirs}:
        try:
            try:
                relative = directory.relative_to(target)
            except ValueError:
                relative = directory.relative_to(session.target)
            if (not relative.parts or relative.parts[0].casefold() not in ('music', 'playlists')
                    or '..' in relative.parts):
                continue
            removed += _clean_dir(session, session.target / relative)
        except ValueError:
            continue
    session.revalidate()
    return removed


def erase_device_contents(
    target: Path, sources: list[Path], *,
    expected_mount_identity: tuple[int, int] | None = None,
) -> int:
    """Permanently empty one explicitly selected mounted device.

    This is intentionally separate from ownership-based Sync pruning. It may
    remove unknown content, but only after the UI's explicit whole-device
    confirmation. The mount root itself is never removed. The SoundBox manifest
    is deleted last, so a partial erase retains its repair/eject warning rather
    than publishing an empty successful state.
    """
    # Whole-device Erase is the sole explicit exception to ordinary ownership
    # boundaries. Its confirmation names every unknown/external tree too.
    session = DeviceSession(
        Path(target), sources, create=False, allow_external_roots=True)
    if (expected_mount_identity is not None
            and session.mount_identity != expected_mount_identity):
        raise RuntimeError('Device target changed after erase confirmation')
    session.revalidate()
    entries = list(session.target.iterdir())
    ownership = manifest.manifest_path(session.target).parent
    entries.sort(key=lambda path: path == ownership)
    removed = 0
    errors: list[str] = []

    for path in entries:
        if path == ownership and errors:
            break
        try:
            session.revalidate()
            guarded = session.guard(path)
            if guarded.is_symlink():
                guarded.unlink()
            elif guarded.is_dir():
                shutil.rmtree(guarded)
            else:
                guarded.unlink()
            removed += 1
        except OSError as exc:
            errors.append(f"{path.name}: {exc}")

    session.revalidate()
    if errors:
        raise RuntimeError(
            "Device was only partially erased; its SoundBox sync record was "
            "preserved:\n" + "\n".join(errors[:10]))

    # macOS can recreate these volume-index folders while a mounted device is
    # being observed. They contain no user media and do not constitute a
    # partial SoundBox erase.
    volatile = {".fseventsd", ".Spotlight-V100", ".Trashes"}
    remaining = [
        path.name for path in session.target.iterdir()
        if path.name not in volatile
    ]
    if remaining:
        raise RuntimeError(
            "Device was not empty after erase: " + ", ".join(remaining[:10]))
    return removed


def verify_managed(target: Path, *, deep: bool = False) -> list[str]:
    """Return integrity problems for manifest-managed device files.

    Normal verification checks references and sizes. Deep Verify additionally
    rehashes every managed file, including same-size corruption.
    """
    root = Path(target).expanduser().resolve()
    session = DeviceSession(root, [], create=False)
    current = (manifest.load_composite(root, session=session)
               if manifest.has_composite_ownership(root, session=session)
               else manifest.load(root, session=session))
    issues: list[str] = []
    seen: set[str] = set()
    for device_path, row in (current.get("files") or {}).items():
        key = _destination_key(str(device_path))
        if key in seen:
            issues.append(f"destination collision: {device_path}")
            continue
        seen.add(key)
        path = root / str(device_path).lstrip("/")
        try:
            path = session.guard(path)
            resolved = path.resolve(strict=True)
            if not is_within(resolved, root) or not resolved.is_file():
                issues.append(f"missing or escaped: {device_path}")
                continue
            size = resolved.stat().st_size
            if size != int(row.get("size") or -1):
                issues.append(f"wrong size: {device_path}")
                continue
            if deep and _sha256(resolved) != str(row.get("sha256") or ""):
                issues.append(f"checksum mismatch: {device_path}")
        except (OSError, RuntimeError):
            issues.append(f"missing or unreadable: {device_path}")
    return issues


def _safe_copy(
    src: Path, dst: Path, *, revalidate: Callable[[], None] | None = None,
    session: DeviceSession | None = None, expected_sha256: str = '', replace: bool = True,
    expected_previous: os.stat_result | None = None,
) -> os.stat_result:
    """Copy file DATA to a temp file in the destination folder, then ATOMICALLY
    rename it into place.

    Writing straight to the final name means a crash / yanked USB / power loss
    mid-copy leaves a TRUNCATED file at the real name — which the next sync's
    size-only check then treats as a permanent 'conflict' and never heals. Copying
    to an exclusively created `.soundbox-*.sbpart` first means an interruption leaves
    only an orphan temp (swept by clean_applefiles), and the real file only ever
    appears complete. os.replace is atomic within one filesystem, including FAT.

    Timestamp/mode preservation is best-effort on FAT/fskit. All production calls
    use the session's pinned parent; the standalone helper pins its given parent.
    """
    published: os.stat_result | None = None

    def remember(parent: int) -> None:
        nonlocal published
        published = os.fstat(output.fileno())
        current = os.stat(dst.name, dir_fd=parent, follow_symlinks=False)
        # Rename can change ctime. Compare the post-allocation descriptor,
        # then require the named file to match its full published epoch.
        if (published.st_size != size or published.st_nlink != 1
                or _copy_epoch(published)[:4] != _copy_epoch(staged_info)[:4]
                or _copy_epoch(published) != _copy_epoch(current)):
            raise OSError(f"Published file changed: {dst}")

    if session is None:
        dst = dst.parent.resolve(strict=True) / dst.name
        parent_info = dst.parent.stat()
        identity = (parent_info.st_dev, parent_info.st_ino)

        @contextmanager
        def parent_fd(path: Path, *, create: bool = False) -> Iterator[tuple[int, str]]:
            with open_parent(dst.parent, identity, path.relative_to(dst.parent)) as parent:
                yield parent

        staging = staged_output(dst, parent_fd, revalidate or (lambda: None),
                                replace=replace, after_publish=remember, expected_previous=expected_previous)
    else:
        staging = staged_output(dst, session.parent_fd, session.revalidate,
                                replace=replace, after_publish=remember, expected_previous=expected_previous)
    with staging as output:
        canonical = src.resolve(strict=True)
        before = canonical.lstat()
        if not stat_mod.S_ISREG(before.st_mode):
            raise OSError(f'Source payload is not a regular file: {src}')
        source_epoch = _copy_epoch(before)
        size = before.st_size
        phase_progress("Verifying payload", 0, size, dst.name)
        # A captured expected digest is proved again by the independently read
        # copied bytes below. Prehashing the same source adds a redundant pass.
        # Uncontracted callers still establish their original fresh digest.
        source_hash = expected_sha256 or _sha256(src)
        _require_copy_space(dst, output.fileno(), size)
        phase_progress("Copying to device", 0, size, dst.name)
        with canonical.open('rb') as source:
            if (_copy_epoch(os.fstat(source.fileno())) != source_epoch
                    or _copy_epoch(canonical.lstat()) != source_epoch
                    or src.resolve(strict=True) != canonical):
                raise OSError(f'Source payload changed before copy: {src}')
            # A native two-FD copy cannot distinguish source and target EIO.
            if replace and not expected_sha256:
                copy_stream(source, output)
            else:
                copy_stream(source, output, allow_native=False)
            if (_copy_epoch(os.fstat(source.fileno())) != source_epoch
                    or _copy_epoch(canonical.lstat()) != source_epoch
                    or src.resolve(strict=True) != canonical):
                raise OSError(f'Source payload changed during copy: {src}')
        with destination_io(dst, 'flush'):
            output.flush()
        record_metric("device_bytes_written", size)
        record_metric("device_staged_copy_bytes", size)
        phase_progress("Verifying device copy", size, size, dst.name)
        with destination_io(dst, 'readback'):
            output.seek(0)
            copied_hash = hashlib.sha256()
            for chunk in iter(lambda: output.read(1024 * 1024), b''):
                checkpoint()
                copied_hash.update(chunk)
            if os.fstat(output.fileno()).st_size != size or copied_hash.hexdigest() != source_hash:
                message = ('Source payload changed or temporary copy failed verification'
                           if expected_sha256 else 'Temporary copy failed verification')
                raise OSError(f'{message}: {dst}')
            record_metric('device_staged_verified_bytes', size)
        if revalidate is not None:
            revalidate()
        _copy_metadata(dst, output.fileno(), before)
        with destination_io(dst, 'identity'):
            staged_info = os.fstat(output.fileno())
    assert published is not None
    record_metric('device_staged_copy_published_bytes', size)
    return published


def assert_target_safe(target: Path, sources: list[Path]) -> None:
    """Refuse to proceed if the target overlaps any source location.

    Resolve every source parent and full source freshly. The target is one
    canonical boundary for this pass and must still resolve there afterward.
    """
    requested = target.expanduser()
    target = requested.resolve()
    for src in sources:
        # Keep the two independent fresh source resolutions, including repeated
        # lexical parents: a source directory or terminal link can retarget.
        # Match is_within's existing treatment of unavailable source paths.
        try:
            parent = src.parent.expanduser().resolve()
        except (OSError, RuntimeError):
            parent = None
        overlaps = parent is not None and target.is_relative_to(parent)
        if not overlaps:
            try:
                source = src.expanduser().resolve()
            except (OSError, RuntimeError):
                source = None
            overlaps = source is not None and source.is_relative_to(target)
        if overlaps:
            raise RuntimeError(
                f"REFUSING: target {target} overlaps source library near {src.parent}. "
                "Choose a target that is outside your music library."
            )
    if requested.resolve() != target:
        raise RuntimeError('Device target changed during source overlap validation')


def plan(
    lib: Library,
    selected: list[Playlist],
    target: Path,
    derive_artists: bool = True,
    artist_overrides: dict | None = None,
    title_overrides: dict | None = None,
    existing_files: dict | None = None,
    display_rows: Mapping[str, Mapping] | None = None,
    _known_tracks=None,
) -> tuple[dict[str, PlannedFile], dict[int, list[pl_mod.M3UEntry]]]:
    """Build the copy plan + playlist entries. READ ONLY (no writes).

    Returns (unique_files_by_devicepath, entries_per_playlist_index).
    Deduplicates source files across playlists and resolves device-path
    collisions deterministically.
    """
    display_rows = freeze_display_rows(lib, display_rows, titles=title_overrides, artists=artist_overrides)
    music_root = target / "Music"
    files: dict[str, PlannedFile] = {}          # device_path -> PlannedFile
    occupied_keys: set[str] = set()            # normalized FAT file/folder identities
    occupied_sources: dict[str, str] = {}
    for path, row in (existing_files or {}).items():
        if not isinstance(row, dict) or row.get("kind") != "track":
            continue
        key = _destination_key(path)
        source = str(row.get("source") or "")
        for identity in (key, key.rsplit("/", 1)[0]):
            occupied_keys.add(identity)
            # Legacy shared folders may already have multiple sources. Never
            # reuse an ambiguous artwork directory for a new payload.
            prior = occupied_sources.get(identity, source)
            occupied_sources[identity] = source if prior == source else ""
    src_to_device: dict[str, str] = {}          # source str -> device_path
    entries_by_pl: dict[int, list[pl_mod.M3UEntry]] = {}
    observations: dict[Path, os.stat_result | None] = {}
    source_keys: dict[Path, str] = {}
    display_by_track: dict[str, tuple[str, str]] = {}
    display_by_source: dict[str, tuple[str, str]] = {}
    retained_sources = {str(row.canonical_source): row for row in (_known_tracks or {}).values()}

    for idx, plist in enumerate(selected):
        entries: list[pl_mod.M3UEntry] = []
        for track in lib.resolve(plist):
            src = track.path
            retained = (_known_tracks or {}).get(str(track.track_id))
            if retained is None:
                retained = retained_sources.get(str(src))
            if retained is not None:
                captured = frozen_pair(display_rows, track.track_id)
                if captured is None:
                    from .engine import effective_pair
                    captured = effective_pair(track, artist_overrides, title_overrides, derive_artists,
                        library=lib, stem=src.stem, registry=cast(
                            metadata.ArtistRegistry | metadata.FrozenArtistRegistry | None, lib.artist_registry))
                if (src != retained.canonical_source
                        or captured != (retained.title, retained.artist)):
                    raise RockboxMediaError('An admitted Rockbox song changed during this export')
                files.setdefault(retained.device_path, retained)
                entries.append(pl_mod.M3UEntry(retained.device_path,
                    retained.artist, retained.title))
                continue
            if src not in observations:
                try:
                    current = src.stat()
                    record_metric("source_metadata_observations")
                    observations[src] = current if stat_mod.S_ISREG(current.st_mode) else None
                except OSError:
                    observations[src] = None
            observation = observations[src]
            if observation is None:
                captured = frozen_pair(display_rows, track.track_id)
                entries.append(pl_mod.M3UEntry(None, captured[1] if captured else track.artist,
                                              captured[0] if captured else track.name))
                continue

            src_key = source_keys.get(src)
            if src_key is None:
                src_key = str(src.expanduser().resolve())
                source_keys[src] = src_key
            display = display_by_track.get(track.track_id)
            if display is None:
                display = frozen_pair(display_rows, track.track_id)
            if display is None:
                from .engine import effective_pair
                title,artist=effective_pair(track,artist_overrides,title_overrides,derive_artists,
                    library=lib,stem=src.stem,registry=cast(
                        metadata.ArtistRegistry | metadata.FrozenArtistRegistry | None,lib.artist_registry))
                display = (title, artist)
                display_by_track[track.track_id] = display
            previous_display = display_by_source.get(src_key)
            if previous_display is not None and previous_display != display:
                raise RockboxMediaError(
                    "One source file resolved to conflicting Rockbox metadata: "
                    f"{src_key}")
            display_by_source[src_key] = display
            title, artist = display
            device_path = src_to_device.get(src_key)
            if device_path is None:
                device_path = _assign_device_path(
                    src, artist, files, music_root, title,
                    occupied_keys=occupied_keys, occupied_sources=occupied_sources)
                key = _destination_key(device_path)
                for identity in (key, key.rsplit("/", 1)[0]):
                    occupied_keys.add(identity)
                    occupied_sources[identity] = src_key
                src_to_device[src_key] = device_path
                files[device_path] = PlannedFile(
                    source=src,
                    device_path=device_path,
                    target_path=target / device_path.lstrip("/"),
                    size=observation.st_size, source_mtime_ns=observation.st_mtime_ns,
                    track_id=track.track_id,
                    title=title, artist=artist,
                    original_source=src,
                )
            captured = frozen_pair(display_rows, track.track_id)
            entries.append(pl_mod.M3UEntry(device_path, captured[1] if captured else track.artist,
                                          captured[0] if captured else track.name))
        entries_by_pl[idx] = entries
    return files, entries_by_pl


def _assign_device_path(
    src: Path, artist: str, files: dict[str, PlannedFile], music_root: Path,
    name_override: str | None = None,
    *, occupied_keys: set[str] | None = None,
    occupied_sources: dict[str, str] | None = None,
) -> str:
    """Give each source its own FAT-safe audio and artwork directory."""
    base = device_music_path(src, artist, name_override=name_override)
    owners = occupied_sources
    if owners is None:
        owners = {}
        for path, planned in files.items():
            key = _destination_key(path)
            source = str(planned.canonical_source.expanduser().resolve())
            for identity in (key, key.rsplit("/", 1)[0]):
                prior = owners.get(identity, source)
                owners[identity] = source if prior == source else ""
    occupied = occupied_keys if occupied_keys is not None else set(owners)
    source = str(src.expanduser().resolve())

    def available(candidate: str) -> bool:
        key = _destination_key(candidate)
        return all(identity not in occupied or owners.get(identity) == source
                   for identity in (key, key.rsplit("/", 1)[0]))

    if available(base):
        return base
    # Disambiguate the directory too: cover.bmp is folder-scoped in Rockbox.
    # Equal artist/title with different codecs must not share either cover.
    base_path = Path(base)
    suffix = hashlib.sha1(source.encode()).hexdigest()[:6]
    counter = 1
    while True:
        token = suffix if counter == 1 else f"{suffix}-{counter}"
        folder = base_path.parent.with_name(f"{base_path.parent.name}_{token}")
        candidate = str(folder / f"{base_path.stem}_{token}{base_path.suffix}")
        if available(candidate):
            return candidate
        counter += 1


def _artwork_sides(rows: dict[str, dict]) -> set[int]:
    sides = set(artencode.ROCKBOX_COVER_SIDES)
    for path, row in rows.items():
        if row.get("kind") == "artwork":
            match = re.search(r"\.([0-9]{1,3})x\1\.bmp$", path)
            if match and 1 <= int(match.group(1)) <= 240:
                sides.add(int(match.group(1)))
    return sides


def _artwork_variants(rockbox_art_cache, sides):
    if rockbox_art_cache is None:
        return ((None, "cover.jpg"),)
    return (*((side, f"cover.{side}x{side}.bmp") for side in sides),
            (artencode.ROCKBOX_FALLBACK_SIDE, "cover.bmp"))


def _artwork_source(track_id, art_cache, rockbox_art_cache):
    if art_cache is None:
        return None
    image = art_cache.image_path(track_id)
    if image is None:
        return None
    image = Path(image).resolve(strict=True)
    info = image.stat()
    from .rockbox_media import ART_PROFILE
    profile = ART_PROFILE if rockbox_art_cache is not None else "original"
    identity = (f"{info.st_dev}:{info.st_ino}:{info.st_size}:"
                f"{info.st_mtime_ns}:{info.st_ctime_ns}:{profile}")
    return image, identity


def _artwork_current(rows, parent, source, variants, track_id):
    image, identity = source
    return all(
        (row := rows.get(str(parent / filename), {})).get("kind") == "artwork"
        and row.get("source") == str(image)
        and row.get("source_identity") == identity
        and row.get('track_id') == track_id and bool(row.get('source_sha256'))
        for _side, filename in variants)


def _bind_shared_covers(rows, selected, variants):
    """Covers belong to a folder, including tracks from earlier and appended selections."""
    names = {name for _, name in variants}
    covers = [(path, row) for path, row in rows.items()
              if row.get('kind') == 'artwork' and path.rsplit('/', 1)[-1] in names
              and not selected.isdisjoint(row.get('playlists') or ())]
    if not covers:
        return
    _include_folder_memberships(rows, covers)


def _include_folder_memberships(rows, covers):
    folders: dict[str, set[str]] = {_destination_key(path).rsplit('/', 1)[0]: set() for path, _ in covers}
    for path, row in rows.items():
        if row.get('kind') == 'track':
            members = folders.get(_destination_key(path).rsplit('/', 1)[0])
            if members is not None:
                members.update(row.get('playlists') or ())
    for path, row in covers:
        members = folders[_destination_key(path).rsplit('/', 1)[0]]
        row['playlists'] = sorted(members.union(row['playlists']))


def _export_artwork(
        planned, target, session, rows, memberships, artwork_by_parent,
        art_cache, rockbox_art_cache, exact_sides, written_dirs, *, reuse_inventory, installed,
        validate_artwork: Callable[[str], None] | None = None):
    """Artwork follows its own inputs, independently of retained audio."""
    parent = Path(planned.device_path).parent
    source = _artwork_source(planned.track_id, art_cache, rockbox_art_cache)
    if source is None:
        _validate_artwork_choice(validate_artwork, planned.track_id)
        # An unavailable local image is not an instruction to clear a cover.
        for path in artwork_by_parent.get(str(parent), ()):
            row = rows[path]
            row["playlists"] = sorted(set(row.get("playlists") or ()) | memberships)
        return
    image, identity = source
    variants = _artwork_variants(rockbox_art_cache, exact_sides)
    if reuse_inventory and _artwork_current(rows, parent, source, variants, planned.track_id):
        _validate_artwork_choice(validate_artwork, planned.track_id)
        for _side, filename in variants:
            row = rows[str(parent / filename)]
            row["playlists"] = sorted(set(row.get("playlists") or ()) | memberships)
        return
    for side, filename in variants:
        path = str(parent / filename)
        previous = rows.get(path) or {}
        entity = previous.get("published_entity") if previous.get("owned") is True else None
        prepared = rockbox_art_cache.prepare(image, side=side) if side is not None else None
        payload = prepared.payload if prepared else image
        digest = prepared.sha256 if prepared else _sha256(payload)
        size = prepared.size if prepared else payload.stat().st_size
        _validate_artwork_choice(validate_artwork, planned.track_id)
        same_payload = previous.get("sha256") == digest and previous.get("size") == size
        recovering = entity is not None and 'source_identity' not in previous
        if recovering or not (reuse_inventory and previous.get("owned") is True and same_payload):
            cover = session.guard(target / path.lstrip("/"))
            if recovering:
                # Only the previous bytes and object can authorize a retry.
                # Pass that same observation through to a changed installation.
                prior_size, prior_digest = previous.get('size'), previous.get('sha256')
                if type(prior_size) is not int or not isinstance(prior_digest, str):
                    raise _ArtworkChoiceChanged(f'Missing recovery cover evidence: {cover}')
                occupant, intact = _destination_payload(cover, prior_size, prior_digest)
                if not intact or occupant is None or manifest.playlist_entity(occupant) != entity:
                    raise _ArtworkChoiceChanged(f'Cannot verify recovery cover: {cover}')
                matches = same_payload
            else:
                occupant, matches = _destination_payload(cover, size, digest)
            present = occupant is not None
            if not matches:
                if present and previous.get("owned") is not True:
                    raise OSError(f"unowned artwork conflict at {cover}")
                published = session.atomic_copy(payload, cover, expected_sha256=digest,
                                                replace=present, expected_previous=occupant)
                _require_install(cover, published)
                entity = manifest.playlist_entity(published)
                installed.add(path)
                written_dirs.update(_dirs_up_to(cover.parent, target / "Music"))
        else:
            present = True
        rows[path] = {
            "kind": "artwork",
            **({"published_entity": entity} if entity else {}),
            "owned": bool(previous.get("owned", True)) if previous else not present,
            "source": str(image), "source_identity": identity,
            "track_id": planned.track_id,
            "source_sha256": prepared.source_sha256 if prepared else digest,
            "size": size, "sha256": digest,
            "playlists": sorted(set(previous.get("playlists") or ()) | memberships),
        }


class _ArtworkChoiceChanged(OSError):
    """Captured selected cover intent changed after earlier payloads landed."""


def _validate_artwork_choice(callback: Callable[[str], None] | None, track_id: str) -> None:
    """A changed selected cover stops this combined export honestly as partial."""
    if callback is None:
        return
    try:
        callback(track_id)
    except OperationCancelled:
        raise
    except Exception as exc:
        raise _ArtworkChoiceChanged(f'Selected artwork changed during export: {exc}') from exc


def _captured_export_manifest(target: Path, session: DeviceSession | None, *,
        expected_payload: bytes | None, expected_absent: bool) -> dict:
    """Bind explicit iPod managed selection to one fresh exact payload."""
    payload = manifest.read_device_manifest(target, session=session)
    if ((expected_absent and payload is not None)
            or (expected_payload is not None and payload != expected_payload)):
        raise RuntimeError('The managed iPod catalog changed after capture; make a fresh export')
    if payload is not None:
        try:
            data = json.loads(payload)
        except (UnicodeError, ValueError):
            data = None
        if isinstance(data, dict) and int(data.get('schema') or 0) == manifest.COMPOSITE_SCHEMA:
            raise RuntimeError('Rockbox export cannot replace composite dual-library ownership')
    return manifest.parse(payload)


def _playlist_claim_conflict(session: DeviceSession, error: OSError) -> SyncReport:
    report = SyncReport(dry_run=False, mount_identity=session.mount_identity)
    if destination_write_failed(error):
        report.interrupt_cleanup(error)
    else:
        report.playlists.append(PlaylistReport(name='Rockbox cleanup',
            errors=[f'Playlist cleanup stopped: {error}']))
    return report


def run(
    lib: Library,
    selected: list[Playlist],
    target: Path,
    layout: str = "both",
    dry_run: bool = True,
    derive_artists: bool = True,
    on_progress: Callable[[int, int, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    artist_overrides: dict | None = None,
    title_overrides: dict | None = None,
    art_cache=None,
    rockbox_media_cache=None,
    rockbox_art_cache=None,
    reuse_managed_inventory: bool = False,
    _session: DeviceSession | None = None,
    display_rows: Mapping[str, Mapping] | None = None,
    validate_inputs: Callable[[], None] | None = None,
    validate_artwork: Callable[[str], None] | None = None,
    expected_manifest_payload: bytes | None = None,
    expected_manifest_absent: bool = False,
    concise_playlists: bool | None = None,
    _extension_stream=None,
    volume_uuid: str = "",
    _sync_prune: bool | None = None,
) -> SyncReport:
    """Execute (or simulate, if dry_run) the sync. All writes are under target.

    on_progress(done, total, label) is called once per file processed, for a
    live progress bar. should_cancel() is polled before each file; if it returns
    True the copy stops cleanly (files already copied are kept).
    """
    requested_target = target.expanduser()
    report = SyncReport(dry_run=dry_run)
    try:
        with destination_io(requested_target, 'identity'):
            target = Path(os.path.realpath(requested_target, strict=os.path.ALLOW_MISSING))
        target_present = _destination_stat(target) is not None
        if concise_playlists is None:
            concise_playlists = rockbox_media_cache is not None
            if not concise_playlists and target_present:
                marker = _destination_stat(target / '.rockbox')
                concise_playlists = marker is not None and stat_mod.S_ISDIR(marker.st_mode)
        resume = _extension_stream.resume_snapshot() if _extension_stream is not None else None
        if concise_playlists:
            from .playlist_names import unique_playlist_names
            unique_playlist_names(playlist.name for playlist in selected)
        guard_paths = list(source_paths(lib))
        assert_target_safe(target, guard_paths)
        session = _session
        if session is not None:
            session.revalidate()
            if target != session.target:
                raise RuntimeError("Export target differs from the captured device")
        elif target_present:
            with destination_io(target, 'identity'):
                session = DeviceSession(target, guard_paths, create=False)
        with destination_io(target, 'manifest'):
            if session is not None and manifest.has_composite_ownership(target, session=session):
                raise RuntimeError(
                    "This device uses SoundBox composite dual-library ownership; "
                    "the Rockbox-only exporter is disabled for it.")

            # A missing explicit export folder has no prior device metadata. Never
            # adopt a root that appears while this source-only plan is being built.
            if resume is not None:
                expected_manifest_payload = resume.manifest_payload
                expected_manifest_absent = False
            if _extension_stream is not None and expected_manifest_payload is None and not expected_manifest_absent:
                expected_manifest_payload = manifest.read_device_manifest(target, session=session) if session is not None else None
                expected_manifest_absent = expected_manifest_payload is None
            if expected_manifest_payload is not None or expected_manifest_absent:
                manifest_predecessor_payload = expected_manifest_payload
                previous_manifest = _captured_export_manifest(target, session,
                    expected_payload=expected_manifest_payload, expected_absent=expected_manifest_absent)
            else:
                manifest_predecessor_payload = (manifest.read_device_manifest(target, session=session)
                                                if session is not None else None)
                previous_manifest = manifest.parse(manifest_predecessor_payload)
    except DestinationWriteError as error:
        report.interrupt_device(error, 'preflight')
        return report
    manifest_precondition: _ManifestPrecondition = (dict(expected_payload=manifest_predecessor_payload)
                             if _extension_stream is not None else {})

    def bind_validator(validator):
        binder = getattr(validator, 'bind_manifest', None)
        if _extension_stream is not None and binder is not None:
            return binder(manifest_predecessor_payload)
        return validator

    validate_inputs = bind_validator(validate_inputs)
    from .export_selection import retain_projection
    if resume is None:
        selected = [retain_projection(playlist,previous_manifest.get('playlists',{}).get(
                        manifest.playlist_key(playlist),{})) for playlist in selected]
        files, entries_by_pl = plan(lib, selected, target, derive_artists=derive_artists,
                                    artist_overrides=artist_overrides,
                                    title_overrides=title_overrides,
                                    existing_files=previous_manifest.get("files"), display_rows=display_rows)
        playlist_entries = {manifest.playlist_key(row): manifest.entry_for(row,
            getattr(lib, 'hidden_ids', frozenset()), getattr(lib, 'removed_by_playlist', None),
            export_profile=manifest.ROCKBOX_EXPORT_PROFILE) for row in selected}
        artwork_validators = {path: validate_artwork for path in files}
        input_validators = ([validate_inputs] if _extension_stream is not None
                            and validate_inputs is not None else [])
    else:
        selected = list(resume.selected)
        files = dict(resume.files)
        entries_by_pl = dict(resume.entries)
        playlist_entries = dict(resume.playlist_entries)
        artwork_validators = dict(resume.artwork_validators)
        input_validators = list(resume.input_validators)
    assert_target_safe(target, [pf.canonical_source for pf in files.values()])
    try:
        if session is not None:
            session.revalidate()
        elif not dry_run:
            if validate_inputs is not None:
                validate_inputs()
            if _destination_stat(target) is not None:
                raise RuntimeError(f"Device target appeared during export planning: {target}")
            session = DeviceSession(
                requested_target,
                [*guard_paths, *[path for pf in files.values()
                 for path in (pf.canonical_source, pf.source)]],
                require_absent=True, expected_target=target)
            validate_inputs = None  # The one admission check preceded root creation.
        managed_files = {
            str(path): dict(row)
            for path, row in (previous_manifest.get("files") or {}).items()
            if isinstance(row, dict)
        }
        retained_art_sides = _artwork_sides(managed_files)
        if session is not None:
            retained_art_sides.update(
                rockbox_config.theme_album_art_sides(target, session=session))
            session.revalidate()
    except DestinationWriteError as error:
        report.interrupt_device(error, 'preflight')
        return report
    exact_art_sides = tuple(sorted(retained_art_sides, reverse=True))
    selected_keys = {manifest.playlist_key(pl) for pl in selected}
    requested_keys = set(selected_keys) if resume is None else set()
    used_playlist_paths = {}
    saved_paths: dict[str, list[Path]] = {}
    for path, row in managed_files.items():
        if row.get('kind') == 'playlist':
            used_playlist_paths[_destination_key(path)] = row.get('source')
            if row.get('owned') is True and isinstance(row.get('source'), str):
                saved_paths.setdefault(row['source'], []).append(Path(path.lstrip('/')))
        # Explicit repair of a legacy playlist cannot renew deletion
        # authority for an old name whose binding is missing.
        if row.get('playlists') or (_sync_prune is None and row.get('kind') == 'playlist'
                                    and row.get('source') in selected_keys and 'published_entity' not in row):
            row.pop('pending_sync_cleanup', None)
        row["playlists"] = [
            key for key in (row.get("playlists") or [])
            if key not in selected_keys
        ]
    memberships: dict[str, set[str]] = {}
    for index, plist in enumerate(selected):
        key = manifest.playlist_key(plist)
        for entry in entries_by_pl[index]:
            if entry.device_path is not None:
                memberships.setdefault(entry.device_path, set()).add(key)
    artwork_by_parent: dict[str, list[str]] = {}
    for path, row in managed_files.items():
        if row.get("kind") == "artwork":
            artwork_by_parent.setdefault(str(Path(path).parent), []).append(path)

    # --- Free-space precheck ---------------------------------------------
    # Refuse to start writing if the NEW files won't fit, with one clear message,
    # instead of failing file-by-file partway through a multi-GB copy (and leaving a
    # half-populated device). Two-tier so it's cheap: `gross` (sum of planned sizes)
    # uses sizes already gathered by plan() — NO device I/O. Only when the worst case
    # exceeds free space do we pay for the precise per-file "already present?" check.
    if not dry_run and files:
        try:
            with destination_io(target, 'space'):
                st = os.statvfs(target)
                free = st.f_bavail * st.f_frsize
            gross = sum(pf.size for pf in files.values())
            if gross > free:
                present = 0
                for pf in files.values():
                    existing = _destination_stat(pf.target_path)
                    if existing is not None and existing.st_size == pf.size:
                        present += pf.size
                need = gross - present
                if need > free:
                    raise NotEnoughSpace(
                        f"Not enough space on {target.name or target}: needs "
                        f"{_fmt_size(need)} but only {_fmt_size(free)} is free. "
                        f"Delete some tracks from the device or export fewer playlists.")
        except DestinationWriteError as error:
            report.interrupt_device(error, 'preflight')
            return report

    playlists_root = target / "Playlists"

    def playlist_destinations(plist: Playlist) -> list[Path]:
        out_paths: list[Path] = []
        if layout in ("tree", "both"):
            out_paths.append(pl_mod.tree_playlist_path(playlists_root, plist.destination_folder_path, plist.name))
        if layout in ("flat", "both"):
            out_paths.append(pl_mod.flat_playlist_path(playlists_root, [] if concise_playlists else plist.destination_folder_path, plist.name))

        resolved_paths: list[Path] = []
        playlist_identity = manifest.playlist_key(plist)
        for op in out_paths:
            key = _destination_key(str(op.relative_to(target)))
            if key in used_playlist_paths and used_playlist_paths[key] != playlist_identity:
                base = op
                suffix = hashlib.sha1(playlist_identity.encode("utf-8")).hexdigest()[:6]
                counter = 1
                while key in used_playlist_paths and used_playlist_paths[key] != playlist_identity:
                    token = suffix if counter == 1 else f"{suffix}-{counter}"
                    op = base.with_name(f"{base.stem}_{token}{base.suffix}")
                    key = _destination_key(str(op.relative_to(target)))
                    counter += 1
            used_playlist_paths[key] = playlist_identity
            resolved_paths.append(op)

        # Root playlists share one destination in the tree and flat layouts.
        return list(dict.fromkeys(resolved_paths))

    planned_outputs: dict[int, tuple[list[Path], list[Path]]] = {}

    def plan_batch(start: int) -> None:
        # Only an exact output spelling can resume a replacement claim.
        # Destination aliases share a FAT key but hash to different claims.
        displaced: list[Path] = []
        outputs: list[Path] = []
        for index in range(start, len(selected)):
            playlist = selected[index]
            key = manifest.playlist_key(playlist)
            if key not in requested_keys:
                continue
            destinations = playlist_destinations(playlist)
            old = [path for path in saved_paths.get(key, ()) if target / path not in destinations]
            planned_outputs[index] = destinations, old
            displaced.extend(old)
            outputs.extend(path.relative_to(target) for path in destinations)
        if not dry_run:
            assert session is not None
            require_clear_claims(session, displaced, replacement_claim, retirement_claim)
            require_clear_claims(session, outputs, retirement_claim)

    if not dry_run:
        assert session is not None
        report.mount_identity = session.mount_identity
        from .playlist_retirement import (
            PENDING_RETIREMENT, replacement_claim, require_clear_claims, retirement_claim,
        )
    try:
        plan_batch(0)
    except OSError as error:
        assert session is not None
        return _playlist_claim_conflict(session, error)
    report.sanitized_media = sum(
        1 for planned in files.values()
        if planned.removed_embedded_images)
    music_root = target / "Music"

    if validate_inputs is not None:
        validate_inputs()

    # --- Copy phase -------------------------------------------------------
    copied_paths: set[str] = set()
    installed_covers: set[str] = set()
    already: set[str] = set(resume.usable_paths) if resume is not None else set()
    conflicts: set[str] = set()
    global_errors: list[str] = []
    bytes_copied = 0
    written_dirs: set[Path] = set()  # folders we actually wrote → scoped AppleDouble scrub

    initial_count = len(selected)
    total = len(files)
    if _extension_stream is not None:
        _extension_stream.initialize(lib, selected, files, previous_manifest, target=target, session=session)
    consumed_tickets = []
    incomplete: set[str] = set()

    def interrupted_cover(device_path: str) -> None:
        # Keep each installed variant's new identity. Its predecessor format
        # remains referenced until preparation finishes for the whole folder.
        incomplete.update(memberships.get(device_path, ()))
        for path in artwork_by_parent.get(str(Path(device_path).parent), ()):
            row = managed_files[path]
            prior = previous_manifest['files'][path]
            row['playlists'] = sorted(set(row['playlists']).union(prior.get('playlists') or ()))

    def copy_work():
        """Drain prepared additions without repeating earlier source planning."""
        nonlocal total
        from collections import deque
        pending = deque(files.items() if resume is None else ())
        position = 0
        while True:
            if _extension_stream is not None:
                for delta in _extension_stream.take(wait=not pending,
                        should_cancel=should_cancel or (lambda: False)):
                    try:
                        delta_validator = bind_validator(delta.validate_inputs)
                        if delta_validator is not None:
                            delta_validator()
                        _extension_stream._require_target(target, delta.library,
                            (delta.files[path] for path in delta.new_paths), full_boundary=False)
                        assert session is not None
                        session.revalidate()
                    except OperationCancelled:
                        raise
                    except (OSError, RuntimeError, ValueError) as exc:
                        _extension_stream.errors.append(str(exc))
                        continue
                    offset = len(selected)
                    selected.extend(delta.selected)
                    requested_keys.update(manifest.playlist_key(row) for row in delta.selected)
                    playlist_entries.update(delta.playlist_entries)
                    consumed_tickets.append(delta.ticket)
                    if delta_validator is not None:
                        input_validators.append(delta_validator)
                    selected_keys.update(manifest.playlist_key(row) for row in delta.selected)
                    for index, playlist in enumerate(delta.selected):
                        entries = delta.entries[index]
                        entries_by_pl[offset + index] = entries
                        key = manifest.playlist_key(playlist)
                        for entry in entries:
                            if entry.device_path is not None:
                                memberships.setdefault(entry.device_path, set()).add(key)
                                row = managed_files.get(entry.device_path)
                                if row is not None:
                                    row['playlists'] = sorted(set(row.get('playlists', ())) | {key})
                    for path, pf in delta.files.items():
                        if path not in files:
                            files[path] = pf
                            pending.append((path, pf))
                            artwork_validators[path] = delta.validate_artwork
                    total = len(files)
            if not pending:
                return
            path, item = pending.popleft()
            position += 1
            yield position, (path, item)
    # Emit an immediate 0/total so the UI bar is DETERMINATE from the first frame
    # (no indeterminate "candy cane") — the verify/copy of many files can take a
    # while, and a real 0%→100% bar reads far better than a barber-pole.
    if on_progress:
        on_progress(0, total, "")
    cancelled = False
    destination_failed = False
    def interruptible_copy_work():
        nonlocal cancelled
        try:
            yield from copy_work()
        except OperationCancelled:
            cancelled = True

    for done, (device_path, pf) in (interruptible_copy_work() if _extension_stream is not None else enumerate(files.items(), 1)):
        if should_cancel and should_cancel():
            cancelled = True
            break
        if _extension_stream is not None:
            phase_progress('Rockbox song', done, total, device_path)
        file_artwork_validator = artwork_validators.get(device_path, validate_artwork)
        tgt = pf.target_path
        previous = managed_files.get(device_path) or {}
        if reuse_managed_inventory and previous.get("owned") is True:
            from .rockbox_media import NORMALIZED_MEDIA_PROFILE
            profile = NORMALIZED_MEDIA_PROFILE if rockbox_media_cache is not None else "original"
            expected_identity = f"{pf.size}:{pf.source_mtime_ns}:{profile}"
            if (previous.get("source") == str(pf.canonical_source.resolve())
                    and previous.get("source_identity") == expected_identity
                    and previous.get("title") == pf.title
                    and previous.get("artist") == pf.artist):
                # Ordinary Sync retains committed inventory. Explicit Export
                # still captures and checks live bytes, including repair.
                previous["playlists"] = sorted(
                    set(previous.get("playlists") or ())
                    | memberships.get(device_path, set()))
                already.add(device_path)
                record_metric("retained_device_media")
                if not dry_run:
                    try:
                        _export_artwork(
                            pf, target, session, managed_files, memberships.get(device_path, set()),
                            artwork_by_parent, art_cache, rockbox_art_cache, exact_art_sides,
                            written_dirs, reuse_inventory=True, installed=installed_covers,
                            validate_artwork=file_artwork_validator)
                    except OperationCancelled:
                        interrupted_cover(device_path)
                        cancelled = True
                        break
                    except _ArtworkChoiceChanged as exc:
                        global_errors.append(f"ERROR writing artwork for {pf.source}: {exc}")
                        break
                    except (OSError, RockboxMediaError) as exc:
                        global_errors.append(f"ERROR writing artwork for {pf.source}: {exc}")
                        if destination_write_failed(exc):
                            destination_failed = True
                            break
                if on_progress:
                    on_progress(done, total, pf.source.name)
                if _extension_stream is not None and not global_errors:
                    phase_progress('Rockbox song verified', done, total, device_path)
                continue
        staged = ExitStack()
        original_source = pf.source
        try:
            if session is not None:
                session.guard(tgt)
            source_stat = pf.canonical_source.stat()
            captured_hash = ""
            source_size = source_stat.st_size
            source_mtime_ns = source_stat.st_mtime_ns
            if not dry_run:
                if on_progress:
                    on_progress(done - 1, total, f"Acquiring {pf.canonical_source.name}")
                if rockbox_media_cache is not None:
                    prepared = (_extension_stream.prepared(device_path)
                                if _extension_stream is not None else None)
                    if prepared is None:
                        prepared = rockbox_media_cache.prepare(
                            pf.canonical_source, title=pf.title, artist=pf.artist)
                    staged.callback(rockbox_media_cache.discard, prepared)
                    if (prepared.source_device, prepared.source_inode, prepared.source_size,
                            prepared.source_mtime_ns, prepared.source_ctime_ns) != (
                            source_stat.st_dev, source_stat.st_ino, source_stat.st_size,
                            source_stat.st_mtime_ns, source_stat.st_ctime_ns):
                        raise RockboxMediaError('Prepared Rockbox source changed before copying')
                    pf.source = prepared.payload
                    pf.size = prepared.payload_size
                    pf.payload_profile = prepared.profile
                    pf.removed_embedded_images = prepared.removed_images
                    report.sanitized_media += bool(prepared.removed_images)
                    captured_hash = prepared.payload_sha256
                    source_size = prepared.source_size
                    source_mtime_ns = prepared.source_mtime_ns
                else:
                    snapshot = staged.enter_context(acquire_source(
                        SourceContract(pf.canonical_source.resolve()),
                        Path(tempfile.gettempdir()) / "soundbox-source-staging",
                        should_cancel=should_cancel))
                    pf.source = snapshot.path
                    pf.size = snapshot.size
                    captured_hash = snapshot.sha256
                    source_size = snapshot.size
                    source_mtime_ns = snapshot.observation.st_mtime_ns
            source_identity = (
                f"{source_size}:{source_mtime_ns}"
                f":{pf.payload_profile or 'original'}")
            previous = managed_files.get(device_path) or {}
            # Captured bytes outrank a previous stat-only manifest hint.
            expected_hash = captured_hash or _sha256(pf.source)
            occupant, matches = _destination_payload(tgt, pf.size, expected_hash)
            was_present = occupant is not None
            if was_present and not matches and previous.get("owned") is not True:
                conflicts.add(device_path)
                global_errors.append(f"CONFLICT (kept existing, not overwritten): {tgt}")
            else:
                entity = previous.get("published_entity") if previous.get("owned") is True else None
                if not matches and not dry_run:
                    assert session is not None
                    installed = session.atomic_copy(pf.source, tgt, expected_sha256=expected_hash,
                                                    replace=was_present, expected_previous=occupant)
                    _require_install(tgt, installed)
                    entity = manifest.playlist_entity(installed)
                    written_dirs.update(_dirs_up_to(tgt.parent, music_root))
                managed_files[device_path] = {
                    "kind": "track",
                    **({"published_entity": entity} if entity else {}),
                    "owned": (
                        bool(previous.get("owned", True))
                        if previous else not was_present),
                    "source": str(pf.canonical_source.resolve()),
                    "source_identity": source_identity,
                    "title": pf.title, "artist": pf.artist,
                    "size": pf.size,
                    "sha256": expected_hash,
                    "playlists": sorted(
                        set(previous.get("playlists") or ())
                        | memberships.get(device_path, set())),
                }
                if matches:
                    already.add(device_path)
                else:
                    bytes_copied += pf.size
                    copied_paths.add(device_path)
        except OperationCancelled:
            cancelled = True
            break
        except (OSError, RockboxMediaError, SourceAcquisitionError) as exc:
            destination_failed = destination_write_failed(exc)
            global_errors.append(f"ERROR copying {pf.canonical_source} -> {tgt}: {exc}")
            cancelled = bool(should_cancel and should_cancel())
            # Preserve completed files, but stop work and suppress cleanup.
            break
        finally:
            pf.source = original_source
            try:
                staged.close()
            except (OSError, RockboxMediaError) as cleanup_error:
                if not destination_failed:
                    raise
                global_errors[-1] += f"; local staging cleanup failed: {cleanup_error}"
        if not dry_run and device_path not in conflicts:
            try:
                directory = _destination_stat(tgt.parent)
                if directory is None or not stat_mod.S_ISDIR(directory.st_mode):
                    raise OSError(f"Missing media directory: {tgt.parent}")
                _export_artwork(
                    pf, target, session, managed_files, memberships.get(device_path, set()),
                    artwork_by_parent, art_cache, rockbox_art_cache, exact_art_sides,
                    written_dirs, reuse_inventory=False, installed=installed_covers,
                    validate_artwork=file_artwork_validator)
            except OperationCancelled:
                interrupted_cover(device_path)
                cancelled = True
                break
            except _ArtworkChoiceChanged as exc:
                global_errors.append(f"ERROR writing artwork for {pf.source}: {exc}")
                break
            except (OSError, RockboxMediaError) as exc:
                global_errors.append(f"ERROR writing artwork for {pf.source}: {exc}")
                if destination_write_failed(exc):
                    destination_failed = True
                    break
        if on_progress:
            on_progress(done, total, pf.source.name)
        if (_extension_stream is not None and not global_errors
                and (device_path in copied_paths or device_path in already)):
            phase_progress('Rockbox song verified', done, total, device_path)

    report.bytes_to_copy = bytes_copied
    cancelled = cancelled or bool(should_cancel and should_cancel())
    if not dry_run:
        report.completed_media = tuple((path, int(managed_files[path]['size']),
            str(managed_files[path]['sha256']), str(managed_files[path]['source']))
            for path in sorted(copied_paths | already) if path in managed_files)

    def remember_installations() -> None:
        # A later claim conflict can stop the batch after a sibling installed.
        if published_new and session is not None and rockbox_media_cache is not None:
            from .transaction_outcome import record_outcome
            recovery, prior = prior_publications()
            record_outcome(session, recovery, 'recovery required',
                           local_root=rockbox_media_cache.root, local_only=True,
                           published_playlists={**prior, **published_new}, playlist_volume_uuid=volume_uuid)

    def stopped_report() -> SyncReport:
        remember_installations()
        report.cancelled = cancelled
        report.written_dirs = written_dirs
        report.playlists = [PlaylistReport(name=plist.display_path,
            in_playlist=len(entries_by_pl[index]),
            found=sum(entry.device_path is not None for entry in entries_by_pl[index]),
            missing=sum(entry.device_path is None for entry in entries_by_pl[index]),
            copied=sum(entry.device_path in copied_paths for entry in entries_by_pl[index]),
            already_present=sum(entry.device_path in already for entry in entries_by_pl[index]),
            conflicts=sum(entry.device_path in conflicts for entry in entries_by_pl[index]))
            for index, plist in enumerate(selected)]
        if global_errors and report.playlists:
            report.playlists[0].errors.extend(global_errors)
        return report

    partial_allowed = user_cancelled() or bool(
        not cancellation_enabled() and should_cancel is not None and should_cancel())

    published_new: dict[str, list] = {}
    playlist_proof: tuple[Path, dict] | None = None

    def prior_publications() -> tuple[Path, dict]:
        """One Mac record per target and exact predecessor, only on conflict or failure."""
        nonlocal playlist_proof
        if playlist_proof is None:
            from .transaction_outcome import interrupted_observations
            assert session is not None and rockbox_media_cache is not None
            baseline = ('absent' if manifest_predecessor_payload is None
                        else hashlib.sha256(manifest_predecessor_payload).hexdigest())
            binding = json.dumps([volume_uuid or session.mount_identity, baseline]).encode()
            recovery = Path('rockbox-playlists-' + hashlib.sha256(binding).hexdigest())
            row = interrupted_observations(rockbox_media_cache.root, session.target, recovery,
                                           playlist_volume_uuid=volume_uuid)
            prior = row.get('published_playlists')
            playlist_proof = recovery, prior if isinstance(prior, dict) else {}
        return playlist_proof

    def interrupted_report(error: BaseException | None = None) -> SyncReport:
        if error is not None:
            global_errors.append(f"ERROR publishing Rockbox catalog: {error}")
        # Keep verified copies in the report. A fresh export must hash any
        # unindexed file again and cannot infer ownership from matching bytes.
        report.device_write_interrupted = True
        if not dry_run and rockbox_media_cache is not None and session is not None:
            from .transaction_outcome import record_outcome
            verified = tuple((path, size, digest) for path, size, digest, _ in report.completed_media
                             if path in copied_paths)
            record_outcome(session, Path(f'rockbox-interrupted-{time.time_ns()}'), 'recovery required',
                           error=global_errors[-1], local_root=rockbox_media_cache.root,
                           local_only=True, verified_files=verified)
        global_errors.append('Device I/O failed. Eject normally and reconnect before retrying.')
        return stopped_report()

    if destination_failed:
        return interrupted_report()
    if global_errors or cancelled and not partial_allowed:
        # A copy failure or revoked owner cannot replace playlists with a new
        # partial selection. Keep exact completed custody in the result. A
        # current owner may durably record media-only recovery without changing
        # any previously committed playlist intention.
        if not dry_run and session is not None and (copied_paths or installed_covers) and not cancelled:
            checkpoint()
            recovery_files = {path: dict(row) for path, row in previous_manifest.get('files', {}).items()}
            recovery_covers = []
            for path, row in managed_files.items():
                if path in installed_covers:
                    # The installed bytes are known, but the set was never
                    # committed. Revisit the source on retry, even for a
                    # completed folder preceding or following the failure.
                    cover = dict(row, playlists=list(recovery_files.get(path, {}).get('playlists', ())))
                    cover.pop('source_identity', None)
                    recovery_files[path] = cover
                    recovery_covers.append((path, cover))
                elif row.get('kind') == 'track' and (path in copied_paths or path not in recovery_files):
                    recovery_files[path] = dict(row, playlists=list(
                        recovery_files.get(path, {}).get('playlists', ())))
            if recovery_covers:
                _include_folder_memberships(recovery_files, recovery_covers)
            try:
                with destination_io(target, 'manifest'):
                    manifest.record_export(target, [], managed_files=recovery_files,
                                           completed=False, session=session, **manifest_precondition)
            except (OSError, RuntimeError) as exc:
                if destination_write_failed(exc):
                    return interrupted_report(exc)
                global_errors.append(f'ERROR saving completed media recovery: {exc}')
        return stopped_report()

    # Cancel with no admitted usable media does not publish empty replacement
    # playlists or acknowledge a new intention as device success.
    usable_requested = any(entry.device_path in copied_paths or entry.device_path in already
        for index, playlist in enumerate(selected) if manifest.playlist_key(playlist) in requested_keys
        for entry in entries_by_pl[index])
    if cancelled and not usable_requested:
        return stopped_report()
    if resume is not None and not consumed_tickets:
        report = stopped_report()
        report.publication_complete = not cancelled
        return report

    # Source permissions are checked once at the final catalog boundary. Each
    # addition retains its own captured validator and exclusions.
    try:
        with cancellation_disabled():
            for validator in input_validators:
                bind_validator(validator)()
    except (OSError, RuntimeError, ValueError) as exc:
        global_errors.append(f'ERROR validating Rockbox publication: {exc}')
        return stopped_report()
    if cancellation_enabled():
        try:
            checkpoint()
        except OperationCancelled:
            cancelled = True
            if not user_cancelled():
                return stopped_report()

    # --- Playlist phase ---------------------------------------------------
    # Runs even after a cancel: every playlist still gets an HONEST m3u8 of what
    # made it onto the device, so finished/partial playlists are usable NOW and
    # the incomplete ones are flagged (poisoned sig) for the next Sync to finish.
    published_selected = []
    unpublished = selected_keys.copy()
    playlist_payloads = {}
    new_entities: dict[Path, tuple[int, ...]] = {}

    def require_playlist_entity(path: Path, current: os.stat_result) -> None:
        if path in new_entities and _copy_epoch(current) != new_entities[path]:
            raise OSError(f'Rockbox playlist was replaced during publication: {path}')

    def check_playlist_publications() -> None:
        # The manifest stage is already flushed. Check just the still-unindexed
        # files immediately before its rename, then compare terminal readback.
        for path in new_entities:
            with destination_io(path, 'readback'):
                require_playlist_entity(path, path.lstat())

    def publication_stopped():
        nonlocal cancelled
        if cancellation_enabled() and not user_cancelled():
            try:
                checkpoint()
            except OperationCancelled:
                cancelled = True
                return True
        return False

    # Include additions accepted during the copy phase before any sibling installs.
    if len(selected) > initial_count:
        try:
            plan_batch(initial_count)
        except OSError as exc:
            if destination_write_failed(exc):
                return interrupted_report(exc)
            global_errors.append(f"ERROR writing playlists: {exc}")
            return stopped_report()

    for idx, plist in enumerate(selected):
        entries = entries_by_pl[idx]
        pr = PlaylistReport(name=plist.display_path)
        pr.in_playlist = len(entries)
        pr.found = sum(1 for e in entries if e.device_path is not None)
        pr.missing = sum(1 for e in entries if e.device_path is None)
        pr.copied = sum(1 for e in entries if e.device_path in copied_paths)
        pr.already_present = sum(1 for e in entries if e.device_path in already)
        pr.conflicts = sum(1 for e in entries if e.device_path in conflicts)
        if resume is not None and manifest.playlist_key(plist) not in requested_keys:
            report.playlists.append(pr)
            continue
        if cancelled and not any(entry.device_path in copied_paths or entry.device_path in already
                                 for entry in entries):
            incomplete.add(manifest.playlist_key(plist))
            report.playlists.append(pr)
            continue

        # An existing name alone never proves the selected audio. Conflicts and
        # unprocessed rows after error/cancellation cannot enter playable M3Us.
        # Keep only paths admitted by the copy/reuse phase. Ordinary managed
        # Sync retains its independently captured inventory-reuse contract.
        kept=[entry for entry in entries if entry.device_path is None
              or entry.device_path in copied_paths or entry.device_path in already]
        skipped=len(entries)-len(kept)
        text=pl_mod.render_m3u8(kept)
        if skipped:
            incomplete.add(manifest.playlist_key(plist))
            reason='CANCELLED' if cancelled else 'INCOMPLETE'
            text+=(f'# {reason}: {skipped} track(s) not exported — sync the device to finish\n')
        playlist_identity = manifest.playlist_key(plist)
        destinations, displaced = planned_outputs[idx]
        if not dry_run:
            assert session is not None
            try:
                require_clear_claims(session, displaced, replacement_claim, retirement_claim)
                require_clear_claims(session, [op.relative_to(target) for op in destinations], retirement_claim)
            except OSError as exc:
                if destination_write_failed(exc):
                    return interrupted_report(exc)
                global_errors.append(f"ERROR writing playlist {plist.display_path}: {exc}")
                return stopped_report()

        for op in destinations:
            if not dry_run:
                if publication_stopped():
                    return stopped_report()
                relative = op.relative_to(target)
                device_playlist_path = "/" + relative.as_posix()
                previous_playlist = managed_files.get(
                    device_playlist_path) or {}
                assert session is not None
                try:
                    if PENDING_RETIREMENT in previous_playlist:
                        raise OSError(f'pending old playlist retirement at {op}; its file was preserved')
                    if previous_playlist and (previous_playlist.get('kind') != 'playlist'
                            or previous_playlist.get('source') != playlist_identity):
                        raise OSError(f"playlist ownership conflict at {op}")
                    encoded = text.encode("utf-8")
                    digest = hashlib.sha256(encoded).hexdigest()
                    # A missing prior file can only be recreated exclusively.
                    # A changed occupant needs independent interruption evidence.
                    replace_owned = previous_playlist.get('owned') is True
                    occupied = False
                    if not replace_owned or 'published_entity' in previous_playlist:
                        with destination_io(op, 'playlist'):
                            try:
                                existing = op.lstat()
                            except FileNotFoundError:
                                # Verified replacement also knows how to finish
                                # an earlier interrupted claim exclusively.
                                pass
                            else:
                                if previous_playlist and not replace_owned:
                                    raise OSError(f"playlist ownership conflict at {op}")
                                occupied = previous_playlist.get('published_entity') != manifest.playlist_entity(existing)
                    playlist_stat = None
                    if occupied:
                        if replace_owned:
                            require_clear_claims(session, [relative], replacement_claim)
                        proof = (prior_publications()[1].get(device_playlist_path)
                                 if rockbox_media_cache is not None else None)
                        if not isinstance(proof, list) or len(proof) != 4 or proof[0] != playlist_identity:
                            raise OSError(f"unowned playlist conflict at {op} (ownership unverified)")
                        with destination_io(op, 'readback'):
                            current = _verify_playlist_readback(session, op, encoded)
                        if proof != [playlist_identity, *_playlist_entity(current, digest)]:
                            raise OSError(f"unowned playlist conflict at {op} (ownership unverified)")
                        playlist_stat = current
                        manifest_precondition['expected_payload'] = manifest_predecessor_payload
                    else:
                        with cancellation_disabled(), destination_io(op, 'playlist'):
                            if replace_owned:
                                from .playlist_retirement import verify_playlist
                                def check_owner(handle, info, row=previous_playlist):
                                    verify_playlist(row, handle, info)
                                playlist_stat = session.atomic_write(op, encoded, verify_previous=check_owner)
                            else:
                                playlist_stat = session.atomic_write(op, encoded, replace=False)
                        if playlist_stat is not None and rockbox_media_cache is not None:
                            published_new[device_playlist_path] = [playlist_identity, *_playlist_entity(playlist_stat, digest)]
                    if playlist_stat is not None:
                        new_entities[op] = _copy_epoch(playlist_stat)
                    playlist_payloads[op] = encoded
                    managed_files[device_playlist_path] = {
                        "kind": "playlist",
                        "owned": True,
                        "source": playlist_identity,
                        "source_identity": playlist_entries[playlist_identity]['sig'],
                        "size": len(encoded),
                        "sha256": digest,
                        "playlists": [playlist_identity],
                    }
                    if playlist_stat is not None:
                        managed_files[device_playlist_path]['published_entity'] = manifest.playlist_entity(playlist_stat)
                    written_dirs.update(
                        _dirs_up_to(op.parent, playlists_root))
                except OSError as exc:
                    if destination_write_failed(exc):
                        return interrupted_report(exc)
                    incomplete.add(playlist_identity)
                    pr.errors.append(
                        f"ERROR writing playlist {op}: {exc}")
                    continue
            pr.playlist_files.append(str(op))

        if not pr.errors:
            unpublished.discard(playlist_identity)
        if displaced and not dry_run and not pr.errors:
            # Membership publication and retirement can be separated by cancellation.
            successor = '/' + destinations[0].relative_to(target).as_posix()
            for prior in displaced:
                old_path = '/' + prior.as_posix()
                if (_destination_key(old_path) != _destination_key(successor)
                        and managed_files.get(successor, {}).get('published_entity')):
                    managed_files[old_path]['superseded_by'] = successor

        report.playlists.append(pr)
        published_selected.append(plist)

    report.written_dirs = written_dirs

    if global_errors and report.playlists:
        report.playlists[0].errors.extend(global_errors)
        incomplete.update(selected_keys)

    # Record what we put on the device (by stable playlist ID) so later syncs can
    # detect drift. Writes only under target (<device>/.soundbox/manifest.json).
    # A partial batch can omit whole playlists. Their original M3Us still
    # reference the prior audio and covers, even on a resumed export.
    if unpublished:
        for path, prior in previous_manifest.get('files', {}).items():
            if path in managed_files and isinstance(prior, dict):
                prior_keys = unpublished.intersection(prior.get('playlists') or ())
                if prior_keys:
                    row = managed_files[path]
                    row['playlists'] = sorted(prior_keys.union(row['playlists']))
    name_retirements = {}
    if concise_playlists:
        from .playlist_retirement import legacy_flat_playlists, remember_retirement
        for key, (relative, old_row) in legacy_flat_playlists(previous_manifest, published_selected).items():
            device_path = '/' + relative.as_posix()
            retained = managed_files.get(device_path)
            if (retained is not None and retained.get('kind') == 'playlist'
                    and retained.get('owned') is True and retained.get('source') == key
                    and retained.get('size') == old_row.get('size')
                    and retained.get('sha256') == old_row.get('sha256')):
                managed_files[device_path] = remember_retirement(relative, retained)
                name_retirements[key] = relative, old_row
    if not dry_run:
        _bind_shared_covers(managed_files, selected_keys, _artwork_variants(rockbox_art_cache, exact_art_sides))
    # A partial manifest leaves cover verification pending. Keep
    # verifying even a previously recovered variant reused without a write.
    previous_rows = previous_manifest.get('files', {})
    if cancelled or incomplete:
        for path, row in managed_files.items():
            if row.get('kind') != 'artwork':
                continue
            prior_cover = previous_rows.get(path) or {}
            if path in installed_covers or (prior_cover.get('published_entity')
                                            and 'source_identity' not in prior_cover):
                row.pop('source_identity', None)
    # Even partial Sync can publish a last-reference removal. The marker
    # schedules verification on retry and never authorizes deletion by itself.
    if _sync_prune is not None:
        for path, row in managed_files.items():
            if (not row.get('playlists') and row.get('owned') is True
                    and (_sync_prune or row.get('kind') == 'playlist')
                    and (previous_rows.get(path) or {}).get('playlists')):
                row['pending_sync_cleanup'] = True
    report.cancelled = cancelled
    if not dry_run:
        if publication_stopped():
            return stopped_report()
        try:
            assert session is not None
            session.revalidate()
            with cancellation_disabled(), destination_io(target, 'manifest'):
                published_manifest = manifest.record_export(target, published_selected, incomplete,
                                       hidden=getattr(lib, "hidden_ids", frozenset()),
                                       removals=getattr(lib, "removed_by_playlist", None),
                                       managed_files=managed_files,
                                       playlist_entries=playlist_entries,
                                       completed=not cancelled and not global_errors,
                                       before_publish=check_playlist_publications if new_entities else None,
                                       session=session, **manifest_precondition)
            session.revalidate()
        except (OSError, manifest.ManifestPublicationConflict) as exc:
            if destination_write_failed(exc):
                return interrupted_report(exc)
            remember_installations()
            if report.playlists:
                report.playlists[0].errors.append(
                    f"ERROR writing SoundBox manifest: {exc}")
        else:
            if concise_playlists and not cancelled and not incomplete and not global_errors:
                from .playlist_retirement import retire_playlist
                retired = False
                by_key = {manifest.playlist_key(playlist): item for playlist, item in zip(selected, report.playlists)}
                for key, (relative, old_row) in name_retirements.items():
                    if should_cancel is not None and should_cancel():
                        report.cancelled = True
                        incomplete.update(selected_keys)
                        break
                    playlist = next(playlist for playlist in selected if manifest.playlist_key(playlist) == key)
                    desired = '/' + pl_mod.flat_playlist_path(Path('Playlists'), [], playlist.name).as_posix()
                    published = managed_files.get(desired) or {}
                    if published.get('kind') != 'playlist' or published.get('source') != key:
                        continue
                    try:
                        with cancellation_disabled(), destination_io(target, 'retirement'):
                            retire_playlist(session, relative, old_row)
                        managed_files.pop('/' + relative.as_posix(), None)
                        retired = True
                    except (OSError, RuntimeError) as exc:
                        if destination_write_failed(exc):
                            return interrupted_report(exc)
                        incomplete.add(key)
                        by_key[key].errors.append(f'Old playlist name retained: {exc}')
                if retired or incomplete:
                    try:
                        cleanup_precondition: _ManifestPrecondition = (dict(expected_payload=json.dumps(published_manifest,
                            ensure_ascii=False, indent=2, sort_keys=True).encode('utf-8'))
                            if _extension_stream is not None else {})
                        with destination_io(target, 'manifest'):
                            published_manifest = manifest.record_export(target, published_selected, incomplete,
                                hidden=getattr(lib, 'hidden_ids', frozenset()),
                                removals=getattr(lib, 'removed_by_playlist', None), managed_files=managed_files,
                                playlist_entries=playlist_entries,
                                before_publish=check_playlist_publications if new_entities else None,
                                completed=not incomplete, session=session, **cleanup_precondition)
                    except (OSError, RuntimeError) as exc:
                        if destination_write_failed(exc):
                            return interrupted_report(exc)
                        report.playlists[0].errors.append(f'ERROR saving playlist-name cleanup: {exc}')
            if not report.cancelled and not incomplete and not global_errors:
                try:
                    with cancellation_disabled(), destination_io(target, 'readback'):
                        actual_payload = manifest.read_device_manifest(target, session=session)
                        if actual_payload is None or manifest.parse(actual_payload) != published_manifest:
                            raise OSError('Rockbox manifest readback did not match the published generation')
                        for playlist_path, expected in playlist_payloads.items():
                            try:
                                with destination_io(playlist_path, 'readback'):
                                    current = _verify_playlist_readback(session, playlist_path, expected)
                                    require_playlist_entity(playlist_path, current)
                            except (OSError, RuntimeError) as error:
                                if playlist_path in new_entities and not destination_write_failed(error):
                                    manifest.disown_playlist(session, actual_payload, playlist_path)
                                raise
                    report.publication_complete = True
                    record_metric('rockbox_committed_copy_bytes', bytes_copied)
                    if _extension_stream is not None:
                        from .rockbox_export_stream import RockboxResume
                        from dataclasses import replace
                        _extension_stream.published(RockboxResume(tuple(selected),
                            {path: replace(item) for path, item in files.items()},
                            dict(entries_by_pl), dict(playlist_entries), dict(artwork_validators),
                            tuple(input_validators), published_manifest, actual_payload,
                            frozenset(copied_paths | already)), consumed_tickets)
                except (OSError, RuntimeError, ValueError) as exc:
                    if destination_write_failed(exc):
                        return interrupted_report(exc)
                    if report.playlists:
                        report.playlists[0].errors.append(f'ERROR verifying Rockbox publication: {exc}')
    return report


def _playlist_entity(info: os.stat_result, digest: str) -> tuple[str, int, str]:
    # Mount numbers can change on reconnect. Require the published file ID,
    # creation and modification times, plus an independent exact-byte read.
    return (manifest.playlist_entity(info), info.st_size, digest)


def _verify_playlist_readback(session: DeviceSession, path: Path, expected: bytes) -> os.stat_result:
    """Bounded no-follow catalog readback; never opens source or device audio."""
    with session.parent_fd(path) as (parent, name):
        before = os.stat(name, dir_fd=parent, follow_symlinks=False)
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(descriptor, 'rb') as stream:
            opened = os.fstat(stream.fileno())
            if (not stat_mod.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                    or opened.st_size != len(expected) or _copy_epoch(before) != _copy_epoch(opened)):
                raise OSError(f'Rockbox playlist changed before readback: {path}')
            if stream.read(len(expected) + 1) != expected:
                raise OSError(f'Rockbox playlist readback did not match: {path}')
            after = os.fstat(stream.fileno())
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if _copy_epoch(opened) != _copy_epoch(after) or _copy_epoch(after) != _copy_epoch(current):
            raise OSError(f'Rockbox playlist changed during readback: {path}')
    session.revalidate()
    return current


class _CleanupConflict(RuntimeError):
    """A file could not be retired under its saved ownership proof."""


def _has_playlist_successor(rows: dict, path: str, row: dict) -> bool:
    """Only a distinct, still bound publication can explain an empty old row."""
    successor = row.get('superseded_by')
    if not isinstance(successor, str) or _destination_key(successor) == _destination_key(path):
        return False
    current = rows.get(successor)
    return (isinstance(current, dict) and current.get('kind') == 'playlist'
            and current.get('owned') is True and bool(current.get('published_entity'))
            and current.get('source') == row.get('source')
            and current.get('playlists') == [row['source']])


def _verify_membership_repairs(session, rows, previous, entries, wanted, changing, gaps) -> set[tuple[str, str]]:
    """Recover a partial move or a previously missing source from a bound playlist."""
    from .playlist_retirement import verify_current_playlist

    active: dict[str, list[str]] = {}
    displaced: dict[str, list[str]] = {}
    for path, row in rows.items():
        if not isinstance(row, dict) or row.get('kind') != 'playlist' or row.get('owned') is not True:
            continue
        key = row.get('source')
        if not isinstance(key, str) or key not in gaps:
            continue
        if row.get('playlists') == [key]:
            active.setdefault(key, []).append(path)
        elif row.get('playlists') == [] and 'superseded_by' not in row:
            displaced.setdefault(key, []).append(path)

    omissions = set()
    for index, playlist in enumerate(wanted):
        key = manifest.playlist_key(playlist)
        if key not in active:
            continue
        saved = previous[key]
        if key in changing:
            if saved.get('sig') == 'partial' and key in displaced:
                for current in active[key]:
                    verify_current_playlist(session, Path(current.lstrip('/')), rows[current])
                for old in displaced[key]:
                    rows[old]['superseded_by'] = active[key][0]
            continue

        # Rebuild the previous M3U in order. A damaged membership cannot turn
        # an actual path in that file into a matching MISSING comment.
        selected = entries[index]
        missing = set()
        for entry in selected:
            prior = rows.get(entry.device_path)
            if entry.device_path and entry.device_path not in rows:
                missing.add(entry.device_path)
            elif (isinstance(prior, dict) and prior.get('kind') == 'track'
                    and isinstance(prior.get('playlists'), list) and key not in prior['playlists']):
                missing.add(entry.device_path)
        if not missing:
            continue
        prior_entries = [pl_mod.M3UEntry(None, entry.artist, entry.name) if entry.device_path in missing
                         else entry for entry in selected]
        encoded = pl_mod.render_m3u8(prior_entries).encode('utf-8')
        digest = hashlib.sha256(encoded).hexdigest()
        if all(rows[path].get('source_identity') == saved.get('sig')
               and rows[path].get('sha256') == digest for path in active[key]):
            for current in active[key]:
                verify_current_playlist(session, Path(current.lstrip('/')), rows[current])
            for path in missing:
                location = _destination_key(path)
                omissions.add((key, location))
                omissions.add((key, location.rsplit('/', 1)[0]))
    return omissions


def _superseded_cover(rows, path, row, variants, required):
    """Only a complete replacement format can supersede a managed cover."""
    folder, _, name = path.rpartition('/')
    if row.get('owned') is not True:
        return False
    if variants == {'cover.jpg'}:
        match = re.fullmatch(r'cover\.([1-9][0-9]{0,2})x\1\.bmp', name)
        if name != 'cover.bmp' and (not match or int(match[1]) > 240):
            return False
    elif name != 'cover.jpg':
        return False
    for filename in variants:
        current = rows.get(f'{folder}/{filename}')
        if (not isinstance(current, dict) or current.get('kind') != 'artwork'
                or not isinstance(current.get('playlists'), list)
                or not all(isinstance(key, str) and key for key in current['playlists'])
                or not required.issubset(current['playlists'])):
            return False
    return True


def _require_cleanup_memberships(rows: dict, planned: dict[str, set[str]],
                                 wanted: dict[str, str], changing: set[str], variants: set[str], *,
                                 gaps: set[str] | None = None,
                                 omissions: set[tuple[str, str]] | None = None) -> set[str]:
    """An absent or inconsistent membership is never evidence of an orphan."""
    from .playlist_retirement import PENDING_RETIREMENT

    replaced_folders = set()
    for path, row in rows.items():
        if not isinstance(row, dict):
            raise OSError(f'Invalid managed file record: {path}')
        members = row.get('playlists')
        if not isinstance(members, list) or not all(isinstance(key, str) and key for key in members):
            raise OSError(f'Missing playlist membership: {path}')
        kind = row.get('kind')
        if kind == 'playlist':
            key = row.get('source')
            if not isinstance(key, str):
                raise OSError(f'Missing playlist identity: {path}')
            if (row.get('owned') is True and PENDING_RETIREMENT not in row
                    and key in wanted and key not in members
                    and (members or not _has_playlist_successor(rows, path, row))):
                if gaps is None:
                    raise OSError(f'Missing active playlist binding: {path}')
                gaps.add(key)
        elif kind in ('track', 'artwork'):
            location = _destination_key(path)
            if kind == 'artwork':
                location = location.rsplit('/', 1)[0]
            required = planned.get(location)
            if (kind == 'artwork' and required and not required.issubset(members)
                    and _superseded_cover(rows, path, row, variants, required)):
                # Without a saved identity retirement can only drop the row
                # after proving the old bytes. The legacy cover stays in place.
                if 'published_entity' in row and not any(key in wanted for key in members):
                    replaced_folders.add(path.rsplit('/', 1)[0])
                continue
            for key in required or ():
                if key in members or key in changing or (omissions and (key, location) in omissions):
                    continue
                if gaps is None:
                    if kind == 'artwork':
                        raise OSError(f'Missing artwork membership: {path}. Export playlist {wanted[key]} again.')
                    raise OSError(f'Missing active media binding: {path}')
                gaps.add(key)
    return replaced_folders


def _prune_manifest_owned(
        session: DeviceSession, rows: dict[str, dict], *,
        media: bool, retry_only: bool = False, should_cancel: Callable[[], bool] | None = None,
        preserved: list[str] | None = None) -> int:
    """Retire owned playlists before touching their unreferenced media."""
    from .playlist_retirement import PENDING_RETIREMENT, retire_media, retire_playlist
    from .stock_delete import IndexedDeleteError

    removed = 0
    emptied: set[Path] = set()
    for kind, retire in (('Playlist', retire_playlist), ('Media', retire_media)):
        if kind == 'Media' and not media:
            break
        for device_path, row in list(rows.items()):
            if row.get('playlists') or PENDING_RETIREMENT in row:
                continue
            if retry_only and row.get('pending_sync_cleanup') is not True:
                continue
            if (row.get('kind') == 'playlist') != (kind == 'Playlist'):
                continue
            if should_cancel and should_cancel():
                raise OperationCancelled('Rockbox cleanup cancelled')
            if row.get('owned') is True:
                relative = Path(device_path.lstrip('/'))
                try:
                    with destination_io(relative, 'retirement'):
                        path = session.guard(relative)
                        retired = retire(session, relative, row)
                except (OSError, IndexedDeleteError) as error:
                    if destination_write_failed(error):
                        raise
                    raise _CleanupConflict(f'{kind} cleanup stopped for {relative}: {error}') from error
                if not retired:
                    if preserved is not None:
                        preserved.append(device_path)
                else:
                    emptied.add(path.parent)
                    removed += 1
            # Matching unowned occupants lose only their manifest reference.
            rows.pop(device_path)
    if should_cancel and should_cancel():
        raise OperationCancelled('Rockbox cleanup cancelled')
    for directory in sorted(
            emptied, key=lambda path: len(path.parts), reverse=True):
        for candidate in (directory, directory.parent):
            if candidate == session.target:
                continue
            try:
                with destination_io(candidate, 'retirement'), session.parent_fd(candidate) as (parent, name):
                    os.rmdir(name, dir_fd=parent)
                session.revalidate()
            except OSError as error:
                if destination_write_failed(error):
                    raise
                pass
    return removed


def _dropped_tracks(prev: dict, by_key: dict, changed: list,
                    hidden=frozenset(), removals=None) -> bool:
    """True if any 'changed' playlist lost a track it previously had on the device
    (the only case besides a deleted playlist that can orphan audio). A pure add,
    reorder, rename, or move never orphans. A SoundBox delete OR per-playlist
    removal counts as lost — its file must be pruned off the device."""
    for key, _name in changed:
        old = set(prev.get(key, {}).get("tracks", []))
        cur = by_key.get(key)
        new = (set(cur.effective_keys) - manifest._excluded(cur, hidden, removals)
               if cur is not None else set())
        if old - new:
            return True
    return False


def resync(
    lib: Library,
    target: Path,
    *,
    on_progress: Callable[[int, int, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    artist_overrides: dict | None = None,
    title_overrides: dict | None = None,
    art_cache=None,
    rockbox_media_cache=None,
    rockbox_art_cache=None,
    prune: bool = True,
    extra=None,
    display_rows: Mapping[str, Mapping] | None = None,
    validate_inputs: Callable[[], None] | None = None,
    validate_artwork: Callable[[str], None] | None = None,
    expected_manifest_payload: bytes | None = None,
    expected_manifest_absent: bool = False,
    volume_uuid: str = "",
) -> SyncReport:
    """Bring a device back in line with rekordbox using its manifest — DIFF-DRIVEN:
    only the playlists that actually drifted (renamed / moved / tracks changed) are
    re-exported; unchanged playlists are already correct on the device and left alone.
    Stale m3u8s (renamed/moved/removed) are deleted, music is pruned ONLY when a track
    could have been orphaned, and playlists deleted from rekordbox are forgotten.
    Writes ONLY under target.

    `extra` = custom SoundBox playlists (not in lib.playlists), so a synced custom
    playlist is recognized and updated rather than deleted as 'removed'.

    NOTE: this trusts the manifest — it won't re-copy a file you manually deleted off
    the device (all rekordbox-driven edits are handled). Full re-verify isn't the goal."""
    requested = Path(target).expanduser()
    sources = list(source_paths(lib))
    try:
        with destination_io(requested, 'identity'):
            target = Path(os.path.realpath(requested, strict=os.path.ALLOW_MISSING))
        assert_target_safe(target, sources)
        with destination_io(target, 'manifest'):
            session = DeviceSession(target, sources, create=False)
            if manifest.has_composite_ownership(target, session=session):
                raise RuntimeError(
                    "This device uses SoundBox composite dual-library ownership; "
                    "the Rockbox-only exporter is disabled for it.")
            m = (_captured_export_manifest(target, session,
                expected_payload=expected_manifest_payload, expected_absent=expected_manifest_absent)
                if expected_manifest_payload is not None or expected_manifest_absent else
                manifest.load(target, session=session))
    except DestinationWriteError as error:
        report = SyncReport(dry_run=False)
        report.interrupt_device(error, 'preflight')
        return report
    prev = m.get("playlists", {})
    by_key = manifest.current_playlists_by_key(lib, extra)

    wanted = manifest.managed_current_playlists(m, lib, extra)
    removed_keys = [k for k in prev if k not in by_key]   # deleted in rekordbox

    drift = manifest.diff(m, lib, extra)
    drifted_keys = {k for k, *_ in (drift.renamed + drift.moved + drift.changed)}
    from .playlist_retirement import (
        legacy_flat_playlists, replacement_claim, require_clear_claims, require_sync_inventory, retirement_claim,
    )
    name_migrations = legacy_flat_playlists(m, wanted)
    drifted_keys.update(name_migrations)
    # Explicit Sync checks current managed inputs; idle diff remains a bounded
    # playlist-only hint for schema 2. Source observations are metadata only:
    # payload capture/hashing is reserved for playlists that actually changed.
    files, entries = plan(
        lib, wanted, target, artist_overrides=artist_overrides,
        title_overrides=title_overrides, existing_files=m.get("files"), display_rows=display_rows)
    from .rockbox_media import NORMALIZED_MEDIA_PROFILE
    expected_profile = NORMALIZED_MEDIA_PROFILE if rockbox_media_cache is not None else "original"
    prior_files = m.get("files") or {}
    # A song and its cover folder share the planned playlist references.
    # Only changed playlists can legitimately acquire new references here.
    planned_members: dict[str, set[str]] = {}
    wanted_names = {manifest.playlist_key(playlist): playlist.name for playlist in wanted}
    wanted_keys = set(wanted_names)
    art_variants = _artwork_variants(
        rockbox_art_cache, sorted(_artwork_sides(prior_files), reverse=True))
    cover_names = {name for _, name in art_variants}
    for index, playlist in enumerate(wanted):
        key = manifest.playlist_key(playlist)
        for entry in entries[index]:
            if entry.device_path is not None:
                path_key = _destination_key(entry.device_path)
                planned_members.setdefault(path_key, set()).add(key)
                planned_members.setdefault(path_key.rsplit('/', 1)[0], set()).add(key)
    try:
        gaps: set[str] = set()
        _require_cleanup_memberships(prior_files, planned_members, wanted_names, drifted_keys, cover_names, gaps=gaps)
        if gaps:
            # Only an inconsistent inventory needs the extra catalog proof.
            omissions = _verify_membership_repairs(session, prior_files, prev, entries, wanted, drifted_keys, gaps)
            _require_cleanup_memberships(prior_files, planned_members, wanted_names, drifted_keys, cover_names,
                                         omissions=omissions)
    except OSError as error:
        return _playlist_claim_conflict(session, error)
    prior_paths_by_key: dict[str, set[str]] = {}
    prior_playlists = {}
    pending_cleanup = False
    for path, row in prior_files.items():
        if (row.get('pending_sync_cleanup') is True and row.get('playlists') == []
                and (prune or row.get('kind') == 'playlist')):
            pending_cleanup = True
        if isinstance(row, dict) and row.get("kind") == "track":
            for key in row.get("playlists") or ():
                prior_paths_by_key.setdefault(key, set()).add(path)
        elif (isinstance(row, dict) and row.get('kind') == 'playlist'
                and row.get('owned') is True and isinstance(row.get('source'), str)):
            prior_playlists[path] = row['source']
    changed_media_paths: set[str] = set()
    changed_art_paths: set[str] = set()
    for path, planned in files.items():
        row = prior_files.get(path) or {}
        expected_identity = f"{planned.size}:{planned.source_mtime_ns}:{expected_profile}"
        if (row.get("source") != str(planned.canonical_source.resolve())
                or row.get("source_identity") != expected_identity
                or row.get("title") != planned.title
                or row.get("artist") != planned.artist):
            changed_media_paths.add(path)
        source = _artwork_source(planned.track_id, art_cache, rockbox_art_cache)
        if source is not None and not _artwork_current(
                prior_files, Path(path).parent, source, art_variants, planned.track_id):
            changed_art_paths.add(path)
    changed_folders: set[str] = set()
    for index, playlist in enumerate(wanted):
        key = manifest.playlist_key(playlist)
        desired_paths = {entry.device_path for entry in entries[index]
                         if entry.device_path is not None}
        prior_paths = prior_paths_by_key.get(key, set())
        if (desired_paths != prior_paths
                or desired_paths & (changed_media_paths | changed_art_paths)):
            drifted_keys.add(key)
        if key in drifted_keys:
            changed_folders.update(path.rsplit('/', 1)[0] for path in desired_paths)
    to_export = [p for p in wanted if manifest.playlist_key(p) in drifted_keys]
    # The writer may resume an exact replacement. All other rows, including
    # removals, need clear claims before a changed sibling can publish.
    replacing = {manifest.playlist_key(playlist) for playlist in to_export}
    retained = [Path(path.lstrip('/')) for path, key in prior_playlists.items() if key not in replacing]
    try:
        session.revalidate()
        require_clear_claims(session, retained, replacement_claim, retirement_claim)
        require_sync_inventory(session, prior_files, wanted_keys,
                               replacing, files.keys(), changed_folders)
    except OSError as error:
        return _playlist_claim_conflict(session, error)
    if not to_export and validate_inputs is not None:
        validate_inputs()
    retry_only = not to_export and not removed_keys
    if retry_only and not pending_cleanup:
        return SyncReport(dry_run=False, cancelled=bool(should_cancel and should_cancel()),
                          mount_identity=session.mount_identity)

    # 1) Re-export ONLY the drifted playlists (copy any new files + rewrite their m3u8s
    #    + upsert their manifest entries). Unchanged playlists are skipped entirely —
    #    the big win: no re-verifying every file of every synced playlist each time.
    report = run(lib, to_export, target, layout="both" if name_migrations else "tree", dry_run=False,
                 concise_playlists=True,
                 on_progress=on_progress, should_cancel=should_cancel,
                 artist_overrides=artist_overrides, title_overrides=title_overrides,
                 art_cache=art_cache,
                 rockbox_media_cache=rockbox_media_cache,
                 rockbox_art_cache=rockbox_art_cache,
                 reuse_managed_inventory=True, _sync_prune=prune,
                 display_rows=display_rows,
                 validate_inputs=validate_inputs,
                 validate_artwork=validate_artwork,
                 expected_manifest_payload=expected_manifest_payload,
                 expected_manifest_absent=expected_manifest_absent,
                 volume_uuid=volume_uuid, _session=session) if to_export else SyncReport(
                     dry_run=False, mount_identity=session.mount_identity)

    # 2) Stale playlists are removed below through manifest ownership only.

    # Prune owned orphans only after a successful run, when a playlist was removed
    # or changed membership could leave files unreferenced. The keep-set spans
    # every wanted playlist so shared files stay safe. Cancelled or errored
    # partial runs skip orphan removal, removed-key publication and sidecar cleanup;
    # their retained removal baselines let the next Sync retry that work.
    # With nothing to copy, the copy loop never polled cancellation, so check
    # should_cancel again before cleanup without relabeling errors as Cancel.
    cancelled = report.cancelled or bool(should_cancel and should_cancel())
    stopped = report.device_write_interrupted or cancelled or any(row.errors for row in report.playlists)
    report.cancelled = cancelled
    media_prune = bool(
        prune and not stopped and (
            removed_keys or _dropped_tracks(
                prev, by_key, drift.changed,
                getattr(lib, "hidden_ids", frozenset()),
                getattr(lib, "removed_by_playlist", None))))

    # 4) Forget playlists that no longer exist in rekordbox.
    if not stopped:
        try:
            with destination_io(target, 'retirement'):
                mm = manifest.load(target, session=session)
                rows = mm.setdefault("files", {})
                try:
                    replaced = _require_cleanup_memberships(rows, planned_members, wanted_names, set(), cover_names)
                    if prune and replaced:
                        from .playlist_retirement import verify_cover_set
                        for folder in replaced:
                            verify_cover_set(session, folder, cover_names, rows)
                except OSError as error:
                    if destination_write_failed(error):
                        raise
                    raise _CleanupConflict(str(error)) from error
                if removed_keys:
                    for k in removed_keys:
                        mm["playlists"].pop(k, None)
                    for row in rows.values():
                        row["playlists"] = [
                            key for key in row["playlists"]
                            if key not in removed_keys
                        ]
                media_prune = media_prune or prune and any(
                    not row.get("playlists") and row.get("kind") in {"track", "artwork"}
                    for row in rows.values())
                preserved: list[str] = []
                # Pruning only drops rows, including references to files we leave in place.
                rows_before_prune = len(rows)
                _prune_manifest_owned(session, rows, media=media_prune, retry_only=retry_only,
                                      should_cancel=should_cancel, preserved=preserved)
                session.revalidate()
                if removed_keys or len(rows) != rows_before_prune:
                    manifest.save(target, mm, session=session)
                if preserved:
                    report.publication_complete = False
                    report.playlists.append(PlaylistReport(name='Rockbox cleanup', errors=[
                        f'Preserved legacy file without a saved identity: {path}' for path in preserved]))
        except OperationCancelled:
            report.cancelled = True
            report.publication_complete = False
            return report
        except _CleanupConflict as conflict:
            report.publication_complete = False
            report.playlists.append(PlaylistReport(name='Rockbox cleanup', errors=[str(conflict)]))
            return report
        except OSError as error:
            if not destination_write_failed(error):
                raise
            report.interrupt_cleanup(error)
            return report

    if not stopped:
        try:
            clean_applefiles(target, report.written_dirs, session=session)
        except DestinationWriteError as error:
            report.interrupt_cleanup(error)
    return report

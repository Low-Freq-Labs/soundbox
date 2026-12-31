"""Recoverable publication of one authorized, dual-format CDJ generation.

Only exact candidate paths, owned paths and assets of removed selected members
can change. Shared assets survive. Temporary originals are retired after durable commit. Manifest publication is last.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
import json
import io
import errno
import tempfile
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import time
import unicodedata
import uuid

from .cdj_usb import DATABASE_FILES, PROFILE_FILES, CdjReadSession, assert_no_database_journals, _identity,digest
from .sync import DeviceSession, _destination_stat
from .device_staging import (DestinationWriteError, claim_descriptor, destination_io,
                             destination_write_failed, device_output, exclusive_rename, staged_output,
                             _owned, _publication_parent, _require_parent)
from .operation_control import (CommittedOperationError, OperationCancelled,
                                cancellation_disabled, checkpoint, measure_io, phase_progress, record_metric)

MANIFEST = '.soundbox-cdj/manifest.json'
JOURNAL = '.soundbox-cdj/pending.json'
REUSABLE = '.soundbox-cdj/reusable.json'


class CommittedCleanupPending(CommittedOperationError):
    """The new generation is durable; only its owned retirement remains."""

    recovery_status = 'committed'

    def __init__(self, manifest: dict, error: Exception):
        self.manifest = manifest
        self.cleanup_cancelled = isinstance(error, OperationCancelled)
        super().__init__(f'Export saved, but space cleanup did not finish: {error}. '
                         'Choose Export again to finish cleanup.', result=manifest)


def _check_cancel(should_cancel=lambda:False, message='CDJ operation cancelled'):
    checkpoint()
    if should_cancel():
        raise OperationCancelled(message)


def _key(path):
    return unicodedata.normalize('NFD', path).casefold()


def _relative(path):
    parts = PurePosixPath(path).parts
    if not parts or any(p in ('/', '.', '..') or '\\' in p or ':' in p for p in parts):
        raise ValueError('Invalid CDJ relative path')
    allowed = (path in DATABASE_FILES or path in ('PIONEER/' + n for n in PROFILE_FILES)
               or path.startswith(('Contents/', 'PIONEER/USBANLZ/', 'PIONEER/Artwork/')))
    if not allowed:
        raise ValueError(f'Unrecognized CDJ destination: {path}')
    return path


class _Interference(ValueError):
    """Leave a disputed name and the outstanding transaction untouched."""


def _entity(info):
    if info is None:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise _Interference('CDJ destination is linked or not a regular file')
    # Rename can change ctime, and reconnect can change the mount number.
    return [info.st_ino, getattr(info, 'st_birthtime', None), info.st_size, info.st_mtime_ns]


def _at(parent, name):
    try:
        return os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None


class CdjSession(DeviceSession):
    def __init__(self, target, sources, *, token, volume_uuid, target_role='generic_usb',
                 destination_failed=lambda:False):
        self._bindings: dict[Path, list | None] = {}
        self._claims: Path | None = None
        self._direct_create = False
        self._restoring = False
        self.destination_failed = destination_failed
        self._require_destination()
        if not volume_uuid:
            raise ValueError('A verified USB volume identity is required')
        if target_role != 'generic_usb':
            raise ValueError('Unknown CDJ export target role')
        guard_paths = list(sources)
        with destination_io(Path(target), 'identity'):
            super().__init__(Path(target), guard_paths, create=False, allow_external_roots=True)
        if self.mount_identity[0] != token:
            raise ValueError('USB was remounted; prepare the export again')
        self.volume_uuid = volume_uuid
        self.target_role = target_role
        self.ipod_control_identity: tuple[int,int] | None = None
        self._directory_cache = {}
        self._validate_layout()

    @destination_io(None, 'identity')
    def _validate_layout(self):
        root=self.target.stat()
        root_identity=(root.st_dev,root.st_ino,root.st_mtime_ns,root.st_ctime_ns)
        cached=self._directory_cache.get(self.target)
        if cached is None or cached[0]!=root_identity:
            names: dict[str,list[str]]={}
            for path in self.target.iterdir():names.setdefault(_key(path.name),[]).append(path.name)
            cached=(root_identity,names);self._directory_cache[self.target]=cached
        names=cached[1]
        for marker in ('iPod_Control','.rockbox','.PIONEER'):
            observed=names.get(_key(marker),[])
            if observed and observed!=[marker]:
                raise ValueError('Ambiguous device layout spelling for CDJ export')
            if observed:
                raise ValueError('CDJ export requires a generic USB without iPod, Rockbox or hidden libraries')

    def _require_destination(self):
        # Recovery disables ordinary cancellation, but never a known USB failure.
        if self.destination_failed():
            raise DestinationWriteError('USB failed during concurrent export planning')

    @destination_io(None, 'identity')
    def revalidate(self):
        self._require_destination()
        super().revalidate()
        self._validate_layout()
        self._require_destination()

    def _directory_names(self, parent, info):
        if not stat.S_ISDIR(info.st_mode) or info.st_dev != self.mount_identity[0]:
            raise ValueError('CDJ parent is not a real directory on the captured mount')
        identity = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)
        cached = self._directory_cache.get(parent)
        if cached is None or cached[0] != identity:
            all_names: dict[str, list[str]] = {}
            for entry in parent.iterdir():
                all_names.setdefault(_key(entry.name), []).append(entry.name)
            cached = (identity, all_names)
            self._directory_cache[parent] = cached
        return cached[1]

    def media_directories(self, artist, album):
        """Choose spelling before rendering a new path. Never redirect a file."""
        checkpoint()
        parent = self.guard('Contents')
        result = [artist, album]
        for index, name in enumerate(result):
            if not name or name in ('.', '..') or '/' in name or '\\' in name:
                raise ValueError('Invalid CDJ media directory')
            try:
                info = parent.lstat()
            except FileNotFoundError:
                break
            names = self._directory_names(parent, info).get(_key(name), [])
            if not names:
                break
            if len(names) != 1:
                raise ValueError('Ambiguous FAT spelling in CDJ path')
            actual = parent / names[0]
            observed = actual.lstat()
            if not stat.S_ISDIR(observed.st_mode) or observed.st_dev != self.mount_identity[0]:
                raise ValueError('Unsafe CDJ media directory')
            # Unicode casefold is broader than a filesystem alias. Only use
            # the existing name if both spellings identify the same directory.
            if names[0] != name:
                try:
                    requested = (parent / name).lstat()
                except FileNotFoundError as exc:
                    raise ValueError('Ambiguous FAT spelling in CDJ path') from exc
                if not os.path.samestat(requested, observed):
                    raise ValueError('Ambiguous FAT spelling in CDJ path')
                result[index] = unicodedata.normalize('NFC', names[0])
            parent = actual
        return tuple(result)

    @destination_io(None, 'identity')
    def guard(self, path):
        self.revalidate()
        candidate=Path(path)
        if not candidate.is_absolute():candidate=self.target/candidate
        try:relative=candidate.relative_to(self.target)
        except ValueError:
            raise RuntimeError(f'REFUSING path outside device target: {candidate}') from None
        if relative.parts and _key(relative.parts[0]) in {_key('iPod_Control'), _key('.rockbox')}:
            raise ValueError('Invalid CDJ publication path')
        if '..' in relative.parts:raise ValueError('Invalid CDJ publication path')
        # No-follow observations replace repeated exists/resolve/stat passes.
        # Fresh parent identity still gates name reuse;
        # descriptor publication independently reopens/validates every parent.
        parent = self.target
        for component in relative.parts:
            try:info=parent.lstat()
            except FileNotFoundError:break
            names=self._directory_names(parent,info).get(_key(component),[])
            # A single canonically equivalent Unicode name preserves exactcase;
            # multiple or case-only aliases remain ambiguous on FAT.
            if names and (len(names)!=1 or unicodedata.normalize('NFD',names[0])!=unicodedata.normalize('NFD',component)):
                raise ValueError('Ambiguous FAT spelling in CDJ path')
            child = parent/component
            try:observed=child.lstat()
            except FileNotFoundError:break  # No descendant can exist yet.
            if stat.S_ISLNK(observed.st_mode):
                raise ValueError('Linked CDJ paths are not writable')
            if observed.st_dev!=self.mount_identity[0]:
                raise ValueError('CDJ path crosses the USB mount')
            parent = child
        return candidate

    @staticmethod
    def _flush_directory(fd):
        try:
            with measure_io('cdj_directory_flush'):
                os.fsync(fd)
        except OSError as exc:
            if exc.errno != errno.EINVAL:
                raise

    def _sync_directory(self, fd):
        self._require_destination()
        self._flush_directory(fd)
        self._require_destination()

    def _check_name(self, path, info):
        if path in self._bindings and _entity(info) != self._bindings[path]:
            raise _Interference(f'CDJ file changed, preserve recovery evidence: {path.name}')

    def _check_companions(self):
        with destination_io(self.target, 'baseline'):
            try:
                assert_no_database_journals(self.target, self.mount_identity[0])
            except ValueError as exc:
                raise _Interference(str(exc)) from exc

    def _require_manifest(self, payload):
        path = self.target/MANIFEST
        if self.read_optional(MANIFEST, limit=8*1024*1024) != payload:
            raise _Interference('CDJ manifest changed during publication')
        self._check_name(path, _destination_stat(path))

    def _finish_journal(self):
        self._check_companions()
        self.unlink(self.target/JOURNAL)
        if self._claims is not None:
            self._claims.unlink()
            self._claims = None
        self._bindings.clear()

    def _record_publication(self, destination, parent, handle):
        info = os.fstat(handle)
        binding = _entity(info)
        if _entity(_at(parent, destination.name)) != binding:
            raise _Interference(f'Published CDJ file changed: {destination.name}')
        if self._claims is not None:
            # Local only. Absence of a complete witness never permits rollback
            # over a file merely because its bytes match the candidate.
            name = destination.relative_to(self.target).as_posix()
            try:
                with self._claims.open('ab') as claims:
                    claims.write(_json([name, binding, self._restoring]))
                    claims.flush()
                    os.fsync(claims.fileno())
            except OSError as exc:
                raise _Interference('Local publication evidence unavailable; preserve the USB') from exc
            self._bindings[destination] = binding
        return info

    @contextmanager
    def _create_new(self, destination, acknowledge, before_publish):
        # exFAT lacks RENAME_EXCL. Never substitute a replacing rename.
        with _publication_parent(destination, self.parent_fd) as (parent, name, identity):
            def require_leaf():
                self.revalidate()
                try:
                    _require_parent(destination, self.parent_fd, identity, name)
                except RuntimeError as exc:
                    raise _Interference('CDJ publication parent changed') from exc
                if not _owned(parent, name, handle):
                    raise _Interference('Exclusive CDJ file changed; preserve it')

            if before_publish is not None:
                before_publish()
            self.revalidate()
            with destination_io(destination, 'create'):
                handle = os.open(name, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_RDWR,
                                 0o600, dir_fd=parent)
            try:
                with device_output(handle, destination, 'w+b', closefd=False,
                                   require_destination=self._require_destination) as output:
                    try:
                        yield output
                    except (OperationCancelled, OSError, ValueError) as error:
                        if isinstance(error, _Interference) or destination_write_failed(error):
                            raise
                        # A healthy cancellation or local candidate failure
                        # can release only our own still-open partial file.
                        with cancellation_disabled(), destination_io(destination, 'cleanup'):
                            require_leaf()
                            self._require_destination()
                            os.unlink(name, dir_fd=parent)
                            self._sync_directory(parent)
                        raise
                    with destination_io(destination, 'flush'):
                        require_leaf()
                        acknowledge(parent)
                        self._require_destination()
                        os.fsync(handle)
                        require_leaf()
                        self._sync_directory(parent)
            finally:
                with destination_io(destination, 'close'):
                    os.close(handle)

    def _publish(self, stream, destination, should_cancel=lambda:False, expected_sha256=None, *,
                 replace=True, before_publish=None, verify_previous=None, expected_previous=None) -> os.stat_result:
        import hashlib
        copied=hashlib.sha256() if expected_sha256 else None
        size=os.fstat(stream.fileno()).st_size if copied is not None else 0
        done=0;reported=time.monotonic()
        relative=Path(destination)
        try:relative=relative.relative_to(self.target)
        except ValueError:pass  # Relative destinations retain their original guard admission.
        label=relative.as_posix()
        if copied is not None:phase_progress('CDJ copying',0,size,label)
        published: os.stat_result | None = None

        def acknowledge(parent: int) -> None:
            nonlocal published
            published = self._record_publication(destination, parent, output.fileno())
            if not direct:
                self._sync_directory(parent)

        if destination in self._bindings:
            expected_previous = _destination_stat(destination)
            self._check_name(destination, expected_previous)
            replace = expected_previous is not None
        if label == DATABASE_FILES[2]:
            self._check_companions()

        direct = not replace and self._direct_create
        if direct:
            _check_cancel(should_cancel, 'CDJ publication cancelled')
            if verify_previous is not None:
                raise _Interference('Cannot verify a predecessor during exclusive creation')
            publication = self._create_new(destination, acknowledge, before_publish)
        else:
            publication = staged_output(destination, self.parent_fd, self.revalidate,
                           before_publish=before_publish, verify_previous=verify_previous,
                           expected_previous=expected_previous, after_publish=acknowledge,
                           mode=0o600, replace=replace, destination_failed=self.destination_failed)
        with publication as output:
            while True:
                _check_cancel(should_cancel, 'CDJ publication cancelled')
                block = stream.read(1024*1024)
                self._require_destination()
                if not block:break
                with destination_io(destination, 'write'):
                    output.write(block)
                if copied is not None:
                    record_metric('cdj_submitted_bytes', len(block))
                    copied.update(block)
                    done+=len(block)
                    now=time.monotonic()
                    if now-reported>=0.2:
                        phase_progress('CDJ copying',done,size,label)
                        reported=now
            if label == DATABASE_FILES[2]:
                self._check_companions()
            if copied is not None and copied.hexdigest()!=expected_sha256:
                raise ValueError('Candidate changed while copying')
        if copied is not None:phase_progress('CDJ copying',done,size,label)
        assert published is not None
        return published

    def atomic_write(self, destination, data, *, replace=True, before_publish=None, verify_previous=None):
        with cancellation_disabled(), destination_io(destination):
            try:
                self._publish(io.BytesIO(data), destination, replace=replace,
                              before_publish=before_publish, verify_previous=verify_previous)
            except OSError as exc:
                if (exc.errno != errno.ENOTSUP or exc.filename != destination.name
                        or self._bindings.get(destination, True) is not None or self._direct_create
                        or before_publish is not None or verify_previous is not None):
                    raise
                self._direct_create = True
                self._publish(io.BytesIO(data), destination, replace=False)

    def atomic_copy(self, source, destination, *, should_cancel=lambda:False,
                    expected_sha256=None, replace=True, expected_previous=None) -> os.stat_result:
        with Path(source).open('rb') as stream:
            return self._publish(stream, destination, should_cancel, expected_sha256,
                                 replace=replace, expected_previous=expected_previous)

    def rename(self, source, destination):
        with destination_io(destination, 'rename'), self.parent_fd(source) as (source_fd, source_name):
            with self.parent_fd(destination, create=True) as (target_fd, target_name):
                self.revalidate()
                current = _at(source_fd, source_name)
                self._check_name(source, current)
                target = _at(target_fd, target_name)
                self._check_name(destination, target)
                if target is None:
                    try:
                        exclusive_rename(source_fd, source_name, target_fd, target_name)
                    except OSError as exc:
                        if exc.errno != errno.ENOTSUP:
                            raise
                        # Only a freshly reserved private slot can be replaced.
                        if not destination.is_relative_to(self.target/'.soundbox-cdj/transactions'):
                            self._direct_create = True
                            expected = _recovery_digest(source)
                            self._check_name(source, _at(source_fd, source_name))
                            self._restoring = True
                            try:
                                self.atomic_copy(source, destination, replace=False, expected_sha256=expected)
                            finally:
                                self._restoring = False
                            if expected is None or _recovery_digest(destination) != expected:
                                raise _Interference('Restored CDJ file failed verification')
                            self._check_name(destination, _at(target_fd, target_name))
                            self.unlink(source)
                            return
                        slot = os.open(target_name, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW,
                                       0o600, dir_fd=target_fd)
                        with claim_descriptor(slot):
                            if _entity(os.fstat(slot)) != _entity(_at(target_fd, target_name)):
                                raise _Interference('Private CDJ slot changed')
                            self._check_name(source, _at(source_fd, source_name))
                            self._require_destination()
                            os.replace(source_name, target_name, src_dir_fd=source_fd, dst_dir_fd=target_fd)
                else:
                    if destination not in self._bindings:
                        raise _Interference('Unverified CDJ restoration destination')
                    os.replace(source_name, target_name, src_dir_fd=source_fd, dst_dir_fd=target_fd)
                self._bindings[destination] = _entity(current)
                self._bindings[source] = None
                self._check_name(destination, _at(target_fd, target_name))
                self._sync_directory(source_fd)
                self._sync_directory(target_fd)

    def unlink(self, path, *, missing_ok=False):
        with destination_io(path, 'unlink'), self.parent_fd(path) as (fd, name):
            self.revalidate()
            self._check_name(path, _at(fd, name))
            try:
                os.unlink(name, dir_fd=fd)
            except FileNotFoundError:
                if not missing_ok:
                    raise
            self._sync_directory(fd)

    @destination_io(None, 'readback')
    def read_optional(self, path, *, limit=64*1024*1024):
        self.guard(self.target/path)
        reader = CdjReadSession(self.target, self.mount_identity[0])
        try:
            try:
                return reader.read(path, limit=limit)
            except FileNotFoundError:
                return None
        finally:
            reader.close()


def load_manifest(session):
    return read_manifest(session)[0]


def read_manifest(session):
    """Pair the validated model with the same bounded captured payload."""
    raw = session.read_optional(MANIFEST, limit=8*1024*1024)
    if raw is None:
        return None,None
    value = json.loads(raw)
    if (value.get('schema') != 1 or value.get('volume_uuid') != session.volume_uuid
            or not isinstance(value.get('files'), dict) or not isinstance(value.get('selection'), list)):
        raise ValueError('Unsupported or mismatched CDJ manifest')
    seen = set()
    for path, contract in value['files'].items():
        _relative(path)
        key = _key(path)
        if key in seen or not isinstance(contract.get('owned'), bool) or not isinstance(contract.get('size'), int) or len(contract.get('sha256', '')) != 64:
            raise ValueError('Invalid CDJ ownership inventory')
        seen.add(key)
    return value,raw


@dataclass(frozen=True)
class Change:
    path: str
    old_sha256: str | None
    new_sha256: str | None
    size: int = 0
    retire: bool = False
    original: list | None = None


@dataclass
class CdjPlan:
    target: Path
    mount_identity: tuple[int, int]
    volume_uuid: str
    candidate: Path
    manifest: dict
    changes: tuple[Change, ...]
    old_manifest: bytes | None
    replaces_native_library: bool
    tracks: int
    playlists: int
    workspace: tempfile.TemporaryDirectory | None = field(default=None, repr=False)
    recovery_root: Path | None = None
    target_role: str = 'generic_usb'
    ipod_control_identity: tuple[int,int] | None = None
    overwritten_playlists: tuple[str,...] = ()
    setup_profile_hashes: tuple[tuple[str,str],...] = ()
    partial_track_ids: tuple[int,...] = ()
    partial_playlist_ids: tuple[int,...] = ()
    partial_nodes: tuple[dict,...] = field(default=(), repr=False)
    captured_metadata: dict | None = field(default=None, repr=False)
    captured_bindings: dict = field(default_factory=dict, repr=False)
    deferred_predecessor: bool = False
    manifest_entity: list | None = None

    @property
    def requires_commit(self):
        if self.changes:return True
        if self.old_manifest is None:return bool(self.manifest.get('selection'))
        before=json.loads(self.old_manifest)
        def normalized(value):
            result={k:v for k,v in value.items() if k!='generation'}
            for key in ('foreign_tracks','foreign_playlists'):result.setdefault(key,[])
            return result
        return normalized(before)!=normalized(self.manifest)

    def close(self):
        if self.workspace is not None:
            self.workspace.cleanup()
            self.workspace = None


def _baseline_hash(path, cancel):
    with destination_io(path, 'baseline'):
        return _hash_file(path, cancel)


def _free_space(target):
    with destination_io(target, 'space'):
        return shutil.disk_usage(target).free


def _hash_file(path, cancel=lambda: False, *, stage='cdj_baseline'):
    import hashlib
    digest_value = hashlib.sha256()
    _check_cancel(cancel)
    # Mark a failed destination read before closing the stream can mask it.
    read = nullcontext() if stage == 'cdj_candidate' else destination_io(path, 'readback')
    with measure_io(stage), path.open('rb') as stream, read:
        while True:
            _check_cancel(cancel)
            block = stream.read(1024*1024)
            if not block:break
            record_metric(stage + '_bytes', len(block))
            digest_value.update(block)
    return digest_value.hexdigest()


_UNCAPTURED_MANIFEST = object()


def make_plan(session, candidate, *, selection, db_id, view, workspace=None, should_cancel=lambda:False, settings_only=False, recovery_root=None, allowed_profile_changes=(), retained_files=(), source_contracts=None, catalog_baseline=None, allowed_asset_changes=(), expected_manifest=_UNCAPTURED_MANIFEST, expected_profile_hashes=None, removed_files=(), deferred_baseline=None):
    # The inspector also returns per-membership IDs for browser presentation.
    # Keep that ephemeral projection out of every render/merge/settings/initialize
    # manifest, matching read_library's catalog. Otherwise an unchanged repeat
    # would publish a new generation solely to remove this display field.
    view = dict(view)
    view.pop('playlist_track_ids', None)
    if deferred_baseline is None and session.read_optional(JOURNAL, limit=8*1024*1024) is not None:
        raise ValueError('Interrupted CDJ transaction requires recovery before another export')
    manifest_entity = None
    if deferred_baseline is None:
        manifest_path = session.target/MANIFEST
        manifest_entity = _entity(_destination_stat(manifest_path))
        previous,old_manifest = read_manifest(session)
        if manifest_entity != _entity(_destination_stat(manifest_path)):
            raise _Interference('USB manifest changed during preparation')
    else:
        if settings_only:
            raise ValueError('Settings cannot use a predicted export predecessor')
        previous=deferred_baseline
        old_manifest=_json(previous)
    if expected_manifest is not _UNCAPTURED_MANIFEST and old_manifest != expected_manifest:
        raise ValueError('USB manifest changed during preparation; retry the export')
    if catalog_baseline is not None:
        original = previous['files'] if previous else {}
        if any(contract != original.get(path) for path,contract in catalog_baseline['files'].items() if path not in DATABASE_FILES):
            raise ValueError('Catalog refresh cannot change media ownership')
        previous = catalog_baseline
    previous_files = previous['files'] if previous else {}
    removed_files=set(removed_files)
    if settings_only and removed_files:
        raise ValueError('Settings cannot remove media')
    for path in removed_files:
        _relative(path)
        if path in DATABASE_FILES or path in ('PIONEER/'+n for n in PROFILE_FILES):
            raise ValueError('Playlist cleanup can remove only retired media assets')
    candidate = Path(candidate)
    retained_files = set(retained_files)
    if any(path not in previous_files or path in DATABASE_FILES for path in retained_files):
        raise ValueError('Retained CDJ inventory has no matching committed owner')
    # Normal export trusts unchanged committed inventory. Verify/Deep Verify
    # audit retained files explicitly; an addition does not walk their paths.
    inventory = {path: dict(previous_files[path]) for path in retained_files}
    changes, seen = [], {_key(path) for path in retained_files}
    replaces = False
    source_contracts = source_contracts or {}
    expected_profile_hashes = expected_profile_hashes or {}
    if not set(expected_profile_hashes) <= set(allowed_profile_changes):
        raise ValueError('Profile baseline requires an explicitly allowed settings change')
    if any(not p.startswith('PIONEER/USBANLZ/') or PurePosixPath(p).suffix not in ('.DAT','.EXT','.2EX') for p in allowed_asset_changes):
        raise ValueError('Only selected native analysis may change through catalog adoption')
    reuse_proof = reusable_proof(session,recovery_root) if deferred_baseline is None else {}
    reusable = reuse_proof.get('files',{})
    # Never let a partial native candidate reach publication.
    if not settings_only and any(not (candidate/p).is_file() for p in DATABASE_FILES):
        raise ValueError('Both native library formats are required')
    for local in sorted(candidate.rglob('*')):
        _check_cancel(should_cancel, 'CDJ preparation cancelled')
        if local.is_symlink():
            raise ValueError('Candidate contains a linked path')
        if not local.is_file():
            continue
        path = _relative(local.relative_to(candidate).as_posix())
        if _key(path) in seen:
            raise ValueError('Candidate has a FAT filename collision')
        seen.add(_key(path))
        if deferred_baseline is None:session.guard(session.target/path)
        new_hash, size = _hash_file(local, should_cancel, stage='cdj_candidate'), local.stat().st_size
        if path in source_contracts and (new_hash,size)!=(source_contracts[path]['sha256'],source_contracts[path]['size']):
            raise ValueError('Generated CDJ audio differs from captured source')
        destination = session.target/path
        owner = previous_files.get(path)
        old = None
        if deferred_baseline is not None:
            old=owner['sha256'] if owner else None
        elif (info := _destination_stat(destination)) is not None:
            if not stat.S_ISREG(info.st_mode):
                raise ValueError('CDJ destination is not a regular file')
            # Hash the affected destination before approval; never infer ownership
            # from a matching name, source path, or browser display record.
            if (owner and owner['owned'] and path not in DATABASE_FILES
                    and path not in ('PIONEER/'+n for n in PROFILE_FILES)
                    and owner['sha256'] == new_hash and info.st_size == owner['size']):
                old = owner['sha256']
            else:
                # Interrupted, unowned payloads require fresh exact bytes.
                # FAT/exFAT can preserve the entire stat tuple across writes.
                old = _baseline_hash(destination, should_cancel)
        profile_path = path in ('PIONEER/' + n for n in PROFILE_FILES)
        if path in expected_profile_hashes and old != expected_profile_hashes[path]:
            raise ValueError('USB settings changed during preparation; retry to preserve the current profile')
        if profile_path and old is not None and old != new_hash and path not in allowed_profile_changes:
            raise ValueError('USB settings changed during preparation; retry to preserve the current profile')
        if owner and old != owner['sha256'] and not profile_path and not settings_only and path not in allowed_asset_changes:
            raise ValueError(f'Owned CDJ file changed outside SoundBox: {path}')
        owned = bool(owner and owner['owned']) or old is None or path in DATABASE_FILES or reusable.get(path)==new_hash==old
        if old is not None and old != new_hash:
            if (not owner or not owner['owned']) and path not in DATABASE_FILES and path not in allowed_profile_changes and path not in allowed_asset_changes:
                raise ValueError(f'Unowned CDJ file conflicts with the export: {path}')
            if path in DATABASE_FILES and (previous is None or not previous.get('library_managed', True)):
                replaces = True
        inventory[path] = dict(size=size, sha256=new_hash, owned=owned)
        if old != new_hash:
            changes.append(Change(path, old, new_hash, size,
                                  original=_entity(info) if deferred_baseline is None else None))
    for path, owner in previous_files.items():
        if path in inventory:
            continue
        if path in removed_files:
            continue
        if settings_only or not owner['owned']:
            inventory[path] = owner
            continue
        # Removed managed media participates in this same reviewed rollback set.
        destination = session.guard(session.target/path)
        if deferred_baseline is None:
            info = _destination_stat(destination)
            if (info is None or not stat.S_ISREG(info.st_mode)
                    or _baseline_hash(destination, should_cancel) != owner['sha256']):
                raise ValueError(f'Removed owned CDJ file changed: {path}')
        changes.append(Change(path, owner['sha256'], None,
                              original=_entity(info) if deferred_baseline is None else None))
    last_report = time.monotonic()
    for index, path in enumerate(sorted(removed_files), 1):
        if path in inventory:
            raise ValueError('Removed media is still in the export inventory')
        if deferred_baseline is not None:
            owner=previous_files.get(path)
            if owner and owner.get('owned'):
                changes.append(Change(path,owner['sha256'],None,retire=True))
            continue
        destination=session.guard(session.target/path)
        if (info := _destination_stat(destination)) is not None:
            if not stat.S_ISREG(info.st_mode):
                raise ValueError('Removed CDJ asset is not a regular file')
            changes.append(Change(path, _baseline_hash(destination, should_cancel), None,
                                  retire=True, original=_entity(info)))
        now = time.monotonic()
        if now - last_report >= 0.1 or index == len(removed_files):
            phase_progress('CDJ checking removals', index, len(removed_files), path)
            last_report = now
    if not source_contracts.keys() <= inventory.keys():
        raise ValueError('Captured CDJ audio is missing from the candidate')
    required = sum(c.size for c in changes if c.new_sha256)
    if deferred_baseline is None and required + 16*1024*1024 > _free_space(session.target):
        raise ValueError('Insufficient USB free space for the recoverable generation')
    manifest = dict(schema=1, volume_uuid=session.volume_uuid, generation=uuid.uuid4().hex,
                    db_id=db_id, selection=selection, files=inventory, view=view,
                    library_managed=(previous.get('library_managed', True) if previous else False) if settings_only else True)
    result=CdjPlan(session.target, session.mount_identity, session.volume_uuid, candidate,
                   manifest, tuple(changes), old_manifest, replaces, int(view['tracks']),
                   len([p for p in view['playlists'] if not p['folder']]), workspace, recovery_root,
                   session.target_role,session.ipod_control_identity)
    result.manifest_entity = manifest_entity
    result.deferred_predecessor=deferred_baseline is not None
    return result


def _json(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'))+'\n').encode()


def _proof_binding(session, root):
    path = session.target / REUSABLE
    before = _entity(_destination_stat(path))
    if before is None or root is None:
        return None
    raw = session.read_optional(REUSABLE, limit=8*1024*1024)
    try:
        proof = json.loads(raw)
        receipt = _receipt_path(root, session.volume_uuid, proof['generation'])
        if (proof['volume_uuid'] == session.volume_uuid and proof['schema'] == 1
                and receipt.with_suffix('.reusable.json').read_bytes() == raw
                and before == _entity(_destination_stat(path))):
            return before
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _check_baseline(session, change, should_cancel=lambda:False):
    path = session.guard(session.target/change.path)
    info = _destination_stat(path)
    if change.original is not None and _entity(info) != change.original:
        raise _Interference('USB changed after approval; prepare the export again')
    if change.old_sha256 is None:
        if info is not None:
            raise ValueError('USB changed after approval; a new destination is occupied')
    elif info is None or not stat.S_ISREG(info.st_mode) or _baseline_hash(path, should_cancel) != change.old_sha256:
        raise ValueError('USB changed after approval; prepare the export again')
    session._bindings.setdefault(path, _entity(info))
    session._check_name(path, _destination_stat(path))


def commit(plan, *, should_cancel=lambda:False, on_progress=lambda *_:None, destination_failed=lambda:False):
    """Publish a prepared plan in its owned lane, authorized by a drop or review."""
    started=time.perf_counter_ns()
    try:
        completed: set[str] = set()
        try:
            return _commit(plan,should_cancel=should_cancel,on_progress=on_progress,
                           completed=completed, destination_failed=destination_failed)
        except OperationCancelled:
            from .operation_control import user_cancelled
            if destination_failed() or not plan.partial_track_ids or not user_cancelled():
                raise
            from contextvars import copy_context
            cancellation_context=copy_context()
            from .cdj_partial_export import finalize_partial
            with cancellation_disabled():
                return finalize_partial(plan, completed, on_progress=on_progress,
                    current=lambda:cancellation_context.run(user_cancelled),
                    destination_failed=destination_failed)
    finally:
        record_metric('cdj_commit_elapsed_ns',time.perf_counter_ns()-started)


class _ReadbackMismatch(ValueError):
    """The destination was readable but did not match the approved payload."""


def _verify_published(session, relative, expected):
    """Hash the pinned destination, retaining exact before/after entity epochs."""
    import hashlib
    with measure_io('cdj_readback'), session.parent_fd(session.target/relative) as (parent, name):
        descriptor=os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with claim_descriptor(descriptor):
            before=os.fstat(descriptor)
            if not stat.S_ISREG(before.st_mode) or before.st_size!=expected['size']:
                raise _ReadbackMismatch('Published CDJ asset size/type failed readback: '+relative)
            checksum=hashlib.sha256()
            remaining=before.st_size
            while remaining:
                block=os.read(descriptor,min(1024*1024,remaining))
                if not block:
                    raise _ReadbackMismatch('Published CDJ asset ended during readback: '+relative)
                checksum.update(block)
                remaining-=len(block)
            if os.read(descriptor,1):
                raise _ReadbackMismatch('Published CDJ asset grew during readback: '+relative)
            after=os.fstat(descriptor)
            session.revalidate()
            current=os.stat(name,dir_fd=parent,follow_symlinks=False)
            if (_identity(before)!=_identity(after) or _identity(after)!=_identity(current)
                    or checksum.hexdigest()!=expected['sha256']):
                raise _ReadbackMismatch('Published CDJ asset failed readback: '+relative)
            record_metric('cdj_readback_bytes',before.st_size)
            return _identity(after)


def _commit(plan, *, should_cancel, on_progress, completed=None, verify_assets=(),
            destination_failed=lambda:False):
    preflight_started=time.perf_counter_ns()
    _check_cancel(should_cancel, 'CDJ export cancelled before publication')
    session = CdjSession(plan.target, [], token=plan.mount_identity[0], volume_uuid=plan.volume_uuid,
                         target_role=plan.target_role, destination_failed=destination_failed)
    if session.mount_identity != plan.mount_identity:
        raise ValueError('USB identity changed after approval')
    if session.ipod_control_identity!=plan.ipod_control_identity:
        raise ValueError('iPod USB layout changed after approval')
    session._bindings[session.target/JOURNAL] = None
    # A queued extension's predecessor does not yet exist when it is
    # prepared. Bind that one on admission alongside its exact approved bytes.
    manifest_path = session.target/MANIFEST
    session._bindings[manifest_path] = _entity(_destination_stat(manifest_path))
    if session.read_optional(JOURNAL, limit=8*1024*1024) is not None:
        raise ValueError('An interrupted generation is awaiting recovery')
    if session.read_optional(MANIFEST, limit=8*1024*1024) != plan.old_manifest:
        raise ValueError('USB manifest changed after approval')
    session._check_name(manifest_path, _destination_stat(manifest_path))
    needs_commit = bool(verify_assets or plan.requires_commit)
    if (needs_commit and not plan.deferred_predecessor
            and plan.manifest_entity != session._bindings[manifest_path]):
        raise _Interference('USB manifest changed after approval')
    if plan.deferred_predecessor:
        required=sum(change.size for change in plan.changes if change.new_sha256)
        if required+16*1024*1024>_free_space(session.target):
            raise ValueError('Insufficient USB free space for the admitted export addition')
    with destination_io(session.target, 'baseline'):
        assert_no_database_journals(session.target,session.mount_identity[0])
    for path,expected in plan.setup_profile_hashes:
        if path not in {'PIONEER/'+name for name in PROFILE_FILES}:
            raise ValueError('Invalid setup-only player profile precondition')
        raw=session.read_optional(path,limit=64*1024)
        if raw is None or digest(raw)!=expected:
            raise ValueError('USB settings changed after setup was prepared; select it again')
    # Entire target/candidate contract is checked before the first write.
    phase_progress('CDJ checking',0,len(plan.changes),'')
    checked_at=time.monotonic()
    for index,change in enumerate(plan.changes):
        _check_cancel(should_cancel, 'CDJ export cancelled before publication')
        _check_baseline(session, change,should_cancel)
        # Small metadata is checked before publication; new audio is hashed in
        # its one copy pass, rather than read twice locally and again from USB.
        if change.new_sha256 and not change.path.startswith('Contents/') and _hash_file(plan.candidate/change.path, should_cancel, stage='cdj_candidate') != change.new_sha256:
            raise ValueError('Candidate changed after approval')
        now=time.monotonic()
        if now-checked_at>=0.1 or index+1==len(plan.changes):
            phase_progress('CDJ checking',index+1,len(plan.changes),change.path)
            checked_at=now
    # A partial receipt names a specific generation. Even a byte-identical
    # subset must verify its assets and publish that generation before ACK.
    if not needs_commit:
        record_metric('cdj_preflight_elapsed_ns',time.perf_counter_ns()-preflight_started)
        return plan.manifest
    for path in DATABASE_FILES:
        if path in plan.manifest['files'] and not any(c.path==path for c in plan.changes):
            if _baseline_hash(session.guard(session.target/path),should_cancel)!=plan.manifest['files'][path]['sha256']:
                raise ValueError('USB library changed during preparation; retry the update')
    record_metric('cdj_preflight_elapsed_ns',time.perf_counter_ns()-preflight_started)
    verify_assets=set(verify_assets)
    changed_assets={change.path for change in plan.changes if change.new_sha256}
    for path in sorted(verify_assets-changed_assets):
        _check_cancel(should_cancel, 'CDJ retained media readback cancelled')
        with destination_io(session.target / path, 'asset_readback'):
            _verify_published(session,path,plan.manifest['files'][path])
    transaction = '.soundbox-cdj/transactions/'+plan.manifest['generation']
    journal = dict(schema=1, volume_uuid=plan.volume_uuid, mount_identity=list(plan.mount_identity),
                   transaction=transaction, state='executing',
                   originals={c.path: session._bindings[session.target/c.path]
                              for c in plan.changes if c.old_sha256},
                   manifest_entity=session._bindings[session.target/MANIFEST],
                   reusable_entity=_proof_binding(session, plan.recovery_root),
                   old_manifest=plan.old_manifest.decode() if plan.old_manifest else None,
                   new_manifest=plan.manifest,
                   changes=[dict(path=c.path, old=c.old_sha256, new=c.new_sha256,**({'retire':True} if c.retire else {})) for c in plan.changes])
    if plan.recovery_root is None:
        raise ValueError('A local CDJ recovery receipt directory is required')
    intent = _json(journal)
    if len(intent) > 8*1024*1024:
        raise ValueError('CDJ journal exceeds the recovery read limit')
    receipt = _receipt_path(plan.recovery_root, session.volume_uuid, plan.manifest['generation'])
    receipt.parent.mkdir(parents=True, exist_ok=True)
    session._claims = receipt.with_suffix('.claims')
    session._claims.touch(exist_ok=False)
    with receipt.open('xb') as output:
        output.write(_json({k:v for k,v in journal.items() if k != 'state'}))
        output.flush()
        os.fsync(output.fileno())
    directory_fd = os.open(receipt.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    _check_cancel(should_cancel, 'CDJ export cancelled before publication')
    phase_progress('CDJ saving',0,1,'')
    try:
        session.atomic_write(session.target/JOURNAL, intent)
    except Exception as error:
        # A directory flush may fail after the executing journal became visible.
        # Preserve the receipt and check the actual decision on a fresh mount.
        if isinstance(error, (_Interference, FileExistsError)) or destination_write_failed(error):
            setattr(error, "recovery_status", "recovery required")
        raise
    retirement_count=sum(c.retire for c in plan.changes)
    total=len(plan.changes)+retirement_count
    try:
        # Retire each original immediately before its replacement. The durable
        # intent covers the whole set: original bytes remain live or in recovery
        # at every interruption boundary.
        for index, change in enumerate(plan.changes):
            _check_cancel(should_cancel, 'CDJ export cancelled; restoring previous generation')
            phase_progress('CDJ publishing',index,len(plan.changes),change.path)
            with destination_io(session.target / change.path, 'baseline'):
                if change.path in DATABASE_FILES:
                    assert_no_database_journals(session.target, session.mount_identity[0])
                _check_baseline(session, change, should_cancel)
                path = session.guard(session.target / change.path)
            if change.old_sha256:
                with destination_io(path, 'move_original'):
                    backup = session.guard(session.target/transaction/change.path)
                    session._bindings[backup] = None
                    session.rename(path, backup)
            if change.new_sha256:
                copy_started=time.perf_counter_ns()
                try:
                    session.atomic_copy(plan.candidate/change.path, path, should_cancel=should_cancel,
                                        expected_sha256=change.new_sha256, replace=False)
                finally:
                    record_metric('cdj_copy_elapsed_ns',time.perf_counter_ns()-copy_started)
                record_metric('cdj_published_bytes',change.size)
                if change.path in verify_assets:
                    with destination_io(path, 'asset_readback'):
                        _verify_published(session,change.path,plan.manifest['files'][change.path])
                if completed is not None:completed.add(change.path)
            on_progress(index+1, total, change.path)
            phase_progress('CDJ publishing',index+1,len(plan.changes),change.path)
        _check_cancel(should_cancel, 'CDJ export cancelled; restoring previous generation')
        phase_progress('CDJ finalizing',0,1,'')
        for relative in DATABASE_FILES:
            expected=plan.manifest['files'].get(relative)
            if expected is None:
                continue  # Settings-only operations can retain a legacy subset.
            if expected['size']>64*1024*1024:
                raise ValueError('CDJ catalog exceeds bounded readback size')
            with destination_io(session.target / relative, 'catalog_readback'):
                _verify_published(session,relative,expected)
        # A concurrent addition can lose the attachment during catalog readback.
        # Leave the executing journal for reconnect even at this late boundary.
        if destination_failed():
            raise OperationCancelled('USB failed before manifest publication')
        session._check_companions()
        for change in plan.changes:
            live = session.target/change.path
            session._check_name(live, _destination_stat(live))
        session._check_name(session.target/JOURNAL, _destination_stat(session.target/JOURNAL))
        payload = _json(plan.manifest)
        session.atomic_write(session.target/MANIFEST, payload)
        if destination_failed():
            raise OperationCancelled('USB failed before the commit acknowledgement')
        session._require_manifest(payload)
        session._check_companions()
        journal['state'] = 'committed'
        session.atomic_write(session.target/JOURNAL, _json(journal))
        record_metric('cdj_committed_copy_bytes', sum(change.size for change in plan.changes if change.new_sha256))
    except Exception as error:
        if isinstance(error, (_Interference, FileExistsError)) or destination_write_failed(error) or destination_failed():
            # The local receipt and pending journal already identify every
            # change. Reconcile against fresh bytes on a healthy attachment.
            setattr(error, 'recovery_status', 'recovery required')
            raise
        try:
            recover(session, plan.recovery_root, retain_new=True)
        except Exception as recovery_error:
            # A cancellation with unresolved recovery cannot finalize a subset.
            recovery_error.add_note(f'Original publication failure: {error!r}')
            setattr(recovery_error, 'recovery_status', 'recovery required')
            raise recovery_error from error
        if isinstance(error, OperationCancelled):
            setattr(error, 'recovery_status', 'rolled back')
        raise
    cleanup_started=time.perf_counter_ns()
    try:
        phase_progress('CDJ cleanup',0,retirement_count,'')
        def retired(done,path):
            on_progress(len(plan.changes)+done,total,path)
            phase_progress('CDJ cleanup',done,retirement_count,path)
        _retire_removed(session,journal,should_cancel=should_cancel,
                        on_progress=retired)
        _check_cancel(should_cancel, 'CDJ cleanup cancelled after saving the export')
        session._finish_journal()
        phase_progress('CDJ finished',1,1,'')
    except Exception as exc:
        raise CommittedCleanupPending(plan.manifest, exc) from exc
    finally:
        record_metric('cdj_cleanup_elapsed_ns',time.perf_counter_ns()-cleanup_started)
    return plan.manifest


def _receipt_path(root, volume_uuid, generation):
    uuid.UUID(volume_uuid)
    if len(generation) != 32 or any(c not in '0123456789abcdef' for c in generation):
        raise ValueError('Invalid CDJ generation identity')
    requested = Path(root).absolute()
    if any(p.is_symlink() for p in (requested,*requested.parents)):
        raise ValueError('Local recovery paths cannot be linked')
    root = requested.resolve(strict=False)
    return root/volume_uuid/(generation+'.json')


def _retire_removed(session, journal, *, should_cancel=lambda:False, on_progress=lambda *_:None):
    """Resume exact selected-member cleanup only after manifest-last commit."""
    _check_cancel(should_cancel, 'CDJ cleanup cancelled after saving the export')
    with destination_io(session.target, 'cleanup'):
        if journal['state'] != 'committed':
            raise ValueError('Media retirement requires the committed manifest')
        session._require_manifest(_json(journal['new_manifest']))
        session._check_name(session.target/JOURNAL, _destination_stat(session.target/JOURNAL))
    session._check_companions()
    paths=[]
    for change in journal['changes']:
        _check_cancel(should_cancel, 'CDJ cleanup cancelled after saving the export')
        if not change['old']:
            continue
        relative=_relative(change['path'])
        if change.get('retire') and (change['new'] is not None or relative in DATABASE_FILES
                                     or relative in ('PIONEER/'+n for n in PROFILE_FILES)):
            raise ValueError('Invalid media retirement')
        with destination_io(session.target, 'cleanup'):
            live = session.target / relative
            current = _destination_stat(live)
            if change['new'] is None and current is not None:
                raise ValueError('Removed media reappeared; preserve recovery')
            session._check_name(live, current)
            backup = session.guard(session.target / journal['transaction'] / relative)
            try:
                info = backup.lstat()
            except FileNotFoundError:
                continue
            session._check_name(backup, info)
            if not stat.S_ISREG(info.st_mode) or _hash_file(backup,should_cancel)!=change['old']:
                raise ValueError('Removed media recovery changed; preserve it')
            paths.append((backup, change.get('retire', False)))
    if paths:
        for relative in (JOURNAL, MANIFEST):
            path = session.target/relative
            session._check_name(path, _destination_stat(path))
    retired = 0
    for backup, report_removal in paths:
        _check_cancel(should_cancel, 'CDJ cleanup cancelled after saving the export')
        session.unlink(backup)
        # Superseded catalog copies are internal to this transaction.
        if report_removal:
            retired += 1
            on_progress(retired, backup.name)


def recover(session, recovery_root, *, dry_run=False, retain_new=False):
    """Finish approved recovery even when its caller's operation was cancelled."""
    with cancellation_disabled():
        return _recover(session,recovery_root,dry_run=dry_run,retain_new=retain_new)


def _recovery_digest(path):
    """Only confirmed absence can be treated as a missing transaction member."""
    with destination_io(path, 'recovery'):
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('Unexpected CDJ recovery file type; preserve all evidence')
        return _hash_file(path, stage='cdj_recovery')


def _retained_assets(session, recovery_root, journal):
    """Reconcile prior paired evidence only for unchanged, approved retry assets."""
    prior = reusable_proof(session, recovery_root).get('files', {})
    inventory = journal['new_manifest']['files']
    changed = {entry['path'] for entry in journal['changes']}
    for name, checksum in prior.items():
        contract = inventory.get(name)
        if (name in changed or not contract or not contract['owned']
                or contract['sha256'] != checksum
                or not name.startswith(('Contents/', 'PIONEER/USBANLZ/', 'PIONEER/Artwork/'))):
            continue
        with destination_io(session.target / name, 'recovery'):
            try:
                identity = _verify_published(session, _relative(name), contract)
            except (FileNotFoundError, _ReadbackMismatch) as error:
                if destination_write_failed(error):
                    raise
                # A missing or disputed optional asset grants no ownership.
                continue
        yield name, checksum, list(identity)


def _recover(session, recovery_root, *, dry_run=False, retain_new=False):
    with destination_io(session.target, 'recovery'):
        assert_no_database_journals(session.target,session.mount_identity[0])
    raw = session.read_optional(JOURNAL, limit=8*1024*1024)
    if raw is None:
        return
    value = json.loads(raw)
    if (value.get('schema') != 1 or value.get('volume_uuid') != session.volume_uuid
            or value.get('state') not in ('executing', 'committed')):
        raise ValueError('Unknown CDJ recovery state; preserve the USB unchanged')
    if recovery_root is None:
        raise ValueError('Local CDJ recovery authority is unavailable')
    receipt = _receipt_path(recovery_root, session.volume_uuid, value['new_manifest']['generation'])
    expected = json.loads(receipt.read_bytes())
    if expected != {k:v for k,v in value.items() if k != 'state'}:
        raise ValueError('USB journal does not match its locally approved recovery receipt')
    if not isinstance(value.get('originals'), dict):
        raise _Interference('Earlier CDJ export lacks file identities. Preserve this USB and use a clean destination.')
    transaction = value.get('transaction', '')
    if (not transaction.startswith('.soundbox-cdj/transactions/')
            or len(PurePosixPath(transaction).parts) != 3
            or len(PurePosixPath(transaction).name) != 32):
        raise ValueError('Invalid CDJ recovery path')
    session._bindings.clear()
    session._claims = None
    published = {}
    restored = {}
    session._claims = receipt.with_suffix('.claims')
    with session._claims.open('rb') as entries:
        for entry in entries:
            name, binding, restoring = json.loads(entry)
            if restoring:
                restored[name] = binding
            else:
                published[name] = binding
    session._bindings[session.target/JOURNAL] = published.get(JOURNAL)
    session._check_name(session.target/JOURNAL, _destination_stat(session.target/JOURNAL))
    # A later native export supersedes this interrupted generation. Inspect
    # only the small current catalogs; never roll them back over the new export
    # or audit its songs. Leave all media and saved metadata untouched.
    newer = False
    observed_catalogs = {}
    for change in value['changes']:
        relative = change['path']
        if relative in DATABASE_FILES:
            with measure_io('cdj_recovery_catalog'):
                current = session.read_optional(relative)
                observed = digest(current) if current is not None else None
                observed_catalogs[relative] = observed
                record_metric('cdj_recovery_catalog_bytes', len(current or b''))
            if observed is not None and observed not in (change['old'], change['new']):
                newer = True
    if newer or (retain_new and value['state'] == 'executing'):
        path = session.target / REUSABLE
        current_proof = _entity(_destination_stat(path))
        approved = published.get(REUSABLE, value.get('reusable_entity'))
        if current_proof != approved:
            if (not approved or not current_proof or approved[:2] != current_proof[:2]
                    or _proof_binding(session, recovery_root) != current_proof):
                raise _Interference('CDJ retry receipt changed; preserve all evidence')
        session._bindings[path] = current_proof
    if newer:
        from .cdj_usb import read_library
        native = read_library(session.target, session.mount_identity[0], allow_pending=True, check_pair=True)
        if native is None:raise ValueError('Finish the native export before updating this USB')
        if dry_run:return dict(state='superseded',files=0,journal_sha256=__import__('hashlib').sha256(raw).hexdigest(),mount_identity=session.mount_identity)
        current=session.read_optional(MANIFEST,limit=8*1024*1024)
        proof=dict(schema=1,volume_uuid=session.volume_uuid,generation=value['new_manifest']['generation'],
            old_manifest=current.decode() if current else None,files={},observations={},
            selection=value['new_manifest']['selection'],db_id=value['new_manifest']['db_id'],
            standalone=value['new_manifest'].get('standalone',[]))
        from .state_io import atomic_bytes
        atomic_bytes(receipt.with_suffix('.reusable.json'),_json(proof))
        session.atomic_write(session.target/REUSABLE,_json(proof))
        session._finish_journal()
        return
    manifest = session.target/MANIFEST
    observed_manifest = _destination_stat(manifest)
    # A first export can stop after rollback removed its manifest but before
    # journal cleanup. Bind absence so a later arrival still blocks unlink.
    if value['state'] == 'executing' and value['old_manifest'] is None and observed_manifest is None:
        session._bindings[manifest] = None
    else:
        session._bindings[manifest] = published.get(MANIFEST, value['manifest_entity'])
    session._check_name(manifest, observed_manifest)
    # Validate the whole recovery set before changing any member.
    actions = []
    for change in value['changes']:
        with destination_io(session.target, 'recovery'):
            path = session.guard(session.target/_relative(change['path']))
            backup = session.guard(session.target/transaction/change['path'])
        # A prior copy and equal stat fields cannot prove current USB bytes.
        # Old completed maps/ledgers are ignored; the locally bound intent and
        # exact fresh live/backup hashes alone authorize recovery actions.
        # A read-only preview already captured these exact catalog bytes.
        # A real recovery always checks again before admitting mutation.
        if dry_run and change['path'] in observed_catalogs:
            live = observed_catalogs[change['path']]
        else:
            live = _recovery_digest(path)
        saved = _recovery_digest(backup)
        if saved not in (None, change['old']) or live not in (None, change['old'], change['new']):
            raise ValueError('Ambiguous CDJ recovery bytes; preserve all evidence')
        original = value['originals'].get(change['path'])
        session._bindings[backup] = original if saved is not None else None
        predecessor = restored.get(change['path'], original)
        session._bindings[path] = predecessor if live == change['old'] else published.get(change['path'])
        if live is None:
            session._bindings[path] = None
        session._check_name(backup, _destination_stat(backup))
        session._check_name(path, _destination_stat(path))
        if change['old'] and saved is None and live != change['old'] and value['state'] != 'committed':
            raise ValueError('Original CDJ recovery bytes are missing')
        if value['state'] == 'committed' and live != change['new']:
            raise ValueError('Committed CDJ files do not match their journal')
        actions.append((change, path, backup, saved, live))
    if dry_run:
        return dict(state=value['state'], files=len(actions), journal_sha256=__import__('hashlib').sha256(raw).hexdigest(),
                    mount_identity=session.mount_identity)
    if value['state'] == 'committed':
        current = session.read_optional(MANIFEST, limit=8*1024*1024)
        if current != _json(value['new_manifest']):
            raise ValueError('Committed CDJ manifest does not match its journal')
        _retire_removed(session,value)
    else:
        reusable={};observations={}
        for change, path, backup, saved, live in reversed(actions):
            if saved and live == saved and change['path'] in restored:
                session._check_name(path, _destination_stat(path))
                session.unlink(backup)
            elif saved:
                session.rename(backup, path)
            elif change['old'] is None and live == change['new']:
                if retain_new and change['path'] not in DATABASE_FILES and change['path'] not in {'PIONEER/'+name for name in PROFILE_FILES}:
                    reusable[change['path']]=live
                    with destination_io(path, 'recovery'):
                        observations[change['path']] = list(_identity(path.lstat()))
                else:session.unlink(path)
        old = value['old_manifest']
        if old is None:
            session.unlink(session.target/MANIFEST, missing_ok=True)
        else:
            session.atomic_write(session.target/MANIFEST, old.encode())
        if retain_new:
            # The predecessor must be restored before matching the prior receipt.
            for name, checksum, identity in _retained_assets(session, recovery_root, value):
                reusable[name] = checksum
                observations[name] = identity
            proof=dict(schema=1,volume_uuid=session.volume_uuid,generation=value['new_manifest']['generation'],
                old_manifest=old,files=reusable,observations=observations,
                selection=value['new_manifest']['selection'],db_id=value['new_manifest']['db_id'],
                standalone=value['new_manifest'].get('standalone',[]))
            # A USB file cannot grant ownership. The matching local record is
            # written only after the complete journal has been reconciled.
            local=receipt.with_suffix('.reusable.json')
            from .state_io import atomic_bytes
            atomic_bytes(local,_json(proof))
            session.atomic_write(session.target/REUSABLE,_json(proof))
    session._finish_journal()


def reusable_proof(session,recovery_root):
    raw=session.read_optional('.soundbox-cdj/reusable.json',limit=8*1024*1024)
    if raw is None or recovery_root is None:return {}
    try:
        proof=json.loads(raw)
        if not isinstance(proof, dict) or proof.get('schema')!=1 or proof.get('volume_uuid')!=session.volume_uuid:
            return {}
        receipt=_receipt_path(recovery_root,session.volume_uuid,proof['generation'])
        if json.loads(receipt.with_suffix('.reusable.json').read_bytes())!=proof:return {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    # Local proof is optional. Failure to read the live predecessor is terminal.
    old = session.read_optional(MANIFEST, limit=8*1024*1024)
    try:
        if proof['old_manifest'] != (old.decode() if old else None):
            if not old:
                return {}
            from .cdj_partial_export import resumed_assets
            files = resumed_assets(session, recovery_root, proof, old)
            return {'files': files} if files else {}
        return dict(proof)
    except (OSError,ValueError,KeyError,TypeError):return {}

"""Bounded File Provider read-ahead for explicitly requested iPod exports.

Workers run normal guarded media preparation. The foreground planner checks
the resulting receipts against the canonical path and display metadata.
Optional open handles provide no proof and never authorize device writes.
"""
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
import logging
import os
from pathlib import Path
import resource
import stat
import time
from threading import BoundedSemaphore, Condition, Event, Lock

from .operation_control import OperationCancelled, checkpoint, measure_io, operation_scope, record_metric
from .source_read_retry import is_cloud_storage_source

_WIDTH = 8
_BATCH = 16
_FETCHES = BoundedSemaphore(_WIDTH)
_BUDGET = Lock()
_STAGING = Condition()
_reserved = 0
_held_count = 0
_held_bytes = 0
_MAX_BYTES = 12 * 1024**3
_LOG = logging.getLogger("soundbox")


def _placeholder(path: Path) -> bool:
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and bool(getattr(info, 'st_flags', 0) & 0x40000000)
    except OSError:
        return False


@dataclass(frozen=True)
class CloudTail:
    """Remaining source groups from the same frozen request, in selection order."""
    groups: tuple[tuple[Path, tuple[str, ...]], ...]

    @property
    def identities(self):
        return tuple(key for _, group in self.groups for key in group)

    def require_media(self, plan, skipped=()):
        import json
        required = [key for key in self.identities if key not in skipped]
        if not required:
            return
        if plan is None:
            raise ValueError('Cloud playlist did not advance. Sync the saved request again.')
        sources = {row['source'] for row in json.loads(plan.manifest_payload)['files'].values()
                   if row.get('kind') in {'shared-stock-media', 'rockbox-media'}}
        for key in required:
            if plan.partial_track_sources.get(key) not in sources:
                raise ValueError('A requested cloud file became unavailable. Sync the saved request again.')

    def next_batch(self, playlists, reads, *, selected=None):
        if selected is None:
            selected = reads.available([path for path, _ in self.groups], limit=_BATCH)
        current = CloudTail(tuple(group for group in self.groups if group[0] in selected))
        tail = CloudTail(tuple(group for group in self.groups if group[0] not in selected))
        if not tail.groups:
            return playlists, current, None
        waiting = set(tail.identities)
        batch = [replace(row, keys=[key for key in row.effective_keys if key not in waiting],
                         added_keys=[]) for row in playlists]
        return batch, current, tail


def first_batch(library, playlists, existing, reads, cache, display_for):
    """Only newly added playlists can grow across successful generations."""
    from .manifest import playlist_key
    from .dual_ipod import ROCKBOX_SUPPORTED_SUFFIXES, _filtered_playlists
    existing = existing or {}
    if any(playlist_key(row) in existing.get('playlists', {}) for row in playlists):
        return playlists
    retained = {row.get('source') for row in existing.get('files', {}).values()
                if row.get('kind') in {'shared-stock-media', 'rockbox-media'}}
    groups: dict[Path, dict[str, None]] = {}
    for row in playlists:
        for track in library.resolve(row):
            checkpoint()
            path = track.path
            if (is_cloud_storage_source(path) and path.suffix.lower() in ROCKBOX_SUPPORTED_SUFFIXES
                    and str(path) not in retained and _placeholder(path)):
                groups.setdefault(path, {})[track.track_id] = None
    if len(groups) < 2:
        return playlists
    display = {path: display_for(library.tracks_by_id[next(iter(keys))], path)
               for path, keys in groups.items()}
    reads.enqueue(groups, cache, display)
    queue = CloudTail(tuple((path, tuple(keys)) for path, keys in groups.items()))
    # Keep one usable entry per row, including folders with several
    # cloud-only playlists. Resident rows do not wait for remote media.
    effective, _, _ = _filtered_playlists(library, playlists)
    selected: set[Path] = set()
    for row in effective:
        if not row.keys:
            return playlists
        paths = list(dict.fromkeys(library.tracks_by_id[key].path for key in row.keys))
        if all(path in groups and path not in selected for path in paths):
            selected.update(reads.available(paths, limit=max(1, 4 - len(selected))))
    first, current, tail = queue.next_batch(playlists, reads, selected=selected)
    if tail is None:
        return playlists
    reads.tail = tail
    reads.initial = current
    return first


@contextmanager
def _staging_space(path, root):
    """Share the ordinary acquisition space check across concurrent files."""
    global _reserved
    size = path.stat().st_size * 2
    root.mkdir(parents=True, exist_ok=True)
    with _STAGING:
        while True:
            checkpoint()
            space = os.statvfs(root)
            if not _reserved or size + _reserved <= space.f_bavail * space.f_frsize:
                _reserved += size
                break
            _STAGING.wait(0.1)
    try:
        yield
    finally:
        with _STAGING:
            _reserved -= size
            _STAGING.notify_all()


@contextmanager
def _fetch_slot():
    while not _FETCHES.acquire(timeout=0.1):
        checkpoint()
    try:
        yield
    finally:
        _FETCHES.release()


def _warm(path, stopped, cache, display):
    """Use the same verified acquisition as foreground planning, including retries."""
    with operation_scope(stopped), _fetch_slot():
        checkpoint()
        if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f'Cloud source changed before acquisition: {path}')
        with _staging_space(path, cache.root):
            checkpoint()
            title, artist = display
            return cache.plan(path, title=title, artist=artist, require_capture=True)


class CloudExportReads:
    """One read queue per session. Workers have no GUI or device authority."""

    def __init__(self, *, skip_unreadable=False):
        self.skip_unreadable = skip_unreadable
        self.tail: CloudTail | None = None
        self.initial: CloudTail | None = None
        self._stopped = Event()
        self._pool: ThreadPoolExecutor | None = None
        self._jobs: dict[Path, Future] = {}
        self._outstanding = 0
        self._outstanding_lock = Lock()
        self._held: dict[Path, tuple[int, int]] = {}

    def _keep(self, path, planned):
        # Retention is optional. Only a successful audio plan makes a file ready.
        global _held_bytes, _held_count
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as error:
            _LOG.debug('Cloud handle unavailable for %s: %s', path.name, error)
            return
        size = planned.source_size
        try:
            opened = os.fstat(fd)
            if (not stat.S_ISREG(opened.st_mode) or opened.st_size != size
                    or opened.st_mtime_ns != planned.source_mtime_ns
                    or opened.st_ctime_ns != planned.source_ctime_ns):
                os.close(fd)
                return
            space = os.fstatvfs(fd)
            available = space.f_bavail * space.f_frsize
            limit = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
            with _BUDGET:
                if (path not in self._held and _held_count < min(128, limit // 4)
                        and _held_bytes + size <= _MAX_BYTES and available >= max(4 * 1024**3, size * 3)):
                    self._held[path] = fd, size
                    _held_bytes += size
                    _held_count += 1
                    return
        except OSError as error:
            _LOG.debug('Cloud retention unavailable for %s: %s', path.name, error)
        os.close(fd)

    def _fetch(self, path, cache, display):
        from .rockbox_media import UnreadableAudio
        started = time.monotonic()
        try:
            planned = _warm(path, self._stopped, cache, display)
        except OperationCancelled:
            raise
        except (UnreadableAudio, FileNotFoundError) as error:
            if not self.skip_unreadable or (isinstance(error, FileNotFoundError)
                                            and error.filename != str(path)):
                raise
            _LOG.warning('Skipping unavailable cloud song %s', path.name)
            return False
        except Exception:
            _LOG.warning('iPod cloud preparation failed: %s', path.name, exc_info=True)
            raise
        if not self._stopped.is_set():
            self._keep(path, planned)
        _LOG.info('iPod cloud prepared: %s bytes=%d seconds=%.3f',
                  path.name, planned.source_size, time.monotonic() - started)
        return planned

    def unavailable(self, path):
        job = self._jobs.get(path)
        return job is not None and job.done() and job.result() is False

    def _completed(self, _job):
        with self._outstanding_lock:
            self._outstanding -= 1

    def enqueue(self, paths, cache, display):
        before = len(self._jobs)
        for path in paths:
            checkpoint()
            if self._stopped.is_set():
                raise OperationCancelled('Cloud export stopped')
            if path in self._jobs or not is_cloud_storage_source(path) or not _placeholder(path):
                continue
            if self._pool is None:
                self._pool = ThreadPoolExecutor(max_workers=_WIDTH, thread_name_prefix='ipod-cloud')
            job = self._pool.submit(self._fetch, path, cache, display[path])
            self._jobs[path] = job
            with self._outstanding_lock:
                self._outstanding += 1
                record_metric('provider_peak_outstanding', self._outstanding, peak=True)
            # An already finished future runs the callback synchronously.
            job.add_done_callback(self._completed)
        if len(self._jobs) > before:
            record_metric('provider_queued', len(self._jobs) - before)
            record_metric('provider_worker_limit', _WIDTH, peak=True)
            _LOG.info('iPod cloud queue: %d new sources, up to %d concurrent reads',
                      len(self._jobs) - before, _WIDTH)

    def settled(self, path):
        job = self._jobs.get(path)
        return job is None or job.done()

    def ready(self, path):
        job = self._jobs.get(path)
        return job is None or (job.done() and not job.cancelled() and job.exception() is None)

    def available(self, paths, *, limit):
        outstanding = {self._jobs[path] for path in paths if path in self._jobs}
        while True:
            checkpoint()
            if self._stopped.is_set():
                raise OperationCancelled('Cloud export stopped')
            ready = [p for p in paths if self.ready(p)]
            if ready:
                # Coalesce nearby completions without waiting on a slow sibling.
                if len(ready) < min(limit, len(paths)):
                    with measure_io('provider_coalesce'):
                        wait(outstanding, timeout=0.1)
                return set([p for p in paths if self.ready(p)][:limit])
            pending = {job for job in outstanding if not job.done()}
            if not pending:
                # Surface acquisition failures on the planning thread. The
                # presentation thread only observes completion.
                for job in outstanding:
                    job.result()
                continue
            with measure_io('provider_wait'):
                wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)

    @property
    def active(self):
        return self._pool is not None

    def stop(self):
        self._stopped.set()

    def close_if_idle(self):
        """Fallback when a cleanup thread cannot start. Never wait on live reads."""
        if not all(job.done() for job in self._jobs.values()):
            return False
        self.close()
        return True

    def close(self):
        global _held_bytes, _held_count
        self.stop()
        if self._pool is not None:
            self._pool.shutdown(wait=True, cancel_futures=True)
            self._pool = None
            _LOG.info('iPod cloud read-ahead: %d requested, %d held for transfer',
                      len(self._jobs), len(self._held))
            self._jobs.clear()
        while self._held:
            _, (fd, size) = self._held.popitem()
            with _BUDGET:
                _held_count -= 1
                _held_bytes -= size
            os.close(fd)

    @contextmanager
    def preparing(self, candidates, cache, display):
        self.enqueue(candidates, cache, display)

        def ordered(sources):
            pending: dict[Future, Path] = {}
            for path in sources:
                job = self._jobs.get(path)
                if job is None:
                    yield path
                else:
                    pending[job] = path
            while pending:
                checkpoint()
                with measure_io('provider_wait'):
                    done, _ = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
                for job in done:
                    job.result()
                    yield pending.pop(job)

        yield ordered


def prepare_cloud_reads(owner: CloudExportReads | None, sources, cache, display):
    if owner is None:
        return nullcontext(iter)
    return owner.preparing(sources, cache, display)

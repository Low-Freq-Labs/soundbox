"""Worker-owned startup I/O with one explicit handoff to the desktop window."""
from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path

from soundbox.artwork import ArtCache
from soundbox.cache_process import CacheProcess
from soundbox.native_reader_process import NativeReaderProcess
from soundbox.state_repository import StateRepository

LOG = logging.getLogger('soundbox')


@dataclass
class PreparedStartup:
    root: Path
    existing: bool
    repository: StateRepository
    state: dict
    prep_queue: object
    artwork: ArtCache
    snapshot: object
    cache_process: CacheProcess
    native_reader: NativeReaderProcess
    claimed: bool = False

    def check(self, root: Path) -> None:
        if self.claimed or self.root != root or self.repository.path != root / 'library.json':
            raise ValueError('Startup preparation belongs to another window or state area')

    def claim(self, root: Path) -> None:
        self.check(root)
        self.claimed = True

    def close(self) -> None:
        """Worker-only cleanup before ownership transfers to a MainWindow."""
        if self.claimed:
            return
        close_helpers((self.cache_process, self.native_reader))


def close_helpers(services):
    """A timed out helper still owns its process until the real join."""
    for service in services:
        while True:
            try:
                service.close()
                break
            except (OSError, RuntimeError) as error:
                process = service.process if hasattr(service, 'process') else service.worker.process
                if process is None or process.poll() is not None:
                    LOG.warning('Library helper shutdown reported: %s', error)
                    break
                LOG.warning('Waiting for owned library helper: %s', error)


def prepare(root: Path) -> PreparedStartup:
    from soundbox import libcache
    from soundbox.onboarding import has_existing_state
    from .state_commit import load_owned_prep_state

    root.mkdir(parents=True, exist_ok=True)
    existing = has_existing_state(root)
    repository = StateRepository(root / 'library.json')
    state, prep_queue = load_owned_prep_state(repository)
    artwork = ArtCache(root / 'art')
    checked, fixed = artwork.normalize_all()
    if checked:
        LOG.info('art cache sweep: %d checked, %d re-encoded to baseline JPEG', checked, fixed)
    cache_process = CacheProcess(root)
    native_reader = NativeReaderProcess(root)
    result = PreparedStartup(root, existing, repository, state, prep_queue, artwork,
                             libcache.load(root / 'libcache.json'), cache_process, native_reader)
    try:
        for label, service in (('Snapshot cache', cache_process), ('Native library reader', native_reader)):
            try:
                service.start()
            except (OSError, RuntimeError, ValueError) as error:
                LOG.warning('%s helper unavailable: %s', label, error)
        return result
    except BaseException:
        result.close()
        raise

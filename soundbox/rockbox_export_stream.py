"""Prepared additions and retained generations for one standalone Rockbox session.

Intake owns immutable source intentions and leases, not device write authority.
The writer seals one generation at a file boundary. Later accepted additions use
its actual manifest and retained DTOs without rereading earlier source media.
"""
from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass, replace
import logging
from threading import Condition, Lock

from .operation_control import OperationCancelled, checkpoint


@dataclass(frozen=True)
class RockboxDelta:
    library: object
    selected: tuple
    files: dict
    entries: dict
    prepared: dict
    playlist_entries: dict
    validate_inputs: object = None
    validate_artwork: object = None
    ticket: object = None
    new_paths: tuple = ()


@dataclass(frozen=True)
class RockboxResume:
    selected: tuple
    files: dict
    entries: dict
    playlist_entries: dict
    artwork_validators: dict
    input_validators: tuple
    manifest: dict
    manifest_payload: bytes
    usable_paths: frozenset


def _selected(rows):
    return tuple(replace(row, keys=list(row.effective_keys), added_keys=[],
        folder_path=list(row.folder_path), export_folder_path=(
            list(row.export_folder_path) if row.export_folder_path is not None else None)) for row in rows)


def _intentions(library, selected):
    from . import manifest
    return {manifest.playlist_key(row): manifest.entry_for(row,
        getattr(library, 'hidden_ids', frozenset()),
        getattr(library, 'removed_by_playlist', None),
        export_profile=manifest.ROCKBOX_EXPORT_PROFILE) for row in selected}


class RockboxExportStream:
    def __init__(self, on_planned=None):
        self._condition = Condition()
        self._planning = Lock()
        self._ready = False
        self._closed = False
        self._sealed = False
        self._pending = set()
        self._deltas: deque[RockboxDelta] = deque()
        self._known = {}
        self._reservations = {}
        self._prepared = {}
        self._playlist_names = {}
        self._target = None
        self._mount_identity = None
        self._resume = None
        self._published_tickets = set()
        self.on_planned = on_planned
        self.errors = []

    def accept(self):
        with self._condition:
            if self._closed:
                raise RuntimeError('This Rockbox export has finished accepting additions')
            ticket = object()
            self._pending.add(ticket)
            self._condition.notify_all()
            return ticket

    @property
    def has_work(self):
        with self._condition:
            return bool(self._pending or self._deltas)

    @property
    def published_tickets(self):
        with self._condition:
            return frozenset(self._published_tickets)

    def finish_if_idle(self):
        """The GUI joins the writer, then atomically closes an idle session."""
        with self._condition:
            if self._pending or self._deltas:
                return False
            self._closed = True
            self._condition.notify_all()
            return True

    def initialize(self, library, selected, files, previous_manifest, *, target=None, session=None):
        with self._condition:
            if self._ready:
                return
            self._target = target
            self._mount_identity = session.mount_identity if session is not None else None
            self._reservations = deepcopy(previous_manifest.get('files', {}))
            self._remember(library, selected, files)
        self._notify(library, selected, files)
        with self._condition:
            self._ready = True
            self._condition.notify_all()

    def _remember(self, library, selected, files):
        from .manifest import playlist_key
        by_source = {str(pf.canonical_source): pf for pf in files.values()}
        for path, pf in files.items():
            self._reservations[path] = dict(kind='track', source=str(pf.canonical_source))
        for playlist in selected:
            self._playlist_names[playlist_key(playlist)] = playlist.name
            for track in library.resolve(playlist):
                pf = by_source.get(str(track.path))
                if pf is not None:
                    self._known[str(track.track_id)] = replace(pf, source=pf.canonical_source,
                                                              original_source=pf.canonical_source)

    def _notify(self, library, selected, files, ticket=None):
        if self.on_planned is None:
            return
        logical: dict[str, set[str]] = {}
        for row in selected:
            for track in library.resolve(row):
                logical.setdefault(str(track.path), set()).add(str(track.track_id))
        facts = tuple((path, str(pf.canonical_source), pf.size,
                       tuple(sorted(logical.get(str(pf.canonical_source), ()))))
                      for path, pf in files.items())
        try:
            self.on_planned(dict(kind='delta' if ticket is not None else 'initial',
                                 ticket=ticket, assets=facts))
        except Exception:
            logging.getLogger('soundbox').exception('Rockbox planning presentation failed')

    def _require_target(self, target, library, files=(), *, full_boundary=True):
        from .sync import DeviceSession
        from .export_snapshot import source_paths
        if self._target is not None and target.resolve(strict=True) != self._target:
            raise RuntimeError('The Rockbox addition belongs to another target')
        sources = [*(source_paths(library) if full_boundary else ()),
                   *(item.canonical_source for item in files)]
        current = DeviceSession(target, sources, create=False)
        if self._mount_identity is not None and current.mount_identity != self._mount_identity:
            raise RuntimeError('The Rockbox target changed before addition admission')
        return current

    def prepare(self, ticket, library, selected, target, *, titles=None, artists=None,
                display_rows=None, media_cache=None, validate_inputs=None,
                validate_artwork=None, should_cancel=lambda: False):
        from . import sync
        from .manifest import playlist_key
        from .playlist_names import unique_playlist_names
        target = target.expanduser().resolve(strict=True)
        prepared = {}
        try:
            # One session can prepare in parallel with its copy worker. Its own
            # planners reserve paths sequentially; unrelated targets never wait.
            with self._planning:
                with self._condition:
                    while not self._ready:
                        if self._closed or ticket not in self._pending or should_cancel():
                            raise OperationCancelled('Rockbox addition stopped before planning')
                        self._condition.wait(.05)
                    if self._closed or ticket not in self._pending or should_cancel():
                        raise OperationCancelled('Rockbox addition stopped before planning')
                    known = dict(self._known)
                    reservations = deepcopy(self._reservations)
                    names = dict(self._playlist_names)
                checkpoint()
                if validate_inputs is not None:
                    validate_inputs()
                selected = _selected(selected)
                if any(playlist_key(row) in names for row in selected):
                    raise ValueError('An already admitted Rockbox playlist changed during this export')
                unique_playlist_names([*names.values(), *(row.name for row in selected)])
                self._require_target(target, library)
                # New logical aliases may reuse an admitted physical source.
                by_source = {str(pf.canonical_source): pf for pf in known.values()}
                for row in selected:
                    for track in library.resolve(row):
                        if track.track_id not in known and str(track.path) in by_source:
                            known[str(track.track_id)] = by_source[str(track.path)]
                files, entries = sync.plan(library, list(selected), target,
                    title_overrides=titles, artist_overrides=artists, display_rows=display_rows,
                    existing_files=reservations, _known_tracks=known)
                old_paths = {pf.device_path for pf in known.values()}
                fresh = {path: pf for path, pf in files.items() if path not in old_paths}
                if media_cache is not None:
                    for path, pf in fresh.items():
                        if should_cancel():
                            raise OperationCancelled('Rockbox addition stopped during preparation')
                        checkpoint()
                        prepared[path] = media_cache.prepare(pf.canonical_source, title=pf.title, artist=pf.artist)
                if validate_inputs is not None:
                    validate_inputs()
                self._require_target(target, library, fresh.values(), full_boundary=False)
                delta = RockboxDelta(library, selected, files, entries, prepared,
                                     _intentions(library, selected), validate_inputs, validate_artwork, ticket,
                                     tuple(fresh))
                with self._condition:
                    if self._closed or ticket not in self._pending or should_cancel():
                        raise OperationCancelled('Rockbox addition stopped before admission')
                    self._remember(library, selected, files)
                    self._prepared.update({path: (media_cache, value) for path, value in prepared.items()})
                    self._pending.remove(ticket)
                    self._deltas.append(delta)
                    self._condition.notify_all()
                prepared = {}  # Custody transferred to the stream.
            self._notify(library, selected, files, ticket)
            return delta
        except Exception as exc:
            if media_cache is not None:
                for value in prepared.values():
                    media_cache.discard(value)
            self.reject(ticket, exc)
            raise

    def reject(self, ticket, error):
        with self._condition:
            if ticket in self._pending:
                self._pending.remove(ticket)
                self.errors.append(str(error))
            self._condition.notify_all()

    def take(self, *, wait=False, should_cancel=lambda: False):
        with self._condition:
            while wait and not self._deltas and self._pending and not self._closed and not should_cancel():
                checkpoint()
                self._condition.wait(.05)
            result = tuple(self._deltas)
            self._deltas.clear()
            if wait and not result and not self._pending:
                self._sealed = True
            return result

    def prepared(self, path):
        with self._condition:
            pair = self._prepared.pop(path, None)
            return pair[1] if pair is not None else None

    def resume_snapshot(self):
        with self._condition:
            snapshot = self._resume
            self._sealed = False
            return snapshot

    def published(self, snapshot, tickets=()):
        with self._condition:
            self._resume = snapshot
            self._published_tickets.update(tickets)

    def close(self):
        with self._condition:
            self._closed = True
            self._pending.clear()
            values = tuple(self._prepared.values())
            self._prepared.clear()
            self._condition.notify_all()
        for cache, value in values:
            if cache is not None:
                cache.discard(value)

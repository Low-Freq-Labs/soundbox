"""Exact detached fingerprints for disposable browser organization.

Only facts affecting membership, authored occurrence identities and ordering
participate. Display scalars travel through their own row generation/deltas.
This comparison grants no filesystem, native-write or canonical authority.
"""
from __future__ import annotations

import hashlib
import math
import time
from typing import Any

from .library import Library
from .mutation_domain import ObservedDict, ObservedList


class BrowserStructureChanged(ValueError):
    """A mutable organization changed while a worker was capturing it."""


class _Signature:
    def __init__(self) -> None:
        self.digest = hashlib.sha256()
        self.calls = 0
        self.ancestors: set[int] = set()

    def scalar(self, marker: bytes, raw: bytes) -> None:
        self.digest.update(marker)
        self.digest.update(str(len(raw)).encode('ascii') + b':')
        for offset in range(0, len(raw), 65_536):
            self.digest.update(raw[offset:offset + 65_536])

    def value(self, value: Any) -> None:
        self.calls += 1
        if self.calls % 1024 == 0:
            # Keep Python-side capture from monopolizing input while the
            # worker handles a large catalog. No GUI dispatch occurs here.
            # A zero-length sleep can immediately reacquire the GIL ahead of
            # an awakened Qt timer on macOS. A short positive yield gives the
            # input thread an actual scheduling opportunity.
            time.sleep(0.0001)
        kind = type(value)
        if value is None:
            self.digest.update(b'n')
        elif kind is bool:
            self.digest.update(b't' if value else b'f')
        elif kind is int:
            self.scalar(b'i', str(value).encode('ascii'))
        elif kind is float:
            if not math.isfinite(value):
                raise BrowserStructureChanged('Nonfinite browser organization cannot establish reuse')
            self.scalar(b'd', value.hex().encode('ascii'))
        elif kind is str:
            self.scalar(b's', value.encode('utf-8', errors='surrogatepass'))
        elif kind is bytes:
            self.scalar(b'b', value)
        elif isinstance(value, (dict, list, tuple, set, frozenset)):
            identity = id(value)
            if identity in self.ancestors:
                raise BrowserStructureChanged('Cyclic browser organization cannot establish reuse')
            observed = value if isinstance(value, (ObservedDict, ObservedList)) else None
            revision = observed.revision if observed is not None else None
            if revision is not None and revision % 2:
                raise BrowserStructureChanged('Browser organization mutation is in progress')
            size = len(value)
            self.ancestors.add(identity)
            try:
                if isinstance(value, dict):
                    self.scalar(b'm', str(size).encode('ascii'))
                    for key, item in value.items():
                        self.value(key)
                        self.value(item)
                else:
                    marker = b'l' if isinstance(value, list) else b'p' if isinstance(value, tuple) else b'e'
                    self.scalar(marker, str(size).encode('ascii'))
                    values = sorted(value) if isinstance(value, (set, frozenset)) else value
                    for item in values:
                        self.value(item)
            finally:
                self.ancestors.remove(identity)
            if len(value) != size or observed is not None and observed.revision != revision:
                raise BrowserStructureChanged('Browser organization changed during capture')
        else:
            raise BrowserStructureChanged('Unsupported browser organization cell type')


def structure_signature(library: Library, custom: Any, *, collection_ids: Any = None,
                        sort_keys: Any = None, recency: Any = None,
                        occurrence_aliases: Any = None) -> str:
    """Capture organization on a worker, retaining exact typed raw native cells.

    Callers compare before/after signatures around private preparation, and
    separately fence source/repository/row generations at GUI publication.
    Track names and ordinary display fields intentionally do not invalidate
    membership reuse; supplied Collection order/sort facts cover their ordering.
    """
    signature = _Signature()
    try:
        signature.value(('browser-structure-v1', str(library.source), library.source_kind,
                         library.source_library_id, library.hide_untracked, library.hide_nokey,
                         library.hide_short, library.hide_short_secs, library.hidden_ids,
                         library.removed_by_playlist, custom, collection_ids, sort_keys, recency,
                         occurrence_aliases, library.source_binding_issues))
        signature.value(len(library.tracks_by_id))
        for key, track in library.tracks_by_id.items():
            signature.value((key, track.track_id, track.native_id, track.source_uuid, track.imported,
                             track.source_tag_ids, track.source_tag_times,
                             track.is_untracked(nokey=library.hide_nokey, short=library.hide_short,
                                 short_secs=library.hide_short_secs) if library.hide_untracked else None))
        signature.value(len(library.playlists))
        for playlist in library.playlists:
            signature.value((playlist.pid, playlist.name, playlist.folder_path,
                             playlist.keys, playlist.added_keys))
        signature.value(library.source_playlist_catalog)
        signature.value([(tag.tag_id, tag.name, tag.category, tag.source_uuid,
                          tag.category_id, tag.category_uuid) for tag in library.source_tags])
    except (RuntimeError, KeyError, TypeError) as error:
        raise BrowserStructureChanged('Browser organization changed during capture') from error
    return signature.digest.hexdigest()

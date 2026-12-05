"""Capture-bound raw and effective native stock artwork references.

This metadata-only module does not infer media ownership or read image pixels.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import struct
from collections.abc import Mapping
from typing import Any


class NativeArtworkLinkError(ValueError):
    """The captured artwork graph cannot establish an exact reference."""


@dataclass(frozen=True)
class NativeArtworkReference:
    dbid: int
    header_size: int
    raw_link: int
    count: int
    size: int
    image_id: int = 0
    song_id: int = 0
    kind: str = ''


@dataclass(frozen=True)
class NativeArtworkReferences:
    database_sha256: str
    artwork_database_sha256: str
    tracks: tuple[NativeArtworkReference, ...]


def track_header_offsets(data: bytes) -> dict[int, tuple[int, int]]:
    """Walk native chunks, never search opaque strings for MHIT magic."""
    if len(data) < 24 or data[:4] != b'mhbd':
        raise NativeArtworkLinkError('Invalid catalog root while preserving audio formats')
    cursor = struct.unpack_from('<I', data, 4)[0]
    count = struct.unpack_from('<I', data, 0x14)[0]
    result = {}
    for _ in range(count):
        if cursor + 16 > len(data) or data[cursor:cursor + 4] != b'mhsd':
            raise NativeArtworkLinkError('Invalid catalog dataset while preserving audio formats')
        header, size, kind = struct.unpack_from('<III', data, cursor + 4)
        end = cursor + size
        if header < 16 or size < header or end > len(data):
            raise NativeArtworkLinkError('Invalid catalog dataset size')
        if kind == 1:
            start = cursor + header
            if start + 12 > end or data[start:start + 4] != b'mhlt':
                raise NativeArtworkLinkError('Catalog track list is unavailable')
            list_header, tracks = struct.unpack_from('<II', data, start + 4)
            item = start + list_header
            if list_header < 12 or item > end:
                raise NativeArtworkLinkError('Catalog track list framing is invalid')
            for _track in range(tracks):
                if item + 0x78 > end or data[item:item + 4] != b'mhit':
                    raise NativeArtworkLinkError('Catalog track header is invalid')
                track_header, track_size = struct.unpack_from('<II', data, item + 4)
                if track_header < 0x78 or track_size < track_header or item + track_size > end:
                    raise NativeArtworkLinkError('Catalog track header size is unsupported')
                dbid = struct.unpack_from('<Q', data, item + 0x70)[0]
                if not dbid or dbid in result:
                    raise NativeArtworkLinkError('Catalog audio-format identity is ambiguous')
                result[dbid] = (item, track_header)
                item += track_size
            if item != end:
                raise NativeArtworkLinkError('Catalog track list has trailing bytes')
        cursor = end
    if cursor != len(data):
        raise NativeArtworkLinkError('Catalog dataset inventory is incomplete')
    return result



def observe_artwork_tracks(database: bytes) -> tuple[NativeArtworkReference, ...]:
    rows = []
    for dbid, (offset, header) in track_header_offsets(database).items():
        count = struct.unpack_from('<H', database, offset + 0x7c)[0] if header >= 0x7e else 0
        size = struct.unpack_from('<I', database, offset + 0x80)[0] if header >= 0x84 else 0
        link = struct.unpack_from('<I', database, offset + 0x160)[0] if header >= 0x184 else 0
        rows.append(NativeArtworkReference(dbid, header, link, count, size))
    return tuple(rows)


def prepare_native_artwork_references(database: bytes, artwork_database: bytes | None,
                                      slots: Mapping[int, Any]) -> NativeArtworkReferences:
    by_song: dict[int, list[Any]] = {}
    for slot in slots.values():
        by_song.setdefault(slot.song_id, []).append(slot)
    rows = []
    for raw in observe_artwork_tracks(database):
        slot = None
        kind = ''
        if raw.raw_link:
            slot = slots.get(raw.raw_link)
            if slot is None:
                raise NativeArtworkLinkError('Captured explicit artwork link is invalid')
            kind = 'explicit'
        elif raw.count:
            candidates = by_song.get(raw.dbid, [])
            if raw.header_size != 624 or raw.count != 1 or len(candidates) != 1:
                raise NativeArtworkLinkError('Captured song-ID artwork fallback is unsupported or ambiguous')
            slot = candidates[0]
            kind = 'song-id-fallback'
        rows.append(NativeArtworkReference(raw.dbid, raw.header_size, raw.raw_link,
            raw.count, raw.size, slot.image_id if slot else 0,
            slot.song_id if slot else 0, kind))
    return NativeArtworkReferences(hashlib.sha256(database).hexdigest(),
        hashlib.sha256(artwork_database).hexdigest() if artwork_database is not None else '', tuple(rows))

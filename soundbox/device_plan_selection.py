"""Pure device-plan selection over captured content and playlist snapshots.

Callers retain source-byte verification, filesystem observations, physical device
ownership and publication/recovery. A returned identity or playlist projection
is a planning choice; it grants no media adoption or mutation authority.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Set
from pathlib import Path
from typing import Any

from . import manifest as legacy_manifest
from .library import Playlist

ContentKey = tuple[int, str, str]


class StockContentIndex:
    """Keep every byte-proved native candidate and select within exact ownership."""

    def __init__(self) -> None:
        self.by_content: dict[ContentKey, list[int]] = {}
        self.identities: dict[ContentKey, set[int]] = {}

    def add(self, key: ContentKey, dbid: int) -> None:
        identities = self.identities.setdefault(key, set())
        if dbid not in identities:
            identities.add(dbid)
            self.by_content.setdefault(key, []).append(dbid)

    def choose(
        self, source: Path, key: ContentKey, *,
        preferred_dbids: Mapping[Path, int],
        claimed_dbids: Set[int],
        reserved_dbids: Mapping[int, Path],
        labels_by_dbid: Mapping[int, Mapping[str, Any]],
        desired_labels: Callable[[], tuple[str, str]],
    ) -> int | None:
        exact = preferred_dbids.get(source)
        if (exact is not None and exact in self.identities.get(key, ())
                and exact not in claimed_dbids
                and reserved_dbids.get(exact, source) == source):
            return exact
        candidates = [dbid for dbid in self.by_content.get(key, ())
                      if dbid not in claimed_dbids
                      and reserved_dbids.get(dbid, source) == source]
        if not candidates:
            return None
        # Labels choose only among already byte-proved candidates. Defer their
        # calculation exactly as the caller did on its owned-source fast path.
        title, artist = desired_labels()
        return next((dbid for dbid in candidates
                     if (labels_by_dbid[dbid].get('title'),
                         labels_by_dbid[dbid].get('artist')) == (title, artist)), candidates[0])


def compose_playlist_snapshots(
    selected: list[Playlist],
    existing: dict[str, Any] | None,
    *,
    reconcile: bool,
    respect_selected_order: bool,
    checkpoint: Callable[[], None],
    error_type: type[Exception],
) -> list[Playlist]:
    """Accumulate new drops while preserving earlier playlist snapshots.

    A normal drag changes only the playlists explicitly selected this time.
    Previously managed playlists are reconstructed from the committed manifest,
    so adding a crate cannot silently apply unrelated library drift.
    """
    incoming: dict[str, Playlist] = {}
    for playlist in selected:
        checkpoint()
        key = legacy_manifest.playlist_key(playlist)
        if key in incoming:
            raise error_type(f"Playlist was selected twice: {playlist.display_path}")
        incoming[key] = playlist
    if reconcile:
        if existing is None:
            raise error_type(
                "Composite Sync requires an existing ownership manifest")
        prior_keys = set((existing.get("playlists") or {}).keys())
        unknown = set(incoming) - prior_keys
        if unknown:
            raise error_type(
                "Composite Sync may reconcile only previously managed playlists")
        if respect_selected_order:
            return list(selected)
        order = existing.get("playlist_order")
        if not isinstance(order, list):
            order = list((existing.get("playlists") or {}).keys())
        return [incoming[str(key)] for key in order if str(key) in incoming]
    if existing is None:
        return list(selected)

    prior = existing.get("playlists") or {}
    order = existing.get("playlist_order")
    if not isinstance(order, list) or set(map(str, order)) != set(prior):
        order = list(prior)
    output: list[Playlist] = []
    seen: set[str] = set()
    for raw_key in order:
        key = str(raw_key)
        row = prior.get(key)
        if not isinstance(row, dict):
            raise error_type(f"Manifest playlist row is invalid: {key}")
        current_playlist: Playlist | None = incoming.get(key)
        if current_playlist is not None:
            from .export_selection import retain_projection
            current_playlist = retain_projection(current_playlist,row)
        if current_playlist is None:
            tracks = row.get("tracks")
            folder = row.get("folder_path")
            if not isinstance(tracks, list) or not isinstance(folder, list):
                raise error_type(f"Manifest playlist snapshot is invalid: {key}")
            current_playlist = Playlist(
                str(row.get("name") or ""),
                [str(part) for part in folder],
                [str(track_id) for track_id in tracks],
                pid=str(row.get("pid") or ""),
                export_key=key if key.startswith('cust:') and row.get('pid') else '',
                export_folder_path=row.get('export_folder_path'),
            )
        output.append(current_playlist)
        seen.add(key)
    output.extend(
        playlist for key, playlist in incoming.items() if key not in seen)
    return output



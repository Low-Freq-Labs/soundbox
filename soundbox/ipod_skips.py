"""Collect song-local problems while preserving fatal transaction errors."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path


@dataclass(frozen=True)
class SkippedSong:
    title: str
    source: Path
    reason: str


class SongSkips:
    """One export's planner writes the report. The desktop reads it after join."""

    def __init__(self):
        self.songs: dict[str, SkippedSong] = {}

    def add(self, track, reason, display=None):
        title = (display or {}).get(track.track_id, {}).get('title') or track.name
        self.songs.setdefault(track.track_id, SkippedSong(title, track.path, reason))

    def collect(self, library, missing, unsupported, display):
        for item in missing:
            self.add(library.tracks_by_id[item.track_id], 'File not found', display)
        for item in unsupported:
            self.add(library.tracks_by_id[item.track_id], 'Unsupported audio format', display)

    def filter(self, library, playlists, rejected, display):
        if not rejected:
            return playlists
        output = []
        for playlist in playlists:
            keys = []
            for key in playlist.effective_keys:
                track = library.tracks_by_id.get(key)
                if track is not None and track.path.resolve(strict=False) in rejected:
                    self.add(track, 'Couldn’t read audio', display)
                else:
                    keys.append(key)
            output.append(replace(playlist, keys=keys, added_keys=[]))
        return output

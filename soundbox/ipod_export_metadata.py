"""Frozen iPod musical metadata; never source-write or media ownership proof."""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
import os
from pathlib import Path
import stat

from .library import Library
from .stock_ipod_catalog import catalog_metadata


class ArtworkAliasProofs:
    """Compare shared-file aliases by captured image bytes, never cache filenames."""
    def __init__(self):
        self.observations: dict[Path, tuple[tuple[int, ...], str]] = {}

    @staticmethod
    def _epoch(info: os.stat_result) -> tuple[int, ...]:
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    def digest(self, path: str) -> str:
        image = Path(path)
        info = image.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 32 * 1024 * 1024:
            raise ValueError('Shared-song artwork is not a bounded regular image')
        epoch = self._epoch(info)
        previous = self.observations.get(image)
        if previous is not None:
            if previous[0] != epoch:
                raise ValueError('Shared-song artwork changed during planning')
            return previous[1]
        handle = os.open(image, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(handle, 'rb') as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or self._epoch(opened) != epoch:
                raise ValueError('Shared-song artwork changed before capture')
            payload = stream.read(32 * 1024 * 1024 + 1)
            after = os.fstat(stream.fileno())
        if (len(payload) > 32 * 1024 * 1024 or self._epoch(after) != epoch
                or self._epoch(image.stat()) != epoch or image.resolve(strict=True) != image):
            raise ValueError('Shared-song artwork changed during capture')
        digest = hashlib.sha256(payload).hexdigest()
        self.observations[image] = (epoch, digest)
        return digest

    def same(self, before: str, after: str) -> bool:
        if before == after:
            return True
        if not before or not after:
            return False
        return self.digest(before) == self.digest(after)

    def require_current(self) -> None:
        for image, (epoch, _digest) in self.observations.items():
            if (image.resolve(strict=True) != image
                    or self._epoch(image.stat()) != epoch):
                raise ValueError('Shared-song artwork changed during planning')

    def require_prepared(self, image: Path, digest: str) -> None:
        previous = self.observations.get(image.resolve(strict=True))
        if previous is not None and previous[1] != digest:
            raise ValueError('Prepared shared-song artwork differs from its captured image')


def freeze_display_rows(
    library: Library, rows: Mapping[str, Mapping] | None, *,
    titles: dict | None = None, artists: dict | None = None,
) -> dict[str, dict] | None:
    """Validate only supplied song projections and discard nonmusical graphs."""
    if rows is None:
        return None
    output = {}
    for local, display in rows.items():
        track = library.tracks_by_id.get(local)
        if track is None:
            continue
        row = dict(catalog_metadata(track, library, artist_overrides=artists,
            title_overrides=titles, display_rows={local: display}))
        if 'bpm' not in row:
            row['bpm_estimated'] = True
        output[local] = row
    return output


def frozen_pair(rows: Mapping[str, Mapping] | None, local: str) -> tuple[str, str] | None:
    if rows is None or local not in rows:
        return None
    return str(rows[local]['title']), str(rows[local]['artist'])

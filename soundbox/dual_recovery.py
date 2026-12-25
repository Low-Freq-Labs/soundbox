"""Route unverifiable interrupted Rockbox copies to fresh destinations."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from . import sync

if TYPE_CHECKING:
    from .dual_ipod import DualIpodSyncPlan

LOG = logging.getLogger(__name__)


def fresh_media_path(session: sync.DeviceSession, original: Path, digest: str,
                     reserved: set[str]) -> Path:
    """Allocate a separate folder for the song and its per-file artwork."""
    from .dual_ipod import DualIpodError
    if original.parts[0] != 'Music' or len(original.parts) < 3:
        raise DualIpodError('Unexpected interrupted music path')
    for number in range(1, 101):
        folder = original.parent.with_name(f'SoundBox-{digest[:16]}-{number}')
        key = sync._destination_key('/' + folder.as_posix())
        if key in reserved:
            continue
        try:
            session.guard(folder).lstat()
        except FileNotFoundError:
            reserved.add(key)
            return folder / original.name
    raise DualIpodError('No free folder found for the replacement song')


def redirect_copies(plan: DualIpodSyncPlan, session: sync.DeviceSession,
                    conflicts: set[Path]) -> DualIpodSyncPlan:
    """Rebind only unindexed copies. Never claim or retire the conflicting file."""
    from .dual_ipod import DualFileCopy, DualIpodError
    manifest = json.loads(plan.manifest_payload)
    files = manifest['files']
    before = json.loads(plan.manifest_payload_before or b'{}').get('files', {})
    reserved = {sync._destination_key(str(Path(key).parent)) for key in (*files, *before)}
    media = {str(item.source): item for item in plan.media_plans}
    copies = list(plan.media_copies)
    folders: dict[Path, Path] = {}
    replacements: dict[bytes, bytes] = {}

    def move(old: Path, new: Path) -> None:
        key = '/' + old.as_posix()
        if key in before or key not in files:
            raise DualIpodError('Cannot redirect an existing managed file')
        files['/' + new.as_posix()] = files.pop(key)

    from .operation_control import phase_progress
    copy_count = sum(item.kind == 'rockbox-media' for item in copies)
    for old in sorted(conflicts):
        key = '/' + old.as_posix()
        row = files[key]
        source = media[row['source']]
        if row['kind'] != 'rockbox-media' or row['sha256'] != source.payload_sha256:
            raise DualIpodError('Recovery source does not match the planned song')
        new = fresh_media_path(session, old, source.payload_sha256, reserved)
        move(old, new)
        folders[old.parent] = new.parent
        replacements[key.encode()] = ('/' + new.as_posix()).encode()
        copies.append(DualFileCopy(source.source, new, source.payload_size,
                                   source.payload_sha256, 'rockbox-media', source))
        # Insert after regular copies, before rewrites and stock transfers.
        # The original path identifies the recovery slot in the admitted plan.
        copy_count += 1
        phase_progress('iPod recovery copy', copy_count, copy_count, old.as_posix())
        LOG.warning('Keeping unmatched interrupted file %s. Writing verified copy at %s', old, new)

    artwork = []
    for image in plan.artwork_copies:
        path = image.relative_path
        if path.parent in folders:
            alternate = folders[path.parent] / path.name
            move(path, alternate)
            image = replace(image, relative_path=alternate)
        artwork.append(image)
    adoptions = []
    for item in plan.file_adoptions:
        if item.relative_path in conflicts:
            continue
        if item.relative_path.parent in folders:
            if item.kind != 'rockbox-artwork' or item.artwork_source is None:
                raise DualIpodError('Missing recovery artwork source')
            alternate = folders[item.relative_path.parent] / item.relative_path.name
            move(item.relative_path, alternate)
            artwork.append(DualFileCopy(item.artwork_source, alternate, item.size, item.sha256, item.kind))
        else:
            adoptions.append(item)

    playlists = []
    used = set()
    for playlist in plan.playlists:
        lines = playlist.payload.split(b'\n')
        used.update(replacements.keys() & set(lines))
        payload = b'\n'.join(replacements.get(line, line) for line in lines)
        if payload != playlist.payload:
            digest = hashlib.sha256(payload).hexdigest()
            playlist = replace(playlist, payload=payload, sha256=digest, changed=True)
            files['/' + playlist.relative_path.as_posix()].update(size=len(payload), sha256=digest)
        playlists.append(playlist)
    if used != replacements.keys():
        raise DualIpodError('Could not locate the interrupted songs in the playlist')
    encoded = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode()
    return replace(plan, media_copies=tuple(copies), artwork_copies=tuple(artwork),
                   file_adoptions=tuple(adoptions), playlists=tuple(playlists), manifest_payload=encoded)

"""Guarded retirement of standalone Rockbox playlists and their orphaned media."""
from collections.abc import Callable, Collection, Sequence
import hashlib
import os
from pathlib import Path
import re
import stat

from . import playlists, stock_delete
from .device_staging import claim_descriptor, claim_epoch, destination_io, previous_claim
from .library import Playlist
from .manifest import playlist_entity, playlist_key, require_playlist_owner

PENDING_RETIREMENT = 'pending_playlist_name_retirement'


def remember_retirement(relative: Path, row: dict) -> dict:
    """Persist the original path/byte contract before current names replace it."""
    return {**row, PENDING_RETIREMENT: dict(
        source=row['source'], path=relative.as_posix(), size=row.get('size'), sha256=row.get('sha256'))}


def legacy_flat_playlists(current: dict, selected: Sequence[Playlist]) -> dict[str, tuple[Path, dict]]:
    """Find only exact prior manifest-owned flat files replaced by leaf names."""
    output: dict[str, tuple[Path, dict]] = {}
    if not selected:return output
    pending = [(path, row, row[PENDING_RETIREMENT])
               for path, row in current.get('files', {}).items()
               if isinstance(row, dict) and isinstance(row.get(PENDING_RETIREMENT), dict)]
    for playlist in selected:
        key = playlist_key(playlist)
        desired = playlists.flat_playlist_path(Path('Playlists'), [], playlist.name)
        # A previous publication may already have replaced the canonical source
        # name/folder. Its retained file row still owns the original path/proof.
        for device_path, row, proof in pending:
            relative = Path(str(proof.get('path') or ''))
            if (set(proof) == {'source', 'path', 'size', 'sha256'}
                    and row.get('kind') == 'playlist' and row.get('owned') is True
                    and row.get('source') == proof['source'] == key
                    and isinstance(row.get('playlists'), list) and set(row['playlists']) <= {key}
                    and row.get('size') == proof['size'] and row.get('sha256') == proof['sha256']
                    and device_path == '/' + relative.as_posix()
                    and not relative.is_absolute() and '..' not in relative.parts
                    and relative.parts and relative.parts[0] == 'Playlists'
                    and relative.suffix == '.m3u8'
                    and stock_delete.path_key(relative) != stock_delete.path_key(desired)):
                output[key] = relative, dict(row)
                break
        if key in output:
            continue
        previous = current.get('playlists', {}).get(key)
        if not isinstance(previous, dict):
            continue
        old = playlists.flat_playlist_path(Path('Playlists'), previous.get('folder_path') or [],
                                          str(previous.get('name') or ''))
        if stock_delete.path_key(old) == stock_delete.path_key(desired):
            continue
        row = current.get('files', {}).get('/' + old.as_posix())
        if (isinstance(row, dict) and row.get('kind') == 'playlist' and row.get('owned') is True
                and row.get('source') == key and isinstance(row.get('playlists'), list)
                and set(row['playlists']) <= {key}):
            output[key] = old, dict(row)
    return output


def verify_playlist(row: dict, handle: int, original: os.stat_result) -> None:
    """Recheck the same descriptor before and after a claim without moving its offset."""
    # Rename can change the ctime fallback used by older filesystem bindings.
    # The open descriptor ties each fresh byte check to the admitted entity.
    require_playlist_owner(row, original)
    _verify_bytes(row, handle)


def _verify_bytes(row: dict, handle: int) -> None:
    info = os.fstat(handle)
    if type(row.get('size')) is not int or row['size'] != info.st_size or not row.get('sha256'):
        raise OSError('Previous file lacks matching byte evidence. File preserved.')
    digest = hashlib.sha256()
    offset = 0
    while offset < info.st_size:
        block = os.pread(handle, min(info.st_size - offset, 128 * 1024), offset)
        if not block:
            raise OSError('Previous file ended early. File preserved.')
        digest.update(block)
        offset += len(block)
    after = os.fstat(handle)
    if (digest.hexdigest() != row['sha256'] or claim_epoch(after) != claim_epoch(info)
            or after.st_uid != info.st_uid):
        raise OSError('Previous file changed. The file was preserved.')


def retirement_claim(relative: Path) -> Path:
    token = hashlib.sha256(relative.as_posix().encode()).hexdigest()
    return Path('.soundbox') / ('playlist-retire-' + token + '.m3u8')


def _require_absent(parent: int, claim: Path, relative: Path) -> None:
    try:
        with destination_io(claim, 'claim'):
            os.stat(claim.name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    kind = 'Media' if claim.name.startswith('media-retire-') else 'Playlist'
    raise OSError(f'{kind} recovery required. Review {relative} and {claim} before retrying.')


def replacement_claim(relative: Path) -> Path:
    return relative.with_name(previous_claim(relative.name))


def require_clear_claims(session, paths: Sequence[Path], *lookups: Callable[[Path], Path]) -> None:
    """Probe exact names only, opening each pinned parent once per batch."""
    groups: dict[Path, list[tuple[Path, Path]]] = {}
    for relative in paths:
        for lookup in lookups:
            claim = lookup(relative)
            groups.setdefault(claim.parent, []).append((claim, relative))
    for directory, claims in groups.items():
        with destination_io(directory, 'claim'):
            try:
                with session.parent_fd(claims[0][0]) as (parent, _):
                    for claim, relative in claims:
                        _require_absent(parent, claim, relative)
            except FileNotFoundError:
                session.revalidate()


def _inventory_stat(parent: int, relative: Path, device: int) -> os.stat_result:
    info = os.stat(relative.name, dir_fd=parent, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_dev != device or info.st_nlink != 1:
        raise OSError(f'Invalid managed file: {relative}')
    return info


def require_sync_inventory(session, files: dict, wanted: set[str], replacing: set[str],
                           planned: Collection[str], changed_folders: set[str]) -> None:
    """An interrupted cleanup may have unlinked a file without updating its row."""
    groups: dict[Path, list[tuple[Path, dict]]] = {}
    for path, row in files.items():
        if (not isinstance(row, dict) or row.get('kind') != 'playlist' or row.get('owned') is not True
                or PENDING_RETIREMENT in row or not isinstance(row.get('source'), str)
                or row['source'] not in wanted or row['source'] not in (row.get('playlists') or ())):
            continue
        relative = Path(path.lstrip('/'))
        groups.setdefault(relative.parent, []).append((relative, row))

    device = session.mount_identity[0]
    surviving = set()
    legacy = set()
    for directory, entries in groups.items():
        with destination_io(directory, 'identity'), session.parent_fd(entries[0][0]) as (parent, _):
            for relative, row in entries:
                key = row['source']
                try:
                    info = _inventory_stat(parent, relative, device)
                except FileNotFoundError:
                    if key not in replacing:
                        raise OSError(f'Missing managed playlist: {relative}') from None
                    require_clear_claims(session, [relative], retirement_claim)
                    try:
                        _inventory_stat(parent, replacement_claim(relative), device)
                    except FileNotFoundError:
                        raise OSError(f'Missing managed playlist: {relative}') from None
                    continue
                if row.get('published_entity') == playlist_entity(info) and info.st_size == row.get('size'):
                    surviving.add(key)
                elif key not in replacing:
                    require_playlist_owner(row, info)
                    if info.st_size != row.get('size'):
                        raise OSError(f'Managed playlist changed: {relative}')
                    legacy.add(key)
                # The writer separately proves a drifted sibling or replacement claim.

    # Before the writer changes memberships, check exact planned paths that
    # could have been orphaned. A legacy playlist alone cannot prove survival.
    planned_dirs = None
    for path, row in files.items():
        if not isinstance(row, dict):
            continue
        retained = not surviving.isdisjoint(row.get('playlists') or ())
        if retained and not changed_folders:
            continue
        if row.get('kind') == 'artwork':
            if planned_dirs is None:
                planned_dirs = {track.rsplit('/', 1)[0] for track in planned}
            if path.rsplit('/', 1)[0] not in planned_dirs:
                continue
        elif row.get('kind') != 'track' or path not in planned:
            continue
        changed = path.rsplit('/', 1)[0] in changed_folders
        if changed and row.get('owned') is True:
            digest = row.get('sha256')
            if (type(row.get('size')) is not int or row['size'] < 0
                    or not isinstance(digest, str) or re.fullmatch('[0-9a-f]{64}', digest) is None):
                raise OSError(f'Missing managed file evidence: {path}')
        if retained:
            continue
        relative = Path(path.lstrip('/'))
        with destination_io(relative, 'identity'), session.parent_fd(relative) as (parent, _):
            info = _inventory_stat(parent, relative, device)
            if info.st_size != row.get('size'):
                raise OSError(f'Managed file changed: {relative}')
            if changed or legacy.isdisjoint(row.get('playlists') or ()):
                _require_media_bytes(parent, relative, info, row)


def _require_media_bytes(parent: int, relative: Path, info: os.stat_result, row: dict) -> None:
    """Prove reusable bytes without conferring ownership on an unowned occupant."""
    handle = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with claim_descriptor(handle):
        if claim_epoch(os.fstat(handle)) != claim_epoch(info):
            raise OSError(f'Managed file replaced: {relative}')
        _verify_bytes(row, handle)
        if claim_epoch(_inventory_stat(parent, relative, info.st_dev)) != claim_epoch(info):
            raise OSError(f'Managed file replaced: {relative}')


def media_claim(relative: Path) -> Path:
    token = hashlib.sha256(relative.as_posix().encode()).hexdigest()
    return Path('.soundbox') / ('media-retire-' + token)


def verify_current_playlist(session, relative: Path, row: dict) -> None:
    """Require the saved publication, including its bytes, before inferring a repair."""
    with destination_io(relative, 'readback'), session.parent_fd(relative) as (parent, _):
        info = _inventory_stat(parent, relative, session.mount_identity[0])
        if 'published_entity' not in row:
            raise OSError(f'No saved playlist identity for {relative}. Export the affected playlist again.')
        if row.get('published_entity') != playlist_entity(info):
            raise OSError(f'Playlist binding changed: {relative}')
        _require_media_bytes(parent, relative, info, row)


def verify_cover_set(session, folder: str, variants: set[str], rows: dict) -> None:
    """A stale manifest entry alone cannot establish a replacement cover."""
    directory = Path(folder.lstrip('/'))
    names = sorted(variants)
    with destination_io(directory, 'readback'), session.parent_fd(directory / names[0]) as (parent, _):
        for filename in names:
            relative = directory / filename
            row = rows[f'{folder}/{filename}']
            info = _inventory_stat(parent, relative, session.mount_identity[0])
            if row.get('owned') is not True or row.get('published_entity') != playlist_entity(info):
                raise OSError(f'Cannot verify replacement cover: {relative}')
            _require_media_bytes(parent, relative, info, row)


def retire_media(session, relative: Path, row: dict) -> bool:
    """Reusing matching bytes never grants custody of a track or cover."""
    if (row.get('kind') not in ('track', 'artwork') or row.get('owned') is not True
            or row.get('playlists') != [] or relative.parts[:1] != ('Music',) or '..' in relative.parts):
        raise OSError('Missing managed media ownership')
    return _retire_file(session, relative, row, media=True)


def retire_playlist(session, relative: Path, row: dict) -> bool:
    return _retire_file(session, relative, row, media=False)


def _retire_file(session, relative: Path, row: dict, *, media: bool) -> bool:
    """Prove the saved entity and bytes before and after the exclusive move."""
    if (type(row.get('size')) is not int or row['size'] < 0 or not isinstance(row.get('sha256'), str)
            or len(row['sha256']) != 64):
        raise OSError('The old file has no exact saved byte proof')
    claim_path = media_claim if media else retirement_claim
    item = stock_delete.capture(session, relative)
    if not media:
        require_clear_claims(session, [relative], replacement_claim)
    if item is None:
        require_clear_claims(session, [relative], claim_path)
        return True
    with session.parent_fd(relative) as (parent, name):
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with claim_descriptor(handle):
            opened = os.fstat(handle)
            if item.epoch != claim_epoch(opened):
                raise OSError('The old file changed. Its bytes were preserved.')
            if media and 'published_entity' not in row:
                require_clear_claims(session, [relative], claim_path)
                _verify_bytes(row, handle)
                stock_delete.verify(session, item)
                return False
            if media and row.get('published_entity') != playlist_entity(opened):
                raise OSError('Media ownership cannot be verified. File preserved.')
            if not media:
                require_playlist_owner(row, opened)
            _verify_bytes(row, handle)
            stock_delete.verify(session, item)

            def verify_claim() -> None:
                try:
                    _verify_bytes(row, handle)
                except OSError as error:
                    if error.errno is not None:
                        raise
                    raise stock_delete.IndexedDeleteError(str(error)) from error
                if not media:
                    require_clear_claims(session, [relative], replacement_claim)

            stock_delete.retire(session, item, claim_path(relative), before_unlink=verify_claim,
                                protect_claim=True)
            return True

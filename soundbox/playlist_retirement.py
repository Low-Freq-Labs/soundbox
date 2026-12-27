"""Rockbox playlist retirement; no media or foreign file ownership."""
from collections.abc import Callable, Sequence
import hashlib
import os
from pathlib import Path

from . import playlists, stock_delete
from .device_staging import claim_descriptor, claim_epoch, destination_io, previous_claim
from .library import Playlist
from .manifest import playlist_key, require_playlist_owner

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
    info = os.fstat(handle)
    if type(row.get('size')) is not int or row['size'] != info.st_size or not row.get('sha256'):
        raise OSError('Previous playlist lacks matching byte evidence. File preserved.')
    digest = hashlib.sha256()
    offset = 0
    while offset < info.st_size:
        block = os.pread(handle, min(info.st_size - offset, 128 * 1024), offset)
        if not block:
            raise OSError('Previous playlist ended early. File preserved.')
        digest.update(block)
        offset += len(block)
    after = os.fstat(handle)
    if (digest.hexdigest() != row['sha256'] or claim_epoch(after) != claim_epoch(info)
            or after.st_uid != info.st_uid):
        raise OSError('Previous playlist changed. The file was preserved.')


def retirement_claim(relative: Path) -> Path:
    token = hashlib.sha256(relative.as_posix().encode()).hexdigest()
    return Path('.soundbox') / ('playlist-retire-' + token + '.m3u8')


def _require_absent(parent: int, claim: Path, relative: Path) -> None:
    try:
        with destination_io(claim, 'claim'):
            os.stat(claim.name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise OSError(f'Playlist recovery required. Review {relative} and {claim} before retrying.')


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


def retire_playlist(session, relative: Path, row: dict) -> None:
    """Prove the old owned text bytes, then use the guarded entity claim primitive."""
    if (type(row.get('size')) is not int or row['size'] < 0 or not isinstance(row.get('sha256'), str)
            or len(row['sha256']) != 64):
        raise OSError('The old playlist has no exact saved byte proof')
    claim = retirement_claim(relative)
    item = stock_delete.capture(session, relative)
    require_clear_claims(session, [relative], replacement_claim)
    if item is None:
        require_clear_claims(session, [relative], retirement_claim)
        return
    with session.parent_fd(relative) as (parent, name):
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with claim_descriptor(handle):
            opened = os.fstat(handle)
            if item.epoch != claim_epoch(opened):
                raise OSError('The old playlist changed; its file was preserved')
            verify_playlist(row, handle, opened)
            stock_delete.verify(session, item)

            def verify_claim() -> None:
                verify_playlist(row, handle, opened)
                require_clear_claims(session, [relative], replacement_claim)

            stock_delete.retire(session, item, claim, before_unlink=verify_claim)

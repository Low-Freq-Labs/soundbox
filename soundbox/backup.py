"""Portable library/artwork backup and guarded in-app restore.

The archive contains materialized canonical state, existing library history and
artwork, including scoped source/song ownership and managed default photos,
plus bounded source-bound historical song identities.
It is not a complete AppData, source-media or rekordbox database backup; separate
credentials, native authorities and preparation caches are not
exported. README.txt describes the actual contents and supported restore path.

Restore accepts the .zip OR a folder laid out the same way (e.g. an unzipped
backup, or the app-data dir itself) OR a path to a library.json inside one.
Restore stages and validates a merged replacement, then publishes under the
shared state owner with exact rollback and restart recovery. Never touches sources.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import os
import stat
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from .state_io import atomic_bytes, copy_state, plain_tree, state_area
from .state_repository import check_restore_capacity, portable_state, read_state
from .state_records import DIRECTORY as _RECORD_DIRECTORY, MARKER as _RECORD_MARKER
from .state_records import capture_file as _capture_state_file
from . import graveyard_history

_ITEMS = ("library.json", "backups", "art",graveyard_history.DIRECTORY)

_README = """SoundBox library and artwork backup — {date}
=============================================
library.json   Portable library edits, playlists, membership/removal choices
               and settings, with referenced per-song records included.
backups/       Saved library history, when present.
art/           Cover images, source/song ownership indexes, saved misses and
               blocks, managed default photos and artwork policy.
graveyard-identities/  Historical song paths, UUIDs and display evidence,
                      partitioned by their original library.

This archive does not include your audio, rekordbox database/analysis files,
device contents, waveform caches, Keychain credentials, native write permissions
or native transaction recovery. Keep media and rekordbox backups separately.

RESTORE: In SoundBox Settings, use "Restore from backup" and select this .zip
or library.json inside its extracted folder. Keep the backup folder intact.
The app checks the backup and restores library/artwork together. If restoration
is interrupted or fails, keep any recovery data and let the app finish recovery
before trying another restore. Older artwork without proven source/song ownership
may be refused rather than assigned to the wrong song. Keep that archive for review.
Use the app's restore action instead of copying individual state/art files.
Restoring a backup does not grant new native write permissions.
"""


# Bounds apply before extraction as well as to plain folder input.
_MAX_FILES = 100_000
_MAX_BYTES = 8 * 1024**3
_MAX_FILE_BYTES = 512 * 1024**2


def _copy_library(source: Path, target: Path) -> None:
    raw, _ = _capture_state_file(source)
    if _RECORD_MARKER in json.loads(raw):
        atomic_bytes(target, portable_state(source))
    else:
        copy_state(source, target)


def _validate_bundle(root: Path, *, existing_history=()) -> None:
    try:
        read_state(root / "library.json")
    except (OSError, ValueError) as exc:
        raise ValueError(f"No valid library.json in {root}: {exc}") from exc
    files = list(existing_history)
    for item in _ITEMS:
        path = root / item
        if path.exists() or path.is_symlink():
            files.extend(plain_tree(path))
    if len(files) > _MAX_FILES:
        raise ValueError("Backup contains too many files")
    sizes = [p.stat().st_size for p in files]
    if sum(sizes) > _MAX_BYTES or any(n > _MAX_FILE_BYTES for n in sizes):
        raise ValueError("Backup exceeds the state size limit")
    graveyard_history.directory(root/graveyard_history.DIRECTORY)
    policy = root / "art/source-policy.json"
    if policy.exists():
        from .art_sources import parse_exclusions
        parse_exclusions(json.loads(policy.read_text(encoding="utf-8")))
    from .artwork_identity import validate_scoped_artwork
    validate_scoped_artwork(root / "art")
    for relative in ("art/index.json", "art/defaults/index.json"):
        path = root / relative
        if not path.exists():
            continue
        if path.stat().st_size > 64 * 1024**2:
            raise ValueError(f"{relative} exceeds the JSON size limit")
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError(f"Invalid {relative}")
        if relative == "art/index.json":
            for tid, entry in value.items():
                if not isinstance(entry, dict):
                    raise ValueError("Invalid artwork entry")
                if entry.get("status") == "ok":
                    filename = f"{tid}.{entry.get('ext', 'jpg')}"
                    if Path(filename).name != filename or not (root / "art" / filename).is_file():
                        raise ValueError(f"Missing or invalid artwork: {tid}")
        else:
            if (value.get("schema") != 1 or not isinstance(value.get("seed"), str)
                    or not value["seed"] or not isinstance(value.get("photos"), dict)
                    or not isinstance(value.get("assignments", {}), dict)):
                raise ValueError("Invalid default-photo index")
            for pid, row in value["photos"].items():
                if (not isinstance(row, dict) or len(pid) != 64
                        or any(c not in "0123456789abcdef" for c in pid)
                        or not (path.parent / f"{pid}.jpg").is_file()):
                    raise ValueError("Missing or invalid default photo")


def _check_archive_limits(entries: list[zipfile.ZipInfo]) -> None:
    if (len(entries) > _MAX_FILES or sum(e.file_size for e in entries) > _MAX_BYTES
            or any(e.file_size > _MAX_FILE_BYTES for e in entries)):
        raise ValueError("Backup archive exceeds the state size limit")


def export_backup(data_dir, dest_zip) -> int:
    """Capture one consistent state under the owner; compress after releasing it.

    Existing destination archives survive failures. No partial zip is published.
    """
    data_dir, dest_zip = Path(data_dir), Path(dest_zip)
    area = state_area(data_dir)
    # A backup inside its own input would recursively archive itself/history.
    if dest_zip.resolve().is_relative_to(data_dir.resolve()):
        raise ValueError("Choose a backup destination outside SoundBox state")
    with tempfile.TemporaryDirectory(prefix="soundbox_backup_") as td:
        snapshot = Path(td)
        with area.lock:
            _validate_bundle(data_dir)
            for item in _ITEMS:
                source = data_dir / item
                if item == 'library.json':
                    _copy_library(source, snapshot / item)
                elif not _present(source):
                    continue
                elif item==graveyard_history.DIRECTORY:
                    for name,(payload,_document) in graveyard_history.directory(source).items():
                        atomic_bytes(snapshot/item/name,payload)
                else:
                    copy_state(source, snapshot / item)
        dest_zip.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{dest_zip.name}-", dir=dest_zip.parent)
        os.close(fd)
        tmp = Path(temp_name)
        n = 0
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("README.txt", _README.format(date=time.strftime("%Y-%m-%d")))
                for item in _ITEMS:
                    source = snapshot / item
                    if item != "library.json" and not _present(source):
                        continue
                    for f in plain_tree(source):
                        if f.name.startswith("."):
                            continue
                        kind = (zipfile.ZIP_STORED if f.suffix.lower() in (".jpg", ".jpeg")
                                else zipfile.ZIP_DEFLATED)
                        z.write(f, str(f.relative_to(snapshot)), compress_type=kind)
                        n += 1
            with tmp.open("rb") as handle:
                with zipfile.ZipFile(handle) as archive:
                    _check_archive_limits(archive.infolist())
                os.fsync(handle.fileno())
            os.replace(tmp, dest_zip)
            from .state_io import sync_dir
            sync_dir(dest_zip.parent)
            return n
        finally:
            tmp.unlink(missing_ok=True)


def _backup_root(src: Path, tmp: Path) -> Path:
    """Resolve local input, rejecting links, unsafe names and unbounded archives."""
    if src.is_symlink():
        raise ValueError("Backup input cannot be a symlink")
    if src.is_file() and src.suffix.lower() == ".zip":
        with zipfile.ZipFile(src) as z:
            entries = z.infolist()
            _check_archive_limits(entries)
            seen = set()
            for entry in entries:
                name = entry.filename
                path = PurePosixPath(name)
                mode = entry.external_attr >> 16
                if (path.is_absolute() or not path.parts or ".." in path.parts
                        or "\\" in name or str(path) != name.rstrip("/")
                        or path.parts[0] not in (*_ITEMS, "README.txt")
                        or stat.S_ISLNK(mode)
                        or (stat.S_IFMT(mode) and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)))
                        or str(path).casefold() in seen):
                    raise ValueError(f"Unsafe backup member: {name}")
                seen.add(str(path).casefold())
            for entry in entries:
                target_path = tmp / entry.filename
                if entry.is_dir():
                    target_path.mkdir(parents=True, exist_ok=True)
                else:
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(entry) as source, target_path.open("xb") as target:
                        shutil.copyfileobj(source, target)
        return tmp
    if src.is_file() and src.name == "library.json":
        return src.parent
    if src.is_dir():
        return src
    raise ValueError(f"Not a SoundBox backup: {src}")


def _prepare_legacy_art_restore(selected: Path, staged: Path, current: Path) -> None:
    """Resolve an old backup's art from its saved owner, never the next library."""
    selected_art = selected / 'art'
    index = selected_art / 'index.json'
    if (not index.exists() or not json.loads(index.read_text())
            or any((selected_art / 'scoped').glob('*/index.json'))):
        return
    owner_path = current / 'art' / 'ownership.json'
    if not owner_path.exists() and not any((current / 'art' / 'scoped').glob('*/index.json')):
        return
    from . import source_truth
    from .artwork_identity import prepare_legacy_restore, saved_track_identity
    document = read_state(selected / 'library.json')
    header = (document.get('settings', {}).get(source_truth.CURATION) or {}).get('active')
    if not isinstance(header, dict):
        raise ValueError('The backup needs a verified saved artwork owner before restoration')
    try:
        source_truth._validate_header(header)
    except (TypeError, ValueError) as exc:
        raise ValueError('The backup needs a verified saved artwork owner before restoration') from exc
    scope = header['scope']
    source: tuple[str, str, str] = (scope['kind'], scope['library_id'],
                                   str(Path(scope['source']).absolute()))
    identities = {tid: saved_track_identity(tid, source_uuid=pin['uuid'],
                        native_id=pin['native_id'], native_path=pin['path'])
                  for tid, pin in header['pins'].items()}
    # Current adoption bindings describe the current saved songs, not the
    # selected backup. Reused logical IDs cannot supply missing historical
    # proof, even when both snapshots name the same source library.
    prepare_legacy_restore(selected_art, staged / 'art',
                           source_identity=source, track_identities=identities)


def _present(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _stage_history(area, old, root, staged):
    """Keep exact existing files and stage only missing history members."""
    source = root / "backups"
    for folder in (source, old):
        if _present(folder) and not stat.S_ISDIR(folder.lstat().st_mode):
            raise ValueError('Backup history must be a directory')
    existing_history = plain_tree(old) if _present(old) else []
    names = {}
    if _present(source):
        for entry in plain_tree(source):
            if entry.name == '.DS_Store':
                continue
            name = entry.relative_to(root).as_posix()
            existing = area.path(name)
            try:
                info = existing.lstat()
            except FileNotFoundError:
                copy_state(entry, staged / name)
                continue
            parent = existing.parent
            if parent not in names:
                names[parent] = set(os.listdir(parent))
            if not stat.S_ISREG(info.st_mode) or existing.name not in names[parent]:
                raise ValueError('Ambiguous backup history path')
            with existing.open('rb') as left, entry.open('rb') as right:
                while True:
                    block = left.read(1024 * 1024)
                    if block != right.read(1024 * 1024):
                        raise ValueError('Backup history conflicts with existing evidence')
                    if not block:
                        break
    return existing_history


def restore_backup(data_dir, src) -> dict:
    """Stage/validate first; publish library, history and artwork as one unit.

    Unrelated existing artwork/history are preserved (legacy merge semantics).
    Originals survive every failed publish and interrupted process. The area
    generation fences consumers holding pre-restore in-memory snapshots.
    """
    data_dir, src = Path(data_dir), Path(src)
    area = state_area(data_dir)
    with tempfile.TemporaryDirectory(prefix="soundbox_restore_") as td:
        root = Path(td) / "input"
        if (src.suffix.lower() == '.json' and src.parent.resolve() == area.path('backups')
                and not src.is_symlink() and stat.S_ISREG(src.lstat().st_mode)):
            # Selecting a local snapshot must never import its siblings.
            with area.lock:
                atomic_bytes(root / 'library.json', portable_state(src))
        else:
            root = _backup_root(src, root)
        _validate_bundle(root)
        staged = Path(td) / "merged"
        staged.mkdir()
        with area.lock:
            # Freeze the entire source before touching any destination, including
            # when the selected backup is the current state directory itself.
            for item in _ITEMS:
                if item==graveyard_history.DIRECTORY:continue
                old = data_dir / item
                if item == 'backups':
                    existing_history = _stage_history(area, old, root, staged)
                    continue
                if item != 'library.json' and _present(old):
                    copy_state(old, staged / item)
                source = root / item
                if item == 'library.json' or _present(source):
                    if item == 'library.json':
                        _copy_library(source, staged / item)
                    else:
                        copy_state(source, staged / item)
            current_history=graveyard_history.directory(data_dir/graveyard_history.DIRECTORY)
            selected_history=graveyard_history.directory(root/graveyard_history.DIRECTORY)
            for name in sorted(current_history.keys()|selected_history.keys()):
                if name in current_history and name in selected_history:
                    document=graveyard_history.merge(current_history[name][1],selected_history[name][1])
                    payload=(current_history[name][0] if document==current_history[name][1]
                        else graveyard_history.encode(document))
                else:payload=(selected_history.get(name) or current_history[name])[0]
                atomic_bytes(staged/graveyard_history.DIRECTORY/name,payload)
            _prepare_legacy_art_restore(root, staged, data_dir)
            _validate_bundle(staged, existing_history=existing_history)
            current = data_dir / "library.json"
            # A validated selected backup must be able to repair malformed live
            # JSON or missing/corrupt per-song records. Preserve exact physical
            # evidence instead of requiring that broken state to materialize.
            live_specifications: dict = {}
            previous = None
            if _present(current):
                checkpoint = f"pre-restore-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
                try:
                    from .state_repository import _read_document
                    previous, _, live_specifications, _, _, _ = _read_document(current)
                except (FileNotFoundError, ValueError):
                    from .native_ack import has_damaged_intents
                    original = _capture_state_file(current)[0]
                    if has_damaged_intents(original):
                        raise ValueError('Repair pending native edits before replacing damaged state')
                    damaged = staged / 'backups' / f'{checkpoint}-damaged'
                    atomic_bytes(damaged / 'library.json', original)
                    records = data_dir / _RECORD_DIRECTORY
                    if _present(records):
                        copy_state(records, damaged / _RECORD_DIRECTORY)
            data = read_state(staged / "library.json")
            from .native_ack import guard_restore
            guard_restore(area, previous, data)
            check_restore_capacity(data)
            restored = {"overrides": len(data.get("artist_overrides", {}))
                        + len(data.get("title_overrides", {})),
                        "custom_playlists": len(data.get("custom", {})),
                        "history": len(list((root / "backups").glob("*.json"))),
                        "art_files": len(plain_tree(root / "art")) if (root / "art").exists() else 0}
            changes: dict[str, bytes | Path | None] = {
                item: staged / item for item in _ITEMS
                if item == 'library.json' or (item != 'backups' and _present(staged / item))}
            # Never replace or redate historical evidence. Even equal contents
            # must retain their original identity and recovery ordering.
            if _present(staged / 'backups'):
                for entry in plain_tree(staged / 'backups'):
                    name = entry.relative_to(staged).as_posix()
                    if _present(area.path(name)):
                        raise ValueError('New backup occupant appeared during restore')
                    changes[name] = entry
            # The restored standalone JSON supersedes the previous manifest.
            # Retire only its verified referenced files, preserving unrelated or
            # damaged historical payloads rather than sweeping the directory.
            from .state_records import references, capture
            for digest in references(live_specifications):
                capture(current, digest)
                changes[f'{_RECORD_DIRECTORY}/{digest}.json'] = None
            area.publish(changes)
            area.generation += 1
            area.art_revision += 1
            return restored

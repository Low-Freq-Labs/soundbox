"""Persistent, precise locations for SoundBox-referenced source audio.

Normal paths are the fast path.  A small macOS Core Foundation bookmark is the
persistent identity path: unlike a pathname, Apple can resolve it after the
file or one of its parent folders moves.  No directory walk is involved.

Older ``library.json`` records predate bookmarks.  For those only, or when a
bookmark cannot follow a cross-volume copy, one batched Spotlight metadata
query suggests exact filename + recorded byte size. These suggestions remain
missing without independent audio identity; metadata alone never relinks them.
"""

from __future__ import annotations

import base64
import ctypes
import os
import subprocess
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

BOOKMARK_KEY = "file_bookmark"
_CF_PATH = (
    "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_RESOLVE_OPTIONS = (1 << 8) | (1 << 9)  # no UI, no volume mounting
_PATH_BUFFER_BYTES = 32_768
_SPOTLIGHT_QUERY_BYTES = 48_000
_SPOTLIGHT_TIMEOUT_SECONDS = 12


class _CoreFoundation:
    """The narrow CFURL bookmark ABI used here, loaded without PyObjC."""

    def __init__(self) -> None:
        cf = ctypes.CDLL(_CF_PATH)
        index = ctypes.c_long
        flags = ctypes.c_ulong

        cf.CFURLCreateFromFileSystemRepresentation.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, index, ctypes.c_ubyte]
        cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
        cf.CFURLCreateBookmarkData.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, flags, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        cf.CFURLCreateBookmarkData.restype = ctypes.c_void_p
        cf.CFURLCreateByResolvingBookmarkData.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, flags, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_ubyte),
            ctypes.POINTER(ctypes.c_void_p)]
        cf.CFURLCreateByResolvingBookmarkData.restype = ctypes.c_void_p
        cf.CFURLGetFileSystemRepresentation.argtypes = [
            ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_char_p, index]
        cf.CFURLGetFileSystemRepresentation.restype = ctypes.c_ubyte
        cf.CFDataGetLength.argtypes = [ctypes.c_void_p]
        cf.CFDataGetLength.restype = index
        cf.CFDataGetBytePtr.argtypes = [ctypes.c_void_p]
        cf.CFDataGetBytePtr.restype = ctypes.POINTER(ctypes.c_ubyte)
        cf.CFDataCreate.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_ubyte), index]
        cf.CFDataCreate.restype = ctypes.c_void_p
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        self.cf = cf

    def release(self, value: int | None) -> None:
        if value:
            self.cf.CFRelease(value)


_CORE_FOUNDATION: _CoreFoundation | None = None
_CORE_FOUNDATION_FAILED = False


def _core_foundation() -> _CoreFoundation | None:
    global _CORE_FOUNDATION, _CORE_FOUNDATION_FAILED
    if sys.platform != "darwin" or _CORE_FOUNDATION_FAILED:
        return None
    if _CORE_FOUNDATION is None:
        try:
            _CORE_FOUNDATION = _CoreFoundation()
        except (AttributeError, OSError):
            _CORE_FOUNDATION_FAILED = True
            return None
    return _CORE_FOUNDATION


def create_bookmark(path: str | Path) -> str | None:
    """Return opaque base64 CFURL bookmark data without reading audio bytes."""
    bridge = _core_foundation()
    source = Path(path)
    if bridge is None or not source.is_file():
        return None
    raw = os.fsencode(source)
    url = bridge.cf.CFURLCreateFromFileSystemRepresentation(
        None, raw, len(raw), False)
    if not url:
        return None
    error = ctypes.c_void_p()
    data = None
    try:
        data = bridge.cf.CFURLCreateBookmarkData(
            None, url, 0, None, None, ctypes.byref(error))
        if not data:
            return None
        size = int(bridge.cf.CFDataGetLength(data))
        pointer = bridge.cf.CFDataGetBytePtr(data)
        if size <= 0 or not pointer:
            return None
        encoded = base64.b64encode(ctypes.string_at(pointer, size))
        return encoded.decode("ascii")
    finally:
        bridge.release(data)
        bridge.release(url)
        bridge.release(error.value)


def resolve_bookmark(encoded: object) -> Path | None:
    """Resolve one bookmark without UI, mounting volumes, or searching paths."""
    bridge = _core_foundation()
    if bridge is None or not isinstance(encoded, str) or not encoded:
        return None
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        return None
    if not raw:
        return None
    array = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    data = bridge.cf.CFDataCreate(None, array, len(raw))
    if not data:
        return None
    stale = ctypes.c_ubyte()
    error = ctypes.c_void_p()
    url = None
    try:
        url = bridge.cf.CFURLCreateByResolvingBookmarkData(
            None, data, _RESOLVE_OPTIONS, None, None,
            ctypes.byref(stale), ctypes.byref(error))
        if not url:
            return None
        buffer = ctypes.create_string_buffer(_PATH_BUFFER_BYTES)
        if not bridge.cf.CFURLGetFileSystemRepresentation(
                url, True, buffer, len(buffer)):
            return None
        return Path(os.fsdecode(buffer.value))
    finally:
        bridge.release(url)
        bridge.release(data)
        bridge.release(error.value)


def file_epoch(path: Path) -> tuple:
    value=path.lstat()
    if not stat.S_ISREG(value.st_mode):raise OSError('Audio location is not a regular file')
    return value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns


def _valid_candidate(path: Path, recorded_size: int) -> bool:
    try:
        size=file_epoch(path)[2]
        return recorded_size <= 0 or size == recorded_size
    except OSError:
        return False


def _md_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _spotlight_terms(records: dict[str, dict]) -> list[tuple[str, str]]:
    terms: list[tuple[str, str]] = []
    seen: set[tuple[str, int]] = set()
    for rec in records.values():
        old = Path(str(rec.get("path", "")))
        size = int(rec.get("size", 0) or 0)
        signature = (old.name.casefold(), size)
        if not old.name or size <= 0 or signature in seen:
            continue
        seen.add(signature)
        term = (
            f'(kMDItemFSName == "{_md_escape(old.name)}"cd '
            f'&& kMDItemFSSize == {size})')
        terms.append((term, old.name))
    return terms


def _chunk_terms(terms: list[tuple[str, str]]) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for term, _name in terms:
        addition = len(term.encode("utf-8")) + (4 if current else 0)
        if current and size + addition > _SPOTLIGHT_QUERY_BYTES:
            chunks.append(" || ".join(current))
            current = []
            size = 0
        current.append(term)
        size += addition
    if current:
        chunks.append(" || ".join(current))
    return chunks


def spotlight_matches(records: dict[str, dict]) -> dict[str, Path]:
    """Metadata-only suggestions; never identity proof or an applied repair.

    Results require exact case-insensitive filename and recorded byte size, and
    exactly one live match.  A rename, unknown size, duplicate, stale index, or
    unavailable Spotlight database stays unresolved for the manual picker.
    """
    if sys.platform != "darwin" or not Path("/usr/bin/mdfind").is_file():
        return {}
    terms = _spotlight_terms(records)
    if not terms:
        return {}
    candidates: dict[tuple[str, int], set[Path]] = {}
    for query in _chunk_terms(terms):
        try:
            result = subprocess.run(
                ["/usr/bin/mdfind", "-0", query], capture_output=True,
                check=False, timeout=_SPOTLIGHT_TIMEOUT_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            return {}
        if result.returncode != 0:return {}
        for raw in result.stdout.split(b"\0"):
            if not raw:
                continue
            path = Path(os.fsdecode(raw))
            try:
                signature = (path.name.casefold(), path.stat().st_size)
            except OSError:
                continue
            candidates.setdefault(signature, set()).add(path)

    found: dict[str, Path] = {}
    for track_id, rec in records.items():
        old = Path(str(rec.get("path", "")))
        size = int(rec.get("size", 0) or 0)
        matches = candidates.get((old.name.casefold(), size), set())
        if size > 0 and len(matches) == 1:
            candidate = next(iter(matches))
            if _valid_candidate(candidate, size):
                found[track_id] = candidate
    return found


@dataclass(frozen=True)
class LocationUpdate:
    expected_path: str
    path: Path | None = None
    bookmark: str | None = None
    file_epoch: tuple | None = None
    identity: str = ''


@dataclass(frozen=True)
class LocationRepair:
    updates: dict[str, LocationUpdate]
    missing_count: int
    unresolved_count: int
    suggestions: dict[str, Path] = field(default_factory=dict)

    @property
    def moved_count(self) -> int:
        return sum(1 for update in self.updates.values()
                   if update.path is not None)


def _require_absent(path: Path) -> None:
    """Allow a renamed parent, but never treat a broken link or IO error as absence."""
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Invalid original audio path')
    try:
        path.lstat()
    except FileNotFoundError:
        for parent in path.parents:
            try:
                info = parent.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(info.st_mode):
                return
            break
    raise ValueError('Original audio location is occupied or uncertain')


def recovery_roots(data_root: Path):
    """Observe the two private archive directories once per admission pass."""
    roots = set()
    for name in ('media-conversion-originals', 'wave-conversion-originals'):
        try:
            info = (data_root / name).lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode):
            raise OSError('Audio recovery directory is unavailable or redirected')
        roots.add((info.st_dev, info.st_ino))
    return roots


def recovery_audio(path: Path, roots, info: os.stat_result) -> bool:
    """Check a resolved recording without walking the private archives."""
    name = path.name.casefold()
    if name.startswith(('.soundbox-media-', '.soundbox-wave-')) and name.endswith('.wav'):
        return True
    if not roots:
        return False
    if info.st_nlink > 1 and any(dev == info.st_dev for dev, _ in roots):
        return True  # Cannot disprove an archive alias on the same volume.
    for parent in path.parents:
        if parent.name.casefold() in ('media-conversion-originals', 'wave-conversion-originals'):
            info = parent.stat()
            if (info.st_dev, info.st_ino) in roots:
                return True
    return False


def require_safe_move(old_path, new_path, data_root) -> None:
    """Keep recovery files outside the active library, including via directory links."""
    try:
        old, new = Path(old_path), Path(new_path)
        _require_absent(old)
        if not new.is_absolute() or '..' in new.parts:
            raise ValueError('Invalid replacement audio path')
        info = new.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Invalid replacement audio path')
        resolved = new.resolve(strict=True)
        root = Path(data_root).resolve(strict=True)
        if recovery_audio(resolved, recovery_roots(root), info):
            raise ValueError('Recovery audio cannot be used as a replacement')
    except (OSError, RuntimeError) as exc:
        raise ValueError('Could not verify the original and replacement audio locations') from exc


def repair_locations(imported: dict[str, dict], *, data_root: Path | None = None) -> LocationRepair:
    """Backfill bookmarks and precisely resolve moved imported files.

    This function is worker-safe: it treats ``imported`` as an immutable
    snapshot and returns guarded updates for the UI thread to apply.
    """
    updates: dict[str, LocationUpdate] = {}
    unresolved: dict[str, dict] = {}
    missing_count = 0
    for track_id, rec in imported.items():
        expected = str(rec.get("path", ""))
        old = Path(expected)
        size = int(rec.get("size", 0) or 0)
        try:
            epoch = file_epoch(old)
        except FileNotFoundError:
            missing_count += 1
        except (OSError, ValueError):
            unresolved[track_id] = rec
            continue
        else:
            if size > 0 and epoch[2] != size:
                unresolved[track_id] = rec
            elif not rec.get(BOOKMARK_KEY):
                try:
                    bookmark = create_bookmark(old)
                    if bookmark and file_epoch(old) == epoch:
                        updates[track_id] = LocationUpdate(expected_path=expected,
                            bookmark=bookmark,file_epoch=epoch,identity='existing-path')
                except OSError:
                    pass
            continue

        candidate = resolve_bookmark(rec.get(BOOKMARK_KEY))
        if candidate is not None and _valid_candidate(candidate, size):
            try:
                if data_root is not None:
                    require_safe_move(old, candidate, data_root)
                else:
                    _require_absent(old)
                epoch=file_epoch(candidate);bookmark=create_bookmark(candidate)
                if file_epoch(candidate)==epoch:
                    updates[track_id] = LocationUpdate(expected_path=expected,path=candidate,
                        bookmark=bookmark,file_epoch=epoch,identity='bookmark')
                else:unresolved[track_id]=rec
            except (OSError, ValueError):unresolved[track_id]=rec
        else:
            unresolved[track_id] = rec

    spotlight = spotlight_matches(unresolved) if unresolved else {}
    return LocationRepair(
        updates=updates,
        missing_count=missing_count,
        unresolved_count=len(unresolved),suggestions=spotlight,
    )


def is_missing(path: Path) -> bool:
    """Only a missing path is actionable. Offline providers can deny stat."""
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return path.is_absolute()
    except (OSError, ValueError):
        pass
    return False


def relocation_candidates(old: Path, size: int, bookmark=None, *, title="", limit=20000):
    """Suggest nearby moves and indexed matches. Never approve by name or size."""
    from .operation_control import checkpoint

    found = set()
    names = {old.name.casefold()}
    if title:
        names.add((title + old.suffix).casefold())

    def suggest(path):
        if path is None or path == old or not path.is_absolute():
            return
        try:
            if stat.S_ISREG(path.lstat().st_mode):
                found.add(path)
        except OSError:
            pass

    if bookmark:
        suggest(resolve_bookmark(bookmark))
    # Breadth first so a large sibling tree cannot hide a nearby move.
    from collections import deque
    root = next((p for p in old.parents if p.is_dir()), None)
    if root and root not in (Path.home(), Path('/'), Path('/Volumes'), Path('/Users')):
        pending = deque([(root, 0)])
        while pending and limit > 0:
            folder, depth = pending.popleft()
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        checkpoint()
                        limit -= 1
                        if limit < 0:
                            break
                        if entry.name.startswith('.'):
                            continue
                        if entry.name.casefold() in names:
                            suggest(Path(entry.path))
                        elif depth < 3 and entry.is_dir(follow_symlinks=False):
                            pending.append((Path(entry.path), depth + 1))
            except OSError:
                continue
    checkpoint()
    if sys.platform == 'darwin':
        try:
            terms = [f'kMDItemFSName == "{_md_escape(name)}"cd' for name in sorted(names)]
            if title:
                terms.append(f'(kMDItemTitle == "{_md_escape(title)}"cd && kMDItemContentTypeTree == "public.audio")')
            result = subprocess.run(['/usr/bin/mdfind', '-0', ' || '.join(terms)],
                                    capture_output=True, timeout=_SPOTLIGHT_TIMEOUT_SECONDS)
            for raw in result.stdout.split(b'\0')[:500]:
                checkpoint()
                path = Path(os.fsdecode(raw))
                if path.name.casefold() in names or (title and path.suffix.lower() == old.suffix.lower()):
                    suggest(path)
        except (OSError, subprocess.TimeoutExpired):
            pass
    def rank(path):
        try:
            return (path.stat().st_size != size, str(path))
        except OSError:
            return (True, str(path))
    return sorted(found, key=rank)


def recording_matches(path: Path, *, title, artist, seconds, sample_rate, expected_format=None):
    """Compare musical identity hints, independent of file size or tag padding."""
    import re
    import unicodedata
    from mutagen import File, MutagenError
    from .media_probe import read_media_header
    from .rockbox_media import _riff_info_values, RockboxMediaError

    def normalized(text):
        return ' '.join(str(text).casefold().split())

    def comparison_key(text):
        text = unicodedata.normalize('NFKD', str(text).casefold())
        text = ''.join(letter for letter in text if not unicodedata.combining(letter))
        text = text.replace('&', ' and ')
        return ' '.join(re.findall(r'\w+', text))

    def version_key(text):
        return comparison_key(str(text).replace('_', ' '))

    def artist_parts(text):
        text = str(text)
        feature = re.search(r'\b(?:feat(?:uring)?|ft)\.?(?=\s|$)', text, flags=re.I)
        main = text[:feature.start()] if feature else text
        guest = text[feature.end():] if feature else ''
        def key(part):
            # A comma before a name suffix is punctuation, not a second artist.
            part = re.sub(r',\s*(?=(?:jr|sr|ii|iii|iv)\.?\s*$)', ' ',
                          part, flags=re.I)
            return comparison_key(re.sub(r'[,/+;]', ' and ', part))
        main_key, guest_key = key(main), key(guest)
        return main_key, guest_key, feature is None or bool(guest_key)

    def version_hints(text):
        text = normalized(text)
        group = re.compile(r'[([]([^()\[\]]*)[)\]]')
        ending = re.compile(
            r'\b(?:remix|original(?: mix)?|vip(?: mix)?|radio (?:edit|mix)'
            r'|extended mix|club mix|instrumental)$')
        hints = [key for match in group.finditer(text)
                 if (key := version_key(match.group(1).strip())) and ending.search(key)]
        plain = version_key(group.sub(' ', text))
        for suffix in ('original mix', 'vip mix', 'radio edit', 'radio mix',
                       'extended mix', 'club mix', 'instrumental',
                       'original', 'vip', 'remix'):
            if plain == suffix or plain.endswith(' ' + suffix):
                hints.append(comparison_key(suffix))
                return tuple(hints), True
        return tuple(hints), False

    header = read_media_header(path)
    if expected_format is not None:
        if not expected_format:
            return False
        expected = expected_format.lower().lstrip('.')
        if expected == 'aif':
            expected = 'aiff'
        if header.family != expected:
            return False
    if not seconds or abs(float(header.duration) - seconds) >= 1:
        return False
    if not sample_rate or header.sample_rate != int(sample_rate):
        return False
    embedded = candidate_artist = ''
    try:
        if path.suffix.lower() == '.wav':
            embedded, candidate_artist = _riff_info_values(path)
        if not embedded or not candidate_artist:
            audio = File(path, easy=True)
            if audio is not None and audio.tags:
                if not embedded:
                    embedded = (audio.tags.get('title') or audio.tags.get('TIT2') or [''])[0]
                if not candidate_artist:
                    candidate_artist = (audio.tags.get('artist') or audio.tags.get('TPE1') or [''])[0]
    except (MutagenError, RockboxMediaError, KeyError, IndexError, TypeError):
        return False
    candidate = comparison_key(embedded or path.stem)
    source_title = comparison_key(title)
    if (not source_title or not candidate
            or candidate not in {source_title, comparison_key(f'{artist} - {title}')}):
        return False
    if artist and candidate_artist:
        source_main, source_guest, source_valid = artist_parts(artist)
        candidate_main, candidate_guest, candidate_valid = artist_parts(candidate_artist)
        if (not source_main or source_main != candidate_main
                or not source_valid or not candidate_valid
                or source_guest and candidate_guest and source_guest != candidate_guest):
            return False
    named_versions, plain_exact = version_hints(path.stem)
    source_versions, source_plain_exact = version_hints(title)
    if plain_exact or (source_plain_exact and named_versions):
        return version_key(path.stem) in {
            version_key(title), version_key(f'{artist} - {title}')}
    if named_versions and named_versions != source_versions:
        return False
    return True

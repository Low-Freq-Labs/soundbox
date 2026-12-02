"""Imported (non-rekordbox) tracks — livesets etc. added straight into SoundBox.

Native registration is queued separately. Files are referenced in place. The
explicit float32-WAVE import exception replaces only unregistered audio with
verified PCM24 and retains exact originals; other sources are never rewritten. Each import gets a
stable ``sb-…`` id (can never collide with rekordbox's numeric TrackIDs), is
recorded in library.json, and is injected into every loaded Library so it shows
up in Collection, SoundBox playlists, art fetch and exports like any other
track. Title starts as the filename stem; the usual override/derivation
machinery (keyed by the stable id) takes it from there.
"""

from __future__ import annotations

import time
import uuid
import hashlib
import math
import os
import stat
import tempfile
from collections.abc import Callable
from datetime import date, datetime
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from . import file_locations
from .library import Library, Track
from .paths import is_within, sanitize_component

ID_PREFIX = "sb-"
AUDIO_SHA256_KEY = 'audio_sha256'


class RelinkSearch(dict):
    """Verified matches only; legacy suggestions never assert audio identity."""
    def __init__(self, *, complete=True):
        super().__init__()
        self.complete = complete
        self.suggestions: dict[str, Path] = {}
        self.proofs: dict[str, tuple] = {}


def relink_file_epoch(path: Path):
    """A worker proof expires if its exact regular-file observation changes."""
    return file_locations.file_epoch(path)

# What we let in (all Rockbox-playable). Finder drops and the file dialog
# filter through this same set.
AUDIO_EXTS = {".wav", ".aif", ".aiff", ".flac", ".mp3", ".m4a", ".aac",
              ".ogg", ".opus"}


def is_audio(path: Path) -> bool:
    return path.suffix.lower() in AUDIO_EXTS


def expand_paths(selected, *, should_cancel=lambda: False):
    """Expand folder drops deterministically, without following directory links."""
    result, seen = [], set()
    def visit(path):
        if should_cancel():
            raise RuntimeError('Import cancelled')
        if path.is_dir() and not path.is_symlink():
            for child in sorted(path.iterdir(), key=lambda p: p.name.casefold()):
                visit(child)
        elif is_audio(path) and path.is_file():
            canonical = path.resolve(strict=True)
            if canonical not in seen:
                seen.add(canonical)
                result.append(str(canonical))
    for raw in selected:
        visit(Path(raw).expanduser())
    return result


def new_id() -> str:
    return ID_PREFIX + uuid.uuid4().hex[:12]


def copy_from_device(
        selected: list[Path],
        media_root: Path | None = None, *, should_cancel=lambda: False) -> list[Path]:
    """Copy selected device tracks/playlists into SoundBox Media in order.

    Device originals are read-only. M3U8 entries are expanded in playlist
    order; duplicate source paths keep their first occurrence.
    """
    from .mac_trash import exclusive_move
    from .operation_control import checkpoint
    from .source_acquisition import SourceContract, acquire_source
    from .state_io import sync_dir

    def check_cancel():
        checkpoint()
        if should_cancel():
            raise RuntimeError('Device import cancelled')

    check_cancel()
    destination = (
        Path(media_root).expanduser()
        if media_root is not None
        else Path.home() / "Music" / "SoundBox Media")
    ordered: list[Path] = []
    seen: set[Path] = set()
    for raw in selected:
        check_cancel()
        path = Path(raw).expanduser().resolve()
        candidates = [path]
        if path.suffix.lower() == ".m3u8":
            candidates = []
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            # Root-absolute Rockbox entries are relative to the mounted volume.
            volume = next(
                (parent for parent in path.parents
                 if parent.parent == Path("/Volumes")),
                (path.parent.parent
                 if path.parent.name == "Playlists" else path.parent))
            for line in text.splitlines():
                check_cancel()
                entry = line.strip()
                if not entry or entry.startswith("#"):
                    continue
                candidate = (
                    (volume / entry.lstrip("/")).resolve()
                    if entry.startswith("/")
                    else (path.parent / entry).resolve())
                if not is_within(candidate, volume.resolve()):
                    raise RuntimeError(
                        "REFUSING playlist entry outside the selected device: "
                        f"{entry}")
                candidates.append(candidate)
        for source in candidates:
            check_cancel()
            if source in seen or not is_audio(source) or not source.is_file():
                continue
            seen.add(source)
            ordered.append(source)

    artist_dir = destination / "Unknown Artist"
    if artist_dir.is_symlink():
        raise RuntimeError('Device import destination redirects outside its media folder')
    artist_dir.mkdir(parents=True, exist_ok=True)
    canonical_artist = artist_dir.resolve(strict=True)
    artist_identity = artist_dir.stat()
    def check_destination():
        current = artist_dir.lstat()
        if (not stat.S_ISDIR(current.st_mode)
                or (current.st_dev, current.st_ino) != (artist_identity.st_dev, artist_identity.st_ino)
                or artist_dir.resolve(strict=True) != canonical_artist):
            raise RuntimeError('Device import destination changed during capture')
    copied: list[Path] = []
    for source in ordered:
        check_cancel()
        # Capture/hash the selected source once. The captured inode itself is
        # published, so no second device read or extra audio copy is needed.
        with tempfile.TemporaryDirectory(prefix='.soundbox-import-', dir=artist_dir) as directory:
            with acquire_source(SourceContract(source), Path(directory), should_cancel=should_cancel) as captured:
                suffix = hashlib.sha1(os.fsencode(source)).hexdigest()[:6]
                synced = False
                for attempt in range(10000):
                    check_cancel()
                    check_destination()
                    token = '' if attempt == 0 else '_' + suffix + (f'-{attempt}' if attempt > 1 else '')
                    extension = source.suffix.lower()
                    room = 255 - len(os.fsencode(token + extension))
                    stem = os.fsencode(sanitize_component(source.stem))[:room].decode('utf-8', errors='ignore').rstrip(' .-_') or '_'
                    target = artist_dir / (stem + token + extension)
                    if target.exists() or target.is_symlink():
                        if _same_import_payload(target, captured.size, captured.sha256,
                                                should_cancel=should_cancel):
                            check_cancel()
                            copied.append(target)
                            break
                        continue
                    if not synced:
                        with captured.path.open('rb') as handle:
                            os.fsync(handle.fileno())
                        synced = True
                    check_cancel()
                    check_destination()
                    try:
                        # RENAME_EXCL refuses a same-name race, including a
                        # symlink or unrelated equal-sized file. Never replace.
                        exclusive_move(captured.path, target)
                    except FileExistsError:
                        continue
                    sync_dir(artist_dir)
                    copied.append(target)
                    break
                else:
                    raise RuntimeError('Too many occupied names for the selected device import')
    return copied


def _same_import_payload(path: Path, size: int, digest: str, *, should_cancel=lambda: False) -> bool:
    """Exact, read-only reuse of an existing Mac-side import, never size alone."""
    return _payload_digest(path, size, should_cancel=should_cancel) == digest


def _payload_digest(path: Path, size: int, *, should_cancel=lambda: False) -> str | None:
    """Hash one regular file against stable before/opened/closed/after epochs.

    Used for local import reuse and explicit relink ambiguity checks. This
    observation grants no native registration or device ownership authority.
    """
    from .operation_control import checkpoint
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_size != size:
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as stream:
            opened = os.fstat(stream.fileno())
            actual = hashlib.sha256()
            read = 0
            while read <= size:
                checkpoint()
                if should_cancel():
                    raise RuntimeError('Device import cancelled')
                block = stream.read(min(1024 * 1024, size + 1 - read))
                if not block:
                    break
                actual.update(block)
                read += len(block)
            closed = os.fstat(stream.fileno())
        after = path.lstat()
        def epoch(value):
            return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns
        if (read == size and epoch(before) == epoch(opened) == epoch(closed) == epoch(after)
                and stat.S_ISREG(after.st_mode)):
            return actual.hexdigest()
    except FileNotFoundError:
        pass
    return None


def duration_seconds(path: Path) -> int:
    """Read container duration without decoding or modifying the source.

    libsndfile is the cheap first path for WAV/AIFF/FLAC and the formats it can
    identify. Mutagen supplies container metadata for ALAC/AAC MP4 files (and
    is also a safe fallback for another supported header libsndfile rejects).
    """
    duration = 0.0
    try:
        import soundfile as sf
        duration = float(sf.info(str(path)).duration or 0.0)
    except Exception:  # noqa: BLE001 - fallback handles unsupported containers
        pass
    if not math.isfinite(duration) or duration <= 0:
        try:
            import mutagen
            audio = mutagen.File(path)
            info = getattr(audio, "info", None)
            duration = float(getattr(info, "length", 0.0) or 0.0)
        except Exception:  # noqa: BLE001 - an unreadable file stays unknown
            duration = 0.0
    return int(duration) if math.isfinite(duration) and duration > 0 else 0


def probe(path: Path) -> dict:
    """Build the library.json record for a file: path + import date + what
    metadata we can read cheaply (container duration and size). Never raises;
    an actually unreadable header simply keeps an unknown duration."""
    secs = duration_seconds(path)
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    record = {"path": str(path), "added": date.today().isoformat(),
              "added_ts": time.time(),  # newest-added sorts to the top
              "time": secs, "size": size}
    bookmark = file_locations.create_bookmark(path)
    if bookmark:
        record[file_locations.BOOKMARK_KEY] = bookmark
    return record


@dataclass(frozen=True)
class ProbeObservation:
    """Transient file freshness; optional explicit-import audio digest, no writer authority."""
    path: Path
    canonical: Path
    epoch: tuple
    record: dict

    def current(self) -> bool:
        try:
            return self.path.resolve(strict=True)==self.canonical and file_locations.file_epoch(self.path)==self.epoch
        except OSError:
            return False


def _observe_record(path: Path, read: Callable[[Path], dict]) -> ProbeObservation | None:
    try:
        canonical=path.resolve(strict=True);epoch=file_locations.file_epoch(path)
        observed=ProbeObservation(path,canonical,epoch,dict(read(path)))
        return observed if observed.current() else None
    except OSError:
        return None


def observe_probe(path: Path) -> ProbeObservation | None:
    """Keep header and bookmark reads on one observed regular file."""
    return _observe_record(path,probe)


def observe_import(path: Path, *, should_cancel=lambda: False) -> ProbeObservation | None:
    """Capture an explicitly imported recording for later exact-byte relinking.

    Run in the selected import worker, never startup/header-only repair. Header,
    bookmark and full digest must describe the same still-current regular file.
    """
    observed = observe_probe(path)
    if observed is None:
        return None
    try:
        digest = _payload_digest(path, observed.epoch[2], should_cancel=should_cancel)
        if digest is not None and observed.current():
            return ProbeObservation(observed.path, observed.canonical, observed.epoch,
                                    {**observed.record, AUDIO_SHA256_KEY: digest})
    except OSError:
        pass
    return None


def make_track(tid: str, rec: dict) -> Track:
    """An imported file as a first-class Track. No BPM/key (rekordbox never
    analyzed it) — the `imported` flag exempts it from the hide-untracked
    sweep, which keys on exactly that absence."""
    p = Path(str(rec.get("path", "")))
    added = str(rec.get("added", ""))
    # Prefer the full import timestamp; older records (date only) fall back to
    # that date at midnight so they still sort by day.
    ts = float(rec.get("added_ts", 0) or 0)
    if not ts and added:
        try:
            ts = datetime.strptime(added[:10], "%Y-%m-%d").timestamp()
        except ValueError:
            ts = 0.0
    return Track(tid, p.stem, "", "file://localhost" + quote(str(p)),
                 total_time=int(rec.get("time", 0) or 0),
                 date_added=added,
                 added_ts=ts,
                 size=int(rec.get("size", 0) or 0),
                 imported=True)


def needs_metadata(rec: dict) -> bool:
    return not (type(rec.get('time')) is int and rec['time']>0
                and type(rec.get('size')) is int and rec['size']>0)


def refresh_metadata(imported: dict) -> int:
    """Backfill missing duration/size in existing imported records in place.

    Older ALAC/AAC records have ``time: 0`` because the original probe used
    only libsndfile. Read headers only for missing values; source audio remains
    byte-identical. Returns the number of records changed so the app can persist
    the repair once.
    """
    changed = 0
    for rec in imported.values():
        # Complete typed metadata needs no repair. This former health stat
        # produced no observation or source proof, including for missing files.
        if not needs_metadata(rec):
            continue
        path = Path(str(rec.get("path", "")))
        if not path.is_file():
            continue
        need_time=int(rec.get('time',0) or 0)<=0
        need_size=int(rec.get('size',0) or 0)<=0
        if not need_time and not need_size:continue
        def read(candidate):
            fields={}
            if need_time:
                secs=duration_seconds(candidate)
                if secs>0:fields['time']=secs
            if need_size:
                try:size=candidate.stat().st_size
                except OSError:size=0
                if size>0:fields['size']=size
            return fields
        # Stage missing fields together. A replaced file must not leave an old
        # duration paired with a new size and then look permanently complete.
        observed=_observe_record(path,read)
        if observed is not None and observed.record:
            rec.update(observed.record)
            changed += 1
    return changed


def inject(lib: Library, imported: dict, *, repair_missing=True) -> int:
    """Merge the imported tracks into a (re)loaded Library. Idempotent — safe
    to call after every rekordbox refresh. Missing legacy metadata is repaired
    from read-only source headers before Track rows are built."""
    # A removed native song must not be resurrected as a local Collection row.
    # Keep its original record/drafts in durable state for recovery, not display.
    available = {tid:rec for tid,rec in imported.items() if tid not in lib.source_binding_issues}
    changed = refresh_metadata(available) if repair_missing else 0
    for tid, rec in available.items():
        existing = lib.tracks_by_id.get(tid)
        # A verified native identity projection must retain source BPM/grid/cues.
        # The import record remains migration/curation input, not a replacement.
        if existing is not None and existing.source_native_id and not existing.imported:
            # Acquiring a native ID is not a new import into SoundBox. Keep
            # the original local add-time without replacing native music data.
            if rec.get('added_ts'):existing.added_ts=float(rec['added_ts'])
            continue
        lib.tracks_by_id[tid] = make_track(tid, rec)
    return changed


# ---- Fix Links: relocate imported files the user moved on disk ----

def missing(imported: dict) -> dict:
    """The imported records whose file is gone from its recorded path."""
    return {tid: rec for tid, rec in imported.items()
            if not Path(str(rec.get("path", ""))).is_file()}


def search_roots(imported: dict) -> list[Path]:
    """Where to look for moved files: the nearest still-existing ancestor of
    each imported file's old location (a move into a subfolder or sibling
    folder lands under it). Deduped; roots inside another root are dropped."""
    nearest: set[Path] = set()
    for rec in imported.values():
        for anc in Path(str(rec.get("path", ""))).parents:
            if anc.is_dir():
                nearest.add(anc)
                break
    out: list[Path] = []
    for r in sorted(nearest, key=lambda p: len(p.parts)):
        if not any(o == r or o in r.parents for o in out):
            out.append(r)
    return out


def _index(roots: list[Path], cap: int = 200_000):
    """One walk per root: audio files by lowercase name and by (size, ext).
    Prune hidden directories and bound all visited entries, not only audio."""
    from .operation_control import checkpoint

    by_name: dict[str, list[Path]] = {}
    by_size: dict[tuple[int, str], list[Path]] = {}
    seen = 0
    for root in roots:
        pending = [root]
        while pending:
            directory = pending.pop()
            try:
                with os.scandir(directory) as entries:
                    for entry in entries:
                        checkpoint()
                        if seen >= cap:
                            return by_name, by_size, False
                        seen += 1
                        if entry.name.startswith('.'):
                            continue
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                pending.append(Path(entry.path))
                                continue
                            p = Path(entry.path)
                            if not is_audio(p) or not entry.is_file(follow_symlinks=False):
                                continue
                            by_name.setdefault(p.name.lower(), []).append(p)
                            by_size.setdefault((entry.stat(follow_symlinks=False).st_size, p.suffix.lower()), []).append(p)
                        except OSError:
                            return by_name, by_size, False
            except OSError:
                return by_name, by_size, False
    return by_name, by_size, True


def find_moved(lost: dict, roots: list[Path]) -> RelinkSearch:
    """Relocate only against a previously recorded independent audio digest.

    A complete walk may suggest an exact original name and positive saved size
    (and duration when known). A suggestion never becomes an identity witness.
    No candidate is selected from a capped or unreadable search. This explicit
    search does not backfill missing hashes from the very candidate in question.
    """
    by_name, by_size, complete = _index([Path(r) for r in roots])
    found = RelinkSearch(complete=complete)
    if not complete:return found
    def live(candidates):
        result = []
        for candidate in candidates:
            try:
                result.append((candidate,relink_file_epoch(candidate)))
            except OSError:
                # A candidate disappearing/unreadable after indexing also makes
                # the supposedly unique search incomplete.
                found.complete=False
        return result
    for tid, rec in lost.items():
        old = Path(str(rec.get("path", "")))
        size = int(rec.get("size", 0) or 0)
        named = live(by_name.get(old.name.lower(), []))
        named = [(path,epoch) for path,epoch in named if size<=0 or epoch[2]==size]
        duration=int(rec.get('time',0) or 0)
        def duration_matches(path):return duration<=0 or duration_seconds(path)==duration
        digest=rec.get(AUDIO_SHA256_KEY)
        if (type(digest) is not str or len(digest)!=64
                or any(char not in '0123456789abcdef' for char in digest)):
            suggestions=[path for path,_epoch in named if size>0 and duration_matches(path)]
            if len(suggestions)==1:found.suggestions[tid]=suggestions[0]
            continue
        candidates=dict(named)
        if size>0:
            candidates.update((path,epoch) for path,epoch in live(by_size.get((size,old.suffix.lower()),[]))
                              if epoch[2]==size)
        matches=[]
        for path,epoch in candidates.items():
            try:
                if not duration_matches(path):continue
                actual=_payload_digest(path,epoch[2])
                if actual is None or relink_file_epoch(path)!=epoch:found.complete=False
                elif actual==digest:matches.append((path,epoch))
            except OSError:
                found.complete=False
        if matches:
            path,epoch=min(matches,key=lambda item:(len(item[0].parts),str(item[0])))
            found[tid]=path;found.proofs[tid]=epoch
    if not found.complete:
        found.clear();found.proofs.clear();found.suggestions.clear()
    return found

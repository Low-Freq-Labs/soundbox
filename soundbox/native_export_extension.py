"""Prepare native successor generations from an admitted virtual predecessor.

Preparation has no device publication authority. A successor binds only after
its predecessor's successful joined result; the ordinary writer still performs
fresh mount, source-separation, native and artwork predecessor checks.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import tempfile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .stock_ipod import StockIpodSyncPlan

from . import manifest
from .stock_ipod_capture import StockIpodNativeCapture
from .stock_ipod_shadow import StockIpodShadow
from .stock_artwork import (StockArtworkPlanningBaseline, render_incremental_stock_artwork,
                            render_stock_artwork)
from .operation_control import checkpoint


def _digest(value):
    return hashlib.sha256(value).hexdigest()


def _source(library):
    return str(library.source), library.source_kind, library.source_library_id


def _playlist(row, key):
    from .library import Playlist
    pid = str(row.get('pid') or '')
    ordinary = pid or 'cust:' + row['name']
    return Playlist(row['name'], list(row.get('folder_path', ())), list(row.get('tracks', ())),
        pid=pid, export_key=key if key != ordinary else '', export_folder_path=row.get('export_folder_path'))


def _union(base, additions, *, playlist_order=None):
    order = base.extension_playlist_order if playlist_order is None else playlist_order
    keys = base.shadow_playlists if order is None else order
    rows = {key: _playlist(base.shadow_playlists[key], key) for key in keys
            if key in base.shadow_playlists}
    changed = False
    for playlist in additions:
        checkpoint()
        key = manifest.playlist_key(playlist)
        captured = replace(playlist, keys=list(playlist.effective_keys), added_keys=[], folder_path=list(playlist.folder_path))
        previous = rows.get(key)
        if previous != captured:
            rows[key] = captured
            changed = True
    if order is not None:
        ordered = dict.fromkeys((*order, *rows))
        return tuple(rows[key] for key in ordered if key in rows), changed
    return tuple(rows.values()), changed


@dataclass(frozen=True)
class StockPlanningBaseline:
    predecessor: StockIpodSyncPlan
    native: StockIpodNativeCapture
    shadow: StockIpodShadow
    memberships: dict
    known_dbids: dict
    artwork: StockArtworkPlanningBaseline | None

    def require(self, target, library):
        from .stock_ipod import StockIpodError
        observed = target.stat()
        if ((observed.st_dev, observed.st_ino) != self.predecessor.target_mount_identity
                or target != self.predecessor.target or _source(library) != self.predecessor.extension_source
                or self.predecessor.extension_context is not None):
            raise StockIpodError('Native successor lost its exact admitted predecessor or source')

    def render_artwork(self, tracks, prepared, cache, native_references):
        if self.artwork is not None:
            return render_incremental_stock_artwork(tracks, prepared,
                existing_artwork_dir=self.predecessor.target / 'iPod_Control/Artwork',
                known_artwork=self.shadow.artwork,
                expected_artwork_database=self.native.artwork_database,
                native_references=native_references, planning_baseline=self.artwork)
        # A predecessor with no ArtworkDB has no pixels to observe. Fresh local
        # rendering starts from an empty metadata directory, not a fake device.
        with tempfile.TemporaryDirectory(prefix='soundbox-successor-artwork-') as directory:
            return render_stock_artwork(tracks, prepared, cache=cache,
                existing_artwork_dir=directory, native_references=native_references)

    def artwork_before(self, relative):
        from .stock_ipod import StockArtworkBefore
        if relative.as_posix() == 'iPod_Control/Artwork/ArtworkDB' and self.native.artwork_database is not None:
            return StockArtworkBefore(relative, len(self.native.artwork_database), self.native.artwork_database_sha256)
        return None


def _require_source(base, library):
    from .stock_ipod import StockIpodError
    if base.extension_source != _source(library) or base.catalog_only:
        raise StockIpodError('A native successor requires the admitted export source, not an order/delete plan')
    if base.extension_context is not None:
        raise StockIpodError('Bind the predecessor before extending its successor')
    for identity, expected in base.extension_track_bindings.items():
        track = library.tracks_by_id.get(identity)
        if track is None or (track.native_id, track.source_uuid, str(track.path), str(track.native_path)) != expected:
            raise StockIpodError('An admitted native source song identity changed before extension')


def _require_retained_metadata(base, library, playlists, *, artists, titles, display_rows):
    from pathlib import Path
    from .stock_ipod import StockIpodError, _effective_track_metadata, _parse_int
    checked = set()
    for playlist in playlists:
        for track in library.resolve(playlist):
            if track.track_id in checked or track.track_id not in base.extension_track_sources:
                continue
            if display_rows is not None and track.track_id not in display_rows:
                continue  # This old row remains B's frozen captured intention.
            checked.add(track.track_id)
            source = Path(base.extension_track_sources[track.track_id])
            before = base.extension_alias_values.get(source)
            if before is None:
                continue
            title, artist = _effective_track_metadata(track, source, derive_artists=True,
                artist_overrides=artists, title_overrides=titles, library=library, display_rows=display_rows)
            values = (tuple(display_rows[track.track_id].items()) if display_rows is not None
                and track.track_id in display_rows else (('title', title), ('artist', artist),
                ('genre', track.genre or ''), ('year', _parse_int(track.year)), ('bpm', _parse_int(track.bpm))))
            if before[1] != values:
                raise StockIpodError('Admitted song metadata changed; finish this session and Sync its newer selection')


def _baseline(base, library, full_selected):
    from .stock_ipod import StockIpodError
    _require_source(base, library)
    art = base.rendered_artwork
    artwork_bytes = art.artwork_db if art is not None else base.partial_artwork_database
    native = StockIpodNativeCapture(base.target, base.rendered_database, _digest(base.rendered_database),
        artwork_bytes, _digest(artwork_bytes) if artwork_bytes is not None else '', None, True)
    files = ({item.relative_path.name: (item.size, 0) for item in art.ithmb_files} if art is not None else
             {name: (row['size'], row['mtime_ns']) for name, row in
              (base.partial_shadow_before.ithmb if base.partial_shadow_before is not None else {}).items()})
    if artwork_bytes and not files:
        from .stock_artwork import parse_stock_artwork_slots
        if parse_stock_artwork_slots(artwork_bytes):
            raise StockIpodError('The predecessor did not retain its artwork file-size model')
    shadow = StockIpodShadow(base.identity_key, base.model_number, base.serial_number,
        0, '', native.database_sha256, native.artwork_database_sha256,
        {name: dict(size=size, mtime_ns=mtime) for name, (size, mtime) in files.items()},
        base.shadow_sources, base.shadow_artwork, base.shadow_playlists)
    sources = dict(base.extension_track_sources)
    for source, row in base.shadow_sources.items():
        if row.get('track_id'):
            sources.setdefault(str(row['track_id']), source)
    by_source = {source: int(row['dbid']) for source, row in base.shadow_sources.items()}
    by_source.update(base.source_device_dbids)
    known = {identity: by_source[source] for identity, source in sources.items() if source in by_source}
    memberships = {manifest.playlist_key(p): tuple(p.effective_keys) for p in full_selected}
    return StockPlanningBaseline(base, native, shadow, memberships, known,
        StockArtworkPlanningBaseline(artwork_bytes, files) if artwork_bytes else None)


def extend_stock_export(base, library, playlists, *, titles=None, artists=None, art_cache=None,
                        stock_art_cache=None, display_rows=None, playlist_names=None,
                        media_payloads=None, rockbox_media_cache=None, _playlist_order=None, skipped=None):
    """Prepare only added source DTOs, rebuilding final union catalogs locally.

    Returns None for an identical addition. The returned StockIpodSyncPlan is
    deliberately uncommittable until bind_stock_successor acknowledges B.
    """
    from .stock_ipod import StockIpodError, plan_stock_ipod_sync, _effective_track_metadata, _parse_int
    from .ipod_export_metadata import freeze_display_rows
    _require_source(base, library)
    display_rows = freeze_display_rows(library, display_rows, titles=titles, artists=artists)
    _require_retained_metadata(base, library, playlists, artists=artists, titles=titles, display_rows=display_rows)
    full_selected, changed = _union(base, playlists, playlist_order=_playlist_order)
    if not changed:
        return None
    baseline = _baseline(base, library, full_selected)
    known_ids = set(base.extension_track_sources)
    known_ids.update(baseline.known_dbids)
    # A newly selected logical alias may name an already admitted physical
    # source. Compare its captured metadata and prepared cover proof, then
    # reuse the exact B DBID. Never reacquire the old audio or silently retarget
    # B's source row to a newly allocated duplicate native record.
    display_rows = freeze_display_rows(library, display_rows, titles=titles, artists=artists)
    alias_sources = {}
    known = dict(baseline.known_dbids)
    from pathlib import Path
    for playlist in full_selected:
        for track in library.resolve(playlist):
            if track.track_id in known_ids:
                continue
            source = track.path.resolve(strict=False)
            before = base.extension_alias_values.get(source)
            dbid = base.source_device_dbids.get(str(source))
            if before is None:
                continue
            title, artist = _effective_track_metadata(track, source, derive_artists=True,
                artist_overrides=artists, title_overrides=titles, library=library, display_rows=display_rows)
            values = (tuple(display_rows[track.track_id].items()) if display_rows is not None
                and track.track_id in display_rows else (('title', title), ('artist', artist),
                ('genre', track.genre or ''), ('year', _parse_int(track.year)), ('bpm', _parse_int(track.bpm))))
            image = art_cache.image_path(track.track_id) if art_cache is not None else None
            image_key = str(Path(image).resolve()) if image is not None else ''
            same_art = image_key == before[2]
            prepared_before = base.partial_artwork_prepared.get(dbid)
            if image is not None and prepared_before is not None and stock_art_cache is not None:
                same_art = stock_art_cache.prepare(image).source_sha256 == prepared_before.source_sha256
            if before[1] != values or not same_art:
                raise StockIpodError('An added source alias conflicts with admitted metadata or artwork')
            known_ids.add(track.track_id)
            if dbid is not None:
                known[track.track_id] = dbid
            alias_sources[track.track_id] = str(source)
    baseline = replace(baseline, known_dbids=known)
    delta = [replace(p, keys=[identity for identity in p.effective_keys if identity not in known_ids], added_keys=[])
             for p in full_selected]
    names = tuple(playlist_names) if playlist_names is not None else tuple(p.name for p in full_selected)
    if len(names) != len(full_selected):
        raise StockIpodError('Successor native playlist names do not match the union')
    plan = plan_stock_ipod_sync(library, delta, base.target,
        model_number=base.model_number, filesystem=base.filesystem,
        firewire_guid=base.stock_format.firewire_guid if base.stock_format is not None else '',
        derive_artists=True, title_overrides=titles, artist_overrides=artists,
        art_cache=art_cache, stock_art_cache=stock_art_cache or base.partial_artwork_cache,
        identity_key=base.identity_key, serial_number=base.serial_number,
        shadow_store=base.shadow_store, playlist_names=names,
        allow_dual_boot=base.dual_boot, defer_cleanup=base.defer_cleanup,
        media_payloads=media_payloads, rockbox_media_cache=rockbox_media_cache or base.rockbox_media_cache,
        display_rows=display_rows, _planning_baseline=baseline, skipped=skipped)
    rows = dict(plan.shadow_playlists)
    for playlist, name in zip(full_selected, names, strict=True):
        key = manifest.playlist_key(playlist)
        row = manifest.entry_for(playlist, getattr(library, 'hidden_ids', frozenset()),
                                 getattr(library, 'removed_by_playlist', None))
        row['device_name'] = name
        pending = base.shadow_playlists.get(key, {}).get('partial_export_receipts')
        if pending:
            row['partial_export_receipts'] = pending
        rows[key] = row
    track_sources = {**base.extension_track_sources, **plan.extension_track_sources, **alias_sources}
    return replace(plan, source_device_paths={**base.source_device_paths, **plan.source_device_paths},
        source_device_dbids={**base.source_device_dbids, **plan.source_device_dbids},
        extension_track_sources=track_sources,
        extension_alias_values={**base.extension_alias_values, **plan.extension_alias_values},
        extension_track_bindings={**base.extension_track_bindings, **plan.extension_track_bindings,
            **{identity: (track.native_id, track.source_uuid, str(track.path), str(track.native_path))
               for identity in alias_sources if (track := library.tracks_by_id.get(identity)) is not None}},
        shadow_playlists=rows,
        extension_playlist_order=tuple(manifest.playlist_key(playlist) for playlist in full_selected),
        partial_requested_playlist_keys=tuple(manifest.playlist_key(playlist) for playlist in playlists),
        source_track_count=len(track_sources), reused_track_count=len(set(base.source_device_dbids.values())),
        partial_artwork_prepared={**base.partial_artwork_prepared, **plan.partial_artwork_prepared},
        source_guard_paths=tuple(dict.fromkeys((*base.source_guard_paths, *plan.source_guard_paths))))


def bind_stock_successor(plan, predecessor_result):
    """Bind virtual B file epochs from its actual durable shadow/readback result."""
    from .stock_ipod import StockIpodError
    baseline = plan.extension_context
    if not isinstance(baseline, StockPlanningBaseline):
        raise StockIpodError('The native plan is not an unbound prepared successor')
    base = baseline.predecessor
    if (getattr(predecessor_result, 'cancelled', False)
            or predecessor_result.committed_plan is not base
            or predecessor_result.database_sha256 != baseline.native.database_sha256):
        raise StockIpodError('The predecessor did not publish the complete prepared generation')
    shadow = base.shadow_store.load(base.identity_key) if base.shadow_store is not None and base.identity_key else None
    if shadow is not None and (shadow.database_sha256 != baseline.native.database_sha256
            or shadow.artwork_database_sha256 != baseline.native.artwork_database_sha256):
        raise StockIpodError('The predecessor shadow no longer binds its exact catalogs')
    artwork = plan.rendered_artwork
    if artwork is not None and artwork.incremental:
        files = []
        for item in artwork.ithmb_files:
            expected = baseline.artwork.files.get(item.relative_path.name) if baseline.artwork is not None else None
            if expected is None:
                files.append(item)
                continue
            row = (shadow.ithmb if shadow is not None else predecessor_result.committed_ithmb).get(item.relative_path.name)
            if row is None:
                entity = next((entity for entity in predecessor_result.artwork_entities
                    if entity.relative_path == item.relative_path), None)
                if entity is not None:
                    row = dict(size=entity.size, mtime_ns=entity.epoch[3])
            if row is None or row.get('size') != expected[0]:
                raise StockIpodError('Actual predecessor artwork epochs are required before successor publication')
            files.append(replace(item, before_size=row['size'], before_mtime_ns=row['mtime_ns'], before_exists=True))
        artwork = replace(artwork, ithmb_files=tuple(files))
    return replace(plan, rendered_artwork=artwork, extension_context=None,
        partial_shadow_before=shadow or baseline.shadow)


def extend_dual_export(base, library, playlists, *, titles=None, artists=None, art_cache=None,
                       stock_art_cache=None, rockbox_art_cache=None, display_rows=None, cloud_reads=None,
                       skipped=None):
    """Prepare a composite successor from B's admitted bytes and only new DTOs."""
    import json
    import math
    from pathlib import Path
    from . import dual_ipod as dual, sync, playlists as m3u, artencode
    from .playlist_names import numbered_playlist_names
    from .ipod_export_metadata import freeze_display_rows

    if base.catalog_only or base.stock.extension_context is not None:
        raise dual.DualIpodError('A composite successor requires a bound export predecessor')
    _require_source(base.stock, library)
    display_rows = freeze_display_rows(library, display_rows, titles=titles, artists=artists)
    _require_retained_metadata(base.stock, library, playlists, artists=artists, titles=titles, display_rows=display_rows)
    previous = json.loads(base.manifest_payload)
    order = tuple(previous['playlist_order'])
    if len(set(order)) != len(order) or set(order) != set(previous['playlists']):
        raise dual.DualIpodError('The captured composite playlist order is incomplete')
    native_order = base.stock.extension_playlist_order
    if native_order is not None and tuple(key for key in native_order if key in previous['playlists']) != order:
        raise dual.DualIpodError('The captured native and composite playlist orders disagree')
    full, changed = _union(base.stock, playlists, playlist_order=order)
    if not changed:
        return None
    known_sources = dict(base.partial_track_sources)
    by_source = {row['source']: (path, row) for path, row in previous['files'].items()
                 if row.get('kind') in {'shared-stock-media', 'rockbox-media'}}
    # B may contain identities omitted from stock playback but admitted to Rockbox.
    known_ids = set(known_sources)
    delta = [replace(p, keys=[key for key in p.effective_keys if key not in known_ids], added_keys=[])
             for p in full]
    effective_delta, missing, unsupported = dual._filtered_playlists(library, delta, source_presence={})
    if skipped is not None:
        skipped.collect(library, missing, unsupported, display_rows)
    admitted = {key for p in effective_delta for key in p.keys}
    effective = [replace(p, keys=[key for key in p.effective_keys if key in known_ids or key in admitted], added_keys=[])
                 for p in full]
    display = freeze_display_rows(library, display_rows, titles=titles, artists=artists)
    existing_files = {path: {**row, 'kind': 'track'} for path, row in previous['files'].items()
                      if row.get('kind') in {'shared-stock-media', 'rockbox-media'}}
    new_files, _ = sync.plan(library, effective_delta, base.target, title_overrides=titles,
                            artist_overrides=artists, display_rows=display, existing_files=existing_files)
    cache = base.rockbox_media_cache
    if cache is None:
        raise dual.DualIpodError('The admitted composite media service is unavailable')
    new_media = {}
    source_tracks = {}
    source_displays = {}
    proposed_paths = {}
    from .cloud_export import prepare_cloud_reads
    for path, item in new_files.items():
        checkpoint()
        source = item.canonical_source.resolve(strict=True)
        if str(source) in by_source:
            old = by_source[str(source)][1]
            if (item.title, item.artist) != (old['title'], old['artist']):
                raise dual.DualIpodError('An added source alias conflicts with admitted metadata')
        else:
            proposed_paths[source] = path
        source_tracks[source] = library.tracks_by_id[item.track_id]
        source_displays[source] = (item.title, item.artist)
    rejected = set()
    with prepare_cloud_reads(cloud_reads, proposed_paths, cache, source_displays) as ordered:
        for source in ordered(proposed_paths):
            checkpoint()
            title, artist = source_displays[source]
            try:
                if skipped is not None and cloud_reads is not None and cloud_reads.unavailable(source):
                    rejected.add(source)
                else:
                    new_media[source] = cache.plan_from_committed(source, title=title, artist=artist, committed=None)
            except (dual.UnreadableAudio, FileNotFoundError) as exc:
                if skipped is None or (isinstance(exc, FileNotFoundError) and exc.filename != str(source)):
                    raise
                rejected.add(source)
    if skipped is not None and rejected:
        effective_delta = skipped.filter(library, effective_delta, rejected, display)
        effective = skipped.filter(library, effective, rejected, display)
    new_media = {source: new_media[source] for source in proposed_paths if source not in rejected}
    for playlist in effective_delta:
        for track in library.resolve(playlist):
            known_sources[track.track_id] = str(track.path.resolve(strict=True))
    names = dual._device_playlist_names(list(effective))
    native_names = tuple(numbered_playlist_names(names))
    stock = extend_stock_export(base.stock, library, effective if skipped is not None else full, titles=titles, artists=artists,
        art_cache=art_cache, stock_art_cache=stock_art_cache, display_rows=display,
        playlist_names=native_names, media_payloads=new_media, rockbox_media_cache=cache,
        _playlist_order=tuple(manifest.playlist_key(playlist) for playlist in full))
    if stock is None:
        if skipped is not None and (missing or unsupported or rejected):
            return None
        raise dual.DualIpodError('Composite successor membership did not bind its stock plan')
    requested_keys = tuple(manifest.playlist_key(playlist) for playlist in playlists)
    stock = replace(stock, partial_requested_playlist_keys=requested_keys)
    files = {path: dict(row) for path, row in previous['files'].items() if row.get('kind') != 'playlist'}
    copies = []
    for source, media in new_media.items():
        stock_path = stock.source_device_paths.get(str(source))
        path = stock_path or proposed_paths[source]
        title, artist = source_displays[source]
        row = dict(kind='shared-stock-media' if stock_path else 'rockbox-media', owned=True,
                   source=str(source), title=title, artist=artist, size=media.payload_size,
                   sha256=media.payload_sha256, source_size=media.source_size,
                   source_mtime_ns=media.source_mtime_ns, source_ctime_ns=media.source_ctime_ns,
                   source_sha256_verified=media.source_sha256_verified, media_profile=media.profile,
                   transformed=media.transformed, removed_images=media.removed_images, playlists=[])
        if media.source_sha256_verified:
            row['source_sha256'] = media.source_sha256
        if stock_path:
            row['dbid'] = stock.source_device_dbids[str(source)]
        else:
            duration = getattr(source_tracks[source], 'total_time', None)
            if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration > 0 and math.isfinite(duration * 1000):
                row['length_ms'] = round(duration * 1000)
            copies.append(dual.DualFileCopy(media.source, Path(path.lstrip('/')), media.payload_size,
                                           media.payload_sha256, 'rockbox-media', media))
        files[path] = row
        by_source[str(source)] = path, row
    memberships: dict[str, set[str]] = {}
    entries: dict[int, list[m3u.M3UEntry]] = {}
    metadata = {}
    for index, playlist in enumerate(effective):
        key = manifest.playlist_key(playlist)
        entries[index] = []
        for identity in playlist.keys:
            retained_source = known_sources.get(identity)
            if retained_source not in by_source:
                continue
            path, row = by_source[retained_source]
            memberships.setdefault(path, set()).add(key)
            entries[index].append(m3u.M3UEntry(path, row['artist'], row['title']))
            if identity not in metadata:
                metadata[identity] = dual._metadata_bytes(
                    library, library.tracks_by_id[identity], row['title'], row['artist'], display)
    art_copies = []
    sides = tuple(previous.get('rockbox_artwork_sides') or artencode.ROCKBOX_COVER_SIDES)
    if art_cache is not None and rockbox_art_cache is not None:
        for source in new_media:
            track = source_tracks[source]
            image_path = art_cache.image_path(track.track_id)
            if image_path is None:
                continue
            audio_path = by_source[str(source)][0]
            for side, suffix in (*((side, f'.{side}x{side}.bmp') for side in sides),
                                  (artencode.ROCKBOX_FALLBACK_SIDE, '.bmp')):
                image = rockbox_art_cache.prepare(image_path, side=side, verify_cache=True)
                relative = Path(audio_path.lstrip('/')).with_suffix(suffix)
                path = '/' + relative.as_posix()
                if path in files:
                    raise dual.DualIpodError('Added artwork collides with admitted media')
                art_copies.append(dual.DualFileCopy(image.payload, relative, image.size, image.sha256, 'rockbox-artwork'))
                files[path] = dict(kind='rockbox-artwork', owned=True, source=str(image_path.resolve(strict=True)),
                    track_id=track.track_id, source_sha256=image.source_sha256, size=image.size, sha256=image.sha256,
                    playlists=sorted(memberships.get(audio_path, ())))
        rockbox_art_cache.flush_source_index()
    for path, row in files.items():
        if row.get('kind') in {'shared-stock-media', 'rockbox-media'}:
            row['playlists'] = sorted(memberships.get(path, ()))
        elif row.get('kind') == 'rockbox-artwork':
            retained_source = known_sources.get(str(row.get('track_id') or ''))
            if retained_source in by_source:
                row['playlists'] = sorted(memberships.get(by_source[retained_source][0], ()))
    old_writes = {item.playlist_key: item for item in base.playlists}
    writes = []
    deletes = []
    playlist_rows = {}
    for index, (playlist, name, native_name) in enumerate(zip(effective, names, native_names, strict=True)):
        key = manifest.playlist_key(playlist)
        relative = m3u.flat_playlist_path(Path('Playlists'), [], native_name)
        payload = m3u.render_m3u8(entries[index]).encode('utf-8')
        old = old_writes.get(key)
        if old is not None and old.relative_path != relative:
            deletes.append(dual.DualFileDelete(old.relative_path, len(old.payload), old.sha256, 'playlist'))
        same_path = old is not None and old.relative_path == relative
        desired = float(dual._PLAYLIST_ORDER_EPOCH + index * dual._PLAYLIST_ORDER_STEP)
        writes.append(dual.DualPlaylistWrite(relative, payload, _digest(payload), key, desired,
            not same_path or old.payload != payload,
            len(old.payload) if same_path else None, old.sha256 if same_path else None,
            old.desired_mtime if same_path else None,
            not same_path or old.payload != payload or old.desired_mtime != desired))
        files['/' + relative.as_posix()] = dict(kind='playlist', owned=True, source=key,
            size=len(payload), sha256=_digest(payload), playlists=[key])
        row = dual._composite_entry_for_effective_playlist(library, playlist,
            artist_overrides=artists, title_overrides=titles, metadata_cache=metadata, display_rows=display)
        row.update(device_name=name, native_device_name=native_name)
        playlist_rows[key] = row
    generation = base.generation + 1
    data = dict(schema=dual.DUAL_MANIFEST_SCHEMA, profile=dual.DUAL_EXPORT_PROFILE,
        generation=generation, completed_generation=generation,
        playlist_order=[manifest.playlist_key(p) for p in effective],
        rockbox_artwork_sides=list(sides), playlists=playlist_rows, files=files)
    return dual.DualIpodSyncPlan(base.target, base.target_mount_identity, stock,
        tuple(copies), tuple(art_copies), (), (), tuple(deletes), (), tuple(writes),
        tuple((*base.media_plans, *new_media.values())),
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True).encode('utf-8'),
        base.manifest_payload, base.manifest_digest,
        missing=tuple(missing), unsupported=tuple(unsupported), stock_safe_sources=len(stock.source_device_paths),
        rockbox_only_sources=sum(row.get('kind') == 'rockbox-media' for row in files.values()),
        sanitized_sources=sum(item.transformed for item in (*base.media_plans, *new_media.values())),
        generation=generation, rockbox_media_cache=cache, source_guard_paths=stock.source_guard_paths,
        partial_track_sources=known_sources, partial_requested_playlist_keys=requested_keys)


def bind_dual_successor(plan, predecessor_result):
    """Join C to the actual complete composite B receipt before ordinary CAS."""
    from .dual_ipod import DualIpodError
    baseline = plan.stock.extension_context
    if not isinstance(baseline, StockPlanningBaseline):
        raise DualIpodError('The composite plan is not an unbound prepared successor')
    refresh = getattr(predecessor_result, 'source_refresh', None)
    if refresh is not None:
        from .dual_ipod import _apply_verified_baselines
        before, after = refresh
        # Only the writer's own digest-proven timestamp refresh can replace
        # the exact virtual predecessor. Bind both catalogs and the stock plan.
        if (before.stock is not baseline.predecessor
                or before.manifest_payload != plan.manifest_payload_before
                or before.manifest_digest != plan.manifest_sha256_before
                or after.stock is not predecessor_result.stock.committed_plan
                or after.manifest_digest != predecessor_result.manifest_sha256
                or before.generation != after.generation):
            raise DualIpodError('The refreshed predecessor does not match this successor')
        updates = {new.source: new for old, new in zip(before.media_plans, after.media_plans, strict=True)
                   if new is not old}
        plan = _apply_verified_baselines(plan, updates)
        baseline = replace(baseline, predecessor=after.stock)
        plan = replace(plan, manifest_payload_before=after.manifest_payload,
                       manifest_sha256_before=after.manifest_digest,
                       stock=replace(plan.stock, extension_context=baseline))
    if (getattr(predecessor_result, 'cancelled', False)
            or predecessor_result.manifest_sha256 != plan.manifest_sha256_before):
        raise DualIpodError('The complete composite predecessor did not publish')
    stock = bind_stock_successor(plan.stock, predecessor_result.stock)
    # After readback, inherited media has the same status as a normal
    # manifest hit. Only newly planned files still require fresh copy proof.
    import json
    retained = {row['source'] for row in json.loads(plan.manifest_payload_before)['files'].values()
                if row.get('kind') in {'shared-stock-media', 'rockbox-media'}}
    media = tuple(replace(item, retained_from_manifest=True) if str(item.source) in retained else item
                  for item in plan.media_plans)
    # A queued plan precedes publication. Only its predecessor can bind those files.
    playlists = []
    for item in plan.playlists:
        if item.sha256_before is not None:
            epoch = predecessor_result.playlist_epochs.get(item.relative_path)
            if epoch is None:
                raise DualIpodError('Missing predecessor playlist identity')
            item = replace(item, epoch_before=epoch)
        playlists.append(item)
    return replace(plan, stock=stock, media_plans=media, playlists=tuple(playlists))

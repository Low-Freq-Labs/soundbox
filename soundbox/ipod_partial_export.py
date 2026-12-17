"""Pure captured-catalog projection for an explicitly cancelled iPod export.

No observation or write authority is created here. The admitted transaction
retains publication, signing, journal and readback ownership.
"""
from __future__ import annotations

from dataclasses import replace
from contextvars import copy_context
import hashlib
import io
import json
import struct

from .stock_ipod_native_preserve import (
    _chunks, _datasets, _labels, _list, _mhods, _rebuilt_dataset, _string, _u32,
)


def _dbid(row):
    return struct.unpack_from('<Q', row, 0x70)[0]


def finalization_guard(should_finalize_partial):
    """Keep authority-loss stops live while masking only explicit user Cancel."""
    from .operation_control import OperationCancelled, checkpoint
    context = copy_context()
    def require_current():
        try:
            context.run(checkpoint)
        except OperationCancelled:
            if not (should_finalize_partial and context.run(should_finalize_partial)):
                raise
    return require_current


def restore_unverified_rewrite(session, item, saved):
    """Restore a moved predecessor without overwriting a foreign replacement."""
    from .sync import _sha256
    destination = session.guard(item.relative_path)
    if destination.is_symlink() or (destination.exists()
            and (not destination.is_file() or _sha256(destination) not in
                 {item.sha256_before, item.sha256})):
        raise RuntimeError('Unverified rewrite acquired a foreign occupant; preserve recovery')
    session.atomic_copy(session.guard(saved), destination, expected_sha256=item.sha256_before)


def _requested_keys(plan, rows):
    captured = plan.partial_requested_playlist_keys
    return set(rows) if captured is None else set(captured)


def _requested_stock_dbids(plan):
    if plan.partial_requested_playlist_keys is None:
        return set(plan.source_device_dbids.values())
    identities = {identity for key in plan.partial_requested_playlist_keys
                  for identity in plan.shadow_playlists.get(key, {}).get('tracks', ())}
    sources = {plan.extension_track_sources[identity] for identity in identities
               if identity in plan.extension_track_sources}
    return {plan.source_device_dbids[source] for source in sources
            if source in plan.source_device_dbids}


def bind_partial_reference(plan, reference):
    """Retain every unfinished receipt until a verified successor retires it."""
    rows = {}
    requested = _requested_keys(plan, plan.shadow_playlists)
    for key, row in plan.shadow_playlists.items():
        if key not in requested:
            rows[key] = row
            continue
        pending = list(row.get('partial_export_receipts', ()))
        if reference not in pending:
            pending.append(reference)
        if len(pending) > 64:
            raise ValueError('Too many unfinished partial intentions; preserve their custody')
        rows[key] = dict(row, partial_export_receipts=pending)
    return replace(plan, shadow_playlists=rows)


def persist_partial_references(plan, session):
    """Attach outer composite custody to the already committed native shadow."""
    if plan.shadow_store is None or not plan.identity_key:
        return
    current = plan.shadow_store.load(plan.identity_key)
    if current is None:
        from .stock_ipod import _stock_ithmb_tokens
        from .sync import _sha256
        if _sha256(session.guard(plan.database_relative_path)) != hashlib.sha256(plan.rendered_database).hexdigest():
            raise RuntimeError('Partial composite native baseline changed before acknowledgement')
        artwork = plan.partial_artwork_database
        requested = _requested_keys(plan, plan.shadow_playlists)
        dirty = {key: dict(row, sig='partial') if key in requested else dict(row)
                 for key, row in plan.shadow_playlists.items()}
        plan.shadow_store.committed(identity_key=plan.identity_key, model=plan.model_number,
            serial_number=plan.serial_number,
            database_sha256=hashlib.sha256(plan.rendered_database).hexdigest(),
            artwork_database_sha256=hashlib.sha256(artwork).hexdigest() if artwork else '',
            ithmb=_stock_ithmb_tokens(session, artwork), sources={}, artwork={}, playlists=dirty)
        return
    if current.database_sha256 != hashlib.sha256(plan.rendered_database).hexdigest():
        raise RuntimeError('Partial composite lost its native shadow acknowledgement')
    def clean(row):
        return {key: value for key, value in row.items() if key != 'partial_export_receipts'}
    if {key: clean(row) for key, row in current.playlists.items()} != {
            key: clean(row) for key, row in plan.shadow_playlists.items()}:
        raise RuntimeError('A newer source intention owns the native shadow')
    if not plan.shadow_store.replace_if_current(current,
            replace(current, playlists=plan.shadow_playlists), same_generation=True):
        raise RuntimeError('A newer native shadow retained partial intention custody')


def acknowledge_partial_intentions(plan, session, current_playlists, catalog_path, catalog_payload):
    """A full verified retry may retire its exact earlier partial intentions."""
    prior = plan.partial_shadow_before
    if prior is None or not any(row.get('partial_export_receipts') for row in prior.playlists.values()):
        return
    if plan.shadow_store is None or not plan.identity_key:
        return
    from .transaction_outcome import retire_satisfied_partial_exports
    from .sync import _sha256
    digest = hashlib.sha256(catalog_payload).hexdigest()
    def require_current():
        session.revalidate()
        if _sha256(session.guard(catalog_path)) != digest:
            raise RuntimeError('Full retry readback changed before partial intention ACK')
        if _sha256(session.guard(plan.database_relative_path)) != hashlib.sha256(plan.rendered_database).hexdigest():
            raise RuntimeError('Full native readback changed before partial intention ACK')
    current = plan.shadow_store.load(plan.identity_key)
    if current is None or current.database_sha256 != hashlib.sha256(plan.rendered_database).hexdigest():
        raise RuntimeError('Full retry lost its durable native shadow acknowledgement')
    retired = retire_satisfied_partial_exports(session, prior.playlists, current_playlists,
        catalog_sha256=digest, require_current=require_current, native_playlists=plan.shadow_playlists)
    rows = {}
    for key, row in current.playlists.items():
        row = dict(row)
        pending = [reference for reference in row.get('partial_export_receipts', ())
                   if reference.get('directory') not in retired]
        if pending:
            row['partial_export_receipts'] = pending
        else:
            row.pop('partial_export_receipts', None)
        rows[key] = row
    if not plan.shadow_store.replace_if_current(current, replace(current, playlists=rows), same_generation=True):
        raise RuntimeError('A newer native shadow retained partial intention custody')


def _title(row):
    children, _ = _mhods(row)
    return next((_string(child) for child in children if _u32(child, 12) == 1), '')


def _items(row):
    children, offset = _mhods(row)
    items, end = _chunks(row, offset, _u32(row, 0x10))
    if end != len(row) or any(item[:4] != b'mhip' for item in items):
        raise ValueError('Unsupported native membership framing')
    return children, items


def _playlist(row, items):
    children, _ = _mhods(row)
    rewritten = []
    for position, item in enumerate(items):
        metadata, end = _mhods(item)
        if end != len(item):
            raise ValueError('Unsupported native occurrence framing')
        patched = []
        for child in metadata:
            if _u32(child, 12) == 100:
                value = bytearray(child)
                struct.pack_into('<I', value, _u32(value, 4), position)
                child = bytes(value)
            patched.append(child)
        rewritten.append(item[:_u32(item, 4)] + b''.join(patched))
    header = bytearray(row[:_u32(row, 4)])
    body = b''.join(children) + b''.join(rewritten)
    struct.pack_into('<III', header, 8, len(header) + len(body), len(children), len(items))
    return bytes(header) + body


def project_stock_catalog(before, candidate, *, unavailable, playlist_names):
    """Keep baseline tracks, filtering requested occurrences to usable DBIDs.

    Native rows and opaque children remain byte-exact. Missing original tracks
    are retained rather than pruned by a cancelled export. ID collisions refuse.
    Signing remains the caller's responsibility.
    """
    root, after = _datasets(candidate)
    _, old = _datasets(before)
    original = {_dbid(row): row for row in _list(old[1])[1]}
    full = {_dbid(row): row for row in _list(after[1])[1]}
    if len(original) != len(_list(old[1])[1]) or len(full) != len(_list(after[1])[1]):
        raise ValueError('Ambiguous native DBID during partial export')
    requested_ids = set(full) - set(unavailable)
    tracks = {identity: row for identity, row in full.items() if identity in requested_ids}
    occupied = {_u32(row, 0x10) for row in [*full.values(), *original.values()]}
    for native_datasets in (old, after):
        for kind in (4, 8):
            if kind in native_datasets:
                occupied.update(_u32(row, 0x10) for row in _list(native_datasets[kind])[1])
    next_id = max(occupied, default=0) + 1
    assigned = {_u32(row, 0x10) for row in tracks.values()}
    for identity, row in original.items():
        if identity in tracks:
            continue
        if _u32(row, 0x10) in assigned:
            if next_id > 0xffffffff:
                raise ValueError('Native track ID space exhausted during partial export')
            patched = bytearray(row)
            struct.pack_into('<I', patched, 0x10, next_id)
            row = bytes(patched)
            next_id += 1
        assigned.add(_u32(row, 0x10))
        tracks[identity] = row
    # Restored raw tracks retain native album/artist references. Reintroduce
    # only their required grouping records, translating IDs when the full
    # candidate reused the old number for a different group.
    original_rows = set(tracks) - requested_ids
    for kind, field in ((4, 0x120), (8, 0x1e0)):
        if kind not in old:
            continue
        old_groups = {_u32(row, 0x10): row for row in _list(old[kind])[1]}
        groups = _list(after[kind])[1] if kind in after else []
        def group_key(row):
            labels = _labels(row)
            return ((labels.get(200, ''), labels.get(201, '')) if kind == 4
                    else (labels.get(300, '').lower(),))
        by_key = {group_key(row): _u32(row, 0x10) for row in groups}
        remapped = {}
        for identity in original_rows:
            row = tracks[identity]
            if _u32(row, 4) < field + 4:
                continue
            prior_id = _u32(row, field)
            if not prior_id:
                continue
            original_group = old_groups.get(prior_id)
            if original_group is None:
                raise ValueError('Restored native track has an unknown group reference')
            key = group_key(original_group)
            if key not in by_key:
                if next_id > 0xffffffff:
                    raise ValueError('Native grouping ID space exhausted during partial export')
                group = bytearray(original_group)
                struct.pack_into('<I', group, 0x10, next_id)
                groups.append(bytes(group))
                by_key[key] = next_id
                next_id += 1
            remapped[prior_id] = by_key[key]
            patched = bytearray(row)
            struct.pack_into('<I', patched, field, remapped[prior_id])
            tracks[identity] = bytes(patched)
        after[kind] = _rebuilt_dataset(after.get(kind), after.get(kind, old[kind]), groups)
    ids = {_u32(row, 0x10): identity for identity, row in tracks.items()}
    if len(ids) != len(tracks):
        raise ValueError('Native track IDs collide during partial export')
    full_ids = {_u32(row, 0x10): identity for identity, row in full.items()}
    old_ids = {_u32(row, 0x10): identity for identity, row in original.items()}
    output_ids = {identity: _u32(row, 0x10) for identity, row in tracks.items()}
    def old_items(row):
        translated = []
        for item in _items(row)[1]:
            identity = old_ids.get(_u32(item, 0x18))
            if identity not in output_ids:
                raise ValueError('Original playlist lost its native song during partial export')
            patched = bytearray(item)
            struct.pack_into('<I', patched, 0x18, output_ids[identity])
            translated.append(bytes(patched))
        return translated
    target_names = set(playlist_names)
    datasets = []
    for kind, dataset in after.items():
        if kind == 1:
            datasets.append(_rebuilt_dataset(dataset, dataset, list(tracks.values())))
            continue
        if kind not in {2, 3, 5}:
            datasets.append(dataset)
            continue
        old_rows = _list(old[kind])[1] if kind in old else []
        def playlist_id(row):
            return struct.unpack_from('<Q', row, 0x1c)[0]
        old_by_id = {playlist_id(row): row for row in old_rows}
        if len(old_by_id) != len(old_rows):
            raise ValueError('Ambiguous native playlist IDs during partial export')
        candidates = _list(dataset)[1]
        selected = [row for row in candidates if kind in {2, 3} and not row[0x14]
                    and _title(row) in target_names]
        if len({_title(row) for row in selected}) != len(selected):
            raise ValueError('Requested partial playlist identity is ambiguous')
        target_ids = {playlist_id(row) for row in selected}
        rows = []
        seen = set()
        for row in candidates:
            title = _title(row)
            selected_row = playlist_id(row) in target_ids
            seen.add(playlist_id(row))
            previous = old_by_id.get(playlist_id(row))
            if (kind in {2, 3} and not row[0x14] and not selected_row
                    and previous is not None and not previous[0x14]):
                # The candidate renderer may regenerate native timestamps.
                # Keep this unrelated original row, translating only MHIP
                # track IDs through their proven native song DBIDs.
                rows.append(previous[:_mhods(previous)[1]] + b''.join(old_items(previous)))
                continue
            _, items = _items(row)
            kept = []
            for item in items:
                identity = full_ids.get(_u32(item, 0x18))
                if identity is None:
                    raise ValueError('Unknown native track in partial export')
                if selected_row and identity not in requested_ids:
                    continue
                if identity not in output_ids:
                    continue
                patched = bytearray(item)
                struct.pack_into('<I', patched, 0x18, output_ids[identity])
                kept.append(bytes(patched))
            if selected_row and not kept:
                previous = old_by_id.get(struct.unpack_from('<Q', row, 0x1c)[0])
                if previous is not None:
                    rows.append(_playlist(previous, old_items(previous)))
                continue
            if row[0x14] and title not in target_names:
                existing = {_u32(item, 0x18) for item in kept}
                old_master = next((value for value in old_rows if value[0x14]), None)
                if old_master is not None:
                    kept.extend(item for item in old_items(old_master)
                                if _u32(item, 0x18) in ids and _u32(item, 0x18) not in existing)
            rows.append(_playlist(row, kept))
        rows.extend(_playlist(row, old_items(row)) for row in old_rows
                    if playlist_id(row) not in seen and not row[0x14])
        datasets.append(_rebuilt_dataset(dataset, dataset, rows))
    output = bytearray(root + b''.join(datasets))
    struct.pack_into('<I', output, 8, len(output))
    struct.pack_into('<I', output, 0x14, len(datasets))
    return bytes(output), frozenset(requested_ids), frozenset(set(tracks) - set(full))


def partial_stock_plan(plan, original, completed_paths):
    """Narrow a frozen plan without reopening source audio or device catalogs."""
    unavailable = {item.dbid for item in plan.copies + plan.rewrites
                   if item.relative_path not in completed_paths}
    requested_dbids = _requested_stock_dbids(plan)
    if not requested_dbids - unavailable:
        return None
    requested_keys = _requested_keys(plan, plan.shadow_playlists)
    names = (plan.playlist_names if plan.partial_requested_playlist_keys is None else
             tuple(row['device_name'] for key, row in plan.shadow_playlists.items()
                   if key in requested_keys))
    rendered, usable, _restored = project_stock_catalog(original, plan.rendered_database,
        unavailable=unavailable, playlist_names=names)
    selected = requested_dbids & usable
    if not selected:
        return None
    artwork = plan.rendered_artwork
    if plan.partial_artwork_cache is not None:
        from clickwheel.ipod import get_ipod_tracks, parse_itunesdb  # type: ignore[import-untyped]
        from .stock_ipod import _existing_track_info
        from .stock_artwork import render_incremental_stock_artwork, render_stock_artwork
        from .stock_artwork_links import track_header_offsets
        # Rebuild only on Cancel, before any artwork writes. Start every old
        # song at its captured native pixel identity, including restored songs;
        # the full plan may have reused their old allocation.
        native = bytearray(rendered)
        old_offsets = track_header_offsets(original)
        for identity, (offset, header) in track_header_offsets(rendered).items():
            old_offset, old_header = old_offsets.get(identity, (0, 0))
            for at, fmt in ((0x7c, '<H'), (0x80, '<I'), (0x160, '<I')):
                width = struct.calcsize(fmt)
                if header >= at + width:
                    value = struct.unpack_from(fmt, original, old_offset + at)[0] if old_header >= at + width else 0
                    struct.pack_into(fmt, native, offset + at, value)
        rendered = bytes(native)
        tracks = [_existing_track_info(row) for row in get_ipod_tracks(parse_itunesdb(io.BytesIO(rendered)))]
        prepared = {identity: value for identity, value in plan.partial_artwork_prepared.items()
                    if identity in selected}
        options = dict(existing_artwork_dir=plan.target / 'iPod_Control/Artwork',
                       native_references=plan.partial_artwork_references)
        if plan.partial_artwork_database:
            artwork = render_incremental_stock_artwork(tracks, prepared,
                expected_artwork_database=plan.partial_artwork_database, **options)
        else:
            artwork = render_stock_artwork(tracks, prepared, cache=plan.partial_artwork_cache, **options)
        native = bytearray(rendered)
        offsets = track_header_offsets(rendered)
        for track in tracks:
            offset, header = offsets[int(track.dbid)]
            for at, fmt, value in ((0x7c, '<H', track.artwork_count),
                                    (0x80, '<I', track.artwork_size),
                                    (0x160, '<I', track.mhii_link)):
                if header >= at + struct.calcsize(fmt):
                    struct.pack_into(fmt, native, offset + at, int(value or 0))
        rendered = bytes(native)
    from .stock_ipod_signing import sign_stock_database, verified_stock_signing_context
    if struct.unpack_from('<H', original, 0x30)[0] == 1:
        if plan.stock_format is None:
            raise ValueError('Partial export lost its verified native signing context')
        rendered = sign_stock_database(rendered,
            verified_stock_signing_context(original, plan.stock_format.firewire_guid))
    # Membership filtering invalidates the supported sorted browse indexes.
    # Regenerate those indexes only on Cancel, preserving raw native headers,
    # track children, playlist identities and opaque chunks through the existing
    # production catalog renderer. Restored songs receive their already merged
    # playback observations before the shared Play Counts sidecar is consumed.
    from clickwheel.ipod import get_ipod_tracks, parse_itunesdb
    from .stock_ipod import _existing_track_info, _playlist_info, _render_database
    from .stock_ipod_format import stock_renderer_capabilities
    parsed = parse_itunesdb(io.BytesIO(rendered))
    raw_tracks = get_ipod_tracks(parsed)
    original_full_ids = {_dbid(row) for row in _list(_datasets(plan.rendered_database)[1][1])[1]}
    restored = {int(row['dbid']) for row in raw_tracks} - original_full_ids
    # Pending rewrites use their old audio row and its merged playback facts.
    restored.update(unavailable)
    merged = {int(row['dbid']): row for row in plan.partial_merged_tracks or ()}
    infos = []
    for row in raw_tracks:
        info = _existing_track_info(row)
        if int(info.dbid) in restored and int(info.dbid) in merged:
            playback = _existing_track_info(merged[int(info.dbid)])
            for field in ('play_count', 'skip_count', 'last_played', 'last_skipped', 'bookmark_time', 'rating'):
                setattr(info, field, getattr(playback, field))
        infos.append(info)
    mapping = {int(row['trackID']): int(row['dbid']) for row in raw_tracks}
    regular = [_playlist_info(row, mapping) for row in parsed.get('mhlp', ()) if not row.get('isMaster')]
    smart_raw = list(parsed.get('mhlp_smart') or ())
    master = next(row for row in parsed['mhlp'] if row.get('isMaster'))
    rendered, _ = _render_database(rendered, infos, regular,
        [_playlist_info(row, mapping) for row in smart_raw], smart_raw,
        str(master.get('Title') or 'iPod'), stock_renderer_capabilities(plan.stock_format),
        catalog_only=True, write_format=plan.stock_format)
    from .stock_ipod import _validate_rendered_artwork_references
    _validate_rendered_artwork_references(rendered, artwork)
    paths = {source: path for source, path in plan.source_device_paths.items()
             if plan.source_device_dbids.get(source) in usable}
    playlists = dict(plan.partial_shadow_before.playlists) if plan.partial_shadow_before else {}
    for key, row in plan.shadow_playlists.items():
        row = dict(row)
        # Source membership is the intended complete selection, so an empty
        # comparison signature retains Needs Sync rather than claiming parity.
        if key in requested_keys:
            row['sig'] = 'partial'
            playlists[key] = row
        else:
            playlists.setdefault(key, row)
    from .stock_artwork_links import track_header_offsets
    native_dbids = set(track_header_offsets(rendered))
    source_rows = {source: row for source, row in
                   (plan.partial_shadow_before.sources if plan.partial_shadow_before else {}).items()
                   if int(row.get('dbid') or 0) in native_dbids}
    source_rows.update({source: row for source, row in plan.shadow_sources.items()
                        if int(row.get('dbid') or 0) in usable})
    narrowed = replace(plan, rendered_database=rendered, rendered_artwork=artwork, media_deletes=(),
        copies=tuple(item for item in plan.copies if item.relative_path in completed_paths),
        rewrites=tuple(item for item in plan.rewrites if item.relative_path in completed_paths),
        artwork_delete_paths=(), source_device_paths=paths,
        source_device_dbids={source: value for source, value in plan.source_device_dbids.items()
                             if value in usable},
        shadow_sources=source_rows,
        shadow_artwork={},
        shadow_playlists=playlists, catalog_witness=None, captured_export=False)
    receipt = dict(kind='soundbox-ipod-partial-export', version=1,
        identity_key=plan.identity_key, database_before=plan.database_sha256_before,
        database_after=hashlib.sha256(rendered).hexdigest(),
        mount_identity=list(plan.target_mount_identity),
        intended_sources=plan.shadow_sources,
        intended_playlists={key: row for key, row in plan.shadow_playlists.items()
                            if key in requested_keys}, saved_dbids=sorted(selected),
        intended_dbids=sorted(requested_dbids))
    return narrowed, receipt


def partial_dual_plan(plan, completed_paths, *, committed_stock=None):
    """Project the composite manifest and both catalog views as one generation."""
    before = json.loads(plan.manifest_payload_before) if plan.manifest_payload_before else dict(files={}, playlists={})
    full = json.loads(plan.manifest_payload)
    requested_keys = _requested_keys(plan, full['playlists'])
    requested_ids = {identity for key in requested_keys
                     for identity in full['playlists'].get(key, {}).get('tracks', ())}
    stock = committed_stock
    if stock is None:
        if plan.stock.partial_database_before is None:
            raise ValueError('Partial dual export lost its captured native predecessor')
        partial = partial_stock_plan(plan.stock, plan.stock.partial_database_before, completed_paths)
        if partial is not None:
            stock = partial[0]
        else:
            stock = replace(plan.stock, rendered_database=plan.stock.partial_database_before,
                copies=(), rewrites=(), adoptions=(), rendered_artwork=None,
                media_deletes=(), artwork_delete_paths=(), play_counts_sha256_before=None,
                source_device_paths={}, source_device_dbids={}, catalog_witness=None)
    pending = {'/' + item.relative_path.as_posix() for item in plan.media_copies + plan.file_rewrites
               if item.kind == 'rockbox-media' and item.relative_path not in completed_paths}
    available = {path for path, row in full['files'].items()
                 if row.get('kind') == 'rockbox-media' and path not in pending}
    available.update(stock.source_device_paths.values())
    sources = {row['source'] for path, row in full['files'].items()
               if path in available and row.get('kind') in {'rockbox-media', 'shared-stock-media'}}
    saved_ids = {identity for identity, source in plan.partial_track_sources.items()
                 if identity in requested_ids and source in sources}
    if not saved_ids:
        return None
    files = dict(before['files'])
    playlists = dict(before['playlists'])
    writes = []
    for item in plan.playlists:
        if item.playlist_key not in requested_keys:
            continue
        row = dict(full['playlists'][item.playlist_key])
        kept = [identity for identity in row['tracks'] if identity in saved_ids]
        if not kept:
            continue
        row['tracks'] = kept
        row['sig'] = 'partial'
        row['metadata_sig'] = 'partial'
        playlists[item.playlist_key] = row
        lines = [line for line in item.payload.decode('utf-8').splitlines()
                 if line.startswith('#') or line in available]
        payload = ('\n'.join(lines) + '\n').encode('utf-8')
        digest = hashlib.sha256(payload).hexdigest()
        writes.append(replace(item, payload=payload, sha256=digest,
            changed=item.sha256_before != digest, order_changed=True))
        path = '/' + item.relative_path.as_posix()
        files[path] = dict(full['files'][path], size=len(payload), sha256=digest)
    for path, row in full['files'].items():
        if path in available:
            files[path] = row
        elif row.get('kind') == 'rockbox-artwork' and row.get('track_id') in saved_ids:
            files[path] = row
    full['files'] = files
    full['playlists'] = playlists
    full['playlist_order'] = list(dict.fromkeys([*full['playlist_order'], *before.get('playlist_order', ())]))
    full['playlist_order'] = [key for key in full['playlist_order'] if key in playlists]
    payload = json.dumps(full, ensure_ascii=False, indent=2, sort_keys=True).encode('utf-8')
    art = tuple(item for item in plan.artwork_copies
                if '/' + item.relative_path.as_posix() in files)
    narrowed = replace(plan, stock=stock, playlists=tuple(writes), manifest_payload=payload,
        artwork_copies=art, file_deletes=(), orphan_deletes=(),
        file_rewrites=tuple(item for item in plan.file_rewrites if item.relative_path in completed_paths),
        media_copies=tuple(item for item in plan.media_copies if item.relative_path in completed_paths))
    receipt = dict(kind='soundbox-dual-partial-export', version=1,
        intended_manifest_sha256=hashlib.sha256(plan.manifest_payload).hexdigest(),
        intended_playlists={key: row for key, row in json.loads(plan.manifest_payload)['playlists'].items()
                            if key in requested_keys},
        intended_files=json.loads(plan.manifest_payload)['files'],
        mount_identity=list(plan.target_mount_identity),
        manifest_after=hashlib.sha256(payload).hexdigest(),
        saved_track_ids=sorted(saved_ids), intended_track_ids=sorted(requested_ids))
    return narrowed, receipt

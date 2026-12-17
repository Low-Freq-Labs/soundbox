"""Narrow a captured composite plan to playlist titles/order and managed M3Us."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from typing import Any, TYPE_CHECKING

from .stock_ipod_capture import capture_stock_ipod_native
from .stock_playlist_order import _order, _regular, validate_order_only_payload
from .ipod_export_witness import playlist_order_witness

if TYPE_CHECKING:
    from .dual_ipod import DualIpodSyncPlan


class PlaylistOrderNeedsSync(ValueError):
    """The requested order also requires the selected device export changes."""


def playlist_order_plan(plan: DualIpodSyncPlan, before: dict[str, Any] | None) -> DualIpodSyncPlan:
    """Refuse media/metadata drift; preserve complete native history and unknowns."""
    if any((plan.stock.copies, plan.stock.rewrites, plan.stock.adoptions,
            plan.stock.media_deletes, plan.stock.metadata_updates,
            plan.stock.artwork_bytes_to_copy, plan.stock.artwork_delete_paths,
            plan.media_copies, plan.artwork_copies, plan.file_rewrites,
            plan.file_adoptions, plan.orphan_deletes,
            plan.playlist_additions, plan.playlist_updates,
            any(item.kind != 'playlist' for item in plan.file_deletes))):
        raise PlaylistOrderNeedsSync('Export the pending song changes before saving playlist order')
    after = json.loads(plan.manifest_payload)
    if before is None or set(before['playlists']) != set(after['playlists']):
        raise ValueError('Refresh the connected playlists before saving their order')
    for key, current in after['playlists'].items():
        previous = before['playlists'][key]
        # Order Save captures the current source ancestry, which does not carry
        # the destination root selected by an earlier folder drag. Retain that
        # committed projection only when its source ancestry still matches.
        # An explicit new projection remains a separate export intention.
        if ('export_folder_path' in previous
                and 'export_folder_path' not in current
                and previous.get('folder_path') == current.get('folder_path')):
            current['export_folder_path'] = previous['export_folder_path']
        canonical = lambda row: {field: value for field, value in row.items()
            if field not in {'device_name', 'native_device_name'}}
        if canonical(previous) != canonical(current):
            raise PlaylistOrderNeedsSync('Export the pending playlist changes before saving their order')
        old_name = previous.get('device_name') or previous['name']
        if current.get('device_name') != old_name:
            raise PlaylistOrderNeedsSync('Export the pending playlist rename before saving their order')
    captured = capture_stock_ipod_native(plan.target, include_artwork=True)
    if captured.database_sha256 != plan.stock.database_sha256_before:
        raise ValueError('The native catalog changed before playlist ordering')
    regular = _regular(captured.database)
    by_title: dict[str, list[int]] = {}
    for row in regular:
        by_title.setdefault(str(row.get('Title') or ''), []).append(int(row['playlistID']))
    desired = []
    names = {}
    for key in after['playlist_order']:
        previous = before['playlists'][key]
        native = previous.get('native_device_name') or previous.get('device_name') or previous['name']
        matches = by_title.get(native, ())
        if len(matches) != 1:
            raise ValueError('A managed native playlist is unavailable or ambiguous')
        identity = matches[0]
        desired.append(identity)
        names[identity] = after['playlists'][key]['native_device_name']
    if len(set(desired)) != len(desired):
        raise ValueError('Managed playlists share a native identity')
    sequence = iter(desired)
    order = tuple(next(sequence) if int(row['playlistID']) in names else int(row['playlistID']) for row in regular)
    guid = plan.stock.stock_format.firewire_guid if plan.stock.stock_format else ''
    rendered = _order(captured.database, order, firewire_guid=guid, names=names)
    validate_order_only_payload(captured.database, rendered, firewire_guid=guid, names=names)
    witness = playlist_order_witness(plan.stock.catalog_witness,
        previous_database=plan.stock.rendered_database, rendered=rendered,
        artwork_sha256=captured.artwork_database_sha256)
    counts = hashlib.sha256(captured.play_counts).hexdigest() if captured.play_counts is not None else None
    stock = replace(plan.stock, rendered_database=rendered, rendered_artwork=None,
        artwork_before=(), metadata_updates=(), catalog_only=True,
        preserve_play_counts=True, playlist_order_names=tuple(names.items()),
        catalog_witness=witness,
        play_counts_sha256_before=counts, merged_play_count_entries=0)
    generation = plan.generation
    unchanged = dict(after, generation=before.get('generation'),
                     completed_generation=before.get('completed_generation'))
    if unchanged == before and plan.manifest_payload_before is not None:
        payload = plan.manifest_payload_before
        generation = int(before.get('generation') or 0)
    else:
        payload = json.dumps(after, ensure_ascii=False, indent=2, sort_keys=True).encode('utf-8')
    return replace(plan, stock=stock, manifest_payload=payload, generation=generation,
                   title_display_update=None)

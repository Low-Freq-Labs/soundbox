"""Reorder siblings in both native CDJ catalogs without editing membership or media."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile

from .cdj_catalog import current_baseline
from .cdj_delete import _playlist_graph
from .cdj_transaction import CdjSession, make_plan, read_manifest, recover
from .cdj_usb import DATABASE_FILES, digest, read_library, run_renderer
from .operation_control import OperationCancelled, checkpoint


def _preorder(children):
    pending = list(reversed(children.get(0, ())))
    result = []
    while pending:
        identity = pending.pop()
        result.append(identity)
        pending.extend(reversed(children.get(identity, ())))
    return result


def _validate_order(view, order):
    rows, children = _playlist_graph(view['playlists'])
    classic, _ = _playlist_graph(view['classic_playlists'])
    if rows.keys() != classic.keys() or any(
            rows[key][field] != classic[key][field] for key in rows
            for field in ('parent', 'title', 'folder')):
        raise ValueError('Native CDJ playlist trees disagree')
    if isinstance(order, (str, bytes)) or order is None:
        raise ValueError('Expected a complete CDJ playlist order')
    ids = []
    for value in order:
        if type(value) is not int and not (type(value) is str and value.isascii() and value.isdecimal()):
            raise ValueError('Invalid CDJ playlist identity')
        ids.append(int(value))
    if not ids or len(ids) != len(rows) or set(ids) != rows.keys():
        raise ValueError('Include every CDJ playlist and folder exactly once')
    requested: dict[int, list[int]] = {}
    for identity in ids:
        requested.setdefault(int(rows[identity]['parent']), []).append(identity)
    if ids != _preorder(requested):
        raise ValueError('CDJ playlists must stay inside their original folders')
    return ids, ids == _preorder(children)


def plan_playlist_reorder(target, order, *, token, volume_uuid, expected_catalog_files,
                          recovery_root, target_role='generic_usb', sources=(),
                          should_cancel=lambda: False):
    """Accept all playlist and folder IDs in tree preorder, excluding the virtual root."""
    checkpoint()
    if should_cancel():
        raise OperationCancelled('CDJ playlist order cancelled')
    session = CdjSession(target, sources, token=token, volume_uuid=volume_uuid, target_role=target_role)
    recover(session, recovery_root, retain_new=True)
    saved, baseline_manifest = read_manifest(session)
    native = read_library(target, token, should_cancel=should_cancel)
    files = dict(native.files) if native else {}
    if native is None or not set(DATABASE_FILES) <= files.keys():
        raise ValueError('Playlist order requires both native CDJ catalogs')
    expected = dict(expected_catalog_files or ())
    for path in DATABASE_FILES:
        value = expected.get(path)
        if isinstance(value, bytes):
            value = digest(value)
        if value != digest(files[path]):
            raise ValueError('The CDJ library changed after playlist selection; select it again')
    previous = current_baseline(native, saved, saved['db_id'] if saved else 0)
    before = previous['view']
    ids, unchanged = _validate_order(before, order)
    workspace = tempfile.TemporaryDirectory(prefix='soundbox-cdj-order-')
    try:
        root = Path(workspace.name).resolve()
        candidate = root / 'candidate'
        baseline = candidate if unchanged else root / 'baseline'
        for path in DATABASE_FILES:
            local = baseline / path
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(files[path])
        view = before
        if not unchanged:
            request = root / 'order.json'
            request.write_text(json.dumps(dict(
                baseline=str(baseline), output=str(candidate), playlist_order=ids,
                playlists=[], track_ids=[], artwork={}, my_tags=[])))
            view = run_renderer('merge', root, request, should_cancel=should_cancel)
            if view.pop('removed_track_rows', []) or not _validate_order(view, ids)[1]:
                raise ValueError('CDJ playlist order did not match the requested order')
            old = {row['id']: row for row in before['playlists']}
            for row in view['playlists']:
                if 'source_id' in old[row['id']]:
                    row['source_id'] = old[row['id']]['source_id']
        plan = make_plan(session, candidate, selection=previous['selection'], db_id=previous['db_id'],
                         view=view, workspace=workspace, should_cancel=should_cancel,
                         recovery_root=recovery_root, catalog_baseline=previous,
                         expected_manifest=baseline_manifest,
                         retained_files=set(previous['files']) - set(DATABASE_FILES))
        if any(change.path not in (DATABASE_FILES[0], DATABASE_FILES[2]) for change in plan.changes):
            raise ValueError('Playlist order cannot change any other CDJ assets')
        if unchanged:
            plan.manifest = saved or previous
        else:
            # Keep export signatures, source bindings and foreign ownership.
            plan.manifest = {**previous, **plan.manifest}
        return plan
    except BaseException:
        workspace.cleanup()
        raise

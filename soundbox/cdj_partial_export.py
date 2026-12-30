"""Finalize explicit user cancellation from captured catalogs and verified assets.

The ordinary publication path pays only for its in-memory completed-path set.
Catalog reconstruction and extra recovery work occur only on explicit Cancel.
"""
from contextlib import nullcontext
from copy import deepcopy
import json
import os
from pathlib import Path

from .operation_control import OperationCancelled, CommittedOperationError
from .sync import DeviceSession


class PartialExportCommitted(OperationCancelled):
    committed = True
    recovery_status = 'committed partial'

    def __init__(self, manifest, saved, total):
        self.manifest = manifest
        self.saved = saved
        self.total = total
        super().__init__(f'Cancelled — {saved} of {total} songs saved')


class _ReceiptSession(DeviceSession):
    """Pin local files with the same guards, without attributing errors to USB."""

    @staticmethod
    def _observe(path, stage):
        return nullcontext()


def _create_private_receipt(session, path, row):
    """Publish immutable metadata exclusively, retaining its opened entity."""
    from . import cdj_transaction as tx, stock_delete
    raw=tx._json(row)
    if len(raw)>16*1024*1024:
        raise ValueError('Partial export receipt exceeds its metadata bound')
    with session.parent_fd(path) as (parent,name):
        parent_info=os.fstat(parent)
        descriptor=os.open(name,os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK,
                           0o600,dir_fd=parent)
        with os.fdopen(descriptor,'w+b') as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
            info=os.fstat(output.fileno())
            entity=stock_delete.IndexedFile(path,stock_delete._epoch(info),
                (parent_info.st_dev,parent_info.st_ino))
            os.fsync(parent)
            stock_delete.verify(session,entity)
    if _private_receipt_bytes(session,entity)!=raw:
        raise ValueError('Private partial export receipt failed readback')
    stock_delete.verify(session,entity)
    return entity


def _private_receipt_bytes(session,entity):
    from . import stock_delete
    with session.parent_fd(entity.relative_path) as (parent,name):
        parent_info=os.fstat(parent)
        if (parent_info.st_dev,parent_info.st_ino)!=entity.parent_identity:
            raise ValueError('Private partial export receipt parent changed')
        descriptor=os.open(name,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,dir_fd=parent)
        with os.fdopen(descriptor,'rb') as source:
            before=os.fstat(source.fileno())
            if stock_delete._epoch(before)!=entity.epoch or entity.size>16*1024*1024:
                raise ValueError('Private partial export receipt changed before reading')
            raw=source.read(entity.size+1)
            if stock_delete._epoch(os.fstat(source.fileno()))!=entity.epoch:
                raise ValueError('Private partial export receipt changed during reading')
    stock_delete.verify(session,entity)
    return raw


def _acknowledge_private_receipt(session, entity, row, generation):
    """An exclusive ACK refers to the exact immutable receipt; no file is replaced."""
    import hashlib
    from . import cdj_transaction as tx, stock_delete
    stock_delete.verify(session,entity)
    if _private_receipt_bytes(session,entity)!=tx._json(row):
        raise ValueError('Private partial export intention changed before acknowledgement')
    stock_delete.verify(session,entity)
    acknowledgement=dict(kind='cdj-partial-export-ack',schema=1,
        volume_uuid=row['volume_uuid'],committed_generation=generation,
        receipt_sha256=hashlib.sha256(tx._json(row)).hexdigest(),
        receipt_epoch=list(entity.epoch),receipt_parent=list(entity.parent_identity))
    path=Path(entity.relative_path).with_suffix('.ack.json')
    _create_private_receipt(session,path,acknowledgement)
    stock_delete.verify(session,entity)


def _nodes(view):
    by_audio = {row['audio']:int(row['id']) for row in view['track_rows']}
    return [dict(id=int(row['id']), parent=int(row['parent']), name=row['title'],
                 folder=row['folder'], tracks=[by_audio[path] for _title,path in row['entries']])
            for row in view['playlists']]


def resumed_assets(session, recovery_root, proof, manifest_bytes):
    """Bridge a rollback proof only to its exact acknowledged partial successor."""
    from . import cdj_transaction as tx, stock_delete

    manifest = json.loads(manifest_bytes)
    generation = manifest['generation']
    path = tx._receipt_path(recovery_root, session.volume_uuid, generation).with_suffix('.partial.json')
    local = _ReceiptSession(recovery_root, [], create=False)
    try:
        entity = stock_delete.capture(local, path)
        if entity is None:
            return {}
        acknowledgement = stock_delete.capture(local, path.with_suffix('.ack.json'))
        if acknowledgement is None:
            return {}
        raw = _private_receipt_bytes(local, entity)
        ack = json.loads(_private_receipt_bytes(local, acknowledgement))
        stock_delete.verify(local, entity)
    except stock_delete.IndexedDeleteError:
        return {}
    if (ack['kind'] != 'cdj-partial-export-ack' or ack['schema'] != 1
            or ack['volume_uuid'] != session.volume_uuid or ack['committed_generation'] != generation
            or ack['receipt_sha256'] != tx.digest(raw) or ack['receipt_epoch'] != list(entity.epoch)
            or ack['receipt_parent'] != list(entity.parent_identity)):
        return {}
    receipt = json.loads(raw)
    if (receipt['kind'] != 'cdj-partial-export' or receipt['schema'] != 1
            or receipt['volume_uuid'] != session.volume_uuid or receipt['target_role'] != session.target_role
            or receipt['original_generation'] != proof['generation']
            or receipt['partial_generation'] != generation or receipt['source_db_id'] != proof['db_id']
            or receipt['partial_manifest_sha256'] != tx.digest(manifest_bytes)
            or receipt['reusable_sha256'] != tx.digest(tx._json(proof))):
        return {}
    # Only still-unpublished assets qualify. make_plan independently hashes
    # each unowned destination and candidate before admitting ownership.
    published = {tx._key(name) for name in manifest['files']}
    return {name: checksum for name, checksum in proof['files'].items() if tx._key(name) not in published}


def _merge(root, baseline, output, nodes, tracks, *, partial=None, selected=False,
           playlist_ids=(), artwork=None):
    from .cdj_usb import run_renderer
    spec = dict(baseline=str(baseline), output=str(output), partial=str(partial) if partial else None,
                playlists=nodes, track_ids=sorted(tracks), artwork=artwork or {}, my_tags=[],
                selected_only=selected, selected_track_ids=sorted(tracks),
                selected_playlist_ids=sorted(playlist_ids))
    path = root/(output.name+'.json')
    path.write_text(json.dumps(spec))
    return run_renderer('merge', root, path)


def finalize_partial(plan, completed, *, on_progress, current, destination_failed=lambda:False):
    from . import cdj_transaction as tx
    from .cdj_incremental import referenced_files, artwork_id, unreferenced_files
    from .cdj_usb import DATABASE_FILES, PROFILE_FILES

    def stopped():
        return destination_failed() or not current()

    if stopped():
        raise OperationCancelled('Partial export lost its captured cancellation owner')

    requested = set(plan.partial_track_ids)
    view = plan.manifest['view']
    rows = {int(row['id']):row for row in view['track_rows']}
    changed = {change.path for change in plan.changes}
    available = (set(plan.manifest['files']) - changed) | completed
    usable = {identity for identity in requested
              if identity in rows and referenced_files({'track_rows':[rows[identity]]}) <= available}
    if not usable:
        raise OperationCancelled('CDJ export cancelled — previous library kept')

    root = plan.candidate.parent
    selected_playlists = set(plan.partial_playlist_ids)
    nodes = deepcopy(list(plan.partial_nodes)) if plan.partial_nodes else _nodes(view)
    affected = {node['id'] for node in nodes
                if node['id'] in selected_playlists and not node['folder']
                and usable.intersection(node['tracks'])}
    # Retain requested folder ancestry; zero-usable playlists retain their old
    # native representation instead of becoming empty replacement playlists.
    for node in nodes:
        if node['id'] in affected:
            node['tracks'] = [identity for identity in node['tracks'] if identity in usable]
    parents = {node['id']:node['parent'] for node in nodes}
    for identity in tuple(affected):
        parent = parents.get(identity, 0)
        while parent:
            affected.add(parent)
            parent = parents.get(parent, 0)
    nodes = [node for node in nodes if node['id'] in affected]
    baseline = root/'baseline'
    has_baseline = all((baseline/path).is_file() for path in DATABASE_FILES)
    candidate = root/'cancel-candidate'
    if has_baseline:
        # First detach just the admitted completed track rows from the full
        # captured candidate, then merge them against the original native state.
        subset = root/'cancel-tracks'
        _merge(root, plan.candidate, subset, [], usable)
        art = {}
        for identity in usable:
            path = rows[identity].get('artwork')
            if path:
                image = artwork_id(path)
                art[str(image)] = dict(id=image, path=path)
        partial_view = _merge(root, baseline, candidate, nodes, usable,
                              partial=subset, selected=True, playlist_ids=affected, artwork=art)
    else:
        partial_view = _merge(root, plan.candidate, candidate, nodes, usable)

    source_bindings = {str(row['id']):row['source_id'] for row in view['playlists'] if 'source_id' in row}
    old_manifest = json.loads(plan.old_manifest) if plan.old_manifest else None
    if old_manifest:
        source_bindings.update({str(row['id']):row['source_id']
                                for row in old_manifest['view']['playlists']
                                if 'source_id' in row and int(row['id']) not in affected})
    for row in partial_view['playlists']:
        if str(row['id']) in source_bindings:
            row['source_id'] = source_bindings[str(row['id'])]
    needed = referenced_files(partial_view) | referenced_files(
        {'track_rows':partial_view.get('classic_track_rows',[])})
    profiles = {'PIONEER/'+name for name in PROFILE_FILES}
    for relative in needed | profiles:
        source = plan.candidate/relative
        if source.is_file():
            destination = candidate/relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.hardlink_to(source)
    removed = unreferenced_files({'track_rows':partial_view.pop('removed_track_rows',[])}, needed)
    removed = {path for path in removed if (old_manifest or {}).get('files',{}).get(path,{}).get('owned')}
    session = tx.CdjSession(plan.target, [], token=plan.mount_identity[0],
                            volume_uuid=plan.volume_uuid, target_role=plan.target_role,
                            destination_failed=destination_failed)
    if session.mount_identity != plan.mount_identity:
        raise ValueError('USB identity changed before partial finalization')
    # Catalog reconciliation is local. The ordinary transaction guards freshly
    # bind and verify each affected target before the narrowed publication.
    present = {path.relative_to(candidate).as_posix() for path in candidate.rglob('*') if path.is_file()}
    retained = set((old_manifest or {}).get('files',{})) - present - removed
    partial = tx.make_plan(session, candidate, selection=deepcopy(plan.manifest['selection']),
        db_id=plan.manifest['db_id'], view=partial_view, recovery_root=plan.recovery_root,
        retained_files=retained, expected_manifest=plan.old_manifest, removed_files=removed,
        allowed_asset_changes={path for path in present if path.startswith('PIONEER/USBANLZ/')},
        should_cancel=stopped)
    proof = tx.reusable_proof(session, plan.recovery_root)
    receipt = dict(kind='cdj-partial-export', schema=1, volume_uuid=plan.volume_uuid,
                   partial_manifest_sha256=tx.digest(tx._json(partial.manifest)),
                   reusable_sha256=tx.digest(tx._json(proof)),
                   target_role=plan.target_role, mount_identity=list(plan.mount_identity),
                   source_db_id=plan.manifest['db_id'], original_generation=plan.manifest['generation'],
                   partial_generation=partial.manifest['generation'],
                   intended_selection=deepcopy(plan.manifest['selection']),
                   intended_playlists=deepcopy(view['playlists']),
                   intended_tracks=sorted(requested), published_tracks=sorted(usable),
                   track_bindings=[dict(device_id=identity, source_id=rows[identity]['source_id'],
                       master_db_id=rows[identity]['master_db_id']) for identity in sorted(requested)])
    # Keep full intention separate from the ordinary manifest's actual contents.
    local = tx._receipt_path(plan.recovery_root, plan.volume_uuid, partial.manifest['generation']).with_suffix('.partial.json')
    local_session = _ReceiptSession(plan.recovery_root, [], create=False)
    local_entity=_create_private_receipt(local_session,local,receipt)
    required_assets=set()
    for identity in usable:
        required_assets.update(referenced_files({'track_rows':[rows[identity]]}))
    tx._commit(partial, should_cancel=stopped, on_progress=on_progress,
               verify_assets=required_assets, destination_failed=destination_failed)
    try:
        _acknowledge_private_receipt(local_session,local_entity,receipt,partial.manifest['generation'])
    except Exception as error:
        raise CommittedOperationError(f'Partial export saved; final acknowledgement failed: {error}',
                                      result=partial.manifest) from error
    raise PartialExportCommitted(partial.manifest, len(usable), len(requested))

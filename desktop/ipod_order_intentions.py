"""Durable requested iPod playlist order, independent of device publication.

Records express user intention only. Fresh native planners retain all permission,
source, mount and catalog guards; a stored record never grants write authority.
"""
from copy import deepcopy
import hashlib
import json
from uuid import uuid4

from PySide6.QtCore import QTimer

KEY = 'ipod_playlist_order_intentions_v1'


def _source(host):
    lib = host.lib
    return [str(lib.source), lib.source_kind, lib.source_library_id] if lib else None


def _identity(snapshot):
    profile = snapshot.stock_format
    signing = str(profile.firewire_guid) if profile and profile.signature_verified else ''
    return dict(key=snapshot.identity_key, volume=snapshot.volume_uuid,
                persistent=str(snapshot.library_persistent_id), signing=signing)


def _host(host):
    return getattr(host, 'host', host)


def _valid_record(row):
    return (isinstance(row, dict) and row.get('version') == 1
            and row.get('kind') in {'stock_ipod', 'dual_boot'}
            and isinstance(row.get('id'), str) and bool(row['id'])
            and isinstance(row.get('revision'), str) and bool(row['revision'])
            and isinstance(row.get('order'), list) and bool(row['order'])
            and all(isinstance(key, str) and bool(key) for key in row['order'])
            and len(set(row['order'])) == len(row['order']))


def pending(host, dev):
    host = _host(host)
    records = getattr(host, 'settings', {}).get(KEY, {})
    if not records:
        return None
    cached = getattr(host, '_stock_view_cache', {}).get(dev)
    if cached is None:
        return None
    identity = _identity(cached[0])
    if not isinstance(records, dict):
        return None
    candidates = [row for row in records.values() if _valid_record(row)
        and row.get('identity') == identity
        and row.get('source') == _source(host)]
    # Identical cloned identities cannot select which physical target owns an
    # intention. The user must resolve that association explicitly.
    matches = [path for path, value in host._stock_view_cache.items()
        if path in host._device_coordinator.mounts and _identity(value[0]) == identity]
    if len(matches) != 1 or len(candidates) != 1:
        return None
    return candidates[0]


def _order_write_owned(host, dev):
    root = _host(host)
    operation = getattr(root, '_device_operation_owned', None)
    native = (operation(dev, domain='ipod') if operation is not None
              else root._device_coordinator.owned(dev, 'ipod'))
    return bool(native or dev in vars(root).get('_ipod_order_admissions', {}))


def _order_owned(host, dev):
    root = _host(host)
    record = pending(root, dev)
    acknowledgements = vars(root).get('_ipod_order_acknowledgements', ())
    return bool(_order_write_owned(root, dev)
                or record is not None and (record['id'], record['revision']) in acknowledgements)


def _joined_order_readback(host, dev):
    root = _host(host)
    attachment = root._device_coordinator.mounts.get(dev)
    if attachment is None:
        return False
    native = vars(root).get('_ipod_exports')
    target = native.targets.get((dev, attachment.mount_epoch)) if native is not None else None
    owner = target if target is not None and target.request is not None else root
    reader = target if target is not None else owner
    session = getattr(owner, 'native_session', None)
    return bool(not root._shutting_down
        and getattr(owner, '_device_finalization_refreshing', False)
        and getattr(owner, '_device_finalization_token', None) is not None
        and getattr(owner, '_device_finalization_mounts', {}).get(dev) == attachment
        and getattr(owner, '_device_finalization_error', None) is None
        and getattr(reader, '_stock_view_worker', None) is None
        and all(getattr(owner, name, None) is None for name in (
            '_stock_plan_worker', '_stock_commit_worker', '_dual_plan_worker', '_dual_commit_worker'))
        and not (session is not None and session.holding))


def _bind_order_owner(host, dev, pages):
    root = _host(host)
    attachment = root._device_coordinator.mounts.get(dev)
    def owned():
        if root._current_device_path != dev or root._current_device_role != '':
            return False
        return (root._device_coordinator.mounts.get(dev) != attachment
                or _order_owned(root, dev))
    pages._playlist_order_owned = owned


def _committer(host):
    if host._state_committer is None:
        from .state_commit import StateCommitter
        host._state_committer = StateCommitter(host)
    return host._state_committer


def admit(host, keys, token, ready):
    """Save this exact Save gesture before it can start a device worker."""
    dev = host._current_device_path
    _bind_order_owner(host, dev, host.stock_ipod_pages)
    cached = host._stock_view_cache.get(dev)
    attachment = host._device_coordinator.mounts.get(dev)
    values = tuple(keys)
    if (not values or any(not isinstance(key, str) or not key for key in values)
            or len(set(values)) != len(values)
            or set(values) != set(host.stock_ipod_pages._managed_playlist_order())):
        host.stock_ipod_pages.retain_playlist_order(token)
        host._flash_status('Playlist order must contain every current playlist exactly once', 15)
        return
    if cached is None or attachment is None:
        host.stock_ipod_pages.retain_playlist_order(token)
        host._flash_status('Playlist order remains unsaved — refresh this iPod before retrying', 15)
        return
    def valid():
        return (host._current_device_path == dev and host._current_device_role == ''
                and host.stock_ipod_pages.playlist_order_token is token)

    _store(host, dev, values, cached, attachment, ready, valid,
           lambda: host.stock_ipod_pages.retain_playlist_order(token))


def store_export_order(host, dev, values, cached, attachment, ready):
    """Only the joined export's exact committed membership can enter order custody."""
    from .stock_device_view import _regular_user_playlists
    stock = cached[1] is None
    keys = ({str(row.playlist_id) for row in _regular_user_playlists(cached[0])} if stock
            else set(cached[1].manifest['playlists']))

    def valid():
        latest = host._stock_view_cache.get(dev)
        return (latest is not None and (latest[1] is None) == stock
                and _identity(latest[0]) == _identity(cached[0])
                and latest[0].database_sha256 == cached[0].database_sha256
                and (stock or latest[1].manifest == cached[1].manifest)
                and getattr(host._device_profiles.get(dev), 'kind', '') == ('stock_ipod' if stock else 'dual_boot'))

    if (not valid() or len(values) != len(keys) or set(values) != keys
            or pending(host, dev) is not None
            or dev in vars(host).get('_ipod_order_admissions', {})):
        host._flash_status('Review the pending playlist order before saving another order.', 15)
        return
    _store(host, dev, values, cached, attachment, ready, valid, lambda: None)


def _store(host, dev, values, cached, attachment, ready, valid, retain):
    identity = _identity(cached[0])
    source = _source(host)
    payload = json.dumps([identity, source], sort_keys=True, separators=(',', ':')).encode()
    record_id = hashlib.sha256(payload).hexdigest()
    records = host.settings.get(KEY, {})
    if (not isinstance(records, dict)
            or record_id in records and not _valid_record(records[record_id])):
        retain()
        host._flash_status('The saved playlist order needs attention before it can be replaced', 20)
        return
    record = dict(version=1, id=record_id, revision=uuid4().hex, identity=identity,
                  source=source, kind=host._device_profiles[dev].kind,
                  order=list(values), baseline=cached[0].database_sha256)
    previous = deepcopy(records.get(record_id))
    if previous is not None and previous['order'] == list(values) and _order_owned(host, dev):
        retain()
        host._flash_status('Playlist order is saved locally — waiting for this iPod to finish', 15)
        host._update_device_action_state()
        return
    owner = object()
    stages = vars(host).setdefault('_ipod_order_admissions', {})
    stages[dev] = owner

    def current():
        return (stages.get(dev) is owner and _source(host) == source
                and host.settings.get(KEY, {}).get(record_id) == previous)

    def failed(error):
        if stages.get(dev) is owner:
            stages.pop(dev, None)
        retain()
        host._flash_status('Playlist order could not be saved locally — ' + str(error), 20)

    def saved():
        if stages.get(dev) is not owner:
            return
        stages.pop(dev, None)
        if (host._shutting_down or host._device_coordinator.mounts.get(dev) != attachment
                or not valid()):
            retain()
            return
        if _order_owned(host, dev):
            retain()
            host._flash_status('Playlist order is saved locally — retry Save after this iPod finishes', 15)
            host._update_device_action_state()
            return
        ready()

    def submit():
        if not current():
            failed(RuntimeError('A newer playlist order retains ownership'))
            return
        if not _committer(host).submit({('settings', KEY, record_id): record}, (), saved, failed, current=current):
            QTimer.singleShot(100, host, submit)
    submit()


def present(host, dev, pages):
    """Restore saved intention over matching cached rows, without device reads."""
    host = _host(host)
    if pages is not None:
        _bind_order_owner(host, dev, pages)
    record = pending(host, dev)
    if record is None:
        return False
    order = tuple(record['order'])
    cached = host._stock_view_cache[dev]
    if cached[1] is not None:
        manifest = cached[1].manifest
        names = {}
        for key, row in manifest.get('playlists', {}).items():
            title = row.get('native_device_name') or row.get('device_name') or row.get('name')
            names.setdefault(title, []).append(key)
        from .stock_device_view import _regular_user_playlists
        native = tuple(names[row.title][0] for row in _regular_user_playlists(cached[0])
                       if len(names.get(row.title, ())) == 1)
        manifest_order = tuple(manifest.get('playlist_order', ()))
        observed = native if native == manifest_order else ()
    else:
        from .stock_device_view import _regular_user_playlists
        observed = tuple(str(row.playlist_id) for row in _regular_user_playlists(cached[0]))
    # A fresh joined snapshot may satisfy the intention after a prior write or
    # an interrupted acknowledgement. Never infer completion from displayed draft.
    if observed == order and (not _order_write_owned(host, dev) or _joined_order_readback(host, dev)):
        acknowledge(host, dev, record)
        return False
    if pages is None:
        return False
    if pages._set_playlist_order(order):
        pages._draft_playlist_order = order
        pages._draft_order_scope = pages._authoritative_order_scope
        pages._update_playlist_drag_state()
    pages.set_sync_status('local_changes', 'Playlist order is saved locally and needs Sync', 1,
                          cached[0].sync_committed_at)
    return True


def acknowledge(host, dev, record):
    """Retire only this exact durable order after native readback matches."""
    active = vars(host).setdefault('_ipod_order_acknowledgements', set())
    key = record['id'], record['revision']
    if key in active:
        return
    active.add(key)

    def current():
        return pending(host, dev) == record

    def done():
        active.discard(key)
        host._update_device_action_state()

    def failed(error):
        active.discard(key)
        host._flash_status('Playlist order saved on iPod; local acknowledgement needs attention — ' + str(error), 20)

    def submit():
        if not current():
            active.discard(key)
            return
        if not _committer(host).submit({}, (('settings', KEY, record['id']),), done, failed, current=current):
            QTimer.singleShot(100, host, submit)
    submit()


def retry(host, dev):
    """Explicit Sync uses current membership with the retained requested order."""
    record = pending(host, dev)
    if record is None:
        return False
    if host._device_operation_owned(dev, domain='ipod'):
        host._flash_status('Playlist order is saved locally — wait for this iPod to finish', 15)
        return True
    try:
        if record['kind'] == 'stock_ipod':
            # Stock order changes no source membership and retains its dedicated
            # native-only writer. Current snapshots are recaptured by that writer.
            from .stock_playlist_order import request_order
            host.stock_ipod_pages._pending_playlist_order = tuple(record['order'])
            host.stock_ipod_pages._pending_playlist_order_token = object()
            request_order(host, record['order'])
        elif record['kind'] == 'dual_boot':
            from soundbox.manifest import current_playlists_by_key
            manifest = host._cached_composite_manifest(dev)
            rows = manifest.get('playlists') or {}
            if set(record['order']) != set(rows):
                raise ValueError('Saved playlist order needs review because the device playlist selection changed')
            current = current_playlists_by_key(host.lib, host._sync_playlists())
            selected = [current[key] for key in record['order']]
            host._begin_dual_ipod_sync(dev, selected, reconcile=True,
                respect_selected_order=True, confirmed=True, action='sync',
                expected_manifest=manifest, expected_playlist_rows=rows)
        else:
            raise ValueError('Saved playlist order has an unsupported device role')
    except (KeyError, ValueError, RuntimeError) as error:
        host._flash_status('Playlist order remains saved locally — ' + str(error), 20)
    return True

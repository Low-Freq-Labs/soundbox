"""Session-local iPod playlist projection, never device write authority."""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTreeWidgetItem

from soundbox.manifest import current_playlists_by_key, playlist_key
from . import ipod_order_intentions as intentions
from .stock_device_view import _ORDER_KEY, _regular_user_playlists


def include(target, playlists):
    request = target.request
    if (not request or request['method'] not in {
            '_begin_stock_ipod_sync', '_begin_dual_ipod_sync', '_start_confirmed_dual_jobs'}
            or request['kwargs'].get('resync')
            or request['kwargs'].get('action', 'sync') != 'sync'
            or request['kwargs'].get('respect_selected_order')):
        return
    preview = request.get('playlist_preview')
    if preview is None:
        preview = request['playlist_preview'] = PlaylistPreview(target)
    for playlist in playlists:
        preview.incoming[playlist_key(playlist)] = (playlist.name, len(playlist.effective_keys))
    preview.present()


def restore(host, path):
    manager = vars(host).get('_ipod_exports')
    if manager is None:
        return
    attachment = host._device_coordinator.mounts.get(path)
    if attachment is None:
        return
    target = manager.targets.get((path, attachment.mount_epoch))
    if target and target.request and (preview := target.request.get('playlist_preview')):
        preview.present()


class PlaylistPreview:
    def __init__(self, target):
        self.target = target
        self.source = target.request['source']
        self.kind = 'stock_ipod' if target.request['method'] == '_begin_stock_ipod_sync' else 'dual_boot'
        self.incoming = {}
        self.order = ()
        self.saved_order = ()
        self.initial_order = ()
        self.identity = None

    def current(self):
        target = self.target
        return bool(target.current() and target.request
                    and target.request.get('playlist_preview') is self
                    and not target._cancelling
                    and self.source == tuple(intentions._source(target.host) or ())
                    and getattr(target.host._device_profiles.get(target.path), 'kind', '') == self.kind)

    def present(self):
        host = self.target.host
        pages = vars(host).get('stock_ipod_pages')
        if (pages is None or host._current_device_path != self.target.path or host._current_device_role
                or not self.current() or pages._presented_snapshot is None
                or self.target.path not in host._stock_view_cache
                or host._stock_view_cache[self.target.path][0].target != pages._presented_snapshot.target
                or pages._pending_playlist_order is not None or pages._draft_playlist_order is not None
                or intentions.pending(host, self.target.path) is not None):
            return
        identity = intentions._identity(pages._presented_snapshot)
        if self.identity is None:
            self.identity = identity
        if identity != self.identity:
            return
        tree = pages.playlist_tree
        pages._export_preview = self
        existing = {}
        stock = self.kind == 'stock_ipod'
        names = {}
        if stock:
            for key, (name, _) in self.incoming.items():
                names.setdefault(name, []).append('source:' + key)
        for i in range(tree.topLevelItemCount()):
            item = tree.topLevelItem(i)
            key = item.data(0, _ORDER_KEY)
            if key and item.data(0, Qt.UserRole) and item.data(0, Qt.UserRole + 10) is None:
                item.setData(0, Qt.UserRole + 10, [key, item.text(2)])
            if stock and key and item.data(0, Qt.UserRole):
                matches = names.get(item.text(0), ())
                if len(matches) == 1:
                    key = matches[0]
                    item.setData(0, _ORDER_KEY, key)
            if not stock and key and pages._presented_composite is None and item.data(0, Qt.UserRole):
                # An unmanaged native ID is not a future manifest playlist key.
                item.setData(0, _ORDER_KEY, '')
            elif key:
                existing[key] = item
        for key, (name, count) in self.incoming.items():
            if stock:
                key = 'source:' + key
            row = existing.get(key)
            if row is None:
                row = QTreeWidgetItem([name, str(count), 'Exporting'])
                row.setIcon(0, tree.grip)
                row.setData(0, _ORDER_KEY, key)
                row.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled)
                tree.addTopLevelItem(row)
            elif not row.data(0, Qt.UserRole):
                row.setText(0, name)
                row.setText(1, str(count))
            row.setText(2, 'Exporting')
        keys = pages._managed_playlist_order()
        def extend(order):
            known = set(order)
            return order + tuple(key for key in keys if key not in known)

        self.initial_order = extend(self.initial_order)
        if self.saved_order:
            self.saved_order = extend(self.saved_order)
        if self.order:
            self.order = extend(self.order)
            if self.order != keys:
                pages._set_playlist_order(self.order)
        pages._sync_revision += 1
        pages._update_playlist_drag_state()
        pages._update_delete_playlist_button()

    def _stock_order(self, snapshot, requested):
        # Only keys uniquely bound in the validated candidate can resolve to
        # native IDs. The joined reader must have seen that exact database.
        plan = self.target.native_session.plan
        native = {row.title: str(row.playlist_id) for row in _regular_user_playlists(snapshot)}
        bindings = {'source:' + key: native.get(plan.shadow_playlists[key]['device_name'])
                    for key in plan.extension_playlist_order or () if key in self.incoming}
        return tuple(bindings.get(key, key) for key in requested)

    def finish(self, success):
        target = self.target
        host = target.host
        pages = vars(host).get('stock_ipod_pages')
        if pages is not None and pages._export_preview is self:
            pages._clear_export_preview()
        if not success or not self.order or not self.current():
            return
        cached = host._stock_view_cache.get(target.path)
        if (not cached or (cached[1] is None) != (self.kind == 'stock_ipod')
                or intentions._identity(cached[0]) != self.identity
                or cached[0].database_sha256 != target.native_session.saved_catalog_sha256):
            host._flash_status('Export finished. Refresh the iPod before saving playlist order.', 15)
            return
        requested = self.saved_order or self.order
        if self.kind == 'stock_ipod':
            order = self._stock_order(cached[0], requested)
            observed = tuple(str(row.playlist_id) for row in _regular_user_playlists(cached[0]))
        else:
            order = requested
            manifest = deepcopy(cached[1].manifest)
            rows = manifest['playlists']
            observed = tuple(manifest.get('playlist_order', ()))
        if set(order) != set(observed) or len(order) != len(observed):
            host._flash_status('The exported playlists changed. Review the order on the iPod.', 15)
            return
        if observed == order:
            return
        if (pages is not None and host._current_device_path == target.path and not host._current_device_role
                and pages._presented_snapshot is not None
                and intentions._identity(pages._presented_snapshot) == self.identity
                and pages._presented_snapshot.database_sha256 == cached[0].database_sha256):
            if pages._set_playlist_order(order) and not self.saved_order:
                pages._draft_playlist_order = order
                pages._draft_order_scope = pages._authoritative_order_scope
                pages._update_playlist_drag_state()
        if not self.saved_order:
            return
        dev = target.path

        def ready():
            if (not target.current() or host._state_maintenance or target.request is not None
                    or target.requests or self.source != tuple(intentions._source(host) or ())
                    or intentions.pending(host, dev) is None):
                host._flash_status('Playlist order saved locally. Sync to apply it.', 15)
                return
            try:
                if self.kind == 'stock_ipod':
                    from .stock_playlist_order import OrderRequest, request_order
                    request = OrderRequest(dev, tuple(map(int, order)), target.identity, cached[0], object())
                    request_order(host, (), request=request)
                    return
                available = current_playlists_by_key(host.lib, host._sync_playlists())
                selected = [available[key] for key in order]
                target.manager.dispatch('_begin_dual_ipod_sync', dev, selected, _queued_order=True,
                    reconcile=True, respect_selected_order=True,
                    confirmed=True, action='order', expected_manifest=manifest, expected_playlist_rows=rows)
            except (KeyError, ValueError, RuntimeError) as error:
                host._flash_status('Playlist order saved locally. Sync to retry. ' + str(error), 15)

        intentions.store_export_order(host, dev, order, cached, target.identity, ready)

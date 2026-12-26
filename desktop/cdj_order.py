"""USB sibling moves, coalesced until the latest catalog order reads back."""
from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QMimeData, QModelIndex, QObject, QPersistentModelIndex, QTimer, Qt
from PySide6.QtWidgets import QApplication

from soundbox.cdj_usb import CdjPlaylist
from .stock_device_view import DevicePlaylistTree
from .trees import TrackBrowserTree, _start_chip_drag


def preorder(playlists):
    """Classic and Plus may interleave siblings from different folders."""
    rows = {row.id: row for row in playlists}
    if len(rows) != len(playlists):
        return ()
    children = {}
    for row in playlists:
        if row.id in ('', '0', 'root'):
            return ()
        parent = row.parent if row.parent not in ('', '0', 'root') else None
        if parent is not None and (parent not in rows or not rows[parent].folder):
            return ()
        children.setdefault(parent, []).append(row.id)
    pending = list(reversed(children.get(None, ())))
    result = []
    while pending:
        identity = pending.pop()
        result.append(identity)
        pending.extend(reversed(children.get(identity, ())))
    return tuple(result) if len(result) == len(rows) else ()


@dataclass
class Drop:
    snapshot: object
    attachment: object
    role: str
    order: tuple[str, ...]
    accepted: bool = False


class UsbPlaylistTree(DevicePlaylistTree):
    """Reuse iPod pointer thresholds, drag chip and insertion line for USB folders."""

    def _binding(self):
        pages = self.pages
        snapshot = pages._snapshot
        profile = pages._delete_profile
        if (not getattr(snapshot, 'native', None) or snapshot.error or snapshot.notice
                or snapshot.refresh_status or not snapshot.facts.writable
                or not snapshot.facts.volume_uuid or not snapshot.mount_token
                or not pages._presentation_attachment or not getattr(profile, 'cdj_export', False)):
            return None
        return snapshot.native, pages._presentation_attachment, profile.kind

    def mousePressEvent(self, event):
        self._drag_seat = self._seat()
        self._drag_position = event.position().toPoint()
        self._drag_origin = None
        item = self.itemAt(self._drag_position)
        if (event.button() == Qt.LeftButton and item is not None
                and self.visualItemRect(item).contains(self._drag_position)):
            if isinstance(item.data(0, Qt.UserRole), CdjPlaylist):
                self._drag_origin = QPersistentModelIndex(self.indexFromItem(item))
                if event.modifiers() & Qt.ShiftModifier and self._range_anchor.isValid():
                    self._select_range(item, event.modifiers())
                    event.accept()
                    return
                self._range_anchor = self._drag_origin
            else:
                self._range_anchor = QPersistentModelIndex()
        TrackBrowserTree.mousePressEvent(self, event)

    def _select_range(self, item, modifiers):
        first = self.itemFromIndex(QModelIndex(self._range_anchor))
        selection = QItemSelection()
        active = False
        for row in self._visible_playlists():
            if row is first or row is item:
                if active or first is item:
                    selection.select(self.indexFromItem(row), self.indexFromItem(row))
                    break
                active = True
            if active:
                selection.select(self.indexFromItem(row), self.indexFromItem(row))
        else:
            selection = QItemSelection(self.indexFromItem(item), self.indexFromItem(item))
        mode = QItemSelectionModel.Select if modifiers & Qt.ControlModifier else QItemSelectionModel.ClearAndSelect
        self.selectionModel().select(selection, mode | QItemSelectionModel.Rows)
        self.setCurrentItem(item, 0, QItemSelectionModel.NoUpdate)

    def _visible_playlists(self):
        pending = [self.invisibleRootItem()]
        while pending:
            row = pending.pop()
            if row is not self.invisibleRootItem():
                yield row
                if not row.isExpanded() or not row.data(0, Qt.UserRole).folder:
                    continue
            pending.extend(row.child(i) for i in reversed(range(row.childCount())))

    def startDrag(self, _actions):
        origin = self._drag_origin
        self._drag_origin = self._container_press = None
        binding = self._binding()
        if origin is None or not origin.isValid() or binding is None:
            return
        item = self.itemFromIndex(QModelIndex(origin))
        row = item.data(0, Qt.UserRole)
        if not isinstance(row, CdjPlaylist) or not preorder(binding[0].playlists):
            return
        selected = [candidate for candidate in self.pages._playlist_items.values() if candidate.isSelected()]
        moving = selected if item in selected else [item]
        if any(candidate.parent() is not item.parent() for candidate in moving):
            return
        self._moving = moving
        mime = QMimeData()
        mime.setData(self.MIME, row.id.encode())
        self._drag_active = True
        self._source_binding = binding
        self._source_item = item
        self._source_id = row.id
        try:
            _start_chip_drag(self, mime, item.text(0), Qt.MoveAction)
        finally:
            self._drag_active = False
            self._insert_y = None
            self.viewport().update()
            if self._same_view() and self._drag_seat is not None:
                self._restore_seat(self._drag_seat)
            self._source_item = self._source_binding = self._drag_seat = None

    def _same_view(self):
        binding = self._binding()
        return (binding is not None and binding[0] is self._source_binding[0]
                and binding[1:] == self._source_binding[1:]
                and self._source_item is self.pages._playlist_items.get(self._source_id))

    def _drag_request(self, event):
        if (not self._drag_active or event.source() is not self
                or not event.mimeData().hasFormat(self.MIME) or not self._same_view()):
            return None
        return (self._source_item,)

    def _destination(self, position, source):
        anchor = self.itemAt(position)
        if anchor is None:
            if not self.topLevelItemCount():
                return None
            anchor = self.topLevelItem(self.topLevelItemCount() - 1)
        while anchor is not None and not isinstance(anchor.data(0, Qt.UserRole), CdjPlaylist):
            anchor = anchor.parent()
        if anchor is None or anchor in self._moving or anchor.parent() is not source.parent():
            return None
        after = position.y() > self.visualItemRect(anchor).center().y()
        last = anchor
        if after:
            while last.isExpanded() and last.childCount():
                last = last.child(last.childCount() - 1)
        y = self.visualItemRect(last).bottom() if after else self.visualItemRect(anchor).top()
        return anchor, after, y

    def dropEvent(self, event):
        request = self._drag_request(event)
        destination = self._destination(event.position().toPoint(), request[0]) if request else None
        self._insert_y = None
        self.viewport().update()
        event.ignore()
        if destination is None:
            return
        source = request[0]
        anchor, after, _ = destination
        parent = source.parent() or self.invisibleRootItem()
        original = [parent.child(i) for i in range(parent.childCount())]
        moving = [row for row in original if row in self._moving]
        remaining = [row for row in original if row not in self._moving]
        if len(moving) != len(self._moving) or anchor not in remaining:
            return
        index = remaining.index(anchor) + int(after)
        updated = remaining[:index] + moving + remaining[index:]
        if updated == original:
            return
        expanded = [item for item in self.pages._playlist_items.values() if item.isExpanded()]
        blocked = self.blockSignals(True)
        try:
            parent.takeChildren()
            parent.addChildren(updated)
            _, attachment, role = self._source_binding
            drop = Drop(self.pages._snapshot, attachment, role, self.order())
            self.pages.playlist_order_requested.emit(drop)
            if drop.accepted:
                event.acceptProposedAction()
            else:
                parent.takeChildren()
                parent.addChildren(original)
            for item in expanded:
                item.setExpanded(True)
        finally:
            self.blockSignals(blocked)

    def order(self):
        pending = [self.invisibleRootItem()]
        result = []
        while pending:
            item = pending.pop()
            if item is not self.invisibleRootItem():
                row = item.data(0, Qt.UserRole)
                if not isinstance(row, CdjPlaylist):
                    continue
                result.append(row.id)
                if not row.folder:
                    continue
            pending.extend(item.child(i) for i in reversed(range(item.childCount())))
        return tuple(result)


class OrderSave(QObject):
    """Keep the last requested order separate from the last verified catalog."""

    def __init__(self, host, request, drop):
        super().__init__(host.usb_device_pages)
        self.host = host
        self.request = request
        self.original = self.saved = drop.snapshot
        host.usb_device_pages._playlist_order_drafts[request.device] = self
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.start)
        self.worker = None
        self.desired = drop.order

    def submit(self, drop):
        if (drop.attachment != self.request.mount or drop.role != self.request.role
                or drop.snapshot.native is not self.original.native):
            return
        self.desired = drop.order
        drop.accepted = True
        if self.worker is None:
            self.timer.start(150)

    def start(self):
        from .cdj import CdjWorker, _format_paths_owned
        w = self.host
        req = self.request
        if (w._usb_view_cache.get(req.device) is not self.original
                or not req.current(w) or _format_paths_owned(w)):
            self.finish('USB or source changed. Review the playlist order and retry.')
            return
        if self.desired == preorder(self.saved.native.playlists):
            self.publish_when_idle()
            return
        if (w._device_coordinator.owned(req.device)
                or getattr(w, '_cdj_worker', None) is not None
                or getattr(w, '_dev_scan_worker', None) is not None):
            self.timer.start(100)
            return
        desired = self.desired
        before = self.saved
        recovery = w._data_file.parent / 'cdj-recovery'

        def publish(cancel, progress):
            from soundbox import cdj_export, cdj_transaction
            from soundbox.operation_control import CommittedOperationError, OperationCancelled
            from .usb_device_view import read_native_usb_snapshot
            if cancel() or not req.current(w):
                raise OperationCancelled('USB order save stopped before planning')
            plan = cdj_export.plan_playlist_reorder(
                req.device, desired, token=req.token, volume_uuid=req.volume_uuid,
                target_role=req.role, sources=tuple(req.source[1]), recovery_root=recovery,
                expected_catalog_files=dict(before.native.files), should_cancel=cancel)
            try:
                if cancel() or not req.current(w) or _format_paths_owned(w):
                    raise OperationCancelled('USB order save stopped before publication')
                if plan.requires_commit:
                    cdj_transaction.commit(plan, should_cancel=cancel, on_progress=progress)
            finally:
                plan.close()
            try:
                snapshot = read_native_usb_snapshot(req.device, req.token, before.facts)
                if (snapshot.error or not snapshot.native
                        or preorder(snapshot.native.playlists) != desired):
                    raise RuntimeError(snapshot.error or 'USB order readback did not match')
            except Exception as error:
                raise CommittedOperationError(
                    f'USB order published. Refresh needed to verify it. {error}') from error
            return snapshot

        worker = self.worker = w._cdj_worker = CdjWorker(publish)
        worker.finished.connect(self.join)
        w._release_eject_ready()
        try:
            w._start_device_worker(worker, req.device, 'commit-cdj-order')
        except RuntimeError as error:
            if worker.isRunning() or worker.isFinished():
                worker.cancel()
                return
            w._device_coordinator.finished(worker)
            w._cdj_worker = self.worker = None
            worker.deleteLater()
            self.finish(str(error))

    def join(self):
        worker = self.worker
        host = self.host
        self.worker = None
        host._finish_device_result_worker('_cdj_worker', worker, self.completed)
        if host._shutting_down or host._device_coordinator.mounts.get(self.request.device) != self.request.mount:
            self.finish('USB disconnected. Check the playlist order after reconnecting.')

    def completed(self, result):
        if isinstance(result, Exception):
            self.finish(str(result) or 'USB order save stopped')
            return
        self.saved = result
        if self.host._usb_view_cache.get(self.request.device) is not self.original:
            self.finish('USB changed during the save. Refreshing playlist order.')
            return
        if self.desired != preorder(result.native.playlists):
            self.timer.start(0)
        else:
            self.publish_when_idle()

    def publish_when_idle(self):
        tree = self.host.usb_device_pages.playlist_tree
        pressing = tree._container_press is not None and QApplication.mouseButtons() & Qt.LeftButton
        if tree.pages._snapshot is self.original and (tree._drag_active or pressing):
            self.timer.start(50)
            return
        self.finish()

    def finish(self, error=''):
        host = self.host
        dev = self.request.device
        if host._usb_orders.get(dev) is not self:
            return
        del host._usb_orders[dev]
        pages = host.usb_device_pages
        pages._playlist_order_drafts.pop(dev, None)
        self.timer.stop()
        self.deleteLater()
        if host._shutting_down:
            return
        attached = host._device_coordinator.mounts.get(dev) == self.request.mount
        if attached:
            if host._usb_view_cache.get(dev) is self.original:
                snapshot = self.saved
                if error:
                    # Rebuild the last verified tree to undo the optimistic move.
                    snapshot = replace(snapshot, native=replace(snapshot.native), refresh_status=error)
                host._usb_view_cache[dev] = snapshot
            if (host._current_device_path == dev
                    and (host._current_device_role or 'generic_usb') == self.request.role):
                host._present_usb_device(dev)
            from .cdj import cdj_suspended
            if error and not cdj_suspended(host, dev):
                host._usb_view_requests.add(dev)
                host._refresh_devices()
        host._update_device_action_state()
        host._flash_status(error or 'USB playlist order saved', 15 if error else 2)

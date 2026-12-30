"""Device browser + eject (mixin for MainWindow): the on-device file
manager (rename / new folder / assign artist / threaded delete) and the
QProcess-based normal macOS eject.

Every destructive action is guarded to paths STRICTLY inside an external
device (_on_external_device) — system volumes and mount roots are unreachable.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtWidgets import QFileSystemModel, QInputDialog, QMessageBox
from .choices import Menu as QMenu, exec_transient_menu

from soundbox.paths import sanitize_component, top_level_paths
from soundbox.device_operations import DeviceCommand, Phase

from .devices import (
    _external_volume_of, _in_external_product_tree, _on_external_device,
)
from .mount_watch import mounted_volume_snapshot
from .workers import DeleteWorker, OneShotTask

LOG = logging.getLogger("soundbox")


class DeviceFileModel(QFileSystemModel):
    """Center header labels without changing file rows or browser authority."""

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        # QFileSystemModel's explicit left alignment overrides header defaults.
        if orientation == Qt.Horizontal and role == Qt.TextAlignmentRole:
            return int(Qt.AlignCenter)
        return super().headerData(section, orientation, role)


def _browser_entry_name(raw: str) -> str:
    """Validate one literal on-device name without silently rewriting it."""
    name = raw.strip()
    if (
        not name
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or "\0" in name
    ):
        raise ValueError("Enter one file or folder name, without slashes.")
    return name


class DeviceBrowserMixin:
    # Eject is independent of finalization: every required dashboard/sidebar
    # read must already be finished before the completion dialog appears. Keep
    # the full guard fail-closed in case the user explicitly starts a new read
    # or operation before ejecting.
    _EJECT_BLOCKING_WORKERS = (
        "export_worker", "_resync_worker", "_delete_worker", "_cdj_worker", "_usb_settings_worker",
        "_stock_plan_worker", "_stock_commit_worker",
        "_dual_plan_worker", "_dual_commit_worker",
        "_stock_delete_plan_worker", "_stock_delete_commit_worker",
        "_device_import_worker", "_device_verify_worker",
        "_stock_view_worker", "_dev_scan_worker",
    )

    def _erase_device(self, dev: str):
        """Explicitly erase every child of one selected writable volume."""
        from soundbox import sync as sync_mod
        volume = _external_volume_of(dev)
        if volume is None or volume != Path(dev).resolve():
            QMessageBox.critical(
                self, "Refused", "Will only erase a mounted external volume.")
            return
        profile = getattr(self, "_device_profiles", {}).get(dev)
        if profile is not None and getattr(profile, "has_stock_ipod", False):
            QMessageBox.warning(
                self, "iTunes is read-only",
                "SoundBox will not erase an iTunes/stock-iPod volume.")
            return
        if self._device_operation_owned():
            QMessageBox.warning(
                self, "Device busy",
                "Wait for the current SoundBox device operation to finish.")
            return
        if self._defer_device_operation_until_scan_finishes(
                lambda: self._erase_device(dev)):
            return
        sources = [
            track.path for track in (
                getattr(getattr(self, "lib", None), "tracks_by_id", {}) or {}
            ).values()
        ]
        try:
            # Bind destructive confirmation to this mount, not a reusable name.
            confirmed = sync_mod.DeviceSession(
                volume, sources, create=False, allow_external_roots=True)
        except (OSError, RuntimeError) as exc:
            QMessageBox.critical(self, 'Erase refused', str(exc))
            return
        name = volume.name
        answer = QMessageBox.question(
            self, "Erase entire device?",
            f"Permanently erase every file and folder on:\n\n"
            f"{name}\n{volume}\n\n"
            "This includes music, playlists, unknown files, and Rockbox "
            "firmware if present. This cannot be undone.\n\n"
            "SoundBox's source library will not be changed.",
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        if answer != QMessageBox.Yes:
            return
        self._release_eject_ready()
        self._deleting = True
        self.progress.setVisible(False)
        self._start_pulse("ERASING")
        worker = OneShotTask(
            lambda: sync_mod.erase_device_contents(
                volume, sources, expected_mount_identity=confirmed.mount_identity))
        self._delete_worker = worker
        worker.finished.connect(
            lambda w=worker, d=str(volume):
            self._finish_erase_device_worker(w, d))
        self._start_device_worker(worker, dev, "erase")

    def _on_erase_device_done(self, dev: str, result):
        self._deleting = False
        self._stop_pulse()
        self.progress.setVisible(False)
        if isinstance(result, Exception):
            self._erase_eject_pending = None
            QMessageBox.critical(self, "Erase failed", str(result))
            self._refresh_devices()
            return
        self._erase_eject_pending = dev
        self._flash_status("Device erased ✓")

    def _finish_erase_device_worker(self, worker, dev: str):
        result = getattr(worker, "result", None)
        self._finish_worker("_delete_worker", worker)
        self._on_erase_device_done(dev, result)
        if getattr(self, "_erase_eject_pending", None) == dev:
            self._erase_eject_pending = None
            # Start only after QThread has fully returned and our busy guard no
            # longer sees it. Eject requests a normal macOS unmount without a library scan.
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda d=dev: self._eject(d))

    def _eject_connection_probes(self, paths):
        """Only joined discovery callbacks can release a connection probe."""
        connections = vars(self).get('_device_connections')
        coordinator = self._device_coordinator
        if connections is None or connections.closed or coordinator.stopping:
            return ()
        probes = []
        for path in paths:
            worker = coordinator.probe_claims.get(path)
            if worker is None:
                continue
            if connections.discovery.get(path) is not worker:
                return ()
            probes.append(worker)
        return tuple(probes)

    def _eject_current(self):
        path = getattr(self, "_current_device_path", "")
        if not path:
            idx = self.fs_view.rootIndex()
            path = self.fs_model.filePath(idx)
        if path:
            self._eject(path)

    def _eject(self, dev: str):
        if getattr(self, '_shutting_down', False):return
        pages=vars(self).get('usb_device_pages')
        if pages is not None:pages.flush_auto_settings()
        settings=vars(self).get('usb_settings_controller')
        from .app import MainWindow
        physical_paths = MainWindow._physical_device_paths(self, dev)
        if physical_paths.intersection(vars(self).get('_usb_orders', {})):
            self._flash_status('Saving USB playlist order. Wait before ejecting.', 5)
            return
        if settings is not None and any(MainWindow._usb_settings_owned(self, path) for path in physical_paths):
            identity=self._device_coordinator.mounts.get(dev)
            owner=object();self._usb_settings_eject_wait=owner
            def resume():
                if (getattr(self,'_usb_settings_eject_wait',None) is not owner
                        or getattr(self,'_shutting_down',False)):return
                if self._device_coordinator.mounts.get(dev)!=identity:
                    self._usb_settings_eject_wait=None;return
                if any(MainWindow._usb_settings_owned(self, path) for path in physical_paths):
                    QTimer.singleShot(50,self,resume);return
                self._usb_settings_eject_wait=None;self._eject(dev)
            QTimer.singleShot(50,self,resume)
            return
        for name in ('_ipod_exports', '_cdj_exports'):
            controller = vars(self).get(name)
            if controller is not None and any(controller.owned(path) for path in physical_paths):
                QMessageBox.warning(self, 'Device busy',
                    'Wait for this device export and its accepted additions to finish.')
                return
        batch = getattr(self, '_export_batch', None)
        if batch and (batch.get('active') or {}).get('path') in physical_paths:return
        if self._device_coordinator.eject_pending:return
        if (getattr(self, '_usb_format_device', '') and
                dev in getattr(self, '_usb_format_volumes', (self._usb_format_device,))):
            QMessageBox.warning(self, 'USB is formatting', 'Wait for macOS to finish formatting this USB.')
            return
        refreshing = getattr(self, '_device_finalization_refreshing', False)
        finalizing = set(getattr(self, '_device_finalization_mounts', {})) if refreshing else set()
        bound_writers = any(state.phase not in {Phase.DISCOVERING, Phase.INSPECTING}
                            for state in self._device_coordinator.operations.values())
        unknown_writer = getattr(self, '_exporting', False) and not bound_writers
        if (finalizing & physical_paths or refreshing and not finalizing or unknown_writer):
            QMessageBox.warning(
                self, "Device busy",
                "Wait for the current SoundBox device operation to finish.")
            return
        # Never race device work. Finalization owns and finishes its dashboard
        # scan before success; Eject does not cancel or complete that work.
        readers = ("_dev_scan_worker", "_stock_view_worker", "_device_verify_worker")
        scan = None
        for name in readers:
            candidate = getattr(self, name, None)
            if candidate is None:
                continue
            state = self._device_coordinator.state_for(candidate)
            command = state.command if state is not None else getattr(candidate, 'device_command', None)
            if command is not None and command.target.path in physical_paths | {''}:
                scan = candidate
                break
        probes = DeviceBrowserMixin._eject_connection_probes(self, physical_paths)
        other_blockers = tuple(
            name for name in self._EJECT_BLOCKING_WORKERS
            if name not in readers
        )
        if (any(getattr(self, name, None) is not None
                and getattr(getattr(self, name), 'device_command', None) is None for name in other_blockers)
                or (not probes and physical_paths.intersection(self._device_coordinator.probe_claims))
                or any(state.command.target.path in physical_paths | {''} and state.worker is not scan
                       for state in self._device_coordinator.operations.values())):
            QMessageBox.warning(
                self, "Device busy",
                "Wait for the current SoundBox device operation to finish.")
            return
        identity = self._device_coordinator.mounts.get(dev)
        if identity is None:
            self._flash_status('The device changed. Select the current device before ejecting.', 10)
            return
        owner = object()
        self._eject_owner = owner
        self._eject_session = identity
        self._eject_owns_status = not getattr(self, '_exporting', False)
        self._device_coordinator.eject_pending = dev
        self._device_coordinator.eject_paths = set(physical_paths)
        if scan is not None or probes:
            readers_pending = probes if scan is None else (*probes, scan)
            remaining = len(readers_pending)
            mount_rows = {row for row in getattr(self, '_mount_snapshot', ()) or ()
                          if row[0] in physical_paths}
            # A recurring read-only health poll is not a user operation. Queue
            # Eject behind its actual QThread.finished boundary and suppress a
            # replacement poll; never punish a click with a busy modal.
            # Stop background discovery at its next safe boundary. Eject
            # starts no verification, catalog refresh or source comparison.
            if scan is getattr(self, '_dev_scan_worker', None) and hasattr(scan, 'cancel'):
                scan.cancel()
            for path in physical_paths:self._stock_view_pending.pop(path, None)
            if self._eject_owns_status:
                self._exporting = True
                self._start_pulse("Waiting to eject")

            def resume():
                nonlocal remaining
                remaining -= 1
                if remaining != 0:
                    return
                if self._eject_owner is not owner or self._eject_session != identity:return
                changed = False
                if probes:
                    current = mounted_volume_snapshot()
                    changed = (current is None or not any(row[0] == dev for row in mount_rows)
                               or MainWindow._physical_device_paths(self, dev, snapshot=current) != physical_paths
                               or mount_rows != {row for row in current if row[0] in physical_paths})
                if (changed or getattr(self, '_shutting_down', False)
                        or self._device_coordinator.mounts.get(dev) != identity):
                    if self._finish_eject_attempt(dev, identity=identity, owner=owner):
                        self._stop_pulse(force=True)
                        if not getattr(self, '_shutting_down', False):
                            self._flash_status('The device changed. Select the current device before ejecting.', 10)
                    return
                self._begin_macos_eject(dev)

            for reader in readers_pending:
                callbacks = getattr(reader, '_eject_resume_callbacks', None)
                if callbacks is None:
                    callbacks = []
                    reader._eject_resume_callbacks = callbacks
                callbacks.append(resume)
            return
        if self._eject_owns_status:self._exporting = True
        # macOS eject flushes the filesystem. Library integrity is independent
        # of whether an idle mount can be released.
        self._begin_macos_eject(dev)

    def _begin_macos_eject(self, dev: str):
        coordinator = self._device_coordinator
        identity = getattr(self, '_eject_session', None)
        owner = getattr(self, '_eject_owner', None)
        if (owner is None or identity is None or identity.path != dev
                or coordinator.mounts.get(dev) != identity):
            if self._finish_eject_attempt(dev, identity=identity, owner=owner):
                self._stop_pulse(force=True)
                self._flash_status('The device changed. Select the current device before ejecting.', 10)
            return
        owns_status = getattr(self, '_eject_owns_status', True)
        if owns_status:
            self.fs_view.setRootIndex(self.fs_model.setRootPath(""))
            self._start_pulse("Ejecting")
        process = QProcess(self)
        self._eject_proc = process
        command = DeviceCommand(identity, 'eject')
        terminal = False
        def finish(success):
            nonlocal terminal
            if terminal:return
            terminal = True
            current = coordinator.current(command)
            detached = getattr(self, '_eject_detached', None) == identity
            if not self._finish_eject_attempt(
                    dev, process=process, identity=identity, owner=owner):return
            if getattr(self, '_shutting_down', False):return
            if owns_status:self._stop_pulse(force=True)
            mounted = coordinator.mounts.get(dev)
            if mounted is None:
                # macOS can remove the mount before diskutil finishes. Confirm
                # absence independently and never retire a replacement by path.
                mounts = mounted_volume_snapshot()
                absent = mounts is not None and not any(row[0] == dev for row in mounts)
                if detached:
                    self._retire_ejected_device(dev, detached=True)
                    connections = vars(self).get('_device_connections')
                    if connections is not None and not absent:
                        connections.eject_finished(dev)
                if absent:
                    footer = vars(self).get('_device_export_footer')
                    if footer is not None and not detached:
                        footer.retire_attachment(identity)
                    if owns_status:
                        if self._eject_ready_device == dev:
                            self._eject_ready_device = ''
                        if success:
                            self._flash_status('Ejected ✓')
                        else:
                            self._flash_status('Device disconnected. macOS did not confirm eject.', 10)
                    return
            if not current or mounted != identity:
                if owns_status:
                    self._flash_status('The device changed while ejecting. Select the current device again.', 10)
                return
            if success:
                self._retire_ejected_device(dev)
                if owns_status:self._flash_status('Ejected ✓')
            else:
                error = bytes(process.readAllStandardError()).decode(errors='replace')
                QMessageBox.warning(self, 'Eject failed',
                                    error or 'Could not eject. Close any app using the device.')
                if (coordinator.active is None and getattr(self, '_eject_owner', None) is None
                        and not self._exporting and not getattr(self, '_device_finalization_refreshing', False)):
                    self._set_status_text('Ready')
        try:
            coordinator.begin(command, process, Phase.EJECTING, independent=not owns_status)
        except RuntimeError:
            finish(False)
            return
        process.finished.connect(lambda code, status: finish(
            code == 0 and getattr(status, 'value', status) == 0))
        process.errorOccurred.connect(
            lambda _error: finish(False) if process.state() == QProcess.NotRunning else None)
        process.start('diskutil', ['eject', dev])

    def _disconnect_attachment(self, path: str):
        """Retire status for the observed attachment, including off-page eject."""
        coordinator = self._device_coordinator
        footer = vars(self).get('_device_export_footer')
        identity = coordinator.mounts.get(path)
        if (identity is not None and identity == getattr(self, '_eject_session', None)
                and getattr(self, '_eject_proc', None) is not None):
            self._eject_detached = identity
        coordinator.disconnect(path)
        manager = vars(self).get('_ipod_exports')
        if identity is not None and manager is not None:
            target = manager.targets.get((path, identity.mount_epoch))
            if target is not None and target.sync_prompt is not None:
                target.sync_prompt.reject()
        vars(self).get('_ipod_write_failures', {}).pop(path, None)
        vars(self).get('_cdj_write_failures', {}).pop(path, None)
        if identity is not None and footer is not None:
            footer.retire_attachment(identity)

    def _retire_ejected_device(self, dev: str, *, detached=False):
        """Retire one mount, then keep a visible device page on its neighbor."""
        from .devices import forget_device_mount
        from .trees import COLLECTION_ROLE, DEVPATH_ROLE, DEVROLE_ROLE
        rows=[self.device_tree.topLevelItem(i) for i in range(self.device_tree.topLevelItemCount())]
        focused=(self._current_device_path==dev and self.stack.currentIndex()==1)
        origin=next((i for i,item in enumerate(rows) if item.data(0,DEVPATH_ROLE)==dev
                     and (item.data(0,DEVROLE_ROLE) or '')==getattr(self,'_current_device_role','')),0)
        neighbor=next((item for item in (*rows[origin+1:],*reversed(rows[:origin]))
                       if item.data(0,DEVPATH_ROLE)!=dev),None) if focused else None
        if not detached:
            DeviceBrowserMixin._disconnect_attachment(self, dev)
            forget_device_mount(dev)
        for index in range(self.device_tree.topLevelItemCount() - 1, -1, -1):
            if self.device_tree.topLevelItem(index).data(0, DEVPATH_ROLE) == dev:
                self.device_tree.takeTopLevelItem(index)
        for name in ('_device_profiles', '_device_mount_tokens', '_drift_cache',
                     '_usb_device_rows', '_usb_view_cache', '_stock_view_cache',
                     '_stock_catalog_witness_cache', '_stock_view_failures',
                     '_stock_view_pending', '_dual_sync_queue'):
            getattr(self, name).pop(dev, None)
        self._usb_view_requests.discard(dev)
        self._stock_view_warming.discard(dev)
        if self._current_device_path == dev:
            self._current_device_path = ''
            self._current_device_role = ''
            self._stock_snapshot = None
            if focused:self.stack.setCurrentIndex(0)
        self._set_device_poll_interval(bool(self._device_profiles))
        self._update_device_action_state()
        self._discard_stock_view_callbacks(dev, 'The device was ejected before its refresh completed')
        if focused and neighbor is not None:
            self.device_tree.setCurrentItem(neighbor)
            self._on_device_click(neighbor,0)
        elif focused and getattr(self,'lib',None) is not None:
            # Select Collection through its ordinary prepared presentation,
            # including when it was still current but visually deselected.
            collection=self.sb_tree.topLevelItem(0)
            if collection is not None and collection.data(0,COLLECTION_ROLE):
                blocked=self.sb_tree.blockSignals(True)
                try:self.sb_tree.setCurrentItem(collection)
                finally:self.sb_tree.blockSignals(blocked)
                self._on_custom_select(collection,None)

    def _finish_eject_attempt(self, dev: str, *, process=None, identity=None, owner=None) -> bool:
        if process is None:process = getattr(self, '_eject_proc', None)
        if identity is None:identity = getattr(self, '_eject_session', None)
        if owner is None:owner = getattr(self, '_eject_owner', None)
        coordinator = self._device_coordinator
        active = coordinator.active
        controls_owned = getattr(self, '_eject_owns_status', True) and (active is None or active.worker is process)
        if process is not None:coordinator.finished(process)
        owned = (owner is not None and getattr(self, '_eject_owner', None) is owner
                 and getattr(self, '_eject_session', None) == identity
                 and (process is None or getattr(self, '_eject_proc', None) is process))
        if process is not None:
            if getattr(self, '_eject_proc', None) is process:self._eject_proc = None
            process.deleteLater()
        if not owned:return False
        self._eject_owner = None
        self._eject_session = None
        self._eject_detached = None
        if coordinator.eject_pending == dev:
            coordinator.eject_pending = ''
            coordinator.eject_paths.clear()
        if (controls_owned and identity is not None and coordinator.mounts.get(dev) == identity
                and getattr(self, '_eject_ready_device', '') == dev):
            self._eject_ready_device = ""
        if controls_owned:self._exporting = False
        self._update_device_action_state()
        return True

    # ---------- device browser management ----------
    def _browser_menu(self, pos):
        from soundbox import imports as import_mod
        idx = self.fs_view.indexAt(pos)
        sel = self.fs_view.selectionModel().selectedRows()
        if not sel and idx.isValid():  # nothing selected → act on row under cursor
            sel = [idx]
        paths = [Path(self.fs_model.filePath(i)) for i in sel]
        menu = QMenu(self)

        # rekordbox/CDJ owns /PIONEER. Keep it visible for honest capacity and
        # Finder-style browsing, but expose no SoundBox action within the tree.
        if any(_in_external_product_tree(path) for path in paths):
            return

        if len(paths) > 1:  # multi-select → delete only
            if all(import_mod.is_audio(p) or p.suffix.lower() == ".m3u8"
                   for p in paths):
                menu.addAction(
                    f"Import {len(paths)} to SoundBox…",
                    lambda: self._import_device_paths(paths))
            menu.addAction(f"Delete {len(paths)} items", lambda: self._delete_paths(paths))
        elif not paths:  # empty space → new folder at root
            root = Path(self.fs_model.filePath(self.fs_view.rootIndex()))
            menu.addAction("New Folder…", lambda d=root: self._new_folder(d))
        else:
            path = paths[0]
            if path.is_dir():
                menu.addAction("Edit", lambda i=idx: self._edit_name(i))
                menu.addAction("New Folder…", lambda p=path: self._new_folder(p))
                menu.addAction("Delete", lambda p=path: self._delete_paths([p]))
            else:  # audio file
                if import_mod.is_audio(path) or path.suffix.lower() == ".m3u8":
                    menu.addAction(
                        "Import to SoundBox…",
                        lambda p=path: self._import_device_paths([p]))
                if path.parent.name == "Unknown Artist":
                    menu.addAction("Assign Artist…", lambda p=path: self._assign_artist(p))
                menu.addAction("Delete", lambda p=path: self._delete_paths([p]))

        exec_transient_menu(menu, self.fs_view.mapToGlobal(pos))

    def _import_device_paths(self, paths: list[Path]):
        from soundbox import imports as import_mod
        if (not paths
                or any(_external_volume_of(path) is None for path in paths)
                or any(_in_external_product_tree(path) for path in paths)):
            return
        if self._device_operation_owned():
            return
        if self._defer_device_operation_until_scan_finishes(
                lambda: self._import_device_paths(paths)):
            return
        self._release_eject_ready()
        self._start_pulse("IMPORTING")
        w = OneShotTask(lambda: import_mod.copy_from_device(paths))
        self._device_import_worker = w
        w.finished.connect(
            lambda ww=w: self._finish_device_result_worker(
                "_device_import_worker", ww, self._on_device_imported))
        self._start_device_worker(w, str(_external_volume_of(paths[0])), "import")

    def _on_device_imported(self, result):
        self._stop_pulse()
        if isinstance(result, Exception):
            QMessageBox.warning(self, "Import failed", str(result))
            return
        # Register the SoundBox-owned copies; the device and original Finder
        # files remain untouched.
        self._import_files([str(path) for path in result])

    def _start_browser_mutation(self, session, mutate, label: str):
        if self._device_operation_owned():
            QMessageBox.warning(self, "Device busy", "Wait for the current device operation.")
            return
        if self._defer_device_operation_until_scan_finishes(
                lambda: self._start_browser_mutation(session, mutate, label)):
            return

        def execute():
            session.revalidate()
            mutate()
            session.revalidate()

        def complete(result):
            self._deleting = False
            self._stop_pulse()
            if isinstance(result, Exception):
                QMessageBox.warning(self, f"{label} failed", str(result))
            else:
                self._flash_status(f"{label} complete")
            self._refresh_devices()

        self._release_eject_ready()
        self._deleting = True
        self._start_pulse(label)
        worker = OneShotTask(execute)
        self._delete_worker = worker
        worker.finished.connect(lambda w=worker: self._finish_device_result_worker(
            "_delete_worker", w, complete))
        self._start_device_worker(worker, str(session.target), "browser-mutation")

    def _edit_name(self, index):
        from soundbox import sync as sync_mod
        path = Path(self.fs_model.filePath(index))
        if (
            not _on_external_device(path)
            or _in_external_product_tree(path)
        ):
            QMessageBox.critical(
                self, "Refused", "Can only rename items on external devices.")
            return
        if self._device_operation_owned():
            QMessageBox.warning(
                self, "Device busy",
                "Wait for the current SoundBox device operation to finish.")
            return
        if self._defer_device_operation_until_scan_finishes(
                lambda: self._edit_name(index)):
            return
        volume = _external_volume_of(path)
        if volume is None:
            return
        try:
            session = sync_mod.DeviceSession(volume, [], create=False)
            source = session.guard(path)
            relative = source.relative_to(session.target)
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.critical(self, "Rename refused", str(exc))
            return
        raw, ok = QInputDialog.getText(
            self, "Rename", "Name:", text=path.name)
        if not ok:
            return
        try:
            name = _browser_entry_name(raw)
        except ValueError as exc:
            QMessageBox.critical(self, "Rename failed", str(exc))
            return

        def rename():
            destination = session.guard(relative.with_name(name))
            same_entry = False
            if destination.exists():
                same_entry = os.path.samefile(source, destination)
                if not same_entry:
                    raise FileExistsError(f"An item named {name!r} already exists.")
            if source != destination:
                source.rename(destination)

        self._start_browser_mutation(session, rename, "Rename")

    def _assign_artist(self, path: Path):
        # Move an audio file out of Unknown Artist into /Music/<Artist>/ on the device.
        from soundbox import sync as sync_mod
        if (
            not _on_external_device(path)
            or _in_external_product_tree(path)
        ):
            QMessageBox.critical(self, "Refused", "Can only edit external devices.")
            return
        if self._device_operation_owned():
            QMessageBox.warning(
                self, "Device busy",
                "Wait for the current SoundBox device operation to finish.")
            return
        if self._defer_device_operation_until_scan_finishes(
                lambda: self._assign_artist(path)):
            return
        volume = _external_volume_of(path)
        if volume is None:
            return
        try:
            session = sync_mod.DeviceSession(volume, [], create=False)
            source = session.guard(path)
            relative = source.relative_to(session.target)
            if (
                len(relative.parts) != 3
                or relative.parts[0].casefold() != "music"
                or relative.parts[1].casefold() != "unknown artist"
            ):
                raise RuntimeError(
                    "Assign Artist only moves /Music/Unknown Artist tracks.")
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.critical(self, "Assign refused", str(exc))
            return
        artist, ok = QInputDialog.getText(self, "Assign Artist", "Artist:")
        artist = sanitize_component(artist.strip()) if artist.strip() else ""
        if ok and artist:
            def assign():
                dest_dir = session.guard(Path("Music") / artist)
                destination = session.guard(Path("Music") / artist / relative.name)
                if destination.exists():
                    raise FileExistsError(f"{artist}/{relative.name} already exists.")
                dest_dir.mkdir(exist_ok=True)
                session.revalidate()
                source.rename(destination)

            self._start_browser_mutation(session, assign, "Assign artist")

    def _new_folder(self, parent: Path):
        from soundbox import sync as sync_mod
        if (
            _external_volume_of(parent) is None
            or _in_external_product_tree(parent)
        ):  # external volume or inside one, excluding another product's tree
            QMessageBox.critical(self, "Refused", "Can only create folders on external devices.")
            return
        if self._device_operation_owned():
            QMessageBox.warning(
                self, "Device busy",
                "Wait for the current SoundBox device operation to finish.")
            return
        if self._defer_device_operation_until_scan_finishes(
                lambda: self._new_folder(parent)):
            return
        volume = _external_volume_of(parent)
        if volume is None:
            return
        try:
            session = sync_mod.DeviceSession(volume, [], create=False)
            guarded_parent = session.guard(parent)
            relative_parent = guarded_parent.relative_to(session.target)
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.critical(self, "Create refused", str(exc))
            return
        name, ok = QInputDialog.getText(self, "New Folder", f"New folder in {parent.name}:")
        if not ok:
            return
        try:
            name = _browser_entry_name(name)
        except ValueError as exc:
            QMessageBox.critical(self, "Create failed", str(exc))
            return

        def create():
            destination = session.guard(relative_parent / name)
            destination.mkdir()

        self._start_browser_mutation(session, create, "Create folder")

    def _delete_paths(self, paths: list[Path]):
        # Safety: only ever delete items strictly INSIDE an external/ejectable volume
        # (never a mount root, never a system volume, never anything reachable by a
        # symlink out of the device). See _on_external_device.
        from soundbox import sync as sync_mod
        if (
            not paths
            or any(not _on_external_device(p) for p in paths)
            or any(_in_external_product_tree(p) for p in paths)
        ):
            QMessageBox.critical(self, "Refused",
                                 "Will only delete files inside an external device.")
            return
        if self._device_operation_owned():
            QMessageBox.warning(
                self, "Device busy",
                "Wait for the current SoundBox device operation to finish.")
            return
        if self._defer_device_operation_until_scan_finishes(
                lambda: self._delete_paths(paths)):
            return
        volumes = [_external_volume_of(path) for path in paths]
        if (
            any(volume is None for volume in volumes)
            or any(volume != volumes[0] for volume in volumes[1:])
        ):
            QMessageBox.critical(
                self, "Refused",
                "One delete action cannot span multiple devices.")
            return
        volume = volumes[0]
        assert volume is not None
        try:
            # Pin the confirmed mount identity before the modal opens. The
            # worker receives this exact authority rather than resolving the
            # same /Volumes name again after confirmation.
            session = sync_mod.DeviceSession(volume, [], create=False)
            relatives = [
                session.guard(path).relative_to(session.target)
                for path in paths
            ]
            # Make the confirmation count match the actual top-level work: if
            # a selected folder already contains another selected row, deleting
            # the folder is the one operation the user is authorizing.
            relatives = top_level_paths(relatives)
            paths = [session.target / relative for relative in relatives]
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.critical(self, "Delete refused", str(exc))
            return
        n = len(paths)
        preview = "\n".join(p.name for p in paths[:12]) + ("\n…" if n > 12 else "")
        if QMessageBox.question(self, "Delete",
                                f"Permanently delete {n} item(s)?\n\n{preview}") != QMessageBox.Yes:
            return
        self._release_eject_ready()
        dev = str(volume)
        w = DeleteWorker(session, relatives)
        self._delete_worker = w
        self._deleting = True  # owns the status label so bg art status doesn't fight it
        w.progress.connect(self._on_device_delete_progress)
        w.finished.connect(
            lambda ww=w, d=dev: self._finish_device_result_worker(
                "_delete_worker", ww,
                lambda result: self._on_delete_done(d, result)))
        # Path/target validation and explicit confirmation are the delete plan.
        self._set_device_progress(150)
        self._start_pulse("DELETING")
        self._start_device_worker(w, dev, "delete")

    def _on_device_delete_progress(self, done: int, total: int, _label: str):
        value = round(
            150 + 650 * min(max(0, done), max(1, total)) / max(1, total))
        self._set_device_progress(max(self.progress.value(), value))

    def _on_delete_done(self, dev: str, result):
        self._deleting = False
        self._stop_pulse()
        if isinstance(result, Exception):
            self.progress.setVisible(False)
            self._set_status_text("Delete failed")
            QMessageBox.critical(self, "Delete failed", str(result))
            self._refresh_devices()
            return
        errors = list(result.errors)
        complete_delete = (
            not result.cancelled
            and not errors
            and result.deleted == result.total
        )
        self._set_device_progress(800)

        def complete():
            if self.stack.currentIndex() == 1:
                self.fs_view.setRootIndex(
                    self.fs_model.setRootPath(self.fs_model.rootPath()))
            if result.cancelled:
                self._set_status_text("Delete cancelled")
                QMessageBox.information(
                    self, "Delete cancelled",
                    f"Deleted {result.deleted} of {result.total} item(s).")
            elif errors:
                self._set_status_text("Delete failed")
                QMessageBox.critical(
                    self, "Delete failed", "\n".join(errors[:10]))
            else:
                self._flash_status(f"Deleted {result.deleted}/{result.total} ✓")

        if dev:
            self._finalize_ipod_operation(
                dev, complete,
                terminal_text=(
                    "Complete ✓" if complete_delete else "Delete incomplete"))
        else:
            self.progress.setVisible(False)
            complete()

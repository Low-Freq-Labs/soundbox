"""Demanded role reads and attachment discovery independent of export writers.

Mount-table notifications request connection probes; they never authorize writes.
Busy volumes are excluded before stat/probing. CDJ snapshots own only their role,
retain last-good presentation, and retire through an actual joined TaskOwner.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import re
import time

from PySide6.QtCore import QObject, QTimer, Qt

from soundbox.device_operations import DeviceCommand, Phase
from soundbox.operation_control import CancellationEvent, CancellationReason, request_cancel
from .task_owner import TaskOwner
from .workers import DeviceScanWorker, OneShotTask


class DeviceConnections(QObject):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.tasks = TaskOwner(self)
        self.discovery = {}
        self._probe_signatures = {}
        self._known_signatures = {}
        self._observations = {}
        self._drift_inputs = {}
        self._completed = {}
        self._nonexternal = {}
        self._probe_retry_at = {}
        self._probe_failures = {}
        self._refresh_pending = False
        self._batch_active = False
        self.reads = {}
        self.closed = False
        self.failures = {}
        self.retry_at = {}
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.setInterval(3000)
        self.retry.timeout.connect(self.schedule)

    def schedule(self):
        host = self.host
        if self.closed or host._shutting_down or host._state_maintenance:
            return
        if host._device_mount_refresh_pending or self._refresh_pending:
            self._discover()
        for path in tuple(host._usb_view_requests):
            if path not in self.reads and time.monotonic() >= self.retry_at.get(path, 0):
                self._read(path)

    def refresh(self):
        """Begin a new requested status pass; internal continuations only schedule."""
        for path in tuple(self._completed):
            if path not in self.discovery and not self._busy(path):
                self._completed.pop(path, None)
        self._refresh_pending = True
        self.schedule()

    def eject_finished(self, path):
        """Probe a replacement that arrived while its predecessor owned eject."""
        if path not in (self._kernel_rows() or {}) or path in self.host._device_coordinator.mounts:
            return
        self._completed.pop(path, None)
        self._refresh_pending = True
        self.schedule()

    def _kernel_rows(self):
        snapshot = getattr(self.host, '_mount_snapshot', None)
        return None if snapshot is None else {row[0]: tuple(row[1:]) for row in snapshot}

    def _physical_key(self, path, present=None):
        present = self._kernel_rows() if present is None else present
        row = (present or {}).get(path)
        source = str(row[-1]) if row is not None else ''
        match = re.fullmatch(r'(?:/dev/)?(disk\d+)(?:s\d+)*', source)
        if match:
            return match[1]
        return self.host._device_coordinator.physical_devices.get(path, path)

    def _busy(self, path):
        host = self.host
        coordinator = host._device_coordinator
        if (path in vars(host).get('_usb_orders', {})
                or path in getattr(host, '_usb_format_volumes', ())
                or path == coordinator.eject_pending or path in coordinator.eject_paths):
            return True
        physical = self._physical_key(path)
        if any(not state.command.target.path or self._physical_key(state.command.target.path) == physical
               for state in coordinator.operations.values()):
            return True
        related = [target for target in (self._kernel_rows() or {})
                   if self._physical_key(target) == physical]
        for name in ('_ipod_exports', '_cdj_exports'):
            controller = vars(host).get(name)
            if controller is not None and any(controller.owned(target) for target in related):
                return True
        return False

    def _admitted_paths(self, present):
        from .devices import MAX_DEVICES
        host = self.host
        coordinator = host._device_coordinator
        known = set(host._usb_device_rows) | {
            path for path in coordinator.mounts if path in host._device_profiles}
        known.update(path for path, (signature, _row, _token) in self._observations.items()
                     if present.get(path) == signature)
        ordered = sorted(present, key=lambda path:(not self._busy(path), path not in known,
                                                   path.casefold(), path))
        selected = set()
        groups = set()
        for path in ordered:
            if self._nonexternal.get(path) == present[path] and path not in known:
                continue
            key = self._physical_key(path, present)
            if key in groups or len(groups) < MAX_DEVICES or self._busy(path):
                selected.add(path)
                groups.add(key)
        return selected

    def _discover(self):
        from .device_browser import DeviceBrowserMixin
        host = self.host
        coordinator = host._device_coordinator
        present = self._kernel_rows()
        if present is None:
            return  # An unavailable kernel observation cannot remove a mount.
        if not self._batch_active:
            self._completed.clear()
            self._batch_active = True
        self._refresh_pending = True
        for path in tuple(coordinator.mounts):
            if path not in present:
                DeviceBrowserMixin._disconnect_attachment(host, path)
        for path, previous in tuple(self._known_signatures.items()):
            if present.get(path) == previous:
                continue
            DeviceBrowserMixin._disconnect_attachment(host, path)
            from .devices import forget_device_mount
            forget_device_mount(path)
            for values in (self._known_signatures, self._drift_inputs, self._observations, self._completed,
                           self._nonexternal, self._probe_retry_at, self._probe_failures):
                values.pop(path, None)
        for path, worker in tuple(self.discovery.items()):
            signature = self._probe_signatures[path]
            if present.get(path) != signature:
                reason = CancellationReason.STALE if path in present else CancellationReason.DISCONNECTED
                request_cancel(worker.cancellation, reason)
                DeviceBrowserMixin._disconnect_attachment(host, path)
                # The old reader retains its own claim until actual join. A
                # new occupant of the same path cannot race its unfinished I/O.
        for path in coordinator.mounts:
            if path in present and (path in host._usb_device_rows or path in host._device_profiles):
                self._known_signatures.setdefault(path, present[path])
        self._publish()
        now = time.monotonic()
        admitted = self._admitted_paths(present)
        for path, signature in present.items():
            if path not in admitted:
                continue
            if path in self.discovery or self._busy(path):
                continue
            failed = vars(host).get('_ipod_write_failures', {}).get(path)
            if failed is None:
                failed = vars(host).get('_cdj_write_failures', {}).get(path)
            if failed is not None and coordinator.mounts.get(path) == failed:
                self._completed[path] = signature
                continue
            if self._completed.get(path) == signature:
                continue
            if now < self._probe_retry_at.get(path, 0):
                continue
            self._start_probe(path, signature)
        self._finish_batch()

    def _start_probe(self, path, signature):
        host = self.host
        coordinator = host._device_coordinator
        setup = getattr(host, 'usb_setup_controller', None)
        raw_models = getattr(host, 'settings', {}).get('stock_ipod_models')
        profile = host._device_profiles.get(path)
        from .devices import MISSING_STOCK_LIBRARY
        cached = getattr(host, '_stock_view_cache', {}).get(path)
        proposed = cached is not None and getattr(cached[0], 'first_export', None) is not None
        waiting = proposed or getattr(host, '_stock_view_failures', {}).get(path) == MISSING_STOCK_LIBRARY
        known = (path in host._usb_device_rows and not waiting
                 and (not getattr(profile, 'has_stock_ipod', False) or cached is not None))
        excluded = frozenset(target for target in (self._kernel_rows() or {}) if self._busy(target))
        worker = DeviceScanWorker(None, defer_playlists=True, only_paths=(path,), skip_paths=excluded,
            stock_models=raw_models if isinstance(raw_models, dict) else {},
            known_paths=(path,) if known else (),
            missing_catalogs=(path,) if waiting else (),
            known_mount_tokens={path: host._device_mount_tokens.get(path, 0)},
            usb_views={path: host._usb_view_cache[path]} if path in host._usb_view_cache else {},
            usb_requests=(path,) if path in host._usb_view_requests else (),
            prepare_usb=True,
            usb_setup_known=setup.known() if setup is not None else ())
        worker.cancellation = CancellationEvent()
        if coordinator.reserve_probes((path,), worker) != frozenset((path,)):
            worker.deleteLater()
            return
        identity = coordinator.mounts.get(path)
        previous = self._drift_inputs.pop(path, None)
        if known and identity is not None and profile is not None and profile.kind != 'generic_usb':
            lib = getattr(host, 'lib', None)
            source = (str(lib.source), lib.source_kind, lib.source_library_id) if lib is not None else None
            worker.drift_attachment = (identity, signature, profile.kind, source, coordinator.observation_epoch(path))
            worker.previous_drift = previous
        self.discovery[path] = worker
        self._known_signatures[path] = signature
        self._probe_signatures[path] = signature
        host._usb_view_requests.discard(path)
        worker.playlists_requested.connect(
            lambda captured, target=path: self._supply(target, captured), Qt.QueuedConnection)
        self.tasks.start(worker, lambda captured: self._probe_retired(path, signature, captured))

    def _supply(self, path, worker):
        current = (self.discovery.get(path) is worker and not self.closed
                   and not self.host._shutting_down and not worker.cancellation.is_set()
                   and (self._kernel_rows() or {}).get(path) == self._probe_signatures.get(path)
                   and self.host._device_coordinator.probe_claims.get(path) is worker)
        if not current:
            worker.cancel()
            return
        self.host._provide_device_scan_playlists(worker)

    def _probe_retired(self, path, signature, worker):
        try:
            self._finish_probe(path, signature, worker)
        finally:
            callbacks = getattr(worker, '_eject_resume_callbacks', ())
            worker._eject_resume_callbacks = []
            for callback in callbacks:
                QTimer.singleShot(0, self, callback)

    def _finish_probe(self, path, signature, worker):
        host = self.host
        coordinator = host._device_coordinator
        owned = (self.discovery.get(path) is worker
                 and coordinator.probe_claims.get(path) is worker)
        if self.discovery.get(path) is worker:
            del self.discovery[path]
            self._probe_signatures.pop(path, None)
        coordinator.release_probes(worker)
        if self.closed:
            return
        if (not owned or (self._kernel_rows() or {}).get(path) != signature
                or worker.cancellation.is_set()):
            self._publish()
            self.schedule()
            return
        rows = worker.results
        retry = worker.retry_discovery or rows is None
        if rows == [] and not retry:
            self._nonexternal[path] = signature
        elif rows:
            self._nonexternal.pop(path, None)
        if retry:
            count = self._probe_failures.get(path, 0) + 1
            self._probe_failures[path] = count
            delay = min(30, 3 * 2 ** min(count - 1, 4))
            self._probe_retry_at[path] = time.monotonic() + delay
            self.retry.setInterval(3000)
            self.retry.start()
        else:
            self._completed[path] = signature
            self._probe_retry_at.pop(path, None)
            self._probe_failures.pop(path, None)
        if rows is not None:
            comparison = worker.art_cache is None or worker.comparison_current(host.art_cache)
            source = ((str(host.lib.source), host.lib.source_kind, host.lib.source_library_id)
                      if getattr(host, 'lib', None) is not None else None)
            comparison = comparison and worker.captured_source_scope == source
            for name, observed_path, free, drift, profile in rows:
                if observed_path != path:
                    continue  # A bounded path request cannot publish another volume.
                observed = getattr(worker, 'observed_drift', None)
                if (comparison and drift is not None and observed is not None
                        and len(observed.capture[1]) <= 16 * 1024 * 1024):
                    self._drift_inputs[path] = observed
                row = (name, path, free, drift if comparison else None, profile)
                self._observations[path] = signature, row, worker.mount_tokens.get(path, 0)
                self._known_signatures[path] = signature
            for observed_path, snapshot in worker.usb_snapshots.items():
                if observed_path != path:
                    continue
                if path in vars(host).get('_usb_orders', {}):
                    continue
                previous = host._usb_view_cache.get(path)
                if (previous is not None and previous.mount_token == snapshot.mount_token
                        and snapshot.error and previous.native is not None):
                    snapshot = replace(previous, refresh_status=snapshot.error)
                host._usb_view_cache[path] = snapshot
            self._publish(fresh=path)
            setup = getattr(host, 'usb_setup_controller', None)
            if setup is not None:
                setup.consume(worker.usb_setup_results)
            if comparison and (worker.stock_status or worker.stock_comparison_errors):
                host._publish_stock_sync_observations(worker)
            for new_path in worker.new_paths:
                if new_path != path:
                    continue
                profile = host._device_profiles.get(path)
                if profile is None or not getattr(profile, 'has_stock_ipod', False):
                    continue
                cached = getattr(host, '_stock_view_cache', {}).get(path)
                if cached is not None:
                    if getattr(cached[0], 'first_export', None) is None:
                        continue
                    # A real catalog appeared while the proposed first export was visible.
                    host._stock_view_cache.pop(path)
                    host._stock_view_pending.pop(path, None)
                host._stock_view_warming.add(path)
                host._start_ipod_loading_status()
                host._read_stock_device_view(path, profile)
        self._finish_batch()
        self.schedule()

    def _publish(self, *, fresh=None):
        host = self.host
        present = self._kernel_rows()
        if present is None:
            return
        coordinator = host._device_coordinator
        admitted = self._admitted_paths(present)
        rows = {}
        tokens = {}
        for path, (name, free, drift, profile) in host._usb_device_rows.items():
            if (path in admitted and path in coordinator.mounts
                    and self._known_signatures.get(path) == present[path]):
                rows[path] = name, path, free, drift, profile
                tokens[path] = host._device_mount_tokens.get(path, 0)
        for path in coordinator.mounts:
            if (path in rows or path not in admitted
                    or self._known_signatures.get(path) != present[path]):
                continue
            profile = host._device_profiles.get(path)
            if profile is not None:
                rows[path] = Path(path).name, path, None, host._drift_cache.get(path), profile
                tokens[path] = host._device_mount_tokens.get(path, 0)
        for path, (signature, row, token) in self._observations.items():
            if path not in admitted or present.get(path) != signature:
                continue
            if path != fresh and path not in coordinator.mounts:
                continue
            # A new observation updates only its own row; a retained successful
            # path uses the host's newer dashboard/drift facts when available.
            if path == fresh or path not in rows:
                rows[path] = row
                tokens[path] = token
        host._on_devices_scanned(list(rows.values()), mount_tokens=tokens)

    def _finish_batch(self):
        present = self._kernel_rows()
        if present is None:
            return
        admitted = self._admitted_paths(present)
        pending = bool(self.discovery) or any(
            not self._busy(path) and self._completed.get(path) != present[path]
            for path in admitted)
        if pending:
            self._refresh_pending = True
            if self._probe_retry_at:
                self.retry.setInterval(3000)
                self.retry.start()
            return
        self._refresh_pending = False
        self._batch_active = False
        self.host._device_mount_refresh_pending = False

    def _read(self, path):
        host = self.host
        coordinator = host._device_coordinator
        identity = coordinator.mounts.get(path)
        if identity is None:
            return
        if vars(host).get('_cdj_write_failures', {}).get(path) == identity:
            host._usb_view_requests.discard(path)
            return
        from .devices import device_facts
        profile = host._device_profiles.get(path)
        if profile is None or profile.kind != 'generic_usb':
            return
        if (path in vars(host).get('_usb_orders', {})
                or coordinator.owned(path, 'cdj') or coordinator.eject_pending == path):
            return
        facts = device_facts(path, cached_only=True)
        from .usb_device_view import read_native_usb_snapshot
        worker = OneShotTask(lambda: read_native_usb_snapshot(path, identity.mount_token, facts))
        command = DeviceCommand(identity, 'inspect-usb', domain='cdj')
        state = coordinator.begin(command, worker, Phase.INSPECTING, independent=True)
        worker.cancellation = state.cancellation
        worker.device_command = command
        self.reads[path] = worker
        host._usb_view_requests.discard(path)

        def retired(captured):
            current = coordinator.current(command)
            coordinator.finished(captured)
            if self.reads.get(path) is captured:
                del self.reads[path]
            if self.closed or not current or path in vars(host).get('_usb_orders', {}):
                return
            result = captured.result
            previous = host._usb_view_cache.get(path)
            failed = isinstance(result, Exception) or bool(getattr(result, 'error', ''))
            if isinstance(result, Exception):
                from pathlib import Path
                from .usb_device_view import UsbSnapshot
                message = str(result) or type(result).__name__
                result = (replace(previous, refresh_status=message) if previous is not None else
                          UsbSnapshot(Path(path), identity.mount_token, facts, error=message))
            elif result.error and previous is not None and previous.mount_token == result.mount_token:
                result = replace(previous, refresh_status=result.error)
            if result is not None:
                host._usb_view_cache[path] = result
                if host._current_device_path == path:
                    host._present_usb_device(path)
            if failed:
                self.failures[path] = self.failures.get(path, 0) + 1
                if self.failures[path] < 5:
                    host._usb_view_requests.add(path)
                    delay = min(30000, 1000 * 2 ** self.failures[path])
                    self.retry_at[path] = time.monotonic() + delay / 1000
                    self.retry.setInterval(delay)
                    self.retry.start()
                else:
                    self.retry_at.pop(path, None)
            else:
                self.failures.pop(path, None)
                self.retry_at.pop(path, None)
            host._update_device_action_state()
            if not failed:
                self.schedule()

        self.tasks.start(worker, retired)

    def close(self):
        self.closed = True
        self.retry.stop()
        self.tasks.stop()

"""Independent native iPod owners over shared source/canonical services.

Each target retains its own legacy native orchestration fields and Qt workers.
The adapter's explicit shared capabilities keep source saves serialized without
borrowing another target's queue, cancellation, progress or finalization state.
"""
from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from types import MethodType
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QWidget

from soundbox.device_operations import DeviceCommand, Phase, adapter_result
from soundbox.export_session import SessionPhase
from soundbox.operation_control import CancellationReason, OperationCancelled, request_cancel
from soundbox.library import Playlist
from .devices import device_facts
from .device_export_footer import ExportPanel, get_device_export_footer

PENDING = 'ipod_export_intentions_v1'

# These methods own native orchestration only. Other host capabilities below
# are deliberately routed to the real source owner, rather than redispatched.
_NATIVE_METHODS = (
    '_finish_partial_ipod_export', '_publish_ipod_export_witness',
    '_on_dual_ipod_plan_progress',
    '_on_dual_ipod_progress', '_show_dual_ipod_failure',
    '_reset_dual_batch', '_start_next_confirmed_dual_job', '_pending_dual_export_capture',
    '_queue_dual_ipod_playlists', '_on_resync_done', '_on_resync_progress',
    '_read_stock_device_view',
    '_discard_stock_view_callbacks', '_stock_device_key', '_stored_stock_model',
    '_stock_write_access',
    '_finalize_ipod_operation', '_complete_ipod_export_presentation',
    '_ipod_export_success_status', '_finalize_device_operations',
)
_SHARED_METHODS = (
    '_sync_playlists', '_export_playlists', '_row_for', '_show_export_dialog',
    '_persist_rockbox_playlist_additions', '_schedule_settings_save',
    '_save', '_save_deferred', '_apply_settings_to_lib', '_refresh_custom',
    '_populate_tree', '_reload_current_view', '_view_playlist',
)
_SHARED_FIELDS = (
    'lib', 'titles', 'overrides', 'custom', 'settings', 'aliases', 'removals',
    'imported', 'hidden', 'hidden_dates', 'unification_controller', 'tag_controller',
    'metadata_controller', 'playlist_controller', 'shared_import_controller',
    'tag_definition_controller', 'prep_controller', 'native_analysis_controller', 'media_controller',
    '_analysis_worker', '_analysis_owner', '_metadata_admission', '_data_file',
    '_state_repository', '_state_committer', '_state_maintenance', '_state_publication',
    '_device_mount_tokens', '_device_profiles', '_stock_view_cache', '_drift_cache',
    '_stock_view_failures', '_stock_catalog_witness_cache', '_ipod_drift_display_source',
    '_ipod_drift_member_ids', '_usb_format_device', '_usb_format_volumes',
    'art_cache', 'stock_art_cache', 'stock_ipod_shadow_store', 'stock_catalog_witness_store',
    'rockbox_media_cache', 'rockbox_art_cache', 'fs_model', 'fs_view',
)
_WORKERS = (
    '_stock_plan_worker', '_stock_commit_worker', '_dual_plan_worker',
    '_dual_commit_worker', '_stock_view_worker', '_resync_worker', 'export_worker',
    '_stock_delete_plan_worker', '_stock_delete_commit_worker', '_device_verify_worker',
    '_eject_verify_worker',
)


def _selected_native_bindings(record):
    # Capture also fences retained device playlists. Only explicitly requested
    # identities can supersede an earlier request after verified publication.
    selected = {row.get('pid') for row in record['selection'] if row.get('pid')}
    return {(pid, uuid) for pid, uuid in record['playlist_bindings'] if pid in selected}


def _source(host):
    lib = host.lib
    return (str(lib.source), lib.source_kind, lib.source_library_id) if lib else None


def _verified_signing(host, path):
    cached = host._stock_view_cache.get(path)
    profile = getattr(cached[0], 'stock_format', None) if cached else None
    return str(profile.firewire_guid) if profile is not None and profile.signature_verified else ''


class _VisibleStack:
    def __init__(self, target):
        self.target = target

    def currentIndex(self):
        target = self.target
        return target.host.stack.currentIndex() if target.host._current_device_path == target.path else 0


class _VisibleCounts:
    """Keep measured facts local; project only the current target's ready page."""
    def __init__(self, target):
        self.target = target
        self._export_counts_attachment = None

    def set_export_counts(self, counts, *, attachment):
        self._export_counts_attachment = attachment if counts is not None else None
        target = self.target
        if (not target.current() or target.host._current_device_path != target.path
                or target.host._current_device_role != ''):
            return False
        pages = vars(target.host).get('stock_ipod_pages')
        return pages.set_export_counts(counts, attachment=attachment) if pages is not None else False

    def restore_playlist_order(self, token):
        target = self.target
        if target.current() and target.host._current_device_path == target.path:
            pages = vars(target.host).get('stock_ipod_pages')
            if pages is not None:
                pages.restore_playlist_order(token)

    def retain_playlist_order(self, token):
        target = self.target
        if target.current() and target.host._current_device_path == target.path:
            pages = vars(target.host).get('stock_ipod_pages')
            if pages is not None:
                pages.retain_playlist_order(token)


class IpodCoordinator:
    """One attachment/domain view; global exclusion remains authoritative."""
    def __init__(self, global_coordinator, identity):
        self.global_coordinator = global_coordinator
        self.identity = identity
        self.queued = deque()
        self._last_result = None

    @property
    def mounts(self):
        return self.global_coordinator.mounts

    @property
    def operations(self):
        return {key: state for key, state in self.global_coordinator.operations.items()
                if state.command.target == self.identity and state.command.domain == 'ipod'}

    @property
    def active(self):
        return next(iter(self.operations.values()), None)

    @property
    def primary(self):
        return self.active

    @property
    def busy(self):
        return self.active is not None

    @property
    def last_result(self):
        return self._last_result

    @last_result.setter
    def last_result(self, result):
        self._last_result = result
        self.global_coordinator.last_results[(self.identity.path, 'ipod')] = result

    @property
    def stopping(self):
        return self.global_coordinator.stopping

    @property
    def eject_pending(self):
        global_coordinator = self.global_coordinator
        path = self.identity.path
        return path if (global_coordinator.eject_pending == path or path in global_coordinator.eject_paths) else ''

    def owned(self, path=None, domain='ipod'):
        return self.global_coordinator.owned(self.identity.path if path in (None, '') else path, domain)

    def copy_allowed(self, command, excluding=None):
        if command.target != self.identity:
            return False
        return self.global_coordinator.copy_allowed(command, excluding=excluding)

    def bind_physical(self, path, identity):
        if path != self.identity.path:
            raise RuntimeError('Native physical facts belong to another target')
        return self.global_coordinator.bind_physical(path, identity)

    def current(self, command):
        return command.target == self.identity and self.global_coordinator.current(command)

    def state_for(self, worker):
        state = self.global_coordinator.state_for(worker)
        return state if state is not None and state.command.target == self.identity and state.command.domain == 'ipod' else None

    def begin(self, command, worker, phase, **_options):
        if command.target != self.identity or command.domain != 'ipod':
            raise RuntimeError('A native target cannot acquire another device or role')
        session_id = getattr(self, 'session_operation_id', None)
        if session_id:
            command = replace(command, operation_id=session_id)
        return self.global_coordinator.begin(command, worker, phase, independent=True)

    def handoff(self, predecessor, command, worker, phase):
        if self.state_for(predecessor) is None or command.target != self.identity or command.domain != 'ipod':
            raise RuntimeError('Native continuation lost its target owner')
        return self.global_coordinator.handoff(predecessor, command, worker, phase)

    def publish(self, worker, result):
        return self.state_for(worker) is not None and self.global_coordinator.publish(worker, result)

    def finished(self, worker):
        state = self.state_for(worker)
        if state is None:
            return False
        if state.result is not None:
            self._last_result = state.result
        return self.global_coordinator.finished(worker)

    def cancel(self, *, shutdown=False, worker=None, reason=None):
        reason = reason or (CancellationReason.SHUTDOWN if shutdown else CancellationReason.USER_CANCEL)
        states = tuple(self.operations.values()) if shutdown else (self.state_for(worker) if worker is not None else self.active,)
        for state in states:
            if state is not None:
                self.global_coordinator.cancel(worker=state.worker, reason=reason)
        self.queued.clear()

    def observe(self, identity):
        if identity != self.identity:
            raise RuntimeError('A native target cannot replace attachment authority')
        self.global_coordinator.observe(identity)


class IpodTarget(QWidget):
    """A retained native pipeline with explicit access to shared source services."""
    _ipod_target_context = True
    _EJECT_BLOCKING_WORKERS = _WORKERS

    def __init__(self, manager, identity):
        super().__init__(manager.host)
        self.manager = manager
        self.host = manager.host
        self.identity = identity
        self.path = identity.path
        self._device_coordinator = IpodCoordinator(self.host._device_coordinator, identity)
        self._closed = False
        self._invalidated = False
        self._checked_pending = False
        self.sync_prompt = None
        from .task_owner import TaskOwner
        self.tasks = TaskOwner(self)
        self._joined_deliveries = {}
        self.requests = deque()
        self.request = None
        self.result = None
        self._pending_admission = None
        self._pending_ack = False
        self._deferred_completion = None
        self._custody_id = None
        self._custody_record = None
        self._intention_records = {}
        self.native_session = None
        self.skipped_songs = {}
        self._early_additions = []
        for name in _WORKERS:
            setattr(self, name, None)
        self._dev_scan_worker = None
        self._exporting = False
        self._deleting = False
        self._cancelling = False
        self._dual_sync_queue = {}
        self._dual_active_device = ''
        self._dual_active_action = 'sync'
        self._dual_active_playlist_keys = set()
        self._dual_active_playlist_names = ()
        self._dual_active_preconfirmed = False
        self._dual_active_confirmed = False
        self._dual_active_track_total = 0
        self._dual_batch_generation = None
        self._dual_batch_keys = set()
        self._dual_batch_names = []
        self._dual_batch_results = []
        self._dual_batch_done_tracks = 0
        self._dual_batch_total_tracks = 0
        self._export_batch = None
        self._cdj_waiting = None
        self._source_sync_waiting = None
        self._cancelled_source_syncs = None
        self._pending_device_operation = None
        self._pending_device_operation_binding = None
        self._stock_view_worker = None
        self._stock_view_device = ''
        self._stock_view_callbacks = {}
        self._stock_view_pending = {}
        self._stock_view_warming = set()
        self._device_finalization_token = None
        self._device_finalization_mounts = {}
        self._device_finalization_refreshing = False
        self._device_finalization_error = None
        self._device_mount_refresh_pending = False
        self._eject_ready_device = ''
        self._ipod_export_device = ''
        self._ipod_export_progress = None
        self._ipod_completion = None
        self._last_device_completion = None
        self._playlist_order_drop = None
        self._status_generation = 0
        self._status_message = ''
        self._status_rate = ''
        self._pulse_message = ''
        self.stack = _VisibleStack(self)
        self.stock_ipod_pages = _VisibleCounts(self)
        self._pulse = QTimer(self)
        self.footer_key = (self.path, 'ipod', self.identity.mount_epoch)
        self.footer_panel = ExportPanel(self.host)
        # Dashboard preload registers this panel. Only begin() should reveal it.
        self.footer_panel.retired = True
        self._status_footer_layout = self.footer_panel.layout()
        self.progress = self.footer_panel.progress
        self.cancel_btn = self.footer_panel.cancel
        self.cancel_btn.clicked.connect(self.cancel)
        self.status_label = self.footer_panel.caption
        self.status_label.setText('Ready')
        self.progress.hide()
        self.cancel_btn.hide()
        self.hide()
        self._bind_native_methods()

    def _bind_native_methods(self):
        from .app import MainWindow
        from .export_dialog import ExportSelectionMixin
        for name in _NATIVE_METHODS:
            implementation = getattr(MainWindow, name, None) or getattr(ExportSelectionMixin, name)
            setattr(self, name, MethodType(implementation, self))
        for name in _SHARED_METHODS:
            if hasattr(self.host, name):
                setattr(self, name, getattr(self.host, name))
        self._merge_device_playlists = MainWindow._merge_device_playlists

    @property
    def _shutting_down(self):
        return self._closed or self.manager.closed or self.host._shutting_down

    @property
    def _current_device_path(self):
        return self.host._current_device_path

    @property
    def _current_device_role(self):
        return self.host._current_device_role

    @property
    def busy(self):
        return bool(self._device_coordinator.active or self._exporting or self._device_finalization_token
                    or self._source_sync_waiting or self._cancelled_source_syncs or self._pending_device_operation
                    or self._pending_admission or self._pending_ack
                    or self.native_session is not None and (self.native_session.holding or self.native_session.worker is not None)
                    or any(getattr(self, name) is not None for name in _WORKERS))

    def current(self):
        return not self._shutting_down and self.host._device_coordinator.mounts.get(self.path) == self.identity

    def _device_operation_owned(self, target=None, *, domain='ipod'):
        # The source-capture FIFO checks admission from inside its own request;
        # its waiting record is not a physical owner of itself.
        return bool(self._device_coordinator.owned(target, domain or 'ipod')
                    or self._device_finalization_token or self._pending_device_operation)

    def _set_status_text(self, text, *, force=False):
        if (self.native_session is not None and text in {'Complete ✓', 'Export Completed'}
                and self.native_session.model.snapshot().phase != SessionPhase.COMPLETE):
            text = 'Finalizing'
        self._status_generation += 1
        self._status_message = str(text)
        self.status_label.setText(self._status_message)
        self.manager.changed(self)
        if self.native_session is not None and not self.native_session.finishing:
            self.native_session.render()

    def _flash_status(self, text, _seconds=0, **_kwargs):
        self._set_status_text(text)

    _background_notice = _flash_status

    def _start_pulse(self, text, **_kwargs):
        self._pulse_message = text
        self._set_status_text(text)

    def _stop_pulse(self, **_kwargs):
        self._pulse.stop()

    def _set_status_count(self, *_args):
        return None  # The measured export caption already contains its song count.

    def _set_status_rate(self, *_args):
        return None

    def _set_device_progress(self, value):
        session = self.native_session
        if session is not None and session.kind in {'stock', 'dual'} and not session.finishing:
            # One snapshot owns the visible fill, including synchronous redraws.
            if session.initial is not None and not session.stopped:
                from .device_progress import IpodExportProgress
                display = self.progress.presentation
                display.preparation = max(display.preparation, min(IpodExportProgress.PLAN_END, value))
            session.render()
            return
        if session is not None and session.model.snapshot().phase != SessionPhase.COMPLETE:
            value = min(value, 990)
        self.progress.setRange(0, 1000)
        self.progress.setValue(max(0, min(1000, int(value))))
        self.progress.setVisible(True)
        if self.native_session is not None and not self.native_session.finishing:
            self.native_session.render()

    def _device_completion_message(self, title, text, *, attention=False, summary='', issues=()):
        self._last_device_completion = dict(title=title, text=text, attention=attention, summary=summary, issues=issues)
        self.status_label.setToolTip(text)

    def _defer_ipod_completion(self, presentation, *, expected_generation=None, attention=False):
        if self.native_session is None or self.native_session.model.snapshot().phase == SessionPhase.COMPLETE:
            return False
        self._deferred_completion = (presentation, expected_generation, attention)
        return True

    def _release_eject_ready(self):
        self._eject_ready_device = ''
        self._update_device_action_state()

    def _update_device_action_state(self):
        self.manager.changed(self)
        self.host._update_device_action_state()

    def _restore_edit_status(self):
        return None

    def _restore_playlist_order_drop(self, *_args):
        self._playlist_order_drop = None

    def _start_device_worker(self, worker, dev, intent):
        from .app import MainWindow
        if dev != self.path or not self.current():
            raise OperationCancelled('The native export attachment changed before worker admission')
        worker._task_owner_retirement = True
        self.tasks.adopt(worker, self._deliver_joined)
        try:
            if self.native_session is not None and intent.startswith('commit'):
                worker._native_session_steps = self.native_session.steps
            MainWindow._start_device_worker(self, worker, dev, intent)
            if self.native_session is not None and not self.native_session.finishing:
                self.native_session.render()
        except Exception:
            if not worker.isRunning() and not worker.isFinished():
                self._device_coordinator.finished(worker)
                for field in _WORKERS:
                    if getattr(self, field) is worker:
                        setattr(self, field, None)
                self.tasks._retire_worker(worker)
            raise

    def _after_join(self, worker, continuation):
        if worker in self._joined_deliveries:
            return
        self._joined_deliveries[worker] = continuation

    def _deliver_joined(self, worker):
        callback = self._joined_deliveries.pop(worker, None)
        if callback is not None:
            callback()
        # A detached worker's result callback is suppressed. Cancellation
        # before join could not retire its request while it still owned I/O.
        if self.request is not None and not self._shutting_down and not self.current():
            self.result = OperationCancelled('Device changed before final readback')
            if self._invalidated:
                self._maybe_finish_export_target()
            else:
                self._invalidated = True
                self.cancel(reason=CancellationReason.STALE)

    def _before_writer_launch(self):
        """Never retire an admitted writer, including one waiting for its copy turn."""
        if self._device_finalization_token is not None:
            return False
        for field in ('_stock_commit_worker', '_dual_commit_worker', 'export_worker',
                      '_stock_plan_worker', '_dual_plan_worker', '_resync_worker'):
            writer = getattr(self, field)
            if writer is None:
                continue
            if (self._device_coordinator.state_for(writer) is not None
                    or writer.isRunning() or writer.isFinished()):
                return False
            setattr(self, field, None)
        return True

    def _fail_native_start(self, error):
        if self.native_session is not None:
            reason = CancellationReason.USER_CANCEL if isinstance(error, OperationCancelled) else CancellationReason.FAILURE
            self.native_session.cancel(reason)
            self.native_session.finishing = True
        self._exporting = False
        self._cancelling = False
        self._stop_pulse()
        self.cancel_btn.hide()
        self._dual_sync_queue.clear()
        self._dual_active_device = ''
        self._dual_active_playlist_keys.clear()
        self._reset_dual_batch()
        self._export_target_result(self.path, error)
        self._flash_status('iPod export could not start — ' + str(error), 20)
        self._maybe_finish_export_target()

    def _finish_device_result_worker(self, attr, worker, callback):
        from .app import MainWindow
        def delivered(result):
            command = getattr(worker, 'device_command', None)
            if command is not None and (command.intent.startswith('commit') or command.intent in {'sync', 'export'}):
                self.result = result
            # Standalone Rockbox returns reports only after run() starts.
            # A refused launch or a cancelled wait has no report to unpack.
            if attr in {'export_worker', '_resync_worker'} and isinstance(result, Exception):
                self._fail_native_start(result)
                return
            if attr not in {'_stock_plan_worker', '_dual_plan_worker'} or isinstance(result, Exception):
                callback(result)
                return
            try:
                callback(result)
            except Exception as error:
                # A successful planner can still fail while constructing the
                # session or launching its writer. Use the normal failure path
                # while the reviewing worker still owns this handoff.
                if not self._before_writer_launch():
                    raise
                if attr == '_dual_plan_worker':
                    self._on_dual_ipod_plan(self.path, error)
                else:
                    self._on_stock_ipod_plan(self.path, error)
        self._after_join(worker, lambda: MainWindow._finish_device_result_worker(self, attr, worker, delivered))

    def _finish_stock_device_view_worker(self, worker):
        from .app import MainWindow
        self._after_join(worker, lambda: MainWindow._finish_stock_device_view_worker(self, worker))

    def _finish_worker(self, attr, worker):
        from .app import MainWindow
        MainWindow._finish_worker(self, attr, worker)

    def _defer_device_operation_until_scan_finishes(self, callback, *, target=''):
        if self.path not in self.host._device_coordinator.probe_claims:
            return False
        self._pending_device_operation = callback
        self._pending_device_operation_binding = (callback, self.path, self.identity)
        def resume():
            if self._pending_device_operation is not callback:
                return
            if not self.current():
                self._pending_device_operation = None
                self._pending_device_operation_binding = None
                self._export_target_result(self.path, OperationCancelled('The native attachment changed while waiting'))
                self._maybe_finish_export_target()
                return
            if self.path in self.host._device_coordinator.probe_claims:
                QTimer.singleShot(100, self, resume)
                return
            self._pending_device_operation = None
            self._pending_device_operation_binding = None
            callback()
        QTimer.singleShot(0, self, resume)
        return True

    def _on_stock_device_view(self, dev, result):
        self.host._on_stock_device_view(dev, result)
        publish = getattr(self.host, '_publish_ipod_lane_snapshot', None)
        if publish is not None:
            publish(dev)
        if not self._checked_pending and not isinstance(result, Exception) and dev in self.host._stock_view_cache:
            self._checked_pending = True
            if self.request is None and self.manager.needs_sync(dev):
                from .ipod_playlist_preview import offer_sync
                QTimer.singleShot(0, self, lambda: offer_sync(self))

    def _refresh_devices(self, **_kwargs):
        # A lane never launches an all-device scan as a side effect of its
        # completion. Mount discovery has its own root-owned event scheduler.
        publish = getattr(self.host, '_publish_ipod_lane_snapshot', None)
        if publish is not None:
            publish(self.path)

    def _refresh_device_surfaces(self, dev, *, after_finished=None, surface_progress=900):
        if dev != self.path:
            raise RuntimeError('Native finalization cannot refresh another target')
        if not self.current():
            self._device_finalization_error = OperationCancelled('The iPod changed during finalization')
            if after_finished:
                after_finished()
            return
        profile = self._device_profiles.get(dev)
        if getattr(profile, 'has_stock_ipod', False):
            def finished(error):
                if error is not None:
                    self._device_finalization_error = error
                self._set_device_progress(surface_progress)
                self._refresh_devices()
                if after_finished is not None:
                    after_finished()
            self._read_stock_device_view(dev, profile, after_result=finished)
        else:
            self._refresh_devices()
            if after_finished is not None:
                QTimer.singleShot(0, self, after_finished)

    def _export_target_result(self, dev, result):
        if dev != self.path:
            raise RuntimeError('Native result belongs to another target')
        self.result = result
        if (isinstance(result, Exception) and self.native_session is not None
                and not self.native_session.stopped):
            self.native_session.cancel(CancellationReason.FAILURE)
        if self.native_session is not None and not isinstance(result, Exception):
            from soundbox.stock_ipod import StockIpodCommitResult
            plan = getattr(self.native_session, 'plan', None)
            stock_plan = getattr(plan, 'stock', plan)
            stock_result = getattr(result, 'stock', result)
            if (isinstance(stock_result, StockIpodCommitResult)
                    and not getattr(plan, 'requires_commit', True)
                    and stock_result.committed_plan is stock_plan
                    and stock_result.database_sha256 == stock_plan.database_sha256_before
                    and not stock_result.cancelled):
                self._retain_native_result(result)
        self.manager.changed(self)

    def _suspend_failed_attachment(self, dev):
        if dev == self.path and self.current():
            # Remember the exact attachment. Eject and unrelated devices stay
            # available, and a fresh mount must acquire its own identity.
            self.host.__dict__.setdefault('_ipod_write_failures', {})[dev] = self.identity
            self._stock_view_pending.pop(dev, None)
            self._discard_stock_view_callbacks(dev, 'Reconnect the iPod after the write failure before refreshing.')
            self.requests.clear()

    def _retain_native_result(self, result):
        if getattr(result, 'device_write_interrupted', False):
            self._suspend_failed_attachment(self.path)
        self.result = result
        if not isinstance(result, Exception):
            outcome = adapter_result(DeviceCommand(self.identity, 'commit', domain='ipod'), result)
            self._device_coordinator.last_result = outcome
            state = self._device_coordinator.active
            if state is not None and state.phase == Phase.READY:
                state.result = outcome

    def _on_stock_ipod_commit(self, dev, result, *args, **kwargs):
        from .app import MainWindow
        self._retain_native_result(result)
        callback = lambda: MainWindow._on_stock_ipod_commit(self, dev, result, *args, **kwargs)
        if self.native_session is None or not self.native_session.committed(result, callback):
            callback()

    def _on_dual_ipod_commit(self, dev, result, *args, **kwargs):
        from .app import MainWindow
        self._retain_native_result(result)
        callback = lambda: MainWindow._on_dual_ipod_commit(self, dev, result, *args, **kwargs)
        if self.native_session is None or not self.native_session.committed(result, callback):
            callback()

    def _on_export_done(self, result):
        from .app import MainWindow
        if isinstance(result, list):
            for dev, report in result:
                if getattr(report, 'device_write_interrupted', False):
                    self._suspend_failed_attachment(dev)
        self.result = result
        self._device_coordinator.last_result = adapter_result(
            DeviceCommand(self.identity, 'export', domain='ipod'), result)
        callback = lambda: MainWindow._on_export_done(self, result)
        session = self.native_session
        if session is None or session.kind != 'rockbox' or not session.committed(result, callback):
            callback()

    def _on_progress(self, done, total, label):
        from .app import MainWindow
        MainWindow._on_progress(self, done, total, label)
        session = self.native_session
        if session is not None and session.kind == 'rockbox' and not session.finishing:
            session.render()

    def _validate_export_target(self, dev, facts):
        if (dev != self.path or not self.current() or not facts.writable
                or self.request is not None and facts.volume_uuid != self.request['volume_uuid']):
            raise OperationCancelled('The native export target changed')

    def _invoke_native(self, method, dev, *args, **kwargs):
        from .app import MainWindow
        capture = kwargs.get('_export_capture')
        def begin():
            if (capture is not None and self.native_session is None
                    and kwargs.get('action', 'sync') == 'sync'
                    and method in {'_begin_stock_ipod_sync', '_begin_dual_ipod_sync', '_begin_rockbox_ipod_sync'}
                    and not kwargs.get('resync', False)):
                if method == '_begin_rockbox_ipod_sync':
                    from .rockbox_export_session import StandaloneExportSession
                    self.native_session = StandaloneExportSession(self, capture)
                else:
                    from .ipod_export_session import NativeExportSession
                    kind = 'dual' if method == '_begin_dual_ipod_sync' else 'stock'
                    self.native_session = NativeExportSession(self, kind, capture)
                if self._early_additions:
                    self.native_session.add(self._early_additions)
                    self._early_additions.clear()
            return getattr(MainWindow, method)(self, dev, *args, **kwargs)
        if capture is not None and self._custody_id is None and kwargs.get('action', 'sync') == 'sync':
            def begin_saved():
                try:
                    begin()
                except Exception as error:
                    # Admission completes asynchronously, outside the original
                    # capture callback. The full saved request must survive.
                    if not self._before_writer_launch():
                        raise
                    self._fail_native_start(error)
            self._admit_intention(capture, begin_saved)
            return
        return begin()

    def can_prepare_native_successor(self, dev, kind):
        session = self.native_session
        return bool(dev == self.path and session is not None and session.kind == kind
                    and (kind == 'rockbox' or session.plan is not None) and session.current()
                    and not self._state_maintenance
                    and dev not in self.host._device_coordinator.probe_claims)

    def _on_stock_ipod_plan(self, dev, result, *, _export_capture=None, **kwargs):
        from .app import MainWindow
        if self.native_session is not None:
            if isinstance(result, Exception):
                self.native_session.cancel(CancellationReason.USER_CANCEL if isinstance(result, OperationCancelled)
                                           else CancellationReason.STALE)
            else:
                self.native_session.planned(result, _export_capture)
                if isinstance(result, tuple):
                    callback = lambda: MainWindow._on_stock_ipod_plan(self, dev, result,
                        _export_capture=_export_capture, **kwargs)
                    if self.native_session.committed(result[1], callback):
                        return
        MainWindow._on_stock_ipod_plan(self, dev, result, _export_capture=_export_capture, **kwargs)

    def _on_dual_ipod_plan(self, dev, result, *, _export_capture=None):
        from .app import MainWindow
        if self.native_session is not None:
            if isinstance(result, Exception):
                self.native_session.cancel(CancellationReason.USER_CANCEL if isinstance(result, OperationCancelled)
                                           else CancellationReason.STALE)
            else:
                self.native_session.planned(result, _export_capture)
                if isinstance(result, tuple):
                    callback = lambda: MainWindow._on_dual_ipod_plan(self, dev, result, _export_capture=_export_capture)
                    if self.native_session.committed(result[1], callback):
                        return
        MainWindow._on_dual_ipod_plan(self, dev, result, _export_capture=_export_capture)

    def _commit_stock_ipod_plan(self, dev, plan, **kwargs):
        from .app import MainWindow
        return MainWindow._commit_stock_ipod_plan(self, dev, plan, **kwargs)

    def _commit_dual_ipod_plan(self, dev, plan, **kwargs):
        from .app import MainWindow
        return MainWindow._commit_dual_ipod_plan(self, dev, plan, **kwargs)

    def _on_device_phase_progress(self, worker, stage, done, total, label):
        from .app import MainWindow
        MainWindow._on_device_phase_progress(self, worker, stage, done, total, label)
        session = self.native_session
        if session is not None and not session.finishing and self._device_coordinator.state_for(worker) is not None:
            session.observe(worker, stage, done, total, label)

    def _request_ipod_export_capture(self, kind, dev, playlists, **options):
        from .app import MainWindow
        from .ipod_export_capture import request_ipod_export
        from .export_wait import retire_source_presentation
        def failed(error, _request):
            self._export_target_result(dev, error)
            self._dual_sync_queue.clear()
            self._dual_active_device = ''
            self._dual_active_playlist_keys.clear()
            earlier_saved = MainWindow._ipod_earlier_exports_saved(self)
            self._reset_dual_batch()
            retire_source_presentation(self)
            self._exporting = False
            def report():
                self._flash_status(('iPod export stopped — earlier exports saved — ' if earlier_saved
                                    else 'iPod export stopped — ') + str(error), 20)
                self._maybe_finish_export_target()
            if earlier_saved and self.current() and not self._shutting_down:
                self._finalize_ipod_operation(dev, report, operation_failed=True)
            else:
                report()
        def ready(capture):
            try:
                capture.require_current(self, dev)
                getattr(self, f'_begin_{kind}_ipod_sync')(dev,
                    list(capture.selected_playlists), _export_capture=capture, **options)
            except Exception as error:
                failed(error, None)
        def cancelled(request):
            failed(OperationCancelled('iPod request cancelled'), request)
            return True
        try:
            return request_ipod_export(self, kind, dev, playlists, options=options,
                ready=ready, failed=failed, cancelled=cancelled)
        except Exception as error:
            failed(error, None)
            return True

    def _begin_stock_ipod_sync(self, dev, *args, **kwargs):
        return self._invoke_native('_begin_stock_ipod_sync', dev, *args, **kwargs)

    def _begin_dual_ipod_sync(self, dev, *args, **kwargs):
        return self._invoke_native('_begin_dual_ipod_sync', dev, *args, **kwargs)

    def _begin_rockbox_ipod_sync(self, dev, *args, **kwargs):
        return self._invoke_native('_begin_rockbox_ipod_sync', dev, *args, **kwargs)

    def _start_confirmed_dual_jobs(self, dev, *args, **kwargs):
        from .app import MainWindow
        return MainWindow._start_confirmed_dual_jobs(self, dev, *args, **kwargs)

    def _admit_intention(self, capture, continuation, *, failed_callback=None):
        if self._pending_admission is not None:
            raise RuntimeError('The native request already owns a canonical admission')
        capture.require_current(self, self.path)
        facts = device_facts(self.path, cached_only=True)
        cached = self._stock_view_cache.get(self.path)
        identity_key = getattr(cached[0], 'identity_key', '') if cached else ''
        if not facts.volume_uuid or not identity_key and capture.manifest_profile != 'rockbox':
            raise ValueError('A durable native export requires the observed device identity')
        record = dict(kind='soundbox-ipod-export-intention', version=1,
            id=uuid4().hex, source=list(capture.source), volume_uuid=facts.volume_uuid,
            identity_key=identity_key, profile=capture.manifest_profile or 'stock',
            signing_id=_verified_signing(self.host, self.path),
            selection=json.loads(capture.selection),
            playlist_bindings=[list(row) for row in capture.playlist_bindings],
            track_bindings=[list(row) for row in capture.track_bindings])
        self._pending_admission = record
        self._start_pulse('Saving iPod export request')
        self.cancel_btn.setVisible(True)
        committer = self.manager.committer()
        def current():
            return self.current() and self._pending_admission is record and _source(self) == tuple(record['source'])
        def failed(error):
            if self._pending_admission is record:
                self._pending_admission = None
            if failed_callback is not None:
                failed_callback(error)
                return
            self._export_target_result(self.path, error)
            self._flash_status('iPod request could not be saved — ' + str(error), 20)
            self._maybe_finish_export_target()
        def saved():
            self._pending_admission = None
            if self.native_session is not None and self.native_session.stopped:
                # This is a successor. Leave it pending for Sync without
                # replacing the joined predecessor's result or ACK owner.
                self._maybe_finish_export_target()
                return
            self._custody_id = record['id']
            self._custody_record = record
            self._intention_records[record['id']] = record
            if self._cancelling:
                self._cancelling = False
                self._export_target_result(self.path, OperationCancelled('Cancelled before device writes; Needs Sync'))
                self._flash_status('Cancelled — no songs saved · Needs Sync', 15)
                self._maybe_finish_export_target()
                return
            continuation()
        def submit():
            if not current():
                failed(OperationCancelled('Native source or attachment changed before durable admission'))
                return
            try:
                replacements = self._bind_local_intentions(record)
                self._bind_superseded_intentions(record)
                replacements[('settings', PENDING, record['id'])] = record
            except (ValueError, TypeError, KeyError) as error:
                failed(error)
                return
            if not committer.submit(replacements, (), saved, failed, current=current):
                QTimer.singleShot(100, self, submit)
        submit()

    def _bind_local_intentions(self, record):
        """Use the existing source-local registry, creating missing IDs durably."""
        from .browser_columns import KEY, encoded, source
        from uuid import UUID
        from soundbox.manifest import playlist_key
        namespace = encoded(source(self.lib))
        state = self.settings.get(KEY)
        if state is not None and (not isinstance(state, dict) or state.get('version') != 1):
            raise ValueError('The source playlist identity registry needs attention')
        state = state or {}
        maps = state.get('local_ids', {})
        if not isinstance(maps, dict) or not isinstance(maps.get(namespace, {}), dict):
            raise ValueError('The source playlist identity registry is malformed')
        local = maps.get(namespace, {})
        native = {identity for identity, _uuid in record['playlist_bindings']}
        replacements = {}
        bindings = []
        views = []
        source_bindings = []
        for raw in record['selection']:
            playlist = Playlist(**raw)
            key = playlist_key(playlist)
            if playlist.pid in native:
                continue
            if playlist.pid and self.lib.source_kind != 'rekordbox-db':
                source_bindings.append([key, playlist.pid])
                continue
            if playlist.name in self.custom and list(playlist.keys) == list(self.custom[playlist.name]):
                identity = local.get(playlist.name)
                if identity is None:
                    identity = str(uuid4())
                    if not state:
                        replacements[('settings', KEY, 'version')] = 1
                    replacements[('settings', KEY, 'local_ids', namespace, playlist.name)] = identity
                elif type(identity) is not str or str(UUID(identity)) != identity:
                    raise ValueError('The local playlist identity is unavailable; choose its current source row')
                bindings.append([key, namespace, identity])
                continue
            for view in ('collection', 'artists'):
                current_view = self.host._view_playlist(view)
                if current_view is not None and playlist_key(current_view) == key:
                    views.append([key, view])
                    break
            else:
                raise ValueError('The selected source playlist has no exact stable identity')
        record['local_playlist_bindings'] = bindings
        record['view_bindings'] = views
        record['source_playlist_bindings'] = source_bindings
        return replacements

    def _bind_superseded_intentions(self, record):
        native = _selected_native_bindings(record)
        local = {(row[1], row[2]) for row in record.get('local_playlist_bindings', ())}
        views = {row[1] for row in record.get('view_bindings', ())}
        source_ids = {row[1] for row in record.get('source_playlist_bindings', ())}
        superseded = []
        for previous in self.manager.pending(self.path):
            if previous.get('id') == record['id']:
                continue
            old_native = _selected_native_bindings(previous)
            old_local = {(row[1], row[2]) for row in previous.get('local_playlist_bindings', ())}
            old_views = {row[1] for row in previous.get('view_bindings', ())}
            old_source_ids = {row[1] for row in previous.get('source_playlist_bindings', ())}
            bound_count = len(old_native) + len(old_local) + len(old_views) + len(old_source_ids)
            if (bound_count and bound_count == len(previous.get('selection', ()))
                    and old_native <= native and old_local <= local and old_views <= views
                    and old_source_ids <= source_ids):
                payload = json.dumps(previous, sort_keys=True, separators=(',', ':')).encode()
                superseded.append(dict(id=previous['id'], sha256=hashlib.sha256(payload).hexdigest()))
        record['supersedes'] = superseded

    def _maybe_finish_export_target(self):
        if self.native_session is not None and self.native_session.holding and not self.native_session.stopped:
            return
        if self.request is None or self.busy:
            return
        if (self.native_session is not None and self.native_session.kind == 'dual'
                and self.native_session.retire_reads()):
            return
        if self._device_finalization_error is not None and not isinstance(self.result, Exception):
            self.result = self._device_finalization_error
        state_result = self._device_coordinator.last_result
        result = self.result
        complete = bool(state_result and state_result.committed and not state_result.cancelled and not state_result.failure
                        and not self._device_finalization_error and not isinstance(result, Exception)
                        and not getattr(result, 'cancelled', False))
        if complete and self._custody_id is not None:
            if (getattr(self.native_session, 'incomplete_ids', None)
                    and not self.native_session.committed_ids):
                self.manager.finished(self)
                return
            self._ack_intention()
            return
        self.manager.finished(self)

    def _ack_intention(self):
        if self._pending_ack:
            return
        self._pending_ack = True
        records = self._intention_records
        if self.native_session is not None and self.native_session.committed_ids:
            records = {key: row for key, row in records.items() if key in self.native_session.committed_ids}
        if not records:
            records = {self._custody_id: self._custody_record}
        operation_id, record = next(reversed(records.items()))
        self._custody_id, self._custody_record = operation_id, record
        def current():
            return self.current() and _source(self) == tuple(record['source']) and self._custody_id == operation_id and (
                self.settings.get(PENDING, {}).get(operation_id) == record)
        def failed(error):
            self._pending_ack = False
            self.result = error
            if self.native_session is not None:
                self.native_session.cancel(CancellationReason.FAILURE)
            self.progress.setValue(min(990, self.progress.value()))
            self._flash_status('Export saved; request acknowledgement needs attention — ' + str(error), 20)
            self.manager.finished(self)
        def saved():
            self._pending_ack = False
            self._custody_id = None
            self._custody_record = None
            if self.native_session is not None and self.native_session.holding and not self.native_session.stopped:
                self._exporting = True
                QTimer.singleShot(0, self, self.native_session.advance)
                return
            self.manager.finished(self)
        def submit():
            if not current():
                failed(RuntimeError('A newer source request retains its durable intention'))
                return
            pending = self.settings.get(PENDING, {})
            removals = [('settings', PENDING, key) for key, row in records.items() if pending.get(key) == row]
            for predecessor in (item for row in records.values() for item in row.get('supersedes', ())):
                previous = pending.get(predecessor['id'])
                if previous is None:
                    continue
                payload = json.dumps(previous, sort_keys=True, separators=(',', ':')).encode()
                if hashlib.sha256(payload).hexdigest() == predecessor['sha256']:
                    removals.append(('settings', PENDING, predecessor['id']))
            if not self.manager.committer().submit({}, tuple(dict.fromkeys(removals)), saved, failed, current=current):
                QTimer.singleShot(100, self, submit)
        submit()

    def cancel(self, *, reason=CancellationReason.USER_CANCEL):
        from .export_wait import cancel_source_syncs
        if self.sync_prompt is not None:
            self.sync_prompt.reject()
        self.cancel_btn.hide()
        self.requests.clear()
        self._early_additions.clear()
        session = self.native_session
        if session is not None:
            deferred = session.deferred
            session.cancel(reason)
            if deferred is not None and reason == CancellationReason.USER_CANCEL and self.current():
                # The writer joined successfully. Cancel only its additions,
                # keeping the ordinary final read and ACK of published work.
                session.cancelled_addition = True
                session.finishing = True
                cancel_source_syncs(self)
                if (self._exporting and self._device_coordinator.active is None
                        and not self._device_finalization_token and not self._pending_ack):
                    deferred()
                self._maybe_finish_export_target()
                return
            if deferred is not None:
                # A detached predecessor cannot be reread or acknowledged.
                self._exporting = False
                self.result = OperationCancelled('Device changed before final readback')
        if self._pending_admission is not None:
            # An admitted source save finishes before cancellation is observed;
            # its durable full intention must survive a zero-song Cancel.
            self._cancelling = True
            self._start_pulse('Saving cancelled export request')
            if self._device_coordinator.active is None:
                return
        cancel_source_syncs(self)
        self._device_coordinator.cancel(reason=reason)
        for name in _WORKERS:
            worker = getattr(self, name)
            if worker is not None and hasattr(worker, 'cancellation'):
                request_cancel(worker.cancellation, reason)
        self._dual_sync_queue.clear()
        self._cancelling = True
        self._start_pulse('Finalizing cancelled export')
        self._maybe_finish_export_target()

    def shutdown(self):
        self.cancel(reason=CancellationReason.SHUTDOWN)
        self._closed = True
        self.tasks.stop()
        for callback in tuple(self._stock_view_callbacks):
            self._discard_stock_view_callbacks(callback, 'Native target is closing')
        self.requests.clear()

    def drain(self):
        self.tasks.drain()
        reads = getattr(self.native_session, 'cloud_reads', None)
        if reads is not None:
            reads.close()


# A finite field list makes source ownership reviewable. No unknown attribute
# can silently turn into a shared MainWindow field or another target's worker.
for _field in _SHARED_FIELDS:
    setattr(IpodTarget, _field, property(lambda self, name=_field: getattr(self.host, name)))


class IpodExports(QObject):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.targets = {}
        self.closed = False
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.setInterval(100)
        self.retry.timeout.connect(self.kick)

    def committer(self):
        if getattr(self.host, '_state_committer', None) is None:
            from .state_commit import StateCommitter
            self.host._state_committer = StateCommitter(self.host)
        return self.host._state_committer

    def get(self, path):
        identity = self.host._device_coordinator.mounts.get(path)
        if identity is None:
            raise ValueError('The native iPod attachment is no longer available')
        key = (path, identity.mount_epoch)
        target = self.targets.get(key)
        if target is None:
            target = IpodTarget(self, identity)
            self.targets[key] = target
            footer = get_device_export_footer(self.host)
            footer.register((path, 'ipod', identity.mount_epoch), f'{Path(path).name} · iPod', target.footer_panel)
        return target

    @staticmethod
    def _show_pending_selection(target, playlists):
        """Count the initial selection and additions under one pre-capture owner."""
        from soundbox.export_session import ExportSession
        from .export_session_presentation import ExportSessionPresentation
        from .ipod_export_session import _intents

        if not playlists or not all(isinstance(item, Playlist) for item in playlists):
            return
        request = target.request
        pending = request.get('preview')
        if pending is None:
            pending = ExportSession(request['source'], (target.path, target.identity.mount_epoch), 'ipod')
            request['preview'] = pending
            target.progress.presentation = ExportSessionPresentation()
        pending.accept(_intents(playlists), source=request['source'],
                       attachment=pending.binding.attachment, domain='ipod')
        from .ipod_playlist_preview import include
        include(target, playlists)
        target.progress.apply_snapshot(pending.snapshot())
        target.progress.show()

    def dispatch(self, method, path, *args, **kwargs):
        if self.closed or self.host._shutting_down or self.host._state_maintenance:
            return False
        if method not in {'_begin_stock_ipod_sync', '_begin_dual_ipod_sync', '_begin_rockbox_ipod_sync',
                          '_start_confirmed_dual_jobs'}:
            raise ValueError('Unknown native operation entry point')
        target = self.get(path)
        if vars(self.host).get('_ipod_write_failures', {}).get(path) == target.identity:
            self.host._flash_status('iPod write failed. Eject and reconnect before using Sync.', 15)
            return False
        if target.sync_prompt is not None:
            target.sync_prompt.reject()
        queued_order = kwargs.pop('_queued_order', False)
        if kwargs.get('action') == 'order' and not queued_order:
            target._playlist_order_drop = getattr(self.host, '_playlist_order_drop', None)
        source = _source(self.host)
        facts = device_facts(path, cached_only=True)
        self.committer()
        if source is None or not facts.volume_uuid or not facts.writable:
            raise ValueError('The native source or writable device identity is unavailable')
        if any(other != path and device_facts(other, cached_only=True).volume_uuid == facts.volume_uuid
               for other in self.host._device_coordinator.mounts):
            raise ValueError('Connected devices share an ambiguous volume identity; native export is unavailable')
        sync_first = kwargs.pop('_sync_first', False)
        export_only = kwargs.pop('_export_only', False)
        request = dict(method=method, args=deepcopy(args), kwargs=dict(kwargs), source=source,
                       volume_uuid=facts.volume_uuid, queued_order=queued_order, export_only=export_only)
        if sync_first:
            # Reconcile only the prior catalog. New playlists must use the
            # additive writer after its joined readback, never a deletion plan.
            if method == '_start_confirmed_dual_jobs':
                sync_method = '_begin_dual_ipod_sync'
                options = dict(reconcile=True, confirmed=True)
            else:
                sync_method = '_begin_rockbox_ipod_sync'
                options = dict(resync=True)
            target.requests.append(dict(request, method=sync_method, args=(None,), kwargs=options,
                                        before_export=True))
            target.requests.append(request)
        elif target.busy or target.request is not None:
            ordinary = (kwargs.get('action', 'sync') == 'sync' and kwargs.get('expected_manifest') is None
                        and kwargs.get('expected_playlist_rows') is None and not kwargs.get('respect_selected_order'))
            active = target.request
            same_kind = (active is not None and active['method'] in
                ({'_begin_dual_ipod_sync', '_start_confirmed_dual_jobs'} if method in
                 {'_begin_dual_ipod_sync', '_start_confirmed_dual_jobs'} else {method}))
            active_options = active['kwargs'] if active is not None else {}
            active_ordinary = (active_options.get('action', 'sync') == 'sync'
                and not active_options.get('respect_selected_order') and not active_options.get('resync', False)
                and active_options.get('expected_manifest') is None
                and active_options.get('expected_playlist_rows') is None)
            if ordinary and active_ordinary and same_kind and args and args[0]:
                if target.native_session is not None and target.native_session.add(list(args[0])):
                    from .ipod_playlist_preview import include
                    include(target, args[0])
                    get_device_export_footer(self.host).dismiss_failures()
                    self.select_device(path, 'ipod')
                    return True
                if target.native_session is None:
                    target._early_additions.extend(deepcopy(args[0]))
                    self._show_pending_selection(target, args[0])
                    get_device_export_footer(self.host).dismiss_failures()
                    self.select_device(path, 'ipod')
                    return True
            if (method == '_start_confirmed_dual_jobs' and target._dual_active_action == 'sync'
                    and args and target._dual_active_device == path):
                accepted = target._queue_dual_ipod_playlists(path, list(args[0]))
                if accepted:
                    get_device_export_footer(self.host).dismiss_failures()
                return accepted
            target.requests.append(request)
        else:
            target.requests.append(request)
        get_device_export_footer(self.host).dismiss_failures()
        self.select_device(path, 'ipod')
        self.kick()
        return True

    def read(self, path, profile=None, *, after_finished=None, after_result=None):
        return self.get(path)._read_stock_device_view(path, profile,
            after_finished=after_finished, after_result=after_result)

    def kick(self):
        if self.closed:
            return
        waiting = False
        for target in tuple(self.targets.values()):
            if not target.current():
                if not target._invalidated:
                    target._invalidated = True
                    target.cancel(reason=CancellationReason.STALE)
                continue
            if target._stock_view_pending and target._stock_view_worker is None and not target._device_coordinator.owned():
                profile = target._stock_view_pending.pop(target.path, None)
                target._read_stock_device_view(target.path, profile)
            if target.request is not None or target.busy or not target.requests:
                waiting |= bool(target._stock_view_pending or target.requests)
                continue
            if target._device_coordinator.owned():
                waiting = True
                continue
            request = target.requests.popleft()
            if request['source'] != _source(self.host):
                target.result = OperationCancelled('The source library changed before the queued export')
                target.requests.clear()
                continue
            target.request = request
            target._cancelling = False
            get_device_export_footer(self.host).begin(target.footer_key)
            target.result = None
            target._custody_id = None
            target._custody_record = None
            target.native_session = None
            target._deferred_completion = None
            target._device_coordinator.session_operation_id = None
            try:
                if request['args'] and request['kwargs'].get('action', 'sync') == 'sync':
                    self._show_pending_selection(target, request['args'][0])
                getattr(target, request['method'])(target.path, *request['args'], **request['kwargs'])
                target._maybe_finish_export_target()
            except Exception as error:
                target.result = error
                target._flash_status(str(error), 20)
                target._maybe_finish_export_target()
        if waiting:
            self.retry.start()

    def changed(self, target):
        if not self.closed:
            QTimer.singleShot(0, self, self.kick)

    def finished(self, target):
        # Additions accepted before capture belong only to this request, even
        # if it fails before construction of its native export session.
        target._early_additions.clear()
        if target.native_session is not None:
            if isinstance(target.result, Exception) and not target.native_session.stopped:
                target.native_session.cancel(CancellationReason.FAILURE)
            target.native_session.finish()
        preview = target.request.get('playlist_preview') if target.request else None
        session = target.native_session
        if preview is not None:
            preview.finish(session is not None and session.model.snapshot().phase == SessionPhase.COMPLETE
                           and not session.stopped and not session.model.snapshot().errors
                           and not isinstance(target.result, Exception)
                           and not getattr(target.result, 'cancelled', False))
        if preview is not None and target.path in vars(self.host).get('_ipod_order_admissions', {}):
            target.status_label.setText('Saving playlist order')
            target._deferred_completion = None
        completion = target._deferred_completion
        target._deferred_completion = None
        if target._playlist_order_drop is not None:
            drop = target._playlist_order_drop
            target.stock_ipod_pages.retain_playlist_order(drop[1])
            target._playlist_order_drop = None
            if getattr(self.host, '_playlist_order_drop', None) == drop:
                self.host._playlist_order_drop = None
        if target.request and target.request.get('before_export') and (
                target.result is None or isinstance(target.result, str)
                or session is not None and (session.stopped or session.model.snapshot().errors)):
            target.requests.clear()
        target.request = None
        failed = isinstance(target.result, Exception) and not isinstance(target.result, OperationCancelled)
        if target.native_session is not None:
            failed |= bool(target.native_session.model.snapshot().errors)
        target._custody_id = None
        target._custody_record = None
        # The durable settings retain unfinished requests. This session's
        # in-memory records must never be acknowledged by a later session.
        target._intention_records.clear()
        if (completion is not None and target.native_session is not None
                and target.native_session.model.snapshot().phase == SessionPhase.COMPLETE
                and not isinstance(target.result, Exception) and not getattr(target.result, 'cancelled', False)):
            from .app import MainWindow
            presentation, generation, attention = completion
            MainWindow._complete_ipod_export_presentation(target, presentation,
                expected_generation=generation, attention=attention)
        completed = (target.native_session is not None
                     and target.native_session.model.snapshot().phase == SessionPhase.COMPLETE
                     and target.status_label.text() == 'Export Completed'
                     and not failed and not getattr(target.result, 'cancelled', False))
        if completed:
            target.status_label.setText('Playlist Export Completed')
        get_device_export_footer(self.host).finish(target.footer_key, failed=failed, completed=completed)
        if isinstance(target.result, Exception) or getattr(target.result, 'cancelled', False):
            target.requests.clear()
        if session is not None and hasattr(session, 'skipped') and not session.stopped:
            target.skipped_songs.update(session.skipped.songs)
        self.changed(target)
        publish = getattr(self.host, '_publish_ipod_lane_snapshot', None)
        if publish is not None:
            publish(target.path)
        self.host._update_device_action_state()

        if target.current() and not self.closed:
            from .ipod_playlist_preview import present_pending
            present_pending(self.host, target.path)

        if not target.requests and target.skipped_songs:
            songs = list(target.skipped_songs.values())
            target.skipped_songs.clear()
            if not self.closed and target.current():
                from .skipped_songs import SkippedSongsDialog
                SkippedSongsDialog(self.host, f'{Path(target.path).name} · iPod', songs).show()

    def owned(self, path=None):
        return any((path is None or target.path == path) and (target.busy or target.request is not None)
                   for target in self.targets.values())

    def select_device(self, path, role=''):
        if role != '':
            return
        identity = self.host._device_coordinator.mounts.get(path)
        if identity is not None and (path, identity.mount_epoch) in self.targets:
            get_device_export_footer(self.host).select((path, 'ipod', identity.mount_epoch))
            target = self.targets[(path, identity.mount_epoch)]
            state = target._device_coordinator.active
            counts = getattr(state.worker, 'ipod_pending_counts', None) if state is not None else None
            if counts is not None:
                target.stock_ipod_pages.set_export_counts(counts, attachment=identity)

    def present(self):
        return None  # Each retained target's actual widgets own its presentation.

    def cancel(self, path):
        return self.get(path).cancel()

    def pending(self, path):
        # The same volume and Apple catalog can reappear with a different
        # firmware layout. Only its original writer may resume or supersede
        # an intention, even if all selected playlist identities still match.
        profile = self.host._device_profiles.get(path)
        writer = {'stock_ipod': 'stock', 'dual_boot': 'dual', 'rockbox': 'rockbox'}.get(
            getattr(profile, 'kind', None))
        if writer is None:
            return ()
        facts = device_facts(path, cached_only=True)
        cached = self.host._stock_view_cache.get(path)
        identity_key = getattr(cached[0], 'identity_key', '') if cached else ''
        source = _source(self.host)
        signing = _verified_signing(self.host, path)
        ambiguous = any(other != path and device_facts(other, cached_only=True).volume_uuid == facts.volume_uuid
                        for other in self.host._device_coordinator.mounts)
        rows = self.host.settings.get(PENDING, {})
        if not isinstance(rows, dict) or not facts.volume_uuid or source is None:
            return ()
        return tuple(row for row in rows.values() if isinstance(row, dict)
            and row.get('kind') == 'soundbox-ipod-export-intention' and row.get('version') == 1
            and row.get('profile') == writer
            and tuple(row.get('source', ())) == source and row.get('volume_uuid') == facts.volume_uuid
            and (not row.get('signing_id') or bool(signing) and row['signing_id'] == signing)
            and (not ambiguous or bool(signing) and row.get('signing_id') == signing)
            and (row.get('profile') == 'rockbox' or bool(identity_key) and row.get('identity_key') == identity_key))

    def needs_sync(self, path):
        return bool(self.pending(path))

    def resume_selection(self, path):
        rows = self.pending(path)
        if not rows:
            return ()
        library = self.host.lib
        nodes = {str(row.get('ID')): row for row in library.source_playlist_catalog.get('nodes', ())}
        output = []
        keys = set()
        from soundbox.manifest import playlist_key
        available = {playlist_key(row): row for row in self.host._export_playlists()}
        for record in rows:
            for identity, uuid in record['playlist_bindings']:
                node = nodes.get(identity)
                if node is None or node.get('UUID') != uuid or node.get('rb_local_deleted') != 0:
                    raise ValueError('The pending export playlist identity changed; choose current playlists')
            local_bindings = {row[0]: row[1:] for row in record.get('local_playlist_bindings', ())}
            view_bindings = dict(record.get('view_bindings', ()))
            for value in record['selection']:
                captured = Playlist(**value)
                key = playlist_key(captured)
                if captured.pid:
                    peers = [row for row in available.values() if row.pid == captured.pid]
                    playlist = peers[0] if len(peers) == 1 else None
                elif key in local_bindings:
                    from .browser_columns import KEY, encoded, source
                    namespace, identity = local_bindings[key]
                    if namespace != encoded(source(library)):
                        raise ValueError('The pending local playlist belongs to another source registry')
                    registry = self.host.settings.get(KEY, {}).get('local_ids', {}).get(namespace, {})
                    names = [name for name, token in registry.items() if token == identity]
                    peers = [row for row in available.values()
                             if not row.pid and len(names) == 1 and row.name == names[0]]
                    playlist = peers[0] if len(peers) == 1 else None
                elif key in view_bindings:
                    playlist = self.host._view_playlist(view_bindings[key])
                else:
                    playlist = None
                if playlist is None:
                    raise ValueError('The pending source playlist no longer exists; choose current playlists')
                if captured.export_folder_path is not None:
                    from dataclasses import replace
                    playlist = replace(playlist, export_key=captured.export_key,
                        export_folder_path=list(captured.destination_folder_path))
                if key not in keys:
                    keys.add(key)
                    output.append(playlist)
        return tuple(output)

    def close(self):
        self.closed = True
        self.retry.stop()
        for target in self.targets.values():
            target.shutdown()

    def drain(self):
        for target in self.targets.values():
            target.drain()

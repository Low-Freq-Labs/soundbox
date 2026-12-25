"""Continuous standalone Rockbox intake over one device-owned copy stream."""
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Qt, Signal

from soundbox.export_session import ExportAsset, ExportSession
from soundbox.operation_control import CancellationReason, OperationCancelled, request_cancel
from soundbox.rockbox_export_stream import RockboxExportStream
from .ipod_export_session import _intents, finish_cancelled_addition


class _InventorySignals(QObject):
    planned = Signal(object)


class RockboxCaptureValidator:
    """Retain source/artwork fences while binding an exact native predecessor."""
    def __init__(self, capture, art_cache):
        self.capture = capture
        self.art_cache = art_cache

    def __call__(self):
        from .export_dialog import verify_ipod_export_capture
        verify_ipod_export_capture(self.capture, self.art_cache)

    def bind_manifest(self, payload):
        return RockboxCaptureValidator(replace(self.capture, manifest_checked=True,
            manifest_profile='rockbox', manifest_read_payload=payload), self.art_cache)


class StandaloneExportSession:
    kind = 'rockbox'
    steps = ()

    def __init__(self, target, capture):
        from .export_session_presentation import ExportSessionPresentation
        self.target = target
        self.capture = capture
        self.source = capture.source
        self.model = ExportSession(self.source, (target.path, target.identity.mount_epoch), 'ipod')
        target.progress.presentation = ExportSessionPresentation()
        self.signals = _InventorySignals(target)
        self.signals.planned.connect(self.inventory, Qt.QueuedConnection)
        self.stream = RockboxExportStream(on_planned=self.signals.planned.emit)
        self.worker = None
        self.capturing = False
        self.pending = []
        self.pending_ticket = None
        self.tickets = {}
        self.resolved_tickets = set()
        self.assets = {}
        self.observations = []
        self.committed_ids = set()
        self.initial_ids = {target._custody_id} if target._custody_id else set()
        self.stopped = False
        self.finishing = False
        self.deferred = None
        self.cancelled_addition = False
        self.last_callback = None
        self.model.accept(_intents(capture.selected_playlists), source=self.source,
                          attachment=self.model.binding.attachment, domain='ipod')
        self.initial = self.model.take_delta()
        target._device_coordinator.session_operation_id = self.model.operation_id
        self.render()

    @property
    def holding(self):
        return bool(self.pending or self.capturing or self.worker is not None or self.deferred is not None)

    def current(self):
        target = self.target
        return (not self.stopped and target.current() and target.request is not None
                and target.request['source'] == self.source and target.lib is not None
                and (str(target.lib.source), target.lib.source_kind, target.lib.source_library_id) == self.source)

    def add(self, playlists):
        if not self.current():
            return False
        if self.model.accept(_intents(playlists), source=self.source,
                             attachment=self.model.binding.attachment, domain='ipod'):
            if self.finishing:
                self.finishing = False
                self.deferred = self.last_callback
            if self.pending_ticket is None:
                self.pending_ticket = self.stream.accept()
            self.pending.extend(playlists)
            self.render()
            QTimer.singleShot(0, self.target, self.prepare)
        return True

    def prepare(self):
        if not self.current() or not self.pending or self.worker is not None or self.capturing:
            self.advance()
            return
        from .ipod_export_capture import request_ipod_export
        from soundbox.manifest import playlist_key
        selected = {playlist_key(row): row for row in self.pending}
        self.pending.clear()
        stream_ticket, self.pending_ticket = self.pending_ticket, None
        ticket = self.model.take_delta()
        self.capturing = True

        def failed(error, _request=None):
            self.capturing = False
            self.stream.reject(stream_ticket, error)
            if not self.stopped:
                self.model.reject_delta(ticket, error)
                self.render()
                self.advance()
            self.target._maybe_finish_export_target()

        def ready(capture):
            if not self.current():
                failed(OperationCancelled('The Rockbox source or attachment changed'))
                return
            def admitted():
                self.capturing = False
                records = {self.target._custody_id} if self.target._custody_id else set()
                self.tickets[stream_ticket] = ticket, records
                self._prepare_delta(stream_ticket, capture)
            self.target._admit_intention(capture, admitted, failed_callback=failed)
        try:
            request_ipod_export(self.target, 'rockbox', self.target.path, list(selected.values()),
                ready=ready, failed=failed, options={'action': 'sync'},
                cancelled=lambda request: failed(OperationCancelled('Rockbox addition cancelled'), request) or True,
                allow_background_native=True)
        except Exception as error:
            failed(error)

    def _prepare_delta(self, ticket, capture):
        from .workers import OneShotTask
        from .export_dialog import verify_ipod_export_capture
        target = self.target
        def prepare():
            verify_ipod_export_capture(capture, target.art_cache)
            inputs = capture.materialize()
            return self.stream.prepare(ticket, inputs.library, inputs.playlists, Path(target.path),
                titles=inputs.titles, artists=inputs.artists, display_rows=inputs.display_rows,
                media_cache=target.rockbox_media_cache,
                validate_inputs=RockboxCaptureValidator(capture, target.art_cache),
                validate_artwork=lambda identity: capture.validate_artwork(target.art_cache, identity))
        worker = OneShotTask(prepare)
        self.worker = worker
        target.tasks.start(worker, lambda owned: self._prepared(owned, ticket))

    def _prepared(self, worker, ticket_key):
        if self.worker is not worker:
            return
        self.worker = None
        if isinstance(worker.result, Exception):
            # The engine rejects a failed ticket without cancelling the base
            # stream. Its durable full intention remains available for Sync.
            if ticket_key not in self.resolved_tickets:
                ticket, _records = self.tickets[ticket_key]
                self.stream.reject(ticket_key, worker.result)
                if not self.stopped:
                    self.model.reject_delta(ticket, worker.result)
        self.render()
        self.advance()
        QTimer.singleShot(0, self.target, self.prepare)
        self.target._maybe_finish_export_target()

    def inventory(self, value):
        """Receive immutable path/song facts from the owned planning worker."""
        ticket_key = value.get('ticket')
        ticket = self.initial if value.get('kind') == 'initial' else self.tickets[ticket_key][0]
        if ticket is None or self.stopped:
            return
        selected = {identity for intent in ticket.intents for identity in intent.logical_ids}
        assets = []
        covered = set()
        for path, source, size, identities in value['assets']:
            identities = tuple(identity for identity in identities if identity in selected)
            if not identities:
                continue
            self.assets[path] = Path(source).name
            assets.append(ExportAsset(path, identities, size=size, fingerprint='rockbox:' + source))
            covered.update(identities)
        self.model.resolve_delta(ticket, assets, omitted_ids=selected - covered)
        self.resolved_tickets.add(ticket_key)
        if value.get('kind') == 'initial':
            self.initial = None
        pending, self.observations = self.observations, []
        for observation in pending:
            self.observe(None, *observation)
        self.render()

    def observe(self, worker, stage, done, total, label):
        if self.stopped or stage not in {'Rockbox song', 'Rockbox song verified'}:
            return
        if label not in self.assets:
            self.observations.append((stage, done, total, label))
            return
        if stage == 'Rockbox song':
            self.model.start_asset(label, self.assets[label])
        else:
            self.model.verify_asset(label)
        self.render()

    def committed(self, result, callback):
        self.last_callback = callback
        reports = [report for _device, report in result] if isinstance(result, list) else []
        failed = (isinstance(result, Exception) or not reports
                  or any(isinstance(row, (Exception, str)) or getattr(row, 'cancelled', False)
                         or any(item.errors for item in getattr(row, 'playlists', ())) for row in reports))
        if failed or self.stopped:
            if not self.stopped:
                self.cancel(CancellationReason.FAILURE)
            self.model.stop(cancelled=self.target._cancelling,
                            error=str(result) if isinstance(result, Exception) else '')
            return False
        self.committed_ids.update(self.initial_ids)
        for key in self.stream.published_tickets:
            if key in self.tickets:
                self.committed_ids.update(self.tickets[key][1])
        if self.pending or self.capturing or self.worker is not None or self.stream.has_work:
            self.deferred = callback
            self.target._exporting = True
            self.render()
            self.advance()
            return True
        if self.stream.errors:
            self.model.stop(error='Added playlists need Sync — ' + '\n'.join(dict.fromkeys(self.stream.errors)))
            self.render()
        self.finishing = True
        return False

    def advance(self):
        target = self.target
        if (not self.current() or self.deferred is None or target._device_coordinator.active is not None
                or target._device_finalization_refreshing):
            return
        # An accepted ticket already counts as stream work. Let the source
        # finish admission before starting another writer for that ticket.
        if self.pending or self.capturing or self.worker is not None:
            return
        if self.stream.has_work:
            callback, self.deferred = self.deferred, None
            target._exporting = False
            try:
                target._begin_rockbox_ipod_sync(target.path, list(self.capture.selected_playlists),
                    _export_capture=replace(self.capture, manifest_checked=False))
            except Exception as error:
                if not target._before_writer_launch():
                    raise
                self.cancel(CancellationReason.FAILURE)
                self.model.stop(error='Added playlists need Sync — ' + str(error))
                self.finishing = True
                callback()
        else:
            self.finishing = True
            callback, self.deferred = self.deferred, None
            callback()

    def planned(self, result, capture):
        return None

    def render(self):
        target = self.target
        target.progress.apply_snapshot(self.model.snapshot())
        target.progress.show()
        view = target.progress.session_view
        if view is not None:
            text = (view.counter + ' ' + view.filename).strip() if view.filename else 'Planning Rockbox'
            target.status_label.setText(text)
            target._status_message = text
            if view.errors:
                target.status_label.setToolTip('\n'.join(view.errors))

    def finish(self):
        finish_cancelled_addition(self)
        if not self.stopped:
            seal = self.model.seal()
            if seal is not None and self.stream.finish_if_idle():
                self.model.begin_publication(seal)
                self.model.finish_publication(seal)
                self.target.progress.apply_snapshot(self.model.snapshot())
        self.stream.close()
        self.signals.deleteLater()
        self.target._device_coordinator.session_operation_id = None

    def cancel(self, reason):
        self.stopped = True
        self.pending.clear()
        self.capturing = False
        self.deferred = None
        self.stream.close()
        self.model.stop(cancelled=reason == CancellationReason.USER_CANCEL)
        if self.worker is not None:
            request_cancel(self.worker.cancellation, reason)

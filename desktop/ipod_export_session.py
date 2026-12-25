"""One native export session, with concurrently prepared successor generations.

Device writers remain ordinary immutable transactions. This owner prepares C
from B's retained candidate, waits for B's joined durable result, then binds C;
new intake never mutates an executing journal or interrupts its copy stream.
"""
from dataclasses import dataclass
from pathlib import Path
import hashlib
import json
from typing import Any

from PySide6.QtCore import QTimer

from soundbox import manifest
from soundbox.export_session import ExportAsset, ExportIntent, ExportSession
from soundbox.operation_control import CancellationReason, OperationCancelled, request_cancel


@dataclass
class NativeSongSteps:
    """Worker-local copy order and unresolved recovery slots from one plan."""
    copies: list[tuple[str, str]]
    recovery: dict[str, str]


def finish_cancelled_addition(session):
    target = session.target
    if not session.cancelled_addition or isinstance(target.result, Exception):
        return
    # Count only published intentions. The cancelled successor can already
    # have its own durable record, even for the very same song.
    playlists = {row.get('export_key') or row.get('pid') or row['name']
                 for key in session.committed_ids
                 for row in target._intention_records[key]['selection']}
    count = len(playlists)
    noun = 'playlist' if count == 1 else 'playlists'
    target._cancelling = False
    if getattr(session, 'incomplete_ids', None):
        target._set_status_text('Cancelled — earlier songs saved · Needs Sync')
    else:
        target._set_status_text(f'Cancelled — {count} {noun} saved')


def _intents(playlists):
    output = []
    for playlist in playlists:
        payload = json.dumps(dict(name=playlist.name, folder_path=list(playlist.folder_path),
            keys=list(playlist.effective_keys), pid=playlist.pid, export_key=playlist.export_key,
            export_folder_path=playlist.export_folder_path), sort_keys=True, separators=(',', ':')).encode()
        # A newly changed captured membership is a new immutable intention;
        # the engine's union replaces that exact playlist key in its successor.
        key = manifest.playlist_key(playlist) + ':' + hashlib.sha256(payload).hexdigest()
        output.append(ExportIntent(key, payload, tuple(playlist.effective_keys)))
    return tuple(output)


class NativeExportSession:
    def __init__(self, target, kind, capture):
        self.target = target
        from .export_session_presentation import ExportSessionPresentation
        target.progress.presentation = ExportSessionPresentation(native_ipod=True)
        from soundbox.cloud_export import CloudExportReads
        from soundbox.ipod_skips import SongSkips
        self.skipped = SongSkips()
        self.cloud_reads = CloudExportReads(skip_unreadable=True) if kind == 'dual' else None
        self.kind = kind
        self.final_detail = 'Finalizing'
        self.source = capture.source
        self.model = ExportSession(self.source, (target.path, target.identity.mount_epoch), 'ipod')
        self.plan = None
        self.capture = capture
        self.result = None
        self.saved_catalog_sha256 = None
        self.copied_media = 0
        self.rewritten_media = 0
        self.deleted_media = 0
        self.completed_playlist_names = {}
        self.worker = None
        self.capturing = False
        self.pending = []
        self.cloud_tail = None
        self.incomplete_ids = set()
        self.waiting_for_cloud = False
        self.planning_cloud_batch = False
        self.prepared = None
        self.deferred = None
        self.cancelled_addition = False
        self.last_callback = None
        self.stopped = False
        self.finishing = False
        self.committed_ids = set()
        self.active_ids = {target._custody_id} if target._custody_id else set()
        self._capture_ids = set()
        self.model.accept(_intents(capture.selected_playlists), source=self.source,
                          attachment=self.model.binding.attachment, domain='ipod')
        self.initial = self.model.take_delta()
        self.steps = NativeSongSteps([], {})
        self.recovery_slots = {}
        self.target._device_coordinator.session_operation_id = self.model.operation_id
        self.render()

    @property
    def queued(self):
        return bool(self.pending or self.cloud_tail)

    @property
    def holding(self):
        return bool(not self.stopped and not self.finishing and (self.queued or self.capturing or self.worker or self.prepared or self.deferred))

    def current(self):
        return (not self.stopped and self.target.current()
                and self.target.request is not None and self.target.request['source'] == self.source
                and self.target.lib is not None
                and (str(self.target.lib.source), self.target.lib.source_kind, self.target.lib.source_library_id) == self.source)

    def add(self, playlists):
        if not self.current():
            return False
        additions = _intents(playlists)
        added = self.model.accept(additions, source=self.source,
                                  attachment=self.model.binding.attachment, domain='ipod')
        if added:
            if self.finishing:
                self.finishing = False
                self.deferred = self.last_callback
            self.pending.extend(playlists)
            self.render()
            QTimer.singleShot(0, self.target, self.prepare)
        return True

    def _assets(self, plan, ticket):
        dual = hasattr(plan, 'stock')
        stock = plan.stock if dual else plan
        selected = {key for intent in ticket.intents for key in intent.logical_ids}
        track_sources = plan.partial_track_sources if dual else stock.extension_track_sources
        rows = {}
        if dual:
            rows = json.loads(plan.manifest_payload)['files']
            media = {row['source']: (path, row['size'], row['sha256']) for path, row in rows.items()
                     if row.get('kind') in {'shared-stock-media', 'rockbox-media'}}
        else:
            media = {source: (row['device_path'], row['size'], row['sha256'])
                     for source, row in stock.shadow_sources.items()}
        pending_items: list[Any] = []
        if dual:
            pending_items.extend(item for item in (*plan.media_copies, *plan.file_rewrites) if item.kind == 'rockbox-media')
        pending_items.extend((*stock.copies, *stock.rewrites))
        # A combined sync can also update songs outside this playlist selection.
        # Register every writer step by destination without adding playlist intent.
        steps = [('/' + item.relative_path.as_posix(), item.source.name) for item in pending_items]
        pending_paths = {path for path, _ in steps}
        # Recovery candidates still need a byte check. Each occupies one slot
        # whether verified in place or copied to a fresh destination.
        recovery = {'/' + item.relative_path.as_posix(): item
                    for item in getattr(plan, 'file_adoptions', ()) if item.kind == 'rockbox-media'}
        recovery_names = {key: Path(rows[key]['source']).name for key in recovery}
        for key, item in recovery.items():
            self.recovery_slots[rows[key]['source'], item.size, item.sha256] = key
        for item in getattr(stock, 'adoptions', ()):
            key = '/' + item.relative_path.as_posix()
            recovery[key] = item
            recovery_names[key] = item.source.name
        pending_paths.update(recovery)
        logical_by_source: dict[str, list[str]] = {}
        for identity in selected:
            source = track_sources.get(identity)
            if source in media:
                logical_by_source.setdefault(source, []).append(identity)
        assets = []
        retained = []
        for source, identities in logical_by_source.items():
            path, size, digest = media[source]
            path = '/' + path.lstrip('/')
            transfer = path in pending_paths
            if not transfer:
                # A queued playlist may reference the newly published alternate
                # destination. Keep the original progress slot for identical bytes.
                path = self.recovery_slots.get((source, size, digest), path)
            assets.append(ExportAsset(path, tuple(identities), size=size,
                                      fingerprint=digest, requires_transfer=transfer))
            if not transfer and path not in ticket.known_asset_ids:
                retained.append(path)
        selected_paths = {asset.key for asset in assets}
        for (path, _), item in zip(steps, pending_items, strict=True):
            if path not in selected_paths:
                assets.append(ExportAsset(path, (), size=item.size, fingerprint=item.sha256))
        for path, item in recovery.items():
            if path not in selected_paths:
                assets.append(ExportAsset(path, (), size=item.size, fingerprint=item.sha256))
        covered = {identity for asset in assets for identity in asset.logical_ids}
        self.model.resolve_delta(ticket, assets, omitted_ids=selected - covered, verified_ids=retained)
        return NativeSongSteps(steps, recovery_names)

    def planned(self, result, capture):
        plan = result[0] if isinstance(result, tuple) else result
        if isinstance(plan, Exception) or self.stopped:
            return
        self.plan = plan
        self.capture = capture
        if self.initial is not None:
            self.steps = self._assets(plan, self.initial)
            self.initial = None
            if self.cloud_reads is not None and self.cloud_reads.tail is not None:
                self.incomplete_ids.update(self.active_ids)
                self._queue_cloud(capture, self.cloud_reads.tail, self.active_ids)
                self.active_ids = set()
        self.render()
        QTimer.singleShot(0, self.target, self.prepare)

    def _queue_cloud(self, capture, tail, records):
        # A progress ticket for the unplanned part of an already durable
        # intention. The complete capture remains the only source authority.
        remaining = tail.identities
        marker = ExportIntent('cloud:' + str(len(tail.groups)), capture.selection, remaining)
        self.model.accept((marker,), source=self.source,
                          attachment=self.model.binding.attachment, domain='ipod')
        self.cloud_tail = capture, tail, records, marker.key

    def _poll_cloud(self):
        self.waiting_for_cloud = False
        if self.cloud_tail is not None and self.current():
            self.prepare()

    def _prepare_cloud(self):
        if self.cloud_tail is None:
            return False
        capture, tail, records, marker = self.cloud_tail
        # A distinct queued selection can use the next writer slot. Keep
        # newer versions of the same playlist behind the original snapshot.
        original = {manifest.playlist_key(row) for row in capture.selected_playlists}
        if self.pending and all(manifest.playlist_key(row) not in original for row in self.pending):
            return False
        if (not any(self.cloud_reads.ready(path) for path, _ in tail.groups)
                and not all(self.cloud_reads.settled(path) for path, _ in tail.groups)):
            # Leave the planning slot open for a separate resident selection.
            if not self.waiting_for_cloud:
                self.waiting_for_cloud = True
                QTimer.singleShot(100, self.target, self._poll_cloud)
            return True
        ticket = self.model.take_delta(keys={marker})
        self.cloud_tail = None
        self._capture_ids = records
        self._plan_delta(ticket, capture, tail=tail)
        return True

    def prepare(self):
        # An interrupted song can move to a new folder at writer preflight.
        # Build successors against the actual published paths in that case.
        if (getattr(self.plan, 'preserve_conflicts', False)
                and self.plan.file_adoptions and self.result is None):
            return
        if (not self.current() or self.plan is None or self.worker is not None
                or self.capturing or self.prepared is not None or not self.queued):
            self.advance()
            return
        if self._prepare_cloud():
            return
        from .ipod_export_capture import request_ipod_export
        # Multiple clicks accepted before this source turn are one delta.
        selected = {}
        for playlist in self.pending:
            selected[manifest.playlist_key(playlist)] = playlist
        keys = {intent.key for intent in _intents(self.pending)} if self.cloud_tail else None
        self.pending.clear()
        ticket = self.model.take_delta(keys=keys)
        if ticket is None:
            return
        self.capturing = True
        def failed(error, _request=None):
            self.capturing = False
            if not self.stopped:
                self.model.reject_delta(ticket, error)
                self.render()
                self.advance()
                QTimer.singleShot(0, self.target, self.prepare)
            else:
                self.target._maybe_finish_export_target()
        def ready(capture):
            if not self.current():
                failed(OperationCancelled('The native successor source or attachment changed'))
                return
            def admitted():
                self._capture_ids = {self.target._custody_id} if self.target._custody_id else set()
                self.capturing = False
                self._plan_delta(ticket, capture)
            try:
                self.target._admit_intention(capture, admitted, failed_callback=failed)
            except Exception as error:
                failed(error)
        try:
            request_ipod_export(self.target, self.kind, self.target.path, list(selected.values()),
                options={'action': 'sync'}, ready=ready, failed=failed,
                cancelled=lambda request: failed(OperationCancelled('Native addition cancelled'), request) or True,
                allow_background_native=True)
        except Exception as error:
            failed(error)

    def _plan_delta(self, ticket, capture, *, tail=None):
        from .workers import OneShotTask
        from .export_dialog import verify_ipod_export_capture
        from soundbox.native_export_extension import extend_stock_export, extend_dual_export
        base = self.plan
        target = self.target
        predecessor_artwork = self.capture.artwork
        def prepare():
            if predecessor_artwork is not None and not target.art_cache.selection_current(predecessor_artwork):
                raise ValueError('Admitted artwork changed; finish this session and Sync its newer cover')
            verify_ipod_export_capture(capture, target.art_cache)
            inputs = capture.materialize()
            playlists = inputs.playlists
            if tail is not None:
                playlists, current, remaining = tail.next_batch(playlists, self.cloud_reads)
            kwargs = dict(titles=inputs.titles, artists=inputs.artists, art_cache=target.art_cache, skipped=self.skipped,
                          stock_art_cache=target.stock_art_cache, display_rows=inputs.display_rows)
            if self.kind == 'dual':
                kwargs['rockbox_art_cache'] = target.rockbox_art_cache
                kwargs['cloud_reads'] = self.cloud_reads
            result = (extend_dual_export if self.kind == 'dual' else extend_stock_export)(
                base, inputs.library, playlists, **kwargs)
            if tail is not None:
                current.require_media(result, self.skipped.songs)
            verify_ipod_export_capture(capture, target.art_cache)
            return (result, remaining) if tail is not None else result
        worker = OneShotTask(prepare)
        self.planning_cloud_batch = tail is not None
        self.worker = worker
        setattr(worker, '_task_owner_retirement', True)
        target.tasks.start(worker, lambda task: self._prepared(task, ticket, capture, tail=tail))

    def _prepared(self, worker, ticket, capture, *, tail=None):
        if self.worker is not worker:
            return
        self.worker = None
        self.planning_cloud_batch = False
        if self.stopped:
            self.target._maybe_finish_export_target()
            return
        result = getattr(worker, 'result', None)
        try:
            capture.require_current(self.target, self.target.path)
            if isinstance(result, Exception):
                raise result
            if tail is not None:
                result, remaining = result
            if result is None:
                self.model.resolve_delta(ticket, (), omitted_ids=tuple(
                    identity for intent in ticket.intents for identity in intent.logical_ids
                    if identity not in ticket.known_logical_ids))
                if tail is not None and remaining is not None:
                    self._queue_cloud(capture, remaining, self._capture_ids)
                else:
                    self.committed_ids.update(self._capture_ids)
                    self.incomplete_ids.difference_update(self._capture_ids)
            else:
                steps = self._assets(result, ticket)
                records = self._capture_ids
                if tail is not None and remaining is not None:
                    self._queue_cloud(capture, remaining, records)
                    records = set()
                self.prepared = result, capture, steps, records
        except Exception as error:
            self.model.reject_delta(ticket, error)
        self.render()
        self.advance()
        if self.prepared is None:
            QTimer.singleShot(0, self.target, self.prepare)
        if self.deferred is not None:
            QTimer.singleShot(0, self.target, self.advance)

    def committed(self, result, callback):
        self.last_callback = callback
        if isinstance(result, Exception) or getattr(result, 'cancelled', False) or self.stopped:
            self.cancel(CancellationReason.USER_CANCEL if getattr(result, 'cancelled', False)
                        or isinstance(result, OperationCancelled) else CancellationReason.STALE)
            self.finishing = True
            from .export_wait import cancel_source_syncs
            cancel_source_syncs(self.target)
            self.model.stop(cancelled=getattr(result, 'cancelled', False) or isinstance(result, OperationCancelled),
                            error=str(result) if isinstance(result, Exception) else '')
            return False
        from soundbox.stock_ipod import StockIpodCommitResult
        stock = getattr(result, 'stock', result)
        if isinstance(stock, StockIpodCommitResult):
            # This callback follows the actual worker join and catalog readback.
            # Keep a bounded proof when a successor replaces self.result.
            self.saved_catalog_sha256 = stock.database_sha256
            self.copied_media += stock.copied_tracks + getattr(result, 'copied_media', 0)
            self.rewritten_media += stock.rewritten_tracks
            self.deleted_media += getattr(result, 'deleted_orphans', stock.deleted_media_files)
            for playlist in self.capture.selected_playlists:
                self.completed_playlist_names[manifest.playlist_key(playlist)] = playlist.name
        self.committed_ids.update(self.active_ids)
        self.incomplete_ids.difference_update(self.active_ids)
        self.result = result
        if getattr(result, 'resolved_plan', None) is not None:
            self.plan = result.resolved_plan
        if self.queued or self.capturing or self.worker is not None or self.prepared is not None:
            self.deferred = callback
            self.target._exporting = True
            self.render()
            self.advance()
            return True
        self.finishing = True
        return False

    def advance(self):
        if (not self.current() or self.deferred is None
                or self.target._device_coordinator.active is not None
                or self.target._device_finalization_refreshing):
            return
        if self.prepared is not None:
            from soundbox.native_export_extension import bind_stock_successor, bind_dual_successor
            plan, capture, steps, record_ids = self.prepared
            previous = self.plan, self.capture, self.steps, self.active_ids, self.result
            callback, self.deferred = self.deferred, None
            self.prepared = None
            try:
                capture.require_current(self.target, self.target.path)
                bound = (bind_dual_successor if self.kind == 'dual' else bind_stock_successor)(plan, self.result)
                self.plan, self.capture, self.steps = bound, capture, steps
                self.active_ids = record_ids
                self.result = None
                self.target._exporting = False
                if self.kind == 'dual':
                    self.target._commit_dual_ipod_plan(self.target.path, bound, _export_capture=capture)
                else:
                    self.target._commit_stock_ipod_plan(self.target.path, bound, _export_capture=capture)
            except Exception as error:
                if not self.target._before_writer_launch():
                    raise
                # Only the predecessor has a durable result. Finish its normal
                # readback and keep the failed addition pending for Sync.
                self.plan, self.capture, self.steps, self.active_ids, self.result = previous
                self.model.stop(error='Added playlists need Sync — ' + str(error))
                self.stopped = True
                self.target._flash_status('Added playlists need Sync — ' + str(error), 15)
                self.finishing = True
                callback()
                return
            QTimer.singleShot(0, self.target, self.prepare)
        elif self.queued and self.worker is None and not self.capturing:
            self.prepare()
        elif self.worker is None and not self.capturing:
            self.finishing = True
            callback, self.deferred = self.deferred, None
            callback()

    def observe(self, worker, stage, done, total, label):
        order = getattr(worker, '_native_session_steps', None)
        if self.stopped or order is None:
            return
        steps = order.copies
        if stage in {'iPod recovery verified', 'iPod recovery copy'}:
            key = '/' + label
            if key not in order.recovery or type(done) is not int or not 1 <= done <= len(steps) + 1:
                return
            name = order.recovery.pop(key)
            if stage == 'iPod recovery verified':
                self.model.start_asset(key, name)
                self.model.verify_asset(key)
                self.render()
            else:
                steps.insert(done - 1, (key, name))
            return
        detail = {'iTunes artwork': 'Saving artwork', 'iTunes database': 'Saving library',
                  'iTunes cleanup': 'Finalizing', 'iPod playlists': 'Saving playlists',
                  'iPod cleanup': 'Cleaning up'}.get(stage)
        if detail:
            if detail != self.final_detail:
                self.final_detail = detail
                self.render()
            return
        if stage != 'iPod song work' and total != len(steps):
            return
        index = done - 1 if type(done) is int else -1
        if stage == 'iPod song' and 0 <= index < len(steps) and label == steps[index][1]:
            self.final_detail = 'Finalizing'
            worker._native_session_asset = steps[index][0]
            self.model.start_asset(steps[index][0], label)
        elif stage == 'iPod song work':
            asset = getattr(worker, '_native_session_asset', None)
            if asset is not None:
                self.model.observe_work(asset, done, total)
        elif stage == 'iPod song verified' and 0 <= index < len(steps) and label == steps[index][1]:
            self.model.verify_asset(steps[index][0])
        self.render()

    def render(self):
        target = self.target
        snapshot = self.model.snapshot()
        # A known cloud tail is work from the original selection. Only a
        # genuinely new selection needs a spinner while its overlap is resolved.
        target.progress.presentation.cloud_batch = (
            snapshot.pending_additions == 1 and (self.cloud_tail is not None or self.planning_cloud_batch))
        target.progress.apply_snapshot(snapshot)
        target.progress.show()
        view = target.progress.session_view
        if view is not None:
            text = (view.counter + ' ' + view.filename).strip() if view.filename else 'Planning iPod'
            finalizing = (view.value == 990 and snapshot.completed == snapshot.known_total
                          and snapshot.completed > 0 and not view.errors and not self.stopped)
            if finalizing:
                text = 'Finalizing' if target._device_finalization_refreshing else self.final_detail
            if target.footer_panel.finalizing != finalizing:
                target.footer_panel.finalizing = finalizing
                target.footer_panel.arrange()
            if view.errors:
                target.status_label.setToolTip('\n'.join(view.errors))
            target._status_message = text
            target.status_label.setText(text)

    def retire_reads(self):
        if self.cloud_reads is None or not self.cloud_reads.active:
            return False
        from .workers import OneShotTask
        self.cloud_reads.stop()
        if self.target.tasks.stopping:
            return True  # Shutdown drain owns the remaining joins.
        self.worker = OneShotTask(self.cloud_reads.close)
        def retired(task):
            if self.target.tasks.stopping:
                self.worker = None
                return  # Shutdown drain owns the join.
            if self.cloud_reads.active and not self.cloud_reads.close_if_idle():
                # Failed launch. Keep ownership while outstanding reads stop,
                # without trying to allocate another thread or blocking Qt.
                QTimer.singleShot(100, self.target, lambda: retired(task))
                return
            self.worker = None
            if not self.stopped and not self.cloud_reads.active:
                from soundbox.cloud_export import CloudExportReads
                self.cloud_reads = CloudExportReads(skip_unreadable=True)
                if self.queued:
                    self.prepare()
                    return
            self.target._maybe_finish_export_target()
        self.target.tasks.start(self.worker, retired)
        return True

    def finish(self):
        finish_cancelled_addition(self)
        errors = self.model.snapshot().errors
        if errors and (self.committed_ids or self.incomplete_ids):
            self.model.stop(error='; '.join(errors))
            self.target.progress.setValue(min(990, self.target.progress.value()))
            self.target.status_label.setText('Earlier songs saved · added playlists need Sync')
            self.target.status_label.setToolTip('\n'.join(errors))
        elif not self.stopped:
            seal = self.model.seal()
            if seal is not None:
                self.model.begin_publication(seal)
                self.model.finish_publication(seal)
                self.target.progress.apply_snapshot(self.model.snapshot())
        self.target._device_coordinator.session_operation_id = None

    def cancel(self, reason):
        self.stopped = True
        if self.cloud_reads is not None:
            self.cloud_reads.stop()
        self.deferred = None
        self.capturing = False
        self.model.stop(cancelled=reason == CancellationReason.USER_CANCEL)
        self.pending.clear()
        self.cloud_tail = None
        self.prepared = None
        if self.worker is not None:
            request_cancel(self.worker.cancellation, reason)

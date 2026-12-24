"""One native export session, with concurrently prepared successor generations.

Device writers remain ordinary immutable transactions. This owner prepares C
from B's retained candidate, waits for B's joined durable result, then binds C;
new intake never mutates an executing journal or interrupts its copy stream.
"""
import hashlib
import json
from typing import Any

from PySide6.QtCore import QTimer

from soundbox import manifest
from soundbox.export_session import ExportAsset, ExportIntent, ExportSession
from soundbox.operation_control import CancellationReason, OperationCancelled, request_cancel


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
        self.steps = ()
        self.target._device_coordinator.session_operation_id = self.model.operation_id
        self.render()

    @property
    def holding(self):
        return bool(not self.stopped and not self.finishing and (self.pending or self.capturing or self.worker or self.prepared or self.deferred))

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
        pending_paths = {'/' + item.relative_path.as_posix() for item in pending_items}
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
            assets.append(ExportAsset(path, tuple(identities), size=size,
                                      fingerprint=digest, requires_transfer=transfer))
            if not transfer and path not in ticket.known_asset_ids:
                retained.append(path)
        covered = {identity for asset in assets for identity in asset.logical_ids}
        self.model.resolve_delta(ticket, assets, omitted_ids=selected - covered, verified_ids=retained)
        return tuple(('/' + item.relative_path.as_posix(), item.source.name) for item in pending_items)

    def planned(self, result, capture):
        plan = result[0] if isinstance(result, tuple) else result
        if isinstance(plan, Exception) or self.stopped:
            return
        self.plan = plan
        self.capture = capture
        if self.initial is not None:
            self.steps = self._assets(plan, self.initial)
            self.initial = None
        self.render()
        QTimer.singleShot(0, self.target, self.prepare)

    def prepare(self):
        if (not self.current() or self.plan is None or self.worker is not None
                or self.capturing or self.prepared is not None or not self.pending):
            self.advance()
            return
        from .ipod_export_capture import request_ipod_export
        # Multiple clicks accepted before this source turn are one delta.
        selected = {}
        for playlist in self.pending:
            selected[manifest.playlist_key(playlist)] = playlist
        self.pending.clear()
        ticket = self.model.take_delta()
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

    def _plan_delta(self, ticket, capture):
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
            kwargs = dict(titles=inputs.titles, artists=inputs.artists, art_cache=target.art_cache,
                          stock_art_cache=target.stock_art_cache, display_rows=inputs.display_rows)
            if self.kind == 'dual':
                kwargs['rockbox_art_cache'] = target.rockbox_art_cache
            result = (extend_dual_export if self.kind == 'dual' else extend_stock_export)(
                base, inputs.library, inputs.playlists, **kwargs)
            verify_ipod_export_capture(capture, target.art_cache)
            return result
        worker = OneShotTask(prepare)
        self.worker = worker
        setattr(worker, '_task_owner_retirement', True)
        target.tasks.start(worker, lambda task: self._prepared(task, ticket, capture))

    def _prepared(self, worker, ticket, capture):
        if self.worker is not worker:
            return
        self.worker = None
        if self.stopped:
            self.target._maybe_finish_export_target()
            return
        result = getattr(worker, 'result', None)
        try:
            capture.require_current(self.target, self.target.path)
            if isinstance(result, Exception):
                raise result
            if result is None:
                self.model.resolve_delta(ticket, (), omitted_ids=tuple(
                    identity for intent in ticket.intents for identity in intent.logical_ids
                    if identity not in ticket.known_logical_ids))
                self.committed_ids.update(self._capture_ids)
            else:
                steps = self._assets(result, ticket)
                self.prepared = result, capture, steps, self._capture_ids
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
        self.result = result
        if self.pending or self.capturing or self.worker is not None or self.prepared is not None:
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
            try:
                capture.require_current(self.target, self.target.path)
                bound = (bind_dual_successor if self.kind == 'dual' else bind_stock_successor)(plan, self.result)
            except Exception as error:
                self.model.stop(error='Added playlists need Sync — ' + str(error))
                self.stopped = True
                self.target._flash_status('Added playlists need Sync — ' + str(error), 15)
                self.prepared = None
                self.finishing = True
                callback, self.deferred = self.deferred, None
                callback()
                return
            self.plan, self.capture, self.steps = bound, capture, steps
            self.active_ids = record_ids
            self.prepared = None
            self.result = None
            self.deferred = None
            self.target._exporting = False
            if self.kind == 'dual':
                self.target._commit_dual_ipod_plan(self.target.path, bound, _export_capture=capture)
            else:
                self.target._commit_stock_ipod_plan(self.target.path, bound, _export_capture=capture)
            QTimer.singleShot(0, self.target, self.prepare)
        elif self.pending and self.worker is None and not self.capturing:
            self.prepare()
        elif self.worker is None and not self.capturing:
            self.finishing = True
            callback, self.deferred = self.deferred, None
            callback()

    def observe(self, worker, stage, done, total, label):
        steps = getattr(worker, '_native_session_steps', ())
        if self.stopped or not steps:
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

    def finish(self):
        finish_cancelled_addition(self)
        errors = self.model.snapshot().errors
        if errors and self.committed_ids:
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
        self.deferred = None
        self.capturing = False
        self.model.stop(cancelled=reason == CancellationReason.USER_CANCEL)
        self.pending.clear()
        self.prepared = None
        if self.worker is not None:
            request_cancel(self.worker.cancellation, reason)

"""Expandable CDJ sessions over immutable deltas and independently owned workers.

The window retains source/canonical ownership. Each target's controller retains
its own source wait, plan, cancellation, publication and final presentation; no
export callback borrows the window's iPod worker or progress state.
"""
from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import logging
from pathlib import Path
from threading import Event
import time

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QMessageBox

from soundbox.device_operations import DeviceCommand, Phase, adapter_result
from soundbox.export_snapshot import capture_export
from soundbox.operation_control import CancellationReason, OperationCancelled, request_cancel
from soundbox.export_session import ExportSession, ExportIntent, ExportAsset
from .cdj import (
    CdjWorker, _cdj_media_guard, _require_cdj_originals, _source_edits_error,
    _source_edits_pending, cdj_suspended, suspend_cdj_failure,
)
from .devices import device_facts, device_target_profile
from .task_owner import TaskOwner
from .export_session_presentation import ExportSessionPresentation
from .device_progress import CopyAverage
from .device_export_footer import ExportPanel, footer_message, get_device_export_footer


def cdj_controller(host):
    controller = vars(host).get('_cdj_exports')
    if controller is None:
        controller = host._cdj_exports = CdjExports(host)
    return controller


def _source(host):
    library = host.lib
    return ((str(library.source), library.source_kind, library.source_library_id)
            if library is not None else None)


@dataclass
class CdjRequest:
    identity: object
    role: str
    source: tuple
    playlists: tuple
    standalone: tuple
    native_uuids: dict
    capture: object = None
    volume_uuid: str = ''
    destination_failed: Event = field(default_factory=Event, compare=False, repr=False)


@dataclass
class CdjLane:
    path: str
    role: str
    queued: deque = field(default_factory=deque)
    request: CdjRequest | None = None
    worker: object = None
    plan: object = None
    caption: str = ''
    value: int = 0
    result: object = None
    state: object = None
    phase: str = 'waiting'
    copy_state: dict = field(default_factory=dict)
    maximum: int = 0
    reviewed: bool = False
    preparation: int = 0
    refreshed: object = None
    wrote_catalog: bool = False
    finalizing: bool = False
    session: object = None
    requests: dict = field(default_factory=dict)
    delta_worker: object = None
    delta_base: object = None
    delta_ticket: object = None
    ready_plans: deque = field(default_factory=deque)
    latest_plan: object = None
    owned_plans: list = field(default_factory=list)
    copy_complete: bool = False
    pending_terminal: object = None
    last_manifest: object = None
    asset_keys: dict = field(default_factory=dict)
    change_positions: dict = field(default_factory=dict)
    admitted_assets: set = field(default_factory=set)

    @property
    def waiting_for_source(self):
        if self.request is None or self.worker is not None or self.delta_worker is not None:
            return False
        if self.state is None:
            return self.request.capture is None
        return (self.phase == 'waiting-extension' and self.state.phase == Phase.READY
                and self.delta_ticket is not None and not self.ready_plans
                and any(self.requests[item.key].capture is None for item in self.delta_ticket.intents))


class CdjExports(QObject):
    def exporting(self, path, role):
        identity = self.host._device_coordinator.mounts.get(path)
        if identity is None:
            return False
        lane = self.lanes.get((path, role, identity.mount_epoch))
        return lane is not None and lane.request is not None and lane.request.identity == identity

    def owned(self, path=None):
        return any((path is None or lane.path == path)
                   and (lane.request is not None or lane.worker is not None or lane.delta_worker is not None)
                   for lane in self.lanes.values())

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.tasks = TaskOwner(self)
        self.lanes = {}
        self.waiting_deletes = set()
        self.closed = False
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.setInterval(100)
        self.retry.timeout.connect(self.kick)
        self.footer = get_device_export_footer(host)
        self.footer.selection_changed.connect(self.present)
        self.panel = ExportPanel(host)
        self.panels = {}
        self.progress = self.panel.progress
        self.cancel = self.panel.cancel
        self.caption = self.panel.caption

    def _register_panel(self, key, path):
        if key not in self.panels:
            panel = ExportPanel(self.host) if self.panels else self.panel
            panel.cancel.clicked.connect(lambda: self.cancel_target(key))
            self.panels[key] = panel
            self.footer.register(key, f'{Path(path).name} · USB', panel)
        self.footer.begin(key)
        self.panels[key].progress.show()

    def enqueue(self, path, playlists=(), *, standalone=(), target_role='generic_usb', drop_target=None):
        host = self.host
        if self.closed or host._shutting_down or host._state_maintenance or host.lib is None:
            return False
        if path in vars(host).get('_usb_orders', {}):
            host._flash_status('Saving USB playlist order. Try exporting again in a moment.', 5)
            return False
        coordinator = host._device_coordinator
        identity = coordinator.mounts.get(path)
        if cdj_suspended(host, path):
            host._flash_status('USB I/O failed. Eject normally and reconnect before exporting.', 15)
            return False
        facts = device_facts(path, cached_only=True)
        from .devices import physical_device_key
        coordinator.bind_physical(path, physical_device_key(path, getattr(host, '_mount_snapshot', ())))
        profile = device_target_profile(host._device_profiles.get(path),
                                       '' if target_role == 'generic_usb' else target_role)
        if (target_role != 'generic_usb' or identity is None or identity.mount_token != host._device_mount_tokens.get(path)
                or not facts.volume_uuid or not facts.writable or profile is None
                or profile.kind != 'generic_usb' or not profile.cdj_export
                or drop_target is not None and drop_target != (identity.mount_token, facts.volume_uuid)
                or path in getattr(host, '_usb_format_volumes', ())):
            host._flash_status('USB changed or unavailable; choose the connected target again', 15)
            return False
        library = host.lib
        native = {playlist.pid for playlist in library.playlists}
        nodes = {row['ID']: row for row in library.source_playlist_catalog.get('nodes', ())}
        selected = {playlist.pid for playlist in playlists if playlist.pid in native}
        uuids = {key: nodes[key]['UUID'] for key in selected
                 if key in nodes and nodes[key].get('UUID') and nodes[key].get('rb_local_deleted') == 0}
        if library.source_kind == 'rekordbox-db' and set(uuids) != selected:
            host._flash_status('Refresh the selected playlist identities before exporting', 15)
            return False
        request = CdjRequest(identity, target_role, _source(host), tuple(deepcopy(playlists)),
                             tuple(deepcopy(standalone)), uuids)
        request.volume_uuid=facts.volume_uuid
        key = (path, target_role, identity.mount_epoch)
        lane = self.lanes.setdefault(key, CdjLane(path, target_role))
        if lane.request is not None and (lane.pending_terminal is not None
                or lane.state is not None and lane.state.cancellation.is_set()):
            host._flash_status('USB export is stopping. Retry when it finishes.', 5)
            return False
        if lane.request is None and lane.worker is None and lane.delta_worker is None:
            lane.session=ExportSession(request.source,
                (path,identity.mount_token,identity.mount_epoch,facts.volume_uuid),'cdj')
            lane.requests={}
            lane.latest_plan=None
            lane.owned_plans=[]
            lane.ready_plans.clear()
            lane.pending_terminal=None
            lane.last_manifest=None
            lane.copy_complete=False
            lane.result=None
            lane.value=0
            lane.preparation=0
            lane.refreshed=None
            lane.wrote_catalog=False
            lane.copy_state={}
            lane.reviewed=False
            lane.finalizing = False
            lane.phase='waiting'
            lane.delta_ticket=None
            lane.asset_keys={}
            lane.change_positions={}
            lane.admitted_assets=set()
        intents=self._intents(request, library)
        if not intents:
            host._flash_status('Choose playlists or songs to export to this USB',15)
            return False
        try:
            added=lane.session.accept(intents,source=request.source,
                attachment=(path,identity.mount_token,identity.mount_epoch,facts.volume_uuid),domain='cdj')
            retried = set(lane.session.retry_failed(intent.key for intent in intents))
        except (ValueError,RuntimeError) as error:
            host._flash_status(str(error),15)
            return False
        if not added and not retried:
            return True
        # Preserve successful captures. A failed capture must be replaced
        # so its cached exception cannot poison every later attempt.
        needs_capture = False
        for intent in intents:
            previous = lane.requests.get(intent.key)
            if previous is None or (intent.key in retried and isinstance(previous.capture, Exception)):
                lane.requests[intent.key] = request
                needs_capture = True
        if lane.request is None:lane.request=request
        if needs_capture and not _source_edits_pending(host) and not _source_edits_error(host):
            try:
                request.capture=capture_export(library,playlists,standalone=standalone,
                    titles=host.titles,artists=host.overrides,complete=not playlists and not standalone)
            except Exception as error:
                request.capture=error
        self._register_panel(key, path)
        self.footer.select(key)
        if lane.worker is not None or lane.latest_plan is not None:
            QTimer.singleShot(0,self,self.kick)
            self.present()
        else:self.kick()
        return True

    @staticmethod
    def _intents(request, library):
        from soundbox.manifest import playlist_key
        output=[]
        for playlist in request.playlists:
            payload=json.dumps(asdict(playlist),sort_keys=True,separators=(',',':')).encode()
            output.append(ExportIntent('playlist:'+playlist_key(playlist),payload,
                tuple(track.track_id for track in library.resolve(playlist))))
        for track in request.standalone:
            payload=json.dumps((track.track_id,track.native_id,track.source_uuid,str(track.path))).encode()
            output.append(ExportIntent('track:'+track.track_id,payload,(track.track_id,)))
        return tuple(output)

    def current(self, request):
        if request is None or request.destination_failed.is_set() or cdj_suspended(self.host, request.identity.path):
            return False
        if request.volume_uuid:
            current=device_facts(request.identity.path,cached_only=True).volume_uuid
            if current and current!=request.volume_uuid:return False
        return (not self.closed and not self.host._shutting_down and not self.host._state_maintenance
                and _source(self.host) == request.source
                and self.host._device_coordinator.mounts.get(request.identity.path) == request.identity)

    def kick(self):
        if self.closed:
            return
        waiting = False
        for lane in tuple(self.lanes.values()):
            if lane.session is not None:
                self._kick_session(lane)
                continue
            if lane.phase == 'waiting-copy':
                if lane.state is not None and lane.state.cancellation.is_set():
                    self._finish(lane, OperationCancelled('CDJ request cancelled before device writes'))
                    continue
                if not self.current(lane.request):
                    self._finish(lane, OperationCancelled('USB or source changed while waiting for its copy stream'))
                    continue
                command = lane.state.command if lane.state is not None else None
                if command is not None and self.host._device_coordinator.copy_allowed(command, excluding=lane.state):
                    self._review(lane, lane.plan)
                else:
                    waiting = True
                continue
            if lane.worker is not None or lane.state is not None:
                continue
            if lane.request is None:
                if not lane.queued:
                    continue
                lane.request = lane.queued.popleft()
                lane.result = None
                lane.value = 0
                lane.maximum = 0
                lane.copy_state = {}
                lane.reviewed = False
            request = lane.request
            if not self.current(request):
                self._finish(lane, OperationCancelled('USB or source changed; choose the current selection again'))
                continue
            error = _source_edits_error(self.host) if request.capture is None else ''
            if error:
                self._finish(lane, RuntimeError(error))
                continue
            if request.capture is None and _source_edits_pending(self.host):
                lane.caption = 'Waiting for source edits'
                waiting = True
                continue
            if self.host._device_coordinator.owned(lane.path, 'cdj'):
                lane.caption = 'Waiting for USB ownership'
                waiting = True
                continue
            try:
                if request.capture is None:
                    self._capture(request)
                self._plan(lane)
            except Exception as error:
                self._finish(lane, error)
        if waiting:
            self.retry.start()
        self.present()

    def _captures(self,lane,ticket):
        """Freeze source waits for only this delta, without reserving a copy stream."""
        groups={}
        for intent in ticket.intents:
            request=lane.requests[intent.key]
            if not self.current(request):raise OperationCancelled('USB or source changed before its addition')
            if request.capture is None:
                error=_source_edits_error(self.host)
                if error:raise RuntimeError(error)
                if _source_edits_pending(self.host):
                    self.retry.start()
                    return None
                self._capture(request)
            if isinstance(request.capture,Exception):raise request.capture
            group=groups.setdefault(id(request.capture),[request.capture,set()])
            group[1].add(intent.key)
        return tuple((capture,frozenset(keys)) for capture,keys in groups.values())

    @staticmethod
    def _materialize(ticket,groups):
        """Merge detached new captures on the worker, preserving first-admitted identities."""
        from soundbox.manifest import playlist_key
        first=None
        selected=[]
        native_playlists={}
        standalone={}
        nodes={}
        sources={}
        for capture,keys in groups:
            inputs=capture.materialize()
            if first is None:first=inputs
            else:
                for identity,track in inputs.library.tracks_by_id.items():
                    previous=first.library.tracks_by_id.get(identity)
                    if previous is not None and (previous.native_id,previous.source_uuid,str(previous.path))!=(track.native_id,track.source_uuid,str(track.path)):
                        raise ValueError('Captured addition changed an already selected source identity')
                    first.library.tracks_by_id.setdefault(identity,track)
                for key,value in inputs.titles.items():first.titles.setdefault(key,value)
                for key,value in inputs.artists.items():first.artists.setdefault(key,value)
                for name in ('info_overrides','media_facts'):
                    target=getattr(first.library,name,{})
                    for key,value in getattr(inputs.library,name,{}).items():target.setdefault(key,value)
                    setattr(first.library,name,target)
            for playlist in inputs.library.playlists:
                native_playlists.setdefault(playlist.pid or playlist_key(playlist),playlist)
            for row in inputs.library.source_playlist_catalog.get('nodes',()):
                previous=nodes.get(row['ID'])
                if previous is not None and previous!=row:raise ValueError('Captured playlist identities disagree')
                nodes[row['ID']]=row
            for path in capture.sources:sources.setdefault(str(path),path)
            selected.extend(playlist for playlist in inputs.playlists if 'playlist:'+playlist_key(playlist) in keys)
            standalone.update((track.track_id,track) for track in inputs.standalone if 'track:'+track.track_id in keys)
        if first is None:raise ValueError('An export addition has no immutable capture')
        first.library.source_playlist_catalog={'nodes':list(nodes.values())}
        first.library.playlists=list(native_playlists.values())
        first.library.export_source_paths=tuple(sources.values())
        return replace(first,playlists=tuple(selected),standalone=tuple(standalone.values()))

    def _kick_session(self,lane):
        if lane.request is None:return
        if lane.pending_terminal is not None:
            if lane.worker is None and lane.delta_worker is None:
                self._finish_now(lane,lane.pending_terminal)
            return
        if not self.current(lane.request):
            if lane.state is not None:
                request_cancel(lane.state.cancellation,CancellationReason.STALE)
            if lane.worker is None:
                self._finish(lane,OperationCancelled('USB or source changed; export outcome needs review'))
            return
        if lane.latest_plan is not None and lane.delta_worker is None:
            ticket=lane.delta_ticket or lane.session.take_delta()
            if ticket is not None:
                lane.delta_ticket=ticket
                try:
                    groups=self._captures(lane,ticket)
                    if groups is not None:self._extend(lane,ticket,groups)
                except Exception as error:
                    lane.session.reject_delta(ticket,error)
                    lane.delta_ticket=None
        if lane.worker is not None:return
        if lane.phase=='waiting-copy':
            if lane.state.cancellation.is_set():
                self._finish(lane,OperationCancelled('CDJ export cancelled before its copy stream'))
            elif self.host._device_coordinator.copy_allowed(lane.state.command,excluding=lane.state):
                self._review(lane,lane.plan)
            else:self.retry.start()
            return
        if lane.latest_plan is None:
            if self.host._device_coordinator.owned(lane.path,'cdj'):
                lane.caption='Waiting for USB ownership'
                self.retry.start()
                return
            ticket=lane.delta_ticket or lane.session.take_delta()
            if ticket is None:return
            lane.delta_ticket=ticket
            try:
                groups=self._captures(lane,ticket)
                if groups is None:
                    lane.caption='Waiting for source edits'
                    return
                self._initial(lane,ticket,groups)
            except Exception as error:
                lane.session.reject_delta(ticket,error)
                lane.delta_ticket=None
                self._finish(lane,error)
            return
        if lane.copy_complete:
            if lane.ready_plans:
                lane.copy_complete=False
                lane.reviewed=False
                self._review(lane,lane.ready_plans.popleft())
            elif lane.delta_worker is None and lane.delta_ticket is None:
                snapshot=lane.session.snapshot()
                if snapshot.planning:
                    self.retry.start()
                elif snapshot.errors:
                    from soundbox.operation_control import CommittedOperationError
                    self._finish(lane,CommittedOperationError('Export saved; additions need attention — '+'; '.join(snapshot.errors),lane.last_manifest))
                else:
                    seal=lane.session.seal()
                    if seal is None:
                        self._finish(lane,RuntimeError('Export session has unfinished publication receipts'))
                    else:
                        lane.session.begin_publication(seal)
                        lane.session.finish_publication(seal)
                        self._finish_now(lane, lane.last_manifest, unchanged=not lane.wrote_catalog)

    def _initial(self,lane,ticket,groups):
        from soundbox.cdj_export import plan_export
        facts=device_facts(lane.path,cached_only=True)
        request=lane.request
        profile=deepcopy(self.host.settings.get('cdj_my_settings',{}))
        prepare_export = _cdj_media_guard(self.host)
        def prepare(cancel,progress):
            if cancel() or not self.current(request):raise OperationCancelled('CDJ capture was cancelled before preparation')
            inputs=self._materialize(ticket,groups)
            return prepare_export(inputs, plan_export, inputs.library,inputs.playlists,lane.path,
                token=request.identity.mount_token,volume_uuid=facts.volume_uuid,
                titles=inputs.titles,artists=inputs.artists,art_cache=self.host.art_cache,
                standalone=inputs.standalone,additive=True,target_role=lane.role,
                global_profile=profile,recovery_root=self.host._data_file.parent/'cdj-recovery',
                should_cancel=cancel,on_progress=progress)
        def ready(result):
            if isinstance(result,Exception):
                lane.session.reject_delta(ticket,result)
                lane.delta_ticket=None
                self._finish(lane,result)
                return
            self._admit(lane,ticket,result)
            lane.delta_ticket=None
            self._review(lane,result)
        self._start(lane,prepare,Phase.PLANNING,ready)

    def _extend(self,lane,ticket,groups):
        from soundbox.cdj_export import extend_export
        from soundbox.device_staging import destination_write_failed

        base = lane.latest_plan
        request = lane.request
        stop = lane.state.cancellation
        prepare_export = _cdj_media_guard(self.host)

        def prepare(cancel, progress):
            try:
                if cancel() or not self.current(request):
                    raise OperationCancelled('Source changed or addition was cancelled before preparation')
                inputs = self._materialize(ticket, groups)
                return prepare_export(inputs, extend_export, base, inputs.library, inputs.playlists,
                    predecessor=base, titles=inputs.titles, artists=inputs.artists, art_cache=self.host.art_cache,
                    standalone=inputs.standalone, should_cancel=cancel, on_progress=progress)
            except Exception as error:
                if destination_write_failed(error):
                    # The publisher can reach rollback before Qt delivers the joined result.
                    request.destination_failed.set()
                    request_cancel(stop, CancellationReason.FAILURE)
                raise

        worker = CdjWorker(prepare)
        worker.stop = stop
        lane.delta_worker=worker
        lane.delta_base=base
        def retired(captured):
            if lane.delta_worker is not captured:return
            lane.delta_worker=None
            lane.delta_base=None
            lane.delta_ticket=None
            result=captured.result
            if isinstance(result, Exception) and destination_write_failed(result):
                suspend_cdj_failure(self.host, request.identity, result)
                lane.session.reject_delta(ticket, result)
            elif lane.pending_terminal is not None or not self.current(request) or lane.state.cancellation.is_set():
                close=getattr(result,'close',None)
                if close is not None:close()
            elif isinstance(result,Exception):
                lane.session.reject_delta(ticket,result)
            else:
                try:
                    self._admit(lane,ticket,result)
                    lane.ready_plans.append(result)
                except Exception as error:
                    result.close()
                    lane.session.reject_delta(ticket,error)
            self._retire_plans(lane)
            self.kick()
        self.tasks.start(worker,retired)

    def _admit(self,lane,ticket,plan):
        """Publish backend asset proofs without acknowledging another active transfer."""
        selected={identity for intent in ticket.intents for identity in intent.logical_ids}
        changes={change.path:change for change in plan.changes if change.new_sha256}
        assets={}
        verified=[]
        for row in plan.manifest['view']['track_rows']:
            if int(row['master_db_id'])!=plan.manifest['db_id']:continue
            native=int(row['source_id'])
            binding=plan.captured_bindings.get(native)
            if binding is None:continue
            logical=binding[0]
            if logical not in selected or logical in ticket.known_logical_ids:continue
            path=row['audio'].lstrip('/')
            inventory=plan.manifest['files'].get(path,{})
            fingerprint=inventory.get('sha256') or hashlib.sha256(json.dumps(
                ('native-inventory',row['master_db_id'],row['source_id'],row['audio'],row.get('file_size'))).encode()).hexdigest()
            key=path+'|'+fingerprint
            previous=assets.get(key)
            identities=tuple(dict.fromkeys((*previous.logical_ids,logical))) if previous else (logical,)
            transfer=path in changes
            asset=ExportAsset(key,identities,'audio',int(inventory.get('size') or row.get('file_size') or 0),fingerprint,transfer)
            assets[key]=asset
            if not transfer and key not in ticket.known_asset_ids:verified.append(key)
        lane.session.resolve_delta(ticket,assets.values(),verified_ids=verified)
        lane.admitted_assets.update(assets)
        lane.latest_plan=plan
        lane.owned_plans.append(plan)
        mapping={row['audio'].lstrip('/'):row for row in plan.manifest['view']['track_rows']}
        plan._session_asset_keys={}
        for path,row in mapping.items():
            fingerprint=plan.manifest['files'].get(path,{}).get('sha256')
            key=path+'|'+str(fingerprint)
            if fingerprint and (key in ticket.known_asset_ids or key in assets):plan._session_asset_keys[path]=key

    def _retire_plans(self,lane):
        for plan in lane.owned_plans:
            if (plan is not lane.plan and plan is not lane.latest_plan and plan is not lane.delta_base
                    and all(plan is not pending for pending in lane.ready_plans)):
                plan.close()

    def _capture(self, request):
        library = self.host.lib
        fresh = {playlist.pid: playlist for playlist in library.playlists}
        nodes = {row['ID']: row for row in library.source_playlist_catalog.get('nodes', ())}
        if any(key not in fresh or nodes.get(key, {}).get('UUID') != uuid
               or nodes[key].get('rb_local_deleted') != 0 for key, uuid in request.native_uuids.items()):
            raise ValueError('Selected playlist changed while waiting for source edits')
        selected = []
        for playlist in request.playlists:
            if playlist.pid in request.native_uuids:
                current = fresh[playlist.pid]
                if (current.name,current.folder_path,list(current.effective_keys))!=(
                        playlist.name,playlist.folder_path,list(playlist.effective_keys)):
                    raise ValueError('Selected playlist intention changed while waiting; choose its current row')
                if playlist.export_folder_path is not None and current.folder_path != playlist.folder_path:
                    raise ValueError('Selected folder changed while waiting for source edits')
                playlist = replace(current, export_key=playlist.export_key,
                    export_folder_path=list(playlist.destination_folder_path)
                    if playlist.export_folder_path is not None else None)
            selected.append(playlist)
        for track in request.standalone:
            current=library.tracks_by_id.get(track.track_id)
            if current is None or (current.native_id,current.source_uuid,str(current.path),str(current.native_path))!=(
                    track.native_id,track.source_uuid,str(track.path),str(track.native_path)):
                raise ValueError('Selected standalone song changed while waiting for its capture')
        request.capture = capture_export(library, selected, standalone=request.standalone,
            titles=self.host.titles, artists=self.host.overrides,
            complete=not selected and not request.standalone)

    def _start(self, lane, operation, phase, finished):
        request = lane.request
        worker = CdjWorker(operation)
        command = DeviceCommand(request.identity, 'plan-cdj' if phase == Phase.PLANNING else 'commit-cdj', domain='cdj')
        if lane.session is not None:command=replace(command,operation_id=lane.session.operation_id)
        coordinator = self.host._device_coordinator
        if lane.state is None:
            state = coordinator.begin(command, worker, phase, independent=True)
            lane.state = state
        else:
            state = lane.state
            state.phase = Phase.READY
            state = coordinator.handoff(state.worker, command, worker, phase)
            command = state.command
        lane.phase = 'planning' if phase == Phase.PLANNING else 'executing'
        worker.stop = state.cancellation
        worker.device_command = command
        lane.worker = worker
        worker.detail_progress.connect(lambda stage, done, total, label:
            self._progress(lane, worker, stage, done, total, label))

        def retired(captured):
            if lane.worker is not captured or lane.request is not request:
                close = getattr(captured.result, 'close', None)
                if close is not None and captured.result is not lane.plan:
                    close()
                coordinator.finished(captured)
                return
            current = lane.worker is captured and lane.request is request and self.current(request)
            if lane.worker is captured:
                lane.worker = None
            if phase == Phase.EXECUTING and request.destination_failed.is_set():
                # Suspension must not discard a joined generation or its recovery status.
                self._finish(lane, captured.result)
            elif not current:
                result = captured.result
                close = getattr(result, 'close', None)
                if close is not None:
                    close()
                self._finish(lane, OperationCancelled('USB or source changed; export outcome needs review'))
            elif phase == Phase.PLANNING and state.cancellation.is_set():
                close = getattr(captured.result, 'close', None)
                if close is not None:
                    close()
                self._finish(lane, OperationCancelled('CDJ request cancelled before device writes'))
            else:
                lane.phase = 'reviewing' if phase == Phase.PLANNING else 'finalizing'
                try:
                    finished(captured.result)
                except Exception as error:
                    self._finish(lane, error)
            self.host._update_device_action_state()
            connections = vars(self.host).get('_device_connections')
            if connections is not None:
                connections.schedule()
            self.kick()

        self.tasks.start(worker, retired)

    def _plan(self, lane):
        from soundbox.cdj_export import plan_export
        host = self.host
        request = lane.request
        facts = device_facts(lane.path, cached_only=True)
        profile = deepcopy(host.settings.get('cdj_my_settings', {}))
        lane.caption = 'Preparing CDJ export'

        prepare_export = _cdj_media_guard(self.host)
        def prepare(cancel, progress):
            if not self.current(request):
                raise OperationCancelled('USB or source changed before preparation')
            inputs = request.capture.materialize()
            return prepare_export(inputs, plan_export, inputs.library, inputs.playlists, lane.path,
                token=request.identity.mount_token, volume_uuid=facts.volume_uuid,
                titles=inputs.titles, artists=inputs.artists, art_cache=host.art_cache,
                standalone=inputs.standalone, additive=True, target_role=request.role,
                global_profile=profile, recovery_root=host._data_file.parent / 'cdj-recovery',
                should_cancel=cancel, on_progress=progress)

        self._start(lane, prepare, Phase.PLANNING, lambda result: self._review(lane, result))

    def _review(self, lane, result):
        if isinstance(result, Exception):
            self._finish(lane, result)
            return
        lane.plan = result
        if lane.session is not None:self._retire_plans(lane)
        if result.overwritten_playlists and not lane.reviewed:
            reviewed_request = lane.request
            answer = QMessageBox.question(self.host, 'Overwrite USB playlists?',
                'Export will replace these USB playlists:\n\n' + '\n'.join(result.overwritten_playlists[:12]),
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            # The nested event loop can already retire a disconnected drive.
            if lane.request is not reviewed_request:
                return
            if answer != QMessageBox.Yes:
                self._finish(lane, OperationCancelled('USB playlist overwrite cancelled'))
                return
        lane.reviewed = True
        if not self.current(lane.request) or lane.state is not None and lane.state.cancellation.is_set():
            self._finish(lane, OperationCancelled('USB or source changed before publication'))
            return
        if not result.requires_commit:
            self._finish(lane, result.manifest, unchanged=True)
            return
        if lane.state is not None and not self.host._device_coordinator.copy_allowed(lane.state.command, excluding=lane.state):
            lane.phase = 'waiting-copy'
            lane.state.phase = Phase.READY
            lane.caption = 'Waiting for device copy stream'
            self.retry.start()
            self.present()
            return
        from soundbox.cdj_transaction import commit
        lane.finalizing = False
        lane.caption = 'Exporting CDJ USB'
        if lane.session is None:
            lane.copy_state = dict(average=CopyAverage(), bytes=0, songs=0,
                total=sum(max(0, change.size) for change in result.changes
                          if change.new_sha256 and change.path.startswith('Contents/')),
                count=sum(1 for change in result.changes
                          if change.new_sha256 and change.path.startswith('Contents/')))
        else:
            lane.copy_state.setdefault('average',CopyAverage())
            lane.asset_keys=getattr(result,'_session_asset_keys',{})
            lane.change_positions={change.path:index for index,change in enumerate(result.changes)}
        request = lane.request

        facts = device_facts(lane.path, cached_only=True)
        result_snapshot = None

        def publish(cancel, progress):
            nonlocal result_snapshot
            if not self.current(request):
                raise OperationCancelled('USB or source changed before publication')
            _require_cdj_originals(result)
            outcome = commit(result, should_cancel=cancel, on_progress=progress,
                             destination_failed=request.destination_failed.is_set)
            if self.current(request):
                from .usb_device_view import read_native_usb_snapshot
                try:
                    result_snapshot = read_native_usb_snapshot(lane.path, request.identity.mount_token, facts)
                except Exception:
                    logging.getLogger('soundbox').exception('Failed to refresh saved USB catalog')
            return outcome

        # Keep the browser read under the same device ownership. Only the
        # joined callback may publish it, and only for the original attachment.
        def published(outcome):
            if not isinstance(outcome, Exception) or getattr(outcome, 'committed', False):
                lane.wrote_catalog = True
                lane.refreshed = result_snapshot
            self._finish(lane, outcome)

        self._start(lane, publish, Phase.EXECUTING, published)

    def _progress(self, lane, worker, stage, done, total, label):
        if lane.worker is not worker or self.closed:
            return
        state = self.host._device_coordinator.state_for(worker)
        if state is None or not self.host._device_coordinator.current(state.command):
            return
        if lane.session is not None:
            if not self._session_progress(lane,stage,done,total,label):
                return
            key = (lane.path, lane.role, lane.request.identity.mount_epoch)
            self._render_lane(lane, self.footer.panels[key])
            return
        if state.cancellation.is_set():
            lane.caption = 'Finalizing cancelled export'
        else:
            messages = {'CDJ checking':'Checking USB files', 'CDJ saving':'Saving USB update',
                'CDJ publishing':'Updating USB', 'CDJ finalizing':'Saving USB library',
                'CDJ cleanup':'Finishing USB update', 'CDJ finished':'Finishing USB update'}
            lane.maximum = 0
            lane.caption = messages.get(stage, 'Preparing CDJ export')
            if stage == 'CDJ copying' and lane.copy_state:
                values = lane.copy_state
                average = values['average']
                previous = average.copied
                now = time.monotonic()
                average.observe(label, done, now)
                song = label.startswith('Contents/')
                if song:
                    values['bytes'] += average.copied - previous
                    if values.get('path') != label:
                        values['path'] = label
                        values['complete'] = False
                    if total > 0 and done >= total and not values['complete']:
                        values['songs'] += 1
                        values['complete'] = True
                    if values['total']:
                        lane.maximum = 1000
                        lane.value = min(999, values['bytes'] * 1000 // values['total'])
                sample = average.sample(now, force=values.get('family') != song)
                if sample is None:
                    return
                values['family'] = song
                lane.caption = (f'Copying {values["songs"]:,} of {values["count"]:,} songs'
                                if song else 'Writing USB library')
                if sample.bytes_per_second is not None:
                    lane.caption += f' · {sample.bytes_per_second / 1024**2:.1f} MB/s'
        self.present()

    def _session_progress(self,lane,stage,done,total,label):
        previous = lane.preparation, lane.finalizing, lane.caption
        if stage == 'CDJ preparing':
            lane.preparation = max(lane.preparation, 10)
        elif stage == 'CDJ staging' and lane.preparation and total:
            lane.preparation = max(lane.preparation, 10 + 90 * done // total)
        elif stage == 'CDJ rendered' and lane.preparation:
            lane.preparation = max(lane.preparation, 140)
        elif stage == 'CDJ checking' and total:
            lane.preparation = max(lane.preparation, 160 + 40 * done // total)
        elif stage == 'CDJ finalizing':
            lane.finalizing = True
        key=lane.asset_keys.get(label)
        if key is not None:
            if stage=='CDJ copying':
                lane.session.start_asset(key,Path(label).name)
                lane.session.observe_work(key,done,total)
                average=lane.copy_state['average']
                now=time.monotonic()
                average.observe(label,done,now)
                sample=average.sample(now)
                if sample is not None and sample.bytes_per_second is not None:
                    lane.copy_state['speed']=sample.bytes_per_second
            elif stage=='CDJ publishing' and done>=lane.change_positions[label]+1:
                lane.session.start_asset(key,Path(label).name)
                lane.session.verify_asset(key)
        if lane.state.cancellation.is_set():
            lane.caption = 'Finalizing cancelled export'
        elif lane.finalizing:
            lane.caption = 'Finalizing'
        return key is not None or previous != (lane.preparation, lane.finalizing, lane.caption)

    def _finish(self,lane,result,*,unchanged=False):
        suspend_cdj_failure(self.host, lane.request.identity, result)
        if lane.session is None:
            self._finish_now(lane,result,unchanged=unchanged)
            return
        if lane.state is not None:lane.state.phase=Phase.READY
        if isinstance(result,Exception):
            if lane.last_manifest is not None and not getattr(result,'committed',False):
                recovery = getattr(result, 'recovery_status', None)
                if isinstance(result,OperationCancelled):
                    from soundbox.cdj_partial_export import PartialExportCommitted
                    saved,total=self._saved_counts(lane,lane.last_manifest)
                    result=PartialExportCommitted(lane.last_manifest,saved,total)
                else:
                    from soundbox.operation_control import CommittedOperationError
                    result=CommittedOperationError('Export saved; a later addition stopped — '+str(result),lane.last_manifest)
                if recovery is not None:
                    result.recovery_status = recovery
            lane.pending_terminal=result
            if lane.delta_worker is not None:
                reason=CancellationReason.USER_CANCEL if isinstance(result,OperationCancelled) else CancellationReason.FAILURE
                request_cancel(lane.delta_worker.stop,reason)
            if lane.worker is None and lane.delta_worker is None:self._finish_now(lane,result,unchanged=unchanged)
            return
        lane.last_manifest=result
        if lane.plan is not None:
            changed={change.path for change in lane.plan.changes if change.new_sha256}
            for path,key in getattr(lane.plan,'_session_asset_keys',{}).items():
                if path in changed:
                    lane.session.start_asset(key,Path(path).name)
                    lane.session.verify_asset(key)
        lane.copy_complete=True
        lane.phase='waiting-extension'
        lane.finalizing = False
        self._retire_plans(lane)
        self.kick()

    @staticmethod
    def _saved_counts(lane,manifest):
        intended={identity for intent in lane.session.intents for identity in intent.logical_ids}
        bindings=lane.latest_plan.captured_bindings if lane.latest_plan is not None else {}
        saved={bindings[int(row['source_id'])][0] for row in manifest['view']['track_rows']
               if int(row['master_db_id'])==manifest['db_id'] and int(row['source_id']) in bindings
               and bindings[int(row['source_id'])][0] in intended}
        return len(saved),len(intended)

    def _finish_now(self, lane, result, *, unchanged=False):
        finished_request=lane.request
        if finished_request.destination_failed.is_set() and isinstance(result, OperationCancelled):
            from soundbox.device_staging import DestinationWriteError
            from soundbox.operation_control import CommittedOperationError
            message = 'USB I/O failed during export addition'
            if getattr(result, 'committed', False):
                failure = CommittedOperationError(message, result.manifest)
            else:
                failure = DestinationWriteError(message)
            failure.recovery_status = getattr(result, 'recovery_status', 'recovery required')
            result = failure
        if lane.state is not None:
            coordinator = self.host._device_coordinator
            coordinator.publish(lane.state.worker, adapter_result(lane.state.command, result))
            coordinator.finished(lane.state.worker)
            lane.state = None
        if isinstance(result, Exception) and not isinstance(result, OperationCancelled):
            logging.getLogger('soundbox').error('CDJ export failed on %s during %s (%s): %s',
                lane.path, lane.phase, type(result).__name__, result)
        lane.result = result
        lane.phase = 'terminal'
        cancelled = isinstance(result, OperationCancelled)
        committed = getattr(result, 'committed', False) or not isinstance(result, Exception)
        if lane.session is not None and cancelled and committed:
            actual=getattr(result,'manifest',None) or lane.last_manifest
            if actual is not None:
                for path,entry in actual['files'].items():
                    key=path+'|'+entry['sha256']
                    if key in lane.admitted_assets:
                        lane.session.start_asset(key,Path(path).name)
                        lane.session.verify_asset(key)
        if lane.session is not None and isinstance(result,Exception):
            lane.session.stop(cancelled=cancelled,error='' if cancelled else str(result))
        interrupted = vars(self.host).get('_cdj_write_failures', {}).get(lane.path) == finished_request.identity
        if interrupted:
            lane.caption = 'USB I/O failed. Eject and reconnect for recovery.'
        elif cancelled and committed:
            saved,total=(self._saved_counts(lane,result.manifest) if lane.session is not None
                         else (result.saved,result.total))
            lane.caption = f'Cancelled — {saved} of {total} songs saved'
        elif cancelled:
            lane.caption = 'Export cancelled — previous library kept'
        elif isinstance(result, Exception):
            lane.caption = footer_message(str(result)) or 'CDJ export failed'
        else:
            lane.caption = 'Playlist Export Completed' if finished_request.playlists else 'Export Completed'
            lane.value = 1000
        lane.maximum = 1000
        if lane.plan is not None:
            lane.plan.close()
            lane.plan = None
        for plan in lane.owned_plans:plan.close()
        lane.owned_plans.clear()
        lane.latest_plan=None
        lane.ready_plans.clear()
        if isinstance(result, Exception):lane.queued.clear()
        lane.request = None
        if committed and not interrupted and not unchanged and self.current(finished_request):
            from .usb_device_view import UsbSnapshot
            previous = self.host._usb_view_cache.get(lane.path)
            snapshot = lane.refreshed
            if snapshot is None or snapshot.error or snapshot.native is None:
                message = 'Refreshing USB library'
                snapshot = (replace(previous, refresh_status=message) if previous is not None else
                    UsbSnapshot(Path(lane.path), finished_request.identity.mount_token,
                        device_facts(lane.path, cached_only=True), notice=message))
                connections = vars(self.host).get('_device_connections')
                if connections is not None:
                    self.host._usb_view_requests.add(lane.path)
                    connections.schedule()
            lane.refreshed = None
            self.host._usb_view_cache[lane.path] = snapshot
        if (self.host._current_device_path == lane.path
                and (self.host._current_device_role or 'generic_usb') == lane.role
                and self.current(finished_request)):
            self.host._present_usb_device(lane.path)
        self.present()
        key = (lane.path, lane.role, finished_request.identity.mount_epoch)
        self.footer.finish(key, failed=isinstance(result, Exception) and not cancelled,
                           completed=not isinstance(result, Exception))

    def cancel_selected(self):
        self.cancel_target(self.footer.current_key)

    def cancel_target(self, key):
        lane = self.lanes.get(key)
        if lane is None or lane.finalizing:
            return
        lane.queued.clear()
        if lane.state is not None:
            request_cancel(lane.state.cancellation, CancellationReason.USER_CANCEL)
            lane.caption = 'Finalizing cancelled export'
            if lane.worker is None and lane.phase == 'waiting-extension':
                self._finish(lane, OperationCancelled('USB playlist addition cancelled'))
        elif lane.request is not None:
            self._finish(lane, OperationCancelled('CDJ request cancelled before device writes'))
        self.present()

    def present(self, *_args):
        for key, panel in self.footer.panels.items():
            lane = self.lanes.get(key)
            if lane is not None and (key == self.footer.current_key or key in self.footer.live):
                self._render_lane(lane, panel)

    def _render_lane(self, lane, panel):
        progress = panel.progress
        if lane.session is not None:
            # The modal overwrite question can process paint and selection
            # events. Keep the original selection visible until approval.
            if lane.phase == 'reviewing' and not lane.reviewed:
                return
            snapshot = lane.session.snapshot()
            if progress.presentation.owner != (snapshot.operation_id, snapshot.binding):
                progress.presentation = ExportSessionPresentation()
                progress.setValue(lane.value)
            progress.presentation.preparation = lane.preparation
            progress.apply_snapshot(snapshot)
            lane.value = progress.value()
        else:
            progress.setRange(0, lane.maximum)
            progress.setTextVisible(bool(lane.maximum))
            if lane.maximum:
                progress.setValue(lane.value)
        panel.caption.setText(lane.caption)
        speed = lane.copy_state.get('speed')
        detail = f'{speed / 1024**2:.1f} MB/s' if speed and lane.request else lane.caption
        panel.progress.setToolTip(detail)
        cancellable = (lane.request is not None and not lane.finalizing
                       and (lane.state is None or not lane.state.cancellation.is_set()))
        panel.cancel.setEnabled(cancellable)
        panel.cancel.setVisible(cancellable)
        if panel.finalizing != lane.finalizing:
            panel.finalizing = lane.finalizing
            panel.arrange()

    def select_device(self, path, role):
        profile = device_target_profile(self.host._device_profiles.get(path), role)
        identity = self.host._device_coordinator.mounts.get(path)
        key = (path, 'generic_usb',
               getattr(identity, 'mount_epoch', None))
        self.footer.select(key if getattr(profile, 'kind', '') == 'generic_usb' else None)

    def close(self):
        self.closed = True
        self.retry.stop()
        for deletion in tuple(self.waiting_deletes):
            deletion.finish(OperationCancelled('USB playlist delete cancelled'))
        for lane in self.lanes.values():
            lane.queued.clear()
            if lane.worker is not None:
                self.host._device_coordinator.cancel(worker=lane.worker, reason=CancellationReason.SHUTDOWN)
            elif lane.state is not None:request_cancel(lane.state.cancellation,CancellationReason.SHUTDOWN)
        self.tasks.stop()

"""Ordered native prep intentions and acknowledgements on the shared state worker."""
from collections import deque
from dataclasses import dataclass
import errno
import gc
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QEventLoop, QTimer, Signal

from soundbox import analysis, local_grid, local_cues, prep_edits as edits
from soundbox import prep_grid_admission as grid_admission
from soundbox.state_io import StateChangedError
from soundbox.mutation_domain import FrozenDict, FrozenList, freeze_private_json
from soundbox.grid_presentation import prepare_edited_grid
from .task_owner import TaskOwner

_BULK_GRID_ROWS = 2048
_MAX_BULK_GESTURES = 128


@dataclass(frozen=True)
class PrepGesture:
    operation_id: str
    kind: str
    operation: str
    value: int = 0
    page: str = ''
    slot: int = 0
    position: int | None = None


@dataclass(frozen=True)
class NativePrepSeed:
    job_id: str
    owner: object
    epoch: tuple[int, ...]
    duration: float
    grid: FrozenList
    cues: FrozenList


def prep_duration(bar):
    capture = getattr(getattr(bar, 'player', None), 'prep_duration_seconds', None)
    if callable(capture):
        seconds = capture()
        if type(seconds) in (int, float) and seconds > 0 and round(seconds * 1000) == bar._dur:
            return seconds
    return bar._dur / 1000


def _native_seed_job(seed, kind):
    owner = seed.owner
    epoch = analysis.identity(Path(owner.path).stat())
    if tuple(epoch) != seed.epoch:
        raise StateChangedError('Loaded audio changed before its first prep intention')
    return dict(version=2, id=seed.job_id, track_id=owner.track_id, path=owner.path,
        epoch=epoch, native_ready=True, sha256='', duration=seed.duration,
        source=owner.source, library_id=owner.library_id,
        grid=seed.grid if kind == 'grid' else freeze_private_json([]), cues=edits.cues(seed.cues),
        operations=[], prepared=None, error='', native_id=owner.native_id,
        source_uuid=owner.track_uuid, native_path=owner.native_path)


def _binding(window, tid):
    lib=window.lib
    track=lib.tracks_by_id.get(tid) if lib else None
    return ((str(lib.source),lib.source_library_id,lib.source_kind,
             track.native_id,track.source_uuid,str(track.path),str(track.native_path)) if track else None)


class _GridCollections:
    """Space full-heap scans during bulk grid edits and metadata publication.

    The collector is interpreter-wide. Only borrow the pinned interpreter's
    default thresholds. Never disable collection or change its younger cycles.
    """
    _normal = (2000, 10, 10)
    _burst = (2000, 10, 100)

    def __init__(self, parent):
        self._owned = False
        self.timer = QTimer(parent)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.restore)
        parent.destroyed.connect(self.restore)

    def activity(self, *, quiet_ms=1000):
        if not self._owned and gc.isenabled() and gc.get_threshold() == self._normal:
            gc.set_threshold(*self._burst)
            self._owned = True
        if self._owned:
            self.timer.start(max(quiet_ms, self.timer.remainingTime()))

    def restore(self):
        if self._owned and gc.get_threshold() == self._burst:
            gc.set_threshold(*self._normal)
        self._owned = False


class PrepStateLane(QObject):
    """Immediate track-bound cue overlays, then ordered durable intentions."""
    gesture_prepared = Signal(str, object)
    gesture_durable = Signal(str)

    def __init__(self, controller):
        super().__init__(controller)
        self.controller=controller;self.window=controller.window
        self.queue:deque[dict]=deque()
        self.staged={};self.retired={};self.failed=[];self.overlays={}
        self.active=False
        self.timer=QTimer(self);self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.pump)
        self.controller.tags.idle.connect(self.schedule)
        self.controller.tags.changed.connect(self.schedule)
        self._bulk_owner = TaskOwner(self)
        self.grid_collections = _GridCollections(self)
        self._native_seeds = {}

    @property
    def enabled(self):return callable(getattr(self.window,'_commit_tag_state',None))

    @property
    def pending(self):return bool(self.queue) or self.active

    def job(self, tid):
        projected = self.projected_job(tid)
        if projected is not None:
            return projected
        rows=[row for row in self.queue if row['kind']=='admit' and row['tid']==tid]
        row=self.overlays.get(tid) or (rows[-1] if rows else None)
        if row:
            if not self._bound(row):
                raise ValueError('Prep edits belong to the original track and state; intentions preserved')
            return rows[-1]['job'] if rows else row.get('job', self.controller.job(tid))
        return self.controller.job(tid)

    def _bound(self, row):
        if row['kind'] == 'fast':
            return self.controller._source_job_current(row['request'].job_owner)
        if row['kind'] == 'bulk' and not self.controller._source_job_current(row['owner']):
            return False
        repository=row['repository']
        return (self.window._state_repository is repository
            and (repository.generation,repository.area.generation)==row['epoch']
            and row['binding']==_binding(self.window,row['tid']))

    def cues(self, tid):
        row=self.overlays.get(tid)
        if row and self._bound(row):
            values = row['cue_values'] if 'cue_values' in row else row['job']['cues']
            return [dict(cue) for cue in values]
        return None

    def supports_fast(self):
        return all(row['kind'] == 'fast' for row in self.queue)

    def fast_pending(self, tid):
        return any(row['kind'] == 'fast' and row['tid'] == tid
            and type(row['request']) in (grid_admission.ShiftRequest, grid_admission.GridRequest, grid_admission.CueRequest)
            for row in self.queue)

    def pending_shifts(self, tid):
        return tuple(row['request'].value for row in self.queue
            if row['kind'] == 'fast' and row['tid'] == tid
            and type(row['request']) is grid_admission.ShiftRequest)

    def logical_prefix(self, selection):
        current = self.controller.job(selection.owner.track_id)
        prefix = tuple(operation['id'] for operation in current['operations']) if current else ()
        return (*prefix, *(row['request'].operation_id for row in self.queue
            if row['kind'] == 'fast' and row['tid'] == selection.owner.track_id
            and type(row['request']) in (grid_admission.ShiftRequest, grid_admission.GridRequest, grid_admission.CueRequest)))

    def _request_lineage(self, selection):
        """Keep a pending selection's verified route to the current queue.

        A native ACK can retire the selected job before its queued successor
        becomes durable. New gestures then reuse that successor's original
        selection, whose witness alone no longer owns the current queue.
        """
        capture = self.controller._owned_queue_capture()
        if capture is None:
            raise grid_admission.PrepCaptureIneligible('Prep queue is not ready for another gesture')
        if grid_admission._same_capture(selection.capture, capture):
            return ()
        for row in reversed(self.queue):
            request = row.get('request')
            if (row['kind'] == 'fast' and self._bound(row)
                    and type(request) in (grid_admission.ShiftRequest,
                        grid_admission.GridRequest, grid_admission.CueRequest)
                    and request.selection is selection
                    and grid_admission._same_capture(request.capture, capture)):
                return request.lineage
        raise grid_admission.PrepCaptureIneligible(
            'Pending prep gesture has no verified current queue continuation')

    @staticmethod
    def _selection_base(selection, lineage):
        for edge in reversed(lineage):
            if edge.job_owner.job_id == selection.job_owner.job_id:
                return edge.after_job if edge.after_job is not None else edge.before_job
        return selection.frozen_job

    def _fast_row(self, request):
        owner = request.job_owner
        return dict(kind='fast', tid=owner.track_id, request=request,
            repository=owner.repository, epoch=(owner.repository_generation, owner.area_generation))

    def pending_selection(self, tid):
        for row in reversed(self.queue):
            request = row.get('request')
            selection = getattr(request, 'selection', None)
            if (row['kind'] == 'fast' and row['tid'] == tid and selection is not None
                    and self._bound(row)
                    and grid_admission.selection_owners_current(selection, self.controller.current_grid_owner(tid))):
                return selection
        return None

    def grid(self, tid):
        for row in reversed(self.queue):
            if row['tid'] != tid or not self._bound(row):
                continue
            values = row.get('grid_values')
            if values is None and row['kind'] == 'admit' and not row['cue_only']:
                values = row['job']['grid']
            if values:
                return values, values[0][2]
        return None

    def grid_changes_bpm(self, tid):
        for row in self.queue:
            if row['tid'] != tid or not self._bound(row):
                continue
            if row['kind'] == 'admit':
                if any(operation['kind'] == 'grid' and operation['operation'] in ('bpm', 'double', 'halve')
                        for operation in row['job']['operations']):
                    return True
            elif row['kind'] == 'fast' and type(row['request']) is grid_admission.GridRequest:
                if row['request'].operation in ('bpm', 'double', 'halve'):
                    return True
            elif row['kind'] == 'bulk' and row.get('job') is not None:
                if any(operation['kind'] == 'grid' and operation['operation'] in ('bpm', 'double', 'halve')
                       for operation in row['job']['operations']):
                    return True
        return False

    def projected_job(self, tid):
        """Full-freeze fallback follows the exact pending command prefix.

        This is preparation for a later legacy/local admission, never a native
        success or a substitute for the worker's captured canonical proof.
        """
        rows = [row for row in self.queue if row['tid'] == tid]
        prepared = [row for row in rows if row['kind'] == 'bulk' and row.get('job') is not None]
        if prepared:
            row = prepared[-1]
            return row['job'] if self._bound(row) else None
        admitted = [row for row in rows if row['kind'] == 'admit']
        if admitted:
            row = admitted[-1]
            return row['job'] if self._bound(row) else None
        commands = [row for row in rows if row['kind'] == 'fast'
                    and type(row['request']) in (grid_admission.ShiftRequest,
                        grid_admission.GridRequest, grid_admission.CueRequest)]
        if not commands:
            return None
        if any(not self._bound(row) for row in commands):
            raise ValueError('Prep edits belong to the original track and state; intentions preserved')
        job = self.controller.job(tid)
        if job is None:
            job, _present = grid_admission._base_job(commands[0]['request'])
        job = grid_admission._plain(job)
        for row in commands:
            request = row['request']
            if type(request) is grid_admission.CueRequest:
                job = edits.operation(job, 'cue', request.operation, page=request.page,
                    slot=request.slot, position=request.position)
            else:
                operation = request.operation if type(request) is grid_admission.GridRequest else 'shift'
                job = edits.operation(job, 'grid', operation, request.value)
            job['operations'][-1]['id'] = request.operation_id
        return job

    def prepares_large_grid(self, tid, kind=None):
        """Only actual worker-owned native queues enter deferred preparation."""
        capture = self.controller._owned_queue_capture()
        if self.controller.current_grid_owner(tid) is None:
            return False
        if capture is None:
            if self.controller.pending:
                return False
        elif any(job.get('version') != 2 or job.get('prepared') is not None for job in capture.owned.queue):
            return False
        job = self.controller.job(tid)
        if job and (job['grid'] or any(row['kind'] == 'bulk' and row['tid'] == tid for row in self.queue)):
            return bool(job['native_ready'] and (len(job['grid']) >= _BULK_GRID_ROWS
                or any(row['kind'] == 'bulk' and row['tid'] == tid for row in self.queue)))
        if job and kind == 'cue':
            return False
        track = self.window.lib.tracks_by_id.get(tid)
        parts = self.window.player_bar._analysis_parts
        epoch = parts.get('_prep_audio_epoch')
        return bool(track and not track.imported and track.source_analysis_path
            and type(parts.get('beats')) is FrozenList and len(parts['beats']) >= _BULK_GRID_ROWS
            and type(epoch) is tuple and len(epoch) == 5 and all(type(value) is int for value in epoch))

    def _bulk_full(self):
        # Both local save and native ACK rows carry a committed callback.
        return sum('committed' not in row for row in self.queue) >= _MAX_BULK_GESTURES

    def capacity_reason(self, tid, *, bulk):
        """Check durable and staged edits without counting ACKs as new input."""
        if bulk and self._bulk_full():
            return 'Wait for pending cue/grid edits to finish'
        sizes = {}
        for job in self.controller.pending:
            # Cue admission can validate just its selected job. Do not assume
            # unrelated headers are usable when accounting for capacity.
            if (not isinstance(job, dict) or not isinstance(job.get('track_id'), str)
                    or not isinstance(job.get('operations'), list) or job['track_id'] in sizes):
                return 'Invalid pending prep identity'
            sizes[job['track_id']] = len(job['operations'])
        for row in self.queue:
            kind = row['kind']
            if kind == 'admit':
                count = len(row['job']['operations']) - len(row['before'])
            elif kind == 'bulk' or (kind == 'fast' and 'committed' not in row):
                count = 1
            else:
                continue
            track = row['tid']
            sizes[track] = sizes.get(track, 0) + count
        if (tid not in sizes and len(sizes) >= 256) or sizes.get(tid, 0) >= 2048:
            return 'Wait for pending cue/grid edits to finish'
        return ''

    def admit_preparation(self, track, kind, operation, value=0, **cue):
        """Capture scalar intent now; prepare complete long-grid results later."""
        if self._bulk_full() or self._bulk_owner.stopping:
            self.window._flash_status('Wait for pending cue/grid edits to finish', 10)
            return False
        gesture = PrepGesture(str(uuid4()), kind, operation, value,
                              cue.get('page', ''), cue.get('slot', 0), cue.get('position'))
        repository = self.window._state_repository
        job = self.controller.job(track.track_id)
        owner = self.controller.current_grid_owner(track.track_id)
        seed = None
        if job is None or not job['grid'] and kind == 'grid':
            parts = self.window.player_bar._analysis_parts
            seed = self._native_seeds.get(track.track_id)
            if seed is None:
                seed = NativePrepSeed(job['id'] if job else str(uuid4()), owner, parts['_prep_audio_epoch'],
                    prep_duration(self.window.player_bar), parts['beats'],
                    freeze_private_json(edits.cues(track.source_cues)))
                self._native_seeds[track.track_id] = seed
            elif (not self.controller._source_job_current(seed.owner)
                    or seed.epoch != parts['_prep_audio_epoch']):
                self.window._flash_status('The original pending grid belongs to different audio or source', 10)
                return False
        row = dict(kind='bulk', tid=track.track_id, gesture=gesture, job_id=job['id'] if job else seed.job_id,
            binding=_binding(self.window, track.track_id), repository=repository,
            epoch=(repository.generation, repository.area.generation), phase='captured',
            cue_only=kind == 'cue', owner=owner,
            admission_capture=self.controller._owned_queue_capture(), seed=seed)
        if kind == 'grid' and operation == 'double':
            # Deferred predecessors may change the first row before this
            # gesture is prepared. This is feedback only; source admission
            # still checks the actual manual-BPM profile and fresh authority.
            row['manual_bpm_reason'] = self.window.grid_controller.manual_bpm_capability_reason(track.track_id)
        if row['owner'] is None:
            self.window._flash_status('Load this track before preparing its long grid', 10)
            return False
        if kind == 'cue':
            before = self.cues(track.track_id)
            if before is None:
                before = job['cues'] if job else seed.cues
            try:
                row['cue_values'] = edits.cue_edit(before, gesture.page, gesture.slot,
                                                   gesture.operation, gesture.position)
            except ValueError as error:
                self.window._flash_status(str(error), 10)
                return False
        self.queue.append(row)
        if kind == 'cue':
            self.overlays[track.track_id] = row
            self.controller.publish_cues(track.track_id)
        self.controller._status('Preparing cue/grid edit…')
        self.schedule()
        return True

    def _bulk_failed(self, row, error):
        self._release_preparation_turn(row)
        self.failed.append((row, error))
        self._retire(row)
        for dependent in tuple(self.queue):
            if dependent['kind'] == 'bulk' and dependent['job_id'] == row['job_id']:
                self.queue.remove(dependent)
                self._fail_dependent(dependent, error)
        self.controller.errors[row['tid']] = str(error)
        self.controller._status('Prep edits need attention: ' + str(error))
        self.window._flash_status('Cue/grid intention could not be confirmed: ' + str(error), 15)

    def _release_preparation_turn(self, row):
        token = row.pop('preparation_token', None)
        tags = self.controller.tags
        if token is not None and getattr(tags, '_state_commit_token', None) is token:
            self.window._state_publication = False
            tags.release_state_commit(token)

    def _pump_bulk(self, row):
        w = self.window
        controller = self.controller
        repository = row['repository']
        if row['phase'] == 'captured':
            capture = controller._owned_queue_capture()
            current = controller.job(row['tid'])
            bootstrap = (current is None and row.get('seed') is not None
                         or current is not None and not current['grid'])
            same_capture = ((capture is None and row['admission_capture'] is None and not controller.pending)
                or capture is not None and grid_admission.capture_current(row['admission_capture'])
                and capture.owned is row['admission_capture'].owned
                and capture.revision == row['admission_capture'].revision)
            if (not self._bound(row) or not same_capture
                    or current is not None and current['id'] != row['job_id'] or not bootstrap and
                    (current is None or current['id'] != row['job_id'] or current['prepared'] is not None)):
                self._bulk_failed(row, StateChangedError('Long-grid intention lost its original source or queue owner'))
                return
            row['capture'] = capture
            row['bootstrap'] = bootstrap
            row['queue_present'] = edits.KEY in w.settings
            row['preparation_queue'] = w.settings.get(edits.KEY)
            gesture = row['gesture']
            token = object()
            if not controller.tags.reserve_state_commit(token):
                self.timer.start(25)
                return
            self.grid_collections.activity()
            row['preparation_token'] = token
            w._state_publication = True
            issued_selection = controller.prepared_grid_selection(row['tid']) if not bootstrap else None
            if (issued_selection is not None and
                    (issued_selection.capture.owned is not capture.owned
                     or not grid_admission.selection_owners_current(issued_selection, row['owner']))):
                issued_selection = None

            tempo_root = getattr(self.controller.tags, 'data_root', None)

            def prepare():
                if capture is not None and not grid_admission.capture_current(capture):
                    raise StateChangedError('Long-grid queue changed before preparation')
                # Only the selected job feeds this preview. Canonical
                # composition still proves the full queue before publication.
                if current is None:
                    job = _native_seed_job(row['seed'], gesture.kind)
                else:
                    current['grid'].frozen_snapshot()
                    job = current.frozen_snapshot()
                if gesture.kind == 'grid' and not job['grid']:
                    if row['seed'] is None:
                        raise StateChangedError('First grid edit lost its captured immutable timeline')
                    job = {**job, 'grid': row['seed'].grid}
                if job['id'] != row['job_id']:
                    raise StateChangedError('Long-grid preparation found a different pending job')
                original = row.get('base_job')
                if original is not None and original != job:
                    raise StateChangedError('Long-grid retry retained its original predecessor')
                # Grid transforms read the input and produce fresh rows.
                # Detach the mutable operation history, keeping the immutable
                # timeline intact until the transform replaces it.
                copied = grid_admission._plain({key: value for key, value in job.items()
                                                if key != 'grid'})
                copied['grid'] = job['grid'] if gesture.kind == 'grid' else []
                operation, value = gesture.operation, gesture.value
                if gesture.kind == 'grid':
                    from soundbox.grid_tempo_intents import resume_tempo
                    copied = resume_tempo(tempo_root, copied)
                after = edits.operation(copied, gesture.kind,
                    operation, value, page=gesture.page,
                    slot=gesture.slot, position=gesture.position)
                if gesture.kind == 'cue':
                    after['grid'] = job['grid']
                if after == job or gesture.kind == 'grid' and after == copied:
                    # No commit follows, so this is the only queue-wide proof.
                    base_queue = (capture.owned.queue.frozen_snapshot() if capture is not None
                                  else freeze_private_json([]))
                    path = ('settings', edits.KEY)
                    repository.verify_selected_values({path: base_queue} if row['queue_present'] else {},
                        missing=() if row['queue_present'] else (path,))
                    return job, None, None
                if (operation == 'double' and after['operations'][-1]['operation'] == 'bpm'
                        and row.get('manual_bpm_reason')):
                    raise ValueError(row['manual_bpm_reason'])
                after['operations'][-1]['id'] = gesture.operation_id
                frozen = dict.__new__(FrozenDict)
                dict.update(frozen, freeze_private_json({key: value for key, value in after.items()
                    if key != 'grid'}))
                grid = prepare_edited_grid(after['grid']) if gesture.kind == 'grid' else job['grid']
                dict.__setitem__(frozen, 'grid', grid)
                selection = issued_selection
                if not bootstrap:
                    if selection is None:
                        selection = grid_admission.capture_selection(capture, row['owner'])
                    elif not grid_admission.selection_owners_current(selection, row['owner']):
                        raise StateChangedError('Long-grid preparation lost its exact issued selection')
                if bootstrap:
                    request = None
                elif gesture.kind == 'grid':
                    # A resolved BPM fallback consumes the last remainder just
                    # like direct entry. With earlier bits still pending, keep
                    # Double so canonical composition can pop only one level.
                    resolved = after['operations'][-1]
                    if (resolved['operation'] == 'bpm' and not after.get('tempo_bits')
                            and not resolved.get('inverse')):
                        operation, value = 'bpm', resolved['value']
                    request = grid_admission.GridRequest(selection, gesture.operation_id,
                        value, selection.predecessor_ids, operation=operation)
                else:
                    request = grid_admission.CueRequest(selection, gesture.operation_id,
                        gesture.page, gesture.slot, gesture.operation, gesture.position,
                        selection.predecessor_ids, selection.frozen_job['cues'], frozen['cues'])
                if capture is not None and not grid_admission.capture_current(capture):
                    raise StateChangedError('Long-grid queue changed during preparation')
                return job, frozen, request

            from .workers import OneShotTask
            worker = OneShotTask(prepare)
            self.active = True

            def prepared(task):
                result = task.result
                if isinstance(result, Exception):
                    self._bulk_failed(row, result)
                    return
                if (not self._bound(row) or w.settings.get(edits.KEY) is not row['preparation_queue']
                        or capture is not None and not grid_admission.capture_current(capture)
                        or capture is None and controller.pending):
                    self._bulk_failed(row, StateChangedError('Long-grid preparation belongs to an older source or Restore'))
                    return
                original, after, request = result
                row['base_job'] = original
                if after is None:
                    if self.overlays.get(row['tid']) is row:
                        self.overlays.pop(row['tid'], None)
                    self.gesture_prepared.emit(gesture.operation_id, original)
                    self.gesture_durable.emit(gesture.operation_id)
                    self._release_preparation_turn(row)
                    self._retire(row)
                    return
                row['job'] = after
                row['request'] = request
                row['phase'] = 'prepared'
                if gesture.kind == 'grid':
                    row['grid_values'] = after['grid']
                elif self.overlays.get(row['tid']) is None:
                    self.overlays[row['tid']] = row
                self.staged[row['tid']] = after
                self.active = False
                # One complete pending preview publishes before canonical
                # admission. Browsing elsewhere never retargets its track.
                controller.refresh(row['tid'], cue_only=gesture.kind == 'cue')
                self.gesture_prepared.emit(gesture.operation_id, after)
                # Preserve the same canonical proof through preparation and
                # durable admission. Releasing this lease for one event turn
                # would let an unrelated ACK invalidate the issued witness.
                self._pump_bulk(row)

            self._bulk_owner.start(worker, prepared)
            return
        capture = row['capture']
        previous = w.settings.get(edits.KEY)

        def current():
            return (self._bound(row) and w.settings.get(edits.KEY) is previous
                    and (grid_admission.capture_current(capture) if capture is not None else not controller.pending))

        def committed(ack=None):
            if self.overlays.get(row['tid']) is row:
                self.overlays.pop(row['tid'], None)
            if ack is None:
                try:
                    self._publish_bootstrap_capture(row)
                except Exception as error:
                    from .state_commit import StatePublicationChangedError
                    attention = StatePublicationChangedError('First prep intention was saved; presentation needs reconciliation')
                    attention.__cause__ = error
                    self._bulk_failed(row, attention)
                    return
            self._retire(row)
            if ack is not None:
                self._advance_issued_requests(ack)
                controller._publish_grid_ack(ack)
            # The already complete pending grid remains current; durability
            # changes ownership without rebuilding all its presentation rows.
            controller.refresh(row['tid'], cue_only=True)
            self.gesture_durable.emit(row['gesture'].operation_id)

        self.active = True
        token = row.get('preparation_token')
        try:
            if token is not None:
                from .state_commit import StateCommitter
                if w._state_committer is None:
                    w._state_committer = StateCommitter(w)
                w._state_committer.adopt_prepared_turn(token)
                row.pop('preparation_token', None)
            if row['request'] is None:
                path = ('settings', edits.KEY)

                def bootstrap_patch():
                    seed = row['seed']
                    if seed is not None and tuple(analysis.identity(Path(seed.owner.path).stat())) != seed.epoch:
                        raise StateChangedError('Audio changed before the first prep intention was saved')
                    baseline = (capture.owned.queue.frozen_snapshot() if capture is not None
                                else freeze_private_json([]))
                    proof = repository.verify_selected_values({path: baseline} if row['queue_present'] else {},
                        missing=() if row['queue_present'] else (path,))
                    existing = next((job for job in baseline if job['track_id'] == row['tid']), None)
                    if existing is not None and existing['id'] != row['job_id']:
                        raise StateChangedError('First prep intention found a different current job')
                    queue = ([row['job'] if job['track_id'] == row['tid'] else job for job in baseline]
                             if existing is not None else [*baseline, row['job']])
                    edits.validate(queue)
                    return repository.prepare_patch({path: queue}, base=proof)

                accepted = w._state_committer._submit({path: []}, (), committed,
                    lambda error: self._bulk_failed(row, error), current=current, prepare=bootstrap_patch)
            else:
                accepted = w._commit_prep_grid(row['request'], committed,
                    lambda error: self._bulk_failed(row, error), current=current)
        except Exception as error:
            self._bulk_failed(row, error)
            return
        finally:
            committer = getattr(w, '_state_committer', None)
            if token is not None and committer is not None and committer._save_token is token:
                committer._release_save_token()
        if not accepted:
            self.active = False
            self.timer.start(25)

    def _publish_bootstrap_capture(self, row):
        """Adopt only the exact first-job edge just acknowledged by our writer."""
        capture = self.controller._owned_queue_capture()
        saved = self.controller.job(row['tid'])
        if (capture is None or saved is None or saved['id'] != row['job_id']
                or not saved['operations'] or saved['operations'][-1]['id'] != row['gesture'].operation_id):
            raise StateChangedError('First prep publication lost its exact operation')
        previous = row['admission_capture']
        renew = []
        for pending in self.queue:
            if pending is row or pending['kind'] != 'bulk':
                continue
            original = pending['admission_capture']
            matches = (original is previous if original is None or previous is None else
                       original.owned is previous.owned and original.revision == previous.revision)
            if not matches or pending['owner'].source_session is not row['owner'].source_session:
                raise StateChangedError('Pending first prep gesture has an unknown intervening owner')
            renew.append(pending)
        for pending in renew:
            pending['admission_capture'] = capture
        self._native_seeds.pop(row['tid'], None)

    def admit_grid(self, selection, operation_id, operation, value):
        tid = selection.owner.track_id
        lineage = self._request_lineage(selection)
        base = self._selection_base(selection, lineage)
        view = self.grid(tid)
        before = view[0] if view is not None else base['grid']
        prior = next((row['grid_history'] for row in reversed(self.queue)
                      if row['tid'] == tid and 'grid_history' in row), base)
        action, target, pickups, history, inverse = edits.plan_grid_step(before, operation, value, prior)
        if action == 'bpm' and operation == 'double':
            reason = self.window.grid_controller.manual_bpm_capability_reason(tid)
            if reason:
                raise ValueError(reason)
        after = edits.grid_edit(before, action, target, selection.frozen_job['duration'],
                                native=True, pickups=pickups, inverse=inverse)
        if after == before:
            # An explicit Set on the existing downbeat retries only this
            # prepared head, without adding a duplicate operation.
            if not self.pending and edits.retryable_grid_endpoint(base):
                return self.controller._retry_targets({tid})
            return True
        prefix = self.logical_prefix(selection)
        if len(prefix) >= 2048:
            raise ValueError('Too many pending grid operations')
        if (operation == 'shift' and grid_admission.shift_gate(selection, value, self.pending_shifts(tid)) == 'shift'
                and all(type(row.get('request')) is not grid_admission.GridRequest
                        for row in self.queue if row['tid'] == tid)):
            request = grid_admission.ShiftRequest(selection, operation_id, value, prefix,
                lineage=lineage)
        else:
            request = grid_admission.GridRequest(selection, operation_id, value, prefix,
                lineage=lineage, operation=operation)
        row = self._fast_row(request)
        row['grid_values'] = after
        row['grid_history'] = history
        self.queue.append(row)
        self.controller.refresh(tid)
        self.schedule()
        return True

    def admit_shift(self, selection, operation_id, value):
        return self.admit_grid(selection, operation_id, 'shift', value)

    def admit_overlap_cue(self, tid, operation_id, page, slot, operation, position):
        selection = self.controller.prepared_grid_selection(tid) or self.pending_selection(tid)
        if selection is None:
            self.window._flash_status('Confirming the original grid intention; cue position retained on retry', 10)
            return False
        try:
            lineage = self._request_lineage(selection)
            base = self._selection_base(selection, lineage)
            before = self.cues(tid)
            if before is None:
                before = edits.cues(base['cues'])
            after = edits.cue_edit(before, page, slot, operation, position)
            if after == before:
                return True
            if operation == 'add' and (position is None or position > edits.cue_end_ms(selection.frozen_job['duration'])):
                raise ValueError('Cue is outside the loaded audio')
            request = grid_admission.CueRequest(selection, operation_id, page, slot, operation, position,
                self.logical_prefix(selection), grid_admission._frozen(before), grid_admission._frozen(after),
                lineage=lineage)
        except ValueError as error:
            self.window._flash_status(str(error), 10)
            return False
        row = self._fast_row(request)
        row['cue_values'] = after
        self.queue.append(row)
        self.overlays[tid] = row
        self.controller.publish_cues(tid)
        self.schedule()
        return True

    def save_native(self, request, committed, failed, *, native_acks=()):
        row = self._fast_row(request)
        row.update(committed=committed, failed=failed, native_acks=native_acks)
        # A joined native result must become durable before later gestures.
        # Never displace an already active row from the queue's head.
        if self.active:
            self.queue.insert(1, row)
        else:
            self.queue.appendleft(row)
        self.pump()

    @staticmethod
    def _native_failure(row, error):
        if (type(row.get('request')) is grid_admission.SourceAckRequest
                and not row.get('native_notified', False)):
            row['native_notified'] = True
            row['failed'](error)

    def _advance_unchanged_bulk(self, committed_tid, previous):
        """Carry untouched tracks across our own ordinary edit publication."""
        from soundbox.state_repository import _same_json

        if not grid_admission.capture_current(previous):
            return
        current = self.controller._owned_queue_capture()
        if current is None or current.owned.repository is not previous.owned.repository:
            return
        before = {job['id']: job for job in previous.owned.queue}
        after = {job['id']: job for job in current.owned.queue}
        unchanged = set()
        for pending in self.queue:
            if pending['kind'] != 'bulk' or pending['tid'] == committed_tid:
                continue
            if pending['phase'] != 'captured' or not self._bound(pending):
                continue
            if not grid_admission._same_capture(pending['admission_capture'], previous):
                continue
            identity = pending['job_id']
            if identity not in unchanged:
                job = before.get(identity)
                if job is None or job['track_id'] != pending['tid']:
                    continue
                # The worker reuses unchanged grid and cue owners. Check the
                # entire job, including its ordered operation history.
                if not _same_json(job, after.get(identity)):
                    continue
                unchanged.add(identity)
            pending['admission_capture'] = current

    def _advance_issued_requests(self, ack):
        """Advance captured work only through this exact durable queue edge."""
        def advance(row):
            if row['kind'] == 'fast':
                row['request'] = grid_admission.rebase_request(row['request'], ack)
            elif row['kind'] == 'bulk':
                capture = row['admission_capture']
                if (capture is None or capture.owned is not ack.previous.owned
                        or capture.revision != ack.previous.revision):
                    raise StateChangedError('Long-grid input has an unknown intervening queue owner')
                request = row.get('request')
                renewed = grid_admission.rebase_request(request, ack) if request is not None else None
                row['admission_capture'] = ack.current
                if renewed is not None:
                    row['request'] = renewed
                    row['capture'] = renewed.capture

        for pending in tuple(self.queue):
            if pending['kind'] not in ('fast', 'bulk'):
                continue
            try:
                advance(pending)
            except StateChangedError as error:
                self.queue.remove(pending)
                self.failed.append((pending, error))
                self.controller.errors[pending['tid']] = str(error)
                self._native_failure(pending, error)
        retained = []
        for pending, error in self.failed:
            if (pending['kind'] in ('fast', 'bulk') and not isinstance(error, StateChangedError)
                    and not getattr(error, 'durable', False)):
                try:
                    advance(pending)
                except StateChangedError as changed:
                    changed.__cause__ = error
                    error = changed
            retained.append((pending, error))
        self.failed = retained

    def _pump_fast(self, row):
        controller = self.controller
        w = self.window
        previous = w.settings.get(edits.KEY)
        request = row['request']

        def current():
            capture = controller._owned_queue_capture()
            return (self._bound(row) and w.settings.get(edits.KEY) is previous
                and capture is not None and capture.owned is request.capture.owned
                and capture.revision == request.capture.revision)

        def failed(error):
            self.failed.append((row, error))
            self._retire(row)
            owner = request.job_owner
            for dependent in tuple(self.queue):
                if dependent['kind'] == 'fast' and dependent['request'].job_owner.job_id == owner.job_id:
                    self.queue.remove(dependent)
                    self._fail_dependent(dependent, error)
                    self._native_failure(dependent, error)
            if type(request) is grid_admission.SourceAckRequest:
                self._native_failure(row, error)
            else:
                controller.errors[row['tid']] = str(error)
                w._flash_status('Prep intention could not be confirmed: ' + str(error), 15)
                controller.publish_cues(row['tid'])

        def committed(ack):
            if self.overlays.get(row['tid']) is row:
                self.overlays.pop(row['tid'], None)
            self._retire(row)
            self._advance_issued_requests(ack)
            controller._publish_grid_ack(ack)
            if type(request) is grid_admission.SourceAckRequest:
                row['native_notified'] = True
                row['committed'](ack)
            else:
                controller.refresh(row['tid'], cue_only=type(request) is grid_admission.CueRequest)

        self.active = True
        try:
            native = {'native_acks': row['native_acks']} if row.get('native_acks') else {}
            accepted = w._commit_prep_grid(request, committed, failed, current=current, **native)
        except Exception as error:
            failed(error)
            return
        if not accepted:
            self.active = False
            self.timer.start(25)

    def admit(self, track, before, after, *, cue_only):
        repository=self.window._state_repository
        row=dict(kind='admit',tid=track.track_id,binding=_binding(self.window,track.track_id),
            repository=repository,epoch=(repository.generation,repository.area.generation),
            before=tuple(op['id'] for op in before['operations']) if before else (),
            job=after,cue_only=cue_only,grid_steps=0 if cue_only else 1,
            cue_steps=1 if cue_only or any(op['kind']=='cue' for op in after['operations']) else 0)
        tail=self.queue[-1] if self.queue else None
        if (tail and tail['kind']=='admit' and tail['tid']==track.track_id
                and tail['job']['id']==after['id'] and tail['binding']==row['binding']
                and tail['epoch']==row['epoch'] and tail['repository'] is repository
                and not (self.active and self.queue[0] is tail)):
            tail['job']=after
            tail['cue_only']=tail['cue_only'] and cue_only
            tail['grid_steps']+=row['grid_steps']
            tail['cue_steps']+=row['cue_steps']
            row=tail
        else:self.queue.append(row)
        if cue_only:self.overlays[track.track_id]=row
        self.staged[track.track_id]=after
        if cue_only:
            self.controller.publish_cues(track.track_id)
        else:
            self.controller.refresh(track.track_id)
        self.schedule();return True

    def acknowledge(self, job_id, operation_id):
        if any(row['kind']=='admit' and row['job']['id']==job_id for row in self.queue):
            self.retired.setdefault(job_id,set()).add(operation_id)

    def save(self, tid, queue, committed, failed, *, native_acks=()):
        """An older in-flight source result precedes newer queued gestures."""
        if self.active:
            failed(ValueError('A prep save is already being confirmed'));return
        repository=self.window._state_repository
        self.queue.appendleft(dict(kind='save',tid=tid,binding=_binding(self.window,tid),
            repository=repository,epoch=(repository.generation,repository.area.generation),
            value=queue,committed=committed,failed=failed,native_acks=native_acks))
        self.pump()

    def schedule(self):
        if self.queue and not self.active:self.timer.start(0)

    def _current(self, row, previous):
        w=self.window
        return (self._bound(row)
            and w.settings.get(edits.KEY) is previous)

    def _compose(self, row):
        controller=self.controller;tid=row['tid'];after=row['job']
        current=controller.job(tid)
        if current and current['id']!=after['id']:
            raise ValueError('Prep intentions changed before this gesture could be saved')
        if current and not controller._job_matches(
                current,self.window.lib,self.window.lib.tracks_by_id.get(tid)):
            raise ValueError('Prep intentions belong to a different source; intentions preserved')
        retired=self.retired.get(after['id'],set())
        expected=tuple(value for value in row['before'] if value not in retired)
        actual=tuple(op['id'] for op in current['operations']) if current else ()
        if actual!=expected:
            raise ValueError('Prep intention order changed before this gesture could be saved')
        added=after['operations'][len(row['before']):]
        merged={**after,'operations':[*((current or {}).get('operations',())),*added],
                'prepared':current['prepared'] if current else None,
                'error':current['error'] if current else after['error']}
        if (edits.retryable_grid_endpoint(current)
                and current['prepared'] == after['prepared'] and not after['error']):
            merged['error'] = ''
        if current:
            # A detector/identity proof may bind this same job while a newer
            # gesture waits for admission. That proof owns the audio metadata;
            # the queued gesture owns only its component and operation suffix.
            merged.update(sha256=current['sha256'],epoch=current['epoch'],
                          version=current['version'],native_ready=current['native_ready'])
            if 'identity_pending' in current:merged['identity_pending']=current['identity_pending']
            else:merged.pop('identity_pending',None)
        edits.validate([{**merged,'grid':[]}]) if row['cue_only'] else edits.validate([merged])
        queue=([merged if job['track_id']==tid else job for job in controller.pending]
               if current else [*controller.pending,merged])
        edits.validate([{**job,'grid':[]} for job in queue])
        return queue

    @property
    def blocked_on_failed_capture(self):
        """A full replacement cannot retire an unresolved issued queue owner."""
        return bool(self.queue and self.queue[0]['kind'] != 'fast'
                    and any(row['kind'] == 'fast' for row, _error in self.failed))

    def _fail_dependent(self, row, error):
        # A durable predecessor does not make an unsubmitted suffix durable.
        if getattr(error, 'durable', False):
            error = StateChangedError('Earlier prep edit was saved but needs reconciliation')
        self.failed.append((row, error))

    def unsaved_for_quit(self):
        """Source ACKs have a durable predecessor. New gestures may have none."""
        return self.blocked_on_failed_capture or any(
            not getattr(error, 'durable', False)
            and not isinstance(row.get('request'), grid_admission.SourceAckRequest)
            for row, error in self.failed)

    def can_retry_quit(self):
        if (not self.failed or self.active or self._bulk_owner.pending or self.controller.busy
                or self.controller.needs_reconciliation()):
            return False
        for row, error in self.failed:
            if (type(error) not in (OSError, PermissionError)
                    or getattr(error, 'durable', False) or error.__cause__ or error.__context__
                    or error.errno not in (errno.ENOSPC, errno.EDQUOT, errno.EACCES, errno.EROFS)
                    or isinstance(row.get('request'), grid_admission.SourceAckRequest)
                    or not self._bound(row)):
                return False
        return all(self._bound(row) for row in self.queue)

    def retry(self):
        if self.active or not self.failed or self.pending and not self.blocked_on_failed_capture:
            return False
        retry=[];retained=[]
        for row,error in self.failed:
            if isinstance(error,StateChangedError) or getattr(error,'durable',False):retained.append((row,error))
            else:retry.append(row)
        self.failed=retained
        # Issued commands retain the exact observed queue. Publish their known
        # edges before a full replacement can change that queue's ownership.
        # Full admissions then merge against those acknowledged predecessors.
        retry.sort(key=lambda row: row['kind'] != 'fast')
        for row in reversed(retry):
            row.pop('native_notified', None)
            self.queue.appendleft(row)
            if row['kind'] == 'admit':self.staged[row['tid']]=row['job']
            self.controller.errors.pop(row['tid'],None)
        if retry:self.schedule()
        return bool(retry)

    def discard_for_quit(self):
        """Abandon only idle RAM work; canonical intentions/journals stay put."""
        if (not self.controller.quit_requested or self.controller.busy
                or self.active or self._bulk_owner.pending):
            return False
        self.timer.stop()
        self.queue.clear()
        self.failed.clear()
        self.staged.clear()
        self.retired.clear()
        self.overlays.clear()
        self._native_seeds.clear()
        return True

    def _retire(self, row):
        if self.queue and self.queue[0] is row:self.queue.popleft()
        self.staged={entry['tid']:entry['job'] for entry in self.queue
                     if entry['kind'] in ('admit', 'bulk') and entry.get('job') is not None}
        live={entry['job']['id'] for entry in self.queue if entry['kind']=='admit'}
        live.update(entry['job']['id'] for entry,_error in self.failed if entry['kind'] == 'admit')
        self.retired={key:value for key,value in self.retired.items() if key in live}
        seeded = {entry['job_id'] for entry in self.queue if entry['kind'] == 'bulk'}
        seeded.update(entry['job_id'] for entry, _error in self.failed if entry['kind'] == 'bulk')
        self._native_seeds = {identity: seed for identity, seed in self._native_seeds.items()
                              if seed.job_id in seeded}
        self.active=False
        self.schedule();self.controller.schedule()

    def pump(self):
        if self.active or not self.queue or self.blocked_on_failed_capture:return
        row=self.queue[0];controller=self.controller;w=self.window
        if (controller.tags.busy or controller.tags.checking
                or controller.tags.state_commit_owned or getattr(w,'_state_publication',False)):
            self.timer.start(25);return
        if row['kind'] == 'fast':
            self._pump_fast(row)
            return
        if row['kind'] == 'bulk':
            self._pump_bulk(row)
            return
        previous=w.settings.get(edits.KEY)
        def failed(error):
            if row['kind']=='admit':self.failed.append((row,error))
            self._retire(row)
            if row['kind']=='save':row['failed'](error)
            else:
                # Keep exact captured operations for an explicit retry; a
                # durable-but-stale publication must never be blindly replayed.
                controller.errors[row['tid']]=str(error)
                dependents=[entry for entry in self.queue if entry['kind']=='admit'
                            and entry['job']['id']==row['job']['id']]
                for entry in dependents:
                    self.queue.remove(entry)
                    self._fail_dependent(entry, error)
                self.staged={entry['tid']:entry['job'] for entry in self.queue if entry['kind']=='admit'}
                controller._status('Prep edits need attention: '+str(error))
                w._flash_status('Cue/grid intention could not be confirmed: '+str(error),15)
                controller.publish_cues(row['tid'])
        try:
            if not self._current(row,previous):
                raise ValueError('Prep intentions belong to the original library; reload it before retrying')
            queue=self._compose(row) if row['kind']=='admit' else row['value']
            replacements={('settings',edits.KEY):queue}
            record=None
            selected=next((job for job in queue if job['track_id']==row['tid']),None)
            if row['kind']=='admit' and not selected['native_ready']:
                track=w.lib.tracks_by_id[row['tid']]
                record=w._analysis_result(track)
                if record:
                    if row['job']['sha256'] and record['sha256']!=row['job']['sha256']:
                        raise ValueError('Prep edits belong to different audio bytes')
                    path=('settings','analysis_results',analysis.result_key(track.path))
                    grid_ids=[operation['id'] for operation in selected['operations'] if operation['kind']=='grid']
                    if not row['cue_only'] and grid_ids:
                        prior=record.get('grid_draft') or {}
                        steps=row['grid_steps']
                        draft=dict(origin='manual',base_sha256=record['sha256'],
                            revision=prior.get('revision',0)+steps,beats=selected['grid'],
                            bpm=selected['grid'][0][2])
                        edits.update_history(draft, selected)
                        local_grid.validate_draft({**record,'grid_draft':draft})
                        replacements[(*path,'grid_draft')]=draft
                        replacements[(*path,'prep_grid_ids')]=grid_ids
                    if any(operation['kind']=='cue' for operation in selected['operations']):
                        prior=record.get('cue_draft') or {}
                        draft=dict(origin='manual',base_sha256=record['sha256'],
                            revision=prior.get('revision',0)+row['cue_steps'],cues=edits.cues(selected['cues']))
                        local_cues.validate({**record,'cue_draft':draft})
                        replacements[(*path,'cue_draft')]=draft
        except (ValueError,OSError) as exc:
            failed(exc);return
        prior_capture = controller._owned_queue_capture() if row['kind'] == 'admit' else None

        def committed():
            if prior_capture is not None and len(self.queue) > 1:
                self._advance_unchanged_bulk(row['tid'], prior_capture)
            if row['kind']=='admit' and self.overlays.get(row['tid']) is row:
                self.overlays.pop(row['tid'],None)
            self._retire(row)
            if row['kind']=='save':row['committed']()
            else:controller.refresh(row['tid'],cue_only=row['cue_only'])
        self.active=True
        native = {'native_acks': row['native_acks']} if row.get('native_acks') else {}
        accepted=w._commit_tag_state(replacements,(),committed,failed,**native,
            current=lambda:self._current(row,previous) and (record is None or
                w._analysis_result(w.lib.tracks_by_id[row['tid']]) is record))
        if not accepted:
            self.active=False;self.timer.start(25)

    def drain(self):
        """Flush already accepted intentions before source admission shuts down."""
        if not self.pending:return True
        if self.blocked_on_failed_capture:return False
        loop=QEventLoop();timer=QTimer();timer.setInterval(10)
        timer.timeout.connect(lambda:loop.quit() if not self.pending or self.blocked_on_failed_capture else self.schedule())
        timer.start();self.schedule()
        loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents);timer.stop()
        return not self.pending

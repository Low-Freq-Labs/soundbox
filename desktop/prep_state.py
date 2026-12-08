"""Ordered native prep intentions and acknowledgements on the shared state worker."""
from collections import deque

from PySide6.QtCore import QObject, QEventLoop, QTimer

from soundbox import analysis, local_grid, local_cues, prep_edits as edits
from soundbox import prep_grid_admission as grid_admission
from soundbox.state_io import StateChangedError


def _binding(window, tid):
    lib=window.lib
    track=lib.tracks_by_id.get(tid) if lib else None
    return ((str(lib.source),lib.source_library_id,lib.source_kind,
             track.native_id,track.source_uuid,str(track.path),str(track.native_path)) if track else None)


class PrepStateLane(QObject):
    """Immediate track-bound cue overlays, then ordered durable intentions."""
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
        repository=row['repository']
        return (self.window._state_repository is repository
            and (repository.generation,repository.area.generation)==row['epoch']
            and row['binding']==_binding(self.window,row['tid']))

    def cues(self, tid):
        row=self.overlays.get(tid)
        if row and self._bound(row):
            values = row['cue_values'] if row['kind'] == 'fast' else row['job']['cues']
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
        return False

    def projected_job(self, tid):
        """Full-freeze fallback follows the exact pending command prefix.

        This is preparation for a later legacy/local admission, never a native
        success or a substitute for the worker's captured canonical proof.
        """
        rows = [row for row in self.queue if row['tid'] == tid]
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

    def admit_grid(self, selection, operation_id, operation, value):
        tid = selection.owner.track_id
        view = self.grid(tid)
        before = view[0] if view is not None else selection.rows
        after = edits.grid_edit(before, operation, value, selection.frozen_job['duration'], native=True)
        if after == before:
            return True
        prefix = self.logical_prefix(selection)
        if len(prefix) >= 2048:
            raise ValueError('Too many pending grid operations')
        if (operation == 'shift' and grid_admission.shift_gate(selection, value, self.pending_shifts(tid)) == 'shift'
                and all(type(row.get('request')) is not grid_admission.GridRequest
                        for row in self.queue if row['tid'] == tid)):
            request = grid_admission.ShiftRequest(selection, operation_id, value, prefix)
        else:
            request = grid_admission.GridRequest(selection, operation_id, value, prefix, operation=operation)
        row = self._fast_row(request)
        row['grid_values'] = after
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
        current = self.controller.job(tid)
        before = self.cues(tid)
        if before is None:
            before = edits.cues(current['cues'] if current else selection.frozen_job['cues'])
        try:
            after = edits.cue_edit(before, page, slot, operation, position)
            if after == before:
                return True
            if operation == 'add' and (position is None or position > selection.frozen_job['duration'] * 1000):
                raise ValueError('Cue is outside the loaded audio')
            request = grid_admission.CueRequest(selection, operation_id, page, slot, operation, position,
                self.logical_prefix(selection), grid_admission._frozen(before), grid_admission._frozen(after))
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

    def save_native(self, request, committed, failed):
        row = self._fast_row(request)
        row.update(committed=committed, failed=failed)
        # A joined native result must become durable before later gestures.
        # Never displace an already active row from the queue's head.
        if self.active:
            self.queue.insert(1, row)
        else:
            self.queue.appendleft(row)
        self.pump()

    @staticmethod
    def _native_failure(row, error):
        if (type(row['request']) is grid_admission.SourceAckRequest
                and not row.get('native_notified', False)):
            row['native_notified'] = True
            row['failed'](error)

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
                    self.failed.append((dependent, error))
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
            for pending in tuple(self.queue):
                if pending['kind'] != 'fast':
                    continue
                try:
                    pending['request'] = grid_admission.rebase_request(pending['request'], ack)
                except StateChangedError as error:
                    self.queue.remove(pending)
                    self.failed.append((pending, error))
                    controller.errors[pending['tid']] = str(error)
                    self._native_failure(pending, error)
            # A later unrelated success may advance custody of a still-retryable
            # precommit failure. Durable/unknown-state failures never rebase.
            retained = []
            for pending, error in self.failed:
                if (pending['kind'] == 'fast' and not isinstance(error, StateChangedError)
                        and not getattr(error, 'durable', False)):
                    try:
                        pending['request'] = grid_admission.rebase_request(pending['request'], ack)
                    except StateChangedError as changed:
                        changed.__cause__ = error
                        error = changed
                retained.append((pending, error))
            self.failed = retained
            controller._publish_grid_ack(ack)
            if type(request) is grid_admission.SourceAckRequest:
                row['native_notified'] = True
                row['committed'](ack)
            else:
                controller.refresh(row['tid'], cue_only=type(request) is grid_admission.CueRequest)

        self.active = True
        try:
            accepted = w._commit_prep_grid(request, committed, failed, current=current)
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

    def save(self, tid, queue, committed, failed):
        """An older in-flight source result precedes newer queued gestures."""
        if self.active:
            failed(ValueError('A prep save is already being confirmed'));return
        repository=self.window._state_repository
        self.queue.appendleft(dict(kind='save',tid=tid,binding=_binding(self.window,tid),
            repository=repository,epoch=(repository.generation,repository.area.generation),
            value=queue,committed=committed,failed=failed))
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

    def _retire(self, row):
        if self.queue and self.queue[0] is row:self.queue.popleft()
        self.staged={entry['tid']:entry['job'] for entry in self.queue if entry['kind']=='admit'}
        live={entry['job']['id'] for entry in self.queue if entry['kind']=='admit'}
        live.update(entry['job']['id'] for entry,_error in self.failed if entry['kind'] == 'admit')
        self.retired={key:value for key,value in self.retired.items() if key in live}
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
                    self.queue.remove(entry);self.failed.append((entry,error))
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
        def committed():
            if row['kind']=='admit' and self.overlays.get(row['tid']) is row:
                self.overlays.pop(row['tid'],None)
            self._retire(row)
            if row['kind']=='save':row['committed']()
            else:controller.refresh(row['tid'],cue_only=row['cue_only'])
        self.active=True
        accepted=w._commit_tag_state(replacements,(),committed,failed,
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

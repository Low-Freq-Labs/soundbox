"""Immediate, durable import prep with serialized native confirmation."""
from copy import deepcopy
from collections import OrderedDict
from dataclasses import asdict, replace
import json
import math
from pathlib import Path
import tempfile
import time
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer

from soundbox import analysis, local_grid, local_cues, prep_edits as edits, rekordbox_db, track_analysis
from soundbox.grid_tempo_intents import confirm_tempo, resume_tempo
from soundbox.native_paths import validate_track_path
from soundbox.rekordbox_cues import CueEdit
from soundbox.rekordbox_cue_store import PilotCueStore, load_cue_authority
from soundbox.rekordbox_grid_store import PilotGridStore
from soundbox.native_edit_ack import current_receipt, edit_acks
from soundbox.rekordbox_grid import GridEdit, InverseHalf, PickupShift, decode_grid_edit, read_grid
from soundbox.rekordbox_write import WriteProofError, assert_rekordbox_closed, _regular, _digest
from .prep_state import PrepStateLane, prep_duration
from .native_timing import phase
from .task_owner import TaskOwner
from soundbox import prep_grid_admission as grid_admission
from soundbox.grid_edit_intents import GridOwner
from soundbox.mutation_domain import ObservedList
from soundbox.state_io import StateChangedError
from soundbox.state_repository import VerificationChanged


def _preview_rows(rows):
    """Share only the frozen revision of an owned prep grid with playback."""
    return rows.frozen_snapshot() if type(rows) is ObservedList else rows


def _headline_bpm(track, fallback):
    try:value=float(track.bpm)
    except (TypeError,ValueError):return fallback
    return value if math.isfinite(value) and value>0 else fallback


class _ReadOnlySnapshot:
    """Expose only the selected save domain's fresh companion read."""
    def __init__(self, store, method):
        self.store=store;self.method=method

    def snapshot(self):return getattr(self.store,self.method)()


class PrepEditController(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window=window; self.tags=window.tag_controller
        self.busy=False; self.closing=False; self.errors={}
        self.quit_requested = False
        self._quit_retried = False
        self._quit_prompt = None
        self._quit_check = None
        self._quit_discard = ()
        self._native_owner_not_before=0.0
        self._cue_stores=OrderedDict()
        self.tags.prep_priority = not self._queue_valid() or any(
            job['prepared'] is not None for job in self.pending)
        self.timer=QTimer(self); self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.pump)
        self.tags.idle.connect(self.schedule)
        self.tags.changed.connect(self.schedule)
        self.state_lane=PrepStateLane(self)
        self._grid_selections = {}
        self._grid_capture_tasks = TaskOwner(self)
        self._grid_load_pin = None
        self._grid_capture_wanted = None
        self._source_attention = {}
        self._parked_endpoints = {}
        self._unapplied_preparations = {}
        self._grid_capture_tasks.drained.connect(self._start_grid_capture)

    def current_grid_owner(self, tid):
        """Observe scalar load/source owners, even inside our reserved state lane."""
        w = self.window
        lib = w.lib
        track = lib.tracks_by_id.get(tid) if lib else None
        pb = w.player_bar
        request = getattr(pb, '_load_request_token', None)
        if (track is None or lib.source_kind != 'rekordbox-db' or pb.current_track() != tid
                or str(track.path) != getattr(pb, '_src_path', None) or request is None):
            return None
        generation = getattr(pb, '_analysis_generation', 0)
        pin = self._grid_load_pin
        if pin is None or pin[0] is not request or pin[1] != generation:
            pin = (request, generation, object())
            self._grid_load_pin = pin
        source = getattr(w, '_prep_source_occurrence', None)
        if not callable(source):
            return None
        repository = w._state_repository
        try:
            return GridOwner(repository, repository.generation, repository.area.generation,
                str(lib.source), lib.source_kind, lib.source_library_id, source(), pin[2], tid,
                str(track.path), track.native_id, track.source_uuid, str(track.native_path))
        except ValueError:
            # Registration/playback may legitimately expose an intermediate
            # binding. Optional prep readiness never vetoes that accepted load.
            return None

    def _owned_queue_capture(self):
        w = self.window
        owned = getattr(w, '_prep_owned_queue', None)
        try:
            capture = grid_admission.capture_queue(owned)
        except (StateChangedError, AttributeError, TypeError):
            return None
        if w.settings.get(edits.KEY) is not capture.owned.queue:
            return None
        if getattr(w, '_state_repository', None) is not capture.owned.repository:
            return None
        return capture

    def prepare_grid_selection(self, tid, load_request):
        """Prepare one actual loaded job; only one worker and latest request live."""
        self._grid_selections.clear()
        if self.closing or self._grid_capture_tasks.stopping:
            return
        owner = self.current_grid_owner(tid)
        capture = self._owned_queue_capture()
        if owner is None or capture is None or self.window.player_bar._load_request_token is not load_request:
            self._grid_capture_wanted = None
            return
        self._grid_capture_wanted = (tid, capture, owner)
        self._start_grid_capture()

    def _start_grid_capture(self):
        if (self.closing or self._grid_capture_tasks.stopping or self._grid_capture_tasks.pending
                or self._grid_capture_wanted is None):
            return
        tid, capture, owner = self._grid_capture_wanted
        self._grid_capture_wanted = None
        from .workers import OneShotTask
        worker = OneShotTask(lambda: grid_admission.capture_selection(capture, owner))

        def completed(task):
            result = task.result
            if isinstance(result, Exception) or self.closing:
                return
            current = self.current_grid_owner(tid)
            if (self._owned_queue_capture() is not None
                    and grid_admission.selection_owners_current(result, current)):
                self._grid_selections.clear()
                self._grid_selections[tid] = result
        self._grid_capture_tasks.start(worker, completed)

    def prepared_grid_selection(self, tid):
        selection = self._grid_selections.get(tid)
        capture = self._owned_queue_capture()
        if (selection is None or capture is None or selection.capture.owned is not capture.owned
                or not grid_admission.selection_owners_current(selection, self.current_grid_owner(tid))):
            self._grid_selections.clear()
            return None
        return selection

    def _source_job_owner(self, job):
        w = self.window
        source = getattr(w, '_prep_source_occurrence', None)
        lib = w.lib
        if not callable(source) or lib is None or lib.source_kind != 'rekordbox-db':
            return None
        repository = w._state_repository
        track = lib.tracks_by_id.get(job['track_id'])
        if track is None:
            return None
        return grid_admission.PrepJobOwner(repository, repository.generation, repository.area.generation,
            str(lib.source), lib.source_kind, lib.source_library_id, source(), job['id'], job['track_id'],
            job['path'], job.get('native_id', track.native_id), job.get('source_uuid', track.source_uuid),
            job.get('native_path', str(track.native_path)))

    def _source_job_current(self, owner):
        w = self.window
        lib = w.lib
        repository = w._state_repository
        track = lib.tracks_by_id.get(owner.track_id) if lib else None
        source = getattr(w, '_prep_source_occurrence', None)
        return (track is not None
            and callable(source) and source() is owner.source_session
            and repository is owner.repository and repository.generation == owner.repository_generation
            and repository.area.generation == owner.area_generation
            and (str(lib.source), lib.source_kind, lib.source_library_id, str(track.path),
                 track.native_id, track.source_uuid, str(track.native_path))
            == (owner.source, owner.source_kind, owner.library_id, owner.path,
                owner.native_id, owner.track_uuid, owner.native_path))

    @staticmethod
    def _attention_key(owner):
        return (id(owner.repository), owner.repository_generation, owner.area_generation,
                owner.source, owner.library_id, owner.job_id)

    def _job_needs_source_attention(self, job):
        if not self._source_attention:
            return False
        w = self.window
        lib = w.lib
        if lib is None:
            return False
        repository = w._state_repository
        key = (id(repository), repository.generation, repository.area.generation,
               str(lib.source), lib.source_library_id, job['id'])
        return key in self._source_attention

    def _publish_grid_ack(self, ack):
        self._grid_selections.clear()
        selection = ack.selection
        if (selection is not None
                and grid_admission.selection_owners_current(selection, self.current_grid_owner(selection.owner.track_id))):
            self._grid_selections[selection.owner.track_id] = selection
        else:
            self._grid_selections.pop(ack.job_owner.track_id, None)
        tid = self.window.player_bar.current_track()
        if tid and self.prepared_grid_selection(tid) is None:
            request = getattr(self.window.player_bar, '_load_request_token', None)
            if request is not None:
                self.prepare_grid_selection(tid, request)

    @property
    def admission_pending(self):return self.state_lane.pending

    @property
    def admission_error(self):
        if not self.state_lane.failed:
            return ''
        error = self.state_lane.failed[0][1]
        return str(error).strip() or type(error).__name__

    def drain_admissions(self):
        return self.quit_discard_ready or self.state_lane.drain()

    def _quit_rows(self):
        w = self.window
        repository = w._state_repository
        return (repository, repository.generation, repository.area.generation,
                w.lib, w._prep_source_occurrence(), *self.state_lane.failed, *self.state_lane.queue)

    def _same_quit(self, rows):
        if not self.quit_requested or self.busy or self.state_lane.active or self.state_lane._bulk_owner.pending:
            return False
        current = self._quit_rows()
        return len(current) == len(rows) and all(a is b for a, b in zip(current, rows))

    @property
    def quit_discard_pending(self):
        return bool(self._quit_discard)

    @property
    def quit_discard_ready(self):
        return bool(self._quit_discard) and self._same_quit(self._quit_discard)

    def finish_quit(self):
        if self.quit_discard_ready:
            self.state_lane.discard_for_quit()
        self._quit_discard = ()

    def prepare_quit(self):
        """Park durable native work. Only the user can release unsaved gestures."""
        if self._quit_prompt is not None or self._quit_check is not None:
            return False
        self.quit_requested = True
        lane = self.state_lane
        if self.busy or lane.active or lane._bulk_owner.pending:
            return True
        if lane.queue and not lane.blocked_on_failed_capture:
            lane.schedule()
            return True
        if not lane.unsaved_for_quit() or self.quit_discard_ready:
            return True
        rows = self._quit_rows()
        retry = self.window._state_committer is not None and lane.can_retry_quit()
        if retry and not self._quit_retried:
            self._check_quit_retry(rows)
        else:
            self._ask_quit(rows, retry=retry)
        return False

    def _check_quit_retry(self, rows):
        """Prove the previous queue still owns disk before retrying its exact edits."""
        from soundbox.state_repository import read_state, _same_json
        w = self.window
        repository = w._state_repository
        lane = self.state_lane
        self._quit_retried = True
        self._quit_check = rows
        path = ('settings', edits.KEY)

        def current():
            return (self._quit_check is rows and self._same_quit(rows)
                    and repository is w._state_repository and lane.can_retry_quit())

        def capture():
            if edits.KEY not in w.settings:
                return {}, {}, (path,)
            expected = {path: deepcopy(w.settings[edits.KEY])}
            return expected, expected, ()

        def validate(expected):
            with repository.area.lock:
                area = repository.area
                if (repository.recovery is not None or not repository.writable
                        or repository.path.parent.resolve(strict=True) != area.root
                        or repository.path.name != 'library.json'):
                    raise StateChangedError('Library recovery or reload is required')
                for journal in (area.journal, area.retired):
                    try:
                        journal.lstat()
                    except FileNotFoundError:
                        continue
                    raise StateChangedError('A state transaction still needs recovery')
                manifest = area.path('library.json')
                try:
                    manifest.lstat()
                except FileNotFoundError:
                    # The checkpoint also fences the original manifest identity.
                    settings = {}
                else:
                    settings = read_state(manifest).get('settings', {})
                if ((edits.KEY in settings) != (path in expected)
                        or not _same_json(settings.get(edits.KEY), expected.get(path))):
                    raise StateChangedError('Saved prep queue changed')

        def finished(verified):
            if self._quit_check is not rows:
                return
            allowed = verified and current()
            self._quit_check = None
            if not self._same_quit(rows):
                self.cancel_quit()
            elif allowed and lane.retry():
                w.close()
            else:
                self._ask_quit(rows, retry=False)

        w._state_committer.queue_checkpoint(capture, lambda _: finished(True),
            lambda _: finished(False), current=current, validate=validate)

    def _ask_quit(self, rows, *, retry):
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self.window)
        self._quit_prompt = box
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle('Unsaved cue or grid edits')
        box.setText('Some cue or grid edits could not be saved.')
        box.setInformativeText(
            ('Check available space and write access, then retry.' if retry else
             'SoundBox cannot safely retry because the saved state could not be confirmed.')
            + ' Quitting without saving loses unsaved cue and grid edits. Saved edits are kept.')
        again = box.addButton('Retry', QMessageBox.ButtonRole.AcceptRole)
        again.setEnabled(retry)
        cancel = box.addButton('Cancel Quit', QMessageBox.ButtonRole.RejectRole)
        discard = box.addButton('Quit Without Saving', QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)

        def decided(_result):
            self._quit_prompt = None
            choice = box.clickedButton()
            box.deleteLater()
            if not self._same_quit(rows):
                self.cancel_quit()
                return
            if choice is discard:
                self._quit_discard = rows
            elif choice is again and retry:
                self._quit_retried = False
                self._quit_discard = ()
            else:
                self.cancel_quit()
                return
            self.window.close()

        box.finished.connect(decided)
        box.open()

    def requested_cues(self, tid):return self.state_lane.cues(tid)

    def queue_error(self):return self.admission_error

    @property
    def pending(self):return self.window.settings.get(edits.KEY,[])

    def job(self, tid):
        queue=self.pending
        return next((j for j in queue if isinstance(j,dict) and j.get('track_id')==tid),None) if isinstance(queue,list) else None

    @staticmethod
    def _job_matches(job, lib, track):
        return bool(lib and track and job['path']==str(track.path)
                    and (job['source'],job['library_id']) in (('',''),(str(lib.source),lib.source_library_id))
                    and all(key not in job or job[key]==value for key,value in (
                        ('native_id',track.native_id),('source_uuid',track.source_uuid),
                        ('native_path',str(track.native_path)))))

    def handles(self, tid):
        lib=self.window.lib; track=lib.tracks_by_id.get(tid) if lib else None
        return bool(track and (self.job(tid) or track.imported or track.source_native_id
                              or lib.source_kind=='rekordbox-db' and track.source_uuid))

    def reason(self, tid, *, grid=False):
        return self._reason(tid,grid=grid)

    def presentation_reason(self, tid):
        """Grid-control availability; never admission or source-write proof."""
        return self._reason(tid,grid=True,presentation=True)

    def _reason(self, tid, *, grid=False, presentation=False):
        if self.closing or self.window._shutting_down:return 'Finishing library edits…'
        if self.window._state_maintenance:return 'Restoring library state…'
        removal=getattr(self.window,'removal_controller',None)
        if tid in getattr(removal,'pending_delete_ids',()):return 'This track is being deleted'
        try:
            pending=self.pending
            if self._owned_queue_capture() is not None:
                pass
            elif (presentation and isinstance(pending,list) and len(pending)<=256
                    and all(isinstance(job,dict) and isinstance(job.get('grid'),list)
                            and len(job['grid'])<=400000 for job in pending)):
                # Every queue header, cue, operation and prepared request stays
                # checked. Only unrelated grid rows leave this UI-only walk;
                # actual requests and the native pump validate the full queue.
                edits.validate([job if job.get('track_id')==tid else {**job,'grid':[]}
                                for job in pending])
            elif grid or not isinstance(pending,list) or len(pending)>256:
                edits.validate(pending)
            else:
                selected=self.job(tid)
                edits.validate([{**selected,'grid':[]}] if selected else [])
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            return str(exc) if isinstance(exc, ValueError) and str(exc) else 'Invalid pending prep queue'
        job=self.job(tid)
        track=self.window.lib.tracks_by_id.get(tid) if self.window.lib else None
        if job and not self._job_matches(job,self.window.lib,track):
            return 'Prep edits belong to a different source; intentions preserved'
        error = self.errors.get(tid)
        if error:return error
        resume_grid = edits.retryable_grid_endpoint(job)
        if job and job['error'] and not resume_grid:
            return job['error']
        issue=getattr(self.window.lib,'source_binding_issues',{}).get(tid) if self.window.lib else None
        if issue:return str(issue)
        if track and self.window.lib.source_kind=='rekordbox-db' and not track.imported:
            if not self.tags.verified:return 'Refresh the rekordbox library before saving prep edits'
            file_type=track.info.get('nativeFileType')
            if 'nativeFileType' in track.info and (type(file_type) is not int or file_type not in (1,11,12)):
                return 'Native cue/grid saving for this file type is not supported yet'
            if not track.source_uuid or not track.source_cue_revision or track.source_cues is None:
                return 'Refresh native cue identities before editing this track'
            if grid or resume_grid:
                flags=track.info.get('nativeAnalysisFlags')
                if 'nativeAnalysisFlags' in track.info and (type(flags) is not int or flags < 0):
                    return 'Refresh native analysis metadata before editing its grid'
                if type(flags) is int and flags & 0x80:return 'Analysis Lock is on in rekordbox'
                controller=self.window.grid_controller
                if controller._requires_authority and controller._authority is None:
                    reason = self.tags.native_permission_reason('grid')
                    if reason:
                        return reason
            if not grid:
                authority_reason = getattr(self.tags, 'cue_authority_reason', None)
                if callable(authority_reason):
                    reason = authority_reason()
                    if reason:
                        return reason
                elif self.tags._requires_cue_authority and self.tags._cue_authority is None:
                    return 'Cue editing is not enabled for this rekordbox library'
        if grid:
            selected = self.prepared_grid_selection(tid) if not presentation else None
            if selected is None and not self.grid_view(tid):
                return 'Load a track with a beat grid before editing it'
        return ''

    def grid_view(self, tid):
        w=self.window; track=w.lib.tracks_by_id.get(tid) if w.lib else None
        pending_view = self.state_lane.grid(tid)
        if pending_view is not None:
            job = self.job(tid)
            changed_bpm = self.state_lane.grid_changes_bpm(tid) or any(
                op['kind']=='grid' and op['operation'] in ('bpm','double','halve')
                for op in (job or {}).get('operations', ()))
            if track and track.source_analysis_path and not changed_bpm:
                return pending_view[0], _headline_bpm(track, pending_view[1])
            return pending_view
        job=self.job(tid)
        if job and not self._job_matches(job,w.lib,track):return None
        if job and job['grid']:
            selected = self.prepared_grid_selection(tid)
            rows = selected.rows if selected is not None else job['grid']
            bpm=rows[0][2]
            if (track and track.source_analysis_path and job['version']==2
                    and not any(op['kind']=='grid' and op['operation'] in ('bpm','double','halve') for op in job['operations'])):
                bpm=_headline_bpm(track,bpm)
            return rows,bpm
        record=w._analysis_result(track) if track else None
        if track and track.source_analysis_path:
            pb=getattr(w,'player_bar',None)
            if pb and pb.current_track()==tid and pb._analysis_parts.get('beats'):
                rows=pb._analysis_parts['beats'];return rows,_headline_bpm(track,rows[0][2])
            return None
        effective=local_grid.effective_result(record)
        if effective and effective.get('beats'):return effective['beats'],effective['bpm']
        pb=getattr(w,'player_bar',None)
        if pb and pb.current_track()==tid and pb.cue_panel._loaded and pb._analysis_parts.get('beats'):
            rows=pb._analysis_parts['beats'];return rows,rows[0][2]
        return None

    def cue_rows(self, tid):
        staged=self.state_lane.cues(tid)
        if staged is not None:return staged
        job=self.job(tid)
        track=self.window.lib.tracks_by_id.get(tid) if self.window.lib else None
        if job:
            if self._job_matches(job,self.window.lib,track):return deepcopy(job['cues'])
            return deepcopy(track.source_cues or []) if track else []
        if track and (track.source_analysis_path or self._native_cues(track)):
            return deepcopy(track.source_cues or [])
        record=self.window._analysis_result(track) if track else None
        return local_cues.cues(record) if record else []

    def _native_cues(self, track):
        lib = self.window.lib
        return bool(track and lib and lib.source_kind == 'rekordbox-db' and not track.imported
                    and track.source_uuid and track.source_cue_revision and track.source_cues is not None)

    def _new(self, track, *, kind=None):
        w=self.window; record=w._analysis_result(track) if not track.source_analysis_path else None; pb=w.player_bar
        epoch=analysis.identity(track.path.stat())
        identity_pending=False
        if record and epoch!=record['epoch'] and not (
                pb.current_track()==track.track_id and pb._analysis_parts.get('_detected_sha256')==record['sha256']
                and pb._analysis_parts.get('_detected_epoch')==epoch):
            if pb.current_track()!=track.track_id or epoch[:4]!=record['epoch'][:4]:
                raise ValueError('Loaded audio identity changed; reload this track before editing')
            # Preserve the gesture against its original captured bytes. Only a
            # worker's exact SHA proof may renew this cloud metadata identity;
            # the pending intention grants no source publication permission.
            identity_pending=True;epoch=list(record['epoch'])
        ready = bool(track.source_analysis_path or kind == 'cue' and not identity_pending
                     and PrepEditController._native_cues(self,track))
        # A native cue intention owns only its cue component. Capturing the
        # selected grid here needlessly copies/validates every beat on a pad
        # press; a later grid gesture captures its own current RAM grid.
        view=None if kind=='cue' else self.grid_view(track.track_id)
        job=dict(version=2 if ready else 1,id=str(uuid4()),track_id=track.track_id,path=str(track.path),epoch=epoch,
            native_ready=ready,
            sha256=record['sha256'] if record else '',duration=record['duration'] if record else prep_duration(pb),
            source=str(w.lib.source) if w.lib.source_kind=='rekordbox-db' else '',
            library_id=w.lib.source_library_id if w.lib.source_kind=='rekordbox-db' else '',
            grid=deepcopy(view[0]) if view else [],cues=edits.cues(track.source_cues),operations=[],prepared=None,error='')
        if not track.imported and track.source_uuid:
            job.update(native_id=track.native_id,source_uuid=track.source_uuid,native_path=str(track.native_path))
        if identity_pending:job['identity_pending']=True
        # A requested first-beat Memory cue is a real pending cue intention too.
        for cue in local_cues.cues(record) if record and not track.source_analysis_path else []:
            job=edits.operation(job,'cue','add',page=cue['kind'],slot=cue['slot'],position=cue['position_ms'])
        return job

    def _record(self, record, job, *, increment=True):
        if record is None or job.get('native_ready'):return record
        if job['sha256'] and record['sha256']!=job['sha256']:raise ValueError('Prep edits belong to different audio bytes')
        result=deepcopy(record)
        ids=[op['id'] for op in job['operations'] if op['kind']=='grid']
        if ids:
            prior=result.get('grid_draft') or {}
            result['grid_draft']=dict(origin='manual',base_sha256=record['sha256'],
                revision=prior.get('revision',0)+(1 if increment or not prior else 0),
                beats=deepcopy(job['grid']),bpm=job['grid'][0][2])
            edits.update_history(result['grid_draft'], job)
            result['prep_grid_ids']=ids
        if any(op['kind']=='cue' for op in job['operations']):
            prior=result.get('cue_draft') or {}
            result['cue_draft']=dict(origin='manual',base_sha256=record['sha256'],
                revision=prior.get('revision',0)+(1 if increment or not prior else 0),cues=deepcopy(job['cues']))
        analysis.validate_result(result)
        return result

    def revoke_quit_consent(self):
        self._quit_retried = False
        self._quit_check = None
        self._quit_discard = ()
        self.quit_requested = False

    def cancel_quit(self):
        self.revoke_quit_consent()
        cancel_tag_quit = getattr(self.tags, 'cancel_quit', None)
        if callable(cancel_tag_quit):
            cancel_tag_quit()
        quit_saves = getattr(self.window, '_quit_saves', None)
        if quit_saves is not None:
            quit_saves.requested = False

    def _request(self, tid, kind, operation, value=0, **cue):
        self.cancel_quit()
        reason = self.reason(tid, grid=kind == 'grid')
        lane = getattr(self, 'state_lane', None)
        bulk = False
        if not reason and lane is not None and lane.enabled:
            bulk = lane.prepares_large_grid(tid, kind)
            reason = lane.capacity_reason(tid, bulk=bulk)
            if reason and kind == 'grid' and operation == 'downbeat' and not lane.pending:
                # A Set on an existing bar start can retry the frozen head
                # without appending an operation. Keep the normal ownership
                # checks and no-change detection in both grid paths below.
                job = self.job(tid)
                if (edits.retryable_grid_endpoint(job) and type(value) is int
                        and any(row[0] == 1 and row[1] == value for row in job['grid'])):
                    reason = ''
        if reason:
            self.window._flash_status(reason, 10)
            return False
        if bulk:
            return lane.admit_preparation(self.window.lib.tracks_by_id[tid], kind, operation, value, **cue)
        prepared = getattr(self, 'prepared_grid_selection', None)
        supports_fast = getattr(lane, 'supports_fast', None)
        selection = prepared(tid) if callable(prepared) and callable(supports_fast) and supports_fast() else None
        has_fast_pending = getattr(lane, 'fast_pending', None)
        pending_fast = callable(has_fast_pending) and has_fast_pending(tid)
        if selection is None and pending_fast and callable(supports_fast) and supports_fast():
            selection = lane.pending_selection(tid)
        if kind == 'grid' and selection is not None:
            try:
                return lane.admit_grid(selection, str(uuid4()), operation, value)
            except (ValueError, RuntimeError) as error:
                self.window._flash_status(str(error), 10)
                return False
        if kind == 'cue' and pending_fast and selection is not None:
            return lane.admit_overlap_cue(tid, str(uuid4()), cue['page'], cue['slot'],
                operation, cue.get('position'))
        # The full captured admission follows pending commands through its
        # projected prefix; it never drains storage on an input callback.
        w=self.window; missing=object()
        # Request preparation copies the selected job/record and replaces only
        # these namespaces. Retain their original references for exact rollback
        # without cloning unrelated saved analysis/settings on every gesture.
        previous={key:w.settings.get(key,missing) for key in (edits.KEY,'analysis_results')}
        try:
            lane=getattr(self,'state_lane',None)
            track=w.lib.tracks_by_id[tid]; old=lane.job(tid) if lane and lane.enabled else self.job(tid)
            if old and not self._job_matches(old,w.lib,track):
                raise ValueError('Prep edits belong to a different source; intentions preserved')
            job=old or self._new(track,kind=kind)
            if kind=='grid' and not job['grid']:
                view=self.grid_view(tid)
                if not view:raise ValueError('Load a track with a beat grid before editing it')
                job={**job,'grid':deepcopy(view[0])}
            if kind == 'grid':
                if not job['native_ready'] and not any(op['kind']=='grid' for op in job['operations']):
                    draft = (w._analysis_result(track) or {}).get('grid_draft')
                    if draft and draft['beats'] == job['grid'] and draft['base_sha256'] == job['sha256']:
                        job = dict(job)
                        edits.update_history(job, draft)
                job = resume_tempo(getattr(self.tags, 'data_root', None), job)
                if operation == 'double' and job.get('rebuild_tempo'):
                    reason = w.grid_controller.manual_bpm_capability_reason(tid)
                    if reason:
                        raise ValueError(reason)
            # Cue intentions never copy/validate the unchanged grid component.
            # The native planner still verifies that component before writes.
            after=edits.operation({**job,'grid':[]} if kind=='cue' else job,
                                  kind,operation,value,**cue)
            if kind=='cue':after['grid']=job['grid']
            if after == job:
                if kind == 'grid' and edits.retryable_grid_endpoint(job) and not self.admission_pending:
                    return self._retry_targets({tid})
                return True
            if lane and lane.enabled:
                return lane.admit(track,old,after,cue_only=kind=='cue')
            record=w._analysis_result(track); updated=self._record(record,after)
            w.settings[edits.KEY]=[after if j['track_id']==tid else j for j in self.pending] if old else [*self.pending,after]
            if updated is not None and updated is not record:
                w.settings['analysis_results']={**w.settings.get('analysis_results',{}),analysis.result_key(track.path):updated}
            if not w._save_state():raise OSError('The edit could not be saved; check available space and retry')
        except (OSError,ValueError,RuntimeError) as exc:
            for key,before in previous.items():
                if before is missing:w.settings.pop(key,None)
                else:w.settings[key]=before
            w._flash_status(str(exc),15)
            if kind!='cue':w._sync_grid()
            w._sync_cue_editing();return False
        if kind=='cue':self.refresh(tid,cue_only=True)
        else:self.refresh(tid)
        self.schedule();return True

    def defers_grid_preparation(self, tid):
        """Use the existing scalar admission decision before tempo projection."""
        lane = getattr(self, 'state_lane', None)
        return bool(lane is not None and lane.enabled and lane.prepares_large_grid(tid, 'grid'))

    def _prep_candidates(self):
        """Rotate across tracks without changing the durable per-track FIFO."""
        queue = self.pending
        previous = getattr(self, '_last_offered_job', None)
        start = next((index + 1 for index, job in enumerate(queue) if job['id'] == previous), 0)
        for offset in range(len(queue)):
            job = queue[(start + offset) % len(queue)]
            if job['prepared'] is not None:
                continue
            if job['error'] or job['track_id'] in self.errors or self._job_needs_source_attention(job):
                continue
            yield job

    def request_grid(self, tid, operation, value):
        if operation == 'double' and not self.defers_grid_preparation(tid):
            from soundbox.grid_tempo_intents import resolve_grid_gesture
            view = self.grid_view(tid)
            resolved, _ = resolve_grid_gesture(view[0] if view else (), operation, value)
            if resolved == 'bpm':
                reason = self.window.grid_controller.bpm_reason(tid)
                if reason:
                    self.window._flash_status(reason, 10)
                    return False

        accepted = self._request(tid,'grid',operation,value)
        if accepted:
            epochs = getattr(self, '_analysis_grid_epochs', {})
            self._analysis_grid_epochs = {**epochs, tid: epochs.get(tid, 0) + 1}
        return accepted
    def request_cue(self, tid, page, slot, operation, position):
        return self._request(tid,'cue',operation,page=page,slot=slot,position=position)

    def publish_cues(self, tid):
        """Make an accepted gesture usable without any persistence/analysis work."""
        w=self.window;track=w.lib.tracks_by_id.get(tid) if w.lib else None
        if track is None or self.closing or w._shutting_down:return
        pb=w.player_bar
        if pb.current_track()==tid:
            pb.refresh_live_cues(tid,track.path,self.cue_rows(tid))
        w._sync_cue_editing()

    def attach_result(self, track, record):
        job=self.job(track.track_id)
        if job is None or job.get('native_ready'):return record
        job=deepcopy(job)
        if (job['sha256'] and job['sha256']!=record['sha256'] or
                not job['sha256'] and job['epoch']!=record['epoch']):
            job['error']='Audio changed while prep edits were waiting; intentions preserved'
            self.window.settings[edits.KEY]=[job if j['track_id']==track.track_id else j for j in self.pending]
            return record
        job['sha256']=record['sha256'];job['epoch']=record['epoch']
        self.window.settings[edits.KEY]=[job if j['track_id']==track.track_id else j for j in self.pending]
        return self._record(record,job,increment=False)

    def ack_initial(self, tid, record):
        ids=set(record.get('prep_grid_ids',[])); job=self.job(tid)
        if not job or not ids:return
        job=deepcopy(job);job['operations']=[op for op in job['operations'] if op['id'] not in ids]
        self.window.settings[edits.KEY]=[job if j['track_id']==tid else j for j in self.pending
                                       if j['track_id']!=tid or job['operations']]

    def refresh(self, tid, result=None, *, cue_only=False):
        w=self.window;track=w.lib.tracks_by_id.get(tid) if w.lib else None
        if track is None or self.closing or w._shutting_down:return
        job=self.job(tid)
        if job and not self._job_matches(job,w.lib,track):return
        w._invalidate_rows([tid]); view=self.grid_view(tid) if not cue_only and self.handles(tid) else None
        pb=w.player_bar
        if view:
            effective=local_grid.effective_result(w._analysis_result(track))
            estimated=bool(not track.bpm and not track.source_analysis_path and not (job and job.get('grid'))
                and not (effective and effective.get('beats')) and pb.current_track()==tid
                and pb._analysis_parts.get('provenance',{}).get('grid')=='soundbox-zero-anchor')
            if estimated:w._update_browser_bpm(tid,f'{view[1]:.2f}',estimated=True)
            else:w._update_browser_bpm(tid,f'{view[1]:.2f}')
        if pb.current_track()==tid:
            pb.detected_analysis=w._analysis_result(track)
            if (not cue_only and result and result.get('beats') and not self.job(tid)
                    and self.state_lane.grid(tid) is None):
                provenance=pb._analysis_parts.get('provenance',{})
                pb._analysis_parts['provenance']={k:v for k,v in provenance.items() if k!='user_data'}
                pb._analysis_parts['provenance']['grid']='rekordbox'
                pb.refresh_live_grid(tid,track.path,result['beats'],result['row']['BPM']/100)
            elif view:
                pb.refresh_live_grid(tid, track.path, _preview_rows(view[0]), view[1])
            pb.refresh_live_cues(tid,track.path,self.cue_rows(tid) if self.handles(tid) else track.source_cues)
        if not cue_only:w._sync_grid()
        w._sync_cue_editing()

    def needs_reconciliation(self):
        return bool(self._source_attention and any(
            self._job_needs_source_attention(job) for job in self.pending))

    def _endpoint_bound(self, job):
        lib = self.window.lib
        tid = job['track_id']
        return bool(lib and edits.retryable_grid_endpoint(job)
                    and (job['source'], job['library_id']) == (str(lib.source), lib.source_library_id)
                    and tid not in lib.source_binding_issues
                    and self._job_matches(job, lib, lib.tracks_by_id.get(tid)))

    def _parked(self, job):
        proof = self._parked_endpoints.get(job['track_id'])
        if proof is None or self._job_needs_source_attention(job):
            return False
        owner, prepared = proof
        return (owner.job_id == job['id'] and prepared == job['prepared']
                and self._endpoint_bound(job) and self._source_job_current(owner))

    def reserves_native_row(self, source, library_id, native_id):
        # A parked tempo request still pins its complete native row revision.
        return any((owner.source, owner.library_id, owner.native_id) == (source, library_id, native_id)
                   for owner, _prepared in self._parked_endpoints.values())

    def _permission_refused_before_apply(self, job):
        # Never infer an untouched request from an error string or a restart.
        proof = self._unapplied_preparations.get(job['track_id'])
        if proof is None or job['track_id'] not in self.errors:
            return False
        owner, prepared, refused = proof
        return (refused and owner.job_id == job['id'] and prepared == job['prepared']
                and self._source_job_current(owner) and not self._job_needs_source_attention(job))

    def _refresh_priority(self):
        jobs = self.pending
        if self._unapplied_preparations:
            active = {job['track_id']: job['id'] for job in jobs if job['prepared'] is not None}
            for tid, (owner, _, _) in tuple(self._unapplied_preparations.items()):
                if active.get(tid) != owner.job_id or not self._source_job_current(owner):
                    del self._unapplied_preparations[tid]
        if self._parked_endpoints:
            # Only session observations expire. Durable requests and unresolved
            # source results remain with their original owners.
            parked = {job['track_id'] for job in jobs if self._parked(job)}
            for tid in self._parked_endpoints.keys() - parked:
                del self._parked_endpoints[tid]
        self.tags.prep_priority = any(
            job['prepared'] is not None and job['track_id'] not in self._parked_endpoints
            for job in jobs)

    def _queue_valid(self):
        queue = self.pending
        try:
            if self._owned_queue_capture() is None:
                edits.validate(queue)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            self._invalid_queue = (queue, str(exc) or 'Invalid pending prep queue')
            return False
        self._invalid_queue = None
        return True

    def validation_error(self, queue):
        # The footer can display a refusal without walking captured grid rows.
        failure = self._invalid_queue
        return failure[1] if failure is not None and failure[0] is queue else ''

    def save_error(self):
        """Existing status text must not hide a failed save behind routine work."""
        queue = self.pending
        reason = self.admission_error or self.validation_error(queue)
        if reason:
            return reason
        if not isinstance(queue, list):
            return 'Invalid pending prep queue'
        for job in queue:
            if (not isinstance(job, dict) or not isinstance(job.get('track_id'), str)
                    or not isinstance(job.get('id'), str)):
                return 'Invalid pending prep identity'
            if self._job_needs_source_attention(job):
                return 'Original prep result needs canonical reconciliation before retry'
            error = self.errors.get(job['track_id']) or job.get('error')
            if error:
                return str(error)
        return ''

    def schedule(self):
        # Lane release should wake a queued gesture on the next event turn,
        # even when an ownership retry is already scheduled for two seconds.
        # Native-owner backoff is a separate pump gate, not a wakeup veto.
        if not self.closing and (not self.timer.isActive() or self.timer.remainingTime()>0):
            self.timer.start(0)

    def _status(self, message):
        if self.tags.prep_update_status!=message:
            self.tags.prep_update_status=message;self.tags.changed.emit()

    def _fail(self, tid, error, *, refresh=True):
        error = str(error).strip() or "Couldn’t save prep edits"
        job=self.job(tid)
        if job and job['version']==2 and self.state_lane.enabled:
            queue=[{**j,'error':str(error)[:4096]} if j['track_id']==tid else j for j in self.pending]
            self.errors[tid]=str(error);self.busy=True
            def finished():
                self.busy=False
                self._status('Prep edits need attention: '+str(error))
                self.window._flash_status('Couldn’t save prep edits: '+str(error),15)
                if refresh:self.refresh(tid,cue_only=all(op['kind']=='cue' for op in job['operations']))
            def persisted():
                finished()
                # A new refusal gets one owned reconciliation pass. A
                # refusal during that pass remains blocked for direct retry.
                current = self.job(tid)
                if (not edits.retryable_grid_endpoint(job) and edits.retryable_grid_endpoint(current)
                        and current['id'] == job['id'] and current['prepared'] == job['prepared']
                        and self.errors.get(tid) == current['error']):
                    self.errors.pop(tid)
                    self.schedule()
            self.state_lane.save(tid, queue, persisted, lambda _error: finished())
            return
        if job:
            queue=[{**j,'error':str(error)[:4096]} if j['track_id']==tid else j for j in self.pending]
            self.window.settings[edits.KEY]=queue;self.window._save_state()
        self.errors[tid]=str(error);self._status('Prep edits need attention: '+str(error))
        self.window._flash_status('Couldn’t save prep edits: '+str(error),15)
        if refresh:self.refresh(tid)

    def _stores(self, lib, track, *, need_grid=True, kind='cue'):
        validate_track_path(track)
        if kind=='grid':
            grid=self.window.grid_controller._store_for(lib,track)
            return grid,_ReadOnlySnapshot(grid,'cue_snapshot')
        factory=self.tags._cue_store_factory;authority=None
        if self.tags._requires_cue_authority:
            authority=load_cue_authority(self.tags.data_root/'rekordbox-cue-authority.json',
                                         Path(lib.source),lib.source_library_id)
            if authority is None:
                self._cue_stores.clear()
                raise WriteProofError('Cue editing is not enabled for this rekordbox library')
        try:
            source=Path(lib.source);_regular(source);info=source.stat()
        except OSError:
            self._cue_stores.clear()
            cue=factory(lib,track.native_id)  # No stale reuse; the store checks its source afresh.
        else:
            key=(str(lib.source),lib.source_library_id,track.track_id,track.native_id,track.source_uuid,
                 str(track.native_path),info.st_dev,info.st_ino,
                 _digest(asdict(authority)) if authority is not None else None,id(factory),
                 id(self.tags.prep_repository) if authority is not None else None)
            if key not in self._cue_stores:
                cue=factory(lib,track.native_id)
                if authority is not None and cue.authority!=authority.bind(track.native_id):
                    raise WriteProofError('Cue authority changed while preparing its store')
                self._cue_stores[key]=(factory,cue)
            self._cue_stores.move_to_end(key)
            while len(self._cue_stores)>8:self._cue_stores.popitem(last=False)
            cue=self._cue_stores[key][1]
            if authority is not None and cue.authority!=authority.bind(track.native_id):
                self._cue_stores.pop(key)
                raise WriteProofError('Cached cue authority changed')
        # Every write must prove its own persisted intent even on a reused handle.
        return (_ReadOnlySnapshot(cue,'grid_snapshot') if need_grid else None),cue

    @staticmethod
    def _identity(snapshot, track):
        if (snapshot.track['ID'],snapshot.track['UUID'],snapshot.track['FolderPath'])!=(track.native_id,track.source_uuid,str(track.native_path)):
            raise WriteProofError('Prep source identity changed')

    def _read(self, grid, cues, track):
        c=cues.snapshot();self._identity(c,track)
        if grid is None:
            return None,c,dict(row=c.track,cue_fields=rekordbox_db.cue_snapshot_fields(c))
        g=grid.snapshot()
        if g is None:
            return None,c,dict(row=c.track,cue_fields=rekordbox_db.cue_snapshot_fields(c))
        self._identity(g,track)
        if g.track!=c.track:raise WriteProofError('Prep source changed during readback')
        return g,c,dict(row=g.track,beats=[[b.number,b.time_ms,b.tempo/100] for b in read_grid(g.dat)],
                        cue_fields=rekordbox_db.cue_snapshot_fields(c))

    def _verify_receipt(self,lib,track,request,kind,snapshot,queue_id):
        root=self.tags._write_root(lib);path=current_receipt(root,kind,queue_id=queue_id)
        _regular(path);receipt=json.loads(path.read_bytes());identity=lib.source.stat()
        after_revision=receipt.get('after_revision')
        if kind=='grid':
            # Grid receipts bind the actual target row and DAT/EXT digests;
            # only cue receipts carry an explicit after_revision field.
            try:
                state=dict(track=receipt['track_after'],dat=receipt['files']['DAT']['after'],ext=receipt['files']['EXT']['after'])
                if receipt.get('content_file_after') is not None:state['content_file']=receipt['content_file_after']
                after_revision=_digest(state)
            except (KeyError,TypeError):after_revision=None
        if (receipt.get('format')!=('soundbox-native-grid-v1' if kind=='grid' else 'soundbox-native-cues-v1')
                or receipt.get('source')!=str(lib.source) or receipt.get('library_id')!=lib.source_library_id
                or ('baseline_id' in receipt and (receipt.get('queue_id') != queue_id
                        or receipt.get('operation_id') != queue_id))
                or receipt.get('track_id')!=track.native_id or receipt.get('request')!=json.loads(json.dumps(asdict(request)))
                or receipt.get('source_file_id')!=[identity.st_dev,identity.st_ino]
                or receipt.get('outcome')!='committed' or after_revision!=snapshot.revision):
            raise WriteProofError('Prep save needs reconciliation; intentions preserved')

    def _renew_identity(self, job):
        """Read-only SHA renewal on the existing owned source worker lane."""
        from soundbox.source_acquisition import SourceContract, acquire_source
        from soundbox.source_verification import SourceVerificationCache
        path=Path(job['path'])
        if analysis.identity(path.stat())[:4]!=job['epoch'][:4]:
            raise ValueError('Audio changed while prep edits were waiting; intentions preserved')
        def captured_hash(canonical):
            with tempfile.TemporaryDirectory(prefix='soundbox-prep-identity-') as area:
                with acquire_source(SourceContract(canonical,job['epoch'][2],job['sha256']),Path(area)) as snapshot:
                    return snapshot.sha256
        digest,info=SourceVerificationCache(self.window._track_analysis_dir).verify(path,captured_hash)
        epoch=analysis.identity(info)
        if digest!=job['sha256'] or epoch[:4]!=job['epoch'][:4]:
            raise ValueError('Audio changed while prep edits were waiting; intentions preserved')
        return dict(sha256=digest,epoch=epoch)

    def _check_identity(self, job, lib, track):
        """Keep newer captured gestures while their original bytes are checked."""
        w=self.window;tid=job['track_id']
        binding=(str(lib.source),lib.source_library_id,track.native_id,track.source_uuid,str(track.path))
        def completed(worker):
            self.busy=False
            current=self.job(tid)
            if not current or current['id']!=job['id']:return
            latest=w.lib.tracks_by_id.get(tid) if w.lib else None
            acquired=bool(latest and job['version']==1 and track.imported and not track.source_uuid
                          and not track.source_native_id and latest.source_native_id and latest.source_uuid
                          and tid not in getattr(w.lib,'source_binding_issues',{}))
            if (not latest or (str(w.lib.source),w.lib.source_library_id,str(latest.path))!=(binding[0],binding[1],binding[4])
                    or (latest.native_id,latest.source_uuid)!=binding[2:4] and not acquired):
                self._fail(tid,'Prep audio proof belongs to its original source; intentions preserved',refresh=False);return
            if worker.error:self._fail(tid,worker.error);return
            proof=worker.result
            try:
                if (not current.get('identity_pending') or
                        any(current[key]!=job[key] for key in ('id','path','sha256','epoch','source','library_id'))
                        or analysis.identity(Path(job['path']).stat())!=proof['epoch']):
                    raise ValueError('Audio changed while prep edits were checked; intentions preserved')
                previous=self.pending;queue=[dict(j) if j['track_id']==tid else j for j in previous]
                renewed=next(j for j in queue if j['track_id']==tid)
                renewed['epoch']=proof['epoch'];renewed.pop('identity_pending')
                if self._native_cues(latest) and all(op['kind']=='cue' for op in renewed['operations']):
                    renewed.update(version=2,native_ready=True)
                if self.state_lane.enabled:
                    self.busy=True
                    def saved():
                        self.busy=False;publish()
                    def failed(error):
                        self.busy=False;self._fail(tid,error)
                    self.state_lane.save(tid,queue,saved,failed)
                    return
                w.settings[edits.KEY]=queue
                try:
                    if not w._save_state():raise OSError('Audio proof could not be saved; prep intentions preserved')
                except (OSError,ValueError):
                    w.settings[edits.KEY]=previous;raise
            except (OSError,ValueError) as exc:self._fail(tid,exc);return
            publish()
        def publish():
            # The proof belongs to the completed worker; publication is called
            # only after its selected queue delta is durably acknowledged.
            current=self.job(tid)
            if current is None:return
            pb=w.player_bar
            if not self.closing and not w._shutting_down and pb.current_track()==tid:
                pb._analysis_parts.update(_detected_sha256=current['sha256'],_detected_epoch=current['epoch'])
            self.errors.pop(tid,None);self.refresh(tid);self.schedule()
        self.busy=True
        if not self.tags.run_prep_job(lambda:self._renew_identity(job),completed):
            self.busy=False;self.timer.start(2000)
        else:
            self._last_offered_job = job['id']
            self._status('Checking audio for cue/grid edits…')

    def pump(self):
        from .tag_controller import device_blocks_library_work
        w=self.window
        if self.state_lane.pending:
            self.state_lane.pump();return
        if self.closing or self.quit_requested or w._shutting_down or self.busy:return
        if not self._queue_valid():
            self.tags.prep_priority = True
            self._status(self.validation_error(self.pending))
            return
        self._refresh_priority()
        if not self.pending:
            if self.admission_error:
                self._status('Prep edits need attention: '+self.admission_error);return
            self._status('');self.window._finish_edit_status(quiet=True);return
        if self.retry(obsolete_version_only=True):
            return
        # A permission refusal can yield within prep without giving another
        # domain the source lane. A possible native result still owns it.
        selected = next((j for j in self.pending if j['prepared'] is not None
                         and not self._parked(j) and not self._permission_refused_before_apply(j)), None)
        if selected is None:
            selected = next(self._prep_candidates(), None)
        elif self._job_needs_source_attention(selected) or selected['track_id'] in self.errors:
            return
        if selected is None:return
        owned_capture = (self._owned_queue_capture()
            if (type(selected['version']) is int and selected['version'] == 2 and selected['native_ready']
                and all(selected.get(key) for key in ('native_id', 'source_uuid', 'native_path'))) else None)
        job = selected if owned_capture is not None else deepcopy(selected)
        source_owner = self._source_job_owner(job)
        tid=job['track_id']
        repair=(job['version']==1 and job['prepared'] is not None
                and job['error']=='Saved prep readback differs from the intended component')
        observe_endpoint = source_owner is not None and edits.retryable_grid_endpoint(job)
        if job['error'] and not repair and not observe_endpoint:
            return
        remaining=self._native_owner_not_before-time.monotonic()
        if remaining>0:
            self.timer.start(max(1,math.ceil(remaining*1000)));return
        if (self.tags.busy or self.tags.checking
                or self.tags.grid_waiting and not self.tags.prep_priority and not self.tags._fair_source_turn('prep')
                or w._refresh_worker is not None or w._state_maintenance or device_blocks_library_work(w)):
            self.timer.start(2000);return
        lib=w.lib;track=lib.tracks_by_id.get(tid) if lib else None
        if not lib or lib.source_kind!='rekordbox-db' or not self.tags.verified:
            self.timer.start(2000);return
        if not track:
            self._last_offered_job = job['id']
            self.timer.start(2000)
            return
        if (not self._job_matches(job,lib,track) or tid in getattr(lib,'source_binding_issues',{})):
            self._fail(tid,'Prep edits belong to a different source; intentions preserved');return
        if job.get('identity_pending'):
            self._check_identity(job,lib,track);return
        op=job['operations'][0]
        head_id = op['id']
        operation_kind = op['kind']
        bare_cue = bool(op['kind']=='cue' and job['version']==2 and self._native_cues(track)
                        and not track.source_analysis_path)
        publisher=getattr(w,'native_analysis_controller',None)
        if (bare_cue and job['prepared'] is None and publisher is not None
                and any(not pending.get('error') and pending.get('local_id')==tid
                        and (pending.get('source'),pending.get('library_id'))==(str(lib.source),lib.source_library_id)
                        for pending in publisher.pending)):
            # The accepted initial-analysis profile requires zero cues. Do not
            # disqualify its already captured save by publishing this cue first.
            self._last_offered_job = job['id']
            self.timer.start(2000)
            return
        if track.imported or not track.source_analysis_path and not bare_cue:
            self._last_offered_job = job['id']
            self.timer.start(2000)
            return
        permission = None
        domain = 'grid' if op['kind'] == 'grid' else 'cues'
        needs_permission = ((self.window.grid_controller._requires_authority
            if domain == 'grid' else self.tags._requires_cue_authority)
            and self.tags.native_permission_intent_required(lib, domain))
        if needs_permission:
            index = next(index for index, pending in enumerate(self.pending) if pending is selected)
            prefix = ('settings', edits.KEY, index)
            expected = {prefix + (key,): job[key] for key in
                ('source', 'library_id', 'track_id', 'native_id', 'source_uuid', 'native_path', 'prepared')}
            expected[prefix + ('operations', 0)] = op
            permission = self.tags.capture_native_permission_intent(lib, (domain,), expected)
        def work():
            nonlocal job, op
            if owned_capture is not None:
                if not grid_admission.capture_current(owned_capture):
                    raise StateChangedError('Prep source capture changed before worker admission')
                job = selected.frozen_snapshot()
                op = job['operations'][0]
                if op['id'] != head_id or not grid_admission.capture_current(owned_capture):
                    raise StateChangedError('Prep source head changed during worker snapshot')
            if job.get('analysis_audio'):
                from soundbox.reanalysis import verify_audio
                verify_audio(track.path, {'sha256': job['sha256'], 'epoch': list(job['epoch'])})
            with phase('prep_source_guard'):
                try:assert_rekordbox_closed()
                except WriteProofError as exc:
                    if str(exc)=='Close rekordbox and its background agent before editing':return dict(waiting=True)
                    raise
            if permission is not None:
                try:
                    permission()
                except VerificationChanged:
                    return dict(waiting=True)
                except StateChangedError:
                    return dict(permission_attention=True)
            with phase('prep_recovery'):
                self.tags._recover_pending(lib)
            # A native cue operation owns DB cue rows only. Its independent
            # writer never edits ANLZ, so prepare/prewrite need no DAT/EXT reads.
            # Legacy imported jobs still need the grid for their native upgrade.
            with phase('prep_stores'):
                grid,cue_store=self._stores(lib,track,need_grid=op['kind']=='grid' or job['version']==1,
                                           kind=op['kind'])
            with phase('prep_grid_read' if op['kind']=='grid' else 'prep_cue_read'):
                g,c,result=self._read(grid,cue_store,track)
            before=job['prepared']
            if job['version']==1 and (before is None or op['kind']=='grid'):
                committed=False
                if before is not None and g.revision!=before['request']['revision']:
                    request=decode_grid_edit(before['request'])
                    self._verify_receipt(lib,track,request,'grid',g,op['id']);committed=True
                migration=dict(rows=result['beats'],cue_rows=result['cue_fields']['source_cues'],committed=committed)
                edits.upgrade_native(job,**migration)
                return dict(upgrade=migration)
            if before is None:
                values=result['beats'] if op['kind']=='grid' else edits.cues(result['cue_fields']['source_cues'])
                if edits.digest(values)!=op['before']:raise WriteProofError('Saved prep component changed; intentions preserved')
                if op['kind']=='grid':
                    pickups = tuple(map(tuple, op.get('pickups', ())))
                    inverse = op.get('inverse')
                    desired = edits.grid_edit(values, op['operation'], op['value'], job['duration'],
                                              native=job['version']==2, pickups=pickups, inverse=inverse)
                    args = (track.native_id, track.source_uuid, g.revision, op['operation'], op['value'])
                    if inverse:
                        request = InverseHalf(*args, inverse=tuple(inverse))
                    elif pickups:
                        request = PickupShift(*args, pickups=pickups)
                    else:
                        request = GridEdit(*args)
                else:
                    desired=edits.cue_edit(values,op['page'],op['slot'],op['operation'],op['position'])
                    ref=next((r for r in result['cue_fields']['source_cue_refs'] if (r['kind'],r['slot'])==(op['page'],op['slot'])),None)
                    request=CueEdit(track.native_id,track.source_uuid,c.revision,op['page'],op['slot'],op['operation'],op['position'],
                                    ref['id'] if ref and op['operation']=='delete' else '',ref['uuid'] if ref and op['operation']=='delete' else '')
                if edits.digest(desired)!=op['after']:raise WriteProofError('Prep operation differs from the saved intention')
                return dict(prepared=dict(operation_id=op['id'],kind=op['kind'],request=json.loads(json.dumps(asdict(request)))))
            if before['operation_id']!=op['id'] or before['kind']!=op['kind']:raise WriteProofError('Prepared prep identity changed')
            snapshot=g if op['kind']=='grid' else c
            request = (decode_grid_edit(before['request']) if op['kind']=='grid'
                       else CueEdit(**before['request']))
            if (request.track_id,request.track_uuid)!=(track.native_id,track.source_uuid):
                raise WriteProofError('Prepared prep target changed; intentions preserved')
            if observe_endpoint and snapshot.revision == request.revision:
                if edits.digest(result['beats']) != op['before']:
                    raise WriteProofError('Tempo predecessor changed; reconcile the original library before retrying')
                return dict(endpoint_refused=True)
            wrote = True  # A recovered commit still needs its exact durable acknowledgement.
            if snapshot.revision==request.revision:
                if op['kind'] == 'grid' and request.operation == 'shift':
                    # A prepared nudge from an earlier build may have omitted
                    # opening rows. Never apply a different grid on retry.
                    rows = result['beats']
                    desired = edits.grid_edit(rows, 'shift', request.value, job['duration'],
                                              native=True, pickups=op.get('pickups', ()))
                    if edits.digest(rows) != op['before'] or edits.digest(desired) != op['after']:
                        raise WriteProofError('Prepared nudge differs from the saved grid intention')
                with phase('prep_grid_apply' if op['kind']=='grid' else 'prep_cue_apply'):
                    if job.get('analysis_audio'):
                        from soundbox.reanalysis import check_audio_epoch
                        check_audio_epoch(track.path, {'sha256': job['sha256'], 'epoch': list(job['epoch'])})
                    if op['kind'] == 'grid' and request.operation in ('double', 'bpm'):
                        wrote = grid.apply(request, expected_after=op['after'])
                    elif op['kind'] == 'grid':
                        wrote = grid.apply(request)
                    else:
                        wrote = cue_store.apply(request)
                    if job.get('analysis_audio'):
                        check_audio_epoch(track.path, {'sha256': job['sha256'], 'epoch': list(job['epoch'])})
            else:
                self._verify_receipt(lib,track,request,op['kind'],snapshot,op['id'])
            post_grid=grid
            if (post_grid is None and op['kind']=='cue' and track.source_analysis_path
                    and track_analysis.cache_path(w._track_analysis_dir,tid).is_file()):
                # One final companion read retains existing stale-grid cache
                # reconciliation. No cache means there is no grid to repair.
                post_grid=_ReadOnlySnapshot(cue_store,'grid_snapshot')
            with phase('prep_grid_readback' if op['kind']=='grid' else 'prep_cue_readback'):
                _g,_c,result=self._read(post_grid,cue_store,track)
            values=result['beats'] if op['kind']=='grid' else edits.cues(result['cue_fields']['source_cues'])
            if edits.digest(values)!=op['after']:raise WriteProofError('Saved prep readback differs from the intended component')
            writer = grid if op['kind'] == 'grid' else cue_store
            if wrote and isinstance(writer, (PilotCueStore, PilotGridStore)):
                result['native_acks'] = edit_acks(writer.root, Path(lib.source), lib.source_library_id,
                    before['request'], queue_id=op['id'], kind=op['kind'])
            confirm_tempo(getattr(self.tags, 'data_root', None), job, op)
            if result.get('beats') and (op['kind']=='grid' or track_analysis.grid_needs_sync(w._track_analysis_dir,tid,track.path,result['beats'])):
                w._prepare_grid_cache(tid)
                track_analysis.update_grid_source(w._track_analysis_dir,tid,track.path,result['beats'])
            return result
        def completed(worker):
            self.busy=False
            preparation = self._unapplied_preparations.pop(tid, None)
            if owned_capture is not None and (source_owner is None
                    or not self._source_job_current(source_owner)
                    or not grid_admission.capture_current(owned_capture)
                    or w.settings.get(edits.KEY) is not owned_capture.owned.queue):
                # Keep the original result/error for its original operation.
                # A replacement source/queue must never receive a stale save.
                self._last_source_result = (source_owner, worker.result, worker.error)
                if source_owner is not None:
                    self._source_attention[self._attention_key(source_owner)] = self._last_source_result
                return
            if worker.error:
                if source_owner is not None and not self._source_job_current(source_owner):
                    self._last_source_failure = (source_owner, worker.error)
                    return
                if owned_capture is not None and not grid_admission.capture_current(owned_capture):
                    self.errors[tid] = str(worker.error)
                    self._status('Prep source capture changed; original intention retained')
                    return
                self._fail(tid, worker.error)
                return
            result=worker.result
            if preparation is not None and (result.get('waiting') or result.get('permission_attention')):
                owner, prepared, _ = preparation
                self._unapplied_preparations[tid] = (owner, prepared, bool(result.get('permission_attention')))
            if result.get('permission_attention'):
                self.errors[tid] = 'Saved library changed; reload before retrying prep edits'
                self._status(self.errors[tid])
                self.schedule()
                return
            if result.get('waiting'):
                self._native_owner_not_before=time.monotonic()+2.0
                self.timer.start(2000);return
            current=self.job(tid)
            if not current or not current['operations'] or current['operations'][0]['id']!=head_id:
                self._fail(tid,'Prep queue changed while saving; intentions preserved');return
            if result.get('endpoint_refused'):
                if (self._source_job_current(source_owner) and edits.retryable_grid_endpoint(current)
                        and current['prepared'] == job['prepared']):
                    self._parked_endpoints[tid] = (source_owner, deepcopy(job['prepared']))
                    self._refresh_priority()
                    self.schedule()
                return
            latest=w.lib.tracks_by_id.get(tid) if w.lib else None
            if not latest or (str(w.lib.source),w.lib.source_library_id,latest.native_id,latest.source_uuid,str(latest.path))!=(str(lib.source),lib.source_library_id,track.native_id,track.source_uuid,str(track.path)):
                self._fail(tid,'Prep saved in the original library; intentions preserved for reconciliation');return
            native = {'native_acks': result.pop('native_acks')} if result.get('native_acks') else {}
            if (owned_capture is not None and source_owner is not None and job['version'] == 2
                    and self._owned_queue_capture() is not None
                    and 'upgrade' not in result):
                capture = self._owned_queue_capture()
                kind = 'prepared' if 'prepared' in result else 'completed'
                request = grid_admission.SourceAckRequest(capture, source_owner, op['id'], kind,
                    grid_admission._frozen(job['prepared']),
                    grid_admission._frozen(result['prepared']) if kind == 'prepared' else None,
                    tuple(operation['id'] for operation in current['operations']))
                self.busy = True

                def native_saved(_ack):
                    self.busy = False
                    self._refresh_priority()
                    if kind == 'prepared':
                        self._unapplied_preparations[tid] = (source_owner, deepcopy(result['prepared']), False)
                    else:
                        self.state_lane.acknowledge(job['id'], op['id'])
                        fresh = w.lib.tracks_by_id[tid]
                        w.lib.tracks_by_id[tid] = replace(fresh, bpm=f"{result['row']['BPM']/100:.2f}", **result['cue_fields'])
                        self.tags.lib = w.lib
                        self.refresh(tid, result, cue_only=op['kind'] == 'cue')
                        if not self.pending:
                            w.grid_controller.configure()
                            w._cache_library()
                    self.schedule()

                def native_failed(error):
                    self.busy = False
                    if not self._source_job_current(source_owner):
                        self._last_source_failure = (source_owner, error)
                        return
                    if getattr(error, 'durable', False):
                        # The retained failed lane row owns this exact error and
                        # StateCommit. Never encode an older GUI queue over it.
                        self.errors[tid] = str(error)
                        self._status('Prep was saved; reconciliation needs attention')
                        w._flash_status(str(error), 15)
                        return
                    if isinstance(error, StateChangedError):
                        self.errors[tid] = str(error)
                        self._status('Prep acknowledgment needs reconciliation')
                        return
                    # The native intention is already durable. Keep this
                    # transient failed ACK and exact observed owner for Retry;
                    # a generic full save would replace that custody.
                    self.errors[tid] = str(error)
                    self._status('Prep acknowledgment could not be saved; retry when storage is available')
                    w._flash_status(str(error), 15)
                self.state_lane.save_native(request, native_saved, native_failed, **native)
                return
            previous=self.pending;queue=list(previous)
            index=next(i for i,j in enumerate(queue) if j['track_id']==tid)
            current=dict(queue[index]);queue[index]=current
            if 'upgrade' in result:
                try:
                    upgraded=edits.upgrade_native(current,**result['upgrade'])
                except ValueError as exc:self._fail(tid,str(exc));return
                queue=[upgraded if j['track_id']==tid else j for j in queue]
            elif 'prepared' in result:current['prepared']=result['prepared']
            else:current['operations']=current['operations'][1:];current['prepared']=None
            queue=[j for j in queue if j['operations']]
            def saved():
                self.busy=False
                self._refresh_priority()
                if 'upgrade' in result:
                    self.errors.pop(tid,None);self.refresh(tid)
                elif 'prepared' not in result:
                    self.state_lane.acknowledge(job['id'],op['id'])
                    fresh=w.lib.tracks_by_id[tid]
                    w.lib.tracks_by_id[tid]=replace(fresh,bpm=f"{result['row']['BPM']/100:.2f}",**result['cue_fields'])
                    self.tags.lib=w.lib
                    self.refresh(tid,result,cue_only=op['kind']=='cue')
                    if not self.pending:w.grid_controller.configure();w._cache_library()
                self.schedule()
            if job['version']==2 and self.state_lane.enabled:
                self.busy=True
                def failed(error):
                    self.busy=False;self._fail(tid,str(error))
                self.state_lane.save(tid,queue,saved,failed,**native)
                return
            w.settings[edits.KEY]=queue
            try:
                if not w._save_state(**native):raise OSError('Prep saved state could not be confirmed locally')
            except (OSError,ValueError) as exc:
                w.settings[edits.KEY]=previous;self._fail(tid,str(exc));return
            saved()
        self.busy=True
        if not self.tags.run_prep_job(work, completed):
            self.busy = False
            self.timer.start(2000)
            return
        # Admission consumes the turn even if Qt later reports a launch failure.
        self._last_offered_job = selected['id']
        self._status('Updating beatgrid…' if operation_kind == 'grid' else 'Updating cue…')

    def retry(self, *, obsolete_version_only=False):
        if self.busy or self.admission_pending and not self.state_lane.blocked_on_failed_capture:return False
        if obsolete_version_only:
            reason = getattr(self.tags, 'cue_authority_reason', None)
            if not callable(reason) or reason():
                return False
            obsolete = 'This rekordbox version has no cue-write authority'
            lib = self.window.lib
            targets = {job['track_id'] for job in self.pending
                if (job['error'] == obsolete or self.errors.get(job['track_id']) == obsolete)
                and job['prepared'] is None and job['native_ready']
                and all(operation['kind'] == 'cue' for operation in job['operations'])
                and self._job_matches(job, lib, lib.tracks_by_id.get(job['track_id']))}
            if not targets:
                return False
        else:
            targets = {job['track_id'] for job in self.pending} | set(self.errors)
        return self._retry_targets(targets, obsolete_version_only=obsolete_version_only)

    def _retry_targets(self, targets, *, obsolete_version_only=False):
        if self.busy or self.admission_pending and not self.state_lane.blocked_on_failed_capture:
            return False
        if self.needs_reconciliation():
            if not obsolete_version_only:
                self.window._flash_status('Original prep result needs canonical reconciliation before retry', 15)
            return False
        if self.state_lane.failed:
            if not obsolete_version_only:
                self.state_lane.retry()
            return False
        queue = [{**job, 'error': ''} if job['track_id'] in targets else job for job in self.pending]
        def clear_errors():
            for tid in targets:
                self.errors.pop(tid, None)
                self._parked_endpoints.pop(tid, None)
            self._refresh_priority()
        if obsolete_version_only and queue == self.pending:
            clear_errors()
            self.schedule()
            return True
        if self.state_lane.enabled and self.pending and all(job['version']==2 for job in self.pending):
            self.busy=True
            def saved():
                clear_errors();self.busy=False;self.schedule()
            def failed(error):
                self.busy=False
                self.window._flash_status('Prep retry could not be saved: '+str(error),15)
            self.state_lane.save(next(job['track_id'] for job in queue if job['track_id'] in targets),
                                 queue,saved,failed)
            return True
        old=self.window.settings.get(edits.KEY,[]);self.window.settings[edits.KEY]=queue
        if not self.window._save_state():self.window.settings[edits.KEY]=old;return False
        clear_errors()
        self.schedule()
        return True

    def stop(self):
        self.closing = True
        self.timer.stop()
        self._grid_capture_wanted = None
        self._grid_selections.clear()
        self._grid_capture_tasks.drain()
        self.state_lane.timer.stop()
        self.state_lane._bulk_owner.drain()
        self.state_lane.grid_collections.restore()

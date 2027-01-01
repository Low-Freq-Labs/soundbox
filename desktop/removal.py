"""Selection-scoped Graveyard review and durable confirmed disposal."""
from copy import deepcopy
import json
import hashlib
import time
from pathlib import Path
from uuid import UUID,uuid4

from PySide6.QtCore import QObject,QTimer
from PySide6.QtWidgets import QMessageBox

from soundbox import shared_imports,rekordbox_removal_plan,rekordbox_db,native_identity,graveyard,graveyard_history,imports,analysis
from soundbox.rekordbox_removal_store import RemovalStore,load_authority,confirmation,_audio_regular
from soundbox.rekordbox_write import _regular,ConflictError,WriteProofError
from soundbox.state_repository import StateChangedError, VerificationChanged
from .native_permissions import capture_attention, attention_reason
from .devices import human
from .state_commit import save_verified_state
from .source_intent_admission import SourceIntentAdmission,SourceQueueAcknowledgement

KEY='graveyard_delete_intent'
DONE=graveyard.DISPOSAL_KEY
REVIEW='graveyard_delete_reviews'


def move_to_trash(path):
    from soundbox.mac_trash import move_confirmed
    # A deterministic destination survives process loss without asking macOS
    # for permission to enumerate the user's private Trash directory.
    return move_confirmed(path)


class RemovalController(QObject):
    def __init__(self,window,*,factory=None,review=None,collection_enabled=False,collection_loader=None):
        super().__init__(window);self.window=window;self.tags=window.tag_controller
        self.factory=factory;self.review=review or self.confirm;self.preparing=False;self.closing=False
        self._phase=''
        self._prepared_turn=None
        self._confirmation_error=''
        self._refused_ids={}
        self._refused_scope=None
        self._permission_attention = None
        # Native-only removal remains unavailable until its paired Restore path
        # has an independently established preservation contract.
        self.collection_enabled=collection_enabled is True
        self._default_collection_loader=lambda source:rekordbox_db.load_live(source,resolve_media_paths=False)
        self.collection_loader=collection_loader or self._default_collection_loader
        self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.setInterval(400)
        self.timer.timeout.connect(self.pump);self.tags.idle.connect(self.schedule)
        self.tags.changed.connect(self.schedule)
        self.admission=SourceIntentAdmission(self,REVIEW,self._admission_changed,
            current_owner=lambda:getattr(window,'removal_controller',self) is self,
            preserve_base_on_discard=True)
        self.ack=SourceQueueAcknowledgement(self,REVIEW)

    @property
    def admission_pending(self):
        return self.admission.pending or self.ack.pending or self._prepared_turn is not None

    @property
    def admission_error(self):return self.admission.error or self.ack.error or self._confirmation_error

    def flush_admission(self):
        if not self.ack.flush() or not self.admission.flush():return False
        checkpoint=getattr(self.window,'_removal_checkpoint',None)
        if checkpoint is not None and not checkpoint.flush():return False
        return not self._confirmation_error and self._prepared_turn is None

    def _matches_source(self,job):
        lib=self.window.lib
        return bool(lib and isinstance(job,dict)
            and (job.get('source'),job.get('library_id'))==(str(lib.source),lib.source_library_id))

    @property
    def pending_delete_ids(self):
        ids=set()
        queue=self.window.settings.get(REVIEW,[])
        if isinstance(queue,list):
            for job in queue:
                if self._matches_source(job) and job.get('approval') and not job.get('error'):
                    ids.update(job.get('ids',()))
        if not self.admission.error:
            for job in self.admission.staged:
                if self._matches_source(job) and job.get('approval'):ids.update(job.get('ids',()))
        ids.difference_update(self._current_refusals())
        job=self.window.settings.get(KEY)
        if self._matches_source(job):ids.update(job.get('ids',()))
        turn=self._prepared_turn
        if turn is not None and self._matches_source(turn['job']):
            ids.update(turn.get('selection_ids',turn['job']['ids']))
        return ids

    @property
    def pending_delete_errors(self):
        errors=dict(self._current_refusals())
        queue=self.window.settings.get(REVIEW,[])
        if isinstance(queue,list):
            for job in queue:
                if self._matches_source(job) and job.get('approval') and job.get('error'):
                    errors.update({tid:job['error'] for tid in job.get('ids',())})
        if self.admission.error:
            for job in self.admission.staged:
                if self._matches_source(job):errors.update({tid:self.admission.error for tid in job['ids']})
        return errors

    def _current_refusals(self):
        lib=self.window.lib
        scope=(str(lib.source),lib.source_library_id) if lib else None
        return self._refused_ids if self._refused_scope==scope else {}

    def _remember_refused(self,job,ids,message):
        scope=(job['source'],job['library_id'])
        if self._refused_scope!=scope:self._refused_ids={}
        self._refused_scope=scope
        self._refused_ids.update({tid:message for tid in ids})

    @property
    def footer_status_text(self):
        job=self.window.settings.get(KEY)
        if self._matches_source(job) and job.get('error'):return 'Delete needs attention — '+job['error']
        if self._confirmation_error:return 'Delete needs attention — '+self._confirmation_error
        if self.pending_delete_ids:return 'Deleting tracks…'
        if self.admission_error:return 'Delete selection NOT saved — '+self.admission_error
        return ''

    def _pending_changed(self):
        callback=getattr(self.window,'_removal_pending_changed',None)
        if callback is not None and not self.closing and not self.window._shutting_down:callback()
        self.refresh_feedback()

    def retry_admission(self):
        if self._confirmation_error and self._prepared_turn is not None:
            self._confirmation_error=''
            turn=self._prepared_turn
            if turn.get('native_result') is not None:
                return self._commit_approved_ack(turn['active_job'],turn['native_result'])
            if turn.get('confirmed'):
                self.pump(retry=True)
                return True
            return self._commit_approved_plan()
        accepted=self.ack.retry() if self.ack.error else self.admission.retry()
        if accepted:self._set_phase('Saving deletion selection…')
        else:self.status('Return to the original library to save its Delete selection')
        return accepted

    def discard_admission(self):
        if self._prepared_turn is not None:
            self.status('Keep the confirmed Delete and its recovery receipt; retry to finish')
            return False
        if self.ack.pending:
            self.status('Finish saving the existing Delete review before discarding another selection')
            return False
        accepted=self.admission.discard()
        if accepted:self._set_phase('Discarding unsaved Delete selection…')
        return accepted

    def _admission_changed(self,outcome):
        if outcome=='failed':
            self.status('Delete selection NOT saved — '+self.admission_error)
        elif outcome=='discarded':
            self.status('Unsaved Delete selection discarded')
        else:self._set_phase('Preparing deletion review…')
        self._pending_changed();self.schedule()

    def refresh_feedback(self):
        """Keep operation feedback visible across storage/selection refreshes."""
        w=self.window
        text=self.footer_status_text or self._phase
        if self.admission_error:text='Delete selection NOT saved — '+self.admission_error
        label=getattr(w,'_grave_storage',None)
        if text and label is not None:label.setText(text)
        button=getattr(w,'_grave_delete',None)
        if button is None:return
        if self.admission_error:
            turn=self._prepared_turn
            button.setText('Retry Delete')
            busy_turn=turn is not None and (turn.get('checkpoint_active') or turn.get('failure_active'))
            button.setEnabled(not self.admission.active and not self.ack.active and not busy_turn)
        elif self._phase or self.preparing or self.admission_pending:
            button.setText('Deleting tracks…' if self.pending_delete_ids else self._phase or 'Preparing deletion review…')
            button.setEnabled(False)
        else:
            confirmed=w.settings.get(KEY)
            if self._matches_source(confirmed) and confirmed.get('error'):
                button.setText('Retry Delete')
                button.setEnabled(True)
                return
            button.setText('Delete from Collection and disk…')
            grave=getattr(w,'_grave',None)
            button.setEnabled(bool(grave is not None and grave.selectedItems()))

    def _set_phase(self,text):
        self._phase=text
        self.refresh_feedback()
        self.window._flash_status(self.footer_status_text or text,12)

    def _clear_phase(self):
        self._phase=''
        grave=getattr(self.window,'_grave',None)
        if grave is not None:self.window.graveyard_controller.selection_changed()
        self.refresh_feedback()

    def schedule(self,*_args,prior_waiting=False):
        pending=self.window.settings.get(REVIEW,[])
        confirmed=self.window.settings.get(KEY)
        valid=isinstance(pending,list) and all(isinstance(j,dict) for j in pending)
        lib=self.window.lib
        matches=lambda j:bool(lib and j.get('source')==str(lib.source) and j.get('library_id')==lib.source_library_id)
        self.tags.foreground_waiting=bool(not self.closing and valid and
            (self.admission_pending or any(not j.get('error') and matches(j) for j in pending)
             or isinstance(confirmed,dict) and not confirmed.get('error') and matches(confirmed)))
        if not self.closing and (pending or confirmed or self.admission_pending):
            turn=self._prepared_turn
            own_turn=turn is not None and self.tags.removal_turn_ready(turn['token'])
            blocked=(self.preparing or self.tags.source_job_owned and not own_turn
                or self.admission.pending or self.ack.pending
                or turn is not None and (turn.get('checkpoint_active') or turn.get('failure_active')))
            delay=400 if blocked or prior_waiting else 0
            if not self.timer.isActive() or self.timer.remainingTime()>delay:self.timer.start(delay)
        self.refresh_feedback()

    def store(self,lib):
        if self.factory:return self.factory(lib)
        authority=load_authority(self.tags.data_root/'rekordbox-removal-authority.json',lib.source,lib.source_library_id)
        if authority is None:raise RuntimeError('Collection deletion awaits its separate native acceptance')
        return RemovalStore(authority,self.tags.data_root,trash=move_to_trash)

    def _with_ack(self, store, job, result):
        if self.factory is None:
            ticket = store.acknowledgement(job, result)
            if ticket is not None:
                return {**result, 'native_acks': (ticket,)}
        return result

    def _readback(self,baseline):
        """Complete fresh inventory on the source worker, without media repair."""
        library=(self.tags.readback_library(baseline) if self.collection_loader is self._default_collection_loader
                 else self.collection_loader(Path(baseline.source)))
        if (library.source_kind!='rekordbox-db'
                or (str(library.source),library.source_library_id)!=(str(baseline.source),baseline.source_library_id)):
            raise RuntimeError('Removal readback belongs to another library; keep its acknowledgement for retry')
        return library

    def status(self,text):
        self._clear_phase()
        self.window._flash_status(text,12)

    def _queue_review(self,job):
        w=self.window;queue=w.settings.get(REVIEW,[])
        if (not isinstance(queue,list) or len(queue)+len(self.admission.staged)>=256
                or any(not isinstance(row,dict) for row in queue)):
            self.status('The saved Delete queue needs attention');return False
        matches=lambda row:(row.get('ids')==job['ids'] and row.get('source')==job['source']
            and row.get('library_id')==job['library_id'] and row.get('native_only',False)==job.get('native_only',False)
            and row.get('entries')==job.get('entries') and row.get('approval')==job.get('approval'))
        if any(matches(row) for row in self.admission.staged):return True
        existing=next((row for row in queue if matches(row)),None)
        if existing is not None:
            if existing.get('error'):
                desired=[{**row,'error':''} if row is existing else row for row in queue]
                accepted=self.ack.start(queue,desired,
                    lambda:self._admission_changed('saved'),
                    lambda _error:self._admission_changed('failed'))
            else:accepted=True
        else:accepted=self.admission.stage(job)
        if accepted:
            self._set_phase('Saving deletion selection…' if self.admission_pending else 'Preparing deletion review…')
            self.schedule()
            self._pending_changed()
        else:self.status('Finish the pending Delete selection before adding another')
        return accepted

    def capture_collection(self,ids):
        captured=rekordbox_removal_plan.collection_selection(self.window.lib,ids)
        row_for=getattr(self.window,'_row_for',None)
        if row_for:
            fields={'title','artist','album','genre','bpm','key','time','format','size','location',
                    'sampleRate','bitDepth','bitrate','rating','year','comments','playCount','dateCreated'}
            for entry in captured['entries']:
                row=row_for(self.window.lib.tracks_by_id[entry['id']])
                entry['display']={key:value for key,value in row.items() if key in fields}
        return captured

    def _collection_current(self,captured):
        try:
            if not isinstance(captured,dict) or set(captured)!={'source','library_id','entries'}:return False
            fresh=rekordbox_removal_plan.collection_selection(self.window.lib,[entry['id'] for entry in captured['entries']])
            def pins(value):
                return {**value,'entries':[{key:entry[key] for key in ('id','native_id','native','path','local_path')}
                                          for entry in value['entries']]}
            return pins(fresh)==pins(captured)
        except (ValueError,KeyError,TypeError,RuntimeError):return False

    def request_collection(self,captured):
        """Queue a bound native-only review; production cutover stays disabled."""
        if not self.collection_enabled:
            self.status('Native Collection removal is waiting for its verified Restore path');return False
        if not self._collection_current(captured):
            self.status('The Collection selection changed; select the songs again');return False
        ids=[entry['id'] for entry in captured['entries']]
        reason=self.reason(ids)
        if reason:self.status(reason);return False
        return self._queue_review(dict(id=str(uuid4()),source=captured['source'],library_id=captured['library_id'],
            ids=ids,entries=deepcopy(captured['entries']),native_only=True,error=''))

    @staticmethod
    def _retain_collection_history(plan,data_root,area):
        from soundbox import graveyard
        from .graveyard import _retain_archive
        path=graveyard.archive_path(data_root,plan['authority']['database'],plan['authority']['library_id'])
        remembered={};archive_before=None
        if path.exists() or path.is_symlink():
            archive_before,saved=graveyard_history.read(path)
            if (saved.get('format'),saved.get('source'),saved.get('library_id'))!=(graveyard.RECOVERED_FORMAT,
                    plan['authority']['database'],plan['authority']['library_id']):raise ValueError('Graveyard history belongs to another source')
            remembered=saved['tracks']
        for local,row in plan['history'].items():
            prior=remembered.get(local)
            if prior and (prior['id'],prior['uuid'])!=(row['id'],row['uuid']):
                raise ValueError('Historical Collection identity changed; its original record is preserved')
            remembered[local]=row
        _retain_archive(area,path.relative_to(data_root),
            dict(format=graveyard.RECOVERED_FORMAT,source=plan['authority']['database'],
                 library_id=plan['authority']['library_id'],tracks=remembered),expected_bytes=archive_before)

    @staticmethod
    def _collection_readback(store,plan,job,loader,data_root,area,baseline):
        library=loader(Path(job['source']))
        selected=[entry['native_id'] for entry in plan['selections']]
        # The native reader keys raw source records by native ID, before local
        # import projection. Check only this bounded selected set in the worker.
        if (library.source_kind!='rekordbox-db'
                or (str(library.source),library.source_library_id)!=(job['source'],job['library_id'])
                or (str(baseline.source),baseline.source_library_id)!=(job['source'],job['library_id'])
                or any(library.tracks_by_id.get(native_id) is not None for native_id in selected)):
            raise RuntimeError('Native Collection readback still contains a selected identity')
        # Reuse only already-known lexical/canonical distinctions. Re-resolving
        # every surviving audio path is unnecessary for a DB-only removal.
        for local,uri,raw in native_identity.canonical_path_updates(library,baseline):
            track=library.tracks_by_id[local]
            track.location_uri=uri;track.source_native_path=raw
        receipt=store.verify_removed(job['folder'],job['sha256'],job['selection_sha256'])
        RemovalController._retain_collection_history(plan,data_root,area)
        return {**receipt,'library':library,'absent_native_ids':selected}

    def reason(self,ids,*,check_permission=True):
        w=self.window;ids=set(ids)
        attention = attention_reason(w, self._permission_attention)
        if attention:
            return attention
        if not w.lib or w.lib.source_kind!='rekordbox-db' or not self.tags.verified:return 'Load the verified rekordbox library first'
        if w._state_maintenance or not w._state_repository.writable:return 'Library state is not writable'
        if self.closing or w._shutting_down:return 'Finishing library work…'
        if check_permission and self.factory is None and load_authority(self.tags.data_root/'rekordbox-removal-authority.json',
                                                   w.lib.source, w.lib.source_library_id) is None:
            reason = self.tags.native_permission_reason('removal')
            if reason:
                return reason
        _waiting,error=self._selected_prior_work(ids)
        if error:return 'A selected song has a save error; resolve it before deleting — '+error
        return ''

    def independent_targets(self, targets):
        """Only queued reviews can yield to unrelated analysis."""
        from unicodedata import normalize
        from .source_jobs import conversion_paths
        w = self.window
        if (not targets or w.lib is None or self.preparing or self.admission_pending
                or w.settings.get(KEY) is not None):
            return False
        reviews = w.settings.get(REVIEW, [])
        if not isinstance(reviews, list) or not all(isinstance(row, dict) for row in reviews):
            return False
        selected = set()
        for row in reviews:
            if not self._matches_source(row) or row.get('error'):
                continue
            ids = row.get('ids')
            if not isinstance(ids, list) or not ids or not all(isinstance(tid, str) for tid in ids):
                return False
            selected.update(ids)
        if not selected or selected.intersection(targets):
            return False

        def identities(ids):
            result = set()
            for tid in ids:
                track = w.lib.tracks_by_id.get(tid)
                if track is None or tid in w.lib.source_binding_issues:
                    return None
                if track.native_id:
                    result.add(('id', track.native_id))
                if track.source_uuid:
                    result.add(('uuid', track.source_uuid))
                # A scheduling hint only. Native owners still verify actual
                # files in the worker, including aliases and source changes.
                for path in (track.path, track.native_path):
                    if not path.is_absolute() or '..' in path.parts or not path.name:
                        return None
                    for candidate in conversion_paths(path):
                        result.add(('path', normalize('NFD', candidate).casefold()))
            return result

        reserved = identities(selected)
        requested = identities(targets)
        return bool(reserved and requested and reserved.isdisjoint(requested))

    def _selected_prior_work(self,ids):
        """Earlier selected edits drain; later edits on other songs never veto."""
        w=self.window;lib=w.lib;ids=set(ids)
        if lib is None:return False,''
        scope=(str(lib.source),lib.source_library_id)
        waiting=False
        tags_lib=getattr(self.tags,'lib',None)
        if tags_lib is not None and (str(tags_lib.source),tags_lib.source_library_id)==scope:
            if any(row.track_id in ids for row in getattr(self.tags,'_cue_queue',())):waiting=True
        grid=getattr(w,'grid_controller',None)
        if getattr(grid,'_identity',None)==scope:
            if any(row.track_id in ids for row in getattr(grid,'_queue',())):waiting=True
            for tid,error in getattr(grid,'_errors',{}).items():
                if tid in ids:return True,str(error)
        for key,field in (('pending_prep_edits','track_id'),('pending_metadata_edits','local_id')):
            for job in w.settings.get(key,[]):
                if isinstance(job,dict) and (job.get('source'),job.get('library_id'))==scope and job.get(field) in ids:
                    if job.get('error'):return True,str(job['error'])
                    waiting=True
        lane=getattr(getattr(w,'prep_controller',None),'state_lane',None)
        def selected_command(row):
            if row.get('tid') not in ids:return False
            if row.get('kind')=='fast':
                owner=row['request'].job_owner
                return (owner.source,owner.library_id)==scope and owner.repository is w._state_repository
            binding=row.get('binding')
            return bool(binding and binding[:2]==scope and row.get('repository') is w._state_repository)
        if lane is not None:
            if any(selected_command(row) for row in lane.queue):waiting=True
            for row,error in lane.failed:
                if selected_command(row):return True,str(error)
        metadata=getattr(w,'metadata_controller',None)
        admission=getattr(metadata,'admission',None)
        if admission is not None:
            selected=[gesture for gesture in admission.staged
                if gesture.binding[0] in ids and (gesture.source[0],gesture.source[2])==scope]
            if selected:
                if admission.error:return True,admission.error
                waiting=True
        dirty=getattr(metadata,'_derived_dirty',{})
        if isinstance(dirty,dict) and ids.intersection(dirty):waiting=True
        # A not-yet-built global alias/migration cannot prove that a selected
        # title/artist is absent. Its established owner must finish first.
        from soundbox import alias_intents,source_truth
        for key in (alias_intents.NEXT,source_truth.MIGRATION):
            descriptor=w.settings.get(key)
            if not isinstance(descriptor,dict):continue
            selected_scope=descriptor.get('scope',{})
            if not isinstance(selected_scope,dict) or (selected_scope.get('source'),selected_scope.get('library_id'))!=scope:
                continue
            if descriptor.get('format')=='soundbox-source-truth-building-v1' or descriptor.get('state')=='building':
                if descriptor.get('error'):return True,str(descriptor['error'])
                waiting=True
                continue
            targets_key=alias_intents.TARGETS if key==alias_intents.NEXT else source_truth.TARGETS
            if key==alias_intents.NEXT:descriptor=descriptor.get('plan',{})
            targets=w.settings.get(targets_key,{})
            if not isinstance(descriptor,dict) or not isinstance(targets,dict):
                return True,'Saved metadata planning needs reconciliation'
            order=descriptor.get('order',())
            cursor=descriptor.get('cursor',0)
            unresolved=descriptor.get('unresolved',())
            if (not isinstance(order,(list,tuple)) or type(cursor) is not int or not 0<=cursor<=len(order)
                    or not isinstance(unresolved,(list,tuple))):
                return True,'Saved metadata planning needs reconciliation'
            remaining=(*order[cursor:],*unresolved)
            for identity in remaining:
                target=targets.get(identity,{})
                if isinstance(target,dict) and target.get('local_id') in ids:
                    if descriptor.get('error'):return True,str(descriptor['error'])
                    waiting=True
                    break
        return waiting,''

    def _approval_current(self,context,approval):
        w=self.window;repository=w._state_repository
        if (self.closing or w._shutting_down or w._state_maintenance
                or repository is not context[0] or (repository.generation,repository.area.generation)!=context[1:]
                or not self._matches_source(approval)):
            return False
        try:
            entries={row['id']:dict(native_id=row['native_id'],native=dict(uuid=row['uuid'],active=row['native_active']),
                path=row['native_path'],canonical=row['path'],exists=row['exists'],epoch=row['epoch'],size=row['size'],
                display=row['display']) for row in approval['selections']}
            return rekordbox_removal_plan.selection_approval(w.lib,
                [row['id'] for row in approval['selections']],entries)==approval
        except (ValueError,TypeError,KeyError,WriteProofError):return False

    def request(self):
        """Capture now; native preparation awaits the worker's durable admission."""
        w=self.window
        if self.admission_error:
            self.status('An earlier Delete selection needs attention; use its Retry or Discard action')
            return
        queued=w.settings.get(REVIEW,[])
        approved_waiting=isinstance(queued,list) and any(self._matches_source(row)
            and row.get('approval') and not row.get('error') for row in queued)
        if self.admission_pending or self._prepared_turn is not None or approved_waiting:
            self._set_phase('Deleting tracks…');return
        from .settings_page import _GRAVE_ROLE
        ids=list(dict.fromkeys(data[1] for item in w._grave.selectedItems() if (data:=item.data(0,_GRAVE_ROLE))))
        prior=w.settings.get(KEY)
        if self._matches_source(prior):
            if prior.get('error'):self.status('An earlier Delete needs attention; use Retry Delete to finish its original selection')
            return
        if not ids and prior:ids=prior['ids']
        if not ids:return
        reason=self.reason(ids,check_permission=False)
        if reason:self.status(reason);return
        try:
            entries={tid:{**w.graveyard_controller.entries.get(tid,{}),
                'display':w.graveyard_controller.info(tid)} for tid in ids}
            approval=rekordbox_removal_plan.selection_approval(w.lib,ids,entries)
        except (ValueError,TypeError,KeyError,WriteProofError) as exc:
            self.status(str(exc));return
        repository=w._state_repository;context=(repository,repository.generation,repository.area.generation)
        self.tags.admission_paused=True
        try:accepted=self.review(dict(selection_approval=approval),
            [row['id'] for row in approval['selections'] if not row['resolved']])
        finally:self.tags.admission_paused=False
        if not accepted:return
        if not self._approval_current(context,approval):
            self.status('The approved Delete selection changed; nothing was queued');return
        for tid in ids:self._refused_ids.pop(tid,None)
        self._queue_review(dict(id=str(uuid4()),source=str(w.lib.source),
            library_id=w.lib.source_library_id,ids=ids,error='',approval=approval))

    def button_clicked(self):
        """The existing button's explicit Retry label owns its saved selection."""
        if self.admission_error:
            self.retry_admission()
            return
        prior=self.window.settings.get(KEY)
        if self._matches_source(prior) and prior.get('error'):
            self.pump(retry=True)
            return
        self.request()

    def _review_done(self,identity):
        w=self.window;previous=deepcopy(w.settings.get(REVIEW,[]))
        w.settings[REVIEW]=[j for j in previous if j['id']!=identity]
        if not w._save_state():w.settings[REVIEW]=previous;return False
        self.schedule();return True

    def _approved_review_failed(self,job,message):
        """Preparation has made no physical change; restore these rows honestly."""
        w=self.window;before=w.settings.get(REVIEW,[])
        self._remember_refused(job,job['ids'],message)
        desired=[{**row,'error':message} if row.get('id')==job['id'] else row for row in before]
        self._pending_changed()
        def saved():
            self.status('Delete needs attention — '+message)
            self.window.graveyard_controller.prepare_library()
            self._pending_changed();self.schedule()
        def failed(error):
            self.status('Delete selection error could not be saved — '+str(error))
            self._pending_changed()
        self.ack.start(before,desired,saved,failed)

    def _turn_current(self,turn):
        w=self.window;repository=w._state_repository
        return bool(self._prepared_turn is turn and not self.closing and not w._shutting_down
            and not w._state_maintenance and repository is turn['repository']
            and (repository.generation,repository.area.generation)==turn['epoch']
            and self._matches_source(turn['job']))

    def _commit_approved_plan(self):
        turn=self._prepared_turn
        if turn is None or turn['checkpoint_active']:return False
        if turn['result'].get('empty'):return self._commit_approved_dismissal()
        if not self._turn_current(turn):
            self._confirmation_error='The prepared Delete belongs to its original library; retain it for reconciliation'
            self.status(self._confirmation_error);return False
        w=self.window;job=turn['job'];result=turn['result'];plan=result['plan']
        intent=dict(folder=result['folder'],sha256=result['sha256'],selection_sha256=confirmation(plan),
            source=job['source'],library_id=job['library_id'],ids=[row['id'] for row in plan['selections']],error='')
        turn['checkpoint_active']=True
        self._set_phase('Saving deletion confirmation…')
        def committed():
            turn['checkpoint_active']=False;turn['confirmed']=True
            self._confirmation_error=''
            self._pause_selected_analysis(intent['ids'])
            self._set_phase('Deleting tracks…');self._pending_changed();self.schedule()
        def failed(error):
            turn['checkpoint_active']=False
            self._confirmation_error=str(error)
            self.status('Delete confirmation needs attention — '+str(error));self._pending_changed()
        try:
            accepted=w._commit_removal_confirmation(result['before_library'],job,intent,committed,failed,
                current=lambda:self._turn_current(turn))
        except (OSError,ValueError,TypeError) as error:
            failed(error);return True
        if not accepted:
            turn['checkpoint_active']=False;self.schedule()
        return accepted

    def _commit_approved_dismissal(self):
        turn=self._prepared_turn
        if turn is None or turn['checkpoint_active']:return False
        if not self._turn_current(turn):
            self._confirmation_error='Return to the original library to finish its stale-entry removal'
            self.status(self._confirmation_error);return False
        result=turn['result'];turn['checkpoint_active']=True
        self._set_phase('Saving stale-entry removal…')
        def committed():
            turn['checkpoint_active']=False;w=self.window
            removed={row['id'] for row in result['dismiss']}
            for tid in set(turn['job']['ids'])-removed:
                self._remember_refused(turn['job'],(tid,),'No approved file identity; this entry was kept')
            if not self.closing and not w._shutting_down:
                if not w._publish_removal_library(result['library']):
                    self._confirmation_error='Stale-entry removal is saved; its view needs reconciliation'
                    self.status(self._confirmation_error);return False
                w._refresh_graveyard()
            self._release_turn();self._pending_changed();self.schedule()
            self.status(f'Removed {len(removed)} stale Graveyard entries; no audio files were deleted')
            return True
        def failed(error):
            turn['checkpoint_active']=False;self._confirmation_error=str(error)
            self.status('Stale-entry removal needs attention — '+str(error));self._pending_changed()
        try:
            accepted=self.window._commit_removal_dismissal(turn['job'],result,committed,failed,
                current=lambda:self._turn_current(turn))
        except (OSError,ValueError,TypeError) as error:
            failed(error);return True
        if not accepted:
            turn['checkpoint_active']=False;self.schedule()
        return accepted

    def _release_turn(self):
        turn=self._prepared_turn;self._prepared_turn=None;self._confirmation_error=''
        if turn is not None:self.tags.release_source_ack(turn['token'])

    def _commit_approved_ack(self,job,result):
        turn=self._prepared_turn
        if turn is None or turn['checkpoint_active']:return False
        turn['active_job']=job;turn['native_result']=result;turn['checkpoint_active']=True
        self._set_phase('Saving deletion receipt…')
        def committed():
            turn['checkpoint_active']=False;turn['ack_saved']=True
            w=self.window;library=result['library']
            if w.player_bar.current_track() in job['ids']:w.player_bar.stop()
            w.graveyard_controller.entries={tid:entry for tid,entry in w.graveyard_controller.entries.items()
                if tid not in job['ids']}
            if not self.closing and not w._shutting_down:
                if not w._publish_removal_library(library):
                    self._confirmation_error='Deletion is saved; its view needs reconciliation'
                    self.status(self._confirmation_error);return False
                plan=result['prepared_plan'];message=f"Removed {len(job['ids'])} tracks"
                if plan['audio']:message+=' — files are in Trash'
                kept=len(plan.get('retained',[]))
                if kept:message+=f"; kept {kept} shared file{'s' if kept!=1 else ''}"
                w._after_track_edit(message,persist=False,refresh_devices=False)
            self._release_turn();self._clear_phase();self._pending_changed();self.schedule()
            return True
        def failed(error):
            turn['checkpoint_active']=False;self._confirmation_error=str(error)
            self.status('Delete receipt needs attention — '+str(error));self._pending_changed()
        try:
            options = {'native_acks': result['native_acks']} if 'native_acks' in result else {}
            accepted=self.window._commit_removal_ack(job,result,committed,failed,
                current=lambda:self._turn_current(turn) and (self._retains(job) or turn.get('ack_saved',False)),
                **options)
        except (OSError,ValueError,TypeError) as error:
            failed(error);return True
        if not accepted:
            turn['checkpoint_active']=False;self.schedule()
        return accepted

    def _prepare_review(self,job):
        w=self.window;ids=job['ids'];lib=w.lib;native_only=job.get('native_only',False)
        approval=job.get('approval')
        if (str(lib.source),lib.source_library_id)!=(job['source'],job['library_id']):
            self.status('Delete belongs to the original library; switch back to review it');return
        if native_only and not self._collection_current(dict(source=job['source'],library_id=job['library_id'],entries=job['entries'])):
            self.status('The original Collection selection changed; its removal stays queued');return
        if not native_only and not set(ids)<=w.graveyard_controller.ids():
            self._review_done(job['id']);self.status('The Graveyard selection changed; nothing was deleted');return
        waiting,error=self._selected_prior_work(ids)
        if error:
            if approval is not None:self._approved_review_failed(job,error)
            else:self.status('A selected song has a save error — '+error)
            return
        if waiting:
            self.schedule(prior_waiting=True);return
        if any(any(t['id'] in ids for t in j['tracks']) for j in w.settings.get('shared_import_jobs',[])):
            self.schedule();return
        entries=({entry['id']:deepcopy(entry) for entry in job['entries']} if native_only else
                 {tid:deepcopy(w.graveyard_controller.entries[tid]) for tid in ids if tid in w.graveyard_controller.entries})
        if approval is not None:
            entries={row['id']:dict(id=row['id'],native_id=row['native_id'],
                native=dict(uuid=row['uuid'],active=row['native_active']),path=row['native_path'],
                canonical=row['path'],exists=row['exists'],epoch=row['epoch'],size=row['size'],display=row['display'])
                for row in approval['selections'] if row['resolved']}
            if entries:
                entries.update({row['id']:dict(id=row['id'],native_id=row['native_id'],path='')
                    for row in approval['selections'] if not row['resolved']})
        imported={} if native_only else deepcopy(w.imported)
        bindings=[] if native_only else deepcopy(w.settings.get(shared_imports.BINDINGS,[]))
        prior=deepcopy(w.settings.get(KEY))
        area=w._state_repository.area;data_root=self.tags.data_root;loader=self.collection_loader
        if prior and (set(prior['ids']) != set(ids) or prior.get('native_only', False) != native_only
                      or (prior['source'], prior['library_id']) != (job['source'], job['library_id'])):
            self.status('Finish the existing removal before replacing its confirmation')
            return
        prepared_store=None
        permission = None
        if self.factory is None and self.tags.native_permission_intent_required(lib, 'removal'):
            index = next(index for index, row in enumerate(w.settings[REVIEW]) if row['id'] == job['id'])
            permission = self.tags.capture_native_permission_intent(
                lib, ('removal',), {('settings', REVIEW, index): job})
        def work():
            nonlocal prepared_store
            if permission is not None:
                try:
                    permission()
                except VerificationChanged:
                    return dict(permission_recheck=True)
                except StateChangedError as exc:
                    return dict(permission_attention=str(exc))
            self.tags._recover_pending(lib)
            absent=set(ids)-entries.keys()
            if absent:
                from soundbox import graveyard
                remembered={};archive=graveyard.archive_path(self.tags.data_root,lib.source,lib.source_library_id)
                if archive.exists() or archive.is_symlink():
                    _,body=graveyard_history.read(archive)
                    if (body.get('format')!=graveyard.RECOVERED_FORMAT or body.get('source')!=str(lib.source)
                            or body.get('library_id')!=lib.source_library_id):raise ValueError('Graveyard identity archive belongs to another library')
                    remembered=body['tracks']
                entries.update(graveyard.catalog(lib.source,lib.source_library_id,absent,imported=imported,
                    bindings=bindings,remembered=remembered))
            selected=[entries.get(tid,dict(id=tid,path='')) for tid in ids]
            skipped=[e['id'] for e in selected if not e.get('path') or not e.get('display')]
            if approval is not None:
                allowed={row['id'] for row in approval['selections'] if row['resolved']}
                skipped=list(dict.fromkeys([*skipped,*(tid for tid in ids if tid not in allowed)]))
            dismiss=[e for e in selected if e['id'] in skipped and e.get('native_absent')
                     and e.get('proof',{}).get('kind')=='native-absent-snapshot']
            selected=[e for e in selected if e['id'] not in skipped]
            if not selected:
                return dict(empty=True,skipped=skipped,dismiss=dismiss,
                            library=self._readback(lib) if dismiss else None,approved_delete=approval is not None)
            if approval is not None:
                for approved in approval['selections']:
                    if not approved['resolved']:continue
                    try:physical=analysis.identity(_audio_regular(Path(approved['path'])))
                    except FileNotFoundError:physical=None
                    expected=approved['epoch'] if approved['exists'] else None
                    if physical!=expected:
                        raise ConflictError('An approved file changed or appeared; refresh the Graveyard before Delete')
            store=self.store(lib);prepared_store=store
            old_ticket = None
            if prior:
                try:
                    saved = store.completed(prior['folder'], prior['sha256'], prior['selection_sha256'])
                except ConflictError:
                    saved = None
                    if self.factory is None:
                        old_ticket = store.acknowledgement(prior, renewed=True)
                if saved:
                    if native_only:
                        plan=json.loads((Path(prior['folder'])/'plan.json').read_bytes())
                        result = self._collection_readback(store, plan, prior, loader, data_root, area, lib)
                    else:
                        result = {**saved, 'library': self._readback(lib)}
                    return dict(completed=self._with_ack(store, prior, result))
                if self.factory is None and (approval is not None or old_ticket is None):
                    raise ConflictError('Existing removal confirmation needs reconciliation')
            prepared=store.prepare(selected,native_only=True) if native_only else store.prepare(selected)
            if old_ticket is not None:
                prepared['native_acks'] = (old_ticket,)
            if approval is not None:rekordbox_removal_plan.verify_approved_plan(approval,prepared['plan'])
            return {**prepared,'skipped':skipped,'before_library':self._readback(lib) if not native_only else None}
        def finished(worker):
            self.preparing=False
            if not worker.error and worker.result.get('permission_recheck'):
                self.schedule()
                return
            if not worker.error and worker.result.get('permission_attention'):
                self._permission_attention = capture_attention(w, worker.result['permission_attention'])
                self.timer.stop()
                self.status(worker.result['permission_attention'])
                return
            if worker.error:
                if approval is not None:
                    self._approved_review_failed(job,worker.error)
                    return
                self._set_phase('Saving deletion review error…')
                for current in w.settings.get(REVIEW,[]):
                    if current['id']==job['id']:current['error']=worker.error
                w._save_state();self.schedule();self.status(worker.error);return
            result=worker.result
            if result.get('empty'):
                if approval is not None:
                    if result.get('dismiss'):
                        self._prepared_turn=dict(job=deepcopy(job),result=result,library=lib,
                            repository=w._state_repository,
                            epoch=(w._state_repository.generation,w._state_repository.area.generation),
                            token=object(),confirmed=False,checkpoint_active=False,
                            selection_ids=[row['id'] for row in result['dismiss']])
                        self.tags.reserve_source_ack(self._prepared_turn['token'])
                        self._commit_approved_dismissal()
                    else:self._approved_review_failed(job,'No approved file paths or verified stale entries; nothing was deleted')
                    return
                if result.get('dismiss'):
                    self._dismiss_unresolved(job,lib,result)
                else:
                    self._review_done(job['id']);self.status('These entries have no verified file paths; nothing was deleted')
                return
            if result.get('completed'):
                self._review_done(job['id']);self.acknowledge(prior,result['completed']);return
            if self.closing or w._shutting_down:return
            if not w.lib or (str(w.lib.source),w.lib.source_library_id)!=(str(lib.source),lib.source_library_id):
                self.status('The library changed; Delete stays queued for its original library');return
            if native_only and not self._collection_current(dict(source=job['source'],library_id=job['library_id'],entries=job['entries'])):
                self.status('The original Collection selection changed; its removal stays queued');return
            if not native_only and not set(ids)<=w.graveyard_controller.ids():
                self._review_done(job['id']);self.status('The Graveyard selection changed; nothing was deleted');return
            if approval is not None:
                self._prepared_turn=dict(job=deepcopy(job),result=result,library=lib,
                    repository=w._state_repository,
                    epoch=(w._state_repository.generation,w._state_repository.area.generation),
                    token=object(),confirmed=False,checkpoint_active=False,
                    selection_ids=[row['id'] for row in result['plan']['selections']])
                self.tags.reserve_source_ack(self._prepared_turn['token'])
                self._remember_refused(job,result['skipped'],'No approved file identity; this entry was kept')
                self._commit_approved_plan()
                return
            self.tags.admission_paused=True
            self._set_phase('Review deletion confirmation…')
            try:accepted=self.review(result,result['skipped'])
            finally:self.tags.admission_paused=False
            if not accepted:
                self._set_phase('Cancelling deletion review…')
                self._review_done(job['id'])
                def clean():return prepared_store.discard_unstarted(result['folder'],result['sha256'])
                def cleaned(task):
                    if task.error:self.status('Cancelled; review backup retained — '+task.error)
                    else:self.status('Delete cancelled')
                self.tags.run_removal_job(clean,cleaned)
                return
            self._set_phase('Saving deletion confirmation…')
            before=deepcopy(w.settings)
            w.settings[KEY]=dict(folder=result['folder'],sha256=result['sha256'],selection_sha256=confirmation(result['plan']),
                source=str(lib.source),library_id=lib.source_library_id,ids=[e['id'] for e in result['plan']['selections']],error='')
            if native_only:w.settings[KEY]['native_only']=True
            w.settings[REVIEW]=[j for j in w.settings.get(REVIEW,[]) if j['id']!=job['id']]
            try:
                options = {'native_acks': result['native_acks']} if 'native_acks' in result else {}
                if native_only:saved=w._save_state(**options)
                else:
                    observed=shared_imports.project(result['before_library'],w.settings.get(shared_imports.BINDINGS,[]),unavailable={})
                    imports.inject(observed,w.imported,repair_missing=False)
                    saved=w._accept_source_curation(observed,verified=True,force_save=True,**options)
            except (OSError,ValueError,TypeError) as exc:
                self.status('The confirmed source identity needs reconciliation — '+str(exc));saved=False
            if not saved:
                w.settings.clear();w.settings.update(before);self.status('Delete was not started because its confirmation could not be saved');return
            self._pause_selected_analysis(w.settings[KEY]['ids'])
            self._set_phase('Deletion confirmed; waiting for library work…')
            self.schedule()
        self.preparing=True
        self._set_phase('Preparing deletion review…')
        if not self.tags.run_removal_job(work,finished):self.preparing=False;self.schedule()

    def _pause_selected_analysis(self,ids):
        w=self.window;ids=set(ids);worker=getattr(w,'_analysis_worker',None)
        from .source_jobs import scope
        if (worker is not None and scope(getattr(worker,'library',w.lib))==scope(w.lib)
                and any(t.track_id in ids for t in worker.tracks)):worker.cancel()
        w._analysis_queue=[item for item in getattr(w,'_analysis_queue',[])
            if scope(item[0])!=scope(w.lib) or item[1].track_id not in ids]

    def _dismiss_unresolved(self,job,lib,result):
        w=self.window
        if (self.closing or w._shutting_down or not w.lib
                or (str(w.lib.source),w.lib.source_library_id)!=(str(lib.source),lib.source_library_id)
                or not set(job['ids'])<=w.graveyard_controller.ids()):return
        library=result.get('library')
        if (library is None or library.source_kind!='rekordbox-db'
                or (str(library.source),library.source_library_id)!=(str(lib.source),lib.source_library_id)):
            self.status('Refresh the original library before saving stale-entry history');return
        self.tags.admission_paused=True
        try:accepted=self.review(result,result['skipped'])
        finally:self.tags.admission_paused=False
        if not accepted:self._review_done(job['id']);return
        if (self.closing or w._shutting_down or w._state_maintenance or not w.lib
                or (str(w.lib.source),w.lib.source_library_id)!=(str(lib.source),lib.source_library_id)
                or not set(job['ids'])<=w.graveyard_controller.ids()):return
        previous=dict(w.settings);done=w.settings.get(DONE,{})
        try:
            for entry in result['dismiss']:
                done=graveyard.remember_disposal(done,dict(format=graveyard.DISPOSAL_FORMAT,
                    kind='unresolved-entry-dismissal',source=str(lib.source),source_kind='rekordbox-db',
                    library_id=lib.source_library_id,local_id=entry['id'],native_id=entry['native_id'],proof=entry['proof']))
            observed=shared_imports.project(deepcopy(library),w.settings.get(shared_imports.BINDINGS,[]),unavailable={})
            imports.inject(observed,w.imported,repair_missing=False)
            selected={entry['id'] for entry in result['dismiss']}
            if not selected<=graveyard.disposed_ids(observed,{**w.settings,DONE:done},selected,verified=True,imported=w.imported):
                raise ValueError('The complete native readback no longer proves these entries absent')
        except (ValueError,TypeError,KeyError,WriteProofError) as exc:
            w.settings[REVIEW]=[{**row,'error':str(exc)} if row['id']==job['id'] else row
                               for row in w.settings.get(REVIEW,[])]
            if not w._save_state():w.settings.clear();w.settings.update(previous)
            self.status('The stale entries need history reconciliation — '+str(exc));return
        w.settings[DONE]=done
        w.settings[REVIEW]=[j for j in w.settings.get(REVIEW,[]) if j['id']!=job['id']]
        if not save_verified_state(w,library):
            w.settings.clear();w.settings.update(previous);self.status('The stale entries could not be saved; please retry');return
        w._publish_created_library(library)
        w._refresh_graveyard();self.schedule()
        self.status(f"Removed {len(result['dismiss'])} stale Graveyard entries; no audio files were identified or deleted")

    def confirm(self,result,skipped):
        if 'selection_approval' in result:
            approval=rekordbox_removal_plan.validate_selection_approval(result['selection_approval'])
            selected=approval['selections'];files={row['path']:row for row in selected if row['exists']}
            dialog=QMessageBox(self.window)
            dialog.setWindowTitle('Delete from Collection and disk?');dialog.setIcon(QMessageBox.Warning)
            track_word='track' if len(selected)==1 else 'tracks'
            file_word='file' if len(files)==1 else 'files'
            dialog.setText(f"Remove {len(selected)} selected {track_word} from rekordbox Collection and all their playlists?")
            text=(f"Move up to {len(files)} identified {file_word} ({human(sum(row['size'] for row in files.values()))}) "
                'to macOS Trash. Shared files stay. Changed or unverified files will not be deleted. '
                'SoundBox history and saved musical data stay.')
            if skipped:text+=f"\n{len(skipped)} entries have no verified file path; no file deletion is approved for them."
            dialog.setInformativeText(text)
            dialog.setDetailedText('\n\n'.join(row['display']['title']+'\n'+
                (row['path'] or 'No verified path — no file deletion permitted') for row in selected))
            dialog.setStandardButtons(QMessageBox.Cancel)
            delete=dialog.addButton('Delete from Collection and disk',QMessageBox.DestructiveRole)
            dialog.setDefaultButton(QMessageBox.Cancel);dialog.setEscapeButton(QMessageBox.Cancel)
            dialog.exec();return dialog.clickedButton() is delete
        if result.get('plan',{}).get('native_only'):
            plan=result['plan'];dialog=QMessageBox(self.window);dialog.setWindowTitle('Remove from native Collection?')
            dialog.setText(f"Remove {len(plan['selections'])} selected songs from rekordbox Collection and its playlists?")
            dialog.setInformativeText('Every audio file, native analysis packet and artwork file stays exactly where it is. SoundBox keeps the saved musical data and historical identities.')
            dialog.setDetailedText('\n\n'.join(selected['title']+'\n'+selected['path'] for selected in plan['selections']))
            dialog.setStandardButtons(QMessageBox.Cancel)
            remove=dialog.addButton('Remove from Collection',QMessageBox.DestructiveRole)
            dialog.setDefaultButton(QMessageBox.Cancel);dialog.setEscapeButton(QMessageBox.Cancel)
            dialog.exec();return dialog.clickedButton() is remove
        if result.get('empty') and result.get('dismiss'):
            dialog=QMessageBox(self.window);dialog.setWindowTitle('Remove stale Graveyard entries?')
            dialog.setText(f"Remove {len(result['dismiss'])} stale entries from the Graveyard?")
            dialog.setInformativeText('These track IDs are already absent from rekordbox Collection and have no verified file paths. Only their Graveyard entries will be cleared. No audio files will be deleted.')
            dialog.setDetailedText('\n'.join(e['id'] for e in result['dismiss']))
            dialog.setStandardButtons(QMessageBox.Cancel)
            remove=dialog.addButton('Remove stale entries',QMessageBox.DestructiveRole)
            dialog.setDefaultButton(QMessageBox.Cancel);dialog.setEscapeButton(QMessageBox.Cancel)
            dialog.exec();return dialog.clickedButton() is remove
        plan=result['plan'];files=len(plan['audio']);size=sum(a['size'] for a in plan['audio'])
        count=len(plan['selections']);dialog=QMessageBox(self.window)
        dialog.setWindowTitle('Delete from Collection and disk?');dialog.setIcon(QMessageBox.Warning)
        dialog.setText(f"Remove {count} track{'s' if count!=1 else ''} from rekordbox Collection and all its playlists?")
        text=f"Move {files} file{'s' if files!=1 else ''} ({human(size)}) to macOS Trash. You can recover them there; storage is freed when Trash is emptied. SoundBox history and saved musical data stay."
        if plan.get('missing'):text+=f"\n{len(plan['missing'])} files are already missing; their Collection entries will still be removed."
        if plan.get('retained'):text+=f"\n{len(plan['retained'])} shared files will be KEPT because remaining Collection tracks still use them."
        if skipped:text+=f"\n{len(skipped)} entries have no verified path and will stay in the Graveyard."
        dialog.setInformativeText(text)
        lines=[]
        for s in plan['selections']:
            lines.append(s['title']+'\n'+s['path']+ ('\nAlready absent from Collection' if not s['native_active'] else '\nCollection ID '+s['native_id'])
                + ('\nKEEP FILE — used by another Collection entry' if s.get('keep_file') else ''))
        for retained in plan.get('retained',[]):
            lines.append('Shared file kept: '+retained['path']+'\nRemaining entries: '+', '.join(ref['title']+' (ID '+ref['id']+')' for ref in retained['references']))
        lines.append('Affected rekordbox playlists: '+(', '.join(plan.get('playlist_labels',plan['playlists'])) or 'None'))
        if skipped:lines.append('Unresolved entries retained: '+', '.join(skipped))
        dialog.setDetailedText('\n\n'.join(lines));dialog.setStandardButtons(QMessageBox.Cancel)
        delete=dialog.addButton('Delete from Collection and disk',QMessageBox.DestructiveRole)
        dialog.setDefaultButton(QMessageBox.Cancel);dialog.setEscapeButton(QMessageBox.Cancel)
        dialog.exec();return dialog.clickedButton() is delete

    def pump(self,*,retry=False):
        w=self.window;job=deepcopy(w.settings.get(KEY));reviews=w.settings.get(REVIEW,[])
        if self.closing or w._shutting_down:return
        turn=self._prepared_turn
        if turn is not None and turn.get('failure_message'):
            self._save_failure_custody(turn['failure_job'],turn['failure_message'])
            return
        if turn is not None and not turn['confirmed']:
            if not self._confirmation_error:self._commit_approved_plan()
            return
        if turn is not None and turn.get('native_result') is not None:
            if not self._confirmation_error:self._commit_approved_ack(turn['active_job'],turn['native_result'])
            return
        if self.admission.pending or self.ack.pending:
            self.schedule();return
        attention = attention_reason(w, self._permission_attention)
        if attention:
            self.timer.stop()
            self.status(attention)
            return
        own_turn=turn is not None and self.tags.removal_turn_ready(turn['token'])
        if self.preparing or self.tags.source_job_owned and not own_turn or w._refresh_worker is not None or w._device_operation_owned():
            self.schedule();return
        if w.lib is None or not self.tags.verified or w._state_maintenance:
            self.schedule();return
        if not self.collection_enabled and (isinstance(job,dict) and job.get('native_only')
                or any(isinstance(review,dict) and review.get('native_only') for review in reviews)):
            self.status('Native Collection removal is waiting for its verified Restore path');return
        if reviews and (not job or job.get('error')):
            review=next((j for j in reviews if isinstance(j,dict) and not j.get('error')
                         and j.get('source')==str(w.lib.source) and j.get('library_id')==w.lib.source_library_id),None)
            if review is None:return
            try:
                fields={'id','source','library_id','ids','error'}
                valid=(isinstance(review,dict) and set(review) in (fields,fields|{'native_only','entries'},fields|{'approval'})
                    and ('native_only' not in review or review['native_only'] is True and isinstance(review['entries'],list)
                        and [entry['id'] for entry in review['entries']]==review['ids'])
                    and all(isinstance(review[k],str) for k in ('id','source','library_id','error'))
                    and str(UUID(review['id']))==review['id'] and UUID(review['id']).version==4
                    and isinstance(review['ids'],list) and 1<=len(review['ids'])<=10000
                    and all(isinstance(tid,str) and tid for tid in review['ids'])
                    and len(set(review['ids']))==len(review['ids']))
                if valid and 'approval' in review:
                    approval=rekordbox_removal_plan.validate_selection_approval(review['approval'])
                    valid=((approval['source'],approval['library_id'])==(review['source'],review['library_id'])
                        and [row['id'] for row in approval['selections']]==review['ids'])
            except (ValueError,TypeError,KeyError,WriteProofError):valid=False
            if not valid:
                self.status('Saved Delete selection is invalid; no files were touched');return
            if not review['error']:self._prepare_review(deepcopy(review))
            return
        if not job:return
        expected={'folder','sha256','selection_sha256','source','library_id','ids','error'}
        if (not isinstance(job,dict) or set(job) not in (expected,expected|{'native_only'})
                or 'native_only' in job and job['native_only'] is not True or not isinstance(job['ids'],list)
                or not 1<=len(job['ids'])<=10000 or any(not isinstance(tid,str) or not tid for tid in job['ids'])
                or len(set(job['ids']))!=len(job['ids'])
                or any(not isinstance(job[k],str) for k in expected-{'ids'})
                or any(len(job[k])!=64 or any(c not in '0123456789abcdef' for c in job[k]) for k in ('sha256','selection_sha256'))):
            self.status('Saved deletion intent is invalid; no files were touched');return
        if job.get('error') and not retry:return
        reason=self.reason(job['ids'])
        if reason:
            if retry:self.status(reason)
            self.schedule();return
        worker=getattr(w,'_analysis_worker',None)
        if worker is not None and any(t.track_id in job['ids'] for t in worker.tracks):
            self._pause_selected_analysis(job['ids']);self.schedule();return
        if any(j.get('track_id') in job['ids'] for j in w.settings.get('pending_prep_edits',[])):
            self.schedule();return
        lib=w.lib
        area=w._state_repository.area;data_root=self.tags.data_root;loader=self.collection_loader
        if (str(lib.source),lib.source_library_id)!=(job['source'],job['library_id']):self.status('Deletion belongs to the original library; switch back to finish');return
        if not job.get('native_only') and self._prepared_turn is None:
            self._prepared_turn=dict(job=deepcopy(job),result=None,library=lib,repository=w._state_repository,
                epoch=(w._state_repository.generation,w._state_repository.area.generation),
                token=object(),confirmed=True,checkpoint_active=False)
            self.tags.reserve_source_ack(self._prepared_turn['token'])
        turn=self._prepared_turn
        permission = None
        if self.factory is None and self.tags.native_permission_intent_required(lib, 'removal'):
            permission = self.tags.capture_native_permission_intent(
                lib, ('removal',), {('settings', KEY): job})
        def work():
            if permission is not None:
                try:
                    permission()
                except VerificationChanged:
                    return dict(permission_recheck=True)
                except StateChangedError as exc:
                    return dict(permission_attention=str(exc))
            self.tags._recover_pending(lib)
            store=self.store(lib)
            path=Path(job['folder'])/'plan.json';_regular(path);raw=path.read_bytes();plan=json.loads(raw)
            if hashlib.sha256(raw).hexdigest()!=job['sha256'] or [s['id'] for s in plan['selections']]!=job['ids']:
                raise RuntimeError('The confirmed deletion selection changed; evidence retained')
            if bool(plan.get('native_only'))!=job.get('native_only',False):raise RuntimeError('The confirmed removal file policy changed')
            options = {'intent': job} if self.factory is None else {}
            result = store.apply(job['folder'], job['sha256'], job['selection_sha256'], **options)
            if job.get('native_only'):
                verified = self._collection_readback(store, plan, job, loader, data_root, area, lib)
            else:
                verified = {**result, 'library': self._readback(lib), 'prepared_plan': plan,
                            'prepared_plan_raw': raw, 'approved_delete': True}
            return self._with_ack(store, job, verified)
        def finished(worker):
            if not worker.error and worker.result.get('permission_recheck'):
                self.schedule()
                return
            if not worker.error and worker.result.get('permission_attention'):
                self._permission_attention = capture_attention(w, worker.result['permission_attention'])
                self.timer.stop()
                self.status(worker.result['permission_attention'])
                return
            if worker.error:
                if self._fail(job,worker.error):w._resume_analysis_jobs()
                return
            if worker.result.get('approved_delete'):
                self._commit_approved_ack(job,worker.result)
            else:self.acknowledge(job,worker.result)
        options=dict(source_ack_token=turn['token']) if turn is not None else {}
        if not self.tags.run_removal_job(work,finished,**options):self.schedule()
        else:self._set_phase('Deleting selected songs…')

    def _retains(self,job):
        current=self.window.settings.get(KEY)
        return (isinstance(current,dict) and isinstance(job,dict)
                and {**current,'error':''}=={**job,'error':''})

    def _fail(self,job,message):
        retained=self._retains(job)
        if retained and self._prepared_turn is not None:
            self._confirmation_error=message
            self._save_failure_custody(job,message)
            return True
        if retained:
            self.window.settings[KEY]={**self.window.settings[KEY],'error':message}
            self.window._save_state();self.schedule()
        self.status('Delete needs attention — '+message)
        return retained

    def _save_failure_custody(self,job,message):
        """A failed native turn remains quit-safe only after its KEY is durable."""
        turn=self._prepared_turn
        if turn is None or turn.get('failure_active'):return False
        if turn.get('ack_saved') or not self._retains(job):
            self._confirmation_error='Deletion acknowledgement needs reconciliation; its saved result is retained'
            self.status(self._confirmation_error);return False
        turn['failure_job']=deepcopy(job);turn['failure_message']=message;turn['failure_active']=True
        self._confirmation_error=message
        self._set_phase('Saving Delete recovery status…')
        def current():return self._turn_current(turn) and self._retains(job) and not turn.get('ack_saved')
        def committed():
            turn['failure_active']=False
            self._release_turn()
            self.status('Delete needs attention — '+message);self._pending_changed();self.schedule()
        def failed(error):
            turn['failure_active']=False
            self._confirmation_error=message+'; its recovery status could not be saved — '+str(error)
            self.status(self._confirmation_error);self._pending_changed()
        try:
            accepted=self.window._commit_tag_state({('settings',KEY,'error'):message},(),committed,failed,current=current)
        except (OSError,ValueError,TypeError) as error:
            failed(error);return True
        if not accepted:
            turn['failure_active']=False;self.schedule()
        return accepted

    def acknowledge(self,job,result):
        w=self.window
        if not self._retains(job):
            self.status('The original deletion finished; its receipt is preserved')
            return
        if not w.lib or (str(w.lib.source),w.lib.source_library_id)!=(job['source'],job['library_id']):
            self._fail(job,'Saved in the original library; switch back to finish Delete')
            return
        options = {'native_acks': result['native_acks']} if 'native_acks' in result else {}
        library=result.get('library')
        if (library is None or library.source_kind!='rekordbox-db'
                or (str(library.source),library.source_library_id)!=(job['source'],job['library_id'])):
            self._fail(job,'The resulting library readback is unavailable; retry to finish Delete');return
        self._set_phase('Saving deletion receipt…')
        before=deepcopy(w.settings);old_hidden=set(w.hidden)
        path=Path(job['folder'])/'plan.json';_regular(path);raw=path.read_bytes();plan=json.loads(raw)
        if result.get('outcome')!='committed' or result.get('plan_sha256')!=job['sha256']:
            self.status('Deletion is unconfirmed; the Graveyard entries are retained');return
        if hashlib.sha256(raw).hexdigest()!=job['sha256'] or [s['id'] for s in plan['selections']]!=job['ids']:
            self.status('Deletion receipt selection changed; the Graveyard entries are retained');return
        if plan.get('native_only'):
            library=result.get('library')
            selected=[entry['native_id'] for entry in plan['selections']]
            if (not result.get('native_only') or not library or library.source_kind!='rekordbox-db'
                    or (str(library.source),library.source_library_id)!=(job['source'],job['library_id'])
                    or result.get('absent_native_ids')!=selected):
                self._fail(job,'Native Collection removal readback changed; the intention is preserved');return
            before_dates=dict(w.hidden_dates)
            w.settings.pop(KEY,None);w.hidden.update(job['ids'])
            for tid in job['ids']:w.hidden_dates.setdefault(tid,time.strftime('%Y-%m-%d %H:%M'))
            for key,field in (('analysis_jobs','track_id'),('native_analysis_jobs','local_id')):
                w.settings[key]=[entry for entry in w.settings.get(key,[])
                    if (entry.get('source'),entry.get('library_id'))!=(job['source'],job['library_id'])
                    or entry.get(field) not in job['ids']]
            if not save_verified_state(w,library,**options):
                w.settings.clear();w.settings.update(before);w.hidden.clear();w.hidden.update(old_hidden)
                w.hidden_dates.clear();w.hidden_dates.update(before_dates)
                self._fail(job,'Removed from native Collection; local acknowledgement failed. Retry to finish');return
            if w.player_bar.current_track() in job['ids']:w.player_bar.stop()
            if not self.closing and not w._shutting_down:
                w._publish_created_library(library)
                w._after_track_edit(f"Removed {len(job['ids'])} from native Collection; files kept",
                                    persist=False,refresh_devices=False)
            self._clear_phase()
            self.schedule();return
        done=w.settings.get(DONE,{})
        targets={target['id']:target for target in plan.get('targets',[])}
        try:
            for selected in plan['selections']:
                raw=selected.get('native_path');target=targets.get(selected['native_id'])
                if raw is None and target and target['uuid']==selected.get('uuid'):
                    raw=target['path']  # already captured by older active-row plans
                done=graveyard.remember_disposal(done,dict(format=graveyard.DISPOSAL_FORMAT,kind='track-disposal',
                    source=job['source'],source_kind='rekordbox-db',library_id=job['library_id'],local_id=selected['id'],
                    native_id=selected['native_id'],uuid=selected.get('uuid',''),native_path=raw,
                    operation_id=result['operation_id'],path=selected['path'],trash=result['trash'].get(selected['path'],''),
                    kept=selected.get('keep_file',False),plan_sha256=job['sha256']))
        except (ValueError,TypeError,KeyError) as exc:
            self._fail(job,'Files were deleted; their scoped local receipt needs reconciliation — '+str(exc));return
        try:
            observed=shared_imports.project(deepcopy(library),w.settings.get(shared_imports.BINDINGS,[]),unavailable={})
            imports.inject(observed,w.imported,repair_missing=False)
            if not set(job['ids'])<=graveyard.disposed_ids(observed,{**w.settings,DONE:done},job['ids'],
                                                          verified=True,imported=w.imported):
                raise ValueError('The completed deletion lacks its original saved source identity')
        except (OSError,ValueError,TypeError,WriteProofError) as exc:
            self._fail(job,str(exc)+'; preserve it for reconciliation');return
        w.settings[DONE]=done;w.settings.pop(KEY,None);w.hidden.update(job['ids'])
        for key,field in (('analysis_jobs','track_id'),('native_analysis_jobs','local_id')):
            w.settings[key]=[j for j in w.settings.get(key,[])
                if (j.get('source'),j.get('library_id'))!=(job['source'],job['library_id'])
                or j.get(field) not in job['ids']]
        if not save_verified_state(w,library,**options):
            w.settings.clear();w.settings.update(before);w.hidden.clear();w.hidden.update(old_hidden)
            self.status('Files were deleted; the local receipt could not be saved. Retry Delete to finish');return
        if w.player_bar.current_track() in job['ids']:w.player_bar.stop()
        w.graveyard_controller.entries={tid:e for tid,e in w.graveyard_controller.entries.items() if tid not in job['ids']}
        if not self.closing and not w._shutting_down:
            w._publish_created_library(library)
            kept=len(plan.get('retained',[]))
            message=f"Removed {len(job['ids'])} tracks"
            if plan['audio']:message+=' — files are in Trash'
            if kept:message+=f"; kept {kept} shared file{'s' if kept!=1 else ''}"
            w._after_track_edit(message,persist=False,refresh_devices=False)
        self._clear_phase()
        self.schedule()

    def stop(self):
        self.closing=True;self.timer.stop();self.tags.foreground_waiting=False
        self.ack.stop();self.admission.stop()

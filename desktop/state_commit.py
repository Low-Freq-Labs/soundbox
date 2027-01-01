"""Ordered background canonical commits; GUI admission never means durability."""
import json
import logging
import threading
from collections import deque
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass

from PySide6.QtCore import QObject, QThread, QTimer

from soundbox.state_repository import StatePatch, apply_state_patch, _same_json
from soundbox.state_io import StateChangedError
from soundbox.operation_control import operation_scope,checkpoint
from .task_owner import TaskOwner

LOG=logging.getLogger('soundbox')


class StatePublicationChangedError(StateChangedError):
    """Canonical delta is durable, but newer GUI ownership prevents publication."""
    durable = True


_ROOTS={'settings':'settings','custom':'custom','title_overrides':'titles','artist_overrides':'overrides',
        'artist_aliases':'aliases','playlist_removals':'removals','hidden_tracks':'hidden_dates'}
PREFERENCE_KEYS=frozenset(('quantize','beat_jump_mode','waveform_zoom','autoplay_mode',
    'columns_state','columns_keys','browser_column_layouts','sidebar_split','sidebar_width','window_geometry','window_rect','keyboard',
    'analysis','waveform_mode','beat_count_mode','custom_playlist_expanded','theme_accent',
    'theme_text_mode','theme_text_custom','device_views',
    'stock_ipod_identity','stock_ipod_models','my_tag_order'))  # display history only, never writer/signing authority


@dataclass(frozen=True)
class _GuiPublication:
    commit: object
    replacements: dict
    removals: tuple
    prep_owned: object = None


def _prepare_gui_publication(repository, commit, *, prepare_prep=False, prep_capture=None):
    """Decode committed leaves on the worker, retaining exact result custody."""
    replacements, removals = commit.patch.edits()
    # A complete cleanup plan has one nested target per changed track. Build
    # revision tracking on this detached publication before waking the GUI.
    from soundbox import mutation_domain, source_truth
    tag_path = ('settings', 'pending_tag_assignments')
    if tag_path in replacements and isinstance(replacements[tag_path], list):
        replacements[tag_path] = mutation_domain.observe(replacements[tag_path])
    targets = ('settings', source_truth.TARGETS)
    if ('settings', source_truth.MIGRATION) in replacements and targets in replacements:
        replacements[targets] = mutation_domain.observe(replacements[targets])
    owned = None
    if prepare_prep:
        from soundbox import prep_edits
        from soundbox.prep_grid_admission import PrepCaptureIneligible, prepare_owned_queue
        path = ('settings', prep_edits.KEY)
        proof, values = repository.capture_selected_values((path,))
        if (not repository.current_commit(commit) or not repository.current_verification(proof)
                or path not in values or not _same_json(values[path], replacements.get(path))):
            raise StateChangedError('Saved prep publication changed before private decoding')
        try:
            owned = prepare_owned_queue(values[path], repository, previous_capture=prep_capture)
        except PrepCaptureIneligible:
            pass  # Readable legacy/malformed owners retain their original refusal.
        if owned is not None:
            replacements[path] = owned.queue
    return _GuiPublication(commit, replacements, removals, owned)


class _CommitTask(QThread):
    """An admitted durable continuation finishes even during shutdown drain."""
    def __init__(self,repository,patch,expected_queues=None,library_cache=None,*,verified=None,ready=None,prepare_prep=False,prep_capture=None,prepare=None, native_acks=()):
        super().__init__();self.repository=repository;self.patch=patch;self.result=None
        self.native_acks = native_acks
        self.expected_queues=expected_queues
        self.library_cache=library_cache
        self.verified=verified;self.ready=ready
        self.prepare_prep=prepare_prep
        self.prep_capture=prep_capture
        self.publication=None;self.publication_error=None
        self.prepare=prepare

    def run(self):
        try:
            if self.ready is not None:self.ready.wait()
            if self.prepare is not None:self.patch=self.prepare()
            if self.verified is not None:
                library,service=self.verified
                self.patch,self.library_cache=prepare_cache_patch(self.repository,self.patch,library,service,retain=True)
            self.result=_checked_commit(self.repository,self.patch,self.expected_queues,self.library_cache,native_acks=self.native_acks)
        except Exception as exc:self.result=exc
        if self.result is not None and not isinstance(self.result,Exception):
            try:
                self.publication=_prepare_gui_publication(self.repository,self.result,prepare_prep=self.prepare_prep,prep_capture=self.prep_capture)
            except Exception as error:
                # The transaction is already durable. Keep that exact commit;
                # a presentation failure must not masquerade as precommit IO.
                self.publication_error=error


class _SaveTask(_CommitTask):
    """Accepted full checkpoints keep their inputs through joined delivery."""
    def __init__(self,repository,patch,changes,verified,ready,*,preserve_prep=False, native_acks=()):
        super().__init__(repository,patch,verified=verified,ready=ready,native_acks=native_acks);self.changes=changes;self.presentation=None
        self.preserve_prep = preserve_prep

    def run(self):
        try:
            if self.ready is not None:self.ready.wait()
            if self.preserve_prep:
                # Explicit Quit may abandon an unpublished GUI predecessor.
                # Keep the canonical leaf (including its exact absence), while
                # the original save revision still fences this entire recipe.
                path = ('settings', 'pending_prep_edits')
                _proof, values = self.repository.capture_selected_values((path,))
                if path in values:
                    self.changes['settings'][path[1]] = values[path]
                else:
                    self.changes['settings'].pop(path[1], None)
            self.patch=self.repository.prepare_save_patch(self.changes,base=self.patch)
            if self.verified is not None:
                self.patch,self.library_cache=prepare_cache_patch(self.repository,self.patch,*self.verified,retain=True)
            from soundbox import graveyard
            self.presentation=self.repository.capture_patch_values(self.patch,[('settings',graveyard.PRESENTATION_KEY)]).get(
                ('settings',graveyard.PRESENTATION_KEY))
            self.result=_checked_commit(self.repository,self.patch,None,self.library_cache,native_acks=self.native_acks)
        except Exception as exc:self.result=exc


class _PrepLoadTask(QThread):
    """Own freshly decoded prep data before any GUI or caller sees it."""
    def __init__(self, repository):
        super().__init__()
        self.repository = repository
        self.result = None
        self.error = None

    def run(self):
        try:
            from soundbox import prep_edits
            from soundbox.prep_grid_admission import PrepCaptureIneligible, prepare_owned_queue
            data = self.repository.load()
            settings = data.get('settings') or {}
            queue = settings.get(prep_edits.KEY)
            owned = None
            if queue is not None:
                try:
                    owned = prepare_owned_queue(queue, self.repository)
                except PrepCaptureIneligible:
                    pass  # Preserve malformed/legacy raw data for its existing refusal.
            if owned is not None:
                data['settings'] = {**settings, prep_edits.KEY: owned.queue}
            self.result = data, owned
        except Exception as error:
            self.error = error


def load_owned_prep_state(repository):
    """Join private startup/Restore decoding; supplied initial_state never enters."""
    worker = _PrepLoadTask(repository)
    try:
        worker.start()
        # This producer has no GUI dependency. Preserve the old synchronous
        # ingress boundary instead of dispatching timers on a partial window.
        worker.wait()
        if worker.error is not None:
            raise worker.error
        return worker.result
    finally:
        if worker.isRunning():
            worker.wait()
        worker.deleteLater()


class _PrepCommitTask(QThread):
    """Compose, encode, commit and prepare publication on the reserved lane."""
    def __init__(self, repository, request, view_owner, *, native_acks=()):
        super().__init__()
        self.repository = repository
        self.request = request
        self.native_acks = native_acks
        self.view_owner = view_owner
        self.commit = None
        self.ack = None
        self.error = None

    def run(self):
        try:
            from soundbox.prep_grid_admission import bind_publication, prepare_captured_request
            proof, prepared = prepare_captured_request(self.repository, self.request)
            update = self.repository.prepare_prep_record_update(prepared.queue,
                changed_id=self.request.job_owner.job_id, base=proof)
            self.commit = self.repository.commit_prep_record_update(update, **_ack_options(self.native_acks))
            self.ack = bind_publication(prepared, self.view_owner)
        except Exception as error:
            self.error = error


def save_verified_state(window,library, *, native_acks=()):
    """Carry a fresh readback through production saves; isolated hosts stay local."""
    save=getattr(window,'_save_verified_state',None)
    options = _ack_options(native_acks)
    return save(library, **options) if library is not None and callable(save) else window._save_state(**options)


def _ack_options(tickets):
    return {'native_acks': tickets} if tickets else {}


def prepare_cache_patch(repository,patch,library,service,*,retain=False):
    """Worker-only preparation at the original canonical recipe's revision."""
    from soundbox import graveyard,imports,libcache,shared_imports,source_truth
    paths=(('settings',graveyard.DISPOSAL_KEY),('settings',shared_imports.BINDINGS),
           ('settings',source_truth.CURATION),('settings',graveyard.PRESENTATION_KEY),
           ('imported',),('hidden_tracks',),('playlist_removals',))
    values=repository.capture_patch_values(patch,paths)
    settings={key:values[('settings',key)] for root,key in paths[:4] if ('settings',key) in values}
    imported=values.get(('imported',),{})
    observed=shared_imports.project(deepcopy(library),settings.get(shared_imports.BINDINGS,[]),unavailable={})
    imports.inject(observed,imported,repair_missing=False)
    history=settings.get(graveyard.DISPOSAL_KEY,{})
    wanted=set(values.get(('hidden_tracks',),{}))
    for bag in values.get(('playlist_removals',),{}).values():wanted.update(bag)
    # Visibility membership is not a receipt dependency. Cover every durable
    # history identity so a later Hide needs no new absence inference.
    if isinstance(history,dict):
        for history_key,row in history.items():
            if isinstance(history_key,str):wanted.add(history_key)
            if isinstance(row,dict) and isinstance(row.get('local_id'),str):wanted.add(row['local_id'])
    if retain and graveyard.presentation_matches(observed,settings,wanted,imported=imported):
        cached=libcache.load(repository.area.path('libcache.json'))
        if cached is not None:
            cached=shared_imports.project(cached,settings.get(shared_imports.BINDINGS,[]),unavailable={})
            imports.inject(cached,imported,repair_missing=False)
            if graveyard.presentation_matches(cached,settings,wanted,imported=imported):return patch,None
    if service is None or not service.available:
        raise OSError('Library snapshot preparation is unavailable; retain the edit acknowledgement for retry')
    payload=service.prepare(observed)
    record=graveyard.prepare_cached_presentation(observed,payload,settings,wanted,imported=imported)
    return repository.amend_patch(patch,{('settings',graveyard.PRESENTATION_KEY):record}),payload


def _checked_commit(repository,patch,expected_queues,library_cache=None, *, native_acks=()):
    """Selected queue comparison and replacement share the canonical lock."""
    def commit():
        options = _ack_options(native_acks)
        if library_cache is not None:
            options['library_cache'] = library_cache
        return repository.commit_patch(patch, **options)
    if not expected_queues:result=commit()
    else:
        with repository.area.lock:
            for queue_key,allowed in expected_queues.items():
                path=('settings',queue_key)
                matched=False
                for queue in allowed:
                    try:
                        if not queue and not repository.contains_selected_path(path):
                            repository.verify_selected_values({},missing=(path,))
                        else:repository.verify_selected_values({path:queue})
                        matched=True;break
                    except StateChangedError:continue
                if not matched:raise StateChangedError('Saved source queue changed; preserve and reconcile its current intentions')
            result=commit()
    return result


class _CheckpointTask(QThread):
    """Verify a selected immutable capture; never publish a canonical delta."""
    def __init__(self,repository,expected,missing,payload,validate):
        super().__init__();self.repository=repository;self.expected=expected;self.missing=missing
        self.payload=payload;self.validate=validate;self.result=None
        self.cancellation=threading.Event()

    def cancel(self):self.cancellation.set()

    def run(self):
        try:
            with operation_scope(self.cancellation):
                checkpoint()
                if self.validate is not None:
                    prepared=self.validate(self.payload)
                    if prepared is not None:self.payload=prepared
                checkpoint()
                self.result=self.repository.verify_selected_values(self.expected,missing=self.missing)
        except Exception as exc:self.result=exc


def apply_gui_patch(window,patch:StatePatch):
    """Merge committed leaves; unrelated navigation/preferences retain ownership."""
    replacements,removals=patch.edits()
    apply_gui_edits(window,replacements,removals)


def apply_gui_edits(window,replacements,removals):
    """Publish detached worker leaves without decoding a large prep queue."""
    changed={path[0] for path in (*replacements,*removals)}
    roots={key:getattr(window,attribute) for key,attribute in _ROOTS.items() if key in changed}
    roots=apply_state_patch(roots,replacements,removals)
    for key,value in roots.items():setattr(window,_ROOTS[key],value)
    if 'hidden_tracks' in changed:
        window.hidden=set(window.hidden_dates)


class StateCommitter(QObject):
    def __init__(self,window):
        super().__init__(window);self.window=window;self.owner=TaskOwner(self)
        self.token=None;self.deferred_save=False
        self._synchronous_waiters=0
        self._continuation_token=None;self._save_token=None;self._direct_owner=None
        self.preference_revision=0
        self._deliveries=deque()
        self._checkpoints=deque()
        self._preferences={};self._preference_epoch=None;self._preference_inflight=False
        self._preference_error=None;self._preference_yield=False
        self._preference_timer=QTimer(self);self._preference_timer.setSingleShot(True)
        self._preference_timer.timeout.connect(self._pump_preferences)
        self.owner.drained.connect(self._pump_preferences)
        self.owner.drained.connect(self._pump_checkpoints)
        self.window.tag_controller.idle.connect(self._schedule_preferences)
        self.window.tag_controller.idle.connect(self._pump_checkpoints)
        self.window.tag_controller.idle.connect(self._schedule_deliveries)
        self.owner.drained.connect(self._schedule_deliveries)
        from .local_state_admission import LocalStateAdmission
        self.local=LocalStateAdmission(self)
        self.owner.drained.connect(self.local.schedule)
        self.window.tag_controller.idle.connect(self.local.schedule)

    @property
    def pending(self):return (self._active or self.direct_active or self._save_token is not None
                             or self.preferences_pending or self.local.pending
                             or bool(self._checkpoints) or bool(self._deliveries))

    def defer_delivery(self,callback):
        """Retain accepted import results while another canonical/source owner joins."""
        tags=self.window.tag_controller
        if not (self.window._state_publication or tags.busy or tags.checking or tags.state_commit_owned):return False
        self._deliveries.append((self._epoch(),callback));self._schedule_deliveries();return True

    def _schedule_deliveries(self):
        if self._deliveries:QTimer.singleShot(0,self,self._deliver_results)

    def _deliver_results(self):
        w=self.window;tags=w.tag_controller
        if w._shutting_down or w._state_maintenance:
            self._deliveries.clear();return
        if self._synchronous_waiters or w._state_publication or tags.busy or tags.checking or tags.state_commit_owned:return
        while self._deliveries:
            epoch,callback=self._deliveries.popleft()
            if epoch==self._epoch():callback()
            if w._state_publication or tags.busy or tags.checking or tags.state_commit_owned:
                self._schedule_deliveries();break

    @property
    def _active(self):return self.token is not None or bool(self.owner.pending)

    @property
    def preferences_pending(self):return bool(self._preferences) or self._preference_inflight

    @property
    def preferences_error(self):return self._preference_error

    def defer_save(self):
        # A failed synchronous curation call cannot become an asynchronous
        # success. Keep its dirty marker for an explicit durable full checkpoint;
        # automatic preference callers supply their exact leaves separately.
        self.deferred_save=True

    def _epoch(self):
        repository=self.window._state_repository
        return repository,repository.generation,repository.area.generation

    def queue_preferences(self,values,removals=()):
        """Admit selected UI preferences, never acknowledge canonical durability.

        Musical policies, source identity, queues and curation are excluded.
        Immutable small JSON leaves retain the latest value per key while source
        ACKs finish; no complete GUI document is captured or read on a worker.
        """
        removed=tuple(removals)
        if (not isinstance(values,dict) or set(values)&set(removed)
                or any(key not in PREFERENCE_KEYS for key in (*values,*removed))):
            raise ValueError('Asynchronous preference commits require exact UI preference keys')
        if (self.window._state_maintenance
                or self.owner.stopping and not self.window._shutting_down):return False
        encoded={key:json.dumps(value,allow_nan=False,separators=(',',':')).encode('utf-8')
                 for key,value in values.items()}
        epoch=self._epoch()
        if self._preference_epoch is not None and self._preference_epoch!=epoch:
            # Explicit restoration replaced that preference generation. Never
            # carry its old queued leaves into a new user gesture's generation.
            self._preferences={}
        self._preferences.update(encoded);self._preferences.update(dict.fromkeys(removed))
        self.preference_revision+=1
        if self._preferences:self._preference_epoch=epoch
        if encoded or removed:self._preference_error=None
        self._schedule_preferences()
        return True

    def preferences_saved(self):
        """A successful full synchronous checkpoint already contains these leaves."""
        if self._preference_inflight:return
        self._preference_timer.stop();self._preferences={};self._preference_epoch=None
        self._preference_error=None;self.deferred_save=False

    def retry_preferences(self):
        """An explicit user retry may reschedule only retained UI preferences."""
        w=self.window
        if (not self._preferences or self._preference_error is None or self.owner.stopping
                or w._shutting_down or w._state_maintenance):return False
        self._preference_error=None;self._schedule_preferences();return True

    def _schedule_preferences(self):
        w=self.window
        if (self._preferences and not self._preference_inflight and self._preference_error is None
                and not w._shutting_down and not w._state_maintenance and not self.owner.stopping):
            self._preference_timer.start(0)

    def _pump_preferences(self,*,allow_shutdown=False):
        w=self.window
        if self._synchronous_waiters:return False
        if self._checkpoints:
            self._pump_checkpoints();return False
        if self.local.pending and not self.local.error:
            self.local.pump();return False
        if (not self._preferences or self._preference_inflight or self._preference_error is not None
                or self._active or self.owner.stopping or w._state_maintenance
                or w._shutting_down and not allow_shutdown):return False
        if self._preference_yield and not allow_shutdown:
            self._preference_yield=False;self._schedule_preferences();return False
        if self._preference_epoch!=self._epoch():
            self._preference_error=StateChangedError('Library changed before queued preferences could be saved')
            return False
        batch=dict(self._preferences)
        replacements={('settings',key):json.loads(value) for key,value in batch.items() if value is not None}
        removals=[('settings',key) for key,value in batch.items() if value is None]
        self._preference_inflight=True
        def committed():
            for key,value in batch.items():
                if key in self._preferences and self._preferences[key]==value:self._preferences.pop(key)
            if not self._preferences:self._preference_epoch=None
            self._preference_error=None;self._preference_inflight=False;self._preference_yield=True
        def failed(error):
            self._preference_inflight=False;self._preference_error=error;self._preference_yield=True
            LOG.error('Could not save queued UI preferences: %s',error)
            flash=getattr(w,'_flash_status',None)
            if callable(flash):flash('Preferences NOT saved — check space/permissions and retry',20)
        try:accepted=self._submit(replacements,removals,committed,failed,publish_gui=False)
        except (OSError,ValueError,TypeError) as exc:
            failed(exc);return False
        if not accepted:
            self._preference_inflight=False
            return False
        return True

    def flush_preferences(self, *, retry=False):
        """Final teardown flush stays worker-owned even after ordinary owners stop."""
        self._preference_timer.stop()
        if self.owner.pending:self.owner.drain()
        if not self._preferences:return not self._preference_inflight
        if self.owner.stopping:
            self.owner=TaskOwner(self);self.owner.drained.connect(self._pump_preferences)
        previous_error = self._preference_error
        if retry:
            # An explicit close can retry the retained batch. The pump still
            # verifies its repository epoch before submitting any edits.
            self._preference_error = None
        if not self._pump_preferences(allow_shutdown=True):
            if self._preference_error is None:
                self._preference_error = previous_error
            return False
        self.owner.drain()
        return not self.preferences_pending

    def submit(self,replacements,removals,committed,failed,*,current=None,expected_queues=None,verified=None, native_acks=()):
        return self._submit(replacements,removals,committed,failed,current=current,
                            expected_queues=expected_queues,verified=verified,native_acks=native_acks)

    def submit_local_playlist(self,name,track_ids,committed,failed,*,current=None):
        """Accept one local playlist intention; only its callback means saved."""
        return self.local.submit_playlist(name,track_ids,committed,failed,current=current)

    def adopt_prepared_turn(self, token):
        """Transfer an exact joined preparation lease into its durable command."""
        if (self._active or self._save_token is not None
                or not self.window._state_publication
                or getattr(self.window.tag_controller, '_state_commit_token', None) is not token):
            raise StateChangedError('Prepared intention lost its shared canonical turn')
        self._save_token = token
        self.window._state_publication = False

    def submit_prep_grid(self, request, committed, failed, *, current, native_acks=()):
        """Reserve first; only a joined durable ACK can publish prepared prep."""
        from soundbox import prep_edits
        from soundbox.prep_grid_admission import (
            CueRequest, GridRequest, ShiftRequest, SourceAckRequest, capture_queue, publish_prep_ack,
        )
        if type(request) not in (ShiftRequest, GridRequest, CueRequest, SourceAckRequest):
            raise ValueError('Prepared prep commits require a closed request')
        w = self.window
        if self._active or getattr(w, '_state_publication', False):
            return False
        repository = w._state_repository
        job_owner = request.job_owner

        def is_current():
            try:
                return (job_owner.repository is repository
                    and w._state_repository is repository
                    and job_owner.repository_generation == repository.generation
                    and job_owner.area_generation == repository.area.generation
                    and current() is True)
            except Exception:
                LOG.exception('Could not verify prepared prep ownership')
                return False

        if not is_current():
            failed(StateChangedError('Prep ownership changed before admission'))
            return True
        tags = w.tag_controller
        token = object()
        self.token = token
        w._state_publication = True
        if self._save_token is not None and self._save_token is getattr(tags, '_state_commit_token', None):
            token = self._save_token
            self.token = token
            self._save_token = None
        elif not tags.reserve_state_commit(token):
            self.token = None
            w._state_publication = False
            return False

        def durable_error(error, commit):
            attention = StatePublicationChangedError(str(error))
            attention.commit = commit
            attention.__cause__ = error
            return attention

        def complete(task):
            if self.token is not token:
                return
            try:
                w._state_publication = False
                if native_acks and task.commit is not None:
                    from .native_ack import schedule_retirement
                    schedule_retirement(w, native_acks)
                if task.error is not None:
                    failed(durable_error(task.error, task.commit) if task.commit is not None else task.error)
                    return
                if w._state_repository is not repository or not repository.current_commit(task.commit):
                    failed(durable_error(StateChangedError('Canonical prep owner changed after saving'), task.commit))
                    return
                if not is_current():
                    failed(durable_error(StateChangedError('Prep was saved; newer ownership was retained'), task.commit))
                    return
                try:
                    previous = capture_queue(w._prep_owned_queue)
                    owned = publish_prep_ack(task.ack, previous)
                    w.settings[prep_edits.KEY] = owned.queue
                    w._prep_owned_queue = owned
                except Exception as error:
                    failed(durable_error(error, task.commit))
                    return
                if task.commit.backup_warning:
                    LOG.warning('Prep saved, but rotating backup failed: %s', task.commit.backup_warning)
                self._continuation_token = token
                try:
                    committed(task.ack)
                except Exception as error:
                    failed(durable_error(error, task.commit))
                finally:
                    self._continuation_token = None
            finally:
                self.token = None
                tags.release_state_commit(token)
                self._schedule_preferences()

        try:
            view_owner = w.prep_controller.current_grid_owner(request.job_owner.track_id)
            worker = _PrepCommitTask(repository, request, view_owner,native_acks=native_acks)
            if self.owner.stopping:
                # An admitted source result still needs worker preparation while
                # teardown joins it; never fall back to GUI row encoding.
                owner = TaskOwner(self)
                w._oneshots = getattr(w, '_oneshots', [])
                w._oneshots.append(worker)
                owner.start(worker, complete)
                try:
                    owner.drain()
                finally:
                    w._oneshots.remove(worker)
                    owner.deleteLater()
            else:
                self.owner.start(worker, complete)
        except Exception:
            if self.token is token:
                self.token = None
                w._state_publication = False
                tags.release_state_commit(token)
                self._schedule_preferences()
            raise
        return True

    def submit_prepared_cache(self,patch,payload,committed,failed,*,current,publish_gui=True, native_acks=()):
        replacements,removals=patch.edits()
        return self._submit(replacements,removals,committed,failed,current=current,
                            prepared_patch=patch,library_cache=payload,publish_gui=publish_gui,native_acks=native_acks)

    @property
    def direct_active(self):return self._direct_owner is not None

    def _release_save_token(self):
        token=self._save_token
        if token is None or self.direct_active:return
        self._save_token=None;self.window.tag_controller.release_state_commit(token)

    def save_verified(self,changes,library,service,*,preserve_prep=False, native_acks=()):
        return self._save_checkpoint(changes, (library, service), preserve_prep=preserve_prep,native_acks=native_acks)

    def save_preserving_prep(self, changes, *, native_acks=()):
        """Quit checkpoint saves unrelated curation without replacing prep."""
        return self._save_checkpoint(changes, None, preserve_prep=True,native_acks=native_acks)

    def _save_checkpoint(self, changes, verified, *, preserve_prep=False, native_acks=()):
        """Join a checkpoint and optional verified cache before model publication.

        A canonical continuation may borrow only its own explicitly identified
        source token. Waiting on the outer retiring owner would deadlock inside
        its callback; the separate one-shot owner joins just this checkpoint.
        """
        w=self.window;tags=w.tag_controller;repository=w._state_repository
        if w._state_publication or self.direct_active:
            raise StateChangedError('Another canonical publication owns this save')
        borrowed=(self._continuation_token is not None and self._continuation_token is self.token
                  and self.token is getattr(tags,'_state_commit_token',None))
        token=self._continuation_token if borrowed else self._save_token
        if token is None:
            if self._active:raise StateChangedError('Another canonical continuation owns this save')
            token=object()
            if not tags.reserve_state_commit(token):raise StateChangedError('Wait for the source operation before saving its presentation')
            self._save_token=token
        owner=TaskOwner(self);self._direct_owner=owner;w._state_publication=True
        predecessors=getattr(w,'_cache_tasks',None)
        ready=threading.Event() if predecessors is not None and predecessors.pending else None
        if ready is not None:predecessors.drained.connect(ready.set)
        worker=None
        try:
            patch=repository.capture_save_revision()
            worker=_SaveTask(repository,patch,deepcopy(changes),verified,ready,
                preserve_prep=preserve_prep,native_acks=native_acks)
            w._oneshots=getattr(w,'_oneshots',[]);w._oneshots.append(worker)
            owner.start(worker)
            with self.synchronous_priority():owner.drain()
            result=worker.result
            if isinstance(result,(OSError,ValueError)):raise result
            if isinstance(result,Exception):raise OSError(str(result)) from result
            if w._state_repository is not repository or not repository.current_commit(result):
                raise StateChangedError('Library changed before the checkpoint could be published')
            from soundbox import graveyard
            record=worker.presentation
            if record is not None:w.settings[graveyard.PRESENTATION_KEY]=record
            return result
        finally:
            if worker is not None and worker in w._oneshots:w._oneshots.remove(worker)
            if ready is not None:predecessors.drained.disconnect(ready.set)
            w._state_publication=False;self._direct_owner=None;owner.deleteLater()
            if not borrowed:
                # Keep the source lane through the caller's immediate model
                # publication. A subsequent same-stack save can reuse this token.
                QTimer.singleShot(0,self,self._release_save_token)
            presentation=getattr(w,'graveyard_presentation',None)
            if presentation is not None:QTimer.singleShot(0,presentation,presentation._deliver_refresh)
            self._schedule_deliveries()

    @contextmanager
    def synchronous_priority(self):
        """Let an already staged direct save follow the current disk commit."""
        self._synchronous_waiters+=1
        try:yield
        finally:
            self._synchronous_waiters-=1
            self._schedule_preferences()
            QTimer.singleShot(0,self,self._pump_checkpoints)

    def queue_checkpoint(self,capture,completed,failed,*,current,validate=None,with_verification=False):
        """Freeze selected data at one canonical FIFO position, not backlog end.

        ``capture`` runs on the GUI owner only after the current native/canonical
        ACK releases its token, and returns payload, expected leaves and absent
        paths. The worker verifies those leaves; admission is never success.
        """
        row=dict(token=object(),capture=capture,completed=completed,failed=failed,current=current,validate=validate,
                 with_verification=with_verification,
                 epoch=self._epoch(),cancelled=False)
        self._checkpoints.append(row)
        QTimer.singleShot(0,self,self._pump_checkpoints)
        return row['token']

    def cancel_checkpoint(self,token):
        for row in self._checkpoints:
            if row['token'] is token:
                row['cancelled']=True
                worker=row.get('worker')
                if worker is not None:worker.cancel()
                self._pump_checkpoints();return True
        return False

    def _pump_checkpoints(self):
        if self._synchronous_waiters or not self._checkpoints or self._active:return False
        w=self.window;row=self._checkpoints[0]
        def is_current():
            try:return row['current']() is True
            except Exception:
                LOG.exception('Could not verify current export checkpoint ownership')
                return False
        def reject(error):
            if self._checkpoints and self._checkpoints[0] is row:self._checkpoints.popleft()
            row['failed'](error)
            QTimer.singleShot(0,self,self._pump_checkpoints)
        try:
            if row['cancelled']:
                reject(StateChangedError('Export capture cancelled before admission'));return False
            if row['epoch']!=self._epoch() or not is_current():
                reject(StateChangedError('Library or device changed before export capture'));return False
            if w._shutting_down or self.owner.stopping:
                reject(StateChangedError('Export capture stopped during shutdown'));return False
            if w._state_maintenance or getattr(w,'_state_publication',False):return False
            token=row['token'];tags=w.tag_controller
            if not tags.reserve_state_commit(token):return False
            self.token=token;w._state_publication=True
            try:payload,expected,missing=row['capture']()
            except Exception as exc:
                if self._checkpoints and self._checkpoints[0] is row:self._checkpoints.popleft()
                self.token=None;w._state_publication=False;tags.release_state_commit(token)
                reject(exc);return False
            repository=w._state_repository
            worker=_CheckpointTask(repository,expected,tuple(missing),payload,row['validate'])
            row['worker']=worker
            def complete(task):
                if self.token is not token:return
                try:
                    w._state_publication=False
                    if isinstance(task.result,Exception):row['failed'](task.result)
                    elif row['cancelled'] or row['epoch']!=self._epoch() or not is_current():
                        row['failed'](StateChangedError('Export capture no longer owns its request'))
                    elif not repository.current_verification(task.result):
                        row['failed'](StateChangedError('Canonical state changed before export capture completed'))
                    elif row['with_verification']:row['completed'](task.payload,task.result)
                    else:row['completed'](task.payload)
                finally:
                    if self._checkpoints and self._checkpoints[0] is row:self._checkpoints.popleft()
                    self.token=None;tags.release_state_commit(token);self._schedule_preferences()
            self.owner.start(worker,complete);return True
        except Exception as exc:
            reject(exc);return False

    def _submit(self,replacements,removals,committed,failed,*,publish_gui=True,current=None,expected_queues=None,
                prepared_patch=None,library_cache=None,verified=None,prepare=None, native_acks=()):
        w=self.window
        if self._active or getattr(w,'_state_publication',False):return False
        if library_cache is not None and self.owner.stopping:return False
        def is_current():
            try:return current is None or current() is True
            except Exception:
                LOG.exception('Could not verify current state publication ownership')
                return False
        if not is_current():
            failed(StateChangedError('Library details changed before saving'));return True
        removals=tuple(removals);paths=(*replacements,*removals)
        if any(not path or path[0] not in _ROOTS for path in paths):
            raise ValueError('Metadata commit exceeds its canonical state roots')
        if any(len(path)<2 for path in removals):
            raise ValueError('Metadata commit cannot remove a canonical state root')
        repository=w._state_repository
        # Legacy v1 upgrades retain their original complete source/ACK route.
        # Prepared native requests also retain their existing ACK owner.
        # Unprepared v2 queues can gain a worker-prepared presentation owner.
        prep_path=('settings','pending_prep_edits')
        prepare_prep=(prep_path in replacements and all(
            isinstance(job,dict) and job.get('version')==2 and job.get('prepared') is None
            for queue in (w.settings.get('pending_prep_edits',()), replacements[prep_path])
            for job in queue))
        prep_capture=None
        if prepare_prep:
            from soundbox.prep_grid_admission import capture_queue
            owned=getattr(w,'_prep_owned_queue',None)
            if owned is not None and w.settings.get(prep_path[1]) is getattr(owned,'queue',None):
                try:
                    prep_capture=capture_queue(owned)
                    if prep_capture.owned.repository is not repository:
                        raise StateChangedError('Prep publication belongs to another canonical repository')
                except StateChangedError as error:
                    failed(error)
                    return True
        if expected_queues is not None:
            if (not isinstance(expected_queues,dict) or any(type(key) is not str or not key
                    or not isinstance(options,list) or not 1<=len(options)<=4
                    or any(not isinstance(queue,list) or len(queue)>256 for queue in options)
                    for key,options in expected_queues.items())):
                raise ValueError('Source queue guards require bounded exact canonical alternatives')
            expected_queues=deepcopy(expected_queues)
        patch=(None if prepare is not None else prepared_patch if prepared_patch is not None
               else repository.prepare_patch(replacements,removals))
        token=object();self.token=token;w._state_publication=True
        tags=w.tag_controller
        if self._save_token is not None and self._save_token is getattr(tags,'_state_commit_token',None):
            token=self._save_token;self.token=token;self._save_token=None
        elif not tags.reserve_state_commit(token):
            self.token=None;w._state_publication=False;return False

        # An older disposable publisher must finish before this transaction can
        # replace its cache. New publishers yield to the canonical interlock.
        predecessors=getattr(w,'_cache_tasks',None) if verified is not None else None
        ready=threading.Event() if predecessors is not None and predecessors.pending else None
        if ready is not None:predecessors.drained.connect(ready.set)

        def complete(result,publication=None,publication_error=None):
            if self.token is not token:return
            try:
                # Worker has joined. Release the state interlock before the
                # continuation; the separate source token stays owned until it
                # returns, so no other domain can interleave a native write.
                w._state_publication=False
                if native_acks and not isinstance(result, Exception):
                    from .native_ack import schedule_retirement
                    schedule_retirement(w, native_acks)
                if isinstance(result,Exception):failed(result)
                elif w._state_repository is not repository or not repository.current_commit(result):
                    attention=StatePublicationChangedError('Details were saved; the canonical owner changed before publication')
                    attention.commit=result
                    failed(attention)
                elif not is_current():
                    attention=StatePublicationChangedError('Details were saved; newer library/view state was retained')
                    attention.commit=result
                    failed(attention)
                elif publication_error is not None:
                    attention=StatePublicationChangedError('Details were saved; GUI preparation needs attention: '+str(publication_error))
                    attention.commit=result
                    attention.__cause__=publication_error
                    failed(attention)
                else:
                    if publish_gui:
                        if publication is not None:
                            if publication.commit is not result:
                                raise StateChangedError('Prepared GUI leaves lost their exact committed result')
                            apply_gui_edits(w,publication.replacements,publication.removals)
                            if publication.prep_owned is not None:
                                w._prep_owned_queue=publication.prep_owned
                        else:
                            apply_gui_patch(w,result.patch)
                    if result.backup_warning:
                        LOG.warning('Library saved, but rotating backup failed: %s',result.backup_warning)
                    self._continuation_token=token
                    try:committed()
                    finally:self._continuation_token=None
            finally:
                if ready is not None:predecessors.drained.disconnect(ready.set)
                self.token=None
                tags.release_state_commit(token)
                self._schedule_preferences()

        if self.owner.stopping:
            if prepare is not None:
                self.token=None;w._state_publication=False;tags.release_state_commit(token)
                return False
            # Shutdown/maintenance still reconciles already admitted source
            # work. Browsing has ended; never discard its durable continuation.
            if verified is not None:
                owner=TaskOwner(self);worker=_CommitTask(repository,patch,expected_queues,library_cache,
                                                        verified=verified,ready=ready,
                                                        prepare_prep=prepare_prep,prep_capture=prep_capture,native_acks=native_acks)
                w._oneshots=getattr(w,'_oneshots',[]);w._oneshots.append(worker)
                owner.start(worker,lambda task:complete(task.result,task.publication,task.publication_error))
                try:owner.drain()
                finally:
                    if worker in w._oneshots:w._oneshots.remove(worker)
                    owner.deleteLater()
                return True
            try:
                result=_checked_commit(repository,patch,expected_queues,library_cache,native_acks=native_acks)
            except Exception as exc:result=exc
            complete(result);return True
        worker=_CommitTask(repository,patch,expected_queues,library_cache,verified=verified,ready=ready,
                           prepare_prep=prepare_prep,prep_capture=prep_capture,prepare=prepare,native_acks=native_acks)
        self.owner.start(worker,lambda task:complete(task.result,task.publication,task.publication_error))
        return True

"""Verified refresh snapshots share the canonical save lane and recovery journal."""
import logging

from PySide6.QtCore import QEventLoop,QObject,QTimer

from soundbox import graveyard
from soundbox.state_io import StateChangedError
from .state_commit import StateCommitter,prepare_cache_patch
from .task_owner import TaskOwner
from .workers import OneShotTask

LOG=logging.getLogger('soundbox')


class GraveyardPresentation(QObject):
    def __init__(self,window):
        super().__init__(window);self.window=window
        self.requested=None;self.active=False;self.error='';self.closing=False
        self._committer=None
        self._deferred_refresh=None
        self._prepared=None;self._source_epoch=0
        self.tasks=TaskOwner(self);self.tasks.drained.connect(self._drained)
        self.timer=QTimer(self);self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.pump)
        window.tag_controller.idle.connect(self.schedule)
        window.tag_controller.changed.connect(self._source_changed)
        window._cache_tasks.drained.connect(self.schedule)

    def handles(self,library):
        return bool(library.source_kind=='rekordbox-db'
                    and self.window.settings.get(graveyard.DISPOSAL_KEY))

    def request(self,library,inputs,rows,*,key):
        w=self.window
        if self.closing or w._shutting_down or w._state_maintenance:return
        self.requested=(library,inputs,rows,key);self.error='';self.schedule()

    def _source_changed(self):
        tags=self.window.tag_controller
        if tags.busy or tags.checking:self._source_epoch+=1
        self.schedule()

    def _drained(self):
        if self.closing:return
        w=self.window;pending=w._libcache_pending;w._libcache_pending=None
        if pending is not None:w._start_library_cache(pending)
        self.schedule()

    def _watch(self,worker,callback=None):
        # Backup/Restore and shutdown already drain this shared inventory,
        # including tasks whose finished callback has not yet been delivered.
        w=self.window;w._oneshots=getattr(w,'_oneshots',[]);w._oneshots.append(worker)
        def retired(job):
            try:
                if callback is not None:callback(job)
            finally:
                if job in w._oneshots:w._oneshots.remove(job)
        self.tasks.adopt(worker,retired);worker.start()

    def defer_refresh(self,library,options):
        w=self.window;repository=w._state_repository
        previous=self._deferred_refresh
        if previous is not None and previous[1].get('selection_path') is not None and options.get('selection_path') is None:
            return
        self._deferred_refresh=(library,options,repository,repository.generation,repository.area.generation,w.lib)

    def _deliver_refresh(self):
        pending=self._deferred_refresh;self._deferred_refresh=None
        if pending is None:return
        library,options,repository,generation,area_generation,previous=pending;w=self.window
        if (self.closing or w._shutting_down or w._state_maintenance or w.lib is not previous
                or w._state_repository is not repository
                or (repository.generation,repository.area.generation)!=(generation,area_generation)):return
        w._on_refresh_done(library,**options)

    def schedule(self,*_args):
        w=self.window
        if w._libcache_pending is not None and not w._state_publication and not self.closing and not self.tasks.pending:
            QTimer.singleShot(0,self,self._resume_cache)
        if self.requested is not None and not self.closing and not self.error:
            self.timer.start(0)

    def _resume_cache(self):
        w=self.window
        if self.closing or w._state_publication or self.tasks.pending:return
        pending=w._libcache_pending;w._libcache_pending=None
        if pending is w.lib and pending is not None:w._start_library_cache(pending)

    def _owns_observation(self,request,library,repository,epoch,source_epoch):
        w=self.window
        return (self.requested is request and not self.closing and not w._shutting_down
                and not w._state_maintenance and w.lib is library
                and w._state_repository is repository
                and (repository.generation,repository.area.generation)==epoch
                and self._source_epoch==source_epoch
                and w._rekordbox_source_verified and w.tag_controller.verified)

    def _retry_stale(self,error,request,library,repository,epoch,source_epoch,revision):
        # Only another in-process canonical revision permits recapture. An
        # unchanged recipe failing disk identity needs reconciliation, not an
        # endless automatic worker loop. Restore/source generations never rebase.
        if (isinstance(error,StateChangedError)
                and self._owns_observation(request,library,repository,epoch,source_epoch)
                and repository.capture_save_revision()!=revision):
            self._prepared=None;self.error='';self.schedule();return True
        return False

    def pump(self):
        w=self.window;request=self.requested
        if request is None or self.active or self.closing or self.error or self.tasks.pending:return
        library,inputs,rows,key=request
        if (w._shutting_down or w._state_maintenance or w.lib is not library
                or not w._rekordbox_source_verified or not w.tag_controller.verified):
            self.requested=None;return
        # The old helper publisher does not share the canonical lock. Its joined
        # retirement must precede admission of any paired publication.
        if (w._libcache_worker is not None or w._cache_tasks.pending or w._state_publication
                or w._refresh_worker is not None or w.tag_controller.owned):return
        service=getattr(w,'_cache_process',None)
        if service is None or not service.available:return
        if w._state_committer is None:w._state_committer=StateCommitter(w)
        committer=w._state_committer
        if self._committer is not committer:
            committer.owner.drained.connect(self.schedule);self._committer=committer
        if committer._active or committer.direct_active:return
        repository=w._state_repository
        epoch=(repository.generation,repository.area.generation)
        source_epoch=self._source_epoch
        if self._prepared is None or self._prepared[0] is not request:
            revision=repository.capture_save_revision()
            patch=repository.prepare_patch({('settings',graveyard.PRESENTATION_KEY):
                w.settings.get(graveyard.PRESENTATION_KEY)})
            def prepare():
                try:return prepare_cache_patch(repository,patch,library,service)
                except StateChangedError as exc:return exc
            worker=OneShotTask(prepare,log_label='Graveyard snapshot preparation')
            def prepared(job):
                if self.closing or self.requested is not request:return
                if w._shutting_down or w._state_maintenance or job.cancellation.is_set():
                    self.requested=None;return
                if not self._owns_observation(request,library,repository,epoch,source_epoch):
                    self.requested=None;return
                if isinstance(job.result,Exception):
                    if self._retry_stale(job.result,request,library,repository,epoch,source_epoch,revision):return
                    self.error=str(job.result)
                    LOG.warning('Graveyard snapshot preparation failed: %s',job.result)
                    return
                self._prepared=(request,job.result,repository,epoch,source_epoch,revision)
            self._watch(worker,prepared);return
        _request,(patch,payload),prepared_repository,prepared_epoch,prepared_source,revision=self._prepared
        if (prepared_repository is not repository or prepared_epoch!=epoch or prepared_source!=source_epoch):
            self._prepared=None;self.requested=None;return
        def current():
            return (w._state_repository is repository and w.lib is library
                    and (repository.generation,repository.area.generation)==epoch
                    and self._source_epoch==source_epoch
                    and w._rekordbox_source_verified and w.tag_controller.verified)
        def committed():
            self.active=False
            if self.requested is request:self.requested=None
            self.error='';self._prepared=None
            if ((key is not None or inputs is not None)
                    and not self.closing and not w._shutting_down and not w._state_maintenance):
                def checkpoint():
                    private = {tid: dict(row) for tid, row in rows.items()}
                    return service.write_browser(inputs, private, key=key)
                browser=OneShotTask(checkpoint, log_label='Prepared browser row checkpoint')
                self._watch(browser)
            self._deliver_refresh()
        def failed(error):
            self.active=False
            if self._retry_stale(error,request,library,repository,epoch,source_epoch,revision):return
            if self.requested is request:
                if not current():self.requested=None
                else:self.error=str(error)
            LOG.warning('Graveyard snapshot publication failed: %s',error)
            self._prepared=None
            self._deliver_refresh()
        self.active=True
        try:
            accepted=committer.submit_prepared_cache(patch,payload,committed,failed,current=current)
        except (OSError,ValueError,TypeError,RuntimeError) as exc:
            failed(exc);return
        if not accepted:self.active=False

    def stop(self):
        # An admitted canonical continuation still finishes and publishes its
        # receipt to RAM before final shutdown preference/full-state saves.
        self.closing=True;self.timer.stop();self.requested=None
        self._deferred_refresh=None;self._prepared=None;self.tasks.stop()

    def finish_pair(self):
        """An accepted synchronous edit may wait for the short disk transaction.

        Preparation and row encoding never enter this wait. Qt keeps delivering
        paint/timer/worker events while the caller retains its staged edit.
        """
        if not self.active:return
        loop=QEventLoop();committer=self._committer;owner=committer.owner
        with committer.synchronous_priority():
            owner.drained.connect(loop.quit)
            try:
                while self.active or committer._active:
                    loop.exec(QEventLoop.ExcludeUserInputEvents)
            finally:owner.drained.disconnect(loop.quit)

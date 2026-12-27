"""Read-only format inventory and recovery of earlier Collection conversions."""
from copy import deepcopy
import json
import hashlib
import logging
import math
from pathlib import Path
import stat
from uuid import uuid4

from PySide6.QtCore import QObject,QTimer

from soundbox import analysis,cdj_compatibility as compatibility,media_conversion_jobs as jobs,imports
from soundbox.media_conversion_store import ConversionStore,load_authority
from soundbox.rekordbox_write import assert_rekordbox_closed,WriteProofError
from soundbox.state_repository import StateChangedError, VerificationChanged
from soundbox.state_io import atomic_bytes
from .native_permissions import capture_attention, attention_reason
from .task_owner import TaskOwner,DeferredCall
from .workers import OneShotTask

LOG=logging.getLogger('soundbox')
_CACHE_SCHEMA=1


class PathChangeOwnership:
    """Own native path transitions through ACK, including interrupted restarts.

    Only a joined source-lane observation can prove a saved policy job never
    created transition evidence. Error text alone cannot release that owner.
    """
    def __init__(self,controller):
        self.controller=controller;self.reserved={};self.observed=None;self.checking=False

    @staticmethod
    def _key(job):
        return (job['source'],job['library_id'],job['id'],job['path'],tuple(job['ids']),
                tuple((ref['id'],ref['uuid']) for ref in job['native']))

    def reserve(self,job):
        if Path(job['path']).suffix.lower()!='.wav':
            key=self._key(job);self.reserved[key]=job;self.observed=None

    def settle(self,job,*,unresolved=False):
        key=self._key(job)
        if not unresolved:self.reserved.pop(key,None)

    def blocks(self,jobs,track_id=None,*,any_source=False,native_only=True):
        c=self.controller;w=c.window;lib=w.lib
        source=(str(lib.source),lib.source_library_id) if lib is not None else None
        def relevant(job):
            return ((any_source or (job['source'],job['library_id'])==source)
                    and (not native_only or job['native']) and (track_id is None or track_id in job['ids']))
        if any(relevant(job)
               for job in self.reserved.values()):return True
        selected=[job for job in jobs if Path(job['path']).suffix.lower()!='.wav']
        query={self._key(job) for job in selected if relevant(job)}
        if not query:return False
        repository=getattr(w,'_state_repository',None)
        epoch=(repository,getattr(repository,'generation',None),getattr(getattr(repository,'area',None),'generation',None))
        digest=hashlib.sha256()
        for job in selected:digest.update(json.dumps(self._key(job),separators=(',',':')).encode())
        stamp=digest.hexdigest()
        if self.observed is not None and self.observed[:2]==(epoch,stamp):
            blocked=self.observed[2]
            return bool(query&blocked)
        if (not self.checking and not c.closing and not w._shutting_down and not w._state_maintenance
                and not getattr(w,'_state_publication',False)):
            from soundbox.media_transition import capture_media_transitions,MediaTransitionPending,MediaTransitionChanged
            captured=deepcopy(selected)
            def work():
                blocked=set()
                for job in captured:
                    try:capture_media_transitions(c.tags.data_root,job['source'],job['library_id'],[job])
                    except (MediaTransitionPending,MediaTransitionChanged):blocked.add(self._key(job))
                return frozenset(blocked)
            def finished(task):
                self.checking=False
                if task.error:return
                now=getattr(w,'_state_repository',None)
                current_epoch=(now,getattr(now,'generation',None),getattr(getattr(now,'area',None),'generation',None))
                if current_epoch!=epoch or c.closing:return
                self.observed=(epoch,stamp,task.result)
            self.checking=True
            if not c.tags.run_media_job(work,finished):self.checking=False
        return True


def finish_conversion_locator(receipt,library,data_root,*,readback=None):
    """Join the separately authorized locator save before any canonical ACK."""
    if receipt.get('native') and receipt.get('target',receipt['path'])!=receipt['path']:
        from soundbox.rekordbox_locator_store import LocatorStore,load_authority as locator_authority
        authority=locator_authority(data_root/'rekordbox-media-locator-authority.json',library.source,library.source_library_id)
        if authority is None:raise WriteProofError('Converted file is safe; its database update needs matching permission')
        LocatorStore(authority,data_root).relocate_conversion(receipt)
    if readback is not None and receipt.get('target',receipt['path'])!=receipt['path']:
        fresh=readback(library)
        if (fresh.source_kind!='rekordbox-db'
                or (str(fresh.source),fresh.source_library_id)!=(str(library.source),library.source_library_id)):
            raise WriteProofError('Converted file is safe; its library readback needs reconciliation')
        refs={(row['id'],row['uuid']) for row in receipt.get('native',[])}
        target=receipt['target']
        for track in fresh.tracks_by_id.values():
            if ((track.native_id,track.source_uuid) in refs and str(track.path)==target
                    and (track.source_native_path or str(track.path))==target):
                # Preserve the observed locator transition's explicit raw scalar
                # even when the fresh DB-only reader uses an implicit equal path.
                track.source_native_path=target
        return {**receipt,'library':fresh}
    return receipt


def publish_conversion_paths(library,job,receipt):
    """Present only exact selected native rows after locator and durable ACK."""
    target=receipt.get('target',receipt['path'])
    if target==receipt['path']:return
    refs={(row['id'],row['uuid']) for row in receipt.get('native',[])}
    paths=jobs.native_paths(receipt,{native:uuid for native,uuid in refs})
    for local in job['ids']:
        track=library.tracks_by_id.get(local)
        if (track is not None and (track.native_id,track.source_uuid) in refs
                and str(track.path) in (job['path'],target)
                and (track.source_native_path or str(track.path)) in (paths[track.native_id],target)):
            track.location_uri=Path(target).as_uri();track.source_native_path=target
            track.size=receipt['size'];track.kind='WAV'


def refresh_conversion_player(window,job,receipt):
    """A later deck load retains its own source, native identity and path."""
    pb=getattr(window,'player_bar',None);library=window.lib
    if pb is None or library is None or (str(library.source),library.source_library_id)!=(job['source'],job['library_id']):return
    local=pb.current_track();target=receipt.get('target',receipt['path'])
    if local not in job['ids'] or getattr(pb,'_src_path','') not in (job['path'],target):return
    current=library.tracks_by_id.get(local)
    refs={(ref['id'],ref['uuid']) for ref in job['native']}
    if (current is None or str(current.path)!=target or
            ((current.native_id,current.source_uuid) not in refs if refs else current.source_uuid or not current.imported)):return
    navigation=vars(window).get('_playback_navigation')
    if navigation is not None:
        cursor=navigation.committed
        if cursor is None or cursor.entry.song[0]!=local or not cursor.order.valid(library,cursor.index):return
    if target!=job['path']:pb._src_path=target
    record=window.settings.get('analysis_results',{}).get(analysis.result_key(target))
    if record:pb.detected_analysis=record;pb._analysis_parts.update(_detected_sha256=record['sha256'],_detected_epoch=record['epoch'])
    pb.refresh_audio_detail(target)


def rebind_conversion_playback(window,job,receipt,previous_tracks):
    target=receipt.get('target',receipt['path'])
    if target==job['path']:return
    refs={ref['id']:ref['uuid'] for ref in receipt.get('native',[])}
    paths=jobs.native_paths(receipt,refs)
    for local,previous in previous_tracks.items():
        pin=previous[1];native,uuid,raw=pin[1],pin[2],pin[5]
        witness={}
        if raw not in ('',job['path']) and refs.get(native)==uuid and paths.get(native)==raw:
            witness['native_reference']=dict(id=native,uuid=uuid,path=raw)
        window._rebind_playback_path(local,job['path'],target,previous=previous,**witness)


def _media_context(library,hidden,removals):
    return (str(library.source),library.source_kind,library.source_library_id,
            frozenset(hidden),frozenset((key,frozenset(bag)) for key,bag in removals.items()))


def _media_inventory(library,hidden,removals):
    """Detached scheduling identities; no filesystem/media proof or permission."""
    context=_media_context(library,hidden,removals)
    excluded=context[3]|frozenset(tid for _key,bag in context[4] for tid in bag)
    inventory=[];tracks=[]
    for track in library.tracks_by_id.values():
        path=str(track.path)
        inventory.append((track.track_id,path,track.location_uri,track.native_id,track.source_uuid,
                          track.source_native_path,track.size,track.kind,track.imported))
        if track.track_id not in excluded:
            tracks.append(dict(id=track.track_id,path=path,
                native=dict(id=track.native_id,uuid=track.source_uuid) if track.source_uuid else None))
    return (context,frozenset(inventory)),tracks


def _cache_digest(entries):
    return hashlib.sha256(json.dumps(entries,sort_keys=True,allow_nan=False,
                                    separators=(',',':')).encode()).hexdigest()


def _load_format_cache(path,source,library_id):
    """Technical display hints only; source publication always inspects anew."""
    try:
        if path.is_symlink() or path.stat().st_size>16*1024**2:return {}
        data=json.loads(path.read_bytes());entries=data['entries']
        if (data.get('schema')!=_CACHE_SCHEMA or data.get('source')!=source
                or data.get('library_id')!=library_id or not isinstance(entries,dict)
                or _cache_digest(entries)!=data.get('sha256')):return {}
        result={}
        profiles={('wav','pcm_s16le'):(16,),('wav','pcm_s24le'):(24,),
                  ('aiff','pcm_s16be'):(16,),('aiff','pcm_s24be'):(24,),
                  ('mp3','mp3'):(0,),('m4a','aac'):(0,16,24,32)}
        for canonical,entry in entries.items():
            if (not isinstance(canonical,str) or not Path(canonical).is_absolute()
                    or str(Path(canonical))!=canonical or '..' in Path(canonical).parts
                    or '\0' in canonical or not isinstance(entry,dict)):continue
            epoch,facts=entry.get('epoch'),entry.get('facts')
            if (not isinstance(epoch,list) or len(epoch)!=5
                    or any(type(value) is not int or value<0 for value in epoch)
                    or not epoch[1] or not epoch[2] or not isinstance(facts,dict)
                    or facts.get('profile')!=compatibility.PROFILE or facts.get('status')!='compatible'
                    or facts.get('sample_rate') not in (44100,48000) or facts.get('channels') not in (1,2)
                    or facts.get('bits') not in profiles.get((facts.get('family'),facts.get('codec')),())
                    or type(facts.get('duration')) not in (int,float)
                    or not math.isfinite(facts['duration']) or facts['duration']<=0):continue
            # Never reuse cached track membership/native IDs. A fresh scan
            # binds these facts to current tracks only after exact stat checks.
            result[canonical]=dict(epoch=epoch,facts=facts)
        return result
    except (OSError,ValueError,KeyError,TypeError):return {}


def _save_format_cache(path,source,library_id,entries):
    try:
        if path.is_symlink():return
        data=dict(schema=_CACHE_SCHEMA,source=source,library_id=library_id,
                  entries=entries,sha256=_cache_digest(entries))
        atomic_bytes(path,json.dumps(data,allow_nan=False).encode())
    except (OSError,ValueError,TypeError) as exc:
        LOG.warning('Technical media cache could not be saved: %s',exc)


class MediaConversionController(QObject):
    def __init__(self,window,*,factory=None):
        super().__init__(window);self.window=window;self.tags=window.tag_controller
        self.factory=factory;self.closing=False;self.active=set();self.tasks=TaskOwner(self)
        self._production_permission_admission = factory is None
        self._permission_attention = None
        self.cache={};self._cache_identity=None;self.scan_again=False
        self._facts_context=None;self._scan_context=None
        self.path_changes=PathChangeOwnership(self)
        self._path_observation=DeferredCall(self._prepare_path_observation,self)
        self.scan_timer=QTimer(self);self.scan_timer.setSingleShot(True);self.scan_timer.setInterval(500)
        self.scan_timer.timeout.connect(self.scan)
        self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.setInterval(1000);self.timer.timeout.connect(self.pump)
        self.tags.idle.connect(self.schedule)

    @property
    def pending(self):return self.window.settings.get(jobs.KEY,[])

    @property
    def selected_pending(self):
        from .source_jobs import selected
        return selected(self.pending,self.window.lib)

    def converting(self,tid):return tid in self.active

    def path_change_pending(self,track_id=None):
        return self.path_changes.blocks(self.pending,track_id)

    def _prepare_path_observation(self):
        if (self.closing or not self.tags.verified or self.window._shutting_down or self.window._state_maintenance
                or getattr(self.window,'_state_publication',False)):return
        try:
            jobs.validate(self.pending);self.path_changes.blocks(self.pending,any_source=True,native_only=False)
        except (ValueError,KeyError,TypeError,AttributeError):return

    def facts(self,tid):
        lib=self.window.lib
        return getattr(lib,'media_facts',{}).get(tid) if lib else None

    def _publish_facts(self):
        lib=self.window.lib
        if lib:
            context=_media_context(lib,self.window.hidden,self.window.removals)
            excluded=context[3]|frozenset(tid for _key,bag in context[4] for tid in bag)
            facts={}
            if self._cache_identity==(str(lib.source),lib.source_library_id):
                for path,entry in self.cache.items():
                    if entry['facts']['status']!='compatible':continue
                    for captured in entry['tracks']:
                        track=lib.tracks_by_id.get(captured['id'])
                        if track is None or track.track_id in excluded or str(track.path)!=captured['path']:continue
                        native=dict(id=track.native_id,uuid=track.source_uuid) if track.source_uuid else None
                        if native!=captured['native']:continue
                        facts[track.track_id]=dict(path=path,epoch=entry['epoch'],facts=entry['facts'])
            lib.media_facts=facts;self._facts_context=context

    def rebind_prepared_library(self,previous,incoming):
        """Preserve format hints after the caller's complete media compatibility check.

        This handoff deliberately does not traverse tracks or touch media. A
        worker still compares its complete captured scalar inventory once on
        completion, and real conversion revalidates its own files/native rows.
        """
        context=_media_context(incoming,self.window.hidden,self.window.removals)
        same_scope=(str(previous.source),previous.source_kind,previous.source_library_id)==context[:3]
        known=self._facts_context if self._facts_context is not None else self._scan_context
        compatible=same_scope and (known is None or known==context)
        incoming.media_facts=(getattr(previous,'media_facts',{})
            if compatible and self._facts_context==context else {})
        return compatible

    def authority(self,lib):
        return load_authority(self.tags.data_root/'rekordbox-media-conversion-authority.json',lib.source,lib.source_library_id)

    def discover(self):
        w=self.window
        if (self.closing or not w.lib or w.lib.source_kind!='rekordbox-db' or not self.tags.verified
                or not self.factory and (getattr(w,'_isolated',True) or self.authority(w.lib) is None)):return
        if (self._production_permission_admission and self.factory is None
                and self.tags.native_permission_intent_required(w.lib, 'conversion')):
            return  # A scoped import grant is not whole-Collection conversion consent.
        self.scan_again=True;self.scan_timer.start()

    def schedule(self):
        if not self.closing:self._path_observation.schedule();self.timer.start()

    def scan(self):
        w=self.window
        if self.closing or w._shutting_down or not self.scan_again:return
        if self.tasks.pending or self.active or w._refresh_worker is not None:self.scan_timer.start();return
        lib=w.lib;inventory,tracks=_media_inventory(lib,w.hidden,w.removals)
        self._scan_context=inventory[0]
        identity=(str(lib.source),lib.source_library_id)
        prior=deepcopy(self.cache) if self._cache_identity==identity else {}
        load_saved=self._cache_identity!=identity
        cache_path=self.tags.data_root/'media-format-cache.json'
        self.scan_again=False
        def work():
            from mutagen import MutagenError
            known=_load_format_cache(cache_path,*identity) if load_saved else prior
            result={}
            for track in tracks:
                if worker.cancellation.is_set():break
                path=Path(track['path'])
                try:
                    path=path.resolve(strict=True);s=path.stat();epoch=analysis.identity(s);key=str(path)
                    if key in result:result[key]['tracks'].append(track);continue
                    if getattr(s,'st_flags',0)&getattr(stat,'SF_DATALESS',0x40000000):
                        facts=dict(status='deferred',reason='Cloud file is not local')
                    elif known.get(key,{}).get('epoch')==epoch and known[key]['facts'].get('status')=='compatible':
                        facts=known[key]['facts']
                    else:facts=compatibility.inspect(path)
                    result[key]=dict(epoch=epoch,facts=facts,tracks=[track])
                except (OSError,RuntimeError,ValueError,MutagenError) as exc:
                    result[str(path)]=dict(epoch=None,facts=dict(status='error',reason=str(exc)),tracks=[track])
            if not worker.cancellation.is_set():_save_format_cache(cache_path,*identity,result)
            return result
        worker=OneShotTask(work,log_label='Audio format check')
        def finished(task):
            if self.closing or w._shutting_down:return
            if w.lib is None or _media_inventory(w.lib,w.hidden,w.removals)[0]!=inventory:
                self.discover();return
            if isinstance(task.result,Exception):w._flash_status('Audio format check needs attention — '+str(task.result),10);return
            self.cache=task.result;self._cache_identity=identity
            self._publish_facts()
            if self._production_permission_admission and self.factory is None and (self.authority(w.lib) is None
                    or self.tags.native_permission_intent_required(w.lib, 'conversion')):
                return
            queue=deepcopy(self.pending);jobs.validate(queue);known={j['path'] for j in queue}
            from .source_jobs import foreign_conversion_paths,conversion_paths
            try:foreign=foreign_conversion_paths(w.settings,identity)
            except (ValueError,WriteProofError,KeyError,TypeError) as exc:
                w._flash_status('Saved conversion ownership needs attention — '+str(exc),10);return
            for job in queue:
                if ((job['source'],job['library_id'])==identity and job['error']
                        and self.cache.get(job['path'],{}).get('facts',{}).get('status')=='compatible'
                        and (self.tags.data_root/'media-conversion-originals'/job['id']/'receipt.json').is_file()):
                    job['error']=''
            candidates=() if compatibility.COLLECTION_RECOVERY_ONLY else self.cache.items()
            for path,entry in candidates:
                if entry['facts']['status']!='convert' or path in known or conversion_paths(path)&foreign:continue
                ids=[t['id'] for t in entry['tracks']];native=[t['native'] for t in entry['tracks'] if t['native']]
                queue.append(dict(id=str(uuid4()),source=str(lib.source),library_id=lib.source_library_id,
                                  path=path,ids=ids,native=native,error=''));known.add(path)
            if queue!=self.pending:
                previous=w.settings.get(jobs.KEY);w.settings[jobs.KEY]=queue
                if not w._save_state():
                    if previous is None:w.settings.pop(jobs.KEY,None)
                    else:w.settings[jobs.KEY]=previous
                    w._flash_status('Audio conversion was not started because its queue could not be saved',10);return
            self.schedule()
            if self.scan_again:self.scan_timer.start()
        self.tasks.adopt(worker,finished);worker.start()

    def pump(self):
        w=self.window
        if self.closing or w._shutting_down or not self.pending:return
        attention = attention_reason(w, self._permission_attention)
        if attention:
            self.timer.stop()
            w._flash_status(attention, 12)
            return
        try:jobs.validate(self.pending)
        except ValueError as exc:w._flash_status(str(exc),10);return
        if not self.selected_pending:return
        lib=w.lib
        if (not lib or not self.tags.verified or w._state_maintenance or w._refresh_worker is not None
                or getattr(w,'_state_publication',False) or self.tags.state_commit_owned
                or getattr(getattr(w,'_state_committer',None),'pending',False)
                or self.tags.source_job_owned or getattr(w, '_device_blocks_source_drain', w._device_operation_owned)()):
            self.schedule();return
        from .source_jobs import foreign_conversion_paths,conversion_paths,scope
        try:foreign=foreign_conversion_paths(w.settings,scope(w.lib))
        except (ValueError,WriteProofError,KeyError,TypeError) as exc:
            w._flash_status('Saved conversion ownership needs attention — '+str(exc),10);return
        for blocked in self.selected_pending:
            if not blocked['error'] and conversion_paths(blocked['path'])&foreign:
                self.fail(blocked,'Audio conversion overlaps another library’s saved work; intentions retained for review')
        job=next((j for j in self.selected_pending if not j['error']),None)
        if job is None:return
        job = deepcopy(job)
        hidden=set(w.hidden)|{tid for bag in w.removals.values() for tid in bag}
        resume_only=compatibility.COLLECTION_RECOVERY_ONLY or not any(
            tid in lib.tracks_by_id and tid not in hidden for tid in job['ids'])
        # Do not race completed detection/prep publication. New clicks still
        # capture and save their RAM intents while this one source job runs.
        if any((j.get('source'),j.get('library_id'))==(job['source'],job['library_id'])
               and j.get('track_id') in job['ids'] and j.get('state')!='failed'
               for j in w.settings.get('analysis_jobs',[])):
            self.schedule();return
        if Path(job['path']).suffix.lower()!='.wav':
            try:
                waiting=jobs.metadata_relocation_pending(w.settings,job)
            except ValueError as exc:self.fail(job,str(exc));return
            if waiting:
                metadata=getattr(w,'metadata_controller',None)
                if metadata:metadata.schedule()
                self.schedule();return
        transition=[False]
        domains = []
        if not resume_only and self._production_permission_admission and self.factory is None:
            if self.tags.native_permission_intent_required(lib, 'conversion'):
                domains.append('conversion')
            if (job['native'] and Path(job['path']).suffix.lower() != '.wav'
                    and self.tags.native_permission_intent_required(lib, 'locator')):
                domains.append('locator')
        permission = None
        if domains:
            index = next(index for index, row in enumerate(self.pending) if row['id'] == job['id'])
            scope = dict(source=job['source'], library_id=job['library_id'], operation_id=job['id'],
                         path=job['path'], target=str(Path(job['path']).with_suffix('.wav')), native=job['native'])
            permission = self.tags.capture_native_permission_intent(
                lib, tuple(domains), {('settings', jobs.KEY, index): job}, locator_scope=scope)
        def work():
            try:assert_rekordbox_closed()
            except WriteProofError as exc:
                if str(exc)=='Close rekordbox and its background agent before editing':return dict(waiting=True)
                raise
            if permission is not None:
                try:
                    permission()
                except VerificationChanged:
                    return dict(permission_recheck=True)
                except StateChangedError as exc:
                    return dict(permission_attention=str(exc))
            try:
                self.tags._recover_pending(lib)
                if resume_only and self.factory is None:
                    folder=self.tags.data_root/'media-conversion-originals'/job['id']
                    if not folder.exists() and not folder.is_symlink():return dict(unstarted=True)
                store=self.factory(lib) if self.factory else ConversionStore(self.authority(lib),self.tags.data_root)
                for tid in job['ids']:w._prepare_grid_cache(tid)
                try:result=store.convert(job['path'],job['id'],native=job['native'],resume_only=resume_only)
                finally:
                    folder=getattr(store,'_folder',lambda _op:None)(job['id'])
                    transition[0]=bool(folder is not None and folder.exists())
                if result.get('unstarted'):return result
                return finish_conversion_locator(result,lib,self.tags.data_root,readback=self.tags.readback_library)
            except WriteProofError as exc:
                if str(exc)=='Close rekordbox and its background agent before editing':return dict(waiting=True)
                raise
        def finished(task):
            self.active.clear()
            if not task.error and task.result.get('permission_recheck'):
                self.path_changes.settle(job)
                self.schedule()
                return
            if not task.error and task.result.get('permission_attention'):
                self.path_changes.settle(job)
                self._permission_attention = capture_attention(w, task.result['permission_attention'])
                self.timer.stop()
                w._flash_status(task.result['permission_attention'], 12)
                return
            if task.error:
                self.path_changes.settle(job,unresolved=transition[0])
                self.fail(job,task.error);return
            result=task.result
            if result.get('waiting'):
                self.path_changes.settle(job);self.schedule();return
            previous=dict(w.settings);old_imported=w.imported
            try:
                updated,imported=(dict(w.settings),w.imported) if result.get('unstarted') else jobs.acknowledge(w.settings,w.imported,job,result)
                updated[jobs.KEY]=[j for j in updated.get(jobs.KEY,[]) if j['id']!=job['id']]
                w.settings.clear();w.settings.update(updated);w.imported=imported
                from .state_commit import save_verified_state
                if not save_verified_state(w,result.get('library')):raise OSError('Converted file is safe; its local receipt could not be saved. Retry to finish')
            except (OSError,ValueError) as exc:
                w.settings.clear();w.settings.update(previous);w.imported=old_imported;self.fail(job,str(exc));return
            self.path_changes.settle(job)
            if result.get('unstarted'):self.schedule();return
            same_source=bool(w.lib and (str(w.lib.source),w.lib.source_library_id)==(job['source'],job['library_id']))
            if not self.closing and not w._shutting_down and same_source:
                target=result.get('target',job['path'])
                ids=set(job['ids'])
                if resume_only:
                    from soundbox import shared_imports
                    projected=shared_imports.project(w.lib,w.settings.get(shared_imports.BINDINGS,[]),unavailable={})
                    publish=getattr(w,'_on_refresh_done',None)
                    if publish:publish(projected,prepared_native_ids=())
                    else:w.lib=projected
                from .playback_navigation import song_pin,source_scope
                playback_before={track.track_id:(source_scope(w.lib),song_pin(track))
                    for track in w.lib.tracks_by_id.values()
                    if track.track_id in ids and str(track.path)==job['path']}
                publish_conversion_paths(w.lib,job,result)
                if job['path'] in self.cache:
                    entry=self.cache.pop(job['path']);entry.update(epoch=result['epoch'],facts=result['facts'])
                    for track in entry['tracks']:track['path']=target
                    self.cache[target]=entry
                self._publish_facts()
                if target!=job['path']:imports.inject(w.lib,w.imported,repair_missing=False)
                rebind_conversion_playback(w,job,result,playback_before)
                refresh_conversion_player(w,job,result)
                if target!=job['path']:
                    w._analysis_queue=[entry for entry in w._analysis_queue if entry[1].track_id not in ids]
                    w._resume_analysis_jobs()
                publish=getattr(w,'_on_refresh_done',None)
                if 'library' in result and callable(publish):publish(result['library'],prepared_native_ids=())
                self.schedule()
        if self.tags.foreground_waiting and any(
                tid not in lib.tracks_by_id or lib.tracks_by_id[tid].path != Path(job['path'])
                for tid in job['ids']):
            self.schedule()
            return
        self.active=set(job['ids'])
        self.path_changes.reserve(job)
        if not self.tags.run_media_job(work, finished, targets=tuple(job['ids'])):
            self.path_changes.settle(job);self.active.clear();self.schedule()

    def fail(self,job,message):
        queue=list(self.pending)
        for index,current in enumerate(queue):
            if current['id']==job['id']:queue[index]={**current,'error':message}
        self.window.settings[jobs.KEY]=queue
        self.window._save_state()
        if not self.closing:self.window._flash_status('Audio conversion needs attention — '+message,12)
        self.schedule()

    def stop(self):
        self.closing=True;self._path_observation.stop();self.timer.stop();self.scan_timer.stop();self.tasks.drain()

"""Read-only format inventory and legacy transition evidence."""
from copy import deepcopy
import json
import hashlib
import logging
import math
from pathlib import Path
import stat

from PySide6.QtCore import QObject,QTimer

from soundbox import analysis,cdj_compatibility as compatibility,media_conversion_jobs as jobs
from soundbox.state_io import atomic_bytes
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
        self.controller=controller;self.observed=None;self.checking=False

    @staticmethod
    def _key(job):
        return (job['source'],job['library_id'],job['id'],job['path'],tuple(job['ids']),
                tuple((ref['id'],ref['uuid']) for ref in job['native']))

    def blocks(self,jobs,track_id=None,*,any_source=False,native_only=True):
        c=self.controller;w=c.window;lib=w.lib
        source=(str(lib.source),lib.source_library_id) if lib is not None else None
        def relevant(job):
            return ((any_source or (job['source'],job['library_id'])==source)
                    and (not native_only or job['native']) and (track_id is None or track_id in job['ids']))
        selected = list(jobs)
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
                now=getattr(w,'_state_repository',None)
                current_epoch=(now,getattr(now,'generation',None),getattr(getattr(now,'area',None),'generation',None))
                if current_epoch!=epoch or c.closing:return
                # A failed observer cannot release any reservation. Cache the
                # refusal until the queue or repository changes, just like EIO.
                blocked = frozenset(self._key(job) for job in captured) if task.error else task.result
                self.observed=(epoch,stamp,blocked)
            self.checking=True
            if not c.tags.run_media_job(work,finished):self.checking=False
        return True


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
        self.factory=factory;self.closing=False;self.tasks=TaskOwner(self)
        self.cache={};self._cache_identity=None;self.scan_again=False
        self._facts_context=None;self._scan_context=None
        self.path_changes=PathChangeOwnership(self)
        self._path_observation=DeferredCall(self._prepare_path_observation,self)
        self.scan_timer=QTimer(self);self.scan_timer.setSingleShot(True);self.scan_timer.setInterval(500)
        self.scan_timer.timeout.connect(self.scan)
        self.tags.idle.connect(self._path_observation.schedule)

    @property
    def pending(self):return self.window.settings.get(jobs.KEY,[])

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
        completion. It never writes to a recording.
        """
        context=_media_context(incoming,self.window.hidden,self.window.removals)
        same_scope=(str(previous.source),previous.source_kind,previous.source_library_id)==context[:3]
        known=self._facts_context if self._facts_context is not None else self._scan_context
        compatible=same_scope and (known is None or known==context)
        incoming.media_facts=(getattr(previous,'media_facts',{})
            if compatible and self._facts_context==context else {})
        return compatible

    def _inventory_allowed(self):
        from .native_permissions import has_legacy_authority
        w = self.window
        if self.closing or not w.lib or w.lib.source_kind != 'rekordbox-db' or not self.tags.verified:
            return False
        return self.factory is not None or (
            not getattr(w, '_isolated', True) and has_legacy_authority(self.tags, w.lib, 'conversion'))

    def discover(self):
        if not self._inventory_allowed():
            self.scan_again = False
            return
        self.scan_again = True
        self.scan_timer.start()

    def scan(self):
        w=self.window
        if self.closing or w._shutting_down or not self.scan_again:return
        if not self._inventory_allowed():
            self.scan_again = False
            return
        if self.tasks.pending or w._refresh_worker is not None:self.scan_timer.start();return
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
            if not self._inventory_allowed():return
            if _media_inventory(w.lib,w.hidden,w.removals)[0]!=inventory:
                self.discover();return
            if isinstance(task.result,Exception):w._flash_status('Audio format check needs attention — '+str(task.result),10);return
            self.cache=task.result;self._cache_identity=identity
            self._publish_facts()
            if self.scan_again:
                self.scan_timer.start()
        self.tasks.start(worker, finished)

    def stop(self):
        self.closing = True
        self._path_observation.stop()
        self.scan_timer.stop()
        self.tasks.drain()

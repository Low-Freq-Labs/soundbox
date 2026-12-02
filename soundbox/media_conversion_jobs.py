"""Durable media intents and transfer of the latest saved musical drafts."""
from copy import deepcopy
from pathlib import Path
from uuid import UUID

from . import analysis,prep_edits,alias_intents,source_truth
from .imports import AUDIO_SHA256_KEY
from .native_identity import Binding
from .rekordbox_write import WriteProofError

KEY='media_conversion_jobs'
DONE='media_conversion_receipts'
METADATA='pending_metadata_edits'


def _native_references(rows):
    if not isinstance(rows,list):raise ValueError('Invalid conversion native references')
    refs:dict[str,str]={}
    for row in rows:
        if (not isinstance(row,dict) or set(row)!={'id','uuid'}
                or any(not isinstance(row[key],str) or not row[key] for key in ('id','uuid'))
                or row['id'] in refs and refs[row['id']]!=row['uuid']):
            raise ValueError('Conflicting conversion native references')
        refs[row['id']]=row['uuid']
    return refs


def native_paths(receipt,refs):
    """New receipts carry exact pre-conversion raw rows; legacy stays canonical."""
    paths=receipt.get('native_paths',{native:receipt['path'] for native in refs})
    if (not isinstance(paths,dict) or set(paths)!=set(refs)
            or any(type(raw) is not str or '\0' in raw or not Path(raw).is_absolute() for raw in paths.values())):
        raise ValueError('Invalid conversion native path capture')
    return paths


def metadata_relocation_pending(settings,job,*,target=None):
    """Let immutable same-song native work finish before changing its path.

    This is scheduling only. Frozen plans and captured native requests cannot
    be rewritten using a file-conversion receipt; unrelated rows keep running.
    """
    try:return _metadata_relocation_pending(settings,job,target=target)
    except (KeyError,TypeError,AttributeError) as exc:
        raise ValueError('Saved metadata dependencies need attention before conversion') from exc


def _metadata_relocation_pending(settings,job,*,target=None):
    source=(job['source'],job['library_id']);ids=set(job['ids'])
    queue=settings.get(METADATA,[])
    if not isinstance(queue,list) or any(not isinstance(row,dict) for row in queue):
        raise ValueError('Saved metadata intentions need attention')
    for row in queue:
        fields=('source','library_id','local_id','native_id','track_uuid','path')
        if any(type(row.get(field)) is not str for field in fields) or 'request' not in row:
            raise ValueError('Saved metadata intention identities need attention')
        if ((row.get('source'),row.get('library_id'))==source and row.get('local_id') in ids
                and row.get('path')!=target and row.get('request') is not None):return True
    scope=dict(source=source[0],kind='rekordbox-db',library_id=source[1])
    for name,targets_key in ((source_truth.MIGRATION,source_truth.TARGETS),(alias_intents.NEXT,alias_intents.TARGETS)):
        descriptor=settings.get(name)
        if not isinstance(descriptor,dict) or descriptor.get('scope')!=scope:continue
        targets=settings.get(targets_key,{})
        if not isinstance(targets,dict):raise ValueError('Saved metadata targets need attention')
        if descriptor.get('state')=='building' or descriptor.get('format')=='soundbox-source-truth-building-v1':
            frozen:dict=next(iter(targets.values()),{})
            payload=frozen.get('raw',{}).get('payload',{}) if name==alias_intents.NEXT else frozen.get('payload',{})
            rows=payload.get('tracks',[])
        else:
            plan=descriptor.get('plan',descriptor)
            pending=plan.get('order',[])[plan.get('cursor',0):]+plan.get('unresolved',[])
            rows=[targets[key] for key in pending if key in targets]
        if any(row.get('local_id') in ids and row.get('path')!=target and row.get('uuid') for row in rows):return True
    return False


def _relocated_metadata(settings,job,receipt,refs):
    """Transfer current local intentions/provenance, never native requests."""
    source=(job['source'],job['library_id']);ids=set(job['ids']);path=job['path'];target=receipt['target']
    paths=native_paths(receipt,refs)
    if metadata_relocation_pending(settings,job,target=target):
        raise ValueError('Finish the song’s captured metadata saves before acknowledging its conversion')
    scope=dict(source=source[0],kind='rekordbox-db',library_id=source[1])
    bindings={value['local_id']:value for value in settings.get('native_track_bindings',[])
              if (value['source'],value['library_id'])==source}
    def bound(local,native,uuid):
        if type(native) is not str or type(uuid) is not str or refs.get(native)!=uuid:return False
        binding=bindings.get(local)
        return ((binding['native_id'],binding['native_uuid'])==(native,uuid) if binding else local==native)
    replacements:dict={}
    queue=settings.get(METADATA,[])
    if not isinstance(queue,list):raise ValueError('Saved metadata intentions need attention')
    staged=[];changed=False
    for row in queue:
        if not isinstance(row,dict):raise ValueError('Saved metadata intentions need attention')
        if (row.get('source'),row.get('library_id'))==source and row.get('local_id') in ids:
            native,uuid=row.get('native_id'),row.get('track_uuid')
            old_path=paths.get(native) if type(native) is str and uuid else path
            if ((native,uuid)!=('','') and not bound(row['local_id'],native,uuid)
                    or row.get('path') not in (old_path,target)):
                raise ValueError('Converted song metadata has a different native identity or path')
            if row['path']==old_path:
                if row.get('request') is not None:raise ValueError('Captured metadata requests cannot change their audio path')
                row={**row,'path':target};changed=True
        staged.append(row)
    if changed:replacements[METADATA]=staged
    origins=settings.get(alias_intents.ORIGINS,{})
    if not isinstance(origins,dict):raise ValueError('Saved metadata origins need attention')
    revised=origins
    for local in ids:
        references=[(local,'')]
        binding=bindings.get(local)
        if binding:references.append((binding['native_id'],binding['native_uuid']))
        elif local in refs:references.append((local,refs[local]))
        for native,uuid in references:
            old_path=paths.get(native,path) if uuid else path
            before=dict(local_id=local,native_id=native,uuid=uuid,path=old_path)
            key=alias_intents.key(scope,before);origin=origins.get(key)
            if origin is None:continue
            alias_intents.validate_origins({key:origin})
            if uuid and not bound(local,native,uuid):raise ValueError('Converted metadata origin has a different native identity')
            after={**origin,'path':target};new_key=alias_intents.key(scope,after)
            existing=origins.get(new_key)
            if existing is not None and existing!=after:
                raise ValueError('The converted path already has independent metadata provenance')
            if revised is origins:revised=dict(origins)
            revised.pop(key);revised[new_key]=existing if existing is not None else after
    if revised is not origins:replacements[alias_intents.ORIGINS]=revised
    curation=settings.get(source_truth.CURATION)
    if isinstance(curation,dict) and isinstance(curation.get('active'),dict) and curation['active'].get('scope')==scope:
        active=curation['active'];pins=active.get('pins',{});changed_pins={}
        for local in ids:
            pin=pins.get(local)
            if pin is None:continue
            if not isinstance(pin,dict):raise ValueError('Saved song curation needs attention')
            old_path=paths.get(pin.get('native_id')) if type(pin.get('native_id')) is str else None
            if not bound(local,pin.get('native_id'),pin.get('uuid')) or pin.get('path') not in (old_path,target):
                raise ValueError('Converted song curation has a different native identity or path')
            if pin['path']==old_path:changed_pins[local]={**pin,'path':target}
        if changed_pins:
            replacements[source_truth.CURATION]={**curation,'active':{**active,'pins':{**pins,**changed_pins}}}
    return replacements


def _relocated_bindings(values,job,receipt):
    """Transfer only the admitted native identities after locator success.

    Distinct raw native aliases need their own locator proof. No filesystem
    resolution here can turn a saved binding into that missing authority.
    """
    try:
        if not isinstance(values,list):raise ValueError('Invalid saved native bindings')
        admitted=_native_references(job['native']);returned=_native_references(receipt.get('native',[]))
        if admitted!=returned:raise ValueError('Conversion native receipt differs from its admitted identities')
        ids=set(job['ids']);path=job['path'];target=receipt['target'];paths=native_paths(receipt,admitted)
        staged=[];logical=set();native=set()
        for value in values:
            binding=Binding(**value);binding.validate()
            if (binding.source,binding.library_id)==(job['source'],job['library_id']):
                if binding.local_id in logical or binding.native_id in native:
                    raise ValueError('Conflicting saved conversion binding owners')
                logical.add(binding.local_id);native.add(binding.native_id)
                selected=binding.local_id in ids;referenced=binding.native_id in admitted
                if selected or referenced:
                    if not selected or not referenced or admitted[binding.native_id]!=binding.native_uuid:
                        raise ValueError('Saved logical binding differs from the converted native identity')
                    effective=binding.native_path or binding.canonical
                    if (binding.canonical,effective)==(path,paths[binding.native_id]):
                        value={**value,'canonical':target,'native_path':''}
                        Binding(**value).validate()
                    elif (binding.canonical,effective)!=(target,target):
                        raise ValueError('Saved conversion binding has an unproved path or native alias')
                elif binding.canonical==target:
                    raise ValueError('Conversion target has an independent saved logical binding')
            staged.append(value)
        return staged
    except (KeyError,TypeError,WriteProofError) as exc:
        raise ValueError('Saved conversion bindings need attention; identities are preserved') from exc


def validate(queue):
    if not isinstance(queue,list) or len(queue)>10000:raise ValueError('Invalid media conversion queue')
    seen=set();operations=set()
    for job in queue:
        if (not isinstance(job,dict) or set(job)!={'id','source','library_id','path','ids','native','error'}
                or any(not isinstance(job[k],str) or not job[k] for k in ('id','source','library_id','path'))
                or not isinstance(job['error'],str) or not isinstance(job['ids'],list) or not job['ids']
                or any(not isinstance(tid,str) or not tid for tid in job['ids'])
                or not isinstance(job['native'],list) or job['path'] in seen or job['id'] in operations):
            raise ValueError('Invalid media conversion identity')
        if str(UUID(job['id']))!=job['id'] or not Path(job['path']).is_absolute():raise ValueError('Invalid media conversion path')
        for ref in job['native']:
            if set(ref)!={'id','uuid'} or not all(isinstance(v,str) and v for v in ref.values()):raise ValueError('Invalid native conversion binding')
        seen.add(job['path']);operations.add(job['id'])


def acknowledge(settings,imported,job,receipt):
    """Read GUI-current state, preserving edits made during conversion."""
    # Only replacement namespaces and records belong to this acknowledgement.
    # Unknown settings and unrelated saved songs retain their original owners.
    updated,records=dict(settings),dict(imported)
    if receipt.get('unchanged'):return updated,records
    if (receipt['path']!=job['path'] or receipt['operation_id']!=job['id']):raise ValueError('Media acknowledgement identity changed')
    path=receipt['path'];target=receipt.get('target',path);before,after=receipt['before_sha256'],receipt['after_sha256']
    ids=set(job['ids'])
    def same_source(intent):
        return (intent.get('source'),intent.get('library_id'))==(job['source'],job['library_id'])
    for tid in job['ids']:
        record=records.get(tid)
        if record:
            if str(Path(record['path']).resolve(strict=False))!=path:continue
            record=deepcopy(record);records[tid]=record
            record['size']=receipt['size'];record['path']=target
            record[AUDIO_SHA256_KEY]=after
            if target!=path:record.pop('file_bookmark',None)
    saved=updated.get('analysis_results',{});key=analysis.result_key(path)
    if key in saved:
        saved=dict(saved);updated['analysis_results']=saved
        record=saved[key];analysis.validate_result(record)
        if record['sha256'] not in (before,after):raise ValueError('Saved analysis belongs to different audio')
        duration=receipt['facts']['duration']
        if abs(record['duration']-duration)>1/receipt['facts']['sample_rate']:
            raise ValueError('Converted audio changed the saved analysis timing')
        result=deepcopy(record)
        result.setdefault('conversion_origin',dict(sha256=record['sha256'],epoch=record['epoch'],size=record['size'],duration=record['duration']))
        result.update(path=target,sha256=after,epoch=receipt['epoch'],size=receipt['size'],duration=duration)
        for field in ('grid_draft','cue_draft'):
            if result.get(field):result[field]['base_sha256']=after
        result['media_conversion']=dict(operation_id=job['id'],original=receipt['original'],before_sha256=before,after_sha256=after)
        analysis.validate_result(result)
        new_key=analysis.result_key(target)
        if new_key!=key:
            if new_key in saved:raise ValueError('The new audio path already has independent saved analysis')
            saved.pop(key)
        saved[new_key]=result
    pending=updated.get(prep_edits.KEY,[]);prep_edits.validate(pending)
    pending=list(pending)
    for index,intent in enumerate(pending):
        if not same_source(intent) or intent['track_id'] not in ids:continue
        if intent['path']!=path:continue
        if (intent['prepared'] is not None
                or intent['sha256'] and intent['sha256'] not in (before,after)):
            raise ValueError('Pending musical save cannot be rebound to this conversion')
        intent=deepcopy(intent);pending[index]=intent
        intent.update(path=target,epoch=receipt['epoch'],sha256=after if intent['sha256'] else '')
    prep_edits.validate(pending)
    if prep_edits.KEY in settings:updated[prep_edits.KEY]=pending
    done=updated.get(DONE,{})
    if not isinstance(done,dict):raise ValueError('Invalid media conversion receipts')
    done=dict(done);updated[DONE]=done
    done[job['path']]=dict(operation_id=job['id'],target=target,before_sha256=before,after_sha256=after,
                         original=receipt['original'],epoch=receipt['epoch'],facts=receipt['facts'])
    if target!=path:
        from . import analysis_jobs,shared_imports
        refs=_native_references(job['native'])
        if refs!=_native_references(receipt.get('native',[])):
            raise ValueError('Conversion native receipt differs from its admitted identities')
        if shared_imports.BINDINGS in settings:
            updated[shared_imports.BINDINGS]=_relocated_bindings(settings[shared_imports.BINDINGS],job,receipt)
        try:updated.update(_relocated_metadata(settings,job,receipt,refs))
        except (KeyError,TypeError,AttributeError) as exc:
            raise ValueError('Saved metadata identities need attention; conversion acknowledgement retained') from exc
        detection=list(updated.get(analysis_jobs.KEY,[]))
        for index,pending_job in enumerate(detection):
            if same_source(pending_job) and pending_job['track_id'] in ids and pending_job['path']==path:
                pending_job=deepcopy(pending_job);detection[index]=pending_job;pending_job['path']=target
        if analysis_jobs.KEY in settings:updated[analysis_jobs.KEY]=detection
        imports=list(updated.get(shared_imports.KEY,[]))
        for index,pending_import in enumerate(imports):
            if same_source(pending_import) and any(t['id'] in ids and t['path']==path for t in pending_import['tracks']):
                if pending_import['request'] is not None or pending_import['bindings']:
                    raise ValueError('A prepared native import cannot change its audio path')
                pending_import=deepcopy(pending_import);imports[index]=pending_import
                for track in pending_import['tracks']:
                    if track['id'] in ids and track['path']==path:track['path']=target
        if shared_imports.KEY in settings:updated[shared_imports.KEY]=imports
    return updated,records

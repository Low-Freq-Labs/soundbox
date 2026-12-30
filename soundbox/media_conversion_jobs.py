"""Historical intent validation and metadata ownership for explicit reconnect."""
from pathlib import Path
from uuid import UUID

from . import alias_intents,source_truth

KEY='media_conversion_jobs'
DONE='media_conversion_receipts'
METADATA='pending_metadata_edits'


def metadata_relocation_pending(settings,job,*,target=None):
    """Let immutable same-song native work finish before changing its path.

    This is scheduling only. Frozen plans and captured native requests cannot
    be rewritten using a file-conversion receipt; unrelated rows keep running.
    """
    try:return _metadata_relocation_pending(settings,job,target=target)
    except (KeyError,TypeError,AttributeError) as exc:
        raise ValueError('Saved metadata dependencies need attention before reconnect') from exc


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

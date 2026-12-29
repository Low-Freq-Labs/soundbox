"""Exact selected-library eligibility; durable queues retain their global order."""

from soundbox import analysis_jobs,media_conversion_jobs
from soundbox.rekordbox_write import WriteProofError
from pathlib import Path

KEYS=(analysis_jobs.KEY,'native_analysis_jobs',media_conversion_jobs.KEY)


def scope(library):
    return (str(library.source or ''),str(library.source_library_id or '')) if library is not None else None


def ownership(library):
    return (*scope(library),library.source_kind) if library is not None else None


def selected(queue,library):
    identity=scope(library)
    if not isinstance(queue,list):return []
    return [job for job in queue if isinstance(job,dict)
            and (job.get('source'),job.get('library_id'))==identity]


def validated(settings):
    from .native_analysis import validate
    validators=(analysis_jobs.validate,validate,media_conversion_jobs.validate)
    queues={key:settings.get(key,[]) for key in KEYS}
    for key,check in zip(KEYS,validators,strict=True):check(queues[key])
    return queues


def departure_reason(window):
    """Accepted source writes drain; idle local detection can remain durable."""
    try:queues=validated(window.settings)
    except (ValueError,WriteProofError,KeyError,TypeError,AttributeError):
        return 'Saved analysis or conversion work needs attention before changing sources'
    if selected(queues['native_analysis_jobs'],window.lib):
        return 'Finish pending analysis publication before leaving this library'
    return ''


def retained_intentions(window, *, parking=False):
    """Only explicit Quit can park runnable jobs. Active owners still drain."""
    if scope(getattr(window,'lib',None)) is None:return {}
    try:queues=validated(window.settings)
    except (ValueError,WriteProofError,KeyError,TypeError,AttributeError):return {}
    return {key:queue for key,queue in queues.items() if queue
            and (key == media_conversion_jobs.KEY or parking or not any(not row['error'] for row in selected(queue,window.lib)))}


def conversion_paths(path):
    """Conservative original/output reservation, without reading either file."""
    path=Path(path)
    return {str(path),str(path.with_suffix('.wav'))}


def foreign_conversion_paths(settings,identity):
    """A foreign owner cannot transform a shared original under this library."""
    from soundbox import shared_imports
    media=settings.get(media_conversion_jobs.KEY,[]);media_conversion_jobs.validate(media)
    imports=settings.get(shared_imports.KEY,[]);shared_imports.validate(imports)
    paths=set()
    for job in media:
        if (job['source'],job['library_id'])!=identity:paths.update(conversion_paths(job['path']))
    for job in imports:
        if (job['source'],job['library_id'])!=identity:
            for item in job['tracks']:paths.update(conversion_paths(item['path']))
    return paths

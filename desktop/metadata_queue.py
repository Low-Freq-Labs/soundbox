"""Typed queue-turn handoff and pure initial-analysis dependency selection.

The metadata controller retains ordered admission, current source observations,
worker ownership and durable publication. These values grant no source permission
and introduce no persisted queue or request format.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .metadata_batch import MetadataReadbackGroup
    from .shared_imports import SharedImportController


@dataclass(frozen=True)
class MetadataQueueTurn:
    readback_group: MetadataReadbackGroup | None
    import_controller: SharedImportController | None


def pending_initial_analysis(settings, job) -> bool:
    """An unfailed matching initial-analysis intention precedes metadata capture.

    Callers retain their own legacy/whole-Save request-presence checks. A missing
    state is eligible, and source/library/local-song comparisons remain exact.
    """
    return any(
        (pending.get('source'), pending.get('library_id')) ==
        (job['source'], job['library_id'])
        and pending.get(field) == job['local_id']
        and not pending.get('error') and pending.get('state') != 'failed'
        for key, field in (('analysis_jobs', 'track_id'), ('native_analysis_jobs', 'local_id'))
        for pending in settings.get(key, []))

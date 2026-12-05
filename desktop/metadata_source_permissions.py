"""Prepare source-scoped Save candidates without granting writer permission."""
from soundbox import metadata_protocol_catalog as catalog
from soundbox import metadata_permission_repository as repository
from soundbox import rekordbox_metadata_field_store as native
from soundbox import rekordbox_ordinary_scalar as scalar
from soundbox import rekordbox_ordinary_related as related
from soundbox import rekordbox_ordinary_text as text
from soundbox.rekordbox_write import WriteProofError


def candidates(data_root, library, accepted):
    """Observe permission slots at source preparation, never in a cell gesture."""
    if accepted and {authority.schema_sha256 for authority in accepted.values()} != {catalog.SCHEMA_SHA256}:
        return {}
    result = {}
    observed = {}
    for field, profile in native.PROFILE_PAIRS:
        try:
            slot = repository.capture_permission_slot(data_root, library.source,
                library.source_library_id, field, profile, include_legacy=False)
            observed[field, profile] = repository.permission_slot_state(slot)
        except (OSError, ValueError, TypeError, WriteProofError):
            observed[field, profile] = 'needs-attention'
    blocked = {field for (field, _profile), state in observed.items()
               if state not in ('enabled', 'absent', 'other-library')}
    for pair in catalog.qualified_pairs():
        if pair not in accepted and pair[0] not in blocked and observed.get(pair) in ('absent', 'other-library'):
            result[pair] = None
    return result


def select_profiles(track, names, capabilities):
    """Prefer supported ordinary semantics; retain explicit historical fallbacks."""
    selected = {}
    for name in names:
        if name not in text.FIELDS and name not in related.FIELDS and name not in scalar.FIELDS:
            selected.update(native.select_profiles((name,), capabilities))
            continue
        if name in text.FIELDS and (name, text.PROFILE) in capabilities:
            selected[name] = text.PROFILE
            continue
        preferred = related if name in related.FIELDS else scalar if name in scalar.FIELDS else None
        if preferred is not None and (name, preferred.PROFILE) in capabilities:
            if all(column in track.source_metadata_raw for column in preferred.ELIGIBILITY_COLUMNS):
                preferred.validate_eligibility(track.source_metadata_raw)
                selected[name] = preferred.PROFILE
                continue
        fallback = native.profile_for(name)
        if (name, fallback) in capabilities:
            selected[name] = fallback
            continue
        selected.update(native.select_profiles((name,), capabilities))
    return selected

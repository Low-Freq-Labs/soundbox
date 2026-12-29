"""Prepared native availability and canonical ownership of first-use bindings.

Reading a library prepares support only. An existing durable operation supplies
the selected canonical values before its worker can bind a missing permission.
"""
from copy import deepcopy
from pathlib import Path

from soundbox import native_permission_catalog as catalog
from soundbox import native_permission_repository as permissions
from soundbox.native_permission_admission import prepare_native_permissions
from soundbox.rekordbox_write import WriteProofError
from soundbox.state_repository import StateChangedError


def reason(tags, domain, capability=None):
    if (tags.lib is None or not tags.verified
            or tags.lib.source_kind != 'rekordbox-db'):
        return 'Refresh the rekordbox library before editing it'
    version_reason = tags.native_version_reason()
    if version_reason:
        return version_reason
    candidate = tags._native_permission_candidate
    if candidate is None:
        return 'Checking library editing support…'
    support = next((item for item in candidate.domains if item.domain == domain), None)
    if support is None or support.state not in ('enabled', 'absent', 'other-library'):
        return (support.reason if support and support.reason
                else 'Editing is unavailable for this library')
    if capability is not None and capability not in support.capabilities:
        return 'This operation is unavailable for this library'
    return ''


def has_legacy_authority(tags, lib, domain):
    """Read existing library-wide eligibility without granting new permissions."""
    try:
        slot = permissions.capture_slot(Path(tags.data_root).resolve(), lib.source, lib.source_library_id, domain)
        return not slot.scoped_precedence and permissions.authority_from_slot(slot) is not None
    except (OSError, ValueError, TypeError, WriteProofError):
        return False


def requires_intent(tags, lib, domain):
    """An old grant cannot bypass admission for a retired operation."""
    return domain not in catalog.DOMAINS or not has_legacy_authority(tags, lib, domain)


def capture_attention(window, message):
    repository = window._state_repository
    return repository, repository.generation, repository.area.generation, str(message)


def attention_reason(window, attention):
    """A newer canonical owner must be loaded before an old GUI queue retries."""
    if attention is None:
        return ''
    repository, generation, _area_generation, message = attention
    current = window._state_repository
    if current is not repository:
        return ''
    if current.generation != generation and current.generation == current.area.generation:
        return ''
    return message


def capture_intent(tags, lib, domains, selected_values):
    """Capture on the GUI owner; invoke the result only in its source worker."""
    owner = tags._tag_intent_owner
    repository = getattr(owner, '_state_repository', None)
    if (repository is None or not selected_values
            or any(type(path) is not tuple for path in selected_values)):
        raise WriteProofError('Library editing requires its durable operation owner')
    source = (str(lib.source), lib.source_library_id)
    generation = repository.generation
    area = repository.area
    area_generation = area.generation
    permission_epoch = tags.metadata_permission_epoch
    expected = deepcopy(selected_values)
    domains = tuple(domains)
    for domain in domains:
        catalog.require_active_domain(domain)

    def guard():
        current = tags.lib
        if (current is None or not tags.verified or current.source_kind != 'rekordbox-db'
                or (str(current.source), current.source_library_id) != source
                or tags.metadata_permission_epoch is not permission_epoch
                or getattr(owner, '_state_repository', None) is not repository
                or repository.generation != generation or repository.area is not area
                or area.generation != area_generation
                or getattr(owner, '_state_maintenance', False)):
            raise StateChangedError('The library changed before its edit permission was bound')
        # Read the actual selected records at every publication boundary. A
        # cached verification cannot detect another completed canonical writer.
        proof = repository.verify_selected_values(expected)
        if not repository.current_verification(proof):
            raise StateChangedError('The durable library edit changed before permission publication')

    def prepare():
        guard()
        missing = tuple(domain for domain in domains
            if permissions.authority_from_slot(permissions.capture_slot(
                tags.data_root, lib.source, lib.source_library_id, domain)) is None)
        if not missing:
            return ()
        result = prepare_native_permissions(tags.data_root, lib.source,
            lib.source_library_id, missing, area=area, guard=guard)
        guard()
        return result

    return prepare

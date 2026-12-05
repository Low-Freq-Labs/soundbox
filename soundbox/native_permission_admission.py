"""Observe native support, then bind fresh domains for an existing explicit intent.

Observation never creates permissions. Publication reuses the physical source
owner, copied read-only observation and canonical StateArea from metadata saves.
The existing operation still owns its consent, request, native SQL and ACK.
"""
from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any, cast

from . import native_permission_catalog as catalog
from . import native_permission_repository as repository
from .metadata_save_admission import MetadataSourceFacts, metadata_source_owner
from .rekordbox_compatibility import native_versions_compatible
from .rekordbox_write import WriteProofError


@dataclass(frozen=True)
class DomainSupport:
    domain: str
    label: str
    capabilities: tuple[str, ...]
    state: str
    reason: str
    slot_signature: str


@dataclass(frozen=True)
class NativePermissionCandidate:
    facts: MetadataSourceFacts
    domains: tuple[DomainSupport, ...]

    @property
    def signature(self):
        return hashlib.sha256(repr(self).encode()).hexdigest()

    def support_for(self, domain):
        """Pure cached lookup suitable for an existing desktop admission check."""
        catalog.domain_definition(domain)
        return next((item for item in self.domains if item.domain == domain), None)

    def for_domains(self, domains):
        selected = _selection(domains)
        items = tuple(self.support_for(domain) for domain in selected)
        if any(item is None for item in items):
            raise WriteProofError('The source observation did not include this native domain')
        return NativePermissionCandidate(self.facts, tuple(item for item in items if item is not None))


def _selection(domains):
    if (type(domains) not in (tuple, list) or not domains
            or len(domains) > len(catalog.DOMAINS)
            or any(type(domain) is not str for domain in domains)
            or len(set(domains)) != len(domains)):
        raise WriteProofError('Native admission needs distinct existing domains')
    for domain in domains:
        catalog.domain_definition(domain)
    return tuple(domains)


def _qualify_source(facts):
    versions = {version for _bundle, version in facts.installations}
    if (not versions or any(not native_versions_compatible(catalog.APPLICATION_VERSION, version)
                            for version in versions)
            or facts.property_version != catalog.PROPERTY_VERSION
            or facts.schema_sha256 != catalog.SCHEMA_SHA256):
        raise WriteProofError('This native source version or database schema is unsupported')
    return max(versions, key=lambda value: (tuple(int(part) for part in value.split('.')), value))


def _current(slot, facts, observed_version, *, source_binding=None):
    authority = repository.authority_from_slot(slot, source_binding=source_binding)
    if authority is not None:
        if (authority.schema_sha256 != facts.schema_sha256
                or not native_versions_compatible(authority.application_version, observed_version)):
            raise WriteProofError('The existing native permission has another schema or version binding')
    return authority


def _candidate(data_root, facts, domains, observed_version, *, presentation_only=False):
    slots = tuple(repository.capture_slot(data_root, facts.database, facts.library_id, domain)
                  for domain in domains)
    supports = []
    source_binding = None
    if presentation_only:
        source_binding = dict(source_identity=list(facts.source_epoch[:2]),
                              parent_identity=list(facts.source_parent_identity))
    for slot in slots:
        qualification = catalog.qualification_for(slot.domain)
        current = _current(slot, facts, observed_version, source_binding=source_binding)
        state = repository.slot_state(slot, source_binding=source_binding)
        reason = ''
        if current is not None:
            capabilities = catalog.authority_capabilities(slot.domain, current)
        else:
            capabilities = qualification.capabilities
            if state in ('absent', 'other-library') and not qualification.available:
                state = 'unsupported'
                reason = 'This native domain needs its retained protocol qualification'
            elif state in ('disabled', 'incomplete', 'needs-attention'):
                reason = 'The existing native permission needs attention'
            elif slot.domain == 'locator':
                reason = 'A frozen conversion or relocation scope is required'
        supports.append(DomainSupport(slot.domain, slot.domain.replace('-', ' '),
                                      capabilities, state, reason, slot.signature))
    return NativePermissionCandidate(facts, tuple(supports)), slots


def observe_native_permissions(data_root, source, library_id, domains, *, guard):
    """Worker-only read observation; browsing alone cannot publish a grant."""
    domains = _selection(domains)
    with metadata_source_owner(data_root, source, library_id, guard=guard) as access:
        version = _qualify_source(access.facts)
        result, _slots = _candidate(data_root, access.facts, domains, version)
        access.verify()
        return result


def refresh_native_permissions(data_root, candidate):
    """Presentation only: refresh AppData slots using prior observed facts.

    This performs no source/installation reads and issues nothing. Every worker
    admission still takes a fresh actual source owner and qualifies it again.
    """
    if not isinstance(candidate, NativePermissionCandidate):
        raise WriteProofError('Native permission refresh lost its prior source observation')
    version = _qualify_source(candidate.facts)
    domains = tuple(item.domain for item in candidate.domains)
    result, _slots = _candidate(data_root, candidate.facts, domains, version, presentation_only=True)
    return result


def prepare_native_permissions(data_root, source, library_id, domains, *, area, guard,
                               expected_candidate=None, locator_scope=None):
    """Bind only fresh missing domains for the caller's existing explicit intent.

    Existing narrow/pilot/disabled/foreign records are never rewritten or
    promoted. Foreign valid legacy bytes are preserved beside a new source slot.
    """
    domains = _selection(domains)
    data_root = Path(data_root)
    if area.root != data_root:
        raise WriteProofError('Native permission lost its actual canonical state owner')
    with metadata_source_owner(data_root, source, library_id, guard=guard) as access:
        version = _qualify_source(access.facts)
        candidate, slots = _candidate(data_root, access.facts, domains, version)
        if expected_candidate is not None and candidate != expected_candidate.for_domains(domains):
            raise WriteProofError('The reviewed native source or permission slots changed')
        missing = []
        authorities = []
        selected = []
        for slot in slots:
            authority = _current(slot, access.facts, version)
            if authority is None:
                if repository.slot_state(slot) not in ('absent', 'other-library'):
                    raise WriteProofError('The existing native permission cannot be enabled automatically')
                if slot.domain == 'locator':
                    catalog.locator_scope_digest(locator_scope, access.facts)
                    connection = cast(Any, access.connection)
                    for reference in locator_scope['native']:
                        rows = list(connection.execute('SELECT UUID FROM djmdContent WHERE ID=?',
                                                       (reference['id'],)))
                        if rows != [(reference['uuid'],)]:
                            raise WriteProofError('The frozen locator intention lost its actual native identities')
                authority = catalog.issue_authority(slot.domain, access.facts,
                    observed_version=version, locator_scope=locator_scope)
                missing.append(slot)
                authorities.append(authority)
            selected.append(authority)
        access.verify()
        if missing:
            repository.publish_slots(tuple(missing), tuple(authorities), area=area, guard=access.verify)
        access.verify()
        return tuple(selected)

"""Source-bound native grants using the existing permission IO/state owner.

A domain directory is a permanent no-fallback marker. Its descriptor and payload
are one publication; readers validate the exact returned bytes, not a later path.
"""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path

from . import metadata_permission_repository as files
from . import native_permission_catalog as catalog
from .rekordbox_write import WriteProofError
from .state_io import sync_dir

NAMESPACE = 'native-permissions-v1'
SCOPE_FORMAT = 'soundbox-native-domain-permission-scope-v1'


@dataclass(frozen=True)
class NativePermissionSlot:
    data_root: Path
    source: str
    library_id: str
    domain: str
    directories: tuple[files.DirectoryObservation, ...]
    descriptor: files.PermissionFile
    payload: files.PermissionFile
    legacy: files.PermissionFile
    entries: tuple[str, ...]

    @property
    def scoped_precedence(self):
        return self.directories[-1].identity is not None

    @property
    def active_file(self):
        return self.payload if self.scoped_precedence else self.legacy

    @property
    def signature(self):
        return hashlib.sha256(repr(self).encode()).hexdigest()


def domain_directory(data_root, source, library_id, domain):
    catalog.domain_definition(domain)
    if (type(library_id) is not str or not library_id or '\0' in library_id
            or not Path(source).is_absolute()):
        raise WriteProofError('Native permission needs its actual library scope')
    scope = hashlib.sha256((str(source) + '\0' + library_id).encode()).hexdigest()
    return Path(data_root) / NAMESPACE / scope / domain


def capture_slot(data_root, source, library_id, domain, *, legacy_path=None):
    root = Path(data_root)
    if not root.is_absolute():
        raise WriteProofError('Native permission needs an absolute application data owner')
    directory = domain_directory(root, source, library_id, domain)
    paths = (root, root / NAMESPACE, directory.parent, directory)
    observed = []
    missing = False
    for index, path in enumerate(paths):
        item = files.DirectoryObservation(path, None) if missing else files._directory(path, private=index > 0)
        observed.append(item)
        missing = missing or item.identity is None
    if observed[0].identity is None:
        raise WriteProofError('The application data owner is absent')
    exists = observed[-1].identity is not None
    descriptor = files.read_permission_file(directory / 'scope.json', parent_exists=exists)
    payload = files.read_permission_file(directory / 'authority.json', parent_exists=exists)
    legacy_path = root / catalog.domain_definition(domain)[0] if legacy_path is None else Path(legacy_path)
    if legacy_path.parent != root:
        raise WriteProofError('Native permission legacy path escaped its data owner')
    # Existing scoped domains never consult stale legacy bytes or their symlinks.
    legacy = (files.PermissionFile(legacy_path, None, None) if exists
              else files.read_permission_file(legacy_path))
    entries = ()
    if exists:
        names = []
        for entry in directory.iterdir():
            names.append(entry.name)
            if len(names) > 8:
                raise WriteProofError('Native permission domain has unknown retained entries')
        entries = tuple(sorted(names))
    for index, item in enumerate(observed):
        if item.identity is None:
            if os.path.lexists(item.path):
                raise WriteProofError('Native permission namespace appeared while reading')
        elif files._directory(item.path, private=index > 0) != item:
            raise WriteProofError('Native permission namespace changed while reading')
    if exists:
        if (files.read_permission_file(descriptor.path) != descriptor
                or files.read_permission_file(payload.path) != payload):
            raise WriteProofError('Native permission pair changed while reading')
    return NativePermissionSlot(root, str(source), library_id, domain, tuple(observed),
                                descriptor, payload, legacy, entries)


def _scope_value(slot, authority, raw, *, source_binding=None):
    qualification = catalog.qualification_for(slot.domain)
    return dict(format=SCOPE_FORMAT, domain=slot.domain, database=slot.source,
                library_id=slot.library_id, schema_sha256=authority.schema_sha256,
                application_version=authority.application_version,
                qualification_sha256=qualification.digest,
                capabilities=list(qualification.capabilities),
                payload_sha256=hashlib.sha256(raw).hexdigest(),
                **(files._source_binding(slot.source) if source_binding is None else source_binding))


def authority_from_slot(slot, *, source_binding=None):
    selected = slot.active_file
    if selected.raw is None:
        return None
    try:
        authority = catalog.decode_authority(slot.domain, selected.raw)
        if (authority.database, authority.library_id) != (slot.source, slot.library_id):
            return None
        if slot.scoped_precedence:
            if slot.entries != ('authority.json', 'scope.json') or slot.descriptor.raw is None:
                return None
            descriptor = json.loads(slot.descriptor.raw, object_pairs_hook=catalog._unique)
            expected = _scope_value(slot, authority, selected.raw, source_binding=source_binding)
            if catalog._encode(descriptor) != catalog._encode(expected):
                return None
        return authority
    except (OSError, ValueError, TypeError, KeyError, AttributeError, WriteProofError):
        return None


def slot_state(slot, *, source_binding=None):
    if authority_from_slot(slot, source_binding=source_binding) is not None:
        return 'enabled'
    raw = slot.active_file.raw
    if raw is None:
        return 'incomplete' if slot.scoped_precedence else 'absent'
    try:
        data = json.loads(raw, object_pairs_hook=catalog._unique)
        if type(data) is not dict:
            return 'needs-attention'
        if (data.get('database'), data.get('library_id')) != (slot.source, slot.library_id):
            # Only a valid foreign record is a preserved, independently owned
            # occupant. Malformed foreign-looking JSON cannot grant admission.
            catalog.decode_authority(slot.domain, raw)
            return 'needs-attention' if slot.scoped_precedence else 'other-library'
        if data.get('accepted') is False or data.get('disabled') is True:
            return 'disabled'
    except (OSError, ValueError, TypeError, KeyError, AttributeError, WriteProofError):
        pass
    return 'needs-attention'


def read_authority_payload(legacy_path, source, library_id, domain):
    """Return only the same bounded bytes whose slot/descriptor were verified."""
    path = Path(legacy_path)
    try:
        # Historical loaders accept standard filesystem aliases such as macOS
        # /var. Resolve their directory before checking the private namespace;
        # native source spelling remains exact in the authority itself.
        root = path.parent.resolve()
        slot = capture_slot(root, source, library_id, domain, legacy_path=root / path.name)
        if slot.scoped_precedence:
            return slot.payload.raw if authority_from_slot(slot) is not None else None
        # Legacy wire validation stays in the original loader. In particular,
        # legacy narrow/pilot capabilities never acquire catalogue defaults.
        return slot.legacy.raw
    except (OSError, ValueError, TypeError, KeyError, AttributeError, WriteProofError):
        return None


def publish_slots(slots, authorities, *, area, guard):
    """Fresh domains only, under physical → permission → canonical ownership."""
    if not slots or len(slots) != len(authorities) or len({slot.domain for slot in slots}) != len(slots):
        raise WriteProofError('Native permission publication lost its exact domain selection')
    for slot in slots:
        catalog.require_active_domain(slot.domain)
    root = slots[0].data_root
    identity = slots[0].directories[0].identity
    if area.root != root or identity is None or any(slot.data_root != root for slot in slots):
        raise WriteProofError('Native permission publication lost its canonical state owner')
    with files.permission_mutation_lock(root, identity):
        with area.lock:
            guard()
            for name in ('.state-transaction', '.state-retired'):
                if os.path.lexists(root / name):
                    raise WriteProofError('Finish state recovery before publishing native permissions')
            for slot in slots:
                if capture_slot(root, slot.source, slot.library_id, slot.domain) != slot:
                    raise WriteProofError('Native permission slot changed before publication')
            changes = {}
            for slot, authority in zip(slots, authorities, strict=True):
                if (authority.database, authority.library_id) != (slot.source, slot.library_id):
                    raise WriteProofError('Native permission authority escaped its selected source')
                if slot.scoped_precedence or slot_state(slot) not in ('absent', 'other-library'):
                    raise WriteProofError('An existing native permission must remain unchanged')
                raw = catalog.encode_authority(slot.domain, authority)
                scope = catalog._encode(_scope_value(slot, authority, raw))
                directory = slot.payload.path.parent
                for parent in (root / NAMESPACE, directory.parent, directory):
                    if not os.path.lexists(parent):
                        parent.mkdir(mode=0o700)
                        sync_dir(parent.parent)
                    files._directory(parent, private=True)
                # This marker intentionally survives rollback; no fallback may
                # resurrect an authority after a failed/revoked scoped grant.
                changes[str(slot.descriptor.path.relative_to(root))] = scope
                changes[str(slot.payload.path.relative_to(root))] = raw
            expected = tuple(capture_slot(root, slot.source, slot.library_id, slot.domain) for slot in slots)
            guard()
            for slot in expected:
                if capture_slot(root, slot.source, slot.library_id, slot.domain) != slot:
                    raise WriteProofError('Native permission namespace changed before durable publication')
            area.publish(changes)
            guard()
            for slot, authority in zip(slots, authorities, strict=True):
                fresh = capture_slot(root, slot.source, slot.library_id, slot.domain)
                if authority_from_slot(fresh) != authority:
                    raise WriteProofError('Native permission failed durable descriptor/payload readback')
    return tuple(authorities)

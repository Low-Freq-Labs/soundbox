"""Prepare a pending Year acceptance proposal from supplied immutable facts.

No observation, freshness proof, permission or publication happens here. Even a
well-formed generated/native-reference observation remains pending independent
exact-library acceptance. Ordinary Year authority cannot express an edge-only
grant, so this 0-to-2026 proposal must never be treated as that authority.
"""
from dataclasses import asdict, dataclass, field, replace
from enum import Enum
import hashlib
import json
from pathlib import PurePosixPath


FIELD = 'year'
PROFILE = 'local-bare-year-v1'
APPLICATION_VERSION = '6.8.8.0308'
PROPERTY_SCHEMA_VERSION = '6000'
AUTHORITY_FORMAT = 'soundbox-native-metadata-field-authority-v1'
AUTHORITY_FILENAME = 'rekordbox-metadata-field-year-authority.json'
PROPOSAL_FORMAT = 'soundbox-metadata-enrollment-proposal-v1'
REFUSAL_FORMAT = 'soundbox-metadata-enrollment-refusal-v1'
MAX_INSTALLATIONS = 8194


@dataclass(frozen=True, slots=True)
class FileEpoch:
    device: int
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int


@dataclass(frozen=True, slots=True)
class SourceScope:
    kind: str
    database: str
    library_id: str
    property_schema_version: str
    schema_sha256: str


@dataclass(frozen=True, slots=True)
class SourceWitness:
    database: str
    owner_uid: int
    user_uid: int
    regular: bool
    redirected: bool
    before: FileEpoch
    opened: FileEpoch
    closed: FileEpoch
    after: FileEpoch


@dataclass(frozen=True, slots=True)
class InstallationObservation:
    bundle: str
    version: str


@dataclass(frozen=True, slots=True)
class TrackIdentity:
    track_id: str
    track_uuid: str
    raw_path: str


@dataclass(frozen=True, slots=True)
class YearSample:
    identity: TrackIdentity
    release_year: int
    track_info_updated: str
    local_counter: int
    rb_local_usn: int
    analysed: int
    rb_data_status: int
    rb_local_data_status: int
    rb_local_deleted: int
    rb_local_synced: int
    usn: None


@dataclass(frozen=True, slots=True)
class RecoveryObservation:
    root: str
    state: str
    identity: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class AuthoritySlotObservation:
    path: str
    state: str
    scope: SourceScope | None = None
    field: str | None = None
    profile: str | None = None
    file_epoch: FileEpoch | None = None
    sha256: str | None = None
    application_version: str | None = None
    format: str | None = None


@dataclass(frozen=True, slots=True)
class EvidenceReference:
    kind: str
    sha256: str


@dataclass(frozen=True, slots=True)
class CapturedYearObservation:
    data_root: str
    scope: SourceScope
    witness: SourceWitness
    installations: tuple[InstallationObservation, ...]
    selected: TrackIdentity
    sample: YearSample
    recovery: RecoveryObservation
    slot: AuthoritySlotObservation
    evidence: EvidenceReference
    field: str = FIELD
    profile: str = PROFILE
    desired_year: int = 2026


class RefusalReason(str, Enum):
    MALFORMED_OBSERVATION = 'malformed_observation'
    UNSUPPORTED_SOURCE = 'unsupported_source'
    UNSUPPORTED_SCHEMA = 'unsupported_schema'
    UNSUPPORTED_PROFILE = 'unsupported_profile'
    UNSUPPORTED_VERSION = 'unsupported_version'
    AMBIGUOUS_INSTALLATIONS = 'ambiguous_installations'
    INVALID_SOURCE_WITNESS = 'invalid_source_witness'
    SOURCE_IDENTITY_MISMATCH = 'source_identity_mismatch'
    INVALID_SAMPLE = 'invalid_sample'
    UNMEASURED_TRANSITION = 'unmeasured_transition'
    RECOVERY_UNAVAILABLE = 'recovery_unavailable'
    FOREIGN_AUTHORITY_SLOT = 'foreign_authority_slot'
    UNPROVED_AUTHORITY_SLOT = 'unproved_authority_slot'
    INVALID_EVIDENCE = 'invalid_evidence'


@dataclass(frozen=True, slots=True)
class EnrollmentRefusal:
    reason: RefusalReason
    status: str = field(default='refused', init=False)
    format: str = field(default=REFUSAL_FORMAT, init=False)


@dataclass(frozen=True, slots=True)
class PendingYearEnrollment:
    proposal_id: str
    observation: CapturedYearObservation
    status: str = field(default='pending_native_acceptance', init=False)
    reason: str = field(default='native_acceptance_required', init=False)
    format: str = field(default=PROPOSAL_FORMAT, init=False)


def _text(value: object, *, maximum: int = 4096) -> bool:
    return (type(value) is str and 0 < len(value) <= maximum and '\0' not in value
            and all(not 0xD800 <= ord(character) <= 0xDFFF for character in value))


def _sha256(value: object) -> bool:
    return (type(value) is str and len(value) == 64
            and all(character in '0123456789abcdef' for character in value))


def _integer(value: object, lower: int, upper: int) -> bool:
    return type(value) is int and lower <= value <= upper


def _lexical_path(value: object) -> bool:
    if not _text(value) or type(value) is not str:
        return False
    path = PurePosixPath(value)
    return (path.is_absolute() and '..' not in path.parts
            and not value.startswith('//') and str(path) == value)


def _file_epoch(value: object) -> bool:
    return (type(value) is FileEpoch
            and _integer(value.device, 0, 2**64 - 1)
            and _integer(value.inode, 1, 2**64 - 1)
            and _integer(value.size, 1, 2**63 - 1)
            and _integer(value.mtime_ns, -2**63, 2**63 - 1)
            and _integer(value.ctime_ns, -2**63, 2**63 - 1))


def _source_scope(value: object) -> bool:
    return (type(value) is SourceScope and type(value.kind) is str
            and value.kind == 'rekordbox-db' and _lexical_path(value.database)
            and PurePosixPath(value.database).name == 'master.db'
            and not PurePosixPath(value.database).is_relative_to('/Volumes')
            and _text(value.library_id))


def _track_identity(value: object) -> bool:
    if type(value) is not TrackIdentity:
        return False
    identity = value.track_id
    if (not _text(identity, maximum=10) or not identity.isascii() or not identity.isdecimal()
            or not 0 < int(identity) < 2**32 or str(int(identity)) != identity):
        return False
    uuid = value.track_uuid
    if type(uuid) is not str or tuple(map(len, uuid.split('-'))) != (8, 4, 4, 4, 12):
        return False
    if any(character not in '0123456789abcdef' for character in uuid.replace('-', '')):
        return False
    return _text(value.raw_path) and PurePosixPath(value.raw_path).is_absolute()


def _sample(value: object) -> bool:
    if type(value) is not YearSample or not _track_identity(value.identity):
        return False
    revision = value.track_info_updated
    if (not _text(revision, maximum=10) or not revision.isascii() or not revision.isdecimal()
            or str(int(revision)) != revision or not 0 <= int(revision) < 2**31 - 1):
        return False
    return (_integer(value.release_year, 0, 9999)
            and _integer(value.local_counter, 0, 2**31 - 3)
            and _integer(value.rb_local_usn, 0, value.local_counter)
            and all(type(flag) is int and flag == 0 for flag in
                (value.analysed, value.rb_data_status, value.rb_local_data_status,
                 value.rb_local_deleted, value.rb_local_synced))
            and value.usn is None)


def _recovery(observation: CapturedYearObservation) -> bool:
    value = observation.recovery
    if type(value) is not RecoveryObservation or type(value.state) is not str:
        return False
    key = hashlib.sha256((observation.scope.database + '\0' + observation.scope.library_id).encode()).hexdigest()[:24]
    expected = PurePosixPath(observation.data_root) / 'rekordbox_recovery' / 'tag-writes' / key
    if not _lexical_path(value.root) or value.root != str(expected):
        return False
    database = PurePosixPath(observation.scope.database)
    if expected.is_relative_to(database.parent) or database.is_relative_to(expected):
        return False
    if value.state == 'absent':
        return value.identity is None
    if value.state == 'clear':
        identity = value.identity
        return (type(identity) is tuple and len(identity) == 2
                and _integer(identity[0], 0, 2**64 - 1)
                and _integer(identity[1], 1, 2**64 - 1))
    return False


def _slot_reason(observation: CapturedYearObservation) -> RefusalReason | None:
    value = observation.slot
    if type(value) is not AuthoritySlotObservation or type(value.state) is not str:
        return RefusalReason.UNPROVED_AUTHORITY_SLOT
    if (type(value.path) is not str
            or value.path != str(PurePosixPath(observation.data_root) / AUTHORITY_FILENAME)):
        return RefusalReason.UNPROVED_AUTHORITY_SLOT
    if value.state == 'foreign':
        return RefusalReason.FOREIGN_AUTHORITY_SLOT
    if value.state == 'absent':
        if any(item is not None for item in (value.scope, value.field, value.profile,
                value.file_epoch, value.sha256, value.application_version, value.format)):
            return RefusalReason.UNPROVED_AUTHORITY_SLOT
        return None
    if value.state != 'same_scope':
        return RefusalReason.UNPROVED_AUTHORITY_SLOT
    if (not _source_scope(value.scope) or type(value.scope) is not SourceScope
            or type(value.scope.property_schema_version) is not str
            or not _sha256(value.scope.schema_sha256)):
        return RefusalReason.UNPROVED_AUTHORITY_SLOT
    if value.scope != observation.scope:
        return RefusalReason.FOREIGN_AUTHORITY_SLOT
    if (type(value.field) is not str or value.field != FIELD
            or type(value.profile) is not str or value.profile != PROFILE
            or type(value.application_version) is not str or value.application_version != APPLICATION_VERSION
            or type(value.format) is not str or value.format != AUTHORITY_FORMAT
            or not _file_epoch(value.file_epoch) or not _sha256(value.sha256)):
        return RefusalReason.UNPROVED_AUTHORITY_SLOT
    return None


def prepare_year_enrollment(observation: object) -> PendingYearEnrollment | EnrollmentRefusal:
    """Check supplied shapes/consistency and propose only measured 0-to-2026.

    A changed complete source/song identity is a distinct pending proposal; only
    an explicit selected-versus-observed mismatch establishes a captured conflict.
    Neither matching supplied witnesses nor this proposal digest proves freshness.
    """
    if type(observation) is not CapturedYearObservation:
        return EnrollmentRefusal(RefusalReason.MALFORMED_OBSERVATION)
    if not _lexical_path(observation.data_root) or not _source_scope(observation.scope):
        return EnrollmentRefusal(RefusalReason.UNSUPPORTED_SOURCE)
    scope = observation.scope
    if (type(scope.property_schema_version) is not str or scope.property_schema_version != PROPERTY_SCHEMA_VERSION
            or not _sha256(scope.schema_sha256)):
        return EnrollmentRefusal(RefusalReason.UNSUPPORTED_SCHEMA)
    if (type(observation.field) is not str or observation.field != FIELD
            or type(observation.profile) is not str or observation.profile != PROFILE):
        return EnrollmentRefusal(RefusalReason.UNSUPPORTED_PROFILE)
    witness = observation.witness
    if (type(witness) is not SourceWitness or type(witness.database) is not str
            or witness.database != scope.database
            or not _integer(witness.owner_uid, 0, 2**32 - 1)
            or not _integer(witness.user_uid, 0, 2**32 - 1) or witness.owner_uid != witness.user_uid
            or type(witness.regular) is not bool or witness.regular is not True
            or type(witness.redirected) is not bool or witness.redirected is not False
            or not all(_file_epoch(epoch) for epoch in (witness.before, witness.opened, witness.closed, witness.after))
            or not witness.before == witness.opened == witness.closed == witness.after):
        return EnrollmentRefusal(RefusalReason.INVALID_SOURCE_WITNESS)
    installations = observation.installations
    if type(installations) is not tuple or len(installations) > MAX_INSTALLATIONS:
        return EnrollmentRefusal(RefusalReason.MALFORMED_OBSERVATION)
    if any(type(item) is not InstallationObservation or not _lexical_path(item.bundle)
            or not _text(item.version, maximum=128) for item in installations):
        return EnrollmentRefusal(RefusalReason.MALFORMED_OBSERVATION)
    versions = {item.version for item in installations}
    if len(versions) != 1:
        return EnrollmentRefusal(RefusalReason.AMBIGUOUS_INSTALLATIONS)
    if versions != {APPLICATION_VERSION}:
        return EnrollmentRefusal(RefusalReason.UNSUPPORTED_VERSION)
    if not _track_identity(observation.selected) or not _sample(observation.sample):
        return EnrollmentRefusal(RefusalReason.INVALID_SAMPLE)
    if observation.selected != observation.sample.identity:
        return EnrollmentRefusal(RefusalReason.SOURCE_IDENTITY_MISMATCH)
    if (type(observation.desired_year) is not int or observation.desired_year != 2026
            or observation.sample.release_year != 0):
        return EnrollmentRefusal(RefusalReason.UNMEASURED_TRANSITION)
    if not _recovery(observation):
        return EnrollmentRefusal(RefusalReason.RECOVERY_UNAVAILABLE)
    slot_reason = _slot_reason(observation)
    if slot_reason is not None:
        return EnrollmentRefusal(slot_reason)
    evidence = observation.evidence
    if (type(evidence) is not EvidenceReference or type(evidence.kind) is not str
            or evidence.kind not in ('generated', 'native_reference') or not _sha256(evidence.sha256)):
        return EnrollmentRefusal(RefusalReason.INVALID_EVIDENCE)
    detached = replace(observation)
    payload = json.dumps(asdict(detached), sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    proposal_id = hashlib.sha256(payload).hexdigest()
    return PendingYearEnrollment(proposal_id, detached)

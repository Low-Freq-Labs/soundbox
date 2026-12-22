"""Private durable-grid witnesses; no gesture, persistence or player integration.

Issuance and reverification run on a worker against the exact immutable GUI job.
The bounded currentness predicate performs no IO, locking or beat-row traversal.
These observations grant no native source authority.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
from typing import ClassVar
from uuid import UUID

from . import prep_edits
from .mutation_domain import FrozenDict, FrozenList, numeric_triple
from .state_repository import StateReadPath, StateRepository, StateVerification
from .state_io import StateChangedError


_ISSUANCE = object()
_OWNER_VALUES = ('repository_generation', 'area_generation', 'source', 'source_kind',
                 'library_id', 'track_id', 'path', 'native_id', 'track_uuid', 'native_path')
_JOB_KEYS = frozenset(('version', 'id', 'track_id', 'source', 'library_id', 'path',
                       'sha256', 'epoch', 'duration', 'native_ready', 'grid', 'cues',
                       'operations', 'prepared', 'error', 'native_id', 'source_uuid',
                       'native_path', 'identity_pending', 'analysis_audio', 'tempo_bits', 'pickups',
                       'rebuild_tempo', 'halves', 'manual_phase'))


def _text(value, *, empty=False):
    return type(value) is str and '\0' not in value and len(value) <= 32768 and (empty or bool(value))


def _absolute(value):
    return _text(value) and Path(value).is_absolute()


def _operation_id(value):
    if type(value) is not str:
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _digest(value):
    return type(value) is str and len(value) == 64 and all(character in '0123456789abcdef' for character in value)


def _native_binding(native_id, track_uuid, native_path):
    if not all(_text(value, empty=True) for value in (native_id, track_uuid, native_path)):
        return False
    return (not any((native_id, track_uuid, native_path))
            or all((native_id, track_uuid, native_path)) and _absolute(native_path))


@dataclass(frozen=True, slots=True, eq=False)
class GridOwner:
    repository: StateRepository
    repository_generation: int
    area_generation: int
    source: str
    source_kind: str
    library_id: str
    source_session: object
    selected_load: object
    track_id: str
    path: str
    native_id: str = ''
    track_uuid: str = ''
    native_path: str = ''

    def __post_init__(self):
        if (type(self.repository) is not StateRepository
                or type(self.repository_generation) is not int or self.repository_generation < 0
                or type(self.area_generation) is not int or self.area_generation < 0
                or not _absolute(self.source) or not _text(self.source_kind)
                or not _text(self.library_id, empty=self.source_kind != 'rekordbox-db')
                or self.source_session is None or self.selected_load is None
                or not _text(self.track_id) or not _absolute(self.path)
                or not _native_binding(self.native_id, self.track_uuid, self.native_path)):
            raise ValueError('Invalid captured grid owner')


@dataclass(frozen=True, slots=True)
class GridSelector:
    path: StateReadPath
    job_id: str
    track_id: str
    source: str
    library_id: str
    native_id: str
    track_uuid: str
    native_path: str
    operation_prefix: tuple[tuple[str, str, str], ...]

    def __post_init__(self):
        if (type(self.path) is not tuple or len(self.path) != 3
                or self.path[:2] != ('settings', prep_edits.KEY)
                or type(self.path[2]) is not int or self.path[2] < 0
                or not _operation_id(self.job_id) or not _text(self.track_id)
                or not _text(self.source, empty=True)
                or self.source and not _absolute(self.source)
                or not _text(self.library_id, empty=True)
                or bool(self.source) != bool(self.library_id)
                or not _native_binding(self.native_id, self.track_uuid, self.native_path)
                or type(self.operation_prefix) is not tuple
                or not 1 <= len(self.operation_prefix) <= 2048
                or any(type(operation) is not tuple or len(operation) != 3
                       or not _operation_id(operation[0])
                       or not _digest(operation[1]) or not _digest(operation[2])
                       for operation in self.operation_prefix)):
            raise ValueError('Invalid selected prep job read path or operation prefix')


@dataclass(frozen=True, slots=True, init=False, eq=False)
class DurableGridWitness:
    """Issued only after exact full-job verification; never a write capability."""
    origin: ClassVar[str] = 'durable'
    repository: StateRepository
    selector: GridSelector
    job: FrozenDict
    rows: FrozenList
    owner: GridOwner
    grid_digest: str
    verification: StateVerification
    # Ordinary dataclass copying must not carry the private issuer argument.
    _issuance: object = field(init=False, repr=False)

    def __init__(self, repository, selector, job, rows, owner, grid_digest,
                 verification, *, _issuance=None):
        if (_issuance is not _ISSUANCE or type(job) is not FrozenDict
                or type(rows) is not FrozenList or rows is not job.get('grid')
                or type(verification) is not StateVerification):
            raise ValueError('Durable grid witnesses require private verified issuance')
        for name, value in (('repository', repository), ('selector', selector), ('job', job),
                            ('rows', rows), ('owner', owner), ('grid_digest', grid_digest),
                            ('verification', verification), ('_issuance', _issuance)):
            object.__setattr__(self, name, value)


def _require_frozen(value, active=None, visited=None):
    """Validate immutable descendants on the worker, without normalizing rows."""
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float and math.isfinite(value):
        return
    if type(value) not in (FrozenDict, FrozenList):
        raise ValueError('Durable grid capture requires recursively frozen JSON')
    if type(value) is FrozenList and numeric_triple(value) is not None:
        return
    active = set() if active is None else active
    visited = set() if visited is None else visited
    identity = id(value)
    if identity in active:
        raise ValueError('Durable grid capture cannot contain cycles')
    if identity in visited:
        return
    active.add(identity)
    try:
        if type(value) is FrozenDict:
            for key, child in value.items():
                if type(key) is not str:
                    raise ValueError('Frozen grid job keys must be strings')
                _require_frozen(child, active, visited)
        else:
            for child in value:
                _require_frozen(child, active, visited)
    finally:
        active.remove(identity)
    visited.add(identity)


def _owner_live(owner):
    repository = owner.repository
    return (owner.repository_generation == repository.generation
            and owner.area_generation == repository.area.generation
            and repository.generation == repository.area.generation)


def _same_owner(captured, current):
    return (type(current) is GridOwner and captured.repository is current.repository
            and captured.source_session is current.source_session
            and captured.selected_load is current.selected_load
            and all(getattr(captured, name) == getattr(current, name) for name in _OWNER_VALUES)
            and _owner_live(captured) and _owner_live(current))


def _validate_job(repository, selector, job, owner):
    if (type(repository) is not StateRepository or type(selector) is not GridSelector
            or type(owner) is not GridOwner or type(job) is not FrozenDict
            or type(job.get('grid')) is not FrozenList or set(job) - _JOB_KEYS):
        raise ValueError('Durable grid capture requires its exact typed job and owner')
    _require_frozen(job)
    prep_edits.validate([job])
    binding = tuple(job.get(key, '') for key in ('native_id', 'source_uuid', 'native_path'))
    expected_selector = (job['id'], job['track_id'], job['source'], job['library_id'], *binding)
    actual_selector = (selector.job_id, selector.track_id, selector.source, selector.library_id,
                       selector.native_id, selector.track_uuid, selector.native_path)
    prefix = tuple((operation['id'], operation['before'], operation['after']) for operation in job['operations'])
    if actual_selector != expected_selector or selector.operation_prefix != prefix:
        raise ValueError('Grid selector differs from its complete captured prep job')
    if (owner.repository is not repository or owner.track_id != job['track_id']
            or owner.path != job['path']
            or (owner.native_id, owner.track_uuid, owner.native_path) != binding):
        raise StateChangedError('Grid job belongs to another repository or song owner')
    source = (owner.source, owner.library_id) if owner.source_kind == 'rekordbox-db' else ('', '')
    if (job['source'], job['library_id']) != source:
        raise StateChangedError('Grid job belongs to another source owner')
    if not _owner_live(owner):
        raise StateChangedError('Grid repository or Restore generation changed')


def _issue(repository, selector, job, owner, verification):
    grid_digest = prep_edits.digest(job['grid'])
    if not _owner_live(owner) or not repository.current_verification(verification):
        raise StateChangedError('Grid canonical ownership changed during capture')
    return DurableGridWitness(repository, selector, job, job['grid'], owner,
                              grid_digest, verification, _issuance=_ISSUANCE)


def bind_durable_grid(repository, selector, frozen_job, owner):
    """Worker-only issuance against this same immutable selected GUI job."""
    _validate_job(repository, selector, frozen_job, owner)
    verification = repository.verify_selected_values({selector.path: frozen_job})
    return _issue(repository, selector, frozen_job, owner, verification)


def _same_capture(witness, current_owner, current_job):
    return (type(witness) is DurableGridWitness and witness._issuance is _ISSUANCE
            and type(current_job) is FrozenDict and current_job is witness.job
            and current_job.get('grid') is witness.rows
            and witness.repository is witness.owner.repository
            and _same_owner(witness.owner, current_owner))


def grid_witness_current(witness, current_owner, *, current_job):
    """Check captured job/owner/proof in bounded work; no IO, locks or row walk."""
    return (_same_capture(witness, current_owner, current_job)
            and witness.repository.current_verification(witness.verification))


def reverify_durable_grid(witness, *, current_owner, current_job):
    """Worker-only new witness for the same expected job after a revision change."""
    if not _same_capture(witness, current_owner, current_job):
        raise StateChangedError('Grid job, source session or selected load changed')
    _validate_job(witness.repository, witness.selector, witness.job, witness.owner)
    verification = witness.repository.verify_selected_values({witness.selector.path: witness.job})
    return _issue(witness.repository, witness.selector, witness.job, witness.owner, verification)

"""Owned prep captures and ordered canonical shift/ACK preparation.

Workers validate/freeze musical rows. GUI callers carry observed owners and
bounded command metadata; these objects grant no native source permission.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import ClassVar
from uuid import UUID

from . import prep_edits as edits
from .grid_edit_intents import GridOwner, GridSelector, DurableGridWitness, bind_durable_grid
from .mutation_domain import (
    ObservedDict, ObservedList, FrozenDict, FrozenList,
    freeze_private_json as _freeze_private_json,
    freeze_private_json_with_alias_check, numeric_triple, observe,
)
from .rekordbox_write import WriteProofError
from .state_io import StateChangedError
from .state_repository import InvalidState, SelectedValuesMismatch, StateRepository, StateVerification, _same_json


_ISSUER = object()
_HEADERS = frozenset(('prepared', 'error', 'sha256', 'epoch', 'version', 'native_ready', 'identity_pending'))
# Keep the existing projection export while recipe reuse uses the companion API.
freeze_private_json = _freeze_private_json


class PrepCaptureIneligible(ValueError):
    """An unchanged legacy/full-freeze path must retain this pending input."""


def _uuid(value):
    if type(value) is not str:
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _frozen(value):
    if value is None or type(value) in (str, int, float, bool):
        return value
    return observe(value).frozen_snapshot()


def _plain(value):
    """Explicit worker thaw; deepcopy(FrozenDict) deliberately retains identity."""
    if isinstance(value, dict):
        return {key: _plain(child) for key, child in value.items()}
    if isinstance(value, list):
        return [_plain(child) for child in value]
    return value


def _exclusive_component(queue, selected, component):
    """Reuse cannot introduce aliases with another current musical subtree."""
    target = selected[component]
    identities = set()
    pending = [target]
    while pending:
        value = pending.pop()
        if not isinstance(value, (dict, list)) or id(value) in identities:
            continue
        identities.add(id(value))
        if type(value) is ObservedList and numeric_triple(value) is not None:
            continue
        pending.extend(value.values() if isinstance(value, dict) else value)
    visited = set()
    pending = [queue]
    while pending:
        value = pending.pop()
        if not isinstance(value, (dict, list)) or id(value) in visited:
            continue
        if id(value) in identities:
            return False
        visited.add(id(value))
        if type(value) is ObservedList and numeric_triple(value) is not None:
            continue
        if value is selected:
            pending.extend(child for key, child in value.items() if key != component)
        else:
            pending.extend(value.values() if isinstance(value, dict) else value)
    return True


@dataclass(frozen=True, slots=True, eq=False, init=False)
class OwnedPrepQueue:
    queue: ObservedList
    repository: StateRepository
    repository_generation: int
    area_generation: int
    revision: int
    _issuance: object = field(init=False, repr=False)

    def __init__(self, queue, repository, repository_generation, area_generation, revision, *, _issuance=None):
        if (_issuance is not _ISSUER or type(queue) is not ObservedList
                or type(repository) is not StateRepository):
            raise PrepCaptureIneligible('Prep queue requires a private owned producer')
        for name, value in (('queue', queue), ('repository', repository),
                ('repository_generation', repository_generation), ('area_generation', area_generation),
                ('revision', revision), ('_issuance', _issuance)):
            object.__setattr__(self, name, value)


@dataclass(frozen=True, slots=True)
class QueueCapture:
    owned: OwnedPrepQueue
    revision: int


@dataclass(frozen=True, slots=True)
class PrepJobOwner:
    repository: StateRepository
    repository_generation: int
    area_generation: int
    source: str
    source_kind: str
    library_id: str
    source_session: object
    job_id: str
    track_id: str
    path: str
    native_id: str
    track_uuid: str
    native_path: str


def _job_owner(owner, job):
    return PrepJobOwner(owner.repository, owner.repository_generation, owner.area_generation,
        owner.source, owner.source_kind, owner.library_id, owner.source_session, job['id'],
        job['track_id'], job['path'], job.get('native_id', ''), job.get('source_uuid', ''), job.get('native_path', ''))


@dataclass(frozen=True, slots=True, eq=False, init=False)
class PreparedGridSelection:
    capture: QueueCapture
    index: int
    observed_job: ObservedDict
    job_revision: int
    frozen_job: FrozenDict
    rows: FrozenList
    witness: DurableGridWitness
    owner: GridOwner
    row_count: int
    first_ms: int
    last_ms: int
    predecessor_ids: tuple[str, ...]
    cue_digest: str
    body_digest: str
    zero_shift_noop: bool
    _issuance: object = field(init=False, repr=False)

    def __init__(self, capture, index, observed_job, job_revision, frozen_job, rows, witness,
                 owner, row_count, first_ms, last_ms, predecessor_ids, cue_digest, body_digest, zero_shift_noop, *, _issuance=None):
        if (_issuance is not _ISSUER or type(frozen_job) is not FrozenDict
                or rows is not frozen_job.get('grid') or witness.job is not frozen_job or witness.rows is not rows):
            raise PrepCaptureIneligible('Selected prep view requires its same privately verified job and rows')
        for name, value in locals().copy().items():
            if name not in ('self', '_issuance'):
                object.__setattr__(self, name, value)
        object.__setattr__(self, '_issuance', _issuance)

    @property
    def job_owner(self):
        return _job_owner(self.owner, self.frozen_job)


def _owned_current(owned):
    return (type(owned) is OwnedPrepQueue and owned._issuance is _ISSUER
        and owned.repository.generation == owned.repository_generation
        and owned.repository.area.generation == owned.area_generation
        and owned.repository_generation == owned.area_generation
        and owned.queue.revision == owned.revision and not owned.revision % 2)


def capture_current(capture):
    return (type(capture) is QueueCapture and _owned_current(capture.owned)
            and capture.revision == capture.owned.revision)


def capture_queue(owned):
    if not _owned_current(owned):
        raise StateChangedError('Prep queue producer, repository or mutable owner changed')
    return QueueCapture(owned, owned.revision)


def prepare_owned_queue(private_decoded_queue, repository, *, previous_capture=None):
    """Worker-only conversion of a privately owned actual canonical decode.

    Callers must not pass an exposed GUI list or caller-owned initial_state.
    observe detaches raw descendants. An exact current capture may contribute
    unchanged grid/cue children; attaching a new parent retains both captures'
    recursive mutation guards. No selection or native intention is created here.
    """
    if type(repository) is not StateRepository or type(private_decoded_queue) is not list:
        raise PrepCaptureIneligible('Prep conversion requires its private decoded queue')
    generation = repository.generation
    area_generation = repository.area.generation
    if previous_capture is not None and (not capture_current(previous_capture)
            or previous_capture.owned.repository is not repository):
        raise StateChangedError('Prep publication reuse lost its exact owned queue capture')
    try:
        edits.validate(private_decoded_queue)
        if len({job['id'] for job in private_decoded_queue}) != len(private_decoded_queue):
            raise PrepCaptureIneligible('Duplicate legacy job IDs require the unchanged full-freeze route')
        publication = private_decoded_queue
        if previous_capture is not None:
            previous = {job['id']: job for job in previous_capture.owned.queue}
            publication = []
            for job in private_decoded_queue:
                staged = dict(job)
                prior = previous.get(job['id'])
                if prior is not None:
                    for component in ('grid', 'cues'):
                        child = prior[component]
                        if type(child) is ObservedList and _same_json(job[component], child):
                            staged[component] = child
                publication.append(staged)
        queue = observe(publication)
        for job in queue:
            if len(job['grid']) >= 2048:
                job['grid'].frozen_snapshot()
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        if previous_capture is not None and not capture_current(previous_capture):
            raise StateChangedError('Prep mutable owner changed during publication conversion') from error
        raise PrepCaptureIneligible(str(error)) from error
    if (generation != area_generation or generation != repository.generation
            or area_generation != repository.area.generation
            or previous_capture is not None and not capture_current(previous_capture)):
        raise StateChangedError('Prep canonical owner changed during conversion')
    return OwnedPrepQueue(queue, repository, generation, area_generation, queue.revision, _issuance=_ISSUER)


def _zero_shift_noop(rows):
    """Match native zero-shift results after complete v2 schema validation.

    Native continuity is stricter than the saved-job schema. Keep scanning after
    a precision mismatch so a later discontinuity retains its native refusal.
    """
    unchanged = True
    previous = None
    for row in rows:
        number = row[0]
        if previous is not None and number != previous % 4 + 1:
            raise WriteProofError('Invalid or discontinuous primary grid')
        tempo = row[2]
        if tempo != round(tempo * 100) / 100:
            unchanged = False
        previous = number
    return unchanged


def capture_selection(capture, owner):
    """Worker-only same-observed-job snapshot and exact canonical witness."""
    if not capture_current(capture) or type(owner) is not GridOwner:
        raise StateChangedError('Selected prep capture no longer owns its queue')
    if owner.repository is not capture.owned.repository or owner.source_kind != 'rekordbox-db':
        raise PrepCaptureIneligible('Selected prep source has no durable native grid capture')
    matches = [(index, job) for index, job in enumerate(capture.owned.queue)
               if job.get('track_id') == owner.track_id]
    if len(matches) != 1:
        raise PrepCaptureIneligible('Selected prep job is absent or ambiguous')
    index, job = matches[0]
    if type(job) is not ObservedDict or type(job.get('version')) is not int or job.get('version') != 2 or job.get('native_ready') is not True or not job.get('grid'):
        raise PrepCaptureIneligible('Selected grid uses its unchanged full-freeze route')
    revision = job.revision
    frozen = job.frozen_snapshot()
    prefix = tuple((operation['id'], operation['before'], operation['after']) for operation in frozen['operations'])
    selector = GridSelector(('settings', edits.KEY, index), frozen['id'], frozen['track_id'],
        frozen['source'], frozen['library_id'], frozen.get('native_id', ''), frozen.get('source_uuid', ''),
        frozen.get('native_path', ''), prefix)
    witness = bind_durable_grid(owner.repository, selector, frozen, owner)
    if not capture_current(capture) or job.revision != revision:
        raise StateChangedError('Selected prep rows changed during capture')
    rows = frozen['grid']
    return PreparedGridSelection(capture, index, job, revision, frozen, rows, witness, owner,
        len(rows), rows[0][1], rows[-1][1], tuple(operation[0] for operation in prefix),
        edits.digest(frozen['cues']), _body_digest(frozen),
        _zero_shift_noop(rows), _issuance=_ISSUER)


def _same_owner(first, current, *, selected):
    if type(current) is not GridOwner:
        return False
    scalar = ('repository_generation', 'area_generation', 'source', 'source_kind', 'library_id',
              'track_id', 'path', 'native_id', 'track_uuid', 'native_path')
    return (first.repository is current.repository and first.source_session is current.source_session
        and (not selected or first.selected_load is current.selected_load)
        and all(getattr(first, name) == getattr(current, name) for name in scalar))


def selection_owners_current(selection, current_owner):
    """Bounded GUI ownership only; worker canonical binding remains required."""
    return (type(selection) is PreparedGridSelection and selection._issuance is _ISSUER
        and capture_current(selection.capture) and _same_owner(selection.owner, current_owner, selected=True)
        and selection.capture.owned.queue[selection.index] is selection.observed_job
        and selection.observed_job.revision == selection.job_revision)


def shift_gate(selection, value, pending_shifts=()):
    if type(selection) is not PreparedGridSelection or type(value) is not int:
        return 'fallback'
    if type(pending_shifts) is not tuple or any(type(delta) is not int for delta in pending_shifts):
        return 'fallback'
    offset = sum(pending_shifts)
    if selection.first_ms + offset + value < 0 or selection.last_ms + offset + value > 0xffffffff:
        return 'fallback'
    if value == 0:
        return 'noop' if selection.zero_shift_noop else 'fallback'
    return 'shift'


@dataclass(frozen=True, slots=True)
class ShiftRequest:
    selection: PreparedGridSelection
    operation_id: str
    value: int
    predecessor_ids: tuple[str, ...]
    lineage: tuple = ()
    kind: ClassVar[str] = 'shift'

    @property
    def capture(self):
        return self.lineage[-1].current if self.lineage else self.selection.capture

    @property
    def job_owner(self):
        return self.selection.job_owner


@dataclass(frozen=True, slots=True)
class GridRequest(ShiftRequest):
    """Ordered grid math on the same issued native-ready capture and lineage."""
    operation: str = 'shift'
    kind: ClassVar[str] = 'grid'


@dataclass(frozen=True, slots=True)
class CueRequest:
    selection: PreparedGridSelection
    operation_id: str
    page: str
    slot: int
    operation: str
    position: int | None
    predecessor_ids: tuple[str, ...]
    before_cues: FrozenList
    after_cues: FrozenList
    lineage: tuple = ()
    kind: ClassVar[str] = 'cue'

    @property
    def capture(self):
        return self.lineage[-1].current if self.lineage else self.selection.capture

    @property
    def job_owner(self):
        return self.selection.job_owner


@dataclass(frozen=True, slots=True)
class SourceAckRequest:
    capture: QueueCapture
    job_owner: PrepJobOwner
    head_id: str
    kind: str
    expected_prepared: FrozenDict | None
    prepared: FrozenDict | None
    predecessor_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True, eq=False, init=False)
class PreparedPrepCommit:
    request: ShiftRequest | GridRequest | CueRequest | SourceAckRequest
    capture: QueueCapture
    queue: list
    publication: OwnedPrepQueue
    before_job: FrozenDict | None
    after_job: FrozenDict | None
    added_ids: tuple[str, ...]
    retired_ids: tuple[str, ...]

    _issuance: object = field(init=False, repr=False)

    def __init__(self, request, capture, queue, publication, before_job, after_job, added_ids, retired_ids,
                 *, _issuance=None):
        if _issuance is not _ISSUER:
            raise StateChangedError('Prep recipes require private worker composition')
        for name, value in locals().copy().items():
            if name not in ('self', '_issuance'):
                object.__setattr__(self, name, value)
        object.__setattr__(self, '_issuance', _issuance)


@dataclass(frozen=True, slots=True, eq=False, init=False)
class PrepQueueAck:
    previous: QueueCapture
    current: QueueCapture
    selection: PreparedGridSelection | None
    job_owner: PrepJobOwner
    before_job: FrozenDict | None
    after_job: FrozenDict | None
    added_ids: tuple[str, ...]
    retired_ids: tuple[str, ...]
    before_grid_digest: str
    after_grid_digest: str
    before_cues_digest: str
    after_cues_digest: str
    before_ids: tuple[str, ...]
    after_ids: tuple[str, ...]
    before_body_digest: str
    after_body_digest: str
    _issuance: object = field(init=False, repr=False)

    def __init__(self, *, _issuance=None, **values):
        if _issuance is not _ISSUER:
            raise StateChangedError('Prep edges require verified durable publication')
        for name, value in values.items():
            object.__setattr__(self, name, value)
        object.__setattr__(self, '_issuance', _issuance)


def _same_capture(first, second):
    return (type(first) is QueueCapture and type(second) is QueueCapture
        and first.owned is second.owned and first.revision == second.revision)


def _ids(job):
    return tuple(operation['id'] for operation in job['operations']) if job is not None else ()


def _queue_identity_order(queue):
    """Check only queue-wide shape; owned members retain their validated facts.

    Exact membership comparison and unselected whole-job hashes below prove
    these are the already admitted records. Do not reinterpret legacy member
    semantics while checking the bounded list's identity and ordering rules.
    """
    if not isinstance(queue, list) or len(queue) > 256:
        raise ValueError('Invalid pending prep queue')
    identities: list[tuple[str, str]] = []
    job_ids = set()
    track_ids = set()
    for job in queue:
        if not isinstance(job, dict):
            raise ValueError('Invalid pending prep identity')
        job_id = job.get('id')
        track_id = job.get('track_id')
        if not isinstance(job_id, str) or not job_id or not isinstance(track_id, str) or not track_id:
            raise ValueError('Invalid pending prep identity')
        if job_id in job_ids or track_id in track_ids:
            raise ValueError('Ambiguous pending prep identity')
        job_ids.add(job_id)
        track_ids.add(track_id)
        identities.append((job_id, track_id))
    return tuple(identities)


def _find_job(queue, owner):
    matches = [(index, job) for index, job in enumerate(queue)
               if job.get('track_id') == owner.track_id]
    if len(matches) > 1:
        raise StateChangedError('Prep target identity is ambiguous')
    if not matches:
        return None, None
    index, job = matches[0]
    binding = (job['id'], job['source'], job['library_id'], job['path'],
               job.get('native_id', ''), job.get('source_uuid', ''), job.get('native_path', ''))
    expected = (owner.job_id, owner.source, owner.library_id, owner.path,
                owner.native_id, owner.track_uuid, owner.native_path)
    if binding != expected:
        raise StateChangedError('Prep job/source/native binding changed')
    return index, job


def _body_digest(job):
    return edits.digest({key: value for key, value in job.items() if key not in _HEADERS})


def _component_digest(job, component):
    return edits.digest(job[component]) if job is not None else ''


def _base_job(request):
    base = request.selection.frozen_job
    present = True
    for edge in request.lineage:
        if edge.job_owner.job_id == request.job_owner.job_id:
            if edge.after_job is None:
                # An accepted suffix may wait while its last predecessor retires.
                # This exact committed edge owns the absent-job continuation;
                # no new entry or view witness is inferred from that absence.
                base = {**edge.before_job, 'operations': [], 'prepared': None}
                present = False
            else:
                base = edge.after_job
                present = True
    return base, present


def _expected_body_anchor(request):
    """Return the latest authoritative job object, never an earlier origin."""
    for edge in reversed(request.lineage):
        if edge.job_owner.job_id == request.job_owner.job_id:
            return edge.after_job
    return request.selection.frozen_job


def _origin_facts(request):
    selection = request.selection
    if type(selection) is not PreparedGridSelection or selection._issuance is not _ISSUER:
        raise StateChangedError('Prep command lost its privately issued GUI origin')
    return (selection.capture, selection.predecessor_ids, selection.witness.grid_digest,
            selection.cue_digest, selection.body_digest)


def _advance_facts(request, facts, edge):
    capture, ids, grid_digest, cue_digest, body_digest = facts
    if (type(edge) is not PrepQueueAck or edge._issuance is not _ISSUER
            or not _same_capture(capture, edge.previous)):
        raise StateChangedError('Prep committed lineage is not contiguous with its GUI origin')
    if edge.job_owner.job_id == request.job_owner.job_id:
        if (edge.job_owner != request.job_owner or edge.before_ids != ids
                or edge.before_grid_digest != grid_digest or edge.before_cues_digest != cue_digest
                or edge.before_body_digest != body_digest):
            raise StateChangedError('Prep edge differs from its complete expected job/component/prefix')
        return edge.current, edge.after_ids, edge.after_grid_digest, edge.after_cues_digest, edge.after_body_digest
    _old_index, old = _find_job(edge.previous.owned.queue, request.job_owner)
    _new_index, new = _find_job(edge.current.owned.queue, request.job_owner)
    if old is not new:
        raise StateChangedError('An unrelated prep edge replaced the pending command owner')
    return edge.current, ids, grid_digest, cue_digest, body_digest


def _lineage_facts(request):
    facts = _origin_facts(request)
    if type(request.lineage) is not tuple:
        raise StateChangedError('Prep lineage must be an immutable committed sequence')
    for edge in request.lineage:
        facts = _advance_facts(request, facts, edge)
    return facts


def _validate_request(request, capture):
    if type(request) not in (ShiftRequest, GridRequest, CueRequest, SourceAckRequest):
        raise StateChangedError('Unknown prep command type')
    if type(request) is not SourceAckRequest:
        facts = _lineage_facts(request)
        actual_capture = facts[0]
    else:
        actual_capture = request.capture
    if not _same_capture(actual_capture, capture):
        raise StateChangedError('Prep command does not own the current captured queue')
    if not capture_current(capture):
        raise StateChangedError('Prep queue changed after command capture')
    if type(request) is not SourceAckRequest:
        facts = _lineage_facts(request)
        if not _same_capture(facts[0], capture) or request.predecessor_ids[:len(facts[1])] != facts[1]:
            raise StateChangedError('Prep command has an unknown predecessor lineage')
    owner = request.job_owner
    if (type(owner) is not PrepJobOwner or owner.repository is not capture.owned.repository
            or owner.repository_generation != capture.owned.repository_generation
            or owner.area_generation != capture.owned.area_generation):
        raise StateChangedError('Prep command belongs to another canonical owner')
    prefix = request.predecessor_ids
    if (type(prefix) is not tuple or len(prefix) > 2048
            or any(not _uuid(operation) for operation in prefix) or len(set(prefix)) != len(prefix)):
        raise ValueError('Prep command has an invalid predecessor sequence')
    if type(request) is SourceAckRequest:
        if (request.kind not in ('prepared', 'completed') or not _uuid(request.head_id)
                or not prefix or prefix[0] != request.head_id
                or request.expected_prepared is not None and type(request.expected_prepared) is not FrozenDict
                or request.prepared is not None and type(request.prepared) is not FrozenDict):
            raise ValueError('Unknown native prep acknowledgment')
        return
    selection = request.selection
    if type(selection) is not PreparedGridSelection or selection._issuance is not _ISSUER:
        raise StateChangedError('Prep command lost its exact immutable GUI origin')
    if not _uuid(request.operation_id) or request.operation_id in prefix:
        raise ValueError('Prep operation identity is invalid or already present')
    if type(request.lineage) is not tuple or any(type(edge) is not PrepQueueAck
            or edge._issuance is not _ISSUER for edge in request.lineage):
        raise StateChangedError('Prep command has unknown committed lineage')
    if type(request) is ShiftRequest:
        if type(request.value) is not int or request.value == 0:
            raise ValueError('A measured shift command must have its distinct integer value')
    elif type(request) is GridRequest:
        if (type(request.operation) is not str
                or request.operation not in ('shift', 'downbeat', 'double', 'halve', 'bpm')
                or type(request.value) is not int):
            raise ValueError('Unknown ordered grid command')
    elif (request.page not in ('hot', 'memory') or type(request.slot) is not int or not 0 <= request.slot < 8
            or request.operation not in ('add', 'delete')
            or type(request.before_cues) is not FrozenList or type(request.after_cues) is not FrozenList
            or len(request.before_cues) > 32 or len(request.after_cues) > 32):
        raise ValueError('Unknown bounded cue-overlap command')
    return facts


@dataclass(frozen=True, slots=True, eq=False, init=False)
class _CapturedPrepInput:
    """Private worker input; unchanged rows were proved at this original token."""
    repository: StateRepository
    request: ShiftRequest | GridRequest | CueRequest | SourceAckRequest
    capture: QueueCapture
    proof: StateVerification
    queue: list
    _issuance: object = field(init=False, repr=False)

    def __init__(self, repository, request, capture, proof, queue, *, _issuance=None):
        if _issuance is not _ISSUER:
            raise StateChangedError('Indexed prep inputs require their actual worker capture')
        for name, value in (('repository', repository), ('request', request),
                ('capture', capture), ('proof', proof), ('queue', queue), ('_issuance', _issuance)):
            object.__setattr__(self, name, value)


def _require_original_capture(repository, proof, capture):
    if (not capture_current(capture) or capture.owned.repository is not repository
            or not repository.current_verification(proof)):
        raise StateChangedError('Original prep input revision or mutable ownership changed')


def _require_captured_input(captured, repository, request, queue, capture):
    if (type(captured) is not _CapturedPrepInput or captured._issuance is not _ISSUER
            or captured.repository is not repository or captured.request is not request
            or captured.capture is not capture or captured.queue is not queue):
        raise StateChangedError('Indexed prep input differs from its original worker capture')
    _require_original_capture(repository, captured.proof, capture)


def _prepare_whole_captured_request(repository, request, capture, original_proof=None):
    """Actual whole-queue fallback; a later capture never renews original P."""
    if original_proof is not None:
        _require_original_capture(repository, original_proof, capture)
    path = ('settings', edits.KEY)
    captured_proof, values = repository.capture_selected_values((path,))
    proof = captured_proof if original_proof is None else original_proof
    _require_original_capture(repository, proof, capture)
    if path not in values:
        raise StateChangedError('Saved prep queue disappeared; preserve its intentions')
    prepared = compose_request(request, values[path], capture=capture)
    _require_original_capture(repository, proof, capture)
    return proof, prepared


def prepare_captured_request(repository, request):
    """Worker-only indexed input, preserving the original canonical read proof.

    The selected row is a fresh private plain capture, consumed synchronously.
    Unselected patch rows are the exact immutable snapshots verified below;
    public mutable owners are reserved for GUI publication, never patch data.
    """
    if type(repository) is not StateRepository or type(request) not in (ShiftRequest, GridRequest, CueRequest, SourceAckRequest):
        raise StateChangedError('Prep capture requires its actual repository and closed request')
    capture = request.capture
    if (not capture_current(capture) or capture.owned.repository is not repository
            or request.job_owner.repository is not repository):
        raise StateChangedError('Prep request belongs to another captured repository')
    _validate_request(request, capture)
    order = _queue_identity_order(capture.owned.queue)
    selected_position = next((position for position, identity in enumerate(order)
                              if identity[1] == request.job_owner.track_id), None)
    if selected_position is None:
        return _prepare_whole_captured_request(repository, request, capture)
    path = ('settings', edits.KEY, selected_position)
    try:
        proof, values = repository.capture_selected_values((path,))
    except InvalidState as error:
        raise StateChangedError('Canonical prep queue is missing or malformed') from error
    _require_original_capture(repository, proof, capture)
    if path not in values:
        return _prepare_whole_captured_request(repository, request, capture, proof)
    logical_queue = []
    unchanged = {}
    for position, observed_job in enumerate(capture.owned.queue):
        if position == selected_position:
            logical_queue.append(values[path])
            continue
        frozen_job = observed_job.frozen_snapshot()
        unchanged[('settings', edits.KEY, position)] = frozen_job
        logical_queue.append(frozen_job)
    _require_original_capture(repository, proof, capture)
    try:
        repository.verify_selected_values(unchanged, missing=(('settings', edits.KEY, len(order)),))
    except SelectedValuesMismatch:
        # Exact repository comparison also checks dictionary order. The raw
        # composer retains its prior sorted-JSON semantic comparison, but only
        # while this SAME original token and GUI occurrence remain current.
        return _prepare_whole_captured_request(repository, request, capture, proof)
    _require_original_capture(repository, proof, capture)
    captured = _CapturedPrepInput(repository, request, capture, proof, logical_queue, _issuance=_ISSUER)
    prepared = _compose_request(request, logical_queue, capture=capture, captured=captured)
    _require_original_capture(repository, proof, capture)
    return proof, prepared


def compose_request(request, current_canonical_queue, *, capture):
    """Worker-only composition; transport binds these values to its read token.

    The privately issued whole-job witness proves the original GUI capture. It
    is NOT claimed current over changed canonical headers. Fresh canonical input
    may replace only the explicit canonical-owned header whitelist; body, musical
    components, identities and operations still match that origin/known edges.
    The resulting complete published job receives a NEW exact witness only after
    durable commit. A canonical read token alone never becomes a GUI witness.
    """
    return _compose_request(request, current_canonical_queue, capture=capture)


def _compose_request(request, current_canonical_queue, *, capture, captured=None):
    facts = _validate_request(request, capture)
    if captured is not None:
        _require_captured_input(captured, capture.owned.repository, request, current_canonical_queue, capture)
    if type(current_canonical_queue) is not list:
        raise StateChangedError('Canonical prep queue is missing or malformed')
    current_order = _queue_identity_order(current_canonical_queue)
    if current_order != _queue_identity_order(capture.owned.queue):
        raise StateChangedError('Canonical prep queue membership changed')
    owner = request.job_owner
    selected_position = next((position for position, identity in enumerate(current_order)
                              if identity[1] == owner.track_id), None)
    if selected_position is not None:
        edits.validate([current_canonical_queue[selected_position]])
    index, current = _find_job(current_canonical_queue, owner)
    _observed_index, observed_job = _find_job(capture.owned.queue, owner)
    if type(request) is SourceAckRequest:
        if observed_job is None or current is None:
            raise StateChangedError('Native prep acknowledgment lost its original job')
        expected = observed_job.frozen_snapshot()
        present = True
    else:
        expected, present = _base_job(request)
    if bool(current is not None) != present or bool(observed_job is not None) != present:
        raise StateChangedError('Prep job presence differs from its committed lineage')
    if current is not None:
        current_body_digest = _body_digest(current)
        if (captured is not None and type(request) in (ShiftRequest, GridRequest, CueRequest)
                and facts is not None and type(expected) is FrozenDict
                and expected is _expected_body_anchor(request)):
            expected_body_digest = facts[4]
        else:
            expected_body_digest = _body_digest(expected)
        if current_body_digest != expected_body_digest:
            raise StateChangedError('Canonical prep musical body changed before composition')
        if _ids(current) != request.predecessor_ids:
            raise StateChangedError('Prep predecessor order changed before composition')
    else:
        if request.predecessor_ids:
            raise StateChangedError('Retired prep continuation has unknown predecessors')
    before_projected = False
    reused_current = False
    frozen_before = None
    if captured is not None and current is not None:
        if type(current['version']) is not int or current['version'] != 2 or current['native_ready'] is not True:
            raise StateChangedError('Accepted native prep command changed semantic profile')
        try:
            frozen_before, alias_free = freeze_private_json_with_alias_check(current)
        except ValueError as error:
            if type(error) is not ValueError:
                raise
            base = _plain(current)
        else:
            before_projected = True
            if alias_free:
                # Only this detached private tree may become the recipe itself.
                # Aliases require the old clone, which intentionally splits them.
                base = current
                reused_current = True
            else:
                base = _plain(current)
    else:
        base = _plain(current) if current is not None else _plain(expected)
    if type(base['version']) is not int or base['version'] != 2 or base['native_ready'] is not True:
        raise StateChangedError('Accepted native prep command changed semantic profile')
    # Unselected rows must still be the exact observed public queue. Reuse those
    # mutable owners in publication; never encode an older full GUI queue over
    # independently changed durable musical contents.
    observed_by_id = {job['id']: job for job in capture.owned.queue}
    if captured is None:
        for row in current_canonical_queue:
            if row['id'] == owner.job_id:
                continue
            observed = observed_by_id.get(row['id'])
            if observed is None or edits.digest(observed.frozen_snapshot()) != edits.digest(row):
                raise StateChangedError('An unrelated canonical prep job changed')
    added: tuple[str, ...] = ()
    retired: tuple[str, ...] = ()
    if type(request) is SourceAckRequest:
        if _frozen(base['prepared']) != request.expected_prepared:
            raise StateChangedError('Native prep acknowledgment changed its prepared request')
        if request.kind == 'prepared':
            if request.prepared is None:
                raise ValueError('Prepared acknowledgment has no exact request')
            base['prepared'] = _plain(request.prepared)
        else:
            if request.expected_prepared is None or request.prepared is not None:
                raise ValueError('Completed acknowledgment lacks its original prepared request')
            base['operations'] = base['operations'][1:]
            base['prepared'] = None
            retired = (request.head_id,)
    else:
        kind = 'grid' if type(request) in (ShiftRequest, GridRequest) else 'cue'
        before = base['grid' if kind == 'grid' else 'cues']
        if (edits.retryable_grid_endpoint(base) and expected.get('error') == base['error']
                and _frozen(base['prepared']) == expected['prepared']):
            base['error'] = ''
        if kind == 'grid':
            action = request.operation if type(request) is GridRequest else 'shift'
            action, value, pickups, history, inverse = edits.plan_grid_step(before, action, request.value, base)
            edits.update_history(base, history)
            after = edits.grid_edit(before, action, value, base['duration'], native=True,
                                    pickups=pickups, inverse=inverse)
            operation = dict(id=request.operation_id, kind='grid', operation=action, value=value,
                page='', slot=0, position=None, before=edits.digest(before), after=edits.digest(after))
            if pickups:
                operation['pickups'] = pickups
            if inverse:
                operation['inverse'] = inverse
        else:
            if _frozen(before) != request.before_cues:
                raise StateChangedError('Cue overlap changed its captured bounded component')
            after = edits.cue_edit(before, request.page, request.slot, request.operation, request.position)
            if _frozen(after) != request.after_cues:
                raise StateChangedError('Cue overlap changed its intended bounded component')
            operation = dict(id=request.operation_id, kind='cue', operation=request.operation, value=0,
                page=request.page, slot=request.slot, position=request.position,
                before=edits.digest(before), after=edits.digest(after))
        if after == before:
            raise StateChangedError('A no-op command must not create a pending native intention')
        base['operations'].append(operation)
        base['grid' if kind == 'grid' else 'cues'] = after
        added = (request.operation_id,)
    after_job = base if base['operations'] else None
    if after_job is not None:
        edits.validate([after_job])
    queue = list(current_canonical_queue)
    expected_order = list(current_order)
    if index is None:
        queue.append(after_job)
        expected_order.append((owner.job_id, owner.track_id))
    elif after_job is None:
        queue.pop(index)
        expected_order.pop(index)
    else:
        queue[index] = after_job
    if _queue_identity_order(queue) != tuple(expected_order):
        raise StateChangedError('Composed prep queue membership changed')
    publication_rows = [row if row['id'] == owner.job_id else observed_by_id[row['id']] for row in queue]
    if (after_job is not None and observed_job is not None
            and type(request) in (CueRequest, SourceAckRequest)
            and len(after_job['grid']) >= 2048
            and type(observed_job.get('grid')) is ObservedList
            and _same_json(after_job['grid'], observed_job['grid'])
            and _exclusive_component(capture.owned.queue, observed_job, 'grid')):
        # Fresh canonical composition proved these exact cells unchanged. Keep
        # the selected grid's existing mutation owner just as unselected jobs
        # retain theirs; shared/aliased musical trees keep the detached route.
        publication_rows = [{**row, 'grid': observed_job['grid']} if row['id'] == owner.job_id else row
                            for row in publication_rows]
    if not capture_current(capture):
        raise StateChangedError('GUI prep ownership changed before publication observation')
    if captured is not None:
        _require_captured_input(captured, capture.owned.repository, request, current_canonical_queue, capture)
    publication_queue = observe(publication_rows)
    if not capture_current(capture):
        raise StateChangedError('GUI prep ownership changed during publication observation')
    if captured is not None:
        _require_captured_input(captured, capture.owned.repository, request, current_canonical_queue, capture)
    # Only this proved composition may issue from a validated selected result
    # and unchanged observed members. Keep the ORIGINAL capture generations;
    # observing after Restore must never bless a new repository occurrence.
    publication = OwnedPrepQueue(publication_queue, capture.owned.repository,
        capture.owned.repository_generation, capture.owned.area_generation,
        publication_queue.revision, _issuance=_ISSUER)
    frozen_after = None
    if after_job is not None:
        _publication_index, publication_job = _find_job(publication.queue, owner)
        if publication_job is None:
            raise StateChangedError('Prepared prep publication lost its selected job')
        if len(publication_job['grid']) >= 2048:
            publication_job['grid'].frozen_snapshot()
        # Prime the actual mutable publication owner. Queue verification, the
        # replacement view and its new witness can then share this exact job.
        frozen_after = publication_job.frozen_snapshot()
        if reused_current:
            if index is None:
                raise StateChangedError('Reused prep input lost its selected patch position')
            # The private read may be retained by its producer. Seal the patch
            # with the actual publication snapshot before returning custody.
            queue[index] = frozen_after
    if not capture_current(capture):
        raise StateChangedError('GUI prep ownership changed during worker composition')
    if captured is not None:
        _require_captured_input(captured, capture.owned.repository, request, current_canonical_queue, capture)
    if not before_projected:
        frozen_before = _frozen(current)
    return PreparedPrepCommit(request, capture, queue, publication,
        frozen_before, frozen_after, added, retired, _issuance=_ISSUER)


def bind_publication(prepared, current_owner=None):
    """Worker-only durable edge issuance and exact replacement view binding."""
    if (type(prepared) is not PreparedPrepCommit or prepared._issuance is not _ISSUER
            or not capture_current(prepared.capture)):
        raise StateChangedError('Prepared prep publication lost its original owner')
    owned = prepared.publication
    current = capture_queue(owned)
    if not capture_current(prepared.capture) or not capture_current(current):
        raise StateChangedError('Prep publication ownership changed before snapshot verification')
    expected: dict[tuple[str | int, ...], FrozenDict | FrozenList]
    missing: tuple[tuple[str | int, ...], ...]
    if owned.queue:
        count = len(owned.queue)
        expected = {('settings', edits.KEY, index): job.frozen_snapshot()
                    for index, job in enumerate(owned.queue)}
        missing = (('settings', edits.KEY, count),)
    else:
        # Missing index zero cannot distinguish an empty queue from an absent
        # namespace. Its actual empty value still needs the whole-key proof.
        expected = {('settings', edits.KEY): owned.queue.frozen_snapshot()}
        missing = ()
    if not capture_current(prepared.capture) or not capture_current(current):
        raise StateChangedError('Prep publication ownership changed during snapshot verification')
    verification = owned.repository.verify_selected_values(expected, missing=missing)
    if (not capture_current(prepared.capture) or not capture_current(current)
            or not owned.repository.current_verification(verification)):
        raise StateChangedError('Prep publication ownership changed after snapshot verification')
    selection = None
    if current_owner is not None and current_owner.track_id == prepared.request.job_owner.track_id:
        try:
            selection = capture_selection(current, current_owner)
        except PrepCaptureIneligible:
            pass  # The last completed prefix legitimately removed this job.
    before = prepared.before_job
    after = prepared.after_job
    component_before = before
    if before is None and type(prepared.request) in (ShiftRequest, GridRequest, CueRequest):
        component_before, _present = _base_job(prepared.request)
    if after is None:
        if before is None:
            raise StateChangedError('Prep publication has no verified job edge')
        component_after = {**before, 'operations': [], 'prepared': None}
    else:
        component_after = after
    if (type(selection) is PreparedGridSelection and selection._issuance is _ISSUER
            and after is not None and selection.frozen_job is after
            and selection.witness.job is after and selection.rows is after['grid']
            and selection.witness.rows is selection.rows):
        # The freshly bound selection already hashed this exact immutable job.
        after_grid_digest = selection.witness.grid_digest
        after_cues_digest = selection.cue_digest
        after_body_digest = selection.body_digest
    else:
        after_grid_digest = _component_digest(after, 'grid') if after is not None else _component_digest(before, 'grid')
        after_cues_digest = _component_digest(after, 'cues') if after is not None else _component_digest(before, 'cues')
        after_body_digest = _body_digest(component_after)
    before_grid_digest = _component_digest(component_before, 'grid')
    before_cues_digest = _component_digest(component_before, 'cues')
    before_body_digest = _body_digest(component_before)
    if (not capture_current(prepared.capture) or not capture_current(current)
            or not owned.repository.current_verification(verification)):
        raise StateChangedError('Prep publication ownership changed before durable edge issuance')
    return PrepQueueAck(previous=prepared.capture, current=current, selection=selection,
        job_owner=prepared.request.job_owner, before_job=before, after_job=after,
        added_ids=prepared.added_ids, retired_ids=prepared.retired_ids,
        before_grid_digest=before_grid_digest,
        after_grid_digest=after_grid_digest,
        before_cues_digest=before_cues_digest,
        after_cues_digest=after_cues_digest,
        before_ids=_ids(before), after_ids=_ids(after),
        before_body_digest=before_body_digest, after_body_digest=after_body_digest,
        _issuance=_ISSUER)


def publish_prep_ack(ack, current_capture):
    """GUI-only owner comparison; caller installs the prebuilt queue atomically."""
    if (type(ack) is not PrepQueueAck or ack._issuance is not _ISSUER
            or not _same_capture(ack.previous, current_capture)
            or not capture_current(current_capture) or not capture_current(ack.current)):
        raise StateChangedError('Saved prep ACK no longer owns its GUI queue')
    return ack.current.owned


def rebase_request(request, ack):
    """GUI metadata-only advance through one privately verified committed edge."""
    if (type(request) not in (ShiftRequest, GridRequest, CueRequest, SourceAckRequest)
            or type(ack) is not PrepQueueAck or ack._issuance is not _ISSUER
            or not _same_capture(request.capture, ack.previous)):
        raise StateChangedError('Pending prep command has unknown publication lineage')
    if type(request) is SourceAckRequest:
        prefix = request.predecessor_ids
        if ack.job_owner.job_id == request.job_owner.job_id:
            if (ack.job_owner != request.job_owner or ack.after_job is None
                    or not ack.after_ids or ack.after_ids[0] != request.head_id
                    or ack.after_job['prepared'] != request.expected_prepared):
                raise StateChangedError('Native acknowledgment lost its original prepared head')
            prefix = ack.after_ids
        return replace(request, capture=ack.current, predecessor_ids=prefix)
    facts = _lineage_facts(request)
    if request.predecessor_ids[:len(facts[1])] != facts[1]:
        raise StateChangedError('Pending prep command has unknown predecessor IDs')
    advanced = _advance_facts(request, facts, ack)
    prefix = request.predecessor_ids
    if ack.job_owner.job_id == request.job_owner.job_id:
        prefix = tuple(operation for operation in prefix if operation not in ack.retired_ids)
    if prefix[:len(advanced[1])] != advanced[1]:
        raise StateChangedError('Prep committed edge is not the accepted predecessor order')
    return replace(request, predecessor_ids=prefix, lineage=(*request.lineage, ack))

"""Worker-prepared canonical confirmation for one already approved removal.

This owner neither approves a plan nor owns/releases its source reservation.
The controller retains both until native readback and its final durable ACK.
"""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json

from PySide6.QtCore import QEventLoop, QObject, QTimer

from soundbox import graveyard, imports, shared_imports, source_truth
from soundbox.rekordbox_removal_store import confirmation
from soundbox.state_io import StateChangedError
from soundbox.state_repository import _same_json, apply_state_patch, read_state
from .removal import KEY, REVIEW
from .state_commit import StateCommitter, apply_gui_edits, prepare_cache_patch
from .task_owner import TaskOwner
from .workers import OneShotTask


class RemovalConfirmationDurableError(StateChangedError):
    """The exact confirmation is on disk; retain its plan for reconciliation."""
    durable = True


@dataclass(frozen=True)
class _Request:
    library: object
    repository: object
    epoch: tuple
    scope: dict
    review: dict
    intent: dict
    committed: object
    failed: object
    current: object
    kind: str = 'confirmation'
    result: object = None
    native_acks: tuple = ()


@dataclass(frozen=True)
class _Prepared:
    patch: object
    payload: object
    revision: object
    curation_owner: object
    replacements: dict
    removals: tuple


@dataclass(frozen=True)
class _Publication:
    token: object
    library: object
    repository: object
    epoch: tuple
    scope: dict
    revision: object
    curation_owner: object


_MISSING = object()


def _changes(before, after, path, replacements, removals):
    """Changed source-header leaves never replace unrelated settings or pins."""
    if _same_json(before, after):
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key, value in after.items():
            if key in before:
                _changes(before[key], value, (*path, key), replacements, removals)
            else:
                replacements[(*path, key)] = value
        removals.extend((*path, key) for key in before.keys() - after.keys())
    else:
        replacements[path] = after


def _exact_confirmation(document, request):
    settings = document.get('settings', {})
    reviews = settings.get(REVIEW, [])
    return (_same_json(settings.get(KEY), request.intent) and isinstance(reviews, list)
            and all(isinstance(row, dict) and row.get('id') != request.review['id'] for row in reviews))


def _ack_receipts(request):
    result = request.result
    raw = result.get('prepared_plan_raw')
    if (result.get('approved_delete') is not True or type(raw) is not bytes
            or hashlib.sha256(raw).hexdigest() != request.intent['sha256']):
        raise ValueError('Removal acknowledgement lost its exact prepared plan bytes')
    plan = json.loads(raw)
    if (not _same_json(plan, result.get('prepared_plan'))
            or [row['id'] for row in plan['selections']] != request.intent['ids']
            or confirmation(plan) != request.intent['selection_sha256']
            or result.get('outcome') != 'committed'
            or result.get('plan_sha256') != request.intent['sha256']
            or plan.get('operation_id', result.get('operation_id')) != result.get('operation_id')
            or plan.get('native_only') or request.intent.get('native_only')):
        raise ValueError('Removal acknowledgement differs from its approved operation/selection')
    targets = {row['id']: row for row in plan.get('targets', [])}
    receipts = {}
    for selected in plan['selections']:
        native_path = selected.get('native_path')
        target = targets.get(selected['native_id'])
        if native_path is None and target and target['uuid'] == selected.get('uuid'):
            native_path = target['path']
        record = dict(format=graveyard.DISPOSAL_FORMAT, kind='track-disposal',
            source=request.intent['source'], source_kind='rekordbox-db',
            library_id=request.intent['library_id'], local_id=selected['id'],
            native_id=selected['native_id'], uuid=selected.get('uuid', ''), native_path=native_path,
            operation_id=result['operation_id'], path=selected['path'],
            trash=result['trash'].get(selected['path'], ''), kept=selected.get('keep_file', False),
            plan_sha256=request.intent['sha256'])
        receipts[graveyard.disposal_key(record)] = record
    return receipts


def _ack_exact(document, request, receipts):
    settings = document.get('settings', {})
    done = settings.get(graveyard.DISPOSAL_KEY, {})
    ids = set(request.intent['ids'])
    if (KEY in settings or not isinstance(done, dict)
            or not ids <= set(document.get('hidden_tracks', {}))
            or any(not _same_json(done.get(key), record) for key, record in receipts.items())):
        return False
    for key, field in (('analysis_jobs', 'track_id'), ('native_analysis_jobs', 'local_id')):
        if any((row.get('source'), row.get('library_id')) ==
                (request.intent['source'], request.intent['library_id']) and row.get(field) in ids
               for row in settings.get(key, [])):
            return False
    return True


def _durable_on_disk(request):
    document = read_state(request.repository.path)
    if request.kind == 'ack':
        return _ack_exact(document, request, _ack_receipts(request))
    if request.kind == 'dismissal':
        return _dismissal_exact(document, request, _dismissal_receipts(request))
    return _exact_confirmation(document, request)


def _prepared(patch, payload, revision, curation_owner):
    replacements, removals = patch.edits()
    return _Prepared(patch, payload, revision, curation_owner, replacements, removals)


def _dismissal_receipts(request):
    result = request.result
    entries = result.get('dismiss')
    if (result.get('approved_delete') is not True or not isinstance(entries, list) or not entries
            or len({row['id'] for row in entries}) != len(entries)
            or not {row['id'] for row in entries} <= set(request.review['ids'])):
        raise ValueError('Native-absence dismissal differs from its approved selection')
    receipts = {}
    for row in entries:
        if row.get('native_absent') is not True:
            raise ValueError('Dismissal lacks its fresh native-absence observation')
        record = dict(format=graveyard.DISPOSAL_FORMAT, kind='unresolved-entry-dismissal',
            source=request.scope['source'], source_kind='rekordbox-db',
            library_id=request.scope['library_id'], local_id=row['id'],
            native_id=row['native_id'], proof=row['proof'])
        receipts[graveyard.disposal_key(record)] = record
    return receipts


def _dismissal_exact(document, request, receipts):
    settings = document.get('settings', {})
    done = settings.get(graveyard.DISPOSAL_KEY, {})
    reviews = settings.get(REVIEW, [])
    return (isinstance(done, dict) and isinstance(reviews, list)
        and all(isinstance(row, dict) and row.get('id') != request.review['id'] for row in reviews)
        and all(_same_json(done.get(key), record) for key, record in receipts.items()))


def _prepare_dismissal(request, service, curation_owner):
    repository = request.repository
    revision = repository.capture_save_revision()
    receipts = _dismissal_receipts(request)
    keys = (*source_truth._SCOPED_SETTINGS, source_truth.CURATION, shared_imports.BINDINGS,
            REVIEW, graveyard.DISPOSAL_KEY)
    paths = (*((key,) for key in (*source_truth._SCOPED, 'imported')),
             *(('settings', key) for key in keys))
    try:
        proof, values = repository.capture_selected_values(paths)
    except StateChangedError as error:
        if _durable_on_disk(request):
            raise RemovalConfirmationDurableError(
                'Native-absence dismissal is saved; canonical ownership needs reconciliation') from error
        raise
    settings = {key: values[('settings', key)] for key in keys if ('settings', key) in values}
    document = {key: values[(key,)] for key in (*source_truth._SCOPED, 'imported') if (key,) in values}
    document['settings'] = settings
    reviews = settings.get(REVIEW, [])
    if not isinstance(reviews, list) or any(not isinstance(row, dict) for row in reviews):
        raise ValueError('Saved Delete review queue needs reconciliation')
    matching = [row for row in reviews if row.get('id') == request.review['id']]
    already = not matching
    if already:
        if not _dismissal_exact(document, request, receipts):
            raise ValueError('The native-absence dismissal lost its exact approved review')
    elif len(matching) != 1 or not _same_json(matching[0], request.review):
        raise ValueError('The native-absence review changed before acknowledgement')
    done = settings.get(graveyard.DISPOSAL_KEY, {})
    if not isinstance(done, dict):
        raise ValueError('Saved disposal history needs reconciliation')
    replacements = {('settings', REVIEW): [row for row in reviews if row.get('id') != request.review['id']]}
    for key, record in receipts.items():
        if key in done and not _same_json(done[key], record):
            raise ValueError('A saved native-absence receipt changed')
        replacements[('settings', graveyard.DISPOSAL_KEY, key)] = record
    observed = shared_imports.project(deepcopy(request.library), settings.get(shared_imports.BINDINGS, []), unavailable={})
    imports.inject(observed, document.get('imported', {}), repair_missing=False)
    ids = {row['local_id'] for row in receipts.values()}
    if (source_truth.scope(observed) != request.scope or not ids <= graveyard.disposed_ids(
            observed, {**settings, graveyard.DISPOSAL_KEY: {**done, **receipts}}, ids,
            verified=True, imported=document.get('imported', {}))):
        raise ValueError('Fresh readback no longer proves these original native IDs absent')
    candidate = apply_state_patch(document, replacements)
    staged = source_truth.stage_scope(candidate, observed, previous=observed)
    header = staged['settings'][source_truth.CURATION]
    removals = []
    if already:
        replacements[('settings', source_truth.CURATION)] = header
    else:
        _changes(settings.get(source_truth.CURATION), header,
                 ('settings', source_truth.CURATION), replacements, removals)
    patch = repository.prepare_patch(replacements, removals, base=proof)
    patch, payload = prepare_cache_patch(repository, patch, request.library, service, retain=True)
    return _prepared(patch, payload, revision, curation_owner)


def _prepare_ack(request, service, curation_owner):
    repository = request.repository
    revision = repository.capture_save_revision()
    receipts = _ack_receipts(request)
    keys = (*source_truth._SCOPED_SETTINGS, source_truth.CURATION, shared_imports.BINDINGS,
            KEY, graveyard.DISPOSAL_KEY, 'analysis_jobs', 'native_analysis_jobs')
    paths = (*((key,) for key in (*source_truth._SCOPED, 'imported')),
             *(('settings', key) for key in keys))
    try:
        proof, values = repository.capture_selected_values(paths)
    except StateChangedError as error:
        if _durable_on_disk(request):
            raise RemovalConfirmationDurableError(
                'Deletion acknowledgement is saved; canonical ownership needs reconciliation') from error
        raise
    settings = {key: values[('settings', key)] for key in keys if ('settings', key) in values}
    document = {key: values[(key,)] for key in (*source_truth._SCOPED, 'imported') if (key,) in values}
    document['settings'] = settings
    already = KEY not in settings
    if already:
        if not _ack_exact(document, request, receipts):
            raise ValueError('Saved removal acknowledgement differs from its exact operation')
    elif not _same_json({**settings[KEY], 'error': ''}, {**request.intent, 'error': ''}):
        raise ValueError('Another confirmed removal owns the canonical acknowledgement')
    done = settings.get(graveyard.DISPOSAL_KEY, {})
    if not isinstance(done, dict):
        raise ValueError('Saved disposal receipts need reconciliation')
    replacements = {}
    for key, record in receipts.items():
        if key in done and not _same_json(done[key], record):
            raise ValueError('A saved disposal receipt changed; retain the original operation')
        replacements[('settings', graveyard.DISPOSAL_KEY, key)] = record
    remembered = {**done, **receipts}
    hidden = document.get('hidden_tracks', {})
    if isinstance(hidden, list) and all(type(identity) is str for identity in hidden):
        hidden = dict.fromkeys(hidden, '')
        replacements[('hidden_tracks',)] = hidden
    elif not isinstance(hidden, dict):
        raise ValueError('Removal acknowledgement needs canonical dated hidden identities')
    if ('hidden_tracks',) in replacements:
        replacements[('hidden_tracks',)] = {**hidden,
            **{identity: hidden.get(identity, '') for identity in request.intent['ids']}}
    else:
        for identity in request.intent['ids']:
            replacements[('hidden_tracks', identity)] = hidden.get(identity, '')
    ids = set(request.intent['ids'])
    for key, field in (('analysis_jobs', 'track_id'), ('native_analysis_jobs', 'local_id')):
        queue = settings.get(key, [])
        if not isinstance(queue, list) or any(not isinstance(row, dict) for row in queue):
            raise ValueError('Saved analysis intentions need reconciliation')
        desired = [row for row in queue if (row.get('source'), row.get('library_id')) !=
                   (request.intent['source'], request.intent['library_id']) or row.get(field) not in ids]
        if not _same_json(queue, desired):
            replacements[('settings', key)] = desired
    observed = shared_imports.project(deepcopy(request.library), settings.get(shared_imports.BINDINGS, []), unavailable={})
    imports.inject(observed, document.get('imported', {}), repair_missing=False)
    if source_truth.scope(observed) != request.scope:
        raise ValueError('Removal acknowledgement belongs to another readback source')
    if not ids <= graveyard.disposed_ids(observed, {**settings, graveyard.DISPOSAL_KEY: remembered},
                                        ids, verified=True, imported=document.get('imported', {})):
        raise ValueError('Completed deletion lacks its original saved source identities')
    removals = [('settings', KEY)]
    candidate = apply_state_patch(document, replacements, removals)
    staged = source_truth.stage_scope(candidate, observed, previous=observed)
    header = staged['settings'][source_truth.CURATION]
    if already:
        replacements[('settings', source_truth.CURATION)] = header
    else:
        _changes(settings.get(source_truth.CURATION), header,
                 ('settings', source_truth.CURATION), replacements, removals)
    patch = repository.prepare_patch(replacements, removals, base=proof)
    patch, payload = prepare_cache_patch(repository, patch, request.library, service, retain=True)
    return _prepared(patch, payload, revision, curation_owner)


def _prepare(request, service, curation_owner):
    """Read the private canonical baseline; never renew it with repository.load."""
    if request.kind == 'ack':
        return _prepare_ack(request, service, curation_owner)
    if request.kind == 'dismissal':
        return _prepare_dismissal(request, service, curation_owner)
    repository = request.repository
    revision = repository.capture_save_revision()
    settings_keys = (*source_truth._SCOPED_SETTINGS, source_truth.CURATION,
                     shared_imports.BINDINGS, KEY, REVIEW)
    paths = (*(tuple((key,)) for key in (*source_truth._SCOPED, 'imported')),
             *(('settings', key) for key in settings_keys))
    try:
        proof, values = repository.capture_selected_values(paths)
    except StateChangedError as error:
        # Publication may have finished before its private bookkeeping failed.
        # Recognize its exact disk identity without blessing/reloading a stale
        # repository, another manifest, or any unrelated pending confirmation.
        document = read_state(repository.path)
        if _exact_confirmation(document, request):
            raise RemovalConfirmationDurableError(
                'Deletion confirmation is saved; canonical ownership needs reconciliation') from error
        raise
    settings = {key: values[('settings', key)] for key in settings_keys if ('settings', key) in values}
    document = {key: values[(key,)] for key in (*source_truth._SCOPED, 'imported') if (key,) in values}
    document['settings'] = settings
    queue = settings.get(REVIEW, [])
    if not isinstance(queue, list) or any(not isinstance(row, dict) for row in queue):
        raise ValueError('Saved deletion reviews need reconciliation')
    matching = [index for index, row in enumerate(queue) if row.get('id') == request.review['id']]
    already = KEY in settings
    if already:
        if not _exact_confirmation(document, request):
            raise ValueError('Another confirmation or changed review owns the saved Delete intention')
        desired = queue
    else:
        if len(matching) != 1 or not _same_json(queue[matching[0]], request.review):
            raise ValueError('The exact approved deletion review is no longer saved')
        desired = [row for index, row in enumerate(queue) if index != matching[0]]
    replacements = {('settings', KEY): request.intent, ('settings', REVIEW): desired}
    removals = []
    if request.library is not None:
        observed = shared_imports.project(deepcopy(request.library), settings.get(shared_imports.BINDINGS, []), unavailable={})
        imports.inject(observed, document.get('imported', {}), repair_missing=False)
        if source_truth.scope(observed) != request.scope:
            raise ValueError('Removal readback differs from the approved source')
        old_header = settings.get(source_truth.CURATION)
        if old_header is not None and old_header.get('active', {}).get('scope') != request.scope:
            raise ValueError('Saved curation belongs to another library source')
        staged = source_truth.stage_scope(document, observed, previous=observed)
        header = staged['settings'][source_truth.CURATION]
        if already:
            # An earlier durable commit can have failed before GUI delivery.
            # Restore only this authoritative header, with its captured RAM
            # owner fenced at publication; musical/editor drafts stay separate.
            replacements[('settings', source_truth.CURATION)] = header
        else:
            _changes(old_header, header, ('settings', source_truth.CURATION), replacements, removals)
    patch = repository.prepare_patch(replacements, removals, base=proof)
    payload = None
    if request.library is not None:
        patch, payload = prepare_cache_patch(repository, patch, request.library, service, retain=True)
    return _prepared(patch, payload, revision, curation_owner)


class RemovalConfirmationCheckpoint(QObject):
    """One bound confirmation, joined preparation, then an ordered durable pair."""
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.tasks = TaskOwner(self)
        self.tasks.drained.connect(self.schedule)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.pump)
        self.request = None
        self.prepared = None
        self.active = False
        self.error = ''
        self.stopping = False
        self._committer = None
        self._publication = None
        window.tag_controller.idle.connect(self.schedule)
        window._cache_tasks.drained.connect(self.schedule)

    @property
    def pending(self):
        return self.request is not None or self.active or bool(self.tasks.pending)

    def submit(self, before_library, review_job, confirmed_intent, committed, failed, *, current):
        if self.pending or self.stopping:
            return False
        w = self.window
        repository = w._state_repository
        scope = source_truth.scope(w.lib)
        if (not isinstance(review_job, dict) or not review_job.get('id')
                or not isinstance(confirmed_intent, dict)
                or scope['kind'] != 'rekordbox-db'
                or (review_job.get('source'), review_job.get('library_id')) != (scope['source'], scope['library_id'])
                or (confirmed_intent.get('source'), confirmed_intent.get('library_id')) != (scope['source'], scope['library_id'])
                or not isinstance(review_job.get('ids'), list)
                or not isinstance(confirmed_intent.get('ids'), list) or not confirmed_intent['ids']
                or any(type(identity) is not str or not identity for identity in (*review_job['ids'], *confirmed_intent['ids']))
                or not set(confirmed_intent['ids']) <= set(review_job['ids'])
                or bool(confirmed_intent.get('native_only')) != bool(review_job.get('native_only'))
                or before_library is None and not confirmed_intent.get('native_only')):
            raise ValueError('Removal confirmation requires the exact approved source/review')
        self.request = _Request(before_library, repository,
            (repository.generation, repository.area.generation), scope,
            deepcopy(review_job), deepcopy(confirmed_intent), committed, failed, current)
        self.prepared = None
        self.error = ''
        self.schedule()
        return True

    def submit_ack(self, job, result, committed, failed, *, current, native_acks=()):
        if self.pending or self.stopping:
            return False
        w = self.window
        repository = w._state_repository
        scope = source_truth.scope(w.lib)
        if ((job.get('source'), job.get('library_id')) != (scope['source'], scope['library_id'])
                or result.get('library') is None or result.get('approved_delete') is not True):
            raise ValueError('Asynchronous removal acknowledgement requires its approved worker result')
        # Native result/library/plan are private worker transfers. Detach small
        # receipt fields on the worker; do not copy the library on the GUI.
        self.request = _Request(result['library'], repository,
            (repository.generation, repository.area.generation), scope, {}, deepcopy(job),
            committed, failed, current, 'ack', dict(result), native_acks)
        self.prepared = None
        self.error = ''
        self.schedule()
        return True

    def submit_dismissal(self, review_job, result, committed, failed, *, current, native_acks=()):
        if self.pending or self.stopping:
            return False
        w = self.window
        repository = w._state_repository
        scope = source_truth.scope(w.lib)
        if ((review_job.get('source'), review_job.get('library_id')) != (scope['source'], scope['library_id'])
                or result.get('library') is None or result.get('approved_delete') is not True):
            raise ValueError('Native-absence dismissal requires its approved fresh worker result')
        self.request = _Request(result['library'], repository,
            (repository.generation, repository.area.generation), scope, deepcopy(review_job),
            deepcopy(review_job), committed, failed, current, 'dismissal', dict(result), native_acks)
        self.prepared = None
        self.error = ''
        self.schedule()
        return True

    def _current(self, request):
        w = self.window
        try:
            return (self.request is request and w._state_repository is request.repository
                and (request.repository.generation, request.repository.area.generation) == request.epoch
                and source_truth.scope(w.lib) == request.scope and request.current() is True
                and (request.kind == 'dismissal' or KEY not in w.settings or _same_json(
                    {**w.settings[KEY], 'error': ''}, {**request.intent, 'error': ''})))
        except (ValueError, TypeError, AttributeError, RuntimeError):
            return False

    def schedule(self, *_args):
        if self.request is not None and not self.active:
            self.timer.start(0)

    def _finish(self, request, error=None):
        if self.request is not request:
            return
        self.request = None
        self.prepared = None
        self.active = False
        self.error = '' if error is None else str(error)
        if error is None:
            if request.kind in ('ack', 'dismissal'):
                self._publication = _Publication(object(), request.library, request.repository,
                    request.epoch, request.scope, request.repository.capture_save_revision(),
                    self.window.settings.get(source_truth.CURATION, _MISSING))
            try:
                if request.committed() is False:
                    self.error = 'Removal checkpoint is saved; prepared library publication needs attention'
            except Exception as cause:
                attention = RemovalConfirmationDurableError(
                    'Removal checkpoint is saved; its durable continuation needs reconciliation')
                attention.__cause__ = cause
                self.error = str(attention)
                request.failed(attention)
            finally:
                self._publication = None
        else:
            request.failed(error)

    def publication_for(self, library):
        publication = self._publication
        if publication is not None and self.publication_current(publication.token, library):
            return publication.token
        return None

    def publication_current(self, token, original_raw_library):
        """Only this successful callback can consume its exact durable readback."""
        publication = self._publication
        if (publication is None or publication.token is not token
                or publication.library is not original_raw_library):
            return False
        w = self.window
        try:
            return (w._state_repository is publication.repository
                and (publication.repository.generation, publication.repository.area.generation) == publication.epoch
                and publication.repository.capture_save_revision() == publication.revision
                and source_truth.scope(w.lib) == publication.scope
                and source_truth.scope(original_raw_library) == publication.scope
                and w.settings.get(source_truth.CURATION, _MISSING) is publication.curation_owner)
        except (ValueError, TypeError, AttributeError, RuntimeError):
            return False

    def _retry(self, error, request, revision):
        if (isinstance(error, StateChangedError) and not getattr(error, 'durable', False)
                and self._current(request)
                and request.repository.capture_save_revision() != revision):
            self.prepared = None
            self.active = False
            self.schedule()
            return True
        return False

    def _publish(self, request, prepared):
        """Only a proved durable commit can retire these exact RAM intentions."""
        w = self.window
        replacements = dict(prepared.replacements)
        if ('settings', REVIEW) in replacements:
            reviews = w.settings.get(REVIEW, [])
            if not isinstance(reviews, list) or any(not isinstance(row, dict) for row in reviews):
                raise ValueError('Newer RAM Delete reviews need reconciliation')
            matching = [row for row in reviews if row.get('id') == request.review['id']]
            if (len(matching) > 1 or matching and not _same_json(matching[0], request.review)):
                raise ValueError('The approved RAM Delete review changed before retirement')
            replacements[('settings', REVIEW)] = [row for row in reviews if row.get('id') != request.review['id']]
        if request.kind == 'ack':
            selected = set(request.intent['ids'])
            hidden = replacements.pop(('hidden_tracks',), None)
            if hidden is not None:
                # Canonical legacy lists normalize just as the old full save
                # did. RAM still merges only selected leaves, retaining newer
                # unrelated Hide/Unhide intentions and dates.
                for identity in selected:
                    replacements[('hidden_tracks', identity)] = hidden[identity]
            for key, field in (('analysis_jobs', 'track_id'), ('native_analysis_jobs', 'local_id')):
                path = ('settings', key)
                if path not in replacements and key not in w.settings:
                    continue
                queue = w.settings.get(key, [])
                if not isinstance(queue, list) or any(not isinstance(row, dict) for row in queue):
                    raise ValueError('Newer RAM analysis intentions need reconciliation')
                replacements[path] = [row for row in queue if
                    (row.get('source'), row.get('library_id')) !=
                    (request.intent['source'], request.intent['library_id']) or row.get(field) not in selected]
        apply_gui_edits(w, replacements, prepared.removals)

    def _watch(self, worker, retired):
        w = self.window
        w._oneshots = getattr(w, '_oneshots', [])
        w._oneshots.append(worker)
        def joined(task):
            try:
                retired(task)
            finally:
                if task in w._oneshots:
                    w._oneshots.remove(task)
        self.tasks.adopt(worker, joined)
        worker.start()

    def _commit_failed(self, request, prepared, error):
        self.active = False
        if self._retry(error, request, prepared.revision):
            return
        if getattr(error, 'durable', False):
            self._finish(request, error)
            return
        def classify():
            try:
                if _durable_on_disk(request):
                    attention = RemovalConfirmationDurableError(
                        'The exact removal checkpoint is saved; retain its original operation for reconciliation')
                    attention.__cause__ = error
                    return attention
            except (OSError, ValueError, TypeError, KeyError):
                pass  # No successful state claim without readable exact proof.
            return error
        worker = OneShotTask(classify, log_label='Removal checkpoint failure observation')
        self._watch(worker, lambda task: self._finish(request, task.result))

    def pump(self):
        request = self.request
        if request is None or self.active or self.tasks.pending:
            return
        w = self.window
        if not self._current(request):
            self._finish(request, StateChangedError('Removal approval/source ownership changed before saving'))
            return
        committer = w._state_committer
        if committer is None:
            committer = w._state_committer = StateCommitter(w)
        if self._committer is not committer:
            committer.owner.drained.connect(self.schedule)
            self._committer = committer
        if (w._state_publication or committer._active or committer.direct_active
                or w._cache_tasks.pending or getattr(w, '_libcache_worker', None) is not None):
            self.timer.start(25)
            return
        if self.prepared is None:
            revision = request.repository.capture_save_revision()
            service = getattr(w, '_cache_process', None)
            curation_owner = w.settings.get(source_truth.CURATION, _MISSING)
            worker = OneShotTask(lambda: _prepare(request, service, curation_owner),
                                 log_label='Deletion confirmation checkpoint')
            def prepared(task):
                if self.request is not request:
                    return
                if isinstance(task.result, Exception):
                    if not self._retry(task.result, request, revision):
                        self._finish(request, task.result)
                elif not self._current(request):
                    self._finish(request, StateChangedError('Removal approval changed during preparation'))
                else:
                    self.prepared = task.result
            self._watch(worker, prepared)
            return
        prepared = self.prepared
        def current():
            return (self._current(request)
                    and w.settings.get(source_truth.CURATION, _MISSING) is prepared.curation_owner)
        def committed():
            try:
                self._publish(request, prepared)
            except (OSError, ValueError, TypeError, RuntimeError) as error:
                attention = RemovalConfirmationDurableError('Removal checkpoint is saved; RAM publication needs reconciliation')
                attention.__cause__ = error
                self._finish(request, attention)
            else:
                self._finish(request)
        def failed(error):
            self._commit_failed(request, prepared, error)
        self.active = True
        try:
            options = {'native_acks': request.native_acks} if request.native_acks else {}
            accepted = committer.submit_prepared_cache(prepared.patch, prepared.payload,
                committed, failed, current=current, publish_gui=False, **options)
        except (OSError, ValueError, TypeError, RuntimeError) as error:
            failed(error)
            return
        if not accepted:
            self.active = False
            self.timer.start(25)

    def flush(self):
        """Lifecycle-only drain; gesture admission never enters a nested loop."""
        if self.error:
            return False
        loop = QEventLoop()
        poll = QTimer()
        poll.setInterval(10)
        poll.timeout.connect(lambda: loop.quit() if not self.pending or self.error else self.schedule())
        poll.start()
        try:
            while self.pending and not self.error:
                loop.exec(QEventLoop.ExcludeUserInputEvents)
        finally:
            poll.stop()
        return not self.pending and not self.error

    def stop(self):
        # Close new admission. The coordinator flushes accepted work before
        # stopping source/cache owners; an existing confirmation stays retained.
        self.stopping = True

    def clear_error(self, *, current):
        """Caller proved separate durable custody; never discard pending work."""
        if self.pending or current() is not True:
            return False
        self.error = ''
        return True


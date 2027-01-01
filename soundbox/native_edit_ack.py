"""Bind one verified native edit to the durable removal of its desktop intent."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from .native_ack import checked_root, NativeAck, pending_queue, retire_ack
from .native_baseline import prepare_baseline
from .native_retirement import (check_archive, create_archive, prepare_retirement, read_seal,
                                require_not_retiring, require_unsealed, retire_prepared, retirement_lease, seal_archive)
from .rekordbox_write import RecoveryRequired, _json, current_path
from .state_io import atomic_bytes, sync_dir
from .state_records import capture_file

_DOMAINS = {
    'soundbox-native-metadata-v1': 'metadata',
    **{f'soundbox-native-metadata-field-v{version}': 'metadata' for version in range(1, 6)},
    'soundbox-native-cues-v1': 'cue',
    'soundbox-native-grid-v1': 'grid',
    'soundbox-native-mytag-v1': 'tag_assignment',
    'soundbox-native-tag-definitions-v1': 'tag_definition',
    'soundbox-native-tag-definition-delete-v1': 'tag_deletion',
    'soundbox-native-tag-definition-rename-v1': 'tag_rename',
    'soundbox-native-tag-order-v1': 'tag_order',
}


def _require(condition):
    if not condition:
        raise RecoveryRequired('Native edit identity changed; preserve the pending operation')


def _root(data, source, library_id):
    key = hashlib.sha256((source + '\0' + library_id).encode()).hexdigest()[:24]
    return data / 'rekordbox_recovery' / 'tag-writes' / key


def require_intent(root, database, library_id, kind, request, *, repository=None):
    """Desktop work must still own its exact persisted head under the writer lease."""
    if root.parent.name != 'tag-writes' or root.parent.parent.name != 'rekordbox_recovery':
        _require(repository is None)
        return  # Standalone stores have no desktop queue or retirement authority.
    data = root.parents[2]
    _require(root == _root(data, str(database), library_id))
    if kind in ('cue', 'grid'):
        rows = pending_queue(data, 'pending_prep_edits', repository=repository)
        jobs = [job for job in rows
                if job['source'] == str(database) and job['library_id'] == library_id
                and job.get('prepared') and job['prepared']['kind'] == kind
                and job['operations'][0]['id'] == job['prepared']['operation_id']
                and _json(job['prepared']['request']) == _json(request)]
        _require(len(jobs) == 1)
        queue_id = jobs[0]['operations'][0]['id']
        _require(isinstance(queue_id, str) and len(queue_id) == 36)
        _require(not _completion_exists(root, queue_id))
        return queue_id
    queue = 'pending_tag_assignments' if kind == 'tag_assignment' else 'pending_tag_definitions'
    rows = pending_queue(data, queue, repository=repository)
    _require(rows and rows[0]['source'] == str(database) and rows[0]['library_id'] == library_id
             and _json(rows[0]['request']) == _json(request))
    _require(not _completion_exists(root, request['operation_id']))


def _completion_exists(root, operation):
    folder = completion_path(root, operation).parent
    require_not_retiring(folder)
    try:
        folder.lstat()
    except FileNotFoundError:
        return False
    return True


def current_receipt(root: Path, kind: str, *, queue_id=None) -> Path:
    """Use legacy evidence only if there is positively no current record."""
    if queue_id is not None and _completion_exists(root, queue_id):
        return completion_path(root, queue_id)
    current, legacy = {
        'grid': ('current-grid.json', 'grid-completed.json'),
        'cue': ('current-result.json', 'last-result.json'),
        'tag_assignment': ('current-assignment.json', 'tag-assignment-completed.json'),
    }[kind]
    return current_path(root, current, legacy)


def completion_path(root: Path, operation_id: str) -> Path:
    _require(isinstance(operation_id, str) and re.fullmatch('[a-f0-9]{32}|[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}', operation_id))
    folder = root / 'edit-results' / operation_id
    _require(folder.resolve() == folder)
    return folder / 'result.json'


def completion_folder(root, operation):
    folder = completion_path(root, operation).parent
    folder.parent.mkdir(mode=0o700, exist_ok=True)
    sync_dir(root)
    try:
        folder.lstat()
    except FileNotFoundError:
        create_archive(folder, operation)
    return folder


def _expected(receipt, digest):
    expected = {'result.json': digest}
    if _DOMAINS[receipt['format']] == 'grid':
        for role in ('DAT', 'EXT'):
            for side in ('before', 'after'):
                expected[side + '.' + role] = receipt['files'][role][side]
    return expected


def publish_completion(root, receipt):
    """Publish immutable evidence before releasing transaction ownership."""
    if receipt['outcome'] != 'committed' or 'baseline_id' not in receipt:
        return
    operation = receipt['operation_id']
    folder = completion_folder(root, operation)
    path = folder / 'result.json'
    raw = _json(receipt)
    try:
        existing, _ = capture_file(path)
    except FileNotFoundError:
        require_unsealed(folder, operation)
        atomic_bytes(path, raw)
    else:
        _require(existing == raw)
    _require(seal_archive(folder, operation, _expected(receipt, hashlib.sha256(raw).hexdigest())))


def edit_acks(root, database, library_id, request, *, queue_id=None, kind=None, legacy_path=None):
    """Worker-side receipt capture after native readback. Legacy receipts remain untouched."""
    operation = queue_id if queue_id is not None else request['operation_id']
    path = completion_path(root, operation)
    if not _completion_exists(root, operation):
        if queue_id is not None or kind == 'tag_assignment':
            legacy_path = current_receipt(root, kind)
        _require(legacy_path is not None and legacy_path != path)
        raw, _ = capture_file(legacy_path)
        receipt = json.loads(raw)
        _require('baseline_id' not in receipt and 'baseline_seal' not in receipt
                 and receipt.get('outcome') == 'committed'
                 and (queue_id is not None or receipt.get('operation_id') == operation)
                 and _json(receipt.get('request')) == _json(request))
        return ()
    raw, _ = capture_file(path)
    receipt = json.loads(raw)
    domain = _DOMAINS[receipt['format']]
    info = database.stat()
    _require((kind is None or domain == kind) and receipt['operation_id'] == operation
             and receipt.get('queue_id') == queue_id
             and receipt['source'] == str(database) and receipt['library_id'] == library_id
             and receipt['source_file_id'] == [info.st_dev, info.st_ino]
             and receipt['outcome'] == 'committed' and _json(receipt['request']) == _json(request))
    digest = hashlib.sha256(raw).hexdigest()
    seal = read_seal(path.parent)
    check_archive(path.parent, operation, _expected(receipt, digest), seal)
    return (NativeAck(domain, str(database), library_id, operation, digest,
                      baseline_id=receipt['baseline_id'], baseline_sha256=receipt['baseline_sha256'],
                      baseline_seal=receipt['baseline_seal'], archive_seal=seal, queue_id=queue_id,
                      source_file_id=(info.st_dev, info.st_ino)),)


def _compact_current(root, ack, receipt):
    """Retain hot-journal ownership without the already acknowledged row images."""
    names = ['current-result.json']
    if ack.domain == 'grid':
        names.append('current-grid.json')
    elif ack.domain == 'tag_assignment':
        names.append('current-assignment.json')
    fields = ('format', 'operation_id', 'source', 'library_id', 'source_file_id',
              'outcome', 'inactive_sqlite_journal')
    summary = _json({key: receipt[key] for key in fields})
    for name in names:
        path = root / name
        try:
            raw, _ = capture_file(path)
        except FileNotFoundError:
            continue
        if hashlib.sha256(raw).hexdigest() == ack.receipt_sha256:
            atomic_bytes(path, summary)


def retire_native_ack(repository, ack):
    """Verify both archives before taking the short canonical-state lock."""
    _require(ack.domain in _DOMAINS.values() and ack.domain != 'metadata' and ack.baseline_id and ack.archive_seal)
    root = _root(checked_root(repository), ack.source, ack.library_id)
    with retirement_lease(root, ack) as owner:
        path = completion_path(root, ack.operation_id)
        result = prepare_retirement(path.parent, ack.operation_id, ack.archive_seal,
                                    receipt_sha256=ack.receipt_sha256)
        baseline = prepare_baseline(root, vars(ack))
        if baseline:
            _require(result is not None and not result.resuming)
        receipt = None
        if result is not None and not result.resuming:
            raw, _ = capture_file(path)
            _require(hashlib.sha256(raw).hexdigest() == ack.receipt_sha256)
            receipt = json.loads(raw)
            _require(_DOMAINS[receipt['format']] == ack.domain and receipt['outcome'] == 'committed'
                     and receipt.get('queue_id') == ack.queue_id
                     and receipt['source_file_id'] == list(ack.source_file_id)
                     and all(receipt[key] == getattr(ack, key) for key in
                             ('operation_id', 'source', 'library_id', 'baseline_id', 'baseline_sha256', 'baseline_seal')))

        def retire(ticket):
            owner.verify()
            if receipt is not None:
                _compact_current(root, ticket, receipt)
            retire_prepared(*baseline, result)

        retire_ack(repository, ack, retire=retire)

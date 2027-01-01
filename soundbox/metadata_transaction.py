"""Atomic frozen cleanup groups. All rehearsal SQL runs on disposable copies."""
from contextlib import closing, contextmanager
from copy import deepcopy
from pathlib import Path
import tempfile

from . import rekordbox_metadata_store as native
from .rekordbox_db import _copy_stable_snapshot
from .rekordbox_write import (ConflictError, RecoveryRequired, WriteProofError,
    _connect, _digest, _identity, _inactive_journal_proof, _json)
from .state_io import atomic_bytes, copy_state, sync_dir

MAX_FIELDS = 64


def _admit(store, count):
    if (type(store) is not native.SourceMetadataStore or store.authority.pilot_operation_ids
            or not 2 <= count <= MAX_FIELDS):
        raise WriteProofError('Invalid bulk metadata scope')
    store._accepted()


@contextmanager
def _private(store, baseline=None, digest=None):
    with tempfile.TemporaryDirectory(prefix='soundbox-metadata-plan-') as folder:
        path = Path(folder).resolve() / 'master.db'
        if baseline is None:
            _copy_stable_snapshot(store.database, path)
        else:
            copy_state(baseline, path)
            if native._file_sha(path) != digest:
                raise RecoveryRequired('Metadata batch baseline changed')
        with closing(_connect(path)) as conn:
            conn.execute('BEGIN IMMEDIATE')
            if (_identity(conn) != (store.authority.library_id, '6000')
                    or native._schema(conn) != store.authority.schema_sha256):
                raise ConflictError('Metadata rehearsal source changed')
            yield conn


def _step(store, conn, request):
    before = store._snapshot_for(conn, request)
    changes, after = store._plan_for(before, request, profile=store.authority.profile)
    if changes:
        store._apply_rows(conn, changes, request['field'], profile=store.authority.profile)
    if not store._same_snapshot(store._snapshot_for(conn, request), after):
        raise WriteProofError('Metadata batch field readback differs')
    return dict(request=request, before=before, changes=changes, after=after)


def capture(store, jobs):
    """Later requests see earlier artist creations, reference counts and clocks."""
    _admit(store, len(jobs))
    requests = []
    with store.lease._lock():
        with closing(store.lease._connect()) as conn:
            store._recover(conn)
        with _private(store) as scratch:
            for job in jobs:
                request = store._capture_on(scratch, job['native_id'], job['track_uuid'],
                    job['path'], job['field'], job['value'], None, job['id'])
                _step(store, scratch, request)
                requests.append(request)
        store.lease._guard()
    return requests


def _scope(store, requests):
    if type(requests) is not list:
        raise WriteProofError('Invalid metadata batch')
    _admit(store, len(requests))
    operations, cells = set(), set()
    for request in requests:
        store._scope(request)
        operations.add(request['operation_id'])
        cells.add((request['track_id'], request['field']))
    if len(operations) != len(requests) or len(cells) != len(requests):
        raise WriteProofError('Repeated metadata operation or destination')
    authority = store.authority
    return dict(source=str(store.database), library_id=authority.library_id, profile=authority.profile,
                source_file_id=list(store.file_id), schema_sha256=authority.schema_sha256,
                application_version=authority.application_version)


def _snapshot(store, conn, requests):
    return [store._snapshot_for(conn, request) for request in requests]


def _proof(store, requests, baseline, digest):
    with _private(store, baseline, digest) as conn:
        initial = _snapshot(store, conn, requests)
        steps = [_step(store, conn, request) for request in requests]
        final = _snapshot(store, conn, requests)
    if initial == final:
        raise WriteProofError('No metadata transitions to publish')
    return initial, steps, final


def verify(store, record):
    """Validate evidence before SQL opens a source with a possible hot journal."""
    requests = record['requests']
    scope = _scope(store, requests)
    if any(_json(record.get(key)) != _json(value) for key, value in scope.items()):
        raise RecoveryRequired('Metadata batch source or authority changed')
    digest = record['baseline_sha256']
    baseline = store.lease._verify_backup(record)
    key = _digest(record)
    cached = getattr(store, '_batch_proof', None)
    if cached and cached[0] == key:
        return cached[1]
    proof = _proof(store, requests, baseline, digest)
    expected = dict(scope, format=native.BATCH_FORMAT, requests=requests,
                    baseline_sha256=digest, xml_sha256=store._xml_sha(), proof_sha256=_digest(proof))
    if 'baseline_id' in record:
        expected.update(desktop_ack=record['desktop_ack'], baseline_id=record['baseline_id'], baseline_seal=record['baseline_seal'])
    if _json(record) != _json(expected):
        raise RecoveryRequired('Batch journal differs from the verified transitions')
    store._batch_proof = key, proof
    return proof


def _receipt(record, step):
    result = dict(record, **step, format=native.FORMAT, outcome='committed')
    del result['requests']
    del result['proof_sha256']
    return result


def recover(store, conn, record):
    initial, steps, final = verify(store, record)
    conn.execute('BEGIN IMMEDIATE')
    try:
        store.lease._guard()
        observed = _snapshot(store, conn, record['requests'])
        if store._xml_sha() != record['xml_sha256'] or _json(store._record()) != _json(record):
            raise RecoveryRequired('Metadata evidence changed during batch recovery')
        if store._same_snapshot(observed, final):
            outcome = 'committed'
        elif store._same_snapshot(observed, initial):
            outcome = 'rolled-back'
        else:
            raise RecoveryRequired('Partial or unexpected metadata batch state')
        inactive = _inactive_journal_proof(store.database)
        for step in steps:
            path = store._receipt_path(step['request']['operation_id'])
            receipt = _receipt(record, step)
            if record.get('desktop_ack') is True:
                receipt['operation_id'] = step['request']['operation_id']
                receipt['batch_ids'] = [item['request']['operation_id'] for item in steps if item['changes']]
            if native._present(path):
                existing = native._read_json(path)
                journal = existing.pop('inactive_sqlite_journal', None)
                if outcome != 'committed' or _json(existing) != _json(receipt):
                    raise RecoveryRequired('Conflicting batch receipt')
                if record.get('desktop_ack') is True:
                    store._publish_receipt(dict(existing, inactive_sqlite_journal=journal))
            elif outcome == 'committed' and step['changes']:
                store._publish_receipt(dict(receipt, inactive_sqlite_journal=inactive))
                native._fault('batch-receipt')
        if outcome == 'rolled-back' and record.get('desktop_ack') is True:
            store._batch_proof = None
            store._finish_rollback(record, initial)
            conn.rollback()
            return outcome
        store._publish_current(dict(record, outcome=outcome, inactive_sqlite_journal=inactive))
        store.journal.unlink()
        sync_dir(store.root)
        conn.commit()
        store._batch_proof = None
        return outcome
    except BaseException:
        conn.rollback()
        raise


def apply(store, requests):
    """One fresh baseline, one commit and one reopened verification per group."""
    requests = deepcopy(requests)
    scope = _scope(store, requests)
    with store.lease._lock():
        with closing(store.lease._connect()) as conn:
            store._recover(conn)
            desktop_ack = store._require_pending(requests)
            if any(native._present(store._receipt_path(r['operation_id'])) for r in requests):
                raise RecoveryRequired('Existing metadata receipts require ordered reconciliation')
            conn.execute('BEGIN IMMEDIATE')
            store.lease._guard()
            xml = store._xml_sha()
            initial = _snapshot(store, conn, requests)
            if all(r['value'] == r['expected'] for r in requests):
                for request, snapshot in zip(requests, initial, strict=True):
                    changes, _ = store._plan_for(snapshot, request, profile=store.authority.profile)
                    if changes:
                        raise ConflictError('Unexpected metadata no-op transition')
                conn.rollback()
                return
            record = dict(scope, format=native.BATCH_FORMAT, requests=requests, desktop_ack=desktop_ack,
                          xml_sha256=xml)
            proof = None

            def rehearse(source, digest):
                nonlocal proof
                proof = _proof(store, requests, source, digest)
                if not store._same_snapshot(initial, proof[0]):
                    raise ConflictError('Metadata batch differs from its recovery copy')
                record['proof_sha256'] = _digest(proof)
                native.check_record_size(record, native._MAX_RECORD)
                for step in proof[1]:
                    native.check_record_size(_receipt(record, step), native._MAX_RECORD - 4096)

            first = next(r for r in requests if r['value'] != r['expected'])
            store.lease._backup(initial[0]['counter']['int_1'], intent=store._baseline_owner(first),
                                preflight=rehearse)
            if proof is None:
                raise RecoveryRequired('Missing metadata batch rehearsal')
            record.update(store.lease._baseline)
            payload = _json(record)
            before, steps, final = proof
            store._batch_proof = _digest(record), proof
            atomic_bytes(store.journal, payload)
            native._fault('journal-ready')
            store.lease._guard()
            for step in steps:
                if not store._same_snapshot(_step(store, conn, step['request']), step):
                    raise ConflictError('Metadata batch diverged from rehearsal')
                native._fault('batch-field')
            if not store._same_snapshot(_snapshot(store, conn, requests), final):
                raise ConflictError('Metadata batch final readback differs')
            store.lease._guard()
            if store._xml_sha() != xml or _json(store._record()) != payload:
                raise ConflictError('Metadata batch evidence changed before commit')
            native._fault('before-commit')
            conn.commit()
            native._fault('after-commit')
        with closing(store.lease._connect()) as reopened:
            if store._recover(reopened) != 'committed':
                raise RecoveryRequired('Metadata batch could not be independently verified')

"""One encrypted capture per native transaction under the caller's source lease.

The writer validates source authority and the journal or receipt. Only an
independently acknowledged receipt may authorize retirement. Older fixed-path
pairs remain readable for recovery and never become eligible for cleanup.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from uuid import uuid4

from .native_retirement import check_archive, create_archive, prepare_retirement, read_seal, retire_prepared, seal_archive
from .rekordbox_write import RecoveryRequired, WriteProofError, _captured_sha, _digest, _json, _regular, encrypted_backup
from .state_io import atomic_bytes, sync_dir


def _require(condition: bool) -> None:
    if not condition:
        raise RecoveryRequired('Encrypted transaction baseline does not verify')


def _folder(root: Path, record: dict) -> Path | None:
    if 'baseline_id' not in record and 'baseline_seal' not in record:
        return None
    for key, size in (('baseline_id', 96), ('baseline_seal', 64), ('baseline_sha256', 64)):
        value = record.get(key)
        _require(type(value) is str and len(value) == size and bool(re.fullmatch('[a-f0-9]+', value)))
    folder: Path = root / 'baselines' / record['baseline_id']
    _require(folder.resolve() == folder)
    return folder


def _contents(digest: str, receipt: bytes) -> dict[str, str]:
    return {'baseline.db': digest, 'baseline.json': hashlib.sha256(receipt).hexdigest()}


def check_record_size(record, limit):
    """Check the exact serialized envelope before creating a recovery generation."""
    sized = dict(record, baseline_id='0' * 96, baseline_sha256='0' * 64, baseline_seal='0' * 64)
    if len(_json(sized)) > limit:
        raise WriteProofError('Native transaction exceeds its record bound')


def _earlier_generations(parent: Path, scope: str, binding: dict, digest: str,
                         counter: int) -> tuple[dict[str, str], dict[str, str] | None]:
    """Accept only enrolled generations of the same still-pending intent."""
    earlier = {}
    reusable = None
    for name in sorted(os.listdir(parent)):
        if not name.startswith(scope):
            continue
        _require(re.fullmatch('[0-9a-f]{96}', name) is not None)
        folder = parent / name
        seal = read_seal(folder)
        metadata = folder / 'baseline.json'
        _regular(metadata)
        raw = metadata.read_bytes()
        receipt = json.loads(raw)
        _require(receipt['baseline_id'] == name and all(receipt[k] == v for k, v in binding.items()))
        check_archive(folder, name, _contents(receipt['sha256'], raw), seal)
        if receipt['sha256'] == digest:
            _require(type(receipt['counter']) is int and receipt['counter'] == counter)
            if reusable is None or len(receipt['earlier']) > len(reusable['earlier']):
                reusable = receipt
        earlier[name] = seal
    if reusable is not None:
        name = reusable['baseline_id']
        if reusable['earlier'] == {key: value for key, value in earlier.items() if key != name}:
            return earlier, dict(baseline_id=name, baseline_sha256=digest, baseline_seal=earlier[name])
    return earlier, None


def capture_baseline(root: Path, database: Path, library_id: str, counter: int,
                     format_name: str, *, intent=None, preflight=None) -> dict[str, str]:
    """Return the three journal fields only after the transferred bytes verify."""
    for suffix in ('-wal', '-journal'):
        try:
            _regular(database.with_name(database.name + suffix))
        except FileNotFoundError:
            continue
    parent = root / 'baselines'
    _require(parent.resolve() == parent)
    parent.mkdir(mode=0o700, exist_ok=True)
    sync_dir(root)
    info = database.lstat()
    binding = dict(format=format_name, source=str(database), library_id=library_id,
                   source_file_id=[info.st_dev, info.st_ino])
    scope = _digest([binding, intent if intent is not None else uuid4().hex])
    generation = scope + uuid4().hex
    folder = parent / generation
    standalone: list[str] = []
    with encrypted_backup(database, standalone_digest=standalone) as source:
        digest = standalone[0] if standalone else _captured_sha(source)
        if preflight is not None:
            preflight(source, digest)
        earlier, existing = _earlier_generations(parent, scope, binding, digest, counter)
        if existing is not None:
            return existing
        create_archive(folder, generation)
        with source.open('rb') as src, (folder / 'baseline.db').open('xb') as dst:
            os.fchmod(dst.fileno(), 0o600)
            shutil.copyfileobj(src, dst, 1024 * 1024)
            dst.flush()
            os.fsync(dst.fileno())
    receipt = _json(dict(binding, baseline_id=generation, earlier=earlier, sha256=digest, counter=counter))
    atomic_bytes(folder / 'baseline.json', receipt)
    try:
        seal = seal_archive(folder, generation, _contents(digest, receipt))
    except RecoveryRequired as exc:
        raise RecoveryRequired('Encrypted transaction backup did not verify') from exc
    if seal is None:
        raise RecoveryRequired('New baseline lost its private marker')
    return dict(baseline_id=generation, baseline_sha256=digest, baseline_seal=seal)


def verify_baseline(root: Path, record: dict) -> Path:
    """Check fresh bytes on recovery without changing a marker or adopting a legacy pair."""
    try:
        folder = _folder(root, record)
        database = (folder or root) / 'baseline.db'
        metadata = database.with_suffix('.json')
        _regular(metadata)
        _regular(database)
        raw = metadata.read_bytes()
        receipt = json.loads(raw)
        digest = record['baseline_sha256']
        _require(receipt['source'] == record['source'] and receipt['library_id'] == record['library_id']
                 and receipt['sha256'] == digest)
        if folder is None:
            _require('baseline_id' not in receipt and _captured_sha(database) == digest)
        else:
            _require(receipt['baseline_id'] == record['baseline_id']
                     and receipt['source_file_id'] == record['source_file_id'])
            check_archive(folder, record['baseline_id'], _contents(digest, raw), record['baseline_seal'])
        return database
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RecoveryRequired('Encrypted transaction baseline is missing or damaged') from exc


def prepare_baseline(root: Path, record: dict):
    """Prepare outside the state lock while the writer lease remains held."""
    folder = _folder(root, record)
    if folder is None:
        return ()
    generation = record['baseline_id']
    current = prepare_retirement(folder, generation, record['baseline_seal'])
    if current is None:
        return ()
    if current.resuming:
        return (current,)
    receipt = json.loads((folder / 'baseline.json').read_bytes())
    _require(receipt['baseline_id'] == generation and receipt['sha256'] == record['baseline_sha256'])
    prior = []
    for name, seal in receipt['earlier'].items():
        _require(name != generation and name.startswith(generation[:64])
                 and re.fullmatch('[0-9a-f]{96}', name) is not None)
        prepared = prepare_retirement(folder.parent / name, name, seal)
        if prepared is not None:
            prior.append(prepared)
    return (*prior, current)


def retire_baseline(root: Path, record: dict) -> None:
    """Resume only the generation and seal bound to a validated, durable ACK."""
    retire_prepared(*prepare_baseline(root, record))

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

from .native_retirement import (
    _epoch, _identity, _present, _read, check_archive, create_archive, prepare_retirement,
    read_seal, require_unsealed, retire_prepared, seal_archive,
)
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
                         counter: int) -> tuple[dict[str, str], dict[str, str] | None, str | None]:
    """Accept only enrolled generations of the same still-pending intent."""
    earlier = {}
    reusable = None
    interrupted = None
    for name in sorted(os.listdir(parent)):
        if not name.startswith(scope):
            continue
        _require(re.fullmatch('[0-9a-f]{96}', name) is not None)
        folder = parent / name
        try:
            seal = read_seal(folder)
        except RecoveryRequired:
            require_unsealed(folder, name)
            _require(interrupted is None)
            interrupted = name
            continue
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
    if reusable is not None and interrupted is None:
        name = reusable['baseline_id']
        if reusable['earlier'] == {key: value for key, value in earlier.items() if key != name}:
            return earlier, dict(baseline_id=name, baseline_sha256=digest, baseline_seal=earlier[name]), None
    return earlier, None, interrupted


def _transfer(folder: Path, source: Path, record: dict) -> bytes:
    """Bind the private file before copying. Resume a proven prefix without truncation."""
    database = folder / 'baseline.db'
    metadata = folder / 'baseline.json'
    names = set(os.listdir(folder))
    fresh = names == {'.sealed'}
    if fresh:
        output = database.open('x+b')
    else:
        _require(names == {'.sealed', 'baseline.db', 'baseline.json'})
        _epoch(database.lstat())
        output = os.fdopen(os.open(database, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK), 'r+b')
    with output as dst:
        info = os.fstat(dst.fileno())
        _require(_epoch(info) == _epoch(database.lstat()))
        receipt = _json(dict(record, capture_file_id=_identity(info)))
        if fresh:
            try:
                os.fchmod(dst.fileno(), 0o600)
                atomic_bytes(metadata, receipt)
            except OSError:
                # An unbound empty allocation is ours only while we still hold it.
                require_unsealed(folder, record['baseline_id'])
                held = os.fstat(dst.fileno())
                if not _present(metadata) and not held.st_size and _epoch(database.lstat()) == _epoch(held):
                    database.unlink()
                    sync_dir(folder)
                raise
        with source.open('rb') as src:
            if not fresh:
                _require(_read(metadata) == receipt)
                while chunk := dst.read(1024 * 1024):
                    _require(chunk == src.read(len(chunk)))
                _require(_epoch(info) == _epoch(os.fstat(dst.fileno())))
            shutil.copyfileobj(src, dst, 1024 * 1024)
        dst.flush()
        os.fsync(dst.fileno())
        _require(_epoch(database.lstat()) == _epoch(os.fstat(dst.fileno())))
        return receipt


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
    standalone: list[str] = []
    with encrypted_backup(database, standalone_digest=standalone) as source:
        digest = standalone[0] if standalone else _captured_sha(source)
        if preflight is not None:
            preflight(source, digest)
        earlier, existing, interrupted = _earlier_generations(parent, scope, binding, digest, counter)
        if existing is not None:
            return existing
        generation = interrupted or scope + uuid4().hex
        folder = parent / generation
        if interrupted is None:
            create_archive(folder, generation)
        record = dict(binding, baseline_id=generation, earlier=earlier, sha256=digest, counter=counter)
        receipt = _transfer(folder, source, record)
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

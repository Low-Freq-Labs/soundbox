"""Explicit generated-only BSD flock/SQLCipher lifetime audit, outside tests.

Execution requires separate review of these exact bytes. No production locking
candidate, authority, journal fabrication, live source or native app is involved.
Run after approval: PYTHONPATH=. .venv/bin/python -m
research.native_library.source_lock_lifetime_probe
Exit 0 means this bounded conformance matrix passed, 1 means an oracle failed,
and 2 means at least one required case was explicitly unsupported.
"""
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import unicodedata
import uuid

import psutil


PREFIX = 'soundbox-lock-lifetime-'
MODULE = 'research.native_library.source_lock_lifetime_probe'
TIMEOUT = 12
UNSUPPORTED = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS}


def _identity(info):
    return [info.st_dev, info.st_ino]


def _target(source, kind):
    if kind not in ('directory', 'database'):
        raise ValueError('Unknown descriptor kind')
    return source.parent if kind == 'directory' else source


def _open(source, kind):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    if kind == 'directory':
        flags |= os.O_DIRECTORY
    return os.open(_target(source, kind), flags)


def _try_lock(source, kind):
    descriptor = None
    try:
        descriptor = _open(source, kind)
        identity = _identity(os.fstat(descriptor))
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            status = ('contended' if error.errno in (errno.EAGAIN, errno.EWOULDBLOCK)
                      else 'unsupported' if error.errno in UNSUPPORTED else 'error')
            return dict(status=status, identity=identity, errno=error.errno)
        return dict(status='acquired', identity=identity)
    except OSError as error:
        return dict(status='unsupported' if error.errno in UNSUPPORTED else 'error', errno=error.errno)
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _hello(nonce):
    return dict(nonce=nonce, pid=os.getpid(), parent=os.getppid(), uid=os.getuid(),
        session=os.getsid(0), group=os.getpgrp(), birth=psutil.Process().create_time())


def _child(nonce, parent):
    signal.alarm(TIMEOUT)
    if os.getppid() != parent:
        raise ValueError('Owned child parent changed')
    print(json.dumps(_hello(nonce)), flush=True)
    request = json.loads(sys.stdin.readline())
    if type(request) is not dict or set(request) != {'root', 'root_identity', 'source', 'kind'}:
        raise ValueError('Unknown child request')
    root = Path(request['root'])
    source = Path(request['source'])
    if (root != root.resolve() or root.parent != Path(tempfile.gettempdir()).resolve()
            or not root.name.startswith(PREFIX) or root.stat().st_uid != os.getuid()
            or _identity(root.stat()) != request['root_identity']
            or not source.is_relative_to(root) or not source.resolve().is_relative_to(root)):
        raise ValueError('Child input exceeds the recorded generated root')
    print(json.dumps(_try_lock(source, request['kind'])), flush=True)


def _attempt(root, source, kind, children):
    nonce = uuid.uuid4().hex
    process = subprocess.Popen([sys.executable, '-m', MODULE, '--owned-child', nonce, str(os.getpid())],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, close_fds=True, start_new_session=True)
    children.append(process)
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(TIMEOUT + 2):
            raise TimeoutError('Owned child did not identify itself')
        hello = json.loads(process.stdout.readline())
    if process.poll() is not None:
        raise RuntimeError('Owned child exited before the request')
    actual = psutil.Process(process.pid)
    expected = dict(nonce=nonce, pid=process.pid, parent=os.getpid(), uid=os.getuid(),
        session=process.pid, group=process.pid, birth=actual.create_time())
    if (hello != expected or actual.ppid() != os.getpid() or actual.uids().effective != os.getuid()
            or os.getsid(process.pid) != process.pid or os.getpgid(process.pid) != process.pid):
        raise RuntimeError('Child birth/parent/UID/session identity changed')
    output, errors = process.communicate(json.dumps(dict(root=str(root), root_identity=_identity(root.stat()),
        source=str(source), kind=kind)) + '\n', timeout=TIMEOUT + 2)
    if process.returncode != 0 or errors or len(output.splitlines()) != 1:
        raise RuntimeError(f'Owned child failed: exit={process.returncode}, stderr={errors!r}, output={output!r}')
    return {**json.loads(output), 'child': hello}


def _case(root, source, kind, expected, label, cases, children):
    identity = _identity(_target(source, kind).stat())
    same_process = _try_lock(source, kind)
    child = _attempt(root, source, kind, children)
    outcomes = (same_process, child)
    failed = any(item['status'] not in (expected, 'unsupported')
        or item['status'] != 'unsupported' and item.get('identity') != identity for item in outcomes)
    status = ('failed' if failed else 'unsupported' if any(
        item['status'] == 'unsupported' for item in outcomes) else 'passed')
    cases.append(dict(kind=kind, case=label, expected=expected, status=status,
        expected_identity=identity, independent_open=same_process, owned_child=child))


def _aliases(source):
    original_file = _identity(source.stat())
    original_parent = _identity(source.parent.stat())
    names = {source.parent.name.swapcase(), unicodedata.normalize('NFC', source.parent.name),
             unicodedata.normalize('NFD', source.parent.name)} - {source.parent.name}
    observations = []
    for name in sorted(names):
        path = source.parent.with_name(name) / 'master.db'
        result = dict(path=str(path), resolved=str(path.resolve()), equivalent=False)
        try:
            result.update(file_identity=_identity(path.stat()), parent_identity=_identity(path.parent.stat()),
                links=path.stat().st_nlink)
            result['equivalent'] = result['file_identity'] == original_file and result['parent_identity'] == original_parent
        except OSError as error:
            result['unavailable'] = type(error).__name__
        observations.append(result)
    return observations


def _sql_lifecycle(root, source, kind, readonly, begin, cases, children):
    from soundbox.rekordbox_write import _connect
    connection = None
    mode = 'readonly' if readonly else 'readwrite-no-mutation'
    stage = 'connect'
    try:
        connection = _connect(source, readonly=readonly)
        _case(root, source, kind, 'contended', f'{mode}:{begin}:connected', cases, children)
        stage = 'read'
        connection.execute('SELECT count(*) FROM djmdContent').fetchone()
        _case(root, source, kind, 'contended', f'{mode}:{begin}:read', cases, children)
        stage = begin
        connection.execute(begin)
        _case(root, source, kind, 'contended', f'{mode}:{begin}:transaction', cases, children)
        connection.execute('SELECT count(*) FROM djmdProperty').fetchone()
        stage = 'rollback'
        connection.execute('ROLLBACK')
        _case(root, source, kind, 'contended', f'{mode}:{begin}:rolled-back', cases, children)
    except Exception as error:
        cases.append(dict(kind=kind, case=f'{mode}:{begin}:{stage}', status='failed',
            error=type(error).__name__, detail=str(error)))
        raise
    finally:
        if connection is not None:
            connection.close()
    _case(root, source, kind, 'contended', f'{mode}:{begin}:connection-closed', cases, children)


def _lane(root, source, other, kind, aliases, cases, children):
    descriptor = duplicate = None
    try:
        try:
            descriptor = _open(source, kind)
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            cases.append(dict(kind=kind, case='initial-lock',
                status='unsupported' if error.errno in UNSUPPORTED else 'failed', errno=error.errno))
            return
        _case(root, source, kind, 'contended', 'initial-exclusion', cases, children)
        _case(root, other, kind, 'acquired', 'distinct-source-distinct-parent', cases, children)
        available = [item for item in aliases if item['equivalent']]
        if not available:
            cases.append(dict(kind=kind, case='physical-alias-exclusion', status='unsupported',
                detail='No equivalent case/Unicode parent spelling was observed'))
        for alias in available:
            _case(root, Path(alias['path']), kind, 'contended', 'physical-alias-exclusion', cases, children)
        _sql_lifecycle(root, source, kind, True, 'BEGIN', cases, children)
        _sql_lifecycle(root, source, kind, False, 'BEGIN IMMEDIATE', cases, children)
        duplicate = os.dup(descriptor)
        os.close(duplicate)
        duplicate = None
        _case(root, source, kind, 'contended', 'duplicate-closed-original-held', cases, children)
        duplicate = os.dup(descriptor)
        os.close(descriptor)
        descriptor = None
        _case(root, source, kind, 'contended', 'original-closed-duplicate-held', cases, children)
        os.close(duplicate)
        duplicate = None
        _case(root, source, kind, 'acquired', 'last-descriptor-released', cases, children)
        descriptor = _open(source, kind)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _case(root, source, kind, 'contended', 'reacquired-exclusion', cases, children)
    finally:
        if duplicate is not None:
            os.close(duplicate)
        if descriptor is not None:
            os.close(descriptor)
    _case(root, source, kind, 'acquired', 'final-release', cases, children)


def _run(root, children, report):
    from tests.support.native_library import source_fixture
    source_fixture(root / 'Case-Caf\u00e9')
    source = (root / 'Case-Caf\u00e9' / 'master.db').resolve()
    source_fixture(root / 'Distinct')
    other = root / 'Distinct' / 'master.db'
    before = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (source, other)}
    if any(path.read_bytes()[:16] == b'SQLite format 3\0' for path in (source, other)):
        raise AssertionError('Fixtures must be encrypted')
    aliases = _aliases(source)
    cases = []
    report.update(original=dict(path=str(source), resolved=str(source.resolve()),
        file_identity=_identity(source.stat()), parent_identity=_identity(source.parent.stat()),
        links=source.stat().st_nlink), aliases=aliases, cases=cases)
    try:
        for kind in ('directory', 'database'):
            _lane(root, source, other, kind, aliases, cases, children)
    finally:
        unchanged = before == {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (source, other)}
        cases.append(dict(case='source-bytes-unchanged', status='passed' if unchanged else 'failed'))
        journals = [str(path.relative_to(root)) for path in root.rglob('*')
                    if path.is_file() and path.name.endswith(('-journal', '-wal', '-shm'))]
        cases.append(dict(case='no-sqlite-journals-after-close', status='passed' if not journals else 'failed',
            observed=journals))
    status = ('failed' if any(item['status'] == 'failed' for item in cases)
              else 'unsupported_cases' if any(item['status'] == 'unsupported' for item in cases) else 'passed')
    report['status'] = status
    return 1 if status == 'failed' else 2 if status == 'unsupported_cases' else 0


def main():
    if len(sys.argv) == 4 and sys.argv[1] == '--owned-child':
        _child(sys.argv[2], int(sys.argv[3]))
        return 0
    if len(sys.argv) != 1:
        raise ValueError('No target/source or process options are accepted')
    root = Path(tempfile.mkdtemp(prefix=PREFIX)).resolve()
    identity = _identity(root.stat())
    children = []
    host = os.uname()
    report = dict(format='soundbox-source-lock-lifetime-v1', status='failed',
        scope='Generated BSD descriptor conformance only; no production lock/recovery/authority claim',
        script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        host=dict(system=host.sysname, release=host.release, version=host.version, machine=host.machine))
    try:
        code = _run(root, children, report)
    except Exception as error:
        report.update(status='failed', error=type(error).__name__, detail=str(error))
        code = 1
    finally:
        for process in children:
            if process.poll() is None:
                try:
                    process.communicate(timeout=TIMEOUT + 2)
                except subprocess.TimeoutExpired:
                    pass  # Own child alarm/EOF only; never signal a recycled PID.
            if process.poll() is not None:
                process.wait()
        if (all(process.poll() is not None for process in children)
                and not root.is_symlink() and _identity(root.stat()) == identity):
            shutil.rmtree(root)
        else:
            print(json.dumps(dict(status='uncertain-owned-cleanup', retained_root=str(root))), file=sys.stderr)
    report['cleanup'] = 'retired' if not root.exists() else 'retained'
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code if report['cleanup'] == 'retired' else 1


if __name__ == '__main__':
    raise SystemExit(main())

"""Generated-only audit of physical source aliases and native lock roots.

Run explicitly with PYTHONPATH=. .venv/bin/python -m
research.native_library.source_alias_probe. Exit 1 means the desired same-file
lock exclusion failed; exit 2 means no guard-accepted physical alias was observed.
Neither is a release-test pass. No live source, authority file or app is used.
"""
from contextlib import ExitStack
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
from unittest import mock
import uuid

import psutil


PREFIX = 'soundbox-source-alias-'
MODULE = 'research.native_library.source_alias_probe'
TIMEOUT = 12


def _seams():
    from soundbox import rekordbox_cue_store as cues
    from soundbox import rekordbox_metadata_field_store as fields
    stack = ExitStack()
    stack.enter_context(mock.patch.object(cues, '_closed'))
    stack.enter_context(mock.patch.object(cues, '_installed_version', return_value=fields.APPLICATION_VERSION))
    return stack


def _writer(source, data, schema):
    from soundbox import rekordbox_metadata_field_store as fields
    authority = fields.FieldAuthority(str(source), '123', schema, 'year',
        'local-bare-year-v1', accepted=True)
    writer = fields.SourceMetadataFieldStore(authority, data)
    # Lock admission must not use SQL or borrow authority to observe live data.
    writer.lease._connect = lambda: (_ for _ in ()).throw(AssertionError('No SQL in lock probe'))
    return writer


def _hello(nonce):
    process = psutil.Process()
    return dict(nonce=nonce, pid=os.getpid(), parent=os.getppid(),
        session=os.getsid(0), group=os.getpgrp(), birth=process.create_time())


def _child(nonce, parent):
    signal.alarm(TIMEOUT)  # Self-bounded; parent never signals a numeric PID/PGID.
    if os.getppid() != parent:
        raise ValueError('Owned parent changed')
    print(json.dumps(_hello(nonce)), flush=True)
    request = json.loads(sys.stdin.readline())
    if set(request) != {'root', 'source', 'schema'}:
        raise ValueError('Unknown generated request')
    root = Path(request['root'])
    source = Path(request['source'])
    if (root != root.resolve() or root.parent != Path(tempfile.gettempdir()).resolve()
            or not root.name.startswith(PREFIX) or root.stat().st_uid != os.getuid()
            or not source.is_relative_to(root) or not source.resolve().is_relative_to(root)):
        raise ValueError('Child input exceeds owned temporary fixture')
    with _seams():
        writer = _writer(source, root / 'data', request['schema'])
        try:
            with writer.lease._lock():
                result = dict(acquired=True, root=str(writer.root))
        except Exception as error:
            result = dict(acquired=False, error=type(error).__name__, detail=str(error))
    print(json.dumps(result), flush=True)


def _attempt(root, source, schema, children):
    nonce = uuid.uuid4().hex
    process = subprocess.Popen([sys.executable, '-m', MODULE, '--owned-child', nonce, str(os.getpid())],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, close_fds=True, start_new_session=True)
    children.append(process)
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(TIMEOUT + 2):
            raise TimeoutError('Owned child produced no identity handshake')
        hello = json.loads(process.stdout.readline())
    if process.poll() is not None:
        raise RuntimeError('Owned child exited before lock request')
    actual = psutil.Process(process.pid)
    if (hello != dict(nonce=nonce, pid=process.pid, parent=os.getpid(),
            session=process.pid, group=process.pid, birth=actual.create_time())
            or actual.ppid() != os.getpid() or os.getsid(process.pid) != process.pid
            or os.getpgid(process.pid) != process.pid):
        raise RuntimeError('Child birth/parent/session ownership changed')
    output, errors = process.communicate(json.dumps(dict(root=str(root), source=str(source), schema=schema)) + '\n',
        timeout=TIMEOUT + 2)
    if process.returncode != 0 or errors or len(output.splitlines()) != 1:
        raise RuntimeError(f'Owned child failed: exit={process.returncode}, stderr={errors!r}, output={output!r}')
    return {**json.loads(output), 'child': hello}


def _observation(path):
    result = dict(path=str(path), resolved=str(path.resolve()))
    try:
        info = path.stat()
        result.update(device=info.st_dev, inode=info.st_ino, links=info.st_nlink)
    except OSError as error:
        result['unavailable'] = type(error).__name__
    return result


def _run(root, children):
    from soundbox import rekordbox_tags as tags
    from soundbox.rekordbox_write import _connect, WriteProofError
    from tests.support.native_library import source_fixture

    original = root / 'Case-Caf\u00e9' / 'master.db'
    source_fixture(original.parent)
    source = original.resolve()
    other = root / 'Distinct' / 'master.db'
    source_fixture(other.parent)
    connection = _connect(source, readonly=True)
    try:
        schema = tags._schema(connection)
    finally:
        connection.close()
    before = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (source, other)}
    assert source.read_bytes()[:16] != b'SQLite format 3\0', 'Fixture must remain encrypted'
    controls = {}
    observations = []
    findings = []
    with _seams():
        first = _writer(source, root / 'data', schema)
        first.lease._guard()
        with first.lease._lock():
            same = _attempt(root, source, schema, children)
            controls['same_spelling_contends'] = not same['acquired'] and same.get('error') == 'WriteProofError'
            distinct = _attempt(root, other, schema, children)
            controls['distinct_database_acquires'] = distinct['acquired']
        controls['same_spelling_after_release'] = _attempt(root, source, schema, children)['acquired']
        controls['source_a_b_a_root'] = (first.root == _writer(source, root / 'data', schema).root
            and first.root != _writer(other, root / 'data', schema).root)

        aliases = {source.parent.name.swapcase(), unicodedata.normalize('NFC', source.parent.name),
                   unicodedata.normalize('NFD', source.parent.name)} - {source.parent.name}
        for name in sorted(aliases):
            path = source.parent.with_name(name) / 'master.db'
            observed = _observation(path)
            observed['equivalent'] = (observed.get('device'), observed.get('inode')) == (
                source.stat().st_dev, source.stat().st_ino)
            observed['guard_accepted'] = False
            if observed['equivalent']:
                try:
                    alias_writer = _writer(path, root / 'data', schema)
                    alias_writer.lease._guard()
                    observed.update(guard_accepted=True, recovery_root=str(alias_writer.root))
                except Exception as error:
                    observed.update(guard_error=type(error).__name__, detail=str(error))
            if observed['guard_accepted']:
                with first.lease._lock():
                    attempt = _attempt(root, path, schema, children)
                observed['lock_attempt'] = attempt
                if attempt['acquired']:
                    findings.append(dict(kind='same_physical_source_admits_distinct_locks',
                        original=str(source), alias=str(path), original_root=str(first.root),
                        alias_root=observed['recovery_root']))
            observations.append(observed)

        for label, setup in (('parent_symlink_refuses', 'symlink'), ('hardlink_refuses', 'hardlink')):
            parent = root / setup
            if setup == 'symlink':
                parent.symlink_to(source.parent, target_is_directory=True)
            else:
                parent.mkdir()
                os.link(source, parent / 'master.db')
            try:
                candidate = _writer(parent / 'master.db', root / 'data', schema)
                try:
                    with candidate.lease._lock():
                        controls[label] = False
                except WriteProofError:
                    controls[label] = True
            finally:
                if setup == 'symlink':
                    parent.unlink()
                else:
                    (parent / 'master.db').unlink()
                    parent.rmdir()
        leaf = root / 'leaf' / 'master.db'
        leaf.parent.mkdir()
        leaf.symlink_to(source)
        try:
            with _writer(leaf, root / 'data', schema).lease._lock():
                controls['leaf_symlink_refuses'] = False
        except WriteProofError:
            controls['leaf_symlink_refuses'] = True

    controls['source_bytes_unchanged'] = before == {
        str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (source, other)}
    controls['no_transaction_journal'] = not any((root / 'data').rglob('transaction.json'))
    assert all(controls.values()), controls
    accepted = sum(item['guard_accepted'] for item in observations)
    status = 'desired_oracle_failed' if findings else 'unsupported_host_observation' if not accepted else 'aliases_excluded'
    report = dict(format='soundbox-native-source-alias-audit-v1', status=status,
        original=_observation(source), observations=observations, controls=controls, findings=findings,
        boundary='Synthetic authorities and locks only; no SQL inside held locks, live authority or recovery claim')
    return report, 1 if findings else 2 if not accepted else 0


def main():
    if len(sys.argv) == 4 and sys.argv[1] == '--owned-child':
        _child(sys.argv[2], int(sys.argv[3]))
        return 0
    if len(sys.argv) != 1:
        raise ValueError('This audit accepts no target/source options')
    root = Path(tempfile.mkdtemp(prefix=PREFIX)).resolve()
    original_root = root.stat().st_dev, root.stat().st_ino
    children = []
    try:
        report, code = _run(root, children)
    finally:
        for process in children:
            if process.poll() is None:
                # Closing the private channel or the child's own alarm ends it.
                try:
                    process.communicate(timeout=TIMEOUT + 2)
                except subprocess.TimeoutExpired:
                    pass
            if process.poll() is not None:
                process.wait()
        if (all(process.poll() is not None for process in children)
                and not root.is_symlink() and (root.stat().st_dev, root.stat().st_ino) == original_root):
            shutil.rmtree(root)
        else:
            print(json.dumps(dict(status='owned_child_uncertain', retained_root=str(root))), file=sys.stderr)
    report['cleanup'] = 'retired' if not root.exists() else 'retained'
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


if __name__ == '__main__':
    raise SystemExit(main())

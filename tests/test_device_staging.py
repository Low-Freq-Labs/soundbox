"""Device publication uses disposable local fixtures, never mounted devices."""
import errno
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from threading import Event
import unittest
from unittest import mock

from soundbox import device_staging
from soundbox import manifest
from soundbox import sync
from soundbox.cdj_transaction import CdjSession

from soundbox.sync import DeviceSession
from soundbox.sync import clean_applefiles


class DeviceStaging(unittest.TestCase):
    def test_cdj_short_write_stops_at_failed_destination(self):
        for boundary in ('healthy', 'prefix', 'final', 'flush', 'identity'):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as area:
                root = Path(area).resolve()
                failed = Event()
                session = CdjSession(root, [], token=root.stat().st_dev, volume_uuid='fixture',
                                     destination_failed=failed.is_set)
                path = root / 'payload'
                path.write_bytes(b'original')
                calls = []
                owned = device_staging._owned

                class FaultyFile(io.FileIO):
                    def write(self, data):
                        calls.append(bytes(data))
                        count = super().write(data[:2] if len(calls) == 1 else data)
                        if boundary == ('prefix' if len(calls) == 1 else 'final'):
                            failed.set()
                        return count

                    def flush(self):
                        super().flush()
                        if boundary == 'flush':
                            failed.set()

                def check_identity(*args):
                    result = owned(*args)
                    if boundary == 'identity':
                        failed.set()
                    return result

                def opened(fd, mode, *, buffering, closefd):
                    self.assertEqual(buffering, 0)
                    return FaultyFile(fd, mode, closefd=closefd)

                source = io.BytesIO(b'example')
                with mock.patch.object(os, 'fdopen', opened), \
                        mock.patch.object(os, 'fsync', wraps=os.fsync) as sync_file, \
                        mock.patch.object(source, 'read', wraps=source.read) as read, \
                        mock.patch.object(device_staging, '_owned', check_identity):
                    if boundary == 'healthy':
                        session._publish(source, path)
                        self.assertEqual(path.read_bytes(), b'example')
                        self.assertFalse(list(root.glob('*.sbpart')))
                        self.assertEqual(sync_file.call_count, 2)
                    else:
                        with self.assertRaises(device_staging.DestinationWriteError):
                            session._publish(source, path)
                        self.assertEqual(calls, [b'example'] if boundary == 'prefix' else [b'example', b'ample'])
                        self.assertEqual(path.read_bytes(), b'original')
                        stage, = root.glob('*.sbpart')
                        self.assertEqual(stage.read_bytes(), b'ex' if boundary == 'prefix' else b'example')
                        self.assertEqual(sync_file.call_count, int(boundary == 'identity'))
                        if boundary in ('prefix', 'final'):
                            self.assertEqual(read.call_count, 1)
                if boundary == 'healthy':
                    self.assertEqual(calls, [b'example', b'ample'])

    def test_cdj_failure_during_claim_cleanup_keeps_original(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            failed = Event()
            session = CdjSession(root, [], token=root.stat().st_dev, volume_uuid='fixture',
                                 destination_failed=failed.is_set)
            path = root / 'payload'
            path.write_bytes(b'original')
            claim = root / device_staging.previous_claim(path.name)
            owned = device_staging._owned

            published = False

            def interrupt(fd, name, handle):
                nonlocal published
                result = owned(fd, name, handle)
                if name == path.name and result:
                    published = True
                if name == claim.name and published:
                    failed.set()
                return result

            with mock.patch.object(device_staging, '_owned', interrupt), \
                    self.assertRaises(device_staging.DestinationWriteError):
                session.atomic_write(path, b'new', verify_previous=lambda *_: None)
            self.assertEqual(path.read_bytes(), b'new')
            self.assertEqual(claim.read_bytes(), b'original')

    def test_cdj_failure_during_cleanup_keeps_verified_stage(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            failed = Event()
            session = CdjSession(root, [], token=root.stat().st_dev, volume_uuid='fixture',
                                 destination_failed=failed.is_set)
            owned = device_staging._owned

            def interrupt(*args):
                result = owned(*args)
                failed.set()
                return result

            with mock.patch.object(device_staging, '_owned', interrupt), self.assertRaises(OSError):
                with device_staging.staged_output(root / 'payload', session.parent_fd, session.revalidate,
                                                  destination_failed=failed.is_set) as output:
                    output.write(b'partial')
                    raise OSError('source failed')
            self.assertTrue(failed.is_set())
            stage, = root.glob('*.sbpart')
            self.assertEqual(stage.read_bytes(), b'partial')

    def test_cdj_failure_during_parent_creation_stops_descendants(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            failed = Event()
            session = CdjSession(root, [], token=root.stat().st_dev, volume_uuid='fixture',
                                 destination_failed=failed.is_set)
            mkdir = os.mkdir

            def interrupt(*args, **kwargs):
                mkdir(*args, **kwargs)
                failed.set()

            with mock.patch.object(os, 'mkdir', interrupt), self.assertRaises(device_staging.DestinationWriteError):
                session.atomic_write(root / 'first/second/payload', b'example')
            self.assertTrue((root / 'first').is_dir())
            self.assertFalse((root / 'first/second').exists())

    def test_final_parent_check_cannot_authorize_disposal_of_a_changed_claim(self):
        from soundbox import stock_delete
        for indexed in (True, False):
            for replace in (True, False):
                with self.subTest(indexed=indexed, replace=replace), tempfile.TemporaryDirectory() as area:
                    root = Path(area).resolve()
                    session = DeviceSession(root, [])
                    path = root / 'original'
                    parent_fd = session.parent_fd
                    claims = []

                    @contextmanager
                    def change_on_return(*args, **kwargs):
                        with parent_fd(*args, **kwargs) as parent:
                            yield parent
                        # The final parent lookup happens after the claim was verified.
                        pattern = 'claim' if indexed else '.soundbox-rejected-*.sbpart'
                        if not claims and (matches := list(root.glob(pattern))):
                            claim, = matches
                            claims.append(claim)
                            if replace:
                                claim.rename(root / 'displaced')
                            claim.write_bytes(b'foreign bytes')

                    error = stock_delete.IndexedDeleteError if indexed else device_staging.PublicationOwnershipLost
                    with mock.patch.object(session, 'parent_fd', change_on_return), self.assertRaises(error):
                        if indexed:
                            path.write_bytes(b'owned')
                            item = stock_delete.capture(session, Path(path.name))
                            stock_delete.retire(session, item, Path('claim'))
                        else:
                            with device_staging.new_file_output(path, session.parent_fd, session.revalidate) as output:
                                output.write(b'owned')
                                output.publish()
                    claim, = claims
                    self.assertEqual(claim.read_bytes(), b'foreign bytes')
                    self.assertFalse(path.exists())
                    if replace:
                        self.assertEqual((root / 'displaced').read_bytes(), b'owned')

    def test_indexed_cleanup_eio_does_not_attempt_a_restore(self):
        from soundbox import stock_delete
        with tempfile.TemporaryDirectory() as area:
            target = Path(area).resolve()
            session = DeviceSession(target, [])
            (target / 'original').write_bytes(b'owned')
            item = stock_delete.capture(session, Path('original'))
            with mock.patch.object(os, 'unlink', side_effect=OSError(errno.EIO, 'failed unlink')), \
                    mock.patch.object(stock_delete, '_exclusive_move', wraps=stock_delete._exclusive_move) as move, \
                    self.assertRaises(OSError) as caught:
                stock_delete.retire(session, item, Path('claim'))
            self.assertEqual(move.call_count, 1)
            self.assertTrue(device_staging.destination_write_failed(caught.exception))
            self.assertEqual((target / 'claim').read_bytes(), b'owned')
            self.assertFalse((target / 'original').exists())

    def test_claim_eio_survives_secondary_descriptor_close_error(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            session = DeviceSession(root, [])
            path = root / 'original'
            path.write_bytes(b'old')
            close = os.close
            handles = []

            def fail_close(fd):
                close(fd)
                if fd in handles:
                    handles.remove(fd)
                    raise OSError(errno.EBADF, 'secondary close error')

            with mock.patch.object(os, 'close', fail_close), \
                    mock.patch.object(device_staging, '_rename_new', side_effect=OSError(errno.EIO, 'claim failed')), \
                    self.assertRaises(OSError) as caught:
                session.atomic_write(path, b'next', verify_previous=lambda fd, info: handles.append(fd))
            self.assertFalse(handles)
            self.assertTrue(device_staging.destination_write_failed(caught.exception))
            self.assertEqual(path.read_bytes(), b'old')
            stage, = root.glob('*.sbpart')
            self.assertEqual(stage.read_bytes(), b'next')

    def test_previous_verification_cannot_publish_into_a_displaced_parent(self):
        with tempfile.TemporaryDirectory() as area:
            target = Path(area).resolve()
            session = DeviceSession(target, [])
            parent = target / 'Playlists'
            parent.mkdir()
            path = parent / 'First'
            path.write_bytes(b'owned')
            displaced = target / 'displaced'

            def change_parent(fd, info):
                parent.rename(displaced)
                parent.mkdir()
                path.write_bytes(b'foreign')

            with self.assertRaisesRegex(RuntimeError, 'parent changed'):
                session.atomic_write(path, b'new', verify_previous=change_parent)
            self.assertEqual(path.read_bytes(), b'foreign')
            self.assertEqual((displaced / 'First').read_bytes(), b'owned')

    def test_cleanup_eio_stops_restoration_and_surfaces_destination_failure(self):
        for stage in (device_staging.staged_output, device_staging.new_file_output):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as area:
                target = Path(area).resolve()
                session = DeviceSession(target, [])
                destination = target / 'new.wav'
                attempts = []
                rename = device_staging._rename_new

                def fail(name, **kwargs):
                    attempts.append(name)
                    raise OSError(errno.EIO, 'cleanup failed')

                def move(*args):
                    if attempts:
                        attempts.append(args[-1])
                    rename(*args)

                with mock.patch.object(os, 'unlink', fail), mock.patch.object(
                        device_staging, '_rename_new', move), self.assertRaises(Exception) as caught:
                    with stage(destination, session.parent_fd, session.revalidate) as output:
                        output.write(b'pending')
                        if stage is device_staging.new_file_output:
                            output.publish()
                        raise ValueError('source rejected')
                self.assertEqual(len(attempts), 1, attempts)
                self.assertTrue(device_staging.destination_write_failed(caught.exception))
                self.assertEqual((target / attempts[0]).read_bytes(), b'pending')
                self.assertFalse(destination.exists())

    def test_exclusive_stage_preserves_a_leaf_arriving_after_streaming(self):
        with tempfile.TemporaryDirectory() as area:
            target=Path(area).resolve();session=DeviceSession(target,[])
            destination=target/'new.wav'
            with self.assertRaises(FileExistsError):
                with device_staging.staged_output(destination,session.parent_fd,session.revalidate,
                                                  replace=False) as output:
                    output.write(b'owned new copy');destination.write_bytes(b'foreign arrival')
            self.assertEqual(destination.read_bytes(),b'foreign arrival')
            self.assertFalse(list(target.glob('.soundbox-*.sbpart')))

    def test_cross_parent_exclusive_moves_preserve_existing_occupants(self):
        with tempfile.TemporaryDirectory() as area:
            root=Path(area).resolve();source=root/'source';source.mkdir();target=root/'target';target.mkdir()
            (source/'owned').write_bytes(b'owned');(target/'occupied').write_bytes(b'foreign')
            first=os.open(source,os.O_RDONLY|os.O_DIRECTORY);second=os.open(target,os.O_RDONLY|os.O_DIRECTORY)
            try:
                with self.assertRaises(FileExistsError):
                    device_staging.exclusive_rename(first,'owned',second,'occupied')
                self.assertEqual((source/'owned').read_bytes(),b'owned')
                self.assertEqual((target/'occupied').read_bytes(),b'foreign')
                device_staging.exclusive_rename(first,'owned',second,'new')
                self.assertFalse((source/'owned').exists());self.assertEqual((target/'new').read_bytes(),b'owned')
            finally:os.close(first);os.close(second)

    def test_exact_path_restore_never_opens_protected_source_parent_or_replaces_arrival(self):
        with tempfile.TemporaryDirectory() as area:
            root=Path(area).resolve();source=root/'protected';source.mkdir();target=root/'target';target.mkdir()
            original=source/'tagged.wav';original.write_bytes(b'original');(target/'arrived.wav').write_bytes(b'foreign')
            destination=os.open(target,os.O_RDONLY|os.O_DIRECTORY)
            try:
                with mock.patch.object(device_staging.os,'open',side_effect=AssertionError('Source parent access')):
                    with self.assertRaises(FileExistsError):
                        device_staging.exclusive_rename_from_path(original,destination,'arrived.wav')
                    device_staging.exclusive_rename_from_path(original,destination,'restored.wav')
                self.assertEqual((target/'arrived.wav').read_bytes(),b'foreign')
                self.assertEqual((target/'restored.wav').read_bytes(),b'original')
            finally:os.close(destination)

    def test_exclusive_rename_rejects_paths_in_leaf_arguments_before_the_syscall(self):
        for source,target in (('../escape','new'),('valid','../escape'),('.', 'new'),('valid','')):
            with self.subTest(source=source,target=target), \
                    mock.patch.object(device_staging,'_exclusive_rename_call',side_effect=AssertionError('Unsafe syscall')):
                with self.assertRaises(ValueError):device_staging.exclusive_rename(3,source,4,target)

    def test_directory_close_error_never_retries_a_released_number_or_leaks_child(self):
        from soundbox import cdj_usb
        for route in ('stage', 'catalog', 'stamp', 'setup', 'session'):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as area:
                root = Path(area).resolve()
                relative = Path('folder/entry')
                (root / relative.parent).mkdir()
                (root / relative).write_bytes(b'catalog')
                reader = cdj_usb.CdjReadSession(root, root.stat().st_dev)
                original_close = os.close
                original_open = os.open
                children = []
                closed = []

                def opening(name, flags, **kwargs):
                    fd = original_open(name, flags, **kwargs)
                    if name == 'folder':
                        children.append(fd)
                    return fd

                def close(fd):
                    if fd in closed:
                        self.fail('Retried a descriptor that could already have been reused')
                    original_close(fd)
                    closed.append(fd)
                    if len(closed) == 1:
                        raise OSError(errno.EIO, 'released before close error')

                try:
                    with mock.patch.object(os, 'open', opening), mock.patch.object(os, 'close', close):
                        with self.assertRaises(OSError) as caught:
                            if route == 'stage':
                                identity = root.stat().st_dev, root.stat().st_ino
                                with device_staging.open_parent(root, identity, relative):
                                    self.fail('Unexpectedly reached the leaf')
                            elif route == 'catalog':
                                reader.read(relative)
                            elif route == 'stamp':
                                reader.stamp(relative)
                            elif route == 'setup':
                                cdj_usb._setup_stamp(reader, str(relative), {})
                            else:
                                reader.close()
                        self.assertEqual(caught.exception.errno, errno.EIO)
                        if route == 'session':
                            reader.close()
                            self.assertIsNone(reader.fd)
                        else:
                            self.assertEqual(len(children), 1)
                            self.assertEqual(closed[1:], children)
                finally:
                    for child in children:
                        if child not in closed:
                            original_close(child)
                    if reader.fd not in closed:
                        reader.close()

    def test_final_parent_close_fault_keeps_source_error_and_revokes_success(self):
        for source_error in (False, True):
            with self.subTest(source_error=source_error), tempfile.TemporaryDirectory() as area:
                root = Path(area).resolve()
                session = DeviceSession(root, [])
                original_close = os.close
                parents = []

                @contextmanager
                def parent(path, *, create=False):
                    with session.parent_fd(path, create=create) as pair:
                        if create:
                            parents.append(pair[0])
                        yield pair

                def close(fd):
                    original_close(fd)
                    if fd in parents:
                        raise OSError(errno.EIO, 'final parent close')

                with mock.patch.object(os, 'close', close), self.assertRaises(OSError) as caught:
                    with device_staging.staged_output(root / 'target', parent, session.revalidate) as output:
                        if source_error:
                            raise OSError(errno.EIO, 'source failure')
                        output.write(b'complete')
                self.assertTrue(device_staging.destination_write_failed(caught.exception))
                self.assertIn('final parent close', str(caught.exception))
                if source_error:
                    self.assertIn('source failure', str(caught.exception.__cause__.__context__))

    def test_mount_revalidation_eio_after_flush_skips_stage_cleanup(self):
        for stage in (device_staging.staged_output, device_staging.new_file_output):
            with self.subTest(stage=stage.__name__), tempfile.TemporaryDirectory() as area:
                root = Path(area).resolve()
                session = DeviceSession(root, [])
                path = root / 'destination'
                resolve = Path.resolve
                flushed = False
                def flush(fd):
                    nonlocal flushed
                    flushed = True
                def check(candidate, *args, **kwargs):
                    if flushed and candidate == root:
                        raise OSError(errno.EIO, 'mount unavailable')
                    return resolve(candidate, *args, **kwargs)
                with mock.patch.object(Path, 'resolve', check), mock.patch.object(os, 'fsync', flush), \
                        mock.patch.object(device_staging, '_owned', wraps=device_staging._owned) as owned, \
                        self.assertRaises(OSError) as caught:
                    with stage(path, session.parent_fd, session.revalidate) as output:
                        output.write(b'generated')
                        if stage is device_staging.new_file_output:
                            output.publish()
                self.assertTrue(device_staging.destination_write_failed(caught.exception))
                owned.assert_not_called()
                self.assertEqual(len(list(root.glob('*.sbpart'))), 1)
                self.assertFalse(path.exists())

    def test_destination_parent_and_identity_faults_stop_cleanup_but_source_fault_does_not(self):
        for stage in (device_staging.staged_output, device_staging.new_file_output):
            for fault in ('open', 'reopen', 'identity', 'source', 'rename'):
                with self.subTest(stage=stage.__name__, fault=fault), tempfile.TemporaryDirectory() as area:
                    root = Path(area).resolve()
                    session = DeviceSession(root, [])
                    path = root / 'target'
                    operations = []
                    owned = device_staging._owned

                    def observe(operation):
                        operations.append(operation)
                        if operation == fault:
                            raise OSError(errno.EIO, operation)

                    @contextmanager
                    def parent(destination, *, create=False):
                        observe('open' if create else 'reopen')
                        with session.parent_fd(destination, create=create) as pair:
                            yield pair

                    def check(*args):
                        observe('identity')
                        return owned(*args)

                    def rename(*args):
                        observe('rename')

                    with mock.patch.object(device_staging, '_owned', check), \
                            mock.patch.object(device_staging, '_rename_new', rename), \
                            self.assertRaises(OSError) as caught:
                        if stage is device_staging.staged_output:
                            with stage(path, parent, session.revalidate, replace=False) as output:
                                observe('source')
                                output.write(b'generated')
                        else:
                            with stage(path, parent, session.revalidate) as publication:
                                observe('source')
                                publication.output.write(b'generated')
                                publication.publish()
                    self.assertEqual(device_staging.destination_write_failed(caught.exception), fault != 'source')
                    after = operations[operations.index(fault) + 1:]
                    self.assertEqual(after, ['identity'] if fault == 'source' else [])
                    self.assertFalse(path.exists())
                    self.assertEqual(len(list(root.glob('*.sbpart'))), int(fault not in ('open', 'source')))

    def test_range_open_failure_distinguishes_source_from_destination(self):
        with tempfile.TemporaryDirectory() as area:
            source = Path(area).resolve() / 'inputs' / 'segment'
            source.parent.mkdir()
            source.write_bytes(b'new')
            session = DeviceSession(source.parent.parent / 'device', [source])
            target = session.target / 'artwork'
            target.write_bytes(b'old')
            original = os.open

            def open_target(name, flags, *args, **kwargs):
                if name == target.name and flags & os.O_RDWR:
                    raise OSError(errno.EIO, 'target open')
                return original(name, flags, *args, **kwargs)

            for location in ('source', 'target'):
                fault = (mock.patch.object(Path, 'open', side_effect=OSError(errno.EIO, 'source open'))
                         if location == 'source' else mock.patch.object(os, 'open', open_target))
                with self.subTest(location=location), fault, self.assertRaises(OSError) as caught:
                    session.write_verified_range(source, target, offset=0, size=3,
                                                 sha256=hashlib.sha256(b'new').hexdigest())
                self.assertIn(location + ' open', str(caught.exception))
                self.assertEqual(device_staging.destination_write_failed(caught.exception), location == 'target')
                self.assertEqual(target.read_bytes(), b'old')

    def test_device_writers_do_not_retry_failed_raw_write_on_close(self):
        for route in ('stage', 'new', 'range'):
            for fault in ('first', 'after-partial', 'no-progress'):
                with self.subTest(route=route, fault=fault), tempfile.TemporaryDirectory() as area:
                    source = Path(area).resolve() / 'inputs' / 'source'
                    source.parent.mkdir()
                    payload = b'example'
                    source.write_bytes(payload)
                    session = DeviceSession(source.parent.parent / 'device', [source])
                    path = session.target / 'payload'
                    if route != 'new':
                        path.write_bytes(b'initial')
                    calls = []

                    class FaultyFile(io.FileIO):
                        def write(self, data):
                            calls.append(len(data))
                            if fault == 'after-partial' and len(calls) == 1:
                                return super().write(data[:2])
                            if len(calls) == (2 if fault == 'after-partial' else 1):
                                if fault == 'no-progress':
                                    return 0
                                raise OSError(errno.EIO, 'raw write failed')
                            return super().write(data)

                    def opened(fd, mode, *, buffering=-1, closefd=True):
                        raw = FaultyFile(fd, mode, closefd=closefd)
                        return raw if buffering == 0 else io.BufferedRandom(raw)

                    with mock.patch.object(os, 'fdopen', opened), self.assertRaises(OSError) as failure:
                        if route == 'stage':
                            session.atomic_write(path, payload)
                        elif route == 'new':
                            with device_staging.new_file_output(
                                    path, session.parent_fd, session.revalidate) as publication:
                                publication.output.write(payload)
                                publication.publish()
                                publication.accept()
                        else:
                            session.write_verified_range(source, path, offset=0, size=len(payload),
                                                         sha256=hashlib.sha256(payload).hexdigest())
                    partial = fault == 'after-partial'
                    self.assertEqual(calls, [7, 5] if partial else [7])
                    self.assertTrue(device_staging.destination_write_failed(failure.exception))
                    if route == 'new':
                        self.assertFalse(path.exists())
                    else:
                        expected = b'exitial' if route == 'range' and partial else b'initial'
                        self.assertEqual(path.read_bytes(), expected)
                    if route != 'range':
                        stage, = session.target.glob('.soundbox-*.sbpart')
                        self.assertEqual(stage.read_bytes(), b'ex' if partial else b'')
                    self.assertEqual(source.read_bytes(), payload)

    def test_destination_open_readback_and_close_faults_revoke_success(self):
        for verified in (True, False):
            for stage in ('open', 'readback', 'close'):
                with self.subTest(verified=verified, stage=stage), tempfile.TemporaryDirectory() as area:
                    root = Path(area).resolve()
                    source = root / 'sources' / 'input'
                    source.parent.mkdir()
                    data = b'local copy'
                    source.write_bytes(data)
                    session = DeviceSession(root / 'device', [source])
                    destination = session.target / 'payload'
                    original_open = os.open
                    def open_stage(path, flags, *args, **kwargs):
                        if stage == "open" and str(path).endswith(".sbpart") and flags & os.O_EXCL:
                            fail()
                        return original_open(path, flags, *args, **kwargs)
                    fdopen = os.fdopen
                    close = os.close
                    handles = set()
                    def fail(*args):
                        raise OSError(errno.EIO, stage)
                    def opened(fd, mode, *args, **kwargs):
                        stream = fdopen(fd, mode, *args, **kwargs)
                        if mode == 'w+b':
                            handles.add(fd)
                            if stage == 'readback':
                                stream.read = fail
                        return stream
                    def retire(fd):
                        close(fd)
                        if fd in handles and stage == 'close':
                            fail()
                    digest = hashlib.sha256(data).hexdigest()
                    with mock.patch.object(os, "open", open_stage), \
                            mock.patch.object(os, "fdopen", opened), mock.patch.object(os, "close", retire):
                        with self.assertRaises(Exception) as caught:
                            if verified:
                                with session.atomic_copy_verified(source, destination,
                                        expected_size=len(data), expected_sha256=digest):
                                    pass
                            else:
                                session.atomic_copy(source, destination, expected_sha256=digest)
                    self.assertTrue(device_staging.destination_write_failed(caught.exception))
                    self.assertEqual(source.read_bytes(), data)

    def test_operation_metrics_distinguish_submitted_flushed_and_verified_bytes(self):
        from soundbox.operation_control import operation_scope
        from ast import literal_eval
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            source = root / 'sources' / 'private-name'
            source.parent.mkdir()
            payload = b'private-content'
            source.write_bytes(payload)
            session = DeviceSession(root / 'device', [source])
            destination = session.target / 'private-target'
            digest = hashlib.sha256(payload).hexdigest()
            def copy():
                with session.atomic_copy_verified(source, destination, expected_size=len(payload),
                                                  expected_sha256=digest):
                    pass
            with self.assertLogs('soundbox', level='INFO') as logs, operation_scope(None):
                with mock.patch.object(os, 'fsync', side_effect=OSError(errno.EIO, 'offline')):
                    with self.assertRaises(device_staging.DestinationWriteError):
                        copy()
            row = literal_eval(logs.output[-1].split('Device operation metrics: ')[1])
            self.assertEqual(row['device_new_submitted_bytes'], len(payload))
            self.assertNotIn('device_new_flushed_bytes', row)
            self.assertNotIn('device_new_verified_bytes', row)
            self.assertEqual(row['device_eio_flush'], 1)
            with self.assertLogs('soundbox', level='INFO') as logs, operation_scope(None):
                copy()
            self.assertNotIn('private', logs.output[-1])
            row = literal_eval(logs.output[-1].split('Device operation metrics: ')[1])
            for stage in ('submitted', 'flushed', 'verified'):
                self.assertEqual(row['device_new_' + stage + '_bytes'], len(payload))
            self.assertFalse(any('committed' in key for key in row))

    def test_known_copy_digest_needs_one_source_read_and_independent_destination_proof(self):
        with tempfile.TemporaryDirectory() as area:
            root=Path(area).resolve();sources=root/'sources';sources.mkdir();target=root/'target';target.mkdir()
            source=sources/'payload';source.write_bytes(b'captured bytes'*1000)
            destination=target/'copied';session=DeviceSession(target,[source],create=False)
            digest=hashlib.sha256(source.read_bytes()).hexdigest()
            with mock.patch.object(sync,'_sha256',side_effect=AssertionError('Redundant source hash')):
                session.atomic_copy(source,destination,expected_sha256=digest)
            self.assertEqual(destination.read_bytes(),source.read_bytes())
            with self.assertRaisesRegex(OSError,'verification'):
                session.atomic_copy(source,destination,expected_sha256='0'*64)
            self.assertEqual(destination.read_bytes(),source.read_bytes())
            self.assertFalse(list(target.glob('*.sbpart')))

    def test_source_replacement_or_changed_copy_blocks_publication_and_preserves_destination(self):
        with tempfile.TemporaryDirectory() as area:
            root=Path(area).resolve();sources=root/'sources';sources.mkdir();target=root/'target';target.mkdir()
            source=sources/'payload';source.write_bytes(b'captured bytes'*1000)
            destination=target/'copied';destination.write_bytes(b'keep old payload')
            session=DeviceSession(target,[source],create=False)
            digest=hashlib.sha256(source.read_bytes()).hexdigest();copy=sync.copy_stream
            def replace_after_copy(input_file,output,**kwargs):
                copy(input_file,output,**kwargs)
                replacement=source.with_suffix('.replacement');replacement.write_bytes(source.read_bytes())
                replacement.replace(source)
            with mock.patch.object(sync,'copy_stream',side_effect=replace_after_copy):
                with self.assertRaisesRegex(OSError,'Source payload changed'):
                    session.atomic_copy(source,destination,expected_sha256=digest)
            self.assertEqual(destination.read_bytes(),b'keep old payload')
            def corrupt_copy(_source,output,**kwargs):output.write(b'wrong copied bytes')
            with mock.patch.object(sync,'copy_stream',side_effect=corrupt_copy):
                with self.assertRaisesRegex(OSError,'verification'):
                    session.atomic_copy(source,destination,expected_sha256=digest)
            self.assertEqual(destination.read_bytes(),b'keep old payload')
            self.assertFalse(list(target.glob('*.sbpart')))

    @contextmanager
    def allocation_identity(self):
        """Model the FD and name transition measured on a real FAT32 image."""
        raw_open, raw_fstat, raw_stat = os.open, os.fstat, os.stat
        handles = set()
        stages = set()
        observations = []
        empty_inode = 18446744073709551604

        def allocated(info):
            if not stat.S_ISREG(info.st_mode) or info.st_size:
                return info
            values = list(info)
            values[1] = empty_inode
            # Keep the fractional timestamps and platform-specific stat fields.
            return os.stat_result(values, info.__reduce__()[1][1])

        def open_stage(path, *args, **kwargs):
            handle = raw_open(path, *args, **kwargs)
            if Path(path).name.startswith('.soundbox-'):
                handles.add(handle)
                info = raw_fstat(handle)
                stages.add((info.st_dev, info.st_ino))
                observations.append(allocated(info).st_ino)
            return handle

        def fstat_stage(handle):
            info = raw_fstat(handle)
            if handle in handles:
                info = allocated(info)
                observations.append(info.st_ino)
            return info

        def stat_stage(path, *args, **kwargs):
            info = raw_stat(path, *args, **kwargs)
            # The descriptor and its published name still denote the same file.
            if (info.st_dev, info.st_ino) in stages:
                info = allocated(info)
            return info

        with mock.patch.object(device_staging.os, 'open', side_effect=open_stage), \
                mock.patch.object(device_staging.os, 'fstat', side_effect=fstat_stage), \
                mock.patch.object(device_staging.os, 'stat', side_effect=stat_stage):
            yield observations

    def test_allocation_identity_changes_allow_empty_and_nonempty_publication(self):
        for kind in ('generic', 'cdj'):
            for payload in (b'', b'new generation' * 20):
                with self.subTest(kind=kind, empty=not payload), tempfile.TemporaryDirectory() as area:
                    target = Path(area).resolve()
                    session = (DeviceSession(target, []) if kind == 'generic' else
                               CdjSession(target, [], token=target.stat().st_dev, volume_uuid='fixture'))
                    destination = target / 'selected.wav'
                    destination.write_bytes(b'previous generation')
                    with self.allocation_identity() as observations:
                        session.atomic_write(destination, payload)
                    self.assertEqual(destination.read_bytes(), payload)
                    self.assertEqual(list(target.glob('.soundbox-*.sbpart')), [])
                    if payload:
                        self.assertNotEqual(observations[0], observations[-1])
                    else:
                        self.assertEqual(len(set(observations)), 1)

    def test_allocation_identity_failure_cleans_before_original_descriptor_closes(self):
        for failure in ('body', 'fsync'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as area:
                target = Path(area).resolve()
                session = DeviceSession(target, [])
                destination = target / 'selected.wav'
                destination.write_bytes(b'previous generation')
                with self.allocation_identity():
                    with self.assertRaisesRegex(OSError, 'deliberate failure'):
                        if failure == 'fsync':
                            with mock.patch.object(device_staging.os, 'fsync',
                                                   side_effect=OSError('deliberate failure')):
                                session.atomic_write(destination, b'allocated generation')
                        else:
                            with session._staged_output(destination) as output:
                                output.write(b'allocated generation')
                                output.flush()
                                raise OSError('deliberate failure')
                self.assertEqual(destination.read_bytes(), b'previous generation')
                self.assertEqual(list(target.glob('.soundbox-*.sbpart')), [])

    def test_replaced_regular_stage_is_neither_published_nor_removed(self):
        for original in (b'', b'owned allocated payload'):
            for foreign in (b'', b'foreign replacement'):
                with self.subTest(original=original, foreign=foreign), tempfile.TemporaryDirectory() as area:
                    target = Path(area).resolve()
                    session = DeviceSession(target, [])
                    destination = target / 'selected.wav'
                    destination.write_bytes(b'previous generation')
                    occupant = target / '.soundbox-replaced.sbpart'
                    with mock.patch.object(device_staging.secrets, 'token_hex', return_value='replaced'):
                        with self.assertRaisesRegex(RuntimeError, 'temporary file changed'):
                            with session._staged_output(destination) as output:
                                output.write(original)
                                output.flush()
                                occupant.unlink()
                                occupant.write_bytes(foreign)
                    self.assertEqual(destination.read_bytes(), b'previous generation')
                    self.assertEqual(occupant.read_bytes(), foreign)

    def test_reused_identity_during_name_check_cannot_claim_a_replaced_stage(self):
        with tempfile.TemporaryDirectory() as area:
            target = Path(area).resolve()
            session = DeviceSession(target, [])
            destination = target / 'selected.wav'
            destination.write_bytes(b'previous generation')
            occupant = target / '.soundbox-replaced.sbpart'
            raw_stat, raw_fstat = os.stat, os.fstat
            replaced = False
            stage_handle = None

            def identity(info):
                values = list(info)
                values[1] = 1001
                return os.stat_result(values)

            def replace_during_stat(path, *args, **kwargs):
                nonlocal replaced
                if Path(path).name == occupant.name:
                    if not replaced:
                        replaced = True
                        occupant.unlink()
                        occupant.write_bytes(b'')
                    return identity(raw_stat(path, *args, **kwargs))
                return raw_stat(path, *args, **kwargs)

            def fstat(handle):
                info = raw_fstat(handle)
                return identity(info) if handle == stage_handle else info

            with mock.patch.object(device_staging.secrets, 'token_hex', return_value='replaced'), \
                    mock.patch.object(device_staging.os, 'stat', side_effect=replace_during_stat), \
                    mock.patch.object(device_staging.os, 'fstat', side_effect=fstat):
                with self.assertRaisesRegex(RuntimeError, 'temporary file changed'):
                    with session._staged_output(destination) as output:
                        stage_handle = output.fileno()
            # APFS exposes the unlinked descriptor as nlink0. FAT32 may retain
            # nlink1, so actual FAT replacement identity has separate coverage.
            self.assertTrue(replaced)
            self.assertEqual(destination.read_bytes(), b'previous generation')
            self.assertEqual(occupant.read_bytes(), b'')

    def test_cleanup_parent_swap_after_listing_preserves_both_original_folders(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            target = root / 'device'
            folder = target / 'Music' / 'Artist'
            folder.mkdir(parents=True)
            (folder / '._cover').write_bytes(b'original device metadata')
            outside = root / 'outside'
            outside.mkdir()
            (outside / '._cover').write_bytes(b'outside original metadata')
            identity = folder.stat().st_ino
            original_scan = os.scandir
            @contextmanager
            def swap_after_listing(fd):
                with original_scan(fd) as scan:
                    yield scan
                if os.fstat(fd).st_ino == identity:
                    folder.rename(target / 'retired-parent')
                    folder.symlink_to(outside, target_is_directory=True)
            with mock.patch('soundbox.sync.os.scandir', side_effect=swap_after_listing):
                self.assertEqual(clean_applefiles(target, [folder]), 0)
            self.assertEqual((outside / '._cover').read_bytes(), b'outside original metadata')
            self.assertEqual((target / 'retired-parent' / '._cover').read_bytes(),
                             b'original device metadata')

    def test_cleanup_cannot_follow_a_music_root_or_nested_directory_outside_target(self):
        for scoped in (False, True):
            for linked in ('Music', 'Music/Artist'):
                with self.subTest(scoped=scoped, linked=linked), tempfile.TemporaryDirectory() as area:
                    root = Path(area).resolve()
                    target = root / 'device'
                    target.mkdir()
                    outside = root / 'outside'
                    outside.mkdir()
                    protected = {outside / '._original': b'original metadata',
                                 outside / 'original.sbpart': b'original partial data'}
                    for path, raw in protected.items():
                        path.write_bytes(raw)
                    alias = target / linked
                    alias.parent.mkdir(parents=True, exist_ok=True)
                    alias.symlink_to(outside, target_is_directory=True)
                    clean_applefiles(target, [alias] if scoped else None)
                    for path, raw in protected.items():
                        self.assertTrue(path.exists(), 'cleanup removed an outside original')
                        self.assertEqual(path.read_bytes(), raw)

    def test_range_write_rejects_multiply_linked_targets_without_changing_originals(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            source = root / 'source' / 'segment'
            source.parent.mkdir()
            source.write_bytes(b'new')
            original = root / 'outside' / 'original.ithmb'
            original.parent.mkdir()
            original.write_bytes(b'protected original')
            session = DeviceSession(root / 'device', [source, original])
            destination = session.target / 'artwork.ithmb'
            os.link(original, destination)
            failure = None
            try:
                session.write_verified_range(source, destination, offset=0, size=3,
                                             sha256=hashlib.sha256(b'new').hexdigest())
            except RuntimeError as exc:
                failure = exc
            self.assertEqual(original.read_bytes(), b'protected original')
            self.assertEqual(destination.read_bytes(), b'protected original')
            self.assertIsNotNone(failure)

    def test_range_write_cannot_follow_a_replaced_leaf_or_parent(self):
        for replacement in ('leaf', 'parent'):
            with self.subTest(replacement=replacement), tempfile.TemporaryDirectory() as area:
                root = Path(area).resolve()
                source = root / 'source' / 'segment'
                source.parent.mkdir()
                source.write_bytes(b'new')
                outside = root / 'outside'
                outside.mkdir()
                original = outside / 'artwork.ithmb'
                original.write_bytes(b'protected original')
                session = DeviceSession(root / 'device', [source, original])
                destination = session.target / 'Artwork' / original.name
                destination.parent.mkdir()
                destination.write_bytes(b'old data')
                real_open = Path.open
                def swap(path, *args, **kwargs):
                    if path == source and args == ('rb',):
                        if replacement == 'leaf':
                            destination.unlink()
                            destination.symlink_to(original)
                        else:
                            destination.parent.rename(session.target / 'retired-parent')
                            destination.parent.symlink_to(outside, target_is_directory=True)
                    return real_open(path, *args, **kwargs)
                with mock.patch.object(Path, 'open', autospec=True, side_effect=swap):
                    failure = None
                    try:
                        session.write_verified_range(source, destination, offset=0, size=3,
                                                     sha256=hashlib.sha256(b'new').hexdigest())
                    except (OSError, RuntimeError) as exc:
                        failure = exc
                self.assertEqual(original.read_bytes(), b'protected original')
                self.assertEqual(source.read_bytes(), b'new')
                self.assertIsNotNone(failure)

    def test_manifest_publication_preserves_exact_json_schema_and_external_exclusions(self):
        with tempfile.TemporaryDirectory() as area:
            target = Path(area).resolve() / 'device'
            document = {'schema': 2, 'playlists': {'é': {'name': 'Music'}},
                        'files': {'/Music/selected.wav': {'owned': True},
                                  '/PIONEER/rekordbox/export.pdb': {'owned': True}}}
            expected = {**document, 'files': {'/Music/selected.wav': {'owned': True}}}
            manifest.save(target, document)
            self.assertEqual(manifest.manifest_path(target).read_bytes(),
                             json.dumps(expected, ensure_ascii=False, indent=2,
                                        sort_keys=True).encode('utf-8'))
            self.assertIn('/PIONEER/rekordbox/export.pdb', document['files'])

    def test_manifest_parent_swap_preserves_unrelated_cleanup_occupants(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            target = root / 'device'
            parent = target / '.soundbox'
            parent.mkdir(parents=True)
            outside = root / 'outside'
            outside.mkdir()
            occupant = outside / f'.manifest.json.{os.getpid()}.sbpart'
            occupant.write_bytes(b'unrelated original')
            fsync = os.fsync
            def swap(fd):
                fsync(fd)
                parent.rename(target / 'retired-parent')
                parent.symlink_to(outside, target_is_directory=True)
            with mock.patch.object(device_staging.os, 'fsync', side_effect=swap):
                with self.assertRaises((OSError, RuntimeError)):
                    manifest.save(target, {'schema': 2, 'playlists': {}, 'files': {}})
            self.assertEqual(occupant.read_bytes(), b'unrelated original')
            self.assertFalse((outside / 'manifest.json').exists())

    def test_preexisting_staging_symlink_cannot_overwrite_an_outside_original(self):
        for operation in ('atomic_write', 'atomic_concat', 'atomic_copy'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as area:
                root = Path(area).resolve()
                source = root / 'source' / 'original.wav'
                source.parent.mkdir()
                original = b'protected original audio bytes'
                source.write_bytes(original)
                payload = root / 'candidate'
                payload.write_bytes(b'new selected export bytes')
                session = DeviceSession(root / 'device', [source])
                destination = session.target / 'Music' / 'selected.wav'
                destination.parent.mkdir()
                occupant = destination.with_name(destination.name + '.sbpart')
                occupant.symlink_to(source)

                if operation == 'atomic_write':
                    session.atomic_write(destination, payload.read_bytes())
                elif operation == 'atomic_concat':
                    session.atomic_concat([payload], destination)
                else:
                    session.atomic_copy(payload, destination)

                self.assertEqual(source.read_bytes(), original)
                self.assertTrue(occupant.is_symlink())
                self.assertEqual(occupant.readlink(), source)
                self.assertFalse(destination.is_symlink())
                self.assertEqual(destination.read_bytes(), payload.read_bytes())


    def test_parent_replacement_cannot_publish_or_clean_outside_the_pinned_parent(self):
        for kind in ('generic', 'cdj'):
            for replacement in ('symlink', 'directory', 'mount'):
                with self.subTest(kind=kind, replacement=replacement), tempfile.TemporaryDirectory() as area:
                    root = Path(area).resolve()
                    target = root / 'device'
                    target.mkdir()
                    session = (DeviceSession(target, []) if kind == 'generic' else
                               CdjSession(target, [], token=target.stat().st_dev, volume_uuid='fixture-volume'))
                    parent = target / 'Contents'
                    parent.mkdir()
                    final = parent / 'selected.wav'
                    final.write_bytes(b'previous generation')
                    outside = root / 'outside'
                    outside.mkdir()
                    (outside / final.name).write_bytes(b'outside original')
                    fsync = os.fsync
                    def swap(fd):
                        fsync(fd)
                        if replacement == 'mount':
                            target.rename(root / 'retired-device')
                            (target / 'Contents').mkdir(parents=True)
                        else:
                            parent.rename(target / 'retired-parent')
                            if replacement == 'symlink':
                                parent.symlink_to(outside, target_is_directory=True)
                            else:
                                parent.mkdir()
                    with mock.patch.object(device_staging.os, 'fsync', side_effect=swap):
                        with self.assertRaises((OSError, RuntimeError, ValueError)):
                            session.atomic_write(final, b'new selected export')
                    old_parent = (root / 'retired-device' / 'Contents' if replacement == 'mount'
                                  else target / 'retired-parent')
                    self.assertEqual((old_parent / final.name).read_bytes(), b'previous generation')
                    self.assertEqual((outside / final.name).read_bytes(), b'outside original')
                    self.assertEqual(list(old_parent.glob('*.sbpart')), [])
                    if replacement != 'symlink':
                        self.assertFalse(final.exists())

    def test_replaced_staging_occupant_is_neither_published_nor_removed(self):
        for kind in ('generic', 'cdj'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as area:
                root = Path(area).resolve()
                target = root / 'device'
                target.mkdir()
                session = (DeviceSession(target, []) if kind == 'generic' else
                           CdjSession(target, [], token=target.stat().st_dev, volume_uuid='fixture-volume'))
                destination = target / 'Contents' / 'selected.wav'
                destination.parent.mkdir()
                destination.write_bytes(b'previous generation')
                outside = root / 'outside.wav'
                outside.write_bytes(b'outside original')
                occupant = destination.parent / '.soundbox-replaced.sbpart'
                fsync = os.fsync
                def swap(fd):
                    fsync(fd)
                    occupant.unlink()
                    occupant.symlink_to(outside)
                with mock.patch.object(device_staging.secrets, 'token_hex', return_value='replaced'), \
                        mock.patch.object(device_staging.os, 'fsync', side_effect=swap):
                    with self.assertRaisesRegex(RuntimeError, 'temporary file changed'):
                        session.atomic_write(destination, b'new selected export')
                self.assertEqual(destination.read_bytes(), b'previous generation')
                self.assertEqual(outside.read_bytes(), b'outside original')
                self.assertEqual(occupant.readlink(), outside)

    def test_exclusive_creation_refuses_a_preexisting_random_staging_name(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            session = DeviceSession(root / 'device', [])
            outside = root / 'original'
            outside.write_bytes(b'outside original')
            occupant = session.target / '.soundbox-collision.sbpart'
            occupant.symlink_to(outside)
            with mock.patch.object(device_staging.secrets, 'token_hex', return_value='collision'):
                with self.assertRaises(FileExistsError):
                    session.atomic_write(session.target / 'selected.wav', b'new')
            self.assertEqual(outside.read_bytes(), b'outside original')
            self.assertTrue(occupant.is_symlink())
            self.assertFalse((session.target / 'selected.wav').exists())

    def test_failure_and_cancellation_retire_only_the_owned_temporary(self):
        for operation in ('write-flush', 'copy-corruption', 'concat-missing', 'cdj-cancel', 'cdj-hash'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as area:
                root = Path(area).resolve()
                target = root / 'device'
                target.mkdir()
                session = DeviceSession(target, [])
                destination = target / 'Contents' / 'selected.wav'
                destination.parent.mkdir()
                destination.write_bytes(b'previous generation')
                previous_stage = destination.with_name(destination.name + '.sbpart')
                previous_stage.write_bytes(b'previous interrupted stage')
                source = root / 'candidate'
                source.write_bytes(b'candidate payload')
                with self.assertRaises((OSError, RuntimeError, ValueError)):
                    if operation == 'write-flush':
                        with mock.patch.object(device_staging.os, 'fsync', side_effect=OSError('flush failed')):
                            session.atomic_write(destination, b'new')
                    elif operation == 'copy-corruption':
                        def corrupt(_source, output):
                            output.write(b'damaged candidate')
                        with mock.patch('soundbox.sync.copy_stream', side_effect=corrupt):
                            session.atomic_copy(source, destination)
                    elif operation == 'concat-missing':
                        session.atomic_concat([source, root / 'missing'], destination)
                    else:
                        cdj = CdjSession(target, [], token=target.stat().st_dev, volume_uuid='fixture-volume')
                        cdj.atomic_copy(source, destination,
                                        should_cancel=lambda: operation == 'cdj-cancel',
                                        expected_sha256=hashlib.sha256(b'wrong').hexdigest())
                self.assertEqual(destination.read_bytes(), b'previous generation')
                self.assertEqual(source.read_bytes(), b'candidate payload')
                self.assertEqual(previous_stage.read_bytes(), b'previous interrupted stage')
                self.assertEqual(list(destination.parent.glob('.soundbox-*.sbpart')), [])

    def test_parent_walk_rejects_dotdot_before_creating_any_directory(self):
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            session = DeviceSession(root / 'device', [])
            with self.assertRaisesRegex(RuntimeError, 'Invalid device publication path'):
                session.atomic_write(session.target / 'new' / '..' / 'selected.wav', b'new')
            self.assertFalse((session.target / 'new').exists())
            self.assertFalse((session.target / 'selected.wav').exists())

    def test_fast_copy_and_unsupported_fast_copy_fallback_preserve_exact_bytes(self):
        import posix
        for fallback in (False, True):
            with self.subTest(fallback=fallback), tempfile.TemporaryDirectory() as area:
                root = Path(area).resolve()
                source = root / 'source'
                raw = bytes(range(256)) * 8193
                source.write_bytes(raw)
                session = DeviceSession(root / 'device', [])
                destination = session.target / 'selected.wav'
                native_copy = getattr(posix, '_fcopyfile', None)
                calls = []
                def fast_copy(input_fd, output_fd, flags):
                    calls.append((input_fd, output_fd))
                    if fallback:
                        os.write(output_fd, b'partial fast-copy output')
                        raise OSError(errno.ENOTSUP, 'unsupported destination')
                    return native_copy(input_fd, output_fd, flags)
                with mock.patch.object(posix, '_fcopyfile', side_effect=fast_copy, create=True), \
                        mock.patch.object(posix, '_COPYFILE_DATA', getattr(posix, '_COPYFILE_DATA', 8), create=True):
                    session.atomic_copy(source, destination)
                self.assertEqual(len(calls), 1)
                self.assertEqual(source.read_bytes(), raw)
                self.assertEqual(destination.read_bytes(), raw)

    def test_concat_preserves_multiple_segments_without_whole_file_copy(self):
        import posix
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            source_root = root / 'sources'
            source_root.mkdir()
            sources = [source_root / 'first', source_root / 'second', source_root / 'third']
            payloads = [b'first' * 8193, b'second' * 16385, b'tail']
            for source, payload in zip(sources, payloads, strict=True):
                source.write_bytes(payload)
            session = DeviceSession(root / 'device', sources)
            destination = session.target / 'concatenated.ithmb'
            with mock.patch.object(posix, '_fcopyfile',
                    side_effect=AssertionError('Concatenation must preserve stream offsets'), create=True):
                session.atomic_concat(sources, destination)
            self.assertEqual(destination.read_bytes(), b''.join(payloads))
            self.assertEqual([source.read_bytes() for source in sources], payloads)

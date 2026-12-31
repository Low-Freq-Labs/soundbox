"""Disposable USBs only: no mounted targets, source library, or app state."""
import binascii
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import uuid

from soundbox import cdj_transaction as tx
from soundbox.cdj_usb import (DATABASE_FILES, CdjReadSession, default_display,
                             display_values, patch_display)


class SimulatedCrash(BaseException):
    pass


class CdjTransactionTests(unittest.TestCase):
    def test_preflight_only_suspends_destination_faults(self):
        import errno
        plan = self.plan()
        original = tx._hash_file
        for root in (self.target, self.candidate):
            def fail(path, *args, **kwargs):
                if path.is_relative_to(root):
                    raise OSError(errno.EIO, 'lost baseline')
                return original(path, *args, **kwargs)
            with self.subTest(root=root), mock.patch.object(tx, '_hash_file', fail):
                with self.assertRaises(OSError) as caught:
                    tx.commit(plan)
                self.assertEqual(tx.destination_write_failed(caught.exception), root == self.target)
                self.assert_old_generation()

    def test_deferred_capacity_and_journal_io_stop_before_publication(self):
        import errno
        plan = self.plan()
        plan.deferred_predecessor = True
        for owner, name in ((tx.shutil, 'disk_usage'), (tx, 'assert_no_database_journals')):
            with self.subTest(name=name), mock.patch.object(owner, name, side_effect=OSError(errno.EIO, name)):
                with self.assertRaises(OSError) as caught:
                    tx.commit(plan)
                self.assertTrue(tx.destination_write_failed(caught.exception))
                self.assert_old_generation()

    def test_retained_database_io_stops_before_publication(self):
        import errno
        path = self.target / DATABASE_FILES[0]
        self.put(self.candidate / DATABASE_FILES[0], path.read_bytes())
        plan = self.plan()
        self.assertNotIn(DATABASE_FILES[0], [row.path for row in plan.changes])
        original = tx._hash_file
        def offline(file, *args, **kwargs):
            if file == path:
                raise OSError(errno.EIO, 'retained database')
            return original(file, *args, **kwargs)
        with mock.patch.object(tx, '_hash_file', offline), self.assertRaises(OSError) as caught:
            tx.commit(plan)
        self.assertTrue(tx.destination_write_failed(caught.exception))
        self.assert_old_generation()

    def test_partial_identical_subset_verifies_assets_and_publishes_named_generation(self):
        import errno
        tx.commit(self.plan())
        plan = self.plan()
        self.assertFalse(plan.requires_commit)
        asset = 'Contents/Artist/track.wav'
        def publish():
            tx._commit(plan, should_cancel=lambda: False, on_progress=lambda *_: None, verify_assets={asset})
        with mock.patch.object(tx, '_verify_published', side_effect=OSError(errno.EIO, 'asset offline')):
            with self.assertRaises(OSError) as caught:
                publish()
        self.assertTrue(tx.destination_write_failed(caught.exception))
        self.assertEqual((self.target / tx.MANIFEST).read_bytes(), plan.old_manifest)
        self.assertFalse((self.target / tx.JOURNAL).exists())
        with mock.patch.object(tx, '_verify_published', wraps=tx._verify_published) as verify:
            publish()
        self.assertIn(asset, [call.args[1] for call in verify.call_args_list])
        self.assertEqual((self.target / tx.MANIFEST).read_bytes(), tx._json(plan.manifest))

    def test_retained_asset_read_eio_survives_close_error(self):
        import errno
        import os
        path = DATABASE_FILES[0]
        raw = self.original[path]
        original_read, original_close = os.read, os.close
        failed = []
        def read(fd, count):
            if os.path.samestat(os.fstat(fd), (self.target / path).stat()):
                failed.append(fd)
                raise OSError(errno.EIO, 'asset read')
            return original_read(fd, count)
        def close(fd):
            original_close(fd)
            if failed == [fd]:
                raise OSError(errno.EBADF, 'secondary close')
        with mock.patch.object(os, 'read', read), mock.patch.object(os, 'close', close):
            with self.assertRaisesRegex(OSError, 'secondary close') as caught:
                tx._verify_published(self.session, path, dict(size=len(raw), sha256=tx.digest(raw)))
        self.assertTrue(tx.destination_write_failed(caught.exception))
        self.assert_old_generation()

    def test_only_destination_hash_read_survives_paired_close_as_device_fault(self):
        import errno
        plan = self.plan()
        original = Path.open
        class Offline:
            def __enter__(self):
                return self
            def read(self, count):
                raise OSError(errno.EIO, 'unreadable payload')
            def __exit__(self, *_):
                raise OSError(errno.EBADF, 'close failed')
        for root in (self.candidate, self.target):
            def opened(path, *args, **kwargs):
                if path == root / DATABASE_FILES[0]:
                    return Offline()
                return original(path, *args, **kwargs)
            with self.subTest(root=root), mock.patch.object(Path, 'open', opened):
                with self.assertRaisesRegex(OSError, 'close failed') as caught:
                    tx.commit(plan)
                self.assertEqual(tx.destination_write_failed(caught.exception), root == self.target)
            self.assert_old_generation()

    def test_initial_cdj_pin_failure_suspends_usb(self):
        import errno
        plan = self.plan()
        original = Path.stat
        def offline(path, *args, **kwargs):
            if path == self.target:
                raise OSError(errno.EIO, 'mount unavailable')
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, 'stat', offline), self.assertRaises(OSError) as caught:
            tx.commit(plan)
        self.assertTrue(tx.destination_write_failed(caught.exception))
        self.assert_old_generation()

    def test_staged_artwork_read_failure_is_local(self):
        import errno
        from types import SimpleNamespace
        from soundbox import cdj_incremental as incremental
        native = SimpleNamespace(songs=[], catalog={})
        partial = SimpleNamespace(songs=[SimpleNamespace(artwork='a1.jpg')])
        with mock.patch.object(Path, 'open', mock.mock_open()) as opened:
            opened.return_value.read.side_effect = OSError(errno.EIO, 'local artwork')
            with self.assertRaisesRegex(OSError, 'local artwork') as caught:
                incremental._image_mapping({}, native, partial, self.candidate, session=self.session, reusable={})
        self.assertFalse(tx.destination_write_failed(caught.exception))

    def test_matching_reuse_proof_cannot_hide_manifest_eio(self):
        import errno
        recovery = self.root / 'receipts'
        generation = uuid.uuid4().hex
        row = dict(schema=1, volume_uuid=self.volume, generation=generation, files={}, old_manifest=None)
        device = self.target / '.soundbox-cdj/reusable.json'
        local = tx._receipt_path(recovery, self.volume, generation).with_suffix('.reusable.json')
        self.put(device, tx._json(row))
        self.assertEqual(tx.reusable_proof(self.session, recovery), {})
        self.put(local, tx._json(row))
        self.assertEqual(tx.reusable_proof(self.session, recovery), row)
        original = CdjReadSession.read
        seen = []
        def offline(reader, path, **kwargs):
            if path == '.soundbox-cdj/reusable.json':
                seen.append(path)
            elif path == tx.MANIFEST and len(seen) == 1:
                seen.append(path)
                raise OSError(errno.EIO, 'lost predecessor')
            return original(reader, path, **kwargs)
        with mock.patch.object(CdjReadSession, 'read', offline), self.assertRaises(OSError) as caught:
            tx.commit(self.plan())
        self.assertTrue(tx.destination_write_failed(caught.exception))
        self.assertEqual(seen, ['.soundbox-cdj/reusable.json', tx.MANIFEST])
        self.assert_old_generation()

    @mock.patch('soundbox.device_staging.record_metric')
    def test_private_receipt_pin_and_close_errors_remain_local(self, metric):
        import errno
        import os
        from soundbox import cdj_partial_export as partial
        root = self.root / 'local'
        root.mkdir()
        local = partial._ReceiptSession(root, [], create=False)
        generation = uuid.uuid4().hex
        receipt = tx._receipt_path(root, self.volume, generation).with_suffix('.partial.json')
        receipt.parent.mkdir()
        row = dict(volume_uuid=self.volume)
        original = Path.stat
        def offline(path, *args, **kwargs):
            if path == root:
                raise OSError(errno.EIO, 'local mount')
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, 'stat', offline), self.assertRaises(OSError) as first:
            partial._create_private_receipt(local, receipt, row)
        self.assertFalse(tx.destination_write_failed(first.exception))
        self.assertNotIn('Device', str(first.exception))
        self.assertFalse(receipt.exists())
        entity = partial._create_private_receipt(local, receipt, row)
        close = os.close
        for parent in (root, receipt.parent):
            with self.subTest(parent=parent):
                def fail_close(fd):
                    directory = os.path.samestat(os.fstat(fd), parent.stat())
                    close(fd)
                    if directory:
                        raise OSError(errno.EIO, 'local close')
                with mock.patch.object(os, 'close', fail_close), self.assertRaisesRegex(OSError, 'local close') as ack:
                    partial._acknowledge_private_receipt(local, entity, row, generation)
                self.assertFalse(tx.destination_write_failed(ack.exception))
                self.assertNotIn('Device', str(ack.exception))
                self.assertFalse(receipt.with_suffix('.ack.json').exists())
                self.assertEqual(receipt.read_bytes(), tx._json(row))
                with mock.patch.object(os, 'close', fail_close), self.assertRaisesRegex(OSError, 'local close') as resume:
                    partial.resumed_assets(self.session, root, {}, tx._json(dict(generation=generation)))
                self.assertFalse(tx.destination_write_failed(resume.exception))
        self.assertFalse(any(call.args[0].startswith('device_eio_') for call in metric.call_args_list))
        device = tx.DeviceSession(root, [], create=False)
        with mock.patch.object(Path, 'stat', offline), self.assertRaises(OSError) as usb:
            device.revalidate()
        self.assertTrue(tx.destination_write_failed(usb.exception))
        metric.assert_any_call('device_eio_identity')
        self.assert_old_generation()

    def test_local_partial_receipt_directory_eio_does_not_suspend_usb(self):
        import errno
        from soundbox import cdj_partial_export
        local = self.root / 'receipts'
        local.mkdir()
        original = Path.stat
        def offline(path, *args, **kwargs):
            if path == local:
                raise OSError(errno.EIO, 'local directory')
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, 'stat', offline), self.assertRaises(OSError) as caught:
            cdj_partial_export.resumed_assets(self.session, local, {}, tx._json(dict(generation=uuid.uuid4().hex)))
        self.assertFalse(tx.destination_write_failed(caught.exception))
        self.assert_old_generation()

    def test_baseline_stat_failure_is_not_absence(self):
        import errno
        original = Path.stat
        path = self.target / DATABASE_FILES[0]
        def offline(file, *args, **kwargs):
            if file == path:
                raise OSError(errno.EIO, 'baseline stat')
            return original(file, *args, **kwargs)
        for expected in (None, tx.digest(path.read_bytes())):
            with self.subTest(expected=expected), mock.patch.object(Path, 'stat', offline):
                with self.assertRaises(OSError) as caught:
                    tx._check_baseline(self.session, tx.Change(DATABASE_FILES[0], expected, None))
                self.assertTrue(tx.destination_write_failed(caught.exception))
        self.assert_old_generation()

    def test_explicit_no_replace_copy_preserves_late_occupant(self):
        relative = 'Contents/Artist/track.wav'
        target = self.target / relative
        from soundbox import device_staging
        rename = device_staging._rename_new
        def arrive(parent, temporary, name):
            target.write_bytes(b'foreign')
            rename(parent, temporary, name)
        with mock.patch.object(device_staging, '_rename_new', arrive), self.assertRaises(FileExistsError):
            self.session.atomic_copy(self.candidate / relative, target, replace=False)
        self.assertEqual(target.read_bytes(), b'foreign')

    def test_copy_checks_observed_occupant_and_returns_installed_identity(self):
        path = self.target / 'Contents/Artist/track.wav'
        source = self.candidate / 'Contents/Artist/track.wav'
        self.put(path, b'prior')
        before = path.stat()
        foreign = self.root / 'new'
        foreign.write_bytes(b'other')
        foreign.replace(path)
        with self.assertRaisesRegex(OSError, 'changed before replacement'):
            self.session.atomic_copy(source, path, expected_previous=before)
        self.assertEqual(path.read_bytes(), b'other')
        current = self.session.atomic_copy(source, path, expected_previous=path.stat())
        self.assertTrue(current is not None)
        self.assertEqual((current.st_dev, current.st_ino), (path.stat().st_dev, path.stat().st_ino))
        self.assertEqual(path.read_bytes(), source.read_bytes())

    def test_cleanup_directory_error_is_committed_but_suspends_device(self):
        import errno
        plan = self.plan()
        unlink = tx.CdjSession.unlink
        def remove(session, path, **kwargs):
            if path != self.target/tx.JOURNAL:
                return unlink(session, path, **kwargs)
            self.assertEqual(path, self.target/tx.JOURNAL)
            with mock.patch.object(session, '_flush_directory', side_effect=OSError(errno.EIO, 'lost flush')):
                unlink(session, path, **kwargs)
        with mock.patch.object(tx.CdjSession, 'unlink', remove), self.assertRaises(tx.CommittedCleanupPending) as caught:
            tx.commit(plan)
        self.assertTrue(tx.destination_write_failed(caught.exception))
        self.assertFalse((self.target/tx.JOURNAL).exists())
        self.assertEqual((self.target/tx.MANIFEST).read_bytes(), tx._json(plan.manifest))

    def test_journal_companion_io_fault_does_not_trigger_immediate_repair(self):
        import errno
        plan = self.plan()
        read = CdjReadSession.read
        def fail(session, path, **kwargs):
            if path == DATABASE_FILES[2] + '-wal' and (self.target/tx.JOURNAL).exists():
                raise OSError(errno.EIO, 'companion read')
            return read(session, path, **kwargs)
        with mock.patch.object(CdjReadSession, 'read', fail), mock.patch.object(tx, 'recover', wraps=tx.recover) as retry:
            with self.assertRaises(OSError) as caught:
                tx.commit(plan)
        self.assertTrue(tx.destination_write_failed(caught.exception))
        retry.assert_not_called()
        self.assertTrue((self.target/tx.JOURNAL).is_file())
        tx.recover(self.session, self.root/'receipts')
        self.assert_old_generation()

    def test_initial_journal_directory_flush_failure_preserves_executing_decision(self):
        import errno
        plan = self.plan()
        with mock.patch.object(tx.CdjSession, '_flush_directory',
                               side_effect=OSError(errno.EIO, 'lost first journal flush')), \
                mock.patch.object(tx, 'recover', side_effect=AssertionError('no immediate repair')):
            with self.assertRaises(OSError) as caught:
                tx.commit(plan)
        self.assertEqual(getattr(caught.exception, 'recovery_status', None), 'recovery required')
        for path, raw in self.original.items():
            self.assertEqual((self.target/path).read_bytes(), raw)
        fresh = tx.CdjSession(self.target, [], token=self.token, volume_uuid=self.volume)
        self.assertEqual(tx.recover(fresh, self.root/'receipts', dry_run=True)['state'], 'executing')
        tx.recover(fresh, self.root/'receipts')
        self.assert_old_generation()

    def setUp(self):
        self.area = tempfile.TemporaryDirectory()
        self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name).resolve()
        self.target = self.root/'USB'
        self.target.mkdir()
        self.candidate = self.root/'candidate'
        self.candidate.mkdir()
        self.volume = str(uuid.uuid4())
        self.token = self.target.stat().st_dev
        self.session = tx.CdjSession(self.target, [], token=self.token, volume_uuid=self.volume)
        self.original = {}
        for i,path in enumerate(DATABASE_FILES):
            old, new = f'original native database {i}'.encode(), f'candidate native database {i}'.encode()
            self.put(self.target/path, old)
            self.put(self.candidate/path, new)
            self.original[path] = old
        self.put(self.candidate/'Contents/Artist/track.wav', b'captured audio')

    @staticmethod
    def put(path, raw):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)

    def plan(self, **kwargs):
        return tx.make_plan(self.session, self.candidate, selection=[{'key':'test'}], db_id=42,
            view={'tracks':1,'playlists':[{'folder':False}]}, recovery_root=self.root/'receipts', **kwargs)

    def assert_old_generation(self, *, reusable=False):
        for path, raw in self.original.items():
            self.assertEqual((self.target/path).read_bytes(), raw)
        self.assertEqual((self.target/'Contents/Artist/track.wav').exists(),reusable)
        self.assertFalse((self.target/tx.MANIFEST).exists())
        self.assertFalse((self.target/tx.JOURNAL).exists())

    def test_planning_is_read_only_and_replacement_is_explicit(self):
        before = sorted(p.relative_to(self.target).as_posix() for p in self.target.rglob('*'))
        plan = self.plan()
        self.assertTrue(plan.replaces_native_library)
        self.assertEqual(len(plan.changes),4)
        self.assertEqual(before, sorted(p.relative_to(self.target).as_posix() for p in self.target.rglob('*')))
        self.assert_old_generation()

    def _assert_catalog_arrival_retained(self, plan, relative, arrived, payload):
        import os
        live = self.target / relative
        self.assertTrue(os.path.samestat(live.stat(), arrived))
        self.assertEqual(live.read_bytes(), payload)
        generation = plan.manifest['generation']
        backup = self.target / '.soundbox-cdj/transactions' / generation / relative
        self.assertEqual(backup.read_bytes(), self.original[relative])
        self.assertTrue((self.target / tx.JOURNAL).is_file())
        self.assertTrue(tx._receipt_path(self.root / 'receipts', self.volume, generation).is_file())
        self.assertFalse((self.target / tx.MANIFEST).exists())

    def _catalog_arrival_during_publication(self, *, identical):
        plan = self.plan()
        relative = DATABASE_FILES[0]
        live = self.target / relative
        payload = (self.candidate / relative).read_bytes() if identical else b'unrelated catalog'
        copy = tx.CdjSession.atomic_copy
        arrivals = []

        def arrive(session, source, destination, **kwargs):
            if destination == live:
                with live.open('xb') as output:
                    output.write(payload)
                arrivals.append(live.stat())
            return copy(session, source, destination, **kwargs)

        with mock.patch.object(tx.CdjSession, 'atomic_copy', arrive), self.assertRaises((OSError, ValueError)) as error:
            tx.commit(plan)
        self.assertEqual(getattr(error.exception, 'recovery_status', None), 'recovery required')
        arrived, = arrivals
        self._assert_catalog_arrival_retained(plan, relative, arrived, payload)
        with self.assertRaises((OSError, ValueError)):
            tx.recover(self.session, self.root / 'receipts')
        self._assert_catalog_arrival_retained(plan, relative, arrived, payload)

    def test_unrelated_catalog_arrival_after_backup_survives_publication(self):
        self._catalog_arrival_during_publication(identical=False)

    def test_identical_catalog_arrival_after_backup_never_grants_custody(self):
        self._catalog_arrival_during_publication(identical=True)

    def test_identical_catalog_substitution_after_interruption_survives_recovery(self):
        import os
        plan = self.plan()
        first = next(change.path for change in plan.changes if change.path in DATABASE_FILES)

        def interrupt(done, total, relative):
            if relative == first:
                raise SimulatedCrash()

        with self.assertRaises(SimulatedCrash):
            tx.commit(plan, on_progress=interrupt)
        live = self.target / first
        before = live.stat()
        payload = live.read_bytes()
        replacement = self.target / 'arrival'
        replacement.write_bytes(payload)
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        arrived = replacement.stat()
        replacement.replace(live)
        for preview in (True, False):
            with self.subTest(preview=preview), self.assertRaises((OSError, ValueError)):
                tx.recover(self.session, self.root / 'receipts', dry_run=preview)
            self._assert_catalog_arrival_retained(plan, first, arrived, payload)

    def test_identical_substitution_inside_recovery_rename_is_preserved(self):
        plan = self.plan()
        first = next(change.path for change in plan.changes if change.path in DATABASE_FILES)
        def interrupt(done, total, relative):
            if relative == first:
                raise SimulatedCrash()
        with self.assertRaises(SimulatedCrash):
            tx.commit(plan, on_progress=interrupt)
        live = self.target / first
        payload = live.read_bytes()
        other = self.target / 'replacement'
        other.write_bytes(payload)
        arrived = other.stat()
        move = tx.CdjSession.rename
        def substitute(session, source, destination):
            if destination == live:
                other.replace(live)
            move(session, source, destination)
        with mock.patch.object(tx.CdjSession, 'rename', substitute), self.assertRaises((OSError, ValueError)):
            tx.recover(self.session, self.root / 'receipts')
        self._assert_catalog_arrival_retained(plan, first, arrived, payload)

    def test_companion_after_catalog_readback_stops_before_manifest(self):
        plan = self.plan()
        verify = tx._verify_published
        wal = self.target / (DATABASE_FILES[2] + '-wal')
        def arrive(session, relative, expected):
            result = verify(session, relative, expected)
            if relative == DATABASE_FILES[-1]:
                wal.write_bytes(b'pending')
            return result
        with mock.patch.object(tx, '_verify_published', arrive), self.assertRaises((ValueError, OSError)):
            tx.commit(plan)
        self.assertEqual(wal.read_bytes(), b'pending')
        self.assertFalse((self.target / tx.MANIFEST).exists())
        self.assertEqual(tx.json.loads((self.target / tx.JOURNAL).read_bytes())['state'], 'executing')

    def test_recovery_never_adopts_unrelated_retry_receipt(self):
        import os
        receipt = self.target / tx.REUSABLE
        self.put(receipt, b'unrelated')
        before = receipt.stat()
        with self.assertRaises(SimulatedCrash):
            tx.commit(self.plan(), on_progress=mock.Mock(side_effect=SimulatedCrash))
        snapshot = {p: p.read_bytes() for p in self.target.rglob('*') if p.is_file()}
        for preview in (True, False):
            with self.assertRaises(ValueError):
                tx.recover(self.session, self.root/'receipts', dry_run=preview, retain_new=True)
            self.assertTrue(os.path.samestat(before, receipt.stat()))
            self.assertEqual(snapshot, {p: p.read_bytes() for p in self.target.rglob('*') if p.is_file()})

    def test_direct_create_cancellation_releases_only_its_own_partial(self):
        from soundbox import device_staging
        import errno
        self.put(self.candidate/'Contents/Artist/track.wav', bytes(1024*1024 + 1))
        path = self.target/'Contents/Artist/track.wav'
        unsupported = OSError(errno.ENOTSUP, 'exclusive rename unavailable', 'pending.json')
        for after_open in (False, True):
            plan = self.plan()
            original = tx.CdjSession.atomic_copy
            def copy(session, source, destination, **kwargs):
                if destination == path:
                    kwargs['should_cancel'] = lambda: not after_open or (path.exists() and path.stat().st_size > 0)
                return original(session, source, destination, **kwargs)
            with self.subTest(after_open=after_open), mock.patch.object(
                    device_staging, '_rename_new', side_effect=unsupported), mock.patch.object(
                    tx.CdjSession, 'atomic_copy', copy), self.assertRaises(tx.OperationCancelled):
                tx.commit(plan)
            self.assert_old_generation()

    def test_retry_after_exclusive_restore_before_journal_removal(self):
        import errno
        plan = self.plan()
        original = tx.CdjSession.atomic_copy
        def stop(session, source, destination, **kwargs):
            if destination == self.target/DATABASE_FILES[0]:
                raise SimulatedCrash()
            return original(session, source, destination, **kwargs)
        with mock.patch.object(tx.CdjSession, 'atomic_copy', stop), self.assertRaises(SimulatedCrash):
            tx.commit(plan)
        receipts = self.root / 'receipts'
        unlink = tx.CdjSession.unlink
        def interrupt(session, path, **kwargs):
            if path == self.target/tx.JOURNAL:
                raise SimulatedCrash()
            unlink(session, path, **kwargs)
        with mock.patch.object(tx, 'exclusive_rename', side_effect=OSError(errno.ENOTSUP, 'unavailable')), \
                mock.patch.object(tx.CdjSession, 'unlink', interrupt), self.assertRaises(SimulatedCrash):
            tx.recover(self.session, receipts)
        fresh = tx.CdjSession(self.target, [], token=self.token, volume_uuid=self.volume)
        self.assertEqual(tx.recover(fresh, receipts, dry_run=True)['state'], 'executing')
        tx.recover(fresh, receipts)
        self.assert_old_generation()

    def test_local_claim_sync_failure_stops_before_next_publication(self):
        import errno
        import os
        plan = self.plan()
        claims = tx._receipt_path(plan.recovery_root, self.volume, plan.manifest['generation']).with_suffix('.claims')
        sync = os.fsync
        observed = []

        def fail(fd):
            if claims.exists() and os.path.samestat(os.fstat(fd), claims.stat()):
                rows = [tx.json.loads(line) for line in claims.read_bytes().splitlines()]
                observed.append(rows[-1][0])
                if len(rows) == 2:
                    raise OSError(errno.EIO, 'local sync failed')
            return sync(fd)

        with mock.patch.object(os, 'fsync', fail), self.assertRaisesRegex(ValueError, 'Local publication') as caught:
            tx.commit(plan)
        self.assertEqual(observed, [tx.JOURNAL, plan.changes[0].path])
        self.assertFalse(tx.destination_write_failed(caught.exception))
        self.assertEqual(caught.exception.recovery_status, 'recovery required')
        self.assertEqual(tx.json.loads((self.target/tx.JOURNAL).read_bytes())['state'], 'executing')
        self.assertEqual((self.target/plan.changes[0].path).read_bytes(), (self.candidate/plan.changes[0].path).read_bytes())
        for name, payload in self.original.items():
            if name != plan.changes[0].path:
                self.assertEqual((self.target/name).read_bytes(), payload)

    def test_local_claim_failure_keeps_pending_journal_and_live_file(self):
        import errno
        plan = self.plan()
        path = self.target / DATABASE_FILES[0]
        original = Path.open
        def fail(file, *args, **kwargs):
            if file.suffix == '.claims' and args == ('ab',) and path.exists() and path.read_bytes() != self.original[DATABASE_FILES[0]]:
                raise OSError(errno.ENOSPC, 'no local space')
            return original(file, *args, **kwargs)
        with mock.patch.object(Path, 'open', fail), self.assertRaises(ValueError) as error:
            tx.commit(plan)
        self.assertEqual(getattr(error.exception, 'recovery_status', None), 'recovery required')
        payload = (self.candidate / DATABASE_FILES[0]).read_bytes()
        self._assert_catalog_arrival_retained(plan, DATABASE_FILES[0], path.stat(), payload)
        with self.assertRaises(ValueError):
            tx.recover(self.session, self.root/'receipts')

    def test_late_companion_during_plus_copy_stops_publication(self):
        from soundbox import device_staging
        path = self.target / DATABASE_FILES[2]
        sidecar = path.with_name(path.name + '-shm')
        write = device_staging._DeviceOutput.write
        def arrive(output, data):
            result = write(output, data)
            if output.destination == path:
                sidecar.write_bytes(b'foreign')
            return result
        plan = self.plan()
        with mock.patch.object(device_staging._DeviceOutput, 'write', arrive), self.assertRaises(ValueError):
            tx.commit(plan)
        self.assertEqual(sidecar.read_bytes(), b'foreign')
        self.assertFalse((self.target / tx.MANIFEST).exists())
        self.assertEqual(tx.json.loads((self.target / tx.JOURNAL).read_bytes())['state'], 'executing')
        backup = self.target / '.soundbox-cdj/transactions' / plan.manifest['generation'] / DATABASE_FILES[2]
        self.assertEqual(backup.read_bytes(), self.original[DATABASE_FILES[2]])

    def test_direct_exclusive_write_retains_unproved_prefix_on_disconnect(self):
        import errno
        from soundbox import device_staging
        plan = self.plan()
        unsupported = OSError(errno.ENOTSUP, 'exclusive rename unavailable', 'pending.json')
        write = device_staging._DeviceOutput.write
        def partial(output, data):
            if output.destination == self.target / tx.JOURNAL and (self.target / tx.JOURNAL).exists():
                write(output, data[:7])
                raise tx.DestinationWriteError(errno.EIO, 'lost attachment')
            return write(output, data)
        with mock.patch.object(device_staging, '_rename_new', side_effect=unsupported), \
                mock.patch.object(device_staging._DeviceOutput, 'write', partial), \
                self.assertRaises(tx.DestinationWriteError) as error:
            tx.commit(plan)
        self.assertEqual(getattr(error.exception, 'recovery_status', None), 'recovery required')
        path = self.target / tx.JOURNAL
        prefix = path.read_bytes()
        self.assertEqual(len(prefix), 7)
        with self.assertRaises(ValueError):
            tx.recover(self.session, self.root/'receipts')
        self.assertEqual(path.read_bytes(), prefix)
        for relative, data in self.original.items():
            self.assertEqual((self.target / relative).read_bytes(), data)

    def test_candidate_second_read_eio_leaves_healthy_destination_reusable(self):
        import errno
        from soundbox import device_staging
        path = self.candidate / 'Contents/Artist/track.wav'
        path.write_bytes(bytes(1024*1024+11))
        opened = Path.open
        rename = device_staging._rename_new
        for direct in (False, True):
            plan = self.plan()
            reads = []
            def open_candidate(file, *args, **kwargs):
                stream = opened(file, *args, **kwargs)
                if file == path and (self.target / tx.JOURNAL).exists():
                    read = stream.read
                    def fail_second(size):
                        reads.append(stream.tell())
                        if len(reads) == 2:
                            raise OSError(errno.EIO, 'local source disappeared')
                        return read(size)
                    stream.read = fail_second
                return stream
            def exclusive(fd, temporary, name):
                if direct:
                    raise OSError(errno.ENOTSUP, 'exclusive rename unavailable', name)
                rename(fd, temporary, name)
            with self.subTest(direct=direct), mock.patch.object(Path, 'open', open_candidate), \
                    mock.patch.object(device_staging, '_rename_new', exclusive):
                with self.assertRaises(OSError) as error:
                    tx.commit(plan)
                self.assertEqual(reads, [0, 1024*1024])
                self.assertFalse(tx.destination_write_failed(error.exception))
                self.assert_old_generation()

    def test_direct_parent_creation_fault_suspends_destination(self):
        import errno
        import os
        from soundbox import device_staging
        create = os.mkdir
        def lost(path, *args, **kwargs):
            if path == 'Artist':
                raise OSError(errno.EIO, 'lost destination')
            create(path, *args, **kwargs)
        plan = self.plan()
        unsupported = OSError(errno.ENOTSUP, 'exclusive rename unavailable', 'pending.json')
        with mock.patch.object(device_staging, '_rename_new', side_effect=unsupported), \
                mock.patch.object(os, 'mkdir', lost), mock.patch.object(tx, 'recover') as repair, \
                self.assertRaises(tx.DestinationWriteError):
            tx.commit(plan)
        repair.assert_not_called()
        self.assertTrue((self.target/tx.JOURNAL).exists())

    def test_late_substitution_stops_at_each_commit_boundary(self):
        for phase in ('executing', 'manifest', 'committed'):
            for identical in (False, True):
                with self.subTest(phase=phase, identical=identical):
                    case = CdjTransactionTests()
                    case.setUp()
                    self.addCleanup(case.doCleanups)
                    case._decision_substitution(phase, identical)

    def _decision_substitution(self, phase, identical):
        import os
        plan = self.plan()
        journal = self.target / tx.JOURNAL
        manifest = self.target / tx.MANIFEST
        path = manifest if phase == 'manifest' else journal
        original = tx.CdjSession.atomic_write
        observed = []
        def replace():
            payload = path.read_bytes() if identical else b'unrelated'
            other = self.target / 'arrival'
            other.write_bytes(payload)
            observed.append((other.stat(), payload))
            other.replace(path)
        def publish(session, destination, data):
            original(session, destination, data)
            if phase == 'manifest' and destination == manifest:
                replace()
            if phase == 'committed' and destination == journal and tx.json.loads(data)['state'] == 'committed':
                replace()
        def progress(done, total, relative):
            if done == len(plan.changes) and phase == 'executing':
                replace()
        error = tx.CommittedCleanupPending if phase == 'committed' else ValueError
        with mock.patch.object(tx.CdjSession, 'atomic_write', publish), self.assertRaises(error) as caught:
            tx.commit(plan, on_progress=progress)
        expected = 'committed' if phase == 'committed' else 'recovery required'
        self.assertEqual(getattr(caught.exception, 'recovery_status', None), expected)
        (arrival, payload), = observed
        self.assertTrue(os.path.samestat(arrival, path.stat()))
        self.assertEqual(path.read_bytes(), payload)
        if phase == 'executing':
            self.assertFalse(manifest.exists())
        if phase == 'manifest':
            self.assertEqual(tx.json.loads(journal.read_bytes())['state'], 'executing')
        backup = self.target / '.soundbox-cdj/transactions' / plan.manifest['generation']
        for name, data in self.original.items():
            self.assertEqual((backup/name).read_bytes(), data)

    def _interrupt_after_manifest(self):
        plan = self.plan()
        with mock.patch.object(tx.CdjSession, '_require_manifest', side_effect=SimulatedCrash), self.assertRaises(SimulatedCrash):
            tx.commit(plan)
        self.assertEqual((self.target/tx.MANIFEST).read_bytes(), tx._json(plan.manifest))
        self.assertEqual(tx.json.loads((self.target/tx.JOURNAL).read_bytes())['state'], 'executing')

    def _fresh_recovery(self, **options):
        session = tx.CdjSession(self.target, [], token=self.token, volume_uuid=self.volume)
        return tx.recover(session, self.root/'receipts', **options)

    def test_resume_rollback_after_first_manifest_was_removed(self):
        self._interrupt_after_manifest()
        with mock.patch.object(tx.CdjSession, '_finish_journal', side_effect=SimulatedCrash), self.assertRaises(SimulatedCrash):
            self._fresh_recovery()
        self.assertFalse((self.target/tx.MANIFEST).exists())
        snapshot = self._device_snapshot()
        self.assertEqual(self._fresh_recovery(dry_run=True)['state'], 'executing')
        self.assertEqual(snapshot, self._device_snapshot())
        self._fresh_recovery()
        self.assert_old_generation()

    def _assert_manifest_dispute(self):
        snapshot = self._device_snapshot()
        for preview in (True, False):
            with self.assertRaisesRegex(ValueError, 'manifest.json'):
                self._fresh_recovery(dry_run=preview)
            self.assertEqual(snapshot, self._device_snapshot())

    def test_recovery_rejects_identical_manifest_substitute(self):
        self._interrupt_after_manifest()
        manifest = self.target/tx.MANIFEST
        replacement = self.target/'arrival'
        replacement.write_bytes(manifest.read_bytes())
        replacement.replace(manifest)
        self._assert_manifest_dispute()

    def test_recovery_requires_manifest_when_predecessor_existed(self):
        tx.commit(self.plan())
        self.put(self.candidate / DATABASE_FILES[0], b'changed catalog')
        self._interrupt_after_manifest()
        (self.target/tx.MANIFEST).unlink()
        self._assert_manifest_dispute()

    def test_recovery_requires_committed_manifest(self):
        with mock.patch.object(tx.CdjSession, '_finish_journal', side_effect=SimulatedCrash), self.assertRaises(SimulatedCrash):
            tx.commit(self.plan())
        (self.target/tx.MANIFEST).unlink()
        self._assert_manifest_dispute()

    def test_approved_manifest_substitution_stops_before_first_write(self):
        import os
        tx.commit(self.plan())
        self.put(self.candidate / DATABASE_FILES[0], b'changed catalog')
        plan = self.plan()
        self.assertTrue(plan.requires_commit)
        manifest = self.target / tx.MANIFEST
        other = self.target / 'replacement'
        other.write_bytes(manifest.read_bytes())
        before = manifest.stat()
        os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
        other.replace(manifest)
        snapshot = self._device_snapshot()
        with self.assertRaises(ValueError):
            tx.commit(plan)
        self.assertEqual(snapshot, self._device_snapshot())
        self.assertFalse(tx._receipt_path(self.root / 'receipts', self.volume,
                                          plan.manifest['generation']).exists())

    def _device_snapshot(self):
        return {path: (path.stat().st_ino, path.read_bytes() if path.is_file() else None)
                for path in self.target.rglob('*')}

    def test_legacy_journal_cannot_grant_custody_of_identical_arrivals(self):
        plan = self.plan()
        def interrupt(done, total, relative):
            if relative == DATABASE_FILES[0]:
                raise SimulatedCrash()
        with self.assertRaises(SimulatedCrash):
            tx.commit(plan, on_progress=interrupt)
        recovery = self.root / 'receipts'
        receipt = tx._receipt_path(recovery, self.volume, plan.manifest['generation'])
        pending = self.target / tx.JOURNAL
        old = tx.json.loads(pending.read_bytes())
        for field in ('originals', 'manifest_entity', 'reusable_entity'):
            del old[field]
        pending.write_bytes(tx._json(old))
        receipt.write_bytes(tx._json({k:v for k,v in old.items() if k != 'state'}))
        receipt.with_suffix('.claims').unlink()
        live = self.target / DATABASE_FILES[0]
        other = self.target / 'arrival'
        other.write_bytes(live.read_bytes())
        other.replace(live)
        self.put(self.target / tx.MANIFEST, tx._json(plan.manifest))
        snapshot = self._device_snapshot()
        proof = receipt.read_bytes()
        for preview in (True, False):
            with self.subTest(preview=preview):
                with self.assertRaises(ValueError):
                    tx.recover(self.session, recovery, dry_run=preview)
                self.assertEqual(snapshot, self._device_snapshot())
                self.assertEqual(receipt.read_bytes(), proof)

    def test_commit_publishes_both_libraries_and_manifest_last(self):
        plan = self.plan()
        phases = []
        real_write = tx.CdjSession.atomic_write
        def record(session, destination, data):
            phases.append(destination.relative_to(self.target).as_posix())
            return real_write(session,destination,data)
        with mock.patch.object(tx.CdjSession,'atomic_write',record):
            result = tx.commit(plan)
        self.assertEqual(result['volume_uuid'], self.volume)
        self.assertEqual(phases[-2:], [tx.MANIFEST,tx.JOURNAL])
        for path, raw in self.original.items():
            self.assertNotEqual((self.target/path).read_bytes(), raw)
            self.assertFalse((self.target/'.soundbox-cdj/transactions'/result['generation']/path).exists())
        self.assertFalse((self.target/tx.JOURNAL).exists())

    def test_partial_postcommit_retirement_is_saved_and_fresh_recovery_finishes_only_cleanup(self):
        removed = ('Contents/old-a.wav', 'Contents/old-b.wav')
        for path in removed:
            self.put(self.target/path, path.encode())
        plan = self.plan(removed_files=removed)
        actual = tx.CdjSession.unlink
        def refuse_second(session, path):
            if path.name == 'old-b.wav':
                raise OSError('device cleanup temporarily unavailable')
            return actual(session, path)
        with mock.patch.object(tx.CdjSession, 'unlink', refuse_second), \
                self.assertRaises(tx.CommittedCleanupPending) as caught:
            tx.commit(plan)
        self.assertIsInstance(caught.exception, RuntimeError)
        self.assertIs(caught.exception.manifest, plan.manifest)
        self.assertIn('Export saved', str(caught.exception))
        self.assertEqual((self.target/tx.MANIFEST).read_bytes(), tx._json(plan.manifest))
        backup = self.target/'.soundbox-cdj/transactions'/plan.manifest['generation']
        self.assertFalse((backup/removed[0]).exists())
        self.assertEqual((backup/removed[1]).read_bytes(), removed[1].encode())
        self.assertTrue((self.target/tx.JOURNAL).is_file())
        expected = {path: (self.target/path).read_bytes() for path in DATABASE_FILES}
        session = tx.CdjSession(self.target, [], token=self.token, volume_uuid=self.volume)
        tx.recover(session, self.root/'receipts')
        self.assertFalse((self.target/tx.JOURNAL).exists())
        self.assertTrue(all(not (backup/path).exists() and not (self.target/path).exists() for path in removed))
        self.assertEqual({path: (self.target/path).read_bytes() for path in DATABASE_FILES}, expected)
        self.assertEqual((self.target/tx.MANIFEST).read_bytes(), tx._json(plan.manifest))

    def test_committed_journal_unlink_refusal_is_saved_and_retry_keeps_new_generation(self):
        plan = self.plan()
        actual = tx.CdjSession.unlink
        def refuse_journal(session, path):
            if path == self.target/tx.JOURNAL:
                raise OSError('pending journal removal refused')
            return actual(session, path)
        with mock.patch.object(tx.CdjSession, 'unlink', refuse_journal), \
                self.assertRaises(tx.CommittedCleanupPending) as caught:
            tx.commit(plan)
        self.assertIn('journal removal refused', str(caught.exception))
        self.assertEqual((self.target/tx.MANIFEST).read_bytes(), tx._json(plan.manifest))
        self.assertTrue((self.target/tx.JOURNAL).is_file())
        expected = {path: (self.target/path).read_bytes() for path in DATABASE_FILES}
        tx.recover(self.session, self.root/'receipts')
        self.assertFalse((self.target/tx.JOURNAL).exists())
        self.assertEqual({path: (self.target/path).read_bytes() for path in DATABASE_FILES}, expected)

    def test_destination_flush_failure_leaves_recovery_to_a_fresh_session(self):
        import errno
        import os
        import stat
        for index, directory in ((1, False), (3, False), (3, True)):
            with self.subTest(index=index, directory=directory):
                plan = self.plan()
                original = tx.CdjSession.atomic_copy
                sync = os.fsync
                copies = []
                failed = []
                def copy(session, source, destination, **kwargs):
                    copies.append(destination)
                    if len(copies) != index:
                        return original(session, source, destination, **kwargs)
                    def interrupt(fd):
                        if stat.S_ISDIR(os.fstat(fd).st_mode) == directory:
                            failed.append(destination)
                            raise OSError(errno.EIO, 'USB flush failed')
                        return sync(fd)
                    with mock.patch.object(os, 'fsync', interrupt):
                        return original(session, source, destination, **kwargs)
                with mock.patch.object(tx.CdjSession, 'atomic_copy', copy), \
                        mock.patch.object(tx, 'recover', wraps=tx.recover) as recovery:
                    with self.assertRaises(OSError) as caught:
                        tx.commit(plan)
                self.assertEqual(len(failed), 1)
                self.assertEqual(caught.exception.errno, errno.EIO)
                recovery.assert_not_called()
                self.assertEqual(getattr(caught.exception, 'recovery_status', None), 'recovery required')
                self.assertTrue((self.target/tx.JOURNAL).exists())
                fresh = tx.CdjSession(self.target, [], token=self.token, volume_uuid=self.volume)
                self.assertEqual(tx.recover(fresh, self.root/'receipts', dry_run=True)['state'], 'executing')
                tx.recover(fresh, self.root/'receipts')
                self.assert_old_generation()

    def test_addition_failure_during_rollback_keeps_journal(self):
        from threading import Event
        from soundbox.device_staging import DestinationWriteError

        plan = self.plan()
        failed = Event()
        digest = tx._recovery_digest

        def interrupt(path):
            value = digest(path)
            if path.name == Path(plan.changes[-1].path).name and 'transactions' in path.parts:
                failed.set()
            return value

        def cancel(*_):
            raise tx.OperationCancelled('cancel after first copy')

        with mock.patch.object(tx, '_recovery_digest', side_effect=interrupt), \
                self.assertRaises(DestinationWriteError):
            tx.commit(plan, on_progress=cancel, destination_failed=failed.is_set)
        self.assertTrue(failed.is_set())
        self.assertTrue((self.target / tx.JOURNAL).is_file())
        self.assertFalse((self.target / '.soundbox-cdj/reusable.json').exists())
        self.assertTrue(tx._receipt_path(plan.recovery_root, self.volume, plan.manifest['generation']).is_file())

    def test_held_source_read_cannot_write_after_addition_failure(self):
        import io
        from threading import Event
        from soundbox.device_staging import DestinationWriteError

        failed = Event()
        session = tx.CdjSession(self.target, [], token=self.token, volume_uuid=self.volume,
                                destination_failed=failed.is_set)

        source = io.BytesIO(b'late bytes')
        original = source.read

        def finish_read(size):
            failed.set()
            return original(size)

        source.read = finish_read
        with self.assertRaises(DestinationWriteError):
            session._publish(source, self.target / 'late.bin')
        stage, = self.target.glob('*.sbpart')
        self.assertEqual(stage.stat().st_size, 0)

    def test_addition_failure_during_backup_flush_retains_journal(self):
        from threading import Event

        plan = self.plan()
        failed = Event()
        flush = tx.CdjSession._flush_directory
        calls = []

        def interrupt(fd):
            flush(fd)
            if any(not (self.target / path).exists() for path in self.original):
                calls.append(fd)
                failed.set()

        with mock.patch.object(tx.CdjSession, '_flush_directory', staticmethod(interrupt)), \
                self.assertRaises(tx.DestinationWriteError) as caught:
            tx.commit(plan, destination_failed=failed.is_set)
        self.assertEqual(len(calls), 1)
        self.assertEqual(caught.exception.recovery_status, 'recovery required')
        self.assertTrue((self.target / tx.JOURNAL).is_file())

    def test_addition_failure_during_copy_preserves_stage(self):
        from threading import Event

        plan = self.plan()
        failed = Event()
        check = tx._check_cancel

        def interrupt(should_cancel=lambda:False, message='CDJ operation cancelled'):
            if message == 'CDJ publication cancelled' and (self.target / tx.JOURNAL).exists():
                failed.set()
                raise tx.OperationCancelled('addition failed')
            check(should_cancel, message)

        with mock.patch.object(tx, '_check_cancel', side_effect=interrupt), \
                self.assertRaises(tx.OperationCancelled):
            tx.commit(plan, destination_failed=failed.is_set)
        self.assertTrue(failed.is_set())
        self.assertTrue((self.target / tx.JOURNAL).is_file())
        self.assertEqual(len(list(self.target.rglob('*.sbpart'))), 1)

    def test_candidate_read_eio_still_recovers_on_healthy_destination(self):
        import errno
        plan = self.plan()
        original = tx.CdjSession.atomic_copy
        def copy(session, source, destination, **kwargs):
            if destination.name == Path(DATABASE_FILES[0]).name:
                raise OSError(errno.EIO, 'candidate unavailable')
            return original(session, source, destination, **kwargs)
        with mock.patch.object(tx.CdjSession, 'atomic_copy', copy):
            with self.assertRaisesRegex(OSError, 'candidate unavailable'):
                tx.commit(plan)
        self.assert_old_generation(reusable=True)

    def test_catalog_readback_eio_preserves_pending_generation(self):
        import errno
        plan = self.plan()
        with mock.patch.object(tx, '_verify_published', side_effect=OSError(errno.EIO, 'unreadable')):
            with self.assertRaises(OSError) as caught:
                tx.commit(plan)
        self.assertEqual(getattr(caught.exception, 'recovery_status', None), 'recovery required')
        self.assertFalse((self.target/tx.MANIFEST).exists())
        self.assertTrue((self.target/tx.JOURNAL).exists())
        tx.recover(self.session, self.root/'receipts')
        self.assert_old_generation()

    def test_lost_commit_directory_flush_reconciles_actual_journal_decision(self):
        import errno
        plan = self.plan()
        flush = tx.CdjSession._flush_directory
        def interrupt(fd):
            journal = self.target/tx.JOURNAL
            if journal.exists() and b'"committed"' in journal.read_bytes():
                raise OSError(errno.EIO, 'lost directory flush')
            flush(fd)
        with mock.patch.object(tx.CdjSession, '_flush_directory', staticmethod(interrupt)):
            with self.assertRaises(OSError) as caught:
                tx.commit(plan)
        self.assertEqual(getattr(caught.exception, 'recovery_status', None), 'recovery required')
        fresh = tx.CdjSession(self.target, [], token=self.token, volume_uuid=self.volume)
        self.assertEqual(tx.recover(fresh, self.root/'receipts', dry_run=True)['state'], 'committed')
        tx.recover(fresh, self.root/'receipts')
        self.assertFalse((self.target/tx.JOURNAL).exists())
        for path in DATABASE_FILES:
            self.assertEqual((self.target/path).read_bytes(), (self.candidate/path).read_bytes())

    def test_mid_copy_failure_restores_entire_original_set(self):
        plan = self.plan()
        actual = tx.CdjSession.atomic_copy
        calls = []
        def fail(session, source, destination, **kwargs):
            calls.append(destination)
            if len(calls)==3:
                raise OSError('injected device copy failure')
            return actual(session,source,destination,**kwargs)
        with mock.patch.object(tx.CdjSession,'atomic_copy',fail):
            with self.assertRaisesRegex(OSError,'injected'):
                tx.commit(plan)
        self.assert_old_generation(reusable=True)
        retry=self.plan()
        self.assertNotIn('Contents/Artist/track.wav',[c.path for c in retry.changes])
        self.assertTrue(retry.manifest['files']['Contents/Artist/track.wav']['owned'])

    def test_cancel_before_publication_makes_no_journal_or_recovery_directory(self):
        plan = self.plan()
        with self.assertRaisesRegex(RuntimeError,'cancelled'):
            tx.commit(plan,should_cancel=lambda:True)
        self.assert_old_generation()
        self.assertFalse((self.target/'.soundbox-cdj').exists())

    def test_cancel_after_one_published_file_restores_originals(self):
        plan = self.plan()
        cancelled = []
        with self.assertRaisesRegex(RuntimeError,'cancelled'):
            tx.commit(plan,should_cancel=lambda:bool(cancelled),on_progress=lambda *_:cancelled.append(True))
        self.assert_old_generation(reusable=True)

    def _interrupt_retry(self):
        first = 'Contents/Artist/track.wav'
        second = 'Contents/Artist/next.wav'
        recovery = self.root / 'receipts'
        with self.assertRaises(SimulatedCrash):
            tx.commit(self.plan(), on_progress=mock.Mock(side_effect=SimulatedCrash))
        tx.recover(self.session, recovery, retain_new=True)
        self.put(self.candidate / second, b'next audio')
        retry = self.plan()
        self.assertTrue(retry.manifest['files'][first]['owned'])
        self.assertNotIn(first, [entry.path for entry in retry.changes])
        with self.assertRaises(SimulatedCrash):
            tx.commit(retry, on_progress=mock.Mock(side_effect=SimulatedCrash))
        self.assertEqual((self.target / second).read_bytes(), b'next audio')
        return first, second, recovery

    def test_repeated_recovery_keeps_previous_and_new_landed_assets(self):
        first, second, recovery = self._interrupt_retry()
        tx.recover(self.session, recovery, retain_new=True)
        proof = tx.reusable_proof(self.session, recovery)
        self.assertEqual(set(proof['files']), {first, second})
        self.assertEqual(set(proof['observations']), {first, second})
        retry = self.plan()
        for name in (first, second):
            self.assertTrue(retry.manifest['files'][name]['owned'])
            self.assertNotIn(name, [entry.path for entry in retry.changes])

    def test_repeated_recovery_requires_matching_local_proof(self):
        first, second, recovery = self._interrupt_retry()
        prior = tx.reusable_proof(self.session, recovery)
        local = tx._receipt_path(recovery, self.volume, prior['generation']).with_suffix('.reusable.json')
        local.unlink()
        tx.recover(self.session, recovery, retain_new=True)
        self.assertEqual(set(tx.reusable_proof(self.session, recovery)['files']), {second})
        self.assertFalse(self.plan().manifest['files'][first]['owned'])

    def test_repeated_recovery_requires_matching_predecessor(self):
        first, second, recovery = self._interrupt_retry()
        prior = tx.reusable_proof(self.session, recovery)
        local = tx._receipt_path(recovery, self.volume, prior['generation']).with_suffix('.reusable.json')
        stale = tx._json({**prior, 'old_manifest': 'different'})
        local.write_bytes(stale)
        (self.target / '.soundbox-cdj/reusable.json').write_bytes(stale)
        tx.recover(self.session, recovery, retain_new=True)
        self.assertEqual(set(tx.reusable_proof(self.session, recovery)['files']), {second})
        self.assertFalse(self.plan().manifest['files'][first]['owned'])

    def test_repeated_recovery_does_not_carry_missing_asset(self):
        first, second, recovery = self._interrupt_retry()
        (self.target / first).unlink()
        tx.recover(self.session, recovery, retain_new=True)
        self.assertEqual(set(tx.reusable_proof(self.session, recovery)['files']), {second})
        self.assertFalse((self.target / first).exists())

    def test_repeated_recovery_does_not_adopt_changed_same_size_bytes(self):
        first, second, recovery = self._interrupt_retry()
        path = self.target / first
        raw = b'x' * path.stat().st_size
        path.write_bytes(raw)
        tx.recover(self.session, recovery, retain_new=True)
        self.assertEqual(set(tx.reusable_proof(self.session, recovery)['files']), {second})
        self.assertEqual(path.read_bytes(), raw)
        with self.assertRaisesRegex(ValueError, 'Unowned CDJ file conflicts'):
            self.plan()

    def test_repeated_recovery_rejects_name_swap_after_descriptor_read(self):
        import os
        first, second, recovery = self._interrupt_retry()
        path = self.target / first
        original = os.read
        replaced = []

        def read(fd, count):
            block = original(fd, count)
            if not block and not replaced and os.path.samestat(os.fstat(fd), path.stat()):
                substitute = self.target / 'substitute'
                substitute.write_bytes(path.read_bytes())
                substitute.replace(path)
                replaced.append(path.stat().st_ino)
            return block

        with mock.patch.object(os, 'read', read):
            tx.recover(self.session, recovery, retain_new=True)
        self.assertEqual(replaced, [path.stat().st_ino])
        self.assertEqual(set(tx.reusable_proof(self.session, recovery)['files']), {second})
        self.assertFalse(self.plan().manifest['files'][first]['owned'])

    def test_repeated_recovery_read_error_preserves_journal_and_prior_proof(self):
        import errno
        first, second, recovery = self._interrupt_retry()
        journal = self.target / tx.JOURNAL
        proof = self.target / '.soundbox-cdj/reusable.json'
        before = journal.read_bytes(), proof.read_bytes()
        original = tx._verify_published

        def fail(session, relative, expected):
            if relative == first:
                raise OSError(errno.EIO, 'lost retained asset')
            return original(session, relative, expected)

        with mock.patch.object(tx, '_verify_published', fail), self.assertRaises(OSError) as fault:
            tx.recover(self.session, recovery, retain_new=True)
        self.assertTrue(tx.destination_write_failed(fault.exception))
        self.assertEqual((journal.read_bytes(), proof.read_bytes()), before)
        tx.recover(self.session, recovery, retain_new=True)
        self.assertEqual(set(tx.reusable_proof(self.session, recovery)['files']), {first, second})

    def test_recovery_stat_failure_cannot_be_treated_as_absent_media(self):
        import errno
        plan = self.plan()
        with self.assertRaises(SimulatedCrash):
            tx.commit(plan, on_progress=mock.Mock(side_effect=SimulatedCrash))
        media = self.target / 'Contents/Artist/track.wav'
        self.assertTrue(media.is_file())
        journal = self.target / tx.JOURNAL
        before = journal.read_bytes()
        real_stat = Path.lstat
        def stat(path, **kwargs):
            nonlocal observations
            if path == media:
                observations += 1
                if observations == fail_at:
                    raise OSError(errno.EIO, 'media status unavailable')
            return real_stat(path, **kwargs)
        # Guard traversal and subsequent recovery digest admission.
        for fail_at in (2, 1):
            observations = 0
            with mock.patch.object(Path, "lstat", stat), self.assertRaises(OSError) as fault:
                tx.recover(self.session, self.root / 'receipts')
            self.assertTrue(tx.destination_write_failed(fault.exception))
            self.assertEqual(journal.read_bytes(), before)
            self.assertEqual(media.read_bytes(), b'captured audio')
        tx.recover(self.session, self.root / 'receipts')
        self.assert_old_generation()

    def test_local_receipt_io_failure_does_not_suspend_usb(self):
        import errno
        plan = self.plan()
        with self.assertRaises(SimulatedCrash):
            tx.commit(plan, on_progress=mock.Mock(side_effect=SimulatedCrash))
        with mock.patch.object(Path, 'read_bytes', side_effect=OSError(errno.EIO, 'local receipt')), self.assertRaises(OSError) as fault:
            tx.recover(self.session, self.root / 'receipts')
        self.assertFalse(tx.destination_write_failed(fault.exception))
        self.assertTrue((self.target / tx.JOURNAL).exists())

    def test_crash_recovery_uses_local_receipt_and_restores_previous_generation(self):
        plan = self.plan()
        with self.assertRaises(SimulatedCrash):
            tx.commit(plan,on_progress=lambda *_:(_ for _ in ()).throw(SimulatedCrash()))
        self.assertTrue((self.target/tx.JOURNAL).exists())
        tx.recover(self.session,self.root/'receipts')
        self.assert_old_generation()

    def test_unmatched_local_recovery_authority_never_mutates_usb(self):
        plan = self.plan()
        with self.assertRaises(SimulatedCrash):
            tx.commit(plan,on_progress=lambda *_:(_ for _ in ()).throw(SimulatedCrash()))
        before = {p.relative_to(self.target).as_posix():p.read_bytes() for p in self.target.rglob('*') if p.is_file()}
        with self.assertRaises(OSError):
            tx.recover(self.session,self.root/'unrelated-receipts')
        self.assertEqual(before,{p.relative_to(self.target).as_posix():p.read_bytes() for p in self.target.rglob('*') if p.is_file()})
        tx.recover(self.session,self.root/'receipts')
        self.assert_old_generation()

    def test_changed_target_or_candidate_expires_confirmation_before_any_write(self):
        plan = self.plan()
        self.put(self.candidate/DATABASE_FILES[0],b'changed candidate')
        with self.assertRaisesRegex(ValueError,'Candidate changed'):
            tx.commit(plan)
        self.assert_old_generation()
        plan = self.plan()
        self.put(self.target/DATABASE_FILES[1],b'outside edit')
        with self.assertRaisesRegex(ValueError,'USB changed'):
            tx.commit(plan)
        self.assertFalse((self.target/tx.JOURNAL).exists())

    def test_unowned_media_conflict_is_refused_without_replacement(self):
        self.put(self.target/'Contents/Artist/track.wav',b'unowned recording')
        with self.assertRaisesRegex(ValueError,'Unowned CDJ file'):
            self.plan()
        self.assertEqual((self.target/'Contents/Artist/track.wav').read_bytes(), b'unowned recording')

    def test_identical_preexisting_media_is_referenced_without_ownership(self):
        self.put(self.target/'Contents/Artist/track.wav',b'captured audio')
        plan = self.plan()
        self.assertFalse(plan.manifest['files']['Contents/Artist/track.wav']['owned'])
        self.assertNotIn('Contents/Artist/track.wav',[c.path for c in plan.changes])

    def test_previously_referenced_unowned_media_cannot_be_overwritten(self):
        self.put(self.target/'Contents/Artist/track.wav',b'captured audio')
        first=self.plan();tx.commit(first)
        self.put(self.candidate/'Contents/Artist/track.wav',b'new source bytes')
        with self.assertRaisesRegex(ValueError,'Unowned CDJ file'):
            self.plan()
        self.assertEqual((self.target/'Contents/Artist/track.wav').read_bytes(),b'captured audio')

    def test_symlinks_fat_aliases_bad_mounts_and_source_overlap_are_refused(self):
        with self.assertRaises(ValueError):
            tx.CdjSession(self.target,[],token=self.token+1,volume_uuid=self.volume)
        with self.assertRaises(RuntimeError):
            tx.CdjSession(self.target,[self.target/'source.wav'],token=self.token,volume_uuid=self.volume)
        (self.target/'redirect').symlink_to(self.root)
        with self.assertRaises((ValueError,RuntimeError)):
            self.session.guard(self.target/'redirect/outside')
        (self.target/'PIONEER').rename(self.target/'pioneer')
        with self.assertRaises(ValueError):
            self.session.guard(self.target/DATABASE_FILES[0])

    def test_ipod_rockbox_and_hidden_libraries_are_not_cdj_targets(self):
        for marker in ('iPod_Control','.rockbox','.PIONEER'):
            with self.subTest(marker=marker):
                (self.target/marker).mkdir()
                with self.assertRaises(ValueError):
                    tx.CdjSession(self.target,[],token=self.token,volume_uuid=self.volume)
                (self.target/marker).rmdir()

    def test_settings_only_plan_retains_managed_media_without_reading_it(self):
        first = self.plan()
        tx.commit(first)
        (self.candidate/'Contents/Artist/track.wav').unlink()
        self.put(self.candidate/DATABASE_FILES[0],b'settings edit')
        with mock.patch.object(tx,'_hash_file',wraps=tx._hash_file) as hashes:
            settings = self.plan(settings_only=True)
        self.assertTrue(settings.manifest['files']['Contents/Artist/track.wav']['owned'])
        self.assertFalse(any(c.new_sha256 is None for c in settings.changes))
        self.assertNotIn(self.target/'Contents/Artist/track.wav',[c.args[0] for c in hashes.call_args_list])

    def test_unreconciled_sqlite_companions_block_publication_before_writes(self):
        plan = self.plan()
        sidecar = self.target/(DATABASE_FILES[2]+'-wal')
        self.put(sidecar,b'foreign native transaction')
        with self.assertRaisesRegex(ValueError,'unreconciled SQLite'):
            tx.commit(plan)
        self.assert_old_generation()
        self.assertEqual(sidecar.read_bytes(),b'foreign native transaction')

    def test_read_session_rejects_oversize_and_internal_redirects(self):
        reader = CdjReadSession(self.target,self.token)
        self.addCleanup(reader.close)
        with self.assertRaises(ValueError):
            reader.read(DATABASE_FILES[0],limit=4)
        (self.target/'alias').symlink_to(self.target/'PIONEER',target_is_directory=True)
        with self.assertRaises(OSError):
            reader.read('alias/rekordbox/export.pdb')


class CdjDisplayCodecTests(unittest.TestCase):
    def test_explicit_new_usb_profile_is_self_contained(self):
        raw = default_display()
        self.assertEqual(display_values(raw),dict(waveform_color='RGB',waveform_position='LEFT',
            overview_waveform='Half Waveform',key_format='Alphanumeric'))

    def test_each_display_edit_changes_only_its_byte_and_checksum(self):
        from soundbox.cdj_usb import DISPLAY_FIELDS
        raw = default_display()
        for key,(offset,options) in DISPLAY_FIELDS.items():
            for label,value in options:
                with self.subTest(field=key,value=label):
                    edited = patch_display(raw,{key:label})
                    self.assertEqual(display_values(edited)[key],label)
                    self.assertEqual(edited[offset],value)
                    self.assertEqual(int.from_bytes(edited[136:138],'little'),binascii.crc_hqx(edited[104:136],0))
                    self.assertEqual([b for i,b in enumerate(edited) if i not in (offset,136,137)],
                                     [b for i,b in enumerate(raw) if i not in (offset,136,137)])

    def test_unknown_choices_and_checksum_fail_closed(self):
        raw = bytearray(default_display())
        raw[114] = 0xFE
        raw[136:138] = binascii.crc_hqx(raw[104:136],0).to_bytes(2,'little')
        self.assertEqual(display_values(raw)['waveform_color'],'Unsupported')
        with self.assertRaises(ValueError):
            patch_display(raw,{'waveform_color':'RGB'})
        other = patch_display(raw,{'waveform_position':'CENTER'})
        self.assertEqual(other[114],0xFE)
        raw[114] = 1
        with self.assertRaises(ValueError):
            patch_display(raw,{'waveform_position':'CENTER'})

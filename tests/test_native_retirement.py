"""Generated private operation evidence, never an installed library."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from tests.support.native_retention import unreadable_evidence
from unittest.mock import patch

from soundbox import native_retirement as retirement
from soundbox.rekordbox_write import RecoveryRequired


class NativeRetirement(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.archive = self.root / 'playlist-op'
        self.payloads = {'before.db': b'before', 'result.json': b'after'}
        self.expected = {name: hashlib.sha256(data).hexdigest() for name, data in self.payloads.items()}

    def test_unreadable_journal_and_grid_are_never_absent(self):
        from soundbox.rekordbox_write import _guard_grid_recovery, _inactive_journal_proof
        for name, check in (
            ('grid-transaction', lambda: _guard_grid_recovery(self.root, self.root / 'transaction.json')),
            ('master.db-journal', lambda: _inactive_journal_proof(self.root / 'master.db')),
        ):
            with self.subTest(name=name), unreadable_evidence(self.root / name):
                with self.assertRaisesRegex(OSError, 'unreadable recovery evidence'):
                    check()

    def populate(self):
        for name, data in self.payloads.items():
            (self.archive / name).write_bytes(data)

    def prepare(self):
        retirement.create_archive(self.archive, 'op')
        self.populate()
        return retirement.seal_archive(self.archive, 'op', self.expected)

    def snapshot(self):
        return {p.name: (p.lstat().st_ino, p.read_bytes()) for p in self.archive.iterdir()}

    def test_external_retirement_marker_blocks_preparation_and_seal(self):
        retirement.create_archive(self.archive, 'op')
        self.populate()
        marker = self.root / 'playlist-op.retiring'
        marker.write_bytes(b'other recovery')
        before = self.snapshot()
        with self.assertRaises(RecoveryRequired):
            retirement.require_unsealed(self.archive, 'op')
        with self.assertRaises(RecoveryRequired):
            retirement.seal_archive(self.archive, 'op', self.expected)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(marker.read_bytes(), b'other recovery')

    def test_legacy_never_enrolled(self):
        self.archive.mkdir(mode=0o700)
        self.populate()
        before = self.snapshot()
        with self.assertRaises(FileExistsError):
            retirement.create_archive(self.archive, 'op')
        self.assertIsNone(retirement.seal_archive(self.archive, 'op', self.expected))
        with self.assertRaises(RecoveryRequired):
            retirement.retire_archive(self.archive, 'op', '0' * 64)
        self.assertEqual(before, self.snapshot())

    def test_wrong_proof_never_changes_evidence(self):
        seal = self.prepare()
        self.assertEqual(seal, retirement.seal_archive(self.archive, 'op', self.expected))
        before = self.snapshot()
        for op, proof in [('op', '0' * 64), ('other', seal), ('op', None)]:
            with self.assertRaises(RecoveryRequired):
                retirement.retire_archive(self.archive, op, proof)
            self.assertEqual(before, self.snapshot())

    def test_replacement_or_unknown_file_blocks_whole_cleanup(self):
        for change in ('extra', 'identical', 'changed', 'hardlink', 'symlink', 'missing'):
            with self.subTest(change=change):
                self.archive = self.root / change
                seal = self.prepare()
                path = self.archive / 'result.json'
                other = self.root / (change + '.other')
                other.write_bytes(path.read_bytes())
                if change == 'identical':
                    other.replace(path)
                elif change == 'hardlink':
                    (self.root / 'alias').hardlink_to(path)
                elif change == 'changed':
                    path.write_bytes(b'other')
                elif change == 'extra':
                    (self.archive / 'unexpected').write_bytes(b'keep')
                else:
                    path.unlink()
                    if change == 'symlink':
                        path.symlink_to(other)
                before = self.snapshot()
                with self.assertRaises(RecoveryRequired):
                    retirement.retire_archive(self.archive, 'op', seal)
                self.assertEqual(before, self.snapshot())

    def test_resume_only_after_authorized_start(self):
        seal = self.prepare()
        unlink = os.unlink

        def stop(name, **kwargs):
            if name == 'result.json':
                raise OSError('interrupted')
            unlink(name, **kwargs)

        with patch.object(os, 'unlink', stop), self.assertRaisesRegex(OSError, 'interrupted'):
            retirement.retire_archive(self.archive, 'op', seal)
        self.assertFalse((self.archive / 'before.db').exists())
        self.assertTrue((self.archive / 'result.json').exists())
        retirement.retire_archive(self.archive, 'op', seal)
        retirement.retire_archive(self.archive, 'op', seal)
        self.assertEqual([], list(self.root.iterdir()))

    def test_restart_before_or_after_rmdir(self):
        for after in (True, False):
            with self.subTest(after=after):
                seal = self.prepare()
                remove = os.rmdir

                def stop(name, **kwargs):
                    if after:
                        remove(name, **kwargs)
                    raise OSError('interrupted')

                with patch.object(os, 'rmdir', stop), self.assertRaisesRegex(OSError, 'interrupted'):
                    retirement.retire_archive(self.archive, 'op', seal)
                self.assertEqual(self.archive.exists(), not after)
                retirement.retire_archive(self.archive, 'op', seal)
                self.assertEqual([], list(self.root.iterdir()))

    def test_missing_parent_or_replaced_directory(self):
        seal = self.prepare()
        other = self.root / 'other'
        with self.assertRaises(OSError):
            retirement.retire_archive(other / self.archive.name, 'op', seal)
        self.archive.rename(other)
        self.archive.mkdir(mode=0o700)
        for item in other.iterdir():
            item.rename(self.archive / item.name)
        before = self.snapshot()
        with self.assertRaises(RecoveryRequired):
            retirement.retire_archive(self.archive, 'op', seal)
        self.assertEqual(before, self.snapshot())

    def test_group_preflight_refuses_receipt_or_changed_second_archive(self):
        seal = self.prepare()
        before = self.snapshot()
        with self.assertRaises(RecoveryRequired):
            retirement.prepare_retirement(self.archive, 'op', seal, receipt_sha256='f' * 64)
        first = retirement.prepare_retirement(self.archive, 'op', seal,
                                              receipt_sha256=self.expected['result.json'])
        original = self.archive
        self.archive = self.root / 'second'
        second = retirement.prepare_retirement(self.archive, 'op', self.prepare())
        (self.archive / 'before.db').write_bytes(b'edited')
        with self.assertRaises(RecoveryRequired):
            retirement.retire_prepared(first, second)
        self.assertEqual((self.archive / 'before.db').read_bytes(), b'edited')
        self.archive = original
        self.assertEqual(self.snapshot(), before)

    def test_plan_outlives_payloads_and_their_directory_sync(self):
        self.payloads['plan.json'] = b'proof'
        self.expected['plan.json'] = hashlib.sha256(b'proof').hexdigest()
        seal = self.prepare()
        sync = os.fsync

        def stop(fd):
            if (os.fstat(fd).st_ino == self.archive.stat().st_ino
                    and not (self.archive / 'result.json').exists()):
                raise OSError('payload sync failed')
            sync(fd)

        def prepare():
            return retirement.prepare_retirement(self.archive, 'op', seal, proof_last='plan.json')

        with patch.object(os, 'fsync', stop), self.assertRaisesRegex(OSError, 'payload sync failed'):
            retirement.retire_prepared(prepare())
        self.assertEqual(set(self.snapshot()), {'plan.json'})
        retirement.retire_prepared(prepare())
        self.assertEqual([], list(self.root.iterdir()))

    def test_interrupted_retirement_missing_required_proof_preserves_payloads(self):
        seal = self.prepare()
        (self.archive / '.sealed').rename(self.root / 'playlist-op.retiring')
        (self.archive / 'result.json').unlink()
        before = self.snapshot()
        with self.assertRaises(RecoveryRequired):
            retirement.prepare_retirement(self.archive, 'op', seal, proof_last='result.json')
        self.assertEqual(self.snapshot(), before)

    def test_verified_snapshot_expires_on_source_or_sidecar_change(self):
        from types import SimpleNamespace
        from tests.support.native_library import source_fixture

        source_fixture(self.root / 'source')
        source = self.root / 'source/master.db'
        info = source.stat()
        ack = SimpleNamespace(source=str(source), source_file_id=(info.st_dev, info.st_ino),
                              library_id='123')

        def check(conn):
            path = Path(conn.execute('PRAGMA database_list').fetchone()[2])
            self.assertFalse(path.samefile(source))

        recheck = retirement.verify_native_rows(ack, check)
        recheck()
        for suffix in ('-wal', '-journal'):
            sidecar = source.with_name(source.name + suffix)
            sidecar.write_bytes(b'unexpected')
            with self.assertRaises(RecoveryRequired):
                recheck()
            sidecar.unlink()
        os.utime(source, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
        with self.assertRaises(RecoveryRequired):
            recheck()

    def test_result_stays_until_resources_are_durably_gone(self):
        for name in ('plan.json', 'xml-recovery.json'):
            self.payloads[name] = name.encode()
            self.expected[name] = hashlib.sha256(self.payloads[name]).hexdigest()
        seal = self.prepare()
        unlink = os.unlink

        def stop(name, **kwargs):
            if name == 'xml-recovery.json':
                raise OSError('resource removal failed')
            unlink(name, **kwargs)

        def prepare():
            return retirement.prepare_retirement(self.archive, 'op', seal, proof_last='plan.json',
                                                  receipt_sha256=self.expected['result.json'])

        with patch.object(os, 'unlink', stop), self.assertRaisesRegex(OSError, 'resource removal failed'):
            retirement.retire_prepared(prepare())
        self.assertEqual(set(self.snapshot()), {'plan.json', 'result.json', 'xml-recovery.json'})
        (self.archive / 'result.json').unlink()
        with self.assertRaises(RecoveryRequired):
            prepare()

    def test_large_resource_inventory_can_resume_retirement(self):
        digest = hashlib.sha256(b'').hexdigest()
        for index in range(10_000):
            name = f'resource-{index}'
            self.payloads[name] = b''
            self.expected[name] = digest
        seal = self.prepare()
        self.assertGreater((self.archive / '.sealed').stat().st_size, 1024 * 1024)
        prepared = retirement.prepare_retirement(self.archive, 'op', seal)
        self.assertEqual(set(prepared.epochs), set(self.expected))
        with patch.object(os, 'unlink', side_effect=OSError('interrupted payload cleanup')):
            with self.assertRaisesRegex(OSError, 'interrupted payload cleanup'):
                retirement.retire_prepared(prepared)
        resumed = retirement.prepare_retirement(self.archive, 'op', seal)
        self.assertTrue(resumed.resuming)
        self.assertEqual(resumed.epochs, prepared.epochs)
        retirement.retire_prepared(resumed)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_seal_limit_matches_before_and_after_publication(self):
        retirement.create_archive(self.archive, 'op')
        self.populate()
        owner = self.snapshot()
        with patch.object(retirement, '_MAX_SEAL_BYTES', len(owner['.sealed'][1])):
            with self.assertRaises(RecoveryRequired):
                retirement.seal_archive(self.archive, 'op', self.expected)
            self.assertEqual(self.snapshot(), owner)
        seal = retirement.seal_archive(self.archive, 'op', self.expected)
        size = (self.archive / '.sealed').stat().st_size
        with patch.object(retirement, '_MAX_SEAL_BYTES', size - 1):
            with self.assertRaises(RecoveryRequired):
                retirement.prepare_retirement(self.archive, 'op', seal)
        with patch.object(retirement, '_MAX_SEAL_BYTES', size):
            self.assertEqual(retirement.seal_archive(self.archive, 'op', self.expected), seal)
            retirement.retire_archive(self.archive, 'op', seal)
        self.assertEqual(list(self.root.iterdir()), [])

"""Explicit P02 recovery audit; final-restore preservation oracles remain red.

Run from the checkout:
    PYTHONPATH=. .venv/bin/python -m unittest research.cdj_export.recovery_arrival_probe -v

This probe is outside release discovery. It exercises real generated CDJ plans,
commits and recovery in automatically retired local TemporaryDirectories only.
It does not mount, replay a device, inspect a real library or authorize a write.
CDJ recovery is recorded under GAP-001 in the existing historical write ledger;
P02 names this separate final backup-restoration interval.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import uuid

from soundbox import cdj_transaction as transaction
from soundbox.cdj_usb import DATABASE_FILES


class InterruptedGeneratedCommit(BaseException):
    """Stop generated publication without invoking its ordinary rollback."""


class CdjRecoveryArrivalProbe(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory(prefix='soundbox-cdj-recovery-arrival-')
        self.addCleanup(area.cleanup)
        self.root = Path(area.name).resolve()
        self.target = self.root / 'USB'
        self.target.mkdir()
        self.candidate = self.root / 'candidate'
        self.candidate.mkdir()
        self.receipts = self.root / 'receipts'
        self.volume = str(uuid.uuid4())
        self.media = 'Contents/generated/song.wav'
        self.old_files = {path: b'owned old generation: ' + path.encode()
                          for path in (*DATABASE_FILES, self.media)}
        for relative, raw in self.old_files.items():
            self.put(self.candidate / relative, raw)
        self.old_plan = self.plan()
        transaction.commit(self.old_plan)
        self.old_manifest = (self.target / transaction.MANIFEST).read_bytes()
        self.new_files = {path: raw + b' / next generation' for path, raw in self.old_files.items()}
        for relative, raw in self.new_files.items():
            self.put(self.candidate / relative, raw)

    @staticmethod
    def put(path, raw):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)

    def session(self):
        return transaction.CdjSession(self.target, [], token=self.target.stat().st_dev,
                                      volume_uuid=self.volume)

    def plan(self):
        return transaction.make_plan(self.session(), self.candidate,
            selection=[{'key': 'generated-recovery'}], db_id=17,
            view={'tracks': 1, 'playlists': [{'folder': False}]}, recovery_root=self.receipts)

    def interrupt(self, *, after_copy=False):
        plan = self.plan()
        actual = transaction.CdjSession.atomic_copy

        def stop(session, source, destination, **kwargs):
            if destination == self.target / self.media:
                if after_copy:
                    actual(session, source, destination, **kwargs)
                raise InterruptedGeneratedCommit()
            return actual(session, source, destination, **kwargs)

        with mock.patch.object(transaction.CdjSession, 'atomic_copy', stop):
            with self.assertRaises(InterruptedGeneratedCommit):
                transaction.commit(plan)
        backup = self.target / '.soundbox-cdj/transactions' / plan.manifest['generation'] / self.media
        self.assertEqual(backup.read_bytes(), self.old_files[self.media])
        live = self.target / self.media
        self.assertEqual(live.read_bytes() if live.exists() else None,
                         self.new_files[self.media] if after_copy else None)
        self.assertEqual((self.target / transaction.MANIFEST).read_bytes(), self.old_manifest)
        self.assertTrue((self.target / transaction.JOURNAL).is_file())
        return plan, backup

    @staticmethod
    def snapshot(root):
        return {path.relative_to(root).as_posix():
                ((path.stat().st_dev, path.stat().st_ino), path.read_bytes())
                for path in root.rglob('*') if path.is_file()}

    def receipt(self, plan):
        return self.receipts / self.volume / (plan.manifest['generation'] + '.json')

    @contextmanager
    def arrival_at_backup_restore(self, backup, *, replace_candidate=False):
        """Inject only at the final rename syscall with both parents pinned."""
        destination = self.target / self.media
        source_parent = backup.parent.stat()
        target_parent = destination.parent.stat()
        original_replace = os.replace
        arrivals = []
        payload = b'foreign recovery arrival: exact bytes and entity must survive'

        def replace(source, target, *, src_dir_fd=None, dst_dir_fd=None):
            matching = (not arrivals and src_dir_fd is not None and dst_dir_fd is not None
                        and os.fsdecode(source) == backup.name
                        and os.fsdecode(target) == destination.name)
            if matching:
                source_info = os.fstat(src_dir_fd)
                target_info = os.fstat(dst_dir_fd)
                matching = ((source_info.st_dev, source_info.st_ino)
                            == (source_parent.st_dev, source_parent.st_ino)
                            and (target_info.st_dev, target_info.st_ino)
                            == (target_parent.st_dev, target_parent.st_ino))
            if matching:
                if replace_candidate:
                    # A concurrent writer replaces our published candidate with
                    # its own exclusively created entity, then recovery races it.
                    arriving = destination.with_name('foreign-arriving.wav')
                    with arriving.open('xb') as stream:
                        stream.write(payload)
                    original_replace(arriving, destination)
                else:
                    with destination.open('xb') as stream:
                        stream.write(payload)
                info = destination.stat()
                arrivals.append((info.st_dev, info.st_ino))
            return original_replace(source, target, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

        with mock.patch.object(transaction.os, 'replace', replace):
            yield arrivals, payload

    def assert_conflict_evidence(self, plan, backup, journal, receipt):
        self.assertEqual(backup.read_bytes(), self.old_files[self.media])
        self.assertEqual((self.target / transaction.JOURNAL).read_bytes(), journal)
        self.assertEqual(self.receipt(plan).read_bytes(), receipt)
        self.assertEqual((self.target / transaction.MANIFEST).read_bytes(), self.old_manifest)
        self.assertNotEqual((self.target / transaction.MANIFEST).read_bytes(),
                            transaction._json(plan.manifest))

    def test_owned_old_generation_restores_successfully(self):
        _plan, backup = self.interrupt(after_copy=True)
        transaction.recover(self.session(), self.receipts)
        for relative, raw in self.old_files.items():
            self.assertEqual((self.target / relative).read_bytes(), raw)
        self.assertEqual((self.target / transaction.MANIFEST).read_bytes(), self.old_manifest)
        self.assertFalse((self.target / transaction.JOURNAL).exists())
        self.assertFalse(backup.exists())

    def test_preexisting_foreign_conflict_preserves_all_inputs_and_authority(self):
        plan, backup = self.interrupt()
        self.put(self.target / self.media, b'foreign present before whole-set recovery preflight')
        before_usb = self.snapshot(self.target)
        before_receipts = self.snapshot(self.receipts)
        journal = (self.target / transaction.JOURNAL).read_bytes()
        receipt = self.receipt(plan).read_bytes()
        with self.assertRaisesRegex(ValueError, 'Ambiguous CDJ recovery bytes'):
            transaction.recover(self.session(), self.receipts)
        self.assertEqual(self.snapshot(self.target), before_usb)
        self.assertEqual(self.snapshot(self.receipts), before_receipts)
        self.assert_conflict_evidence(plan, backup, journal, receipt)

    def test_committed_recovery_keeps_new_generation_without_backup_restoration(self):
        plan = self.plan()
        actual_unlink = transaction.CdjSession.unlink

        def refuse_journal(session, path, **kwargs):
            if path == self.target / transaction.JOURNAL:
                raise OSError('Generated pending cleanup interruption')
            return actual_unlink(session, path, **kwargs)

        with mock.patch.object(transaction.CdjSession, 'unlink', refuse_journal):
            with self.assertRaises(transaction.CommittedCleanupPending):
                transaction.commit(plan)
        backup = self.target / '.soundbox-cdj/transactions' / plan.manifest['generation'] / self.media
        receipt_before = self.receipt(plan).read_bytes()
        with self.arrival_at_backup_restore(backup) as (arrivals, _payload):
            transaction.recover(self.session(), self.receipts)
        self.assertEqual(arrivals, [], 'Committed recovery must never restore the old backup')
        for relative, raw in self.new_files.items():
            self.assertEqual((self.target / relative).read_bytes(), raw)
        self.assertEqual((self.target / transaction.MANIFEST).read_bytes(), transaction._json(plan.manifest))
        self.assertEqual(backup.read_bytes(), self.old_files[self.media])
        self.assertEqual(self.receipt(plan).read_bytes(), receipt_before)
        self.assertFalse((self.target / transaction.JOURNAL).exists())

    def assert_final_arrival_preserved(self, *, replace_candidate):
        plan, backup = self.interrupt(after_copy=replace_candidate)
        journal = (self.target / transaction.JOURNAL).read_bytes()
        receipt = self.receipt(plan).read_bytes()
        error = None
        with self.arrival_at_backup_restore(backup, replace_candidate=replace_candidate) as (arrivals, payload):
            try:
                transaction.recover(self.session(), self.receipts)
            except Exception as caught:
                error = caught
        self.assertEqual(len(arrivals), 1, 'Actual final backup-restoration syscall was not reached')
        destination = self.target / self.media
        self.assertEqual(destination.read_bytes(), payload, 'Recovery destroyed the foreign arrival bytes')
        info = destination.stat()
        self.assertEqual((info.st_dev, info.st_ino), arrivals[0], 'Recovery replaced the foreign entity')
        self.assert_conflict_evidence(plan, backup, journal, receipt)
        self.assertIsNotNone(error, 'A foreign final-restore conflict must refuse recovery')

    def test_foreign_arrival_at_vacant_final_restore_survives(self):
        self.assert_final_arrival_preserved(replace_candidate=False)

    def test_foreign_replacement_at_final_restore_survives(self):
        self.assert_final_arrival_preserved(replace_candidate=True)

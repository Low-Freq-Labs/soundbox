"""Open CDJ preservation probes, confined to generated TemporaryDirectory data.

These acceptance probes deliberately fail while RC-D01/D02 remain unfixed.
They are separate from the release gate: a passing release gate does not close
these findings. There is no argument accepting a real target or source path.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import uuid

from soundbox import cdj_transaction as tx
from soundbox.cdj_usb import DATABASE_FILES


class InterruptedPublication(BaseException):
    """Simulate process loss without taking commit's ordinary rollback route."""


class FilePreservationProbes(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory(prefix='soundbox-cdj-preservation-')
        self.addCleanup(area.cleanup)
        self.root = Path(area.name).resolve()
        self.target = self.root / 'target'
        self.candidate = self.root / 'candidate'
        self.target.mkdir()
        self.candidate.mkdir()
        self.original = {}
        for index, relative in enumerate(DATABASE_FILES):
            old = f'original catalog {index}'.encode()
            self.put(self.target / relative, old)
            self.put(self.candidate / relative, f'candidate catalog {index}'.encode())
            self.original[relative] = old
        self.media = self.target / 'Contents/Artist/song.wav'
        self.put(self.candidate / self.media.relative_to(self.target), b'candidate audio')
        self.session = tx.CdjSession(
            self.target, [], token=self.target.stat().st_dev,
            volume_uuid=str(uuid.uuid4()))
        self.plan = tx.make_plan(
            self.session, self.candidate, selection=[{'key': 'generated'}],
            db_id=42, view={'tracks': 1, 'playlists': [{'folder': False}]},
            recovery_root=self.root / 'receipts')

    @staticmethod
    def put(path, raw):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)

    def test_uncontended_export_succeeds(self):
        result = tx.commit(self.plan)
        self.assertEqual(result, self.plan.manifest)
        for relative in DATABASE_FILES:
            self.assertEqual((self.target / relative).read_bytes(),
                             (self.candidate / relative).read_bytes())
        self.assertEqual(self.media.read_bytes(), b'candidate audio')
        self.assertFalse((self.target / tx.JOURNAL).exists())

    def test_late_media_arrival_survives_publication(self):
        foreign = b'unrelated late recording: preserve me'
        actual = tx.CdjSession.atomic_copy
        arrivals = []

        def arrive(session, source, destination, **kwargs):
            if destination == self.media:
                self.put(destination, foreign)
                arrivals.append(destination.stat().st_ino)
            return actual(session, source, destination, **kwargs)

        error = None
        with mock.patch.object(tx.CdjSession, 'atomic_copy', arrive):
            try:
                tx.commit(self.plan)
            except Exception as exc:
                error = exc
        self.assertEqual(len(arrivals), 1, 'probe must reach the actual publication boundary')
        self.assertEqual(self.media.read_bytes(), foreign,
                         'publication must preserve unrelated arriving bytes')
        self.assertEqual(self.media.stat().st_ino, arrivals[0])
        self.assertIsNotNone(error, 'an occupied destination cannot be acknowledged as exported')
        for relative, old in self.original.items():
            self.assertEqual((self.target / relative).read_bytes(), old)

    def test_late_catalog_arrival_survives_recovery(self):
        relative = DATABASE_FILES[0]

        def interrupt(_done, _total, path):
            if path == relative:
                raise InterruptedPublication()

        with self.assertRaises(InterruptedPublication):
            tx.commit(self.plan, on_progress=interrupt)
        live = self.target / relative
        backup = (self.target / '.soundbox-cdj/transactions'
                  / self.plan.manifest['generation'] / relative)
        foreign = b'unrelated catalog arriving after recovery preflight'
        actual = tx.CdjSession.rename
        arrivals = []

        def arrive(session, source, destination):
            if source == backup and destination == live:
                destination.unlink()
                self.put(destination, foreign)
                arrivals.append(destination.stat().st_ino)
            return actual(session, source, destination)

        error = None
        with mock.patch.object(tx.CdjSession, 'rename', arrive):
            try:
                tx.recover(self.session, self.root / 'receipts')
            except Exception as exc:
                error = exc
        self.assertEqual(len(arrivals), 1, 'probe must reach actual backup restoration')
        self.assertEqual(live.read_bytes(), foreign,
                         'recovery must preserve unrelated arriving bytes')
        self.assertEqual(live.stat().st_ino, arrivals[0])
        self.assertEqual(backup.read_bytes(), self.original[relative])
        self.assertTrue((self.target / tx.JOURNAL).is_file())
        self.assertIsNotNone(error, 'a conflict must retain actionable recovery')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=('publication', 'recovery', 'control', 'all'),
                        default='all')
    args = parser.parse_args()
    methods = {
        'control': 'test_uncontended_export_succeeds',
        'publication': 'test_late_media_arrival_survives_publication',
        'recovery': 'test_late_catalog_arrival_survives_recovery',
    }
    chosen = methods.values() if args.case == 'all' else [methods[args.case]]
    suite = unittest.TestSuite(FilePreservationProbes(method) for method in chosen)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())

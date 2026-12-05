"""Explicit P01 audit probe; three preservation assertions currently fail.

Run from the checkout: PYTHONPATH=. .venv/bin/python -m unittest
research.cdj_export.late_arrival_probe -v

This is outside release-test discovery. All inputs are generated in disposable
local directories; no mounts, devices, real sources or application state are read.
Failures expose known GAP-001 behavior and are not release acceptance evidence.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import uuid

from soundbox import cdj_transaction as transaction, device_staging
from soundbox.cdj_usb import DATABASE_FILES


class CdjLateArrivalPreservationProbe(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory(prefix='soundbox-cdj-arrival-')
        self.addCleanup(area.cleanup)
        self.root = Path(area.name).resolve()
        self.target = self.root / 'USB'
        self.target.mkdir()
        self.candidate = self.root / 'candidate'
        self.candidate.mkdir()
        self.receipts = self.root / 'receipts'
        self.volume = str(uuid.uuid4())
        self.media = 'Contents/generated/song.wav'
        self.expected = {path: b'generated catalog ' + path.encode() for path in DATABASE_FILES}
        self.expected[self.media] = b'generated source audio'
        for path, payload in self.expected.items():
            self.put(self.candidate / path, payload)

    @staticmethod
    def put(path, payload):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

    def plan(self):
        session = transaction.CdjSession(self.target, [], token=self.target.stat().st_dev,
                                         volume_uuid=self.volume)
        return transaction.make_plan(session, self.candidate,
            selection=[{'key': 'generated'}], db_id=5,
            view={'tracks': 1, 'playlists': [{'folder': False}]}, recovery_root=self.receipts)

    def assert_published(self, plan):
        for path, payload in self.expected.items():
            self.assertEqual((self.target / path).read_bytes(), payload)
        self.assertEqual(json.loads((self.target / transaction.MANIFEST).read_bytes()), plan.manifest)
        self.assertFalse((self.target / transaction.JOURNAL).exists())

    @contextmanager
    def arrival_at_stage_rename(self, relative):
        destination = self.target / relative
        arrived = []
        payload = b'foreign arrival: preserve this exact entity'
        original_replace = os.replace
        original_exclusive = device_staging.exclusive_rename

        def inject(source, target, target_fd):
            if arrived or not os.fsdecode(source).startswith('.soundbox-'):
                return
            if os.fsdecode(target) != destination.name:
                return
            expected_parent = destination.parent.stat()
            actual_parent = os.fstat(target_fd)
            if ((expected_parent.st_dev, expected_parent.st_ino)
                    != (actual_parent.st_dev, actual_parent.st_ino)):
                return
            with destination.open('xb') as stream:
                stream.write(payload)
            info = destination.stat()
            arrived.append((info.st_dev, info.st_ino))

        def replace(source, target, *, src_dir_fd=None, dst_dir_fd=None):
            inject(source, target, dst_dir_fd)
            return original_replace(source, target, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

        def exclusive(source_fd, source, target_fd, target):
            inject(source, target, target_fd)
            return original_exclusive(source_fd, source, target_fd, target)

        with mock.patch.object(device_staging.os, 'replace', replace), \
                mock.patch.object(device_staging, 'exclusive_rename', exclusive):
            yield arrived, payload

    def assert_preserved(self, plan, relative, arrived, payload):
        self.assertEqual(len(arrived), 1, 'The final mutation boundary was not exercised')
        path = self.target / relative
        self.assertEqual(path.read_bytes(), payload)
        info = path.stat()
        self.assertEqual((info.st_dev, info.st_ino), arrived[0])
        self.assertTrue((self.target / transaction.JOURNAL).is_file())
        self.assertEqual(len(list((self.receipts / self.volume).glob('*.json'))), 1)
        manifest = self.target / transaction.MANIFEST
        self.assertNotEqual(manifest.read_bytes() if manifest.exists() else None,
                            transaction._json(plan.manifest))

    def test_positive_fresh_export(self):
        plan = self.plan()
        transaction.commit(plan)
        self.assert_published(plan)

    def test_positive_managed_replacement(self):
        transaction.commit(self.plan())
        previous = dict(self.expected)
        self.expected = {path: payload + b' changed' for path, payload in previous.items()}
        for path, payload in self.expected.items():
            self.put(self.candidate / path, payload)
        replacement = self.plan()
        transaction.commit(replacement)
        self.assert_published(replacement)
        backup = self.target / '.soundbox-cdj/transactions' / replacement.manifest['generation']
        for path, payload in previous.items():
            self.assertEqual((backup / path).read_bytes(), payload)

    def test_fresh_media_arrival_survives_final_stage_rename(self):
        plan = self.plan()
        with self.arrival_at_stage_rename(self.media) as (arrived, payload):
            with self.assertRaises(Exception):
                transaction.commit(plan)
        self.assert_preserved(plan, self.media, arrived, payload)
        self.assertTrue(all(not (self.target / path).exists() for path in DATABASE_FILES))

    def test_managed_media_arrival_survives_after_original_retirement(self):
        first = self.plan()
        transaction.commit(first)
        previous_media = self.expected[self.media]
        self.expected[self.media] += b' changed'
        self.put(self.candidate / self.media, self.expected[self.media])
        replacement = self.plan()
        with self.arrival_at_stage_rename(self.media) as (arrived, payload):
            with self.assertRaises(Exception):
                transaction.commit(replacement)
        self.assert_preserved(replacement, self.media, arrived, payload)
        backup = self.target / '.soundbox-cdj/transactions' / replacement.manifest['generation']
        self.assertEqual((backup / self.media).read_bytes(), previous_media)
        self.assertEqual(json.loads((self.target / transaction.MANIFEST).read_bytes()), first.manifest)
        for path in DATABASE_FILES:
            self.assertEqual((self.target / path).read_bytes(), self.expected[path])

    def test_fresh_catalog_arrival_survives_final_stage_rename(self):
        plan = self.plan()
        relative = DATABASE_FILES[0]
        with self.arrival_at_stage_rename(relative) as (arrived, payload):
            with self.assertRaises(Exception):
                transaction.commit(plan)
        self.assert_preserved(plan, relative, arrived, payload)
        self.assertTrue(all(not (self.target / path).exists() for path in DATABASE_FILES[1:]))

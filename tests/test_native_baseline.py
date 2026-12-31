"""Only new, exactly identified baselines are eligible after a verified ACK."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from soundbox import native_baseline as baseline
from soundbox.rekordbox_write import RecoveryRequired


def captured_baseline(store):
    record = store.journal if store.journal.exists() else store.root / 'current-result.json'
    return store.root / 'baselines' / json.loads(record.read_bytes())['baseline_id'] / 'baseline.db'


class NativeBaseline(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / 'recovery'
        self.root.mkdir(mode=0o700)
        self.db = base / 'master.db'
        from tests.test_rekordbox_cue_store import fixture
        fixture(self.db).close()
        info = self.db.stat()
        self.scope = dict(source=str(self.db), library_id='synthetic-library',
                          source_file_id=[info.st_dev, info.st_ino])
        self.original = self.db.read_bytes()

    def capture(self, intent=None):
        fields = baseline.capture_baseline(self.root, self.db, self.scope['library_id'], 1,
                                           'soundbox-native-cues-v1', intent=intent)
        return dict(self.scope, **fields)

    def test_legacy_and_unacknowledged_generation_are_untouched(self):
        old = self.root / 'baseline.db'
        old.write_bytes(self.original)
        digest = hashlib.sha256(self.original).hexdigest()
        raw = json.dumps(dict(source=str(self.db), library_id='synthetic-library',
                              counter=1, sha256=digest)).encode()
        (self.root / 'baseline.json').write_bytes(raw)
        legacy = dict(self.scope, baseline_sha256=digest)
        self.assertEqual(baseline.verify_baseline(self.root, legacy), old)
        first, second = self.capture(), self.capture()
        path = baseline.verify_baseline(self.root, first)
        other = baseline.verify_baseline(self.root, second)
        self.assertNotEqual(path, other)
        baseline.retire_baseline(self.root, first)
        baseline.retire_baseline(self.root, first)
        self.assertFalse(path.parent.exists())
        self.assertEqual(baseline.verify_baseline(self.root, second), other)
        baseline.retire_baseline(self.root, legacy)
        self.assertEqual(old.read_bytes(), self.original)
        self.assertEqual((self.root / 'baseline.json').read_bytes(), raw)
        self.assertEqual(self.db.read_bytes(), self.original)

    def test_failed_rehearsal_precedes_archive(self):
        request = dict(operation_id='a' * 32, field='title', value='first')
        args = self.root, self.db, self.scope['library_id']
        domain = 'soundbox-native-cues-v1'

        def refuse(source, digest):
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)
            raise ValueError('rehearsal refused')

        with self.assertRaisesRegex(ValueError, 'rehearsal refused'):
            baseline.capture_baseline(*args, 1, domain, intent=request, preflight=refuse)
        self.assertEqual(list((self.root / 'baselines').iterdir()), [])

    def test_same_intent_reuses_only_verified_bytes_and_links_only_earlier_captures(self):
        from contextlib import closing
        from soundbox import native_retirement
        from soundbox.rekordbox_write import _connect
        request = dict(operation_id='a' * 32, value='first')
        first = self.capture(request)
        self.assertEqual(self.capture(request), first)
        with self.assertRaises(RecoveryRequired):
            baseline.capture_baseline(self.root, self.db, self.scope['library_id'], 2,
                                      'soundbox-native-cues-v1', intent=request)
        other = self.capture(dict(request, value='different'))
        with closing(_connect(self.db)) as connection:
            connection.execute("UPDATE unknown_table SET opaque=X'12345678' WHERE id=1")
        current = self.capture(request)
        self.assertNotEqual(first['baseline_sha256'], current['baseline_sha256'])
        self.assertEqual(self.capture(request), current)
        unlink = os.unlink

        def stop_during_earlier(name, **kwargs):
            if name == 'baseline.json':
                raise OSError('stop during earlier')
            return unlink(name, **kwargs)

        with patch('os.unlink', stop_during_earlier), self.assertRaisesRegex(OSError, 'stop during earlier'):
            baseline.retire_baseline(self.root, current)
        earlier = self.root / 'baselines' / first['baseline_id']
        self.assertFalse((earlier / 'baseline.db').exists())
        self.assertTrue((earlier / 'baseline.json').exists())
        self.assertTrue(baseline.verify_baseline(self.root, current).exists())
        original = native_retirement._remove

        def stop_before_current(archive):
            if archive.folder.name == current['baseline_id']:
                raise OSError('stop after earlier')
            original(archive)

        with patch.object(native_retirement, '_remove', stop_before_current), self.assertRaisesRegex(
                OSError, 'stop after earlier'):
            baseline.retire_baseline(self.root, current)
        self.assertFalse((self.root / 'baselines' / first['baseline_id']).exists())
        self.assertTrue(baseline.verify_baseline(self.root, current).exists())
        baseline.retire_baseline(self.root, current)
        self.assertTrue(baseline.verify_baseline(self.root, other).exists())

    def test_partial_or_redirected_identity_is_not_legacy(self):
        record = self.capture()
        path = baseline.verify_baseline(self.root, record)
        for key, value in (('baseline_id', '..'), ('baseline_id', None), ('baseline_seal', None),
                           ('baseline_seal', '0' * 64), ('baseline_sha256', '0' * 64),
                           ('source_file_id', [1, 2]), ('library_id', 'other'), ('source', '/other')):
            with self.subTest(key=key), self.assertRaises(RecoveryRequired):
                baseline.verify_baseline(self.root, dict(record, **{key: value}))
        for key in ('baseline_id', 'baseline_seal'):
            wrong = record.copy()
            del wrong[key]
            with self.assertRaises(RecoveryRequired):
                baseline.retire_baseline(self.root, wrong)
        self.assertTrue(path.exists())

    def test_same_length_damage_and_substitution_refuse_verification_and_cleanup(self):
        for name in ('baseline.db', 'baseline.json'):
            for replace in (False, True):
                record = self.capture()
                folder = baseline.verify_baseline(self.root, record).parent
                path = folder / name
                data, info = path.read_bytes(), path.stat()
                if replace:
                    alternate = folder / 'replacement'
                    alternate.write_bytes(data)
                    alternate.replace(path)
                else:
                    path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
                os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
                for action in (baseline.verify_baseline, baseline.retire_baseline):
                    with self.subTest(name=name, replace=replace, action=action), self.assertRaises(RecoveryRequired):
                        action(self.root, record)
                self.assertTrue(all((folder / f).exists() for f in ('baseline.db', 'baseline.json')))

    def test_interrupted_retirement_resumes_only_with_exact_seal(self):
        record = self.capture()
        folder = baseline.verify_baseline(self.root, record).parent
        unlink = os.unlink

        def interrupt(name, **kwargs):
            if name == 'baseline.json':
                raise OSError('interruption after first removal')
            return unlink(name, **kwargs)

        with patch('os.unlink', interrupt), self.assertRaises(OSError):
            baseline.retire_baseline(self.root, record)
        self.assertFalse((folder / 'baseline.db').exists())
        with self.assertRaises(RecoveryRequired):
            baseline.retire_baseline(self.root, dict(record, baseline_seal='0' * 64))
        self.assertTrue((folder / 'baseline.json').exists())
        baseline.retire_baseline(self.root, record)
        self.assertFalse(folder.exists())
        self.assertEqual(list(folder.parent.iterdir()), [])

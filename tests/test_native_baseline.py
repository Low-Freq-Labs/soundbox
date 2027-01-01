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
    def test_retry_after_failed_baseline_receipt_uses_durable_cue_once(self):
        from dataclasses import asdict
        from uuid import uuid4
        from soundbox import native_edit_ack as edits
        from soundbox.rekordbox_cue_store import PilotCueStore
        from soundbox.state_repository import StateRepository
        from tests.test_rekordbox_cue_store import PilotCueTransactions

        case = PilotCueTransactions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        repo = StateRepository(case.root / 'app/library.json')
        library = case.authority.library_id
        root = edits._root(repo.path.parent, str(case.source), library)
        op = str(uuid4())
        request = case.request()
        payload = asdict(request)
        job = dict(source=str(case.source), library_id=library, operations=[dict(id=op, kind='cue')],
                   prepared=dict(kind='cue', operation_id=op, request=payload))
        repo.save({'settings': {'pending_prep_edits': [job]}})
        before = case.source.read_bytes()
        store = PilotCueStore(case.authority, root)
        with patch.object(baseline, 'atomic_bytes', side_effect=OSError('receipt write failed')), \
                self.assertRaisesRegex(OSError, 'receipt write failed'):
            store.apply(request)
        self.assertEqual(case.source.read_bytes(), before)
        self.assertFalse(store.journal.exists())
        repo = StateRepository(repo.path)
        self.assertEqual(repo.load()['settings']['pending_prep_edits'], [job])
        store = PilotCueStore(case.authority, root)
        self.assertTrue(store.apply(request))
        self.assertEqual([row['InMsec'] for row in store.snapshot().cues], [9449])
        ticket, = edits.edit_acks(root, case.source, library, payload, queue_id=op, kind='cue')
        repo.save({'settings': {'pending_prep_edits': []}}, native_acks=(ticket,))
        edits.retire_native_ack(repo, ticket)
        self.assertEqual(list((root / 'baselines').iterdir()), [])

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
    def test_exact_unsealed_capture_resumes_after_receipt_copy_or_seal_interruption(self):
        publish = baseline.atomic_bytes

        def receipt(path, data):
            publish(path, data)
            raise OSError('receipt interrupted')

        def partial(src, dst, size):
            dst.write(src.read(157))
            raise OSError('copy interrupted')

        for phase, stop in (
            ('receipt', patch.object(baseline, 'atomic_bytes', receipt)),
            ('partial', patch.object(baseline.shutil, 'copyfileobj', partial)),
            ('full', patch.object(baseline, 'seal_archive', side_effect=OSError('seal interrupted'))),
        ):
            with self.subTest(phase=phase), stop, self.assertRaises(OSError):
                self.capture(phase)
            folder, = (self.root / 'baselines').iterdir()
            path = folder / 'baseline.db'
            info = path.stat()
            self.assertEqual(info.st_size, {'receipt': 0, 'partial': 157, 'full': len(self.original)}[phase])
            self.assertNotIn('files', json.loads((folder / '.sealed').read_bytes()))
            saved = self.capture(phase)
            self.assertEqual(saved['baseline_id'], folder.name)
            self.assertEqual(baseline.verify_baseline(self.root, saved).stat().st_ino, info.st_ino)
            self.assertEqual(path.read_bytes(), self.original)
            baseline.retire_baseline(self.root, saved)
            self.assertEqual(list(folder.parent.iterdir()), [])

    def test_unsealed_capture_refuses_substitution_damage_and_unfamiliar_evidence(self):
        seen = set()
        for kind in ('replacement', 'damage', 'unknown', 'missing'):
            with patch.object(baseline, 'seal_archive', side_effect=OSError('seal interrupted')), \
                    self.assertRaises(OSError):
                self.capture(kind)
            scope = next(p.parent for p in (self.root / 'baselines').glob('*/baseline.db')
                         if p.parent not in seen)
            seen.add(scope)
            path = scope / 'baseline.db'
            if kind == 'replacement':
                replacement = scope / 'replacement'
                replacement.write_bytes(path.read_bytes())
                replacement.replace(path)
            elif kind == 'damage':
                path.write_bytes(b'unfamiliar prefix')
            elif kind == 'unknown':
                (scope / 'other').write_bytes(b'unrelated')
            else:
                (scope / 'baseline.json').unlink()
            before = {p: (p.stat().st_ino, p.read_bytes()) for p in scope.iterdir()}
            with self.subTest(kind=kind), self.assertRaises(RecoveryRequired):
                self.capture(kind)
            self.assertEqual({p: (p.stat().st_ino, p.read_bytes()) for p in scope.iterdir()}, before)
            self.assertEqual(self.db.read_bytes(), self.original)

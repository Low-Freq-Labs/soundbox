"""Cold shared-root recovery cannot be bypassed by a physical source alias.

Every source, authority and child transaction is generated under TemporaryDirectory.
The positive path uses actual encrypted writing, startup preflight and reader IPC.
Arbitrary recovery layouts and a continuous reader lease are not claimed here.
"""
from dataclasses import asdict, replace
import hashlib
import json
from tests.support.native_retention import journal_baseline
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unicodedata
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QFrame

from desktop.tag_controller import TagEditController
from desktop.task_owner import TaskOwner
from desktop.workers import RefreshWorker
from soundbox import native_recovery_scope as recovery
from soundbox import rekordbox_cue_store as cues
from soundbox import rekordbox_metadata_field_store as fields
from tests.support.native_fixture_reader import fixture_readers
from soundbox.rekordbox_analysis_store import shared_root
from soundbox.rekordbox_write import RecoveryRequired, _connect
from tests.test_metadata_batch import generated_source


class ColdAliasRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        schema = generated_source(self.root / 'Native-Caf\u00e9', count=1)
        self.source = self.root / 'Native-Caf\u00e9' / 'master.db'
        self.data = self.root / 'data'
        self.enterContext(mock.patch.object(cues, '_closed'))
        self.enterContext(mock.patch.object(cues, '_installed_version', return_value=fields.APPLICATION_VERSION))
        connection = _connect(self.source)
        try:
            connection.execute("UPDATE djmdContent SET Analysed=0,ReleaseYear=0 WHERE ID='1'")
        finally:
            connection.close()
        self.authority = fields.FieldAuthority(str(self.source), '123', schema,
            'year', fields.profile_for('year'), True)
        self.writer = fields.SourceMetadataFieldStore(self.authority, self.data)
        self.permission = self.data / fields.authority_filename('year')
        self.permission.write_text(json.dumps(asdict(self.authority)))
        self.request = dict(operation_id='a' * 32, library_id='123', track_id='1',
            track_uuid='00000000-0000-4000-8000-000000000001', path='/synthetic/song-1.wav',
            field='year', expected=0, raw_expected=0, value=2026,
            timestamp='2026-12-03 12:00:00.000 +00:00')
        self.window = QFrame()
        self.window.settings = {}
        self.controller = TagEditController(self.data, self.window, store_factory=lambda _: None)
        create_reader = self.enterContext(fixture_readers(self.root, self.source))
        self.reader = create_reader(self.root / 'reader')
        self.addCleanup(self.close)

    def close(self):
        self.controller.owner.drain()
        self.reader.close()
        self.window.deleteLater()
        self.app.processEvents()

    def aliases(self):
        names = (self.source.parent.name.lower(), unicodedata.normalize('NFD', self.source.parent.name))
        values = [self.root / name / 'master.db' for name in names]
        for path in values:
            self.assertNotEqual(str(path), str(self.source))
            self.assertEqual(path, path.resolve())
            self.assertEqual((path.stat().st_dev, path.stat().st_ino),
                             (self.source.stat().st_dev, self.source.stat().st_ino))
        return values

    def crash_before_sql(self):
        program = '''import json,os,sys
from pathlib import Path
from soundbox import rekordbox_cue_store as cues
from soundbox import rekordbox_metadata_field_store as fields
from soundbox import rekordbox_metadata_store as metadata
cues._closed=lambda:None
cues._installed_version=lambda:fields.APPLICATION_VERSION
raw=json.loads(Path(sys.argv[1]).read_bytes())
authority=fields.load_authority(Path(sys.argv[1]),Path(raw['database']),raw['library_id'],raw['field'])
assert authority is not None
writer=fields.SourceMetadataFieldStore(authority,Path(sys.argv[2]))
metadata._fault=lambda phase:os._exit(73) if phase=='journal-ready' else None
writer.apply(json.loads(sys.argv[3]))
raise AssertionError('Real journal-ready boundary was not reached')
'''
        before = self.source.read_bytes()
        result = subprocess.run((sys.executable, '-c', program, str(self.permission), str(self.data),
            json.dumps(self.request)), capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 73, result.stdout + result.stderr)
        self.assertTrue(self.writer.journal.is_file())
        self.assertEqual(self.source.read_bytes(), before, 'Journal-ready must precede native SQL')
        record = json.loads(self.writer.journal.read_bytes())
        self.assertEqual(record['request'], self.request)
        self.assertEqual(record['source'], str(self.source))
        self.baseline_paths = journal_baseline(self.writer)
        return self.evidence()

    def evidence(self):
        paths = (self.source, self.writer.journal, *self.baseline_paths, self.source.with_name('masterPlaylists6.xml'))
        return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}

    def refresh(self, source, *, reader=None):
        worker = RefreshWorker(source)
        worker.preflight = self.controller.recover_before_read
        worker.native_reader = reader or self.reader
        owner = TaskOwner(self.window)
        owner.adopt(worker)
        worker.start()
        owner.drain()
        owner.deleteLater()
        return worker.result, worker.error

    def test_owner_exit_alias_writer_and_actual_startup_reader_refuse_then_original_scope_recovers(self):
        evidence = self.crash_before_sql()
        for alias in self.aliases():
            with self.subTest(alias=alias):
                other = fields.SourceMetadataFieldStore(replace(self.authority, database=str(alias)), self.data)
                with self.assertRaises(RecoveryRequired), mock.patch.object(other.lease, '_connect') as connect:
                    with other.lease._lock():
                        self.fail('Alias writer entered while original recovery was pending')
                connect.assert_not_called()
                read = mock.Mock(side_effect=AssertionError('Alias startup reached native reader before recovery'))
                library, error = self.refresh(alias, reader=SimpleNamespace(read_live=read))
                self.assertIsNone(library)
                self.assertTrue(error)
                read.assert_not_called()
                self.assertEqual(self.evidence(), evidence)
                self.assertFalse(other.journal.exists())
        library, error = self.refresh(self.source)
        self.assertFalse(error, error)
        self.assertIsNotNone(library)
        self.assertEqual(library.tracks_by_id['1'].source_metadata_raw['ReleaseYear'], 0)
        self.assertFalse(self.writer.journal.exists())
        for alias in self.aliases():
            library, error = self.refresh(alias)
            self.assertFalse(error, error)
            self.assertEqual(str(library.source), str(alias))
            self.assertEqual(library.tracks_by_id['1'].source_metadata_raw['ReleaseYear'], 0)
        alias = self.aliases()[0]
        writer = fields.SourceMetadataFieldStore(replace(self.authority, database=str(alias)), self.data)
        writer.apply({**self.request, 'operation_id': 'b' * 32})
        library, error = self.refresh(alias)
        self.assertFalse(error, error)
        self.assertEqual(library.tracks_by_id['1'].source_metadata_raw['ReleaseYear'], 2026)
        self.assertEqual(self.permission.read_bytes(), json.dumps(asdict(self.authority)).encode())

    def test_pending_exact_source_routes_original_scope_even_without_current_field_permission(self):
        evidence = self.crash_before_sql()
        self.permission.unlink()
        read = mock.Mock(side_effect=AssertionError('Permission removal hid pending recovery'))
        library, error = self.refresh(self.source, reader=SimpleNamespace(read_live=read))
        self.assertIsNone(library)
        self.assertTrue(error)
        read.assert_not_called()
        self.assertEqual(self.evidence(), evidence)
        self.permission.write_text(json.dumps(asdict(self.authority)))
        library, error = self.refresh(self.source)
        self.assertFalse(error, error)
        self.assertEqual(library.tracks_by_id['1'].source_metadata_raw['ReleaseYear'], 0)

    def test_same_physical_source_different_dbid_root_blocks_writer_and_routes_exact_read_scope(self):
        self.crash_before_sql()
        original = self.writer.journal.read_bytes()
        record = json.loads(original)
        other = shared_root(self.data, self.source, '456')
        other.mkdir(parents=True, mode=0o700)
        journal = other / 'transaction.json'
        record['library_id'] = '456'
        journal.write_text(json.dumps(record))
        self.writer.journal.unlink()
        scopes = recovery.pending_read_scopes(self.source, self.data)
        self.assertEqual([(row.source, row.library_id, row.root) for row in scopes],
                         [(str(self.source), '456', other)])
        before = journal.read_bytes()
        with self.assertRaises(RecoveryRequired):
            with self.writer.lease._lock():
                self.fail('A different DBID root bypassed pending physical source recovery')
        read = mock.Mock(side_effect=AssertionError('A wrong-DBID journal reached native reader'))
        library, error = self.refresh(self.source, reader=SimpleNamespace(read_live=read))
        self.assertIsNone(library)
        self.assertTrue(error)
        read.assert_not_called()
        self.assertEqual(journal.read_bytes(), before)

    def test_proved_distinct_physical_source_and_its_pending_root_remain_independent(self):
        self.crash_before_sql()
        foreign = self.root / 'Foreign' / 'master.db'
        foreign.parent.mkdir()
        foreign.write_bytes(self.source.read_bytes())
        foreign.with_name('masterPlaylists6.xml').write_bytes(self.source.with_name('masterPlaylists6.xml').read_bytes())
        evidence = self.evidence()
        self.assertEqual(recovery.pending_read_scopes(foreign, self.data), ())
        library, error = self.refresh(foreign)
        self.assertFalse(error, error)
        self.assertEqual(library.tracks_by_id['1'].source_metadata_raw['ReleaseYear'], 0)
        self.assertEqual(self.evidence(), evidence)
        writer = fields.SourceMetadataFieldStore(replace(self.authority, database=str(foreign)), self.data)
        with writer.lease._lock():
            connection = writer.lease._connect()
            connection.close()
        self.assertEqual(self.evidence(), evidence)

    def test_unknown_malformed_legacy_or_wrong_typed_scope_never_becomes_recovery_authority(self):
        self.crash_before_sql()
        original = self.writer.journal.read_bytes()
        record = json.loads(original)
        missing_identity = {key: value for key, value in record.items() if key != 'source_file_id'}
        bodies = (b'{', b'[]', json.dumps({**record, 'format': 'unknown'}).encode(),
                  json.dumps(missing_identity).encode(),
                  json.dumps({**record, 'source_file_id': [True, 1]}).encode(),
                  json.dumps({**record, 'library_id': 'wrong-root'}).encode())
        for body in bodies:
            with self.subTest(body=body[:80]):
                self.writer.journal.write_bytes(body)
                evidence = self.evidence()
                with self.assertRaises(RecoveryRequired):
                    recovery.pending_read_scopes(self.source, self.data)
                self.assertEqual(self.evidence(), evidence)
        self.writer.journal.write_bytes(original)

    def test_symlink_record_and_equal_byte_source_replacement_preserve_unproved_evidence(self):
        self.crash_before_sql()
        original = self.writer.journal.read_bytes()
        retained = self.writer.root / 'retained.json'
        self.writer.journal.rename(retained)
        self.writer.journal.symlink_to(retained)
        with self.assertRaises(RecoveryRequired):
            recovery.pending_read_scopes(self.source, self.data)
        self.assertEqual(retained.read_bytes(), original)
        self.assertTrue(self.writer.journal.is_symlink())
        self.writer.journal.unlink()
        retained.rename(self.writer.journal)
        before = self.source.read_bytes()
        retained_source = self.source.with_name('retained-master.db')
        self.source.rename(retained_source)
        self.source.write_bytes(before)
        with self.assertRaises(RecoveryRequired):
            recovery.pending_read_scopes(self.source, self.data)
        self.assertEqual((self.source.read_bytes(), retained_source.read_bytes()), (before, before))
        self.assertEqual(self.writer.journal.read_bytes(), original)

    def test_missing_recorded_source_is_conservatively_preserved_and_never_silently_ignored(self):
        evidence = self.crash_before_sql()
        retired = self.source.with_name('retained-master.db')
        self.source.rename(retired)
        independent = self.root / 'Independent' / 'master.db'
        independent.parent.mkdir()
        independent.write_bytes(retired.read_bytes())
        with self.assertRaises(RecoveryRequired):
            recovery.pending_read_scopes(independent, self.data)
        self.assertEqual(hashlib.sha256(retired.read_bytes()).hexdigest(), evidence[str(self.source)])
        self.assertTrue(self.writer.journal.is_file())

    def test_absent_recovery_namespace_keeps_missing_or_arbitrary_reader_selection_readonly(self):
        data = self.root / 'fresh-AppData'
        nonexistent = self.root / 'not-yet-selected.sqlite'
        with mock.patch.object(recovery, 'source_writer_ownership',
                               side_effect=AssertionError('Empty recovery discovery acquired writer admission')):
            self.assertEqual(recovery.pending_read_scopes(nonexistent, data), ())
        self.assertFalse(data.exists())
        self.assertFalse(nonexistent.exists())

    def test_absent_namespace_under_noncanonical_appdata_never_observes_or_admits_source(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.assertNotEqual(root, root.resolve(), 'Supported macOS fixture must retain its /var alias')
        source = root / 'missing-reader.sqlite'
        with mock.patch.object(recovery, '_read_observation',
                               side_effect=AssertionError('Absent namespace observed the source')), \
                mock.patch.object(recovery, 'source_writer_ownership',
                                  side_effect=AssertionError('Absent namespace acquired a writer')):
            self.assertEqual(recovery.pending_read_scopes(source, root), ())
        self.assertEqual(list(root.iterdir()), [])

    def test_existing_empty_namespace_preserves_readonly_arbitrary_name_and_symlink_reader_paths(self):
        arbitrary = self.root / 'readonly-library.sqlite'
        arbitrary.write_bytes(self.source.read_bytes())
        arbitrary.chmod(0o400)
        link = self.root / 'reader-link.db'
        link.symlink_to(arbitrary)
        before = arbitrary.read_bytes()
        for source in (arbitrary, link):
            with self.subTest(source=source):
                self.assertEqual(recovery.pending_read_scopes(source, self.data), ())
                library, error = self.refresh(source)
                self.assertFalse(error, error)
                self.assertEqual(library.source_library_id, '123')
                self.assertEqual(str(library.source), str(source))
                self.assertEqual(arbitrary.read_bytes(), before)
        self.assertEqual(arbitrary.stat().st_mode & 0o777, 0o400)
        self.assertTrue(link.is_symlink())

    def test_readonly_symlink_to_pending_source_cannot_bypass_alias_recovery_refusal(self):
        evidence = self.crash_before_sql()
        link = self.root / 'reader-link.db'
        link.symlink_to(self.source)
        read = mock.Mock(side_effect=AssertionError('Symlink selected a source with unfinished recovery'))
        library, error = self.refresh(link, reader=SimpleNamespace(read_live=read))
        self.assertIsNone(library)
        self.assertTrue(error)
        read.assert_not_called()
        self.assertEqual(self.evidence(), evidence)
        self.assertTrue(link.is_symlink())

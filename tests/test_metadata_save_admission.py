"""Independent admission checks against encrypted generated libraries only.

Positive cases explicitly substitute the generated fixture schema qualification.
They prove source binding and admission mechanics, never native acceptance of
that schema. Version discovery is restricted to temporary fake app bundles.
"""
from contextlib import contextmanager
from dataclasses import asdict
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest import mock

from soundbox import metadata_permission_repository as permissions
from soundbox import metadata_protocol_catalog as catalog
from soundbox import metadata_save_admission as admission
from soundbox import rekordbox_metadata_field_store as fields
from soundbox import rekordbox_ordinary_scalar as ordinary
from soundbox import state_io
from soundbox.native_source_ownership import source_writer_ownership
from soundbox.rekordbox_analysis_store import shared_root
from soundbox.rekordbox_installations import installed_rekordbox
from soundbox.rekordbox_tags import _schema
from soundbox.rekordbox_write import ConflictError, RecoveryRequired, WriteProofError, _connect


class MetadataSaveAdmission(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data = self.root / 'Alex café' / 'Library' / 'Application Support' / 'Soundbox'
        self.area = state_io.StateArea(self.data)
        (self.data / 'library.json').write_bytes(b'{"settings":{"retained":"curation"}}')
        (self.data / 'preferences.json').write_bytes(b'{"accent":"unchanged"}')
        self.user_state = {name: (self.data / name).read_bytes()
                           for name in ('library.json', 'preferences.json')}
        self.source = self.make_source('Alex café / 音楽', 'fixture-A')
        connection = _connect(self.source, readonly=True)
        try:
            self.synthetic_schema = _schema(connection)
        finally:
            connection.close()
        self.assertNotEqual(self.synthetic_schema, catalog.SCHEMA_SHA256)
        self.applications = self.root / 'Synthetic Applications'
        self.fake_app('rekordbox 6', catalog.APPLICATION_VERSION)
        self.enterContext(mock.patch.object(admission, 'installed_rekordbox',
            side_effect=lambda: installed_rekordbox(application_roots=(self.applications,))))
        self.closed = self.enterContext(mock.patch.object(admission, '_closed'))
        self.guard = mock.Mock()
        self.pairs = (('year', ordinary.PROFILE), ('comments', ordinary.PROFILE))
        self.original_source = self.source_files()

    def make_source(self, name, library_id):
        path = self.root / name / 'rekordbox' / 'master.db'
        path.parent.mkdir(parents=True, mode=0o700)
        connection = _connect(path, create=True)
        try:
            connection.executescript('''
                CREATE TABLE djmdProperty(DBID TEXT PRIMARY KEY, DBVersion TEXT);
                CREATE TABLE agentRegistry(registry_id TEXT PRIMARY KEY, int_1 INTEGER, opaque BLOB);
                INSERT INTO agentRegistry VALUES ('localUpdateCount',123,X'00ff');
                CREATE TABLE djmdContent(ID TEXT PRIMARY KEY, Title TEXT, ReleaseYear INTEGER, Commnt TEXT);
                INSERT INTO djmdContent VALUES ('1','Generated fixture',2026,'Retain notes');
                CREATE TABLE unrelated(ID INTEGER PRIMARY KEY, opaque BLOB);
                INSERT INTO unrelated VALUES (1,X'ff001100');
            ''')
            connection.execute('INSERT INTO djmdProperty VALUES (?,?)', (library_id, '6000'))
        finally:
            connection.close()
        path.with_name('masterPlaylists6.xml').write_bytes(b'<synthetic opaque="preserve"/>')
        path.with_name('opaque-sidecar.bin').write_bytes(b'opaque fixture companion')
        return path

    def fake_app(self, name, version):
        app = self.applications / name / 'rekordbox.app'
        info = app / 'Contents/Info.plist'
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_bytes(plistlib.dumps({'CFBundleShortVersionString': version}))
        return app

    def source_files(self, source=None):
        source = source or self.source
        return {path.name: path.read_bytes() for path in source.parent.iterdir() if path.is_file()}

    @contextmanager
    def fixture_qualification(self):
        # This substitutes ONLY the known synthetic schema qualification, rather
        # than bypassing the observer, DBID, version, ownership or recovery gates.
        with mock.patch.object(catalog, 'SCHEMA_SHA256', self.synthetic_schema):
            yield

    def prepare(self, *, source=None, library_id='fixture-A', data=None, area=None, guard=None, pairs=None):
        return admission.prepare_save_permissions(data or self.data, source or self.source,
            library_id, self.pairs if pairs is None else pairs,
            area=area or self.area, guard=guard or self.guard)

    def authority(self, source=None, library_id='fixture-A', field='year'):
        return permissions.load_current_authority(self.data, source or self.source,
                                                  library_id, field, ordinary.PROFILE)

    def assert_unchanged(self):
        self.assertEqual(self.source_files(), self.original_source)
        self.assertEqual({name: (self.data / name).read_bytes() for name in self.user_state}, self.user_state)

    def assert_no_grants(self):
        self.assertFalse(list(self.data.rglob('authority.json')))
        self.assertFalse(list(self.data.glob('*authority.json')))

    def test_real_encrypted_copy_issues_only_selected_actual_source_grants_without_native_sql(self):
        opened = []
        original_connect = admission._connect

        def copied_only(path, **kwargs):
            path = Path(path)
            self.assertNotEqual(path, self.source)
            self.assertTrue(path.parent.name.startswith('soundbox-metadata-admission-'))
            self.assertEqual(kwargs, {'readonly': True})
            opened.append(path)
            return original_connect(path, **kwargs)

        with self.fixture_qualification(), mock.patch.object(admission, '_connect', side_effect=copied_only), \
                mock.patch.object(fields, 'SourceMetadataFieldStore', side_effect=AssertionError('No bootstrap writer')):
            result = self.prepare()
            self.assertEqual(len(result), 2)
            self.assertEqual({(item.field, item.profile) for item in result}, set(self.pairs))
            self.assertTrue(all(item.database == str(self.source) and item.library_id == 'fixture-A'
                                and item.schema_sha256 == self.synthetic_schema for item in result))
            self.assertEqual(self.authority(), result[0])
            self.assertIsNone(self.authority(field='rating'))
            before = {p: p.read_bytes() for p in self.data.rglob('*.json')}
            self.assertEqual(self.prepare(), result)
            self.assertEqual({p: p.read_bytes() for p in self.data.rglob('*.json')}, before)
        self.assertEqual(len(opened), 2)
        self.assertNotEqual(self.source.read_bytes()[:16], b'SQLite format 3\0')
        self.guard.assert_called()
        self.closed.assert_called()
        self.assert_unchanged()

    def test_unqualified_generated_schema_never_inherits_real_package_qualification(self):
        with self.assertRaisesRegex(WriteProofError, 'schema'):
            self.prepare()
        self.assert_no_grants()
        self.assert_unchanged()

    def test_wrong_library_identity_property_version_or_changed_schema_refuses_before_publication(self):
        for kind in ('library-id', 'property-version', 'schema'):
            with self.subTest(kind=kind):
                source = self.make_source(kind, 'fixture-negative')
                if kind != 'library-id':
                    connection = _connect(source)
                    try:
                        connection.execute("UPDATE djmdProperty SET DBVersion='7000'" if kind == 'property-version'
                                           else 'CREATE TABLE unqualified_extension(ID TEXT)')
                    finally:
                        connection.close()
                before = self.source_files(source)
                with self.fixture_qualification(), self.assertRaises(WriteProofError):
                    self.prepare(source=source, library_id='wrong' if kind == 'library-id' else 'fixture-negative')
                self.assertEqual(self.source_files(source), before)
                self.assert_no_grants()
        self.assert_unchanged()

    def test_missing_wrong_or_mixed_installed_versions_use_only_fake_fixture_app_roots(self):
        info = self.applications / 'rekordbox 6/rekordbox.app/Contents/Info.plist'
        for kind in ('missing', 'wrong', 'malformed', 'mixed'):
            with self.subTest(kind=kind):
                if kind == 'missing':
                    info.unlink()
                elif kind == 'wrong':
                    info.write_bytes(plistlib.dumps({'CFBundleShortVersionString': '7.0.0'}))
                elif kind == 'malformed':
                    info.write_bytes(plistlib.dumps({'CFBundleShortVersionString': '6.8'}))
                else:
                    info.write_bytes(plistlib.dumps({'CFBundleShortVersionString': catalog.APPLICATION_VERSION}))
                    self.fake_app('rekordbox 7', '7.0.0')
                with self.fixture_qualification(), self.assertRaises(WriteProofError):
                    self.prepare()
                self.assert_no_grants()
        self.assert_unchanged()

    def test_closed_native_guard_and_existing_physical_writer_refuse_before_copy(self):
        with mock.patch.object(admission, '_connect') as opened:
            with mock.patch.object(admission, '_closed', side_effect=WriteProofError('fixture native busy')):
                with self.assertRaises(WriteProofError):
                    self.prepare()
            with source_writer_ownership(self.source), self.assertRaises(WriteProofError):
                self.prepare()
            opened.assert_not_called()
        self.assert_no_grants()
        self.assert_unchanged()

    def test_source_replacement_after_copy_or_before_real_publisher_never_issues_a_grant(self):
        for boundary in ('after-copy', 'before-publish'):
            with self.subTest(boundary=boundary):
                source = self.make_source(boundary, 'fixture-replacement')
                retained = source.with_name('retained-original.db')

                def replace_source():
                    source.rename(retained)
                    source.write_bytes(retained.read_bytes())

                if boundary == 'after-copy':
                    from soundbox import rekordbox_db
                    original = rekordbox_db._copy_stable_snapshot

                    def interrupted_copy(*args, **kwargs):
                        result = original(*args, **kwargs)
                        replace_source()
                        return result

                    patch = mock.patch.object(rekordbox_db, '_copy_stable_snapshot', side_effect=interrupted_copy)
                else:
                    original = permissions.publish_permission_slots

                    def interrupted_publish(*args, **kwargs):
                        replace_source()
                        return original(*args, **kwargs)

                    patch = mock.patch.object(permissions, 'publish_permission_slots', side_effect=interrupted_publish)
                with self.fixture_qualification(), patch, self.assertRaises((WriteProofError, ConflictError)):
                    self.prepare(source=source, library_id='fixture-replacement')
                self.assertTrue(retained.exists())
                self.assertEqual(source.read_bytes(), retained.read_bytes())
                self.assert_no_grants()
        self.assert_unchanged()

    def test_lifecycle_departure_and_late_version_change_refuse_at_real_publication_boundary(self):
        for boundary in ('source-owner', 'lifecycle-before-publish', 'version-before-publish'):
            with self.subTest(boundary=boundary):
                guard = mock.Mock()
                if boundary == 'source-owner':
                    guard.side_effect = WriteProofError('fixture source departed')
                    patch = mock.patch.object(admission, '_closed', wraps=self.closed)
                else:
                    original = permissions.publish_permission_slots

                    def interrupted_publish(*args, **kwargs):
                        if boundary == 'lifecycle-before-publish':
                            guard.side_effect = WriteProofError('fixture newer intention')
                        else:
                            info = self.applications / 'rekordbox 6/rekordbox.app/Contents/Info.plist'
                            info.write_bytes(plistlib.dumps({'CFBundleShortVersionString': '7.0.0'}))
                        return original(*args, **kwargs)

                    patch = mock.patch.object(permissions, 'publish_permission_slots', side_effect=interrupted_publish)
                with self.fixture_qualification(), patch, self.assertRaises(WriteProofError):
                    self.prepare(guard=guard)
                self.assert_no_grants()
        self.assert_unchanged()

    def test_fresh_minor_six_and_side_by_side_six_apps_issue_the_actual_observed_version(self):
        for index, versions in enumerate((('6.6.0',), ('6.8.9',), ('6.6.0', '6.8.9'))):
            with self.subTest(versions=versions), self.fixture_qualification():
                self.fake_app('rekordbox 6', versions[0])
                for number, version in enumerate(versions[1:]):
                    self.fake_app('rekordbox fixture ' + str(number), version)
                data = self.root / ('Fresh user ' + str(index)) / 'Soundbox'
                area = state_io.StateArea(data)
                result = self.prepare(data=data, area=area)
                self.assertEqual({authority.application_version for authority in result}, {versions[-1]})
                self.assertTrue(all(authority.schema_sha256 == self.synthetic_schema
                                    and authority.database == str(self.source) for authority in result))
                for authority in result:
                    self.assertEqual(permissions.load_current_authority(data, self.source,
                        'fixture-A', authority.field, authority.profile), authority)
        self.assert_unchanged()

    def test_existing_older_six_grants_are_reused_byte_exact_after_supported_patch_change(self):
        self.fake_app('rekordbox 6', '6.8.7.0303')
        with self.fixture_qualification():
            older = self.prepare()
            self.assertEqual({authority.application_version for authority in older}, {'6.8.7.0303'})
            before = {path: (path.read_bytes(), path.stat().st_mtime_ns)
                      for path in self.data.rglob('*.json')}
            self.fake_app('rekordbox 6', '6.8.9')
            self.assertEqual(self.prepare(), older)
            self.assertEqual({path: (path.read_bytes(), path.stat().st_mtime_ns)
                              for path in self.data.rglob('*.json')}, before)
            self.assertEqual(self.authority(), older[0])
        self.assert_unchanged()

    def test_native_and_canonical_pending_recovery_stays_exact_and_blocks_grants(self):
        for name in ('transaction.json', 'grid-transaction', '.state-transaction', '.state-retired'):
            with self.subTest(name=name):
                if name.startswith('.'):
                    path = self.data / name
                    path.mkdir()
                    entry = path / 'preserved.bin'
                else:
                    root = shared_root(self.data, self.source, 'fixture-A')
                    root.mkdir(parents=True, exist_ok=True, mode=0o700)
                    path = root / name
                    if name == 'grid-transaction':
                        path.mkdir()
                        entry = path / 'preserved.bin'
                    else:
                        entry = path
                entry.write_bytes(b'unknown pending recovery must be retained')
                with self.fixture_qualification(), self.assertRaises((RecoveryRequired, WriteProofError, ValueError)):
                    self.prepare()
                self.assertEqual(entry.read_bytes(), b'unknown pending recovery must be retained')
                self.assert_no_grants()
                entry.unlink()
                if path.is_dir():
                    path.rmdir()
        self.assert_unchanged()

    def test_explicitly_revoked_legacy_slot_is_not_reenabled_or_replaced_by_save(self):
        authority = fields.FieldAuthority(str(self.source), 'fixture-A', self.synthetic_schema,
            'year', ordinary.PROFILE, False, format=fields.AUTHORITY_FORMAT_V3)
        path = self.data / fields.authority_filename('year', profile=ordinary.PROFILE)
        path.write_bytes(json.dumps(asdict(authority)).encode())
        before = path.read_bytes()
        with self.fixture_qualification(), self.assertRaises(WriteProofError):
            self.prepare()
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(list(self.data.rglob('authority.json')))
        self.assert_unchanged()

    def test_independent_sources_and_user_state_roots_never_borrow_each_others_grants(self):
        source_b = self.make_source('Blair 音楽', 'fixture-B')
        before_b = self.source_files(source_b)
        with self.fixture_qualification():
            a = self.prepare()
            self.assertIsNone(self.authority(source=source_b, library_id='fixture-B'))
            b = self.prepare(source=source_b, library_id='fixture-B')
            self.assertNotEqual(a[0].database, b[0].database)
            slots_a = permissions.capture_permission_catalog(self.data, self.source, 'fixture-A')
            original_a = slots_a.signature
            self.assertEqual(self.prepare(), a)
            self.assertEqual(permissions.capture_permission_catalog(self.data, self.source, 'fixture-A').signature,
                             original_a)
            other_data = self.root / 'Another user' / 'state'
            other_area = state_io.StateArea(other_data)
            self.assertIsNone(permissions.load_current_authority(other_data, self.source,
                                                                'fixture-A', 'year', ordinary.PROFILE))
            other = self.prepare(data=other_data, area=other_area)
            self.assertEqual(other, a)
            self.assertIsNone(permissions.load_current_authority(other_data, source_b,
                                                                'fixture-B', 'year', ordinary.PROFILE))
        self.assertEqual(self.source_files(source_b), before_b)
        self.assert_unchanged()

    def test_unqualified_fields_duplicate_pairs_and_foreign_area_cannot_create_grants(self):
        with self.fixture_qualification():
            for pairs in ((), self.pairs + self.pairs, (('title', fields.profile_for('title')),),
                          (('hot_cue_auto_load', fields.profile_for('hot_cue_auto_load')),)):
                with self.subTest(pairs=pairs), self.assertRaises(WriteProofError):
                    self.prepare(pairs=pairs)
            foreign_area = state_io.StateArea(self.root / 'foreign-state')
            with self.assertRaises(WriteProofError):
                self.prepare(area=foreign_area)
            with self.assertRaises(TypeError):
                admission.prepare_save_permissions(self.data, self.source, 'fixture-A', self.pairs,
                    area=self.area, guard=self.guard, accepted=True)
        self.assert_no_grants()
        self.assert_unchanged()

    def test_source_alias_and_parent_redirection_refuse_without_any_source_or_state_write(self):
        alias_root = self.root / 'redirected-source'
        alias_root.symlink_to(self.source.parent, target_is_directory=True)
        alias = alias_root / 'master.db'
        with self.fixture_qualification(), self.assertRaises(WriteProofError):
            self.prepare(source=alias)
        self.assert_no_grants()
        self.assert_unchanged()

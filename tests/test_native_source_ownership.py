"""Physical source exclusion on generated encrypted sources, never live libraries.

These cases cover concurrent cooperating writers only. Original lexical recovery
roots remain distinct; no cold alias recovery ownership is claimed or invented.
"""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from unittest import mock

from soundbox import native_source_ownership as ownership
from soundbox import rekordbox_cue_store as cues
from soundbox import rekordbox_metadata_field_store as fields
from soundbox import rekordbox_tags as tags
from soundbox.rekordbox_write import ConflictError, WriteProofError
from tests.test_rekordbox_write import _fixture


_CHILD = '''import json,sys
from pathlib import Path
from unittest import mock
from soundbox import rekordbox_tags as tags
from soundbox.rekordbox_write import WriteProofError
database,root,library,schema=sys.argv[1:]
authority=tags.TagWriteAuthority(database,library,schema)
with mock.patch.object(tags,'_assert_closed'),mock.patch.object(tags,'_installed_version',return_value=tags.NATIVE_VERSION):
    store=tags.LiveTagStore(authority,Path(root))
    try:
        with store._lock():
            connection=store._connect()
            try:
                connection.execute('BEGIN IMMEDIATE')
                rows=connection.execute('SELECT DBID,DBVersion FROM djmdProperty').fetchall()
                connection.rollback()
            finally:
                connection.close()
            store._guard()
        result={'admitted':True,'rows':rows}
    except WriteProofError as error:
        result={'admitted':False,'error':str(error)}
print(json.dumps(result))
'''


class PhysicalSourceOwnership(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / 'Source-Caf\u00e9' / 'master.db'
        self.source.parent.mkdir()
        connection = _fixture(self.source)
        self.schema = tags._schema(connection)
        connection.close()
        self.source.with_name('masterPlaylists6.xml').write_bytes(b'<generated preserved="yes"/>')
        self.enterContext(mock.patch.object(tags, '_assert_closed'))
        self.enterContext(mock.patch.object(tags, '_installed_version', return_value=tags.NATIVE_VERSION))
        self.enterContext(mock.patch.object(cues, '_closed'))
        self.enterContext(mock.patch.object(cues, '_installed_version', return_value=fields.APPLICATION_VERSION))
        self.authority = tags.TagWriteAuthority(str(self.source), 'synthetic-library', self.schema)

    def tag_store(self, source=None, name='tag-root'):
        return tags.LiveTagStore(replace(self.authority, database=str(source or self.source)), self.root / name)

    def field_store(self, source=None, name='field-root'):
        authority = fields.FieldAuthority(str(source or self.source), 'synthetic-library', self.schema,
            'year', fields.profile_for('year'), True)
        return fields.SourceMetadataFieldStore(authority, self.root / name)

    def aliases(self):
        names = (self.source.parent.name.lower(), unicodedata.normalize('NFD', self.source.parent.name))
        result = [self.root / name / 'master.db' for name in names]
        for alias in result:
            self.assertNotEqual(str(alias), str(self.source))
            self.assertEqual(alias, alias.resolve(), 'Supported host must retain guard-accepted physical aliases')
            self.assertEqual((alias.stat().st_dev, alias.stat().st_ino),
                             (self.source.stat().st_dev, self.source.stat().st_ino))
        return result

    def child(self, source, name):
        result = subprocess.run((sys.executable, '-c', _CHILD, str(source), str(self.root / name),
            self.authority.library_id, self.schema), capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_real_field_lease_excludes_tag_child_across_case_and_unicode_physical_aliases(self):
        writer = self.field_store()
        before = hashlib.sha256(self.source.read_bytes()).hexdigest()
        original_root = writer.root
        for index, alias in enumerate((self.source, *self.aliases())):
            with self.subTest(alias=alias):
                with writer.lease._lock():
                    result = self.child(alias, 'child-' + str(index))
                    self.assertFalse(result['admitted'], 'Two real writer lanes admitted one physical source')
                    self.assertIn('Another rekordbox operation', result['error'])
                self.assertTrue(self.child(alias, 'after-' + str(index))['admitted'])
        self.assertEqual(writer.root, original_root)
        self.assertEqual(str(writer.authority.database), str(self.source))
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), before)
        self.assertFalse(list(self.root.rglob('transaction.json')))

    def test_tag_and_shared_field_lanes_contend_in_both_directions_with_distinct_roots(self):
        tag = self.tag_store()
        field = self.field_store().lease
        self.assertNotEqual(tag.root, field.root)
        for first, second in ((tag, field), (field, tag)):
            with self.subTest(first=type(first).__name__):
                with first._lock():
                    with self.assertRaisesRegex(WriteProofError, 'Another rekordbox operation'):
                        with second._lock():
                            self.fail('Cross-domain physical writer exclusion failed')
                    self.assertIsNone(second._source_ownership)
                with second._lock():
                    second._guard()
                self.assertIsNone(first._source_ownership)

    def test_directory_mutex_survives_actual_sqlcipher_begin_rollback_read_and_connection_close(self):
        store = self.field_store().lease
        contender = self.tag_store(name='independent-root')
        before = self.source.read_bytes()
        with store._lock():
            owner = store._source_ownership
            for statement in ('BEGIN', 'BEGIN IMMEDIATE'):
                connection = store._connect()
                try:
                    connection.execute(statement)
                    self.assertEqual(connection.execute('SELECT DBID FROM djmdProperty').fetchone(),
                                     ('synthetic-library',))
                    with self.assertRaises(WriteProofError):
                        with contender._lock():
                            self.fail('SQLCipher open released physical writer ownership')
                    connection.rollback()
                finally:
                    connection.close()
                owner.verify()
                with self.assertRaises(WriteProofError):
                    with contender._lock():
                        self.fail('SQLCipher close released physical writer ownership')
        with self.assertRaisesRegex(WriteProofError, 'retired'):
            owner.verify()
        with contender._lock():
            contender._guard()
        self.assertEqual(self.source.read_bytes(), before)
        self.assertFalse(any(self.source.with_name('master.db' + suffix).exists()
                             for suffix in ('-wal', '-shm', '-journal')))

    def test_independent_physical_parent_remains_admissible_during_another_source_owner(self):
        other = self.root / 'Independent' / 'master.db'
        other.parent.mkdir()
        other.write_bytes(self.source.read_bytes())
        with ownership.source_writer_ownership(self.source):
            with ownership.source_writer_ownership(other) as owner:
                owner.verify()
            result = self.child(other, 'other-root')
            self.assertTrue(result['admitted'])

    def test_equal_byte_source_replacement_refuses_owner_and_preserves_both_entities(self):
        before = self.source.read_bytes()
        retired = self.source.with_name('retained-master.db')
        with self.assertRaises(ConflictError):
            with ownership.source_writer_ownership(self.source) as owner:
                self.source.rename(retired)
                self.source.write_bytes(before)
                with self.assertRaises(ConflictError):
                    owner.verify()
        self.assertEqual((self.source.read_bytes(), retired.read_bytes()), (before, before))
        with ownership.source_writer_ownership(self.source) as replacement:
            replacement.verify()

    def test_equal_byte_parent_replacement_refuses_owner_without_retiring_foreign_source(self):
        before = self.source.read_bytes()
        retired = self.root / 'retained-source'
        with self.assertRaises(ConflictError):
            with ownership.source_writer_ownership(self.source) as owner:
                self.source.parent.rename(retired)
                self.source.parent.mkdir()
                self.source.write_bytes(before)
                with self.assertRaises(ConflictError):
                    owner.verify()
        self.assertEqual((self.source.read_bytes(), (retired / 'master.db').read_bytes()), (before, before))
        with ownership.source_writer_ownership(self.source) as replacement:
            replacement.verify()

    def test_real_guards_detect_path_replacement_before_another_connection(self):
        store = self.tag_store()
        before = self.source.read_bytes()
        moved = self.source.with_name('retained-master.db')
        with self.assertRaises(ConflictError):
            with store._lock():
                self.source.rename(moved)
                self.source.write_bytes(before)
                with self.assertRaises(ConflictError):
                    store._guard()
                with self.assertRaises(ConflictError):
                    store._connect()
        self.assertIsNone(store._source_ownership)
        self.assertEqual((moved.read_bytes(), self.source.read_bytes()), (before, before))

    def test_source_replacement_inside_sqlcipher_keying_is_rejected_and_connection_closed(self):
        from soundbox import native_cipher
        store = self.tag_store()
        original = native_cipher.key_connection
        before = self.source.read_bytes()
        moved = self.source.with_name('retained-master.db')
        opened = []

        def replace_after_key(connection):
            original(connection)
            opened.append(connection)
            self.source.rename(moved)
            self.source.write_bytes(before)

        with self.assertRaises(ConflictError):
            with store._lock():
                with mock.patch.object(native_cipher, 'key_connection', replace_after_key):
                    with self.assertRaises(ConflictError):
                        store._connect()
        self.assertEqual(len(opened), 1)
        with self.assertRaisesRegex(Exception, 'closed'):
            opened[0].execute('SELECT 1')
        self.assertEqual((moved.read_bytes(), self.source.read_bytes()), (before, before))

    def test_failed_legacy_root_lock_releases_physical_owner_and_retains_legacy_lock(self):
        import fcntl
        store = self.tag_store()
        path = store.root / 'writer.lock'
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(WriteProofError, 'Another tag operation'):
                with store._lock():
                    self.fail('The preexisting lexical lock was ignored')
            self.assertIsNone(store._source_ownership)
            with ownership.source_writer_ownership(self.source) as owner:
                owner.verify()
            with self.assertRaises(BlockingIOError):
                check = os.open(path, os.O_RDWR)
                try:
                    fcntl.flock(check, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(check)
        finally:
            os.close(descriptor)
        with store._lock():
            store._guard()

    def test_body_failure_releases_source_and_original_recovery_lock(self):
        store = self.field_store().lease
        with self.assertRaisesRegex(RuntimeError, 'generated owner failure'):
            with store._lock():
                owner = store._source_ownership
                raise RuntimeError('generated owner failure')
        with self.assertRaises(WriteProofError):
            owner.verify()
        self.assertIsNone(store._source_ownership)
        with store._lock():
            store._guard()

    def test_symlinks_hardlinks_wrong_name_directory_and_fifo_cannot_gain_a_source_owner(self):
        parent_link = self.root / 'parent-link'
        parent_link.symlink_to(self.source.parent, target_is_directory=True)
        leaf_dir = self.root / 'leaf-link'
        leaf_dir.mkdir()
        (leaf_dir / 'master.db').symlink_to(self.source)
        wrong = self.source.with_name('another.db')
        wrong.write_bytes(self.source.read_bytes())
        directory = self.root / 'directory-source' / 'master.db'
        directory.mkdir(parents=True)
        for path in (parent_link / 'master.db', leaf_dir / 'master.db', wrong, directory):
            with self.subTest(path=path), self.assertRaises((WriteProofError, OSError)):
                with ownership.source_writer_ownership(path):
                    self.fail('Unsupported source acquired writer ownership')
        hardlink = self.root / 'hardlink.db'
        os.link(self.source, hardlink)
        with self.assertRaises(WriteProofError):
            with ownership.source_writer_ownership(self.source):
                self.fail('Multiply linked database acquired ownership')
        hardlink.unlink()
        fifo = self.root / 'fifo' / 'master.db'
        fifo.parent.mkdir()
        os.mkfifo(fifo)
        code = '''import sys
from pathlib import Path
from soundbox.native_source_ownership import source_writer_ownership
from soundbox.rekordbox_write import WriteProofError
try:
    with source_writer_ownership(Path(sys.argv[1])):
        raise AssertionError('FIFO admitted')
except WriteProofError:
    print('refused')
'''
        result = subprocess.run((sys.executable, '-c', code, str(fifo)),
                                capture_output=True, text=True, timeout=10)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, 'refused'), result.stderr)
        with ownership.source_writer_ownership(self.source) as owner:
            owner.verify()

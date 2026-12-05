"""Generated source-scoped permission slots, without native DB qualification.

Source files here are opaque disposable bytes. These tests establish repository
isolation/publication/recovery, never recipient eligibility or source SQL proof.
"""
from dataclasses import asdict, replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from soundbox import metadata_permission_repository as permissions
from soundbox import metadata_protocol_catalog as catalog
from soundbox import rekordbox_metadata_field_store as fields
from soundbox import state_io
from soundbox.rekordbox_write import WriteProofError


class InterruptedPublication(BaseException):
    pass


class MetadataPermissionRepository(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data = self.root / 'Alex café' / 'Library' / 'Application Support' / 'Soundbox'
        self.data.mkdir(parents=True)
        self.area = state_io.StateArea(self.data)
        self.source_a = self.make_source('Collection A')
        self.source_b = self.make_source('Another user / 音楽')
        self.data.joinpath('library.json').write_bytes(b'{"settings":{"retained":"curation"}}')
        self.data.joinpath('preferences.json').write_bytes(b'{"user":"untouched"}')
        self.original_state = {name: (self.data / name).read_bytes()
                               for name in ('library.json', 'preferences.json')}

    def make_source(self, name):
        path = self.root / name / 'rekordbox' / 'master.db'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'opaque generated source, never a native database')
        return path

    def authority(self, source=None, *, field='year', profile=None):
        selected_profile = profile or fields.profile_for(field)
        return fields.FieldAuthority(str(source or self.source_a), 'same-generated-DBID',
            catalog.SCHEMA_SHA256, field, selected_profile, True,
            format=fields.profile_formats(selected_profile)[2])

    def capture(self, authority, *, data=None):
        return permissions.capture_permission_slot(data or self.data, authority.database,
            authority.library_id, authority.field, authority.profile)

    def publish(self, authority, *, data=None, area=None, guard=None):
        slot = self.capture(authority, data=data)
        result = permissions.publish_permission_slots((slot,), (authority,),
            area=area or self.area, guard=guard or (lambda: None))
        self.assertEqual(result, (authority,))
        return self.capture(authority, data=data)

    def load(self, authority, *, data=None):
        return permissions.load_current_authority(data or self.data, authority.database,
            authority.library_id, authority.field, authority.profile)

    def legacy(self, authority):
        path = self.data / fields.authority_filename(authority.field, profile=authority.profile)
        path.write_bytes(json.dumps(asdict(authority), indent=2).encode())
        path.chmod(0o600)
        return path

    def assert_state_unchanged(self):
        self.assertEqual({name: (self.data / name).read_bytes() for name in self.original_state},
                         self.original_state)

    def test_independent_unicode_user_roots_and_libraries_retain_positive_a_b_a(self):
        a = self.authority()
        b = self.authority(self.source_b)
        slot_a = self.publish(a)
        original_a = (slot_a.scoped.raw, slot_a.descriptor.raw)
        slot_b = self.publish(b)
        self.assertNotEqual(slot_a.scoped.path.parent, slot_b.scoped.path.parent)
        for selected in (a, b, a):
            self.assertEqual(self.load(selected), selected)
            self.assertEqual(permissions.authority_from_slot(self.capture(selected)), selected)
        self.assertEqual((self.capture(a).scoped.raw, self.capture(a).descriptor.raw), original_a)
        other_data = self.root / 'Blair 音楽' / 'Library' / 'Application Support' / 'Soundbox'
        other_data.mkdir(parents=True)
        other_area = state_io.StateArea(other_data)
        self.assertIsNone(self.load(a, data=other_data))
        self.publish(a, data=other_data, area=other_area)
        self.assertEqual(self.load(a, data=other_data), a)
        self.assertIsNone(self.load(b, data=other_data))
        original_b = (slot_b.scoped.path.read_bytes(), slot_b.descriptor.path.read_bytes())
        slot_a.scoped.path.write_text(json.dumps(asdict(replace(a, accepted=False))))
        self.assertIsNone(self.load(a))
        self.assertEqual(self.load(b), b)
        self.assertEqual(self.load(a, data=other_data), a)
        self.assertEqual((slot_b.scoped.path.read_bytes(), slot_b.descriptor.path.read_bytes()), original_b)
        self.assert_state_unchanged()

    def test_foreign_legacy_permission_remains_byte_exact_when_new_source_is_admitted(self):
        a = self.authority()
        b = self.authority(self.source_b)
        legacy = self.legacy(a)
        original = legacy.read_bytes()
        self.assertEqual(self.load(a), a)
        self.assertEqual(permissions.permission_slot_state(self.capture(b)), 'other-library')
        self.publish(b)
        self.assertEqual(self.load(b), b)
        self.assertEqual(self.load(a), a)
        self.assertEqual(legacy.read_bytes(), original)
        self.assert_state_unchanged()

    def test_disabled_incomplete_and_malformed_scoped_slots_never_fall_back_or_reenable(self):
        for kind in ('disabled', 'authority-missing', 'descriptor-missing', 'malformed', 'extra-entry'):
            with self.subTest(kind=kind):
                authority = self.authority(self.make_source(kind))
                legacy = self.legacy(authority)
                legacy_bytes = legacy.read_bytes()
                # A foreign singleton allows a separate first scoped grant.
                legacy.write_bytes(json.dumps(asdict(replace(authority,
                    database=str(self.source_b)))).encode())
                slot = self.publish(authority)
                legacy.write_bytes(legacy_bytes)
                if kind == 'disabled':
                    slot.scoped.path.write_text(json.dumps(asdict(replace(authority, accepted=False))))
                elif kind == 'authority-missing':
                    slot.scoped.path.unlink()
                elif kind == 'descriptor-missing':
                    slot.descriptor.path.unlink()
                elif kind == 'malformed':
                    slot.scoped.path.write_bytes(b'{not-json')
                else:
                    slot.scoped.path.with_name('unknown.json').write_bytes(b'foreign')
                before = {p.name: p.read_bytes() for p in slot.scoped.path.parent.iterdir()}
                fresh = self.capture(authority)
                self.assertTrue(fresh.scoped_precedence)
                self.assertIsNone(self.load(authority))
                with self.assertRaises(WriteProofError):
                    permissions.publish_permission_slots((fresh,), (authority,),
                        area=self.area, guard=lambda: None)
                self.assertEqual({p.name: p.read_bytes() for p in slot.scoped.path.parent.iterdir()}, before)
                self.assertEqual(legacy.read_bytes(), legacy_bytes)

    def test_source_copy_replacement_and_parent_replacement_invalidate_scoped_grant(self):
        authority = self.authority()
        self.publish(authority)
        original = self.source_a.read_bytes()
        retained = self.source_a.with_name('retained-original.db')
        self.source_a.rename(retained)
        self.source_a.write_bytes(original)
        self.assertIsNone(self.load(authority))
        self.source_a.unlink()
        retained.rename(self.source_a)
        self.assertEqual(self.load(authority), authority)
        parent = self.source_a.parent
        retained_parent = parent.with_name('retained-parent')
        parent.rename(retained_parent)
        parent.mkdir()
        # Move the same inode back under a different parent: source alone is insufficient.
        retained_parent.joinpath('master.db').rename(self.source_a)
        self.assertIsNone(self.load(authority))

    def test_source_or_parent_symlink_never_receives_scoped_permission(self):
        for kind in ('source', 'parent'):
            with self.subTest(kind=kind):
                target = self.make_source('real-' + kind)
                if kind == 'source':
                    alias = self.root / 'linked-source' / 'master.db'
                    alias.parent.mkdir()
                    alias.symlink_to(target)
                else:
                    parent_alias = self.root / 'redirected-parent'
                    parent_alias.symlink_to(target.parent, target_is_directory=True)
                    alias = parent_alias / 'master.db'
                authority = self.authority(alias)
                with self.assertRaises((OSError, WriteProofError)):
                    self.publish(authority)
                self.assertIsNone(self.load(authority))
                self.assertEqual(target.read_bytes(), b'opaque generated source, never a native database')
        self.assert_state_unchanged()

    def test_changed_captured_slot_or_data_parent_refuses_without_overwriting_foreign_bytes(self):
        authority = self.authority()
        slot = self.capture(authority)
        foreign = self.legacy(replace(authority, database=str(self.source_b)))
        expected = foreign.read_bytes()
        with self.assertRaises(WriteProofError):
            permissions.publish_permission_slots((slot,), (authority,), area=self.area, guard=lambda: None)
        self.assertEqual(foreign.read_bytes(), expected)
        fresh = self.capture(authority)
        retained = self.data.with_name('retained-Soundbox')
        self.data.rename(retained)
        self.data.mkdir()
        self.data.joinpath(foreign.name).write_bytes(expected)
        with self.assertRaises(WriteProofError):
            permissions.publish_permission_slots((fresh,), (authority,), area=self.area, guard=lambda: None)
        self.assertEqual(self.data.joinpath(foreign.name).read_bytes(), expected)
        self.assertEqual(retained.joinpath(foreign.name).read_bytes(), expected)

    def test_final_guard_foreign_occupant_is_preserved_before_any_publication(self):
        authority = self.authority()
        slot = self.capture(authority)
        foreign = b'foreign slot must never be overwritten'
        calls = []

        def guard():
            calls.append(True)
            if len(calls) == 2:
                slot.scoped.path.write_bytes(foreign)

        with self.assertRaises(WriteProofError):
            permissions.publish_permission_slots((slot,), (authority,), area=self.area, guard=guard)
        self.assertEqual(slot.scoped.path.read_bytes(), foreign)
        self.assertFalse(slot.descriptor.path.exists())
        self.assert_state_unchanged()

    def test_descriptor_physical_identity_types_and_qualification_digest_are_exact(self):
        authority = self.authority()
        slot = self.publish(authority)
        original = slot.descriptor.path.read_bytes()
        body = json.loads(original)
        for field, value in (('source_identity', [float(v) for v in body['source_identity']]),
                             ('parent_identity', [float(v) for v in body['parent_identity']]),
                             ('qualification_sha256', '0' * 64),
                             ('schema_sha256', '0' * 64), ('unexpected', True)):
            with self.subTest(field=field):
                slot.descriptor.path.write_text(json.dumps({**body, field: value}))
                self.assertIsNone(self.load(authority))
                self.assertEqual(slot.scoped.path.read_bytes(), slot.scoped.raw)
        slot.descriptor.path.write_bytes(original)
        self.assertEqual(self.load(authority), authority)

    def test_stage_failure_keeps_state_exact_and_permanent_incomplete_marker(self):
        authority = self.authority()
        slot = self.capture(authority)
        real_atomic = state_io.atomic_bytes

        def full_disk(path, value):
            if path.name == 'new-0':
                raise OSError('generated full disk')
            return real_atomic(path, value)

        with mock.patch.object(state_io, 'atomic_bytes', side_effect=full_disk):
            with self.assertRaises(OSError):
                permissions.publish_permission_slots((slot,), (authority,), area=self.area, guard=lambda: None)
        self.assertFalse(self.area.journal.exists())
        fresh = self.capture(authority)
        self.assertTrue(fresh.scoped_precedence)
        self.assertEqual(permissions.permission_slot_state(fresh), 'incomplete')
        self.assertIsNone(self.load(authority))
        with self.assertRaises(WriteProofError):
            self.publish(authority)
        self.assert_state_unchanged()

    def test_process_loss_retains_real_statearea_journal_then_recovers_without_legacy_resurrection(self):
        authority = self.authority()
        slot = self.capture(authority)
        real_replace = state_io.os.replace

        def interrupt(source, destination):
            result = real_replace(source, destination)
            if Path(source).name == 'new-0':
                raise InterruptedPublication()
            return result

        with mock.patch.object(state_io.os, 'replace', side_effect=interrupt):
            with self.assertRaises(InterruptedPublication):
                permissions.publish_permission_slots((slot,), (authority,), area=self.area, guard=lambda: None)
        self.assertTrue(self.area.journal.exists())
        self.assertFalse(self.area.journal.joinpath('committed').exists())
        self.assertIsNone(self.load(authority))
        with self.assertRaises(WriteProofError):
            self.publish(authority)
        # Startup owns recovery; repository publication never constructs this area.
        state_io.StateArea(self.data)
        self.assertFalse(self.area.journal.exists())
        self.assertFalse(self.area.retired.exists())
        self.assertEqual(permissions.permission_slot_state(self.capture(authority)), 'incomplete')
        self.legacy(authority)
        self.assertIsNone(self.load(authority))
        self.assert_state_unchanged()

    def test_independent_readback_failure_keeps_complete_published_state_honestly(self):
        authority = self.authority()
        slot = self.capture(authority)
        with mock.patch.object(permissions, 'load_current_authority', return_value=None):
            with self.assertRaises(WriteProofError):
                permissions.publish_permission_slots((slot,), (authority,), area=self.area, guard=lambda: None)
        self.assertEqual(self.load(authority), authority)
        self.assertFalse(self.area.journal.exists())
        self.assert_state_unchanged()

    def test_guard_failure_before_work_and_wrong_state_area_never_publish(self):
        authority = self.authority()
        slot = self.capture(authority)
        with self.assertRaises(WriteProofError):
            permissions.publish_permission_slots((slot,), (authority,), area=self.area,
                guard=mock.Mock(side_effect=WriteProofError('generation changed')))
        self.assertFalse(slot.scoped.path.parent.exists())
        other = self.root / 'other-area'
        other.mkdir()
        with self.assertRaises(WriteProofError):
            permissions.publish_permission_slots((slot,), (authority,),
                area=state_io.StateArea(other), guard=lambda: None)
        self.assertFalse(slot.scoped.path.parent.exists())
        self.assert_state_unchanged()

    def test_permission_publication_does_not_open_source_sql_or_construct_a_statearea(self):
        authority = self.authority()
        with mock.patch('soundbox.rekordbox_write._connect',
                        side_effect=AssertionError('repository attempted source SQL')), \
                mock.patch.object(permissions, 'StateArea',
                                  side_effect=AssertionError('repository attempted live recovery')):
            slot = self.publish(authority)
        self.assertEqual(self.load(authority), authority)
        self.assertEqual(set(json.loads(slot.descriptor.raw)),
            {'format', 'database', 'library_id', 'field', 'profile', 'application_version',
             'schema_sha256', 'qualification_sha256', 'source_identity', 'parent_identity'})
        self.assertEqual(slot.scoped.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(slot.descriptor.path.stat().st_mode & 0o777, 0o600)
        self.assert_state_unchanged()

    def test_each_released_pair_keeps_exact_format_and_independent_slot(self):
        pairs = catalog.qualified_pairs()
        expected = {}
        for field, profile in pairs:
            with self.subTest(field=field, profile=profile):
                authority = self.authority(field=field, profile=profile)
                slot = self.publish(authority)
                self.assertEqual(permissions.decode_authority(slot.scoped.raw), authority)
                self.assertEqual(self.load(authority), authority)
                expected[field, profile] = authority
        self.assertEqual(permissions.capture_permission_catalog(self.data,
            str(self.source_a), 'same-generated-DBID').authorities, expected)
        self.assert_state_unchanged()

    def test_disabled_or_unknown_legacy_occupants_are_never_overwritten_or_promoted(self):
        authority = self.authority()
        legacy = self.legacy(authority)
        for raw in (json.dumps(asdict(replace(authority, accepted=False))).encode(),
                    b'{unknown', json.dumps({**asdict(authority), 'unexpected': True}).encode()):
            with self.subTest(raw=raw[:60]):
                legacy.write_bytes(raw)
                slot = self.capture(authority)
                with self.assertRaises(WriteProofError):
                    permissions.publish_permission_slots((slot,), (authority,),
                        area=self.area, guard=lambda: None)
                self.assertEqual(legacy.read_bytes(), raw)
                self.assertFalse(slot.scoped.path.parent.exists())
                self.assertIsNone(self.load(authority))


if __name__ == '__main__':
    unittest.main()

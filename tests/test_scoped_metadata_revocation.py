"""Scoped permission revocation preserves every independently owned entity.

Opaque generated sources exercise namespace rules; one encrypted fixture also
uses the real source/recovery lease. Neither establishes native qualification.
"""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import stat
import unittest
from unittest import mock

from soundbox import metadata_permission_lifecycle as lifecycle
from soundbox import metadata_permission_repository as repository
from soundbox.native_source_ownership import source_writer_ownership
from soundbox.rekordbox_write import WriteProofError
from soundbox.state_io import StateArea
from tests import test_metadata_permission_repository as fixtures
from tests import test_rekordbox_metadata_field_store as encrypted_fixture


class ScopedMetadataRevocation(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.MetadataPermissionRepository()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.authority = self.case.authority()
        self.slot = self.case.publish(self.authority)
        self.legacy = self.case.legacy(self.authority)
        self.legacy_bytes = self.legacy.read_bytes()

    def capture(self):
        return lifecycle.capture_permission(self.case.data, self.authority)

    def revoke(self, capture=None, guard=None):
        with source_writer_ownership(Path(self.authority.database)) as owner:
            def current():
                owner.verify()
                if guard is not None:
                    guard()
            return lifecycle.revoke_permission(capture or self.capture(), guard=current)

    def stage(self):
        stages = tuple(self.slot.scoped.path.parent.glob('.authority.json.revoke-*'))
        self.assertEqual(len(stages), 1)
        return stages[0]

    def no_stages(self):
        self.assertFalse(tuple(self.slot.scoped.path.parent.glob('.authority.json.revoke-*')))

    def assert_legacy_and_state(self):
        self.assertEqual(self.legacy.read_bytes(), self.legacy_bytes)
        self.case.assert_state_unchanged()

    def test_settings_like_capture_disables_only_selected_scoped_grant_and_keeps_other_library_exact(self):
        other = self.case.authority(self.case.source_b)
        other_slot = self.case.publish(other)
        retained = (other_slot.scoped.raw, other_slot.descriptor.raw)
        descriptor = self.slot.descriptor.path.read_bytes()
        capture = self.capture()
        self.assertEqual(capture.namespace.active_file.path, self.slot.scoped.path)
        self.assertEqual(capture.parent_identity, self.slot.directories[-1].identity)
        result = self.revoke(capture)
        self.assertEqual(result.authority, replace(self.authority, accepted=False))
        self.assertEqual(result.previous_sha256, hashlib.sha256(capture.raw).hexdigest())
        self.assertEqual(result.disabled_sha256,
                         hashlib.sha256(self.slot.scoped.path.read_bytes()).hexdigest())
        self.assertFalse(json.loads(self.slot.scoped.path.read_bytes())['accepted'])
        self.assertEqual(self.slot.descriptor.path.read_bytes(), descriptor)
        self.assertIsNone(self.case.load(self.authority))
        self.assertEqual(self.case.load(other), other)
        self.assertEqual((other_slot.scoped.path.read_bytes(), other_slot.descriptor.path.read_bytes()), retained)
        self.assert_legacy_and_state()
        self.no_stages()

    def test_disabled_or_incomplete_scoped_marker_cannot_capture_accepted_legacy_permission(self):
        self.revoke()
        with self.assertRaises(WriteProofError):
            self.capture()
        self.slot.scoped.path.unlink()
        with self.assertRaises(WriteProofError):
            self.capture()
        self.assertIsNone(self.case.load(self.authority))
        self.assertTrue(self.slot.scoped.path.parent.exists())
        self.assert_legacy_and_state()

    def test_same_bytes_new_slot_entity_after_capture_is_not_adopted(self):
        capture = self.capture()
        retained = self.slot.scoped.path.with_name('retained-authority.json')
        self.slot.scoped.path.rename(retained)
        self.slot.scoped.path.write_bytes(capture.raw)
        with self.assertRaises(WriteProofError):
            self.revoke(capture)
        self.assertEqual(self.slot.scoped.path.read_bytes(), capture.raw)
        self.assertEqual(retained.read_bytes(), capture.raw)
        self.assert_legacy_and_state()

    def test_descriptor_replacement_at_final_guard_preserves_foreign_bytes(self):
        capture = self.capture()
        calls = []
        foreign = b'foreign descriptor must remain'

        def guard():
            calls.append(True)
            if len(calls) == 2:
                self.slot.descriptor.path.write_bytes(foreign)

        with self.assertRaises(WriteProofError):
            self.revoke(capture, guard)
        self.assertEqual(self.slot.descriptor.path.read_bytes(), foreign)
        self.assertEqual(self.slot.scoped.path.read_bytes(), capture.raw)
        self.assert_legacy_and_state()
        self.no_stages()

    def test_pair_parent_redirect_at_final_guard_does_not_touch_replacement_namespace(self):
        capture = self.capture()
        pair = self.slot.scoped.path.parent
        retained = pair.with_name(pair.name + '-retained')
        calls = []

        def guard():
            calls.append(True)
            if len(calls) == 2:
                pair.rename(retained)
                pair.symlink_to(retained, target_is_directory=True)

        with self.assertRaises((OSError, WriteProofError)):
            self.revoke(capture, guard)
        self.assertTrue(pair.is_symlink())
        self.assertEqual(retained.joinpath('authority.json').read_bytes(), capture.raw)
        self.assertFalse(tuple(retained.glob('.authority.json.revoke-*')))
        self.assert_legacy_and_state()

    def test_source_same_bytes_replacement_after_capture_cannot_revoke_a_new_source(self):
        capture = self.capture()
        source = Path(self.authority.database)
        retained = source.with_name('retained-original.db')
        raw = source.read_bytes()
        source.rename(retained)
        source.write_bytes(raw)
        with self.assertRaises(WriteProofError):
            self.revoke(capture)
        self.assertEqual(self.slot.scoped.path.read_bytes(), capture.raw)
        self.assertEqual((source.read_bytes(), retained.read_bytes()), (raw, raw))
        self.assertIsNone(self.case.load(self.authority))
        self.assert_legacy_and_state()

    def test_same_source_inode_under_replaced_parent_cannot_inherit_captured_binding(self):
        capture = self.capture()
        source = Path(self.authority.database)
        parent = source.parent
        retained = parent.with_name('retained-source-parent')
        inode = source.stat().st_ino
        parent.rename(retained)
        parent.mkdir()
        retained.joinpath('master.db').rename(source)
        self.assertEqual(source.stat().st_ino, inode)
        with self.assertRaises(WriteProofError):
            self.revoke(capture)
        self.assertEqual(self.slot.scoped.path.read_bytes(), capture.raw)
        self.assertIsNone(self.case.load(self.authority))
        self.assert_legacy_and_state()

    def test_foreign_pair_entry_at_final_guard_never_gets_excluded_as_the_owned_stage(self):
        capture = self.capture()
        foreign = self.slot.scoped.path.with_name('foreign-stage.json')
        calls = []

        def guard():
            calls.append(True)
            if len(calls) == 2:
                foreign.write_bytes(b'foreign must stay exact')

        with self.assertRaises(WriteProofError):
            self.revoke(capture, guard)
        self.assertEqual(foreign.read_bytes(), b'foreign must stay exact')
        self.assertEqual(self.slot.scoped.path.read_bytes(), capture.raw)
        self.assert_legacy_and_state()
        self.no_stages()

    def test_same_name_foreign_stage_replacement_is_preserved_and_cannot_publish(self):
        capture = self.capture()
        calls = []
        foreign = b'foreign stage replacement'
        retained = self.case.root / 'retained-owned-stage'
        replacement = []

        def guard():
            calls.append(True)
            if len(calls) == 2:
                stage = self.stage()
                stage.rename(retained)
                stage.write_bytes(foreign)
                replacement.append(stage)

        with self.assertRaises(WriteProofError):
            self.revoke(capture, guard)
        self.assertEqual(replacement[0].read_bytes(), foreign)
        self.assertFalse(json.loads(retained.read_bytes())['accepted'])
        self.assertEqual(self.slot.scoped.path.read_bytes(), capture.raw)
        self.assert_legacy_and_state()

    def test_modified_owned_stage_is_rejected_before_replacing_the_accepted_grant(self):
        capture = self.capture()
        calls = []

        def guard():
            calls.append(True)
            if len(calls) == 2:
                self.stage().write_bytes(b'corrupted incomplete stage')

        with self.assertRaises(WriteProofError):
            self.revoke(capture, guard)
        self.assertEqual(self.slot.scoped.path.read_bytes(), capture.raw)
        self.assertEqual(self.case.load(self.authority), self.authority)
        self.assert_legacy_and_state()
        self.no_stages()

    def test_stage_fsync_or_lifecycle_failure_preserves_original_accepted_slot(self):
        capture = self.capture()
        for boundary in ('first-guard', 'last-guard', 'stage-fsync'):
            with self.subTest(boundary=boundary):
                calls = []

                def guard():
                    calls.append(True)
                    if boundary == 'first-guard' or boundary == 'last-guard' and len(calls) == 2:
                        raise WriteProofError('generated stale lifecycle owner')

                if boundary == 'stage-fsync':
                    with mock.patch.object(lifecycle.os, 'fsync', side_effect=OSError('generated full disk')):
                        with self.assertRaises(OSError):
                            self.revoke(capture, guard)
                else:
                    with self.assertRaises(WriteProofError):
                        self.revoke(capture, guard)
                self.assertEqual(self.slot.scoped.path.read_bytes(), capture.raw)
                self.assertEqual(self.case.load(self.authority), self.authority)
                self.no_stages()
        self.assert_legacy_and_state()

    def test_directory_fsync_failure_after_publish_never_restores_accepted_payload(self):
        original = lifecycle.os.fsync

        def fsync(descriptor):
            if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                raise OSError('generated directory durability failure')
            return original(descriptor)

        with mock.patch.object(lifecycle.os, 'fsync', side_effect=fsync):
            with self.assertRaises(OSError):
                self.revoke()
        self.assertFalse(json.loads(self.slot.scoped.path.read_bytes())['accepted'])
        self.assertIsNone(self.case.load(self.authority))
        with self.assertRaises(WriteProofError):
            self.capture()
        self.assert_legacy_and_state()
        self.no_stages()

    def test_independent_disabled_readback_failure_never_rolls_back_to_accepted_or_legacy(self):
        original = lifecycle._read_slot

        def read(root, authority):
            if authority.accepted is False:
                raise OSError('generated disabled readback failure')
            return original(root, authority)

        with mock.patch.object(lifecycle, '_read_slot', side_effect=read):
            with self.assertRaises(OSError):
                self.revoke()
        self.assertFalse(json.loads(self.slot.scoped.path.read_bytes())['accepted'])
        self.assertIsNone(self.case.load(self.authority))
        self.assert_legacy_and_state()
        self.no_stages()

    def test_publisher_and_revoker_share_one_appdata_mutation_mutex(self):
        capture = self.capture()
        other = self.case.authority(self.case.source_b)
        other_capture = self.case.capture(other)

        def publisher_guard():
            with self.assertRaisesRegex(WriteProofError, 'Another metadata permission operation'):
                self.revoke(capture)

        repository.publish_permission_slots((other_capture,), (other,),
            area=self.case.area, guard=publisher_guard)
        self.assertEqual(self.case.load(self.authority), self.authority)
        third = self.case.authority(self.case.make_source('Third library'))
        third_capture = self.case.capture(third)

        def revoker_guard():
            with self.assertRaisesRegex(WriteProofError, 'Another metadata permission operation'):
                repository.publish_permission_slots((third_capture,), (third,),
                    area=self.case.area, guard=lambda: None)

        self.revoke(capture, revoker_guard)
        self.assertFalse(third_capture.scoped.path.parent.exists())
        self.assertEqual(self.case.load(other), other)
        self.assertIsNone(self.case.load(self.authority))
        self.assert_legacy_and_state()

    def test_real_encrypted_source_and_recovery_lease_can_revoke_without_source_mutation(self):
        helper = encrypted_fixture.OrdinaryFieldStore()
        self.addCleanup(helper.doCleanups)
        case, writer, _request = helper.fixture('year')
        area = StateArea(case.data)
        slot = repository.capture_permission_slot(case.data, writer.database,
            writer.authority.library_id, writer.authority.field, writer.authority.profile)
        repository.publish_permission_slots((slot,), (writer.authority,), area=area, guard=lambda: None)
        source = writer.database.read_bytes()
        before = case.case.state()
        audio = case.audio.read_bytes()
        xml = writer.xml.read_bytes()
        capture = lifecycle.capture_permission(case.data, writer.authority)
        with writer.lease._lock():
            connection = writer.lease._connect()
            connection.close()
            lifecycle.revoke_permission(capture, guard=lambda: None)
        self.assertEqual(writer.database.read_bytes(), source)
        self.assertEqual(case.case.state(), before)
        self.assertEqual((case.audio.read_bytes(), writer.xml.read_bytes()), (audio, xml))
        self.assertIsNone(repository.load_current_authority(case.data, writer.database,
            writer.authority.library_id, writer.authority.field, writer.authority.profile))


if __name__ == '__main__':
    unittest.main()

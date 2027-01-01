"""Revocation's typed desktop ownership boundary on generated permission slots.

Queued-host cases independently control admission, worker execution and joined
delivery. Actual composition/Settings integration is checked separately below.
"""
from contextlib import contextmanager
from dataclasses import asdict
import json
import hashlib
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from desktop import metadata_permission_controller as jobs
from soundbox import metadata_permission_lifecycle as lifecycle
from soundbox import rekordbox_metadata_field_store as fields
from soundbox.rekordbox_write import WriteProofError


class QueuedPermissionHost:
    """Fixture host controls each phase; it cannot issue or restore authority."""

    def __init__(self, data_root, authority):
        self.data_root = data_root
        self.authority = authority
        self.owner = object()
        self.current = True
        self.drain = jobs.PermissionDrainStatus()
        self.admission_blocker = ''
        self.capabilities = {(authority.field, authority.profile): authority}
        self.prepared_capture = lifecycle.capture_permission(data_root, authority)
        self.notifications = []
        self.invalidations = []
        self.work = None
        self.finished = None
        self.admit = True
        self.lease_depth = 0
        self.lease_error = ''

    def capture_permission_owner(self):
        return self.owner if self.current else None

    def permission_owner_current(self, owner):
        return self.current and owner is self.owner

    def permission_capabilities(self, owner):
        return dict(self.capabilities) if self.permission_owner_current(owner) else {}

    def permission_capture(self, owner, field, profile):
        return (self.prepared_capture if self.permission_owner_current(owner)
                and (field, profile) == (self.authority.field, self.authority.profile) else None)

    def permission_admission_blocker(self, _owner):
        return self.admission_blocker

    def permission_drain_status(self, _owner):
        return self.drain

    @contextmanager
    def permission_lease(self, owner, authority):
        if self.lease_error:
            raise WriteProofError(self.lease_error)
        if not self.permission_owner_current(owner) or authority != self.authority:
            raise WriteProofError('Generated lease owner changed')
        self.lease_depth += 1
        try:
            yield
        finally:
            self.lease_depth -= 1

    def run_permission_job(self, work, finished):
        if not self.admit:
            return False
        self.work = work
        self.finished = finished
        return True

    def permission_invalidate(self, owner):
        self.invalidations.append(owner)
        if self.permission_owner_current(owner):
            self.capabilities = fields.load_profile_authorities(self.data_root,
                Path(self.authority.database), self.authority.library_id)
            self.prepared_capture = (lifecycle.capture_permission(self.data_root, self.authority)
                                     if self.capabilities else None)

    def permission_notify(self, message, *, attention=False):
        self.notifications.append((message, attention))

    def execute(self):
        try:
            return SimpleNamespace(result=self.work(), error='')
        except Exception as error:
            return SimpleNamespace(result=None, error=str(error))

    def deliver(self):
        worker = self.execute()
        if self.lease_depth:
            raise AssertionError('A worker result arrived before its source lease closed')
        self.finished(worker)
        return worker


class PermissionControllerBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data = self.root / 'AppData'
        self.data.mkdir()
        self.authority = fields.FieldAuthority(str(self.root / 'Source' / 'master.db'),
            'generated-library', 'a' * 64, 'year', fields.profile_for('year'), True)
        self.path = self.data / fields.authority_filename('year')
        self.raw = json.dumps(asdict(self.authority)).encode()
        self.path.write_bytes(self.raw)
        self.host = QueuedPermissionHost(self.data, self.authority)
        self.controller = jobs.MetadataPermissionController(self.host)
        self.addCleanup(self.controller.close)

    def request(self):
        accepted = self.controller.request_revoke('year', fields.profile_for('year'))
        self.controller.timer.stop()
        return accepted

    def test_request_reads_only_prepared_facts_and_success_waits_for_joined_delivery(self):
        with mock.patch.object(lifecycle, 'capture_permission', side_effect=AssertionError('Gesture performed IO')):
            self.assertTrue(self.request())
        self.assertTrue(self.controller.pending)
        self.assertFalse(self.controller.busy)
        self.assertIsNone(self.host.work)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.controller.pump()
        self.assertTrue(self.controller.busy)
        self.assertEqual(self.path.read_bytes(), self.raw)
        worker = self.host.execute()
        self.assertFalse(worker.error)
        self.assertEqual(self.host.lease_depth, 0)
        self.assertTrue(self.controller.pending)
        self.assertTrue(self.controller.busy)
        self.assertFalse(self.host.invalidations)
        self.host.finished(worker)
        self.assertFalse(self.controller.pending)
        self.assertFalse(self.controller.busy)
        self.assertFalse(self.controller.error)
        self.assertEqual(self.host.invalidations, [self.host.owner])
        self.assertEqual(self.host.capabilities, {})
        self.assertIs(json.loads(self.path.read_bytes())['accepted'], False)
        self.assertFalse(self.request(), 'Disabled permission was reconstructed from prepared state')

    def test_ram_admission_blocker_refuses_before_capture_or_permission_work(self):
        self.host.admission_blocker = 'Finish accepted metadata edits before revoking this permission'
        with mock.patch.object(self.host, 'permission_capture', side_effect=AssertionError('RAM edit was bypassed')):
            self.assertFalse(self.request())
        self.assertFalse(self.controller.pending)
        self.assertIn('accepted metadata edits', self.controller.error)
        self.assertIsNone(self.host.work)
        self.assertEqual(self.path.read_bytes(), self.raw)

    def test_reentrant_ram_admission_during_capture_refuses_before_closing_edit_admission(self):
        original = self.host.permission_capture
        def capture(*args):
            result = original(*args)
            self.host.admission_blocker = 'Finish accepted metadata edits before revoking this permission'
            return result
        with mock.patch.object(self.host, 'permission_capture', side_effect=capture):
            self.assertFalse(self.request())
        self.assertFalse(self.controller.pending)
        self.assertIsNone(self.host.work)
        self.assertEqual(self.path.read_bytes(), self.raw)

    def test_active_work_waits_without_dispatching_or_discarding_queued_intentions(self):
        self.host.drain = jobs.PermissionDrainStatus(waiting=True)
        intentions = [{'operation_id': 'a' * 32, 'request': None, 'value': 2026}]
        self.host.intentions = intentions
        self.assertTrue(self.request())
        for _ in range(2):
            self.controller.pump()
            self.controller.timer.stop()
            self.assertTrue(self.controller.pending)
            self.assertFalse(self.controller.busy)
            self.assertIsNone(self.host.work)
            self.assertIs(self.host.intentions, intentions)
            self.assertEqual(self.path.read_bytes(), self.raw)
        self.host.drain = jobs.PermissionDrainStatus()
        self.controller.pump()
        self.assertFalse(self.host.deliver().error)
        self.assertIs(self.host.intentions, intentions)

    def test_captured_request_or_unresolved_recovery_blocker_refuses_without_publication(self):
        for blocker in ('Captured metadata request needs recovery', 'Native receipt ACK remains unresolved'):
            with self.subTest(blocker=blocker):
                self.assertTrue(self.request())
                self.host.drain = jobs.PermissionDrainStatus(blocker=blocker)
                self.controller.pump()
                self.assertFalse(self.controller.pending)
                self.assertEqual(self.controller.error, blocker)
                self.assertIsNone(self.host.work)
                self.assertEqual(self.path.read_bytes(), self.raw)
                self.host.drain = jobs.PermissionDrainStatus()

    def test_source_roundtrip_or_restore_owner_change_invalidates_unstarted_request(self):
        old = self.host.owner
        self.assertTrue(self.request())
        self.host.owner = object()
        self.controller.pump()
        self.assertFalse(self.controller.pending)
        self.assertTrue(self.controller.error)
        self.assertIsNone(self.host.work)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertEqual(self.host.invalidations, [])
        self.assertIsNot(old, self.host.owner)

    def test_owner_or_lifecycle_change_after_job_admission_refuses_before_lease_or_slot_capture(self):
        self.assertTrue(self.request())
        self.controller.pump()
        self.host.current = False
        with mock.patch.object(lifecycle, 'capture_permission', side_effect=AssertionError('Stale worker read permission')):
            worker = self.host.deliver()
        self.assertTrue(worker.error)
        self.assertFalse(self.controller.pending)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertEqual(len(self.host.invalidations), 1)

    def test_source_lease_failure_invalidates_prepared_grants_and_preserves_permission(self):
        self.assertTrue(self.request())
        self.host.lease_error = 'Another source writer owns the physical database'
        self.controller.pump()
        self.host.deliver()
        self.assertEqual(self.controller.error, self.host.lease_error)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertEqual(len(self.host.invalidations), 1)

    def test_equal_authority_new_inode_after_request_is_preserved_and_refused(self):
        self.assertTrue(self.request())
        original = self.path.stat().st_ino
        retained = self.data / 'retained-original.json'
        self.path.rename(retained)
        self.path.write_bytes(self.raw)
        self.assertNotEqual(self.path.stat().st_ino, original)
        self.controller.pump()
        worker = self.host.deliver()
        self.assertTrue(worker.error)
        self.assertTrue(self.controller.error)
        self.assertEqual((self.path.read_bytes(), retained.read_bytes()), (self.raw, self.raw))
        self.assertIs(json.loads(self.path.read_bytes())['accepted'], True)

    def test_publication_error_after_disabled_bytes_cannot_leave_a_prepared_accepted_grant(self):
        self.assertTrue(self.request())
        self.controller.pump()
        original = lifecycle._read_slot

        def failed_readback(root, authority):
            if authority.accepted is False:
                raise OSError('Generated disabled permission readback failed')
            return original(root, authority)

        with mock.patch.object(lifecycle, '_read_slot', failed_readback):
            worker = self.host.deliver()
        self.assertIn('readback failed', worker.error)
        self.assertEqual(self.host.capabilities, {})
        self.assertIs(json.loads(self.path.read_bytes())['accepted'], False)
        self.assertTrue(self.controller.error)
        self.assertFalse(self.request())

    def test_busy_source_lane_keeps_request_pending_and_does_not_read_or_publish_slot(self):
        self.host.admit = False
        self.assertTrue(self.request())
        with mock.patch.object(lifecycle, 'capture_permission', side_effect=AssertionError('Unadmitted job read slot')):
            self.controller.pump()
        self.controller.timer.stop()
        self.assertTrue(self.controller.pending)
        self.assertFalse(self.controller.busy)
        self.assertIsNone(self.host.work)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.host.admit = True
        self.controller.pump()
        self.assertFalse(self.host.deliver().error)

    def test_close_retires_unstarted_request_but_keeps_active_owner_until_delivery(self):
        self.assertTrue(self.request())
        self.controller.close()
        self.assertFalse(self.controller.pending)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertFalse(self.request())
        self.controller = jobs.MetadataPermissionController(self.host)
        self.assertTrue(self.request())
        self.controller.pump()
        self.controller.close()
        self.assertTrue(self.controller.pending)
        self.assertTrue(self.controller.busy)
        self.host.deliver()
        self.assertFalse(self.controller.pending)
        self.assertFalse(self.controller.busy)
        self.assertEqual(self.path.read_bytes(), self.raw)

    def test_late_joined_completion_for_old_source_invalidates_only_its_owner_and_reports_truthfully(self):
        self.assertTrue(self.request())
        owner = self.host.owner
        self.controller.pump()
        worker = self.host.execute()
        self.assertFalse(worker.error)
        self.host.owner = object()
        self.host.finished(worker)
        self.assertEqual(self.host.invalidations, [owner])
        self.assertIn('previous library', self.controller.error)
        self.assertIs(json.loads(self.path.read_bytes())['accepted'], False)


class CompositionPermissionRevocation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from desktop.app import MainWindow
        from desktop.connections import RekordboxSection
        from desktop.metadata_permission_host import MetadataPermissionWindowHost
        from tests import test_metadata_save_controller as fixture
        self.case = fixture.CompleteSaveController()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.use_prepared_permissions('year', 'rating')
        self.w, self.tags, self.metadata = self.case.w, self.case.tags, self.case.controller
        self.source = Path(self.w.lib.source)
        self.year = self.tags.data_root / fields.authority_filename('year')
        self.rating = self.tags.data_root / fields.authority_filename('rating')
        self.original_year, self.original_rating = self.year.read_bytes(), self.rating.read_bytes()
        self.w._rekordbox_source_verified = True
        self.w._rekordbox_connection_error = ''
        self.w._rekordbox_database_path = lambda: self.source
        self.w._sync_rekordbox_connection = lambda: MainWindow._sync_rekordbox_connection(self.w)
        self.w._revoke_metadata_permission = lambda field, profile, owner: MainWindow._revoke_metadata_permission(
            self.w, field, profile, owner)
        self.host = self.w.metadata_permission_host = MetadataPermissionWindowHost(self.w)
        self.controller = self.w.metadata_permission_controller = jobs.MetadataPermissionController(self.host, self.w)
        self.addCleanup(self.controller.close)
        self.tags.changed.connect(self.controller.pump)
        self.tags.idle.connect(self.controller.pump)
        self.section = self.w._rekordbox_section = RekordboxSection(
            lambda: None, lambda: None, lambda: None, lambda: None, self.w)
        self.w._sync_rekordbox_connection()

    def select(self, field):
        wanted = (field, fields.profile_for(field))
        values = [self.section.permission_choices.itemData(index)
                  for index in range(self.section.permission_choices.count())]
        self.assertIn(wanted, values)
        self.section.permission_choices.setCurrentIndex(values.index(wanted))

    def complete(self):
        return (not self.controller.pending and not self.controller.busy
                and not self.tags.owned and not self.tags.owner.pending
                and not self.case.case.coordinator.pending)

    def digest(self):
        return hashlib.sha256(self.source.read_bytes()).hexdigest()

    def test_actual_rekordbox_card_revoke_is_durable_readonly_for_source_and_survives_restart(self):
        from desktop.tag_controller import TagEditController
        before = self.digest()
        self.select('year')
        with mock.patch.object(lifecycle, 'capture_permission', side_effect=AssertionError('Button performed IO')), \
                mock.patch.object(fields, 'load_authority', side_effect=AssertionError('Button loaded permission')):
            self.section.revoke_permission.click()
        self.assertTrue(self.controller.pending)
        self.assertFalse(self.section.revoke_permission.isEnabled())
        self.case.wait(self.complete)
        self.assertFalse(self.controller.error, self.controller.error)
        self.assertEqual(self.digest(), before)
        self.assertIs(json.loads(self.year.read_bytes())['accepted'], False)
        self.assertEqual(self.rating.read_bytes(), self.original_rating)
        self.assertFalse(self.tags.metadata_fields_available(self.w.lib, ('year',)))
        with self.assertRaises(WriteProofError):
            self.tags.make_metadata_profile_store(self.w.lib, 'year', profile=fields.profile_for('year'))
        restarted = TagEditController(self.tags.data_root, self.w)
        self.addCleanup(restarted.owner.drain)
        restarted.configure(self.w.lib, True)
        self.assertEqual(set(restarted.metadata_profile_capabilities(self.w.lib)),
                         {('rating', fields.profile_for('rating'))})
        self.assertEqual([self.section.permission_choices.itemData(index)
                          for index in range(self.section.permission_choices.count())],
                         [('rating', fields.profile_for('rating'))])

    def test_actual_pending_uncaptured_save_is_parked_and_preserved_through_revocation(self):
        from copy import deepcopy
        from desktop.metadata_controller import KEY
        before = self.digest()
        with mock.patch.object(self.metadata, 'schedule'):
            self.assertTrue(self.case.enqueue_durable('1', {'year': '2026'}))
            pending = deepcopy(self.metadata.pending)
            self.select('year')
            self.section.revoke_permission.click()
            with mock.patch.object(self.tags, '_run_source_job') as dispatch:
                self.metadata.pump()
                dispatch.assert_not_called()
            self.case.wait(self.complete)
            self.assertFalse(self.controller.error, self.controller.error)
            self.assertEqual(self.metadata.pending, pending)
            from soundbox.state_repository import read_state
            self.assertEqual(read_state(self.w._state_repository.path)['settings'][KEY], pending)
        self.assertEqual(self.digest(), before)
        self.assertIs(json.loads(self.year.read_bytes())['accepted'], False)
        self.metadata.schedule()
        self.case.wait(lambda: bool(self.metadata.pending[0]['error']) and not self.tags.owned)
        self.assertEqual(self.metadata.pending[0]['id'], pending[0]['id'])
        self.assertEqual(self.metadata.pending[0]['request'], pending[0]['request'])
        self.assertEqual(self.digest(), before)

    def test_held_ram_edit_refuses_revocation_and_then_saves_under_original_permission_epoch(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        repository = self.w._state_repository
        original = repository.commit_patch
        epoch = self.tags.metadata_permission_epoch
        def held(patch, **kwargs):
            entered.set()
            if not release.wait(10):
                raise RuntimeError('Generated RAM admission fixture timed out')
            return original(patch, **kwargs)
        with mock.patch.object(repository, 'commit_patch', side_effect=held):
            try:
                self.assertTrue(self.metadata.enqueue('1', {'year': '2026'}))
                self.case.wait(entered.is_set)
                self.assertTrue(self.metadata.admission_pending)
                self.assertFalse(self.controller.request_revoke('year', fields.profile_for('year')))
                self.assertFalse(self.controller.pending)
                self.assertIn('accepted metadata edits', self.controller.error)
                self.assertIs(self.tags.metadata_permission_epoch, epoch)
                self.assertEqual(self.year.read_bytes(), self.original_year)
            finally:
                release.set()
            self.case.wait(lambda: not self.metadata.admission_pending and self.case.done())
        self.assertFalse(self.metadata.admission_error)
        self.assertEqual(self.w.lib.tracks_by_id['1'].year, '2026')
        self.assertIs(self.tags.metadata_permission_epoch, epoch)
        self.assertTrue(self.controller.request_revoke('year', fields.profile_for('year')))
        self.case.wait(self.complete)
        self.assertFalse(self.controller.error)
        self.assertIs(json.loads(self.year.read_bytes())['accepted'], False)
        self.assertEqual(self.rating.read_bytes(), self.original_rating)

    def test_inactive_captured_request_blocks_revocation_and_preserves_exact_grant(self):
        with mock.patch.object(self.metadata, 'schedule'):
            self.assertTrue(self.case.enqueue_durable('1', {'year': '2026'}))
            self.metadata.pump()
            self.case.wait(lambda: bool(self.metadata.pending[0]['request']['fields'][0]['request'])
                           and not self.tags.owned and not self.case.case.coordinator.pending)
            self.select('year')
            self.section.revoke_permission.click()
            self.controller.pump()
            self.assertFalse(self.controller.pending)
            self.assertIn('captured metadata saves', self.controller.error)
            self.assertEqual(self.year.read_bytes(), self.original_year)
            self.assertEqual(self.case.counter(), 40)

    def test_real_metadata_sql_readback_and_canonical_ack_finish_before_permission_disables(self):
        from desktop.metadata_controller import ACKS, KEY
        from soundbox.state_repository import read_state
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original_apply = fields.SourceMetadataFieldStore.apply
        original_revoke = jobs.revoke_permission
        snapshots = []

        def held(store, request, **kwargs):
            entered.set()
            if not release.wait(10):
                raise RuntimeError('Generated metadata apply was not released')
            return original_apply(store, request, **kwargs)

        def revoke(capture, *, guard):
            saved = read_state(self.w._state_repository.path)['settings']
            self.assertEqual(saved[KEY], [])
            self.assertEqual(saved[ACKS], [])
            self.assertEqual(self.w.lib.tracks_by_id['1'].year, '2026')
            snapshots.append(self.digest())
            return original_revoke(capture, guard=guard)

        with mock.patch.object(fields.SourceMetadataFieldStore, 'apply', held), \
                mock.patch.object(jobs, 'revoke_permission', revoke):
            self.assertTrue(self.metadata.enqueue('1', {'year': '2026'}))
            self.case.wait(entered.is_set)
            self.select('year')
            self.section.revoke_permission.click()
            self.controller.pump()
            self.assertTrue(self.controller.pending)
            self.assertEqual(self.year.read_bytes(), self.original_year)
            self.assertFalse(self.metadata.enqueue('1', {'rating': '3'}))
            release.set()
            self.case.wait(self.complete)
        self.assertFalse(self.controller.error, self.controller.error)
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(self.digest(), snapshots[0])
        self.assertEqual(self.case.counter(), 42)
        self.assertIs(json.loads(self.year.read_bytes())['accepted'], False)
        self.assertEqual(self.rating.read_bytes(), self.original_rating)

    def test_old_card_callback_refuses_after_source_roundtrip_but_compatible_refresh_keeps_owner(self):
        from dataclasses import replace
        captured = self.section._permission_callback
        original = self.w.lib
        owner = self.host.capture_permission_owner()
        self.w.lib = replace(original, tracks_by_id=dict(original.tracks_by_id))
        self.tags.configure(self.w.lib, True)
        self.assertTrue(self.host.permission_owner_current(owner))
        self.tags.configure(self.w.lib, False)
        self.tags.configure(self.w.lib, True)
        self.assertFalse(self.host.permission_owner_current(owner))
        captured('year', fields.profile_for('year'))
        self.assertFalse(self.controller.pending)
        self.assertEqual(self.year.read_bytes(), self.original_year)

    def test_late_invalidation_does_not_verify_an_unaccepted_window_model(self):
        from dataclasses import replace
        accepted = self.tags.lib
        owner = self.host.capture_permission_owner()
        replacement = replace(accepted, tracks_by_id={
            key: replace(track, name='Unverified replacement') for key, track in accepted.tracks_by_id.items()})
        self.w.lib = replacement
        self.host.permission_invalidate(owner)
        self.assertTrue(self.tags.lib is accepted, 'Old verification was transferred to the window replacement')
        self.assertTrue(self.tags.verified)
        self.assertFalse(self.tags.metadata_fields_available(replacement, ('year',)))
        self.assertEqual(self.tags.metadata_profile_capabilities(replacement), {})
        with self.assertRaises(WriteProofError):
            self.tags.make_metadata_profile_store(replacement, 'year', profile=fields.profile_for('year'))
        self.assertEqual(self.year.read_bytes(), self.original_year)
        self.assertEqual(self.rating.read_bytes(), self.original_rating)

    def test_actual_request_keeps_exact_prepared_slot_when_same_authority_file_is_replaced(self):
        self.select('year')
        self.section.revoke_permission.click()
        retained = self.tags.data_root / 'retained-year-authority.json'
        before = self.year.stat().st_ino
        self.year.rename(retained)
        self.year.write_bytes(self.original_year)
        self.assertNotEqual(self.year.stat().st_ino, before)
        self.case.wait(self.complete)
        self.assertTrue(self.controller.error)
        self.assertEqual(self.year.read_bytes(), self.original_year)
        self.assertEqual(retained.read_bytes(), self.original_year)
        self.assertIs(json.loads(self.year.read_bytes())['accepted'], True)

    def test_ordinary_canonical_publication_waits_without_losing_permission_owner(self):
        self.select('year')
        self.section.revoke_permission.click()
        self.w._state_publication = True
        self.metadata._state_commit_pending = True
        try:
            self.controller.pump()
            self.controller.timer.stop()
            self.assertTrue(self.controller.pending)
            self.assertFalse(self.controller.busy)
            self.assertEqual(self.year.read_bytes(), self.original_year)
        finally:
            self.w._state_publication = False
            self.metadata._state_commit_pending = False
        self.controller.pump()
        self.case.wait(self.complete)
        self.assertFalse(self.controller.error, self.controller.error)
        self.assertIs(json.loads(self.year.read_bytes())['accepted'], False)

    def test_malformed_saved_head_reaches_queue_attention_without_timer_exception_or_source_dispatch(self):
        from desktop.metadata_controller import KEY
        with mock.patch.object(self.metadata, 'schedule'):
            self.assertTrue(self.case.enqueue_durable('1', {'year': '2026'}))
            self.select('year')
            self.section.revoke_permission.click()
            self.w.settings[KEY][0]['request']['fields'] = None
            with mock.patch.object(self.tags, '_run_source_job') as dispatch:
                self.metadata.pump()
                self.controller.pump()
                dispatch.assert_not_called()
            self.assertTrue(self.metadata.queue_error())
            self.assertFalse(self.controller.pending)
            self.assertTrue(self.controller.error)
        self.assertEqual(self.year.read_bytes(), self.original_year)


class LegacyGroupPermissionContinuation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_existing_legacy_group_finishes_its_exact_prefix_while_new_admission_stays_held(self):
        # The established injected legacy backend isolates this desktop queue
        # regression. Actual native SQL/readback/ACK is covered above and by the
        # existing metadata recovery suites; this is not new profile acceptance.
        from tests import test_metadata_controller as fixture
        phases = fixture.MetadataPhases()
        phases.setUp()
        self.addCleanup(phases.doCleanups)
        metadata, window = phases.controller, phases.w
        from desktop.tag_controller import TagEditController
        tags = window.tag_controller
        tags._source_ack_tokens = set()
        tags.state_commit_owned = False
        tags.reserve_source_ack = lambda token: TagEditController.reserve_source_ack(tags, token)
        tags.release_source_ack = lambda token: TagEditController.release_source_ack(tags, token)
        original_run = tags._run_source_job

        def run(kind, work, finished, *, source_ack_token=None):
            if tags._source_ack_tokens and not (kind == 'metadata' and
                    tags._source_ack_tokens == {source_ack_token}):
                return False
            return original_run(kind, work, finished)

        tags._run_source_job = run
        metadata.batch_size = 8
        self.assertTrue(metadata.enqueue('local-song', {'title': 'Group title', 'artist': 'Group artist'}))
        phases.pump()
        group = metadata._readback_group
        self.assertIsNotNone(group)
        self.assertEqual(len(group.jobs), 2)
        window.metadata_permission_controller = SimpleNamespace(pending=True)
        self.assertFalse(metadata.enqueue('local-song', {'title': 'Unadmitted newer title'}))
        for _ in range(16):
            if window.tag_controller.busy:
                phases.deliver()
            else:
                phases.pump()
            if metadata._readback_group is None:
                break
        self.assertIsNone(metadata._readback_group, 'Revocation deadlocked an already selected legacy prefix')
        self.assertFalse(metadata.pending)
        self.assertEqual(phases.native, {'title': 'Group title', 'artist': 'Group artist'})
        self.assertEqual(len(phases.writes), 2)
        self.assertEqual(len(window.published), 1)
        self.assertFalse(metadata.enqueue('local-song', {'title': 'Still held'}))
        self.assertIsNone(metadata._readback_group)

"""Independent lane behavior, including adversarial request/worker reuse."""
import unittest

from soundbox.device_operations import (
    DeviceCommand, DeviceOperationCoordinator, DeviceOperationResult,
    DeviceSessionIdentity, Phase, adapter_result,
)
from soundbox.operation_control import CancellationReason


class DeviceOperationLanes(unittest.TestCase):
    def setUp(self):
        self.coordinator = DeviceOperationCoordinator()
        self.ipod = DeviceSessionIdentity('/generated/ipod', 7)
        self.usb = DeviceSessionIdentity('/generated/usb', 8)
        self.coordinator.observe(self.ipod)
        self.coordinator.observe(self.usb)

    def begin(self, target=None, domain='ipod', *, phase=Phase.PLANNING, **fields):
        command = DeviceCommand(target or self.ipod, 'export', domain=domain, **fields)
        worker = object()
        state = self.coordinator.begin(command, worker, phase, independent=True)
        return worker, state

    def test_disjoint_roles_can_plan_but_exclusive_and_same_domain_refuse(self):
        ipod, _ = self.begin()
        cdj, _ = self.begin(domain='cdj')
        self.assertEqual(len(self.coordinator.operations), 2)
        for domain in ('ipod', 'cdj', 'device'):
            with self.subTest(domain=domain), self.assertRaises(RuntimeError):
                self.begin(domain=domain)
        self.assertFalse(self.coordinator.finished(object()))
        self.assertIsNotNone(self.coordinator.state_for(ipod))
        self.assertIsNotNone(self.coordinator.state_for(cdj))

    def test_unrelated_target_finishes_while_other_target_retains_ownership(self):
        first, _ = self.begin()
        second, _ = self.begin(self.usb, 'cdj')
        self.coordinator.publish(second, DeviceOperationResult(committed=True))
        self.assertTrue(self.coordinator.owned(self.usb.path, 'cdj'))
        self.assertTrue(self.coordinator.finished(second))
        self.assertFalse(self.coordinator.owned(self.usb.path, 'cdj'))
        self.assertIsNotNone(self.coordinator.state_for(first))

    def test_cancel_and_failure_retain_other_domain_queue_and_running_owner(self):
        ipod, ipod_state = self.begin()
        cdj, cdj_state = self.begin(domain='cdj')
        queue = [DeviceCommand(self.ipod, 'export', domain=domain) for domain in ('ipod', 'cdj')]
        for command in queue:
            self.coordinator.enqueue(command)
        self.coordinator.cancel(worker=ipod)
        self.assertEqual(ipod_state.cancellation.reason, CancellationReason.USER_CANCEL)
        self.assertFalse(cdj_state.cancellation.is_set())
        self.assertEqual(tuple(self.coordinator.queued), (queue[1],))
        self.coordinator.publish(ipod, DeviceOperationResult(failure='generated failure'))
        self.coordinator.finished(ipod)
        self.assertEqual(tuple(self.coordinator.queued), (queue[1],))
        self.assertIsNotNone(self.coordinator.state_for(cdj))

    def test_disconnect_cancels_both_roles_but_preserves_other_usb(self):
        _ipod, first = self.begin()
        _cdj, second = self.begin(domain='cdj')
        _usb, third = self.begin(self.usb, 'cdj')
        self.coordinator.disconnect(self.ipod.path)
        self.assertEqual(first.cancellation.reason, CancellationReason.DISCONNECTED)
        self.assertEqual(second.cancellation.reason, CancellationReason.DISCONNECTED)
        self.assertFalse(third.cancellation.is_set())
        self.assertEqual(len(self.coordinator.operations), 3)

    def test_shutdown_supersedes_user_cancel_and_blocks_new_admission(self):
        first, state = self.begin()
        _second, other = self.begin(self.usb, 'cdj')
        self.coordinator.cancel(worker=first)
        self.coordinator.cancel(shutdown=True)
        self.assertEqual(state.cancellation.reason, CancellationReason.SHUTDOWN)
        self.assertEqual(other.cancellation.reason, CancellationReason.SHUTDOWN)
        with self.assertRaises(RuntimeError):
            self.begin(domain='cdj')

    def test_remount_refuses_old_publication_but_retains_owner_until_join(self):
        worker, state = self.begin()
        replacement = DeviceSessionIdentity(self.ipod.path, 17)
        self.coordinator.observe(replacement)
        self.assertEqual(state.cancellation.reason, CancellationReason.STALE)
        self.assertFalse(self.coordinator.publish(worker, DeviceOperationResult(committed=True)))
        with self.assertRaises(RuntimeError):
            self.coordinator.begin(DeviceCommand(replacement, 'export', domain='ipod'), object(), Phase.EXECUTING)
        self.assertFalse(self.coordinator.finished(worker))
        successor = object()
        self.coordinator.begin(DeviceCommand(replacement, 'export', domain='ipod'), successor, Phase.EXECUTING)
        self.assertFalse(self.coordinator.finished(worker))
        self.assertIsNotNone(self.coordinator.state_for(successor))

    def test_eject_reservation_blocks_its_target_not_unrelated_usb(self):
        self.coordinator.eject_pending = self.ipod.path
        with self.assertRaises(RuntimeError):
            self.begin()
        self.begin(self.usb, 'cdj')

    def test_reused_operation_id_cannot_replace_a_live_owner(self):
        worker, state = self.begin(operation_id='same-operation')
        with self.assertRaises(RuntimeError):
            self.begin(self.usb, 'cdj', operation_id='same-operation')
        self.assertIs(self.coordinator.state_for(worker), state)

    def test_reused_worker_cannot_hold_two_lanes(self):
        worker, state = self.begin()
        with self.assertRaises(RuntimeError):
            self.coordinator.begin(DeviceCommand(self.usb, 'export', domain='cdj'), worker,
                                   Phase.EXECUTING, independent=True)
        self.assertIs(self.coordinator.state_for(worker), state)

    def test_batch_cannot_absorb_another_role_on_same_attachment(self):
        ipod = DeviceCommand(self.ipod, 'export', ('one',), 'drop', domain='ipod')
        cdj = DeviceCommand(self.ipod, 'export', ('two',), 'drop', domain='cdj')
        self.coordinator.enqueue(ipod)
        self.coordinator.enqueue(cdj)
        self.assertEqual(self.coordinator.next_batch(), (ipod,))
        self.assertEqual(self.coordinator.next_batch(), (cdj,))


class PartialResultAdaptation(unittest.TestCase):
    def test_partial_stock_result_is_committed_and_cancelled_without_failure(self):
        from pathlib import Path
        from soundbox.stock_ipod import StockIpodCommitResult
        result = StockIpodCommitResult(Path('/generated/recovery'), 15, 0, 0, 0,
            ('Set',), 'a' * 64, cancelled=True, saved_tracks=15, intended_tracks=80)
        command = DeviceCommand(DeviceSessionIdentity('/generated/ipod', 7), 'commit', domain='ipod')
        outcome = adapter_result(command, result)
        self.assertTrue(outcome.committed)
        self.assertTrue(outcome.cancelled)
        self.assertEqual(outcome.failure, '')
        self.assertEqual(outcome.changed_files, 15)


class PhysicalCopyScheduling(unittest.TestCase):
    def setUp(self):
        self.coordinator = DeviceOperationCoordinator()
        self.first = DeviceSessionIdentity('/generated/ipod', 7)
        self.second = DeviceSessionIdentity('/generated/usb', 8)
        for identity in (self.first, self.second):
            self.coordinator.observe(identity)

    def command(self, identity, domain):
        return DeviceCommand(identity, 'export', domain=domain)

    def test_default_one_copy_stream_allows_other_role_to_plan_then_handoff(self):
        first, second = object(), object()
        ipod = self.command(self.first, 'ipod')
        cdj = self.command(self.first, 'cdj')
        self.coordinator.begin(ipod, first, Phase.EXECUTING)
        state = self.coordinator.begin(cdj, second, Phase.PLANNING, independent=True)
        self.assertFalse(self.coordinator.copy_allowed(cdj))
        state.phase = Phase.READY  # A joined planner retains its review reservation.
        with self.assertRaises(RuntimeError):
            self.coordinator.handoff(second, cdj, object(), Phase.EXECUTING)
        self.assertIs(self.coordinator.state_for(second), state)
        self.coordinator.finished(first)
        successor = object()
        self.coordinator.handoff(second, cdj, successor, Phase.EXECUTING)
        self.assertIs(self.coordinator.state_for(successor), state)

    def test_two_roles_cannot_begin_actual_copy_streams_on_one_mount_by_default(self):
        self.coordinator.begin(self.command(self.first, 'ipod'), object(), Phase.EXECUTING)
        with self.assertRaises(RuntimeError):
            self.coordinator.begin(self.command(self.first, 'cdj'), object(), Phase.EXECUTING, independent=True)
        self.assertEqual(len(self.coordinator.operations), 1)

    def test_distinct_partitions_share_the_cached_physical_copy_reservation(self):
        self.coordinator.bind_physical(self.first.path, 'generated-physical-disk')
        self.coordinator.bind_physical(self.second.path, 'generated-physical-disk')
        self.coordinator.begin(self.command(self.first, 'ipod'), object(), Phase.EXECUTING)
        other = self.command(self.second, 'cdj')
        self.assertFalse(self.coordinator.copy_allowed(other))
        with self.assertRaises(RuntimeError):
            self.coordinator.begin(other, object(), Phase.EXECUTING, independent=True)
        self.coordinator.begin(other, object(), Phase.PLANNING, independent=True)

    def test_separate_physical_devices_copy_in_parallel(self):
        self.coordinator.bind_physical(self.first.path, 'physical-first')
        self.coordinator.bind_physical(self.second.path, 'physical-second')
        first = self.coordinator.begin(self.command(self.first, 'ipod'), object(), Phase.EXECUTING)
        second = self.coordinator.begin(self.command(self.second, 'cdj'), object(), Phase.EXECUTING, independent=True)
        self.assertNotEqual(first.command.target.path, second.command.target.path)
        self.assertEqual(len(self.coordinator.operations), 2)

    def test_explicit_disposable_stress_mode_keeps_disjoint_domain_guards(self):
        coordinator = DeviceOperationCoordinator(serialize_copies=False)
        coordinator.observe(self.first)
        coordinator.begin(self.command(self.first, 'ipod'), object(), Phase.EXECUTING)
        coordinator.begin(self.command(self.first, 'cdj'), object(), Phase.EXECUTING, independent=True)
        with self.assertRaises(RuntimeError):
            coordinator.begin(self.command(self.first, 'cdj'), object(), Phase.EXECUTING, independent=True)

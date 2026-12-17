"""Only explicit user cancellation permits usable-partial finalization."""
from threading import Event
import unittest

from soundbox.operation_control import (
    CancellationEvent, CancellationReason, OperationCancelled, checkpoint,
    cancellation_disabled, operation_scope, request_cancel, user_cancelled,
)


class DeviceStopReasons(unittest.TestCase):
    def test_generic_event_stops_without_partial_publication_authority(self):
        for event in (Event(), CancellationEvent()):
            with self.subTest(kind=type(event).__name__), operation_scope(event):
                event.set()
                self.assertFalse(user_cancelled())
                with self.assertRaises(OperationCancelled):
                    checkpoint()

    def test_only_user_reason_grants_partial_finalization(self):
        for reason in CancellationReason:
            event = CancellationEvent()
            with self.subTest(reason=reason), operation_scope(event):
                request_cancel(event, reason)
                self.assertEqual(user_cancelled(), reason == CancellationReason.USER_CANCEL)
                with self.assertRaises(OperationCancelled):
                    checkpoint()

    def test_lost_authority_supersedes_user_cancel_and_cannot_be_regranted(self):
        for reason in (CancellationReason.STALE, CancellationReason.DISCONNECTED,
                       CancellationReason.SHUTDOWN, CancellationReason.FAILURE):
            event = CancellationEvent()
            with self.subTest(reason=reason), operation_scope(event):
                request_cancel(event, CancellationReason.USER_CANCEL)
                self.assertTrue(user_cancelled())
                request_cancel(event, reason)
                self.assertFalse(user_cancelled())
                request_cancel(event, CancellationReason.USER_CANCEL)
                self.assertFalse(user_cancelled())
                self.assertEqual(event.reason, reason)

    def test_finalization_suppresses_checkpoint_without_erasing_original_cause(self):
        event = CancellationEvent()
        with operation_scope(event):
            request_cancel(event, CancellationReason.USER_CANCEL)
            with cancellation_disabled():
                checkpoint()
                self.assertFalse(user_cancelled())
            self.assertTrue(user_cancelled())
            with self.assertRaises(OperationCancelled):
                checkpoint()

    def test_independent_operation_context_does_not_inherit_other_lane_cancel(self):
        first, second = CancellationEvent(), CancellationEvent()
        with operation_scope(first):
            request_cancel(first, CancellationReason.USER_CANCEL)
            with operation_scope(second):
                self.assertFalse(user_cancelled())
                checkpoint()
            self.assertTrue(user_cancelled())
        self.assertFalse(user_cancelled())

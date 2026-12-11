"""Quit's callback boundary works without importing the application class."""
import builtins
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from desktop.quit_saves import QuitSaves


class _Host(QObject):
    def __init__(self):
        super().__init__()
        self.settings = {}
        self._shutting_down = False
        self._flash_status = mock.Mock()
        self.close = mock.Mock()


class QuitHostBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = _Host()
        self.addCleanup(self.host.deleteLater)

    def guard(self, *, reason='', defer=False):
        pending = mock.Mock(return_value=reason)
        waiting = mock.Mock(return_value=defer)
        guard = QuitSaves(self.host, pending_save_reason=pending,
                          defer_quit_for_saves=waiting)
        self.addCleanup(guard.timer.stop)
        return guard, pending, waiting

    def forbid_application_import(self):
        original = builtins.__import__

        def guarded(name, globals=None, locals=None, fromlist=(), level=0):
            if name in ('app', 'desktop.app'):
                raise AssertionError('Quit imported its composition root')
            return original(name, globals, locals, fromlist, level)

        return mock.patch('builtins.__import__', side_effect=guarded)

    def test_failed_intention_gate_receives_exact_detached_values_without_application_import(self):
        self.host.settings = {
            'pending_prep_edits': [{'error': 'Generated failure', 'keep': {'rows': [1, 2]}}],
            'shared_import_jobs': [{'error': ''}],
            'theme_accent': 'blue',
        }
        before = deepcopy(self.host.settings)
        guard, pending, waiting = self.guard(reason='Another save remains pending')
        with self.forbid_application_import():
            guard.defer(requested=True)
        pending.assert_called_once_with(retained={'pending_prep_edits': before['pending_prep_edits']})
        captured = pending.call_args.kwargs['retained']['pending_prep_edits']
        self.assertIsNot(captured, self.host.settings['pending_prep_edits'])
        self.assertIsNot(captured[0]['keep'], self.host.settings['pending_prep_edits'][0]['keep'])
        self.assertEqual(self.host.settings, before)
        self.assertTrue(guard.requested)
        self.assertTrue(guard.timer.isActive())
        self.assertIsNone(guard.checkpoint)
        waiting.assert_not_called()
        self.host.close.assert_not_called()

    def test_poll_rechecks_the_injected_gate_until_it_allows_close(self):
        guard, pending, waiting = self.guard()
        waiting.side_effect = [True, False]
        guard.requested = True
        with self.forbid_application_import():
            guard.poll()
            self.host.close.assert_not_called()
            self.assertTrue(guard.requested)
            guard.poll()
        self.assertEqual(waiting.call_args_list, [mock.call(), mock.call()])
        self.assertFalse(guard.requested)
        self.host.close.assert_called_once_with()
        pending.assert_not_called()

    def test_stopped_or_shutdown_poll_cannot_request_admission_or_close(self):
        for requested, shutting_down in ((False, False), (False, True), (True, True)):
            with self.subTest(requested=requested, shutting_down=shutting_down):
                guard, pending, waiting = self.guard()
                guard.requested = requested
                self.host._shutting_down = shutting_down
                with self.forbid_application_import():
                    guard.poll()
                waiting.assert_not_called()
                pending.assert_not_called()
                self.host.close.assert_not_called()

    def test_attention_refusal_cancels_automatic_close_without_changing_intentions(self):
        self.host.settings = {'pending_prep_edits': [{'error': 'Generated failure'}]}
        before = deepcopy(self.host.settings)
        guard, pending, waiting = self.guard(reason='Save needs attention')
        with self.forbid_application_import():
            guard.defer(requested=True)
        self.assertFalse(guard.requested)
        self.assertFalse(guard.timer.isActive())
        self.assertEqual(self.host.settings, before)
        self.assertIsNone(guard.checkpoint)
        pending.assert_called_once_with(retained=before)
        waiting.assert_not_called()
        self.host.close.assert_not_called()

    def test_explicit_checkpoint_request_does_not_create_an_automatic_close(self):
        guard, pending, waiting = self.guard(reason='Another save remains pending')
        with self.forbid_application_import():
            guard.defer(requested=False)
        pending.assert_called_once_with(retained={})
        self.assertFalse(guard.requested)
        self.assertFalse(guard.timer.isActive())
        waiting.assert_not_called()
        self.host.close.assert_not_called()

    def test_explicit_prep_quit_does_not_checkpoint_an_unsaved_error_badge(self):
        self.host.settings = {
            'pending_prep_edits': [{'error': 'Unsaved prep failure'}],
            'rekordbox_playlist_edits': [{'error': 'Saved playlist conflict'}],
        }
        self.host.prep_controller = SimpleNamespace(quit_requested=True)
        guard, pending, _waiting = self.guard(reason='Another save remains pending')
        guard.defer(requested=True)
        pending.assert_called_once_with(retained={
            'rekordbox_playlist_edits': self.host.settings['rekordbox_playlist_edits']})
        self.assertEqual(self.host.settings['pending_prep_edits'], [{'error': 'Unsaved prep failure'}])

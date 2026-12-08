"""Unsaved removal review intentions retain their owner through lifecycle actions."""
from types import SimpleNamespace
import unittest

from desktop.app import MainWindow
from desktop.settings_page import SettingsPageMixin


class RemovalLifecycle(unittest.TestCase):
    def host(self, *, error=''):
        messages=[]
        return SimpleNamespace(
            removal_controller=SimpleNamespace(admission_pending=True,admission_error=error),
            _state_maintenance=False,_state_publication=False,_backup_worker=None,
            _shutting_down=False,_flash_status=lambda text,*_args:messages.append(text),
            messages=messages)

    def test_pending_or_failed_removal_review_blocks_source_departure(self):
        for error in ('','Selection could not be saved'):
            with self.subTest(error=error):
                host=self.host(error=error)
                self.assertIn('unsaved source intentions',MainWindow._source_selection_reason(host))
                self.assertFalse(host._state_maintenance)
                self.assertFalse(host._shutting_down)

    def test_pending_removal_review_blocks_backup_and_restore_before_boundary(self):
        for restoring in (False,True):
            with self.subTest(restoring=restoring):
                host=self.host()
                self.assertFalse(SettingsPageMixin._begin_state_maintenance(host,restoring=restoring))
                self.assertFalse(host._state_maintenance)
                self.assertIn('Wait for the current operation',host.messages[-1])

    def test_quit_waits_for_removal_review_and_reports_admission_failure(self):
        host=self.host()
        self.assertIn('Finishing source saves',MainWindow._pending_save_reason(host))
        host.removal_controller.admission_error='Selection could not be saved'
        self.assertIn('Selection could not be saved',MainWindow._pending_save_reason(host))
        self.assertFalse(host._shutting_down)

    def test_failed_removal_flush_keeps_window_open_before_any_teardown(self):
        host=self.host(error='Selection could not be saved')
        calls=[]
        host.removal_controller.flush_admission=lambda:calls.append('flush') or False
        self.assertFalse(MainWindow.shutdown(host))
        self.assertEqual(calls,['flush'])
        self.assertFalse(host._shutting_down)
        self.assertIn('could not be saved',host.messages[-1])

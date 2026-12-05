"""Default setup preview honors existing generated SoundBox recovery scopes.

This checks preview-time admission, not a lease through later wizard choices.
Setup creates no authority and never recovers a native transaction itself.
"""
import hashlib
from pathlib import Path
import unittest
from unittest import mock

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QDialog

from desktop.onboarding import FirstLaunchDialog
from soundbox import onboarding
from soundbox.library import Library
from soundbox.native_reader_process import NativeReaderProcess
from soundbox.state_repository import StateRepository
from tests import test_native_alias_recovery as fixture


class DefaultSetupRecoveryAdmission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.case = fixture.ColdAliasRecovery()
        self.case.app = self.app
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def dialog(self, source, **kwargs):
        dialog = FirstLaunchDialog(self.case.data, candidate=source, artwork_available=False, **kwargs)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        retired = QSignalSpy(dialog._tasks.drained)
        loop = QEventLoop()
        dialog._tasks.drained.connect(loop.quit)
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        deadline.start(10000)
        loop.exec()
        deadline.stop()
        self.assertEqual(retired.count(), 1, 'Default preview did not retire through its joined owner')
        self.assertIsNone(dialog._worker)
        self.assertEqual(dialog._tasks.pending, 0)
        return dialog

    def test_orphaned_original_and_physical_alias_recovery_blocks_default_helper_next_and_commit(self):
        evidence = self.case.crash_before_sql()
        self.case.permission.unlink()
        self.assertFalse(onboarding.has_existing_state(self.case.data))
        link = self.case.root / 'setup-reader-link.db'
        link.symlink_to(self.case.source)
        for source in (self.case.source, *self.case.aliases(), link):
            with self.subTest(source=source), mock.patch.object(NativeReaderProcess, 'read_preview',
                    side_effect=AssertionError('Setup preview bypassed pending recovery')) as read:
                commit = mock.Mock()
                dialog = self.dialog(source, commit=commit)
                read.assert_not_called()
                self.assertIsNone(dialog.preview)
                self.assertFalse(dialog.next_button.isEnabled())
                self.assertIn('Unfinished SoundBox recovery', dialog.library_status.text())
                self.assertIn('preserved', dialog.library_status.text())
                self.assertNotIn('Open rekordbox', dialog.library_status.text())
                for page in range(3):
                    dialog._show_page(page)
                    dialog._next()
                commit.assert_not_called()
                self.assertNotEqual(dialog.result(), QDialog.Accepted)
                self.assertEqual(self.case.evidence(), evidence)
                self.assertFalse((self.case.data / 'library.json').exists())
                self.assertFalse(list(self.case.data.glob('*authority*')))

    def test_clean_default_worker_uses_actual_helper_and_saves_original_choices_without_source_mutation(self):
        source = self.case.source
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        permission = self.case.permission.read_bytes()
        repository = StateRepository(self.case.data / 'library.json')
        previous = repository.load()

        def commit(library, clean, artwork):
            repository.save(onboarding.setup_state(previous, library, clean=clean, artwork=artwork))

        original = NativeReaderProcess.read_preview
        with mock.patch.object(NativeReaderProcess, 'read_preview', autospec=True,
                               side_effect=original) as read:
            dialog = self.dialog(source, commit=commit)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(read.call_args.args[1], source)
        self.assertIsNotNone(dialog.preview)
        self.assertTrue(dialog.next_button.isEnabled())
        self.assertTrue(dialog.keep_original.isChecked())
        for _ in range(3):
            dialog._next()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        saved = repository.load()['settings']['first_launch']
        self.assertEqual(saved['scope']['library_id'], '123')
        self.assertEqual(saved['cleanup'], 'original')
        self.assertFalse(saved['artwork'])
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before)
        self.assertEqual(self.case.permission.read_bytes(), permission)

    def test_proved_foreign_physical_source_can_preview_while_original_recovery_remains_exact(self):
        evidence = self.case.crash_before_sql()
        self.case.permission.unlink()
        foreign = self.case.root / 'Foreign' / 'master.db'
        foreign.parent.mkdir()
        foreign.write_bytes(self.case.source.read_bytes())
        before = foreign.read_bytes()
        dialog = self.dialog(foreign)
        self.assertIsNotNone(dialog.preview)
        self.assertTrue(dialog.next_button.isEnabled())
        self.assertEqual(str(dialog.preview.library.source), str(foreign))
        self.assertEqual(self.case.evidence(), evidence)
        self.assertEqual(foreign.read_bytes(), before)

    def test_default_preview_retains_readonly_arbitrary_source_name_compatibility(self):
        source = self.case.root / 'readonly-native.sqlite'
        source.write_bytes(self.case.source.read_bytes())
        source.chmod(0o400)
        before = source.read_bytes()
        dialog = self.dialog(source)
        self.assertIsNotNone(dialog.preview)
        self.assertTrue(dialog.next_button.isEnabled())
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(source.stat().st_mode & 0o777, 0o400)

    def test_explicit_injected_reader_keeps_its_one_path_api_and_does_not_invoke_default_helper(self):
        source = Path('/generated-injected/master.db')
        library = Library({}, [], source, source_kind='rekordbox-db', source_library_id='injected')
        read = mock.Mock(return_value=onboarding.preview(library))
        with mock.patch.object(NativeReaderProcess, 'read_preview',
                               side_effect=AssertionError('Explicit reader invoked default helper')) as default:
            dialog = self.dialog(source, reader=read)
        read.assert_called_once_with(source)
        default.assert_not_called()
        self.assertIs(dialog.preview.library, library)
        self.assertTrue(dialog.next_button.isEnabled())

    def test_generic_reader_failure_remains_distinct_from_soundbox_recovery_without_exposing_details(self):
        read = mock.Mock(side_effect=OSError('private SQL /secret/source-details'))
        dialog = self.dialog(self.case.source, reader=read)
        self.assertIsNone(dialog.preview)
        self.assertFalse(dialog.next_button.isEnabled())
        self.assertIn('Couldn’t read this library', dialog.library_status.text())
        self.assertNotIn('Unfinished SoundBox recovery', dialog.library_status.text())
        self.assertNotIn('secret', dialog.library_status.text())

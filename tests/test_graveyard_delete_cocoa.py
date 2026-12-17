"""Actual Cocoa Delete confirmation and pending desktop UI on owned fixtures.

Native removal/Trash and audio backends are synthetic; canonical/cache workers,
widgets, modal input, playlist navigation and status presentation are real.
"""
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
from threading import Event
import unittest
from unittest import mock

from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from desktop.removal import KEY, REVIEW
from desktop.settings_page import _GRAVE_ROLE
from desktop.trees import COLLECTION_ROLE, CUSTOM_ROLE
from soundbox.state_repository import read_state
from tests import test_graveyard_ui as fixtures


class GraveyardDeleteCocoa(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.GraveyardUI.setUpClass()
        cls.app = QApplication.instance()
        if cls.app.platformName() != 'cocoa':
            raise AssertionError('Delete modal/input checks require the Cocoa phase')

    def setUp(self):
        self.enterContext(mock.patch('desktop.player.NativeDeckBackend',
            side_effect=RuntimeError('Owned UI fixture disables audio')))
        self.enterContext(mock.patch('desktop.app.MainWindow._repair_import_locations'))
        self.enterContext(mock.patch('soundbox.rekordbox_installations.installed_rekordbox', return_value=()))
        self.enterContext(mock.patch('soundbox.metadata_save_admission.installed_rekordbox', return_value=()))
        self.enterContext(mock.patch('desktop.workers.list_devices', return_value=[]))
        self.fixture = fixtures.GraveyardUI()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.w = w = self.fixture.w
        self.c = w.removal_controller
        self.c.review = self.c.confirm
        from desktop.app import MainWindow
        w._flash_status = MainWindow._flash_status.__get__(w)
        w.custom = {'All Local': ['untouched']}
        w._build_artist_registry()
        w._apply_settings_to_lib()
        w._refresh_custom()
        self.assertTrue(w._accept_source_curation(w.lib, verified=True, force_save=True))
        self.baseline = deepcopy(w.lib)
        self.removed = False
        self.c.collection_loader = lambda _source: replace(self.baseline,
            tracks_by_id={key: value for key, value in self.baseline.tracks_by_id.items()
                          if not self.removed or key != 'chosen'})
        def applied(*_args):
            self.removed = True
            return {key: value for key, value in self.fixture.store.apply.return_value.items() if key != 'library'}
        self.fixture.store.apply.side_effect = applied
        w.resize(1240, 900)
        w.show()
        self.assertTrue(QTest.qWaitForWindowExposed(w))
        w.raise_()
        w.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(w))
        w._open_settings()
        index = next(index for index in range(w._settings_tabs.count())
                     if w._settings_tabs.tabText(index) == 'Graveyard')
        QTest.mouseClick(w._settings_tabs, Qt.LeftButton, pos=w._settings_tabs.tabRect(index).center())
        self.fixture.app.processEvents()
        chosen = self.row('chosen')
        QTest.mouseClick(w._grave.viewport(), Qt.LeftButton, pos=w._grave.visualItemRect(chosen).center())
        self.assertEqual(w._grave.selectedItems(), [chosen])
        self.assertTrue(w._grave_delete.isEnabled())
        self.fixture.wait(lambda: not w._settings_dirty_keys and not w._settings_save_timer.isActive()
                          and not getattr(w._state_committer, 'pending', False))
        self.dialogs = []
        self.evidence = []
        self.output = None
        if location := os.environ.get('SOUNDBOX_COCOA_DELETE_EVIDENCE'):
            output = Path(location).resolve()
            reserved = Path(__file__).resolve().parents[1] / 'build/source-review/edit-pipeline'
            if not output.is_relative_to(reserved):
                raise ValueError('Synthetic UI evidence belongs in the private build review area')
            output.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.output = output

    def row(self, identity):
        tree = self.w._grave
        return next(tree.topLevelItem(index) for index in range(tree.topLevelItemCount())
                    if tree.topLevelItem(index).data(0, _GRAVE_ROLE)[1] == identity)

    def capture(self, widget, label):
        image = widget.grab()
        self.assertFalse(image.isNull())
        if self.output is not None:
            self.assertTrue(image.save(str(self.output / (label + '.png'))))
        self.evidence.append(dict(label=label, width=widget.width(), height=widget.height()))

    def click_confirmation(self, *, accept):
        errors = []
        timer = QTimer()
        timer.setInterval(10)
        def respond():
            dialog = self.app.activeModalWidget()
            if not isinstance(dialog, QMessageBox):
                return
            timer.stop()
            try:
                self.assertIs(dialog.parent(), self.w)
                self.dialogs.append(dialog)
                self.capture(dialog, 'delete-confirmation' if accept else 'cancel-confirmation')
                self.assertIn('1 selected track', dialog.text())
                self.assertIn('Shared files stay', dialog.informativeText())
                self.assertFalse(self.c.admission.pending)
                self.assertEqual(preparation.call_count, 0, 'Canonical preparation must follow confirmation')
                self.assertFalse(self.w.settings.get(REVIEW))
                self.assertNotIn(KEY, self.w.settings)
                canonical = read_state(self.w._state_repository.path)['settings']
                self.assertFalse(canonical.get(REVIEW))
                self.assertNotIn(KEY, canonical)
                self.fixture.store.prepare.assert_not_called()
                self.fixture.store.apply.assert_not_called()
                button = (next(button for button in dialog.buttons()
                               if dialog.buttonRole(button) == QMessageBox.DestructiveRole)
                          if accept else dialog.button(QMessageBox.Cancel))
                self.assertIsNotNone(button)
                QTest.mouseClick(button, Qt.LeftButton)
            except BaseException as error:
                errors.append(error)
                dialog.reject()
        timer.timeout.connect(respond)
        def abort_owned_modal():
            if timer.isActive():
                errors.append(AssertionError('The owned Delete confirmation did not become available'))
                for dialog in self.w.findChildren(QMessageBox):
                    if dialog.isVisible():dialog.reject()
                timer.stop()
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(abort_owned_modal)
        repository = self.w._state_repository
        with mock.patch.object(repository, 'prepare_patch', wraps=repository.prepare_patch) as preparation:
            timer.start(); deadline.start(5000)
            try:
                QTest.mouseClick(self.w._grave_delete, Qt.LeftButton)
            finally:
                timer.stop(); deadline.stop()
        if errors:
            raise errors[0]
        self.assertEqual(len(self.dialogs), 1)
        self.assertIsNone(self.app.activeModalWidget())

    def test_accept_hides_rows_keeps_footer_and_allows_real_playlist_input_while_preparing(self):
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        def held_prepare(*_args):
            entered.set()
            if not release.wait(8):raise RuntimeError('Generated Cocoa preparation hold expired')
            return self.fixture.prepared
        self.fixture.store.prepare.side_effect = held_prepare
        self.click_confirmation(accept=True)
        self.assertTrue(self.row('chosen').isHidden())
        self.assertIn('Deleting tracks', self.w.status_label.text())
        self.fixture.wait(entered.is_set)
        self.fixture.store.apply.assert_not_called()
        self.capture(self.w, 'delete-pending-graveyard')
        back = next(button for button in self.w.findChildren(QPushButton)
                    if button.text() == '←  Back' and button.isVisible())
        QTest.mouseClick(back, Qt.LeftButton)
        self.assertEqual(self.w.body_stack.currentIndex(), 0)
        tree = self.w.tree
        for role, value, key in ((COLLECTION_ROLE, True, 'sb:Collection'),
                                 (CUSTOM_ROLE, 'All Local', 'sb:All Local')):
            item = next(tree.topLevelItem(index) for index in range(tree.topLevelItemCount())
                        if tree.topLevelItem(index).data(0, role) == value)
            QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=QPoint(100, tree.visualItemRect(item).center().y()))
            self.assertEqual(self.w._view_key, key)
            self.assertIn('Deleting tracks', self.w.status_label.text())
        # Returning from Settings can leave the fixture app inactive on Cocoa.
        # A widget can own window focus while keyboard input goes to another app.
        self.w.raise_()
        self.w.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(self.w))
        QTest.mouseClick(self.w.search, Qt.LeftButton)
        self.fixture.wait(self.w.search.hasFocus)
        QTest.keyClicks(self.w.search, 'untouched')
        self.assertEqual(self.w.search.text(), 'untouched')
        self.assertEqual([row['id'] for row in self.w.model._rows], ['untouched'])
        QTest.keyClick(self.w.search, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClick(self.w.search, Qt.Key_Backspace)
        self.assertEqual(self.w.search.text(), '')
        self.w._set_status_text('Ready')
        self.assertIn('Deleting tracks', self.w.status_label.text())
        self.assertEqual(len(self.dialogs), 1)
        self.assertFalse(any(isinstance(widget, QMessageBox) and widget.isVisible()
                             for widget in self.app.topLevelWidgets()))
        self.capture(self.w, 'delete-pending-browser')
        release.set()
        self.fixture.wait(lambda: self.fixture.store.apply.call_count == 1
                          and self.c._prepared_turn is None and not self.w._removal_checkpoint.pending)
        self.fixture.store.prepare.assert_called_once(); self.fixture.store.apply.assert_called_once()
        self.assertEqual(len(self.w.findChildren(QMessageBox)), 1)
        if self.output is not None:
            (self.output / 'accept.json').write_text(json.dumps(dict(scope=__doc__, dialogs=1,
                native_backend=False, native_sql=False, audio_played=False,
                pending_navigation=True, pending_search=True, images=self.evidence), indent=2) + '\n')

    def test_cancel_has_no_admission_native_preparation_or_row_hide(self):
        before = read_state(self.w._state_repository.path)
        self.click_confirmation(accept=False)
        self.assertFalse(self.row('chosen').isHidden())
        self.assertFalse(self.c.pending_delete_ids)
        self.assertFalse(self.c.admission.pending)
        self.assertEqual(len(self.w.findChildren(QMessageBox)), 1)
        self.fixture.store.prepare.assert_not_called(); self.fixture.store.apply.assert_not_called()
        self.assertEqual(read_state(self.w._state_repository.path), before)

"""Exercise the shared footer on Cocoa without probing or writing mounted volumes."""
from itertools import product
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desktop import theme
from desktop.cdj_exports import CdjExports, CdjLane
from desktop.device_export_footer import ExportPanel
from desktop.export_session_presentation import SessionView
from desktop.ipod_exports import IpodExports
from soundbox.device_operations import DeviceCommand, DeviceSessionIdentity, Phase
from soundbox.operation_control import CancellationReason
from tests import test_device_navigation_publication as fixtures


class FooterMatrixCocoa(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != 'cocoa':
            raise AssertionError('Footer geometry and button routing require Cocoa')

    def setUp(self):
        case = fixtures.DeviceNavigationPublication()
        case.app = self.app
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.window = case.window
        self.window.setStyleSheet(theme.QSS)
        self.window.show()
        self.addCleanup(self.window.hide)
        self.window.resize(1, 820)
        self.app.processEvents()
        self.minimum = self.window.width()
        self.cdj = CdjExports(self.window)
        self.addCleanup(self.cdj.close)
        self.native = IpodExports(self.window)
        self.addCleanup(self.native.close)
        self.footer = self.cdj.footer
        self.coordinator = self.window._device_coordinator

    def start_five(self):
        keys = []
        roles = [('Deck', 'ipod'), ('USB C', 'generic_usb'), ('A', 'generic_usb'),
                 ('Long removable volume name', 'generic_usb'), ('B', 'ipod')]
        for name, role in roles:
            path = '/synthetic/' + name
            if path not in self.coordinator.mounts:
                self.coordinator.observe(DeviceSessionIdentity(path, len(keys) + 1))
            key = (path, role, self.coordinator.mounts[path].mount_epoch)
            if role == 'ipod':
                target = self.native.get(path)
                self.footer.begin(target.footer_key)
                target.progress.show()
            else:
                self.cdj._register_panel(key, path)
            panel = self.footer.panels[key]
            panel.caption.setText('hidden filename.wav')
            panel.progress.setValue(330)
            keys.append(key)
        return keys

    def test_five_measurements_keep_cancel_positions_through_selection_and_digit_changes(self):
        keys = self.start_five()
        stack = self.footer.stack
        error = 'One source file changed during export'
        for width, total, errors in product((self.minimum, 1440, 2000), (509, 12345, 444444), ((), (error,))):
            with self.subTest(width=width, total=total, errors=errors):
                self.window.resize(width, 820)
                anchors = None
                for count, selected in zip((0, 9, 10, 100, total), reversed(keys)):
                    self.footer.select(selected)
                    view = SessionView(f'{count}/{total}', 'hidden filename.wav', 330, '33%', False, errors)
                    for panel in self.footer.live.values():
                        panel.show_measurement(view)
                    self.app.processEvents()
                    self.assertEqual(self.window.width(), width)
                    panels = stack.visible_panels
                    self.assertEqual(panels, tuple(self.footer.panels[key] for key in keys))
                    self.assertEqual(len({panel.y() for panel in panels}), 1)
                    self.assertNotEqual(panels[0].name.text(), panels[1].name.text())
                    right = -1
                    positions = []
                    for panel in panels:
                        self.assertTrue(stack.rect().contains(panel.geometry()))
                        self.assertGreater(panel.x(), right)
                        right = panel.geometry().right()
                        self.assertTrue(panel.caption.isHidden())
                        self.assertTrue(panel.cancel.isEnabled())
                        self.assertTrue(panel.cancel.accessibleName())
                        self.assertEqual(panel.counter.text(), view.counter)
                        self.assertGreaterEqual(panel.counter.contentsRect().width(),
                                                panel.counter.fontMetrics().horizontalAdvance(view.counter))
                        widgets = [panel.progress, panel.counter, panel.cancel]
                        if errors:
                            detail = panel.notice if panel.notice.isVisible() else panel.error
                            self.assertEqual(detail.toolTip(), error)
                            widgets.append(detail)
                        edge = -1
                        for widget in widgets:
                            self.assertTrue(widget.isVisible())
                            self.assertTrue(panel.rect().contains(widget.geometry()))
                            self.assertGreater(widget.x(), edge)
                            edge = widget.geometry().right()
                        positions.append(panel.cancel.mapTo(stack, panel.cancel.rect().center()).x())
                    if anchors is None:
                        anchors = positions
                    self.assertEqual(positions, anchors)

    def test_rendered_target_gap_matches_cancel_and_completion_at_each_density(self):
        keys = [('/synthetic/TEST-2', 'generic_usb', 1)]
        keys.extend((f'/synthetic/USB{i}', 'generic_usb', i) for i in range(2, 6))
        panel = ExportPanel(self.window)
        self.footer.register(keys[0], 'TEST-2 · USB', panel)
        for count, key in enumerate(keys, 1):
            if count > 1:
                self.cdj._register_panel(key, key[0])
            self.footer.begin(keys[0])
            panel.progress.show()
            for width in (self.minimum, 1300, 1960):
                with self.subTest(panels=count, width=width):
                    self.window.resize(width, 820)
                    for counter in ('0/509', '37/509', '509/509'):
                        panel.show_measurement(SessionView(counter, '', 330, '33%', False, ()))
                        self.app.processEvents()
                        rendered_end = panel.name.x() + panel.name.fontMetrics().horizontalAdvance(panel.name.text())
                        name_gap = panel.progress.x() - rendered_end
                        self.assertTrue(panel.counter.alignment() & Qt.AlignRight)
                        counter_end = panel.counter.x() + panel.counter.contentsRect().right() + 1
                        self.assertEqual(name_gap, panel.cancel.x() - counter_end)
                        self.assertGreater(name_gap, 0)
                        self.assertLessEqual(name_gap, 12)
            bar_start = panel.progress.x()
            panel.caption.setText('Playlist Export Completed')
            self.footer.finish(keys[0], completed=True)
            self.footer._hide_metrics(keys[0], self.footer.completions[keys[0]])
            self.app.processEvents()
            self.assertTrue(panel.caption.isVisible())
            self.assertEqual(panel.caption.x(), bar_start)

    def test_nonselected_cancel_owns_only_its_attachment_and_role(self):
        keys = self.start_five()
        states = {}
        for key in keys:
            path, role, _ = key
            domain = 'ipod' if role == 'ipod' else 'cdj'
            command = DeviceCommand(self.coordinator.mounts[path], 'plan', domain=domain)
            # Inert workers keep the real independent cancellation events alive.
            state = self.coordinator.begin(command, object(), Phase.PLANNING, independent=True)
            self.addCleanup(self.coordinator.finished, state.worker)
            states[key] = state
            if domain == 'cdj':
                self.cdj.lanes[key] = CdjLane(path, role, request=object(), state=state, phase='planning')
        cancelled = set()
        for index in (1, 4, 0, 3, 2):
            self.footer.select(keys[(index + 1) % len(keys)])
            self.app.processEvents()
            key = keys[index]
            button = self.footer.panels[key].cancel
            self.assertTrue(button.isVisible() and button.isEnabled())
            QTest.mouseClick(button, Qt.LeftButton)
            cancelled.add(key)
            self.assertEqual({k for k, state in states.items() if state.cancellation.is_set()}, cancelled)
            self.assertEqual(states[key].cancellation.reason, CancellationReason.USER_CANCEL)

    def test_long_usb_error_survives_device_selection_and_uses_free_space(self):
        keys = self.start_five()
        failed = keys[2]
        panel = self.footer.panels[failed]
        message = 'Unowned CDJ file conflicts with the export: PIONEER/USBANLZ/P03E/000263D6/ANLZ0000.DAT'
        summary = 'USB file conflict'
        view = SessionView('0/93', '', 0, '0%', False, (message,))
        panel.show_measurement(view)
        panel.caption.setText(message)
        self.footer.finish(failed, failed=True)
        self.app.processEvents()
        self.assertTrue(panel.notice.isVisible())
        self.assertEqual(panel.notice.text(), 'Failed')
        self.assertEqual(panel.notice.toolTip(), summary)
        self.assertTrue(panel.rect().contains(panel.notice.geometry()))
        for key in keys[3:]:
            self.footer.finish(key)
        self.footer.select(None)
        self.app.processEvents()
        self.assertTrue(panel.caption.isVisible())
        self.assertFalse(panel.notice.isVisible())
        self.footer.finish(keys[0])
        self.window.resize(1300, 820)
        for selected in (keys[1], failed, None):
            self.footer.select(selected)
            self.app.processEvents()
            self.assertTrue(self.footer.panels[keys[1]].cancel.isVisible())
            self.assertTrue(panel.caption.isVisible())
            self.assertFalse(panel.notice.isVisible())
            self.assertEqual(panel.caption.toolTip(), summary)
            self.assertEqual(panel.caption.text(), summary)
            self.assertGreaterEqual(panel.caption.contentsRect().width(),
                                    panel.caption.fontMetrics().horizontalAdvance(summary))
        self.footer.begin(failed)
        panel.progress.show()
        panel.show_measurement(view)
        self.app.processEvents()
        self.assertTrue(panel.error.isVisible())
        self.assertGreater(panel.error.x(), panel.cancel.geometry().right())
        self.assertEqual(panel.error.toolTip(), summary)
        self.assertGreater(panel.error.width(), 100)

    def test_export_delete_retry_ignores_old_completion_and_detached_callbacks(self):
        footer = self.footer
        for first_delete, failed, detach_first in product((True, False), repeat=3):
            with self.subTest(first_delete=first_delete, failed=failed, detach_first=detach_first):
                old = DeviceSessionIdentity('/synthetic/USB', 5)
                new = DeviceSessionIdentity(old.path, old.mount_token)
                first = (old.path, 'generic_usb', old.mount_epoch)
                retry = (old.path, 'generic_usb-delete', old.mount_epoch)
                if first_delete:
                    first, retry = retry, first
                replacement = (new.path, 'generic_usb', new.mount_epoch)
                for key in (first, retry, replacement):
                    footer.register(key, 'USB · USB', ExportPanel(self.window))
                footer.begin(first)
                footer.select(first)
                footer.finish(first, failed=failed, completed=not failed)
                token = footer.completions.get(first)
                footer.begin(retry)
                if not failed:
                    footer._hide_metrics(first, token)
                    footer._retire_completion(first, token)
                self.assertEqual(footer.stack.visible_panels, (footer.panels[retry],))
                if detach_first:
                    footer.retire_attachment(old)
                footer.begin(replacement)
                footer.select(replacement)
                panel = footer.panels[replacement]
                panel.caption.setText('Replacement failed')
                footer.finish(replacement, failed=True)
                if not detach_first:
                    footer.retire_attachment(old)
                self.assertIn(retry, footer.live)
                footer.finish(retry)
                footer.remove(retry)
                self.app.processEvents()
                self.assertEqual(footer.current_key, replacement)
                self.assertEqual(footer.stack.visible_panels, (panel,))
                self.assertTrue(panel.caption.isVisible())
                self.assertEqual(panel.caption.text(), 'Replacement failed')
                footer.retire_attachment(new)
                self.assertEqual(footer.stack.visible_panels, (footer.legacy,))

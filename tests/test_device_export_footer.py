"""Independent operation panels cannot replace another target's visible status."""
import unittest

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QComboBox, QHBoxLayout, QLabel, QWidget

from desktop.device_export_footer import get_device_export_footer
from desktop import theme


class DeviceExportFooterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = QWidget()
        self.host._status_footer_layout = QHBoxLayout(self.host)
        self.footer = get_device_export_footer(self.host)
        self.addCleanup(self.host.deleteLater)

    def test_cloud_error_expires_without_restoring_paths_or_dismissing_retry(self):
        from pathlib import Path
        from unittest.mock import patch
        from desktop.device_export_footer import ExportPanel
        from desktop.export_session_presentation import SessionView
        from soundbox.source_read_retry import source_read_error

        key = ('SONNY', 'ipod', 3)
        panel = ExportPanel(self.host)
        self.footer.register(key, 'SONNY · iPod', panel)
        raw = source_read_error(Path('/Users/private/Library/CloudStorage/Set/20.wav'),
                                OSError(81, 'Need authenticator'))
        for attempt in range(2):
            self.footer.begin(key)
            self.footer.select(key)
            panel.show_measurement(SessionView('0/93', '', 0, '0%', False, (raw,)))
            self.assertEqual(panel.error.text(), 'Cloud sign-in required')
            self.assertEqual(panel.error.toolTip(), panel.error.text())
            panel.caption.setText(raw)
            panel.caption.setToolTip(raw)
            panel.progress.setToolTip(raw)
            with patch('desktop.device_export_footer.QTimer.singleShot') as schedule:
                self.footer.finish(key, failed=True)
            delay, owner, expire = schedule.call_args.args
            self.assertEqual(delay, 12000)
            self.assertIs(owner, self.footer)
            self.assertEqual(panel.caption.text(), 'Cloud sign-in required')
            self.assertEqual(panel.caption.toolTip(), panel.caption.text())
            self.assertFalse(panel.progress.toolTip())
            if attempt == 0:
                stale = expire
            else:
                stale()
                self.assertEqual(self.footer.stack.visible_panels, (panel,))
                expire()
                self.footer.select(key)
                self.assertEqual(self.footer.stack.visible_panels, (self.footer.legacy,))

    def test_new_export_clears_failure_on_other_drive_and_keeps_live_exports(self):
        from desktop.device_export_footer import ExportPanel

        failed, busy, new = [('drive', 'generic_usb', index) for index in range(3)]
        for key in (failed, busy, new):
            self.footer.register(key, 'USB', ExportPanel(self.host))
        self.footer.begin(failed)
        self.footer.begin(busy)
        panel = self.footer.panels[failed]
        panel.caption.setText('Cannot read source: /Users/private/song.wav')
        self.footer.finish(failed, failed=True)
        self.assertEqual(panel.caption.text(), 'Source file unavailable')
        self.footer.begin(new)
        self.assertEqual(self.footer.stack.visible_panels,
                         (self.footer.panels[busy], self.footer.panels[new]))
        self.footer.select(failed)
        self.assertNotIn(panel, self.footer.stack.visible_panels)

    def test_single_usb_gap_matches_centered_counter_without_moving_cancel(self):
        from dataclasses import replace
        from desktop.device_export_footer import ExportPanel
        from desktop.export_session_presentation import SessionView

        key = ('TEST-2', 'generic_usb', 1)
        panel = ExportPanel(self.host)
        self.host.setStyleSheet(theme.QSS)
        self.host.resize(1280, 40)
        self.host.show()
        self.footer.register(key, 'TEST-2 · USB', panel)
        self.footer.begin(key)
        view = SessionView('0/509', '', 0, '0%', False, ())
        panel.show_measurement(view)
        self.app.processEvents()
        before = panel.progress.x() - panel.name.x() - panel.name.fontMetrics().horizontalAdvance(panel.name.text())
        after = (panel.counter.x() - panel.progress.geometry().right() - 1
                 + (panel.counter.width() - panel.counter.fontMetrics().horizontalAdvance(view.counter)) / 2)
        self.assertLessEqual(abs(before - after), 4)
        start = panel.progress.x(), panel.cancel.x()
        panel.show_measurement(replace(view, counter='509/509'))
        self.app.processEvents()
        self.assertEqual(start, (panel.progress.x(), panel.cancel.x()))
        panel.caption.setText('Playlist Export Completed')
        self.footer.finish(key, completed=True)
        self.footer._hide_metrics(key, self.footer.completions[key])
        self.app.processEvents()
        self.assertTrue(panel.caption.isVisible())
        self.assertEqual(panel.caption.x(), start[0])

    def test_other_targets_updates_and_removal_do_not_steal_selected_panel(self):
        first, second = QWidget(), QWidget()
        first_label, second_label = QLabel('iPod copying', first), QLabel('USB copying', second)
        self.footer.register(('first', 'ipod', 'epoch1'), 'First iPod', first)
        self.footer.register(('second', 'cdj', 'epoch2'), 'Second USB', second)
        self.footer.select(('first', 'ipod', 'epoch1'))
        second_label.setText('USB failed')
        self.assertIs(self.footer.stack.currentWidget(), first)
        self.assertEqual(first_label.text(), 'iPod copying')
        self.footer.remove(('second', 'cdj', 'epoch2'))
        self.assertIs(self.footer.stack.currentWidget(), first)

    def test_same_path_new_attachment_has_distinct_retained_panel(self):
        old, new = QWidget(), QWidget()
        old_key, new_key = ('same', 'ipod', 'old'), ('same', 'ipod', 'new')
        self.footer.register(old_key, 'Old attachment', old)
        self.footer.register(new_key, 'Current attachment', new)
        self.footer.select(new_key)
        self.footer.remove(old_key)
        self.assertIs(self.footer.stack.currentWidget(), new)
        with self.assertRaises(RuntimeError):
            self.footer.register(new_key, 'Foreign owner', old)

    def test_retiring_an_attachment_keeps_live_callbacks_and_replacement_failure(self):
        from desktop.device_export_footer import ExportPanel
        from soundbox.device_operations import DeviceSessionIdentity

        old = DeviceSessionIdentity('/synthetic/USB', 7)
        replacement = DeviceSessionIdentity(old.path, old.mount_token)
        idle = (old.path, 'ipod', old.mount_epoch)
        active = (old.path, 'ipod_usb', old.mount_epoch)
        newer = (old.path, 'ipod', replacement.mount_epoch)
        for key in (idle, active, newer):
            self.footer.register(key, 'Device', ExportPanel(self.host))
            self.footer.begin(key)
        self.footer.finish(idle, completed=True)
        token = self.footer.completions[idle]
        self.footer.select(idle)
        self.footer.finish(newer, failed=True)
        self.footer.retire_attachment(old)
        self.footer._retire_completion(idle, token)
        self.assertNotIn(idle, self.footer.panels)
        self.assertNotIn(idle, self.footer.completions)
        self.assertIsNone(self.footer.current_key)
        self.assertEqual(self.footer.stack.visible_panels,
                         (self.footer.panels[active], self.footer.panels[newer]))
        self.footer.finish(active)
        self.assertEqual(self.footer.stack.visible_panels, (self.footer.panels[newer],))

    def test_sidebar_eject_after_cancel_shows_ejected_while_browsing_collection(self):
        from unittest.mock import patch
        from desktop.device_export_footer import ExportPanel
        from soundbox.device_operations import DeviceSessionIdentity
        from tests.test_device_navigation_publication import DeviceNavigationPublication
        from tests.test_eject_session_ownership import Process

        case = DeviceNavigationPublication()
        case.app = self.app
        case.setUp()
        self.addCleanup(case.doCleanups)
        window = case.window
        identity = DeviceSessionIdentity('/synthetic/USB', 7)
        window._device_coordinator.observe(identity)
        footer = get_device_export_footer(window)
        key = (identity.path, 'generic_usb', identity.mount_epoch)
        panel = ExportPanel(window)
        footer.register(key, 'USB', panel)
        footer.begin(key)
        footer.select(key)
        panel.caption.setText('Export cancelled')
        footer.finish(key)
        window._show_collection()
        self.assertEqual(footer.stack.visible_panels, (panel,))
        process = Process(window)
        with patch('desktop.device_browser.QProcess', return_value=process):
            window._eject(identity.path)
            self.assertEqual(process.calls, [('diskutil', ['eject', identity.path])])
            process.finished.emit(0, 0)
        self.assertEqual(footer.stack.visible_panels, (footer.legacy,))
        self.assertEqual(window.status_label.text(), 'Ejected ✓')

    def test_instant_success_eases_only_the_painted_value_and_restart_clears_the_sweep(self):
        from PySide6.QtWidgets import QStyleOptionProgressBar
        from desktop.device_export_footer import ExportPanel
        from tests.test_export_session import session, accept, audio

        owner = session()
        panel = ExportPanel(self.host)
        key = ('usb', 'generic_usb', 1)
        self.footer.register(key, 'USB', panel)
        self.footer.begin(key)
        accept(owner, 'playlist', ('a', 'b'))
        bar = panel.progress
        bar.apply_snapshot(owner.snapshot())
        owner.resolve_delta(owner.take_delta(), (audio('a', 'a', reused=True),
                            audio('b', 'b', reused=True)), verified_ids=('a', 'b'))
        bar.apply_snapshot(owner.snapshot())
        self.assertEqual(panel.counter.text(), '0/2')
        self.assertEqual(bar.text(), '0%')
        seal = owner.seal()
        owner.begin_publication(seal)
        owner.finish_publication(seal)
        bar.apply_snapshot(owner.snapshot())
        self.footer.finish(key, completed=True)
        self.assertEqual(bar.value(), 1000)
        self.assertEqual(panel.counter.text(), '2/2')
        self.assertTrue(panel.cancel.isHidden())
        option = QStyleOptionProgressBar()
        bar.sweep.setCurrentTime(bar.sweep.duration() // 2)
        bar.initStyleOption(option)
        self.assertEqual((option.progress, option.text), (500, '50%'))
        token = self.footer.completions[key]
        self.footer.begin(key)
        self.footer._hide_metrics(key, token)
        self.footer._retire_completion(key, token)
        bar.initStyleOption(option)
        self.assertEqual(option.progress, bar.value())
        self.assertFalse(bar.isHidden())
        self.assertIn(key, self.footer.live)

    def test_last_finisher_keeps_its_message_after_other_target_expires(self):
        from desktop.device_export_footer import ExportPanel
        for key in ('a', 'b'):
            self.footer.register(key, key, ExportPanel(self.host))
            self.footer.begin(key)
            self.footer.select(key)
        self.footer.finish('b', completed=True)
        self.footer._retire_completion('b', self.footer.completions['b'])
        self.footer.finish('a', completed=True)
        self.assertEqual(self.footer.stack.visible_panels, (self.footer.panels['a'],))
        self.footer._retire_completion('a', self.footer.completions['a'])
        self.assertEqual(self.footer.stack.visible_panels, (self.footer.legacy,))

    def test_five_live_targets_stay_on_one_line_at_window_minimum_without_moving_cancel(self):
        from dataclasses import replace
        from unittest.mock import patch

        from desktop.cdj_exports import CdjExports
        from desktop.device_export_footer import ExportPanel
        from desktop.export_session_presentation import SessionView

        from tests import test_device_navigation_publication as fixture
        case = fixture.DeviceNavigationPublication()
        case.app = self.app
        case.setUp()
        self.addCleanup(case.doCleanups)
        window = case.window
        window.setStyleSheet(theme.QSS)
        window.show()
        self.addCleanup(window.hide)
        self.app.processEvents()
        minimum = window.minimumWidth()
        controller = CdjExports(window)
        footer = controller.footer
        keys = [(f'/fixture/Test{i}', 'generic_usb' if i % 2 == 0 else 'ipod', i)
                for i in range(5)]
        view = SessionView('9/9999', 'hidden.wav', 450, '45%', False, ())
        for key in keys:
            if key[1] == 'generic_usb':
                controller._register_panel(key, key[0])
            else:
                footer.register(key, f'SONNY{key[-1]} · iPod', ExportPanel(window))
                footer.begin(key)
            panel = footer.panels[key]
            panel.progress.setValue(450)
            panel.caption.setText(view.filename)
            panel.show_measurement(view)
        footer.select(keys[-1])
        for width in (1500, 700, 1000, 1300, minimum):
            window.resize(width, 800)
            self.app.processEvents()
            self.assertEqual(window.minimumWidth(), minimum)
            self.assertEqual(footer.stack.parentWidget().height(), 28)
            panels = list(footer.live.values())
            self.assertEqual(len({panel.y() for panel in panels}), 1)
            for index, panel in enumerate(panels):
                self.assertTrue(panel.cancel.isVisible())
                self.assertTrue(footer.stack.rect().contains(panel.geometry()))
                self.assertLess(panel.progress.geometry().right(), panel.counter.x())
                for label in (panel.name, panel.counter, panel.progress):
                    self.assertGreaterEqual(label.contentsRect().width(),
                                            label.fontMetrics().horizontalAdvance(label.text()))
                self.assertTrue(panel.caption.isHidden())
                self.assertGreaterEqual(panel.progress.width(), 44)
                self.assertLess(panel.counter.geometry().right(), panel.cancel.x())
                self.assertTrue(panel.rect().contains(panel.cancel.geometry()))
                for other in panels[:index]:
                    self.assertFalse(panel.geometry().intersects(other.geometry()))
            before = [panel.cancel.x() for panel in panels]
            for panel in panels:
                panel.show_measurement(replace(view, counter='1000/9999'))
            self.app.processEvents()
            self.assertEqual([panel.cancel.x() for panel in panels], before)
        with patch.object(controller, 'cancel_target') as cancel:
            panels[0].cancel.click()
            cancel.assert_called_once_with(keys[0])
        first = panels[0]
        first.caption.setText('Unowned CDJ file conflicts with the export')
        footer.finish(keys[0], failed=True)
        self.app.processEvents()
        self.assertTrue(first.notice.isVisible())
        self.assertTrue(first.cancel.isHidden())
        self.assertGreater(first.notice.x(), first.counter.geometry().right())
        self.assertEqual(first.notice.toolTip(), first.caption.text())
        window.resize(2000, 800)
        self.app.processEvents()
        self.assertTrue(first.caption.isVisible())
        self.assertFalse(first.notice.isVisible())
        self.assertTrue(first.progress.isHidden())
        self.assertTrue(first.counter.isHidden())
        self.assertGreater(first.caption.x(), first.name.geometry().right())
        self.assertGreaterEqual(first.caption.contentsRect().width(),
                                first.caption.fontMetrics().horizontalAdvance(first.caption.text()))
        for key in keys[1:4]:
            footer.finish(key, completed=True)
        self.app.processEvents()
        self.assertTrue(first.progress.isVisible())
        self.assertTrue(first.counter.isVisible())
        self.assertTrue(first.caption.isVisible())
        self.assertGreaterEqual(first.caption.contentsRect().width(),
                                first.caption.fontMetrics().horizontalAdvance(first.caption.text()))
        self.assertTrue(first.cancel.isHidden())
        self.assertGreater(first.caption.x(), first.counter.geometry().right())
        self.assertEqual(first.caption.toolTip(), first.caption.text())
        self.assertTrue(panels[-1].cancel.isVisible())
        self.assertTrue(panels[-1].cancel.isEnabled())

    def test_footer_never_constructs_a_selector_control(self):
        self.footer.register(('first', 'ipod', 'epoch1'), 'First iPod', QWidget())
        self.assertEqual(self.host.findChildren(QComboBox), [])


class DeviceFooterAppearance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_ready_and_registered_roles_share_the_rendered_bar_surface(self):
        from tests import test_device_navigation_publication as fixture
        previous_style = self.app.styleSheet()
        self.addCleanup(self.app.setStyleSheet, previous_style)
        self.app.setStyleSheet(theme.QSS)
        case = fixture.DeviceNavigationPublication()
        case.app = self.app
        case.setUp()
        self.addCleanup(case.doCleanups)
        window = case.window
        window.resize(1000, 700)
        window.show()
        self.addCleanup(window.hide)
        self.app.processEvents()
        bar = window._legacy_status_panel.parentWidget()

        def assert_surface():
            self.app.processEvents()
            pixmap = bar.grab()
            image = pixmap.toImage()
            ratio = pixmap.devicePixelRatio()
            for x in (4, bar.width()-35):
                self.assertEqual(image.pixelColor(round(x*ratio), round(bar.height()/2*ratio)),
                                 QColor(theme.PANEL2))
            self.assertEqual(bar.findChildren(QComboBox), [])

        assert_surface()  # Ready, before the export presentation is initialized.
        footer = get_device_export_footer(window)
        assert_surface()
        for key, caption in ((('same', 'ipod', 'epoch1'), 'iPod copying'),
                             (('usb', 'generic_usb', 'epoch2'), 'USB copying')):
            if key[1] == 'generic_usb':
                from desktop.cdj_exports import CdjExports
                controller = CdjExports(window)
                window._cdj_exports = controller
                panel = controller.panel
                controller.caption.setText(caption)
                controller.progress.setValue(500)
            else:
                panel = QWidget(window)
                layout = QHBoxLayout(panel)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.addWidget(QLabel(caption))
                layout.addStretch(1)
            footer.register(key, caption, panel)
            footer.select(key)
            self.assertIs(footer.stack.currentWidget(), panel)
            assert_surface()
            if key[1] == 'generic_usb':
                for widget, x, expected in ((controller.progress, 40, theme.PURPLE_LIGHT),
                                             (controller.cancel, 4, theme.PANEL)):
                    self.assertTrue(widget.isVisible())
                    pixmap = widget.grab()
                    ratio = pixmap.devicePixelRatio()
                    self.assertEqual(pixmap.toImage().pixelColor(round(x*ratio), round(widget.height()/2*ratio)),
                                     QColor(expected))
        footer.select(None)
        self.assertIs(footer.stack.currentWidget(), footer.legacy)
        assert_surface()
        window.hide()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

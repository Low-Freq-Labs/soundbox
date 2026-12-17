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
                             (('same', 'ipod_usb', 'epoch1'), 'USB copying')):
            if key[1] == 'ipod_usb':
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
            if key[1] == 'ipod_usb':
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

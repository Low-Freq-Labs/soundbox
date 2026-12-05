"""Complete Track Info first frames at the existing 800-point dialog width."""
import unittest

from PySide6.QtCore import QPoint, QStandardPaths
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QApplication, QDialogButtonBox, QLabel, QScrollArea, QWidget,
)

from desktop.theme_controller import install
from desktop.track_info import TrackInfoDialog


EXPECTED_FIELDS = {
    'title', 'artist', 'album', 'year', 'releaseDate', 'bpm', 'key',
    'playCount', 'rating', 'genre', 'label', 'color', 'hotCueAutoLoad',
    'publishInfo', 'lyricist', 'comments', 'message', 'myTags',
}


def fixture_dialog():
    """Construct only the dialog; no MainWindow, source, artwork or providers."""
    return TrackInfoDialog(
        dict(title='Fixture title', artist='Fixture artist', album='Fixture album',
             year='2026', comments='A saved fixture note.', key='8A',
             location='/synthetic/Fixture artist/Fixture album/Fixture title.wav'),
        save=lambda _changes: False, native_values={'key': '700'},
        native_choices={'key': [('700', '8A (Am)'), ('701', '9A (Em)')]},
    )


class TrackInfoLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        QStandardPaths.setTestModeEnabled(True)
        cls.app = QApplication.instance() or QApplication([])
        cls.previous_font = cls.app.font()
        cls.previous_sheet = cls.app.styleSheet()
        cls.app.setFont(QFontDatabase.systemFont(QFontDatabase.GeneralFont))
        install(cls.app)

    @classmethod
    def tearDownClass(cls):
        cls.app.setFont(cls.previous_font)
        cls.app.setStyleSheet(cls.previous_sheet)

    def setUp(self):
        self.dialog = fixture_dialog()
        self.addCleanup(self.dialog.deleteLater)
        self.addCleanup(self.dialog.close)
        self.dialog.show()
        self.app.processEvents()

    def assert_not_clipped(self, widget):
        self.assertTrue(widget.isVisibleTo(self.dialog), widget.objectName())
        child = widget
        while child is not self.dialog:
            parent = child.parentWidget()
            self.assertIsNotNone(parent)
            self.assertTrue(parent.rect().contains(child.geometry()),
                            (widget.accessibleName(), child.geometry(), parent.rect()))
            child = parent

    def test_initial_height_fits_available_screen_without_a_form_scroll_area(self):
        dialog = self.dialog
        self.assertEqual(dialog.width(), 800)
        self.assertLessEqual(dialog.frameGeometry().height(), dialog.screen().availableGeometry().height())
        self.assertFalse(dialog.findChildren(QScrollArea))
        initial = dialog.size()
        dialog.tabs.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(dialog.size(), initial)

    def test_all_info_fields_and_footer_are_visible_unclipped_at_800_points(self):
        dialog = self.dialog
        dialog.resize(800, dialog.height())
        dialog.tabs.setCurrentIndex(1)
        self.app.processEvents()
        fields = [widget for widget in dialog.findChildren(QWidget)
                  if widget.property('infoField')]
        self.assertEqual({widget.property('infoField') for widget in fields}, EXPECTED_FIELDS)
        self.assertEqual(len(fields), len(EXPECTED_FIELDS))
        rectangles = []
        for widget in fields:
            self.assert_not_clipped(widget)
            for index in range(widget.layout().count()):
                child = widget.layout().itemAt(index).widget()
                self.assert_not_clipped(child)
                if isinstance(child, QLabel):
                    self.assertLessEqual(child.fontMetrics().horizontalAdvance(child.text()),
                                         child.contentsRect().width(), child.text())
            rectangle = widget.rect().translated(widget.mapTo(dialog, QPoint()))
            self.assertFalse(any(rectangle.intersects(other) for other in rectangles))
            rectangles.append(rectangle)
        buttons = dialog.findChild(QDialogButtonBox)
        self.assert_not_clipped(buttons)
        self.assertEqual({button.text() for button in buttons.buttons()}, {'Save', 'Close'})
        for button in buttons.buttons():
            self.assert_not_clipped(button)
        note = next(label for label in dialog.findChildren(QLabel)
                    if label.text() == 'Edits are saved to the shared rekordbox library.')
        self.assert_not_clipped(note)
        self.assertLessEqual(note.fontMetrics().horizontalAdvance(note.text()), note.contentsRect().width())
        self.assertLess(max(rectangle.bottom() for rectangle in rectangles),
                        buttons.mapTo(dialog, QPoint()).y())

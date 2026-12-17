"""Device clocks remain complete and missing Rockbox durations stay unknown."""
from types import SimpleNamespace
import sys
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
import shiboken6

from desktop.device_playlists import duration_column_width
from desktop.stock_device_view import StockIpodPages, _composite_song_rows, _duration


class StockDeviceDuration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dispose_pages(self, pages):
        self.app.processEvents()
        pages.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def test_hour_digits_and_unknown_are_distinct_from_zero(self):
        self.assertEqual(_duration(3_723_000), '01:02:03')
        self.assertEqual(_duration(36_723_000), '10:12:03')
        self.assertEqual(_duration(62_000), '1:02')
        self.assertEqual(_duration(0), '0:00')
        self.assertEqual(_duration(None), 'Unknown')

    def test_uncaptured_rockbox_duration_never_claims_zero(self):
        snapshot = SimpleNamespace(tracks=())
        composite = SimpleNamespace(manifest={'files': {
            '/Music/unknown.flac': dict(kind='rockbox-media', title='Unknown'),
            '/Music/known.flac': dict(kind='rockbox-media', title='Known', length_ms=3_723_000),
        }})
        rows = {song.title:song for song in _composite_song_rows(snapshot, composite)}
        self.assertIsNone(rows['Unknown'].length_ms)
        self.assertEqual(_duration(rows['Known'].length_ms), '01:02:03')

    def test_time_minimum_preserves_wider_user_width_after_reveal(self):
        pages = StockIpodPages()
        self.addCleanup(self.dispose_pages, pages)
        header = pages.music_table.horizontalHeader()
        minimum = duration_column_width(header)
        self.assertGreaterEqual(header.sectionSize(4), minimum)
        header.resizeSection(4, minimum + 60)
        pages.set_page(1)
        pages._apply_music_column_widths()
        self.assertEqual(header.sectionSize(4), minimum + 60)
        header.resizeSection(4, 20)
        self.assertGreaterEqual(header.sectionSize(4), minimum)

    def test_deleted_page_cancels_queued_width_update_before_dispatch(self):
        pages = StockIpodPages()
        calls = []
        errors = []
        apply_widths = pages._apply_music_column_widths
        def apply():
            calls.append('width update')
            apply_widths()
        pages._apply_music_column_widths = apply
        with mock.patch.object(sys, 'excepthook', side_effect=lambda *error:errors.append(error)):
            pages.set_page(1)
            self.assertEqual(calls, [])
            shiboken6.delete(pages)
            self.app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.app.processEvents()
        self.assertEqual(errors, [])
        self.assertEqual(calls, [])

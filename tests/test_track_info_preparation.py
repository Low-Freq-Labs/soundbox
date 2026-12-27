"""Prepared Track Info retains complete pixels and exact editor ownership."""
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame, QStackedWidget, QWidget

from desktop.track_info import ArtworkWorker, TrackInfoDialog, TrackInfoMixin
from desktop.track_info_preparation import TrackInfoPreparation, _freeze
from soundbox.library import Library, Track


class _ManualRequests(QObject):
    changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.pending = set()

    def manual_pending(self, identity):
        return identity in self.pending

    def wait_for_manual(self, _identity):
        raise AssertionError('A prepared opening must not wait inside the input handler')


class _Cache:
    def __init__(self, paths):
        self.paths = paths
        self.scope_owner = object()
        self._revision = 0
        self._area = SimpleNamespace(generation=1, art_revision=0)
        self.lookups = []

    def image_path(self, identity):
        self.lookups.append((identity, threading.get_ident()))
        return self.paths[identity]


class _Window(TrackInfoMixin, QFrame):
    def __init__(self, paths):
        super().__init__()
        self._shutting_down = self._state_maintenance = self._state_publication = False
        self._state_repository = SimpleNamespace(generation=1, area=SimpleNamespace(generation=1))
        self._view_key = 'sb:Collection'
        self.stack = QStackedWidget(self)
        self.stack.addWidget(QWidget())
        self.lib = Library({identity: Track(identity, 'Title '+identity, 'Artist', 'file:///never-open/'+identity+'.wav')
                            for identity in ('A', 'B')}, [], '/synthetic/library.xml', source_kind='rekordbox-xml')
        self.selected = 'A'
        self.local = {}
        self.settings = {}
        self.art_cache = _Cache(paths)
        self._art_requests = _ManualRequests(self)
        self._flash_status = mock.Mock()
        self._save_track_info = mock.Mock(return_value=False)
        self._art_pick = mock.Mock()

    def _selected_track(self):
        return self.lib.tracks_by_id.get(self.selected) if self.lib is not None else None

    def _loaded_info_track(self):
        return None

    def _row_for(self, track):
        return {**track.to_row(), **self.local.get(track.track_id, {})}


class TrackInfoCursor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_absent_resource_keeps_native_wait_without_decoding(self):
        from desktop import track_info
        with mock.patch.object(track_info, 'QFile') as files, \
                mock.patch.object(track_info, 'QImage', wraps=QImage) as decode:
            files.exists.return_value = False
            cursor = track_info._themed_wait_cursor()
        decode.assert_not_called()
        self.assertEqual(cursor.shape(), track_info.Qt.WaitCursor)

    def test_present_resource_keeps_accent_and_dark_detail(self):
        from desktop import track_info
        image = QImage(16, 16, QImage.Format_ARGB32)
        image.fill(QColor('black'))
        image.setPixelColor(1, 1, QColor('white'))
        with mock.patch.object(track_info, 'QFile') as files, \
                mock.patch.object(track_info, 'QImage', return_value=image) as decode:
            files.exists.return_value = True
            cursor = track_info._themed_wait_cursor()
        files.exists.assert_called_once_with(':/qt-project.org/mac/cursors/images/spincursor.png')
        decode.assert_called_once_with(files.exists.call_args.args[0])
        pixels = cursor.pixmap().toImage()
        self.assertEqual(pixels.pixelColor(1, 1), QColor(track_info.theme.PURPLE))
        self.assertEqual(pixels.pixelColor(0, 0), QColor('black'))
        self.assertEqual(cursor.hotSpot(), track_info.QCursor(track_info.Qt.WaitCursor).hotSpot())


class SelectedInfoPreparation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.area = tempfile.TemporaryDirectory()
        self.addCleanup(self.area.cleanup)
        paths = {}
        for identity, color in (('A', '#ff0000'), ('B', '#0000ff')):
            image = QImage(80, 80, QImage.Format_ARGB32)
            image.fill(QColor(color))
            path = Path(self.area.name) / (identity+'.png')
            self.assertTrue(image.save(str(path)))
            paths[identity] = path
        self.window = _Window(paths)
        self.preparation = TrackInfoPreparation(self.window)
        self.window._track_info_preparation = self.preparation
        self.release = threading.Event()
        self.reveals = []
        self.exec_info = mock.patch('desktop.track_info._exec_info', side_effect=self.reveal)
        self.exec_info.start()
        self.addCleanup(self.exec_info.stop)
        self.addCleanup(self.close)

    def close(self):
        self.release.set()
        self.preparation.close()
        self.window.deleteLater()
        self.app.processEvents()

    def until(self, predicate):
        deadline = time.monotonic() + 4
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(1)
        self.assertTrue(predicate(), 'Selected information did not reach its complete owned boundary')

    def ready(self):
        self.preparation.schedule()
        self.until(lambda: self.preparation.dialog is not None and self.preparation.dialog._art_ready
                   and not self.preparation.dialog._owner.pending)
        return self.preparation.dialog

    def reveal(self, dialog):
        self.assertTrue(dialog._art_ready)
        self.assertFalse(dialog._art_invalid)
        self.assertFalse(dialog._owner.pending)
        self.assertFalse(dialog._image.isNull())
        self.reveals.append((dialog, dict(dialog.row), dialog._image.copy()))
        dialog.reject()
        dialog.deleteLater()

    def hold(self):
        entered = threading.Event()
        original = ArtworkWorker.run
        def run(worker):
            entered.set()
            if not self.release.wait(4):
                raise RuntimeError('Disposable artwork hold timed out')
            original(worker)
        patcher = mock.patch.object(ArtworkWorker, 'run', run)
        patcher.start()
        self.addCleanup(patcher.stop)
        return entered

    def test_bulk_browsing_coalesces_hidden_dialog_but_open_uses_latest_selection(self):
        self.window.metadata_controller = SimpleNamespace(migration_pending=True)
        self.window._background_library_not_before = time.monotonic() + 60
        self.preparation._prepare()
        self.assertIsNone(self.preparation.dialog)
        self.assertTrue(self.preparation.timer.isActive())
        self.window.selected = 'B'
        self.assertTrue(self.preparation.open(self.window.lib.tracks_by_id['B']))
        self.until(lambda: bool(self.reveals))
        self.assertEqual(self.reveals[0][1]['title'], 'Title B')

    def test_selection_warms_hidden_complete_dialog_and_ready_open_builds_nothing(self):
        self.preparation.schedule()
        self.assertIsNone(self.preparation.dialog)
        dialog = self.ready()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.row['id'], 'A')
        self.assertEqual(dialog._image.pixelColor(0, 0), QColor('#ff0000'))
        self.assertTrue(all(thread != threading.get_ident() for _identity, thread in self.window.art_cache.lookups))
        with mock.patch('desktop.track_info.TrackInfoDialog', side_effect=AssertionError('Late dialog construction')), \
                mock.patch.object(ArtworkWorker, 'start', side_effect=AssertionError('Late cover decode')):
            self.assertTrue(self.preparation.open(self.window.lib.tracks_by_id['A']))
        self.assertIs(self.reveals[0][0], dialog)
        self.assertEqual(self.reveals[0][1]['title'], 'Title A')

    def test_early_open_returns_before_owned_artwork_and_reveals_complete_image(self):
        entered = self.hold()
        self.assertTrue(self.preparation.open(self.window.lib.tracks_by_id['A']))
        self.assertIsNone(self.preparation.dialog)
        self.assertFalse(self.reveals)
        self.until(entered.is_set)
        self.assertFalse(self.reveals)
        tick = mock.Mock()
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, tick)
        self.app.processEvents()
        tick.assert_called_once_with()
        self.release.set()
        self.until(lambda: bool(self.reveals))
        self.assertEqual(self.reveals[0][2].pixelColor(0, 0), QColor('#ff0000'))

    def test_changed_selection_cancels_early_open_and_only_prepares_latest_song(self):
        entered = self.hold()
        self.preparation.open(self.window.lib.tracks_by_id['A'])
        self.until(entered.is_set)
        self.window.selected = 'B'
        self.preparation.schedule()
        self.app.processEvents()
        self.release.set()
        self.until(lambda: self.preparation.dialog is not None and self.preparation.dialog.row['id'] == 'B'
                   and self.preparation.dialog._art_ready and not self.preparation.dialog._owner.pending)
        self.assertFalse(self.reveals)
        self.assertEqual(self.preparation.dialog._image.pixelColor(0, 0), QColor('#0000ff'))
        self.assertLessEqual(len(self.window.findChildren(TrackInfoDialog)), 1)

    def test_changed_source_or_restore_prevents_old_requested_reveal(self):
        entered = self.hold()
        self.preparation.open(self.window.lib.tracks_by_id['A'])
        self.until(entered.is_set)
        self.window._state_repository.area.generation += 1
        self.window.lib = replace(self.window.lib, source='/synthetic/replacement.xml')
        self.release.set()
        self.until(lambda: self.preparation.dialog is None or not self.preparation.dialog._owner.pending)
        self.assertFalse(self.reveals)
        self.window._save_track_info.assert_not_called()

    def test_newer_metadata_replaces_prepared_dialog_before_reveal(self):
        original = self.ready()
        self.window.local['A'] = {'title': 'New pending title', 'comments': 'Newest note'}
        self.assertTrue(self.preparation.open(self.window.lib.tracks_by_id['A']))
        self.assertFalse(self.reveals)
        self.until(lambda: bool(self.reveals))
        self.assertIsNot(self.reveals[0][0], original)
        self.assertEqual(self.reveals[0][1]['title'], 'New pending title')
        self.assertEqual(self.reveals[0][1]['comments'], 'Newest note')

    def test_new_artwork_revision_replaces_old_prepared_pixels(self):
        self.ready()
        cache = self.window.art_cache
        cache.paths['A'] = cache.paths['B']
        cache._revision += 1
        cache._area.art_revision += 1
        self.assertTrue(self.preparation.open(self.window.lib.tracks_by_id['A']))
        self.assertFalse(self.reveals)
        self.until(lambda: bool(self.reveals))
        self.assertEqual(self.reveals[0][2].pixelColor(0, 0), QColor('#0000ff'))

    def test_compatible_same_song_library_replacement_keeps_ready_editor(self):
        dialog = self.ready()
        self.window.lib = replace(self.window.lib, tracks_by_id={identity: replace(track)
            for identity, track in self.window.lib.tracks_by_id.items()})
        self.assertTrue(self.preparation.open(self.window.lib.tracks_by_id['A']))
        self.assertIs(self.reveals[0][0], dialog)

    def test_accepted_manual_cover_waits_without_nested_input_wait(self):
        self.window._art_requests.pending.add('A')
        self.assertTrue(self.preparation.open(self.window.lib.tracks_by_id['A']))
        self.app.processEvents()
        self.assertIsNone(self.preparation.dialog)
        self.assertFalse(self.reveals)
        self.window._art_requests.pending.clear()
        self.window._art_requests.changed.emit()
        self.until(lambda: bool(self.reveals))
        self.assertEqual(self.reveals[0][1]['id'], 'A')

    def test_shutdown_joins_owned_preparation_and_refuses_future_open(self):
        entered = self.hold()
        self.preparation.open(self.window.lib.tracks_by_id['A'])
        self.until(entered.is_set)
        dialog = self.preparation.dialog
        self.window._shutting_down = True
        timer = threading.Timer(.02, self.release.set)
        timer.start()
        self.addCleanup(timer.cancel)
        self.preparation.close()
        self.assertFalse(dialog._owner.pending)
        self.assertFalse(self.reveals)
        self.assertFalse(self.preparation.open(self.window.lib.tracks_by_id['A']))

    def test_exact_raw_scalar_types_and_signed_zero_never_share_opening_signature(self):
        self.assertNotEqual(_freeze({'value': True}), _freeze({'value': 1}))
        self.assertNotEqual(_freeze({'value': 1}), _freeze({'value': 1.0}))
        self.assertNotEqual(_freeze({'value': 0.0}), _freeze({'value': -0.0}))
        self.assertNotEqual(_freeze({'value': None}), _freeze({}))

    def test_observed_and_frozen_values_share_only_exact_completed_capture(self):
        from soundbox.mutation_domain import observe
        value = {'native': [{'value': 1, 'empty': None}], 'typed': False}
        observed = observe(value)
        frozen = observed.frozen_snapshot()
        expected = _freeze(value)
        self.assertEqual(_freeze(observed), expected)
        self.assertEqual(_freeze(frozen), expected)
        observed['native'][0]['value'] = 1.0
        self.assertNotEqual(_freeze(observed), expected)
        self.assertEqual(_freeze(frozen), expected)

    def test_constructor_never_reveals_an_unparented_note_widget(self):
        observed = []
        original = QWidget.setVisible
        def visible(widget, shown):
            if shown and widget.parentWidget() is None:
                observed.append(widget)
            return original(widget, shown)
        with mock.patch.object(QWidget, 'setVisible', visible):
            dialog = self.window._make_track_info_dialog(self.window.lib.tracks_by_id['A'], wait_manual=False)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        self.assertFalse(observed)


if __name__ == '__main__':
    unittest.main()

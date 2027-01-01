"""Menu filesystem hints prepare off-thread and reject departed owners."""
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame

from desktop.browser_observations import BrowserObservations


def _retire_import_frame(frame, owner):
    from desktop.relocation_dialog import RelocationDialog
    owner.drain()
    frame._import_task_owner = None
    for dialog in frame.findChildren(RelocationDialog):
        dialog.close()
    frame.close()
    frame.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


class BrowserHints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        present = self.root / 'present.wav'
        present.write_bytes(b'Generated disposable sentinel')
        self.window = QFrame()
        self.window._shutting_down = self.window._state_maintenance = False
        self.window._state_repository = SimpleNamespace(generation=0, area=SimpleNamespace(generation=0))
        self.window.lib = SimpleNamespace(source=self.root/'source.xml', source_kind='xml', source_library_id='one')
        self.window.imported = {'a': {'path': str(present)}, 'b': {'path': str(self.root/'missing.wav')}}
        self.owner = BrowserObservations(self.window)
        self.addCleanup(self.close)

    def close(self):
        self.owner.close()
        self.window.deleteLater()
        self.app.processEvents()

    def until(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(1)
        self.assertTrue(predicate())

    def invalidate(self, ids):
        from desktop.app import MainWindow
        w = self.window
        w._browser_observations = self.owner
        w._row_cache = {}
        w._cache_gen = 0
        w._schedule_artists_refresh = lambda changed: None
        w._warm_timer = mock.Mock()
        MainWindow._invalidate_rows(w, ids)

    def settle(self):
        self.until(lambda: not self.owner.requested and not self.owner.owner.pending)

    def test_row_edits_preserve_external_file_checks_and_pending_results(self):
        from soundbox.file_locations import is_missing
        path = self.root / 'returning.wav'
        self.window.lib.tracks_by_id = {'track': SimpleNamespace(path=path)}
        self.window.table = QFrame(self.window)
        self.window.table.viewport = lambda: self.window.table
        self.owner.poll.stop()
        self.owner.schedule()
        self.settle()
        self.assertEqual(self.window.table.missing_tracks, {'track'})
        path.write_bytes(b'present')
        with mock.patch('desktop.browser_observations.is_missing', wraps=is_missing) as check:
            for _ in range(10):
                self.invalidate(['track'])
                self.settle()
                check.assert_not_called()
                self.owner._observe_idle()
            self.settle()
            check.assert_called_once_with(path)
        self.assertFalse(self.window.table.missing_tracks)

        entered, release = threading.Event(), threading.Event()

        def held(audio):
            entered.set()
            if not release.wait(3):
                raise RuntimeError('Generated observation timed out')
            return True

        with mock.patch('desktop.browser_observations.is_missing', side_effect=held) as check:
            try:
                self.invalidate(None)
                self.until(entered.is_set)
                self.invalidate(['track'])
            finally:
                release.set()
                self.settle()
            check.assert_called_once_with(path)
        self.assertEqual(self.window.table.missing_tracks, {'track'})

    def test_row_edits_refresh_stale_menu_hints_and_changed_inventories(self):
        path = self.root / 'native.wav'
        self.window.lib.tracks_by_id = {'native': SimpleNamespace(path=path)}
        self.owner.poll.stop()
        self.owner.schedule()
        self.settle()
        self.window._state_repository.generation += 1
        self.assertFalse(self.owner.missing())
        with mock.patch('desktop.browser_observations.is_missing', return_value=True) as check:
            self.invalidate(['native'])
            self.settle()
            self.assertEqual(self.owner.missing(), {'b'})
            check.assert_not_called()
            self.window.imported = {'c': {'path': str(self.root / 'gone.wav')}}
            self.invalidate(['c'])
            self.settle()
            self.assertEqual(self.owner.missing(), {'c'})
            check.assert_called_once_with(path)
            check.reset_mock()
            self.window.lib.source_library_id = 'new'
            self.invalidate(['native'])
            self.settle()
            check.assert_called_once_with(path)

    def test_native_browser_marker_clears_after_the_audio_returns(self):
        path = self.root / 'native.wav'
        self.window.lib.tracks_by_id = {'native': SimpleNamespace(path=path)}
        self.window.table = QFrame(self.window)
        self.window.table.viewport = lambda: self.window.table
        self.window.table.missing_tracks = set()
        self.owner.schedule()
        self.until(lambda: self.window.table.missing_tracks == {'native'})
        path.write_bytes(b'present')
        self.owner.schedule()
        self.until(lambda: not self.window.table.missing_tracks)

    def test_menu_lookup_uses_prepared_hints_without_filesystem_calls(self):
        self.owner.schedule()
        self.until(lambda: self.owner.imported is self.window.imported)
        with mock.patch.object(Path, 'is_file', side_effect=AssertionError('Gesture filesystem read')):
            self.assertEqual(self.owner.missing(), {'b'})

    def test_observation_runs_on_worker_and_departed_source_cannot_publish(self):
        entered, release = threading.Event(), threading.Event()
        threads = []
        original = Path.is_file
        def held(path):
            threads.append(threading.get_ident())
            entered.set()
            if not release.wait(3):
                raise RuntimeError('Generated observation timed out')
            return original(path)
        with mock.patch.object(Path, 'is_file', held):
            try:
                self.owner.schedule()
                self.until(entered.is_set)
                self.window.lib.source_library_id = 'replacement'
            finally:
                release.set()
                self.until(lambda: not self.owner.owner.pending)
        self.assertTrue(threads)
        self.assertNotEqual(threads[0], threading.get_ident())
        self.assertEqual(self.owner.missing(), set())

    def test_newer_import_inventory_and_restore_retire_old_hints(self):
        self.owner.schedule()
        self.until(lambda: self.owner.imported is self.window.imported)
        self.window.imported = {'c': {'path': str(self.root/'new-missing.wav')}}
        self.assertEqual(self.owner.missing(), set())
        self.owner.schedule()
        self.until(lambda: self.owner.imported is self.window.imported)
        self.assertEqual(self.owner.missing(), {'c'})
        self.window._state_repository.area.generation += 1
        self.assertEqual(self.owner.missing(), set())

    def test_closed_owner_never_admits_later_work(self):
        self.owner.close()
        self.owner.schedule()
        self.assertFalse(self.owner.owner.pending)
        self.assertFalse(self.owner.timer.isActive())
        self.assertFalse(self.owner.poll.isActive())

    def test_idle_observation_notices_external_file_changes_without_a_row_refresh(self):
        self.owner.schedule()
        self.until(lambda: self.owner.imported is self.window.imported)
        self.assertNotIn('a', self.owner.missing())
        Path(self.window.imported['a']['path']).unlink()
        self.owner.poll.setInterval(10)
        self.until(lambda: 'a' in self.owner.missing())


class MissingTitle(unittest.TestCase):
    def test_orange_marker_is_clickable_without_editing_the_title(self):
        from PySide6.QtCore import QPoint, Qt
        from desktop.trees import TrackTable, CellEditDelegate
        from desktop.model import TrackModel
        app = QApplication.instance() or QApplication([])
        view = TrackTable()
        self.addCleanup(view.close)
        model = TrackModel([dict(id='song', title='A title')])
        view.setModel(model)
        view.setItemDelegate(CellEditDelegate(view))
        view.missing_tracks = {'song'}
        view.resize(400, 160)
        view.show()
        app.processEvents()
        index = model.index(0, 0)
        self.assertEqual(index.data(), 'A title')
        self.assertEqual(index.data(Qt.EditRole), 'A title')
        self.assertEqual(model.rowCount(), 1)
        calls = []
        view.relocate_requested.connect(calls.append)
        rect = view.visualRect(index)
        def orange():
            image = view.viewport().grab(rect).toImage()
            return any(image.pixelColor(x, y).name() == '#ff9500'
                       for x in range(image.width()) for y in range(image.height()))
        self.assertTrue(orange())
        point = QPoint(rect.left()+11, rect.center().y())
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=point)
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=rect.center())
        self.assertEqual(calls, ['song'])
        self.assertTrue(orange())
        view.missing_tracks = set()
        self.assertFalse(orange())
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=point)
        self.assertEqual(calls, ['song'])

    def test_native_single_verified_match_skips_prompt_and_manual_rename_is_explicit(self):
        from desktop import import_locations
        from desktop.task_owner import TaskOwner
        from soundbox.library import Library, Track
        from tests.support.audio import wave
        from PySide6.QtWidgets import QMessageBox
        self.app = QApplication.instance() or QApplication([])
        w = QFrame()
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        old = root / 'Song.wav'
        folder = root / 'Versions'
        folder.mkdir()
        target = folder / old.name
        wave(target)
        track = Track('1', 'Song', 'Artist', old.as_uri(), total_time=1, size=123,
                      info={'sampleRate':'44100'}, source_uuid='uuid-one')
        w.lib = Library({'1':track}, [], str(root/'master.db'), source_kind='rekordbox-db', source_library_id='123')
        w.titles, w.overrides, w.imported = {}, {}, {}
        w._shutting_down = w._state_maintenance = False
        w._flash_status = mock.Mock()
        owner = TaskOwner(w)
        w._import_task_owner = lambda: owner
        self.addCleanup(_retire_import_frame, w, owner)
        for button in ('Find Automatically', 'Choose File…'):
            if button == 'Choose File…':
                target = target.rename(folder / 'different name.wav')
            from desktop.relocation_dialog import RelocationDialog
            with mock.patch.object(import_locations, '_pick', return_value=str(target)), \
                    mock.patch('soundbox.file_locations.subprocess.run', return_value=SimpleNamespace(stdout=b'')), \
                    mock.patch.object(QMessageBox, 'question') as ask, \
                    mock.patch.object(import_locations, '_save_native') as save:
                import_locations.relocate_missing(w, '1')
                dialog = next(d for d in w.findChildren(RelocationDialog) if d.isVisible())
                if button == 'Find Automatically':
                    dialog.primary.click()
                else:
                    dialog.choose.click()
                    owner.join()
                    save.assert_not_called()
                    self.assertEqual(dialog.selected()[0], target)
                    self.assertEqual(dialog.primary.text(), 'Relocate')
                    dialog.primary.click()
                owner.join()
                self.assertEqual(owner.pending, 0)
                ask.assert_not_called()
                save.assert_called_once()
                self.assertEqual(save.call_args.args[-1].path, str(target))
                self.assertFalse(dialog.isVisible())


class RelocationFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from desktop.task_owner import TaskOwner
        from soundbox.library import Library, Track
        from tests.support.audio import wave
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.targets = []
        for folder in ('Originals', 'Backup'):
            path = self.root / folder / 'Song.wav'
            path.parent.mkdir()
            wave(path)
            self.targets.append(path)
        self.track = Track('1', 'Song', 'Artist', (self.root / 'Song.wav').as_uri(),
                           source_uuid='one', total_time=1, info={'sampleRate':'44100'})
        w = self.window = QFrame()
        w.lib = Library({'1':self.track}, [], str(self.root / 'master.db'),
                        source_kind='rekordbox-db', source_library_id='123')
        w.titles, w.overrides, w.imported = {}, {}, {}
        w._shutting_down = w._state_maintenance = False
        w._flash_status = mock.Mock()
        self.owner = TaskOwner(w)
        w._import_task_owner = lambda: self.owner
        self.save = self.enterContext(mock.patch('desktop.import_locations._save_native'))
        self.addCleanup(_retire_import_frame, w, self.owner)

    def open(self):
        from desktop.import_locations import relocate_missing
        from desktop.relocation_dialog import RelocationDialog
        relocate_missing(self.window, '1')
        self.owner.join()
        return next(d for d in self.window.findChildren(RelocationDialog) if d.isVisible())

    def search(self, paths):
        d = self.open()
        with mock.patch('soundbox.file_locations.relocation_candidates', return_value=paths):
            d.primary.click()
            self.owner.join()
        return d

    def test_long_location_elides_only_the_second_line_and_retains_full_path(self):
        d = self.search(self.targets)
        d.disclosure.click()
        self.app.processEvents()
        before = d.geometry()
        path = '/Music/' + '🎵 Unreleased/' * 32 + 'Song.wav'
        d.location.set_path(path)
        self.app.processEvents()
        first, second = d.location.text().split('\n')
        self.assertTrue(second.endswith('…'))
        self.assertTrue(path.startswith(first + second[:-1]))
        self.assertEqual(d.location.toolTip(), path)
        self.assertEqual(d.geometry(), before)
        d.reject()

    def test_multiple_matches_compact_rows_selection_and_location_lifetime(self):
        from desktop.reviewplayer import ReviewPlayer
        d = self.search(self.targets)
        self.assertEqual(d.table.rowCount(), 2)
        self.assertEqual(len(d.findChildren(ReviewPlayer)), 1)
        self.assertFalse(d.location.isVisible())
        self.assertEqual(d.table.item(0, 0).text(), 'Song.wav')
        self.assertEqual(d.table.item(1, 1).text(), 'Backup')
        self.app.processEvents()
        geometry = d.geometry()
        button = d.primary.pos()
        d.disclosure.click()
        self.app.processEvents()
        self.assertEqual(d.geometry(), geometry)
        d.table.setCurrentCell(1, 0)
        self.assertTrue(d.location.isVisible())
        self.assertEqual(d.location.text().replace('\n', ''), str(self.targets[1]))
        self.assertEqual(d.location.toolTip(), str(self.targets[1]))
        self.app.processEvents()
        self.assertEqual(d.primary.pos(), button)
        d.disclosure.click()
        self.app.processEvents()
        self.assertEqual(d.geometry(), geometry)
        self.assertEqual(d.primary.pos(), button)
        d.disclosure.click()
        with mock.patch('desktop.import_locations._pick', return_value=''):
            d.choose.click()
        self.assertEqual(d.selected()[0], self.targets[1])
        self.save.assert_not_called()
        d.primary.click()
        self.owner.join()
        self.save.assert_called_once()
        self.assertEqual(self.save.call_args.args[-1].path, str(self.targets[1]))
        again = self.search(self.targets)
        self.assertFalse(again.disclosure.isChecked())
        self.assertFalse(again.location.isVisible())
        again.reject()

    def test_one_wrong_title_does_not_save_automatically(self):
        self.track.name = 'Different song'
        d = self.search(self.targets[:1])
        self.assertTrue(d.isVisible())
        self.assertEqual(d.primary.text(), 'Relocate')
        self.save.assert_not_called()
        d.reject()

    def test_single_conflicting_artist_needs_picker_and_display_override_is_not_identity(self):
        import struct
        target = self.targets[0]
        original = target.read_bytes()

        def tag_artist(value):
            raw = value.encode() + b'\0'
            info = b'INFOIART' + struct.pack('<I', len(raw)) + raw
            if len(raw) % 2:
                info += b'\0'
            result = original + b'LIST' + struct.pack('<I', len(info)) + info
            target.write_bytes(result[:4] + struct.pack('<I', len(result) - 8) + result[8:])

        tag_artist('Another Artist')
        dialog = self.search([target])
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.primary.text(), 'Relocate')
        self.save.assert_not_called()
        dialog.reject()

        tag_artist('Artist')
        self.window.overrides['1'] = 'Curated Display Artist'
        dialog = self.search([target])
        self.save.assert_called_once()
        self.assertFalse(dialog.isVisible())

    def test_empty_native_title_does_not_adopt_curated_display_title(self):
        target = self.targets[0].rename(self.targets[0].with_name('Curated Display Title.wav'))
        self.track.name = ''
        self.window.titles['1'] = 'Curated Display Title'
        dialog = self.search([target])
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.primary.text(), 'Relocate')
        self.save.assert_not_called()
        with mock.patch('desktop.import_locations._pick', return_value=str(target)):
            dialog.choose.click()
            self.owner.join()
        self.assertEqual(dialog.selected()[0], target)
        dialog.primary.click()
        self.owner.join()
        self.save.assert_called_once()

    def test_no_matches_then_manual_picker_and_replaced_file_refused(self):
        d = self.search([])
        self.assertIn('No matches', d.message.text())
        with mock.patch('desktop.import_locations._pick', return_value=str(self.targets[0])):
            d.choose.click()
            self.owner.join()
        self.targets[1].replace(self.targets[0])
        d.primary.click()
        self.owner.join()
        self.assertTrue(d.isVisible())
        self.assertEqual(d.primary.text(), 'Find Automatically')
        self.save.assert_not_called()
        d.reject()

    def test_cancel_pending_search_drops_result(self):
        d = self.open()
        with mock.patch('soundbox.file_locations.relocation_candidates', return_value=self.targets[:1]):
            d.primary.click()
            d.reject()
            self.owner.join()
        self.save.assert_not_called()

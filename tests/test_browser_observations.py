"""Menu filesystem hints prepare off-thread and reject departed owners."""
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame

from desktop.browser_observations import BrowserObservations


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

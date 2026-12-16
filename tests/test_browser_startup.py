"""First desktop reveal waits for complete current presentation preparation."""
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

from desktop.browser_preparation import presentation_ready
from desktop.startup import Startup
from tests.test_playback_preparation import wait_until


class _Application(QObject):
    aboutToQuit = Signal()

    def __init__(self):
        super().__init__()
        self.setQuitOnLastWindowClosed = mock.Mock()
        self.quit = mock.Mock()


class _Window(QWidget):
    def __init__(self):
        super().__init__()
        self._shutting_down = False
        self._window_preparation_complete = True
        self.model = SimpleNamespace(query_pending=False)
        self._browser_queries = SimpleNamespace(pending=False, error=None)
        self._browser_refresh = SimpleNamespace(pending=False, error=None)
        self._playback_preparation = SimpleNamespace(pending=False, error=None)
        self.frames = []

    def showEvent(self, event):
        self.frames.append(presentation_ready(self))
        super().showEvent(event)

    def shutdown(self):
        self._shutting_down = True


class _Startup(Startup):
    def __init__(self, application):
        super().__init__(application)
        self.reveals = 0

    def _reveal(self):
        self.reveals += 1
        super()._reveal()


class CompleteBrowserStartup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.application = _Application()
        self.startup = _Startup(self.application)
        self.window = _Window()
        self.startup.window = self.window
        self.startup.splash.show()
        self.addCleanup(self.close)

    def close(self):
        self.startup.stop()
        self.window.close()
        self.window.deleteLater()
        self.startup.splash.deleteLater()
        self.startup.deleteLater()
        self.application.deleteLater()
        self.app.processEvents()

    def poll_again(self):
        before = self.startup.reveals
        wait_until(lambda: self.startup.reveals > before)

    def test_each_current_owner_and_model_query_hold_the_complete_first_frame(self):
        self.window._browser_queries.pending = True
        self.window._browser_refresh.pending = True
        self.window._playback_preparation.pending = True
        self.window.model.query_pending = True
        self.startup._reveal()
        for owner in (self.window._browser_queries, self.window._browser_refresh,
                      self.window._playback_preparation):
            owner.pending = False
            self.poll_again()
            self.assertFalse(self.window.isVisible())
            self.assertTrue(self.startup.splash.isVisible())
            self.assertEqual(self.window.frames, [])
        self.window.model.query_pending = False
        wait_until(self.window.isVisible)
        self.assertEqual(self.window.frames, [True])
        self.assertFalse(self.startup.splash.isVisible())
        self.application.setQuitOnLastWindowClosed.assert_called_with(True)

    def test_latest_generation_owner_replaces_completed_owner_before_reveal(self):
        original = self.window._browser_queries
        original.pending = True
        self.startup._reveal()
        self.window._browser_queries = SimpleNamespace(pending=True, generation=2, error=None)
        original.pending = False
        self.poll_again()
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.window.frames, [])
        self.window._browser_queries.pending = False
        wait_until(self.window.isVisible)
        self.assertEqual(self.window.frames, [True])

    def test_attention_is_visible_after_failed_preparation_has_retired(self):
        self.window._browser_queries.error = RuntimeError('Generated search-index attention')
        self.window._browser_refresh.error = RuntimeError('Generated refresh attention')
        self.window._playback_preparation.error = RuntimeError('Generated pin attention')
        self.assertTrue(presentation_ready(self.window))
        self.startup._reveal()
        self.assertTrue(self.window.isVisible())
        self.assertEqual(self.window.frames, [True])

    def test_settings_preparation_holds_reveal_until_its_own_completion(self):
        self.window._window_preparation_complete = False
        self.startup._reveal()
        self.assertFalse(self.window.isVisible())
        self.assertTrue(self.startup.splash.isVisible())
        self.assertEqual(self.window.frames, [])
        self.window._window_preparation_complete = True
        self.startup._reveal()
        self.assertTrue(self.window.isVisible())
        self.assertEqual(self.window.frames, [True])
        self.assertFalse(self.startup.splash.isVisible())

    def test_stop_cancels_a_queued_reveal_even_if_preparation_finishes_later(self):
        self.window._browser_queries.pending = True
        self.startup._reveal()
        self.startup.stop()
        self.window._browser_queries.pending = False
        self.poll_again()
        self.assertFalse(self.window.isVisible())
        self.assertFalse(self.startup.splash.isVisible())
        self.assertEqual(self.window.frames, [])

    def test_closed_window_cannot_be_revealed_by_a_late_startup_callback(self):
        self.window._playback_preparation.pending = True
        self.startup._reveal()
        self.window.shutdown()
        self.window.close()
        self.poll_again()
        self.assertTrue(self.startup.stopping)
        self.assertFalse(self.window.isVisible())
        self.assertFalse(self.startup.splash.isVisible())
        self.assertEqual(self.window.frames, [])

    def test_older_window_fixtures_without_new_owners_reveal_unchanged(self):
        for name in ('_browser_queries', '_browser_refresh', '_playback_preparation', 'model'):
            delattr(self.window, name)
        self.assertTrue(presentation_ready(self.window))
        self.startup._reveal()
        self.assertTrue(self.window.isVisible())
        self.assertEqual(self.window.frames, [True])

    def test_missing_window_does_not_schedule_or_reveal(self):
        self.startup.window = None
        self.startup._reveal()
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.window.frames, [])


if __name__ == '__main__':
    unittest.main()

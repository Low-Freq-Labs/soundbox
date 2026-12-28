"""Cache ownership and helper retirement preserve responsive desktop lifetime."""
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication

from desktop.app import MainWindow
from desktop.task_owner import TaskOwner
from soundbox.library import Library, Track


class CacheDesktopLifetime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def host(self):
        host = QObject()
        host._cache_tasks = TaskOwner(host)
        host._libcache_worker = host._libcache_pending = None
        host._shutting_down = False
        host._browser_cache_key = 'already-prepared-key'
        host._cache_gen = host._display_input_generation = 1
        host._display_inputs = host._browser_cache_inputs = (frozenset(), 'policy')
        host._row_cache = {'one': {'id': 'one', 'title': 'Original'}}
        host._oneshots = []
        host.lib = Library({'one': Track('one', 'Original', '', 'file:///never.wav')}, [], 'synthetic')
        for name in ('_start_library_cache', '_finish_library_cache', '_on_library_cache_done', '_cache_library'):
            setattr(host, name, getattr(MainWindow, name).__get__(host))
        host._finish_oneshot = lambda worker: host._oneshots.remove(worker)
        self.addCleanup(host.deleteLater)
        self.addCleanup(host._cache_tasks.drain)
        return host

    def wait_for(self, predicate):
        deadline = time.monotonic() + 4
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.001)
        self.assertTrue(predicate())

    def test_cache_service_runs_on_owned_worker_and_newest_refresh_coalesces(self):
        host = self.host();gui = threading.get_ident();entered = threading.Event();release = threading.Event();calls = []
        def write(lib, inputs, rows, *, key):
            calls.append((lib, threading.get_ident(), rows, key))
            if len(calls) == 1:
                entered.set();release.wait(3)
        host._cache_process = SimpleNamespace(available=True, write=write)
        host._cache_library();self.assertTrue(entered.wait(2))
        first = host._libcache_worker
        middle = Library({}, [], 'middle');latest = Library({}, [], 'latest')
        host.lib = middle;host._cache_library()
        host.lib = latest;host._cache_library()
        self.assertIs(host._libcache_worker, first)
        self.assertIs(host._libcache_pending, latest)
        release.set()
        self.wait_for(lambda: len(calls) == 2 and host._libcache_worker is None)
        self.assertEqual([call[0].source for call in calls], ['synthetic', 'latest'])
        self.assertTrue(all(call[1] != gui for call in calls))
        self.assertEqual(host._cache_tasks.pending, 0)
        self.assertEqual(host._oneshots, [])

    def test_cache_launch_refusal_releases_owner_and_starts_only_latest_snapshot(self):
        from desktop.workers import OneShotTask
        host = self.host()
        writes = []
        host._cache_process = SimpleNamespace(available=True, write=lambda lib, *_a, **_k: writes.append(lib))
        host._on_library_cache_done = mock.Mock()
        latest = Library({}, [], 'latest')
        with mock.patch.object(OneShotTask, 'start', side_effect=RuntimeError('cache refused')):
            try:
                host._cache_library()
            except RuntimeError:
                host._cache_tasks._retire_worker(host._libcache_worker)
                raise
        host._on_library_cache_done.assert_called_once()
        self.assertIsInstance(host._on_library_cache_done.call_args.args[0], RuntimeError)
        host.lib = latest
        host._cache_library()
        self.wait_for(lambda: not host._cache_tasks.pending)
        self.assertEqual(writes, [latest])
        self.assertIsNone(host._libcache_worker)
        self.assertEqual(host._oneshots, [])

    def test_only_publishable_browser_rows_are_captured_with_library(self):
        for keyed, current in ((False, False), (True, False), (False, True)):
            with self.subTest(keyed=keyed, current=current):
                host = self.host()
                if not keyed:
                    host._browser_cache_key = None
                if not current:
                    host._cache_gen += 1
                publishable = keyed or current
                if not publishable:
                    host._row_cache = mock.Mock()
                    host._row_cache.items.side_effect = AssertionError('Unusable rows traversed')
                write = mock.Mock()
                host._cache_process = SimpleNamespace(available=True, write=write)
                host._cache_library()
                self.wait_for(lambda: host._libcache_worker is None)
                write.assert_called_once_with(
                    host.lib, host._display_inputs if current else None,
                    host._row_cache if publishable else {}, key=host._browser_cache_key)
                if publishable:
                    self.assertIsNot(write.call_args.args[2]['one'], host._row_cache['one'])

    def test_unavailable_helper_never_uses_parent_cache_writer(self):
        host = self.host();host._cache_process = SimpleNamespace(available=False)
        with mock.patch('desktop.app.libcache.dump', side_effect=AssertionError('No GUI fallback')):
            host._cache_library()
        self.assertIsNone(host._libcache_worker)
        host._cache_process = SimpleNamespace(available=True, write=mock.Mock())
        host._shutting_down = True
        host._cache_library()
        host._cache_process.write.assert_not_called()
        self.assertIsNone(host._libcache_worker)

    def test_ordinary_services_prewarm_once_at_explicit_constructor_stage(self):
        host = self.host()
        host._data_file = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'library.json'
        cache, reader = mock.Mock(), mock.Mock()
        with mock.patch('soundbox.cache_process.CacheProcess', return_value=cache), \
                mock.patch('soundbox.native_reader_process.NativeReaderProcess', return_value=reader):
            MainWindow._prepare_library_processes(host)
        cache.start.assert_called_once_with();reader.start.assert_called_once_with()
        self.assertIs(host._cache_process, cache)
        self.assertIs(host.native_reader, reader)

    def test_shutdown_joins_same_timed_out_actor_off_gui_with_qt_dispatch_alive(self):
        host = self.host();gui = threading.get_ident();threads = [];ticks = []
        process = SimpleNamespace(poll=lambda: None)
        def close():
            threads.append(threading.get_ident())
            time.sleep(.025)
            if len(threads) == 1:raise RuntimeError('Helper is still finishing shutdown')
        host._cache_process = SimpleNamespace(close=close, process=process)
        host.native_reader = None
        timer = QTimer();timer.setInterval(2);timer.timeout.connect(lambda: ticks.append(True))
        timer.start()
        try:MainWindow._close_library_processes(host)
        finally:timer.stop()
        self.assertEqual(len(threads), 2)
        self.assertTrue(all(identity != gui for identity in threads))
        self.assertGreater(len(ticks), 1)

    def test_shutdown_preserves_final_saves_and_retries_only_unjoined_helpers(self):
        from desktop.startup import _Preparation

        for refused in (False, True):
            with self.subTest(refused=refused):
                host = self.host()
                host._stock_view_pending = {}
                host._dual_sync_queue = []
                host._artists_refresh = mock.Mock()
                host._device_coordinator = mock.Mock()
                host._save_columns = mock.Mock()
                host._set_status_text = mock.Mock()
                host._save_state = mock.Mock(return_value=True)
                host._state_committer = mock.Mock(deferred_save=True)
                host.tag_controller = mock.Mock(busy=False, checking=False, state_commit_owned=False)
                host.grid_controller = mock.Mock()
                host.usb_setup_controller = mock.Mock()
                host.player_bar = mock.Mock()
                host._cache_process = mock.Mock()
                host.native_reader = mock.Mock()
                host.native_reader.close.side_effect = [ValueError('close failed'), None]
                start = _Preparation.start

                def launch(worker):
                    if refused:
                        raise RuntimeError('launch refused')
                    start(worker)

                with mock.patch.object(_Preparation, 'start', launch):
                    with self.assertLogs('soundbox', level='ERROR'):
                        self.assertIs(MainWindow.shutdown(host), False)
                    self.assertFalse(host._shutdown_waiting)
                    self.assertFalse(getattr(host, '_shutdown_complete', False))
                    host._set_status_text.assert_called_once()
                    self.assertIn('failed', host._set_status_text.call_args.args[0])
                    host._state_committer.flush_preferences.assert_called_once()
                    host._save_state.assert_called_once()
                    host.player_bar.shutdown.assert_called_once()
                    host.settings = {}
                    host._settings_dirty_keys = set()
                    host._schedule_settings_save = MainWindow._schedule_settings_save.__get__(host)
                    host._browser_split = mock.Mock()
                    host._browser_split.sizes.return_value = [321, 800]
                    MainWindow._save_sidebar_width(host)
                    host._state_committer.preferences_pending = False
                    host._state_committer.flush_preferences.side_effect = [False, True]
                    self.assertIs(MainWindow.shutdown(host), False)
                    host._state_committer.queue_preferences.assert_called_once_with({'sidebar_width': 321}, set())
                    self.assertFalse(host._shutdown_waiting)
                    self.assertFalse(getattr(host, '_shutdown_complete', False))
                    self.assertFalse(host._settings_dirty_keys)
                    host._browser_split.sizes.return_value = [337, 784]
                    MainWindow._save_sidebar_width(host)
                    MainWindow.shutdown(host)
                    host._state_committer.queue_preferences.assert_called_with({'sidebar_width': 337}, set())
                    self.assertFalse(host._settings_dirty_keys)
                self.assertTrue(host._shutdown_complete)
                self.assertFalse(host._shutdown_waiting)
                host._cache_process.close.assert_called_once()
                self.assertEqual(host.native_reader.close.call_count, 2)
                self.assertEqual(host._state_committer.flush_preferences.call_count, 3)
                host._save_state.assert_called_once()
                host.player_bar.shutdown.assert_called_once()

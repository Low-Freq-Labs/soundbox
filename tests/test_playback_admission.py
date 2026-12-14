"""Real isolated MainWindow admission over complete generated browser orders."""
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QTimer

from desktop.app import MainWindow
from desktop.browser_playback import BrowserPlaybackRows
from desktop import playback_preparation
from soundbox.library import Library, Track
from tests import test_browser_readiness as window_fixtures
from tests.test_playback_preparation import wait_until


class ActualPlaybackAdmission(unittest.TestCase):
    inventory_count = 10_000

    @classmethod
    def setUpClass(cls):
        window_fixtures.LibraryBrowserReadiness.setUpClass()
        cls.app = window_fixtures.LibraryBrowserReadiness.app

    def setUp(self):
        fixture = window_fixtures.LibraryBrowserReadiness()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.window = fixture.window
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.media = root/'generated.wav'
        self.media.write_bytes(b'Generated playback sentinel; physical decoder stays inert')
        tracks = {str(index): Track(str(index), 'Song '+str(index), 'Artist', self.media.as_uri(),
            bpm='140', added_ts=1, source_uuid='song-'+str(index)) for index in range(self.inventory_count)}
        self.window.lib = Library(tracks, [], root/'source.xml', source_kind='rekordbox-xml')
        self.window.custom = {'Generated': [*tracks, '0']}
        self.enterContext(mock.patch.object(self.window, '_analysis_result', return_value=None))
        self.enterContext(mock.patch.object(self.window, '_sync_cue_editing'))
        self.enterContext(mock.patch.object(self.window, '_cache_library'))
        self.window._apply_loaded_library()
        self.controller = self.window._playback_preparation
        self.assertIsNotNone(self.controller)
        wait_until(lambda: self.controller.snapshot is not None)
        self.window._view_key = 'sb:Generated'
        self.window._show_custom('Generated')
        browser = self.window._browser_playback_rows()
        self.assertIsNotNone(browser.prepared)
        self.assertTrue(browser.prepared.current(self.window.lib, browser.view, browser.rows))
        self.loads = []
        self.enterContext(mock.patch.object(self.window.player_bar, 'play_track', side_effect=self.play))
        self.window.table.setCurrentIndex(self.window.model.index(min(5000, self.inventory_count - 1), 0))
        # This test qualifies deck admission, with artwork/editor preparation
        # independently covered by their owners' focused tests.
        self.window._track_info_preparation.close()

    def play(self, identity, path, **options):
        self.assertTrue(self.window.player_bar.load_request_current(options['load_request']))
        self.loads.append((identity, path, options))
        self.window.player_bar._track_id = identity
        self.window.player_bar._src_path = str(path)
        options['on_started']()

    def hold_order(self):
        entered, release = threading.Event(), threading.Event()
        original = playback_preparation.prepare_browser_order
        calls = []
        def build(*args, **kwargs):
            if not calls:
                calls.append(True)
                entered.set()
                if not release.wait(5):
                    raise RuntimeError('Generated admission hold did not release')
            return original(*args, **kwargs)
        self.enterContext(mock.patch.object(playback_preparation, 'prepare_browser_order', side_effect=build))
        self.addCleanup(release.set)
        return entered, release

    def test_real_row_handler_returns_without_capture_or_media_stat_and_uses_one_reservation(self):
        gui = threading.get_ident()
        stats = []
        original = Path.is_file
        def stat(path):
            if path == self.media:
                self.assertNotEqual(threading.get_ident(), gui, 'GUI media stat in large browser gesture')
                stats.append(path)
            return original(path)
        player = self.window.player_bar
        with mock.patch.object(Path, 'is_file', stat), mock.patch.object(
                BrowserPlaybackRows, 'capture', side_effect=AssertionError('GUI supplying-order capture')), \
                mock.patch.object(player, 'reserve_load_request', wraps=player.reserve_load_request) as reserve:
            started = time.perf_counter()
            self.window._play_row(self.window.model.index(5000, 0))
            elapsed = time.perf_counter()-started
            self.assertEqual(self.loads, [])
            wait_until(lambda: len(self.loads) == 1)
        self.assertLess(elapsed, .05)
        self.assertEqual(reserve.call_count, 1)
        self.assertEqual(stats, [self.media])
        self.assertEqual(self.loads[0][0], '5000')
        cursor = self.window._navigation().committed
        self.assertEqual(cursor.index, 5000)
        self.assertEqual(len(cursor.order.entries), 10_001)
        self.assertEqual(cursor.order.entries[-1].token, ('track', '0', 1))
        self.assertEqual(self.media.read_bytes(), b'Generated playback sentinel; physical decoder stays inert')

    def test_real_relative_handler_uses_prepared_adjacent_seat_without_capture(self):
        self.window._play_row(self.window.model.index(5000, 0))
        wait_until(lambda: len(self.loads) == 1)
        with mock.patch.object(BrowserPlaybackRows, 'capture', side_effect=AssertionError('GUI full relative capture')):
            self.window._play_relative(1)
            wait_until(lambda: len(self.loads) == 2)
        self.assertEqual([load[0] for load in self.loads], ['5000', '5001'])
        self.assertEqual(self.window._navigation().committed.index, 5001)

    def test_same_source_app_refresh_defers_capture_but_loads_current_metadata(self):
        entered, release = self.hold_order()
        self.window._play_row(self.window.model.index(5000, 0))
        wait_until(entered.is_set)
        request = self.controller.requested
        old = self.window.lib
        tracks = dict(old.tracks_by_id)
        tracks['5000'] = replace(tracks['5000'], name='Current readback title')
        self.window.lib = replace(old, tracks_by_id=tracks)
        self.window._apply_loaded_library()
        self.assertIs(self.controller.requested, request)
        self.assertIs(self.controller.library, old)
        release.set()
        wait_until(lambda: len(self.loads) == 1)
        self.assertIn('Current readback title', self.loads[0][2]['title'])
        self.assertEqual(self.window._navigation().committed.index, 5000)

    def test_source_departure_and_return_cannot_revive_captured_request(self):
        entered, release = self.hold_order()
        self.window._play_row(self.window.model.index(5000, 0))
        wait_until(entered.is_set)
        original = self.window.lib
        self.window.lib = replace(original, source='/generated/foreign.xml')
        self.controller.configure(self.window.lib, self.window._prep_source_occurrence())
        self.assertIsNone(self.controller.requested)
        self.window.lib = original
        self.controller.configure(original, self.window._prep_source_occurrence())
        release.set()
        wait_until(lambda: not self.controller.pending)
        self.assertEqual(self.loads, [])
        self.assertIsNone(self.window._navigation().requested)

    def test_selected_fresh_path_drift_refuses_old_prepared_media(self):
        entered, release = self.hold_order()
        self.window._play_row(self.window.model.index(5000, 0))
        wait_until(entered.is_set)
        old = self.window.lib
        tracks = dict(old.tracks_by_id)
        tracks['5000'] = replace(tracks['5000'], location_uri='file:///generated/replaced.wav')
        self.window.lib = replace(old, tracks_by_id=tracks)
        self.controller.configure(self.window.lib, self.window._prep_source_occurrence())
        release.set()
        wait_until(lambda: not self.controller.pending)
        self.assertEqual(self.loads, [])
        self.assertIsNone(self.window._navigation().requested)

    def test_actual_shutdown_drains_and_never_submits_held_media(self):
        entered, release = self.hold_order()
        self.window._play_row(self.window.model.index(5000, 0))
        wait_until(entered.is_set)
        QTimer.singleShot(5, release.set)
        self.window.shutdown()
        self.assertFalse(self.controller.pending)
        self.assertEqual(self.loads, [])
        self.assertIsNone(self.window._navigation().requested)

    def test_actual_maintenance_joins_old_request_and_resumes_only_fresh_configuration(self):
        wait_until(lambda: not getattr(self.window._state_committer, 'pending', False))
        entered, release = self.hold_order()
        self.window._play_row(self.window.model.index(5000, 0))
        wait_until(entered.is_set)
        QTimer.singleShot(5, release.set)
        self.assertTrue(self.window._begin_state_maintenance(restoring=True))
        self.assertFalse(self.controller.pending)
        self.assertIsNone(self.controller.requested)
        self.assertIsNone(self.controller.library)
        self.assertIsNone(self.window._navigation().requested)
        self.assertEqual(self.loads, [])
        self.window._end_state_maintenance()
        wait_until(lambda: self.controller.snapshot is not None)
        self.assertIs(self.controller.library, self.window.lib)
        self.assertEqual(self.loads, [])

    def test_never_started_pin_and_order_workers_retire_through_owned_failure(self):
        self.controller.cancel()
        wait_until(lambda: not self.controller.pending)
        with mock.patch.object(playback_preparation.OneShotTask, 'start', side_effect=RuntimeError('Generated launch refusal')):
            self.controller.snapshot = None
            self.controller.error = None
            self.controller._pump()
            wait_until(lambda: not self.controller.pending)
        self.assertIsNone(self.controller._pin_worker)
        self.assertIsInstance(self.controller.error, RuntimeError)
        self.controller.error = None
        self.controller._pump()
        wait_until(lambda: self.controller.snapshot is not None)
        with mock.patch.object(playback_preparation.OneShotTask, 'start', side_effect=RuntimeError('Generated order refusal')):
            self.window._play_row(self.window.model.index(5000, 0))
            wait_until(lambda: not self.controller.pending)
        self.assertIsNone(self.controller._order_worker)
        self.assertIsNone(self.window._navigation().requested)
        self.assertEqual(self.loads, [])


class OlderUnboundPlaybackFixtures(unittest.TestCase):
    def test_existing_unbound_handlers_need_no_preparation_owner_or_new_fixture_services(self):
        track = Track('a', 'A', '', 'file:///generated/a.wav')
        cursor = object()
        host = SimpleNamespace(lib=Library({'a': track}, [], '/generated/source.xml'),
            model=SimpleNamespace(_rows=[{'id': 'a'}]), _browser_cursor=mock.Mock(return_value=cursor),
            _load_track=mock.Mock(), _open_track=mock.Mock(return_value=True))
        index = SimpleNamespace(isValid=lambda: True, row=lambda: 0)
        MainWindow._play_row(host, index)
        host._load_track.assert_called_once_with(track, occurrence=cursor)
        self.assertTrue(MainWindow._load_track(host, track))
        host._open_track.assert_called_once_with(track, autoplay=None, capture_autoplay=True)


class OrdinaryPlaybackAdmission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):ActualPlaybackAdmission.setUpClass()

    def test_one_and_3283_row_browsers_load_while_source_write_is_held(self):
        for count in (1,3283):
            with self.subTest(rows=count):
                case=ActualPlaybackAdmission();case.inventory_count=count
                self.addCleanup(case.doCleanups);case.setUp()
                w=case.window;tags=w.tag_controller
                row=len(w.model._rows)//2
                selected=w.model._rows[row]['id']
                w.table.setCurrentIndex(w.model.index(row,0))
                entered,release=threading.Event(),threading.Event()
                self.addCleanup(release.set)
                def work():
                    entered.set()
                    if not release.wait(8):raise RuntimeError('Generated tag hold expired')
                self.assertTrue(tags._run_source_job('tags',work,lambda _:None))
                wait_until(entered.is_set)
                main=threading.get_ident();observed=[];real_stat=Path.is_file
                def stat(path):
                    if path==case.media:
                        self.assertNotEqual(threading.get_ident(),main,'Playback stat occupied the GUI')
                        observed.append(path)
                    return real_stat(path)
                errors=[]
                self.enterContext(mock.patch('sys.excepthook',side_effect=lambda _kind,error,_trace:errors.append(error)))
                with mock.patch.object(BrowserPlaybackRows,'capture',side_effect=AssertionError('GUI order capture')), \
                        mock.patch.object(Path,'is_file',stat):
                    w._play_row(w.model.index(row,0))
                    self.assertEqual(case.loads,[])
                    wait_until(lambda:len(case.loads)==1)
                self.assertEqual(errors,[])
                self.assertTrue(tags.busy)
                self.assertIsNone(case.loads[0][2]['autoplay'])
                self.assertEqual(observed,[case.media])
                self.assertEqual(case.loads[0][0],selected)
                self.assertEqual(len(w._navigation().committed.order.entries),count+1)
                release.set();wait_until(lambda:not tags.busy)


if __name__ == '__main__':
    unittest.main()

"""Large supplying-order ownership over generated metadata and inert media."""
from pathlib import Path
from dataclasses import replace
import tempfile
import threading
import time
import unittest
from unittest import mock

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from desktop import playback_preparation as preparation
from desktop.browser_playback import BrowserPlaybackRows, PreparedNavigationIndex
from desktop.playback_loading import PlaybackLoadController, PreparedTrackLoad
from desktop.playback_navigation import Entry, Navigation, Order, song_pin, song_pin_values, source_scope
from soundbox.browser_views import ViewProjection, row_identity
from soundbox.library import Library, Track


def wait_until(predicate, timeout=3000):
    if predicate():
        return
    loop = QEventLoop()
    poll = QTimer()
    poll.setInterval(2)
    deadline = QTimer()
    deadline.setSingleShot(True)
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    deadline.timeout.connect(loop.quit)
    poll.start()
    deadline.start(timeout)
    loop.exec()
    poll.stop()
    deadline.stop()
    if not predicate():
        raise AssertionError('Owned playback preparation did not reach its expected boundary')


class InertPlayer:
    def __init__(self):
        self.token = None
        self.reservations = 0
        self.loads = []
        self.audio_owner = 'old-audio'

    def reserve_load_request(self):
        self.token = object()
        self.reservations += 1
        return self.token

    def load_request_current(self, token):
        return token is self.token

    def play_track(self, identity, path, **options):
        if not self.load_request_current(options['load_request']):
            options['on_cancelled']()
            return
        self.loads.append((identity, path, options))
        self.audio_owner = identity
        options['on_started']()


def prepared_load(identity='a'):
    return PreparedTrackLoad(identity, Path('/generated/unused.wav'), identity, '', '', False, None, None, ())


class PurePlaybackSnapshots(unittest.TestCase):
    def test_scalar_pins_preserve_import_registration_and_exact_raw_native_spelling(self):
        tracks = [Track('a', 'A', '', 'file:///generated/a%20song.wav', source_uuid='uuid',
                        source_native_id='native', source_native_path='/generated//native/./a song.wav'),
                  Track('sb-0123456789ab', 'Import', '', 'file:///generated/import.wav',
                        source_native_id='registered', source_uuid='registered-uuid')]
        for track in tracks:
            with self.subTest(identity=track.track_id):
                self.assertEqual(song_pin_values(track.track_id, track.native_id, track.source_uuid,
                    track.location_uri, track.source_native_path), song_pin(track))
        library = Library({track.track_id: track for track in tracks}, [], '/generated/source.xml')
        owner = object()
        with mock.patch.object(Path, 'is_file', side_effect=AssertionError('Pin preparation performed filesystem I/O')):
            snapshot = preparation.prepare_song_pins(library, owner)
        self.assertTrue(snapshot.current(library, owner))
        self.assertEqual(snapshot.pins['a'], song_pin(tracks[0]))
        with self.assertRaises(TypeError):
            snapshot.pins['a'] = ('foreign',)
        self.assertFalse(snapshot.current(library, object()))
        library.source = '/generated/new.xml'
        self.assertFalse(snapshot.current(library, owner))

    def test_order_uses_prepared_pins_and_retains_duplicate_tokens_without_derived_song_reads(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / 'media.wav'
            path.write_bytes(b'Generated inert placeholder; never decoded')
            library = Library({'a': Track('a', 'A', '', path.as_uri()),
                               'b': Track('b', 'B', '', path.as_uri())}, [], root / 'source.xml')
            a, b = dict(id='a'), dict(id='b')
            rows = [a, b, a]
            browser = BrowserPlaybackRows(('table', 'large'), rows, row_identity, table=True)
            snapshot = preparation.prepare_song_pins(library, object())
            with mock.patch('desktop.playback_preparation.song_pin', side_effect=AssertionError('Unbounded song pin derivation')):
                captured, cursor, observed = preparation.prepare_browser_order(snapshot, browser,
                    selected_id='a', selected_row=2, selected_token=('track', 'a', 1))
            self.assertEqual(cursor.index, 2)
            self.assertEqual(cursor.entry.token, ('track', 'a', 1))
            self.assertEqual(captured.table_rows, (0, 1, 2))
            self.assertEqual([entry.song for entry in captured.order.entries],
                             [snapshot.pins['a'], snapshot.pins['b'], snapshot.pins['a']])
            self.assertEqual(observed, path)
            self.assertEqual(path.read_bytes(), b'Generated inert placeholder; never decoded')
            with self.assertRaisesRegex(preparation.PreparationChanged, 'occurrence changed'):
                preparation.prepare_browser_order(snapshot, browser,
                    selected_id='a', selected_row=2, selected_token=('track', 'a', 0))


class ReservedLoadAdapter(unittest.TestCase):
    def setUp(self):
        self.player = InertPlayer()
        self.navigation = Navigation()
        self.old = Order(('old',), ('old',), (Entry(('old',), ('old',)),)).cursor(0)
        self.navigation.committed = self.old
        self.cursor = Order(('source',), ('table',), (Entry(('track', 'a', 0), ('a',)),)).cursor(0)
        self.controller = PlaybackLoadController(self.player, self.navigation)

    def test_pre_reserved_request_is_not_reserved_again_and_uses_the_original_previous_cursor(self):
        reservation = self.controller.reserve(self.cursor)
        self.assertIs(self.navigation.requested, self.cursor)
        self.assertIs(self.navigation.committed, self.old)
        started = []
        self.assertTrue(self.controller.load(self.cursor, prepare=prepared_load, on_started=started.append,
            on_navigation_changed=lambda: None, reservation=reservation))
        self.assertEqual(self.player.reservations, 1)
        self.assertEqual(len(self.player.loads), 1)
        self.assertIs(started[0].load_request, reservation.load_request)
        self.assertIs(self.navigation.committed, self.cursor)

    def test_new_usb_token_or_navigation_sequence_refuses_before_preparation_or_submission(self):
        for change in ('usb', 'navigation'):
            with self.subTest(change=change):
                reservation = self.controller.reserve(self.cursor)
                if change == 'usb':
                    self.player.reserve_load_request()
                else:
                    self.navigation.stage(self.old)
                prepare = mock.Mock(side_effect=AssertionError('Obsolete load prepared'))
                self.assertFalse(self.controller.load(self.cursor, prepare=prepare, on_started=mock.Mock(),
                    on_navigation_changed=lambda: None, reservation=reservation))
                self.assertEqual(self.player.loads, [])

    def test_reentrant_preparation_cannot_submit_after_a_newer_load_or_navigation_intent(self):
        for change in ('player', 'navigation', 'cancel'):
            with self.subTest(change=change):
                reservation = self.controller.reserve(self.cursor)
                def prepare():
                    if change == 'player':
                        self.player.reserve_load_request()
                    elif change == 'navigation':
                        self.navigation.stage(self.old)
                    else:
                        self.navigation.cancel(reservation.sequence)
                    return prepared_load()
                self.assertFalse(self.controller.load(self.cursor, prepare=prepare,
                    on_started=mock.Mock(), on_navigation_changed=lambda: None,
                    reservation=reservation))
                self.assertEqual(self.player.loads, [])


class JoinedPlaybackPreparation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tracks = {}
        for identity in ('a', 'b', 'c'):
            path = self.root / (identity + '.wav')
            path.write_bytes(b'Generated placeholder; never decoded')
            tracks[identity] = Track(identity, identity, '', path.as_uri(), source_uuid='uuid-' + identity)
        self.library = Library(tracks, [], self.root / 'source.xml')
        a, b, c = (dict(id=identity) for identity in ('a', 'b', 'c'))
        self.projection = ViewProjection([a, b, a, c])
        self.view = ('table', 'generated')
        self.browser = self.make_browser(self.library)
        self.owner = object()
        self.player = InertPlayer()
        self.navigation = Navigation()
        self.navigation.committed = Order(source_scope(self.library), ('old',),
            (Entry(('track', 'c', 0), song_pin(tracks['c'])),)).cursor(0)
        self.controller = preparation.PlaybackPreparation(self.player, self.navigation)
        self.addCleanup(self.controller.close)
        self.enterContext(mock.patch.object(preparation, 'ASYNC_ORDER_ROWS', 3))
        self.ready = []
        self.failed = []
        self.changed = []
        self.current = True

    def make_browser(self, library):
        rows = self.projection.rows
        index = PreparedNavigationIndex(library, self.view, rows, positions=self.projection.positions,
            seats=self.projection.seats, objects=self.projection.objects, baseline=rows, complete=True)
        return BrowserPlaybackRows(self.view, rows, row_identity, table=True, prepared=index)

    def configure(self):
        self.controller.configure(self.library, self.owner)
        wait_until(lambda: self.controller.snapshot is not None)

    def submit(self, identity='a', row=2):
        return self.controller.submit(self.library, self.owner, self.browser, identity, row=row,
            current=lambda: self.current, ready=self.ready.append, failed=self.failed.append,
            changed=lambda: self.changed.append(True))

    def hold_order(self):
        entered = threading.Event()
        release = threading.Event()
        original = preparation.prepare_browser_order
        held = []

        def hold(*args, **kwargs):
            if not held:
                held.append(True)
                entered.set()
                if not release.wait(3):
                    raise AssertionError('Generated order hold did not release')
            return original(*args, **kwargs)
        self.enterContext(mock.patch.object(preparation, 'prepare_browser_order', side_effect=hold))
        self.addCleanup(release.set)
        return entered, release

    def observe_join(self, worker):
        joined = []
        actual = worker.wait

        def wait(*args, **kwargs):
            result = actual(*args, **kwargs)
            joined.append(result)
            return result
        worker.wait = wait
        return joined

    def test_complete_order_submission_retains_existing_audio_until_the_reserved_adapter_accepts(self):
        self.configure()
        self.assertTrue(self.submit())
        self.assertEqual(self.player.audio_owner, 'old-audio')
        self.assertEqual(self.navigation.requested.entry.token, ('track', 'a', 1))
        wait_until(lambda: len(self.ready) == 1)
        result = self.ready[0]
        self.assertEqual(result.cursor.index, 2)
        self.assertEqual(result.cursor.entry.token, ('track', 'a', 1))
        self.assertTrue(result.current(self.library, self.player, self.navigation))
        self.assertEqual(self.player.audio_owner, 'old-audio')
        started = []
        PlaybackLoadController(self.player, self.navigation).load(result.cursor, prepare=prepared_load,
            on_started=started.append, on_navigation_changed=lambda: None, reservation=result.reservation)
        self.assertEqual(self.player.audio_owner, 'a')
        self.assertEqual(self.player.reservations, 1)
        self.assertEqual(len(started), 1)
        self.assertFalse(self.failed)

    def test_quick_newer_local_request_owns_its_distinct_occurrence_before_old_order_finishes(self):
        self.configure()
        entered, release = self.hold_order()
        self.assertTrue(self.submit('a', 0))
        wait_until(entered.is_set)
        old_worker = self.controller._order_worker
        joined = self.observe_join(old_worker)
        self.assertTrue(self.submit('b', 1))
        self.assertEqual(self.navigation.requested.entry.song[0], 'b')
        self.assertEqual(self.player.audio_owner, 'old-audio')
        release.set()
        wait_until(lambda: len(self.ready) == 1)
        self.assertEqual(self.ready[0].cursor.entry.song[0], 'b')
        self.assertEqual(joined, [True])
        self.assertEqual(self.failed, [])

    def test_new_usb_token_cannot_be_overwritten_by_late_prepared_local_order(self):
        self.configure()
        entered, release = self.hold_order()
        self.assertTrue(self.submit())
        wait_until(entered.is_set)
        token = self.player.reserve_load_request()
        release.set()
        wait_until(lambda: not self.controller.pending)
        self.assertIs(self.player.token, token)
        self.assertEqual(self.ready, [])
        self.assertEqual(self.failed, [])
        self.assertIsNone(self.navigation.requested)
        self.assertEqual(self.player.audio_owner, 'old-audio')

    def test_restore_source_departure_and_path_drift_refuse_stale_preparation(self):
        self.configure()
        entered, release = self.hold_order()
        self.assertTrue(self.submit())
        wait_until(entered.is_set)
        self.current = False
        self.library.tracks_by_id['a'].source_native_path = '/foreign/raw/path.wav'
        release.set()
        wait_until(lambda: not self.controller.pending)
        self.assertEqual(self.ready, [])
        self.assertEqual(self.failed, [])
        self.assertEqual(self.player.audio_owner, 'old-audio')
        self.assertIsNone(self.navigation.requested)

    def test_selected_song_identity_drift_reports_attention_without_adopting_a_new_source_pin(self):
        self.configure()
        entered, release = self.hold_order()
        self.assertTrue(self.submit())
        wait_until(entered.is_set)
        self.library.tracks_by_id['a'].source_uuid = 'replaced-song'
        release.set()
        wait_until(lambda: not self.controller.pending)
        self.assertEqual(self.ready, [])
        self.assertEqual(len(self.failed), 1)
        self.assertIn('identity changed', self.failed[0])
        self.assertIsNone(self.navigation.requested)
        self.assertEqual(self.player.audio_owner, 'old-audio')

    def test_missing_selected_file_fails_preparation_and_keeps_original_audio(self):
        self.configure()
        self.library.tracks_by_id['a'].path.unlink()
        self.assertTrue(self.submit())
        wait_until(lambda: not self.controller.pending)
        self.assertEqual(self.failed, ['File not on disk'])
        self.assertEqual(self.ready, [])
        self.assertEqual(self.player.audio_owner, 'old-audio')

    def test_close_cancels_and_joins_owned_work_while_dispatching_gui_callbacks(self):
        self.configure()
        entered, release = self.hold_order()
        self.assertTrue(self.submit())
        wait_until(entered.is_set)
        worker = self.controller._order_worker
        joined = self.observe_join(worker)
        QTimer.singleShot(5, release.set)
        self.controller.close()
        self.assertFalse(self.controller.pending)
        self.assertEqual(joined, [True])
        self.assertIsNone(self.navigation.requested)
        self.assertEqual(self.ready, [])
        self.assertEqual(self.failed, [])
        self.assertFalse(self.submit())

    def test_small_or_unprepared_orders_leave_the_existing_synchronous_path_untouched(self):
        self.configure()
        small = BrowserPlaybackRows(self.view, self.projection.rows[:2], row_identity, table=True)
        self.assertFalse(self.controller.submit(self.library, self.owner, small, 'a', current=lambda: True,
            ready=self.ready.append, failed=self.failed.append))
        self.assertEqual(self.player.reservations, 0)
        self.assertEqual(self.ready, [])

    def test_new_source_cannot_adopt_a_prewarm_snapshot_or_gesture_from_the_previous_owner(self):
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        original = preparation.prepare_song_pins
        held = []

        def hold(*args):
            if not held:
                held.append(True)
                entered.set()
                if not release.wait(3):
                    raise AssertionError('Generated pin hold did not release')
            return original(*args)

        with mock.patch.object(preparation, 'prepare_song_pins', side_effect=hold):
            self.controller.configure(self.library, self.owner)
            wait_until(entered.is_set)
            self.assertTrue(self.submit())
            self.current = False
            fresh = replace(self.library, tracks_by_id={key: replace(track, source_uuid='new-' + key)
                                                       for key, track in self.library.tracks_by_id.items()})
            next_owner = object()
            self.controller.configure(fresh, next_owner)
            release.set()
            wait_until(lambda: self.controller.snapshot is not None)
        self.assertIs(self.controller.snapshot.library, fresh)
        self.assertIs(self.controller.snapshot.owner, next_owner)
        self.assertEqual(self.ready, [])
        self.assertEqual(self.failed, [])
        self.assertIsNone(self.navigation.requested)
        self.library, self.owner = fresh, next_owner
        self.browser = self.make_browser(fresh)
        self.current = True
        self.assertTrue(self.submit('b', 1))
        wait_until(lambda: len(self.ready) == 1)
        self.assertEqual(self.ready[0].cursor.entry.song[2], 'new-b')
        self.assertEqual(self.player.audio_owner, 'old-audio')

    def test_prewarm_failure_does_not_spin_or_retry_without_another_gesture(self):
        with mock.patch.object(preparation, 'prepare_song_pins', side_effect=ValueError('Generated pin failure')) as build:
            self.controller.configure(self.library, self.owner)
            wait_until(lambda: self.controller.error is not None)
            self.app.processEvents()
            self.assertEqual(build.call_count, 1)
            self.assertFalse(self.controller.pending)
        self.assertTrue(self.submit())
        wait_until(lambda: len(self.ready) == 1)
        self.assertIs(self.controller.snapshot.library, self.library)
        self.assertIs(self.controller.snapshot.owner, self.owner)
        self.assertEqual(self.ready[0].cursor.entry.song, song_pin(self.library.tracks_by_id['a']))
        self.assertEqual(self.failed, [])

    def test_same_source_metadata_configuration_waits_for_the_owned_gesture(self):
        self.configure()
        entered, release = self.hold_order()
        self.assertTrue(self.submit())
        wait_until(entered.is_set)
        request = self.controller.requested
        fresh = replace(self.library, tracks_by_id={key: replace(track, name='Fresh '+key)
            for key, track in self.library.tracks_by_id.items()})
        self.controller.configure(fresh, self.owner)
        self.assertIs(self.controller.requested, request)
        self.assertIs(self.controller.library, self.library)
        self.assertEqual(self.controller._configuration, (fresh, self.owner))
        release.set()
        wait_until(lambda: len(self.ready) == 1 and self.controller.snapshot is not None
                   and self.controller.snapshot.library is fresh)
        self.assertIs(self.ready[0].captured.order, self.ready[0].cursor.order)
        self.assertEqual(self.ready[0].cursor.entry.token, ('track', 'a', 1))
        self.assertTrue(self.ready[0].current(fresh, self.player, self.navigation))
        self.assertEqual(self.failed, [])

    def test_new_gesture_adopts_newest_deferred_library_before_async_admission(self):
        self.configure()
        entered, release = self.hold_order()
        self.assertTrue(self.submit())
        wait_until(entered.is_set)
        fresh = replace(self.library, tracks_by_id={key: replace(track, source_uuid='fresh-'+key)
            for key, track in self.library.tracks_by_id.items()})
        self.controller.configure(fresh, self.owner)
        self.library = fresh
        self.browser = self.make_browser(fresh)
        self.assertTrue(self.submit('b', 1))
        self.assertIs(self.controller.library, fresh)
        self.assertIsNone(self.controller._configuration)
        self.assertEqual(self.navigation.requested.entry.song[2], 'fresh-b')
        release.set()
        wait_until(lambda: len(self.ready) == 1)
        self.assertEqual(self.ready[0].cursor.entry.song[2], 'fresh-b')
        self.assertEqual(self.failed, [])

    def test_new_small_gesture_supersedes_old_preparation_before_returning_to_sync_route(self):
        self.configure()
        entered, release = self.hold_order()
        self.assertTrue(self.submit())
        wait_until(entered.is_set)
        small = BrowserPlaybackRows(self.view, self.projection.rows[:2], row_identity, table=True)
        self.assertFalse(self.controller.submit(self.library, self.owner, small, 'b',
            current=lambda: True, ready=self.ready.append, failed=self.failed.append))
        self.assertIsNone(self.controller.requested)
        self.assertIsNone(self.navigation.requested)
        self.player.reserve_load_request()
        release.set()
        wait_until(lambda: not self.controller.pending)
        self.assertEqual(self.ready, [])
        self.assertEqual(self.failed, [])

    def test_prepared_relative_gesture_resolves_adjacent_duplicate_seat_without_capture(self):
        self.configure()
        self.navigation.committed = Order(source_scope(self.library), self.view,
            (Entry(('track', 'a', 0), song_pin(self.library.tracks_by_id['a'])),)).cursor(0)
        with mock.patch.object(BrowserPlaybackRows, 'capture', side_effect=AssertionError('GUI full order capture')):
            self.assertTrue(self.controller.submit_relative(self.library, self.owner, self.browser, 'a', 1,
                current=lambda: True, ready=self.ready.append, failed=self.failed.append))
        wait_until(lambda: len(self.ready) == 1)
        self.assertEqual(self.ready[0].cursor.index, 1)
        self.assertEqual(self.ready[0].cursor.entry.song[0], 'b')

    def test_relative_gesture_adopts_deferred_configuration_before_choosing_adjacent_track(self):
        self.configure()
        entered, release = self.hold_order()
        self.assertTrue(self.submit('a', 0))
        wait_until(entered.is_set)
        fresh = replace(self.library, tracks_by_id={key: replace(track,
            source_uuid='new-b' if key == 'b' else track.source_uuid)
            for key, track in self.library.tracks_by_id.items()})
        self.controller.configure(fresh, self.owner)
        self.library = fresh
        self.browser = self.make_browser(fresh)
        self.assertTrue(self.controller.submit_relative(fresh, self.owner, self.browser, 'c', 1,
            current=lambda: True, ready=self.ready.append, failed=self.failed.append))
        self.assertIs(self.controller.library, fresh)
        self.assertEqual(self.navigation.requested.entry.song[2], 'new-b')
        release.set()
        wait_until(lambda: len(self.ready) == 1)
        self.assertEqual(self.ready[0].cursor.entry.song[2], 'new-b')
        self.assertEqual(self.failed, [])

    def test_generated_10000_order_gesture_captures_and_stats_only_on_worker(self):
        path = self.library.tracks_by_id['a'].path
        self.library = Library({str(index): Track(str(index), 'Track '+str(index), '', path.as_uri(),
            source_uuid='song-'+str(index)) for index in range(10_000)}, [], self.root/'large.xml')
        self.projection = ViewProjection([dict(id=identity) for identity in self.library.tracks_by_id])
        self.browser = self.make_browser(self.library)
        gui_thread = threading.get_ident()
        observed = []
        original = Path.is_file
        def stat(candidate):
            self.assertNotEqual(threading.get_ident(), gui_thread, 'Gesture performed GUI media stat')
            observed.append(candidate)
            return original(candidate)
        pulses = []
        timer = QTimer()
        timer.setInterval(1)
        timer.timeout.connect(lambda: pulses.append(time.perf_counter()))
        timer.start()
        self.addCleanup(timer.stop)
        with mock.patch.object(Path, 'is_file', stat), mock.patch.object(
                BrowserPlaybackRows, 'capture', side_effect=AssertionError('GUI full order capture')):
            self.controller.configure(self.library, self.owner)
            started = time.perf_counter()
            self.assertTrue(self.submit('5000', 5000))
            elapsed = time.perf_counter()-started
            self.assertEqual(observed, [])
            wait_until(lambda: len(self.ready) == 1)
        self.assertLess(elapsed, .05)
        self.assertEqual(observed, [path])
        self.assertEqual(len(self.ready[0].captured.order.entries), 10_000)
        self.assertEqual(self.ready[0].cursor.index, 5000)
        self.assertGreater(len(pulses), 3)
        self.assertEqual(self.player.loads, [])

    def test_stale_owner_callback_failure_retires_the_request_after_join(self):
        self.configure()
        entered, release = self.hold_order()
        stale = False
        def current():
            if stale:
                raise RuntimeError('Captured source owner is no longer accessible')
            return True
        self.assertTrue(self.controller.submit(self.library, self.owner, self.browser, 'a', row=0,
            current=current, ready=self.ready.append, failed=self.failed.append))
        wait_until(entered.is_set)
        stale = True
        with self.assertLogs('soundbox', level='ERROR'):
            release.set()
            wait_until(lambda: not self.controller.pending)
        self.assertIsNone(self.navigation.requested)
        self.assertEqual(self.ready, [])
        self.assertEqual(self.failed, [])

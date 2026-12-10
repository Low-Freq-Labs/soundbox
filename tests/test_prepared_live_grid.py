"""Deep-frozen live grids share rows without changing deck/load boundaries."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from desktop.native_deck import NativeDeckBackend
from desktop.player import PlayerBar, WaveformBar
from soundbox.mutation_domain import FrozenList, observe
from tests.test_player_gesture_freshness import _PlayerFixture


ROWS = [[4, 100, 128.0], [1, 600, 128.0], [2, 1100, 128.0]]


class PreparedLiveGrid(_PlayerFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def host(self, result=True):
        wave = WaveformBar()
        self.addCleanup(wave.deleteLater)
        self.addCleanup(wave.close)
        calls = []

        def set_grid(rows, generation, *, pinned=True):
            calls.append((rows, generation, pinned))
            if isinstance(result, Exception):
                raise result
            return result

        host = SimpleNamespace(_track_id='A', _src_path='/synthetic/A.wav',
            _analysis_generation=17, _analysis_parts={}, _live_grid=None, _bpm=90,
            _waveform_ready=False, _pending_autoplay=True, _native_error='Retained native attention',
            wave=wave, player=SimpleNamespace(set_grid=set_grid), _update_transport=mock.Mock())
        host._with_live_grid = lambda data: PlayerBar._with_live_grid(host, data)
        return host, calls

    @staticmethod
    def frozen_rows():
        return observe(ROWS).frozen_snapshot()

    def assert_shared_surface(self, host, frozen, *, beat_grid_identity=True):
        self.assertIs(host._live_grid[0], frozen)
        self.assertIs(host._analysis_parts['beats'], frozen)
        self.assertIs(host.wave._beats, frozen)
        with self.assertRaises(TypeError):
            host._analysis_parts['beats'].append([1, 999, 128.0])
        for expected, analysis, wave in zip(frozen, host._analysis_parts['beats'], host.wave._beats):
            self.assertIs(analysis, expected)
            self.assertIs(wave, expected)
        self.assertIs(host.wave._beat_times, host._analysis_parts['_beat_times'])
        self.assertEqual(host._beat_grid, host.wave._beat_times)
        if beat_grid_identity:
            self.assertIs(host._beat_grid, host.wave._beat_times)

    def test_exact_frozen_rows_share_identity_through_surface_and_preserve_geometry(self):
        host, calls = self.host()
        raw = deepcopy(ROWS)
        frozen = observe(raw).frozen_snapshot()
        colors = host.wave._rgb_columns
        host.wave._memory_times = [200]
        self.assertTrue(PlayerBar.refresh_live_grid(host, 'A', host._src_path, frozen, 128))
        self.assert_shared_surface(host, frozen)
        self.assertIs(calls[0][0], frozen)
        self.assertEqual(calls[0][1:], (17, True))
        self.assertEqual(host.wave._beat_positions, [(100, 0, 4), (600, 1, 1), (1100, 1, 2)])
        self.assertEqual(host.wave._beat_times, [100, 600, 1100])
        self.assertIs(host.wave._rgb_columns, colors)
        self.assertEqual(host.wave._memory_times, [200])
        self.assertFalse(host._waveform_ready)
        self.assertTrue(host._pending_autoplay)
        self.assertEqual(host._native_error, 'Retained native attention')
        host._update_transport.assert_called_once_with()
        raw[0][1] += 50
        self.assertEqual(host.wave._beats, ROWS)
        with self.assertRaises(TypeError):
            host._analysis_parts['beats'][0][1] = 999

    def test_all_other_iterables_keep_old_row_detachment_after_call(self):
        class UntrustedFrozenSubclass(FrozenList):
            # This caller-defined subtype is not a deep-freeze product. Its
            # overridden constructor must never earn the exact-type fast path.
            def __init__(self, rows):
                list.__init__(self, rows)

        class ListSubclass(list):
            pass

        for kind in ('list', 'tuple', 'generator', 'observed', 'frozen-subclass', 'list-subclass'):
            with self.subTest(kind=kind):
                raw = deepcopy(ROWS)
                if kind == 'tuple':
                    incoming = tuple(raw)
                elif kind == 'generator':
                    incoming = (row for row in raw)
                elif kind == 'observed':
                    incoming = observe(raw)
                elif kind == 'frozen-subclass':
                    incoming = UntrustedFrozenSubclass(raw)
                elif kind == 'list-subclass':
                    incoming = ListSubclass(raw)
                else:
                    incoming = raw
                host, calls = self.host()
                self.assertTrue(PlayerBar.refresh_live_grid(host, 'A', host._src_path, incoming, 128))
                self.assertIs(type(host._live_grid[0]), list)
                self.assertTrue(all(type(row) is list for row in host._live_grid[0]))
                self.assertIs(calls[0][0], host._live_grid[0])
                if kind == 'observed':
                    incoming[0][1] += 100
                else:
                    raw[0][1] += 100
                self.assertEqual(host._live_grid[0], ROWS)
                self.assertEqual(host._analysis_parts['beats'], ROWS)
                self.assertEqual(host.wave._beats, ROWS)

    def test_native_boolean_and_exception_paths_keep_existing_surface_and_error_semantics(self):
        for result in (True, False, RuntimeError('Generated inert native failure')):
            with self.subTest(result=result):
                host, calls = self.host(result)
                frozen = self.frozen_rows()
                if isinstance(result, Exception):
                    with self.assertRaises(RuntimeError) as raised:
                        PlayerBar.refresh_live_grid(host, 'A', host._src_path, frozen, 128)
                    self.assertIs(raised.exception, result)
                    host._update_transport.assert_not_called()
                else:
                    self.assertIs(PlayerBar.refresh_live_grid(host, 'A', host._src_path, frozen, 128), result)
                    host._update_transport.assert_called_once_with()
                self.assert_shared_surface(host, frozen)
                self.assertEqual(len(calls), 1)
                self.assertIs(calls[0][0], frozen)
                self.assertEqual(calls[0][1:], (17, True))
                self.assertFalse(host._waveform_ready)
                self.assertEqual(host._native_error, 'Retained native attention')

    def test_actual_python_native_adapter_builds_same_arrays_without_native_construction(self):
        calls = []

        def set_grid(handle, generation, seconds, numbers, count, pinned):
            calls.append((handle, generation, list(seconds), list(numbers), count, pinned))
            return len(calls) % 2

        inert = SimpleNamespace(_lib=SimpleNamespace(sb_deck_set_grid_for_generation=set_grid),
                                _handle=123, _analysis_generation=17)
        frozen = self.frozen_rows()
        self.assertTrue(NativeDeckBackend.set_grid(inert, frozen, 19))
        self.assertFalse(NativeDeckBackend.set_grid(inert, deepcopy(ROWS), 19, pinned=False))
        self.assertEqual(calls[0], (123, 19, [.1, .6, 1.1], [4, 1, 2], 3, 1))
        self.assertEqual(calls[1], (123, 19, [.1, .6, 1.1], [4, 1, 2], 3, 0))
        self.assertEqual(frozen, ROWS)

    def pending(self, autoplay):
        pb, deck = self.player(False)
        deck.grid_calls = []

        def set_grid(rows, generation, *, pinned=True):
            deck.grid_calls.append((rows, generation, pinned))
            return True

        deck.set_grid = set_grid
        pb.play_track('B', '/synthetic/B.wav', analysis_path='/synthetic/B.DAT', autoplay=autoplay)
        ready = []
        pb.track_ready.connect(lambda: ready.append(True))
        self.manifest(pb)
        pb._on_dur(60_000)
        return pb, deck, ready

    @staticmethod
    def manifest(pb):
        pb._on_analysis_manifest(pb._src_path, pb._analysis_path, pb._analysis_generation,
            {'beats': [[1, 625, 120], [2, 1125, 120]], 'provenance': {'grid': 'rekordbox'}})

    @staticmethod
    def overview(pb):
        pb._on_analysis_overview(pb._src_path, pb._analysis_path, pb._analysis_generation,
            {'beats': [[1, 0, 90]], '_beat_times': [0], '_detected_bpm': 90,
             '_overview_heights': b'\x80\xff', '_overview_rgb': b'\x0e\0\0' * 2,
             '_native_uploaded': True})

    @staticmethod
    def detail(pb):
        pb._on_analysis_detail(pb._src_path, pb._analysis_path, pb._analysis_generation,
            {'_audio_detail': {'rate': 1000, 'heights': b'\x80\xff'},
             '_waveform_complete': True, '_native_uploaded': True})

    def test_actual_late_current_callbacks_keep_frozen_overlay_and_complete_readiness_gate(self):
        for autoplay in (False, True):
            with self.subTest(autoplay=autoplay):
                pb, deck, ready = self.pending(autoplay)
                frozen = self.frozen_rows()
                self.assertTrue(pb.refresh_live_grid('B', pb._src_path, frozen, 128))
                self.assert_shared_surface(pb, frozen)
                self.manifest(pb)
                self.assert_shared_surface(pb, frozen)
                self.overview(pb)
                self.assert_shared_surface(pb, frozen, beat_grid_identity=False)
                self.assertEqual(pb._analysis_parts['_detected_bpm'], 128)
                self.assertFalse(pb._waveform_ready)
                self.assertTrue(pb._pending_autoplay)
                self.assertEqual(deck.plays, 0)
                self.assertEqual(ready, [])
                self.detail(pb)
                self.assertTrue(pb._waveform_ready)
                self.assertFalse(pb._pending_autoplay)
                self.assertEqual(deck.plays, int(autoplay))
                self.assertEqual(ready, [True])
                self.assert_shared_surface(pb, frozen, beat_grid_identity=False)

    def test_same_path_reload_clears_overlay_and_stale_callbacks_cannot_renew_it(self):
        pb, deck, ready = self.pending(False)
        frozen = self.frozen_rows()
        pb.refresh_live_grid('B', pb._src_path, frozen, 128)
        previous = pb._src_path, pb._analysis_path, pb._analysis_generation
        pb.play_track('B', previous[0], analysis_path=previous[1], autoplay=False, force_reload=True)
        self.assertEqual(pb._analysis_generation, previous[2] + 1)
        self.assertIsNone(pb._live_grid)
        self.assertEqual(pb._analysis_parts, {})
        pb._on_analysis_manifest(*previous, {'beats': frozen})
        pb._on_analysis_overview(*previous, {'beats': frozen, '_native_uploaded': True})
        pb._on_analysis_detail(*previous, {'_waveform_complete': True})
        self.assertIsNone(pb._live_grid)
        self.assertEqual(pb._analysis_parts, {})
        self.assertFalse(pb._waveform_ready)
        self.assertEqual(deck.plays, 0)
        self.assertEqual(ready, [])
        self.manifest(pb)
        pb._on_dur(60_000)
        self.overview(pb)
        self.assertFalse(pb._waveform_ready)
        self.detail(pb)
        self.assertEqual(ready, [True])
        self.assertEqual(deck.plays, 0)
        self.assertIsNone(pb._live_grid)

    def test_clear_unpins_exact_frozen_rows_without_transport_or_readiness_changes(self):
        host, calls = self.host()
        frozen = self.frozen_rows()
        PlayerBar.refresh_live_grid(host, 'A', host._src_path, frozen, 128)
        PlayerBar.clear_live_grid(host)
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[-1][0], frozen)
        self.assertEqual(calls[-1][1:], (17, False))
        self.assertIsNone(host._live_grid)
        self.assertNotIn('_beat_times', host._analysis_parts)
        self.assertFalse(host._waveform_ready)
        self.assertTrue(host._pending_autoplay)
        plain = {'beats': [[1, 0, 90]]}
        self.assertIs(host._with_live_grid(plain), plain)

    def test_current_waveform_failure_does_not_ready_or_play_a_frozen_overlay(self):
        pb, deck, ready = self.pending(True)
        frozen = self.frozen_rows()
        pb.refresh_live_grid('B', pb._src_path, frozen, 128)
        errors = []
        pb.playback_error.connect(errors.append)
        worker = SimpleNamespace(path=pb._src_path, analysis_path=pb._analysis_path,
            generation=pb._analysis_generation, error='Generated section failure',
            preparation_serial=pb._waveform_serial,
            isInterruptionRequested=lambda: False)
        pb._start_waveform.reset_mock()
        pb._wf_done(worker)
        self.assertEqual(len(errors), 1)
        self.assertIn('Waveform preparation failed', errors[0])
        self.assertEqual(deck.plays, 0)
        self.assertEqual(ready, [])
        self.assertFalse(pb._waveform_ready)
        self.assert_shared_surface(pb, frozen)
        pb._start_waveform.assert_not_called()

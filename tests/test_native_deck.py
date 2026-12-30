"""Native CoreAudio/Metal deck contract and source-safety tests."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import ctypes
import csv
import json
import math
import struct
import os
import shutil
import subprocess
import tempfile
import time
import unittest

from tests.support.native_source import native_deck_source
from types import SimpleNamespace
from unittest import mock
import wave
from pathlib import Path

from PySide6.QtCore import QUrl
from desktop.native_deck import PlaybackState
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from desktop.native_deck import (
    NativeDeckBackend, _Snapshot, _repair_pwv5_visibility,
    _repair_soundbox_pwv5_color,
    native_available, native_library_path,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TagPopupNativeGeometry(unittest.TestCase):
    """Check Cocoa's real surface, which a QWidget grab alone cannot prove."""

    def test_hidden_startup_and_reopened_catalogs_fit_the_native_tool_surface(self):
        from PySide6.QtCore import QPoint
        from desktop.prep_tags import MyTagsButton
        from soundbox.library import LibraryTag

        app = QApplication.instance() or QApplication([])
        owner = QWidget()
        button = MyTagsButton(owner)
        self.addCleanup(owner.deleteLater)
        self.addCleanup(owner.close)
        self.addCleanup(button.popup.close)
        # Materialize the native window at its empty startup size before the
        # toolbar and asynchronous catalog supply their complete dimensions.
        button.popup.winId()
        owner.show()

        class Rect(ctypes.Structure):
            _fields_ = [(name, ctypes.c_double) for name in ('x', 'y', 'width', 'height')]

        objc = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
        selector = objc.sel_registerName
        selector.argtypes = [ctypes.c_char_p]
        selector.restype = ctypes.c_void_p
        send = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
        frame = ctypes.CFUNCTYPE(Rect, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
        for width, count in ((192, 11), (240, 17), (192, 3)):
            with self.subTest(width=width, tags=count):
                button.setFixedWidth(width)
                button.set_state([LibraryTag(str(i), f'Tag {i}') for i in range(count)],
                                 [set()], creation_reason='', deletion_reason='')
                button.popup.popup(QPoint(100, 100))
                app.processEvents()
                view = int(button.popup.winId())
                window = send(view, selector(b'window'))
                expected = button.popup.size()
                self.assertEqual(expected.width(), width)
                for native in (view, window):
                    bounds = frame(native, selector(b'frame'))
                    self.assertEqual((bounds.width, bounds.height),
                                     (expected.width(), expected.height()))
                for control in (button.create_tag, *button.checkboxes.values()):
                    rect = control.geometry().translated(button.content.pos())
                    self.assertTrue(button.popup.rect().contains(rect), control.text())
                button.popup.close()


class GraveyardPopupNative(unittest.TestCase):
    def test_row_rebuild_during_real_menu_keeps_clicked_track(self):
        from PySide6.QtCore import QTimer, Qt
        from shiboken6 import isValid
        from desktop.choices import Menu
        from desktop.settings_page import _GRAVE_ROLE
        from soundbox.library import Playlist
        from test_graveyard_ui import GraveyardUI

        # Compose the isolated fixture without duplicating its entire suite in
        # the Cocoa phase. All source/disposal writers remain fixture-owned.
        GraveyardUI.setUpClass()
        case = GraveyardUI()
        self.addCleanup(case.doCleanups)
        case.setUp()
        w, app = case.w, case.app
        track = w.lib.tracks_by_id['chosen']
        w.lib.playlists = [Playlist('Before', [], ['chosen'], pid='removed')]
        w.removals = {'removed': {'chosen': '2026-11-01'}}
        w._refresh_graveyard()
        w.body_stack.setCurrentIndex(1)
        tabs = w._settings_tabs
        tabs.setCurrentIndex(next(i for i in range(tabs.count()) if tabs.tabText(i) == 'Graveyard'))
        w.show()
        app.processEvents()
        item = next(w._grave.topLevelItem(i) for i in range(w._grave.topLevelItemCount())
                    if w._grave.topLevelItem(i).data(0, _GRAVE_ROLE)[1] == 'chosen')
        position = w._grave.visualItemRect(item).center()
        self.assertIs(w._grave.itemAt(position), item)
        errors, observed = [], []

        def close_owned_menus():
            for menu in w.findChildren(Menu):
                if isValid(menu):
                    menu.close()

        def browse():
            try:
                menu = app.activePopupWidget()
                self.assertIsInstance(menu, Menu)
                self.assertIs(menu.parent(), w)
                self.assertTrue(menu.isVisible())
                action = next(a for a in menu.actions() if a.text() == 'Load Track')
                w.lib.playlists[0].name = 'After'
                w._refresh_graveyard()
                self.assertFalse(isValid(item))
                observed.append(True)
                QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
            except Exception as exc:
                errors.append(exc)
            finally:
                close_owned_menus()

        def expired():
            errors.append(AssertionError('Graveyard menu did not complete within five seconds'))
            close_owned_menus()

        deadline = QTimer(w)
        deadline.setSingleShot(True)
        deadline.timeout.connect(expired)
        QTimer.singleShot(0, w, browse)
        with mock.patch.object(w, '_open_track') as load, mock.patch(
                'sys.excepthook', side_effect=lambda _kind, error, _trace: errors.append(error)):
            deadline.start(5000)
            try:
                w._grave_menu(position)
            finally:
                deadline.stop()
        if errors:
            raise errors[0]
        self.assertEqual(observed, [True])
        load.assert_called_once_with(track, autoplay=None, capture_autoplay=False, audition=True)


class WaveformStreamRepair(unittest.TestCase):
    def test_soundbox_pwv5_color_is_restored_from_compact_overview(self):
        # Preserve each low seven-bit height/control payload while replacing
        # the old red-in-green fallback color with exact compact RGB codes.
        packed = bytes.fromhex("107c 1078 1074")
        overview_rgb = bytes((14, 0, 0, 2, 7, 1, 0, 2, 7))
        repaired = _repair_soundbox_pwv5_color(packed, overview_rgb)
        self.assertEqual(repaired, bytes.fromhex("e07c 3cf8 0bf4"))

    def test_audible_zero_pwv5_rows_receive_only_a_minimum_color_carrier(self):
        packed = bytes.fromhex("e07c 0000 0000 0384")
        overview = struct.pack("<HHHH", 100, 20, 0, 30)
        repaired = _repair_pwv5_visibility(
            packed, overview, "linear-u16le")
        self.assertEqual(
            repaired,
            bytes.fromhex("e07c e004 0000 0384"))

    def test_visibility_repair_matches_scalar_nearest_color_reference(self):
        import numpy as np
        rng = np.random.default_rng(41)
        for width in (1, 2):
            values = rng.integers(0, 65536, 2400, dtype=np.uint16)
            values[::3] &= 0xff83
            values[::7] = 0
            heights = rng.integers(0, 4, len(values), dtype=np.uint16)
            valid = [i for i, value in enumerate(values) if int(value) & 0xff80]
            expected = values.copy()
            for i, value in enumerate(values):
                if heights[i] and not int(value) & 0x7c:
                    color = int(value) & 0xff80
                    if not color:
                        nearest = min(valid, key=lambda j: (abs(i - j), j))
                        color = int(values[nearest]) & 0xff80
                    expected[i] = color | 4
            tail = b"x"
            self.assertEqual(_repair_pwv5_visibility(
                values.astype(">u2").tobytes() + tail,
                heights.astype("<u2" if width == 2 else "u1").tobytes(),
                "linear-u16le" if width == 2 else "u8"),
                expected.astype(">u2").tobytes() + tail)

    def test_repair_is_track_agnostic_and_preserves_true_silence(self):
        packed = bytes.fromhex("e07c 0000 0384")
        overview = struct.pack("<HHH", 100, 0, 30)
        self.assertEqual(
            _repair_pwv5_visibility(
                packed, overview, "linear-u16le"),
            packed)


class TerminalSnapshotOrdering(unittest.TestCase):
    def backend(self, *, error=-21):
        class Backend(SimpleNamespace):
            setSource = NativeDeckBackend.setSource
            _set_state = NativeDeckBackend._set_state
            _set_poll_interval = NativeDeckBackend._set_poll_interval
            retry_source = NativeDeckBackend.retry_source
            source_retry_needed = NativeDeckBackend.source_retry_needed
            play = NativeDeckBackend.play
            pause = NativeDeckBackend.pause
            stop = NativeDeckBackend.stop
            setPosition = NativeDeckBackend.setPosition
            close = NativeDeckBackend.close

        snapshot = _Snapshot()
        snapshot.sample_rate = 44100
        snapshot.duration_frames = 44100 * 60
        snapshot.position_frames = 44100 * 12
        snapshot.playback_state = 1
        snapshot.generation = 17
        snapshot.error_code = error
        snapshot.error_message = b'Old source decoder fault' if error else b''
        snapshot.ramp_completed = 1
        timer = mock.Mock()
        timer.interval.return_value = 8
        return Backend(_handle=1, _source_epoch=1, _poll_epoch=0,
            _snapshot=snapshot, _duration_ms=60000, _position_ms=12000,
            _last_position_emit=0, _state=PlaybackState.PLAYING,
            _end_emitted=False, _ramp_token=0, _ramp_completion=None,
            _loading=True, _last_error=(0, 0), _source_path='/synthetic/A.wav',
            _source_failed=False, _sample_rate=44100, _poll_timer=timer,
            _host_widget=None, durationChanged=mock.Mock(), positionChanged=mock.Mock(),
            playbackStateChanged=mock.Mock(), endOfMedia=mock.Mock(), errorOccurred=mock.Mock(),
            set_cues=mock.Mock(), set_session_cue=mock.Mock(),
            _lib=SimpleNamespace(sb_deck_snapshot=mock.Mock(return_value=True),
                sb_deck_has_ended=mock.Mock(return_value=False),
                sb_deck_load=mock.Mock(return_value=True), sb_deck_play=mock.Mock(),
                sb_deck_pause=mock.Mock(), sb_deck_stop=mock.Mock(),
                sb_deck_seek_frames=mock.Mock(), sb_deck_destroy=mock.Mock()))

    def test_newer_end_flag_overrides_playing_snapshot_and_emits_once(self):
        snapshot = _Snapshot()
        snapshot.sample_rate = 44100
        snapshot.duration_frames = 88200
        snapshot.position_frames = 88100
        snapshot.playback_state = 1
        backend = SimpleNamespace(
            _handle=1, _snapshot=snapshot,
            _lib=SimpleNamespace(sb_deck_snapshot=lambda *_: True,
                                 sb_deck_has_ended=lambda *_: True),
            _duration_ms=2000, _position_ms=1998, _last_position_emit=0,
            _state=PlaybackState.PLAYING, _end_emitted=False,
            _ramp_token=0, _loading=False, _last_error=(0, 0),
            durationChanged=mock.Mock(), positionChanged=mock.Mock(),
            endOfMedia=mock.Mock(), _set_poll_interval=mock.Mock(),
        )
        backend._set_state = lambda value: setattr(backend, "_state", value)
        NativeDeckBackend._poll(backend)
        # A deferred auto-advance must see the stopped engine, otherwise it
        # waits for a gain ramp whose audio callback can no longer finish.
        self.assertEqual(backend._state, PlaybackState.PAUSED)
        backend._set_poll_interval.assert_called_with(125)
        NativeDeckBackend._poll(backend)
        backend.endOfMedia.emit.assert_called_once_with()

    def test_new_play_or_seek_rearms_end_without_an_intermediate_poll(self):
        for command in ('play', 'setPosition'):
            with self.subTest(command=command):
                backend = self.backend(error=0)
                backend._lib.sb_deck_has_ended.return_value = True
                NativeDeckBackend._poll(backend)
                for cycle in range(3):
                    if command == 'play': backend.play()
                    else: backend.setPosition(60000)
                    # The next observed snapshot can already be terminal for
                    # a zero/one-frame tail; no paused poll is guaranteed.
                    NativeDeckBackend._poll(backend)
                    NativeDeckBackend._poll(backend)
                    self.assertEqual(backend.endOfMedia.emit.call_count, cycle + 2)

    def test_positive_sub_millisecond_duration_finishes_loading(self):
        backend = self.backend(error=0)
        backend._snapshot.duration_frames = 1
        NativeDeckBackend._poll(backend)
        self.assertFalse(backend._loading)
        self.assertEqual(backend._duration_ms, 1)
        backend.durationChanged.emit.assert_called_once_with(1)

    def test_each_reentrant_snapshot_boundary_retires_old_source_tail(self):
        for boundary in ('duration', 'position', 'end', 'state', 'ramp'):
            for action in ('new-source', 'same-path', 'close'):
                with self.subTest(boundary=boundary, action=action):
                    backend = self.backend()
                    if boundary == 'duration': backend._duration_ms = 0
                    if boundary == 'position': backend._position_ms = 0
                    if boundary == 'end': backend._lib.sb_deck_has_ended.return_value = True
                    if boundary == 'state': backend._state = PlaybackState.STOPPED
                    fired = []

                    def replace(*_args):
                        if fired: return
                        fired.append(True)
                        if action == 'close': backend.close()
                        else:
                            path = '/synthetic/B.wav' if action == 'new-source' else '/synthetic/A.wav'
                            backend.setSource(QUrl.fromLocalFile(path))

                    if boundary == 'ramp':
                        backend._ramp_token = 1
                        backend._ramp_completion = replace
                    else:
                        signal = {'duration': backend.durationChanged, 'position': backend.positionChanged,
                                  'end': backend.endOfMedia, 'state': backend.playbackStateChanged}[boundary]
                        signal.emit.side_effect = replace
                    NativeDeckBackend._poll(backend)
                    self.assertEqual(fired, [True])
                    backend.errorOccurred.emit.assert_not_called()
                    if action == 'close':
                        self.assertIsNone(backend._handle)
                        backend._lib.sb_deck_destroy.assert_called_once_with(1)
                        backend._poll_timer.stop.assert_called_once_with()
                    else:
                        self.assertEqual(backend._source_path,
                            '/synthetic/B.wav' if action == 'new-source' else '/synthetic/A.wav')
                        self.assertTrue(backend._loading)
                        self.assertFalse(backend._source_failed)
                        self.assertEqual((backend._duration_ms, backend._position_ms), (0, 0))
                        self.assertEqual(backend._state, PlaybackState.STOPPED)

    def test_output_start_failure_reopens_decoder_on_explicit_play_only(self):
        backend = self.backend(error=-25)
        backend._snapshot.playback_state = 0
        backend._snapshot.duration_frames = 0
        backend._snapshot.position_frames = 0
        backend._snapshot.error_message = b'Audio output unavailable'
        NativeDeckBackend._poll(backend)
        NativeDeckBackend._poll(backend)
        backend.errorOccurred.emit.assert_called_once_with(None, 'Audio output unavailable')
        backend._lib.sb_deck_load.assert_not_called()
        self.assertTrue(backend.source_retry_needed)
        backend.play()
        backend._lib.sb_deck_load.assert_called_once_with(1, b'/synthetic/A.wav')
        backend._lib.sb_deck_play.assert_called_once_with(1)

    def test_unchanged_current_source_error_is_delivered_once(self):
        backend = self.backend()
        NativeDeckBackend._poll(backend)
        NativeDeckBackend._poll(backend)
        backend.errorOccurred.emit.assert_called_once_with(None, 'Old source decoder fault')
        self.assertTrue(backend._source_failed)

    def test_newer_reentrant_poll_wins_even_without_a_source_change(self):
        backend = self.backend(error=0)
        backend._duration_ms = 0
        entered = []

        def newer(duration):
            if entered: return
            entered.append(duration)
            backend._snapshot.duration_frames = 44100 * 90
            backend._snapshot.position_frames = 4410
            backend._snapshot.playback_state = 2
            NativeDeckBackend._poll(backend)

        backend.durationChanged.emit.side_effect = newer
        NativeDeckBackend._poll(backend)
        self.assertEqual((backend._duration_ms, backend._position_ms), (90000, 100))
        self.assertEqual(backend._state, PlaybackState.PAUSED)

    def test_duration_ready_seek_keeps_target_and_loaded_bookkeeping(self):
        backend = self.backend(error=0)
        backend._duration_ms = 0
        backend._position_ms = 0
        backend.durationChanged.emit.side_effect = lambda _duration: backend.setPosition(23_456)
        NativeDeckBackend._poll(backend)
        self.assertEqual(backend._position_ms, 23_456)
        self.assertFalse(backend._loading)
        backend._lib.sb_deck_seek_frames.assert_called_once_with(1, round(23_456 * 44.1))
        self.assertEqual(backend.positionChanged.emit.call_args_list, [mock.call(23_456)])

    def test_source_reset_cannot_load_an_old_target_after_its_signal_replaces_it(self):
        for boundary in ('position', 'duration', 'state'):
            with self.subTest(boundary=boundary):
                backend = self.backend(error=0)
                fired = []

                def replace(*_args):
                    if fired: return
                    fired.append(True)
                    backend.setSource(QUrl.fromLocalFile('/synthetic/B.wav'))

                signal = {'position': backend.positionChanged, 'duration': backend.durationChanged,
                          'state': backend.playbackStateChanged}[boundary]
                signal.emit.side_effect = replace
                backend.setSource(QUrl.fromLocalFile('/synthetic/A.wav'))
                self.assertEqual(backend._source_path, '/synthetic/B.wav')
                backend._lib.sb_deck_load.assert_called_once_with(1, b'/synthetic/B.wav')

    def test_decode_only_retry_preserves_wave_and_cues_and_invalidates_old_poll(self):
        backend = self.backend()
        backend._source_failed = True
        backend._ramp_token = 1
        backend._ramp_completion = backend.retry_source
        NativeDeckBackend._poll(backend)
        backend._lib.sb_deck_load.assert_called_once_with(1, b'/synthetic/A.wav')
        backend._lib.sb_deck_play.assert_not_called()
        backend.set_cues.assert_not_called()
        backend.set_session_cue.assert_not_called()
        backend.errorOccurred.emit.assert_not_called()
        self.assertTrue(backend._loading)
        self.assertFalse(backend._source_failed)
        self.assertEqual(backend._duration_ms, 0)
        backend.durationChanged.emit.assert_called_once_with(0)

    def test_play_retry_cannot_start_a_replaced_or_closed_source(self):
        for action in ('replace', 'close', 'refuse', 'pause', 'stop', 'seek', 'poll', 'same-source'):
            with self.subTest(action=action):
                backend = self.backend(error=0)
                backend._source_failed = True
                if action == 'replace':
                    # A replacement emits duration0 itself; retire this listener
                    # before source notification to avoid recursive test input.
                    def replace(_ms):
                        backend.durationChanged.emit.side_effect = None
                        backend.setSource(QUrl.fromLocalFile('/synthetic/B.wav'))
                    backend.durationChanged.emit.side_effect = replace
                elif action == 'close': backend.durationChanged.emit.side_effect = lambda _ms: backend.close()
                elif action == 'refuse': backend._lib.sb_deck_load.return_value = False
                elif action in ('pause', 'stop'):
                    backend.durationChanged.emit.side_effect = lambda _ms: getattr(backend, action)()
                elif action == 'seek': backend.durationChanged.emit.side_effect = lambda _ms: backend.setPosition(7_123)
                elif action == 'poll':
                    def observe(_ms):
                        backend.durationChanged.emit.side_effect = None
                        backend._snapshot.duration_frames = 0
                        backend._snapshot.position_frames = 0
                        backend._snapshot.playback_state = 2
                        NativeDeckBackend._poll(backend)
                    backend.durationChanged.emit.side_effect = observe
                backend.play()
                if action in ('same-source', 'poll'): backend._lib.sb_deck_play.assert_called_once_with(1)
                else: backend._lib.sb_deck_play.assert_not_called()


class TrackLoadBenchmark(unittest.TestCase):
    def test_track_load_benchmark_measures_complete_cues_and_both_surfaces(self):
        from scripts.check_tests import qt_test_python_command

        with tempfile.TemporaryDirectory(prefix='soundbox-load-report-') as area:
            report = Path(area) / 'result.json'
            code = ('from scripts.benchmark_track_load import main; main()')
            command = qt_test_python_command(code, '--out', report, '--runs', '2', platform='cocoa')
            result = subprocess.run(command, cwd=Path(__file__).resolve().parents[1],
                                    capture_output=True, text=True, timeout=60,
                                    env=dict(os.environ, QT_QPA_PLATFORM='cocoa'))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            data = json.loads(report.read_text())
            self.assertEqual(data['scope'], 'source-native-player-cached-offline-mp3')
            self.assertTrue(data['cached_record_unchanged'])
            self.assertTrue(data['protected_fixture_unchanged'])
            self.assertFalse(data['audible_playback'])
            self.assertEqual([row['mode'] for row in data['modes']], ['BLUE', 'RGB', '3BAND'])
            for mode in data['modes']:
                self.assertEqual(len(mode['warm_loads']), 2)
                for sample in [mode['first_load'], *mode['warm_loads']]:
                    self.assertTrue(sample['waveform_ready'])
                    self.assertTrue(sample['workers_joined'])
                    self.assertTrue(sample['cue_positions_match'])
                    self.assertEqual(sample['native_cue_count'], 2)
                    self.assertGreater(sample['overview_count'], 0)
                    self.assertGreater(sample['detail_count'], 0)
                    self.assertGreater(sample['audio_duration_ms'], 0)
                # A diagnostic probe has no hardware-dependent timing threshold.
                for summary in mode['warm_summary'].values():
                    self.assertEqual(summary['count'], 2)
                    self.assertEqual(summary['p95_ms'], summary['maximum_ms'])


class NativeDeckContract(unittest.TestCase):
    _cadence_root = Path(__file__).resolve().parents[1] / "build/check"

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not native_available():
            raise unittest.SkipTest("arm64 macOS 14+ native deck unavailable")
        cls.temp = tempfile.TemporaryDirectory(prefix="sb-native-deck-")
        cls.audio = Path(cls.temp.name) / "contract.wav"
        rate = 44100
        with wave.open(str(cls.audio), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(b"".join(
                struct.pack(
                    "<hh",
                    int(0.15 * 32767 * math.sin(2 * math.pi * 220 * i / rate)),
                    int(0.15 * 32767 * math.sin(2 * math.pi * 330 * i / rate)),
                )
                for i in range(rate * 2)
            ))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.host = QWidget()
        self.host.resize(800, 100)
        self.host.move(80, 80)  # repeated Cocoa windows must not cascade off-screen
        self.host.show()
        self.host.raise_()
        self.host.activateWindow()
        self.app.processEvents()
        self.deck = NativeDeckBackend(self.host)
        self.deck.set_gain(0.0)  # real output path, silent test

    def tearDown(self):
        self.deck.close()
        self.host.close()
        self.app.processEvents()

    def _wait_until(self, predicate, timeout_ms=2000):
        deadline = time.monotonic() + timeout_ms / 1000
        while not predicate() and time.monotonic() < deadline:
            # Retain Qt Test's deferred widget cleanup as well as native event
            # processing, then yield Python so waveform workers can progress.
            QTest.qWait(5)
            time.sleep(.001)
        self.assertTrue(predicate(), f"condition missed after {timeout_ms} ms")

    def _prepared_surface(self, player):
        """Complete actual generated waveform for transport-only load mocks."""
        from soundbox import track_analysis as ta
        cache = Path(self.temp.name) / 'prepared-transport'
        manifest = ta.load_manifest(cache, 'surface', self.audio)
        if manifest is None:
            prepared = ta.analyze_soundfile(self.audio)
            self.assertIsNotNone(prepared)
            self.assertIsNotNone(ta.store(cache, 'surface', self.audio, prepared))
            manifest = ta.load_manifest(cache, 'surface', self.audio)
        overview = {**manifest, **ta.load_overview(cache, 'surface', self.audio)}
        detail = ta.load_detail(cache, 'surface', self.audio, include_spectral=False)
        generation = player._analysis_generation
        self.assertEqual(player.player.set_complete_analysis(overview, detail, generation), (True, True))
        path, analysis = str(self.audio), player._analysis_path
        player._on_analysis_overview(path, analysis, generation, {**overview, **detail, '_native_uploaded': True})
        player._on_analysis_detail(path, analysis, generation, {**detail, '_native_uploaded': True, '_waveform_complete': True})

    def _decoder_waits(self):
        count = self.deck._lib.sb_deck_decode_wait_returns
        count.argtypes = [ctypes.c_void_p]
        count.restype = ctypes.c_uint64
        return count(self.deck._handle)

    def _assert_decoder_parked(self):
        QTest.qWait(50)
        before = self._decoder_waits()
        QTest.qWait(150)
        self.assertEqual(self._decoder_waits(), before)

    def test_decoder_parks_unloaded_at_eof_and_resumes_commands_and_shutdown(self):
        self._assert_decoder_parked()
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() == 2000)
        self._assert_decoder_parked()
        self.deck.play()
        self._wait_until(lambda: self.deck.position() > 50)
        self.deck.setPosition(1800)
        self._wait_until(lambda: self.deck.position() >= 1990)
        self._wait_until(lambda: self.deck._end_emitted)
        self._assert_decoder_parked()
        self.deck.play()
        self._wait_until(lambda: 10 < self.deck.position() < 1000)
        self.deck.pause()
        self._assert_decoder_parked()
        self.deck.setPosition(400)
        self.deck.play()
        self._wait_until(lambda: 450 < self.deck.position() < 1200)
        self.deck.pause()
        self._assert_decoder_parked()
        errors = []
        self.deck.errorOccurred.connect(lambda _, message: errors.append(message))
        self.deck.setSource(QUrl.fromLocalFile(str(Path(self.temp.name) / 'missing.wav')))
        self._wait_until(lambda: bool(errors))
        self._assert_decoder_parked()
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() == 2000)
        self.deck.play()
        self._wait_until(lambda: self.deck.position() > 50)
        self.deck.pause()
        self._assert_decoder_parked()
        start = time.monotonic()
        self.deck.close()
        self.assertLess(time.monotonic() - start, 1)

    def test_decoder_paused_full_ring_parks_then_play_and_replacement_resume(self):
        long_audio = Path(self.temp.name) / 'paused-full-ring.wav'
        with wave.open(str(long_audio), 'wb') as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(44100)
            out.writeframes(bytes(44100 * 30 * 4))
        self.deck.setSource(QUrl.fromLocalFile(str(long_audio)))
        self._wait_until(lambda: self.deck.duration() == 30000)
        self._assert_decoder_parked()
        self.deck.play()
        self._wait_until(lambda: self.deck.position() > 50)
        self.deck.pause()
        self._assert_decoder_parked()
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() == 2000)
        self.deck.play()
        self._wait_until(lambda: self.deck.position() > 50)
        self.deck.pause()
        self._assert_decoder_parked()

    def test_short_and_exact_eof_seeks_end_once_without_an_intermediate_poll(self):
        original = _sha256(self.audio)
        events = []
        self.deck.endOfMedia.connect(lambda: events.append(True))
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() == 2000)
        self.deck._poll_timer.stop()
        for parked in (False, True):
            for tail in (0, 1, 4095, 4096, 4097):
                with self.subTest(parked=parked, remaining_frames=tail):
                    before = len(events)
                    self.deck.pause()
                    self.deck.setPosition((88200 - tail) * 1000 / 44100)
                    if parked: self._assert_decoder_parked()
                    self.assertFalse(self.deck._lib.sb_deck_has_ended(self.deck._handle))
                    self.deck.play()
                    self._wait_until(lambda: self.deck._lib.sb_deck_has_ended(self.deck._handle))
                    self.deck._poll()
                    self.deck._poll()
                    self.assertEqual(len(events), before + 1)
                    self.assertEqual(self.deck._snapshot.position_frames, 88200)
                    self.assertEqual(self.deck._snapshot.error_code, 0)
                    self.deck._poll_timer.stop()
        self.assertEqual(_sha256(self.audio), original)

    def test_sub_threshold_clips_park_paused_then_play_and_replay_once(self):
        events = []
        self.deck.endOfMedia.connect(lambda: events.append(True))
        for rate in (44100, 48000):
            for frames in (1, 1000, 4095):
                with self.subTest(rate=rate, frames=frames):
                    audio = Path(self.temp.name) / f'short-{rate}-{frames}.wav'
                    with wave.open(str(audio), 'wb') as out:
                        out.setnchannels(2)
                        out.setsampwidth(2)
                        out.setframerate(rate)
                        out.writeframes(bytes(frames * 4))
                    original = _sha256(audio)
                    before = len(events)
                    self.deck._poll_timer.start()
                    self.deck.setSource(QUrl.fromLocalFile(str(audio)))
                    self._wait_until(lambda: self.deck._snapshot.duration_frames == frames
                                     and not self.deck._loading)
                    self._assert_decoder_parked()
                    self.assertEqual(len(events), before)
                    self.assertFalse(self.deck._lib.sb_deck_has_ended(self.deck._handle))
                    self.deck._poll_timer.stop()
                    for replay in range(2):
                        self.deck.play()
                        self._wait_until(lambda: self.deck._lib.sb_deck_has_ended(self.deck._handle))
                        self.deck._poll()
                        self.deck._poll()
                        self.assertEqual(len(events), before + replay + 1)
                        self.assertEqual(self.deck._snapshot.position_frames, frames)
                        self.assertEqual(self.deck._snapshot.error_code, 0)
                        self.deck._poll_timer.stop()
                    self.assertEqual(_sha256(audio), original)

    def test_paused_cue_release_tail_finishes_without_pcm_or_a_late_attack(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() == 2000)
        self.deck.pause()
        self.deck.setPosition(317)
        completed = []
        latencies = []
        for index in range(3):
            # No Play is issued: this callback has silence even though source
            # preparation/refill may already own decoded samples in its ring.
            self.deck.set_gain(1)
            started = time.perf_counter()
            self.deck.ramp_gain(0, 3, lambda: completed.append(True))
            self._wait_until(lambda: len(completed) == index + 1, 250)
            latencies.append((time.perf_counter() - started) * 1000)
            self.assertEqual(self.deck.playbackState(), PlaybackState.PAUSED)
            self.assertEqual(self.deck.position(), 317)
        self.assertLess(max(latencies), 100, latencies)
        # The same silent callbacks must not consume the next cue's attack.
        # Its first real sample still needs the pending zero-to-volume fade.
        self.deck.set_gain(0)
        self.deck.ramp_gain(1, 3, lambda: completed.append('premature attack'))
        QTest.qWait(40)
        self.deck.synchronize()
        self.assertEqual(completed, [True, True, True])
        self.assertTrue(self.deck._ramp_token)
        self.assertEqual(self.deck.position(), 317)
        self.deck.set_gain(0)

    def test_eof_gain_envelopes_finish_and_latest_completion_keeps_ownership(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() == 2000)
        completed = []
        self.deck.setPosition(88199 * 1000 / 44100)
        self.deck.ramp_gain(0, 120, lambda: completed.append('tail'))
        self.deck.play()
        self._wait_until(lambda: completed == ['tail'])
        self.assertTrue(self.deck._end_emitted)
        self.deck.ramp_gain(0, 120, lambda: completed.append('obsolete'))
        self.deck.ramp_gain(0, 24, lambda: completed.append('latest'))
        self._wait_until(lambda: completed == ['tail', 'latest'])
        self._assert_decoder_parked()
        self.assertEqual(completed, ['tail', 'latest'])

    def test_pending_short_tail_yields_to_pause_stop_seek_and_source_replacement(self):
        events = []
        self.deck.endOfMedia.connect(lambda: events.append(True))
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() == 2000)
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self.deck.play()
        self.deck.pause()
        self.deck.setPosition(88199 * 1000 / 44100)
        self._assert_decoder_parked()
        self.assertEqual(events, [])
        self.deck.setPosition(400)
        self.deck.play()
        self._wait_until(lambda: 450 < self.deck.position() < 1200)
        self.assertEqual(events, [])
        self.deck.stop()
        self._wait_until(lambda: self.deck.position() == 0)
        self._assert_decoder_parked()
        self.assertEqual(events, [])
        # The source load's header may still be opening when the next seek and
        # Play arrive. The accepted target must survive header publication.
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self.deck.setPosition(400)
        self.deck.play()
        self._wait_until(lambda: 450 < self.deck.position() < 1200)
        self.assertEqual(events, [])
        self.deck.setPosition(88199 * 1000 / 44100)
        self.deck.play()
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: not self.deck._loading)
        self._assert_decoder_parked()
        self.assertEqual(self.deck.position(), 0)
        self.assertEqual(events, [])

    def test_full_library_cue_retriggers_do_not_scan_and_return_within_response_budget(self):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QCursor
        from desktop.app import MainWindow
        from soundbox.library import Library, Track
        with tempfile.TemporaryDirectory(prefix='sb-cue-window-') as area:
            # isolated_dir suppresses constructor discovery and source loading.
            # Keep suppression active throughout callbacks, not only startup.
            win = MainWindow(isolated_dir=area)
            win.lib = Library({str(i): Track(str(i), f'Track {i}', f'Artist {i % 100}',
                              self.audio.as_uri(), total_time=120) for i in range(3740)}, [], 'synthetic')
            pb = win.player_bar
            pb.track_analysis_dir = Path(area) / 'analysis'
            pb._deck_volume = 0
            win.show()
            try:
                # Cocoa can enter a nested zoom menu on hover during qWait.
                # Move only the fixture, before warming or timing the deck.
                frame = win.frameGeometry()
                available = win.screen().availableGeometry()
                pointer = QCursor.pos()
                if QRect(frame.left(), frame.top(), 100, 44).contains(pointer):
                    candidate = QRect(frame)
                    for move, corner in ((candidate.moveTopLeft, available.topLeft()),
                                         (candidate.moveTopRight, available.topRight()),
                                         (candidate.moveBottomLeft, available.bottomLeft()),
                                         (candidate.moveBottomRight, available.bottomRight())):
                        move(corner)
                        if available.contains(candidate) and not QRect(
                                candidate.left(), candidate.top(), 100, 44).contains(pointer):
                            win.move(candidate.topLeft())
                            break
                win._apply_loaded_library()
                self.assertEqual(win.model.rowCount(), 3740)
                pb.play_track('1', self.audio, autoplay=True)
                self._wait_until(pb.is_playing)
                # Finish first-expose/layout and the one-time row-cache warm;
                # measure an interactive loaded deck, not window construction.
                self._wait_until(lambda: win._warm_worker is None and not win._warm_timer.isActive())
                QTest.qWait(100)
                pb.toggle()
                self._wait_until(lambda: not pb.is_playing() and not pb._pause_pending)
                pb._set_session_cue(200)
                latencies = []
                with mock.patch.object(win.model, 'refresh_art') as art, \
                        mock.patch.object(win, '_refresh_devices') as devices:
                    for kind, target in [('session', 200), ('hot', 400), ('memory', 600)] * 4:
                        start = time.perf_counter()
                        pb._marker_cue_press(kind, 0, target)
                        deadline = start + .2
                        while time.perf_counter() < deadline:
                            self.app.processEvents()
                            if pb.is_playing() and target <= pb.player.position() < target + 100:
                                break
                            QTest.qWait(1)
                        latencies.append((time.perf_counter() - start) * 1000)
                        QTest.qWait(22)
                        start = time.perf_counter()
                        pb._marker_cue_release(kind, 0)
                        deadline = start + .2
                        while (pb.is_playing() or pb._pause_pending) and time.perf_counter() < deadline:
                            QTest.qWait(1)
                        latencies.append((time.perf_counter() - start) * 1000)
                        self.assertFalse(pb.is_playing())
                        self.assertEqual(pb.player.position(), target)
                    art.assert_not_called()
                    devices.assert_not_called()
                # Reject the old 24-ms fade + per-release full-library scan.
                # Allow ordinary CoreAudio/Qt scheduling variation on this Mac.
                self.assertLess(sorted(latencies)[int(len(latencies) * .95)], 60, latencies)
                self.assertLess(max(latencies), 100, latencies)
                self.assertFalse(pb._cue_preview_active)
            finally:
                win.shutdown()
                win.close()
                self.app.processEvents()

    def test_playing_pending_cues_are_visible_and_usable_before_canonical_acknowledgement(self):
        from threading import Event
        from PySide6.QtCore import QTimer
        from desktop.app import MainWindow
        from soundbox.library import Library, Track
        from soundbox.providers import Providers
        from soundbox.state_repository import read_state
        before_audio=_sha256(self.audio)
        with tempfile.TemporaryDirectory(prefix='sb-playing-pending-cues-') as area, \
                mock.patch.object(MainWindow,'_refresh_devices'), \
                mock.patch('soundbox.rekordbox_db.load_live',side_effect=AssertionError('Real source read')):
            root=Path(area)
            win=MainWindow(isolated_dir=root/'state',providers=Providers('public'))
            pb=win.player_bar;pb._deck_volume=0
            release=Event();entered=Event();heartbeat=QTimer()
            patches=[]
            for controller,method in ((win.graveyard_controller,'prepare_library'),
                                      (win.native_analysis_controller,'discover'),
                                      (win.media_controller,'discover')):
                patch=mock.patch.object(controller,method);patch.start();patches.append(patch)
            for method in ('_cache_library','_arm_waveform_rechecks','_schedule_stock_artwork',
                           '_resume_analysis_jobs','_maybe_fill_waveforms'):
                patch=mock.patch.object(win,method);patch.start();patches.append(patch)
            track=Track('pending-native','Generated native cue fixture','Artist',self.audio.as_uri(),
                total_time=2,source_native_id='1',source_uuid='00000000-0000-4000-8000-000000000001',
                source_cues=[],source_cue_revision='a'*64)
            win.lib=Library({track.track_id:track},[],root/'synthetic-master.db',
                            source_kind='rekordbox-db',source_library_id='generated-cue-library')
            win._rekordbox_source_verified=True
            win.tag_controller._requires_cue_authority=False
            win._apply_loaded_library()
            win.move(80,200);win.show()
            try:
                self.assertTrue(win._open_track(track,autoplay=True))
                self._wait_until(lambda:pb.player.duration()==2000 and not pb._pending_autoplay,5000)
                self._wait_until(lambda:not pb._waveform_tasks.pending,5000)
                QTest.qWait(100)
                pb.quantize_enabled=False
                pb.seek_ms(200)
                if not pb.is_playing():pb.toggle()
                self._wait_until(lambda:pb.is_playing() and 200<=pb.player.position()<1000)
                win._sync_cue_editing();self.assertTrue(pb.cue_panel._editable)
                self.assertTrue(win._save_state())
                commit=win._state_repository.commit_patch;captured=[];positions=[];ticks=[]
                def held(patch):
                    if ('settings','pending_prep_edits') in patch.edits()[0]:
                        entered.set()
                        if not release.wait(5):raise AssertionError('Canonical cue fixture was not released')
                    return commit(patch)
                capture=pb.capture_cue_position
                def position():
                    value=capture();positions.append(value);return value
                heartbeat.setInterval(2);heartbeat.timeout.connect(lambda:ticks.append(time.perf_counter()))
                with mock.patch.object(win._state_repository,'commit_patch',side_effect=held), \
                        mock.patch.object(win.tag_controller,'run_prep_job',return_value=False) as source_writer, \
                        mock.patch.object(pb,'capture_cue_position',side_effect=position):
                    heartbeat.start()
                    for kind in ('hot','memory'):
                        button=(pb.cue_panel.hot_slots if kind=='hot' else pb.cue_panel.memory_slots)[0]
                        self.assertTrue(button.isEnabled())
                        start=time.perf_counter();button.click()
                        captured.append((time.perf_counter()-start)*1000)
                        cue=pb.cue_panel._cues[kind][0]
                        self.assertIsNotNone(cue);self.assertEqual(cue['position_ms'],positions[-1])
                        self.assertTrue(pb.is_playing());self.assertFalse(win.prep_controller.pending)
                        self.assertFalse(release.is_set())
                        if kind=='hot':self._wait_until(entered.is_set);QTest.qWait(20)
                    self.assertEqual(pb.player.diagnostic_cue_marker_count(),2)
                    self.assertEqual(len(pb.wave._cues),2)
                    source_writer.assert_not_called()
                    self.assertFalse(read_state(win._state_repository.path).get('settings',{}).get('pending_prep_edits'))
                    auditions=[]
                    start=time.perf_counter();pb.cue_panel._press('hot',0)
                    self._wait_until(lambda:pb.is_playing() and positions[0]<=pb.player.position()<positions[0]+100)
                    auditions.append((time.perf_counter()-start)*1000);pb.cue_panel._release('hot',0)
                    pb.toggle();self._wait_until(lambda:not pb.is_playing() and not pb._pause_pending)
                    start=time.perf_counter();pb.cue_panel._press('memory',0)
                    self._wait_until(lambda:pb.is_playing() and positions[1]<=pb.player.position()<positions[1]+100)
                    auditions.append((time.perf_counter()-start)*1000);pb.cue_panel._release('memory',0)
                    self._wait_until(lambda:not pb.is_playing() and not pb._pause_pending)
                    self.assertFalse(release.is_set());self.assertTrue(win.prep_controller.admission_pending)
                    QTest.qWait(30);heartbeat.stop()
                    self.assertGreaterEqual(len(ticks),4)
                    gaps=[(b-a)*1000 for a,b in zip(ticks,ticks[1:])]
                    self.assertLess(max(captured),60,captured)
                    self.assertLess(max(auditions),100,auditions)
                    self.assertLess(max(gaps),60,gaps)
                    release.set();self._wait_until(lambda:not win.prep_controller.admission_pending,5000)
                    durable=read_state(win._state_repository.path)['settings']['pending_prep_edits'][0]
                    self.assertEqual([op['position'] for op in durable['operations']],positions)
                    self.assertEqual({cue['kind'] for cue in durable['cues']},{'hot','memory'})
                    self.assertIsNone(durable['prepared'])
                    print('optimistic_native_cue_evidence '+json.dumps(dict(
                        gesture_ms=captured,audition_ms=auditions,heartbeat_max_ms=max(gaps),
                        captured_native_positions=positions,native_markers=pb.player.diagnostic_cue_marker_count(),
                        durable_operations=len(durable['operations']),source_sql_executed=False)))
                self.assertEqual(_sha256(self.audio),before_audio)
            finally:
                heartbeat.stop();release.set();win.shutdown()
                for patch in reversed(patches):patch.stop()
                win.close();win.deleteLater()
                self.app.processEvents()

    def test_playing_hot_cues_and_navigation_preserve_intent_through_seek_fades(self):
        from desktop.player import PlayerBar
        pb = PlayerBar()
        pb.track_analysis_dir = Path(self.temp.name) / 'hot-navigation-cache'
        pb._deck_volume = 0
        pb.show()
        try:
            pb.play_track('first', self.audio, autoplay=True)
            self._wait_until(pb.is_playing)
            for slot, target in ((0, 300), (1, 500), (2, 700)):
                pb._marker_cue_press('hot', slot, target)
                pb._marker_cue_release('hot', slot)  # release before fade/poll completes
            self._wait_until(lambda: pb.is_playing() and pb.player.position() >= 700)
            self.assertTrue(pb._ordinary_playback_requested)
            self.assertTrue(pb.play_btn.property('playing'))
            self.assertFalse(pb._cue_preview_active)
            pb.play_track('next', self.audio, autoplay=None)
            self._wait_until(lambda: pb.current_track() == 'next' and pb.is_playing())
            pb._marker_cue_press('hot', 0, 300)
            pb.toggle()  # Explicit pause during the hot-cue fade must win.
            pb._marker_cue_release('hot', 0)
            self._wait_until(lambda: not pb.is_playing() and not pb._pause_pending)
            QTest.qWait(80)
            self.assertFalse(pb.is_playing())
            pb.play_track('paused-next', self.audio, autoplay=None)
            self._wait_until(lambda: not pb._pending_autoplay)
            self.assertFalse(pb.is_playing())
            pb._marker_cue_press('hot', 1, 500)
            self._wait_until(pb.is_playing)
            pb._marker_cue_release('hot', 1)
            self._wait_until(lambda: not pb.is_playing() and not pb._pause_pending)
            self.assertEqual(pb.player.position(), 500)
        finally:
            pb.shutdown_waveforms()
            pb.close()

    def test_sub_poll_cue_taps_cancel_decoder_start_and_latest_gate_wins(self):
        from desktop.player import PlayerBar
        pb = PlayerBar()
        pb._deck_volume = 0
        pb.track_analysis_dir = Path(self.temp.name) / 'rapid-analysis'
        try:
            pb.play_track('rapid', self.audio, autoplay=False)
            self._wait_until(lambda: pb._dur > 0 and not pb._pending_autoplay)
            for target in (200, 400, 600, 800) * 3:
                pb._marker_cue_press('hot', 0, target)
                pb._marker_cue_release('hot', 0)  # no event turn/poll between edges
            QTest.qWait(100)
            self.assertFalse(pb.is_playing())
            self.assertEqual(pb.player.position(), 800)
            self.assertFalse(pb._pause_pending)
            self.assertFalse(pb._cue_preview_active)
            pb._marker_cue_press('hot', 0, 300)
            QTest.qWait(2)
            pb._marker_cue_release('hot', 0)
            pb._marker_cue_press('memory', 0, 700)
            self._wait_until(lambda: pb.is_playing() and pb.player.position() >= 700)
            pb._marker_cue_release('hot', 0)  # stale control cannot stop latest
            self.assertTrue(pb._cue_preview_active)
            pb._marker_cue_release('memory', 0)
            self._wait_until(lambda: not pb.is_playing() and not pb._pause_pending)
            self.assertEqual(pb.player.position(), 700)
        finally:
            pb.shutdown()
            pb.close()

    def test_review_pause_seek_resume_and_cancellation_of_pending_source_change(self):
        from desktop.player import PlayerBar
        pb=PlayerBar()
        pb._deck_volume=0.0
        pb.track_analysis_dir=Path(self.temp.name)/"review-analysis"
        try:
            pb.play_track("review",self.audio,autoplay=True)
            self._wait_until(lambda: pb.is_playing() and pb._dur>0)
            pb.pause()
            self._wait_until(lambda: not pb.is_playing() and not pb._pause_pending)
            pb.seek_ms(700)
            self._wait_until(lambda: abs(pb.review_transport_state()["position"]-700)<30)
            pb.resume()
            self._wait_until(pb.is_playing)
            pb.play_track("replacement",self.audio,autoplay=True)
            self.assertTrue(pb._pause_pending)
            pb.pause()
            self._wait_until(lambda: not pb.is_playing() and not pb._pause_pending)
            QTest.qWait(80)
            self.assertEqual(pb.current_track(),"review")
            pb._pending_autoplay=True
            pb._pending_start_ms=None
            pb._pending_should_play=True
            pb.pause()
            pb._pending_start_ms=0
            pb._try_pending_autoplay()
            self.assertFalse(pb.review_transport_state()["requested"])
            self.assertFalse(pb.is_playing())
        finally:
            pb.shutdown()
            pb.close()

    def test_review_button_pauses_after_transient_state_and_during_modal_dialog(self):
        from desktop.player import PlayerBar
        from desktop.reviewplayer import ReviewPlayer
        from PySide6.QtWidgets import QDialog, QVBoxLayout
        pb = PlayerBar()
        pb._deck_volume = 0.0
        pb.track_analysis_dir = Path(self.temp.name) / "modal-review-analysis"
        dialog = QDialog()
        dialog.setModal(True)
        audition = ReviewPlayer(player=pb, start=lambda tid: (
            pb.play_track(tid, self.audio, autoplay=True) or True))
        QVBoxLayout(dialog).addWidget(audition)
        try:
            dialog.show()
            audition.set_track("review")
            audition.play.click()
            self._wait_until(lambda: pb.is_playing() and pb._dur > 0)
            # A refill/activation PAUSED report cannot cancel the user's Play
            # request before the real engine reports PLAYING again.
            pb._on_state(PlaybackState.PAUSED)
            self.assertTrue(pb._wants_ordinary_playback())
            self.assertTrue(pb.review_transport_state()['requested'])
            audition._sync()
            self.assertEqual(audition.play.text(), "❚❚")
            pb._on_state(PlaybackState.PLAYING)
            self.assertTrue(pb._transport_play_active)
            audition._sync()
            self.assertEqual(audition.play.text(), "❚❚")
            audition.play.click()
            self._wait_until(lambda: not pb.is_playing() and not pb._pause_pending)
            self.assertFalse(pb._wants_ordinary_playback())
            self.assertFalse(pb.review_transport_state()['requested'])
            audition._sync()
            self.assertEqual(audition.play.text(), "▶")
            position = pb.player.position()
            QTest.qWait(80)
            self.assertLess(abs(pb.player.position() - position), 10)
            audition.play.click()
            self._wait_until(pb.is_playing)
            # A second click during fade-out must cancel that pause, rather
            # than leave the resume button inert until another click.
            audition.play.click()
            self.assertTrue(pb._pause_pending)
            audition.play.click()
            self._wait_until(lambda: pb.is_playing() and not pb._pause_pending)
            audition.shutdown()
            self._wait_until(lambda: not pb.is_playing() and not pb._pause_pending)
        finally:
            audition.shutdown()
            dialog.close()
            pb.shutdown()
            pb.close()

    def test_library_exists_and_has_stable_abi(self):
        self.assertTrue(native_library_path().is_file())

    def test_aac_and_alac_native_playback_and_seek(self):
        for codec in ("aac", "alac"):
            with self.subTest(codec=codec):
                path = Path(self.temp.name) / f"native-{codec}.m4a"
                subprocess.run([
                    "afconvert", "-f", "m4af", "-d", codec,
                    str(self.audio), str(path)], check=True, capture_output=True)
                before = _sha256(path)
                errors = []
                slot = lambda _, message: errors.append(message)
                self.deck.errorOccurred.connect(slot)
                try:
                    self.deck.setSource(QUrl.fromLocalFile(str(path)))
                    self.deck.play()  # Play before open/format negotiation finishes
                    self._wait_until(lambda: self.deck.position() > 200)
                    self.deck.setPosition(1000)
                    self._wait_until(lambda: self.deck.position() > 1200)
                    self.deck.pause()
                    self.assertEqual(errors, [])
                    self.assertEqual(_sha256(path), before)
                finally:
                    self.deck.errorOccurred.disconnect(slot)

    def test_failed_source_can_retry_play_after_file_becomes_readable(self):
        path = Path(self.temp.name) / "not-ready.wav"
        path.write_bytes(b"not an audio file")
        errors = []
        self.deck.errorOccurred.connect(lambda _, message: errors.append(message))
        self.deck.setSource(QUrl.fromLocalFile(str(path)))
        self.deck.play()
        self._wait_until(lambda: bool(errors))
        self.assertNotEqual(self.deck.playbackState(), PlaybackState.PLAYING)
        shutil.copyfile(self.audio, path)  # disposable recovery fixture only
        self.deck.play()  # no second selection or setSource call
        self._wait_until(lambda: self.deck.position() > 200)
        self.assertEqual(len(errors), 1)

    def test_play_from_nonzero_position_never_rewinds_visual_clock(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        for _ in range(5):
            self.deck.pause()
            self.deck.setPosition(1000)
            QTest.qWait(50)
            start = self.deck.diagnostic_visual_frame()
            self.deck.play()
            frames = [start]
            for _ in range(80):
                QTest.qWait(1)
                frames.append(self.deck.diagnostic_visual_frame())
            self.assertGreaterEqual(min(frames), start)
            self.assertEqual(frames, sorted(frames))
            self.assertGreater(frames[-1], start)

    def test_load_play_seek_ramp_and_teardown_leave_source_untouched(self):
        before = _sha256(self.audio)
        errors = []
        self.deck.errorOccurred.connect(lambda _, message: errors.append(message))
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: 1900 <= self.deck.duration() <= 2100)
        self.assertEqual(self.deck.playbackState(), PlaybackState.PAUSED)

        self.deck.play()
        self._wait_until(
            lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        self._wait_until(lambda: self.deck.position() >= 40)
        self.deck.pause()
        self._wait_until(
            lambda: self.deck.playbackState() == PlaybackState.PAUSED)

        self.deck.setPosition(750)
        self._wait_until(lambda: 740 <= self.deck.position() <= 760)
        completed = []
        self.deck.play()
        self.deck.ramp_gain(0.0, 24, lambda: completed.append(True))
        self._wait_until(lambda: completed)
        self.deck.pause()

        self.assertEqual(errors, [])
        self.assertEqual(_sha256(self.audio), before)

    def test_pause_state_is_immediate_for_source_change_continuations(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.play()
        self._wait_until(
            lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        self.deck.pause()
        self.assertEqual(
            self.deck.playbackState(), PlaybackState.PAUSED)

    def test_terminal_edge_is_distinct_from_manual_pause(self):
        ended = []
        self.deck.endOfMedia.connect(lambda: ended.append(True))
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.play()
        self._wait_until(
            lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        self.deck.pause()
        QTest.qWait(180)
        self.assertEqual(ended, [])

        self.deck.setPosition(1900)
        self.deck.play()
        self._wait_until(lambda: ended, timeout_ms=1000)
        self.assertEqual(len(ended), 1)
        self.assertEqual(self.deck.playbackState(), PlaybackState.PAUSED)

    def test_player_advances_after_pause_resume_and_delayed_terminal_poll(self):
        from desktop.player import PlayerBar

        pb = PlayerBar()
        pb.audio.setVolume(0.0)
        pb._deck_volume = 0.0
        ended = []
        pb.track_ended.connect(ended.append)
        try:
            pb._src_path = str(self.audio)
            pb._track_id = "native-end"
            pb.player.setSource(QUrl.fromLocalFile(str(self.audio)))
            self._wait_until(lambda: pb.player.duration() > 0)
            pb.toggle()
            self._wait_until(pb.is_playing)
            pb.toggle()
            self._wait_until(lambda: not pb._pause_pending)
            self.assertEqual(ended, [])
            pb.player.setPosition(1750)
            pb.toggle()
            self._wait_until(pb.is_playing)
            # Model a transient PAUSED/activation report while ordinary audio
            # continues, then a suspended UI that misses the terminal instant.
            pb._on_state(PlaybackState.PAUSED)
            self.assertTrue(pb._transport_play_active)
            self.assertTrue(pb._wants_ordinary_playback())
            pb.player._poll_timer.stop()
            time.sleep(0.4)
            pb.resynchronize_transport()
            self._wait_until(lambda: ended)
            self.assertEqual(ended, ["native-end"])
            self.assertFalse(pb._wants_ordinary_playback())
            self.assertFalse(pb._transport_play_active)
            pb.player.synchronize()
            QTest.qWait(150)
            self.assertEqual(ended, ["native-end"])
        finally:
            pb.shutdown()
            pb.close()

    def test_browser_replacement_keeps_playing_and_rapid_load_uses_latest_track(self):
        from desktop.player import PlayerBar
        pb = PlayerBar()
        pb.audio.setVolume(0.0)
        pb._deck_volume = 0.0
        try:
            with mock.patch.object(pb, "_start_waveform", side_effect=lambda *_: self._prepared_surface(pb)):
                pb.play_track("first", self.audio, autoplay=True)
                self._wait_until(lambda: pb.is_playing() and pb.player.position() > 30)
                pb.play_track("second", self.audio, autoplay=None)
                self.assertTrue(pb._pause_pending)
                pb.play_track("third", self.audio, autoplay=None)
                self._wait_until(lambda: pb.current_track() == "third" and pb.is_playing())
                self.assertTrue(pb._ordinary_playback_requested)
                self._wait_until(lambda: pb.player.position() > 60)
                pb.toggle()
                self.assertTrue(pb._pause_pending)
                # Loading during a user-requested fade to pause stays paused,
                # even though the native decoder still reports PLAYING.
                pb.play_track("paused", self.audio, autoplay=None)
                QTest.qWait(120)
                self.assertEqual(pb.current_track(), "paused")
                self.assertFalse(pb.is_playing())
                self.assertFalse(pb._ordinary_playback_requested)
        finally:
            pb.shutdown()
            pb.close()

    def test_browser_replacement_preserves_pending_play_and_exact_first_beat(self):
        from desktop.player import PlayerBar
        pb = PlayerBar()
        pb.audio.setVolume(0.0)
        pb._deck_volume = 0.0
        try:
            with mock.patch.object(pb, "_start_waveform", side_effect=lambda *_: self._prepared_surface(pb)):
                pb.play_track("waiting", self.audio, analysis_path="synthetic-grid", autoplay=True)
                self._wait_until(lambda: pb.player.duration() > 0)
                self.assertFalse(pb.is_playing())
                pb.play_track("latest", self.audio, analysis_path="synthetic-grid", autoplay=None)
                self.assertTrue(pb._pending_should_play)
                pb._on_analysis_manifest(str(self.audio), "synthetic-grid", pb._analysis_generation,
                                         {"beats": [[1, 375, 120.0]],
                                          "provenance": {"grid": "rekordbox"}})
                self._wait_until(pb.is_playing)
                self.assertEqual(pb._cue_ms, 375)
                self._wait_until(lambda: pb.player.position() > 400)
                # A refill/activation PAUSED snapshot must not drop ordinary intent.
                pb.player.pause()
                self.assertTrue(pb._ordinary_playback_requested)
                pb.play_track("refill", self.audio, autoplay=None)
                self._wait_until(pb.is_playing)
        finally:
            pb.shutdown()
            pb.close()

    def test_browser_replacement_does_not_latch_momentary_cue(self):
        from desktop.player import PlayerBar
        pb = PlayerBar()
        pb.audio.setVolume(0.0)
        pb._deck_volume = 0.0
        try:
            with mock.patch.object(pb, "_start_waveform", side_effect=lambda *_: self._prepared_surface(pb)):
                pb.play_track("paused", self.audio, autoplay=None)
                self._wait_until(lambda: pb.player.duration() > 0)
                self.assertFalse(pb.is_playing())
                pb._cue_press()
                self._wait_until(pb.is_playing)
                self.assertFalse(pb._ordinary_playback_requested)
                pb.play_track("replacement", self.audio, autoplay=None)
                self._wait_until(lambda: pb.current_track() == "replacement" and not pb._pause_pending)
                QTest.qWait(100)
                self.assertFalse(pb.is_playing())
                pb._cue_release()
                self.assertFalse(pb.is_playing())
                pb._cue_press()
                self._wait_until(pb.is_playing)
                pb.toggle()  # Play latches the preview into ordinary playback.
                pb._cue_release()
                pb.play_track("latched-replacement", self.audio, autoplay=None)
                self._wait_until(lambda: pb.current_track() == "latched-replacement" and pb.is_playing())
                self.assertTrue(pb._ordinary_playback_requested)
        finally:
            pb.shutdown()
            pb.close()

    def test_rapid_source_replacement_stays_live(self):
        """Source replacement may race an in-flight CoreAudio callback."""
        errors = []
        self.deck.errorOccurred.connect(lambda _, message: errors.append(message))
        source = QUrl.fromLocalFile(str(self.audio))
        for _ in range(40):
            self.deck.setSource(source)
            self.deck.play()
            QTest.qWait(3)

        self.deck.setSource(source)
        self.deck.play()
        self._wait_until(lambda: self.deck.duration() > 0)
        self._wait_until(
            lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        self._wait_until(lambda: self.deck.position() >= 40)
        self.deck.pause()
        self.assertEqual(errors, [])

    def test_full_resolution_analysis_upload_and_preview(self):
        self.deck.set_analysis({
            "heights": [0.2, 0.8, 0.5, 1.0],
            "colors": [[1, 2, 7], [14, 1, 1], [2, 7, 2], [8, 2, 7]],
            "sample_rate": 150.0,
            "beats": [[1, 500, 120.0], [2, 1000, 120.0]],
            "cues": [
                {"kind": "hot", "slot": 0, "position_ms": 600,
                 "color": [220, 40, 90]},
                {"kind": "memory", "slot": 0, "position_ms": 900,
                 "color": [20, 80, 240]},
            ],
        })
        self.assertEqual(self.deck.diagnostic_cue_marker_count(), 2)
        self.assertTrue(self.deck.set_session_cue(750))
        # The transient deck CUE is a separate identity, never imported cue
        # data and never counted/persisted with hot or memory cues.
        self.assertEqual(self.deck.diagnostic_cue_marker_count(), 2)
        self.assertTrue(self.deck.set_session_cue(None))
        self.deck.set_visual_position(750, True)
        QTest.qWait(30)
        self.deck.set_visual_position(750, False)

    def test_blue_rgb_and_three_band_streams_switch_without_recooking(self):
        detail = {
            "_blue_detail": b"\x21\x42\x63\x7f",
            "_rgb_detail": b"\xe0\x7c\x1c\x40\x03\x80\x7c\x20",
            "_detail_bands": bytes(
                [100, 20, 5, 20, 100, 5, 5, 20, 120, 40, 50, 60]),
        }
        self.assertTrue(self.deck._set_waveform_streams(detail, 150.0))
        for mode in ("BLUE", "RGB", "3BAND"):
            self.assertEqual(self.deck.set_waveform_mode(mode), mode)
            self.assertEqual(self.deck.diagnostic_waveform_mode(), mode)
            self.assertEqual(
                self.deck.diagnostic_analysis_shape(), (4, 150.0))

    def _pause_player(self):
        from desktop.player import PlayerBar

        pb = PlayerBar(waveform_mode='RGB', waveform_zoom=1500)
        self.addCleanup(pb.close)
        self.addCleanup(pb.shutdown)
        pb._deck_volume = 0
        pb.audio.setVolume(0.0)
        pb.resize(980, 260)
        pb.move(80, 80)
        pb.show()
        pb.raise_()
        pb.activateWindow()
        self._wait_until(pb.isActiveWindow)
        with mock.patch.object(pb, '_start_waveform', side_effect=lambda *_: self._prepared_surface(pb)):
            pb.play_track('pause-hold', self.audio, autoplay=False)
            self._wait_until(lambda: pb._waveform_ready and pb._dur > 0 and not pb._pending_autoplay)
        return pb

    def test_player_pause_resume_during_zoom_never_rewinds_a_presented_frame(self):
        pb = self._pause_player()
        deck = pb.player
        try:
            deck.diagnostic_begin_frame_trace(300, 64)
            stops = []
            for start, end in ((1500, 864), (576, 128), (92, 1152), (864, 1500)):
                pb.toggle()
                pb.set_waveform_zoom(start)
                self._wait_until(pb.is_playing)
                QTest.qWait(55)
                pb.toggle()
                pb.set_waveform_zoom(end)
                QTest.qWait(8)
                pb.set_waveform_zoom(start)
                self._wait_until(lambda: not pb.is_playing() and not pb._pause_pending)
                held = deck.diagnostic_scheduled_frame()
                self._wait_until(lambda: deck.diagnostic_presented_frame() == held)
                pb.set_waveform_zoom(end)
                QTest.qWait(55)
                self.assertEqual(deck.diagnostic_presented_frame(), held)
                self.assertEqual(deck.diagnostic_scheduled_frame(), held)
                self.assertGreater(held, stops[-1] if stops else 0)
                stops.append(held)
            trace = Path(self.temp.name) / 'pause-during-zoom'
            deck.diagnostic_finish_frame_trace(trace)
            with (trace / 'frames.csv').open() as stream:
                visible = [row for row in csv.DictReader(stream)
                           if float(row['actual_presented_time']) > 0]
            frames = [int(row['source_frame']) for row in visible]
            self.assertEqual(frames, sorted(frames))
            self.assertTrue(set(stops).issubset(frames))
            self.assertIn(1500, {float(row['pixels_per_second']) for row in visible})
            self.assertEqual(deck.diagnostic_underruns(), 0)
        finally:
            deck.diagnostic_cancel_frame_trace()

    def test_immediate_hold_after_seek_cannot_reuse_a_previous_playhead(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() >= 1900)
        for old, target in ((1400, 300), (300, 1500), (1500, 0)):
            with self.subTest(old=old, target=target):
                self.deck.setPosition(old)
                self.deck.request_display()
                self._wait_until(lambda: self.deck.diagnostic_presented_frame() == round(old * 44.1))
                self.deck.setPosition(target)
                held = self.deck.begin_visual_hold()
                self.deck.set_visual_position(held, False)
                self.assertAlmostEqual(held, target, delta=1 / 44.1)
                self.assertEqual(self.deck.position(), target)

    def test_mouse_hold_atomically_captures_the_continuous_visual_clock(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self.deck.play()
        self._wait_until(lambda: self.deck.position() >= 100)
        self._wait_until(
            lambda: self.deck.diagnostic_presented_frame() > 0)
        presented = self.deck.diagnostic_presented_frame()
        held_ms = self.deck.begin_visual_hold()
        held_frame = round(held_ms * 44_100 / 1000)

        self.assertGreaterEqual(held_frame, presented)
        QTest.qWait(30)
        self.assertLessEqual(
            abs(held_frame - self.deck.diagnostic_scheduled_frame()), 1)
        self.deck.set_visual_position(held_ms, False)

    def test_new_analysis_clears_previous_cue_markers(self):
        self.deck.set_analysis({
            "heights": [0.5],
            "colors": [[14, 1, 1]],
            "sample_rate": 150.0,
            "cues": [{
                "kind": "hot", "slot": 1, "position_ms": 500,
                "color": [24, 174, 232],
            }],
        })
        self.assertEqual(self.deck.diagnostic_cue_marker_count(), 1)
        self.deck.set_analysis({
            "heights": [0.5],
            "colors": [[14, 1, 1]],
            "sample_rate": 150.0,
            "cues": [],
        })
        self.assertEqual(self.deck.diagnostic_cue_marker_count(), 0)

    def test_begin_track_atomically_clears_and_rejects_stale_generation(self):
        self.assertTrue(self.deck.begin_track(41))
        packed = {
            "_overview_heights": b"\x40\x80",
            "_overview_rgb": b"\x0e\x00\x00\x00\x07\x00",
            "sample_rate": 150.0,
            "beats": [[1, 0, 120.0]],
        }
        self.assertTrue(self.deck.set_analysis(packed, 41))
        self.deck.set_audio_detail(
            {"rate": 6144.0, "heights": b"\x20\x80\xff"}, 41)
        self.deck.set_cues([{
            "kind": "hot", "slot": 0, "position_ms": 100,
        }])
        self.assertEqual(self.deck.diagnostic_analysis_shape(), (2, 150.0))
        self.assertEqual(self.deck.diagnostic_cue_marker_count(), 1)

        self.assertTrue(self.deck.begin_track(42))
        self.assertEqual(self.deck.diagnostic_analysis_shape(), (0, 0.0))
        self.assertEqual(self.deck.diagnostic_detail_shape(), (0, 0.0))
        self.assertEqual(self.deck.diagnostic_cue_marker_count(), 0)
        self.assertFalse(self.deck.set_analysis(packed, 41))
        self.assertEqual(self.deck.diagnostic_analysis_shape(), (0, 0.0))
        self.assertTrue(self.deck.set_analysis(packed, 42))

    def _capture_zoom_guide_frame(self, zoom, name, *, offset=50.25, crop_width=512):
        import numpy as np

        self.deck.set_zoom(zoom)
        self.deck.set_visual_position(20000-offset*1000/zoom, True)
        QTest.qWait(20)
        self.deck.diagnostic_begin_frame_trace(4, crop_width, include_overview=True)
        self.deck.request_display()
        self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
            'presentation_completed_frames'] == 4)
        self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
            'gpu_completed_frames'] == 4)
        output = Path(self.temp.name)/f'{self._testMethodName}-{name}'
        self.deck.diagnostic_finish_frame_trace(output)
        metadata = json.loads((output/'manifest.json').read_text())
        with (output/'frames.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        actual = [i for i,row in enumerate(rows) if float(row['actual_presented_time']) > 0]
        self.assertTrue(actual, 'no actual positive presentation in bounded trace')
        index = actual[-1]
        row = rows[index]
        frames = np.frombuffer((output/'frames.bgra').read_bytes(), dtype='u1').reshape(
            len(rows), metadata['crop_height_pixels'], metadata['crop_width_pixels'], 4)
        return frames[index], row

    def test_wide_grid_guides_keep_only_edge_ticks_and_restore_full_strokes_at_seventh_zoom(self):
        """Real Metal guide pixels on a blank synthetic, source-free surface."""
        import numpy as np

        self.host.resize(800, 166)
        self.app.processEvents()
        generation = 705
        self.assertTrue(self.deck.begin_track(generation))
        self.assertTrue(self.deck.set_analysis(dict(
            _overview_heights=bytes(6000), _overview_rgb=bytes(18000),
            sample_rate=150.), generation))
        background = np.array([18, 14, 13])
        def linear(value):
            return np.where(value <= .04045, value/12.92, ((value+.055)/1.055)**2.4)

        zooms = (24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500)
        wide_widths={1:[],2:[]}
        wide_lengths={1:[],2:[]}
        for beat in (2, 1):
            self.assertTrue(self.deck.set_grid([[beat, 20000, 120]], generation))
            for zoom in zooms:
                with self.subTest(beat=beat, zoom=zoom):
                    focus = max(0., min(1., (zoom-128)/128))
                    contrast = focus*focus*(3-2*focus)
                    ink = np.array(([88,55,255] if beat==1 else [255,255,255])
                                   if zoom<=128 else [255,255,255])
                    frame, row = self._capture_zoom_guide_frame(zoom, f'guide-{beat}-{zoom}')
                    scale = float(row['drawable_scale'])
                    center = frame.shape[1]/2 + 50.25*scale
                    x0, x1 = int(center-6*scale), int(center+6*scale)+1
                    # Wide views have only white edge ticks; inward markers
                    # return at close zoom with the guide-width focus.
                    points = (50.,164.) if zoom <= 128 else (65.,145.)
                    widths = []
                    for point in points:
                        pixels = frame[round(point*scale), x0:x1, :3].astype(float)/255
                        channel = int(np.argmax(np.abs(ink-background)))
                        coverage = np.clip((linear(pixels[:, channel])-linear(background[channel]/255))
                            /(linear(ink[channel]/255)-linear(background[channel]/255)), 0, 1)
                        # Interior opacity retains the accepted independent
                        # downbeat/ordinary contrast curve.
                        base_opacity = .92 if beat == 1 else .88
                        opacity = 1. if zoom <= 128 else base_opacity+(1-base_opacity)*contrast
                        coverage /= opacity
                        total = float(coverage.sum())
                        self.assertGreater(total, 0)
                        measured = float(np.dot(np.arange(x0,x1)+.5, coverage)/total)
                        self.assertAlmostEqual(measured, center, delta=.08*scale)
                        widths.append(total/scale)
                        if zoom <= 128:
                            expected_linear = linear(background/255) + coverage[:,None]*(
                                linear(ink/255)-linear(background/255))
                            expected_color = np.where(expected_linear <= .0031308,
                                expected_linear*12.92, 1.055*expected_linear**(1/2.4)-.055)
                            self.assertLessEqual(float(np.abs((pixels-expected_color)*255).max()), 2)
                        else:
                            core = pixels[coverage > .99]*255
                            self.assertGreater(len(core), 0)
                            expected_linear = linear(background/255)+opacity*(
                                linear(ink/255)-linear(background/255))
                            expected_core = np.where(expected_linear <= .0031308,
                                expected_linear*12.92,1.055*expected_linear**(1/2.4)-.055)*255
                            self.assertLessEqual(float(np.abs(core-expected_core).max()), 2)
                    if len(widths) > 1:
                        self.assertAlmostEqual(widths[0], widths[1], delta=.04)
                    expected_marker=[87,56,255] if beat==1 else [148,132,125]
                    width_focus=max(0.,min(1.,(zoom-64)/320))
                    width_focus=width_focus*width_focus*(3-2*width_focus)
                    factor=(.55+.45*contrast) if beat==1 else (.5+.5*width_focus)
                    # Actual top and bottom marker extents/area scale with
                    # guide focus; wide views contain no colored triangles.
                    for low,high,base,top in ((47.,55.,49.,True),(160.,166.,166.,False)):
                        triangle=frame[round(low*scale):round(high*scale),x0:x1,:3]
                        mask=np.max(np.abs(triangle.astype(int)-expected_marker),axis=2)<=1
                        if zoom <=128:
                            # Colored tick cores keep guide width. A triangle
                            # would paint these otherwise empty outer flanks.
                            for x in (round(center-3*scale),round(center+3*scale)):
                                np.testing.assert_array_equal(
                                    frame[round((49. if top else low)*scale):round(high*scale),x,:3],
                                    np.broadcast_to(background,(round(high*scale)-round((49. if top else low)*scale),3)))
                            continue
                        ys,xs=np.where(mask)
                        self.assertGreater(len(xs),0)
                        if top:
                            self.assertEqual(int(ys.min())+round(low*scale),round(base*scale))
                        else:
                            self.assertEqual(int(ys.max())+round(low*scale),frame.shape[0]-1)
                        self.assertAlmostEqual((int(ys.max())-int(ys.min())+1)/scale,5*factor,delta=.5)
                        self.assertAlmostEqual((int(xs.max())-int(xs.min())+1)/scale,8*factor-.8/scale,delta=.5)
                        self.assertAlmostEqual(len(xs)/(scale*scale),20*factor*factor,delta=1.)
                        self.assertAlmostEqual(float(np.mean(xs+x0+.5)),center,delta=.15*scale)
                    tick_focus=max(0.,min(1.,(zoom-24)/104))
                    tick_focus=tick_focus*tick_focus*(3-2*tick_focus)
                    if widths:
                        expected_width=(1.1+.3*tick_focus if beat==1 else .9+.25*tick_focus) if zoom<=128 else (
                            1.1+.9*contrast if beat==1 else .9*(1+width_focus))
                        self.assertAlmostEqual(widths[0],expected_width,delta=.04)
                    if zoom<=128:
                        # Integrate the actual center-column alpha at both
                        # edges. The accepted half-point smoothstep tip has
                        # quarter-point equivalent ink loss from its endpoint.
                        channel=int(np.argmax(np.abs(ink-background)))
                        lengths=[]
                        for lo,hi in ((49.,58.),(157.,166.)):
                            pixels=frame[round(lo*scale):round(hi*scale),int(center),channel].astype(float)/255
                            coverage=np.clip((linear(pixels)-linear(background[channel]/255))
                                /(linear(ink[channel]/255)-linear(background[channel]/255)),0,1)
                            lengths.append(float(coverage.sum()/scale))
                        base_length=4. if beat==1 else 3.
                        distance=(np.arange(round(9*scale))+.5)/scale
                        tip=np.clip((distance-3*tick_focus-(base_length-.5))/.5,0,1)
                        expected_coverage=1-tip*tip*(3-2*tip)
                        expected_length=float(expected_coverage.sum()/scale)
                        for length in lengths:self.assertAlmostEqual(length,expected_length,delta=.04)
                        self.assertAlmostEqual(lengths[0],lengths[1],delta=.01)
                        np.testing.assert_array_equal(frame[round(49*scale)-1,x0:x1,:3],
                            np.broadcast_to([53,44,40],(x1-x0,3)))
                        wide_widths[beat].append(widths[0])
                        wide_lengths[beat].append(lengths[0])
                    for point in (58, 65, 100, 145, 157):
                        sample = frame[round(point*scale), x0:x1, :3]
                        if zoom <= 128:
                            np.testing.assert_array_equal(sample,
                                np.broadcast_to(background, sample.shape))
                        else:
                            self.assertGreater(int(np.abs(sample.astype(int)-background).max()), 10)

        for beat in (1,2):
            self.assertTrue(all(a<=b+.01 for a,b in zip(wide_widths[beat],wide_widths[beat][1:])))
            self.assertTrue(all(a<=b+.01 for a,b in zip(wide_lengths[beat],wide_lengths[beat][1:])))
            self.assertGreater(wide_widths[beat][-1]-wide_widths[beat][0],.2)
            self.assertAlmostEqual(wide_lengths[beat][-1]-wide_lengths[beat][0],3.,delta=.04)

    def test_close_grid_casing_separates_both_guide_cores_from_bright_waveform(self):
        import numpy as np

        self.host.resize(800, 166)
        self.app.processEvents()
        self.assertTrue(self.deck.begin_track(707))
        overview = dict(_overview_heights=bytes(6000),
            _overview_rgb=bytes(18000), sample_rate=150.)
        detail = dict(_blue_detail=bytes([31])*6000,
            _rgb_detail=bytes.fromhex('ffff')*6000,
            _detail_bands=bytes([60,45,30])*6000,
            _audio_detail=dict(rate=1000.,base_count=40000,
                mip_divisors=[1],mip_counts=[40000],
                range_min_mips=[np.full(40000,-32767,dtype='<i2').tobytes()],
                range_max_mips=[np.full(40000,32767,dtype='<i2').tobytes()],
                encoding='song-anchored-extrema-i16le-v1'))
        self.assertEqual(self.deck.set_complete_analysis(overview, detail, 707), (True, True))
        self.deck.set_waveform_mode('RGB')
        for beat in (2,1):
            with self.subTest(beat=beat):
                self.assertTrue(self.deck.set_grid([[beat,20000,120]],707))
                frame, row = self._capture_zoom_guide_frame(1500,f'bright-{beat}')
                scale = float(row['drawable_scale'])
                center = frame.shape[1]/2 + 50.25*scale
                y = round(95*scale)
                # Prove this is a bright waveform intersection, rather than
                # another dark-background line test that cannot expose it.
                for side in (-1,1):
                    outside = frame[y,round(center+side*5*scale),:3]
                    self.assertGreater(int(outside.min()),220)
                    inner_half = 1. if beat == 1 else .9
                    bounds = (center+side*inner_half*scale,
                              center+side*(inner_half+.5)*scale)
                    # Include every pixel whose footprint meets the rim,
                    # including fractional core/outer-boundary coverage.
                    lo = math.floor(min(bounds)-.5)
                    hi = math.ceil(max(bounds)+.5)
                    casing = frame[y,lo:hi+1,:3]
                    self.assertGreater(len(casing),0)
                    self.assertLess(int(np.min(casing.max(axis=1))),220)
                np.testing.assert_allclose(frame[y,int(center),:3],[255,255,255],atol=1,rtol=0)
                pixels = frame[y,round(center-4*scale):round(center+4*scale),:3].astype(float)/255
                linear = np.where(pixels <= .04045,pixels/12.92,((pixels+.055)/1.055)**2.4)
                rim = np.array([8.,6.,5.])/255
                rim_linear = np.where(rim <= .04045,rim/12.92,((rim+.055)/1.055)**2.4)
                # On a white waveform a white core contributes no darkness;
                # the integrated dark area is the two0.5pt casing strips.
                rim_coverage = np.clip((1-linear)/(1-rim_linear),0,1).mean(axis=1)
                self.assertAlmostEqual(float(rim_coverage.sum()/scale),1.,delta=.04)

    def test_hot_cue_stems_widen_without_grid_ticks_or_changes_to_flags_and_mini(self):
        import numpy as np

        self.host.resize(800, 166)
        self.app.processEvents()
        self.assertTrue(self.deck.begin_track(706))
        self.assertTrue(self.deck.set_analysis(dict(
            _overview_heights=bytes(6000), _overview_rgb=bytes(18000),
            sample_rate=150.), 706))
        cues = [dict(kind='hot', slot=0, position_ms=20000),
                dict(kind='hot', slot=1, position_ms=25000),
                dict(kind='memory', slot=0, position_ms=19900)]
        self.deck.set_cues(cues)
        self.deck.set_session_cue(19800)
        red = np.array([111, 55, 255])
        background = np.array([18, 14, 13])
        reference_flag = reference_mini = None
        hot_cues=[cue for cue in cues if cue["kind"]=="hot"]

        def linear(value):
            return np.where(value <= .04045, value/12.92, ((value+.055)/1.055)**2.4)

        def smooth(value):
            value=max(0.,min(1.,value))
            return value*value*(3-2*value)

        def depth(zoom,beat):
            if zoom<=128:
                return (4. if beat==1 else 3.)+3*smooth((zoom-24.)/104.)
            factor=(.55+.45*smooth((zoom-128.)/128.) if beat==1
                    else .5+.5*smooth((zoom-64.)/320.))
            return 5*factor

        def bottom_priority(combined,grid,plain,zoom,beat,center,scale,*,aligned,marker_center):
            top=math.floor((166-depth(zoom,beat)-1)*scale)
            left,right=int(center-7*scale),int(center+7*scale)+1
            original=grid[top:,left:right,:3]
            if zoom<=128:
                # Derive the positive analytic tick footprint independently
                # of the trace's diagnostic Gray-code strip underneath it.
                width=(1.1+.3*smooth((zoom-24.)/104.) if beat==1
                       else .9+.25*smooth((zoom-24.)/104.))
                xs=np.arange(left,right)+.5
                ys=np.arange(top,combined.shape[0])+.5
                covered=(np.abs(xs-marker_center)[None,:]<width*scale/2+.5) & (
                    ((combined.shape[0]-ys)/scale)[:,None]<depth(zoom,beat))
            else:
                marker=np.array([87,56,255] if beat==1 else [148,132,125])
                covered=np.max(np.abs(original.astype(int)-marker),axis=2)<=1
            self.assertTrue(np.any(covered),'grid-only bottom marker footprint missing')
            np.testing.assert_array_equal(combined[top:,left:right,:3][covered],original[covered])
            untouched=~covered
            if not aligned:
                # A separate nearby guide retains its own white core/rim;
                # only untouched background can equal a cue-only surface.
                untouched &= np.all(original==background,axis=2)
            self.assertTrue(np.any(untouched))
            # Use the actual cue-only bottom surface: native frame traces
            # include a diagnostic Gray-code strip beneath the cue layer.
            expected=plain[top:,left:right,:3]
            np.testing.assert_array_equal(combined[top:,left:right,:3][untouched],expected[untouched])

        for zoom in (24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500):
            for offset in (60., 60.25, 60.5, 60.75):
                with self.subTest(zoom=zoom, offset=offset):
                    self.deck.set_cues(cues)
                    self.deck.set_session_cue(19800)
                    self.assertTrue(self.deck.set_grid([], 706))
                    frame, row = self._capture_zoom_guide_frame(
                        zoom, f'cue-{zoom}-{offset}', offset=offset, crop_width=16384)
                    scale = float(row['drawable_scale'])
                    center = frame.shape[1]/2 + offset*scale
                    x0, x1 = int(center-6*scale), int(center+6*scale)+1
                    self.deck.set_cues(hot_cues)
                    self.deck.set_session_cue(None)
                    cue_plain,_row=self._capture_zoom_guide_frame(
                        zoom,f'bottom-cue-only-{zoom}-{offset}',offset=offset,crop_width=16384)
                    for beat in (1,2):
                        self.deck.set_cues([])
                        self.deck.set_session_cue(None)
                        self.assertTrue(self.deck.set_grid([[beat,20000,120]],706))
                        grid,_row=self._capture_zoom_guide_frame(
                            zoom,f'bottom-grid-{beat}-{zoom}-{offset}',offset=offset,crop_width=16384)
                        self.deck.set_cues(hot_cues)
                        combined,_row=self._capture_zoom_guide_frame(
                            zoom,f'overlap-{beat}-{zoom}-{offset}',offset=offset,crop_width=16384)
                        # The middle still equals the cue alone, including
                        # partial edge coverage. Bottom markers independently
                        # retain priority over the newly shortened cue stem.
                        np.testing.assert_array_equal(
                            combined[round(70*scale):round(150*scale),x0:x1,:3],
                            frame[round(70*scale):round(150*scale),x0:x1,:3])
                        bottom_priority(combined,grid,cue_plain,zoom,beat,center,scale,aligned=True,marker_center=center)
                    focus = max(0.,min(1.,(zoom-128.)/128.))
                    focus = focus*focus*(3-2*focus)
                    expected_width = 1.1+.9*focus
                    for point in (70, 95, 120, 145):
                        pixels = frame[round(point*scale),x0:x1,:3].astype(float)/255
                        # Use the strongest cue/background channel so an
                        # encoded dark-channel rounding error is not amplified.
                        coverage = np.clip((linear(pixels[:,2])-linear(background[2]/255))
                            /(linear(red[2]/255)-linear(background[2]/255)),0,1)
                        total = float(coverage.sum())
                        self.assertGreater(total,0,'hot cue acquired the grid tick-only policy')
                        self.assertAlmostEqual(total/scale,expected_width,delta=.04)
                        centroid = float(np.dot(np.arange(x0,x1)+.5,coverage)/total)
                        self.assertAlmostEqual(centroid,center,delta=.08*scale)
                        expected_linear = linear(background/255)+coverage[:,None]*(
                            linear(red/255)-linear(background/255))
                        expected_color = np.where(expected_linear<=.0031308,
                            expected_linear*12.92,1.055*expected_linear**(1/2.4)-.055)*255
                        self.assertLessEqual(float(np.abs(pixels*255-expected_color).max()),2)
                    if offset == 60.:
                        flag = frame[round(49*scale):round(66*scale),
                            round(center-12*scale):round(center+12*scale),:3]
                        mini = frame[:round(29*scale),round(489*scale):round(511*scale),:3]
                        self.assertGreater(int(np.max(flag)),200)
                        self.assertGreater(int(np.max(mini)),150)
                        if reference_flag is None:
                            reference_flag,reference_mini=flag.copy(),mini.copy()
                        else:
                            np.testing.assert_array_equal(flag,reference_flag)
                            np.testing.assert_array_equal(mini,reference_mini)
                    # Memory/session remain arrows only, never new stems.
                    for delta in (.1,.2):
                        arrow_x=round(center-delta*zoom*scale)
                        np.testing.assert_array_equal(frame[round(95*scale),arrow_x,:3],background)
            self.deck.set_cues(hot_cues)
            self.deck.set_session_cue(None)
            self.assertTrue(self.deck.set_grid([],706))
            near_plain,_row=self._capture_zoom_guide_frame(
                zoom,f'near-bottom-plain-{zoom}',offset=60.25,crop_width=16384)
            for beat in (1,2):
                with self.subTest(zoom=zoom,beat=beat,nearby=True):
                    shift=max(1,round(750/zoom))
                    self.deck.set_cues([])
                    self.deck.set_session_cue(None)
                    self.assertTrue(self.deck.set_grid([[beat,20000+shift,120]],706))
                    grid,row=self._capture_zoom_guide_frame(
                        zoom,f'near-bottom-grid-{beat}-{zoom}',offset=60.25,crop_width=16384)
                    scale=float(row['drawable_scale'])
                    center=grid.shape[1]/2+60.25*scale
                    self.deck.set_cues(hot_cues)
                    combined,_row=self._capture_zoom_guide_frame(
                        zoom,f'near-bottom-cue-{beat}-{zoom}',offset=60.25,crop_width=16384)
                    bottom_priority(combined,grid,near_plain,zoom,beat,center,scale,aligned=False,
                                    marker_center=center+shift*zoom*scale/1000)
                    if zoom==184 and beat==1 and scale==2:
                        # The original GPU-quantized edge painted this pixel
                        # red while its continuous cue mask left it pink.
                        # Shared continuous ownership puts it outside the
                        # canonical triangle, with the cue still unbroken.
                        x=int(center)
                        y=326
                        self.assertGreater(int(np.max(np.abs(
                            grid[y,x,:3].astype(int)-np.array([87,56,255])))),1)
                        np.testing.assert_array_equal(combined[y,x,:3],near_plain[y,x,:3])
        self.deck.set_cues(hot_cues)
        self.deck.set_session_cue(None)
        self.assertTrue(self.deck.set_grid([],706))
        plain,row=self._capture_zoom_guide_frame(1500,'cue-neighbor-plain',offset=60.25,crop_width=16384)
        scale=float(row['drawable_scale'])
        center=plain.shape[1]/2+60.25*scale
        np.testing.assert_allclose(plain[-1,int(center),:3],red,atol=1,rtol=0)
        self.assertTrue(self.deck.set_grid([[1,21000,120]],706))
        far,_row=self._capture_zoom_guide_frame(1500,'cue-far-guide',offset=60.25,crop_width=16384)
        roi=(slice(round(70*scale),None),slice(int(center-6*scale),int(center+6*scale)+1))
        np.testing.assert_array_equal(plain[roi],far[roi])
        self.assertTrue(self.deck.set_grid([[1,20001,120]],706))
        nearby,_row=self._capture_zoom_guide_frame(1500,'cue-neighbor-guide',offset=60.25,crop_width=16384)
        middle=(slice(round(70*scale),round(150*scale)),roi[1])
        self.assertTrue(np.any(plain[middle]!=nearby[middle]),'distinct1ms guide was suppressed')
        self.deck.set_cues([])
        self.assertTrue(self.deck.set_grid([[1,20000,120]],706))
        restored,_row=self._capture_zoom_guide_frame(1500,'cue-removed-guide',offset=60.25,crop_width=16384)
        np.testing.assert_array_equal(restored[round(100*scale),int(center),:3],[255,255,255])

    def test_grid_only_update_preserves_audio_wave_cues_and_native_partial_bar_numbering(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.begin_track(41)
        self.assertTrue(self.deck.set_analysis({
            '_overview_heights': b'\x40' * 300, '_overview_rgb': b'\x0e\0\0' * 300,
            'sample_rate': 150.0, 'beats': [[1, 0, 90.0]]}, 41))
        self.deck.set_cues([dict(kind='hot', slot=0, position_ms=500)])
        self.deck.setPosition(500)
        self._wait_until(lambda: self.deck.position() == 500)
        shape = self.deck.diagnostic_analysis_shape(), self.deck.diagnostic_detail_shape()
        duration = self.deck.duration()
        beats = [[(i + 1) % 4 + 1, 9 + i * 2000 // 3, 90.0] for i in range(20)]
        self.assertTrue(self.deck.set_grid(beats, 41))
        self.assertEqual(self.deck.diagnostic_grid_position(9), (0, 2))
        self.assertEqual(self.deck.diagnostic_grid_position(2009), (1, 1))
        self.assertEqual(self.deck.diagnostic_grid_position(10009), (4, 1))
        self.assertFalse(self.deck.set_grid([[1, 0, 120.0]], 40))
        self.assertEqual(self.deck.diagnostic_grid_position(10009), (4, 1))
        self.assertEqual((self.deck.diagnostic_analysis_shape(), self.deck.diagnostic_detail_shape()), shape)
        self.assertEqual(self.deck.diagnostic_cue_marker_count(), 1)
        self.assertEqual((self.deck.position(), self.deck.duration()), (500, duration))
        self.assertNotEqual(self.deck.playbackState(), PlaybackState.PLAYING)
        # A late compact overview/full upload belongs to the same source
        # generation, but must not replace a newer user grid or cue identity.
        self.assertTrue(self.deck.set_analysis({
            '_overview_heights': b'\x40' * 300, '_overview_rgb': b'\x0e\0\0' * 300,
            'sample_rate': 150.0, 'beats': [[1, 0, 120.0]],
            'cues': [dict(kind='hot', slot=0, position_ms=500)]}, 41))
        self.assertEqual(self.deck.diagnostic_grid_position(10009), (4, 1))
        self.assertEqual(self.deck.diagnostic_cue_marker_count(), 1)
        self.deck.play()
        self._wait_until(lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        start = self.deck.position()
        for offset in range(12):
            shifted = [[r[0], r[1] + offset, r[2]] for r in beats]
            self.assertTrue(self.deck.set_grid(shifted, 41))
            QTest.qWait(8)
        self.assertEqual(self.deck.playbackState(), PlaybackState.PLAYING)
        self.assertGreater(self.deck.position(), start + 40)
        self.assertEqual(self.deck.duration(), duration)
        self.assertEqual(self.deck.diagnostic_cue_marker_count(), 1)
        self.assertTrue(self.deck.set_grid(beats, 41, pinned=False))
        self.assertTrue(self.deck.set_analysis({
            '_overview_heights': b'\x40', '_overview_rgb': b'\x0e\0\0',
            'sample_rate': 150.0, 'beats': [[1, 0, 120.0]]}, 41))
        self.assertEqual(self.deck.diagnostic_grid_position(10009), (1, 1))
        self.deck.begin_track(42)
        self.assertTrue(self.deck.set_analysis({
            '_overview_heights': b'\x40', '_overview_rgb': b'\x0e\0\0',
            'sample_rate': 150.0, 'beats': [[1, 0, 120.0]]}, 42))
        self.assertEqual(self.deck.diagnostic_grid_position(10009), (1, 1))

    def test_memory_countdown_uses_fractional_grid_positions_and_has_no_phantom_next_cue(self):
        self.addCleanup(self.deck.set_beat_count_mode, 0)
        from soundbox.beat_count import countdown
        self.deck.begin_track(61)
        times = [100,600,1000,1500,1900,2400,2800,3300,3700,4200]
        self.assertTrue(self.deck.set_grid([[i%4+1,t,120] for i,t in enumerate(times)],61))
        self.deck.set_cues([dict(kind='hot',slot=0,position_ms=650),
                            dict(kind='memory',slot=0,position_ms=1150),
                            dict(kind='memory',slot=1,position_ms=3700)])
        for mode in (1,2):
            self.deck.set_beat_count_mode(mode)
            for position in (99,100,599,600,950,1000,1149,1150,1600,3699,3700,4201):
                expected = countdown(times,[1150,3700],position)
                observed = self.deck.diagnostic_grid_position(position)
                self.assertEqual(observed, None if expected is None else
                                 (expected,255) if mode==2 else (expected//4,expected%4))
        self.deck.set_beat_count_mode(0)
        self.assertEqual(self.deck.diagnostic_grid_position(600),(1,2))
        self.deck.begin_track(62)
        self.assertTrue(self.deck.set_grid([[i%4+1,t,120] for i,t in enumerate(times)],62))
        self.deck.set_beat_count_mode(2)
        self.assertIsNone(self.deck.diagnostic_grid_position(600))

    def test_late_color_stream_upload_cannot_replace_new_track(self):
        detail = {"_blue_detail": bytes([31]) * 150,
                  "_rgb_detail": bytes.fromhex("e47c") * 150,
                  "_detail_bands": bytes([30, 40, 50]) * 150}
        self.deck.begin_track(41)
        self.assertTrue(self.deck._set_waveform_streams(detail, 150, generation=41))
        self.deck.begin_track(42)
        self.assertFalse(self.deck._set_waveform_streams(detail, 150, generation=41))
        self.assertEqual(self.deck.diagnostic_analysis_shape(), (0, 0.0))
        self.assertTrue(self.deck._set_waveform_streams(detail, 150, generation=42))
        self.assertEqual(self.deck.diagnostic_analysis_shape(), (150, 150.0))

    def test_native_detail_delivery_never_builds_unused_qt_envelope(self):
        from desktop.player import PlayerBar
        from soundbox import track_analysis as ta
        from soundbox.waveform_detail import DETAIL_DIVISORS
        pb = PlayerBar()
        pb.audio.setVolume(0.0)
        try:
            self.assertTrue(pb.wave._native_rendering)
            pb._src_path = str(self.audio)
            pb._track_id = "rapid-cache"
            minimum = struct.pack("<h", -18000) * 240000
            maximum = struct.pack("<h", 21000) * 240000
            sections, count = ta._range_mip_sections(minimum, maximum, DETAIL_DIVISORS)
            detail = {"rate": 1000, "base_count": count, "encoding": ta.RANGE_MIP_ENCODING,
                      "mip_divisors": list(DETAIL_DIVISORS),
                      "mip_counts": [(count + d - 1) // d for d in DETAIL_DIVISORS],
                      "range_min_mips": [sections[f"detail_minimum_d{d}"] for d in DETAIL_DIVISORS],
                      "range_max_mips": [sections[f"detail_maximum_d{d}"] for d in DETAIL_DIVISORS]}
            for generation in range(1, 5):
                pb._analysis_generation = generation
                pb.player.begin_track(generation)
                pb.player.set_audio_detail(detail, generation)
                # Production delivery runs on the UI thread. This asserts the
                # absence of O(track duration) Qt work, without a timing flake.
                with mock.patch("desktop.waveform_view.array", side_effect=AssertionError("unused Qt envelope")):
                    pb._on_analysis_detail(str(self.audio), "", generation,
                                           {"_audio_detail": detail, "_native_uploaded": True})
                self.assertEqual(pb.player.diagnostic_detail_shape(), (240000, 1000.0))
                self.assertFalse(pb.wave._audio_detail)
        finally:
            pb.shutdown()
            pb.close()

    def test_fresh_analysis_promotes_one_full_resolution_surface(self):
        self.deck.set_analysis({
            "heights": [0.1, 0.2, 0.3],
            "colors": [[1, 2, 3], [4, 5, 6], [7, 8, 9]],
            "sample_rate": 150.0,
            "columns": [[0.3, [7, 8, 9]], [0.2, [4, 5, 6]]],
        })
        self.assertEqual(self.deck.diagnostic_analysis_shape(), (3, 150.0))
        self.assertEqual(self.deck.diagnostic_detail_shape(), (3, 150.0))

    def test_audio_detail_upgrades_resolution_without_replacing_rgb_surface(self):
        self.deck.set_analysis({
            "heights": [0.1, 0.2, 0.3],
            "colors": [[1, 2, 3], [4, 5, 6], [7, 8, 9]],
            "sample_rate": 150.0,
            "columns": [[0.3, [7, 8, 9]], [0.2, [4, 5, 6]]],
            "_audio_detail": {
                "rate": 1536.0,
                "heights": bytes([10, 80, 160, 255, 120, 20]),
            },
        })
        self.assertEqual(self.deck.diagnostic_analysis_shape(), (3, 150.0))
        self.assertEqual(self.deck.diagnostic_detail_shape(), (6, 1536.0))
        self.assertAlmostEqual(self.deck.diagnostic_detail_peak(), 1.0)
        # The scrolling waveform uses this peak-preserving pyramid at every
        # zoom; PWV7 is now only a fallback while the additive cache is absent.
        self.assertEqual(self.deck.diagnostic_audio_detail_mip_count(), 6)
        # Six finest cells produce 16 original 8-byte mip rows. The shared
        # allocation appends two 8-byte nodes for its single range-index leaf.
        self.assertEqual(
            self.deck.diagnostic_audio_detail_buffer_bytes(), (16 + 2) * 8)
        for zoom in (
                24.0, 32.0, 48.0, 64.0, 92.0, 128.0, 184.0,
                256.0, 384.0, 576.0, 864.0, 1152.0, 1500.0):
            self.assertEqual(self.deck.set_zoom(zoom), zoom)
            self.assertEqual(self.deck.diagnostic_audio_detail_mip_count(), 6)

    def test_complete_analysis_commits_overview_and_ultra_as_one_surface(self):
        overview = {
            "_overview_heights": bytes([20, 80, 160, 220]),
            "_overview_rgb": bytes(
                [14, 0, 0, 12, 2, 0, 2, 7, 1, 0, 2, 7]),
            "sample_rate": 150.0,
            "beats": [[1, 0, 120.0]],
        }
        detail = {
            "rate": 6144.0,
            "heights": bytes([10, 40, 90, 180, 255, 100]),
        }

        overview_ok, detail_ok = self.deck.set_complete_analysis(
            overview, detail)

        self.assertTrue(overview_ok)
        self.assertTrue(detail_ok)
        self.assertEqual(self.deck.diagnostic_analysis_shape(), (4, 150.0))
        self.assertEqual(self.deck.diagnostic_detail_shape(), (6, 6144.0))

    def test_nested_waveform_group_reveals_only_the_completed_surface(self):
        import numpy as np

        self.host.resize(800, 166)
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.begin_track(200)
        self.deck.set_waveform_mode('RGB')
        self.deck.set_zoom(92)
        self.deck.set_visual_position(1000, True)
        overview = {'_overview_heights': bytes([240]) * 300,
                    '_overview_rgb': bytes([14, 0, 0]) * 300, 'sample_rate': 150.0}
        detail = {'_blue_detail': bytes([255]) * 300,
                  '_rgb_detail': bytes.fromhex('e07c') * 300,
                  '_detail_bands': bytes([60, 45, 30]) * 300,
                  '_audio_detail': {'rate': 1000.0, 'base_count': 2000,
                      'mip_divisors': [1], 'mip_counts': [2000],
                      'range_min_mips': [struct.pack('<2000h', *([-8000] * 2000))],
                      'range_max_mips': [struct.pack('<2000h', *([8000] * 2000))],
                      'encoding': 'song-anchored-extrema-i16le-v1'}}
        self.deck._lib.sb_deck_begin_waveform_update(self.deck._handle)
        self.deck._lib.sb_deck_begin_waveform_update(self.deck._handle)
        try:
            # The compact silhouette is intentionally much taller than detail.
            self.assertTrue(self.deck.set_overview(overview, 200))
            QTest.qWait(50)  # retire any frame snapshotted before the outer group
            self.deck.diagnostic_begin_frame_trace(1, 64)
            self.deck.request_display()
            QTest.qWait(100)
            self.assertEqual(self.deck.diagnostic_frame_trace_status()['gpu_completed_frames'], 0)
            self.assertEqual(self.deck.set_complete_analysis(overview, detail, 200), (True, True))
        finally:
            self.deck._lib.sb_deck_end_waveform_update(self.deck._handle)
            # The remaining outer group must still suppress the completed
            # child's wake, without consuming the final static repaint.
            self.deck.request_display()
            QTest.qWait(100)
            held = self.deck.diagnostic_frame_trace_status()['gpu_completed_frames']
            self.deck._lib.sb_deck_end_waveform_update(self.deck._handle)
        self.assertEqual(held, 0)
        self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()['presentation_completed_frames'] == 1)
        def finish(name):
            output = Path(self.temp.name) / name
            self.deck.diagnostic_finish_frame_trace(output)
            info = json.loads((output / 'manifest.json').read_text())
            return np.frombuffer((output / 'frames.bgra').read_bytes(), dtype='u1').reshape(
                info['crop_height_pixels'], 64, 4)[30:-30, 16:48, :3].copy()
        first = finish('group-first')
        self.deck.diagnostic_begin_frame_trace(1, 64)
        self.deck.request_display()
        self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()['presentation_completed_frames'] == 1)
        np.testing.assert_array_equal(first, finish('group-static'))

    def test_first_complete_waveform_draw_has_mini_cues_before_decoder_duration(self):
        import numpy as np

        self.host.resize(800, 166)
        self.app.processEvents()
        self.assertTrue(self.deck.begin_track(401))
        self.deck.set_waveform_mode('RGB')
        overview = {'_overview_heights': bytes([200]) * 600,
                    '_overview_rgb': bytes([0, 7, 0]) * 600,
                    'sample_rate': 150.0}
        detail = {'_blue_detail': bytes([31]) * 600,
                  '_rgb_detail': bytes.fromhex('0384') * 600,
                  '_detail_bands': bytes([30, 40, 50]) * 600,
                  '_audio_detail': {'rate': 1000.0, 'base_count': 4000,
                      'mip_divisors': [1], 'mip_counts': [4000],
                      'range_min_mips': [struct.pack('<4000h', *([-8000] * 4000))],
                      'range_max_mips': [struct.pack('<4000h', *([8000] * 4000))],
                      'encoding': 'song-anchored-extrema-i16le-v1'}}
        cues = [dict(kind='hot', slot=1, position_ms=1000),
                dict(kind='memory', slot=0, position_ms=3000)]

        def first_frame(generation, name):
            self.deck._lib.sb_deck_begin_waveform_update(self.deck._handle)
            try:
                # Retire any draw snapshotted before this presentation group.
                QTest.qWait(50)
                self.assertEqual(self.deck.set_complete_analysis(
                    overview, detail, generation), (True, True))
                self.deck.diagnostic_begin_frame_trace(
                    1, 16384, include_overview=True)
                self.assertEqual(self.deck.diagnostic_frame_trace_status()[
                    'submitted_frames'], 0)
            finally:
                self.deck._lib.sb_deck_end_waveform_update(self.deck._handle)
            self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
                'presentation_completed_frames'] == 1)
            output = Path(self.temp.name) / name
            self.deck.diagnostic_finish_frame_trace(output)
            info = json.loads((output / 'manifest.json').read_text())
            with (output / 'frames.csv').open() as stream:
                records = list(csv.DictReader(stream))
            self.assertEqual(len(records), 1)
            record = records[0]
            self.assertEqual(int(record['sequence']), 0)
            self.assertEqual(int(record['generation']), generation)
            self.assertEqual(int(record['crop_origin_y']), 0)
            pixels = np.frombuffer((output / 'frames.bgra').read_bytes(), dtype='u1')
            return pixels.reshape(info['crop_height_pixels'],
                                  info['crop_width_pixels'], 4), record

        # Cue data arrives before any audio source has been opened. The paused
        # first complete waveform must already place both markers in its mini,
        # without inventing an audio duration or starting playback.
        self.deck.set_cues(cues)
        first, record = first_frame(401, 'mini-cues-first-complete')
        scale = float(record['drawable_scale'])
        width = int(record['texture_width'])
        crop_x = int(record['crop_origin_x'])
        hot_x = round(width / 4 + 5 * scale) - crop_x
        memory_x = round(width * 3 / 4) - crop_x
        hot = first[round(5 * scale), hot_x, :3].astype(int)
        memory = first[round(24 * scale), memory_x, :3].astype(int)
        self.assertGreater(hot[0], 150, hot)  # B identity: blue/cyan box interior
        self.assertGreater(hot[0] - hot[2], 40, hot)
        self.assertGreater(hot[1] - hot[2], 30, hot)
        self.assertGreater(memory[2], 210, memory)  # red Memory triangle interior
        self.assertGreater(memory[2] - memory[0], 60, memory)
        self.assertGreater(memory[2] - memory[1], 60, memory)
        self.deck.synchronize()
        self.assertEqual(self.deck._snapshot.duration_frames, 0)
        self.assertEqual(self.deck.duration(), 0)
        self.assertEqual(self.deck.position(), 0)
        self.assertNotEqual(self.deck.playbackState(), PlaybackState.PLAYING)

        # A new generation cannot inherit either old marker, even if its own
        # complete waveform arrives while the decoder is still unopened.
        self.assertTrue(self.deck.begin_track(402))
        cleared, _ = first_frame(402, 'mini-cues-next-generation')
        self.assertEqual(self.deck.diagnostic_cue_marker_count(), 0)
        for x, y in ((hot_x, round(5 * scale)), (memory_x, round(24 * scale))):
            self.assertFalse(np.array_equal(first[y, x, :3], cleared[y, x, :3]))
        self.deck.synchronize()
        self.assertEqual(self.deck._snapshot.duration_frames, 0)
        self.assertNotEqual(self.deck.playbackState(), PlaybackState.PLAYING)

    def test_blue_overview_empty_colour_fields_restore_detailed_blues_after_native_preview(self):
        import numpy as np

        self.host.resize(800, 166)
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.set_analysis({'heights': [.5] * 300, 'colors': [[255, 0, 0]] * 300,
                                'sample_rate': 150.0})
        self.assertTrue(self.deck._set_waveform_streams({
            '_blue_detail': bytes([31]) * 150 + bytes([95]) * 150,
            '_rgb_detail': bytes.fromhex('e07c') * 300,
            '_detail_bands': bytes([60, 45, 30]) * 300}, 150.0))
        self.deck.set_waveform_mode('BLUE')
        self.deck.set_visual_position(1000, True)

        def overview(name, preview):
            self.assertTrue(self.deck._set_blue_preview(preview))
            self.deck.diagnostic_begin_frame_trace(1, 256, include_overview=True)
            self.deck.request_display()
            self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
                'presentation_completed_frames'] == 1)
            output = Path(self.temp.name) / name
            self.deck.diagnostic_finish_frame_trace(output)
            frame = np.frombuffer((output / 'frames.bgra').read_bytes(), dtype='u1').reshape(-1, 256, 4)
            center = round(14 * self.host.devicePixelRatioF())
            return frame[center, [32, 224], :3].astype(int)

        fallback = overview('absent', b'')
        self.assertTrue(np.all(fallback[:, 0] - fallback[:, 2] > 100))
        self.assertGreater(fallback[1, 0] - fallback[0, 0], 60)
        native = overview('native', bytes([127, 128, 0, 80, 45, 12]) * 1200)
        self.assertTrue(np.all(native[:, 2] > 180))
        empty = overview('empty', bytes([127, 0, 0, 80, 45, 12]) * 1200)
        np.testing.assert_array_equal(empty, fallback)

    def test_progressive_overview_draws_both_halves_before_detail_arrives(self):
        import numpy as np

        self.host.resize(800, 166)
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        detail = {
            "_blue_detail": bytes([255]) * 300,
            "_rgb_detail": bytes.fromhex("e07c") * 300,
            "_detail_bands": bytes([100, 80, 60]) * 300,
            "_audio_detail": {
                "rate": 1000.0, "base_count": 2000,
                "mip_divisors": [1], "mip_counts": [2000],
                "range_min_mips": [struct.pack("<2000h", *([-16000] * 2000))],
                "range_max_mips": [struct.pack("<2000h", *([16000] * 2000))],
                "encoding": "song-anchored-extrema-i16le-v1",
            },
        }
        for generation, (encoding, mode) in enumerate(
                ((encoding, mode) for encoding in ("u8", "linear-u16le")
                 for mode in ("BLUE", "RGB", "3BAND")), start=100):
            with self.subTest(encoding=encoding, mode=mode):
                self.assertTrue(self.deck.begin_track(generation))
                self.deck.set_waveform_mode(mode)
                self.deck.set_zoom(92)
                overview = {
                    "_overview_heights": (bytes([160]) * 300 if encoding == "u8"
                                          else struct.pack("<300H", *([40000] * 300))),
                    "_overview_rgb": bytes([14, 0, 0]) * 300,
                    "_height_encoding": encoding,
                    "sample_rate": 150.0,
                }
                self.assertTrue(self.deck.set_overview(overview, generation))
                self.deck.set_visual_position(1000, True)
                for stage in ("overview", "complete"):
                    if stage == "complete":
                        self.assertEqual(self.deck.set_complete_analysis(
                            overview, detail, generation), (True, True))
                    self.deck.diagnostic_begin_frame_trace(1, 64)
                    self.deck.request_display()
                    self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
                        "gpu_completed_frames"] == 1)
                    self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
                        "presentation_completed_frames"] == 1)
                    output = Path(self.temp.name) / f"progressive-{generation}-{stage}"
                    self.deck.diagnostic_finish_frame_trace(output)
                    manifest = json.loads((output / "manifest.json").read_text())
                    pixels = np.frombuffer((output / "frames.bgra").read_bytes(), dtype="u1")
                    frame = pixels.reshape(manifest["crop_height_pixels"], 64, 4)
                    # Trace strips are at the main lane's edges and the fixed
                    # playhead is central. Sample one interior column, away
                    # from both, on each side of the waveform's zero line.
                    column = frame[30:-30, 20, :3].astype(int)
                    colored = (column.max(1) > 50) & (column.max(1) - column.min(1) > 35)
                    half = len(colored) // 2
                    upper, lower = int(colored[:half].sum()), int(colored[-half:].sum())
                    self.assertGreater(upper, 16, (stage, upper, lower))
                    self.assertGreater(lower, 16, (stage, upper, lower))
                    self.assertLessEqual(abs(upper - lower), 2, (stage, upper, lower))

    def test_u16_channel_peak_analysis_preserves_quiet_display_detail(self):
        overview = {
            "_overview_heights": struct.pack(
                "<4H", 65535, 655, 0, 32768),
            "_overview_rgb": bytes(
                [14, 0, 0, 12, 2, 0, 0, 0, 0, 0, 2, 7]),
            "_height_encoding": "linear-u16le",
            "sample_rate": 150.0,
            "beats": [[1, 0, 120.0]],
        }
        detail = {
            "rate": 6144.0,
            "heights": struct.pack("<4H", 65535, 655, 0, 32768),
            "encoding": "linear-u16le",
        }
        overview_ok, detail_ok = self.deck.set_complete_analysis(
            overview, detail)
        self.assertTrue(overview_ok)
        self.assertTrue(detail_ok)
        self.assertEqual(self.deck.diagnostic_analysis_shape(), (4, 150.0))
        self.assertEqual(self.deck.diagnostic_detail_shape(), (4, 6144.0))
        self.assertAlmostEqual(
            self.deck.diagnostic_detail_peak(), 0.84, places=4)
        self.assertGreater(
            self.deck.diagnostic_audio_detail_buffer_bytes(), 0)

    def test_u16_audio_detail_upload_keeps_upper_and_lower_independent(self):
        detail = {
            "rate": 6144.0,
            "heights": struct.pack("<4H", 65535, 32768, 1000, 0),
            "lower_heights": struct.pack("<4H", 0, 1000, 32768, 65535),
            "encoding": "linear-u16le",
        }
        self.deck.set_audio_detail(detail)
        self.assertEqual(self.deck.diagnostic_detail_shape(), (4, 6144.0))
        self.assertAlmostEqual(
            self.deck.diagnostic_detail_peak(), 0.84, places=4)
        self.assertGreater(
            self.deck.diagnostic_audio_detail_buffer_bytes(), 0)

    def test_signed_range_display_table_matches_all_original_scalar_outputs(self):
        # Frozen from the pre-lookup arm64 scalar transfer for all int16 bit
        # patterns, including -32768. Compile the actual production helper;
        # no diagnostic export or duplicate implementation enters the dylib.
        source = native_deck_source()
        start = source.index('constexpr float kWaveformDisplayExponent')
        end = source.index('static inline std::vector<uint8_t> threeBandOverviewPixels', start)
        unit = Path(self.temp.name) / 'signed-display-table.cpp'
        executable = unit.with_suffix('')
        unit.write_text('#include <algorithm>\n#include <array>\n#include <cmath>\n'
                        '#include <cstdint>\n#include <cstdio>\n' + source[start:end] +
                        '\nint main() { const auto &table = signedWaveformDisplayTable(); '
                        'return std::fwrite(table.data(), sizeof(int16_t), table.size(), stdout) '
                        '== table.size() ? 0 : 1; }\n')
        subprocess.run(['clang++', '-O3', '-std=c++20', '-arch', 'arm64',
                        '-mmacosx-version-min=14.0', str(unit), '-o', str(executable)],
                       check=True, capture_output=True)
        encoded = subprocess.check_output([str(executable)])
        self.assertEqual(len(encoded), 65536 * 2)
        self.assertEqual(hashlib.sha256(encoded).hexdigest(),
                         '398c6757103c026e126094b3b969d3dbda1e54c80b0674f1cd203fd9e815ab70')

    def test_v5_prebuilt_range_mips_install_without_rebuilding_base_streams(self):
        base_count = 256
        divisors = [8, 13, 18, 25, 35, 50, 66, 99, 132, 192, 256]
        counts = [
            (base_count + divisor - 1) // divisor for divisor in divisors]
        detail = {
            "rate": 6144.0,
            "base_count": base_count,
            "mip_divisors": divisors,
            "mip_counts": counts,
            "range_min_mips": [
                struct.pack(f"<{count}h", *([-12_000] * count))
                for count in counts
            ],
            "range_max_mips": [
                struct.pack(f"<{count}h", *([18_000] * count))
                for count in counts
            ],
            "encoding": "song-anchored-extrema-i16le-v1",
        }
        self.deck.set_audio_detail(detail)
        self.assertEqual(
            self.deck.diagnostic_detail_shape(), (base_count, 6144.0))
        self.assertEqual(
            self.deck.diagnostic_audio_detail_mip_count(), len(divisors))
        self.assertEqual(
            self.deck.diagnostic_audio_detail_buffer_bytes(),
            (sum(counts) + 2) * 8)

    @unittest.skipUnless(shutil.which("lame"), "LAME encoder fixture unavailable")
    def test_mp3_header_and_native_decoder_use_the_same_origin(self):
        from soundbox.waveform_detail import mp3_origin
        target = Path(self.temp.name) / "origin.mp3"
        subprocess.run([shutil.which("lame"), "--silent", str(self.audio), str(target)],
                       check=True, capture_output=True)
        hint = mp3_origin(target)
        self.assertGreater(hint.lead_frames, 0)
        before = _sha256(target)
        errors = []
        self.deck.errorOccurred.connect(lambda _, message: errors.append(message))
        self.deck.setSource(QUrl.fromLocalFile(str(target)))
        expected = round((hint.decoded_frames + hint.lead_frames) / hint.sample_rate * 1000)
        self._wait_until(lambda: self.deck.duration() == expected)
        self.deck.setPosition(expected - 150)
        self.deck.play()
        self._wait_until(lambda: self.deck.position() >= expected - 10)
        self.assertFalse(errors)
        self.assertEqual(_sha256(target), before)

    def test_timeline_leadin_is_in_duration_seek_and_end_contract(self):
        # A synthetic one-second lead isolates the mapping from MP3 parsing.
        # The WAV still contains exactly two seconds of unmodified audio.
        before = _sha256(self.audio)
        self.assertTrue(self.deck._lib.sb_deck_load_timeline(
            self.deck._handle, str(self.audio).encode(), 44100, 88200, 44100.0))
        self._wait_until(lambda: self.deck.duration() == 3000)
        self.deck.setPosition(500)
        self.deck.play()
        self._wait_until(lambda: self.deck.position() > 550)
        self.deck.pause()
        self.deck.setPosition(2800)
        self.deck.play()
        self._wait_until(lambda: self.deck.position() >= 2990)
        self.assertEqual(_sha256(self.audio), before)

    def test_timeline_header_decoder_mismatch_fails_closed(self):
        errors = []
        self.deck.errorOccurred.connect(lambda _, message: errors.append(message))
        self.assertTrue(self.deck._lib.sb_deck_load_timeline(
            self.deck._handle, str(self.audio).encode(), 2257, 123, 44100.0))
        self._wait_until(lambda: bool(errors))
        self.assertIn("decoder clock differs", errors[-1])
        self.assertEqual(self.deck.duration(), 0)

    def test_native_zoom_returns_the_applied_renderer_scale(self):
        self.assertEqual(self.deck.set_zoom(-100.0), 24.0)
        self.assertEqual(self.deck.diagnostic_zoom(), 24.0)
        self.assertEqual(self.deck.set_zoom(100.0), 92.0)
        self.assertEqual(self.deck.diagnostic_zoom(), 92.0)
        self.assertEqual(self.deck.set_zoom(112.0), 128.0)
        self.assertEqual(self.deck.diagnostic_zoom(), 128.0)
        self.assertEqual(self.deck.set_zoom(50_000.0), 1500.0)
        self.assertEqual(self.deck.diagnostic_zoom(), 1500.0)

    def test_rejected_visual_probes_are_not_in_the_production_abi(self):
        for name in (
                "sb_deck_set_carrier_neutral_probe",
                "sb_deck_set_stable_gap_bed_probe",
                "sb_deck_set_gap_edge_sharpness_probe",
                "sb_deck_set_rgb_color_edge_sharpness_probe"):
            self.assertFalse(hasattr(self.deck._lib, name))

    def test_24_band_master_does_not_override_dedicated_rgb(self):
        spectral = bytes(
            [255] * 8 + [0] * 16
            + [0] * 8 + [255] * 8 + [0] * 8
            + [0] * 16 + [255] * 8)
        self.deck.set_analysis({
            "heights": [0.2, 0.2, 0.2],
            "colors": [[14, 0, 0], [0, 7, 0], [0, 0, 7]],
            "sample_rate": 150.0,
            "_spectral_24": spectral,
        })
        self.assertEqual(self.deck.diagnostic_detail_shape(), (3, 150.0))
        self.deck.set_audio_detail({
            "rate": 1536.0,
            "heights": bytes([20, 40, 80, 160]),
        })
        self.assertEqual(self.deck.diagnostic_detail_shape(), (4, 1536.0))
        self.assertGreater(
            self.deck.diagnostic_audio_detail_buffer_bytes(), 0)

    def test_cadence_failure_preserves_timing_only_and_propagates(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self.deck.play()
        self._wait_until(lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        with tempfile.TemporaryDirectory() as folder:
            root = self._cadence_root = Path(folder)
            for _ in range(2):
                previous = set(root.iterdir())
                original = AssertionError("cadence control")
                with self.assertRaises(AssertionError) as raised:
                    with self._trace_cadence():
                        stats = self._measure_cadence(QTest.qWait, 100)
                        raise original
                self.assertIs(raised.exception, original)
                new = set(root.iterdir()) - previous
                self.assertEqual(len(new), 1)
                saved = new.pop()
                self.assertIn(saved.name, str(original.__notes__))
                self.assertEqual(set(os.listdir(saved)), {"frames.csv", "window.json"})
                with (saved / "frames.csv").open() as stream:
                    self.assertTrue(list(csv.DictReader(stream)))
                window = json.loads((saved / "window.json").read_text())
                self.assertEqual(window["case"], self.id())
                self.assertEqual(window["stats"], list(stats))
                self.assertEqual(window["window"], list(self._cadence_window))

            self._cadence_root = saved / "frames.csv"  # A regular file cannot contain a trace directory.
            with self.assertRaises(AssertionError) as raised:
                with self._trace_cadence():
                    self._measure_cadence(QTest.qWait, 100)
                    raise AssertionError("storage control")
            self.assertEqual(str(raised.exception), "storage control")
            self.assertIn("retention failed", str(raised.exception.__notes__))
            self._cadence_root = root
            with self._trace_cadence():
                self._measure_cadence(QTest.qWait, 100)
            self.assertEqual(len(list(root.iterdir())), 2)

    @contextmanager
    def _trace_cadence(self, requested_zoom=None):
        # Include the warmup for already queued drawables, but retain exactly
        # the original reset/read window and assertions for the pass decision.
        self._cadence_window = self._cadence_stats = None
        self.deck.diagnostic_begin_timing_trace()
        try:
            yield
        except AssertionError as failure:
            try:
                with tempfile.TemporaryDirectory() as folder:
                    self.deck.diagnostic_finish_frame_trace(Path(folder))
                    with (Path(folder) / "frames.csv").open() as stream:
                        rows = list(csv.DictReader(stream))
                    if self._cadence_window is not None:
                        failure.add_note(self._timing_evidence(rows))
                    try:
                        self._retain_cadence(Path(folder), requested_zoom, failure)
                    except Exception as exc:
                        failure.add_note(f"Timing retention failed ({exc})")
            except Exception as exc:
                failure.add_note(f"Frame timing unavailable ({exc})")
            raise
        finally:
            self.deck.diagnostic_cancel_frame_trace()

    def _retain_cadence(self, folder, requested_zoom, failure):
        """Keep the original timing rows, including warmup, only on assertion failure."""
        self._cadence_root.mkdir(parents=True, exist_ok=True)
        saved = Path(tempfile.mkdtemp(prefix="cadence-", dir=self._cadence_root))
        shutil.copyfile(folder / "frames.csv", saved / "frames.csv")
        failure.add_note(f"Timing evidence: {saved.name}/frames.csv")
        window = dict(case=self.id(), run=os.environ.get("SOUNDBOX_VALIDATION_RUN"),
                      pid=os.getpid(), requested_zoom=requested_zoom,
                      actual_zoom=self.deck.diagnostic_zoom(), window=self._cadence_window,
                      stats=self._cadence_stats, refresh=self.host.screen().refreshRate(),
                      scale=self.host.devicePixelRatioF(), exposed=self.host.windowHandle().isExposed(),
                      underruns=self.deck.diagnostic_underruns())
        (saved / "window.json").write_text(json.dumps(window))

    def _timing_evidence(self, rows):
        # macOS monotonic and Core Animation both use mach_absolute_time.
        start, end = self._cadence_window
        frames = [r for r in rows if start <= float(r['target_presentation_timestamp']) <= end]
        def largest_step(key):
            times = [float(r[key]) for r in frames]
            return max((b-a for a, b in zip(times, times[1:])), default=0) * 1000
        dropped = sum(r['presentation_completed'] == '1' and not float(r['actual_presented_time'])
                      for r in frames)
        pending = sum(r['presentation_completed'] != '1' for r in frames)
        late = sum(float(r['gpu_end_time']) > float(r['target_timestamp']) for r in frames)
        return (f"{len(frames)} submitted targets over {(end-start)*1000:.2f} ms, "
                f"{dropped} dropped, {pending} pending, {late} GPU finishes after targetTimestamp, "
                f"max spacing (ms) callback {largest_step('callback_time'):.2f}, "
                f"commit {largest_step('commit_time'):.2f}, "
                f"presentation target {largest_step('target_presentation_timestamp'):.2f}")

    def _measure_cadence(self, wait, milliseconds):
        start = time.monotonic()
        self.deck.diagnostic_reset_display_stats()
        wait(milliseconds)
        stats = self.deck.diagnostic_display_stats()
        self._cadence_window = start, time.monotonic()
        self._cadence_stats = stats
        return stats

    def _presentation_timing(self, count, fps, gap):
        return (f"{count} frames at {fps:.3f} fps, longest gap {gap:.3f} ms, "
                f"target error (mean, stddev, worst) {self.deck.diagnostic_presentation_error()} ms, "
                f"{self.deck.diagnostic_underruns()} audio underruns")

    def test_populated_audio_detail_holds_cadence_at_both_zoom_extremes(self):
        # Exercise a full-width deck, not only the compact integration host.
        # The direct final-pixel shader must remain inside the display budget
        # without relying on a translated intermediate texture.
        self.host.resize(1800, 190)
        self.app.processEvents()
        rate = 1536
        heights = bytes(
            255 if i % 384 in range(80, 96)
            else 120 if i % 384 in range(210, 260)
            else 18
            for i in range(rate * 30)
        )
        self.deck.set_analysis({
            "heights": [0.2, 0.7, 0.4, 1.0],
            "colors": [[1, 2, 7], [14, 0, 0], [2, 7, 2], [8, 2, 7]],
            "sample_rate": 150.0,
            "_audio_detail": {
                "rate": float(rate),
                "heights": heights,
            },
        })
        self.deck.set_visual_position(15_000, True)
        screen_rate = float(self.host.screen().refreshRate() or 60.0)
        expected = min(120.0, max(60.0, screen_rate))
        for zoom in (24.0, 1536.0):
            self.deck.set_zoom(zoom)
            with self._trace_cadence(zoom):
                QTest.qWait(150)
                presentations, fps, max_gap_ms = self._measure_cadence(QTest.qWait, 700)
                timing = self._presentation_timing(presentations, fps, max_gap_ms)
                self.assertGreaterEqual(presentations, round(expected * 0.7 * 0.85), timing)
                self.assertGreaterEqual(fps, expected * 0.9, timing)
                self.assertLessEqual(max_gap_ms, 2.2 * 1000 / expected, timing)

    def test_blue_spectral_palette_keeps_the_full_width_retina_display_budget(self):
        self._assert_spectral_palette_display_budget("BLUE")

    def test_three_band_joint_palette_keeps_the_full_width_retina_display_budget(self):
        self._assert_spectral_palette_display_budget("3BAND")

    def _assert_spectral_palette_display_budget(self, mode):
        import numpy as np
        from soundbox import track_analysis as ta

        self.host.resize(1800, 190)
        self.app.processEvents()
        count = 30 * 150
        self.deck.set_analysis({"heights": [.7] * count,
            "colors": [[255, 0, 0]] * count, "sample_rate": 150.0})
        words = np.array([0xe07c, 0x1c7c, 0x03fc, 0xfffc], dtype=">u2")
        phase=np.arange(count,dtype=float)
        bands=np.rint(np.column_stack([48+39*np.sin(phase*.29+k)
            +6*np.sin(phase*.013) for k in (0.,1.7,3.4)])).astype('u1').tobytes()
        self.assertTrue(self.deck._set_waveform_streams({
            "_blue_detail": bytes([255]) * count,
            "_rgb_detail": words[(np.arange(count)//13)%4].tobytes(),
            "_detail_bands": bands}, 150.0))
        cells = np.arange(30_000)
        center = .23*np.sin(cells*.17)
        width = .35+.18*np.cos(cells*.013)
        sections, _ = ta._range_mip_sections(
            np.rint((center-width)*32767).astype("<i2").tobytes(),
            np.rint((center+width)*32767).astype("<i2").tobytes(), ta.DETAIL_DIVISORS)
        self.deck.set_audio_detail({"rate": 1000.0, "base_count": 30_000,
            "mip_divisors": list(ta.DETAIL_DIVISORS),
            "mip_counts": [len(sections[f"detail_minimum_d{x}"])//2 for x in ta.DETAIL_DIVISORS],
            "range_min_mips": [sections[f"detail_minimum_d{x}"] for x in ta.DETAIL_DIVISORS],
            "range_max_mips": [sections[f"detail_maximum_d{x}"] for x in ta.DETAIL_DIVISORS],
            "encoding": ta.RANGE_MIP_ENCODING})
        self.assertTrue(self.deck._set_blue_preview(bytes([127,128,80,100,90,50])*1200))
        self.assertTrue(self.deck._set_three_band_preview(bytes([40,30,20])*1200))
        self.deck.set_waveform_mode(mode)
        self.deck.set_visual_position(15_000, True)
        expected = min(120.0, max(60.0, float(self.host.screen().refreshRate() or 60.0)))
        for zoom in (24, 92, 1500):
            with self.subTest(mode=mode, zoom=zoom):
                self.deck.set_zoom(zoom)
                with self._trace_cadence(zoom):
                    QTest.qWait(150)
                    presentations, fps, gap = self._measure_cadence(QTest.qWait, 700)
                    timing = self._presentation_timing(presentations, fps, gap)
                    self.assertGreaterEqual(presentations, round(expected*.7*.85), timing)
                    self.assertGreaterEqual(fps, expected*.9, timing)
                    self.assertLessEqual(gap, 2.2*1000/expected, timing)

    def test_hidden_audition_plays_with_native_waveform_and_no_canonical_record(self):
        from desktop.player import PlayerBar
        from PySide6.QtCore import QEventLoop, QTimer
        with tempfile.TemporaryDirectory(prefix='sb-hidden-native-') as area:
            bar = PlayerBar()
            bar.track_analysis_dir = Path(area) / 'canonical'
            bar.analysis_cache_admitted = lambda _tid: False
            bar._deck_volume = 0
            bar.show()
            try:
                bar.play_track('hidden', self.audio, autoplay=True)
                # Run a real Qt event loop while Python analysis prepares. A
                # repeated QTest.qWait loop starves its first DSP imports.
                loop = QEventLoop(); deadline = QTimer()
                deadline.setSingleShot(True); deadline.timeout.connect(loop.quit)
                bar._waveform_tasks.drained.connect(loop.quit)
                deadline.start(5000)
                if bar._waveform_tasks.pending: loop.exec()
                deadline.stop(); bar._waveform_tasks.drained.disconnect(loop.quit)
                self.assertEqual(bar._waveform_tasks.pending, 0)
                self._wait_until(bar.is_playing)
                self.assertGreater(bar.player.diagnostic_audio_detail_buffer_bytes(), 0)
                self.assertFalse(bar.track_analysis_dir.exists())
                self.assertEqual(bar.current_track(), 'hidden')
            finally:
                bar.shutdown()
                bar.close()

    def test_presentation_error_is_measured_against_the_submitted_target(self):
        # Position is predicted for the target presentation timestamp. If the
        # drawable actually reaches the screen elsewhere, that difference is
        # positional jitter the shader can never filter out, so it has to be
        # observable before anyone blames reconstruction for it.
        self.host.resize(1800, 190)
        self.app.processEvents()
        self.deck.set_analysis({
            "heights": [0.2, 0.7, 0.4, 1.0],
            "colors": [[1, 2, 7], [14, 0, 0], [2, 7, 2], [8, 2, 7]],
            "sample_rate": 150.0,
        })
        self.deck.set_zoom(1536.0)
        self.deck.set_visual_position(15_000, True)
        QTest.qWait(150)
        self.deck.diagnostic_reset_display_stats()
        self.assertEqual(
            self.deck.diagnostic_presentation_error(), (0.0, 0.0, 0.0))
        QTest.qWait(700)
        presentations, _, _ = self.deck.diagnostic_display_stats()
        self.assertGreater(presentations, 0)
        mean_ms, stddev_ms, max_ms = (
            self.deck.diagnostic_presentation_error())
        self.assertGreaterEqual(max_ms, abs(mean_ms))
        self.assertGreaterEqual(stddev_ms, 0.0)
        # A drawable cannot present a whole second away from its target; this
        # only guards the plumbing, the real number is read from the app.
        self.assertLess(max_ms, 1000.0)

    def test_visual_clock_advances_between_audio_buffer_callbacks(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.play()
        self._wait_until(
            lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        frames = []
        for _ in range(60):
            QTest.qWait(2)
            frames.append(self.deck.diagnostic_visual_frame())
        self.deck.pause()
        self.assertEqual(frames, sorted(frames))
        # A buffer-stepped clock repeats for several 2 ms samples. The Metal
        # clock must keep moving continuously between CoreAudio callbacks.
        self.assertGreater(len(set(frames)), 55)

    def test_paused_surface_dirty_seek_and_resize_reach_actual_presentation_then_sleep(self):
        import numpy as np

        self.host.resize(800, 166)
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.begin_track(301)
        self.deck.set_waveform_mode('RGB')
        overview = {'_overview_heights': bytes([160]) * 300,
                    '_overview_rgb': bytes([14, 0, 0]) * 300,
                    'sample_rate': 150.0}
        detail = {'_blue_detail': bytes([255]) * 300,
                  '_rgb_detail': bytes.fromhex('e07c') * 300,
                  '_detail_bands': bytes([60, 45, 30]) * 300,
                  '_audio_detail': {'rate': 1000.0, 'base_count': 2000,
                      'mip_divisors': [1], 'mip_counts': [2000],
                      'range_min_mips': [struct.pack('<h', -8000) * 2000],
                      'range_max_mips': [struct.pack('<h', 12000) * 2000],
                      'encoding': 'song-anchored-extrema-i16le-v1'}}
        self.assertEqual(self.deck.set_complete_analysis(overview, detail, 301),
                         (True, True))
        self.deck.set_cues([dict(kind='hot', slot=0, position_ms=500),
                            dict(kind='memory', slot=0, position_ms=1500)])
        self.assertNotEqual(self.deck.playbackState(), PlaybackState.PLAYING)
        self.addCleanup(self.deck.diagnostic_cancel_frame_trace)
        for name, action, expected_frame in (
                ('dirty', self.deck.request_display, 0),
                ('seek', lambda: self.deck.setPosition(1000), 44100),
                ('resize', lambda: self.host.resize(901, 182), 44100)):
            with self.subTest(action=name):
                before = self.deck.diagnostic_display_stats()[0]
                self.deck.diagnostic_begin_frame_trace(8, 64, include_overview=True)
                action()
                self._wait_until(lambda: self.deck.diagnostic_display_stats()[0] > before)
                output = Path(self.temp.name) / f'paused-actual-{name}-{time.time_ns()}'
                self.deck.diagnostic_finish_frame_trace(output)
                manifest = json.loads((output / 'manifest.json').read_text())
                with (output / 'frames.csv').open() as stream:
                    records = list(csv.DictReader(stream))
                pixels = np.frombuffer((output / 'frames.bgra').read_bytes(), dtype='u1').reshape(
                    len(records), manifest['crop_height_pixels'], 64, 4)
                accepted = [int(record['sequence']) for record in records
                            if float(record['actual_presented_time']) > 0
                            and int(record['generation']) == 301
                            and int(record['source_frame']) == expected_frame]
                self.assertTrue(accepted, records)
                complete = False
                for index in accepted:
                    frame = pixels[index, :, :, :3].astype(int)
                    colored = ((frame.max(2) - frame.min(2) > 24)
                               & (frame.max(2) > 50))
                    scale = float(records[index]['drawable_scale'])
                    mini_bottom = round(28 * scale)
                    main_top = round(49 * scale)
                    complete |= bool(colored[:mini_bottom].any() and colored[main_top:].any())
                self.assertTrue(complete, 'Actual presented frame lacks mini or main waveform')
                self.assertEqual(self.deck.diagnostic_cue_marker_count(), 2)
                QTest.qWait(150)  # retire the final acknowledged callback
                settled = self.deck.diagnostic_display_stats()[0]
                QTest.qWait(180)
                self.assertEqual(self.deck.diagnostic_display_stats()[0], settled)

    def test_display_link_sleeps_while_the_deck_is_static(self):
        self.deck.request_display()
        QTest.qWait(100)
        self.deck.diagnostic_reset_display_stats()
        QTest.qWait(500)
        presentations, _fps, _max_gap_ms = (
            self.deck.diagnostic_display_stats())
        self.assertLessEqual(presentations, 1)

    def test_redundant_inactive_preview_updates_do_not_wake_metal(self):
        """Coarse UI transport polling cannot interfere with display pacing."""
        self.deck.request_display()
        QTest.qWait(100)
        self.deck.diagnostic_reset_display_stats()
        for position in range(0, 1000, 5):
            self.deck.set_visual_position(position, False)
        QTest.qWait(150)
        presentations, _fps, _max_gap_ms = (
            self.deck.diagnostic_display_stats())
        self.assertLessEqual(presentations, 1)

    def test_host_resize_commits_view_and_drawable_in_the_same_turn(self):
        """Qt host, AppKit child, and Retina drawable never trail by a frame."""
        for width, height in ((517, 137), (1183, 164), (640, 132)):
            self.host.resize(width, height)
            self.app.processEvents()
            parent, view, drawable = self.deck.diagnostic_view_geometry()
            scale = float(self.host.devicePixelRatioF())
            self.assertAlmostEqual(parent, float(width), delta=0.5)
            self.assertAlmostEqual(view, parent, delta=0.5)
            self.assertAlmostEqual(drawable, parent * scale, delta=1.0)

        # The final resize wakes one corrected frame and then returns the
        # static deck to sleep; it does not restart continuous rendering.
        QTest.qWait(100)
        self.deck.diagnostic_reset_display_stats()
        self.host.resize(901, 148)
        self.app.processEvents()
        QTest.qWait(120)
        # macOS may show a static drawable without delivering a nonzero
        # presentedTime callback. Check the actual playhead pixels after resize
        # instead of treating a missing callback as proof of a blank surface.
        from PySide6.QtCore import QPoint
        origin = self.host.mapToGlobal(QPoint(448, 132))
        pixels = self.host.screen().grabWindow(0, origin.x(), origin.y(), 6, 6).toImage()
        self.assertFalse(pixels.isNull())
        self.assertTrue(any(
            pixels.pixelColor(x, y).red() < 100
            and pixels.pixelColor(x, y).green() > 120
            and pixels.pixelColor(x, y).blue() > 120
            for x in range(pixels.width()) for y in range(pixels.height())))
        QTest.qWait(150)
        self.deck.diagnostic_reset_display_stats()
        QTest.qWait(150)
        self.assertLessEqual(self.deck.diagnostic_display_stats()[0], 1)

    def test_native_snapshot_polling_is_adaptive(self):
        self.assertEqual(self.deck._poll_timer.interval(), 125)
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self.assertEqual(self.deck._poll_timer.interval(), 8)
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.synchronize()
        self.assertEqual(self.deck._poll_timer.interval(), 125)
        self.deck.play()
        self.assertEqual(self.deck._poll_timer.interval(), 8)
        self._wait_until(
            lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        self.deck.pause()
        self.deck.synchronize()
        self.assertEqual(self.deck._poll_timer.interval(), 125)

    def test_display_link_holds_screen_cadence_during_playback(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.play()
        self._wait_until(
            lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        with self._trace_cadence():
            QTest.qWait(250)
            presentations, fps, max_gap_ms = self._measure_cadence(QTest.qWait, 1000)
            screen_rate = float(self.host.screen().refreshRate() or 60.0)
            expected = min(120.0, max(60.0, screen_rate))
            timing = self._presentation_timing(presentations, fps, max_gap_ms)
            self.assertGreaterEqual(presentations, round(expected * 0.9), timing)
            self.assertGreaterEqual(fps, expected * 0.95, timing)
            self.assertLessEqual(max_gap_ms, 2.1 * 1000 / expected, timing)
        self.deck.pause()

    def test_timing_only_trace_reports_drops_separately_and_leaves_playback_running(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self.deck.play()
        self._wait_until(lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        self.deck.diagnostic_begin_timing_trace(8)
        self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()["submitted_frames"] == 8)
        self.assertEqual(self.deck.diagnostic_frame_trace_status()["capture_bytes"], 0)
        with tempfile.TemporaryDirectory() as folder:
            self.deck.diagnostic_finish_frame_trace(Path(folder))
            self.assertEqual(os.listdir(folder), ["frames.csv"])
            with (Path(folder) / "frames.csv").open() as stream:
                rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 8)
        self.assertEqual(self.deck.playbackState(), PlaybackState.PLAYING)
        for row in rows:
            self.assertGreaterEqual(float(row['commit_time']), float(row['callback_time']))
            self.assertGreater(float(row['target_timestamp']), 0)
            self.assertGreaterEqual(float(row['gpu_end_time']), float(row['gpu_start_time']))
        # A withheld callback and a completed zero-time drawable mean different things.
        self._cadence_window = 0, time.monotonic()+1
        cases = [dict(rows[0], actual_presented_time='0', presentation_completed=value)
                 for value in ('0','1')]
        self.assertIn("1 dropped, 1 pending", self._timing_evidence(cases))

    def test_bounded_frame_trace_exports_exact_pixels_and_timing_rows(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        status = self.deck.diagnostic_begin_frame_trace(4, 64)
        self.assertEqual(status["max_frames"], 4)
        self.assertEqual(status["submitted_frames"], 0)
        self.assertEqual(status["crop_width_pixels"], 64)
        self.assertLess(status["capture_bytes"], 512 * 1024 * 1024)

        self.deck.play()
        self._wait_until(
            lambda: self.deck.diagnostic_frame_trace_status()[
                "submitted_frames"] == 4)
        self.deck.pause()
        output = Path(self.temp.name) / f"frame-trace-{time.time_ns()}"
        self.deck.diagnostic_finish_frame_trace(output)

        manifest = json.loads((output / "manifest.json").read_text())
        self.assertEqual(
            manifest["format"], "soundbox-metal-frame-trace-v1")
        self.assertEqual(manifest["submitted_frames"], 4)
        self.assertEqual(manifest["gpu_completed_frames"], 4)
        self.assertEqual(
            (output / "frames.bgra").stat().st_size,
            manifest["frame_stride_bytes"] * 4)
        rows = (output / "frames.csv").read_text().splitlines()
        self.assertEqual(len(rows), 5)
        self.assertIn("target_presentation_timestamp", rows[0])
        self.assertIn("actual_presented_time", rows[0])

    def test_playing_rgb_blue_use_whole_pixels_and_keep_solid_color_at_every_zoom(self):
        """Actual playing drawables; numerical coverage, not visual acceptance."""
        import numpy as np

        before = _sha256(self.audio)
        self.host.resize(800, 166)
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.set_analysis({'heights': [.5]*300,
                                'colors': [[255, 0, 0]]*300,
                                'sample_rate': 150.0})
        self.assertTrue(self.deck._set_waveform_streams({
            '_blue_detail': bytes([255])*300,
            '_rgb_detail': bytes.fromhex('e07c')*300,
            '_detail_bands': bytes([60, 45, 30])*300}, 150.0))
        self.assertTrue(self.deck.set_audio_detail({
            'rate': 1000.0, 'base_count': 2000,
            'mip_divisors': [1], 'mip_counts': [2000],
            'range_min_mips': [struct.pack('<h', -16000)*2000],
            'range_max_mips': [struct.pack('<h', 16000)*2000],
            'encoding': 'song-anchored-extrema-i16le-v1'}))
        self.addCleanup(self.deck.diagnostic_cancel_frame_trace)
        for mode in ('RGB', 'BLUE'):
            self.deck.set_waveform_mode(mode)
            for zoom in (24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500):
                with self.subTest(mode=mode, zoom=zoom):
                    self.deck.set_zoom(zoom)
                    self.deck.setPosition(1000)
                    self.deck.play()
                    self._wait_until(lambda: self.deck.playbackState() == PlaybackState.PLAYING)
                    self.deck.diagnostic_begin_frame_trace(12, 64)
                    self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
                        'presentation_completed_frames'] == 12)
                    self.deck.pause()
                    output = Path(self.temp.name)/f'moving-pose-{mode}-{zoom}'
                    self.deck.diagnostic_finish_frame_trace(output)
                    info = json.loads((output/'manifest.json').read_text())
                    with (output/'frames.csv').open() as stream:
                        records = list(csv.DictReader(stream))
                    self.assertEqual(info['gpu_completed_frames'], 12)
                    self.assertEqual(len(records), 12)
                    # A completed presentation callback may report a dropped
                    # drawable (time0). Require at least six actually shown
                    # frames per case; every submitted pixel/pose still gets
                    # checked below, including any dropped drawables.
                    actual = [i for i, record in enumerate(records)
                              if float(record['actual_presented_time']) > 0]
                    self.assertGreaterEqual(len(actual), 6)
                    for record in records:
                        self.assertEqual(float(record['pixels_per_second']), zoom)
                        pixel_offset = float(record['attribute_offset'])/4
                        self.assertEqual(pixel_offset, round(pixel_offset))
                    offsets = [float(record['attribute_offset']) for record in records]
                    self.assertGreater(offsets[actual[-1]], offsets[actual[0]],
                                       'actually presented frames must move')
                    pixels = np.frombuffer((output/'frames.bgra').read_bytes(), dtype='u1').reshape(
                        12, info['crop_height_pixels'], 64, 4)
                    center = pixels.shape[1]//2
                    body = pixels[:, center-3:center+3, 20:28, :3]
                    self.assertGreater(int(body[0].max()), 50, 'blank frames cannot qualify colour')
                    for frame in body[1:]:
                        np.testing.assert_array_equal(frame, body[0])
        self.assertEqual(_sha256(self.audio), before)

    def _load_moving_rgb_detail(self, width, *, repeats=1):
        import numpy as np

        audio = self.audio
        if repeats > 1:
            audio = Path(self.temp.name) / 'continuous-rgb.wav'
            with wave.open(str(self.audio), 'rb') as source, wave.open(str(audio), 'wb') as output:
                output.setparams(source.getparams())
                output.writeframes(source.readframes(source.getnframes()) * repeats)
        count = 300 * repeats
        samples = 2000 * repeats
        self.host.resize(width, 166)
        self.deck.sync_view_geometry()
        self.deck.setSource(QUrl.fromLocalFile(str(audio)))
        self._wait_until(lambda: self.deck.duration() >= samples)
        self.deck.set_analysis({'heights': [.5] * count, 'colors': [[255, 0, 0]] * count,
                                'sample_rate': 150.0})
        self.assertTrue(self.deck._set_waveform_streams({
            '_blue_detail': bytes([255]) * count,
            '_rgb_detail': bytes.fromhex('e07c03fc1c7c') * (count // 3),
            '_detail_bands': bytes([60, 45, 30]) * count}, 150.0))
        centers = .59 * np.sin(np.arange(samples) * .089)
        self.assertTrue(self.deck.set_audio_detail({
            'rate': 1000.0, 'base_count': samples,
            'mip_divisors': [1], 'mip_counts': [samples],
            'range_min_mips': [np.rint((centers-.12)*32767).astype('<i2').tobytes()],
            'range_max_mips': [np.rint((centers+.12)*32767).astype('<i2').tobytes()],
            'encoding': 'song-anchored-extrema-i16le-v1'}))
        self.deck.set_waveform_mode('RGB')

    def test_pause_retains_the_last_moving_pixels_until_a_new_seek(self):
        import numpy as np

        pb = self._pause_player()
        deck = pb.player
        for mode in ('RGB', 'BLUE'):
            pb.set_waveform_mode(mode)
            for zoom in (92, 184, 576, 1152):
                with self.subTest(mode=mode, zoom=zoom):
                    pb.set_waveform_zoom(zoom)
                    pb.seek_ms(311)
                    pb.toggle()
                    self._wait_until(pb.is_playing)
                    QTest.qWait(90)
                    deck.diagnostic_begin_frame_trace(64, 512)
                    try:
                        self._wait_until(lambda: deck.diagnostic_frame_trace_status()[
                            'presentation_completed_frames'] >= 5)
                        with mock.patch.object(deck, 'setPosition', wraps=deck.setPosition) as seek:
                            pb.toggle()
                            self._wait_until(lambda: not pb.is_playing() and not pb._pause_pending)
                            seek.assert_called_once()
                        held = seek.call_args.args[0]
                        QTest.qWait(120)
                        folder = Path(self.temp.name) / f'hold-{mode}-{zoom}'
                        deck.diagnostic_finish_frame_trace(folder)
                    finally:
                        deck.diagnostic_cancel_frame_trace()
                    with (folder / 'frames.csv').open() as stream:
                        rows = list(csv.DictReader(stream))
                    matches = [i for i, row in enumerate(rows)
                               if int(row['source_frame']) == round(held * 44.1)]
                    self.assertGreaterEqual(len(matches), 2)
                    self.assertEqual(matches[-1], len(rows) - 1)
                    visible = [i for i in matches if float(rows[i]['actual_presented_time']) > 0]
                    self.assertTrue(visible)
                    self.assertGreater(visible[-1], matches[0])
                    first, last = matches[0], visible[-1]
                    # Attribute offsets are cache-relative and can rebase
                    # across the hold. Compare the actual drawable instead.
                    self.assertLess(int(rows[first - 1]['source_frame']), round(held * 44.1))
                    pixels = np.fromfile(folder / 'frames.bgra', dtype='u1').reshape(len(rows), -1, 512, 4)
                    # The trace deliberately changes the codes along both margins.
                    self.assertGreater(pixels[first, 20:-20, :, :3].max(), 100)
                    np.testing.assert_array_equal(pixels[first, 20:-20], pixels[last, 20:-20])
                    pb.seek_ms(1300)
                    self._wait_until(lambda: deck.diagnostic_presented_frame() == round(1300 * 44.1))

    def test_source_reload_discards_the_previous_visual_hold_origin(self):
        url = QUrl.fromLocalFile(str(self.audio))
        self.deck.setSource(url)
        self._wait_until(lambda: self.deck.duration() >= 1900)
        self.deck.setPosition(1400)
        self._wait_until(lambda: self.deck.diagnostic_presented_frame() == 61740)
        self.deck.setSource(url)
        held = self.deck.begin_visual_hold()
        self.deck.set_visual_position(held, False)
        self.assertEqual(held, 0)

    def test_populated_rgb_playback_cadence_at_every_zoom(self):
        # Measure actual presentation during hands-off playback. Recording
        # pixels adds a GPU readback, so keep it in the separate motion test.
        from PySide6.QtCore import QEventLoop, Qt, QTimer

        def run_display(ms):
            loop = QEventLoop()
            timer = QTimer(loop)
            timer.setSingleShot(True)
            timer.setTimerType(Qt.PreciseTimer)
            timer.timeout.connect(loop.quit)
            timer.start(ms)
            loop.exec()

        # Exercise a continuous audio clock and the full populated width even
        # at 24 pt/s. Play/pause during zoom has its own transport test.
        self._load_moving_rgb_detail(1350, repeats=48)
        self.deck.setPosition(40000)
        self.deck.play()
        self._wait_until(lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        expected = min(120.0, max(60.0, float(self.host.screen().refreshRate() or 60)))
        for zoom in (24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500):
            with self.subTest(zoom=zoom):
                self.assertEqual(self.deck.set_zoom(zoom), zoom)
                with self._trace_cadence(zoom):
                    run_display(150)
                    start = self.deck.diagnostic_presented_frame()
                    count, fps, longest_ms = self._measure_cadence(run_display, 1000)
                    end = self.deck.diagnostic_presented_frame()
                    self.assertGreater(end - start, 44100 * .9)
                    timing = self._presentation_timing(count, fps, longest_ms)
                    self.assertGreaterEqual(count, round(expected * .9), timing)
                    self.assertGreaterEqual(fps, expected * .95, timing)
                    self.assertLessEqual(longest_ms, 2.1 * 1000 / expected, timing)
                    self.assertEqual(self.deck.diagnostic_underruns(), 0)
        self.deck.pause()

    def test_rgb_scroll_matches_fresh_signed_detail_through_incoming_edge(self):
        import numpy as np

        self._load_moving_rgb_detail(512)
        self.addCleanup(self.deck.diagnostic_cancel_frame_trace)

        def capture(name, count):
            self.deck.diagnostic_begin_frame_trace(count, 1024)
            self.deck.request_display()
            self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
                'presentation_completed_frames'] == count)
            self.deck.pause()
            output = Path(self.temp.name) / name
            self.deck.diagnostic_finish_frame_trace(output)
            info = json.loads((output/'manifest.json').read_text())
            with (output/'frames.csv').open() as stream:
                records = list(csv.DictReader(stream))
            pixels = np.frombuffer((output/'frames.bgra').read_bytes(), dtype='u1').reshape(
                count, info['crop_height_pixels'], info['crop_width_pixels'], 4)
            return records, pixels[:, 30:-30, :, :3]

        self.deck.set_zoom(1500)
        self.deck.setPosition(600)
        self.deck.play()
        self._wait_until(lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        rows, pixels = capture('scroll-detail', 24)
        # Exclude the playhead and the three clamped filter taps at either
        # boundary. Incoming pixels must translate intact on the next frame.
        half = pixels.shape[2] // 2
        offsets = [int(float(row['attribute_offset']) / 4) for row in rows]
        compared = 0
        for i, (start, end) in enumerate(zip(offsets, offsets[1:])):
            shift = end - start
            if 0 < shift < half // 2:
                previous = pixels[i, :, half+8+shift:-3]
                current = pixels[i+1, :, half+8:-3-shift]
                self.assertGreater(int(previous.max()), 60)
                np.testing.assert_array_equal(previous, current)
                compared += 1
        self.assertGreaterEqual(compared, 16)

        # At 128 the preview and moving poses snap to the same backing pixel.
        # Compare the complete lane including both clamped edges.
        self.deck.set_zoom(128)
        self.deck.setPosition(800)
        self.deck.play()
        self._wait_until(lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        rows, moving = capture('scroll-wide', 12)
        # Pick a pose far from a rounding boundary. The trace exports the
        # audio position to the nearest sample, while Metal uses sub-samples.
        rate = 128 * float(rows[-1]['drawable_scale'])
        positions = [int(row['source_frame']) * rate / 44100 for row in rows]
        index = min(range(1, len(rows)), key=lambda i: abs(positions[i] - round(positions[i])))
        self.deck.set_visual_position(round(positions[index]) * 1000 / rate, True)
        QTest.qWait(40)
        fresh_rows, fresh = capture('scroll-fresh', 1)
        self.assertEqual(rows[index]['attribute_offset'], fresh_rows[0]['attribute_offset'])
        np.testing.assert_array_equal(moving[index], fresh[0])

    def test_thin_signed_carrier_does_not_gain_a_retina_point_stroke(self):
        import numpy as np

        self.host.resize(800, 166)
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.set_analysis({
            "heights": [0.5] * 300,
            "colors": [[255, 0, 0]] * 300,
            "sample_rate": 150.0,
        })
        self.assertTrue(self.deck._set_waveform_streams({
            "_blue_detail": bytes([31]) * 300,
            "_rgb_detail": bytes.fromhex("e07c") * 300,
            "_detail_bands": bytes([30, 40, 50]) * 300,
        }, 150.0))
        self.deck.set_audio_detail({
            "rate": 1000.0, "base_count": 2000,
            "mip_divisors": [1], "mip_counts": [2000],
            "range_min_mips": [struct.pack("<2000h", *([100] * 2000))],
            "range_max_mips": [struct.pack("<2000h", *([100] * 2000))],
            "encoding": "song-anchored-extrema-i16le-v1",
        })
        self.deck.set_waveform_mode("RGB")
        self.deck.set_zoom(1500)
        self.deck.setPosition(500)
        self.deck.diagnostic_begin_frame_trace(4, 64)
        self.deck.play()
        self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
            "submitted_frames"] == 4)
        self.deck.pause()
        output = Path(self.temp.name) / f"thin-carrier-{time.time_ns()}"
        self.deck.diagnostic_finish_frame_trace(output)
        manifest = json.loads((output / "manifest.json").read_text())
        pixels = np.frombuffer((output / "frames.bgra").read_bytes(), dtype="u1")
        pixels = pixels.reshape(4, manifest["crop_height_pixels"], 64, 4)
        # Away from the playhead and trace markers, a constant signed point
        # must stay visible without the previous 7.2-pixel Retina stroke.
        column = pixels[:, 30:-30, 20, :3].astype(int)
        colored = (column.max(2) > 50) & (column.max(2) - column.min(2) > 35)
        counts = colored.sum(1)
        self.assertTrue(np.all(counts >= 1), counts)
        self.assertTrue(np.all(counts <= 3), counts)

    def test_rgb_coarse_footprint_does_not_paint_fine_gaps_at_full_strength(self):
        import numpy as np

        self.host.resize(800, 166)
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.set_analysis({"heights": [.5] * 300,
                                "colors": [[255, 0, 0]] * 300, "sample_rate": 150.0})
        self.assertTrue(self.deck._set_waveform_streams({
            "_blue_detail": bytes([31]) * 300,
            "_rgb_detail": bytes.fromhex("e07c") * 300,
            "_detail_bands": bytes([30, 40, 50]) * 300,
        }, 150.0))
        # Positive/negative halves each occupy half the pooled interval.
        # Symmetry makes the 1/2 occupancy independent of the height transfer.
        self.deck.set_audio_detail({
            "rate": 1000.0, "base_count": 2000,
            "mip_divisors": [1, 2], "mip_counts": [2000, 1000],
            "range_min_mips": [struct.pack('<2000h', *([0, -16384] * 1000)),
                               struct.pack('<1000h', *([-16384] * 1000))],
            "range_max_mips": [struct.pack('<2000h', *([16384, 0] * 1000)),
                               struct.pack('<1000h', *([16384] * 1000))],
            "encoding": "song-anchored-extrema-i16le-v1",
        })
        self.deck.set_waveform_mode('RGB')
        for zoom in (24,32,48,64,92,576,864):
            self.deck.set_zoom(zoom)
            self.deck.set_visual_position(1000 if zoom<=92 else 500, True)
            QTest.qWait(50)
            self.deck.diagnostic_begin_frame_trace(1, 64)
            self.deck.request_display()
            self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
                'presentation_completed_frames'] == 1)
            self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
                'gpu_completed_frames'] == 1)
            output = Path(self.temp.name) / f'occupancy-{zoom}-{time.time_ns()}'
            self.deck.diagnostic_finish_frame_trace(output)
            manifest = json.loads((output / 'manifest.json').read_text())
            frame = np.frombuffer((output / 'frames.bgra').read_bytes(), dtype='u1').reshape(
                manifest['crop_height_pixels'], 64, 4)
            # The user selected 92 pt/s as the fixed palette reference. The
            # same song area now keeps its 87.5% linear-light contrast at every
            # zoom, including the former wide/close brightness discontinuities.
            expected = [2,2,241]
            pixel = frame[manifest['crop_height_pixels'] // 2, 20, :3].astype(int)
            self.assertLessEqual(int(np.abs(pixel - expected).max()), 2)

    def test_each_waveform_mode_keeps_its_palette_across_all_thirteen_zooms(self):
        import numpy as np
        self.host.resize(800,166)
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda:self.deck.duration()>0)
        self.deck.set_analysis({'heights':[.5]*300,'colors':[[255,0,0]]*300,'sample_rate':150.0})
        self.assertTrue(self.deck._set_waveform_streams({'_blue_detail':bytes([255])*300,
            '_rgb_detail':bytes.fromhex('e07c')*300,'_detail_bands':bytes([60,45,30])*300},150.0))
        self.deck.set_audio_detail({'rate':1000.0,'base_count':2000,'mip_divisors':[1,2],
            'mip_counts':[2000,1000],'range_min_mips':[struct.pack('<2000h',*([-16000]*2000)),struct.pack('<1000h',*([-16000]*1000))],
            'range_max_mips':[struct.pack('<2000h',*([16000]*2000)),struct.pack('<1000h',*([16000]*1000))],
            'encoding':'song-anchored-extrema-i16le-v1'})
        for mode in ('BLUE','RGB','3BAND'):
            self.deck.set_waveform_mode(mode);reference=None
            for zoom in (92,24,32,48,64,128,184,256,384,576,864,1152,1500):
                self.deck.set_zoom(zoom);self.deck.set_visual_position(1000,True);QTest.qWait(30)
                self.deck.diagnostic_begin_frame_trace(1,64);self.deck.request_display()
                self._wait_until(lambda:self.deck.diagnostic_frame_trace_status()['gpu_completed_frames']==1)
                self._wait_until(lambda:self.deck.diagnostic_frame_trace_status()['presentation_completed_frames']==1)
                output=Path(self.temp.name)/f'fixed-palette-{mode}-{zoom}-{time.time_ns()}'
                self.deck.diagnostic_finish_frame_trace(output)
                manifest=json.loads((output/'manifest.json').read_text())
                frame=np.frombuffer((output/'frames.bgra').read_bytes(),dtype='u1').reshape(manifest['crop_height_pixels'],64,4)
                # Sample filled interiors at several heights; no ruler, cues,
                # playhead, envelope boundaries or transparent fine gaps.
                sample_rows=np.array([len(frame)//2-8,len(frame)//2,len(frame)//2+8],dtype=float)
                palette=frame[sample_rows.astype(int),20,:3].astype(int)
                if reference is None:
                    reference=palette
                with self.subTest(mode=mode,zoom=zoom,sample_rows=sample_rows.tolist()):
                    self.assertLessEqual(float(np.abs(palette-reference).max()),2)

    def test_blue_rgb_zoom48_keeps_isolated_signed_transient_height_between_neighbors(self):
        import numpy as np

        self.host.resize(800, 166)
        self.app.processEvents()
        generation = 618
        self.assertTrue(self.deck.begin_track(generation))
        sample_time = np.arange(40000, dtype=float) / 1000
        amplitude = 1200 + sum(22000 * np.exp(-((sample_time - center) / width) ** 2)
            for center, width in ((19.5, .020), (20., .004), (20.5, .060)))
        minimum = np.asarray(-amplitude, dtype='<i2')
        maximum = np.asarray(amplitude * .8, dtype='<i2')
        divisors = [1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64]
        minima, maxima, counts = [], [], []
        for divisor in divisors:
            starts = np.arange(0, len(minimum), divisor)
            minima.append(np.minimum.reduceat(minimum, starts).astype('<i2').tobytes())
            maxima.append(np.maximum.reduceat(maximum, starts).astype('<i2').tobytes())
            counts.append(len(starts))
        overview = dict(_overview_heights=bytes([180]) * 6000,
            _overview_rgb=bytes([14, 0, 0]) * 6000, sample_rate=150.)
        detail = dict(_blue_detail=bytes([31]) * 6000,
            _rgb_detail=bytes.fromhex('e07c') * 6000,
            _detail_bands=bytes([60, 45, 30]) * 6000,
            _audio_detail=dict(rate=1000., base_count=40000,
                mip_divisors=divisors, mip_counts=counts,
                range_min_mips=minima, range_max_mips=maxima,
                encoding='song-anchored-extrema-i16le-v1'))
        self.assertEqual(self.deck.set_complete_analysis(overview, detail, generation), (True, True))

        # Independent finest signed curve: reproduce only the documented
        # upload transfer and enumerate its linear endpoints/integer knots.
        # This oracle never calls or copies the shader's red-reference helper.
        raw_bounds = np.column_stack((minimum, maximum)).astype(float)
        encoded = np.floor(np.minimum(1, np.abs(raw_bounds)/32767)*65535+.5)
        linear = encoded/65535
        displayed = .84*(linear+(1-linear)*(1-np.exp(-linear/(4/65535)))/64)
        signed = np.copysign(np.floor(displayed*32767+.5), raw_bounds)/32767
        source_knots = np.arange(len(signed))

        def bounds_at(positions, footprint):
            radius = max(0., footprint-1)/2
            left, right = positions-radius, positions+radius
            lower = np.minimum(np.interp(left, source_knots, signed[:, 0]),
                               np.interp(right, source_knots, signed[:, 0]))
            upper = np.maximum(np.interp(left, source_knots, signed[:, 1]),
                               np.interp(right, source_knots, signed[:, 1]))
            for knot in range(math.ceil(left.min()), math.floor(right.max())+1):
                inside = (left<=knot) & (knot<=right)
                lower = np.where(inside, np.minimum(lower, signed[knot, 0]), lower)
                upper = np.where(inside, np.maximum(upper, signed[knot, 1]), upper)
            return lower, upper

        def decode(color):
            return np.where(color<=.04045, color/12.92, ((color+.055)/1.055)**2.4)

        def encode(color):
            return np.where(color<=.0031308, color*12.92, 1.055*color**(1/2.4)-.055)

        for mode in ('BLUE', 'RGB'):
            heights, palettes, evidence = {}, {}, {}
            for zoom in ((32, 48, 64) if mode=='BLUE' else (128, 32, 48, 64)):
                self.deck.set_waveform_mode(mode)
                self.deck.set_zoom(zoom)
                self.deck.set_visual_position(20000 - 60250 / zoom, True)
                QTest.qWait(30)
                self.deck.diagnostic_begin_frame_trace(4, 768, include_overview=True)
                self.deck.request_display()
                self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()['gpu_completed_frames'] == 4)
                self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()['presentation_completed_frames'] == 4)
                output = Path(self.temp.name) / f'isolated-signed-{mode}-{zoom}'
                self.deck.diagnostic_finish_frame_trace(output)
                metadata = json.loads((output / 'manifest.json').read_text())
                with (output / 'frames.csv').open() as stream:
                    rows = list(csv.DictReader(stream))
                presented = [index for index, row in enumerate(rows) if float(row['actual_presented_time']) > 0]
                self.assertTrue(presented)
                frames = np.frombuffer((output / 'frames.bgra').read_bytes(), dtype='u1').reshape(
                    len(rows), metadata['crop_height_pixels'], metadata['crop_width_pixels'], 4)
                frame = frames[presented[-1]]
                scale = float(rows[presented[-1]]['drawable_scale'])
                event_x = frame.shape[1] / 2 + 60.25 * scale
                half_width = zoom * scale * .08
                # Exclude the overview, ruler and fixed controls. The narrow
                # center transient shares its song time across all three stops.
                first_y, last_y = round(65 * scale), round(150 * scale)
                crop = frame[first_y:last_y, int(event_x - half_width):int(event_x + half_width) + 1, :3]
                occupied = np.max(np.abs(crop.astype(int) - [18, 14, 13]), axis=2) > 20
                vertical = np.flatnonzero(np.any(occupied, axis=1))
                self.assertGreater(len(vertical), 0)
                heights[zoom] = int(vertical[-1] - vertical[0] + 1)
                center_y = round((49 + (166 - 49) * .5) * scale)
                palettes[zoom] = frame[center_y, int(event_x), :3].astype(int)
                # The trace offset includes the original held-preview phase
                # at 64/128. Recover its canonical 128-attribute origin rather
                # than pretending every sampled pixel is exactly at 20 s.
                record = rows[presented[-1]]
                exact_center = int(record['source_frame'])/self.deck._sample_rate*zoom*scale*4
                offset = float(record['attribute_offset'])
                attribute_center = offset+128*round((exact_center-offset)/128)
                displacement = (int(record['crop_origin_x'])+int(event_x)+.5
                                -int(record['texture_width'])/2)
                pixel_time = (attribute_center/4+displacement)/(zoom*scale)
                evidence[zoom] = (pixel_time, scale, frame[center_y, :, :3], int(event_x))
            with self.subTest(mode=mode, heights=heights):
                # Nested source footprints preserve the transient without a
                # one-stop height gain; one physical row covers quantization.
                self.assertLessEqual(heights[48], heights[32] + 1)
                self.assertGreaterEqual(heights[48] + 1, heights[64])
                if mode=='BLUE':
                    # BLUE does not participate in RGB brightness calibration.
                    self.assertLessEqual(int(np.max(np.abs(palettes[48] - palettes[32]))), 8)
                    self.assertLessEqual(int(np.max(np.abs(palettes[48] - palettes[64]))), 8)
                    continue
                reference_time, reference_scale, reference_row, reference_x = evidence[128]

                def pixel_bounds(pixel_time, pixel_rate, scale):
                    left, right = (pixel_time-.5/pixel_rate, pixel_time+.5/pixel_rate)
                    # The complete original quarter-pixel profile, including
                    # its interpolated endpoints. Integration remains in the
                    # original encoded compositor; gain acts in linear RGB.
                    lattice = np.arange(math.floor(left*pixel_rate*4),
                                        math.ceil(right*pixel_rate*4)+1)
                    positions = lattice/(pixel_rate*4)*1000
                    lo, hi = bounds_at(positions, 1000/pixel_rate)
                    min_span = 1/(scale*((166-49)*.5-2))
                    offsets = ((np.arange(8192)+.5)/8192-.5)*(1000/pixel_rate)
                    means = []
                    for position in positions:
                        ref_lo, ref_hi = bounds_at(position+offsets, 1000/(128*scale))
                        means.append(np.maximum(min_span, ref_hi-ref_lo).mean())
                    gains = np.minimum(1, np.asarray(means)/np.maximum(min_span, hi-lo))
                    # Use the measured, unattenuated +5 foreground range on
                    # the SAME time footprint, expanded by one reference pixel
                    # for its original lattice integration. No constant R cap
                    # or assumed cross-zoom byte equality enters this oracle.
                    ref_pixels = reference_x+(np.array([left, right])-reference_time)*128*reference_scale
                    start, end = math.floor(ref_pixels[0])-1, math.ceil(ref_pixels[1])+2
                    self.assertGreaterEqual(start, 0)
                    self.assertLessEqual(end, len(reference_row))
                    reference = reference_row[start:end].astype(float)
                    low = decode(np.maximum(0, reference.min(axis=0)-.5)/255)
                    high = decode(np.minimum(255, reference.max(axis=0)+.5)/255)
                    knots = np.r_[left, lattice[(lattice>left*pixel_rate*4)
                                               & (lattice<right*pixel_rate*4)]/(pixel_rate*4), right]
                    weight = np.maximum(abs(lo), abs(hi))
                    predicted = []
                    for foreground, margin in ((low, -.004), (high, .004)):
                        # .004 is the independently checked dense-vs-bounded
                        # area-integration error, not a display-code tolerance.
                        color = encode(foreground*np.clip(gains+margin, 0, 1)[:, None])
                        profile = np.column_stack([
                            np.interp(knots, lattice/(pixel_rate*4), color[:, c]*weight)
                            for c in range(3)])
                        profile /= np.interp(knots, lattice/(pixel_rate*4), weight)[:, None]
                        predicted.append(np.trapezoid(profile, knots, axis=0)*pixel_rate*255)
                    return np.array(predicted), reference[:, 2].min()

                rejected_uncalibrated = False
                rejected_unfiltered = False
                for zoom in (32, 48, 64):
                    pixel_time, scale, _, _ = evidence[zoom]
                    pixel_rate = zoom*scale
                    # Each backing pixel integrates a separate signed profile.
                    # B blends the resulting display codes, including dark gaps.
                    taps, references = zip(*(pixel_bounds(
                        pixel_time+dx/pixel_rate, pixel_rate, scale) for dx in (-1, 0, 1)))
                    predicted = (taps[0]+2*taps[1]+taps[2])/4
                    actual = palettes[zoom]
                    # One final code plus the reference's half-code intervals;
                    # intensity AND linear-RGB hue must fit the same gain ray.
                    self.assertTrue(np.all(actual>=predicted[0]-1),
                                    (zoom, actual, predicted, taps))
                    self.assertTrue(np.all(actual<=predicted[1]+1),
                                    (zoom, actual, predicted, taps))
                    rejected_uncalibrated |= min(references)>predicted[1][2]+1
                    rejected_unfiltered |= np.any(actual>taps[1][1]+1) or np.any(actual<taps[1][0]-1)
                self.assertTrue(rejected_unfiltered,
                                'the transient must distinguish the three-tap resolve from its center')
                self.assertTrue(rejected_uncalibrated,
                                'the independent intensity bounds must reject omitted calibration')

    def _zoom_body_packet_frames(self, bounds, *, modes=('BLUE', 'RGB'), phase=0.,
                                 zooms=(32, 48, 64, 92)):
        """Actual presented synthetic signed packets, without audio/source IO."""
        import numpy as np

        self.host.resize(800, 205)
        self.app.processEvents()
        generation = getattr(self, '_zoom_body_generation', 690) + 1
        self._zoom_body_generation = generation
        self.assertTrue(self.deck.begin_track(generation))
        divisors = [1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64]
        counts = [(40000 + divisor - 1)//divisor for divisor in divisors]
        minimum = [np.full(count, bounds[0], dtype='<i2').tobytes() for count in counts]
        maximum = [np.full(count, bounds[1], dtype='<i2').tobytes() for count in counts]
        overview = dict(_overview_heights=bytes([180])*6000,
            _overview_rgb=bytes([14, 0, 0])*6000, sample_rate=150.)
        detail = dict(_blue_detail=bytes([31])*6000,
            _rgb_detail=bytes.fromhex('e07c')*6000,
            _detail_bands=bytes([60, 45, 30])*6000,
            _audio_detail=dict(rate=1000., base_count=40000,
                mip_divisors=divisors, mip_counts=counts,
                range_min_mips=minimum, range_max_mips=maximum,
                encoding='song-anchored-extrema-i16le-v1'))
        self.assertEqual(self.deck.set_complete_analysis(overview, detail, generation), (True, True))
        frames = {}
        for mode in modes:
            self.deck.set_waveform_mode(mode)
            for zoom in zooms:
                self.deck.set_zoom(zoom)
                self.deck.set_visual_position(20000 + phase*1000/(zoom*2), True)
                QTest.qWait(30)
                self.deck.diagnostic_begin_frame_trace(8, 768, include_overview=True)
                self.deck.request_display()
                self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()['gpu_completed_frames'] == 8)
                self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()['presentation_completed_frames'] == 8)
                output = Path(self.temp.name)/f'{self._testMethodName}-{generation}-{mode}-{zoom}'
                self.deck.diagnostic_finish_frame_trace(output)
                metadata = json.loads((output/'manifest.json').read_text())
                with (output/'frames.csv').open() as stream:
                    rows = list(csv.DictReader(stream))
                actual = [i for i, row in enumerate(rows) if float(row['actual_presented_time']) > 0]
                self.assertTrue(actual, (mode, zoom))
                pixels = np.frombuffer((output/'frames.bgra').read_bytes(), dtype='u1').reshape(
                    len(rows), metadata['crop_height_pixels'], metadata['crop_width_pixels'], 4)
                self.assertEqual(int(rows[actual[-1]]['generation']), generation)
                frames[mode, zoom] = (pixels[actual[-1]].copy(), float(rows[actual[-1]]['drawable_scale']))
        return frames

    def _zoom_body_profile(self, capture):
        import numpy as np

        frame, scale = capture
        y0, y1 = round(56*scale), frame.shape[0]-round(7*scale)
        x = frame.shape[1]//2 + round(60*scale)
        rgb = np.median(frame[y0:y1, x-2:x+3, 2::-1], axis=1)
        occupied = np.max(np.abs(rgb-[13, 14, 18]), axis=1) > 24
        indices = np.flatnonzero(occupied)
        self.assertGreater(len(indices), 0)
        value = rgb/255
        linear = np.where(value <= .04045, value/12.92, ((value+.055)/1.055)**2.4)
        luminance = linear @ np.array([.2126, .7152, .0722])
        center = (indices[0]+indices[-1])/2
        return dict(height=(indices[-1]-indices[0]+1)/scale,
            center=(y0+center+.5)/scale, filled_body=np.count_nonzero(luminance >= .15)/scale,
            top=(y0+indices[0])/scale, bottom=(y0+indices[-1]+1)/scale,
            palette=rgb[round(center)].astype(int).tolist())

    def test_rgb_resize_matches_fresh_colors_at_every_close_zoom(self):
        """Height-dependent RGB occupancy cannot survive a main-lane resize."""
        import numpy as np

        generation = 739
        self.assertTrue(self.deck.begin_track(generation))
        self.deck.set_waveform_mode('RGB')
        minimum = np.zeros(40000, dtype='<i2')
        maximum = np.zeros(40000, dtype='<i2')
        minimum[::4], maximum[::4] = -4000, 8000
        divisors = [1, 2, 4, 8, 16, 32, 64]
        lows = [minimum.reshape(-1, d).min(axis=1).astype('<i2').tobytes()
                for d in divisors]
        highs = [maximum.reshape(-1, d).max(axis=1).astype('<i2').tobytes()
                 for d in divisors]
        overview = dict(_overview_heights=bytes([180])*6000,
            _overview_rgb=bytes([14, 0, 0])*6000, sample_rate=150.)
        detail = dict(_blue_detail=bytes([31])*6000,
            _rgb_detail=struct.pack('>H', (7 << 13) | (31 << 2))*6000,
            _detail_bands=bytes([60, 45, 30])*6000,
            _audio_detail=dict(rate=1000., base_count=40000,
                mip_divisors=divisors, mip_counts=[40000//d for d in divisors],
                range_min_mips=lows, range_max_mips=highs,
                encoding='song-anchored-extrema-i16le-v1'))
        for zoom in (128, 184, 256, 384, 576, 864, 1152, 1500):
            with self.subTest(zoom=zoom):
                self.host.resize(800, 166)
                self.app.processEvents()
                self.assertEqual(self.deck.set_complete_analysis(overview, detail, generation),
                                 (True, True))
                self._capture_zoom_guide_frame(zoom, f'warm-{zoom}')
                self.host.resize(800, 205)
                self.app.processEvents()
                resized, row = self._capture_zoom_guide_frame(zoom, f'resized-{zoom}')
                # Re-upload the identical source at the final height, forcing
                # fresh attributes independently of resize invalidation.
                self.assertEqual(self.deck.set_complete_analysis(overview, detail, generation),
                                 (True, True))
                fresh, fresh_row = self._capture_zoom_guide_frame(zoom, f'fresh-{zoom}')
                self.assertEqual(row['attribute_offset'], fresh_row['attribute_offset'])
                lane = slice(round(60*float(row['drawable_scale'])), -14)
                np.testing.assert_array_equal(resized[lane], fresh[lane])

    def test_blue_rgb_constant_signed_body_keeps_height_center_and_hue_at_every_zoom(self):
        import numpy as np

        zooms = (24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500)
        captures = self._zoom_body_packet_frames((-10000, 18000), zooms=zooms)
        for mode in ('BLUE', 'RGB'):
            reference_frame, scale = captures[mode, 24]
            reference = self._zoom_body_profile(captures[mode, 24])
            lane = slice(round(56*scale), reference_frame.shape[0]-round(7*scale))
            for zoom in zooms:
                body = self._zoom_body_profile(captures[mode, zoom])
                with self.subTest(mode=mode, zoom=zoom, body=body, reference=reference):
                    # A constant source has no new detail to reveal. Zoom
                    # must change neither its extent nor its physical palette.
                    self.assertEqual(body['height'], reference['height'])
                    self.assertEqual(body['filled_body'], reference['filled_body'])
                    self.assertEqual(body['center'], reference['center'])
                    np.testing.assert_array_equal(captures[mode, zoom][0][lane], reference_frame[lane])
                    self.assertGreater(body['top'], 60)
                    self.assertLess(body['bottom'], 194)

    def test_zoom48_quiet_cross_zero_and_one_sided_packets_keep_exact_main_pixels(self):
        import numpy as np

        for bounds in ((-4, 8), (7000, 13000)):
            captures = self._zoom_body_packet_frames(bounds)
            for mode in ('BLUE', 'RGB'):
                frame, scale = captures[mode, 48]
                lane = slice(round(56*scale), frame.shape[0]-round(7*scale))
                for zoom in (32, 64, 92):
                    with self.subTest(bounds=bounds, mode=mode, zoom=zoom):
                        self.assertTrue(np.array_equal(frame[lane], captures[mode, zoom][0][lane]))

    def test_zoom48_broad_body_keeps_three_band_control_pixels_and_fractional_phase_stable(self):
        import numpy as np

        first = self._zoom_body_packet_frames((-10000, 18000), modes=('BLUE', 'RGB', '3BAND'), phase=.375)
        second = self._zoom_body_packet_frames((-10000, 18000), modes=('BLUE', 'RGB', '3BAND'), phase=.875)
        for mode in ('BLUE', 'RGB', '3BAND'):
            for zoom in (32, 48, 64, 92):
                frame, scale = first[mode, zoom]
                lane = slice(round(56*scale), frame.shape[0]-round(7*scale))
                with self.subTest(mode=mode, zoom=zoom):
                    self.assertTrue(np.array_equal(frame[lane], second[mode, zoom][0][lane]))
                    if mode == '3BAND':
                        self.assertTrue(np.array_equal(frame[lane], first[mode, 48][0][lane]))

    def test_zoom48_body_is_continuous_at_both_signed_zero_crossing_boundaries(self):
        import numpy as np

        def center_color(capture, profile):
            frame, scale = capture
            column = frame.shape[1]//2 + round(60*scale)
            row = profile['center']*scale-.5
            return np.array([np.interp(row, np.arange(len(frame)), frame[:,column,channel])
                             for channel in range(3)])

        for amplitude in (12000, 16000):
            for reflected in (False, True):
                captures = {}
                for depth in (0, 1, 2):
                    bounds = (-amplitude, depth) if reflected else (-depth, amplitude)
                    captures[depth] = self._zoom_body_packet_frames(bounds)
                for mode in ('BLUE', 'RGB'):
                    profiles = {depth: {zoom: self._zoom_body_profile(captures[depth][mode,zoom])
                                        for zoom in (32,48,64)} for depth in (0,1,2)}
                    for depth in (1,2):
                        prior = profiles[0][48]
                        current = profiles[depth][48]
                        with self.subTest(amplitude=amplitude, reflected=reflected, mode=mode, depth=depth,
                                          prior=prior, current=current):
                            # The source's own1–2LSB/LUT change already moves
                            # an edge.48mustnot add a finite several-point step.
                            self.assertLessEqual(abs(current['height']-prior['height']),1.5)
                            for zoom in (32,64):
                                before = profiles[0][zoom]
                                after = profiles[depth][zoom]
                                for edge in ('top','bottom','center'):
                                    self.assertAlmostEqual(current[edge]-prior[edge],
                                        after[edge]-before[edge],delta=.5)
                                self.assertLessEqual(float(np.abs(
                                    center_color(captures[depth][mode,48],current)
                                    - center_color(captures[depth][mode,zoom],after)).max()),2)

    def test_rgb_palette_is_not_dimmed_by_zero_compact_height(self):
        import numpy as np

        self.host.resize(800, 166)
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.set_analysis({"heights": [.5] * 300,
                                "colors": [[255, 255, 255]] * 300,
                                "sample_rate": 150.0})
        self.deck.set_audio_detail({
            "rate": 1000.0, "base_count": 2000,
            "mip_divisors": [1], "mip_counts": [2000],
            "range_min_mips": [struct.pack("<2000h", *([-8000] * 2000))],
            "range_max_mips": [struct.pack("<2000h", *([8000] * 2000))],
            "encoding": "song-anchored-extrema-i16le-v1",
        })
        self.deck.set_waveform_mode("RGB")
        self.deck.set_visual_position(500, True)
        palettes = ((7, 0, 0), (0, 7, 0), (0, 0, 7), (7, 7, 0),
                    (7, 0, 7), (0, 7, 7), (7, 7, 7), (0, 6, 2))
        publication = 0
        for zoom in (32, 128):
            self.deck.set_zoom(zoom)
            for red, green, blue in palettes:
                frames = []
                for height in (31, 0):
                    code = (red << 13) | (green << 10) | (blue << 7) | (height << 2)
                    self.assertTrue(self.deck._set_waveform_streams({
                        "_blue_detail": bytes([31]) * 300,
                        "_rgb_detail": code.to_bytes(2, "big") * 300,
                        "_detail_bands": bytes([30, 40, 50]) * 300,
                    }, 150.0))
                    # Capture can arm after an older draw has already taken
                    # its source snapshot. First observe a unique pose set
                    # after this upload: draw reads its pose before taking the
                    # source snapshot, so that shown frame fences this palette.
                    publication += 1
                    target_ms = 500 + publication
                    self.deck.set_visual_position(target_ms, True)
                    expected = round(target_ms*self.deck._sample_rate/1000)
                    self._wait_until(lambda: self.deck.diagnostic_presented_frame() == expected)
                    self.deck.diagnostic_begin_frame_trace(1, 64)
                    self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
                        "presentation_completed_frames"] == 1)
                    output = Path(self.temp.name) / f"palette-{time.time_ns()}"
                    self.deck.diagnostic_finish_frame_trace(output)
                    manifest = json.loads((output / "manifest.json").read_text())
                    frame = np.frombuffer((output / "frames.bgra").read_bytes(), dtype="u1")
                    frames.append(frame.reshape(manifest["crop_height_pixels"], 64, 4))
                # Signed detail owns identical geometry. This also executes the
                # complete production kernel, catching a disconnected helper.
                np.testing.assert_array_equal(frames[0][30:-30, 5:25],
                                              frames[1][30:-30, 5:25])
                self.assertGreater(int(frames[1][30:-30, 5:25, :3].max()), 150)

    def test_synthetic_drawables_translate_and_recenter_at_every_zoom(self):
        """Rendered pixels, not shader strings; no live library/audio fixture."""
        import numpy as np

        audio = Path(self.temp.name) / "render-96s.wav"
        with wave.open(str(audio), "wb") as out:
            out.setnchannels(2); out.setsampwidth(2); out.setframerate(44100)
            out.writeframes(bytes(96 * 44100 * 4))
        before = _sha256(audio)
        self.host.resize(800, 166)
        self.deck.setSource(QUrl.fromLocalFile(str(audio)))
        self._wait_until(lambda: self.deck.duration() >= 96000)
        count = 96 * 150
        self.deck.set_analysis({"heights": [.7] * count,
                                "colors": [[255, 0, 0]] * count,
                                "sample_rate": 150.0})
        rgb = (np.arange(count) // 11) % 3
        # PWV7 owns 3BAND motion. A constant band fixture is correctly
        # translation-invariant even when signed audio detail oscillates.
        band_phase = np.arange(count, dtype=float)
        bands = np.rint(np.column_stack([
            53 + 31*np.sin(band_phase*.23 + phase)
            + 17*np.sin(band_phase*.019 + phase)
            for phase in (0., 1.7, 3.4)
        ])).astype("u1").tobytes()
        self.assertTrue(self.deck._set_waveform_streams({
            "_blue_detail": bytes([24]) * count,
            "_rgb_detail": np.array([0xe07c, 0x03fc, 0x1c7c], dtype="<u2")[rgb].tobytes(),
            "_detail_bands": bands,
        }, 150.0))
        centers = .55 * np.sin(np.arange(96000) * .17)
        self.deck.set_audio_detail({
            "rate": 1000.0, "base_count": 96000,
            "mip_divisors": [1], "mip_counts": [96000],
            "range_min_mips": [np.rint((centers-.08)*32767).astype("<i2").tobytes()],
            "range_max_mips": [np.rint((centers+.08)*32767).astype("<i2").tobytes()],
            "encoding": "song-anchored-extrema-i16le-v1",
        })
        self.deck.sync_view_geometry()
        self.app.processEvents()
        parent_width, _, drawable_width = self.deck.diagnostic_view_geometry()
        scale = drawable_width / parent_width

        last_record = {}
        rgb_frames = {}

        def capture(position):
            self.deck.set_visual_position(position, True)
            QTest.qWait(25)
            self.deck.diagnostic_begin_frame_trace(1, 512)
            self.deck.request_display()
            # Drain callbacks before the synchronous exporter; blocking the Qt
            # event loop early can strand presentation callbacks until timeout.
            self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
                "presentation_completed_frames"] == 1)
            self._wait_until(lambda: self.deck.diagnostic_frame_trace_status()[
                "gpu_completed_frames"] == 1)
            output = Path(self.temp.name) / f"audit-frame-{time.time_ns()}"
            self.deck.diagnostic_finish_frame_trace(output)
            info = json.loads((output / "manifest.json").read_text())
            self.assertEqual(info["gpu_completed_frames"], 1)
            with (output / "frames.csv").open() as handle:
                last_record.clear()
                last_record.update(next(csv.DictReader(handle)))
            return np.frombuffer((output / "frames.bgra").read_bytes(), dtype="u1").reshape(
                info["crop_height_pixels"], 512, 4).copy()

        for mode in ("RGB", "BLUE", "3BAND"):
            self.deck.set_waveform_mode(mode)
            for zoom in (24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500):
                with self.subTest(mode=mode, zoom=zoom):
                    self.deck.set_zoom(zoom)
                    # Include a non-whole-second origin at the reported 864
                    # stop: exact-second phases alone can miss a cell boundary.
                    for base in ((50000, 42704) if zoom == 864 else (50000,)):
                        first = capture(base)
                        first_record = dict(last_record)
                        continuous_geometry = mode == "3BAND" or zoom not in (64, 128, 184, 576, 864)
                        point_rate = round(zoom)
                        common = math.gcd(44100, point_rate)
                        shift = round(point_rate / common * scale)
                        self.assertLessEqual(shift, 128)
                        moved = capture(base + 1000/common)
                        # Preview is audio-frame quantized. Choose travel that is
                        # exactly representable in BOTH samples and logical points,
                        # rather than mistaking rounded preview time for a render bug.
                        # Ignore markers, playhead and grid margins.
                        a = first[30:-30, 5+shift:105+shift, :3].astype(int)
                        b = moved[30:-30, 5:105, :3].astype(int)
                        self.assertLessEqual(int(np.abs(a-b).max()), 2)
                        self.assertGreater(int(a.max()), 40, "blank renders must not pass")
                        if base == 50000:
                            # Stay inside both the physical-pixel wide quantum
                            # and the logical-point close quantum on this screen.
                            # Opaque fill AND fine contour retain their pixels.
                            phase = capture(base + 200.0 / zoom)
                            if continuous_geometry:
                                # Read the rendered frame's own clock ledger:
                                # subpixel travel must follow source samples,
                                # without quantizing back onto physical pixels.
                                frames = (int(last_record['source_frame'])
                                          - int(first_record['source_frame']))
                                expected = frames / 44100 * zoom * scale * 4
                                actual = (float(last_record['attribute_offset'])
                                          - float(first_record['attribute_offset']))
                                self.assertAlmostEqual(actual, expected, delta=.001)
                                self.assertFalse(np.array_equal(
                                    first[30:-30, 5:105, :3],
                                    phase[30:-30, 5:105, :3]))
                            else:
                                np.testing.assert_array_equal(
                                    first[30:-30, 5:105, :3],
                                    phase[30:-30, 5:105, :3])
                        if (zoom <= 384
                                and base == 50000 and not continuous_geometry):
                            # A 0.75-physical-pixel move must advance exactly one
                            # pixel, not remain frozen at the old two-pixel Retina
                            # quantum. The aligned contour must retain its pixels.
                            one_pixel = capture(base + 750.0 / (zoom * scale))
                            delta = np.abs(
                                first[30:-30, 6:106, :3].astype(int)
                                - one_pixel[30:-30, 5:105, :3].astype(int))
                            self.assertLessEqual(int(delta.max()), 2)
                        if mode != "3BAND" and zoom in (576, 864) and base == 50000:
                            # The native reference moves in LOGICAL pixels.
                            # A physical-pixel-only fix still shimmered on Retina;
                            # protect both the hold and one-point boundary.
                            held = capture(base + 400.0 / zoom)
                            np.testing.assert_array_equal(
                                first[30:-30, 5:105, :3], held[30:-30, 5:105, :3])
                            advanced = capture(base + 600.0 / zoom)
                            quantum = round(scale)
                            delta = np.abs(
                                first[30:-30, 5+quantum:105+quantum, :3].astype(int)
                                - advanced[30:-30, 5:105, :3].astype(int))
                            self.assertLessEqual(int(delta.max()), 2)
                            self.assertAlmostEqual(
                                float(last_record['attribute_offset'])
                                - float(first_record['attribute_offset']),
                                scale * 4, delta=.001)
                        capture(0)  # forces a different attribute buffer center
                        returned = capture(base)
                        np.testing.assert_array_equal(first, returned)
                        # Regenerate around a DIFFERENT nearby origin, then return
                        # while retaining that overlapping tile. Returning straight
                        # from zero only recreated the same origin and missed cell
                        # boundary rounding that changed the outline during playback.
                        for origin_offset in (-137.27, 83.47):
                            capture(0)
                            capture(base + origin_offset)
                            overlap = capture(base)
                            delta = np.abs(first.astype(int) - overlap.astype(int))
                            self.assertLessEqual(int(delta.max()), 2,
                                f"overlapping tile changed: {mode} {zoom} {origin_offset}")
                        if mode == "RGB":
                            rgb_frames[zoom, base] = first
                        else:
                            self.deck.set_waveform_mode("RGB")
                            np.testing.assert_array_equal(
                                capture(base), rgb_frames[zoom, base],
                                err_msg=f"RGB changed after {mode} at {zoom}")
                            self.deck.set_waveform_mode(mode)
        self.assertEqual(_sha256(audio), before)

    def test_frame_trace_refuses_file_io_until_playback_stops(self):
        self.deck.setSource(QUrl.fromLocalFile(str(self.audio)))
        self._wait_until(lambda: self.deck.duration() > 0)
        self.deck.diagnostic_begin_frame_trace(2, 64)
        self.deck.play()
        self._wait_until(
            lambda: self.deck.playbackState() == PlaybackState.PLAYING)
        output = Path(self.temp.name) / f"live-trace-{time.time_ns()}"
        with self.assertRaisesRegex(RuntimeError, "could not be finalized"):
            self.deck.diagnostic_finish_frame_trace(output)
        self.deck.pause()
        self.deck.diagnostic_cancel_frame_trace()

    def test_detail_zoom_wakes_one_static_frame_then_sleeps(self):
        self.deck.set_zoom(1536.0)
        self.assertEqual(self.deck.diagnostic_zoom(), 1500.0)
        QTest.qWait(100)
        self.deck.diagnostic_reset_display_stats()
        QTest.qWait(500)
        presentations, _fps, _max_gap_ms = (
            self.deck.diagnostic_display_stats())
        self.assertLessEqual(presentations, 1)

    def test_rekordbox_rgb_expansion_matches_player_palette(self):
        self.assertEqual(NativeDeckBackend._screen_rgb([14, 0, 0]),
                         (252, 0, 0))
        color = NativeDeckBackend._screen_rgb([1, 2, 7])
        self.assertGreaterEqual(max(color), 155)

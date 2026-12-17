"""Real music through CoreAudio transport and complete Metal presentation.

No real application input. Output is muted; these checks do not judge sound or
perceived colour stability. The protected recording is opened read-only.
"""
import csv
import hashlib
import json
import math
from pathlib import Path
import tempfile
import time
import unittest

import numpy as np
from PySide6.QtCore import QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from desktop.native_deck import NativeDeckBackend, PlaybackState
from soundbox import track_analysis
from tests.support.real_media import RealMedia


class RealMediaNative(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='soundbox-real-native-')))
        cls.media = RealMedia.prepare(cls.root)

    def setUp(self):
        self.host = QWidget()
        self.host.resize(800, 166)
        self.host.move(80, 80)
        self.host.show()
        self.host.raise_()
        self.host.activateWindow()
        self.app.processEvents()
        self.deck = NativeDeckBackend(self.host)
        self.deck.set_gain(0)
        self.addCleanup(self.host.deleteLater)
        self.addCleanup(self.host.close)
        self.addCleanup(self.deck.close)

    def wait(self, predicate):
        deadline = time.monotonic()+5
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(2)
        self.assertTrue(predicate(), 'Native operation did not complete')

    def test_beat_jumps_and_collection_search_while_two_native_writers_copy(self):
        from unittest import mock
        from PySide6.QtCore import Qt
        from tests.test_ipod_target_integration import NativeTargetIntegration

        NativeTargetIntegration.setUpClass()
        self.addCleanup(NativeTargetIntegration.tearDownClass)
        devices = NativeTargetIntegration()
        self.addCleanup(devices.doCleanups)
        devices.setUp()
        window = devices.window
        entered, release = devices._held_actual_native_copies()
        for event in release.values():
            self.addCleanup(event.set)
        for path in devices.paths:
            devices.manager.read(path, window._device_profiles[path])
        devices.until(lambda: all(path in window._stock_view_cache for path in devices.paths))
        for path in devices.paths:
            window._begin_stock_ipod_sync(path, [devices.fixture.playlist])
        devices.until(lambda: all(event.is_set() for event in entered.values()))
        window._show_collection()
        audio = self.media.files['wav24']
        original = hashlib.sha256(audio.read_bytes()).digest()
        self.deck.setSource(QUrl.fromLocalFile(str(audio)))
        self.wait(lambda: self.deck.duration() > 0)
        self.deck.play()
        self.wait(lambda: self.deck.position() > 150)
        self.deck.pause()
        self.deck.setPosition(1700)
        self.wait(lambda: abs(self.deck.position() - 1700) <= 1)
        # Use the muted test deck and a known two-beat step. The fixture's
        # normal browser backend is silent and cannot prove actual seeking.
        bar = window.player_bar
        with mock.patch.object(bar, 'player', self.deck):
            bar._deck_volume = 0.0
            bar._playback_available = True
            bar._waveform_ready = True
            bar._pending_autoplay = False
            bar._src_path = str(audio)
            bar._dur = self.deck.duration()
            bar._beat_grid = list(range(0, 6000, 500))
            bar._jump_beats = 2
            bar._on_pos(1700)
            bar._update_transport()
            for i in range(24):
                button = bar.beat_back_btn if i % 2 else bar.beat_forward_btn
                self.assertTrue(button.isEnabled())
                QTest.mouseClick(button, Qt.LeftButton)
                expected = 1700 if i % 2 else 2700
                self.wait(lambda: abs(self.deck.position() - expected) <= 1)
                window.search.setText('' if i % 2 else 'no-match')
                self.assertTrue(all(devices.manager.get(path).busy for path in devices.paths))
            self.deck.play()
            self.wait(lambda: self.deck.position() > 1900)
            bar._on_pos(self.deck.position())
            QTest.mouseClick(bar.beat_forward_btn, Qt.LeftButton)
            self.wait(lambda: self.deck.position() > 2850 and bar.is_playing())
        for event in release.values():
            event.set()
        devices.until(lambda: all(not t.busy and t.request is None for t in devices.manager.targets.values()))
        for path in devices.paths:
            self.assertEqual(devices.manager.get(path).result.copied_tracks, 1)
        self.deck.synchronize()
        self.assertFalse(self.deck._snapshot.error_code)
        self.assertEqual(hashlib.sha256(audio.read_bytes()).digest(), original)

    def test_real_codec_switch_play_pause_seek_and_eof_preserve_audio(self):
        ended = []
        self.deck.endOfMedia.connect(lambda: ended.append(True))
        errors = []
        self.deck.errorOccurred.connect(lambda *_args: errors.append(_args))
        for codec, path in self.media.files.items():
            with self.subTest(codec=codec):
                original = hashlib.sha256(path.read_bytes()).hexdigest()
                facts = self.media.probe(path)
                self.deck.setSource(QUrl.fromLocalFile(str(path)))
                self.wait(lambda: self.deck.duration() > 0 or bool(errors))
                self.assertEqual(errors, [])
                self.assertEqual(self.deck._snapshot.sample_rate, int(facts['sample_rate']))
                # Header and packet clocks bound encoder delay/padding; PCM is exact.
                low, high = sorted((float(facts['duration']), facts['packet_duration']))
                frames = self.deck._snapshot.duration_frames
                self.assertGreaterEqual(frames, math.floor(low*44100))
                self.assertLessEqual(frames, math.ceil(high*44100))
                self.deck.play()
                self.wait(lambda: self.deck.position() > 100)
                self.deck.pause()
                self.assertEqual(self.deck.playbackState(), PlaybackState.PAUSED)
                self.deck.setPosition(1700)
                self.wait(lambda: abs(self.deck.position()-1700) <= 1)
                before = len(ended)
                self.deck.setPosition(self.deck.duration()-10)
                self.deck.play()
                self.wait(lambda: len(ended) == before+1)
                self.deck.synchronize()
                self.assertEqual(len(ended), before+1)
                self.assertEqual(self.deck._snapshot.position_frames, frames)
                self.assertEqual(self.deck._snapshot.error_code, 0)
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), original)

    def test_real_analysis_reaches_complete_presented_frames_in_three_modes_and_zoom_extremes(self):
        source = self.media.files['wav24']
        cache = self.root / 'cache'
        data = track_analysis.analyze_soundfile(source)
        self.assertIsNotNone(track_analysis.store(cache, 'real', source, data))
        overview = {**track_analysis.load_manifest(cache, 'real', source),
                    **track_analysis.load_overview(cache, 'real', source)}
        detail = track_analysis.load_detail(cache, 'real', source, include_spectral=False)
        self.deck.setSource(QUrl.fromLocalFile(str(source)))
        self.wait(lambda: self.deck.duration() > 0)
        for generation, (mode, zoom) in enumerate(
                ((mode, zoom) for mode in ('BLUE', 'RGB', '3BAND') for zoom in (24, 92, 1500)), 1):
            with self.subTest(mode=mode, zoom=zoom):
                self.assertTrue(self.deck.begin_track(generation))
                self.deck.set_waveform_mode(mode)
                self.deck.set_zoom(zoom)
                self.assertEqual(self.deck.set_complete_analysis(overview, detail, generation), (True, True))
                self.deck.set_visual_position(3000, True)
                self.deck.diagnostic_begin_frame_trace(4, 64, include_overview=True)
                self.deck.request_display()
                def completed():
                    status=self.deck.diagnostic_frame_trace_status()
                    return (status['presentation_completed_frames'] == 4
                            and status['gpu_completed_frames'] == 4)
                self.wait(completed)
                output = self.root / f'{mode}-{zoom}'
                self.deck.diagnostic_finish_frame_trace(output)
                manifest = json.loads((output/'manifest.json').read_text())
                with (output/'frames.csv').open() as stream:
                    rows = list(csv.DictReader(stream))
                self.assertEqual(len(rows), 4)
                frames = np.frombuffer((output/'frames.bgra').read_bytes(), dtype=np.uint8).reshape(
                    4, manifest['crop_height_pixels'], 64, 4)
                # An acknowledged dropped drawable has time zero. Require an
                # actual presentation of this generation/pose within the bound,
                # and check every such presented frame, not only a convenient one.
                accepted = [(index,row) for index,row in enumerate(rows)
                            if int(row['generation']) == generation
                            and int(row['source_frame']) == 132300
                            and float(row['actual_presented_time']) > 0]
                self.assertTrue(accepted, 'No actual presentation of the requested real-media surface')
                for index,row in accepted:
                    frame=frames[index,:,:,:3].astype(int)
                    colored = (frame.max(2)-frame.min(2) > 24) & (frame.max(2) > 50)
                    colored[:, 28:36] = False  # The playhead cannot prove a waveform.
                    scale = float(row['drawable_scale'])
                    self.assertTrue(colored[:round(28*scale)].any(), 'Missing real overview')
                    self.assertTrue(colored[round(49*scale):].any(), 'Missing real detail')

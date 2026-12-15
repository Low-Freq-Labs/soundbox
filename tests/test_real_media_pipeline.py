"""Real recording through independent decoding, media headers, cache and export.

This is offline pipeline evidence, not musical-analysis accuracy or visual approval.
"""
import hashlib
from pathlib import Path
import tempfile
import unittest

import numpy as np
import soundfile as sf

from soundbox import track_analysis
from soundbox.media_probe import read_media_header
from soundbox.rockbox_media import RockboxMediaCache
from tests.support.real_media import RealMedia


class RealMediaPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = cls.enterClassContext(tempfile.TemporaryDirectory(prefix='soundbox-real-media-'))
        cls.media = RealMedia.prepare(root)
        cls.original = hashlib.sha256(cls.media.source.read_bytes()).hexdigest()

    @classmethod
    def tearDownClass(cls):
        if hashlib.sha256(cls.media.source.read_bytes()).hexdigest() != cls.original:
            raise AssertionError('Protected real recording changed')

    def test_container_facts_match_independent_ffprobe_for_six_real_music_formats(self):
        for codec, path in self.media.files.items():
            with self.subTest(codec=codec):
                actual = read_media_header(path)
                expected = self.media.probe(path)
                self.assertEqual(actual.sample_rate, int(expected['sample_rate']))
                self.assertEqual(actual.channels, expected['channels'])
                # Lossy container clocks include encoder delay/padding. ffprobe's
                # stream duration trims it; its packet clock independently counts it.
                duration = expected['packet_duration'] if codec in ('mp3', 'aac') else float(expected['duration'])
                self.assertAlmostEqual(float(actual.duration), duration, delta=1/actual.sample_rate)
                self.assertAlmostEqual(float(expected['duration']), 6, delta=1/actual.sample_rate)

    def test_sample_decoding_matches_ffmpeg_and_preserves_channel_order_and_samples(self):
        for codec, path in self.media.files.items():
            if codec == 'aac':
                continue  # AAC belongs to native decoding; libsndfile does not support it.
            with self.subTest(codec=codec):
                actual, rate = sf.read(path, dtype='float32', always_2d=True)
                expected = self.media.pcm(path)
                self.assertEqual(rate, 44100)
                self.assertEqual(actual.shape, (264600, 2))
                self.assertGreater(float(np.sqrt(np.mean(expected**2))), .01)
                self.assertGreater(float(np.max(np.abs(expected[:, 0]-expected[:, 1]))), .01)
                # Independent decoders may differ by one 16-bit PCM step for MP3.
                np.testing.assert_allclose(actual, expected, rtol=0,
                                           atol=1/32768 if codec == 'mp3' else 0)

    def test_real_music_analysis_publishes_complete_cache_and_detects_corruption(self):
        with tempfile.TemporaryDirectory(prefix='soundbox-real-cache-') as area:
            cache = Path(area)
            for codec in ('wav24', 'flac24', 'mp3'):
                with self.subTest(codec=codec):
                    path = self.media.files[codec]
                    original = path.read_bytes()
                    data = track_analysis.analyze_soundfile(path)
                    self.assertIsNotNone(data)
                    record = track_analysis.store(cache, codec, path, data)
                    self.assertIsNotNone(record)
                    self.assertTrue(track_analysis.verify_complete(cache, codec, path))
                    loaded = track_analysis.load(cache, codec, path)
                    self.assertIsNotNone(loaded)
                    self.assertGreater(len(loaded['_overview_heights']), 0)
                    self.assertGreater(loaded['_audio_detail']['base_count'], 0)
                    self.assertEqual(path.read_bytes(), original)
                    raw = bytearray(record.read_bytes())
                    raw[-1] ^= 1
                    record.write_bytes(raw)
                    self.assertFalse(track_analysis.verify_complete(cache, codec, path))
                    self.assertIsNone(track_analysis.load(cache, codec, path))

    def test_retagged_export_preserves_real_decoded_audio_and_original_bytes(self):
        from mutagen.mp3 import MP3
        source = self.media.files['mp3']
        original = source.read_bytes()
        with tempfile.TemporaryDirectory(prefix='soundbox-real-export-') as area:
            cache = RockboxMediaCache(Path(area))
            plan = cache.plan(source, title='東京 — Saved title', artist='Saved artist')
            prepared = cache.materialize(plan)
            tags = MP3(prepared.payload)
            self.assertEqual(str(tags['TIT2']), '東京 — Saved title')
            self.assertEqual(str(tags['TPE1']), 'Saved artist')
            np.testing.assert_array_equal(self.media.pcm(prepared.payload), self.media.pcm(source))
            self.assertEqual(source.read_bytes(), original)
            cache.discard(prepared)

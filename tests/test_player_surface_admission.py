"""Complete waveform readiness requires the native uploader's actual receipt."""
from types import MethodType, SimpleNamespace
import unittest
from unittest import mock

from desktop.native_deck import NativeDeckBackend


class SurfaceAdmission(unittest.TestCase):
    def backend(self, accepted):
        library = mock.Mock()
        for name in (
                'sb_deck_set_audio_detail_range_mips_i16_for_generation',
                'sb_deck_set_audio_detail_polarity_range_u16_i16_for_generation',
                'sb_deck_set_audio_detail_polarity_u16_for_generation',
                'sb_deck_set_audio_detail_u16_for_generation',
                'sb_deck_set_audio_detail_for_generation',
                'sb_deck_set_audio_detail'):
            getattr(library, name).return_value = int(accepted)
        backend = SimpleNamespace(_lib=library, _handle=1, _analysis_generation=7)
        backend._set_audio_detail = MethodType(NativeDeckBackend._set_audio_detail, backend)
        return backend

    def formats(self):
        unsigned = dict(rate=1000., encoding='linear-u16le', heights=b'\xff\x7f')
        polarity = {**unsigned, 'lower_heights': b'\x00\x40'}
        return (
            dict(rate=1000., encoding='song-anchored-extrema-i16le-v1',
                 range_min_mips=[b'\x00\xc0'], range_max_mips=[b'\xff\x7f'],
                 mip_divisors=[1], mip_counts=[1], base_count=1),
            {**polarity, 'range_min': b'\x00\xc0', 'range_max': b'\xff\x7f'},
            polarity, unsigned, dict(rate=1000., heights=b'\x80'))

    def test_each_supported_format_propagates_acceptance_and_refusal(self):
        for detail in self.formats():
            for accepted in (False, True):
                with self.subTest(encoding=detail, accepted=accepted):
                    backend = self.backend(accepted)
                    self.assertIs(backend._set_audio_detail(detail, 7), accepted)
                    self.assertIs(NativeDeckBackend.set_audio_detail(backend, detail, 7), accepted)
        backend = self.backend(True)
        backend._analysis_generation = 0
        self.assertIs(backend._set_audio_detail(dict(rate=1000., heights=b'\x80')), True)
        backend._lib.sb_deck_set_audio_detail.assert_called_once()

    def test_missing_or_malformed_detail_cannot_acknowledge_a_surface(self):
        for detail in (None, {}, {'rate': 0, 'heights': b'\x80'},
                       {'rate': 1000, 'heights': b''},
                       {**self.formats()[0], 'mip_counts': [2]}):
            with self.subTest(detail=detail):
                backend = self.backend(True)
                self.assertIs(backend._set_audio_detail(detail), False)
                self.assertEqual(backend._lib.mock_calls, [])

    def test_bands_and_previews_cannot_conceal_rejected_audio_detail(self):
        for accepted in (False, True):
            with self.subTest(accepted=accepted):
                backend = self.backend(accepted)
                backend.set_overview = lambda *_: True
                backend.diagnostic_detail_shape = lambda: (1000, 1000.)
                backend._set_waveform_streams = lambda *_: True
                backend._set_blue_preview = lambda *_: True
                backend._set_three_band_preview = lambda *_: True
                result = NativeDeckBackend.set_complete_analysis(
                    backend, {'sample_rate': 150.}, {'_audio_detail': self.formats()[0]}, 7)
                self.assertEqual(result, (True, accepted))
                backend._lib.sb_deck_begin_waveform_update.assert_called_once_with(1)
                backend._lib.sb_deck_end_waveform_update.assert_called_once_with(1)

    def test_modern_palette_failure_cannot_fall_back_to_legacy_bands(self):
        backend = self.backend(True)
        backend.set_overview = lambda *_: True
        backend._set_waveform_streams = mock.Mock(return_value=False)
        backend._set_detail_bands = mock.Mock(return_value=True)
        backend._set_blue_preview = lambda *_: True
        backend._set_three_band_preview = lambda *_: True
        for payload in ({'_blue_detail': b'\xff'}, {'_rgb_detail': b'\x00\x7f'},
                        {'_blue_detail': b'\xff', '_rgb_detail': b'\x00\x7f', '_detail_bands': b'\x01\x02\x03'}):
            with self.subTest(payload=payload):
                result = NativeDeckBackend.set_complete_analysis(backend, {},
                    {**payload, '_audio_detail': self.formats()[0]}, 7)
                self.assertEqual(result, (True, False))
                backend._set_detail_bands.assert_not_called()

    def test_repeated_same_shape_legacy_upload_uses_actual_acknowledgement(self):
        backend = self.backend(True)
        backend.set_overview = lambda *_: True
        backend._set_blue_preview = lambda *_: True
        backend._set_three_band_preview = lambda *_: True
        for _ in range(2):
            self.assertEqual(NativeDeckBackend.set_complete_analysis(
                backend, {}, dict(rate=1000., heights=b'\x80'), 7), (True, True))


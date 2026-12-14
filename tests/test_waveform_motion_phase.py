"""Compile the production presentation pose without opening a native view.

Moving and paused policies have different contracts. Check the pose consumed by
draw(), including its guide clock, rather than only the paused offset helper.
Numerical invariance does not establish physical or perceived colour stability.
"""
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.support.native_source import native_deck_source, native_deck_method

import numpy as np


ROOT = Path(__file__).parents[1]
ZOOMS = (24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500)


def offsets(function):
    program = r'''
#include <cmath>
#include <cstdint>
#include <cstdio>
FUNCTION
int main() {
    for (unsigned mode : {1u, 2u, 3u})
        for (float zoom : {24.f,32.f,48.f,64.f,92.f,128.f,184.f,
                           256.f,384.f,576.f,864.f,1152.f,1500.f})
            for (float scale : {1.f,1.5f,2.f,3.f})
                for (double origin : {0.,42704.,50000.,21600000.})
                    for (int phase=0;phase<33;++phase) {
                        double exact=(origin*zoom*scale/1000.+phase/32.)*4.;
                        int64_t tile=(int64_t)std::floor(exact/128.)*128;
                        double a=waveformAttributeOffset(mode,zoom,scale,exact,tile,4);
                        double b=waveformAttributeOffset(mode,zoom,scale,exact,tile-128,4);
                        printf("%u %.0f %.1f %.17g %lld %.17g %.17g\n",
                            mode,zoom,scale,exact,(long long)tile,a,b);
                    }
}
'''.replace('FUNCTION', function).replace('#include <cstdio>',
                                       '#include <cstdio>\n#include <initializer_list>')
    with tempfile.TemporaryDirectory(prefix='sb-wave-phase-') as area:
        root = Path(area)
        source, binary = root/'phase.cpp', root/'phase'
        source.write_text(program)
        subprocess.run(['clang++', '-std=c++17', str(source), '-o', str(binary)],
                       check=True, capture_output=True, text=True)
        result = subprocess.run([str(binary)], check=True, capture_output=True, text=True)
    return np.array([list(map(float, row.split())) for row in result.stdout.splitlines()])


class WaveformMotionPhase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = native_deck_source()
        cls.function = 'static inline double waveformAttributeOffset(' + source.split(
            'static inline double waveformAttributeOffset(', 1)[1].split('\n}', 1)[0] + '\n}'
        cls.values = offsets(cls.function)

    def test_paused_rgb_stops_hold_then_advance_one_physical_pixel(self):
        rows = self.values[(self.values[:, 0] == 2)
                           & np.isin(self.values[:, 1], (64, 128, 184))]
        expected = np.floor(rows[:, 3]/4 + .5)*4 - rows[:, 4]
        np.testing.assert_array_equal(rows[:, 5], expected)
        self.assertLessEqual(np.max(np.abs(rows[:, 5]+rows[:, 4]-rows[:, 3])), 2)
        # Both sides of every half-pixel boundary must occur, including Retina.
        self.assertTrue(np.any(np.diff(rows[:, 5]) == 4))

    def test_paused_blue_follows_rgb_and_three_band_keeps_continuous_phase(self):
        rows = self.values
        continuous = (rows[:, 0] == 3) | ~np.isin(rows[:, 1], (64, 128, 184, 576, 864))
        quantum = 4*np.where(rows[:, 1] <= 384, 1, rows[:, 2])
        expected = np.where(continuous, rows[:, 3],
                            np.floor(rows[:, 3]/quantum+.5)*quantum)-rows[:, 4]
        np.testing.assert_allclose(rows[:, 5], expected, atol=1e-6, rtol=0)
        self.assertEqual(set(rows[:, 1]), set(ZOOMS))
        np.testing.assert_array_equal(rows[rows[:, 0] == 1, 1:],
                                      rows[rows[:, 0] == 2, 1:])
        bands = rows[rows[:, 0] == 3]
        np.testing.assert_array_equal(bands[:, 5], bands[:, 3]-bands[:, 4])

    def test_overlapping_tile_origins_preserve_the_display_coordinate(self):
        np.testing.assert_array_equal(self.values[:, 6]-128, self.values[:, 5])

    def test_original_fractional_policy_fails_the_reported_stop_contract(self):
        mutation = self.function.replace(
            '(mode == 1 || mode == 2)\n        && (zoom == 64.0f || zoom == 128.0f || zoom == 184.0f)', 'false')
        self.assertNotEqual(mutation, self.function)
        rows = offsets(mutation)
        rows = rows[(rows[:, 0] == 2) & np.isin(rows[:, 1], (64, 128, 184))]
        expected = np.floor(rows[:, 3]/4+.5)*4-rows[:, 4]
        self.assertGreater(np.count_nonzero(np.abs(rows[:, 5]-expected) > .1), 100)


def presentation_errors(functions):
    """Compare the final pose with the frozen pre-refactor draw arithmetic."""
    program = r'''
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <initializer_list>
FUNCTIONS
int main() {
    unsigned cases=0, frameChanges=0, attributeChanges=0, movingCases=0;
    unsigned nonTieChanges=0, standardScaleChanges=0, nonIntegerPixels=0;
    double maxLegacyPixelChange=0;
    double maxClockPixelError=0, maxPixelTravelError=0, maxTileError=0;
    for (unsigned mode : {0u,1u,2u,3u})
    for (bool moving : {false,true})
    for (float zoom : {24.f,32.f,48.f,64.f,92.f,128.f,184.f,
                      256.f,384.f,576.f,864.f,1152.f,1500.f})
    for (float scale : {1.f,1.5f,2.f,3.f})
    for (double rate : {44100.,48000.,96000.})
    for (double origin : {0.,3.,12.,20.,50.123,21600.})
    for (int phase=0;phase<65;++phase) {
        const double physicalRate=zoom*scale;
        const double exactFrame=(origin+phase/64./physicalRate)*rate;
        const double exactCenter=exactFrame/rate*double(zoom)*double(scale)*4.;
        const int64_t tile=int64_t(std::floor(exactCenter/128.))*128;
        const auto pose=waveformPresentationPose(mode,moving,zoom,scale,
                                                exactFrame,rate,4);
        // Frozen build-211 rules, including the final moving override.
        double oldFrame=exactFrame;
        const bool middle=(mode==1||mode==2)&&(zoom==64||zoom==128||zoom==184);
        const bool logical=(mode==1||mode==2)&&(zoom==576||zoom==864);
        const bool continuous=mode!=0&&!middle&&!logical;
        const double quantum=4.*(zoom<=384?1.:double(scale));
        double oldCenter=continuous?exactCenter:std::round(exactCenter/quantum)*quantum;
        if(moving&&(mode==1||mode==2)) {
            oldFrame=std::round(exactFrame/rate*physicalRate)/physicalRate*rate;
            oldCenter=std::round(exactCenter/4.)*4.;
            const double pixel=pose.attributeCenter/4.;
            maxClockPixelError=std::max(maxClockPixelError,
                std::abs(pose.frame/rate*physicalRate-pixel));
            maxPixelTravelError=std::max(maxPixelTravelError,
                std::abs(pixel-exactCenter/4.));
            nonIntegerPixels+=pixel!=std::round(pixel);
            ++movingCases;
        }
        frameChanges+=pose.frame!=oldFrame;
        const bool attributeChanged=float(pose.attributeCenter-double(tile))
                                   !=float(oldCenter-double(tile));
        attributeChanges+=attributeChanged;
        if(attributeChanged) {
            const double exactPixel=exactCenter/4.;
            nonTieChanges+=!moving||(mode!=1&&mode!=2)
                ||std::abs(exactPixel-std::floor(exactPixel)-.5)>1e-7;
            standardScaleChanges+=scale==1||scale==2;
            maxLegacyPixelChange=std::max(maxLegacyPixelChange,
                std::abs(pose.attributeCenter-oldCenter)/4.);
        }
        maxTileError=std::max(maxTileError,std::abs(
            (pose.attributeCenter-double(tile-128))-128.
            -(pose.attributeCenter-double(tile))));
        ++cases;
    }
    printf("%u %u %u %u %.17g %.17g %.17g %u %u %u %.17g\n",cases,frameChanges,
        attributeChanges,movingCases,maxClockPixelError,maxPixelTravelError,maxTileError,
        nonTieChanges,standardScaleChanges,nonIntegerPixels,maxLegacyPixelChange);
}
'''.replace('FUNCTIONS', functions)
    with tempfile.TemporaryDirectory(prefix='sb-presentation-pose-') as area:
        source, binary = Path(area)/'pose.cpp', Path(area)/'pose'
        source.write_text(program)
        subprocess.run(['clang++', '-std=c++17', str(source), '-o', str(binary)],
                       check=True, capture_output=True, text=True)
        result = subprocess.run([str(binary)], check=True, capture_output=True, text=True)
    names = ('cases', 'frame_changes', 'attribute_changes', 'moving_cases',
             'clock_error', 'travel_error', 'tile_error', 'non_tie_changes',
             'standard_scale_changes', 'non_integer_pixels', 'legacy_pixel_change')
    return dict(zip(names, map(float, result.stdout.split()), strict=True))


class WaveformPresentationPose(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = (ROOT/'native/deck/WaveformPresentation.h').read_text()
        start = source.index('static inline double waveformAttributeOffset(')
        cls.functions = source[start:]
        cls.result = presentation_errors(cls.functions)

    def test_build211_poses_are_preserved_except_disagreeing_half_pixel_ties(self):
        self.assertEqual(self.result['cases'], 4*2*13*4*3*6*65)
        self.assertEqual(self.result['frame_changes'], 0)
        self.assertEqual(self.result['non_tie_changes'], 0)
        self.assertEqual(self.result['standard_scale_changes'], 0)
        self.assertGreater(self.result['attribute_changes'], 0)
        self.assertEqual(self.result['legacy_pixel_change'], 1)

    def test_moving_waveform_and_guide_clock_share_one_backing_pixel_at_all_zooms(self):
        self.assertEqual(self.result['moving_cases'], 2*13*4*3*6*65)
        self.assertEqual(self.result['non_integer_pixels'], 0)
        self.assertLess(self.result['clock_error'], 1e-7)
        self.assertLessEqual(self.result['travel_error'], .50000001)

    def test_retile_does_not_change_the_presentation_coordinate(self):
        self.assertLess(self.result['tile_error'], 1e-10)

    def test_removing_the_moving_policy_is_detected_outside_paused_special_stops(self):
        mutation = self.functions.replace('moving && (mode == 1u || mode == 2u)', 'false')
        self.assertNotEqual(mutation, self.functions)
        result = presentation_errors(mutation)
        self.assertGreater(result['frame_changes'], 1000)
        self.assertGreater(result['attribute_changes'], 1000)

    def test_draw_consumes_the_pose_for_waveform_guides_cues_and_ruler(self):
        capture = native_deck_method('captureWaveformFrame')
        attributes = native_deck_method('prepareWaveformAttributes')
        draw = native_deck_method('draw')
        self.assertEqual(capture.count('waveformPresentationPose('), 1)
        self.assertIn('setUniformPosition(uniforms, frame.presentation.frame, frame.rate);', capture)
        self.assertIn('rulerPosition(frame.presentation.frame / frame.rate, frame.currentBeat)', capture)
        self.assertEqual(attributes.count('uniforms.waveAttributeCurrentOffset ='), 1)
        self.assertIn('frame.presentation.attributeCenter - static_cast<double>(waveAttributeCenter_)', attributes)
        self.assertIn('captureWaveformFrame(update, size, previewActive, moving, frame)', draw)
        self.assertIn('prepareWaveformAttributes(commands, update.drawable.texture.width, frame)', draw)

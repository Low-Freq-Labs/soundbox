"""Source-level contracts for the runtime-compiled Metal waveform shader."""

from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.support.native_source import (
    native_deck_source, native_deck_method, native_render_path, waveform_shader,
)


class NativeWaveformShader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = native_deck_source()
        cls.source = source
        cls.shader = waveform_shader(source)

    def test_compiled_embedded_program_matches_the_oracle_source_bytes(self):
        # Exercise the real Objective-C++ include/adjacent-literal boundary,
        # rather than assuming our source loader sees the compiled NSString.
        root = Path(__file__).parents[1]
        with tempfile.TemporaryDirectory(prefix='soundbox-embedded-metal-') as area:
            unit = Path(area) / 'embedded.mm'
            binary = unit.with_suffix('')
            unit.write_text('''#include "WaveformShader.h"
#include <cstdio>
int main() { @autoreleasepool {
    NSData *bytes = [soundboxWaveformShaderSource() dataUsingEncoding:NSUTF8StringEncoding];
    return std::fwrite(bytes.bytes, 1, bytes.length, stdout) == bytes.length ? 0 : 1;
}}
''')
            subprocess.run(['clang++', '-std=c++20', '-fobjc-arc', '-framework', 'Foundation',
                            '-I', str(root / 'native'), str(unit), '-o', str(binary)],
                           check=True, capture_output=True, text=True)
            actual = subprocess.check_output([str(binary)])
        self.assertEqual(actual, self.shader.encode())

    def test_every_zoom_uses_one_waveform_fragment_path(self):
        self.assertIn("inline WaveSurface filtered_wave_surface", self.shader)
        self.assertIn(
            "inline float filtered_envelope_coverage", self.shader)
        self.assertEqual(
            self.shader.count("fragment float4 wave_surface_fragment"), 1)
        self.assertNotIn("wave_source_fragment", self.shader)
        self.assertNotIn("wave_display_fragment", self.shader)

    def test_geometry_and_color_share_continuous_lod(self):
        helper = self.shader.split(
            "inline WaveSurface filtered_wave_surface", 1
        )[1].split(
            "inline float filtered_envelope_coverage", 1
        )[0]
        # ONE level. Blending two power-of-two mip lattices scrolled them at
        # the same speed with different quantization, and they beat against
        # each other -- bad edges at exactly the zooms whose fractional LOD
        # sat near 0.62, clean at those near 0.05.
        self.assertIn("biased_lod(lodFootprint, mipCount)", helper)
        self.assertIn("integrated_wave_level(", helper)
        self.assertNotIn("lowLevel", helper)
        self.assertNotIn("highLevel", helper)
        self.assertNotIn("lodMix", helper)

    def test_audio_detail_uses_one_footprint_matched_integer_level(self):
        helper = self.shader.split(
            "inline float filtered_envelope_coverage", 1
        )[1].split(
            "fragment float4 wave_surface_fragment", 1
        )[0]
        self.assertIn(
            "audio_detail_lod(\n"
            "        lodFootprint, divisors, mipCount)", helper)
        self.assertIn("divisors[level]", helper)
        self.assertIn("integrated_envelope_level(", helper)
        self.assertNotIn("lowLevel", helper)
        self.assertNotIn("lodMix", helper)

    def test_current_geometry_keeps_u16_precision_until_display_upload(self):
        self.assertIn(
            "constexpr float kWaveformDisplayExponent = 1.0f;",
            self.source)
        self.assertIn(
            "constexpr float kWaveformDisplayScale = 0.84f;",
            self.source)
        self.assertIn(
            "constexpr float kWaveformVisibilityShoulder = 1.0f / 64.0f;",
            self.source)
        self.assertIn(
            "constexpr float kWaveformVisibilityKnee = 4.0f / 65535.0f;",
            self.source)
        visibility = (Path(__file__).parents[1] / 'native/deck/WaveformPreparation.h').read_text().split(
            'static inline float displayWaveformHeight', 1)[1].split(
                'static inline const std::array', 1)[0]
        self.assertIn("if (encodedHeight == 0)", visibility)
        self.assertIn("return 0.0f;", visibility)
        self.assertIn("1.0f - std::exp(", visibility)
        self.assertIn("ushort upper;", self.shader)
        self.assertIn("ushort lower;", self.shader)
        self.assertIn("short minimum;", self.shader)
        self.assertIn("short maximum;", self.shader)
        self.assertGreaterEqual(self.shader.count("/ 65535.0"), 3)
        self.assertIn("setAudioDetail16(", self.source)
        self.assertIn("setPackedOverview16(", self.source)

    def test_every_lod_integrates_the_physical_pixel_before_blending(self):
        wave = self.shader.split(
            "inline WaveSurface integrated_wave_level", 1
        )[1].split(
            "inline float integrated_envelope_level", 1
        )[0]
        envelope = self.shader.split(
            "inline float integrated_envelope_level", 1
        )[1].split(
            "inline WaveSurface filtered_wave_surface", 1
        )[0]
        for helper in (wave, envelope):
            self.assertIn("const uint tapCount = kIntegrationTaps", helper)
            self.assertIn("for (uint tap = 0; tap < tapCount; ++tap)", helper)
            self.assertIn("integration_offset(tap, tapCount)", helper)
            self.assertIn(
                "baseLocal + offset * sampleFootprint", helper)
        filtered = self.shader.split(
            "inline WaveSurface filtered_wave_surface", 1
        )[1].split(
            "fragment float4 wave_surface_fragment", 1
        )[0]
        self.assertEqual(filtered.count("integrated_wave_level("), 1)
        self.assertEqual(filtered.count("integrated_envelope_level("), 1)

    def test_no_temporal_shutter_blurs_the_moving_waveform(self):
        """The eye tracks a scrolling waveform, so rendered blur only smears.

        Under smooth pursuit the waveform is stationary on the retina and a
        shutter destroys exactly the detail it is meant to protect, while the
        display's own sample-and-hold already supplies persistence blur.
        """
        for banned in (
                "motionIntegration", "MotionIntegration", "tentMix",
                "TentMix", "MotionFootprint",
                "smoothedPresentationInterval_"):
            self.assertNotIn(banned, self.source, f"{banned} came back")
        fragment = self.shader.split(
            "fragment float4 wave_surface_fragment", 1
        )[1].split("vertex Out grid_vertex", 1)[0]
        self.assertIn(
            "waveIntegrationFootprint = waveSpatialFootprint", fragment)
        self.assertIn(
            "audioIntegrationFootprint = audioSpatialFootprint", fragment)

    def test_lod_is_footprint_matched_and_never_negatively_biased(self):
        """A pixel cannot display more than about one envelope value.

        `kLodBias` was 2 -- selecting a mip two levels sharper -- on the
        theory that supersampling buys mip bias back as detail. It does not.
        A negative bias puts four to eight independent values under one
        physical pixel; the surplus becomes content above the pixel Nyquist,
        which is per-frame flicker, not detail. Measured on a real track as
        the share of coverage energy above the pixel Nyquist, bias 2 scored
        0.062 mean / 0.147 worst against bias 0's 0.029 / 0.066, worse at
        every one of the thirteen zooms. This is why the middle zooms were
        fuzzy while both extremes looked fine.
        """
        self.assertIn("constant uint kIntegrationTaps = 8u;", self.shader)
        self.assertIn("constant float kLodBias = 0.0;", self.shader)
        helper = self.shader.split(
            "inline uint biased_lod", 1
        )[1].split("\n}", 1)[0]
        self.assertIn("ceil(log2(max(1.0, lodFootprint)) - kLodBias)", helper)
        self.assertNotIn("floor(log2(", helper)
        self.assertNotIn("round(log2(", helper)
        self.assertIn("0.0, float(mipCount - 1)", helper)
        # At most ONE envelope value per physical pixel. Above that the
        # surplus is the hairy contour that rewrites itself every frame.
        import math
        for zoom in (24, 32, 48, 64, 92, 128, 184, 256, 384, 576,
                     864, 1152, 1536):
            fp = 6300.0 / (zoom * 2.0)
            level = max(0.0, math.ceil(math.log2(max(1.0, fp))))
            per_pixel = fp / 2 ** level
            self.assertLessEqual(
                per_pixel, 1.0,
                f"zoom {zoom} puts {per_pixel:.2f} values under one pixel")

    def test_pixel_taps_stay_flat_weighted(self):
        """A box across the pixel keeps a moving contour crisp, not smeared.

        Only the colour helper still carries weights: silhouette coverage is
        now exact area under the tap profile, which needs no weighting.
        """
        body = self.shader.split(
            "inline WaveSurface integrated_wave_level", 1
        )[1].split("\n}", 1)[0]
        self.assertNotIn("* 0.25", body)
        self.assertIn("const float weight = 1.0;", body)
        self.assertIn("totalWeight += weight", body)
        self.assertIn("/= totalWeight", body)

    def test_midpoint_taps_are_symmetric_about_the_pixel_center(self):
        """count == 4 reproduces {-0.375, -0.125, 0.125, 0.375} exactly."""
        helper = self.shader.split(
            "inline float integration_offset", 1
        )[1].split("\n}", 1)[0]
        self.assertIn(
            "(float(tap) + 0.5) / float(count) - 0.5", helper)
        for tap, expected in enumerate((-0.375, -0.125, 0.125, 0.375)):
            self.assertAlmostEqual((tap + 0.5) / 4 - 0.5, expected)
        offsets = [(t + 0.5) / 8 - 0.5 for t in range(8)]
        self.assertAlmostEqual(sum(offsets), 0.0)

    def test_lod_selection_uses_only_the_spatial_footprint(self):
        """Temporal footprint driving LOD made maximum zoom blocky."""
        wave = self.shader.split(
            "inline WaveSurface filtered_wave_surface", 1
        )[1].split("\n}", 1)[0]
        wave_lod = wave.split("biased_lod(", 1)[1].split(")", 1)[0]
        self.assertIn("lodFootprint", wave_lod)
        self.assertNotIn("integrationFootprint", wave_lod)
        envelope = self.shader.split(
            "inline float filtered_envelope_coverage", 1
        )[1].split("\n}", 1)[0]
        envelope_lod = envelope.split(
            "audio_detail_lod(", 1
        )[1].split(")", 1)[0]
        self.assertIn("lodFootprint", envelope_lod)
        self.assertNotIn("integrationFootprint", envelope_lod)

    def test_early_out_bound_comes_from_a_max_mip_level(self):
        """Pyramid levels are maxima, so a coarse bin bounds every tap."""
        helper = self.shader.split(
            "inline float envelope_span_bound", 1
        )[1].split("\n}", 1)[0]
        self.assertIn(
            "audio_detail_bound_lod(\n"
            "        span, divisors, mipCount)", helper)
        bound_lod = self.shader.split(
            "inline uint audio_detail_bound_lod", 1
        )[1].split("\n}", 1)[0]
        self.assertIn(
            "float(divisors[level]) >= max(1.0, span)", bound_lod)
        self.assertIn("envelope_support_max(", helper)
        self.assertIn(
            "bound = max(bound, upperSide ? supportMax.x : supportMax.y)",
            helper)
        self.assertIn("-halfSpan : halfSpan", helper)
        coverage = self.shader.split(
            "inline float filtered_envelope_coverage", 1
        )[1].split("\n}", 1)[0]
        self.assertIn("envelope_span_bound(", coverage)
        self.assertIn(
            "distance > bound * heightScale + antialias", coverage)

    def test_subpixel_color_is_amplitude_weighted_before_compositing(self):
        wave = self.shader.split(
            "inline WaveSurface integrated_wave_level", 1
        )[1].split(
            "inline float integrated_envelope_level", 1
        )[0]
        self.assertIn("sample.weightedColor * weight", wave)
        self.assertIn("sample.colorWeight * weight", wave)
        fragment = self.shader.split(
            "fragment float4 wave_surface_fragment", 1
        )[1].split(
            "vertex Out grid_vertex", 1
        )[0]
        self.assertGreaterEqual(
            fragment.count("/ max("), 2)

    def test_direct_fallback_uses_positive_cubic_reconstruction(self):
        """The compact/overview fallback keeps its non-overshooting filter."""
        weights = self.shader.split(
            "inline float4 cubic_bspline_weights", 1
        )[1].split("\n}", 1)[0]
        self.assertIn("(1.0 - 3.0 * t + 3.0 * t2 - t3) / 6.0", weights)
        self.assertIn("(4.0 - 6.0 * t2 + 3.0 * t3) / 6.0", weights)
        self.assertIn(
            "(1.0 + 3.0 * t + 3.0 * t2 - 3.0 * t3) / 6.0", weights)
        self.assertIn("t3 / 6.0", weights)
        for name in ("inline WaveTap wave_tap",
                     "inline EnvelopeTap envelope_tap"):
            body = self.shader.split(name, 1)[1].split("\n}", 1)[0]
            self.assertIn("cubic_bspline_weights(", body)
            self.assertIn(
                "for (int support = -1; support <= 2; ++support)", body)
            self.assertNotIn("mix(", body)

        # The four-tap kernel is a convex combination at every phase: it
        # cannot invent a negative envelope or overshoot a real peak.
        for step in range(101):
            t = step / 100
            t2 = t * t
            t3 = t2 * t
            reference = (
                (1 - 3 * t + 3 * t2 - t3) / 6,
                (4 - 6 * t2 + 3 * t3) / 6,
                (1 + 3 * t + 3 * t2 - 3 * t3) / 6,
                t3 / 6,
            )
            self.assertTrue(all(weight >= 0 for weight in reference))
            self.assertAlmostEqual(sum(reference), 1.0)

    def test_all_silhouettes_filter_final_coverage(self):
        """The direct fallback integrates coverage, never blended heights.

        The per-tap `pair_coverage` mean was replaced by `profile_coverage`
        because averaging N near-binary tests quantizes an edge to N+1 levels
        and makes the contour wiggle as the taps slide. The fixed song-lattice
        path deliberately interpolates height attributes before calculating
        final-pixel coverage once; this contract protects the older direct
        fallback and overview path.
        """
        self.assertEqual(
            self.shader.count("inline float profile_coverage"), 1)
        self.assertGreaterEqual(self.shader.count("profile_coverage("), 3)
        self.assertNotIn("pair_coverage", self.shader)
        fallback = self.shader.split(
            "constant uint kIntegrationTaps", 1
        )[1].split(
            "fragment float4 wave_surface_fragment", 1
        )[0]
        self.assertNotIn(".height = mix(", fallback)

    def test_main_lane_uses_a_fixed_song_attribute_lattice(self):
        kernel = self.shader.split(
            "inline WaveAttribute evaluate_wave_attribute", 1
        )[1].split(
            "constant uint kIntegrationTaps", 1
        )[0]
        self.assertIn(
            "device WaveAttribute *attributes [[buffer(5)]]", kernel)
        self.assertIn("detail_lod(", kernel)
        self.assertIn("sharp_wave_tap(", kernel)
        self.assertIn("footprint_envelope_tap(", kernel)
        lod = self.shader.split(
            "inline uint detail_lod", 1
        )[1].split("\n}", 1)[0]
        self.assertIn("ceil(log2(max(1.0, footprint)))", lod)
        self.assertNotIn("floor(log2(", lod)

    def test_attribute_color_retains_its_original_weight(self):
        self.assertIn("float4(lowerHeight, height, 0.0, 0.0)", self.shader)
        self.assertIn("attributes[uint(left)].lowerAndColorWeight", self.shader)
        self.assertIn("attributes[uint(right)].lowerAndColorWeight", self.shader)
        self.assertIn("/ max(attribute.lowerAndColorWeight.y, 0.0001)", self.shader)
        self.assertNotIn("attribute.colorAndUpper.rgb / max(outerHeight", self.shader)

    def test_audio_detail_ladder_avoids_power_of_two_oversmoothing(self):
        native = self.source.split(
            "constexpr std::array<uint32_t, 18>"
            " kAudioDetailMipDivisors", 1
        )[1].split("};", 1)[0]
        self.assertIn("1, 2, 3, 4, 5, 6, 8, 9, 13", native)
        self.assertIn("18, 25, 35, 50, 66, 99, 132, 192, 256", native)
        lod = self.shader.split(
            "inline uint audio_detail_lod", 1
        )[1].split("\n}", 1)[0]
        self.assertIn("footprint * 0.94", lod)
        self.assertIn("float(divisors[level]) >= required", lod)
        self.assertNotIn("log2(", lod)

    def test_audio_detail_mips_preserve_signed_peak_extrema(self):
        builder = native_deck_method('installAudioDetail')
        self.assertIn("peak.minimum = std::min(", builder)
        self.assertIn("peak.maximum = std::max(", builder)
        self.assertIn("peak.upper = std::max(", builder)
        self.assertIn("peak.lower = std::max(", builder)

    def test_mid_zoom_stability_kernel_preserves_close_detail(self):
        kernel = self.shader.split(
            "inline WaveAttribute evaluate_wave_attribute", 1
        )[1].split(
            "constant uint kIntegrationTaps", 1
        )[0]
        self.assertIn(
            "1.0 - smoothstep(\n"
            "        384.0, 576.0, u.pixelsPerSecond)", kernel)
        self.assertIn("sharp_wave_tap(", kernel)
        self.assertIn("const WaveTap smoothWave = wave_tap(", kernel)
        self.assertIn("footprint_envelope_tap(", kernel)
        self.assertNotIn(
            "const EnvelopeTap smoothDetail = envelope_tap(", kernel)
        self.assertIn("upperHeight = signedDetail.maximum;", kernel)

    def test_signed_range_geometry_never_scales_back_to_display_height(self):
        kernel = self.shader.split(
            "inline WaveAttribute evaluate_wave_attribute", 1
        )[1].split(
            "constant uint kIntegrationTaps", 1
        )[0]
        self.assertIn("upperHeight = signedDetail.maximum;", kernel)
        self.assertIn("lowerHeight = signedDetail.minimum;", kernel)
        self.assertIn(
            "height = max(abs(upperHeight), abs(lowerHeight));", kernel)
        self.assertNotIn("displayEnvelopeHeight", kernel)
        self.assertNotIn("authoredScale", kernel)

    def test_canonical_midrange_uses_one_same_lod_filter(self):
        kernel = self.shader.split(
            "inline WaveAttribute evaluate_wave_attribute", 1
        )[1].split(
            "constant uint kIntegrationTaps", 1
        )[0]
        self.assertIn(
            "(u.waveformMode != 3 || u.pixelsPerSecond >= 64.0) && u.pixelsPerSecond < 384.0",
            kernel)
        self.assertNotIn("targeted_stop_filter", self.shader)
        self.assertIn(
            "0.5 / max(1.0, u.pixelsPerSecond * scale)", kernel)
        self.assertIn("waveLocal - waveFilterOffset", kernel)
        self.assertIn("waveLocal + waveFilterOffset", kernel)
        self.assertIn(
            "leftSmoothWave.height\n"
            "            + 2.0 * smoothWave.height\n"
            "            + rightSmoothWave.height", kernel)
        self.assertNotIn("detailFilterOffset", kernel)

    def test_close_kernel_is_interpolating_monotone_cubic(self):
        scalar = self.shader.split(
            "inline float monotone_hermite", 1
        )[1].split("\n}", 1)[0]
        self.assertIn("monotone_slope(d0, d1)", scalar)
        self.assertIn("monotone_slope(d1, d2)", scalar)
        self.assertIn(
            "clamp(value, min(left, right), max(left, right))", scalar)

        values = []
        for phase in (0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0):
            before, left, right, after = 0.2, 0.4, 0.9, 0.7
            d0, d1, d2 = (
                left - before, right - left, after - right)

            def slope(a, b):
                return 0.0 if a * b <= 0 else 2 * a * b / (a + b)

            m0, m1 = slope(d0, d1), slope(d1, d2)
            t, t2, t3 = phase, phase * phase, phase ** 3
            value = (
                (2 * t3 - 3 * t2 + 1) * left
                + (t3 - 2 * t2 + t) * m0
                + (-2 * t3 + 3 * t2) * right
                + (t3 - t2) * m1
            )
            values.append(value)
            self.assertGreaterEqual(value, min(left, right))
            self.assertLessEqual(value, max(left, right))
        self.assertAlmostEqual(values[0], left)
        self.assertAlmostEqual(values[-1], right)

    def test_all_zooms_use_oversampled_song_attributes(self):
        native = self.source
        self.assertIn(
            "attributeSamplesPerPixel =\n"
            "        kWaveAttributeSmoothSamplesPerPixel;", native)
        self.assertNotIn("kWaveAttributeStableZoom", native)
        fragment = self.shader.split(
            "if (u.waveAttributeValid != 0", 1
        )[1].split(
            "const float secondOffset", 1
        )[0]
        self.assertIn("mix(", fragment)
        self.assertNotIn("round(tileX)", fragment)

    def test_attribute_surface_stores_premultiplied_color_not_coverage(self):
        kernel = self.shader.split(
            "inline WaveAttribute evaluate_wave_attribute", 1
        )[1].split(
            "constant uint kIntegrationTaps", 1
        )[0]
        self.assertIn(
            "return {float4(color * height, upperHeight)", kernel)
        self.assertIn(
            "float4(lowerHeight, height, 0.0, 0.0)", kernel)
        self.assertNotIn("profile_coverage(", kernel)
        self.assertNotIn("vivid_wave_coverage(", kernel)

        fragment = self.shader.split(
            "if (u.waveAttributeValid != 0", 1
        )[1].split(
            "const float secondOffset", 1
        )[0]
        self.assertIn(
            "weightedColor +=\n"
            "                (attributeColors[i] + attributeColors[i + 1])",
            fragment)
        self.assertNotIn(
            "weightedColor += attribute.colorAndUpper.rgb"
            " * attribute.colorAndUpper.a * weight",
            fragment)
        fragment = self.shader.split(
            "if (u.waveAttributeValid != 0", 1
        )[1].split(
            "const float secondOffset", 1
        )[0]
        self.assertIn(
            "constant uint kAttributeProfileCapacity = 7u;", self.shader)
        self.assertIn("linear_attribute(", fragment)
        self.assertIn(
            "positioned_profile_coverage(\n"
            "            heights, profilePositions, profileCount", fragment)
        self.assertIn("const float firstKnot = floor(leftTile) + 1.0", fragment)
        self.assertNotIn("leftTile + samplesPerPixel * float(i) * 0.25", fragment)
        self.assertIn("saturate(coverage)", fragment)

    def test_edge_coverage_is_continuous_not_a_tap_average(self):
        """A quantized edge is what "wiggly moving edges" actually is."""
        helper = self.shader.split(
            "inline float profile_coverage", 1
        )[1].split("\n}", 1)[0]
        # Exact linear crossing between adjacent taps, with a one-pixel
        # vertical band as the floor so a flat segment still antialiases.
        self.assertIn("(hi + band - threshold) / max(hi - lo, 2.0 * band)",
                      helper)
        self.assertIn("float(count - 1)", helper)
        for name in (
                "inline WaveSurface integrated_wave_level",
                "inline float integrated_envelope_level"):
            body = self.shader.split(name, 1)[1].split("\n}", 1)[0]
            self.assertIn("float heights[kIntegrationTaps]", body)
            self.assertIn("profile_coverage(", body)

    def test_composite_is_opaque_without_an_outer_ghost(self):
        fragment = self.shader.split(
            "fragment float4 wave_surface_fragment", 1
        )[1].split(
            "vertex Out grid_vertex", 1
        )[0]
        self.assertGreaterEqual(fragment.count(", 1.0);"), 2)
        self.assertNotIn("bodyCoverage", self.shader)
        self.assertNotIn("outerAlpha", self.shader)

    def test_thin_waveform_color_is_vivid_without_expanding_height(self):
        helper = self.shader.split(
            "inline float vivid_wave_coverage", 1
        )[1].split(
            "vertex Out wave_surface_vertex", 1
        )[0]
        self.assertIn("saturate(coverage)", helper)
        self.assertIn("1.0 - inverse * inverse * inverse", helper)
        self.assertNotIn("max(coverage", helper)
        self.assertNotIn(".height", helper)
        self.assertGreaterEqual(
            self.shader.count("vivid_wave_coverage("), 2)

    def test_scrolling_lane_does_not_apply_overview_vividness(self):
        fragment = self.shader.split(
            "fragment float4 wave_surface_fragment", 1
        )[1].split(
            "vertex Out grid_vertex", 1
        )[0]
        self.assertEqual(fragment.count("saturate(coverage)"), 2)
        self.assertIn("resolve_interval_surface(", fragment)
        self.assertIn(
            "encodedBackground * (1.0 - interval.coverage)\n"
            "                    + interval.premultipliedColor",
            fragment,
        )
        self.assertNotIn("scrolling_wave_coverage", self.shader)
        # The small overview stays vivid; the scrolling lane uses physical
        # coverage at every zoom. Height and hue reconstruction are untouched.
        self.assertIn(
            "vivid_wave_coverage(surface.coverage)", fragment)

    def test_beat_grid_has_edge_ticks_and_spacing_based_close_guides(self):
        native = native_deck_source()
        self.assertIn("beats[index + 1] - beats[index]", native)
        self.assertIn("beats[index] - beats[index - 1]", native)
        self.assertIn("v[i].beatKind = downbeat ? 2u : 1u;", native)
        vertex = self.shader.split("vertex Out grid_vertex", 1)[1].split(
            "fragment float4 deck_fragment", 1)[0]
        guide = vertex.split("if (gridLine) {", 1)[1].split("else if (p.beatKind == 3u)", 1)[0]
        self.assertIn("p.beatKind == 1u || p.beatKind == 2u", vertex)
        self.assertIn("smoothstep(64.0, 384.0, u.pixelsPerSecond)", guide)
        self.assertIn("smoothstep(128.0, 256.0, u.pixelsPerSecond)", guide)
        self.assertIn("p.lineHalfWidthPoints * zoomFocus", guide)
        self.assertIn("0.45 * contrastFocus", guide)
        self.assertIn("outlinePoints = 0.5 * contrastFocus", guide)
        self.assertIn("extraHalfWidth + outlinePoints", guide)
        self.assertIn("p.lineDistancePoints < 0.0 ? -expansion : expansion", guide)
        self.assertIn("p.xOffsetPixels += edgeShift;", guide)
        self.assertIn("p.lineDistancePoints += edgeShift;", guide)
        self.assertIn("p.lineHalfWidthPoints += extraHalfWidth;", guide)
        self.assertIn("gridInterior = u.pixelsPerSecond <= 128.0\n            ? 0.0", guide)
        self.assertIn("mix(downbeat ? 0.92 : 0.88, 1.0, contrastFocus)", guide)
        self.assertIn("p.r = 1.0; p.g = 1.0; p.b = 1.0;", guide)
        beat_upload = native_deck_method('addBeatGrid')
        self.assertIn("0.0f, kZoomTop + 5.0f", beat_upload)
        self.assertIn("-4.0f, kZoomTop, 4.0f, kZoomTop", beat_upload)
        self.assertIn("-4.0f, -0.01f, 4.0f, -0.01f", beat_upload)
        self.assertIn("0.0f, -5.0f", beat_upload)
        self.assertIn("125.0f / 255.0f, 132.0f / 255.0f,", beat_upload)
        self.assertIn("148.0f / 255.0f, 1.0f", beat_upload)
        self.assertIn("float outlinePoints = 0.0;", vertex)
        self.assertIn("float2(gridInterior, gridLine ? float(p.beatKind) : 0.0)", vertex)
        cue_stem = vertex.split("else if (p.beatKind == 3u) {", 1)[1].split("}", 1)[0]
        self.assertIn("smoothstep(128.0, 256.0, u.pixelsPerSecond)", cue_stem)
        self.assertIn("p.lineHalfWidthPoints = cueHalfWidth;", cue_stem)
        self.assertIn("hotCueMillis[firstCue] == p.songMillis", guide)
        self.assertIn("p.a = 0.0;", guide)
        self.assertNotIn("outlinePoints", cue_stem)
        cue_upload = native.split("const size_t stemStart = markers.size();", 1)[1].split(
            "addCueLetter(", 1)[0]
        self.assertIn("markers[vertex].beatKind = 3u;", cue_upload)
        self.assertIn("p.lineDistancePoints * max(1.0, u.drawableScale)", vertex)
        self.assertIn("p.lineHalfWidthPoints * max(1.0, u.drawableScale)", vertex)
        self.assertIn("outlinePoints * max(1.0, u.drawableScale)", vertex)
        self.assertIn("const float fringe = analyticVertical ? 0.5f : 0.0f;", native)
        grid = self.shader.split("fragment float4 deck_fragment", 1)[1]
        self.assertIn("if (in.beatStyle.y > 0.0)", grid)
        self.assertIn("min(in.laneY, in.laneHeight - in.laneY)", grid)
        self.assertIn("const float interior = in.beatStyle.x;", grid)
        self.assertIn("const float halfWidth = downbeat ? 0.55f : 0.45f;", native)
        self.assertIn("alpha *= max(tick, interior);", grid)
        self.assertIn("downbeat ? 3.5 : 2.5, downbeat ? 4.0 : 3.0, edgeDistance", grid)
        self.assertIn("in.lineHalfWidthPixels + 0.5 - abs(in.lineDistancePixels)", grid)
        self.assertIn("in.lineHalfWidthPixels + in.lineOutlinePixels + 0.5", grid)
        self.assertIn("float3(5.0, 6.0, 8.0) / 255.0", grid)
        self.assertIn("rim * (coverage - coreCoverage)", grid)


    def test_blue_rgb_vertical_scale_is_constant_while_three_band_keeps_its_headroom(self):
        fragment = self.shader.split("fragment float4 wave_surface_fragment", 1)[1]
        self.assertIn("const float verticalPadding = surface_waveform_mode(u) == 1 || surface_waveform_mode(u) == 2", fragment)
        self.assertIn("? 2.0 : mix(2.0, 4.0, smoothstep(256.0, 384.0, u.pixelsPerSecond))", fragment)
        self.assertIn("(u.heightPoints - 49.0) * 0.5 - verticalPadding", fragment)

    def test_signed_detail_uses_one_physical_footprint_and_finest_source_curve(self):
        kernel = self.shader.split("inline WaveAttribute evaluate_wave_attribute", 1)[1]
        signed = kernel.split("const float detailFootprint =", 1)[1].split(
            "// Thicken only the main PWV7", 1)[0]
        self.assertIn("/ max(1.0, u.pixelsPerSecond * scale)", signed)
        self.assertIn("footprint_envelope_tap(", signed)
        self.assertIn("u.audioDetailMipOffsets[0]", signed)
        self.assertIn("u.audioDetailMipCounts[0], u.audioDetailMipDivisors[0]", signed)
        self.assertIn("u.audioDetailRangeOffset, u.audioDetailRangeLeafCount", signed)
        # Zoom changes the footprint continuously; it never selects a new
        # signed curve, gain or interpolation policy at a particular stop.
        self.assertNotIn("audio_detail_lod(", signed)
        self.assertNotIn("u.pixelsPerSecond ==", signed)
        self.assertNotIn("u.pixelsPerSecond >=", signed)
        self.assertNotIn("upperHeight +=", signed)
        self.assertNotIn("lowerHeight -=", signed)
        self.assertNotIn("detailFootprint * 4.0", kernel)

    def test_scrolling_grid_lines_use_analytic_subpixel_coverage(self):
        native = native_deck_source()
        helper = native_deck_method('addGridRect', as_member=True)
        self.assertIn("bool analyticVertical = false", helper)
        self.assertIn("const float fringe = analyticVertical ? 0.5f", helper)
        self.assertIn("lineX0, lineHalf", helper)
        self.assertEqual(native.count("1.0f, false, true);"), 2)

        grid = self.shader.split(
            "vertex Out grid_vertex", 1
        )[1].split(
            ")METAL\"", 1
        )[0]
        self.assertIn(
            "p.lineDistancePoints * max(1.0, u.drawableScale)", grid)
        self.assertIn(
            "p.lineHalfWidthPoints * max(1.0, u.drawableScale)", grid)
        self.assertIn(
            "in.lineHalfWidthPixels + 0.5 - abs(in.lineDistancePixels)", grid)
        self.assertIn("alpha *= coverage", grid)
        self.assertIn(
            "display_srgb_to_linear(in.color.rgb)", grid)
        self.assertNotIn("round(", grid)

    def test_srgb_attachment_encodes_final_rgb_blend_and_linear_blue_grid(self):
        native = native_deck_source()
        self.assertIn(
            "metalLayer_.pixelFormat = MTLPixelFormatBGRA8Unorm_sRGB",
            native,
        )
        self.assertIn(
            "CGColorSpaceCreateWithName(kCGColorSpaceDisplayP3)", native)
        self.assertIn("metalLayer_.colorspace = displayP3", native)
        self.assertIn(
            "pass.colorAttachments[0].clearColor = MTLClearColorMake(\n"
            "        0.004024717, 0.004391442, 0.006048833, 1.0)",
            native,
        )
        self.assertIn("inline float3 display_srgb_to_linear", self.shader)
        fragment = self.shader.split(
            "fragment float4 wave_surface_fragment", 1
        )[1].split(
            "vertex Out grid_vertex", 1
        )[0]
        self.assertGreaterEqual(
            fragment.count("display_srgb_to_linear("), 4)
        self.assertNotIn("displayCoverage", self.shader)

    def test_three_band_palette_keeps_its_own_native_layers_and_detail(self):
        evaluator = self.shader.split('inline WaveAttribute evaluate_wave_attribute', 1)[1].split(
            'constant uint kIntegrationTaps', 1)[0]
        self.assertIn('const WaveTap sharpWave = u.waveformMode == 3', evaluator)
        self.assertIn('? three_band_detail_tap(', evaluator)
        self.assertIn('const uint waveLevel = requestedWaveLevel;', evaluator)
        self.assertIn('geometrySamples, geometryUniforms, audioDetailSamples', evaluator)
        self.assertIn('samples, u, audioDetailSamples, clock, id, false, true', evaluator)
        self.assertNotIn('facetStrength', self.shader)
        interpolated = self.shader.split('inline WaveTap linear_wave_tap', 1)[1].split(
            'inline EnvelopeTap sharp_envelope_tap', 1)[0]
        self.assertIn('int(floor(local))', interpolated)
        self.assertIn('leftSample.height, rightSample.height, phase', interpolated)
        self.assertIn('result.weightedColor = mix(', interpolated)
        three_band = native_deck_method('threeBandWaveSample')
        self.assertIn('* 0.40f / 64.0f', three_band)
        self.assertIn('* 0.43f / 64.0f', three_band)
        self.assertGreaterEqual(three_band.count('* 0.40f / 64.0f'), 2)
        kernel=self.shader.split('kernel void wave_attribute_kernel',1)[1].split('constant uint kIntegrationTaps',1)[0]
        own=kernel.split('if (u.waveformMode == 3) {',1)[1].split('return;',1)[0]
        self.assertIn('samples, u, audioDetailSamples, clock, id, false, true',own)
        self.assertNotIn('geometrySamples',own)
        self.assertIn('color * height * 1.35',evaluator)
        fragment=self.shader.split('fragment float4 wave_surface_fragment',1)[1].split('vertex Out grid_vertex',1)[0]
        for layer in ('lowHeights','midHeights','highHeights'):
            self.assertIn('resolve_three_band_surface(',fragment)
            self.assertIn(layer,fragment)
        membership=self.shader.split('inline float3 three_band_membership_color',1)[1].split('inline IntervalSurface resolve_three_band_surface',1)[0]
        for mask in range(1,8):
            self.assertIn(f'case {mask}u:',membership)
        self.assertIn('display_srgb_to_linear(encodedBackground*(1.0-surface.coverage)',fragment)
        self.assertNotIn('three_band_interval_color',self.shader)
        self.assertNotIn('threeBandMode',self.shader)

    def test_blue_and_rgb_use_signed_ranges_without_a_center_fill(self):
        self.assertIn("uint waveformMode;", self.shader)
        kernel = self.shader.split(
            "inline WaveAttribute evaluate_wave_attribute", 1
        )[1].split(
            "constant uint kIntegrationTaps", 1
        )[0]
        self.assertIn(
            "if (audioGeometry && u.waveformMode != 3\n"
            "            && u.audioDetailSampleCount > 0\n"
            "            && u.audioDetailMipCount > 0)", kernel)
        self.assertIn("const EnvelopeTap signedDetail = footprint_envelope_tap(", kernel)
        self.assertNotIn("detailFootprint * 0.5", kernel)
        self.assertNotIn("held_envelope_tap(", kernel)
        self.assertIn("u.audioDetailMipOffsets[0]", kernel)
        self.assertIn("u.audioDetailMipCounts[0], u.audioDetailMipDivisors[0]", kernel)
        self.assertNotIn("logicalRGBDetail", kernel)
        self.assertNotIn("detailLocal - detailPixel", kernel)
        self.assertNotIn("detailLocal + detailPixel", kernel)
        self.assertNotIn("authoredPolarity", kernel)
        self.assertNotIn("quietDisplayRescue", kernel)
        self.assertIn("upperHeight = signedDetail.maximum;", kernel)
        self.assertIn("lowerHeight = signedDetail.minimum;", kernel)
        self.assertNotIn("levelHeightGain", kernel)
        fragment = self.shader.split(
            "fragment float4 wave_surface_fragment", 1
        )[1].split(
            "vertex Out grid_vertex", 1
        )[0]
        self.assertIn(
            "if (surface_waveform_mode(u) == 1 || surface_waveform_mode(u) == 2)", fragment)
        self.assertEqual(fragment.count("resolve_interval_surface("), 1)
        self.assertIn(
            "IntervalSurface interval = resolve_interval_surface(", fragment)
        self.assertIn(
            "blueMinimums, blueMaximums, intervalEncodedColors,\n"
            "                profilePositions, profileCount",
            fragment,
        )
        self.assertIn(
            "surface_waveform_mode(u) == 1,\n                blueInnerColors, blueRadii);",
            fragment)
        self.assertNotIn("acceptedCoverage", fragment)
        self.assertNotIn("centerSum", fragment)
        self.assertNotIn("radialBlendSum", fragment)

        resolve = self.shader.split(
            "inline IntervalSurface resolve_interval_surface", 1
        )[1].split(
            "inline WaveSurface integrated_wave_level", 1
        )[0]
        self.assertIn(
            "clipped_linear_coverage_moments(", resolve)
        self.assertIn(
            "const float3 color0 = saturate(encodedColors[segment]);",
            resolve,
        )
        self.assertIn(
            "(color0 * moments.area\n"
            "                        + (color1 - color0)"
            " * moments.firstMoment)",
            resolve,
        )
        self.assertNotIn("moments.firstMoment / moments.area", resolve)
        self.assertIn("coverage * weights[tap] * halfSpan * segmentSpan", resolve)
        self.assertIn(
            "const float3 encoded = blue_interval_color(", resolve)
        self.assertNotIn("targeted_stop_filter(", resolve)
        native = self.source
        self.assertIn(
            "std::array<DisplayWaveform, 3> displayWaveforms_", native)
        self.assertIn("blueWaveSample(", native)
        self.assertIn("rgbWaveSample(", native)
        self.assertIn("threeBandWaveSample(", native)

    def test_rejected_visual_experiments_are_absent(self):
        for symbol in (
                "carrierNeutralClose",
                "stableGapBedOpacity",
                "gapEdgeSharpness",
                "rgbColorEdgeSharpness",
                "stableBedHeight",
                "sharpen_gap_coverage"):
            self.assertNotIn(symbol, self.source)

    def test_zoom_height_normalization_uses_only_available_headroom(self):
        def bounded_gain(value, gain):
            magnitude = abs(value)
            adjusted = (
                magnitude
                + (gain - 1.0) * magnitude * (1.0 - magnitude)
            )
            return (-1.0 if value < 0 else 1.0) * adjusted

        for gain in (1.0, 1.08, 1.34, 1.5):
            self.assertEqual(bounded_gain(0.0, gain), 0.0)
            self.assertEqual(bounded_gain(1.0, gain), 1.0)
            self.assertEqual(bounded_gain(-1.0, gain), -1.0)
            values = [bounded_gain(step / 100.0, gain)
                      for step in range(101)]
            self.assertEqual(values, sorted(values))
            self.assertLessEqual(max(values), 1.0)
        self.assertLess(
            bounded_gain(0.9, 1.34),
            0.9 * 1.34)

    def test_rgb_uses_crisp_pwv5_cells_not_three_band_layers(self):
        native = self.source
        rgb = native_deck_method('rgbWaveSample')
        self.assertIn("raw[0] / 14.0f", rgb)
        self.assertIn("raw[1] / 7.0f", rgb)
        self.assertIn("raw[2] / 7.0f", rgb)
        self.assertIn(
            "threeBandActive_ = waveformMode_ == 3", native)
        kernel = self.shader.split(
            "inline WaveAttribute evaluate_wave_attribute", 1
        )[1].split(
            "constant uint kIntegrationTaps", 1
        )[0]
        self.assertIn("reference_wave_color(samples,audioDetailSamples,u,clock,secondOffset,scale)", kernel)
        reference=self.shader.split('inline float3 reference_wave_color(',1)[1].split('\n}',1)[0]
        self.assertIn('linear_wave_color(',reference)
        self.assertIn('const float referencePixels = 92.0;',reference)
        self.assertNotIn('u.pixelsPerSecond',reference)

    def test_exact_display_modes_do_not_punch_gaps_between_rows(self):
        kernel = self.shader.split(
            "inline WaveAttribute evaluate_wave_attribute", 1
        )[1].split(
            "constant uint kIntegrationTaps", 1
        )[0]
        self.assertNotIn("const float nearestRow = round(waveLocal)", kernel)
        self.assertNotIn("rowSpacingPixels", kernel)
        self.assertNotIn("columnCoverage", kernel)

    def test_signed_trace_bypasses_the_compact_display_height(self):
        kernel = self.shader.split(
            "inline WaveAttribute evaluate_wave_attribute", 1
        )[1].split(
            "constant uint kIntegrationTaps", 1
        )[0]
        self.assertIn(
            "const float detailFootprint = u.audioDetailSamplesPerSecond\n"
            "            / max(1.0, u.pixelsPerSecond * scale)",
            kernel,
        )
        self.assertIn("upperHeight = signedDetail.maximum;", kernel)
        self.assertIn("lowerHeight = signedDetail.minimum;", kernel)
        self.assertNotIn("displayEnvelopeHeight", kernel)
        self.assertNotIn("polarityHeight", kernel)

    def test_color_pyramid_is_amplitude_weighted(self):
        pyramid = native_deck_method('buildWavePyramid')
        self.assertIn("a.r * aEnergy + b.r * bEnergy", pyramid)
        self.assertIn("nextEnergy.push_back(energy)", pyramid)
        self.assertIn("std::max(a.height, b.height)", pyramid)

    def test_cue_shader_supports_absolute_overview_and_bottom_arrows(self):
        grid = self.shader.split("vertex Out grid_vertex", 1)[1]
        self.assertIn("p.overview != 0", grid)
        self.assertIn("u.durationSeconds * 1000.0", grid)
        self.assertIn("p.yPixels < 0.0", grid)
        cues = native_deck_method('setCues')
        self.assertIn("addCueLetter(", cues)
        self.assertIn("0.204f", cues)
        self.assertIn("addGridTriangle(", cues)
        self.assertIn("0.02f, 0.024f, 0.031f", cues)
        self.assertIn("-6.0f, kOverviewHeight", cues)
        self.assertIn("6.0f, -0.01f", cues)

    def test_session_cue_has_arrow_only_in_overview_and_detail(self):
        native = native_deck_source()
        session = native_deck_method('setSessionCue')
        self.assertIn("0.941f", session)
        self.assertIn("0.541f", session)
        self.assertNotIn("addGridRect(", session)
        self.assertEqual(session.count("addGridTriangle("), 2)
        self.assertIn("kOverviewHeight", session)
        self.assertIn("-5.5f", session)
        self.assertIn("sessionCueBuffer_", native)
        self.assertIn("sb_deck_set_session_cue", native)

    def test_native_does_not_remix_the_persisted_band_master(self):
        native = native_deck_source()
        spectral = native_deck_method('setSpectralAnalysis')
        self.assertIn("return false;", spectral)
        self.assertNotIn("newBufferWithBytes", spectral)
        self.assertNotIn("soundboxSpectralColor", native)

    def test_audio_detail_uses_integer_anchor_plus_local_phase(self):
        self.assertIn("uint audioDetailCurrentIndex;", self.shader)
        self.assertIn("float audioDetailCurrentPhase;", self.shader)
        helper = self.shader.split(
            "inline EnvelopeTap envelope_tap", 1
        )[1].split(
            "inline float envelope_support_max", 1
        )[0]
        self.assertIn("const uint anchor = baseAnchor / divisor", helper)
        audio = self.shader.split(
            "u.audioDetailSampleCount > 0", 1
        )[1].split("if (coverage <= 0.0)", 1)[0]
        self.assertIn("u.audioDetailCurrentPhase", audio)
        self.assertIn("u.audioDetailCurrentIndex", audio)
        self.assertNotIn(
            "songSeconds * u.audioDetailSamplesPerSecond", audio)

    def test_color_uses_integer_anchor_plus_local_phase(self):
        self.assertIn("uint waveCurrentIndex;", self.shader)
        self.assertIn("float waveCurrentPhase;", self.shader)
        fragment = self.shader.split(
            "fragment float4 wave_surface_fragment", 1
        )[1].split(
            "u.audioDetailSampleCount > 0", 1
        )[0]
        self.assertIn("u.waveCurrentIndex", fragment)
        self.assertIn("u.waveCurrentPhase", fragment)

    def test_scrolling_lane_composites_coverage_once_at_the_final_pixel(self):
        fragment = self.shader.split(
            "fragment float4 wave_surface_fragment", 1
        )[1].split(
            "vertex Out grid_vertex", 1
        )[0]
        self.assertIn("filtered_wave_surface(", fragment)
        self.assertIn("filtered_envelope_coverage(", fragment)
        self.assertNotIn("texture2d<", fragment)
        self.assertNotIn(".sample(", fragment)
        native = native_deck_source()
        draw = native_render_path()
        self.assertIn(
            "[encoder setRenderPipelineState:surfacePipeline]", draw)
        self.assertIn(
            "[compute setComputePipelineState:attributePipeline_]", draw)
        self.assertIn(
            "[encoder setFragmentBuffer:", draw)
        self.assertIn("attributeNeedsPrint", draw)
        self.assertIn("availableMargin * 0.5", draw)
        self.assertGreaterEqual(
            native.count("waveformRevision_.fetch_add"), 5)
        self.assertNotIn("waveTile", native)
        self.assertNotIn("displayPipeline_", native)
        # The developer-only trace may copy the already-final drawable into
        # preallocated shared memory. It must never insert a texture into the
        # render/composite path or resample that texture back onscreen.
        self.assertEqual(draw.count("blitCommandEncoder"), 1)
        self.assertIn(
            "copyFromTexture:drawable.texture", draw)
        self.assertIn(
            "frameTraceIndex != std::numeric_limits<uint32_t>::max()",
            draw)
        self.assertIn(
            "wave.colorAttachments[0].pixelFormat = metalLayer_.pixelFormat",
            native,
        )

    def test_exact_drawable_trace_is_bounded_and_has_no_frame_path_io(self):
        native = native_deck_source()
        draw = native_render_path()
        self.assertIn(
            "constexpr uint64_t kMaxFrameTraceBytes = "
            "512ull * 1024ull * 1024ull;",
            native)
        self.assertIn(
            "constexpr uint32_t kMaxFrameTraceFrames = 600;", native)
        self.assertIn("newBufferWithLength", native)
        self.assertNotIn("std::ofstream", draw)
        self.assertNotIn("writePNG", draw)
        self.assertNotIn("writeToFile", draw)
        self.assertIn(
            "if (frameTraceArmed_.load(std::memory_order_acquire))",
            draw)
        self.assertIn("[commands addCompletedHandler:", draw)
        self.assertIn("[update.drawable addPresentedHandler:", draw)
        fragment = self.shader.split(
            "fragment float4 wave_surface_fragment", 1
        )[1].split(
            "vertex Out grid_vertex", 1
        )[0]
        self.assertIn("if (u.frameTraceMarkerActive != 0)", fragment)
        self.assertIn(
            "const uint gray = sequence ^ (sequence >> 1u)", fragment)
        self.assertIn(
            "const bool markerRow =", fragment)

    def test_direct_motion_uses_continuous_physical_pixel_coordinates(self):
        fragment = self.shader.split(
            "fragment float4 wave_surface_fragment", 1
        )[1].split(
            "vertex Out grid_vertex", 1
        )[0]
        self.assertIn("in.position.x / scale", fragment)
        self.assertGreaterEqual(
            fragment.count("u.pixelsPerSecond * scale"), 2)
        self.assertNotIn("horizontalScale", fragment)
        self.assertNotIn("tileCurrentOffsetTexels", self.shader)

    def test_high_velocity_motion_keeps_the_physical_pixel_footprint(self):
        """Superseded the temporal shutter: the pixel is the whole window."""
        fragment = self.shader.split(
            "fragment float4 wave_surface_fragment", 1
        )[1].split(
            "vertex Out grid_vertex", 1
        )[0]
        self.assertIn(
            "waveSpatialFootprint, waveIntegrationFootprint", fragment)
        self.assertIn(
            "audioSpatialFootprint, audioIntegrationFootprint", fragment)
        self.assertNotIn("motionShutter", fragment)
        self.assertNotIn("velocityFootprint", fragment)

    def test_grid_uses_integer_milliseconds_plus_local_phase(self):
        self.assertIn(
            "struct GridVertex { uint songMillis; float songMillisPhase;",
            self.shader)
        self.assertIn(
            "float(int(p.songMillis) - int(u.currentMillis))",
            self.shader)
        self.assertIn(
            "p.songMillisPhase - u.currentMillisPhase", self.shader)
        grid = self.shader.split("vertex Out grid_vertex", 1)[1]
        self.assertNotIn(
            "p.songSeconds - u.currentSeconds", grid)

    def test_audio_clock_corrections_change_velocity_not_position(self):
        clock = native_deck_method('updateVisualClock')
        self.assertIn("visualEffectiveRate_", clock)
        self.assertIn(
            "visualAnchorFrame_.store(expected", clock)
        self.assertNotIn("visualAnchorFrame_.fetch_add", clock)

    def test_display_motion_uses_the_future_presentation_timestamp(self):
        native = native_deck_source()
        self.assertIn(
            "predictedFrame(update.targetPresentationTimestamp)", native)

    def test_mouse_hold_uses_the_drawable_already_presented(self):
        native = native_deck_source()
        hold = native_deck_method('beginPreviewHold')
        self.assertIn("presentedFrames_->latestTime <= now", hold)
        self.assertIn("kFreshPresentationWindow", hold)
        self.assertIn("frame = presentedFrames_->latestFrame", hold)
        self.assertIn(
            "presentedFrames_->scheduledFrame", hold)
        self.assertIn("frame = visualFrameNow()", hold)
        draw = native_render_path()
        self.assertIn("addPresentedHandler", draw)
        self.assertIn("drawable.presentedTime", draw)
        self.assertIn("presented->recordPresentation(submittedGeneration, submittedFrame,", draw)
        accumulator = (Path(__file__).parents[1] / "native" / "PresentedFrameState.h").read_text()
        self.assertIn("actualTime <= 0.0", accumulator)
        self.assertIn("preferredFrameLatency = 1.0f", native)

    def test_staged_waveform_buffers_have_one_atomic_visible_commit(self):
        native = native_deck_source()
        header = (
            Path(__file__).parents[1] / "native" / "SoundboxDeck.h"
        ).read_text()
        self.assertIn("sb_deck_begin_waveform_update", header)
        self.assertIn("sb_deck_end_waveform_update", header)
        self.assertIn(
            "waveformUpdateDepth_.load(std::memory_order_acquire) > 0",
            native)
        self.assertIn(
            "waveformUpdateDepth_.fetch_add(1", native)


if __name__ == "__main__":
    unittest.main()

"""Production Metal mode geometry; no AppKit, audio or live state inputs."""
import json
from pathlib import Path
import platform
import subprocess
import tempfile
import unittest

import numpy as np

from tests.support.native_source import native_deck_source, waveform_shader

ROOT = Path(__file__).resolve().parents[1]
ZOOMS = (24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500)
PHASES = (0, .375, .875)


def compile_frame_runner(directory):
    """Use the actual CPU uniform ABI instead of maintaining a second layout."""
    deck = (ROOT / 'native/deck/WaveformTypes.h').read_text()
    start = deck.index('struct Uniforms {')
    end = deck.index('\n};', start) + 3
    (directory / 'waveform_test_uniforms.h').write_text(
        '#include <cstdint>\nconstexpr unsigned kWaveMipLevels = 32;\n' + deck[start:end])
    binary = directory / 'frame-runner'
    subprocess.run(['clang++', '-std=c++17', '-fobjc-arc', '-framework', 'Foundation',
                    '-framework', 'Metal', '-I', str(directory),
                    str(ROOT / 'tests/native/waveform_frame_runner.mm'), '-o', str(binary)],
                   check=True, capture_output=True, text=True)
    return binary


def render_mode_frames(binary, source, directory, *, rgb_only=False, varied_bands=False,
                       verify_specialization=False, red_stripes=False):
    """Drive unchanged production kernel/vertex/fragment entrypoints headlessly."""
    directory.mkdir()
    shader = directory / 'source.metal'
    shader.write_text(waveform_shader(source))
    kind='specialized' if verify_specialization else 'rgb' if rgb_only else 'all-variable-bands' if varied_bands else 'all'
    if red_stripes:
        kind = 'red-stripes'
    result = subprocess.run([str(binary), str(shader), str(directory), kind],
                            capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise AssertionError(f'Metal frame runner failed ({result.returncode}): {result.stderr}')
    return json.loads((directory / 'cases.json').read_text())


@unittest.skipUnless(platform.system() == 'Darwin' and platform.machine() == 'arm64',
                     'production Metal renderer requires arm64 macOS')
class WaveformModeGeometry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='sb-mode-geometry-')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.directory = Path(cls.temp.name)
        binary = compile_frame_runner(cls.directory)
        cls.frames = cls.directory / 'current'
        cases = render_mode_frames(binary, native_deck_source(), cls.frames)
        cls.cases = {(row['scale'], row['zoom'], row['phase'], row['mode'], bool(row['detail'])): row for row in cases}
        cls.variable_frames=cls.directory/'variable-bands'
        variable=render_mode_frames(binary,native_deck_source(),cls.variable_frames,varied_bands=True)
        cls.variable_cases={(row['scale'],row['zoom'],row['phase'],row['mode'],bool(row['detail'])):row for row in variable}

    def test_rgb_horizontal_filter_matches_display_codes_at_every_zoom(self):
        preserved_edges = set()
        checked = set()
        distinguishes_medium = set()
        distinguishes_blend = set()
        stripes = self.directory / 'red-stripes'
        red_cases = render_mode_frames(self.directory / 'frame-runner', native_deck_source(),
                                       stripes, red_stripes=True)
        self.assertEqual(len(red_cases), len(ZOOMS) * 2 * len(PHASES) * 2)
        cases = [(self.frames, row) for row in self.cases.values() if row['mode'] == 2]
        cases.extend((stripes, row) for row in red_cases)
        for directory, row in cases:
            scale, zoom = row['scale'], row['zoom']
            with self.subTest(scene=directory.name, scale=scale, zoom=zoom,
                              phase=row['phase'], detail=row['detail']):
                path = directory / row['pixels']
                shape = (row['height'], row['width'], 4)
                raw = np.fromfile(path, dtype='u1').reshape(shape)
                output = np.fromfile(path.with_suffix('.resolved.bgra'), dtype='u1').reshape(shape)
                top = 49 * scale
                np.testing.assert_array_equal(output[:top, :, :3], raw[:top, :, :3])
                self.assertTrue(np.all(output[..., 3] == 255))
                source = raw[top:, :, :3].astype(float)
                if directory == self.frames:
                    # These nonblack palettes expose both partially covered
                    # and solid pixels independently of the scratch mask.
                    alpha = raw[top:, :, 3]
                    contrast = np.abs(source - [18, 14, 13]).max(axis=2)
                    self.assertTrue(np.any((alpha == 0) & (contrast > 4)))
                    self.assertTrue(np.any(alpha == 255))
                    self.assertTrue(np.all(alpha[contrast == 0] == 0))
                padded = np.pad(source, ((0, 0), (3, 3), (0, 0)), mode='edge')
                samples = np.lib.stride_tricks.sliding_window_view(padded, 7, axis=1)
                baseline = samples @ np.array([0, 0, 1, 2, 1, 0, 0]) / 4
                wide = samples @ np.array([1, 6, 15, 20, 15, 6, 1]) / 64
                box = samples @ np.array([1, 2, 2, 2, 2, 2, 1]) / 12
                medium = samples @ np.array([0, 1, 4, 6, 4, 1, 0]) / 16
                if zoom in (92, 864, 1152, 1500):
                    expected = wide
                else:
                    expected = {128: box, 576: medium}.get(zoom, baseline)
                actual = output[top:, :, :3].astype(float)
                radius = 3 if zoom in (92, 128, 864, 1152, 1500) else 2 if zoom == 576 else 1
                solid = np.pad(raw[top:, :, 3] == 255, ((0, 0), (radius, radius)), mode='edge')
                interior = np.lib.stride_tricks.sliding_window_view(solid, 2 * radius + 1, axis=1).all(-1)
                if zoom in (92, 128):
                    # BGRA bytes. Compute the smooth transition independently
                    # from the pre-resolve pixels in display code space.
                    red = expected[..., 2] - expected[..., :2].max(axis=2)
                    t = np.clip((red / 255 - .025) / .165, 0, 1)
                    weight = (t * t * (3 - 2 * t))[..., None]
                    if (np.abs(actual - baseline)[interior].max(initial=0) > 2
                            and np.abs(actual - expected)[interior].max(initial=0) > 2):
                        distinguishes_blend.add((scale, zoom))
                    expected = baseline + weight * (expected - baseline)
                if directory == self.frames and np.abs(expected - source)[~interior].max(initial=0) > 4:
                    preserved_edges.add((scale, zoom))
                expected[~interior] = source[~interior]
                # Compare quantized BGRA8 codes. Hardware sRGB conversion
                # may round a boundary to the adjacent code.
                error = np.abs(actual - np.rint(expected))
                self.assertLessEqual(error.max(), 1)
                self.assertLess(error.mean(), .15)
                # Verify that applying the 576 filter at other zooms (or
                # keeping the default at 576) would fail the pixel check.
                alternate = baseline if zoom == 576 else medium
                if directory == stripes and np.abs(actual - np.rint(alternate))[interior].max(initial=0) > 1:
                    distinguishes_medium.add((scale, zoom))
                if directory == self.frames and min(np.max(np.abs(baseline - wide)), np.max(np.abs(box - wide))) > 4:
                    checked.add((scale, zoom))
        self.assertEqual(checked, {(scale, zoom) for scale in (1, 2) for zoom in ZOOMS})
        self.assertEqual(preserved_edges, checked)
        self.assertEqual(distinguishes_medium, checked)
        self.assertEqual(distinguishes_blend, {(1, 92), (2, 92), (1, 128), (2, 128)})

    def test_specialized_legacy_and_three_band_fragments_match_generic_pixels(self):
        directory = self.directory / 'specialized'
        cases = render_mode_frames(self.directory / 'frame-runner', native_deck_source(),
                                   directory, verify_specialization=True)
        self.assertEqual(len(cases), len(ZOOMS)*2*len(PHASES)*4*2)
        self.assertEqual({row['mode'] for row in cases}, {0, 2, 3, 4})
        for row in cases:
            with self.subTest(scale=row['scale'], zoom=row['zoom'], phase=row['phase'],
                              mode=row['mode'], detail=row['detail']):
                self.assertEqual((directory / row['pixels']).read_bytes(),
                                 (directory / row['generic_pixels']).read_bytes())

    def attributes(self, case, directory=None):
        values = np.frombuffer(((self.frames if directory is None else directory) / case['values']).read_bytes(), dtype=np.float32)
        return values.reshape(case['attributes'], 8)

    def test_blue_shares_exact_rgb_geometry_at_all_zooms_scales_and_phases(self):
        self.assertEqual(len(self.cases), len(ZOOMS)*2*len(PHASES)*3*2)
        for detail in (False, True):
            for scale in (1, 2):
                for zoom in ZOOMS:
                    for phase in PHASES:
                        reference = self.attributes(self.cases[scale, zoom, phase, 2, detail])
                        self.assertTrue(np.isfinite(reference).all())
                        for mode in (1,):
                            with self.subTest(scale=scale, zoom=zoom, phase=phase, mode=mode, detail=detail):
                                actual = self.attributes(self.cases[scale, zoom, phase, mode, detail])
                                # Bounds and their original color weight are geometry;
                                # the display palettes deliberately differ.
                                np.testing.assert_array_equal(actual[:, [3, 4, 5]], reference[:, [3, 4, 5]])

    def test_shared_geometry_retains_signed_asymmetry_and_distinct_mode_palettes(self):
        for mode in (1, 2):
            values = self.attributes(self.cases[2, 1500, .375, mode, True])
            self.assertTrue(np.any(values[:, 4] > 0), 'positive-only intervals were filled back to zero')
            self.assertTrue(np.any(values[:, 3] < 0), 'negative-only intervals were mirrored')
            self.assertGreater(float(np.max(np.abs(values[:, 3] + values[:, 4]))), .1)
        rgb = self.attributes(self.cases[2, 92, 0, 2, True])
        for mode in (1, 3):
            self.assertFalse(np.array_equal(self.attributes(self.cases[2, 92, 0, mode, True])[:, :3], rgb[:, :3]))

    def test_three_band_keeps_own_independent_layers_and_ignores_audio_geometry(self):
        for scale in (1,2):
            for zoom in ZOOMS:
                for phase in PHASES:
                    with self.subTest(scale=scale,zoom=zoom,phase=phase):
                        own=self.attributes(self.cases[scale,zoom,phase,3,False])
                        detailed=self.attributes(self.cases[scale,zoom,phase,3,True])
                        np.testing.assert_array_equal(own,detailed)
                        np.testing.assert_array_equal(own[:,3],own[:,4])
                        np.testing.assert_array_equal(own[:,3],own[:,5])
                        # Generated PWV7 has three distinct constant band ratios.
                        # Every source-derived corner must retain all of them.
                        np.testing.assert_allclose(own[:,1],own[:,0]*.58,atol=3e-6,rtol=0)
                        np.testing.assert_allclose(own[:,2],own[:,0]*.21,atol=3e-6,rtol=0)
                        self.assertFalse(np.array_equal(own[:,[3,4,5]],
                            self.attributes(self.cases[scale,zoom,phase,2,True])[:,[3,4,5]]))

    def test_real_srgb_frames_are_complete_finite_and_mode_distinct(self):
        for key, case in self.cases.items():
            with self.subTest(case=key):
                path = self.frames / case['pixels']
                if case['mode'] == 2:
                    path = path.with_suffix('.resolved.bgra')
                raw = path.read_bytes()
                self.assertEqual(len(raw), case['width']*case['height']*4)
                pixels = np.frombuffer(raw, dtype=np.uint8).reshape(case['height'], case['width'], 4)
                self.assertTrue(np.all(pixels[:, :, 3] == 255))
                lane = pixels[50*case['scale']:, :, :3]
                self.assertGreater(int(np.max(lane)), 50, 'blank frames must not satisfy geometry equality')
        for mode in (1, 3):
            self.assertNotEqual((self.frames / self.cases[2, 92, 0, mode, True]['pixels']).read_bytes(),
                                (self.frames / self.cases[2, 92, 0, 2, True]['pixels']).with_suffix('.resolved.bgra').read_bytes())

    def test_variable_pwv7_dominance_retains_own_independent_geometry_at_all_zooms(self):
        dominant=set()
        for scale in (1,2):
            for zoom in ZOOMS:
                for phase in PHASES:
                    with self.subTest(scale=scale,zoom=zoom,phase=phase):
                        own=self.attributes(self.variable_cases[scale,zoom,phase,3,False],self.variable_frames)
                        detailed=self.attributes(self.variable_cases[scale,zoom,phase,3,True],self.variable_frames)
                        np.testing.assert_array_equal(own,detailed)
                        np.testing.assert_allclose(own[:,:3].max(1),own[:,5],atol=3e-6,rtol=0)
                        dominant.update(np.argmax(own[:,:3],axis=1).tolist())
                        self.assertFalse(np.array_equal(own[:,[3,4,5]],
                            self.attributes(self.variable_cases[scale,zoom,phase,2,True],self.variable_frames)[:,[3,4,5]]))
                        # Adding a genuinely different PWV7 stream must not
                        # perturb either protected resident RGB/BLUE renderer.
                        for mode in (1,2):
                            actual=self.variable_frames/self.variable_cases[scale,zoom,phase,mode,True]['pixels']
                            reference=self.frames/self.cases[scale,zoom,phase,mode,True]['pixels']
                            self.assertEqual(actual.read_bytes(),reference.read_bytes())
        self.assertEqual(dominant,{0,1,2},'fixture must exercise each independently dominant band')

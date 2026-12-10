"""Signed zoom reconstruction against independent finest-cell range oracles.

The production Metal helper runs headlessly, without audio, AppKit, cache or
personal state. Numerical expectations use interpolation and knot extrema in
float64, independently of the GPU's source-clock decomposition.
"""

from pathlib import Path
from dataclasses import dataclass
import platform
import subprocess
import tempfile
import unittest

import numpy as np

from tests.support.native_source import native_deck_source, waveform_shader


ROOT = Path(__file__).resolve().parents[1]
ZOOMS = (24, 32, 48, 64, 92, 128, 184, 256, 384, 576, 864, 1152, 1500)


def _shader():
    return waveform_shader(native_deck_source()) + r'''
struct ZoomQuery {
    uint count, divisor, anchor;
    float local, footprint;
    uint offset, rangeOffset, rangeLeafCount;
};
kernel void audit_math(device const ZoomQuery *inputs [[buffer(0)]],
                       device const AudioEnvelopeSample *samples [[buffer(1)]],
                       device float *outputs [[buffer(2)]],
                       uint id [[thread_position_in_grid]]) {
    const ZoomQuery a = inputs[id];
    device float *out = outputs + id * 16;
    for (uint i = 0; i < 16; ++i) out[i] = 0;
    EnvelopeTap value = footprint_envelope_tap(samples, a.offset,
        a.count, a.divisor, a.anchor, a.local, a.footprint,
        a.rangeOffset, a.rangeLeafCount);
    out[0] = value.upper;
    out[1] = value.lower;
    out[2] = value.minimum;
    out[3] = value.maximum;
    out[4] = value.valid;
}
'''


@dataclass(frozen=True)
class _Query:
    bounds: np.ndarray
    divisor: int
    anchor: int
    local: float
    footprint: float
    offset: int


def _row(bounds, *, divisor=1, anchor=0, local=0, footprint=1, offset=0):
    bounds = np.asarray(bounds, dtype=np.int16).reshape(-1, 2)
    return _Query(bounds, divisor, anchor, float(np.float32(local)),
                  float(np.float32(footprint)), offset)


def _oracle(row):
    count, divisor, anchor = len(row.bounds), row.divisor, row.anchor
    local, footprint = row.local, row.footprint
    if not count or not divisor:
        return np.zeros(5)
    coordinate = (anchor + local)/divisor
    if coordinate < 0 or coordinate >= count:
        return np.zeros(5)
    radius = max(0., footprint/divisor-1.)/2
    values = np.column_stack((np.maximum(0, row.bounds[:, 1].astype(np.int32))*2,
                              np.maximum(0, -row.bounds[:, 0].astype(np.int32))*2,
                              row.bounds)).astype(np.float64)
    start, end = coordinate-radius, coordinate+radius
    knots = np.arange(count, dtype=float)
    coordinates = np.r_[start, knots[(knots >= start) & (knots <= end)], end]
    interpolated = np.column_stack([
        np.interp(coordinates, knots, values[:, channel]) for channel in range(4)])
    return np.array([interpolated[:, 0].max()/65535,
                     interpolated[:, 1].max()/65535,
                     interpolated[:, 2].min()/32767,
                     interpolated[:, 3].max()/32767, 1.])


def _pack_index(row):
    """Independently assemble the renderer's blocks from finest source knots."""
    count = len(row.bounds)
    blocks = (count+31)//32
    leaves = 1 << max(0, (max(1, blocks)-1).bit_length())
    tree = np.zeros((2*leaves, 4), dtype=np.int32)
    tree[:, 2], tree[:, 3] = 32767, -32768
    fine = np.column_stack((np.maximum(0, row.bounds[:, 1].astype(np.int32))*2,
                            np.maximum(0, -row.bounds[:, 0].astype(np.int32))*2,
                            row.bounds)).astype(np.int32)
    for block in range(blocks):
        part = fine[32*block:32*(block+1)]
        tree[leaves+block] = (part[:, 0].max(), part[:, 1].max(),
                             part[:, 2].min(), part[:, 3].max())
    for index in range(leaves-1, 0, -1):
        children = tree[2*index:2*index+2]
        tree[index] = (children[:, 0].max(), children[:, 1].max(),
                       children[:, 2].min(), children[:, 3].max())
    packed = np.concatenate((np.zeros((row.offset, 4), dtype=np.int32), fine, tree))
    return packed.astype('<u2').tobytes(), row.offset+count, leaves


@unittest.skipUnless(platform.system() == 'Darwin' and platform.machine() == 'arm64',
                     'production Metal renderer requires arm64 macOS')
class WaveformZoomScale(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='sb-zoom-scale-')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.directory = Path(cls.temp.name)
        cls.binary = cls.directory/'shader-runner'
        subprocess.run(['clang++', '-std=c++17', '-fobjc-arc', '-framework', 'Foundation',
                        '-framework', 'Metal', str(ROOT/'tests/native/zoom_scale_runner.mm'),
                        '-o', str(cls.binary)], check=True, capture_output=True, text=True)
        cls.source = cls.directory/'shader.metal'
        cls.source.write_text(_shader())

    def execute(self, rows):
        inputs, outputs = self.directory/'inputs.bin', self.directory/'outputs.bin'
        query_type = np.dtype([('count', '<u4'), ('divisor', '<u4'), ('anchor', '<u4'),
                               ('local', '<f4'), ('footprint', '<f4'), ('offset', '<u4'),
                               ('range_offset', '<u4'), ('range_leaves', '<u4')])
        queries = np.zeros(len(rows), dtype=query_type)
        sample_packets, total = [], 0
        for index, row in enumerate(rows):
            packet, range_offset, leaves = _pack_index(row)
            queries[index] = (len(row.bounds), row.divisor, row.anchor, row.local,
                              row.footprint, total+row.offset, total+range_offset, leaves)
            sample_packets.append(packet)
            total += len(packet)//8
        inputs.write_bytes(np.asarray([len(rows), total], dtype='<u4').tobytes()
                           + queries.tobytes() + b''.join(sample_packets))
        result = subprocess.run([str(self.binary), str(self.source), str(inputs), str(outputs)],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        values = np.fromfile(outputs, dtype='<f4').reshape(len(rows), 16)[:, :5]
        self.assertTrue(np.isfinite(values).all())
        return values

    def test_constant_signed_intervals_keep_their_scale_at_every_zoom(self):
        rows = []
        for bounds in ((-10000, 18000), (-4, 8), (7000, 13000),
                       (-18000, -10000), (0, 0), (-32767, 32767)):
            for rate, divisor in ((1000., 1), (6300., 8)):
                for scale in (1, 2):
                    for zoom in ZOOMS:
                        rows.append(_row([bounds]*20, divisor=divisor, anchor=9*divisor,
                                         local=.375*divisor, footprint=rate/(zoom*scale)))
        actual = self.execute(rows)
        np.testing.assert_allclose(actual, [_oracle(row) for row in rows], atol=2e-6, rtol=0)

    def test_all_zoom_extrema_match_independent_piecewise_linear_ranges(self):
        rng = np.random.default_rng(20348)
        rows = []
        for divisor, rate in ((1, 1000.), (8, 6300.)):
            for shape in range(5):
                values = np.sort(rng.integers(-30000, 30001, (20, 2)), axis=1)
                if shape == 0:
                    values[:] = (-200, 300)
                    values[9] = (-27000, 22000)
                elif shape == 1:
                    values[::2] = (-28000, -10000)
                    values[1::2] = (10000, 29000)
                for phase in (0., .001, .375, .5, .875, .999):
                    for scale in (1, 2):
                        for zoom in ZOOMS:
                            rows.append(_row(values, divisor=divisor, anchor=9*divisor,
                                local=phase*divisor, footprint=rate/(zoom*scale), offset=2))
        np.testing.assert_allclose(self.execute(rows), [_oracle(row) for row in rows],
                                   atol=4e-6, rtol=0)

    def test_nested_windows_never_invert_extrema_across_old_policy_boundaries(self):
        values = [(-24000+(i*7301)%18000, 4000+(i*5911)%23000) for i in range(20)]
        footprints = np.unique(np.r_[np.linspace(0, 50, 401),
            [1000/(zoom*scale) for zoom in ZOOMS for scale in (1, 2)]])
        rows = [_row(values, anchor=9, local=.375, footprint=f) for f in footprints]
        actual = self.execute(rows)
        self.assertGreater(np.ptp(actual[:, 2]), .05, 'Fixture must exercise changing bounds')
        self.assertGreater(np.ptp(actual[:, 3]), .05, 'Fixture must exercise changing bounds')
        self.assertTrue(np.all(np.diff(actual[:, 2]) <= 2e-6))
        self.assertTrue(np.all(np.diff(actual[:, 3]) >= -2e-6))
        np.testing.assert_allclose(actual, [_oracle(row) for row in rows], atol=4e-6, rtol=0)

    def test_fractional_phase_and_subcell_footprints_keep_signed_carriers(self):
        values = [(12000, 16000), (-15000, -9000)]*10
        rows = [_row(values, anchor=8, local=phase, footprint=footprint)
                for phase in np.linspace(0, 1, 129)
                for footprint in (0., .25, .5, .999, 1., 1.001, 1.25, 1.5, 1.9, 2.1)]
        actual = self.execute(rows)
        np.testing.assert_allclose(actual, [_oracle(row) for row in rows], atol=4e-6, rtol=0)
        subcell = actual.reshape(129, 10, 5)[:, :5]
        np.testing.assert_array_equal(subcell, np.repeat(subcell[:, :1], 5, axis=1))

    def test_track_edges_empty_inputs_and_offset_buffers_are_explicit(self):
        values = [(-10000, -1000), (-5000, 3000), (1000, 12000)]
        rows = [_row(values, divisor=divisor, anchor=anchor, local=local,
                     footprint=footprint, offset=3)
                for divisor in (1, 8)
                for anchor, local in ((0, -.01), (0, 0), (0, .25),
                                      (2*divisor, .875*divisor), (3*divisor, 0))
                for footprint in (0., 1., 32., 4096.)]
        rows.extend((_row([], footprint=2), _row(values, divisor=0, footprint=2)))
        np.testing.assert_allclose(self.execute(rows), [_oracle(row) for row in rows],
                                   atol=4e-6, rtol=0)

    def test_hierarchical_interiors_and_padded_last_leaf_match_exact_knots(self):
        rng = np.random.default_rng(32813)
        rows = []
        for count in (31, 32, 33, 63, 64, 65, 95, 129, 1031, 4097):
            values = np.sort(rng.integers(-30000, 30001, (count, 2)), axis=1)
            values[count//2] = (-32767, 32767)
            values[-1] = (-32000, 32500)
            for divisor in (1, 8):
                for center in (0, count//2, count-1):
                    for phase in (0., .375, .999):
                        for width in (0., 1., 31., 32., 33., 63., 64., 65.,
                                      127., 1024., count+32.):
                            rows.append(_row(values, divisor=divisor, anchor=center*divisor,
                                local=phase*divisor, footprint=(width+1)*divisor, offset=3))
        np.testing.assert_allclose(self.execute(rows), [_oracle(row) for row in rows],
                                   atol=4e-6, rtol=0)

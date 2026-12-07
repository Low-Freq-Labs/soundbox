"""Reject incomplete player evidence and retain slow timing observations."""
from copy import deepcopy
import unittest

from scripts.benchmark_track_load import summarize, validate_sample


class TrackLoadEvidence(unittest.TestCase):
    def sample(self):
        return dict(request_return_ms=1.0, cues_grid_ms=3.0, complete_waveform_ms=9.0,
                    track_ready_ms=10.0, decoder_ready_ms=8.0, settled_ms=15.0,
                    max_event_gap_ms=4.0, errors=[], waveform_ready=True,
                    workers_joined=True, cue_positions_match=True, native_cue_count=2,
                    overview_count=30000, detail_count=30000, audio_duration_ms=195000,
                    paused=True)

    def test_partial_fast_loads_never_pass_as_ready(self):
        valid = self.sample()
        validate_sample(valid)
        for key, value in (('waveform_ready', False), ('workers_joined', False),
                           ('cue_positions_match', False), ('native_cue_count', 1),
                           ('overview_count', 0), ('detail_count', 0),
                           ('audio_duration_ms', 0), ('paused', False),
                           ('errors', ['decoder failed'])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_sample({**valid, key: value})

    def test_missing_invalid_and_inconsistent_timings_fail(self):
        for key in ('request_return_ms', 'cues_grid_ms', 'complete_waveform_ms',
                    'track_ready_ms', 'decoder_ready_ms', 'settled_ms', 'max_event_gap_ms'):
            for value in (None, True, -1, float('nan'), float('inf')):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    validate_sample({**self.sample(), key: value})
        for patch in ({'complete_waveform_ms': 11}, {'settled_ms': 9}, {'decoder_ready_ms': 20}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                validate_sample({**self.sample(), **patch})

    def test_percentiles_include_slowest_observations_and_small_runs(self):
        self.assertEqual(summarize([11]), dict(count=1, median_ms=11, p95_ms=11,
                                              minimum_ms=11, maximum_ms=11))
        values = [1] * 18 + [100, 1000]
        original = deepcopy(values)
        result = summarize(values)
        self.assertEqual(result['count'], 20)
        self.assertEqual(result['median_ms'], 1)
        self.assertEqual(result['p95_ms'], 100)
        self.assertEqual(result['maximum_ms'], 1000)
        self.assertEqual(values, original)
        for invalid in ([], [float('nan')], [float('inf')], [-1]):
            with self.subTest(values=invalid), self.assertRaises(ValueError):
                summarize(invalid)

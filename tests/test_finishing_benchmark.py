"""Finishing measurements reject incomplete evidence and preserve generated inputs."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
import wave

from scripts import benchmark_finishing as probe


class FinishingEvidence(unittest.TestCase):
    def report(self, component, result):
        return dict(schema=1, component=component, source_sha256='a' * 64,
                    source_sha256_after='a' * 64, result=dict(scope='generated', **result))

    def browser(self):
        sample = dict(elapsed_ms=3.0, request_return_ms=1.0, max_event_gap_ms=4.0)
        return self.report('browser', dict(tracks=4, complete_surface=True,
            complete_projection=sample,
            searches=[dict(query=query, **sample) for query in
                      ('benchmarkneedle', 'group017', 'absent-probe', '')],
            navigation=[sample, sample]))

    def startup(self):
        sample = dict(painted=True, search_matched=True, rows=4, native=True,
            selected=True, settings_ready=True, artists_ready=True,
            artists_rows=4, collection_rows=4, desktop_runtime_missing=[],
            desktop_runtime_errors=[], provider_diagnostic='', device_surfaces=[],
            device_backends=[], stock_converter_loaded=False, splash_closed=True,
            elapsed_ms=1000.0, max_event_gap_ms=20.0, peak_rss_bytes=200000000)
        return self.report('startup', dict(first_load=sample, warm_loads=[sample]))

    def player(self):
        sample = dict(request_return_ms=1.0, cues_grid_ms=3.0, complete_waveform_ms=9.0,
            track_ready_ms=10.0, decoder_ready_ms=8.0, settled_ms=15.0,
            max_event_gap_ms=4.0, errors=[], waveform_ready=True, workers_joined=True,
            cue_positions_match=True, native_cue_count=2, overview_count=1000,
            detail_count=10000, audio_duration_ms=12000, paused=True)
        return self.report('player', dict(source_inputs_unchanged=True, cached_records_unchanged=True,
            modes=[dict(mode=mode, uncached_generated=sample, cached_generated=[sample],
                        pinned_cached=[sample], long_cached=[sample]) for mode in ('BLUE', 'RGB', '3BAND')],
            switching_memory=[dict(rss_bytes=100000000, workers_joined=True)]))

    def planning(self):
        sample = dict(elapsed_ms=10.0, cpu_ms=9.0, final_tracks=3)
        return self.report('planning', dict(tracks=3, target_files_unchanged=True,
            source_files_unchanged=True, selection_unchanged=True,
            reports={**{role: dict(first_plan=sample, warm_plans=[sample]) for role in ('stock', 'dual')},
                     'cdj_reconciliation': dict(first_ms=3.0, warm_ms=[2.0])}))

    def test_source_drift_unknown_components_and_missing_results_refuse(self):
        valid = self.browser()
        probe.validate_report(valid)
        for patch in (dict(source_sha256_after='b' * 64), dict(source_sha256=''),
                      dict(component='unknown'), dict(schema=2), dict(result={})):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                probe.validate_report(dict(valid, **patch))

    def test_browser_needs_complete_surfaces_every_search_and_navigation(self):
        for mutate in (
                lambda value: value.update(complete_surface=False),
                lambda value: value.update(tracks=0),
                lambda value: value.update(navigation=[]),
                lambda value: value['searches'].pop(),
                lambda value: value['complete_projection'].update(elapsed_ms=-1)):
            changed = self.browser()
            mutate(changed['result'])
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                probe.validate_report(changed)

    def test_startup_needs_full_ready_handoff_and_repeat_samples(self):
        valid = self.startup()
        probe.validate_report(valid)
        for mutate in (
                lambda value: value.update(warm_loads=[]),
                lambda value: value['first_load'].update(splash_closed=False),
                lambda value: value['first_load'].update(device_backends=['soundbox.stock_ipod']),
                lambda value: value['first_load'].update(artists_rows=3),
                lambda value: value['first_load'].update(max_event_gap_ms=float('nan'))):
            changed = deepcopy(valid)
            mutate(changed['result'])
            with self.subTest(mutate=mutate), self.assertRaises((ValueError, RuntimeError)):
                probe.validate_report(changed)

    def test_partial_player_modes_caches_workers_and_readiness_refuse(self):
        valid = self.player()
        probe.validate_report(valid)
        for mutate in (
                lambda value: value.update(source_inputs_unchanged=False),
                lambda value: value.update(cached_records_unchanged=False),
                lambda value: value['modes'].pop(),
                lambda value: value['modes'][0].update(long_cached=[]),
                lambda value: value['modes'][0]['uncached_generated'].update(waveform_ready=False),
                lambda value: value['switching_memory'][0].update(workers_joined=False),
                lambda value: value['switching_memory'][0].update(rss_bytes=0)):
            changed = deepcopy(valid)
            mutate(changed['result'])
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                probe.validate_report(changed)

    def test_planning_requires_both_roles_repeated_complete_plans_and_unchanged_inputs(self):
        valid = self.planning()
        probe.validate_report(valid)
        for mutate in (
                lambda value: value.update(target_files_unchanged=False),
                lambda value: value.update(source_files_unchanged=False),
                lambda value: value.update(selection_unchanged=False),
                lambda value: value['reports'].pop('dual'),
                lambda value: value['reports']['stock'].update(warm_plans=[]),
                lambda value: value['reports']['dual']['first_plan'].update(final_tracks=2),
                lambda value: value['reports']['cdj_reconciliation'].update(warm_ms=[])):
            changed = deepcopy(valid)
            mutate(changed['result'])
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                probe.validate_report(changed)

    def test_nonfinite_boolean_or_missing_measurements_do_not_enter_evidence(self):
        for invalid in (None, True, False, '1', -1, float('nan'), float('inf')):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                probe.require_number(invalid)


class GeneratedBenchmarkInputs(unittest.TestCase):
    def test_generated_stereo_wav_has_exact_bounded_timeline_and_deterministic_content(self):
        with tempfile.TemporaryDirectory() as temporary:
            area = Path(temporary)
            first = area / 'first.wav'
            second = area / 'second.wav'
            result = probe.generated_wav(first, .1, sample_rate=44100, channels=2)
            probe.generated_wav(second, .1, sample_rate=44100, channels=2)
            self.assertEqual(result['frames'], 4410)
            self.assertEqual(result['duration_ms'], 100)
            self.assertEqual(result['logical_bytes'], 44 + 4410 * 4)
            self.assertEqual(probe.digest(first), probe.digest(second))
            with wave.open(str(first), 'rb') as source:
                self.assertEqual((source.getnchannels(), source.getframerate(), source.getnframes()), (2, 44100, 4410))
                self.assertEqual(len(source.readframes(4411)), 4410 * 4)
            probe.generated_wav(second, .1, sample_rate=44100, channels=2, amplitude=1000)
            self.assertNotEqual(probe.digest(first), probe.digest(second))

    def test_sparse_long_wav_keeps_full_logical_duration_without_a_media_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'long.wav'
            result = probe.generated_wav(path, 7200, sparse=True, sample_rate=8000)
            self.assertEqual(result['logical_bytes'], 44 + 7200 * 8000 * 2)
            self.assertEqual(result['duration_ms'], 7200000)
            with wave.open(str(path), 'rb') as source:
                source.setpos(source.getnframes() - 1)
                self.assertEqual(source.readframes(1), b'\0\0')

    def test_generated_input_refuses_invalid_or_oversized_audio(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'invalid.wav'
            for arguments in (dict(seconds=0), dict(seconds=-1), dict(seconds=10, channels=3),
                              dict(seconds=10, sample_rate=1000), dict(seconds=10, amplitude=32768),
                              dict(seconds=2**32)):
                with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                    probe.generated_wav(path, **arguments)
            self.assertFalse(path.exists())

    def test_target_witness_detects_new_removed_or_changed_synthetic_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            area = Path(temporary)
            path = area / 'catalog'
            path.write_bytes(b'original')
            original = probe.file_witness(area)
            self.assertEqual(original, probe.file_witness(area))
            path.write_bytes(b'changed')
            self.assertNotEqual(original, probe.file_witness(area))
            path.write_bytes(b'original')
            extra = area / 'unexpected'
            extra.write_bytes(b'extra')
            self.assertNotEqual(original, probe.file_witness(area))

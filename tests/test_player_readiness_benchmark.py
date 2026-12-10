"""Broad player evidence must distinguish real unique work and complete readiness."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from scripts import benchmark_player_readiness as probe


class PlayerReadinessEvidence(unittest.TestCase):
    def sample(self):
        return dict(request_return_ms=1.0, track_ready_ms=12.0, decoder_header_ms=8.0,
            complete_waveform_ms=11.0, presentation_observed_ms=15.0, settled_ms=16.0,
            max_event_gap_ms=4.0, rss_before_bytes=100, rss_peak_bytes=140, rss_settled_bytes=120,
            waveform_ready=True, workers_joined=True, identity_matches=True, cue_positions_match=True,
            transport_matches=True, presentation_observed=True, errors=[], native_cue_count=2,
            overview_count=1800, detail_count=12000, audio_duration_ms=12000, autoplay=False,
            phases={name: index + 2.0 for index, name in enumerate(probe.PHASES)},
            reused_complete_before_request=False)

    def test_no_partial_wrong_owner_or_unjoined_sample_can_pass(self):
        valid = self.sample()
        probe.validate_sample(valid)
        for name in ('waveform_ready', 'workers_joined', 'identity_matches', 'cue_positions_match',
                     'transport_matches', 'presentation_observed'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                probe.validate_sample({**valid, name: False})
        for patch in ({'errors': ['native failure']}, {'native_cue_count': 1}, {'overview_count': 0},
                      {'detail_count': 0}, {'audio_duration_ms': 0}, {'phases': {}}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                probe.validate_sample({**valid, **patch})

    def test_header_and_earlier_metadata_do_not_imply_complete_or_presented_readiness(self):
        valid = self.sample()
        for patch in ({'complete_waveform_ms': 13.0}, {'presentation_observed_ms': 9.0},
                      {'settled_ms': 14.0}, {'decoder_header_ms': 20.0},
                      {'rss_peak_bytes': 110}, {'autoplay': True},
                      {'autoplay': True, 'playing_observed_ms': 3.0}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                probe.validate_sample({**valid, **patch})
        probe.validate_sample({**valid, 'autoplay': True, 'playing_observed_ms': 13.0})

    def test_missing_invalid_and_nonfinite_values_refuse_instead_of_becoming_fast_samples(self):
        valid = self.sample()
        for name in ('request_return_ms', 'track_ready_ms', 'decoder_header_ms', 'complete_waveform_ms',
                     'presentation_observed_ms', 'settled_ms', 'max_event_gap_ms', 'rss_before_bytes',
                     'rss_peak_bytes', 'rss_settled_bytes'):
            for value in (None, True, -1, float('nan'), float('inf')):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    probe.validate_sample({**valid, name: value})

    def test_case_plan_has_thirty_repeats_and_twenty_real_unique_tracks(self):
        identities = [f'wav-{index:03}' for index in range(20)]
        plan = probe.case_plan(identities, 30)
        self.assertEqual(plan[0], ('first-cache-miss', identities[0]))
        self.assertEqual([identity for case, identity in plan if case == 'repeated-cache-hit'], [identities[0]] * 30)
        self.assertEqual([identity for case, identity in plan if case == 'unique-cache-hit'], identities)
        misses = [identity for case, identity in plan if case.endswith('cache-miss')]
        self.assertEqual(misses, identities)
        self.assertEqual(len({identity for case, identity in plan if case == 'alternating-cache-hit'}), 2)
        for ids, runs in ((['same', 'same'], 30), (['one'], 30), (identities, 0)):
            with self.subTest(ids=ids, runs=runs), self.assertRaises(ValueError):
                probe.case_plan(ids, runs)

    def corpus(self, root):
        rows = []
        for index in range(2):
            path = root / f'generated-{index:03}.wav'
            raw = f'distinct synthetic source {index}'.encode()
            path.write_bytes(raw)
            rows.append(dict(id=f'wav-{index:03}', codec='wav', index=index, file=path.name,
                             sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw), expected_duration_ms=12000))
        return dict(schema=1, scope='generated-nonsparse-offline-audio',
            spec=dict(codecs=['wav'], seconds=12, unique_tracks=2, sample_rate=44100, channels=2, sparse=False),
            rows=rows, generation_ms=0.0)

    def test_corpus_rejects_changed_bytes_symlinks_escape_and_duplicate_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self.corpus(root)
            probe.validate_corpus(root, manifest)
            for mutate in (
                    lambda value: value['rows'][0].update(file='../outside.wav'),
                    lambda value: value['rows'][0].update(sha256='0' * 64),
                    lambda value: value['rows'][1].update(id=value['rows'][0]['id']),
                    lambda value: value['rows'].pop()):
                changed = deepcopy(manifest)
                mutate(changed)
                with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                    probe.validate_corpus(root, changed)
            path = root / manifest['rows'][0]['file']
            actual = root / 'actual.wav'
            path.rename(actual)
            path.symlink_to(actual)
            with self.assertRaises(ValueError):probe.validate_corpus(root, manifest)

    def test_preexisting_corpus_never_silently_regenerates_different_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self.corpus(root)
            (root / 'corpus.json').write_text(json.dumps(manifest))
            self.assertEqual(probe.prepare_corpus(root, ('wav',), 12, 2), manifest)
            with self.assertRaisesRegex(ValueError, 'another specification'):
                probe.prepare_corpus(root, ('wav',), 240, 2)

    def test_complete_existing_surface_is_explicitly_a_reuse_not_a_new_phase_ledger(self):
        sample = self.sample()
        sample.update(reused_complete_before_request=True, complete_waveform_ms=0,
                      track_ready_ms=0, phases={})
        probe.validate_sample(sample)
        sample['reused_complete_before_request'] = False
        with self.assertRaises(ValueError):probe.validate_sample(sample)

    def test_forced_same_source_fade_cannot_attribute_old_playing_or_header_to_new_generation(self):
        # PlayerBar keeps the old accepted ID/path while its clickless fade
        # waits. The next generation starts only at click-to-source.
        player = SimpleNamespace(current_track=lambda: 'wav-000', _src_path='/generated/a.wav',
                                 _analysis_generation=11)
        expected = player._analysis_generation + 1
        self.assertFalse(probe.load_owner_matches(player, 'wav-000', Path('/generated/a.wav'), expected))
        player._analysis_generation = 12
        self.assertTrue(probe.load_owner_matches(player, 'wav-000', Path('/generated/a.wav'), expected))
        self.assertFalse(probe.load_owner_matches(player, 'wav-000', Path('/generated/b.wav'), expected))
        self.assertFalse(probe.load_owner_matches(player, 'another', Path('/generated/a.wav'), expected))
        player._analysis_generation = 13
        self.assertFalse(probe.load_owner_matches(player, 'wav-000', Path('/generated/a.wav'), expected))


if __name__ == '__main__':
    unittest.main()

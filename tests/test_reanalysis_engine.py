"""BPM/key refresh ownership and native request arithmetic on generated inputs."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from desktop.reanalysis import native_grid_intention
from soundbox import analysis, analysis_jobs, local_grid, reanalysis, prep_edits
from soundbox.library import Library, Track
from soundbox.mutation_domain import freeze_private_json
from soundbox.rekordbox_grid import Beat, read_grid, transform_grid
from soundbox.rekordbox_write import WriteProofError
from tests import test_rekordbox_grid as grid_fixture


class ReanalysisEngine(unittest.TestCase):
    def record(self):
        return dict(engine=analysis.ENGINE, path='/captured/example.wav', size=100,
            epoch=[1, 2, 100, 3, 4], sha256='a' * 64, duration=170, bpm=138,
            key='8A', first_cue=None,
            beats=[[i % 4 + 1, 317 + round(i * 60000 / 138), 138] for i in range(380)])

    def capture(self, record, native=False):
        return dict(format=reanalysis.FORMAT, session=reanalysis.SESSION, native=native, bpm='138.00', key_raw='1',
            catalogs={}, key_profile='', key_owner={}, grid_epoch=0, key_epoch=0,
            draft=reanalysis.draft_owner(record))

    def test_local_equal_tempo_keeps_the_original_start_even_without_manual_draft(self):
        old = self.record()
        detected = {**old, 'beats': [[1, 0, 138], [2, 435, 138]], 'bpm': 138.001}
        result = reanalysis.merge_local(old, detected, {'bpm': True, 'key': False}, self.capture(old))
        self.assertEqual(local_grid.effective_result(result)['beats'][0], old['beats'][0])
        self.assertEqual(local_grid.effective_result(result)['bpm'], 138)
        self.assertEqual(old, self.record())

    def test_explicit_intent_serializes_and_uses_new_id_instead_of_old_key_phase(self):
        track = Track('selected', 'Synthetic', '', 'file:///captured/example.wav', imported=True)
        lib = Library({'selected': track}, [], 'synthetic')
        old = analysis_jobs.admit([], lib, [track], {})
        old = analysis_jobs.advance(old, old[0]['id'], 'a' * 64)
        new = analysis_jobs.admit(old, lib, [track], {}, reanalysis={'selected': self.capture(self.record())})
        self.assertNotEqual(new[0]['id'], old[0]['id'])
        self.assertEqual(new[0]['phase'], 'bpm')
        self.assertFalse(new[0]['waveform'])
        self.assertEqual(analysis_jobs.validate(deepcopy(new)), new)
        self.assertEqual(old[0]['phase'], 'key')

    def test_native_request_preserves_start_and_uses_exact_existing_bpm_transform(self):
        rows = tuple(Beat(i % 4 + 1, 13800, 317 + round(i * 6000000 / 13800)) for i in range(380))
        original = grid_fixture.GridPlanningTests.metadata_snapshot(rows)
        snapshot = replace(original, track={**original.track, 'BPM': 13800})
        track = Track('selected', 'Synthetic', '', 'file:///captured/example.wav',
            source_native_id='2', source_uuid='11111111-2222-4333-8444-555555555555')
        raw = {**self.record(), 'bpm': 136.31427280832693}
        job = native_grid_intention(track, raw, snapshot)
        self.assertEqual(job['prepared']['request']['revision'], snapshot.revision)
        self.assertEqual(job['prepared']['request']['value'], 13631)
        self.assertEqual(job['grid'][0], [1, 317, 136.31])
        expected, _ = transform_grid(snapshot.dat, snapshot.ext, 'bpm', 13631)
        self.assertEqual(job['grid'], [[b.number, b.time_ms, b.tempo / 100] for b in read_grid(expected)])
        self.assertTrue(job['analysis_audio'])
        prep_edits.validate([job])
        # The source lane thaws epoch proof only at the existing trusted worker boundary.
        frozen = freeze_private_json(job)
        prep_edits.validate([frozen])

    def test_raw_inconclusive_result_never_creates_native_bpm_intention(self):
        snapshot = grid_fixture.GridPlanningTests.metadata_snapshot((Beat(1, 13800, 317), Beat(2, 13800, 752)))
        track = Track('selected', 'Synthetic', '', 'file:///captured/example.wav')
        self.assertIsNone(native_grid_intention(track, {**self.record(), 'bpm': None, 'beats': []}, snapshot))

    def test_variable_native_grid_is_not_silently_replaced(self):
        snapshot = grid_fixture.GridPlanningTests.metadata_snapshot((Beat(1, 13800, 317), Beat(2, 14000, 752)))
        track = Track('selected', 'Synthetic', '', 'file:///captured/example.wav')
        with self.assertRaisesRegex(WriteProofError, 'constant'):
            native_grid_intention(track, {**self.record(), 'bpm': 136.314}, snapshot)

    def test_changed_audio_epoch_refuses_detector_owned_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'source.wav'
            path.write_bytes(b'original exact synthetic audio')
            import hashlib
            proof = {'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                     'epoch': analysis.identity(path.stat())}
            reanalysis.verify_audio(path, proof)
            path.write_bytes(b'replacement synthetic audio')
            with self.assertRaisesRegex(ValueError, 'Audio changed'):
                reanalysis.verify_audio(path, proof)

    def test_detected_audio_marker_requires_exact_native_provenance(self):
        snapshot = grid_fixture.GridPlanningTests.metadata_snapshot((Beat(1, 13800, 317), Beat(2, 13800, 752)))
        track = Track('selected', 'Synthetic', '', 'file:///captured/example.wav',
            source_native_id='2', source_uuid='11111111-2222-4333-8444-555555555555')
        job = native_grid_intention(track, {**self.record(), 'bpm': 136.314}, snapshot)
        for changes in ({'analysis_audio': False}, {'sha256': ''}, {'analysis_audio': 'true'}, {'version': 1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                prep_edits.validate([{**job, **changes}])

    def test_interrupted_capture_requires_a_fresh_explicit_gesture(self):
        from desktop.reanalysis import current
        from types import SimpleNamespace
        capture = {**self.capture(self.record()), 'session': '0' * 32}
        track = Track('selected', 'Synthetic', '', 'file:///captured/example.wav')
        with self.assertRaisesRegex(ValueError, 'Interrupted Analyze'):
            current(SimpleNamespace(), track, capture, component='bpm')

    def test_loaded_native_bpm_spelling_keeps_the_same_captured_hundredths(self):
        from desktop.reanalysis import capture, current
        from types import SimpleNamespace
        track = Track('selected', 'Synthetic', '', 'file:///captured/example.wav', bpm='138',
            source_analysis_path='/captured/ANLZ0000.DAT')
        prep = SimpleNamespace(_analysis_grid_epochs={}, grid_view=lambda _tid: ([[1, 317, 138]], 138),
            state_lane=SimpleNamespace(queue=[]))
        window = SimpleNamespace(lib=Library({'selected': track}, [], '/captured/master.db',
            source_kind='rekordbox-db'), prep_controller=prep, metadata_controller=None,
            settings={}, _analysis_result=lambda _track: None)
        intent = capture(window, track, {'bpm': True, 'key': False})
        self.assertEqual(intent['bpm'], '138.00')
        current(window, track, intent, component='bpm')
        track.bpm = '139.00'
        with self.assertRaisesRegex(ValueError, 'saved BPM changed'):
            current(window, track, intent, component='bpm')

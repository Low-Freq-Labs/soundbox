"""Pressure receipts retain refusals and reject partial/dropped edit evidence."""
from copy import deepcopy
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

from scripts import benchmark_edit_pipeline as probe


class PressureFixtures(unittest.TestCase):
    def test_permutations_cover_every_edit_and_revisit_tracks_without_one_privileged_order(self):
        plan = probe.action_plan(3, 193)
        self.assertEqual(plan, probe.action_plan(3, 193))
        self.assertNotEqual(plan, probe.action_plan(3, 194))
        self.assertEqual([plan[64 * index]['kind'] for index in range(3)], ['grid', 'cue', 'metadata'])
        for round_number in range(3):
            rows = [row for row in plan if row['round'] == round_number]
            self.assertEqual(len(rows), 64)
            for track in ('7', '8'):
                edits = [row for row in rows if row['track'] == track]
                self.assertEqual({row['field'] for row in edits if row['kind'] == 'metadata'}, set(probe.FIELDS))
                self.assertEqual({row['operation'] for row in edits if row['kind'] == 'grid'}, set(probe.GRID_ACTIONS))
                self.assertEqual({(row['page'], row['slot']) for row in edits if row['kind'] == 'cue'},
                                 {(page, slot) for page in ('hot', 'memory') for slot in range(8)})
            self.assertGreater(sum(a['track'] != b['track'] for a, b in zip(rows, rows[1:])), 12)
        for rounds in (0, 21):
            with self.assertRaises(ValueError):probe.action_plan(rounds)

    def test_effective_values_include_unchanged_native_cells_without_inventing_an_overlay(self):
        track = SimpleNamespace(track_id='1', key='8A', name='Title', artist='Artist', genre='Genre',
            info=dict(album='Album', label='Label'), source_metadata_raw=dict(
                ReleaseYear=2026, Commnt='Native comment', Rating=3, ColorID='5', KeyID='700'))
        controller = SimpleNamespace(display_fields=lambda _track: {'comments': 'Pending comment'})
        values = probe.effective_metadata(controller, track)
        self.assertEqual(values['key'], '700')
        self.assertEqual(values['year'], '2026')
        self.assertEqual(values['comments'], 'Pending comment')
        self.assertEqual(values['artist'], 'Artist')
        key_controller = SimpleNamespace(pending=[dict(local_id='1', request=dict(fields=[
            dict(field='key', value='701')]))], display_fields=lambda _track: {'key': '9A'})
        self.assertEqual(probe.effective_metadata(key_controller, track)['key'], '701')
        catalogs = {'key': [dict(ID='700', ScaleName='Am'), dict(ID='701', ScaleName='Em')]}
        self.assertTrue(probe.metadata_feedback(key_controller, track, 'key', '701', catalogs))
        self.assertFalse(probe.metadata_feedback(key_controller, track, 'key', '700', catalogs))

    def test_dispatch_and_paint_timers_end_before_slow_independent_oracle(self):
        clock = [0.0]
        def advance(seconds):clock[0] += seconds
        app = SimpleNamespace(processEvents=lambda: advance(.005))
        def grab():
            advance(.003)
            return SimpleNamespace(isNull=lambda: False)
        window = SimpleNamespace(grab=grab)
        def dispatch():
            advance(.002)
            return True
        with mock.patch.object(probe.time, 'perf_counter', side_effect=lambda: clock[0]):
            result = probe.measure_gesture(app, window, dispatch, capture=lambda: 'immediate')
            advance(5)  # A deliberately slow independent domain oracle.
        self.assertAlmostEqual(result['request_return_ms'], 2)
        self.assertAlmostEqual(result['feedback_proxy_ms'], 10)
        self.assertEqual(result['immediate'], 'immediate')
        self.assertTrue(result['painted'])

    def test_timed_hold_releases_a_synchronous_old_path_without_gui_event_pumping(self):
        hold, entered, released, close = probe.timed_gate(5)
        try:
            completed = threading.Event()
            worker = threading.Thread(target=lambda: (hold(), completed.set()))
            worker.start()
            self.assertTrue(entered.wait(1))
            self.assertTrue(completed.wait(1))
            worker.join()
            self.assertTrue(released.is_set())
            hold()  # Repeated operations never create another timed hold.
        finally:close()

    def test_distribution_keeps_tail_and_refuses_nonmeasurements(self):
        result = probe.distribution(list(range(1, 101)))
        self.assertEqual((result['median_ms'], result['p95_ms'], result['p99_ms'], result['maximum_ms']),
                         (50.5, 95, 99, 100))
        for values in ([], [True], [-1], [float('nan')], [float('inf')], ['1']):
            with self.assertRaises(ValueError):probe.distribution(values)


class PressureEvidence(unittest.TestCase):
    def gui(self):
        refusal = dict(accepted=False, request_return_ms=1, refusal_reason='Library operation in progress')
        return dict(events=[dict(accepted=True, request_return_ms=2), refusal],
                    heartbeat=dict(samples_ms=[2, 3]), requested=2, accepted=1, refused=[refusal],
                    exact_final_prep=True, exact_final_metadata=True,
                    local_workers_drained=True, admission_errors={})

    def test_refusals_remain_valid_observed_findings_but_need_exact_accounting(self):
        probe.validate_evidence('gui', self.gui())
        for mutate in (lambda row: row.update(accepted=2), lambda row: row.update(refused=[]),
                       lambda row: row['refused'][0].update(refusal_reason=''),
                       lambda row: row.update(exact_final_prep=False),
                       lambda row: row.update(local_workers_drained=False),
                       lambda row: row.update(admission_errors={'7': 'lost write'})):
            changed = self.gui(); mutate(changed)
            with self.assertRaises(ValueError):probe.validate_evidence('gui', changed)

    def test_native_result_needs_exact_candidate_and_companion_preservation(self):
        valid = dict(events=[dict(elapsed_ms=2)], heartbeat=dict(samples_ms=[2]),
                     exact_cues_and_grid=True, native_grid_companion_unchanged=True)
        probe.validate_evidence('native_prep', valid)
        for field in ('exact_cues_and_grid', 'native_grid_companion_unchanged'):
            with self.assertRaises(ValueError):probe.validate_evidence('native_prep', dict(valid, **{field: False}))

    def test_metadata_needs_every_native_request_durable_before_sql_and_final_ack_retired(self):
        valid = dict(samples=[dict(accepted=True, request_return_ms=2, native_operation_ids=['native-1'], track='1', field='title', value='Requested')], heartbeat=dict(samples_ms=[2]),
                     requested=1, accepted=1, refused=[], exact_final=True, workers_drained=True,
                     canonical_queue_empty=True, canonical_ack_empty=True,
                     native_timeline=[dict(canonical_request_before_sql=True, operation_id='native-1')],
                     acknowledgement_timeline=[dict(operation_id='native-1', noop=False, track='1', field='title', value='Requested')])
        probe.validate_evidence('metadata', valid)
        transitioned = deepcopy(valid)
        transitioned['samples'][0]['native_operation_ids'] = []
        transitioned['samples'][0]['noop_operation_ids'] = ['native-1']
        probe.validate_evidence('metadata', transitioned)
        noop = deepcopy(valid)
        noop['samples'][0]['native_operation_ids'] = []
        noop['samples'][0]['noop_operation_ids'] = ['ack-only']
        noop['native_timeline'] = []
        noop['acknowledgement_timeline'] = [dict(operation_id='ack-only', noop=True, track='1', field='title', value='Requested')]
        probe.validate_evidence('metadata', noop)
        for mutate in (lambda row: row.update(canonical_queue_empty=False),
                       lambda row: row.update(canonical_ack_empty=False),
                       lambda row: row.update(native_timeline=[]),
                       lambda row: row.update(acknowledgement_timeline=[]),
                       lambda row: row['acknowledgement_timeline'][0].update(value='Wrong'),
                       lambda row: row['native_timeline'][0].update(canonical_request_before_sql=False)):
            changed = deepcopy(valid); mutate(changed)
            with self.assertRaises(ValueError):probe.validate_evidence('metadata', changed)

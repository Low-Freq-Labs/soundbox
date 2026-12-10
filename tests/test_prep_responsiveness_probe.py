"""Complete prep evidence is immutable, bounded, joined and independently read."""
import json
from copy import deepcopy
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from scripts import benchmark_prep_responsiveness as probe
from soundbox.mutation_domain import FrozenDict, FrozenList, freeze_private_json, observe


class SpoolingEvidence(unittest.TestCase):
    def frame(self, value=1):
        return probe.EvidenceFrame(freeze_private_json({'grid': [[1, value, 128.0]]}),
            freeze_private_json([[1, value, 128.0]]), freeze_private_json([]), freeze_private_json({}), '7')

    def test_full_values_survive_join_and_private_temp_cleanup(self):
        with tempfile.TemporaryDirectory(prefix='prep-probe-test-') as temporary:
            writer = probe.EvidenceWriter(Path(temporary) / 'evidence', 2)
            frame = self.frame()
            writer.submit('0-0', frame)
            writer.close()
            evidence = writer.read('0-0')
            self.assertEqual(evidence['job'], {'grid': [[1, 1, 128.0]]})
            self.assertEqual(evidence['waveform'], [[1, 1, 128.0]])
            self.assertEqual(evidence['wave_track'], '7')
            receipt = writer.receipt()
            self.assertTrue(receipt['joined']);self.assertEqual(receipt['pending'], 0)
            self.assertEqual(len(receipt['records']), 1)
            self.assertEqual(receipt['records'][0]['bytes'], len((writer.root / '0-0.json').read_bytes()))
            directory = writer.root
        self.assertFalse(directory.exists())

    def test_mutable_live_containers_and_duplicate_or_unsafe_identity_refuse(self):
        with tempfile.TemporaryDirectory() as temporary:
            writer = probe.EvidenceWriter(temporary)
            try:
                for frame in (probe.EvidenceFrame({}, self.frame().waveform, self.frame().cues, self.frame().metadata, '7'),
                              probe.EvidenceFrame(self.frame().job, [], self.frame().cues, self.frame().metadata, '7')):
                    with self.assertRaises(ValueError):writer.submit('0-0', frame)
                for identity in ('../private', '', 'abc'):
                    with self.assertRaises(ValueError):writer.submit(identity, self.frame())
                writer.submit('0-0', self.frame())
                with self.assertRaises(ValueError):writer.submit('0-0', self.frame())
            finally:writer.close()
            with self.assertRaises(ValueError):writer.submit('0-1', self.frame())

    def test_writer_refuses_hidden_mutability_cycles_and_nonfinite_json(self):
        for value in ([1], {'x': 1}, (float('nan'),), (float('inf'),)):
            with self.subTest(value=value), self.assertRaises(ValueError):probe.immutable_graph(value)
        malformed = list.__new__(FrozenList)
        list.__init__(malformed, [malformed])
        with self.assertRaises(ValueError):probe.immutable_graph(malformed)
        probe.immutable_graph((self.frame().job, self.frame().waveform))

    def test_bounded_queue_retains_every_slow_witness_and_reports_backpressure(self):
        with tempfile.TemporaryDirectory() as temporary:
            writer = probe.EvidenceWriter(temporary, 1)
            entered, release = threading.Event(), threading.Event()
            original = writer._write
            def held(identity, frame):
                if identity == '0-0':
                    entered.set()
                    if not release.wait(3):raise RuntimeError('Test evidence hold timed out')
                return original(identity, frame)
            with mock.patch.object(writer, '_write', side_effect=held):
                writer.submit('0-0', self.frame())
                self.assertTrue(entered.wait(2))
                writer.submit('0-1', self.frame(2))
                timer = threading.Timer(.02, release.set);timer.start()
                try:writer.submit('0-2', self.frame(3))
                finally:release.set();timer.join();writer.close()
            self.assertEqual([writer.read(f'0-{index}')['waveform'][0][1] for index in range(3)], [1, 2, 3])
            self.assertEqual(len(writer.records), 3)
            self.assertEqual(writer.peak_pending, 3)
            self.assertEqual(writer.peak_queued, 1)
            self.assertEqual(len(writer.backpressure), 1)

    def test_writer_error_is_joined_and_never_reported_as_complete_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            writer = probe.EvidenceWriter(temporary)
            malformed = list.__new__(FrozenList);list.__init__(malformed, [[1, 2, 3]])
            frame = probe.EvidenceFrame(self.frame().job, malformed, self.frame().cues, self.frame().metadata, '7')
            writer.submit('0-0', frame)
            with self.assertRaises(RuntimeError):writer.close()
            self.assertFalse(writer.thread.is_alive());self.assertEqual(writer.pending, 0)
            self.assertEqual(writer.records, [])

    def test_first_noop_callback_detaches_plain_branches_and_reuses_immutable_large_grid(self):
        grid = freeze_private_json([[index % 4 + 1, index * 500, 128.0] for index in range(15360)])
        original = dict(id='original-seed', grid=grid, epoch=[1, 2, 3, 4, 5], operations=[],
                        cues=[dict(kind='hot', slot=0, position_ms=777)])
        captured = probe.freeze_callback_job(original)
        self.assertIs(type(captured), FrozenDict)
        self.assertIs(captured['grid'], grid)
        self.assertIsNot(captured['epoch'], original['epoch'])
        original['epoch'][0] = 99
        original['cues'][0]['position_ms'] = 888
        self.assertEqual(captured['epoch'], [1, 2, 3, 4, 5])
        self.assertEqual(captured['cues'][0]['position_ms'], 777)
        probe.immutable_graph(captured)
        self.assertIs(probe.freeze_callback_job(captured), captured)
        with tempfile.TemporaryDirectory() as temporary:
            writer = probe.EvidenceWriter(temporary)
            writer.submit('0-0', probe.EvidenceFrame(captured, grid, freeze_private_json([]), freeze_private_json({}), '7'))
            writer.close()
            self.assertEqual(writer.read('0-0')['job'], captured)

    def test_callback_snapshot_refuses_live_observed_cycles_and_unbounded_mutable_grids(self):
        cycle = {};cycle['cycle'] = cycle
        for value in (observe({'grid': []}), {'grid': observe([])}, cycle,
                      {'grid': list(range(5000))}, {'value': float('nan')}, {'value': object()}):
            with self.subTest(kind=type(value)), self.assertRaises(ValueError):probe.freeze_callback_job(value)


class PrepProbeAccounting(unittest.TestCase):
    def cycle(self, iteration, handler=1.0, paint=2.0, gap=3.0):
        return dict(iteration=iteration, phase='first_use' if iteration == 0 else 'repeat',
            events=[dict(request_return_ms=handler, complete_prepared_paint_ms=paint, canonical_durable_ms=5.0)],
            heartbeat={'samples_ms': [gap]})

    def writer_receipt(self):
        return dict(capacity=2, peak_pending=2, pending=0, joined=True, backpressure=[])

    def test_default_scope_includes_thirty_repeats_and_both_complete_mixed_plans(self):
        args = probe.arguments(['--out', 'unused.json'])
        self.assertEqual(args.runs, 30);self.assertEqual(args.scenarios, list(probe.SCENARIOS))
        self.assertEqual(probe.action_plan('existing_grid'),
                         [dict(track='7', kind='grid', operation='shift+', round=0)])
        for scenario in ('empty_mixed', 'existing_mixed'):
            plan = probe.action_plan(scenario)
            self.assertEqual(len(plan), 66)
            self.assertEqual({row['track'] for row in plan}, {'7', '8'})
            self.assertEqual({row['kind'] for row in plan}, {'cue', 'grid', 'metadata'})
            self.assertEqual({row['page'] for row in plan if row['kind'] == 'cue'}, {'hot', 'memory'})
            self.assertEqual({row['field'] for row in plan if row['kind'] == 'metadata'},
                {'title', 'artist', 'album', 'genre', 'year', 'comments', 'rating', 'label', 'color', 'key'})

    def test_first_use_stays_separate_and_slow_heartbeat_is_never_trimmed(self):
        cycles = [self.cycle(index) for index in range(31)]
        cycles[0]['events'][0]['request_return_ms'] = 999.0
        cycles[-1]['heartbeat']['samples_ms'].append(500.0)
        result = probe.summarize(cycles, 30, self.writer_receipt())
        self.assertEqual(result['metrics']['request_return_ms']['p95_ms'], 1.0)
        self.assertEqual(result['max_event_gap_ms'], 500.0)
        self.assertFalse(result['qualified'])
        self.assertEqual(result['violations'][0]['observed_ms'], 500.0)

    def test_short_diagnostics_or_evidence_backlog_cannot_qualify(self):
        cycles = [self.cycle(0), self.cycle(1)]
        self.assertFalse(probe.summarize(cycles, 1, self.writer_receipt())['qualified'])
        receipt = self.writer_receipt();receipt['backpressure'] = [{'elapsed_ms': 1.0}]
        self.assertFalse(probe.summarize([self.cycle(i) for i in range(31)], 30, receipt)['evidence_queue_bounded'])
        with self.assertRaises(ValueError):probe.summarize(cycles, 30, receipt)

    def test_json_oracle_keeps_numeric_types_and_negative_zero(self):
        self.assertFalse(probe.same_json([1], [True]))
        self.assertFalse(probe.same_json([1], [1.0]))
        self.assertFalse(probe.same_json([-0.0], [0.0]))
        self.assertTrue(probe.same_json({'x': [1, 2.0]}, {'x': [1, 2.0]}))

    def test_chunked_encoder_retains_every_row_and_exact_canonical_json(self):
        value = {'job': {'grid': [[index % 4 + 1, index * 500, 128.0] for index in range(15360)],
                         'error': '', 'negative_zero': -0.0}, 'cues': []}
        chunks = list(probe.json_chunks(value))
        self.assertEqual(b''.join(chunks), probe.canonical(value))
        self.assertLess(max(map(len, chunks)), 65536)

    def report(self):
        cycles = []
        records = []
        for iteration in range(2):
            event = dict(index=0, accepted=True, kind='grid', request_return_ms=1.0,
                prepared_feedback_ms=2.0, complete_prepared_paint_ms=3.0, canonical_durable_ms=4.0,
                immediate_witness=f'{iteration}-0', prepared_witness=f'{iteration}-1')
            captures = [{'witness': event[key]} for key in ('immediate_witness', 'prepared_witness')]
            records.extend({'identity': item['witness']} for item in captures)
            cycles.append(dict(iteration=iteration, phase='first_use' if iteration == 0 else 'repeat',
                events=[event], capture_overhead=captures, heartbeat={'samples_ms': [5.0]},
                cpu_ms=6.0, timed_ms=7.0, native_writes=0,
                memory=dict(rss_bytes=100, helpers={}, aggregate_rss_bytes=100),
                proof=dict(exact_final_prep=True, exact_final_metadata=True)))
        receipt = dict(self.writer_receipt(), records=records)
        workload = dict(scenario='empty_grid', grid_rows=15360, duration_seconds=7200,
                        source_sentinel_unchanged=True, cycles=cycles, evidence_writer=receipt,
                        summary=probe.summarize(cycles, 1, receipt))
        return dict(schema=1, scope='bounded-heap-prep-fixture', runs=1,
            source_sha256='a' * 64, source_sha256_after='a' * 64, probe_sha256='b' * 64,
            workloads=[workload], failure_cases=[dict(case=kind, expected_error=True,
                exact_canonical_unchanged=True, source_token_released=True, workers_joined=True,
                operation_id='original', retained_operation_id='original', native_writes=0)
                for kind in ('source_session_aba', 'loaded_audio_epoch_changed', 'preparation_launch_error')])

    def test_receipt_rejects_source_drift_missing_full_witness_or_unjoined_worker(self):
        report = self.report();probe.validate_report(report)
        mutations = (
            lambda value: value.update(source_sha256_after='c' * 64),
            lambda value: value.update(probe_sha256=''),
            lambda value: value.update(runs=True),
            lambda value: value.update(failure_cases=[]),
            lambda value: value['workloads'][0]['cycles'][1]['events'][0].update(canonical_durable_ms=1.0),
            lambda value: value['workloads'][0]['cycles'][1]['events'][0].update(request_return_ms=100.0),
            lambda value: value['workloads'][0]['evidence_writer'].update(joined=False),
            lambda value: value['workloads'][0]['evidence_writer']['records'].pop(),
            lambda value: value['workloads'][0]['cycles'][1].update(native_writes=1),
            lambda value: value['workloads'][0]['cycles'][1]['proof'].update(exact_final_prep=False),
        )
        for mutate in mutations:
            changed = deepcopy(report);mutate(changed)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):probe.validate_report(changed)


class FullReplayOracle(unittest.TestCase):
    def fixture(self, root):
        from soundbox import prep_edits
        baseline = dict(version=2, id='00000000-0000-0000-0000-000000000001', track_id='7',
            path='/generated.wav', epoch=[1, 2, 3, 4, 5], native_ready=True, sha256='', duration=2.0,
            source='/generated.db', library_id='generated', grid=[[1, 39, 128.0], [2, 508, 128.0]],
            cues=[], operations=[], prepared=None, error='')
        baseline = prep_edits.operation(baseline, 'grid', 'shift', 1)
        after = prep_edits.operation(baseline, 'grid', 'shift', 1)
        identity = after['operations'][-1]['id']
        writer = probe.EvidenceWriter(root)
        immediate = probe.EvidenceFrame(None, freeze_private_json(baseline['grid']), freeze_private_json([]), freeze_private_json({}), '7')
        prepared = probe.EvidenceFrame(freeze_private_json(after), freeze_private_json(after['grid']), freeze_private_json([]), freeze_private_json({}), '7')
        writer.submit('0-0', immediate);writer.submit('0-1', prepared);writer.close()
        events = [dict(index=0, track='7', kind='grid', accepted=True, native_operation='shift', value=1,
            operation_id=identity, immediate_witness='0-0', prepared_witness='0-1', durable_at=10)]
        timeline = [dict(kind='immediate', witness='0-0'), dict(kind='prepared', witness='0-1')]
        final = {'settings': {prep_edits.KEY: [after]}}
        metadata = type('Metadata', (), {'pending': []})()
        return {'7': baseline}, events, timeline, writer, {}, baseline['grid'], final, metadata, {'7': object()}, {}

    def test_complete_grid_job_waveform_and_exact_final_json_are_replayed(self):
        with tempfile.TemporaryDirectory() as temporary:
            args = self.fixture(temporary)
            result = probe.replay_cycle(*args)
            self.assertTrue(result['exact_final_prep']);self.assertEqual(result['complete_waveform_proofs'], 2)

    def test_mutated_full_job_waveform_or_retained_final_field_is_detected(self):
        for mutation in ('job', 'waveform', 'cues', 'final'):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temporary:
                args = self.fixture(temporary)
                if mutation == 'final':args[6]['settings']['pending_prep_edits'][0]['error'] = 'lost retained field'
                else:
                    path = Path(temporary) / '0-1.json'
                    witness = json.loads(path.read_bytes())
                    if mutation == 'job':witness['job']['grid'][1][1] += 1
                    elif mutation == 'cues':witness['cues'] = [{'kind': 'hot', 'slot': 0, 'position_ms': 777}]
                    else:witness['waveform'][1][1] += 1
                    path.write_bytes(probe.canonical(witness))
                with self.assertRaises(ValueError):probe.replay_cycle(*args)

    def test_missing_complete_callback_or_durable_endpoint_refuses(self):
        for field in ('prepared_witness', 'durable_at'):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                args = self.fixture(temporary)
                del args[1][0][field]
                with self.assertRaises(ValueError):probe.replay_cycle(*args)

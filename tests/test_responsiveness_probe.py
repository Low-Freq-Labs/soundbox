"""Responsiveness evidence retains slow samples and rejects incomplete surfaces."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from scripts import benchmark_responsiveness as probe


class ResponsivenessEvidence(unittest.TestCase):
    def sample(self, phase='repeat', **changes):
        return dict(phase=phase, iteration=1, kind='prepared', request_return_ms=1.0,
            complete_paint_proxy_ms=3.0, max_event_gap_ms=4.0, cpu_ms=2.0,
            event_gaps_ms=[2.0, 4.0], complete_surface=True, rss_bytes=100_000_000, **changes)

    def report(self, runs=1):
        samples = {'collection': [self.sample('first_use'), *[self.sample() for _ in range(runs)]]}
        interactions = probe.summarize_interactions(samples, runs)
        return dict(schema=1, scope='soundbox-responsiveness', source_sha256='a' * 64,
            source_sha256_after='a' * 64, probe_sha256='b' * 64, runs=runs,
            workloads=[dict(tracks=100_000, source_sentinel_unchanged=True,
                interactions=interactions, unmeasured=probe.UNMEASURED,
                memory=[dict(iteration=index, pid=100, rss_bytes=100_000_000, helpers={},
                             aggregate_rss_bytes=100_000_000) for index in range(runs + 1)],
                navigation_proxy=dict(loaded=True, audible=False, track_id='generated', source_valid=True),
                acceptance=probe.acceptance(interactions, runs))])

    def test_source_drift_missing_fingerprints_and_empty_scopes_refuse(self):
        report = self.report()
        probe.validate_report(report)
        for patch in (dict(source_sha256_after='c' * 64), dict(probe_sha256=''),
                      dict(source_sha256=True), dict(source_sha256='g' * 64),
                      dict(workloads=[]), dict(runs=0), dict(runs=True), dict(schema=2)):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                probe.validate_report(dict(report, **patch))

    def test_partial_mislabeled_nonfinite_and_unpreserved_observations_refuse(self):
        mutations = (
            lambda work: work.update(source_sentinel_unchanged=False),
            lambda work: work.update(unmeasured={}),
            lambda work: work.update(interactions={}),
            lambda work: work.update(navigation_proxy={}),
            lambda work: work.update(memory=[]),
            lambda work: work['memory'][0].update(rss_bytes=True),
            lambda work: work['memory'][0].update(aggregate_rss_bytes=1),
            lambda work: work['memory'][0].update(helpers={'browser_query': dict(pid=200,
                running=True, rss_bytes=50_000_000)}),
            lambda work: work['interactions']['collection'].update(repeated=[]),
            lambda work: work['interactions']['collection']['first_use'].update(phase='repeat'),
            lambda work: work['interactions']['collection']['repeated'][0].update(complete_surface=False),
            lambda work: work['interactions']['collection']['repeated'][0].update(cpu_ms=float('nan')),
            lambda work: work['interactions']['collection']['repeated'][0].update(rss_bytes=0),
            lambda work: work['interactions']['collection']['repeated'][0].update(event_gaps_ms=[]),
            lambda work: work['interactions']['collection']['repeated'][0].update(max_event_gap_ms=3.0),
        )
        for mutate in mutations:
            report = self.report()
            mutate(report['workloads'][0])
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                probe.validate_report(report)

    def test_recomputed_summaries_and_acceptance_cannot_hide_a_slow_sample(self):
        report = self.report(30)
        work = report['workloads'][0]
        interaction = work['interactions']['collection']
        interaction['repeated'][-1].update(max_event_gap_ms=500.0, event_gaps_ms=[2.0, 500.0])
        with self.assertRaises(ValueError):
            probe.validate_report(report)
        for metric in probe.METRICS:
            interaction['summary'][metric] = probe.distribution([row[metric] for row in interaction['repeated']])
        with self.assertRaises(ValueError):
            probe.validate_report(report)
        work['acceptance'] = probe.acceptance(work['interactions'], 30)
        probe.validate_report(report)
        self.assertFalse(work['acceptance']['measured_targets_met'])
        self.assertEqual(work['acceptance']['violations'], [dict(interaction='collection',
            metric='max_event_gap_ms', observed_ms=500.0, target_ms=50.0)])

    def test_first_use_remains_separate_and_short_diagnostics_are_unqualified(self):
        samples = {'collection': [self.sample('first_use'), self.sample()]}
        samples['collection'][0]['request_return_ms'] = 1000.0
        result = probe.summarize_interactions(samples, 1)
        self.assertEqual(result['collection']['first_use']['request_return_ms'], 1000.0)
        self.assertEqual(result['collection']['summary']['request_return_ms']['p95_ms'], 1.0)
        self.assertFalse(probe.acceptance(result, 1)['qualified_repetitions'])
        self.assertTrue(self.report(30)['workloads'][0]['acceptance']['qualified_repetitions'])

    def test_search_has_its_own_complete_result_budget_and_handler_budget(self):
        samples = {'search:needle': [self.sample('first_use'), self.sample()]}
        samples['search:needle'][0]['kind'] = 'search'
        samples['search:needle'][1].update(kind='search', complete_paint_proxy_ms=80.0)
        result = probe.summarize_interactions(samples, 1)
        self.assertTrue(probe.acceptance(result, 1)['measured_targets_met'])
        result['search:needle']['summary']['request_return_ms']['p95_ms'] = 9.0
        self.assertEqual(probe.acceptance(result, 1)['violations'][0]['metric'], 'handler_p95_ms')

    def test_missing_repeats_and_invalid_distributions_refuse(self):
        with self.assertRaises(ValueError):
            probe.summarize_interactions({'collection': [self.sample('first_use')]}, 1)
        for invalid in ([], [None], [True], ['1'], [-1], [float('inf')], [float('nan')]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                probe.distribution(invalid)
        self.assertEqual(probe.distribution([1, 2, 50])['maximum_ms'], 50)


class GeneratedResponsivenessInputs(unittest.TestCase):
    def test_large_lists_preserve_repeated_songs_and_unique_native_occurrences(self):
        with tempfile.TemporaryDirectory() as temporary:
            library, custom = probe.generated_library(Path(temporary), 100)
            self.assertEqual(library.track_count, 100)
            ordinary, full, smart = library.playlists
            self.assertEqual(len(full.keys), 100)
            self.assertEqual(ordinary.keys[-3:], ['1', '100', '1'])
            self.assertEqual(custom['Local'], ordinary.keys)
            self.assertEqual(smart.keys, full.keys[::2])
            members = [row for row in library.source_playlist_catalog['members']
                       if row['PlaylistID'] == ordinary.pid]
            self.assertEqual([row['ContentID'] for row in members], ordinary.keys)
            self.assertEqual(len({row['ID'] for row in members}), len(ordinary.keys))
            self.assertEqual(len({row['UUID'] for row in members}), len(ordinary.keys))
            self.assertEqual(Path(library.source).read_bytes(), b'Generated identity sentinel; never SQL')
            self.assertTrue(all(track.source_uuid and track.added_ts for track in library.tracks_by_id.values()))
            self.assertTrue(all(not track.path.exists() for track in library.tracks_by_id.values()))
            self.assertEqual([track.track_id for track in library.resolve(ordinary)], ordinary.keys)

    def test_generated_inventory_bounds_do_not_create_any_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for value in (0, 3, True, 100_001):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    probe.generated_library(root, value)
            self.assertEqual(list(root.iterdir()), [])

    def test_default_cli_requires_thirty_samples_and_both_library_sizes(self):
        args = probe.arguments(['--out', '/unused/report.json'])
        self.assertEqual(args.runs, 30)
        self.assertEqual(args.tracks, [10_000, 100_000])
        self.assertIsNone(args.actions)

    def test_readiness_includes_controller_and_model_queries(self):
        window = SimpleNamespace(model=SimpleNamespace(query_pending=False),
                                 _browser_queries=SimpleNamespace(pending=False))
        self.assertTrue(probe.browser_ready(window))
        window._browser_queries.pending = True
        self.assertFalse(probe.browser_ready(window))
        window._browser_queries.pending = False
        window.model.query_pending = True
        self.assertFalse(probe.browser_ready(window))

    def test_cycle_memory_counts_main_and_each_exact_owned_helper_once(self):
        browser = SimpleNamespace(pid=200, poll=lambda: None)
        cache = SimpleNamespace(pid=300, poll=lambda: None)
        native = SimpleNamespace(pid=400, poll=lambda: 0)
        window = SimpleNamespace(_browser_queries=SimpleNamespace(service=SimpleNamespace(process=browser)),
            _cache_process=SimpleNamespace(process=cache), native_reader=SimpleNamespace(worker=SimpleNamespace(process=native)))
        with mock.patch.object(probe, 'rss_bytes', side_effect=lambda pid=None: {None: 100, 200: 20, 300: 30}[pid]):
            result = probe.memory_sample(window, 7)
        self.assertEqual(result['iteration'], 7)
        self.assertEqual(result['rss_bytes'], 100)
        self.assertEqual(result['aggregate_rss_bytes'], 150)
        self.assertEqual(result['helpers'], dict(browser_query=dict(pid=200, running=True, rss_bytes=20),
            cache=dict(pid=300, running=True, rss_bytes=30), native_reader=dict(pid=400, running=False, rss_bytes=0)))

    def test_cycle_memory_refuses_aliasing_instead_of_double_counting_an_actor(self):
        process = SimpleNamespace(pid=200, poll=lambda: None)
        window = SimpleNamespace(_browser_queries=SimpleNamespace(service=SimpleNamespace(process=process)),
                                 _cache_process=SimpleNamespace(process=process))
        with mock.patch.object(probe, 'rss_bytes', return_value=100), self.assertRaisesRegex(RuntimeError, 'aliases'):
            probe.memory_sample(window, 0)


class CompleteInteractionMeasurement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_asynchronous_result_is_ready_before_paint_and_independent_verification(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QImage
        ready = []
        seen = []

        def dispatch():
            QTimer.singleShot(5, lambda: ready.append(True))

        def paint():
            self.assertEqual(ready, [True])
            seen.append('paint')
            return QImage(2, 2, QImage.Format_ARGB32)

        def verify():
            self.assertEqual(seen, ['paint'])
            seen.append('verify')
            return True

        result = probe.measure(self.app, probe.Interaction('async', dispatch,
            ready=lambda: bool(ready), verify=verify), paint=paint)
        self.assertEqual(seen, ['paint', 'verify'])
        self.assertGreaterEqual(result['complete_paint_proxy_ms'], result['request_return_ms'])
        self.assertTrue(result['complete_surface'])
        self.assertEqual(result['max_event_gap_ms'], max(result['event_gaps_ms']))

    def test_preparation_finishes_before_timed_dispatch(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QImage
        events = []

        def prepare():
            QTimer.singleShot(5, lambda: events.append('prepared'))

        def dispatch():
            self.assertEqual(events, ['prepared'])
            events.append('dispatched')

        probe.measure(self.app, probe.Interaction('prepared', dispatch, prepare=prepare),
            preparation_ready=lambda: bool(events), paint=lambda: QImage(2, 2, QImage.Format_ARGB32))
        self.assertEqual(events, ['prepared', 'dispatched'])

    def test_timed_out_completion_refuses_instead_of_painting_partial_results(self):
        with self.assertRaisesRegex(RuntimeError, 'complete result did not arrive'):
            probe.await_ready(lambda: False, timeout_ms=1, label='timed out')

    def test_incomplete_paint_and_failed_independent_oracle_refuse(self):
        from PySide6.QtGui import QImage
        with self.assertRaisesRegex(RuntimeError, 'paint proxy'):
            probe.measure(self.app, probe.Interaction('partial', lambda: None), paint=QImage)
        with self.assertRaisesRegex(RuntimeError, 'independent oracle'):
            probe.measure(self.app, probe.Interaction('wrong', lambda: None, verify=lambda: False),
                paint=lambda: QImage(2, 2, QImage.Format_ARGB32))

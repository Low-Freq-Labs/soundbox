"""Large display refreshes stay detached, complete and source-owned until join."""
from copy import deepcopy
from dataclasses import replace
import gc
import threading
import time
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent, QThread, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desktop.browser_preparation import BrowserPreparation, BrowserPreparationScope
from soundbox.browser_structure import BrowserStructureChanged, _Signature, structure_signature
from soundbox.browser_views import BrowserViews
from soundbox.library import Library, LibraryTag, Playlist, Track
from soundbox.mutation_domain import ObservedDict


def source(count=3):
    tracks = {str(index): Track(str(index), 'Title '+str(index), 'Artist',
        'file:///never-open/'+str(index)+'.wav', bpm='140', source_uuid='track-'+str(index))
        for index in range(count)}
    keys = list(tracks)
    # Deliberate duplicate: source occurrence identity is distinct from track ID.
    keys.append(keys[0])
    members = [dict(ID='m'+str(index), UUID='member-'+str(index), PlaylistID='p',
        ContentID=identity, TrackNo=index+1, rb_local_deleted=0)
        for index, identity in enumerate(keys)]
    library = Library(tracks, [Playlist('Native', ['Folder'], keys, 'p')],
        '/never-open/source.db', source_kind='rekordbox-db', source_library_id='synthetic',
        source_tags=[LibraryTag('t', 'Tag', source_uuid='tag-uuid')],
        source_playlist_catalog=dict(nodes=[dict(ID='p', UUID='playlist', Attribute=0)], members=members))
    rows = {identity: dict(id=identity, title=track.name, artist=track.artist, comments='old', art='miss')
            for identity, track in tracks.items()}
    sort_keys = {identity: (0, track.name.casefold()) for identity, track in tracks.items()}
    return library, rows, sort_keys


class StructureSignatures(unittest.TestCase):
    def setUp(self):
        self.library, self.rows, self.sort_keys = source()
        self.custom = {'Local': ['2', '0', '2']}

    def signature(self, library=None, **overrides):
        options = dict(collection_ids=['0', '1', '2'], sort_keys=self.sort_keys,
                       recency=None, occurrence_aliases={})
        options.update(overrides)
        return structure_signature(library or self.library, self.custom, **options)

    def test_detached_equal_structure_and_display_scalars_reuse_but_order_facts_do_not(self):
        original = self.signature()
        detached = deepcopy(self.library)
        detached.tracks_by_id['0'].name = 'Renamed title'
        detached.tracks_by_id['0'].info['comments'] = 'New note'
        self.assertEqual(self.signature(detached), original)
        self.assertNotEqual(self.signature(sort_keys={**self.sort_keys, '0': (0, 'renamed title')}), original)
        self.assertNotEqual(self.signature(collection_ids=['1', '0', '2']), original)

    def test_exact_catalog_alias_membership_filter_custom_and_recency_changes_invalidate(self):
        original = self.signature()
        mutations = [
            lambda lib: lib.source_playlist_catalog['members'][0].update(UUID='changed'),
            lambda lib: lib.source_playlist_catalog['members'][0].update(ContentID='1'),
            lambda lib: lib.source_playlist_catalog['nodes'][0].update(UUID='changed'),
            lambda lib: lib.source_playlist_catalog['members'][0].update(UnknownRawCell=None),
            lambda lib: setattr(lib.tracks_by_id['0'], 'source_native_id', 'native-new'),
            lambda lib: setattr(lib.tracks_by_id['0'], 'source_uuid', 'track-new'),
            lambda lib: lib.playlists[0].keys.reverse(),
            lambda lib: lib.playlists[0].added_keys.append('1'),
            lambda lib: lib.hidden_ids.add('1'),
            lambda lib: lib.removed_by_playlist.update(p=['1']),
            lambda lib: setattr(lib, 'source', '/never-open/replaced.db'),
            lambda lib: setattr(lib, 'source_library_id', 'replacement'),
            lambda lib: setattr(lib, 'hide_untracked', True),
            lambda lib: setattr(lib, 'source_tags', [LibraryTag('t', 'Tag', source_uuid='new-uuid')]),
        ]
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                changed = deepcopy(self.library)
                mutation(changed)
                self.assertNotEqual(self.signature(changed), original)
        self.assertNotEqual(self.signature(recency={'version': 1, 'sequence': 1, 'playlists': {}}), original)
        self.assertNotEqual(self.signature(occurrence_aliases={('exact', 'membership'): ('stable', 1)}), original)
        self.custom['Local'].reverse()
        # Palindromic duplicate order above is deliberate; append changes its structure.
        self.custom['Local'].append('1')
        self.assertNotEqual(self.signature(), original)

    def test_raw_cell_type_signed_zero_and_unavailable_are_distinct(self):
        results = []
        for value in (None, False, 0, 0.0, -0.0, '', '0'):
            self.library.source_playlist_catalog['nodes'][0]['Raw'] = value
            results.append(self.signature())
        self.assertEqual(len(set(results)), len(results))

    def test_observed_nested_mutation_cannot_finish_a_reusable_signature(self):
        observed = ObservedDict({'nodes': [{'ID': 'p', 'UUID': 'playlist', 'Attribute': 0}], 'members': []})
        self.library.source_playlist_catalog = observed
        original = _Signature.value
        def capture(signature, value):
            original(signature, value)
            if type(value) is str and value == 'playlist':
                observed['nodes'][0]['UUID'] = 'new-playlist'
        with mock.patch.object(_Signature, 'value', capture):
            with self.assertRaises(BrowserStructureChanged):
                self.signature()

    def test_unknown_and_cyclic_cells_fail_closed(self):
        for value in (object(), float('nan')):
            self.library.source_playlist_catalog['Raw'] = value
            with self.assertRaises(BrowserStructureChanged):
                self.signature()
        self.library.source_playlist_catalog['Raw'] = self.library.source_playlist_catalog
        with self.assertRaises(BrowserStructureChanged):
            self.signature()


class JoinedBrowserPreparation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.preparation = BrowserPreparation()
        self.repository = object()
        self.source_owner = object()
        self.scope = BrowserPreparationScope(self.repository, 1, 2, self.source_owner,
            ('rekordbox-db', '/never-open/source.db', 'synthetic'), 3, ('structure', 4))
        self.current_scope = self.scope
        self.published = []
        self.failures = []
        self.release = threading.Event()
        self.addCleanup(self.close)

    def close(self):
        self.release.set()
        self.preparation.close()
        self.preparation.deleteLater()
        self.app.processEvents()

    def until(self, predicate):
        deadline = time.monotonic()+15
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(1)
        self.assertTrue(predicate(), 'Browser preparation did not retire at its joined boundary')

    def current(self, scope):
        return scope == self.current_scope

    def submit(self, build, scope=None):
        return self.preparation.submit(scope or self.scope, build, self.published.append,
                                       self.current, self.failures.append)

    def held(self, result):
        entered = threading.Event()
        def build():
            entered.set()
            if not self.release.wait(5):
                raise RuntimeError('Disposable preparation hold timed out')
            return result
        return build, entered

    def test_worker_build_and_gui_publication_are_separated_by_actual_join(self):
        gui = QThread.currentThread()
        builds = []
        def build():
            builds.append(QThread.currentThread())
            return 'complete'
        def publish(result):
            self.assertIs(QThread.currentThread(), gui)
            workers = tuple(self.preparation.owner._workers)
            self.assertEqual(len(workers), 1)
            self.assertTrue(workers[0].isFinished())
            self.assertFalse(workers[0].isRunning())
            self.published.append(result)
        self.assertTrue(self.preparation.submit(self.scope, build, publish, self.current))
        self.until(lambda: not self.preparation.pending)
        self.assertIsNot(builds[0], gui)
        self.assertEqual(self.published[0].value, 'complete')
        self.assertIs(self.published[0].scope, self.scope)

    def test_latest_request_coalesces_and_old_builder_never_publishes(self):
        build, entered = self.held('obsolete')
        self.submit(build)
        self.until(entered.is_set)
        builds = []
        self.submit(lambda: builds.append('intermediate'))
        self.submit(lambda: builds.append('latest') or 'newest complete')
        self.release.set()
        self.until(lambda: not self.preparation.pending)
        self.assertEqual(builds, ['latest'])
        self.assertEqual([result.value for result in self.published], ['newest complete'])

    def test_changed_repository_restore_source_or_rows_reject_joined_result(self):
        changes = [dict(repository=object()), dict(repository_generation=2), dict(area_generation=3),
            dict(source_owner=object()), dict(source=('rekordbox-db', '/other/source.db', 'synthetic')),
            dict(row_generation=4), dict(structure_generation=('structure', 5)),
            dict(cache_owner=object()), dict(cache_generation=5)]
        for change in changes:
            with self.subTest(change=change):
                self.current_scope = self.scope
                self.release.clear()
                build, entered = self.held('stale')
                self.submit(build)
                self.until(entered.is_set)
                self.current_scope = replace(self.scope, **change)
                self.release.set()
                self.until(lambda: not self.preparation.pending)
                self.assertFalse(self.published)
        self.assertFalse(self.submit(lambda: 'inadmissible'))

    def test_builder_failure_retains_old_display_and_can_prepare_newest_again(self):
        def fail():
            raise ValueError('detached input changed')
        self.submit(fail)
        self.until(lambda: not self.preparation.pending)
        self.assertFalse(self.published)
        self.assertIsInstance(self.failures[0], ValueError)
        self.assertIs(self.preparation.error, self.failures[0])
        self.submit(lambda: 'new complete')
        self.until(lambda: not self.preparation.pending)
        self.assertIsNone(self.preparation.error)
        self.assertEqual(self.published[0].value, 'new complete')

    def test_invalidation_and_shutdown_keep_builder_owned_without_publication(self):
        build, entered = self.held('never published')
        self.submit(build)
        self.until(entered.is_set)
        self.preparation.invalidate()
        self.assertTrue(self.preparation.pending)
        QTimer.singleShot(10, self.release.set)
        self.preparation.close()
        self.assertFalse(self.preparation.pending)
        self.assertFalse(self.published)
        self.assertFalse(self.submit(lambda: 'too late'))

    def test_generated_10000_track_native_refresh_keeps_gui_heartbeat_and_exact_occurrences(self):
        library, rows, sort_keys = source(10_000)
        keys = list(rows)
        custom = {'All Local': keys + keys[:2]}
        old = BrowserViews(library, 1, rows, keys, custom, sort_keys=sort_keys)
        before_catalog = deepcopy(library.source_playlist_catalog)
        updates = {identity: {**row, 'comments': 'durable native ACK'} for identity, row in rows.items()}
        # Full discovery and preceding fixtures share this process. Finish their
        # deferred deletion/collection after creating our inputs, before timing
        # the detached refresh. GC remains enabled throughout the measured work.
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        gc.collect()
        self.assertTrue(gc.isenabled())
        pulses = []
        timer = QTimer()
        timer.setInterval(1)
        timer.timeout.connect(lambda: pulses.append(time.perf_counter()))
        timer.start()
        self.addCleanup(timer.stop)
        def build():
            signature = structure_signature(library, custom, collection_ids=keys, sort_keys=sort_keys)
            prepared = BrowserViews(library, 2, updates, keys, custom, sort_keys=sort_keys)
            self.assertEqual(signature, structure_signature(library, custom, collection_ids=keys, sort_keys=sort_keys))
            return prepared
        def publish(result):
            self.assertGreater(len(pulses), 3, 'GUI did not dispatch while the complete native inventory prepared')
            self.assertEqual(old.rows_by_id['0']['comments'], 'old')
            self.published.append(result)
        self.preparation.submit(self.scope, build, publish, self.current)
        self.until(lambda: not self.preparation.pending)
        self.assertFalse(self.failures)
        self.assertEqual(len(self.published), 1)
        fresh = self.published[0].value
        self.assertEqual(len(fresh.collection.rows), 10_000)
        self.assertEqual(len(fresh.native['p'].rows), 10_001)
        self.assertEqual(len(fresh.custom['All Local'].rows), 10_002)
        occurrences = fresh.native['p'].rows
        self.assertEqual(occurrences[0]['id'], occurrences[-1]['id'])
        self.assertNotEqual(occurrences[0]['_native_membership']['ID'], occurrences[-1]['_native_membership']['ID'])
        self.assertIs(occurrences[0].base, occurrences[-1].base)
        self.assertEqual(occurrences[0]['comments'], 'durable native ACK')
        self.assertEqual(library.source_playlist_catalog, before_catalog)
        self.assertTrue(gc.isenabled())
        gaps = [end-start for start, end in zip(pulses, pulses[1:])]
        self.assertTrue(gaps)
        self.assertLess(max(gaps), 0.05, 'Large detached refresh stalled GUI dispatch for 50ms')


if __name__ == '__main__':
    unittest.main()

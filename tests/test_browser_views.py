"""Retained display inventories preserve baseline order and occurrence custody."""
from copy import deepcopy
from array import array
import sys
import unittest
from unittest import mock

from PySide6.QtCore import Qt

from desktop.model import TrackModel
from soundbox.browser_views import BrowserViews, OccurrenceRow, ViewProjection, ProjectedRows, prepare_views, object_positions
from soundbox.browser_rows import TrackRow
from soundbox.library import Library, Playlist, Track


class PreparedViews(unittest.TestCase):
    def setUp(self):
        tracks = {key: Track(key, name, 'Artist', 'file:///never-open/'+key+'.wav',
                             bpm='140', source_uuid='song-'+key)
                  for key, name in (('1', 'Zed'), ('2', 'Alpha'))}
        catalog = dict(nodes=[dict(ID='p', UUID='playlist', Attribute=0)], members=[
            dict(ID='m'+str(index), UUID='u'+str(index), PlaylistID='p', ContentID=key,
                 TrackNo=index+1, rb_local_deleted=0) for index, key in enumerate(('1', '2', '1'))])
        self.library = Library(tracks, [Playlist('Playlist', [], ['1', '2', '1'], 'p')],
                               '/never-open/source.db', source_kind='rekordbox-db',
                               source_library_id='fixture', source_playlist_catalog=catalog)
        self.rows = {key: dict(id=key, title=track.name, artist='Artist', art='miss')
                     for key, track in tracks.items()}

    def prepare(self):
        return BrowserViews(self.library, 1, self.rows, ['2', '1'], {'Local': ['1', '2', '1']},
                            sort_keys={'1': (0, 'zed'), '2': (0, 'alpha')})

    def worker_prepare(self, *, library=None, rows=None, retained=None):
        library = self.library if library is None else library
        return prepare_views(library, 2, self.rows if rows is None else rows,
            list(library.tracks_by_id.values()), {'Local': ['1', '2', '1']},
            landed_cache={str(track.path): 0 for track in library.tracks_by_id.values()},
            capture_signature=True, retained_views=retained,
            retained_signature=retained.signature if retained is not None else None)

    def test_synchronous_refresh_retains_exact_occurrences_and_invalidates_old_queries(self):
        first = self.prepare()
        original = first.native['p']
        original.filtered['old'] = [original.rows[0]]
        self.rows['1']['title'] = 'Revised'
        def refresh(previous):
            return BrowserViews(self.library, 2, self.rows, ['1', '2'], {},
                sort_keys={}, previous=previous, updates={'1': self.rows['1']})
        second = refresh(first)
        self.assertIs(second.native['p'], original)
        self.assertEqual(original.filtered, {})
        self.assertEqual([row['title'] for row in original.rows], ['Revised','Alpha','Revised'])
        self.assertEqual(second.collection.order_ids, ('1','2'))
        self.library.source_playlist_catalog['members'][2]['UUID'] = 'replacement'
        third = refresh(second)
        self.assertIsNot(third.native['p'], original)
        self.assertIs(third.native['p'].rows[0], original.rows[0])
        self.assertEqual(third.native['p'].rows[2]['_native_membership']['UUID'], 'replacement')
        self.assertEqual(original.rows[2]['_native_membership']['UUID'], 'u2')

    def test_unchanged_results_keep_query_and_only_affected_playlists_refresh(self):
        def build(previous=None):
            return BrowserViews(self.library,1,self.rows,['2','1'],{'Only':['1']},
                sort_keys={},previous=previous,updates={'2': self.rows['2']})
        first=build()
        first.native['p'].filtered['alpha']=[first.native['p'].rows[1]]
        first.custom['Only'].filtered['zed']=[first.custom['Only'].rows[0]]
        same=build(first)
        self.assertEqual(same.collection.revision,0)
        self.assertIn('alpha',same.native['p'].filtered)
        self.rows['2']['title']='Renamed'
        updated=build(same)
        self.assertEqual(updated.collection.revision,1)
        self.assertEqual(updated.native['p'].filtered,{})
        self.assertIn('zed',updated.custom['Only'].filtered)
        self.assertEqual(updated.custom['Only'].revision,0)

    def test_sparse_patch_invalidates_only_projections_containing_a_changed_song(self):
        views = BrowserViews(self.library, 1, self.rows, ['2', '1'],
                             {'Only': ['2'], 'Repeats': ['1', '1']}, sort_keys={})
        only = views.custom['Only']
        affected = (views.collection, views.native['p'], views.custom['Repeats'])
        model = TrackModel()
        key = ('alpha', ('title', False))
        for projection in (*affected, only):
            projection.filtered[key] = projection.rows
            projection.filtered_positions[key] = projection.seats
            projection.filtered_objects[key] = projection.objects
        views.patch_rows({})
        with self.assertRaises(ValueError):
            views.patch_rows({'1': dict(self.rows['1'], title='Rejected'), 'other': {}})
        self.assertEqual(views.rows_by_id['1']['title'], 'Zed')
        for projection in (*affected, only):
            self.assertEqual(projection.revision, 0)
        views.patch_rows({'1': dict(self.rows['1'], title='Alpha')})
        for projection in affected:
            self.assertEqual(projection.revision, 1)
            self.assertFalse(projection.filtered)
            self.assertFalse(projection.filtered_positions)
            self.assertFalse(projection.filtered_objects)
        self.assertEqual(only.revision, 0)
        self.assertIs(only.filtered[key], only.rows)
        self.assertIs(only.filtered_positions[key], only.seats)
        self.assertIs(only.filtered_objects[key], only.objects)
        model.set_projection(views.native['p'])
        model.set_filter('alpha')
        model.sort(0)
        self.assertEqual(len(model._rows), 3)
        model.query_request = mock.Mock(return_value=True)
        model.set_projection(only)
        model.query_request.assert_not_called()
        self.assertEqual([row['id'] for row in model._rows], ['2'])
        views.patch_rows(self.rows)
        self.assertFalse(only.filtered)

    def test_native_duplicates_keep_distinct_pins_and_share_only_display_cells(self):
        before = deepcopy(self.library.source_playlist_catalog)
        views = self.prepare()
        rows = views.playlist('Playlist', 'p').rows
        authored = views.native['p'].order_ids
        self.assertEqual(authored, ('1', '2', '1'))
        self.assertEqual(views.collection.order_ids, ('2', '1'))
        self.assertEqual([row['id'] for row in rows], ['1', '2', '1'])
        self.assertIsNot(rows[0].base, self.rows['1'])
        self.assertIs(rows[0].base, views.rows_by_id['1'])
        self.assertIsInstance(rows[0].base, TrackRow)
        self.assertIs(rows[0].base, rows[2].base)
        self.assertNotEqual(rows[0]['_native_membership']['ID'], rows[2]['_native_membership']['ID'])
        rows[0]['art'] = 'cover'
        self.assertEqual(rows[2]['art'], 'cover')
        self.assertEqual(self.rows['1']['art'], 'miss')
        views.rows_by_id['1']['art'] = 'blocked'
        self.assertEqual(rows[0]['art'], 'blocked')
        self.assertIs(views.native['p'].order_ids, authored)
        with self.assertRaises(AttributeError):
            views.native['p'].order_ids = ('unrelated',)
        self.assertEqual(self.library.source_playlist_catalog, before)

    def test_legacy_minimal_or_unknown_native_catalog_is_readonly_and_keeps_authored_rows(self):
        for node in ({'ID': 'p', 'UUID': 'playlist', 'rb_local_deleted': 0},
                     {'ID': 'p', 'Attribute': 'unknown'}, {'ID': 'p', 'Attribute': False},
                     {'ID': 'p', 'Attribute': 0}, {'ID': 'p', 'Attribute': 0, 'UUID': None}):
            with self.subTest(node=node):
                self.library.source_playlist_catalog = {'nodes': [node], 'members': []}
                before = deepcopy(self.library.source_playlist_catalog)
                views = self.prepare()
                projection = views.playlist('Playlist', 'p')
                self.assertEqual([row['id'] for row in projection.rows], ['1', '2', '1'])
                self.assertTrue(projection.complete)
                self.assertEqual(projection.native_playlist_id, 'p')
                self.assertTrue(all('_native_membership' not in row for row in projection.rows))
                self.assertTrue(all(not isinstance(row, OccurrenceRow) for row in projection.rows))
                self.assertEqual(self.library.source_playlist_catalog, before)

    def test_repeated_slots_follow_track_number_and_stop_when_members_run_out(self):
        members = self.library.source_playlist_catalog['members']
        members.insert(0, dict(members[-1], ID='m3', UUID='u3', TrackNo=4))
        self.library.playlists[0].keys.extend(['1', '1', '2'])
        rows = self.prepare().native['p'].rows
        self.assertEqual([row.get('_native_membership', {}).get('ID') for row in rows],
                         ['m0', 'm1', 'm2', 'm3', None, None])

    def test_partial_native_facts_never_invent_or_shift_duplicate_occurrence_pins(self):
        self.library.source_playlist_catalog['members'][0].pop('UUID')
        rows = self.prepare().native['p'].rows
        self.assertNotIn('_native_membership', rows[0])
        self.assertEqual(rows[1]['_native_membership']['ID'], 'm1')
        self.assertEqual(rows[2]['_native_membership']['ID'], 'm2')
        self.assertIs(rows[0], rows[2].base)
        for change in ('missing-order', 'typed-status', 'missing-track-uuid', 'missing-library-id',
                       'duplicate-node', 'unknown-member'):
            with self.subTest(change=change):
                library = deepcopy(self.library)
                if change == 'missing-order':
                    library.source_playlist_catalog['members'][1].pop('TrackNo')
                elif change == 'typed-status':
                    library.source_playlist_catalog['members'][1]['rb_local_deleted'] = False
                elif change == 'missing-track-uuid':
                    for track in library.tracks_by_id.values():
                        track.source_uuid = ''
                elif change == 'missing-library-id':
                    library.source_library_id = ''
                elif change == 'duplicate-node':
                    library.source_playlist_catalog['nodes'].append(
                        dict(library.source_playlist_catalog['nodes'][0]))
                else:
                    library.source_playlist_catalog['members'].append({'ID': 'unknown-observation'})
                views = BrowserViews(library, 1, self.rows, ['2', '1'], {},
                    sort_keys={'1': (0, 'zed'), '2': (0, 'alpha')})
                self.assertEqual([row['id'] for row in views.native['p'].rows], ['1', '2', '1'])
                self.assertTrue(all('_native_membership' not in row for row in views.native['p'].rows))

    def test_visits_do_not_resolve_or_copy_catalog_and_path_mismatch_uses_path(self):
        views = self.prepare()
        with mock.patch.object(self.library, 'resolve', side_effect=AssertionError('late resolve')):
            self.assertIs(views.playlist('Playlist', 'p'), views.playlist('Playlist'))
            self.assertIsNone(views.playlist('Other', 'p'))
        self.assertEqual([row['id'] for row in views.custom['Local'].rows], ['1', '2', '1'])

    def test_same_projection_revisit_clears_header_sort_and_restores_authored_order(self):
        projection = ViewProjection([self.rows['1'], self.rows['2']])
        model = TrackModel()
        model.set_projection(projection)
        model.sort(0, Qt.AscendingOrder)
        self.assertEqual([row['id'] for row in model._rows], ['2', '1'])
        model.set_projection(projection, reset_sort=True)
        self.assertEqual([row['id'] for row in model._rows], ['1', '2'])
        self.assertIs(model._all_rows, projection.rows)
        self.assertIs(model._rows, projection.rows)

    def test_occurrence_update_preserves_membership_when_search_cache_is_removed(self):
        row = OccurrenceRow(self.rows['1'], {'ID': 'membership'})
        row['_hay'] = 'old'
        row.pop('_hay')
        self.assertNotIn('_hay', row)
        self.assertEqual(dict(row)['_native_membership'], {'ID': 'membership'})

    def test_query_retention_is_bounded_and_invalidation_reaches_all_views(self):
        views = self.prepare()
        model = TrackModel()
        model.set_projection(views.collection)
        for index in range(30):
            model.set_filter('query '+str(index))
        self.assertLessEqual(len(views.collection.filtered), 8)
        views.custom['Local'].filtered['stale'] = []
        views.invalidate_queries()
        self.assertFalse(views.collection.filtered)
        self.assertFalse(views.custom['Local'].filtered)

    def test_compact_query_positions_preserve_shared_duplicate_ordinals(self):
        a, b = self.rows['1'], self.rows['2']
        projection = ViewProjection([a, b, a])
        rows = ProjectedRows(projection, array('I', [1, 0, 2]), sorted_rows=True)
        self.assertEqual(list(rows), [b, a, a])
        self.assertEqual(rows.objects[id(a)], (1, 2))
        self.assertEqual(rows.objects[id(b)], 0)
        self.assertEqual(rows.seats[('track', '1')], 2)
        filtered = ProjectedRows(projection, array('I', [1]))
        self.assertNotIn(('track', '1'), filtered.seats)
        self.assertEqual(filtered.seats[('track', '2')], 0)

    def test_large_compact_sorted_reverse_preserves_exact_source_and_duplicate_ordinals(self):
        import numpy  # Prepared ordinary desktop dependency, before the query.
        self.assertIs(sys.modules['numpy'], numpy)
        a, b = self.rows['1'], self.rows['2']
        count = 100_000
        projection = ViewProjection([a, b, a, b] * (count // 4))
        source = projection.rows
        authored = projection.objects[id(a)]
        offsets = array('I', range(count-1, -1, -1))
        rows = ProjectedRows(projection, offsets, sorted_rows=True)
        self.assertIs(rows.baseline, source)
        self.assertIs(rows.offsets, offsets)
        self.assertIs(rows.objects.reverse, rows.seats.reverse)
        self.assertIsInstance(rows.seats.reverse, array)
        self.assertEqual(rows.seats.reverse.typecode, 'i')
        self.assertEqual(rows.seats.reverse, array('i', range(count-1, -1, -1)))
        self.assertEqual(rows.objects[id(a)], tuple(sorted(count-1-offset for offset in authored)))
        self.assertEqual(rows.seats[('track', '1')], 1)
        for offset in (0, 1, 4097, 99998, 99999):
            self.assertIs(type(rows.position_of_base(offset)), int)
            self.assertEqual(rows.position_of_base(offset), count-1-offset)
        self.assertIs(rows[0], b)
        self.assertIs(rows[-1], a)
        self.assertIs(projection.rows, source)
        self.assertIs(projection.objects[id(a)], authored)

    def test_large_sparse_reverse_keeps_absence_and_legacy_repeated_offset_semantics(self):
        import numpy
        self.assertIs(sys.modules['numpy'], numpy)
        projection = ViewProjection([self.rows['1']] * 100_000)
        offsets = array('I', range(99_999, -1, -3))
        rows = ProjectedRows(projection, offsets, sorted_rows=True)
        expected = array('i', [-1]) * len(projection.rows)
        for position, offset in enumerate(offsets):
            expected[offset] = position
        self.assertEqual(rows.seats.reverse, expected)
        self.assertIsNone(rows.position_of_base(1))
        self.assertIsNone(rows.position_of_base(-1))
        self.assertIsNone(rows.position_of_base(100_000))
        repeated = ProjectedRows(projection, array('I', [7] * 10_000), sorted_rows=True)
        self.assertEqual(repeated.position_of_base(7), 9999)
        self.assertEqual(repeated.objects[id(self.rows['1'])], 9999)
        self.assertIsNone(repeated.position_of_base(8))

    def test_large_reverse_fallback_preserves_bounds_signed_offsets_and_lightweight_imports(self):
        projection = ViewProjection([self.rows['1']] * 10_000)
        with self.assertRaises(IndexError):
            ProjectedRows(projection, array('I', [0] * 9999 + [10_000]), sorted_rows=True)
        signed = ProjectedRows(projection, array('i', [-1] * 10_000), sorted_rows=True)
        self.assertEqual(signed.position_of_base(9999), 9999)
        self.assertIsNone(signed.position_of_base(0))
        with mock.patch.dict(sys.modules, {'numpy': None}), mock.patch(
                'builtins.__import__', side_effect=AssertionError('Late NumPy import')):
            rows = ProjectedRows(projection, array('I', range(9999, -1, -1)), sorted_rows=True)
        self.assertEqual(rows.seats.reverse, array('i', range(9999, -1, -1)))

    def test_dense_shared_occurrences_build_one_authored_position_inventory(self):
        repeated, unique = object(), object()
        class AuthoredRows:
            def __iter__(self):
                yield unique
                yield from (repeated for _index in range(100_000))
                yield unique
        positions = object_positions(AuthoredRows())
        self.assertEqual(positions[id(unique)], (0, 100_001))
        self.assertIs(type(positions[id(repeated)]), tuple)
        self.assertEqual(positions[id(repeated)], tuple(range(1, 100_001)))
        self.assertEqual(object_positions([unique]), {id(unique): 0})

    def test_cached_header_permutation_remaps_later_duplicate_editor_without_full_walk(self):
        from PySide6.QtCore import QPersistentModelIndex
        a, b = self.rows['1'], self.rows['2']
        projection = ViewProjection([a, b, a])
        model = TrackModel()
        model.set_projection(projection)
        current = QPersistentModelIndex(model.index(2, 0))
        rows = ProjectedRows(projection, array('I', [1, 0, 2]), sorted_rows=True)
        key = ('', ('title', False))
        projection.filtered[key] = rows
        projection.filtered_objects[key] = rows.objects
        with mock.patch.object(model, '_reorder_rows', side_effect=AssertionError('full permutation walk')):
            model.sort(0, Qt.AscendingOrder)
        self.assertEqual(current.row(), 2)
        self.assertIs(model._rows, rows)

    def test_exact_structure_replaces_only_detached_cells_and_retains_all_projection_handles(self):
        retained = self.worker_prepare().views
        projections = (retained.collection, *retained.custom.values(), *retained.native.values())
        objects = [tuple(map(id, projection.rows)) for projection in projections]
        pins = [deepcopy(row['_native_membership']) for row in retained.native['p'].rows]
        supplied = {key: {**row, 'comments': 'New native ACK'} for key, row in self.rows.items()}
        prepared = self.worker_prepare(library=deepcopy(self.library), rows=supplied, retained=retained)
        self.assertIsNone(prepared.views)
        self.assertIs(prepared.retained_views, retained)
        self.assertNotIn('comments', retained.rows_by_id['1'])
        supplied['1']['comments'] = 'Newer detached Artists edit'
        retired = prepared.publish_rows()
        self.assertNotIn('comments', retired['1'])
        self.assertEqual(retained.rows_by_id['1']['comments'], 'New native ACK')
        self.assertEqual(supplied['1']['comments'], 'Newer detached Artists edit')
        for projection, before in zip(projections, objects, strict=True):
            self.assertEqual(tuple(map(id, projection.rows)), before)
            self.assertTrue(projection.complete)
        self.assertEqual([row['_native_membership'] for row in retained.native['p'].rows], pins)
        self.assertEqual([row['comments'] for row in retained.native['p'].rows], ['New native ACK'] * 3)

    def test_replaced_source_catalog_or_authored_order_builds_fresh_exact_occurrences(self):
        retained = self.worker_prepare().views
        original = tuple(map(id, retained.native['p'].rows))
        for change in ('source', 'raw-membership', 'order'):
            with self.subTest(change=change):
                fresh = deepcopy(self.library)
                if change == 'source':
                    fresh.source = '/never-open/replacement.db'
                elif change == 'raw-membership':
                    fresh.source_playlist_catalog['members'][0]['UUID'] = 'fresh-physical-membership'
                else:
                    for member in fresh.source_playlist_catalog['members']:
                        member['TrackNo'] = 4 - member['TrackNo']
                prepared = self.worker_prepare(library=fresh, retained=retained)
                self.assertIsNotNone(prepared.views)
                self.assertIsNone(prepared.replacement)
                self.assertIsNone(prepared.retained_views)
                self.assertNotEqual(tuple(map(id, prepared.views.native['p'].rows)), original)
                first = prepared.views.native['p'].rows[0]['_native_membership']
                if change == 'source':
                    self.assertEqual(first['source'], str(fresh.source))
                elif change == 'raw-membership':
                    self.assertEqual(first['UUID'], 'fresh-physical-membership')
                else:
                    self.assertEqual(first['ID'], 'm2')
        self.assertEqual(tuple(map(id, retained.native['p'].rows)), original)

    def test_changed_retained_signature_refuses_prepared_swap_without_cell_mutation(self):
        retained = self.worker_prepare().views
        prepared = self.worker_prepare(rows={key: {**row, 'comments': 'New'}
            for key, row in self.rows.items()}, retained=retained)
        retained.signature = 'replacement organization'
        with self.assertRaises(ValueError):
            prepared.publish_rows()
        self.assertNotIn('comments', retained.rows_by_id['1'])

    def test_model_patch_uses_atomic_track_cells_and_preserves_occurrence_membership(self):
        views = self.prepare()
        row = views.native['p'].rows[0]
        model = TrackModel([row])
        replacement = {'id': '1', 'title': 'Atomic replacement', 'artist': 'New artist'}
        with mock.patch.object(TrackRow, 'clear', side_effect=AssertionError('Cleared live identity')):
            self.assertTrue(model.patch_rows({'1': replacement}))
        self.assertEqual(row['id'], '1')
        self.assertEqual(row['title'], 'Atomic replacement')
        self.assertEqual(row['_native_membership']['ID'], 'm0')
        self.assertEqual(views.native['p'].rows[2]['title'], 'Atomic replacement')

    def test_sparse_browser_patch_is_atomic_and_does_not_clear_shared_handles(self):
        views = self.prepare()
        before = tuple(map(id, views.native['p'].rows))
        with mock.patch.object(TrackRow, 'clear', side_effect=AssertionError('Cleared live identity')):
            views.patch_rows({'1': {'id': '1', 'title': 'Sparse native ACK'}})
        self.assertEqual(tuple(map(id, views.native['p'].rows)), before)
        self.assertEqual(views.native['p'].rows[2]['title'], 'Sparse native ACK')
        with self.assertRaises(ValueError):
            views.patch_rows({'1': {'id': '1', 'title': 'Should never land'}, 'absent': {'id': 'absent'}})
        self.assertEqual(views.rows_by_id['1']['title'], 'Sparse native ACK')

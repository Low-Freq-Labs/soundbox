"""Stable scalar row publication preserves every retained occurrence handle."""
import math
import gc
from copy import copy, deepcopy
import time
import unittest
from unittest import mock

from soundbox import browser_rows
from soundbox.browser_rows import RowStore
from soundbox.browser_values import row_matches
from soundbox.browser_views import OccurrenceRow, ViewProjection, ProjectedRows


class BrowserRowStore(unittest.TestCase):
    def rows(self):
        return {'a': {'id': 'a', 'title': 'First', 'bpm': 120, 'size': 1.0},
                'b': {'id': 'b', 'title': 'Second', 'bpm': 128.0, 'flag': False}}

    def test_handles_own_only_scalar_box_and_survive_store_and_projection_retirement(self):
        store = RowStore(self.rows())
        row = store['a']
        other = store['b']
        projection = ViewProjection([row, other])
        self.assertFalse(any(value is store for value in gc.get_referents(row)))
        self.assertIs(row._box, other._box)
        self.assertTrue(all(value is row._box.data or value is type(row._box)
                            for value in gc.get_referents(row._box)))
        self.assertTrue(all(type(cell) in (str, int, float, bool, type(None))
                            for cells in row._box.data.values() for cell in cells.values()))
        del projection, store
        row.replace_cells({'id': 'a', 'title': 'Still complete'})
        self.assertEqual(row['title'], 'Still complete')
        self.assertEqual(other['title'], 'Second')
        row.clear()
        self.assertEqual(dict(row), {'id': 'a'})

    def test_constructor_detaches_cells_and_preserves_exact_scalar_types(self):
        supplied = self.rows()
        supplied['a'].update(zero=-0.0, nothing=None, enabled=True)
        store = RowStore(supplied)
        supplied['a']['title'] = 'External mutation'
        supplied['b'] = {'id': 'retargeted'}
        self.assertEqual(store['a']['title'], 'First')
        self.assertEqual(store['b']['title'], 'Second')
        self.assertIs(type(store['a']['bpm']), int)
        self.assertIs(type(store['b']['bpm']), float)
        self.assertIs(type(store['a']['enabled']), bool)
        self.assertIsNone(store['a']['nothing'])
        self.assertEqual(math.copysign(1, store['a']['zero']), -1)
        with self.assertRaises(TypeError):
            store.rows['a'] = store['b']

    def test_mapping_mutations_keep_logical_id_and_validate_before_update(self):
        store = RowStore(self.rows())
        row = store['a']
        row.update([('title', 'Changed')], format='FLAC')
        self.assertEqual(row.get('title'), 'Changed')
        self.assertEqual(row.get('absent', 12), 12)
        self.assertEqual(dict(row), {'id': 'a', 'title': 'Changed', 'bpm': 120,
                                     'size': 1.0, 'format': 'FLAC'})
        del row['format']
        with self.assertRaises(KeyError):
            del row['absent']
        for mutate in (lambda: row.update(title='Lost', id='b'),
                       lambda: row.update(title='Lost', raw={'authority': True}),
                       lambda: row.__setitem__('id', 'b'),
                       lambda: row.__delitem__('id')):
            before = dict(row)
            with self.assertRaises(ValueError):
                mutate()
            self.assertEqual(dict(row), before)
        row.clear()
        self.assertEqual(dict(row), {'id': 'a'})
        self.assertEqual(len(row), 1)
        self.assertIs(store['a'], row)

    def test_patch_and_replace_cells_update_shared_occurrences_without_retargeting(self):
        store = RowStore(self.rows())
        row = store['a']
        first = OccurrenceRow(row, {'ID': 'first'})
        second = OccurrenceRow(row, {'ID': 'second'})
        projection = ViewProjection([first, store['b'], second])
        projection.complete = True
        filtered = ProjectedRows(projection, [0, 2])
        original_objects = dict(projection.objects)
        row.replace_cells({'id': 'a', 'title': 'Replacement'})
        self.assertEqual([value['title'] for value in filtered], ['Replacement', 'Replacement'])
        self.assertNotIn('bpm', first)
        self.assertEqual(first['_native_membership']['ID'], 'first')
        self.assertEqual(second['_native_membership']['ID'], 'second')
        self.assertIs(first.base, second.base)
        self.assertIs(first.base, row)
        self.assertEqual(projection.objects, original_objects)
        self.assertTrue(projection.complete)
        second['title'] = 'Direct edit'
        self.assertEqual(first['title'], 'Direct edit')

    def test_all_replacement_routes_invalidate_shared_search_cache(self):
        store = RowStore(self.rows())
        occurrence = OccurrenceRow(store['a'], {'ID': 'one'})
        self.assertTrue(row_matches(occurrence, ['first']))
        self.assertIn('_hay', store['a'])
        store.patch({'a': {'id': 'a', 'title': 'Patched', '_hay': 'first'}})
        self.assertFalse(row_matches(occurrence, ['first']))
        self.assertTrue(row_matches(occurrence, ['patched']))
        replacement = self.rows()
        replacement['a'].update(title='New generation', _hay='patched')
        store.replace(store.prepare_replace(replacement))
        self.assertNotIn('_hay', occurrence)
        self.assertFalse(row_matches(occurrence, ['patched']))
        self.assertTrue(row_matches(occurrence, ['generation']))
        store['a']['title'] = 'Direct'
        self.assertNotIn('_hay', occurrence)

    def test_invalid_partial_or_retargeted_publication_never_mutates_live_rows(self):
        store = RowStore(self.rows())
        before = {key: dict(row) for key, row in store.items()}
        for replacement in ({'a': {'id': 'a'}},
                            {'a': {'id': 'a'}, 'c': {'id': 'c'}},
                            {'a': {'id': 'b'}, 'b': {'id': 'b'}},
                            {'a': {'id': 'a'}, 'b': {'id': 'b', 'raw': []}}):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                store.replace(replacement)
            self.assertEqual({key: dict(row) for key, row in store.items()}, before)
        with self.assertRaises(ValueError):
            store.patch({'a': {'id': 'a', 'title': 'Never published'}, 'missing': {'id': 'missing'}})
        self.assertEqual({key: dict(row) for key, row in store.items()}, before)

    def test_prepared_replacement_detaches_and_refuses_cross_store_or_consumed_owner(self):
        store = RowStore(self.rows())
        other = RowStore(self.rows())
        supplied = self.rows()
        supplied['a']['title'] = 'Prepared'
        prepared = store.prepare_replace(supplied)
        self.assertIs(copy(prepared), prepared)
        self.assertIs(deepcopy(prepared), prepared)
        with self.assertRaises(ValueError):
            browser_rows._PreparedRows(store._token, store._inventory, supplied)
        supplied['a']['title'] = 'External later edit'
        with self.assertRaises(ValueError):
            other.replace(prepared)
        previous = store.replace(prepared)
        self.assertEqual(store['a']['title'], 'Prepared')
        self.assertEqual(previous['a']['title'], 'First')
        store['a']['title'] = 'Current only'
        self.assertEqual(previous['a']['title'], 'First')
        previous['a']['title'] = 'Retired only'
        self.assertEqual(store['a']['title'], 'Current only')
        with self.assertRaises(ValueError):
            store.replace(prepared)

    def test_100k_prepared_swap_does_no_row_visits_and_preserves_complete_view_objects(self):
        supplied = {str(index): {'id': str(index), 'title': f'Track {index}'}
                    for index in range(100_000)}
        store = RowStore(supplied)
        rows = list(store.values())
        projection = ViewProjection(rows)
        projection.complete = True
        handles = tuple(map(id, rows))
        replacement = {key: {**cells, 'title': 'Changed ' + key} for key, cells in supplied.items()}
        prepared = store.prepare_replace(replacement)
        with (mock.patch.object(browser_rows, '_cells', side_effect=AssertionError('GUI cell preparation')),
              mock.patch.object(browser_rows.TrackRow, '__init__', side_effect=AssertionError('New GUI handle'))):
            started = time.perf_counter()
            previous = store.replace(prepared)
            elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 0.05, 'Prepared publication must only swap the raw dictionary pointer')
        self.assertEqual(tuple(map(id, rows)), handles)
        self.assertIs(projection.rows, rows)
        self.assertTrue(projection.complete)
        self.assertEqual(rows[99_999]['title'], 'Changed 99999')
        self.assertEqual(previous['99999']['title'], 'Track 99999')

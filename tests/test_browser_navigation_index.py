"""Prepared navigation preserves occurrence/source guards without full row walks."""
from array import array
from collections.abc import Sequence
from dataclasses import replace
import unittest
from unittest import mock

from desktop.browser_playback import (ArtistPlaybackRows, BrowserPlaybackRows, PreparedNavigationIndex,
                                     table_selection_stamp)
from desktop.playback_navigation import Entry, Navigation, Order, song_pin, source_scope
from soundbox.browser_views import OccurrenceRow, ProjectedRows, ViewProjection, row_identity
from soundbox.library import Library, Track


class CountedRows(Sequence):
    def __init__(self, rows):
        self.rows = rows
        self.reads = []

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):
        self.reads.append(index)
        return self.rows[index]

    def __iter__(self):
        raise AssertionError('Prepared navigation traversed every visible browser row')


class BrowserNavigationIndexes(unittest.TestCase):
    def setUp(self):
        self.library = Library({identity: Track(identity, identity, 'Artist', f'file:///generated/{identity}.wav',
                                               source_uuid='uuid-' + identity) for identity in ('a', 'b', 'c')},
                               [], '/generated/library.xml', source_kind='rekordbox-xml')
        self.view = ('table', 'generated')
        self.a, self.b, self.c = (dict(id=identity) for identity in ('a', 'b', 'c'))
        self.projection = ViewProjection([self.a, self.b, self.a, self.c])

    def indexed(self, rows=None, *, view=None, projection=None, complete=True):
        projection = self.projection if projection is None else projection
        rows = projection.rows if rows is None else rows
        view = self.view if view is None else view
        index = PreparedNavigationIndex(self.library, view, rows, positions=projection.positions,
            seats=getattr(rows, 'seats', projection.seats), objects=getattr(rows, 'objects', projection.objects),
            baseline=projection.rows, complete=complete)
        return BrowserPlaybackRows(view, rows, row_identity, table=True, prepared=index)

    def position(self, browser, navigation=None, current='a', row=None):
        return browser.navigation_position(self.library, navigation or Navigation(), current, row=row)

    def test_local_duplicate_ordinals_selection_preference_and_filtered_sorting_match_legacy(self):
        for rows in (self.projection.rows,
                     ProjectedRows(self.projection, array('I', [0, 2])),
                     ProjectedRows(self.projection, array('I', [2, 0, 3, 1]), sorted_rows=True)):
            indexed = self.indexed(rows)
            legacy = BrowserPlaybackRows(self.view, rows, row_identity, table=True)
            captured = legacy.capture(self.library)
            for current in ('a', 'b', 'c', 'missing'):
                for row in (None, -1, 0, 1, 2, 3):
                    with self.subTest(rows=repr(rows), current=current, row=row):
                        self.assertEqual(self.position(indexed, current=current, row=row),
                                         self.position(legacy, current=current, row=row))
            for cursor in (captured.order.cursor(index) for index in range(len(captured.order.entries))):
                navigation = Navigation()
                navigation.committed = cursor
                self.assertEqual(self.position(indexed, navigation, current=cursor.entry.song[0]),
                                 self.position(legacy, navigation, current=cursor.entry.song[0]))

    def test_same_view_native_membership_and_cross_view_cursor_preserve_exact_occurrences(self):
        def native(member, identity):
            return OccurrenceRow({'id': identity}, dict(source=str(self.library.source), library_id='generated',
                playlist_id='playlist', playlist_uuid='playlist-uuid', ID=member, UUID=member + '-uuid',
                ContentID=identity, track_uuid=self.library.tracks_by_id[identity].source_uuid))
        projection = ViewProjection([native('first', 'a'), native('middle', 'b'), native('second', 'a')])
        indexed = self.indexed(projection=projection)
        captured = indexed.capture(self.library)
        self.assertEqual(len(captured.order.entries[2].token), 9)
        for at in (0, 2):
            navigation = Navigation()
            navigation.committed = captured.order.cursor(at)
            with mock.patch('desktop.browser_playback.occurrence_tokens', side_effect=AssertionError('full walk')):
                self.assertEqual(self.position(indexed, navigation).index, at)
        other = self.indexed(view=('table', 'other'), projection=projection)
        navigation = Navigation()
        navigation.committed = captured.order.cursor(2)
        self.assertEqual(self.position(other, navigation).index, 0)
        filtered = ProjectedRows(projection, array('I', [1]))
        missing = self.indexed(filtered, projection=projection)
        self.assertIsNone(self.position(missing, navigation).index)

    def test_path_uuid_source_and_committed_track_guards_remain_fresh(self):
        indexed = self.indexed()
        navigation = Navigation()
        navigation.committed = indexed.capture(self.library).order.cursor(0)
        with mock.patch('desktop.browser_playback.occurrence_tokens', side_effect=AssertionError('full walk')):
            self.assertEqual(self.position(indexed, navigation).index, 0)
            self.assertIsNone(self.position(indexed, navigation, current='b').index)
            track = self.library.tracks_by_id['a']
            original = track.source_uuid
            track.source_uuid = 'replacement'
            self.assertIsNone(self.position(indexed, navigation).index)
            track.source_uuid = original
            track.source_native_path = '/generated//native/./a.wav'
            self.assertIsNone(self.position(indexed, navigation).index)
            track.source_native_path = ''
            self.library.source = '/generated/replacement.xml'
            self.assertIsNone(self.position(indexed, navigation).index)

    def test_requested_cursor_owns_navigation_before_loaded_deck_changes(self):
        indexed = self.indexed()
        navigation = Navigation()
        navigation.requested = indexed.capture(self.library).order.cursor(2)
        self.assertEqual(self.position(indexed, navigation, current='b').index, 2)

    def test_loaded_row_matches_captured_occurrences_without_recapturing_an_order(self):
        for rows in (self.projection.rows,
                     ProjectedRows(self.projection,array('I',[0,2])),
                     ProjectedRows(self.projection,array('I',[2,0,3,1]),sorted_rows=True)):
            indexed=self.indexed(rows)
            legacy=BrowserPlaybackRows(self.view,rows,row_identity,table=True)
            captured=legacy.capture(self.library)
            cursors=[None,*(captured.order.cursor(i) for i in range(len(captured.order.entries)))]
            for cursor in cursors:
                for identity in ('a','b','c','missing'):
                    for row in (None,0,1,2,3):
                        expected=captured.loaded_cursor(self.library,cursor,identity,row=row)
                        expected=None if expected is None else captured.table_rows[expected.index]
                        with self.subTest(identity=identity,row=row,cursor=cursor), \
                                mock.patch.object(BrowserPlaybackRows,'capture',side_effect=AssertionError('full capture')):
                            self.assertEqual(indexed.loaded_row(self.library,cursor,identity,row=row),expected)
                            self.assertEqual(legacy.loaded_row(self.library,cursor,identity,row=row),expected)

    def test_loaded_row_fallback_retains_physical_rows_around_missing_tracks_and_rejects_drift(self):
        browser=BrowserPlaybackRows(self.view,[self.a,{'id':'missing'},self.a,self.b],row_identity,table=True)
        cursor=browser.capture(self.library).order.cursor(1)
        self.assertEqual(browser.loaded_row(self.library,cursor,'a'),2)
        self.library.tracks_by_id['a'].source_uuid='replacement'
        self.assertIsNone(browser.loaded_row(self.library,cursor,'a'))

    def test_missing_maps_unknown_rows_changed_owner_and_changed_inventory_use_legacy(self):
        rows = [self.a, {'id': 'missing'}, self.a, self.b]
        projection = ViewProjection(rows)
        browser = self.indexed(rows, projection=projection, complete=False)
        self.assertEqual(self.position(browser, row=1).index, 1)
        self.assertEqual(self.position(browser).total, 3)
        browser = self.indexed()
        # A source-membership change fences the previously complete index.
        self.library.tracks_by_id.pop('b')
        with mock.patch('desktop.browser_playback.occurrence_tokens', wraps=__import__(
                'desktop.playback_navigation', fromlist=['occurrence_tokens']).occurrence_tokens) as tokens:
            self.position(browser)
            self.assertTrue(tokens.called)
        unprepared = PreparedNavigationIndex(self.library, self.view, self.projection.rows,
            positions=self.projection.positions, seats=None, objects=None, complete=True)
        browser = BrowserPlaybackRows(self.view, self.projection.rows, row_identity, table=True, prepared=unprepared)
        self.assertEqual(self.position(browser).total, 3)
        fresh = replace(self.library, tracks_by_id=dict(self.library.tracks_by_id))
        self.assertFalse(unprepared.current(fresh, self.view, self.projection.rows))

    def test_selection_stamp_reuses_only_selected_occurrence_indices_and_preserves_invalid_seats(self):
        rows = CountedRows(self.projection.rows)
        browser = self.indexed(rows)
        expected = table_selection_stamp(self.library, self.view, self.projection.rows, row_identity, '', 2, (0, 2, -1, 99))
        with mock.patch('desktop.browser_playback.occurrence_tokens', side_effect=AssertionError('full stamp walk')):
            actual = table_selection_stamp(self.library, self.view, rows, row_identity, '', 2, (0, 2, -1, 99),
                prepared=browser.prepared)
        self.assertEqual(actual, expected)
        self.assertEqual(rows.reads, [0, 2])
        self.assertNotEqual(actual, table_selection_stamp(self.library, self.view, self.projection.rows,
            row_identity, '', 0, (0,), prepared=browser.prepared))

    def test_hundred_thousand_loaded_rows_resolve_only_current_candidates(self):
        tracks = {str(index): Track(str(index), str(index), 'Generated', f'file:///generated/{index}.wav')
                  for index in range(100_000)}
        library = Library(tracks, [], '/generated/large.xml')
        projection = ViewProjection([{'id': identity} for identity in tracks])
        rows = CountedRows(projection.rows)
        view = ('table', 'large')
        prepared = PreparedNavigationIndex(library, view, rows, positions=projection.positions,
            seats=projection.seats, objects=projection.objects, baseline=projection.rows, complete=True)
        browser = BrowserPlaybackRows(view, rows, row_identity, table=True, prepared=prepared)
        navigation = Navigation()
        navigation.committed = Order(source_scope(library), view,
            (Entry(('track', '99999', 0), song_pin(tracks['99999'])),)).cursor(0)
        with mock.patch('desktop.browser_playback.occurrence_tokens', side_effect=AssertionError('full walk')):
            result = browser.navigation_position(library, navigation, '99999')
        self.assertEqual((result.index, result.total), (99_999, 100_000))
        self.assertLessEqual(len(rows.reads), 3)
        before=len(rows.reads)
        with mock.patch('desktop.browser_playback.occurrence_tokens',side_effect=AssertionError('full loaded-row walk')):
            self.assertEqual(browser.loaded_row(library,navigation.committed,'99999'),99_999)
        self.assertLessEqual(len(rows.reads)-before,3)
        with mock.patch('desktop.browser_playback.occurrence_tokens', side_effect=AssertionError('full stamp walk')):
            stamp = table_selection_stamp(library, view, rows, row_identity, '', 99_999, (99_999,), prepared=prepared)
        self.assertEqual(stamp[3], ('track', '99999', 0))


class ArtistsPreparedNavigation(unittest.TestCase):
    def setUp(self):
        self.groups = {'Empty': [], 'Artist A': [dict(id='a'), dict(id='b')], 'Artist B': [dict(id='c')]}
        self.positions = dict(a=('Artist A', 0), b=('Artist A', 1), c=('Artist B', 0))
        self.rows = ArtistPlaybackRows(self.groups, self.positions)
        self.library = Library({identity: Track(identity, identity, '', f'file:///generated/{identity}.wav')
                                for identity in self.positions}, [], '/generated/artists.xml')

    def test_adapter_reads_existing_rows_without_copying_or_rebuilding_song_positions(self):
        self.assertEqual(len(self.rows), 3)
        self.assertIs(self.rows[0], self.groups['Artist A'][0])
        self.assertIs(self.rows[-1], self.groups['Artist B'][0])
        self.assertEqual([row['id'] for row in self.rows], ['a', 'b', 'c'])
        self.assertEqual([row['id'] for row in self.rows[1:]], ['b', 'c'])
        self.assertEqual(self.rows.positions['c'], 2)
        self.assertEqual(self.rows.seats['artist-track', 'b'], 1)
        with self.assertRaises(IndexError):
            self.rows[3]
        with self.assertRaises(KeyError):
            self.rows.seats['track', 'a']

    def test_prepared_artist_cursor_and_filtered_absence_match_flat_legacy_order(self):
        view = ('artists',)
        prepared = PreparedNavigationIndex(self.library, view, self.rows, positions=self.rows.positions,
            seats=self.rows.seats, complete=True, unique=True)
        browser = BrowserPlaybackRows(view, self.rows, lambda row: ('artist-track', row['id']), prepared=prepared)
        navigation = Navigation()
        navigation.committed = browser.capture(self.library).order.cursor(2)
        with mock.patch('desktop.browser_playback.occurrence_tokens', side_effect=AssertionError('full Artist walk')):
            result = browser.navigation_position(self.library, navigation, 'c')
        self.assertEqual((result.index, result.total), (2, 3))
        filtered = ArtistPlaybackRows({'Artist A': self.groups['Artist A']}, dict(a=('Artist A', 0), b=('Artist A', 1)))
        indexed = PreparedNavigationIndex(self.library, view, filtered, positions=filtered.positions,
            seats=filtered.seats, complete=True, unique=True)
        browser = BrowserPlaybackRows(view, filtered, lambda row: ('artist-track', row['id']), prepared=indexed)
        self.assertIsNone(browser.navigation_position(self.library, navigation, 'c').index)

"""Native readback retains fresh ownership while reusing only wire field order."""
from copy import deepcopy
from dataclasses import asdict, fields
import marshal
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from soundbox import library_codec
from soundbox.library import Library, Playlist, Track
from tests.support.native_fixture_reader import fixture_readers
from soundbox.rekordbox_write import _connect
from soundbox.worker_protocol import ProtocolError


def library(count=1):
    tracks = {str(index): Track(str(index), 'Song '+str(index), 'Artist',
        'file:///never-open/'+str(index)+'.wav', bpm='140', key='Fm', total_time=180,
        source_native_id=str(index), source_native_path='/never-native/'+str(index)+'.wav',
        source_uuid='song-uuid-'+str(index), info={'opaque': [None, False, 0, -0.0, '', b'raw']},
        source_metadata_raw={'ReleaseYear': None, 'Rating': 0, 'KeyID': '17', 'Raw': b'bytes'},
        source_cues=[{'kind': 1, 'position': 24.0}], source_cue_revision='exact-revision',
        source_cue_refs=[{'UUID': 'cue-uuid', 'raw': None}], source_tag_ids=['tag'],
        source_tag_times={'tag': 1.5}) for index in range(count)}
    return Library(tracks, [Playlist('Native', [], list(tracks), 'p')],
        Path('/never-open/master.db'), source_kind='rekordbox-db', source_library_id='dbid',
        source_playlist_catalog={'bytes': b'catalog', 'nodes': [{'ID': 'p', 'UUID': 'playlist'}],
                                 'members': [{'ID': 'member', 'raw': None}]})


def receive(fresh):
    receiver = library_codec.LibraryReceiver(library_codec.describe(fresh), max_records=None)
    for kind, field, values in library_codec.batches(fresh):
        # Match the real helper's primitive transport: no old row aliases.
        receiver.add(kind, field, marshal.loads(marshal.dumps(values, allow_code=False), allow_code=False))
    return receiver.finish()


class ExactFreshTracks(unittest.TestCase):
    def test_10000_fresh_records_keep_exact_values_without_reusing_mutable_tracks(self):
        previous = library(10_000)
        with mock.patch.object(library_codec, 'Track', wraps=Track) as construct:
            result = receive(previous)
        self.assertEqual(construct.call_count, 10_000)
        self.assertEqual(len(result.tracks_by_id), 10_000)
        for identity, track in result.tracks_by_id.items():
            self.assertIsNot(track, previous.tracks_by_id[identity])
            self.assertEqual(asdict(track), asdict(previous.tracks_by_id[identity]))
            self.assertIsNot(track.source_metadata_raw, previous.tracks_by_id[identity].source_metadata_raw)
        self.assertEqual(result.source_playlist_catalog, previous.source_playlist_catalog)
        self.assertIsNot(result.source_playlist_catalog['nodes'], previous.source_playlist_catalog['nodes'])
        self.assertEqual(result.source_playlist_catalog['bytes'], b'catalog')

    def test_every_track_field_retains_exact_wire_position(self):
        original = library()
        for field in fields(Track):
            with self.subTest(field=field.name):
                fresh = deepcopy(original)
                old = getattr(fresh.tracks_by_id['0'], field.name)
                changed = old + '-changed' if type(old) is str else not old if type(old) is bool else (
                    old + 1 if type(old) in (int, float) else [*old, 'changed'] if type(old) is list else
                    {**old, 'changed': True} if type(old) is dict else ['changed'])
                setattr(fresh.tracks_by_id['0'], field.name, changed)
                result = receive(fresh)
                self.assertEqual(getattr(result.tracks_by_id['0'], field.name), changed)

    def test_raw_missing_none_bool_int_float_signed_zero_empty_and_bytes_remain_distinct(self):
        for cell in (None, False, 0, 0.0, -0.0, '', '0', b'0', [], ()):
            with self.subTest(cell=repr(cell)):
                fresh = library()
                fresh.tracks_by_id['0'].source_metadata_raw = {'exact': cell}
                result = receive(fresh)
                self.assertEqual(marshal.dumps(result.tracks_by_id['0'].source_metadata_raw['exact'], 2),
                                 marshal.dumps(cell, 2))
                self.assertNotIn('ReleaseYear', result.tracks_by_id['0'].source_metadata_raw)

    def test_prior_nested_or_canonical_path_mutations_cannot_change_finished_fresh_values(self):
        previous = library()
        result = receive(previous)
        expected = deepcopy(asdict(result))
        previous.tracks_by_id['0'].source_cue_refs[0]['UUID'] = 'pending-newer-cue'
        previous.tracks_by_id['0'].source_metadata_raw['Rating'] = False
        previous.tracks_by_id['0'].location_uri = 'file:///converted/new.wav'
        previous.tracks_by_id['0'].source_native_path = '/converted/native.wav'
        self.assertEqual(asdict(result), expected)
        result.tracks_by_id['0'].source_tag_times['tag'] = 99.0
        self.assertEqual(previous.tracks_by_id['0'].source_tag_times['tag'], 1.5)

    def test_field_order_optimization_preserves_schema_count_and_field_rejections(self):
        fresh = library()
        descriptor = library_codec.describe(fresh)
        descriptor['schema'] = ('obsolete',)
        with self.assertRaises(ProtocolError):
            library_codec.LibraryReceiver(descriptor, max_records=10)
        receiver = library_codec.LibraryReceiver(library_codec.describe(fresh), max_records=10)
        with self.assertRaisesRegex(ProtocolError, 'Incomplete'):
            receiver.finish()
        kind, field, values = next(library_codec.batches(fresh))
        receiver.add(kind, field, values)
        with self.assertRaisesRegex(ProtocolError, 'counts'):
            receiver.add(kind, field, values)
        receiver = library_codec.LibraryReceiver(library_codec.describe(fresh), max_records=10)
        with self.assertRaisesRegex(ProtocolError, 'fields'):
            receiver.add('tracks', '', [('0', values[0][1][:-1])])


class FreshNativeReaderOwnership(unittest.TestCase):
    def test_same_source_still_reads_sql_and_keeps_prior_native_and_canonical_mutations_detached(self):
        from test_native_reader_process import fixture
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        path = root/'master.db'
        fixture(path)
        create_reader = self.enterContext(fixture_readers(root, path))
        reader = create_reader(root / 'reader')
        self.addCleanup(reader.close)
        previous = reader.read_preview(path)
        first = reader.read_metadata(previous)
        second = reader.read_metadata(first)
        self.assertIsNot(second.tracks_by_id['1'], first.tracks_by_id['1'])
        first.tracks_by_id['1'].location_uri = 'file:///converted/new.wav'
        first.tracks_by_id['1'].source_native_path = '/converted/native.wav'
        self.assertNotEqual(second.tracks_by_id['1'].location_uri, first.tracks_by_id['1'].location_uri)
        self.assertNotEqual(second.tracks_by_id['1'].source_native_path, first.tracks_by_id['1'].source_native_path)
        second.tracks_by_id['1'].name = 'Tampered cached title'
        third = reader.read_metadata(second)
        self.assertEqual(third.tracks_by_id['1'].name, '日本語 - Song')
        connection = _connect(path)
        try:
            connection.execute("UPDATE djmdContent SET Title='Fresh SQL change' WHERE ID='1'")
        finally:
            connection.close()
        fourth = reader.read_metadata(third)
        self.assertEqual(fourth.tracks_by_id['1'].name, 'Fresh SQL change')
        self.assertIsNot(fourth.tracks_by_id['1'], third.tracks_by_id['1'])
        self.assertEqual(len(fourth.playlists[0].keys), 2)


if __name__ == '__main__':
    unittest.main()

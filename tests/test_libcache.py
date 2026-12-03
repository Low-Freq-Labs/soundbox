"""Library snapshot cache: faithful round-trip, corruption-tolerant load."""

import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from soundbox import libcache
from soundbox.library import Library, LibraryTag, Playlist, Track


def _lib() -> Library:
    tracks = {
        "1": Track("1", "Bravo", "Zed", "file://localhost/tmp/b.wav",
                   bpm="140.00", key="10A", total_time=185, date_added="2026-01-02",
                   added_ts=1_767_000_000.0, genre="Riddim", size=123, bitrate="1411",
                   source_analysis_path="/rekordbox/share/x/ANLZ0000.DAT",
                   source_cues=[{
                       "kind": "hot", "slot": 0, "position_ms": 1000,
                       "end_ms": -1, "type": "single", "label": "DROP",
                       "color": [255, 0, 0],
                   }]),
        "sb-x": Track("sb-x", "Liveset", "", "file://localhost/tmp/set.m4a",
                      total_time=5400, added_ts=1_768_000_000.5, imported=True),
    }
    pls = [Playlist("SET ONE", ["CRATES"], keys=["1", "sb-x"], pid="99")]
    return Library(tracks_by_id=tracks, playlists=pls, source="/x/lib.xml")


class RoundTrip(unittest.TestCase):
    def test_complete_catalog_facts_roundtrip_but_old_caches_do_not_invent_them(self):
        from tests.test_metadata_catalog import key
        with tempfile.TemporaryDirectory() as area:
            path=Path(area)/'cache.json';lib=_lib();lib.source_metadata_catalogs={'key':[key('700','Am')]}
            libcache.dump(lib,path)
            self.assertEqual(libcache.load(path).source_metadata_catalogs,lib.source_metadata_catalogs)
            old=json.loads(path.read_text());old['schema']=13
            for row in old['tracks']:row.pop()
            path.write_text(json.dumps(old))
            self.assertEqual(libcache.load(path).source_metadata_catalogs,{})

    def test_raw_native_metadata_roundtrips_without_display_coercion(self):
        with tempfile.TemporaryDirectory() as area:
            path=Path(area)/'cache.json';lib=_lib()
            raw={'ReleaseYear':0,'Rating':None,'DJPlayCount':'0','ColorID':'0',
                 'HotCueAutoLoad':'','KeyID':'17','Commnt':'  Preserve spacing  '}
            lib.tracks_by_id['1'].source_metadata_raw=raw
            libcache.dump(lib,path)
            observed=libcache.load(path).tracks_by_id['1'].source_metadata_raw
            self.assertEqual(observed,raw)
            self.assertIs(type(observed['ReleaseYear']),int)
            self.assertIs(type(observed['DJPlayCount']),str)
            self.assertIsNone(observed['Rating'])
            self.assertNotIn('Lyricist',observed)

    def test_schema13_retains_tag_times_without_inventing_raw_metadata(self):
        with tempfile.TemporaryDirectory() as area:
            path=Path(area)/'cache.json';lib=_lib();track=lib.tracks_by_id['1']
            track.source_tag_ids=['tag'];track.source_tag_times={'tag':1794251437.42}
            track.source_metadata_raw={'Rating':4}
            libcache.dump(lib,path)
            data=json.loads(path.read_bytes());data['schema']=13
            data['tracks']=[row[:26] for row in data['tracks']]
            path.write_text(json.dumps(data))
            restored=libcache.load(path).tracks_by_id['1']
            self.assertEqual(restored.source_tag_times,track.source_tag_times)
            self.assertEqual(restored.source_metadata_raw,{})

    def test_empty_scoped_sources_round_trip_without_becoming_verified(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'cache.json'
            for kind,identity in (('xml',''),('rekordbox-db','123')):
                with self.subTest(kind=kind):
                    library=Library({},[],str(Path(folder)/'source'),source_kind=kind,source_library_id=identity)
                    libcache.dump(library,path)
                    self.assertEqual(libcache.load(path),library)
                    self.assertEqual(libcache.decode(path.read_bytes()),library)

    def test_detached_decoder_matches_cold_load_without_any_filesystem_observation(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'cache.json';libcache.dump(_lib(),path)
            payload=path.read_bytes();expected=libcache.load(path)
        with mock.patch.object(Path,'open',side_effect=AssertionError('No decoder IO')), \
                mock.patch.object(Path,'stat',side_effect=AssertionError('No decoder observation')):
            self.assertEqual(libcache.decode(payload),expected)

    def test_detached_decoder_refuses_mutable_oversized_and_malformed_bytes(self):
        for payload in (bytearray(b'{}'), '{}', b'', b'not json', b'\xff', b'[]'):
            with self.subTest(payload=payload):self.assertIsNone(libcache.decode(payload))
        with mock.patch.object(libcache,'_MAX_CACHE_BYTES',3), \
                mock.patch.object(libcache.json,'loads',side_effect=AssertionError('Oversized parse')):
            self.assertIsNone(libcache.decode(b'1234'))

    def test_large_snapshot_encodes_records_without_one_uninterruptible_library_dump(self):
        from dataclasses import replace
        lib = _lib()
        track = lib.tracks_by_id['1']
        lib.tracks_by_id = {str(i): replace(track, track_id=str(i), name='曲' * 100)
                            for i in range(1000)}
        encode = json.dumps
        def bounded(value, *args, **kwargs):
            if isinstance(value, dict) and 'tracks' in value:
                raise AssertionError('Whole-library C encoding blocks model callbacks')
            return encode(value, *args, **kwargs)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'cache.json'
            with mock.patch.object(libcache.json, 'dumps', side_effect=bounded):
                libcache.dump(lib, path)
            got = libcache.load(path)
            self.assertEqual(len(got.tracks_by_id), 1000)
            self.assertEqual(got.tracks_by_id['999'].name, '曲' * 100)

    def test_native_catalog_roundtrip_is_bounded_and_corruption_rejects_edit_identity(self):
        from soundbox.rekordbox_playlist_plan import revision
        lib=_lib()
        nodes=[dict(ID=str(i),Name='List',ParentID='root',Seq=i,Attribute=0,rb_local_deleted=0)
               for i in range(1,101)]
        members=[dict(ID=str(i),PlaylistID='1',ContentID='1',TrackNo=i,rb_local_deleted=0)
                 for i in range(1,1001)]
        lib.source_playlist_catalog=dict(nodes=nodes,members=members,revision=revision(nodes,members))
        encode=json.dumps
        def bounded(value,*args,**kwargs):
            if isinstance(value,dict) and 'members' in value:
                raise AssertionError('Native catalog must encode one row at a time')
            return encode(value,*args,**kwargs)
        with tempfile.TemporaryDirectory() as area:
            path=Path(area)/'cache.json'
            with mock.patch.object(libcache.json,'dumps',side_effect=bounded):libcache.dump(lib,path)
            self.assertEqual(libcache.load(path).source_playlist_catalog,lib.source_playlist_catalog)
            data=json.loads(path.read_bytes());data['source_playlist_catalog']['members'][0]['TrackNo']=99
            path.write_text(json.dumps(data));self.assertIsNone(libcache.load(path))

    def test_failed_chunk_encoding_keeps_the_previous_atomic_snapshot(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'cache.json'
            libcache.dump(_lib(), path)
            before = path.read_bytes()
            broken = _lib()
            broken.tracks_by_id['1'].source_cues = [{'unsupported': object()}]
            with self.assertRaises(TypeError):
                libcache.dump(broken, path)
            self.assertEqual(path.read_bytes(), before)

    def test_cue_revision_and_native_ids_roundtrip_separate_from_display(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'cache.json'
            lib = _lib()
            track = lib.tracks_by_id['1']
            track.source_cue_revision = 'a' * 64
            track.source_cue_refs = [dict(kind='hot', slot=0, id='77', uuid='cue-uuid')]
            libcache.dump(lib, path)
            got = libcache.load(path).tracks_by_id['1']
            self.assertEqual(got.source_cues, track.source_cues)
            self.assertEqual(got.source_cue_revision, track.source_cue_revision)
            self.assertEqual(got.source_cue_refs, track.source_cue_refs)
            data = json.loads(path.read_bytes())
            data['schema'] = 6
            data['tracks'] = [r[:-2] for r in data['tracks']]
            path.write_text(json.dumps(data))
            old = libcache.load(path).tracks_by_id['1']
            self.assertEqual(old.source_cues, track.source_cues)
            self.assertEqual(old.source_cue_revision, '')
            self.assertEqual(old.source_cue_refs, [])
    def test_tag_catalog_membership_and_library_identity_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'cache.json';lib=_lib()
            lib.source_library_id='library'
            lib.source_tags=[LibraryTag('tag','Dubstep','Genre','tag-uuid')]
            lib.tracks_by_id['1'].source_uuid='track-uuid'
            lib.tracks_by_id['1'].source_tag_ids=['tag']
            lib.tracks_by_id['1'].source_tag_times={'tag':1794251437.42}
            libcache.dump(lib,path);got=libcache.load(path)
            self.assertEqual(got.source_tags,lib.source_tags)
            self.assertEqual(got.source_library_id,'library')
            self.assertEqual(got.tracks_by_id['1'].source_uuid,'track-uuid')
            self.assertEqual(got.tracks_by_id['1'].source_tag_ids,['tag'])
            self.assertEqual(got.tracks_by_id['1'].source_tag_times,{'tag':1794251437.42})

    def test_schema11_retains_previous_fields_without_inventing_assignment_times(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'cache.json';lib=_lib()
            track=lib.tracks_by_id['1']
            track.source_tag_ids=['tag'];track.source_tag_times={'tag':1794251437.42}
            track.source_native_id='42';track.source_native_path='/native/song.wav'
            track.info={'album':'Preserved album'}
            libcache.dump(lib,path)
            physical=json.loads(path.read_bytes())
            physical['schema']=11
            physical['tracks']=[row[:-1] for row in physical['tracks']]
            path.write_text(json.dumps(physical))
            got=libcache.load(path).tracks_by_id['1']
            self.assertEqual(got.source_tag_ids,['tag'])
            self.assertEqual(got.source_tag_times,{})
            self.assertEqual((got.source_native_id,got.source_native_path),('42','/native/song.wav'))
            self.assertEqual(got.info,{'album':'Preserved album'})

    def test_dump_load_faithful(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "libcache.json"
            libcache.dump(_lib(), p)
            got = libcache.load(p)
            self.assertIsNotNone(got)
            self.assertEqual(set(got.tracks_by_id), {"1", "sb-x"})
            t = got.tracks_by_id["1"]
            self.assertEqual((t.name, t.artist, t.bpm, t.genre), ("Bravo", "Zed", "140.00", "Riddim"))
            self.assertTrue(got.tracks_by_id["sb-x"].imported)  # imported flag survives
            # added_ts MUST survive — the Collection newest-added sort depends on
            # it; when it was dropped here, instant-paint fell back to birthtime.
            self.assertEqual(got.tracks_by_id["1"].added_ts, 1_767_000_000.0)
            self.assertEqual(got.tracks_by_id["sb-x"].added_ts, 1_768_000_000.5)
            self.assertEqual(got.tracks_by_id["1"].source_analysis_path,
                             "/rekordbox/share/x/ANLZ0000.DAT")
            self.assertEqual(
                got.tracks_by_id["1"].source_cues[0]["label"], "DROP")
            self.assertIsNone(got.tracks_by_id["sb-x"].source_cues)
            self.assertEqual(got.playlists[0].keys, ["1", "sb-x"])
            self.assertEqual(got.playlists[0].pid, "99")

    def test_path_property_reconstructs(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "c.json"
            libcache.dump(_lib(), p)
            got = libcache.load(p)
            self.assertEqual(got.tracks_by_id["sb-x"].path.name, "set.m4a")


class Tolerant(unittest.TestCase):
    def test_malformed_catalog_facts_refuse_the_derived_cache_without_normalization(self):
        with tempfile.TemporaryDirectory() as area:
            path=Path(area)/'cache.json';libcache.dump(_lib(),path)
            valid=json.loads(path.read_text())
            for facts in (None,[],{'other':[]},{'key':[{'ID':True}]},{'color':[{'ColorCode':float('inf')}]}):
                valid['source_metadata_catalogs']=facts
                path.write_text(json.dumps(valid))
                self.assertIsNone(libcache.load(path))

    def test_malformed_raw_native_observation_dictionaries_refuse_the_cache(self):
        with tempfile.TemporaryDirectory() as area:
            path=Path(area)/'cache.json';libcache.dump(_lib(),path)
            valid=json.loads(path.read_bytes())
            index=libcache._TRACK_FIELDS.index('source_metadata_raw')
            for raw in (None,[],{'Rating':True},{'Rating':[]},{'Rating':float('nan')},
                        {'Rating':float('inf')},{'':0},{'x'*65:0},
                        {str(i):i for i in range(33)}):
                with self.subTest(raw=raw):
                    valid['tracks'][0][index]=raw
                    path.write_text(json.dumps(valid))
                    self.assertIsNone(libcache.load(path))

    def test_invalid_unassigned_and_unbounded_assignment_times_fall_back(self):
        import copy
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'cache.json';lib=_lib()
            lib.tracks_by_id['1'].source_tag_ids=['tag','other']
            lib.tracks_by_id['1'].source_tag_times={'tag':0.0,'other':1794251437.42}
            libcache.dump(lib,path)
            valid=json.loads(path.read_bytes())
            self.assertEqual(libcache.load(path).tracks_by_id['1'].source_tag_times,
                             lib.tracks_by_id['1'].source_tag_times)
            index=libcache._TRACK_FIELDS.index('source_tag_times')
            for times in (None,[],{'tag':False},{'tag':-1},{'tag':float('nan')},
                          {'tag':float('inf')},{'tag':10**500},{'tag':253402300800},
                          {'unassigned':1},{'':1},{'x'*4097:1}):
                with self.subTest(times=times):
                    bad=copy.deepcopy(valid);bad['tracks'][0][index]=times
                    path.write_text(json.dumps(bad))
                    self.assertIsNone(libcache.load(path))
            path.write_text(json.dumps(valid))
            with mock.patch.object(libcache,'_MAX_TAG_TIMES',1):
                self.assertIsNone(libcache.load(path))

    def test_valid_json_with_malformed_container_or_display_rows_falls_back(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'cache.json'
            libcache.dump(_lib(), path)
            valid = json.loads(path.read_bytes())
            malformed = [None, [], 'json text', {'schema': libcache.SCHEMA}]
            import copy
            for field, value in (
                    ('tracks', {'1': []}), ('playlists', {}),
                    ('source_tags', [False]), ('source', [])):
                data = copy.deepcopy(valid)
                data[field] = value
                malformed.append(data)
            for field, value in (
                    ('name', []), ('location_uri', 2), ('total_time', 'bad'),
                    ('added_ts', float('inf')), ('size', 10**500),
                    ('info', []), ('source_cues', [2]), ('source_tag_ids', [False])):
                data = copy.deepcopy(valid)
                data['tracks'][0][libcache._TRACK_FIELDS.index(field)] = value
                malformed.append(data)
            data = copy.deepcopy(valid)
            data['tracks'].append(copy.deepcopy(data['tracks'][0]))
            malformed.append(data)
            data = copy.deepcopy(valid)
            data['playlists'][0][1] = 'not a folder list'
            malformed.append(data)
            for data in malformed:
                with self.subTest(data=data):
                    path.write_text(json.dumps(data))
                    self.assertIsNone(libcache.load(path))

    def test_truncated_legacy_playlist_and_excessively_nested_json_fall_back(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'cache.json'
            libcache.dump(_lib(), path)
            data = json.loads(path.read_bytes())
            data['schema'] = 4
            data['playlists'] = [['Set']]
            path.write_text(json.dumps(data))
            self.assertIsNone(libcache.load(path))
            path.write_text('[' * 2000 + ']' * 2000)
            self.assertIsNone(libcache.load(path))

    def test_oversized_growing_and_linked_cache_never_reaches_parser(self):
        import os
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'cache.json'
            libcache.dump(_lib(), path)
            with mock.patch.object(libcache, '_MAX_CACHE_BYTES', 8), \
                    mock.patch.object(libcache.json, 'loads', side_effect=AssertionError('Oversized parse')):
                self.assertIsNone(libcache.load(path))
            original = os.fstat
            def growing(fd):
                before = original(fd)
                with path.open('ab') as handle:
                    handle.write(b' ' * 64)
                return before
            with mock.patch.object(libcache.os, 'fstat', side_effect=growing), \
                    mock.patch.object(libcache.json, 'loads', side_effect=AssertionError('Growing parse')):
                self.assertIsNone(libcache.load(path))
            link = path.with_name('linked.json')
            link.symlink_to(path)
            self.assertIsNone(libcache.load(link))

    def test_v4_snapshot_is_normalized_without_losing_instant_paint(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "c.json"
            old = {
                "schema": 4,
                "source": "/x/rekordbox.xml",
                "tracks": [[
                    "1", "Track", "Artist", "file:///tmp/track.wav",
                    "140.00", "8A", 180, "2026-01-01", 0.0, "", "", 0,
                    "", "", "", False, "/x/ANLZ0000.DAT", [],
                ]],
                "playlists": [["Set", ["Folder"], ["1"], "0", "stable-id"]],
            }
            p.write_text(json.dumps(old), encoding="utf-8")
            got = libcache.load(p)

            self.assertIsNotNone(got)
            self.assertEqual(got.playlists[0].pid, "stable-id")
            self.assertEqual(got.tracks_by_id["1"].source_analysis_path,
                             "/x/ANLZ0000.DAT")

    def test_missing_file_is_none(self):
        self.assertIsNone(libcache.load("/no/such/libcache.json"))

    def test_corrupt_json_is_none(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "c.json"; p.write_text("{not json")
            self.assertIsNone(libcache.load(p))

    def test_wrong_schema_is_none(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "c.json"; p.write_text(json.dumps({"schema": 999, "tracks": []}))
            self.assertIsNone(libcache.load(p))

    def test_empty_library_is_none(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "c.json"
            libcache.dump(Library(tracks_by_id={}, playlists=[], source="x"), p)
            self.assertIsNone(libcache.load(p))  # nothing to paint → treat as no cache


if __name__ == "__main__":
    unittest.main()

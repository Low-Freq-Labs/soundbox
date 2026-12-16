"""Complete exports combine overlapping selections, cover growth and rereads."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import io
from types import SimpleNamespace
import unittest
from unittest import mock
import wave

from PIL import Image
from clickwheel.ipod import get_ipod_tracks, read_ipod

from soundbox import cdj_transaction, dual_ipod, stock_artwork, stock_ipod
from soundbox import manifest as device_manifest
from soundbox.cdj_usb import read_artwork, read_library
from soundbox.library import Playlist, Track
from tests import test_cdj_integration as cdj_fixtures
from tests import test_dual_ipod as ipod_fixtures


class ExportScenarioMatrix(unittest.TestCase):
    def ipod_journey(self, dual):
        f = ipod_fixtures.DualIpodSyncTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        if not dual:
            (f.ipod / '.rockbox').rmdir()
        first = Playlist('First child', ['Genres'], ['safe'], pid='first')
        second = Playlist('Second child', ['Genres', 'Nested'],
            ['another', 'unsafe', 'safe', 'another'], pid='second')
        for key, color in (('another', 'red'), ('third', 'blue')):
            source = f.sources / f'{key}.wav'
            ipod_fixtures._wave(source, 882, 300)
            f.library.tracks_by_id[key] = Track(key, key.title(), 'Fixture', source.as_uri())
            cover = f.base / f'{key}.png'
            Image.new('RGB', (200, 200), color).save(cover)
            f.art_cache.values[key] = cover
        collection = Playlist('Collection', [], list(f.library.tracks_by_id), pid='collection')
        f.library.playlists = [first, second, collection]

        def plan(selected):
            if dual:
                return f._plan(selected=selected)
            return stock_ipod.plan_stock_ipod_sync(f.library, selected, f.ipod,
                model_number='MA446', filesystem='fat32', usb_family='iPod Video',
                art_cache=f.art_cache, stock_art_cache=f.stock_art_cache,
                shadow_store=f.stock_shadow_store, identity_key='fixture-device')

        commit = dual_ipod.commit_dual_ipod_sync if dual else stock_ipod.commit_stock_ipod_sync
        with mock.patch.object(stock_artwork, 'ITHMB_PER_FILE_PERFORMANCE_BUDGET', 80_000):
            commit(plan([first]))
            artwork = f.ipod / 'iPod_Control/Artwork'
            sealed = artwork / 'F1029_1.ithmb'
            sealed_before = sealed.read_bytes(), sealed.stat().st_ino
            audio = {path: path.read_bytes() for path in (f.ipod / 'iPod_Control/Music').rglob('*')
                if path.is_file()}
            folder_plan = plan([first, second])
            commit(folder_plan)
            self.assertEqual((sealed.read_bytes(), sealed.stat().st_ino), sealed_before)
            self.assertEqual({path: path.read_bytes() for path in audio}, audio)
            if not dual:
                before_missing = {path: path.read_bytes() for path in f.ipod.rglob('*') if path.is_file()}
                with self.assertRaisesRegex(stock_ipod.StockIpodError, 'selected source track.*missing'):
                    plan([first, second, collection])
                self.assertEqual({path: path.read_bytes() for path in f.ipod.rglob('*') if path.is_file()},
                    before_missing)
            restored = f.sources / 'missing-restored.wav'
            ipod_fixtures._wave(restored, 441, 400)
            f.library.tracks_by_id['missing'] = replace(f.library.tracks_by_id['missing'],
                location_uri=restored.as_uri())
            commit(plan([first, second, collection]))
            self.assertEqual((sealed.read_bytes(), sealed.stat().st_ino), sealed_before)
            native = read_ipod(f.ipod)
            by_dbid = {row['dbid']: row for row in get_ipod_tracks(native)}
            self.assertEqual({row['title'] for row in by_dbid.values()}, {'Safe', 'Another', 'Third', 'Missing'})
            playlists = {row['Title']: row for row in native['mhlp'] if not row.get('isMaster')}
            if dual:
                manifest = device_manifest.load_composite(f.ipod)
                second_name = manifest['playlists']['second']['native_device_name']
                collection_name = manifest['playlists']['collection']['native_device_name']
                second_path = f.ipod / next(row.relative_path for row in folder_plan.playlists
                    if row.playlist_key == 'second')
                lines = [line for line in second_path.read_text().splitlines()
                    if line and not line.startswith('#')]
                self.assertEqual(len(lines), 4)
                self.assertEqual(lines[0], lines[3])
                self.assertTrue(all((f.ipod / line.lstrip('/')).is_file() for line in lines))
            else:
                second_name, collection_name = second.name, collection.name
            self.assertEqual(len(playlists[second_name]['items']), 3)
            self.assertEqual(len(playlists[collection_name]['items']), 4)
            _raw, slots, _files = stock_artwork.read_stock_artwork_slots(artwork)
            self.assertEqual(len(slots), 3)
            self.assertEqual({slot.filename(1029) for slot in slots.values()},
                {'F1029_1.ithmb', 'F1029_2.ithmb', 'F1029_3.ithmb'})
            for slot in slots.values():
                title = by_dbid[slot.song_id]['title']
                key = {'Safe': 'safe', 'Another': 'another', 'Third': 'third'}[title]
                expected = f.stock_art_cache.prepare(f.art_cache.image_path(key)).payload(1029).path.read_bytes()
                raw = (artwork / slot.filename(1029)).read_bytes()
                offset = slot.offset(1029)
                self.assertEqual(raw[offset:offset + len(expected)], expected)
            before = {path: (path.read_bytes(), path.stat().st_ino) for path in artwork.iterdir()}
            repeated = plan([first, second, collection])
            self.assertFalse(repeated.requires_commit)
            commit(repeated)
            self.assertEqual({path: (path.read_bytes(), path.stat().st_ino) for path in artwork.iterdir()}, before)

    def test_stock_child_then_overlapping_folder_then_collection_preserves_pixels_and_noops(self):
        self.ipod_journey(False)

    def test_dual_child_then_overlapping_folder_then_collection_verifies_both_views_and_noops(self):
        self.ipod_journey(True)

    def test_cdj_folder_with_257_distinct_covers_roundtrips_both_catalogs_and_repeats(self):
        f = cdj_fixtures.CdjIntegrationTests()
        f.setUpClass()
        f.setUp()
        self.addCleanup(f.doCleanups)
        source = f.root / 'sources/short.wav'
        source.parent.mkdir()
        with wave.open(str(source), 'wb') as output:
            output.setnchannels(2)
            output.setsampwidth(2)
            output.setframerate(44_100)
            output.writeframes(b'\0' * 441 * 4)
        template = deepcopy(f.request['tracks'][0])
        extra = deepcopy(f.request['track_extras'][0])
        tracks, extras, covers = [], [], {}
        for index in range(257):
            key = str(17 + index)
            row = deepcopy(template)
            row.update(id=int(key), source_path=str(source), title=f'Generated {key}',
                duration_sec=0, file_size=source.stat().st_size, cues=[], analysis=[],
                bitrate=1411, sample_rate=44_100)
            row['metadata']['bit_depth'] = 16
            tracks.append(row)
            extras.append({**extra, 'source_id': int(key)})
            f.lib.tracks_by_id[key] = Track(key, row['title'], 'Fixture Artist', source.as_uri(),
                source_uuid=f'generated-{key}', source_analysis_path=template['analysis_source'])
            image = Image.new('RGB', (40, 40), 'black')
            for bit in range(9):
                if index & (1 << bit):
                    for x in range(4):
                        for y in range(4):
                            image.putpixel((bit * 4 + x, 12 + y), (255, 255, 255))
            buffer = io.BytesIO()
            image.save(buffer, format='JPEG', quality=95, subsampling=0)
            covers[key] = buffer.getvalue()
        self.assertEqual(len({hashlib.sha256(raw).digest() for raw in covers.values()}), 257)
        f.request['tracks'], f.request['track_extras'] = tracks, extras
        groups = [Playlist(f'Child {start // 20}', ['Genres', 'Nested'],
            [str(17 + index) for index in range(start, min(start + 20, 257))], pid=f'child-{start}')
            for start in range(0, 257, 20)]
        f.lib.playlists = groups
        art = SimpleNamespace(export_image_snapshot=lambda key: covers[str(key)])
        cdj_transaction.commit(f.selected(groups[:1], art_cache=art))
        before = read_library(f.target, f.token)
        first_id = next(row.id for row in before.playlists if not row.folder)
        cdj_transaction.commit(f.selected(groups, art_cache=art))
        after = read_library(f.target, f.token)
        self.assertEqual(len(after.songs), 257)
        self.assertEqual(len({song.artwork for song in after.songs}), 257)
        self.assertEqual(next(row.id for row in after.playlists if row.title == groups[0].name), first_id)
        by_title = {row.title: row for row in after.playlists if not row.folder}
        classic = {row['title']: row for row in after.catalog['classic_playlists'] if not row['folder']}
        for group in groups:
            self.assertEqual(len(by_title[group.name].entries), len(group.keys))
            self.assertEqual(len(classic[group.name]['entries']), len(group.keys))
        for song in after.songs:
            self.assertEqual((f.target / song.path.lstrip('/')).read_bytes(), source.read_bytes())
            raw = read_artwork(f.target, f.token, song)
            self.assertEqual(raw, covers[song.source_id])
            self.assertEqual(Image.open(io.BytesIO(raw)).convert('RGB').size, (40, 40))
        repeat = f.selected(groups, art_cache=art)
        self.assertFalse(repeat.requires_commit)
        self.assertEqual(repeat.changes, ())

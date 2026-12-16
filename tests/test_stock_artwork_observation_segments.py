"""Advisory artwork identity includes its file, even when offsets coincide."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from PIL import Image
from clickwheel.ipod.itunesdb_writer import TrackInfo

from soundbox import stock_artwork as art
from soundbox import stock_ipod
from soundbox.stock_ipod_capture import StockIpodNativeCapture
from soundbox.stock_ipod_observation import LinkedCatalogObservation, linked_artwork_matches
from soundbox.stock_ipod_shadow import StockIpodShadow, StockIpodShadowStore
from soundbox.sync import DeviceSession


class ArtworkObservationSegments(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        cache = art.StockArtworkCache(self.root / 'cache')
        self.tracks = [TrackInfo(title=f'Track {i}', location=f':Music:F00:{i}.mp3',
            dbid=101 + i, size=100, length=1000, filetype='mp3') for i in range(2)]
        prepared = {}
        for track, color in zip(self.tracks, ('red', 'blue'), strict=True):
            image = self.root / f'{track.dbid}.png'
            Image.new('RGB', (200, 200), color).save(image)
            prepared[track.dbid] = cache.prepare(image)
        with mock.patch.object(art, 'ITHMB_PER_FILE_PERFORMANCE_BUDGET', 80_000):
            self.rendered = art.render_stock_artwork(self.tracks, prepared, cache=cache,
                existing_artwork_dir=self.root / 'device/iPod_Control/Artwork')
        self.capture = StockIpodNativeCapture(self.root / 'device', b'', '',
            self.rendered.artwork_db, hashlib.sha256(self.rendered.artwork_db).hexdigest(), None, True)
        self.slots = {slot.song_id: slot for slot in self.rendered.slots}

    def observation(self, dbid):
        return LinkedCatalogObservation(frozenset(), frozenset(), frozenset(),
            frozenset({dbid}), {}, {dbid: self.slots[dbid].image_id})

    def shadow(self, dbid, filenames=None):
        slot = self.slots[dbid]
        row = dict(image_id=slot.image_id, source_size=slot.source_size,
            offsets={str(fid): offset for fid, offset in slot.offsets})
        if filenames is not None:
            row['filenames'] = filenames
        return StockIpodShadow('generated-device', '', '', 1, 'generated', 'a' * 64,
            self.capture.artwork_database_sha256, {}, {}, {str(dbid): row}, {})

    def test_same_offset_in_another_file_cannot_match_legacy_known_pixels(self):
        self.assertEqual(self.slots[102].offset(1029), 0)
        self.assertFalse(linked_artwork_matches(self.observation(102), self.shadow(102), self.capture))
        filenames = {str(fid): self.slots[102].filename(fid) for fid, _offset in self.slots[102].offsets}
        self.assertEqual(filenames['1029'], 'F1029_2.ithmb')
        self.assertTrue(linked_artwork_matches(self.observation(102), self.shadow(102, filenames), self.capture))
        filenames['1029'] = 'F1029_1.ithmb'
        self.assertFalse(linked_artwork_matches(self.observation(102), self.shadow(102, filenames), self.capture))

    def test_legacy_first_file_shadow_still_matches_without_rewriting_it(self):
        shadow = self.shadow(101)
        before = shadow.as_dict()
        self.assertTrue(linked_artwork_matches(self.observation(101), shadow, self.capture))
        self.assertEqual(shadow.as_dict(), before)

    def test_malformed_cached_segment_names_miss_without_rewriting_evidence(self):
        store = StockIpodShadowStore(self.root / 'shadow')
        slot = self.slots[102]
        names = {str(fid): slot.filename(fid) for fid, _offset in slot.offsets}
        shadow = self.shadow(102, names)
        store.save(shadow)
        self.assertEqual(store.load(shadow.identity_key).artwork, shadow.artwork)
        path = store.path_for(shadow.identity_key)
        bad = ('../F1029_2.ithmb', 'F1028_2.ithmb', 'F1029_0.ithmb',
            'F1029_02.ithmb', 'F1029_2.ithmb/child', 'F1029_4294967296.ithmb', 2)
        for value in bad:
            with self.subTest(value=value):
                rows = json.loads(json.dumps(shadow.artwork))
                rows['102']['filenames']['1029'] = value
                raw = json.dumps(replace(shadow, artwork=rows).as_dict()).encode()
                path.write_bytes(raw)
                self.assertIsNone(store.load(shadow.identity_key))
                self.assertEqual(path.read_bytes(), raw)

    def test_native_layout_with_no_first_segment_uses_only_its_declared_files(self):
        folder = self.root / 'device/iPod_Control/Artwork'
        folder.mkdir(parents=True)
        raw = self.rendered.artwork_db
        # Equal-width native filenames retain the original binary framing.
        for plan in reversed(self.rendered.ithmb_files):
            fid, ordinal = art.artwork_file_identity(plan.relative_path.name)
            name = art.artwork_filename(fid, ordinal + 1)
            raw = raw.replace((':' + plan.relative_path.name).encode('utf-16-le'),
                (':' + name).encode('utf-16-le'))
            (folder / name).write_bytes(b''.join(part.path.read_bytes() for part in plan.segments))
        (folder / 'ArtworkDB').write_bytes(raw)
        names = {'F1028_2.ithmb', 'F1029_2.ithmb', 'F1029_3.ithmb'}
        self.assertEqual(set(art.declared_stock_artwork_filenames(raw)), names)
        _raw, slots, files = art.read_stock_artwork_slots(folder)
        self.assertEqual(set(files), names)
        before = {path: path.read_bytes() for path in folder.iterdir()}
        session = DeviceSession(self.root / 'device', [])
        with mock.patch.object(art, '_read_pixel_slot', side_effect=AssertionError('Advisory baseline read pixels')):
            tokens = stock_ipod._stock_ithmb_tokens(session, raw)
            retained = art.render_incremental_stock_artwork(self.tracks, {}, existing_artwork_dir=folder)
        self.assertEqual(set(tokens), names)
        self.assertEqual(retained.artwork_db, raw)
        self.assertFalse(retained.range_writes)
        self.assertEqual(len(slots), 2)
        self.assertEqual({path: path.read_bytes() for path in folder.iterdir()}, before)

"""An empty native ArtworkDB can acquire its first real covers after export."""
import unittest

from clickwheel.ipod import get_ipod_tracks, read_ipod
from clickwheel.ipod.artworkdb_writer.artwork_writer import (
    _write_mhfd, _write_mhli, _write_mhla, _write_mhlf, _write_mhsd,
)

from soundbox import stock_artwork as art, stock_ipod
from soundbox.stock_ipod_shadow import StockIpodShadowStore
from tests import test_stock_ipod as fixtures


class EmptyNativeArtworkJourneys(unittest.TestCase):
    def setUp(self):
        self.f = f = fixtures.StockIpodSync()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.folder = f.ipod / 'iPod_Control/Artwork'
        self.folder.mkdir(parents=True)
        sizes = {fid: width * height * 2 for fid, (width, height) in art.FORMATS.items()}
        self.empty = _write_mhfd([
            _write_mhsd(1, _write_mhli([], {})), _write_mhsd(2, _write_mhla()),
            _write_mhsd(3, _write_mhlf(sorted(sizes), sizes))], 100, b'')
        (self.folder / 'ArtworkDB').write_bytes(self.empty)
        self.cache = fixtures._FixtureArtCache({})
        self.shadow = StockIpodShadowStore(f.base / 'empty-shadow')

    def plan(self):
        f = self.f
        return stock_ipod.plan_stock_ipod_sync(f.library, [f.playlist], f.ipod,
            model_number='MA446', filesystem='fat32', usb_family='iPod Video',
            art_cache=self.cache, stock_art_cache=f.stock_art_cache,
            identity_key='generated-empty-artwork', shadow_store=self.shadow)

    def initial_export(self):
        stock_ipod.commit_stock_ipod_sync(self.plan())
        shadow = self.shadow.load('generated-empty-artwork')
        self.assertIsNotNone(shadow)
        self.assertEqual(shadow.ithmb, {})
        self.assertFalse(list(self.folder.glob('*.ithmb')))
        self.assertEqual((self.folder / 'ArtworkDB').read_bytes(), self.empty)

    def test_empty_database_without_covers_remains_a_noop(self):
        self.initial_export()
        before = self.f._snapshot(self.f.ipod / 'iPod_Control')
        repeat = self.plan()
        self.assertFalse(repeat.requires_commit)
        stock_ipod.commit_stock_ipod_sync(repeat)
        self.assertEqual(self.f._snapshot(self.f.ipod / 'iPod_Control'), before)
        self.assertFalse(list(self.folder.glob('*.ithmb')))

    def test_first_cover_after_committed_empty_shadow_publishes_pixels_and_repeats(self):
        self.initial_export()
        self.cache.paths = dict(self.f.art_cache.paths)
        try:
            plan = self.plan()
        except art.StockArtworkError as error:
            if str(error) != 'Incremental artwork files are incomplete':
                raise
            self.fail('The first cover was refused after a valid empty native export')
        self.assertIsNotNone(plan.rendered_artwork, 'The first curated cover was omitted')
        self.assertTrue(plan.rendered_artwork.incremental)
        self.assertEqual({row.relative_path.name for row in plan.rendered_artwork.ithmb_files
            if not row.before_exists}, {'F1028_1.ithmb', 'F1029_1.ithmb'})
        stock_ipod.commit_stock_ipod_sync(plan)
        _raw, slots, files = art.read_stock_artwork_slots(self.folder)
        self.assertEqual(set(files), {'F1028_1.ithmb', 'F1029_1.ithmb'})
        tracks = get_ipod_tracks(read_ipod(self.f.ipod))
        self.assertEqual(sum(int(row.get('artworkCount') or 0) for row in tracks), 2)
        self.assertEqual(len(slots), 2)
        for slot in slots.values():
            for fid, offset in slot.offsets:
                image = self.f.stock_art_cache.prepare(self.cache.image_path('old')).payload(fid)
                raw = (self.folder / slot.filename(fid)).read_bytes()
                self.assertEqual(raw[offset:offset + image.size], image.path.read_bytes())
        before = {path: (path.read_bytes(), path.stat().st_ino) for path in self.folder.iterdir()}
        self.assertFalse(self.plan().requires_commit)
        self.assertEqual({path: (path.read_bytes(), path.stat().st_ino) for path in self.folder.iterdir()}, before)

"""Generated modern MHIT fallback identities through real stock transactions.

No private device capture, physical mount, account or source library is used.
Artwork, catalogs and source sentinels are generated beneath TemporaryDirectory.
"""
from contextlib import contextmanager
from dataclasses import replace
import builtins
import hashlib
import os
from pathlib import Path
import struct
import unittest
from unittest import mock

from PIL import Image
from clickwheel.ipod import get_ipod_tracks, read_ipod
from clickwheel.ipod.itunesdb_writer import PlaylistInfo

from soundbox import stock_ipod
from soundbox.stock_artwork import (
    CLASSIC_55_PROFILE, CLASSIC_PROFILE, PROFILE, StockArtworkCache, StockArtworkError,
    _records, read_stock_artwork_slots, render_incremental_stock_artwork, render_stock_artwork,
)
from soundbox.ipod_export_witness import build_export_witness
from soundbox.library import Playlist
from soundbox.stock_ipod_capture import capture_stock_ipod_native
from soundbox.stock_ipod_info import read_stock_ipod_snapshot
from soundbox.stock_ipod_native_preserve import _datasets, _list, _rebuilt_dataset
from soundbox.stock_ipod_observation import linked_artwork_matches, observe_linked_catalog
from soundbox.stock_ipod_shadow import StockIpodShadow, StockIpodShadowStore
from soundbox.stock_ipod_signing import (
    StockSigningContext, sign_stock_database, verified_stock_signing_context,
)
from soundbox.sync import DeviceSession
from tests.test_stock_artwork_classic import native_artwork
from tests import test_stock_ipod_catalog as catalog_fixtures
from tests import test_stock_ipod as full_fixtures


class StockArtworkFallback(unittest.TestCase):
    def setUp(self):
        self.fixture = catalog_fixtures.StockCatalogTests('test_name_count_recognizes_and_track_links_ignore_playlist_order')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.target = self.fixture.target
        self.artwork = self.target / 'iPod_Control/Artwork'
        self.database = self.target / 'iPod_Control/iTunes/iTunesDB'
        self.profile = PROFILE
        self.database_kind = 'video25'
        self.usb_family = 'iPod Video'
        self.guid = ''
        self.sources = {}
        self.fixture.source.mkdir()
        for local in ('alpha', 'beta', 'other'):
            path = self.fixture.source / (local + '.wav')
            path.write_bytes(b'Generated retained source sentinel: ' + local.encode())
            self.sources[path] = path.read_bytes()

    def seed(self, *, fallback=102, raw_size=None, alias=False):
        f = self.fixture
        f.stock_art = StockArtworkCache(f.base / ('fallback-cache-' + self.profile), profile=self.profile)
        prepared = {info.dbid: f.stock_art.prepare(f.images[local])
            for info, local in zip(f.infos, ('alpha', 'beta', 'other'), strict=True)}
        rendered = render_stock_artwork(f.infos, prepared, cache=f.stock_art, existing_artwork_dir=self.artwork)
        self.artwork.mkdir(parents=True, exist_ok=True)
        (self.artwork / 'ArtworkDB').write_bytes(native_artwork(rendered.artwork_db))
        for item in rendered.ithmb_files:
            (self.target / item.relative_path).write_bytes(b''.join(part.path.read_bytes() for part in item.segments))
        if alias:
            f.infos[2].mhii_link = f.infos[1].mhii_link
            f.infos[2].artwork_count = f.infos[1].artwork_count
            f.infos[2].artwork_size = f.infos[1].artwork_size
        f.write_catalog()
        self.original_image = next(slot for slot in read_stock_artwork_slots(self.artwork)[1].values()
                                   if slot.song_id == fallback)
        raw = bytearray(self.database.read_bytes())
        offset, header = stock_ipod._track_header_offsets(raw)[fallback]
        self.assertEqual(header, 624)
        self.assertEqual(struct.unpack_from('<H', raw, offset + 0x7C)[0], 1)
        struct.pack_into('<I', raw, offset + 0x160, 0)
        if raw_size is not None:
            struct.pack_into('<I', raw, offset + 0x80, raw_size)
        self.publish_database(raw)
        self.snapshot = self.read_snapshot()
        self.raw_before = self.track_rows()[fallback]
        self.pixel_before = {path.name: path.read_bytes() for path in self.artwork.glob('*.ithmb')}

    def read_snapshot(self):
        return read_stock_ipod_snapshot(self.target, filesystem='fat32', usb_family=self.usb_family,
            firewire_guid=self.guid, volume_uuid='generated-fallback-volume',
            native_capture=capture_stock_ipod_native(self.target, include_artwork=True))

    def track_rows(self):
        return {int(row['dbid']): row for row in get_ipod_tracks(read_ipod(self.target))}

    def publish_database(self, raw):
        raw = bytearray(raw)
        if self.database_kind != 'video25':
            struct.pack_into('<I', raw, 0x10, 117)
        if self.database_kind == 'classic117':
            self.guid = '0011223344556677'
            self.usb_family = 'iPod Classic'
            self.signing = StockSigningContext(bytes.fromhex(self.guid), bytes(range(16)), bytes(range(12)))
            raw = sign_stock_database(bytes(raw), self.signing)
        self.database.write_bytes(raw)

    def plan(self, **options):
        f = self.fixture
        options.setdefault('update_metadata', True)
        return stock_ipod.plan_stock_ipod_catalog_update(f.library, [f.playlist], self.target,
            snapshot=self.snapshot, model_number='', filesystem='fat32', usb_family=self.usb_family,
            firewire_guid=self.guid, art_cache=f.art, stock_art_cache=f.stock_art, **options)

    def child_case(self, *, profile=PROFILE, database_kind='video25'):
        case = type(self)('test_unrelated_catalog_cover_commit_keeps_raw_zero_survivor_image_and_pixels')
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.profile = profile
        case.database_kind = database_kind
        return case

    def device_bytes(self):
        return {str(path.relative_to(self.target)): path.read_bytes()
            for path in self.target.rglob('*') if path.is_file()}

    def pixel_epochs(self):
        return {path.name: (path.stat().st_ino, path.stat().st_size,
                           path.stat().st_mtime_ns, path.stat().st_ctime_ns)
            for path in self.artwork.glob('*.ithmb')}

    @contextmanager
    def no_retained_payload_io(self, *, pixels=False):
        retained = list(self.sources)
        media = self.target / 'iPod_Control/Music'
        if media.exists():
            retained.extend(path for path in media.rglob('*') if path.is_file())
        if pixels:
            retained.extend(self.artwork.glob('*.ithmb'))
        forbidden = {(path.stat().st_dev, path.stat().st_ino) for path in retained}

        def check(path, *, dir_fd=None):
            if isinstance(path, int):
                info = os.fstat(path)
                if (info.st_dev, info.st_ino) in forbidden:
                    raise AssertionError('Retained payload descriptor IO')
                return
            value = Path(os.fsdecode(path))
            if (value.is_relative_to(self.fixture.source)
                    or value.is_relative_to(self.target / 'iPod_Control/Music')
                    or pixels and value.suffix == '.ithmb'):
                raise AssertionError('Retained payload IO: ' + str(value))
            # dir_fd publication uses basenames. Identity checks catch those
            # opens and path aliases before any retained descriptor is opened.
            try:
                info = os.stat(path, dir_fd=dir_fd)
            except FileNotFoundError:
                return
            if (info.st_dev, info.st_ino) in forbidden:
                raise AssertionError('Retained payload identity IO: ' + str(value))
        opened, path_open, os_open = builtins.open, Path.open, os.open
        def regular(path, *args, **kwargs):
            check(path)
            return opened(path, *args, **kwargs)
        def pathlib_open(path, *args, **kwargs):
            check(path)
            return path_open(path, *args, **kwargs)
        def descriptor(path, *args, **kwargs):
            check(path, dir_fd=kwargs.get('dir_fd'))
            return os_open(path, *args, **kwargs)
        with mock.patch.object(builtins, 'open', regular), mock.patch.object(Path, 'open', pathlib_open), \
                mock.patch.object(os, 'open', descriptor), \
                mock.patch.object(stock_ipod, 'acquire_source', side_effect=AssertionError('Retained audio acquisition')):
            yield

    def change_alpha(self):
        Image.new('RGB', (240, 240), 'yellow').save(self.fixture.images['alpha'])

    def assert_survivor(self, dbid=102):
        current = self.track_rows()[dbid]
        for field in ('dbid', 'mhiiLink', 'artworkCount', 'artworkSize'):
            self.assertEqual(current[field], self.raw_before[field], field)
        self.assert_image()

    def assert_image(self):
        slots = read_stock_artwork_slots(self.artwork)[1]
        self.assertIn(self.original_image.image_id, slots)
        self.assertEqual(slots[self.original_image.image_id].raw, self.original_image.raw)
        self.assertEqual(slots[self.original_image.image_id].offsets, self.original_image.offsets)
        for name, raw in self.pixel_before.items():
            self.assertEqual((self.artwork / name).read_bytes()[:len(raw)], raw)
        self.assertEqual({path: path.read_bytes() for path in self.sources}, self.sources)

    def assert_format(self):
        raw = self.database.read_bytes()
        self.assertEqual(struct.unpack_from('<I', raw, 0x10)[0],
                         25 if self.database_kind == 'video25' else 117)
        self.assertEqual(struct.unpack_from('<H', raw, 0x30)[0], int(self.database_kind == 'classic117'))
        if self.database_kind == 'classic117':
            self.assertEqual(verified_stock_signing_context(raw, self.guid), self.signing)

    def patch_track(self, dbid, *, link=None, count=None, size=None):
        raw = bytearray(self.database.read_bytes())
        offset, _header = stock_ipod._track_header_offsets(raw)[dbid]
        for value, fmt, relative in ((link, '<I', 0x160), (count, '<H', 0x7C), (size, '<I', 0x80)):
            if value is not None:
                struct.pack_into(fmt, raw, offset + relative, value)
        self.publish_database(raw)
        self.snapshot = self.read_snapshot()

    def delete_layout(self):
        f = self.fixture
        f.infos = [stock_ipod._existing_track_info(row) for row in self.track_rows().values()]
        f.playlists = [PlaylistInfo('Remove selected', [101], playlist_id=901),
            PlaylistInfo('Keep survivor', [102], playlist_id=902),
            PlaylistInfo('Foreign control', [103], playlist_id=903)]
        f.write_catalog()
        self.publish_database(self.database.read_bytes())
        self.snapshot = self.read_snapshot()

    def delete_plan(self, selected=(901,), **options):
        return stock_ipod.plan_stock_ipod_playlist_delete(self.target, selected, model_number='',
            filesystem='fat32', usb_family=self.usb_family, firewire_guid=self.guid, **options)

    def witness(self, selected=None):
        f = self.fixture
        playlists = selected or [f.playlist]
        art = (self.artwork / 'ArtworkDB').read_bytes()
        result = build_export_witness(f.library, playlists, [playlist.name for playlist in playlists],
            device_key=self.snapshot.identity_key, rendered=self.database.read_bytes(),
            artwork_sha256=hashlib.sha256(art).hexdigest(),
            track_dbids={'alpha': 101, 'beta': 102, 'other': 103},
            artwork_keys={101: 'alpha-art', 102: 'beta-art', 103: 'other-art'})
        self.assertIsNotNone(result.witness, result.warning)
        return result.witness

    def test_unrelated_catalog_cover_commit_keeps_raw_zero_survivor_image_and_pixels(self):
        self.seed(raw_size=0)
        self.change_alpha()
        with mock.patch.object(stock_ipod, 'acquire_source', side_effect=AssertionError('Retained audio acquisition')):
            plan = self.plan()
            self.assertTrue(plan.rendered_artwork.incremental)
            stock_ipod.commit_stock_ipod_sync(plan)
        self.assert_survivor()

    def test_payload_traps_cover_dirfd_names_and_allow_catalog_metadata(self):
        self.seed(raw_size=0)
        sources = os.open(self.fixture.source, os.O_RDONLY | os.O_DIRECTORY)
        artwork = os.open(self.artwork, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with self.no_retained_payload_io(pixels=True):
                with self.assertRaises(AssertionError):
                    os.open('beta.wav', os.O_RDONLY, dir_fd=sources)
                with self.assertRaises(AssertionError):
                    os.open('F1028_1.ithmb', os.O_RDONLY, dir_fd=artwork)
                descriptor = os.open('ArtworkDB', os.O_RDONLY, dir_fd=artwork)
                os.close(descriptor)
                self.assertEqual((self.artwork / 'ArtworkDB').read_bytes()[:4], b'mhfd')
        finally:
            os.close(sources)
            os.close(artwork)

    def test_missing_local_survivor_cover_is_preserved_for_all_signed_pixel_profiles(self):
        for profile, kind in ((PROFILE, 'video25'), (PROFILE, 'video117'),
                              (CLASSIC_PROFILE, 'classic117'), (CLASSIC_55_PROFILE, 'classic117')):
            with self.subTest(profile=profile, database=kind):
                case = self.child_case(profile=profile, database_kind=kind)
                case.seed(raw_size=0xffffffff if kind == 'video117' else 1)
                case.fixture.art.image_path.side_effect = lambda local, c=case: c.fixture.images.get(local) if local != 'beta' else None
                case.change_alpha()
                with case.no_retained_payload_io():
                    plan = case.plan()
                    stock_ipod.commit_stock_ipod_sync(plan)
                case.assert_survivor()
                case.assert_format()

    def test_unchanged_fallback_is_a_true_catalog_noop_without_pixel_io(self):
        from soundbox.stock_artwork_links import prepare_native_artwork_references
        self.seed(raw_size=0)
        before = self.device_bytes()
        captured = capture_stock_ipod_native(self.target, include_artwork=True)
        slots = read_stock_artwork_slots(self.artwork)[1]
        references = prepare_native_artwork_references(captured.database, captured.artwork_database, slots)
        infos = [stock_ipod._existing_track_info(row) for row in self.track_rows().values()]
        self.fixture.art.image_path.return_value = None
        self.fixture.art.image_path.side_effect = None
        with self.no_retained_payload_io(pixels=True):
            rendered = render_incremental_stock_artwork(infos, {}, existing_artwork_dir=self.artwork,
                native_references=references)
            self.assertEqual(rendered.artwork_db, captured.artwork_database)
            self.assertEqual(rendered.range_writes, ())
            self.assertEqual(rendered.linked_tracks, 3)
            plan = self.plan(update_metadata=False)
            self.assertFalse(plan.requires_commit)
            # The desktop's no-op branch returns without invoking commit.
        self.assertEqual(self.device_bytes(), before)
        self.assert_survivor()

    def test_selected_fallback_replacement_splits_shared_alias_and_keeps_original_owner(self):
        self.seed(alias=True, raw_size=0)
        alias_before = self.track_rows()[103]
        Image.new('RGB', (240, 240), 'yellow').save(self.fixture.images['beta'])
        with self.no_retained_payload_io():
            plan = self.plan()
            stock_ipod.commit_stock_ipod_sync(plan)
        rows = self.track_rows()
        self.assertGreater(rows[102]['mhiiLink'], 0)
        self.assertNotEqual(rows[102]['mhiiLink'], self.original_image.image_id)
        for key in ('mhiiLink', 'artworkCount', 'artworkSize'):
            self.assertEqual(rows[103][key], alias_before[key], key)
        self.assert_image()

    def test_delete_unrelated_playlist_preserves_fallback_without_pixel_or_audio_io(self):
        for profile in (PROFILE, CLASSIC_PROFILE, CLASSIC_55_PROFILE):
            with self.subTest(profile=profile):
                case = self.child_case(profile=profile,
                    database_kind='video25' if profile == PROFILE else 'classic117')
                case.seed(raw_size=0)
                case.delete_layout()
                epochs = case.pixel_epochs()
                with case.no_retained_payload_io(pixels=True):
                    plan = case.delete_plan()
                    self.assertIsNotNone(plan.rendered_artwork)
                    self.assertFalse(plan.rendered_artwork.range_writes)
                    result = stock_ipod.commit_stock_ipod_playlist_delete(plan)
                self.assertFalse(result.cleanup_failures)
                self.assertNotIn(101, case.track_rows())
                self.assertEqual(case.pixel_epochs(), epochs)
                case.assert_survivor()
                case.assert_format()

    def test_deleting_fallback_owner_preserves_shared_explicit_alias_and_mhii_owner(self):
        self.seed(alias=True, raw_size=0)
        self.delete_layout()
        alias_before = self.track_rows()[103]
        epochs = self.pixel_epochs()
        with self.no_retained_payload_io(pixels=True):
            plan = self.delete_plan((902,))
            result = stock_ipod.commit_stock_ipod_playlist_delete(plan)
        self.assertFalse(result.cleanup_failures)
        self.assertNotIn(102, self.track_rows())
        for field in ('mhiiLink', 'artworkCount', 'artworkSize'):
            self.assertEqual(self.track_rows()[103][field], alias_before[field], field)
        self.assertEqual(self.pixel_epochs(), epochs)
        self.assert_image()

    def test_zero_count_lookalike_stays_unarted_without_blocking_other_cover(self):
        self.seed(raw_size=0)
        self.patch_track(102, count=0)
        self.fixture.art.image_path.side_effect = lambda local: self.fixture.images.get(local) if local != 'beta' else None
        self.change_alpha()
        with self.no_retained_payload_io():
            stock_ipod.commit_stock_ipod_sync(self.plan())
        rows = self.track_rows()
        self.assertEqual((rows[102]['mhiiLink'], rows[102]['artworkCount'], rows[102]['artworkSize']), (0, 0, 0))
        self.assertGreater(rows[101]['mhiiLink'], 0)
        self.assertEqual({path: path.read_bytes() for path in self.sources}, self.sources)

    def test_ambiguous_missing_and_unmeasured_fallbacks_refuse_before_target_mutation(self):
        for defect in ('ambiguous-song-owner', 'missing-song-owner', 'duplicate-dbid',
                       'missing-format', 'count-two', 'dangling-explicit'):
            with self.subTest(defect=defect):
                case = self.child_case()
                case.seed(raw_size=0)
                case.change_alpha()
                if defect in ('ambiguous-song-owner', 'missing-song-owner'):
                    path = case.artwork / 'ArtworkDB'
                    data = bytearray(path.read_bytes())
                    another = (next(raw for raw in _records(data)[1].values()
                                    if struct.unpack_from('<Q', raw, 20)[0] != 102)
                               if defect == 'ambiguous-song-owner' else case.original_image.raw)
                    struct.pack_into('<Q', data, data.find(another) + 20,
                                     102 if defect == 'ambiguous-song-owner' else 999)
                    path.write_bytes(data)
                    case.snapshot = case.read_snapshot()
                elif defect == 'duplicate-dbid':
                    from soundbox.stock_artwork_links import NativeArtworkLinkError, prepare_native_artwork_references
                    raw = bytearray(case.database.read_bytes())
                    offset, _header = stock_ipod._track_header_offsets(raw)[102]
                    struct.pack_into('<Q', raw, offset + 0x70, 101)
                    slots = read_stock_artwork_slots(case.artwork)[1]
                    with self.assertRaises(NativeArtworkLinkError):
                        prepare_native_artwork_references(bytes(raw), (case.artwork / 'ArtworkDB').read_bytes(), slots)
                    case.database.write_bytes(raw)
                    case.snapshot = case.read_snapshot()
                elif defect == 'missing-format':
                    next(case.artwork.glob('*.ithmb')).unlink()
                elif defect == 'count-two':
                    case.patch_track(102, count=2)
                else:
                    case.patch_track(102, link=999999)
                before = case.device_bytes()
                with self.assertRaises((stock_ipod.StockIpodError, StockArtworkError, ValueError)):
                    case.plan()
                self.assertEqual(case.device_bytes(), before)

    def test_short_original_header_cannot_gain_fallback_from_new_renderer_header(self):
        self.seed(raw_size=0)
        data = self.database.read_bytes()
        root, datasets = _datasets(data)
        _list_header, rows = _list(datasets[1])
        replacement = []
        for row in rows:
            if struct.unpack_from('<Q', row, 0x70)[0] != 102:
                replacement.append(row)
                continue
            header = struct.unpack_from('<I', row, 4)[0]
            short = bytearray(row[:0x104] + row[header:])
            struct.pack_into('<II', short, 4, 0x104, len(short))
            replacement.append(bytes(short))
        datasets[1] = _rebuilt_dataset(datasets[1], datasets[1], replacement)
        result = bytearray(root + b''.join(datasets.values()))
        struct.pack_into('<I', result, 8, len(result))
        self.publish_database(result)
        self.snapshot = self.read_snapshot()
        self.change_alpha()
        before = self.device_bytes()
        with self.assertRaises((stock_ipod.StockIpodError, StockArtworkError, ValueError)):
            self.plan()
        self.assertEqual(self.device_bytes(), before)

    def test_renderer_requires_actual_catalog_provenance_for_art_bearing_zero_link(self):
        self.seed(raw_size=0)
        infos = [stock_ipod._existing_track_info(row) for row in self.track_rows().values()]
        prepared = {101: self.fixture.stock_art.prepare(self.fixture.images['alpha'])}
        before = self.device_bytes()
        with self.assertRaises((StockArtworkError, ValueError)):
            render_incremental_stock_artwork(infos, prepared, existing_artwork_dir=self.artwork)
        self.assertEqual(self.device_bytes(), before)

    def test_renderer_refuses_changed_raw_cells_or_artwork_against_captured_context(self):
        from soundbox.stock_artwork_links import prepare_native_artwork_references
        self.seed(raw_size=0)
        captured = capture_stock_ipod_native(self.target, include_artwork=True)
        slots = read_stock_artwork_slots(self.artwork)[1]
        references = prepare_native_artwork_references(captured.database, captured.artwork_database, slots)
        infos = [stock_ipod._existing_track_info(row) for row in self.track_rows().values()]
        survivor = next(row for row in infos if row.dbid == 102)
        survivor.artwork_size = 1
        before = self.device_bytes()
        with self.assertRaises(StockArtworkError):
            render_incremental_stock_artwork(infos, {}, existing_artwork_dir=self.artwork,
                native_references=references)
        self.assertEqual(self.device_bytes(), before)
        survivor.artwork_size = 0
        path = self.artwork / 'ArtworkDB'
        changed = bytearray(path.read_bytes())
        changed[80] ^= 1  # Opaque root byte; the graph still parses identically.
        path.write_bytes(changed)
        before = self.device_bytes()
        with self.assertRaises(StockArtworkError):
            render_incremental_stock_artwork(infos, {}, existing_artwork_dir=self.artwork,
                native_references=references)
        self.assertEqual(self.device_bytes(), before)

    def test_catalog_or_pixel_layout_change_after_planning_refuses_before_commit(self):
        for changed in ('catalog', 'pixel-layout'):
            with self.subTest(changed=changed):
                case = self.child_case()
                case.seed(raw_size=0)
                case.change_alpha()
                plan = case.plan()
                if changed == 'catalog':
                    raw = bytearray(case.database.read_bytes())
                    raw[-1] ^= 1
                    case.database.write_bytes(raw)
                else:
                    path = next(case.artwork.glob('*.ithmb'))
                    path.write_bytes(path.read_bytes() + bytes(20000 if '1028' in path.name else 80000))
                before = case.device_bytes()
                with case.no_retained_payload_io(pixels=True), self.assertRaises(stock_ipod.StockIpodError):
                    stock_ipod.commit_stock_ipod_sync(plan)
                self.assertEqual(case.device_bytes(), before)

    def test_database_publication_failure_restores_fallback_catalog_and_retained_pixels(self):
        self.seed(raw_size=0)
        self.change_alpha()
        plan = self.plan()
        database_before = self.database.read_bytes()
        art_before = (self.artwork / 'ArtworkDB').read_bytes()
        database_path = self.database.resolve()
        foreign = self.artwork / 'foreign-note.bin'
        foreign.write_bytes(b'Unowned survivor')
        write = DeviceSession.atomic_write
        refused = []

        def fail_database(session, path, data):
            if Path(path) == database_path and data != database_before:
                refused.append(True)
                raise OSError('Generated final catalog publication failure')
            return write(session, path, data)

        with self.no_retained_payload_io(), mock.patch.object(DeviceSession, 'atomic_write', fail_database):
            with self.assertRaises((stock_ipod.StockIpodError, OSError)):
                stock_ipod.commit_stock_ipod_sync(plan)
        self.assertEqual(refused, [True])
        self.assertEqual(self.database.read_bytes(), database_before)
        self.assertEqual((self.artwork / 'ArtworkDB').read_bytes(), art_before)
        self.assertEqual(foreign.read_bytes(), b'Unowned survivor')
        # Incremental failure may leave unreferenced appended pixels; every
        # original referenced pixel and original catalog must remain exact.
        self.assert_survivor()

    def test_full_sync_then_managed_prune_keeps_only_fallback_survivor_and_source_audio(self):
        f = full_fixtures.StockIpodSync()
        f.setUp()
        self.addCleanup(f.doCleanups)
        old_cover = f.base / 'old-red.jpg'
        new_cover = f.base / 'new-blue.jpg'
        Image.new('RGB', (240, 240), 'red').save(old_cover)
        Image.new('RGB', (240, 240), 'blue').save(new_cover)
        f.art_cache.paths = {'old': old_cover, 'new': new_cover}
        source_before = {path: path.read_bytes() for path in (f.existing_source, f.new_source)}
        snapshot = read_stock_ipod_snapshot(f.ipod, filesystem='fat32', usb_family='iPod Video',
            volume_uuid='generated-full-fallback', native_capture=capture_stock_ipod_native(f.ipod, include_artwork=True))
        store = StockIpodShadowStore(f.base / 'full-fallback-shadow')
        options = dict(model_number='', filesystem='fat32', usb_family='iPod Video',
            art_cache=f.art_cache, stock_art_cache=f.stock_art_cache,
            identity_key=snapshot.identity_key, shadow_store=store)
        initial = stock_ipod.plan_stock_ipod_sync(f.library, [f.playlist], f.ipod, **options)
        stock_ipod.commit_stock_ipod_sync(initial)
        database = f.ipod / 'iPod_Control/iTunes/iTunesDB'
        artwork = f.ipod / 'iPod_Control/Artwork'
        before_slot = next(slot for slot in read_stock_artwork_slots(artwork)[1].values() if slot.song_id == 101)
        raw = bytearray(database.read_bytes())
        offset, header = stock_ipod._track_header_offsets(raw)[101]
        self.assertEqual(header, 624)
        struct.pack_into('<I', raw, offset + 0x160, 0)
        struct.pack_into('<I', raw, offset + 0x80, 0)
        database.write_bytes(raw)
        Image.new('RGB', (240, 240), 'yellow').save(new_cover)
        f.art_cache.paths = {'new': new_cover}
        update = stock_ipod.plan_stock_ipod_sync(f.library, [f.playlist], f.ipod, **options)
        self.assertEqual(update.copies, ())
        stock_ipod.commit_stock_ipod_sync(update)
        f.playlist.keys = ['old']
        # Only this fixture's actually committed new copies grant managed
        # removal scope. The pre-existing Keep Me media stays device-owned.
        managed = tuple((item.dbid, str(item.relative_path), item.sha256) for item in initial.copies)
        prune = stock_ipod.plan_stock_ipod_sync(f.library, [f.playlist], f.ipod,
            managed_track_rows_before=managed, **options)
        self.assertTrue(prune.media_deletes)
        epochs = {path.name: (path.stat().st_ino, path.stat().st_size, path.stat().st_mtime_ns, path.stat().st_ctime_ns)
                  for path in artwork.glob('*.ithmb')}
        stock_ipod.commit_stock_ipod_sync(prune)
        current = get_ipod_tracks(read_ipod(f.ipod))
        self.assertEqual([row['dbid'] for row in current], [101])
        self.assertEqual((current[0]['mhiiLink'], current[0]['artworkCount'], current[0]['artworkSize']), (0, 1, 0))
        slots = read_stock_artwork_slots(artwork)[1]
        self.assertEqual(set(slots), {before_slot.image_id})
        self.assertEqual(slots[before_slot.image_id].raw, before_slot.raw)
        self.assertEqual({path.name: (path.stat().st_ino, path.stat().st_size, path.stat().st_mtime_ns, path.stat().st_ctime_ns)
                          for path in artwork.glob('*.ithmb')}, epochs)
        self.assertEqual({path: path.read_bytes() for path in source_before}, source_before)

    def test_observer_uses_fallback_identity_and_not_raw_zero_or_equal_pixels(self):
        from soundbox.stock_artwork_links import NativeArtworkLinkError
        self.seed(raw_size=0)
        witness = self.witness([replace(self.fixture.playlist, keys=['beta', 'alpha'])])
        captured = capture_stock_ipod_native(self.target, include_artwork=True)
        shadow = StockIpodShadow(self.snapshot.identity_key, '', '', 1, 'generated',
            captured.database_sha256, captured.artwork_database_sha256, {}, {}, {'102': dict(
                image_id=self.original_image.image_id, source_size=self.original_image.source_size,
                offsets={str(key): value for key, value in self.original_image.offsets})}, {})
        observed = observe_linked_catalog(witness, captured, witness.source, witness.device_key)
        self.assertTrue(linked_artwork_matches(observed, shadow, captured))
        self.assertEqual(self.track_rows()[102]['mhiiLink'], 0)
        data = bytearray(captured.artwork_database)
        struct.pack_into('<Q', data, data.find(self.original_image.raw) + 20, 999)
        changed = replace(captured, artwork_database=bytes(data),
            artwork_database_sha256=hashlib.sha256(data).hexdigest())
        with self.assertRaises(NativeArtworkLinkError):
            observe_linked_catalog(witness, changed, witness.source, witness.device_key)

    def test_delete_commit_renews_actual_fallback_shadow_without_losing_cover_baseline(self):
        self.seed(raw_size=0)
        self.delete_layout()
        selections = [Playlist('Remove selected', [], ['alpha'], pid='remove'),
            Playlist('Keep survivor', [], ['beta'], pid='keep'),
            Playlist('Foreign control', [], ['other'], pid='foreign')]
        witness = self.witness(selections)
        captured = capture_stock_ipod_native(self.target, include_artwork=True)
        slots = read_stock_artwork_slots(self.artwork)[1]
        raw = self.track_rows()
        sources = {str(self.fixture.source / (local + '.wav')): dict(dbid=dbid, track_id=local,
            size=raw[dbid]['size'], source_size=len(self.sources[self.fixture.source / (local + '.wav')]),
            mtime_ns=0, device_path=raw[dbid]['location'].lstrip(':').replace(':', '/'))
            for local, dbid in (('alpha', 101), ('beta', 102), ('other', 103))}
        artwork = {str(slot.song_id): dict(image_id=slot.image_id, source_size=slot.source_size,
            cache_key='original-' + str(slot.song_id), offsets={str(key): value for key, value in slot.offsets})
            for slot in slots.values()}
        ithmb = {path.name: dict(size=path.stat().st_size, mtime_ns=path.stat().st_mtime_ns)
                 for path in self.artwork.glob('*.ithmb')}
        store = StockIpodShadowStore(self.fixture.base / 'fallback-shadow')
        store.committed(identity_key=witness.device_key, model='', serial_number='',
            database_sha256=captured.database_sha256, artwork_database_sha256=captured.artwork_database_sha256,
            ithmb=ithmb, sources=sources, artwork=artwork,
            playlists={binding.key: {} for binding in witness.bindings})
        with self.no_retained_payload_io(pixels=True):
            plan = self.delete_plan(catalog_witness=witness, identity_key=witness.device_key, shadow_store=store)
            result = stock_ipod.commit_stock_ipod_playlist_delete(plan)
        self.assertTrue(result.shadow_updated, result.shadow_warning)
        current = store.load(witness.device_key)
        self.assertIsNotNone(current)
        self.assertIn('102', current.artwork)
        self.assertEqual(current.artwork['102']['image_id'], self.original_image.image_id)
        self.assertEqual(current.artwork['102']['cache_key'], artwork['102']['cache_key'])
        self.assertEqual(current.artwork['102']['offsets'], artwork['102']['offsets'])
        self.assert_survivor()


if __name__ == '__main__':
    unittest.main()

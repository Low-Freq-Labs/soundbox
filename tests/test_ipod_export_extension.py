"""Prepared native successors reuse admitted media, with ordinary fresh CAS."""
import io
import json
import unittest
from unittest import mock

from clickwheel.ipod import parse_itunesdb
from soundbox import stock_ipod, dual_ipod
from soundbox.library import Playlist
from soundbox.native_export_extension import (extend_stock_export, bind_stock_successor,
    extend_dual_export, bind_dual_successor)
from tests import test_stock_ipod as stock_fixtures, test_dual_ipod as dual_fixtures


class StockExportExtension(unittest.TestCase):
    def setUp(self):
        self.f = f = stock_fixtures.StockIpodSync()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.shadow = stock_fixtures.StockIpodShadowStore(f.base / 'successor-shadow')
        self.base = stock_ipod.plan_stock_ipod_sync(f.library, [f.playlist], f.ipod,
            model_number='MA446', filesystem='fat32', usb_family='iPod Video',
            art_cache=f.art_cache, stock_art_cache=f.stock_art_cache,
            identity_key='extension-fixture', shadow_store=self.shadow)
        self.extra = f.sources / 'extra.wav'
        stock_fixtures._wave(self.extra, 1950, 550)
        f.library.tracks_by_id['extra'] = stock_fixtures.Track('extra', 'Extra', 'Artist', self.extra.as_uri())
        f.art_cache.paths['extra'] = f.art_cache.paths['new']
        self.second = Playlist('Second', ['Source Folder'], ['new', 'extra', 'extra'], pid='second')

    def extend(self):
        f = self.f
        original_acquire = stock_ipod.acquire_source
        observed = []
        def acquire(contract, *args, **kwargs):
            observed.append(contract.canonical)
            self.assertEqual(contract.canonical, self.extra.resolve())
            return original_acquire(contract, *args, **kwargs)
        with mock.patch.object(stock_ipod, 'capture_stock_ipod_native', side_effect=AssertionError('native rescan')), \
                mock.patch.object(stock_ipod, 'acquire_source', side_effect=acquire), \
                mock.patch.object(stock_ipod, '_capture_full_artwork_before', side_effect=AssertionError('pixel rescan')):
            successor = extend_stock_export(self.base, f.library, [self.second], art_cache=f.art_cache,
                                           stock_art_cache=f.stock_art_cache)
        self.assertEqual(len(observed), 1)
        return successor

    def test_prepared_before_B_copies_only_delta_and_keeps_leaf_names_and_occurrences(self):
        f = self.f
        successor = self.extend()
        self.assertEqual(len(successor.copies), 1)
        self.assertEqual(successor.playlist_names, (f.playlist.name, 'Second'))
        with self.assertRaisesRegex(stock_ipod.StockIpodError, 'Bind'):
            stock_ipod.commit_stock_ipod_sync(successor)
        result = stock_ipod.commit_stock_ipod_sync(self.base)
        successor = bind_stock_successor(successor, result)
        done = stock_ipod.commit_stock_ipod_sync(successor)
        self.assertEqual(done.copied_tracks, 1)
        parsed = parse_itunesdb(io.BytesIO((f.ipod / successor.database_relative_path).read_bytes()))
        rows = {row['Title']: row for row in parsed['mhlp']}
        self.assertEqual(len(rows[f.playlist.name]['items']), 2)
        self.assertEqual(len(rows['Second']['items']), 3)
        self.assertEqual(rows['Second']['items'][1]['trackID'], rows['Second']['items'][2]['trackID'])
        self.assertEqual(self.second.folder_path, ['Source Folder'])

    def test_identical_addition_does_no_planning_or_target_reads(self):
        with mock.patch.object(stock_ipod, 'plan_stock_ipod_sync', side_effect=AssertionError('full replan')):
            self.assertIsNone(extend_stock_export(self.base, self.f.library, [self.f.playlist]))

    def test_successor_stale_predecessor_refuses_and_preserves_external_catalog(self):
        successor = self.extend()
        result = stock_ipod.commit_stock_ipod_sync(self.base)
        successor = bind_stock_successor(successor, result)
        path = self.f.ipod / successor.database_relative_path
        external = path.read_bytes() + b'foreign'
        path.write_bytes(external)
        with self.assertRaises(stock_ipod.StockIpodError):
            stock_ipod.commit_stock_ipod_sync(successor)
        self.assertEqual(path.read_bytes(), external)
        self.assertFalse((self.f.ipod / successor.copies[0].relative_path).exists())

    def test_retained_source_identity_cannot_silently_retarget_an_existing_local_id(self):
        f = self.f
        f.library.tracks_by_id['new'].location_uri = self.extra.as_uri()
        with self.assertRaisesRegex(stock_ipod.StockIpodError, 'identity changed'):
            extend_stock_export(self.base, f.library, [self.second])

    def test_same_file_alias_reuses_exact_native_row_without_audio_or_pixel_reads(self):
        from dataclasses import replace
        f = self.f
        original = f.library.tracks_by_id['new']
        f.library.tracks_by_id['alias'] = replace(original, track_id='alias')
        f.art_cache.paths['alias'] = f.art_cache.paths['new']
        alias = Playlist('Alias Set', [], ['alias', 'new'], pid='aliases')
        with mock.patch.object(stock_ipod, 'acquire_source', side_effect=AssertionError('old audio reacquired')):
            successor = extend_stock_export(self.base, f.library, [alias], art_cache=f.art_cache,
                                           stock_art_cache=f.stock_art_cache)
        self.assertFalse(successor.copies)
        result = stock_ipod.commit_stock_ipod_sync(self.base)
        successor = bind_stock_successor(successor, result)
        stock_ipod.commit_stock_ipod_sync(successor)
        native = parse_itunesdb(io.BytesIO((f.ipod / successor.database_relative_path).read_bytes()))
        row = next(row for row in native['mhlp'] if row.get('Title') == 'Alias Set')
        self.assertEqual(len(row['items']), 2)
        self.assertEqual(row['items'][0]['trackID'], row['items'][1]['trackID'])

    def test_same_catalog_result_from_another_plan_cannot_bind_virtual_predecessor(self):
        from dataclasses import replace
        successor = self.extend()
        result = stock_ipod.commit_stock_ipod_sync(self.base)
        with self.assertRaisesRegex(stock_ipod.StockIpodError, 'predecessor'):
            bind_stock_successor(successor, replace(result, committed_plan=replace(self.base)))


class DualExportExtension(unittest.TestCase):
    def setUp(self):
        self.f = f = dual_fixtures.DualIpodSyncTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.base = f._plan()
        source = f.sources / 'extra24.wav'
        dual_fixtures._wave(source, 1323, 500, width=3)
        f.library.tracks_by_id['extra'] = stock_fixtures.Track('extra', 'Extra', 'Artist', source.as_uri())
        self.second = Playlist('Second', ['Source Folder'], ['safe', 'unsafe', 'extra', 'extra'], pid='second')

    def extend(self):
        f = self.f
        original = f.media_cache.plan_from_committed
        with mock.patch.object(dual_ipod, '_read_existing_manifest', side_effect=AssertionError('manifest rescan')), \
                mock.patch.object(dual_ipod, '_read_historical_playlist_identities', side_effect=AssertionError('playlist rescan')), \
                mock.patch.object(stock_ipod, 'capture_stock_ipod_native', side_effect=AssertionError('native rescan')), \
                mock.patch.object(f.media_cache, 'plan_from_committed', wraps=original) as media:
            successor = extend_dual_export(self.base, f.library, [self.second], art_cache=f.art_cache,
                stock_art_cache=f.stock_art_cache, rockbox_art_cache=f.rockbox_art_cache)
        self.assertEqual(media.call_count, 1)
        self.assertEqual(media.call_args.args[0].name, 'extra24.wav')
        return successor

    def test_successor_rejects_identical_playlist_substitution(self):
        successor = self.extend()
        result = dual_ipod.commit_dual_ipod_sync(self.base)
        leaf = self.base.target / self.base.playlists[0].relative_path
        saved = leaf.rename(leaf.with_suffix('.saved'))
        leaf.write_bytes(saved.read_bytes())
        replacement = leaf.stat()
        before = (self.base.target / '.soundbox/manifest.json').read_bytes()
        bound = bind_dual_successor(successor, result)
        with self.assertRaisesRegex(dual_ipod.DualIpodError, 'playlist changed'):
            dual_ipod.commit_dual_ipod_sync(bound)
        self.assertEqual(leaf.stat().st_ino, replacement.st_ino)
        self.assertEqual(leaf.stat().st_mtime_ns, replacement.st_mtime_ns)
        self.assertEqual(leaf.read_bytes(), saved.read_bytes())
        self.assertEqual((self.base.target / '.soundbox/manifest.json').read_bytes(), before)

    def test_composite_successor_has_union_and_only_new_media_work(self):
        f = self.f
        successor = self.extend()
        self.assertEqual(len(successor.media_copies), 1)
        self.assertFalse(successor.stock.copies)
        before = (f.ipod / '.soundbox/manifest.json')
        with self.assertRaisesRegex(dual_ipod.DualIpodError, 'Bind'):
            dual_ipod.commit_dual_ipod_sync(successor)
        self.assertFalse(before.exists())
        result = dual_ipod.commit_dual_ipod_sync(self.base)
        successor = bind_dual_successor(successor, result)
        completed = dual_ipod.commit_dual_ipod_sync(successor)
        self.assertEqual(completed.copied_media, 1)
        manifest = json.loads(before.read_bytes())
        self.assertEqual(manifest['playlist_order'], list(manifest['playlists']))
        self.assertEqual(manifest['playlists']['second']['name'], 'Second')
        self.assertEqual(manifest['playlists']['second']['tracks'], ['safe', 'unsafe', 'extra', 'extra'])
        self.assertEqual(successor.stock.playlist_names[-1], '2. Second')
        lines = [line for line in (f.ipod / successor.playlists[-1].relative_path).read_text().splitlines()
                 if line and not line.startswith('#')]
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[-2], lines[-1])

    def test_verified_timestamp_refresh_binds_only_the_exact_prepared_successor(self):
        import os
        from dataclasses import replace
        successor = self.extend()
        source = self.f.safe
        stat = source.stat()
        os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        result = dual_ipod.commit_dual_ipod_sync(self.base)
        self.assertNotEqual(result.manifest_sha256, successor.manifest_sha256_before)
        for wrong in (replace(result, cancelled=True), replace(result, manifest_sha256='0' * 64),
                      replace(result, source_refresh=None),
                      replace(result, stock=replace(result.stock, committed_plan=self.base.stock))):
            with self.assertRaises(dual_ipod.DualIpodError):
                bind_dual_successor(successor, wrong)
        bound = bind_dual_successor(successor, result)
        self.assertEqual(bound.manifest_sha256_before, result.manifest_sha256)
        self.assertEqual(bound.manifest_payload_before, (self.f.ipod / '.soundbox/manifest.json').read_bytes())
        dual_ipod.commit_dual_ipod_sync(bound)
        rows = json.loads((self.f.ipod / '.soundbox/manifest.json').read_bytes())['files']
        row = next(row for row in rows.values() if row['source'] == str(source.resolve()))
        self.assertEqual(row['source_mtime_ns'], source.stat().st_mtime_ns)

    def test_composite_predecessor_receipt_cannot_bind_a_partial_or_foreign_generation(self):
        from dataclasses import replace
        successor = self.extend()
        result = dual_ipod.commit_dual_ipod_sync(self.base)
        with self.assertRaises(dual_ipod.DualIpodError):
            bind_dual_successor(successor, replace(result, cancelled=True))
        with self.assertRaises(dual_ipod.DualIpodError):
            bind_dual_successor(successor, replace(result, manifest_sha256='0' * 64))


class RetainedPlaylistOrder(unittest.TestCase):
    @staticmethod
    def native_rows(target):
        from clickwheel.ipod import get_ipod_tracks, read_ipod
        native = read_ipod(target)
        ids = {row['trackID']: row['dbid'] for row in get_ipod_tracks(native)}
        return [(row['playlistID'], row['Title'],
                 tuple(ids[item['trackID']] for item in row.get('items', ())))
                for row in native['mhlp'] if not row.get('isMaster')]

    def test_stock_reload_and_two_additions_keep_native_order_not_sorted_source_keys(self):
        f = stock_fixtures.StockIpodSync()
        f.setUp()
        self.addCleanup(f.doCleanups)
        shadow = stock_fixtures.StockIpodShadowStore(f.base / 'ordered-shadow')
        original = [Playlist('First', [], ['old', 'new', 'old'], pid='z-first'),
                    Playlist('Fixed middle', [], ['new'], pid='m-middle'),
                    Playlist('Last', [], ['new', 'old'], pid='a-last')]
        f.library.playlists = list(original)
        def plan(rows):
            return stock_ipod.plan_stock_ipod_sync(f.library, rows, f.ipod,
                model_number='MA446', filesystem='fat32', usb_family='iPod Video',
                art_cache=f.art_cache, stock_art_cache=f.stock_art_cache,
                identity_key='ordered-fixture', shadow_store=shadow)
        stock_ipod.commit_stock_ipod_sync(plan(original))
        before = self.native_rows(f.ipod)
        self.assertEqual(list(shadow.load('ordered-fixture').playlists),
                         ['a-last', 'm-middle', 'z-first'])
        noop = plan(original)
        self.assertFalse(noop.requires_commit)
        self.assertEqual(noop.extension_playlist_order, ('z-first', 'm-middle', 'a-last'))
        first = Playlist('Added A', [], ['old', 'new', 'old'])
        second = Playlist('Added B', [], ['new', 'old', 'new'])
        f.library.playlists = [*original, first, second]
        base = plan([first])
        self.assertEqual(base.extension_playlist_order,
                         ('z-first', 'm-middle', 'a-last', 'cust:Added A'))
        with mock.patch.object(stock_ipod, 'capture_stock_ipod_native', side_effect=AssertionError('device rescan')), \
                mock.patch.object(stock_ipod, 'acquire_source', side_effect=AssertionError('old audio reacquired')):
            successor = extend_stock_export(base, f.library, [second], art_cache=f.art_cache,
                                            stock_art_cache=f.stock_art_cache)
        self.assertEqual(successor.playlist_names,
                         ('First', 'Fixed middle', 'Last', 'Added A', 'Added B'))
        self.assertFalse(successor.copies)
        self.assertFalse(successor.rewrites)
        result = stock_ipod.commit_stock_ipod_sync(base)
        commit = bind_stock_successor(successor, result)
        stock_ipod.commit_stock_ipod_sync(commit)
        actual = self.native_rows(f.ipod)
        self.assertEqual(actual[:len(before)], before)
        self.assertEqual([row[1] for row in actual[-2:]], ['Added A', 'Added B'])
        self.assertEqual(actual[-2][2], before[1][2])
        self.assertEqual(actual[-1][2], (before[2][2][0], before[1][2][0], before[2][2][0]))

    def test_dual_reload_and_two_additions_keep_manifest_native_names_and_occurrences(self):
        from soundbox import manifest
        f = dual_fixtures.DualIpodSyncTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        original = [Playlist('First', [], ['safe', 'unsafe', 'safe'], pid='z-first'),
                    Playlist('Fixed middle', [], ['unsafe', 'safe'], pid='m-middle'),
                    Playlist('Last', [], ['safe'], pid='a-last')]
        f.library.playlists = list(original)
        dual_ipod.commit_dual_ipod_sync(f._plan(original))
        before = self.native_rows(f.ipod)
        prior = manifest.load_composite(f.ipod)
        self.assertEqual(list(f.stock_shadow_store.load('fixture-device').playlists),
                         ['a-last', 'm-middle', 'z-first'])
        first = Playlist('Added A', [], ['safe', 'unsafe', 'safe'])
        second = Playlist('Added B', [], ['unsafe', 'safe', 'unsafe'])
        f.library.playlists = [*original, first, second]
        base = f._plan([first], audit_existing=False)
        self.assertEqual(base.stock.extension_playlist_order,
                         ('z-first', 'm-middle', 'a-last', 'cust:Added A'))
        with mock.patch.object(stock_ipod, 'capture_stock_ipod_native', side_effect=AssertionError('device rescan')), \
                mock.patch.object(dual_ipod, '_read_existing_manifest', side_effect=AssertionError('manifest rescan')), \
                mock.patch.object(stock_ipod, 'acquire_source', side_effect=AssertionError('old audio reacquired')):
            successor = extend_dual_export(base, f.library, [second], art_cache=f.art_cache,
                stock_art_cache=f.stock_art_cache, rockbox_art_cache=f.rockbox_art_cache)
        wanted = ['z-first', 'm-middle', 'a-last', 'cust:Added A', 'cust:Added B']
        predicted = json.loads(successor.manifest_payload)
        self.assertEqual(predicted['playlist_order'], wanted)
        for key, row in prior['playlists'].items():
            self.assertEqual(predicted['playlists'][key], row)
        self.assertFalse(successor.stock.copies)
        self.assertFalse(successor.media_copies)
        result = dual_ipod.commit_dual_ipod_sync(base)
        dual_ipod.commit_dual_ipod_sync(bind_dual_successor(successor, result))
        landed = manifest.load_composite(f.ipod)
        self.assertEqual(landed['playlist_order'], wanted)
        actual = self.native_rows(f.ipod)
        self.assertEqual(actual[:len(before)], before)
        self.assertEqual([row[1] for row in actual[-2:]], ['4. Added A', '5. Added B'])
        for playlist in (first, second):
            row = landed['playlists'][manifest.playlist_key(playlist)]
            self.assertEqual(row['tracks'], playlist.keys)
        for path, row in landed['files'].items():
            if row.get('kind') == 'playlist' and row['source'].startswith('cust:Added'):
                lines = [line for line in (f.ipod / path.lstrip('/')).read_text().splitlines()
                         if line and not line.startswith('#')]
                self.assertEqual(len(lines), 3)
                self.assertEqual(lines[0], lines[2])

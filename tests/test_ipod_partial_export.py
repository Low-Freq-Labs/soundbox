"""Generated native publication after explicit user cancellation; no live IO."""
from threading import Event
import io
import json
import struct
import unittest

from clickwheel.ipod import get_ipod_tracks, parse_itunesdb
from soundbox import stock_ipod
from soundbox.operation_control import OperationCancelled, operation_scope
from tests import test_stock_ipod as fixtures


class StockPartialExport(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.StockIpodSync()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        third = f.sources / 'third.wav'
        fixtures._wave(third, 1323, 300)
        f.library.tracks_by_id['third'] = fixtures.Track('third', 'Third', 'Fixture Artist', third.as_uri(), total_time=1)
        f.playlist.keys.append('third')
        self.shadow = fixtures.StockIpodShadowStore(f.base / 'partial-shadow')

    def plan(self):
        f = self.fixture
        return stock_ipod.plan_stock_ipod_sync(f.library, [f.playlist], f.ipod,
            model_number='MA446', filesystem='fat32', usb_family='iPod Video',
            art_cache=f.art_cache, stock_art_cache=f.stock_art_cache,
            identity_key='partial-fixture', shadow_store=self.shadow)

    def test_stock_parent_lookup_eio_after_first_copy_suspends_publication(self):
        import errno
        import os
        from pathlib import Path
        from unittest import mock
        from soundbox.sync import DeviceSession

        plan = self.plan()
        first, second = plan.copies[:2]
        parent = (plan.target / second.relative_path).parent
        database = plan.target / plan.database_relative_path
        before = database.read_bytes()
        completed = []
        faults = []
        later = []
        write = DeviceSession.atomic_write

        def intercept(original):
            def inspect(path, *args, **kwargs):
                if completed and not faults and isinstance(path, (str, Path)) and Path(path) == parent:
                    faults.append(path)
                    raise OSError(errno.EIO, 'parent observation unavailable')
                return original(path, *args, **kwargs)
            return inspect

        def save(session, path, data, **kwargs):
            if session.target == plan.target and faults:
                later.append(path)
            return write(session, path, data, **kwargs)

        with (mock.patch.object(os, 'stat', intercept(os.stat)),
              mock.patch.object(os, 'lstat', intercept(os.lstat)),
              mock.patch.object(DeviceSession, 'atomic_write', save),
              self.assertRaises(stock_ipod.InterruptedStockCopy) as caught):
            stock_ipod.commit_stock_ipod_sync(plan, completed.append)
        self.assertEqual(len(faults), 1)
        self.assertEqual(completed, [first.relative_path])
        self.assertEqual(later, [])
        self.assertEqual(stock_ipod._sha256(plan.target / first.relative_path), first.sha256)
        self.assertFalse((plan.target / second.relative_path).exists())
        self.assertEqual(database.read_bytes(), before)
        journal = caught.exception.recovery_directory / 'plan.json'
        self.assertEqual(json.loads(journal.read_bytes())['transaction_state'], 'executing')

    def test_stock_copy_custody_eio_preserves_verified_media(self):
        self._assert_interrupted('custody')

    def test_stock_cancel_plan_eio_preserves_verified_media(self):
        self._assert_interrupted('plan.json')

    def test_stock_cancel_receipt_eio_preserves_verified_media(self):
        self._assert_interrupted('partial-export.json')

    def test_stock_cancel_seal_ack_eio_preserves_verified_media(self):
        self._assert_interrupted('plan.json', occurrence=2)

    def _assert_interrupted(self, fault, occurrence=1):
        import errno
        from pathlib import Path
        from unittest import mock
        from soundbox import stock_delete
        from soundbox.sync import DeviceSession

        plan = self.plan()
        self.assertFalse(plan.rewrites)
        first, second = plan.copies[:2]
        media = plan.target / first.relative_path
        database = plan.target / plan.database_relative_path
        before = database.read_bytes()
        cancel = Event()
        attempts = []
        later = []
        capture = stock_delete.capture
        retire = stock_delete.retire
        write = DeviceSession.atomic_write

        def observe(kind):
            if len(attempts) == occurrence:
                later.append(kind)
            elif kind == fault:
                attempts.append(kind)
                if len(attempts) == occurrence:
                    raise OSError(errno.EIO, 'stock destination unavailable')

        def inspect(session, relative, **kwargs):
            if session.target == plan.target and relative == first.relative_path and media.exists():
                if not attempts:
                    observe('custody')
            return capture(session, relative, **kwargs)

        def save(session, path, data, **kwargs):
            if session.target == plan.target and (cancel.is_set() or attempts):
                observe(Path(path).name)
            return write(session, path, data, **kwargs)

        def remove(session, item, claim, **kwargs):
            if session.target == plan.target:
                observe('retire')
            return retire(session, item, claim, **kwargs)

        with (operation_scope(cancel), mock.patch.object(stock_delete, 'capture', inspect),
              mock.patch.object(stock_delete, 'retire', remove),
              mock.patch.object(DeviceSession, 'atomic_write', save),
              self.assertRaises(stock_ipod.InterruptedStockCopy) as caught):
            stock_ipod.commit_stock_ipod_sync(plan, lambda _path: cancel.set(),
                should_finalize_partial=cancel.is_set)
        self.assertEqual(attempts, [fault] * occurrence)
        self.assertEqual(later, [])
        self.assertTrue(caught.exception.device_write_interrupted)
        self.assertEqual(stock_ipod._sha256(media), first.sha256)
        self.assertFalse((plan.target / second.relative_path).exists())
        self.assertEqual(database.read_bytes(), before)
        journal = caught.exception.recovery_directory / 'plan.json'
        self.assertEqual(json.loads(journal.read_bytes())['transaction_state'], 'executing')

    def test_cancel_after_one_completed_copy_keeps_usable_subset_and_full_intention(self):
        f = self.fixture
        plan = self.plan()
        self.assertGreater(len(plan.copies), 1)
        event = Event()
        def completed(_path):
            event.set()
        with operation_scope(event):
            result = stock_ipod.commit_stock_ipod_sync(plan, completed,
                should_finalize_partial=event.is_set)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.saved_tracks, 2)
        self.assertEqual(result.intended_tracks, 3)
        parsed = parse_itunesdb(io.BytesIO((f.ipod / plan.database_relative_path).read_bytes()))
        rows = get_ipod_tracks(parsed)
        by_id = {row['trackID']: row for row in rows}
        playlist = next(row for row in parsed['mhlp'] if row.get('Title') == f.playlist.name)
        self.assertEqual(len(playlist['items']), 2)
        member = by_id[playlist['items'][0]['trackID']]
        location = member['location'].lstrip(':').replace(':', '/')
        self.assertTrue((f.ipod / location).is_file())
        receipt = json.loads((result.recovery_directory / 'partial-export.json').read_bytes())
        self.assertEqual(receipt['version'], 1)
        self.assertEqual(len(receipt['intended_dbids']), 3)
        self.assertEqual(f.playlist.keys, ['old', 'new', 'third'])
        from soundbox.stock_ipod_native_preserve import _datasets, _list, _mhods
        raw_database = (f.ipod / plan.database_relative_path).read_bytes()
        _, datasets = _datasets(raw_database)
        master = next(row for row in _list(datasets[2])[1] if row[0x14])
        indexes = [child for child in _mhods(master)[0] if struct.unpack_from('<I', child, 12)[0] == 52]
        self.assertTrue(indexes)
        for index in indexes:
            count = struct.unpack_from('<I', index, 28)[0]
            self.assertEqual(count, len(rows))
            values = struct.unpack_from('<' + 'I' * count, index, 72)
            self.assertEqual(sorted(values), list(range(len(rows))))
        cold_store = fixtures.StockIpodShadowStore(f.base / 'partial-shadow')
        status = stock_ipod.inspect_stock_ipod_sync_status(f.library, f.ipod,
            identity_key='partial-fixture', model_number='MA446', serial_number='', shadow_store=cold_store)
        self.assertNotEqual(status.state, 'up_to_date')
        retry = self.plan()
        stock_ipod.commit_stock_ipod_sync(retry)
        parsed = parse_itunesdb(io.BytesIO((f.ipod / retry.database_relative_path).read_bytes()))
        playlist = next(row for row in parsed['mhlp'] if row.get('Title') == f.playlist.name)
        self.assertEqual(len(playlist['items']), 3)
        self.assertFalse((result.recovery_directory / 'partial-export.json').exists())
        renewed = cold_store.load('partial-fixture')
        self.assertFalse(any(row.get('partial_export_receipts') for row in renewed.playlists.values()))

    def test_ordinary_cancellation_still_restores_previous_catalog(self):
        f = self.fixture
        plan = self.plan()
        before = (f.ipod / plan.database_relative_path).read_bytes()
        event = Event()
        with operation_scope(event):
            with self.assertRaises(OperationCancelled):
                stock_ipod.commit_stock_ipod_sync(plan, lambda _path: event.set())
        self.assertEqual((f.ipod / plan.database_relative_path).read_bytes(), before)

    def test_zero_usable_cancel_keeps_previous_catalog(self):
        f = self.fixture
        plan = self.plan()
        before = (f.ipod / plan.database_relative_path).read_bytes()
        event = Event(); event.set()
        with operation_scope(event):
            with self.assertRaises(OperationCancelled):
                stock_ipod.commit_stock_ipod_sync(plan, should_finalize_partial=event.is_set)
        self.assertEqual((f.ipod / plan.database_relative_path).read_bytes(), before)

    def test_mid_file_cancel_never_indexes_unverified_file(self):
        f = self.fixture
        plan = self.plan()
        event = Event()
        current = 0
        def progress(stage, done, _total, _name):
            nonlocal current
            if stage == 'iPod song':
                current = done
            if stage == 'iPod song work' and current == 2 and done:
                event.set()
        with operation_scope(event, progress):
            result = stock_ipod.commit_stock_ipod_sync(plan, should_finalize_partial=event.is_set)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.copied_tracks, 1)
        missing = plan.copies[1].relative_path
        self.assertFalse((f.ipod / missing).exists())
        parsed = parse_itunesdb(io.BytesIO((f.ipod / plan.database_relative_path).read_bytes()))
        for row in get_ipod_tracks(parsed):
            self.assertNotEqual(row['location'].lstrip(':').replace(':', '/'), missing.as_posix())


    def test_partial_reallocation_retains_removed_native_song_and_its_cover(self):
        f = self.fixture
        image = f.base / 'third-cover.jpg'
        fixtures.Image.new('RGB', (300, 300), (200, 40, 20)).save(image)
        f.art_cache.paths['third'] = image
        first = self.plan()
        stock_ipod.commit_stock_ipod_sync(first)
        old_shadow = self.shadow.load('partial-fixture')
        self.assertIsNotNone(old_shadow)
        removed_dbid = old_shadow.sources[str((f.sources / 'third.wav').resolve())]['dbid']
        baseline = get_ipod_tracks(parse_itunesdb(io.BytesIO((f.ipod / first.database_relative_path).read_bytes())))
        pending = b'mhdp' + struct.pack('<III', 96, 28, len(baseline)) + bytes(80)
        pending += b''.join(struct.pack('<IIIIIII', 4 if row['dbid'] == removed_dbid else 0,
                                      0, 0, 0, 0, 0, 0) for row in baseline)
        (f.ipod / first.database_relative_path).with_name('Play Counts').write_bytes(pending)
        for identity, value in (('fourth', 400), ('fifth', 500)):
            source = f.sources / (identity + '.wav')
            fixtures._wave(source, 1764 + value, value)
            f.library.tracks_by_id[identity] = fixtures.Track(identity, identity, 'Fixture Artist', source.as_uri())
            f.art_cache.paths[identity] = image
        f.playlist.keys = ['old', 'new', 'fourth', 'fifth']
        plan = stock_ipod.plan_stock_ipod_sync(f.library, [f.playlist], f.ipod,
            model_number='MA446', filesystem='fat32', usb_family='iPod Video',
            art_cache=f.art_cache, stock_art_cache=f.stock_art_cache,
            identity_key='partial-fixture', shadow_store=self.shadow,
            managed_playlist_names_before=first.playlist_names,
            managed_track_rows_before=tuple((row['dbid'], row['device_path'], row['sha256'])
                                             for row in old_shadow.sources.values()))
        self.assertTrue(plan.media_deletes)
        event = Event()
        with operation_scope(event):
            result = stock_ipod.commit_stock_ipod_sync(plan, lambda _path: event.set(),
                should_finalize_partial=event.is_set)
        self.assertTrue(result.cancelled)
        database = (f.ipod / plan.database_relative_path).read_bytes()
        native = get_ipod_tracks(parse_itunesdb(io.BytesIO(database)))
        self.assertIn(removed_dbid, {row['dbid'] for row in native})
        self.assertEqual(next(row for row in native if row['dbid'] == removed_dbid)['playCount'], 4)
        from soundbox.stock_artwork_links import prepare_native_artwork_references
        from soundbox.stock_artwork import parse_stock_artwork_slots
        artwork = (f.ipod / 'iPod_Control/Artwork/ArtworkDB').read_bytes()
        graph = prepare_native_artwork_references(database, artwork, parse_stock_artwork_slots(artwork))
        removed = next(row for row in graph.tracks if row.dbid == removed_dbid)
        self.assertGreater(removed.image_id, 0)
        cold_shadow = fixtures.StockIpodShadowStore(f.base / 'partial-shadow').load('partial-fixture')
        self.assertIn(removed_dbid, {row['dbid'] for row in cold_shadow.sources.values()})



class DualPartialExport(unittest.TestCase):
    def setUp(self):
        from tests import test_dual_ipod as dual_fixtures
        self.fixture = f = dual_fixtures.DualIpodSyncTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        third = f.sources / 'another24.wav'
        dual_fixtures._wave(third, 1323, 300, width=3)
        f.library.tracks_by_id['another'] = fixtures.Track('another', 'Another', 'Fixture', third.as_uri())
        f.playlist.keys = ['safe', 'unsafe', 'another']

    def test_cancel_in_rockbox_phase_publishes_one_coherent_usable_generation(self):
        from soundbox.dual_ipod import commit_dual_ipod_sync
        f = self.fixture
        plan = f._plan()
        self.assertEqual(len(plan.media_copies), 2)
        event = Event()
        def progress(done, _total, _name):
            if done:
                event.set()
        with operation_scope(event):
            result = commit_dual_ipod_sync(plan, progress, should_finalize_partial=event.is_set)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.saved_tracks, 1)
        self.assertEqual(result.intended_tracks, 3)
        manifest = json.loads((f.ipod / '.soundbox/manifest.json').read_bytes())
        key = next(iter(manifest['playlists']))
        self.assertEqual(manifest['playlists'][key]['tracks'], ['unsafe'])
        paths = [path for path, row in manifest['files'].items()
                 if row['kind'] in {'shared-stock-media', 'rockbox-media'}]
        self.assertEqual(len(paths), 1)
        for path in paths:
            self.assertTrue((f.ipod / path.lstrip('/')).is_file())
        m3u = next(path for path, row in manifest['files'].items() if row['kind'] == 'playlist')
        actual = [line for line in (f.ipod / m3u.lstrip('/')).read_text().splitlines()
                  if line and not line.startswith('#')]
        self.assertEqual(set(actual), set(paths))
        self.assertEqual(f.playlist.keys, ['safe', 'unsafe', 'another'])
        previous = f.stock_shadow_store.load('fixture-device')
        pending = {reference['directory'] for row in previous.playlists.values()
                   for reference in row.get('partial_export_receipts', ())}
        self.assertTrue(pending)
        retry = f._plan(reconcile=True)
        completed = commit_dual_ipod_sync(retry)
        self.assertFalse(completed.cancelled)
        self.assertFalse(completed.cleanup_failures)
        for directory in pending:
            self.assertFalse((f.ipod / directory / 'partial-export.json').exists())

    def test_cancel_in_native_phase_keeps_both_firmware_subsets(self):
        from soundbox.dual_ipod import commit_dual_ipod_sync
        f = self.fixture
        extra = f.sources / 'more-safe.wav'
        fixtures._wave(extra, 1764, 400)
        f.library.tracks_by_id['more-safe'] = fixtures.Track('more-safe', 'More Safe', 'Fixture', extra.as_uri())
        f.playlist.keys.append('more-safe')
        plan = f._plan()
        self.assertGreaterEqual(len(plan.stock.copies) + len(plan.stock.rewrites), 2)
        event = Event()
        def progress(_done, _total, name):
            if 'iPod_Control' in name:
                event.set()
        with operation_scope(event):
            result = commit_dual_ipod_sync(plan, progress, should_finalize_partial=event.is_set)
        self.assertTrue(result.cancelled)
        manifest = json.loads((f.ipod / '.soundbox/manifest.json').read_bytes())
        audio = {path for path, row in manifest['files'].items()
                 if row['kind'] in {'shared-stock-media', 'rockbox-media'}}
        self.assertEqual(len(audio), 3)
        native = parse_itunesdb(io.BytesIO((f.ipod / plan.stock.database_relative_path).read_bytes()))
        native_rows = get_ipod_tracks(native)
        native_playlist = next(row for row in native['mhlp'] if row.get('Title') == plan.stock.playlist_names[0])
        self.assertEqual(len(native_playlist['items']), 1)
        for row in native_rows:
            self.assertTrue((f.ipod / row['location'].lstrip(':').replace(':', '/')).is_file())
        self.assertEqual(f.playlist.keys, ['safe', 'unsafe', 'another', 'more-safe'])

    def test_partial_composite_manifest_failure_rolls_back_exact_native_generation(self):
        from soundbox.dual_ipod import commit_dual_ipod_sync
        from soundbox.sync import DeviceSession
        from unittest import mock
        f = self.fixture
        extra = f.sources / 'more-safe.wav'
        fixtures._wave(extra, 1764, 400)
        f.library.tracks_by_id['more-safe'] = fixtures.Track('more-safe', 'More Safe', 'Fixture', extra.as_uri())
        f.playlist.keys.append('more-safe')
        plan = f._plan()
        database = f.ipod / plan.stock.database_relative_path
        before = database.read_bytes()
        event = Event()
        def progress(_done, _total, name):
            if 'iPod_Control' in name:
                event.set()
        write = DeviceSession.atomic_write
        def fail_manifest(session, path, data, **kwargs):
            if session.guard(path) == plan.target / '.soundbox/manifest.json':
                raise OSError('generated partial manifest failure')
            return write(session, path, data, **kwargs)
        with operation_scope(event), mock.patch.object(DeviceSession, 'atomic_write', fail_manifest):
            with self.assertRaisesRegex(OSError, 'generated partial manifest failure'):
                commit_dual_ipod_sync(plan, progress, should_finalize_partial=event.is_set)
        self.assertEqual(database.read_bytes(), before)
        self.assertFalse((f.ipod / '.soundbox/manifest.json').exists())

    def test_new_rockbox_duration_uses_captured_metadata_without_noop_backfill(self):
        from soundbox.dual_ipod import commit_dual_ipod_sync
        f = self.fixture
        f.library.tracks_by_id['unsafe'].total_time = 3723
        first = f._plan()
        manifest = json.loads(first.manifest_payload)
        row = next(row for row in manifest['files'].values()
                   if row.get('kind') == 'rockbox-media' and row.get('source') == str(f.unsafe.resolve()))
        self.assertEqual(row['length_ms'], 3_723_000)
        commit_dual_ipod_sync(first)
        f.library.tracks_by_id['another'].total_time = 999
        unchanged = f._plan(reconcile=True)
        self.assertEqual(unchanged.manifest_payload, first.manifest_payload)
        self.assertFalse(unchanged.requires_commit)



class PartialReceiptProtection(unittest.TestCase):
    def setUp(self):
        from tests.test_transaction_outcome import RecoveryPayloadRetirement
        self.fixture = RecoveryPayloadRetirement()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def seal(self):
        from soundbox.transaction_outcome import write_partial_export_receipt
        f = self.fixture
        return write_partial_export_receipt(f.session, f.directory,
            dict(kind='soundbox-ipod-partial-export', version=1,
                 intended_playlists={'set': {'sig': 'complete', 'tracks': ['a', 'b']}}))

    def test_unknown_receipt_version_never_retires_recovery_payloads(self):
        from soundbox import stock_delete
        f = self.fixture
        self.seal()
        path = f.directory / 'partial-export.json'
        receipt = json.loads((f.root / path).read_bytes())
        receipt['version'] = 2
        f.session.atomic_write(path, json.dumps(receipt).encode())
        plan = json.loads((f.root / f.directory / 'plan.json').read_bytes())
        entity = stock_delete.capture(f.session, path)
        plan['partial_export_receipt']['version'] = 2
        plan['partial_export_receipt']['epoch'] = entity.epoch
        plan['partial_export_receipt']['parent'] = entity.parent_identity
        f.session.atomic_write(f.directory / 'plan.json', json.dumps(plan).encode())
        f.complete()
        with self.assertRaisesRegex(RuntimeError, 'Unknown|Unrecognized'):
            f.evidence.retire(f.session)
        self.assertTrue(all((f.root / item).exists() for item in f.paths))

    def test_same_byte_foreign_receipt_swap_preserves_all_recovery(self):
        f = self.fixture
        self.seal()
        path = f.directory / 'partial-export.json'
        before = (f.root / path).read_bytes()
        f.session.atomic_write(path, before)
        f.complete()
        with self.assertRaisesRegex(RuntimeError, 'replaced'):
            f.evidence.retire(f.session)
        self.assertTrue(all((f.root / item).exists() for item in f.paths))
        self.assertEqual((f.root / path).read_bytes(), before)

    def test_filename_without_bound_receipt_never_grants_retirement(self):
        f = self.fixture
        f.session.atomic_write(f.directory / 'partial-export.json', b'{"kind":"foreign"}')
        f.complete()
        with self.assertRaisesRegex(RuntimeError, 'Unknown'):
            f.evidence.retire(f.session)
        self.assertTrue(all((f.root / item).exists() for item in f.paths))

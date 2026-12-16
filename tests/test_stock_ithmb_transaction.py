"""Generated native commits exercise artwork rollover, ownership and rollback."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest import mock

from PIL import Image
from soundbox import stock_artwork as art, stock_ipod
from soundbox.stock_ipod_shadow import StockIpodShadowStore
from soundbox.sync import DeviceSession
from tests import test_stock_ipod as fixtures


class ArtworkSegmentTransactions(unittest.TestCase):
    def setUp(self):
        self.fixture = f = fixtures.StockIpodSync()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.options = dict(model_number='MA446', filesystem='fat32', usb_family='iPod Video',
            art_cache=f.art_cache, stock_art_cache=f.stock_art_cache,
            identity_key='stock-ipod-v1:segment-test', shadow_store=StockIpodShadowStore(f.base/'shadow'))
        budget = mock.patch.object(art, 'ITHMB_PER_FILE_PERFORMANCE_BUDGET', 80_000)
        budget.start(); self.addCleanup(budget.stop)
        stock_ipod.commit_stock_ipod_sync(self.plan())
        self.folder = f.ipod/'iPod_Control/Artwork'
        self.native = f.ipod/'iPod_Control/iTunes/iTunesDB'
        self.before_native = self.native.read_bytes()
        self.before_art = (self.folder/'ArtworkDB').read_bytes()
        self.old_pixels = (self.folder/'F1029_1.ithmb').read_bytes()
        self.old_inode = (self.folder/'F1029_1.ithmb').stat().st_ino
        image = f.base/'different.png'
        Image.new('RGB',(300,300),(20,210,70)).save(image)
        f.art_cache.paths['new'] = image

    def plan(self):
        f = self.fixture
        return stock_ipod.plan_stock_ipod_sync(f.library,[f.playlist],f.ipod,**self.options)

    def assert_original(self):
        self.assertEqual(self.native.read_bytes(), self.before_native)
        self.assertEqual((self.folder/'ArtworkDB').read_bytes(), self.before_art)
        self.assertEqual((self.folder/'F1029_1.ithmb').read_bytes(), self.old_pixels)
        self.assertEqual((self.folder/'F1029_1.ithmb').stat().st_ino, self.old_inode)

    def test_incremental_rollover_commit_keeps_old_pixels_and_next_export_is_noop(self):
        plan = self.plan()
        self.assertTrue(plan.rendered_artwork.incremental)
        new = [p for p in plan.rendered_artwork.ithmb_files if not p.before_exists]
        self.assertEqual([p.relative_path.name for p in new], ['F1029_2.ithmb'])
        result = stock_ipod.commit_stock_ipod_sync(plan)
        self.assertEqual([p.relative_path.name for p in result.artwork_entities], ['F1029_2.ithmb'])
        self.assertEqual((self.folder/'F1029_1.ithmb').read_bytes(), self.old_pixels)
        self.assertEqual((self.folder/'F1029_1.ithmb').stat().st_ino, self.old_inode)
        _raw,slots,_files = art.read_stock_artwork_slots(self.folder)
        self.assertEqual({p.filename(1029) for p in slots.values()}, {'F1029_1.ithmb','F1029_2.ithmb'})
        self.assertFalse(self.plan().requires_commit)
        self.assertFalse(list(result.recovery_directory.rglob('*.before')))

    def test_late_occupant_even_empty_is_refused_before_any_device_change(self):
        for payload in (b'',b'foreign'):
            with self.subTest(payload=payload):
                plan = self.plan()
                target = self.folder/'F1029_2.ithmb';target.write_bytes(payload)
                before = self.fixture._snapshot(self.fixture.ipod)
                with self.assertRaisesRegex(stock_ipod.StockIpodError,'appeared'):
                    stock_ipod.commit_stock_ipod_sync(plan)
                self.assertEqual(self.fixture._snapshot(self.fixture.ipod),before)
                target.unlink()

    def test_full_baseline_hash_refuses_fifo_replacement_without_blocking(self):
        from soundbox import stock_ithmb_transaction as publication
        target = self.folder/'F1029_1.ithmb'
        previous = target.with_name('retained-pixels')
        original = os.open
        swapped = []
        def open_file(name, flags, *args, **kwargs):
            if name == 'F1029_1.ithmb' and not swapped:
                self.assertEqual(flags & os.O_ACCMODE, os.O_RDONLY)
                self.assertTrue(flags & os.O_NONBLOCK)
                self.assertTrue(flags & os.O_NOFOLLOW)
                target.rename(previous)
                os.mkfifo(target)
                swapped.append(True)
            return original(name, flags, *args, **kwargs)
        session = DeviceSession(self.fixture.ipod, [], create=False)
        try:
            with mock.patch.object(publication.os, 'open', open_file):
                with self.assertRaisesRegex(RuntimeError, 'entity changed before baseline hashing'):
                    stock_ipod._capture_full_artwork_before(session, (1028,1029))
            self.assertEqual(swapped,[True])
            self.assertTrue(target.is_fifo())
            self.assertEqual(previous.read_bytes(),self.old_pixels)
            self.assertEqual(self.native.read_bytes(),self.before_native)
        finally:
            if swapped:
                target.unlink()
                previous.rename(target)

    def test_full_render_rejects_foreign_segment_appearing_before_return(self):
        original = stock_ipod.render_stock_artwork
        target = self.folder/'F1029_2.ithmb'
        foreign = b'foreign segment arriving during rendering'
        before = self.fixture._snapshot(self.fixture.ipod)
        def render(*args, **kwargs):
            result = original(*args, **kwargs)
            self.assertFalse(result.incremental)
            self.assertIn('F1029_2.ithmb', [row.relative_path.name for row in result.ithmb_files])
            target.write_bytes(foreign)
            return result
        options = {**self.options, 'shadow_store':None}
        with mock.patch.object(stock_ipod, 'render_stock_artwork', render):
            with self.assertRaisesRegex(stock_ipod.StockIpodError, 'changed during rendering'):
                f=self.fixture
                stock_ipod.plan_stock_ipod_sync(f.library,[f.playlist],f.ipod,**options)
        self.assertEqual(target.read_bytes(), foreign)
        target.unlink()
        self.assertEqual(self.fixture._snapshot(self.fixture.ipod), before)

    def test_database_failure_retires_owned_segment_after_catalog_rollback(self):
        plan = self.plan(); original = DeviceSession.atomic_write; failed = False
        def write(session,destination,data):
            nonlocal failed
            if Path(destination).name=='iTunesDB' and data==plan.rendered_database and not failed:
                failed=True;raise OSError('injected catalog failure')
            return original(session,destination,data)
        with mock.patch.object(DeviceSession,'atomic_write',write):
            with self.assertRaisesRegex(OSError,'injected catalog failure'):
                stock_ipod.commit_stock_ipod_sync(plan)
        self.assertTrue(failed);self.assert_original()
        self.assertFalse((self.folder/'F1029_2.ithmb').exists())
        stock_ipod.commit_stock_ipod_sync(self.plan())
        self.assertTrue((self.folder/'F1029_2.ithmb').exists())

    def test_outer_dual_rollback_removes_only_owned_new_segment(self):
        plan = replace(self.plan(),dual_boot=True,defer_cleanup=True)
        result = stock_ipod.commit_stock_ipod_sync(plan)
        self.assertTrue((self.folder/'F1029_2.ithmb').is_file())
        stock_ipod.rollback_committed_stock_ipod_sync(plan,result)
        self.assert_original()
        self.assertFalse((self.folder/'F1029_2.ithmb').exists())

    def test_foreign_replacement_survives_rollback_and_requires_recovery(self):
        plan = replace(self.plan(),dual_boot=True,defer_cleanup=True)
        result = stock_ipod.commit_stock_ipod_sync(plan)
        committed_native = self.native.read_bytes()
        committed_artwork = (self.folder/'ArtworkDB').read_bytes()
        target=self.folder/'F1029_2.ithmb';target.unlink();target.write_bytes(b'foreign art')
        with self.assertRaisesRegex(RuntimeError,'changed') as refusal:
            stock_ipod.rollback_committed_stock_ipod_sync(plan,result)
        self.assertEqual(refusal.exception.recovery_status, 'recovery required')
        self.assertEqual(self.native.read_bytes(), committed_native)
        self.assertEqual((self.folder/'ArtworkDB').read_bytes(), committed_artwork)
        self.assertEqual(target.read_bytes(),b'foreign art')
        self.assertTrue(result.recovery_directory.is_dir())

    def test_cancel_after_new_segment_publication_retires_it_and_keeps_catalogs(self):
        from threading import Event
        from soundbox.operation_control import operation_scope, OperationCancelled
        stop=Event();plan=self.plan();original=DeviceSession.atomic_write
        def write(session,destination,data):
            result=original(session,destination,data)
            if Path(destination).name=='new-artwork-F1029_2.json' and b'"verified"' in data:
                stop.set()
            return result
        with operation_scope(stop), mock.patch.object(DeviceSession,'atomic_write',write):
            with self.assertRaises(OperationCancelled):stock_ipod.commit_stock_ipod_sync(plan)
        self.assertTrue(stop.is_set());self.assert_original()
        self.assertFalse((self.folder/'F1029_2.ithmb').exists())

    def test_second_new_page_failure_retires_partial_journals_and_allows_retry(self):
        from soundbox import stock_ithmb_transaction as publication
        f = self.fixture
        source = f.sources/'third.wav'
        source.write_bytes(f.new_source.read_bytes())
        track = replace(f.library.tracks_by_id['new'], track_id='third', name='Third', location_uri=source.as_uri())
        f.library = replace(f.library, tracks_by_id={**f.library.tracks_by_id, 'third':track})
        f.playlist.keys.append('third')
        image = f.base/'third.png'
        Image.new('RGB', (300,300), (220,80,20)).save(image)
        f.art_cache.paths['third'] = image
        plan = self.plan()
        self.assertEqual([row.relative_path.name for row in plan.rendered_artwork.ithmb_files
                          if not row.before_exists], ['F1029_2.ithmb','F1029_3.ithmb'])
        original = publication.new_file_output
        def output(destination, *args, **kwargs):
            if Path(destination).name == 'F1029_3.ithmb':
                raise OSError('injected second artwork publication failure')
            return original(destination,*args,**kwargs)
        with mock.patch.object(publication,'new_file_output',output):
            with self.assertRaisesRegex(OSError,'injected second artwork'):
                stock_ipod.commit_stock_ipod_sync(plan)
        self.assert_original()
        self.assertFalse((self.folder/'F1029_2.ithmb').exists())
        self.assertFalse((self.folder/'F1029_3.ithmb').exists())
        recovery = f.ipod/'.soundbox/stock-ipod-recovery'
        self.assertFalse(list(recovery.rglob('*.before')))
        self.assertFalse(list(recovery.rglob('new-artwork-*.json')))
        stock_ipod.commit_stock_ipod_sync(self.plan())
        self.assertTrue((self.folder/'F1029_2.ithmb').is_file())
        self.assertTrue((self.folder/'F1029_3.ithmb').is_file())

    def test_interrupted_before_catalog_retains_verified_entity_journal(self):
        class PowerLoss(BaseException):pass
        plan=self.plan();original=DeviceSession.atomic_write
        def write(session,destination,data):
            if Path(destination).name=='ArtworkDB' and data==plan.rendered_artwork.artwork_db:
                raise PowerLoss()
            return original(session,destination,data)
        with mock.patch.object(DeviceSession,'atomic_write',write):
            with self.assertRaises(PowerLoss):stock_ipod.commit_stock_ipod_sync(plan)
        self.assert_original()
        journal=next((self.fixture.ipod/'.soundbox/stock-ipod-recovery').rglob('new-artwork-F1029_2.json'))
        row=json.loads(journal.read_bytes());target=self.folder/'F1029_2.ithmb'
        self.assertEqual(row['state'],'verified');self.assertEqual(row['size'],80_000)
        self.assertEqual(row['sha256'],hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertEqual(row['epoch'][1],target.stat().st_ino)

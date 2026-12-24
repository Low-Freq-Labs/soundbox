"""Generated Classic first exports, with no connected hardware or personal media."""
from dataclasses import replace
from threading import Event
import unittest

from desktop.devices import DeviceFacts
from soundbox import stock_ipod
from soundbox.operation_control import OperationCancelled, operation_scope
from soundbox.stock_first_export import prepare_first_export
from soundbox.stock_ipod_capture import MissingStockDatabase, capture_stock_ipod_native
from soundbox.stock_ipod_info import read_stock_ipod_snapshot
from tests import test_stock_ipod as fixtures


class ClassicFirstExport(unittest.TestCase):
    def setUp(self):
        self.fixture = f = fixtures.StockIpodSync()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.root = f.base.resolve() / 'empty'
        self.control = self.root / 'iPod_Control'
        for name in ('Device', 'iTunes', 'Music/F00', 'Music/F01'):
            (self.control / name).mkdir(parents=True)
        self.guid = '0011223344556677'
        self.facts = DeviceFacts(usb_mode='apple', usb_family='iPod Classic',
            usb_serial=self.guid, firewire_guid=self.guid, writable=True, volume_uuid='test-classic')
        self.options = dict(model_number='', filesystem='hfs+', usb_family='iPod Classic',
                            firewire_guid=self.guid, art_cache=f.art_cache, stock_art_cache=f.stock_art_cache)

    def first(self):
        return prepare_first_export(self.root, self.facts, 'hfs+')

    def plan(self, first):
        f = self.fixture
        return stock_ipod.plan_stock_ipod_sync(f.library, [f.playlist], self.root, first_export=first,
                                               **self.options)

    def snapshot(self, first=None):
        return read_stock_ipod_snapshot(self.root, usb_family='iPod Classic', firewire_guid=self.guid,
            filesystem='hfs+', volume_uuid=self.facts.volume_uuid,
            native_capture=first.native if first else capture_stock_ipod_native(self.root, include_artwork=True))

    def test_blank_reconnect_preserves_proposed_identity_and_never_writes(self):
        before = list(self.root.rglob('*'))
        initial = self.first()
        self.assertEqual(self.snapshot(initial).identity_key, self.snapshot(self.first()).identity_key)
        for changes in (dict(writable=False), dict(usb_mode='rockbox'), dict(identity_conflict=True),
                        dict(volume_uuid='other'), dict(firewire_guid='FFEEDDCCBBAA9988'),
                        dict(usb_family='iPod Video'), dict(usb_serial='')):
            with self.subTest(changes=changes), self.assertRaises(MissingStockDatabase):
                initial.require_hardware(replace(self.facts, **changes), 'hfs+')
        for fs in ('hfs', 'apfs', 'exfat', ''):
            with self.subTest(fs=fs), self.assertRaises(MissingStockDatabase):
                prepare_first_export(self.root, self.facts, fs)
        self.assertEqual(list(self.root.rglob('*')), before)

    def test_foreign_layouts_and_unfinished_recovery_do_not_become_blank(self):
        for name in ('.rockbox', '.soundbox/stock-ipod-recovery', 'iPod_Control/iTunes/Play Counts',
                     'iPod_Control/iTunes/Library.itdb', 'iPod_Control/Artwork/ArtworkDB',
                     'iPod_Control/Music/F00/file.mp3'):
            with self.subTest(name=name):
                path = self.root / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b'protected')
                with self.assertRaises(MissingStockDatabase):
                    self.first()
                self.assertEqual(path.read_bytes(), b'protected')
                path.unlink()
        (self.control / 'Music/F02').symlink_to(self.fixture.sources)
        with self.assertRaises(MissingStockDatabase):
            self.first()

    def test_add_playlist_during_initial_export_keeps_hfs_and_one_library(self):
        from soundbox.library import Playlist
        from soundbox.native_export_extension import extend_stock_export, bind_stock_successor
        f = self.fixture
        first = self.first()
        plan = self.plan(first)
        extra = Playlist('Extra', [], ['new'], pid='extra')
        successor = extend_stock_export(plan, f.library, [extra], art_cache=f.art_cache,
                                        stock_art_cache=f.stock_art_cache)
        self.assertEqual(successor.filesystem, 'hfs+')
        self.assertIsNone(successor.first_export)
        self.assertFalse((self.control / 'iTunes/iTunesDB').exists())
        with self.assertRaisesRegex(stock_ipod.StockIpodError, 'Bind'):
            stock_ipod.commit_stock_ipod_sync(successor)
        result = stock_ipod.commit_stock_ipod_sync(plan)
        bound = bind_stock_successor(successor, result)
        stock_ipod.commit_stock_ipod_sync(bound)
        current = self.snapshot()
        self.assertIn('Extra', [row.title for row in current.playlists])
        self.assertEqual(len(current.tracks), 2)
        self.assertEqual(current.identity_key, self.snapshot(first).identity_key)

    def test_cancel_after_first_song_publishes_only_verified_subset(self):
        plan = self.plan(self.first())
        event = Event()
        with operation_scope(event):
            result = stock_ipod.commit_stock_ipod_sync(plan, lambda _: event.set(),
                                                       should_finalize_partial=event.is_set)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.intended_tracks, 2)
        self.assertEqual(result.saved_tracks, 1)
        snapshot = self.snapshot()
        self.assertTrue(snapshot.stock_format.signature_verified)
        self.assertEqual(len(snapshot.tracks), 1)
        self.assertEqual(len(list((self.control / 'Music').rglob('*.wav'))), 1)
        self.assertTrue((result.recovery_directory / 'partial-export.json').is_file())

    def test_cancel_while_initial_journal_is_written_allows_retry(self):
        first = self.first()
        plan = self.plan(first)
        event = Event()

        def cancel_during_recovery(phase, done, total, label):
            if phase == 'Preparing iPod recovery' and done == 0:
                event.set()

        with operation_scope(event, cancel_during_recovery), self.assertRaises(OperationCancelled) as error:
            stock_ipod.commit_stock_ipod_sync(plan, should_finalize_partial=event.is_set)
        self.assertTrue(event.is_set())
        self.assertEqual(getattr(error.exception, 'recovery_status', None), 'rolled back')
        self.assertEqual(self.snapshot().database_sha256, first.native.database_sha256)
        self.assertFalse(list((self.control / 'Music').rglob('*.wav')))
        self.assertEqual(stock_ipod.commit_stock_ipod_sync(self.plan(None)).copied_tracks, 2)

    def test_non_user_cancel_leaves_verified_empty_library_and_retry_works(self):
        first = self.first()
        plan = self.plan(first)
        event = Event()
        with operation_scope(event), self.assertRaises(OperationCancelled):
            stock_ipod.commit_stock_ipod_sync(plan, lambda _: event.set())
        self.assertEqual(self.snapshot().database_sha256, first.native.database_sha256)
        self.assertFalse(list((self.control / 'Music').rglob('*.wav')))
        self.assertFalse((self.control / 'Artwork/ArtworkDB').exists())
        self.assertEqual(stock_ipod.commit_stock_ipod_sync(self.plan(None)).copied_tracks, 2)
        self.assertEqual(len(self.snapshot().tracks), 2)

    def test_late_artwork_conflict_preserves_the_new_owner(self):
        plan = self.plan(self.first())
        foreign = self.control / 'Artwork/ArtworkDB'
        def install_foreign_catalog(_):
            foreign.parent.mkdir(exist_ok=True)
            if not foreign.exists():
                foreign.write_bytes(b'other owner')
        with self.assertRaises((RuntimeError, OSError)):
            stock_ipod.commit_stock_ipod_sync(plan, install_foreign_catalog)
        self.assertEqual(foreign.read_bytes(), b'other owner')
        self.assertEqual(self.snapshot().tracks, ())

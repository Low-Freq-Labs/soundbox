"""Real paired CDJ catalog ordering on disposable USB targets."""
import json
import unittest
from unittest import mock

from soundbox import cdj_export, cdj_transaction as tx
from soundbox.cdj_usb import DATABASE_FILES, read_library
from soundbox.library import Playlist
from tests import test_cdj_integration as fixtures
from tests import test_cdj_transaction as faults


class CdjPlaylistOrder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.CdjIntegrationTests.setUpClass()

    def setUp(self):
        self.case = case = fixtures.CdjIntegrationTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.target = case.target
        case.extra_track('18')
        self.first = Playlist('First', ['Folder'], ['17', '17', '18'], pid='first')
        self.second = Playlist('Second', ['Folder'], ['18'], pid='second')
        self.other = Playlist('Other', [], ['17'], pid='other')
        self.empty = Playlist('Empty', [], [], pid='empty')
        self.playlists = [self.first, self.second, self.other, self.empty]
        case.lib.playlists = self.playlists
        tx.commit(case.selected(self.playlists))
        self.initial = self.read()
        ids = {row.title: row.id for row in self.initial.playlists}
        self.order = tuple(ids[name] for name in ('Empty', 'Other', 'Folder', 'Second', 'First'))
        self.kw = dict(token=case.token, volume_uuid=case.volume, recovery_root=case.recovery,
                       expected_catalog_files=self.initial.files)

    def read(self):
        return read_library(self.target, self.case.token, check_pair=True)

    def plan(self, **kwargs):
        plan = cdj_export.plan_playlist_reorder(self.target, self.order, **{**self.kw, **kwargs})
        self.addCleanup(plan.close)
        return plan

    def assert_order(self, actual):
        self.assertEqual([row.title for row in actual.playlists if row.parent == '0'],
                         ['Empty', 'Other', 'Folder'])
        self.assertEqual([row.title for row in actual.playlists if row.parent != '0'],
                         ['Second', 'First'])
        self.assertEqual(actual.catalog['divergent_playlists'], [])

    def test_nested_sibling_order_keeps_assets_and_survives_repeat_and_changed_export(self):
        before = json.loads((self.target / tx.MANIFEST).read_bytes())
        def stamps():
            return {path: (s.st_ino, s.st_size, s.st_mtime_ns) for path in before['files']
                    if path not in DATABASE_FILES for s in [(self.target / path).stat()]}
        original = stamps()
        with mock.patch('soundbox.cdj_source.capture_metadata', side_effect=AssertionError('source capture')):
            plan = self.plan()
            self.assertEqual({change.path for change in plan.changes}, {DATABASE_FILES[0], DATABASE_FILES[2]})
            tx.commit(plan)
        current = self.read()
        self.assert_order(current)
        self.assertCountEqual(current.playlists, self.initial.playlists)
        self.assertEqual(current.songs, self.initial.songs)
        self.assertEqual(stamps(), original)
        for key in ('track_inputs', 'selection', 'playlist_hints'):
            self.assertEqual(plan.manifest[key], before[key])
        again = self.plan(expected_catalog_files=current.files)
        self.assertFalse(again.requires_commit)
        with mock.patch('soundbox.cdj_incremental.acquire_source', side_effect=AssertionError('audio read')):
            repeat = self.case.selected(self.playlists)
            self.assertFalse(repeat.requires_commit)
            self.first.keys = ['18', '17']
            update = self.case.selected([self.first])
        tx.commit(update)
        changed = self.read()
        self.assert_order(changed)
        self.assertEqual(len(next(p for p in changed.playlists if p.title == 'First').entries), 2)
        self.assertEqual(stamps(), original)

    def test_invalid_or_stale_tree_cannot_publish(self):
        a, b, folder, c, d = self.order
        for order in ((), (a, b), (a, b, folder, c, c), (a, b, folder, c, '4294967296'),
                      (a, b, folder, True, d), (folder, c, a, b, d), (c, d, folder, a, b)):
            with self.subTest(order=order), self.assertRaises(ValueError):
                cdj_export.plan_playlist_reorder(self.target, order, **self.kw)
        stale = dict(self.initial.files)
        stale[DATABASE_FILES[1]] += b'stale'
        with self.assertRaisesRegex(ValueError, 'changed after playlist selection'):
            self.plan(expected_catalog_files=stale)
        plan = self.plan()
        path = self.target / DATABASE_FILES[1]
        path.write_bytes(path.read_bytes() + b'changed')
        with self.assertRaisesRegex(ValueError, 'changed during preparation'):
            tx.commit(plan)
        self.assertFalse((self.target / tx.JOURNAL).exists())

    def test_crash_and_cancel_restore_exact_pair_and_manifest(self):
        paths = (*DATABASE_FILES, tx.MANIFEST)
        def baseline():
            return {path: (self.target / path).read_bytes() for path in paths}
        before = baseline()
        def crash(*_args):
            raise faults.SimulatedCrash()
        with self.assertRaises(faults.SimulatedCrash):
            tx.commit(self.plan(), on_progress=crash)
        self.assertTrue((self.target / tx.JOURNAL).exists())
        session = tx.CdjSession(self.target, [], token=self.case.token, volume_uuid=self.case.volume)
        tx.recover(session, self.case.recovery)
        self.assertEqual(before, baseline())
        done = []
        with self.assertRaises(tx.OperationCancelled):
            tx.commit(self.plan(), on_progress=lambda *_: done.append(True), should_cancel=lambda: bool(done))
        self.assertTrue(done)
        self.assertEqual(before, baseline())
        self.assertFalse((self.target / tx.JOURNAL).exists())
        tx.commit(self.plan())
        self.assert_order(self.read())

    def test_explicit_ipod_usb_order_never_touches_stock_or_rockbox(self):
        paths = ('iPod_Control/iTunes/iTunesDB', '.rockbox/config.cfg', '.soundbox/manifest.json')
        for path in paths:
            file = self.target / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(path.encode())
        with self.assertRaisesRegex(ValueError, 'explicit iPod USB'):
            self.plan()
        tx.commit(self.plan(target_role='ipod_usb'))
        self.assert_order(self.read())
        for path in paths:
            self.assertEqual((self.target / path).read_bytes(), path.encode())

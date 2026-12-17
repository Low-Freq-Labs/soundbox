"""Production scheduling and payload reuse on isolated device roots."""
from functools import partial
from threading import Barrier
import unittest
from unittest import mock

from soundbox import cdj_transaction, dual_ipod
from soundbox.cdj_usb import DATABASE_FILES, read_library
from soundbox.device_operations import DeviceOperationCoordinator, DeviceSessionIdentity
from soundbox.library import Playlist
from tests import test_cdj_integration as cdj
from tests import test_parallel_device_exports as parallel


class ParallelExportReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cdj.CdjIntegrationTests.setUpClass()

    def test_five_distinct_targets_hold_real_writers_with_default_copy_exclusion(self):
        run = parallel.ParallelActualDeviceExports()
        self.addCleanup(run.doCleanups)
        run.setUp()
        run.coordinator = DeviceOperationCoordinator()
        targets = [run.other]
        for index in range(3):
            path = run.cdj.root / f'USB-{index}'
            path.mkdir()
            targets.append(path)
            run.identities[path] = DeviceSessionIdentity(str(path), path.stat().st_dev)
        for path, identity in run.identities.items():
            run.coordinator.observe(identity)
            run.coordinator.bind_physical(str(path), path.name)
        native = run.dual._plan()
        plans = {path: run.cdj_plan(path, 'generic_usb') for path in targets}
        barrier = Barrier(5)
        run.barriers.append(barrier)
        run.start('dual', run.ipod, 'ipod', partial(dual_ipod.commit_dual_ipod_sync, native), barrier)
        for path, plan in plans.items():
            run.start(path.name, path, 'cdj',
                      lambda progress, plan=plan: cdj_transaction.commit(plan, on_progress=progress), barrier)
        run.await_entered()
        for path in reversed(targets):
            run.assert_eject_blocked()
            self.assertNotIsInstance(run.finish(path.name), BaseException)
            run.assert_cdj_readback(path, {'17', '18'})
        self.assertNotIsInstance(run.finish('dual'), BaseException)
        run.assert_dual_readback()
        run.assert_sources_unchanged()

    def test_same_name_replacement_keeps_shared_and_remaining_media_in_place(self):
        case = cdj.CdjIntegrationTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.extra_track('18')
        case.playlist.keys = ['17', '18']
        sibling = Playlist('Sibling', [], keys=['18'], pid='sibling')
        case.lib.playlists.append(sibling)
        initial = case.selected([case.playlist, sibling])
        cdj_transaction.commit(initial)
        files = [case.target / path for path in initial.manifest['files']
                 if path.startswith(('Contents/', 'PIONEER/USBANLZ/'))]

        def identities():
            return [(s.st_ino, s.st_mtime_ns, s.st_size) for s in (p.stat() for p in files)]

        before = identities()
        self.assertGreaterEqual(len(before), 8)
        replacement = Playlist(case.playlist.name, ['Folder'], keys=['17', '17'], pid='replacement')
        case.lib.playlists.append(replacement)
        with mock.patch('soundbox.cdj_incremental.acquire_source', side_effect=AssertionError('Read retained audio')):
            updated = case.selected([replacement])
        self.assertTrue(updated.changes)
        self.assertTrue(all(change.path in DATABASE_FILES for change in updated.changes))
        cdj_transaction.commit(updated)
        self.assertEqual(identities(), before)
        native = read_library(case.target, case.token, check_pair=True)
        self.assertEqual({song.source_id for song in native.songs}, {'17', '18'})
        self.assertEqual(sorted(len(row['entries']) for row in native.catalog['playlists'] if not row['folder']), [1, 2])

    def test_external_addition_with_changed_counter_keeps_native_bytes_and_managed_sibling(self):
        case = cdj.CdjIntegrationTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.extra_track('18')
        cdj_transaction.commit(case.selected([case.playlist]))
        manifest = case.target / cdj_transaction.MANIFEST
        managed = manifest.read_bytes()
        external = Playlist('External', [], keys=['18'], pid='external')
        case.lib.playlists.append(external)
        cdj_transaction.commit(case.selected([external]))
        # Simulate another exporter adding a native playlist outside our ledger.
        manifest.write_bytes(managed)
        previous = read_library(case.target, case.token, check_pair=True)
        songs = {song.source_id: song for song in previous.songs}
        media = [path for name in ('Contents', 'PIONEER/USBANLZ')
                 for path in (case.target / name).rglob('*') if path.is_file()]
        before = {path: (path.stat().st_ino, path.read_bytes()) for path in media}
        case.request['track_extras'][1]['information_update_count'] += 1
        case.request['tracks'][1]['cues'][0]['time_ms'] += 10
        case.request['track_extras'][1]['cue_update_count'] += 1
        cdj_transaction.commit(case.selected([external]))
        current = read_library(case.target, case.token, check_pair=True)
        result = {song.source_id: song for song in current.songs}
        self.assertEqual(result['17'], songs['17'])
        self.assertEqual(result['18'].id, songs['18'].id)
        self.assertNotEqual(result['18'].analysis, songs['18'].analysis)
        self.assertEqual(before, {path: (path.stat().st_ino, path.read_bytes()) for path in media})
        self.assertEqual(len([p for p in current.playlists if not p.folder]), 2)

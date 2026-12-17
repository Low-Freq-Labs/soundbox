"""Actual desktop native intake prepares delta work while B keeps copying."""
from threading import Event
import io
from pathlib import Path
from clickwheel.ipod import parse_itunesdb
import unittest
from unittest import mock

from tests import test_ipod_target_integration as integration
from tests import test_stock_ipod as fixtures
from soundbox.library import Playlist
from soundbox import stock_ipod
from soundbox.native_export_extension import extend_stock_export


class NativeSessionIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        integration.NativeTargetIntegration.setUpClass()

    @classmethod
    def tearDownClass(cls):
        integration.NativeTargetIntegration.tearDownClass()

    def setUp(self):
        self.fixture = f = integration.NativeTargetIntegration()
        f.setUp()
        self.addCleanup(f.doCleanups)

    def test_addition_prepares_only_extra_media_while_original_writer_is_still_running(self):
        f = self.fixture
        path = f.paths[0]
        read = []
        f.manager.read(path, f.window._device_profiles[path], after_result=read.append)
        f.until(lambda:len(read) == 1)
        source = f.fixture.sources / 'session-extra.wav'
        fixtures._wave(source, 1950, 550)
        f.window.lib.tracks_by_id['extra'] = fixtures.Track('extra', 'Extra', 'Artist', source.as_uri())
        second = Playlist('Second', ['Folder'], ['new', 'extra'], pid='second')
        f.window.lib.playlists.append(second)
        f.window.__dict__['art_cache'] = f.window.art_cache.for_library(f.window.lib)
        f.window._sync_playlists_cache = None
        self.assertTrue(f.window._save_state(invalidate_views=False))
        entered, release, delta_ready = Event(), Event(), Event()
        f.releases.append(release)
        plans = []
        real = stock_ipod.commit_stock_ipod_sync
        def commit(plan, *args, **kwargs):
            plans.append(plan)
            if len(plans) == 1:
                entered.set()
                if not release.wait(6):
                    raise AssertionError('Generated initial writer was never released')
            return real(plan, *args, **kwargs)
        def extension(*args, **kwargs):
            result = extend_stock_export(*args, **kwargs)
            delta_ready.set()
            return result
        with mock.patch.object(stock_ipod, 'commit_stock_ipod_sync', side_effect=commit), \
                mock.patch('soundbox.native_export_extension.extend_stock_export', side_effect=extension), \
                mock.patch.object(f.manager, 'read', wraps=f.manager.read) as reads:
            f.manager.dispatch('_begin_stock_ipod_sync', path, [f.fixture.playlist])
            f.until(entered.is_set)
            target = f.manager.get(path)
            operation_id = target.native_session.model.operation_id
            initial_worker = target._stock_commit_worker
            f.manager.dispatch('_begin_stock_ipod_sync', path, [second])
            self.assertTrue(target.progress.session_view.uncertain)
            f.until(delta_ready.is_set)
            self.assertIs(target._stock_commit_worker, initial_worker)
            self.assertTrue(initial_worker.isRunning())
            self.assertEqual(len(plans), 1)
            release.set()
            f.until(lambda:target.request is None and not target.busy)
        self.assertEqual(len(plans), 2)
        self.assertEqual(len(plans[1].copies), 1)
        self.assertEqual(target.native_session.model.operation_id, operation_id)
        self.assertEqual(target.native_session.model.snapshot().completed, 2)
        self.assertEqual(target.native_session.model.snapshot().total, 2)
        self.assertEqual(target.progress.value(), 1000)
        self.assertFalse(f.manager.needs_sync(path))
        self.assertEqual(reads.call_count, 0, 'A successor repeated attachment/dashboard planning')
        native = parse_itunesdb(io.BytesIO((Path(path) / plans[-1].database_relative_path).read_bytes()))
        second_row = next(row for row in native['mhlp'] if row.get('Title') == 'Second')
        self.assertEqual(len(second_row['items']), 2)
        self.assertEqual(plans[-1].shadow_playlists['second']['tracks'], ['new', 'extra'])
        self.assertNotIn('Folder', plans[-1].playlist_names)

    def test_dual_addition_prepares_before_B_and_publishes_one_union_catalog(self):
        from dataclasses import replace
        import json
        from soundbox import dual_ipod
        from soundbox.native_export_extension import extend_dual_export
        f = self.fixture
        path = f.paths[0]
        (Path(path) / '.rockbox').mkdir()
        f.window._device_profiles[path] = replace(f.window._device_profiles[path],
            kind='dual_boot', has_rockbox=True, rockbox_export=True)
        source = f.fixture.sources / 'new24.wav'
        fixtures._wave(source, 1950, 550)
        f.window.lib.tracks_by_id['extra'] = fixtures.Track('extra', 'Extra', 'Artist', source.as_uri())
        second = Playlist('Second', ['Folder'], ['new', 'extra'], pid='second')
        f.window.lib.playlists.append(second)
        f.window.__dict__['art_cache'] = f.window.art_cache.for_library(f.window.lib)
        f.window._sync_playlists_cache = None
        self.assertTrue(f.window._save_state(invalidate_views=False))
        read = []
        f.manager.read(path, f.window._device_profiles[path], after_result=read.append)
        f.until(lambda:bool(read))
        entered, release, delta_ready = Event(), Event(), Event()
        f.releases.append(release)
        plans = []
        real = dual_ipod.commit_dual_ipod_sync
        def commit(plan, *args, **kwargs):
            plans.append(plan)
            if len(plans) == 1:
                entered.set()
                if not release.wait(6):
                    raise AssertionError('Generated initial dual writer was never released')
            return real(plan, *args, **kwargs)
        def extension(*args, **kwargs):
            result = extend_dual_export(*args, **kwargs)
            delta_ready.set()
            return result
        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=commit), \
                mock.patch('soundbox.native_export_extension.extend_dual_export', side_effect=extension):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [f.fixture.playlist], preconfirmed=True, confirmed=True)
            f.until(entered.is_set)
            target = f.manager.get(path)
            f.manager.dispatch('_begin_dual_ipod_sync', path, [second], preconfirmed=True, confirmed=True)
            self.assertTrue(target.progress.session_view.uncertain)
            f.until(lambda:delta_ready.is_set() or bool(target.native_session.model.snapshot().errors))
            self.assertFalse(target.native_session.model.snapshot().errors)
            self.assertTrue(delta_ready.is_set())
            self.assertEqual(len(plans), 1)
            self.assertTrue(target._dual_commit_worker.isRunning())
            release.set()
            f.until(lambda:target.request is None and not target.busy)
        self.assertEqual(len(plans), 2)
        self.assertEqual(len(plans[-1].stock.copies), 1)
        self.assertEqual(target.native_session.model.snapshot().completed, 3)
        self.assertFalse(f.manager.needs_sync(path))
        data = json.loads((Path(path) / '.soundbox/manifest.json').read_bytes())
        self.assertEqual(data['playlists']['second']['tracks'], ['new', 'extra'])
        self.assertEqual(data['playlists']['second']['native_device_name'], '2. Second')

    def test_cancel_during_C_preserves_B_and_all_full_source_intentions(self):
        from desktop.ipod_exports import PENDING
        from soundbox.operation_control import OperationCancelled
        f = self.fixture
        path = f.paths[0]
        source = f.fixture.sources / 'cancel-extra.wav'
        fixtures._wave(source, 1950, 550)
        f.window.lib.tracks_by_id['extra'] = fixtures.Track('extra', 'Extra', 'Artist', source.as_uri())
        second = Playlist('Second', [], ['new', 'extra'], pid='second')
        f.window.lib.playlists.append(second)
        f.window.__dict__['art_cache'] = f.window.art_cache.for_library(f.window.lib)
        f.window._sync_playlists_cache = None
        self.assertTrue(f.window._save_state(invalidate_views=False))
        read = []
        f.manager.read(path, f.window._device_profiles[path], after_result=read.append)
        f.until(lambda:bool(read))
        first_entered, first_release, second_entered, second_release = (Event() for _ in range(4))
        f.releases.extend((first_release, second_release))
        real = stock_ipod.commit_stock_ipod_sync
        plans = []
        def commit(plan, *args, **kwargs):
            plans.append(plan)
            entered, release = ((first_entered, first_release) if len(plans) == 1
                                else (second_entered, second_release))
            entered.set()
            if not release.wait(6):
                raise AssertionError('Generated cancellable writer was never released')
            return real(plan, *args, **kwargs)
        with mock.patch.object(stock_ipod, 'commit_stock_ipod_sync', side_effect=commit):
            f.manager.dispatch('_begin_stock_ipod_sync', path, [f.fixture.playlist])
            f.until(first_entered.is_set)
            target = f.manager.get(path)
            f.manager.dispatch('_begin_stock_ipod_sync', path, [second])
            f.until(lambda:target.native_session.prepared is not None)
            first_release.set()
            f.until(second_entered.is_set)
            before = (Path(path) / plans[0].database_relative_path).read_bytes()
            target.cancel()
            second_release.set()
            f.until(lambda:target.request is None and not target.busy)
        self.assertIsInstance(target.result, OperationCancelled)
        self.assertEqual((Path(path) / plans[0].database_relative_path).read_bytes(), before)
        self.assertTrue(f.manager.needs_sync(path))
        selections = {row['selection'][0]['name']: row['selection'][0]['keys']
                      for row in f.window.settings[PENDING].values()}
        self.assertEqual(selections[f.fixture.playlist.name], ['old', 'new'])
        self.assertEqual(selections['Second'], ['new', 'extra'])

    def test_addition_during_actual_final_read_waits_for_join_without_intermediate_completion(self):
        from soundbox import stock_ipod_capture as capture_module
        f = self.fixture
        path = f.paths[0]
        source = f.fixture.sources / 'late.wav'
        fixtures._wave(source, 1950, 550)
        f.window.lib.tracks_by_id['extra'] = fixtures.Track('extra', 'Extra', 'Artist', source.as_uri())
        second = Playlist('Late Set', [], ['new', 'extra'], pid='late')
        f.window.lib.playlists.append(second)
        f.window.__dict__['art_cache'] = f.window.art_cache.for_library(f.window.lib)
        f.window._sync_playlists_cache = None
        self.assertTrue(f.window._save_state(invalidate_views=False))
        read = []
        f.manager.read(path, f.window._device_profiles[path], after_result=read.append)
        f.until(lambda:bool(read))
        entered, release = Event(), Event()
        f.releases.append(release)
        actual_capture = capture_module.capture_stock_ipod_native
        captures = []
        def held_capture(*args, **kwargs):
            captures.append(args[0])
            if len(captures) == 1:
                entered.set()
                if not release.wait(6):
                    raise AssertionError('Generated final reader was never released')
            return actual_capture(*args, **kwargs)
        with mock.patch.object(capture_module, 'capture_stock_ipod_native', side_effect=held_capture):
            f.manager.dispatch('_begin_stock_ipod_sync', path, [f.fixture.playlist])
            f.until(entered.is_set)
            target = f.manager.get(path)
            self.assertTrue(target._device_finalization_refreshing)
            f.manager.dispatch('_begin_stock_ipod_sync', path, [second])
            f.until(lambda:target.native_session.prepared is not None)
            self.assertIsNone(target._stock_commit_worker)
            self.assertLess(target.progress.value(), 1000)
            release.set()
            f.until(lambda:target.request is None and not target.busy)
        self.assertFalse(f.manager.needs_sync(path))
        self.assertEqual(target.native_session.model.snapshot().completed, 2)
        self.assertEqual(target.progress.value(), 1000)
        self.assertEqual(len(captures), 2, 'Only actual final native reads are permitted')

    def test_repeated_additions_prepare_D_while_C_runs_in_the_same_session(self):
        f = self.fixture
        path = f.paths[0]
        additions = []
        for identity, count in (('second', 1950), ('third', 2200)):
            source = f.fixture.sources / (identity + '.wav')
            fixtures._wave(source, count, count // 4)
            f.window.lib.tracks_by_id[identity] = fixtures.Track(identity, identity, 'Artist', source.as_uri())
            playlist = Playlist(identity.title(), ['Folder'], ['new', identity], pid=identity)
            f.window.lib.playlists.append(playlist)
            additions.append(playlist)
        f.window.__dict__['art_cache'] = f.window.art_cache.for_library(f.window.lib)
        f.window._sync_playlists_cache = None
        self.assertTrue(f.window._save_state(invalidate_views=False))
        read = []
        f.manager.read(path, f.window._device_profiles[path], after_result=read.append)
        f.until(lambda:bool(read))
        entered = [Event(), Event()]
        releases = [Event(), Event()]
        f.releases.extend(releases)
        plans = []
        real = stock_ipod.commit_stock_ipod_sync
        def commit(plan, *args, **kwargs):
            plans.append(plan)
            ordinal = len(plans) - 1
            if ordinal < len(entered):
                entered[ordinal].set()
                if not releases[ordinal].wait(6):
                    raise AssertionError('Generated native generation was never released')
            return real(plan, *args, **kwargs)
        with mock.patch.object(stock_ipod, 'commit_stock_ipod_sync', side_effect=commit):
            f.manager.dispatch('_begin_stock_ipod_sync', path, [f.fixture.playlist])
            f.until(entered[0].is_set)
            target = f.manager.get(path)
            f.manager.dispatch('_begin_stock_ipod_sync', path, [additions[0]])
            f.until(lambda:target.native_session.prepared is not None)
            f.manager.dispatch('_begin_stock_ipod_sync', path, [additions[1]])
            self.assertTrue(target.progress.session_view.uncertain)
            releases[0].set()
            f.until(entered[1].is_set)
            f.until(lambda:target.native_session.prepared is not None)
            self.assertTrue(target._stock_commit_worker.isRunning())
            self.assertEqual(len(plans), 2)
            releases[1].set()
            f.until(lambda:target.request is None and not target.busy)
        self.assertEqual([len(plan.copies) for plan in plans], [1, 1, 1])
        self.assertEqual(plans[-1].playlist_names, (f.fixture.playlist.name, 'Second', 'Third'))
        self.assertEqual(target.native_session.model.snapshot().completed, 3)
        self.assertEqual(target.native_session.model.snapshot().total, 3)
        self.assertFalse(f.manager.needs_sync(path))

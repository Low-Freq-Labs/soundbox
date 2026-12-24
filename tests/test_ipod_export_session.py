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
        # The stock order controller requires a canonical mount path, like /Volumes.
        import tempfile
        with mock.patch('tempfile.tempdir', str(Path(tempfile.gettempdir()).resolve())):
            f.setUp()
        self.addCleanup(f.doCleanups)

    def test_dual_footer_reports_planning_and_first_transfer_from_real_workers(self):
        from dataclasses import replace
        f = self.fixture
        path = f.paths[0]
        (Path(path) / '.rockbox').mkdir()
        profile = replace(f.window._device_profiles[path], kind='dual_boot',
                          has_rockbox=True, rockbox_export=True)
        f.window._device_profiles[path] = profile
        read = []
        f.manager.read(path, profile, after_result=read.append)
        f.until(lambda: bool(read))
        self.assertEqual(read, [None])
        target = f.manager.get(path)
        bar = target.progress
        applied = bar.apply_snapshot
        seen = []

        def record(snapshot):
            result = applied(snapshot)
            if result and target.native_session is not None:
                seen.append((snapshot.has_plan, snapshot.active_ordinal, bar.value(), bar.text(),
                             bar.session_view.filename))
            return result

        with mock.patch.object(bar, 'apply_snapshot', side_effect=record):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [f.fixture.playlist],
                               preconfirmed=True, confirmed=True)
            f.until(lambda: target.request is None and not target.busy and target.result is not None)
        self.assertNotIsInstance(target.result, Exception, f.messages)
        planning = [value for planned, _, value, _, _ in seen if not planned]
        self.assertTrue(any(0 < value < 100 for value in planning), planning)
        self.assertEqual(planning, sorted(planning))
        self.assertTrue(all(not name for planned, _, _, _, name in seen if not planned))
        before = [(value, text) for planned, ordinal, value, text, _ in seen if planned and not ordinal]
        self.assertIn((100, '10%'), before)
        first = next(row for row in seen if row[1] == 1)
        self.assertEqual(first[2:4], (110, '11%'))
        self.assertTrue(first[4])
        self.assertIn((990, '99%'), [row[2:4] for row in seen])
        self.assertEqual(bar.value(), 1000)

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

    def test_queued_dual_order_after_folder_and_separate_addition(self):
        self._queued_order()

    def test_queued_dual_order_survives_switching_devices(self):
        self._queued_order(switch=True)

    def test_cancelling_discards_preview_and_does_not_publish_an_order(self):
        self._queued_order(cancel=True)

    def test_queued_stock_order_after_folder_and_separate_addition(self):
        self._queued_stock_order(switch=False)

    def test_queued_stock_order_survives_switching_devices(self):
        self._queued_stock_order(switch=True)

    def test_unsaved_stock_order_stays_local_after_export(self):
        self._queued_stock_order(switch=False, save=False)

    def _queued_stock_order(self, *, switch, save=True):
        from desktop.ipod_order_intentions import pending
        f = self.fixture
        w = f.window
        path = f.paths[0]
        self.enterContext(mock.patch('desktop.stock_playlist_order.device_facts', return_value=f.facts[path]))
        self.enterContext(mock.patch('desktop.stock_playlist_order.device_fs', return_value='msdos'))
        folder = [Playlist(name, ['Folder'], ['new'], pid=name) for name in ('A', 'B')]
        extra = Playlist('C', [], ['old'], pid='C')
        w.lib.playlists.extend([*folder, extra])
        w._sync_playlists_cache = None
        self.assertTrue(w._save_state(invalidate_views=False))
        w._current_device_path = path
        w._current_device_role = ''
        read = []
        f.manager.read(path, w._device_profiles[path], after_result=read.append)
        f.until(lambda: bool(read))
        pages = w.stock_ipod_pages
        pages.set_page(2)
        entered, release = Event(), Event()
        f.releases.append(release)
        plans = []
        real = stock_ipod.commit_stock_ipod_sync

        def commit(plan, *args, **kwargs):
            plans.append(plan)
            if len(plans) == 1:
                entered.set()
                if not release.wait(6):
                    raise AssertionError('Initial stock writer was never released')
            return real(plan, *args, **kwargs)

        with mock.patch.object(stock_ipod, 'commit_stock_ipod_sync', side_effect=commit):
            f.manager.dispatch('_begin_stock_ipod_sync', path, folder)
            f.until(entered.is_set)
            target = f.manager.get(path)
            self.assertEqual(pages._managed_playlist_order(), ('202', 'source:A', 'source:B'))
            pages._drop_playlist_order(('202', 'source:B', 'source:A'))
            f.manager.dispatch('_begin_stock_ipod_sync', path, [extra])
            self.assertEqual(pages._managed_playlist_order(), ('202', 'source:B', 'source:A', 'source:C'))
            pages._drop_playlist_order(('source:C', '202', 'source:B', 'source:A'))
            self.assertTrue(pages.save_playlist_button.isEnabled())
            if save:
                pages.save_playlist_button.click()
                self.assertFalse(pages.save_playlist_button.isEnabled())
            self.assertEqual(len(plans), 1)
            if switch:
                w._current_device_path = f.paths[1]
                pages.set_loading()
            release.set()
            f.until(lambda: target.request is None and not target.busy
                    and path not in vars(w).get('_ipod_order_admissions', {}) and not w._device_operation_owned())
            if not save:
                self.assertEqual(len(plans), 2)
                self.assertIsNone(pending(w, path))
                self.assertTrue(pages.save_playlist_button.isEnabled(), (pages._draft_playlist_order,
                    pages._playlist_order_ready(), pages._playlist_actions_reason, pages._managed_playlist_order()))
                self.assertEqual(pages.playlist_tree.topLevelItem(0).text(0), 'C')
                self.assertNotEqual(w._stock_view_cache[path][0].playlists[0].title, 'C')
                return
            self.assertEqual(len(plans), 3)
            self.assertFalse(plans[-1].copies)
            f.until(lambda: pending(w, path) is None)
        self.assertIsNone(pages._export_preview)
        native = parse_itunesdb(io.BytesIO((Path(path) / 'iPod_Control/iTunes/iTunesDB').read_bytes()))
        self.assertEqual([row['Title'] for row in native['mhlp'] if not row.get('isMaster')],
                         ['C', 'Keep Me', 'B', 'A'])

    def test_unsaved_dual_order_stays_local_after_export(self):
        self._queued_order(save=False)

    def _queued_order(self, *, switch=False, cancel=False, save=True):
        from dataclasses import replace
        from desktop.ipod_order_intentions import pending
        from soundbox import dual_ipod, manifest
        f = self.fixture
        w = f.window
        path = f.paths[0]
        (Path(path) / '.rockbox').mkdir()
        w._device_profiles[path] = replace(w._device_profiles[path], kind='dual_boot',
            has_rockbox=True, rockbox_export=True)
        folder = [Playlist(name, ['Folder'], ['new'], pid=name) for name in ('A', 'B')]
        extra = Playlist('C', [], ['old'], pid='C')
        w.lib.playlists.extend([*folder, extra])
        w._sync_playlists_cache = None
        self.assertTrue(w._save_state(invalidate_views=False))
        w._current_device_path = path
        w._current_device_role = ''
        read = []
        f.manager.read(path, w._device_profiles[path], after_result=read.append)
        f.until(lambda: bool(read))
        pages = w.stock_ipod_pages
        pages.set_page(2)
        entered, release = Event(), Event()
        f.releases.append(release)
        plans = []
        real = dual_ipod.commit_dual_ipod_sync

        def commit(plan, *args, **kwargs):
            plans.append(plan)
            if len(plans) == 1:
                entered.set()
                if not release.wait(6):
                    raise AssertionError('Initial dual writer was never released')
            return real(plan, *args, **kwargs)

        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=commit):
            f.manager.dispatch('_start_confirmed_dual_jobs', path, folder)
            f.until(entered.is_set)
            target = f.manager.get(path)
            self.assertEqual(pages._managed_playlist_order(), ('A', 'B'))
            self.assertTrue(pages._playlist_order_ready())
            pages._drop_playlist_order(('B', 'A'))
            f.manager.dispatch('_begin_dual_ipod_sync', path, [extra], preconfirmed=True, confirmed=True)
            self.assertEqual(pages._managed_playlist_order(), ('B', 'A', 'C'))
            self.assertFalse(pages.delete_playlist_button.isEnabled())
            pages._drop_playlist_order(('C', 'B', 'A'))
            self.assertEqual(len(plans), 1)
            self.assertTrue(pages.save_playlist_button.isEnabled())
            if save:
                pages.save_playlist_button.click()
                self.assertTrue(pages.order_hint.text().startswith('Order will apply'))
            if switch:
                w._current_device_path = f.paths[1]
                pages.set_loading()
                self.assertIsNone(pages._export_preview)
                w._current_device_path = path
                w._on_stock_device_view(path, w._stock_view_cache[path])
                self.assertEqual(pages._managed_playlist_order(), ('C', 'B', 'A'))
                w._current_device_path = f.paths[1]
                pages.set_loading()
            if cancel:
                target.cancel()
            release.set()
            f.until(lambda: target.request is None and not target.busy
                    and path not in vars(w).get('_ipod_order_admissions', {}))
            if cancel:
                self.assertEqual(len(plans), 1)
                self.assertIsNone(pending(w, path))
                self.assertIsNone(pages._export_preview)
                self.assertEqual(pages._managed_playlist_order(), pages._committed_playlist_order)
                return
            if not save:
                self.assertEqual(len(plans), 2)
                self.assertIsNone(pending(w, path))
                self.assertTrue(pages.save_playlist_button.isEnabled())
                self.assertEqual(pages._managed_playlist_order(), ('C', 'B', 'A'))
                self.assertEqual(manifest.load_composite(Path(path))['playlist_order'], ['A', 'B', 'C'])
                return
            self.assertEqual(len(plans), 3, (target.result, f.messages))
            self.assertFalse(plans[-1].stock.copies)
            self.assertFalse(plans[-1].media_copies)
            f.until(lambda: pending(w, path) is None)
        self.assertIsNone(pages._export_preview)
        data = manifest.load_composite(Path(path))
        self.assertEqual(data['playlist_order'], ['C', 'B', 'A'])
        if switch:
            self.assertFalse(pages._has_snapshot)
            w._current_device_path = path
            w._on_stock_device_view(path, w._stock_view_cache[path])
        self.assertEqual(pages._managed_playlist_order(), ('C', 'B', 'A'))
        native = parse_itunesdb(io.BytesIO((Path(path) / 'iPod_Control/iTunes/iTunesDB').read_bytes()))
        self.assertEqual([row['Title'] for row in native['mhlp'] if row.get('Title') in
                          {'1. C', '2. B', '3. A'}], ['1. C', '2. B', '3. A'])
        for name in ('1. C', '2. B', '3. A'):
            self.assertTrue((Path(path) / 'Playlists' / (name + '.m3u8')).is_file())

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
            self.assertEqual(target.progress.text(), '99%')
            self.assertTrue(target.footer_panel.finalizing)
            self.assertEqual(target.status_label.text(), 'Finalizing')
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

    def test_cancel_after_writer_join_during_successor_artwork_wait(self):
        self._cancel_after_join('artwork')

    def test_cancel_after_writer_join_during_successor_admission(self):
        self._cancel_after_join('admission')

    def test_cancel_after_writer_join_during_successor_planning(self):
        self._cancel_after_join('planning')

    def test_unplug_after_join_retains_unacknowledged_predecessor(self):
        self._cancel_after_join('artwork', detached=True)

    def test_cancel_late_addition_during_ack_does_not_repeat_final_read(self):
        self._cancel_after_join('ack')

    def _cancel_after_join(self, stage, *, detached=False):
        from clickwheel.ipod import read_ipod
        from desktop.ipod_exports import PENDING
        from soundbox import native_export_extension, stock_ipod_capture
        from soundbox.export_session import SessionPhase
        from soundbox.state_repository import read_state
        f = self.fixture
        w = f.window
        path = f.paths[0]
        target = f.manager.get(path)
        first, second = [Playlist('List ' + name, [], ['new'], pid=name) for name in 'AB']
        w.lib.playlists = [first, second]
        w._sync_playlists_cache = None
        self.assertTrue(w._save_state(invalidate_views=False))
        ready = []
        f.manager.read(path, w._device_profiles[path], after_result=ready.append)
        f.until(lambda: bool(ready))
        entered, releases = f._held_actual_native_copies()
        w._begin_stock_ipod_sync(path, [first])
        f.until(entered[path].is_set)
        blocked, release = Event(), Event()
        f.releases.append(release)
        if stage in ('artwork', 'ack'):
            self.enterContext(mock.patch('desktop.ipod_export_capture.selected_artwork_pending', return_value=True))
        if stage != 'artwork':
            owner, name = ((w._state_repository, 'commit_patch') if stage in ('admission', 'ack')
                           else (native_export_extension, 'extend_stock_export'))
            original = getattr(owner, name)
            def held(*args, **kwargs):
                blocked.set()
                if not release.wait(6):
                    raise AssertionError('Successor was never released')
                return original(*args, **kwargs)
            self.enterContext(mock.patch.object(owner, name, side_effect=held))
        if stage == 'ack':
            releases[path].set()
            f.until(blocked.is_set)
            self.assertTrue(target._pending_ack)
        w._begin_stock_ipod_sync(path, [second])
        if stage in ('artwork', 'ack'):
            f.until(lambda: bool(target._source_sync_waiting))
        else:
            f.until(blocked.is_set)
        releases[path].set()
        f.until(lambda: target.native_session.deferred is not None)
        values = []
        target.progress.valueChanged.connect(values.append)
        with mock.patch.object(stock_ipod_capture, 'capture_stock_ipod_native',
                               wraps=stock_ipod_capture.capture_stock_ipod_native) as readback:
            if detached:
                w._device_coordinator.disconnect(path)
                w._device_mount_tokens.pop(path)
                f.manager.kick()
            else:
                f.manager.cancel(path)
            release.set()
            f.until(lambda: target.request is None and not target.busy)
        self.assertEqual(readback.call_count, 0 if detached or stage == 'ack' else 1)
        self.assertFalse(f.manager.owned(path))
        self.assertIsNone(target.native_session.deferred)
        self.assertNotIn(1000, values)
        pending = read_state(w._state_repository.path)['settings'].get(PENDING, {})
        if detached:
            from soundbox.operation_control import OperationCancelled
            self.assertIsInstance(target.result, OperationCancelled)
            self.assertEqual([r['selection'][0]['name'] for r in pending.values()], [first.name])
            return
        self.assertEqual(target.native_session.model.snapshot().phase, SessionPhase.CANCELLED)
        self.assertIn('Cancelled — 1 playlist saved', target.status_label.text())
        self.assertEqual([r['selection'][0]['name'] for r in pending.values()],
                         [] if stage in ('artwork', 'ack') else [second.name])
        names = [row['Title'] for row in read_ipod(path)['mhlp']]
        self.assertTrue(any(first.name in title for title in names))
        self.assertFalse(any(second.name in title for title in names))

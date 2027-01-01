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


class NativeSessionProgress(unittest.TestCase):
    def test_immediate_provider_completion_still_counts_outstanding_submission(self):
        from concurrent.futures import Future
        from soundbox import cloud_export, operation_control as control
        reads = cloud_export.CloudExportReads()
        self.addCleanup(reads.close)
        def immediate(*args):
            task = Future()
            task.set_result(True)
            return task
        reads._pool = mock.Mock()
        reads._pool.submit.side_effect = immediate
        paths = [Path('cloud1'), Path('cloud2')]
        with control.operation_scope(None), mock.patch.object(cloud_export, 'is_cloud_storage_source', return_value=True), \
                mock.patch.object(cloud_export, '_placeholder', return_value=True):
            reads.enqueue(paths, None, dict.fromkeys(paths))
            self.assertEqual(control._metrics.get()['provider_peak_outstanding'], 1)

    def test_ordered_preparation_includes_provider_wait(self):
        from concurrent.futures import Future
        from soundbox import cloud_export, operation_control as control
        reads = cloud_export.CloudExportReads()
        path = Path('existing')
        task = reads._jobs[path] = Future()
        original = cloud_export.wait
        def finish(*args, **kwargs):
            self.assertFalse(task.done())
            task.set_result(True)
            return original(*args, **kwargs)
        with control.operation_scope(None), mock.patch.object(cloud_export, 'wait', finish):
            with reads.preparing([path], None, {}) as ordered:
                self.assertEqual(list(ordered([path])), [path])
            self.assertIn('provider_wait_elapsed_ns', control._metrics.get())

    def test_cloud_read_queue_deduplicates_and_replenishes_while_first_file_waits(self):
        import os
        import tempfile
        from threading import Lock
        from soundbox import cloud_export
        with tempfile.TemporaryDirectory() as root:
            files = [Path(root).resolve() / f'cloud{i}.wav' for i in range(12)]
            for path in files:
                fixtures._wave(path, 1900 + files.index(path) * 50, 550)
            from soundbox.rockbox_media import RockboxMediaCache
            cache = RockboxMediaCache(Path(root) / 'cache')
            display = {path: (path.stem, 'Artist') for path in files}
            owner = cloud_export.CloudExportReads()
            blocked, full, release, last = (Event() for _ in range(4))
            lock = Lock()
            seen = []
            original = cloud_export._warm
            def fetch(path, stopped, *args):
                with lock:
                    seen.append(path)
                    if len(seen) == 8:
                        full.set()
                if path == files[0]:
                    if not blocked.wait(5):
                        raise AssertionError('First download was never released')
                elif not release.wait(5):
                    raise AssertionError('Queue was never released')
                if path == files[-1]:
                    last.set()
                return original(path, stopped, *args)
            with mock.patch.object(cloud_export, 'is_cloud_storage_source', return_value=True), \
                    mock.patch.object(cloud_export, '_placeholder', return_value=True), \
                    mock.patch.object(cloud_export, '_warm', side_effect=fetch):
                try:
                    owner.enqueue([*files, *files], cache, display)
                    self.assertTrue(full.wait(3))
                    self.assertEqual(len(seen), 8)
                    release.set()
                    self.assertTrue(last.wait(3))
                    self.assertFalse(owner.ready(files[0]))
                    blocked.set()
                    with owner.preparing(files, cache, display) as ordered:
                        self.assertCountEqual(ordered(files), files)
                    self.assertCountEqual(seen, files)
                    held = [fd for fd, _ in owner._held.values()]
                finally:
                    release.set()
                    blocked.set()
                    owner.close()
            for fd in held:
                with self.assertRaises(OSError):
                    os.fstat(fd)
            self.assertFalse(owner.active)

    def test_cloud_workers_capture_all_bytes_in_parallel_and_reuse_only_fresh_receipts(self):
        import hashlib
        import tempfile
        from threading import Barrier, current_thread
        from soundbox import cloud_export, source_acquisition
        from soundbox.rockbox_media import RockboxMediaCache
        with tempfile.TemporaryDirectory() as root:
            cache = RockboxMediaCache(Path(root) / 'cache')
            files = [Path(root).resolve() / f'cloud{i}.wav' for i in range(8)]
            display = {path: (path.stem, 'Artist') for path in files}
            for index, path in enumerate(files):
                fixtures._wave(path, 1900 + index * 100, 550)
                cache.plan(path, title=path.stem, artist='Artist')
            reads = cloud_export.CloudExportReads()
            self.addCleanup(reads.close)
            opened = {}
            together = Barrier(len(files), timeout=5)
            original = source_acquisition._open_readonly
            def capture(path, flags):
                opened[Path(path)] = current_thread().name
                together.wait()
                return original(path, flags)
            with mock.patch.object(cloud_export, 'is_cloud_storage_source', return_value=True), \
                    mock.patch.object(cloud_export, '_placeholder', return_value=True), \
                    mock.patch.object(source_acquisition, '_open_readonly', side_effect=capture):
                with reads.preparing(files, cache, display) as ordered:
                    for path in ordered(files):
                        result = cache.plan_from_committed(path, title=path.stem, artist='Artist', committed=None)
                        self.assertEqual(result.source_sha256, hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertCountEqual(opened, files)
            self.assertEqual(len(set(opened.values())), len(files))
            self.assertTrue(all(name.startswith('ipod-cloud') for name in opened.values()))
            reads.close()
            path = files[0]
            fixtures._wave(path, 3500, 550)
            result = cache.plan_from_committed(path, title=path.stem, artist='Artist', committed=None)
            self.assertEqual(result.source_sha256, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_cancel_cloud_read_while_another_session_holds_the_last_slot(self):
        from threading import BoundedSemaphore
        from soundbox import cloud_export
        from soundbox.operation_control import OperationCancelled

        waiting = Event()

        class Slots(BoundedSemaphore):
            def acquire(self, *args, **kwargs):
                waiting.set()
                return super().acquire(*args, **kwargs)

        slots = Slots(1)
        slots.acquire()
        waiting.clear()
        path = Path('queued.wav')
        reads = cloud_export.CloudExportReads()
        cache = mock.Mock()
        with (mock.patch.object(cloud_export, '_FETCHES', slots),
              mock.patch.object(cloud_export, 'is_cloud_storage_source', return_value=True),
              mock.patch.object(cloud_export, '_placeholder', return_value=True)):
            try:
                reads.enqueue([path], cache, {path: ('queued', '')})
                self.assertTrue(waiting.wait(2))
                reads.stop()
                with self.assertRaises(OperationCancelled):
                    reads._jobs[path].result(timeout=2)
                cache.plan.assert_not_called()
            finally:
                slots.release()
                reads.close()

    def test_failed_cloud_open_does_not_count_as_ready_or_hide_the_error(self):
        import tempfile
        from soundbox import cloud_export, source_acquisition
        from soundbox.rockbox_media import RockboxMediaCache, RockboxMediaError
        with tempfile.TemporaryDirectory() as root:
            cache = RockboxMediaCache(Path(root) / 'cache')
            path = Path(root).resolve() / 'refused.wav'
            fixtures._wave(path, 1500, 550)
            reads = cloud_export.CloudExportReads()
            self.addCleanup(reads.close)
            with mock.patch.object(cloud_export, 'is_cloud_storage_source', return_value=True), \
                    mock.patch.object(cloud_export, '_placeholder', return_value=True), \
                    mock.patch.object(source_acquisition, '_open_readonly', side_effect=OSError(5, 'read failed')), \
                    self.assertLogs('soundbox', level='WARNING'):
                reads.enqueue([path], cache, {path: ('Title', 'Artist')})
                with self.assertRaisesRegex(RockboxMediaError, 'read failed'):
                    reads.available([path], limit=1)
            self.assertTrue(reads.settled(path))
            self.assertFalse(reads.ready(path))
            self.assertFalse(reads._held)

    def test_combined_plan_tracks_transfers_outside_selected_playlist(self):
        import json
        from types import SimpleNamespace
        from desktop.ipod_export_session import NativeExportSession
        from soundbox.dual_ipod import DualFileCopy

        target = mock.Mock(path='/device', _custody_id=None)
        target.identity.mount_epoch = 1
        target.progress.session_view = None
        capture = SimpleNamespace(source=('library',), selected_playlists=[
            Playlist('Selected', [], ['retained', 'updated'], pid='selected')])
        session = NativeExportSession(target, 'dual', capture)
        copy = DualFileCopy(Path('other.wav'), Path('Music/other.wav'), 12, 'a' * 64, 'rockbox-media')
        rewrite = stock_ipod.StockMediaRewrite(Path('updated.wav'), Path('iPod_Control/updated.wav'),
                                               13, 'b' * 64, 14, 'c' * 64, 1)
        files = {
            '/Music/other.wav': dict(source='other', kind='rockbox-media', size=12, sha256=copy.sha256),
            '/Music/kept.wav': dict(source='retained', kind='rockbox-media', size=10, sha256='d' * 64),
            '/iPod_Control/updated.wav': dict(source='updated', kind='shared-stock-media',
                                              size=14, sha256=rewrite.sha256),
        }
        plan = SimpleNamespace(stock=SimpleNamespace(copies=(), rewrites=(rewrite,)),
            media_copies=(copy,), file_rewrites=(), manifest_payload=json.dumps(dict(files=files)),
            partial_track_sources={key: key for key in ('retained', 'updated', 'other')})
        worker = SimpleNamespace(_native_session_steps=session._assets(plan, session.initial))
        for index, name in enumerate(('other.wav', 'updated.wav'), 1):
            session.observe(worker, 'iPod song', index, 2, name)
            if index == 1:
                session.observe(worker, 'iPod song work', 1, 2, '')
            snapshot = session.model.snapshot()
            self.assertEqual((snapshot.active_ordinal, snapshot.known_total, snapshot.retained_tracks),
                             (index, 2, 1))
            self.assertEqual((snapshot.current_filename, snapshot.active_work_done), (name, int(index == 1)))
            self.assertIsNone(session.model.seal())
            session.observe(worker, 'iPod song verified', index, 2, name)
            self.assertEqual(session.model.snapshot().completed, index)
        self.assertIsNotNone(session.model.seal())


    def test_restored_audio_in_prior_playlist_reports_rewrite_once(self):
        from types import SimpleNamespace
        from desktop.ipod_export_session import NativeExportSession
        from soundbox.dual_ipod import commit_dual_ipod_sync
        from soundbox.operation_control import operation_scope
        from tests import test_dual_ipod as dual

        fixture = dual.DualIpodSyncTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        commit_dual_ipod_sync(fixture._plan())
        dual._wave(fixture.unsafe, 991, 900, width=3)
        selected = Playlist('Selected', [], ['safe'], pid='selected')
        fixture.library.playlists.append(selected)
        plan = fixture._plan(selected=[selected])
        self.assertEqual([item.source for item in plan.file_rewrites], [fixture.unsafe.resolve()])
        target = mock.Mock(path=str(fixture.ipod), _custody_id=None)
        target.identity.mount_epoch = 1
        target.progress.session_view = None
        capture = SimpleNamespace(source=('library',), selected_playlists=[selected])
        session = NativeExportSession(target, 'dual', capture)
        worker = SimpleNamespace(_native_session_steps=session._assets(plan, session.initial))
        events = []
        with operation_scope(Event(), lambda *event: events.append(event)):
            commit_dual_ipod_sync(plan)
        for event in events:
            session.observe(worker, *event)
        snapshot = session.model.snapshot()
        self.assertEqual(snapshot.current_filename, fixture.unsafe.name)
        self.assertEqual((snapshot.completed, snapshot.known_total, snapshot.retained_tracks), (1, 1, 1))
        self.assertIsNotNone(session.model.seal())
        with mock.patch.object(fixture.media_cache, 'plan', side_effect=AssertionError('rebuilt unchanged audio')):
            repeat = fixture._plan(selected=[selected])
        self.assertFalse(repeat.requires_commit)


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

    def _cloud_fixture(self, first=range(4)):
        from dataclasses import replace
        from soundbox import cloud_export
        f = self.fixture
        path = f.paths[0]
        (Path(path) / '.rockbox').mkdir()
        f.window._device_profiles[path] = replace(f.window._device_profiles[path],
            kind='dual_boot', has_rockbox=True, rockbox_export=True)
        tracks = []
        for n in range(6):
            key = f'cloud{n}'
            source = f.fixture.sources / (key + '.wav')
            fixtures._wave(source, 1900 + n * 100, 550)
            f.window.lib.tracks_by_id[key] = fixtures.Track(key, key, 'Artist', source.as_uri())
            tracks.append(key)
        sets = Playlist('Sets', ['Folder'], [*tracks, tracks[0]], pid='sets')
        f.window.lib.playlists.append(sets)
        f.window.__dict__['art_cache'] = f.window.art_cache.for_library(f.window.lib)
        f.window._sync_playlists_cache = None
        self.assertTrue(f.window._save_state(invalidate_views=False))
        read = []
        f.manager.read(path, f.window._device_profiles[path], after_result=read.append)
        f.until(lambda: bool(read))
        self.enterContext(mock.patch.object(cloud_export, 'is_cloud_storage_source',
                                           side_effect=lambda p: p.name.startswith('cloud')))
        self.enterContext(mock.patch.object(cloud_export, '_placeholder', return_value=True))
        # Stage known arrivals before exercising the real batch selector.
        # Other jobs can remain blocked through the first device readback.
        select = cloud_export.CloudExportReads.available
        def arrivals(owner, paths, *, limit):
            if limit == 4:
                for index in first:
                    owner._jobs[f.fixture.sources / f'cloud{index}.wav'].result(timeout=4)
            return select(owner, paths, limit=limit)
        self.enterContext(mock.patch.object(cloud_export.CloudExportReads, 'available', arrivals))
        return f, path, sets, f.manager.get(path)

    def test_local_missing_folder_and_bad_audio_finish_with_one_collapsed_report(self):
        import json
        from desktop.skipped_songs import SkippedSongsDialog, SongDisclosure
        from PySide6.QtWidgets import QPlainTextEdit, QPushButton
        f, path, _, target = self._cloud_fixture()
        gone = f.fixture.sources / 'Missing folder'
        keys = []
        for n in range(50):
            key = f'local{n}'
            source = gone / (key + '.wav')
            if n == 49:
                source = f.fixture.sources / 'damaged.wav'
                source.write_bytes(b'not a wave file')
            f.window.lib.tracks_by_id[key] = fixtures.Track(key, key, 'Artist', source.as_uri())
            keys.append(key)
        local = Playlist('Local', [], ['old', *keys, keys[0], 'new'], pid='local')
        f.window.lib.playlists.append(local)
        f.window.__dict__["art_cache"] = f.window.art_cache.for_library(f.window.lib)
        f.window._sync_playlists_cache = None
        self.assertTrue(f.window._save_state(invalidate_views=False))
        f.manager.dispatch('_begin_dual_ipod_sync', path, [local], preconfirmed=True, confirmed=True)
        f.until(lambda: target.request is None and not target.busy)
        self.assertNotIsInstance(target.result, Exception, f.messages)
        data = json.loads((Path(path) / '.soundbox/manifest.json').read_bytes())
        self.assertEqual(data['playlists']['local']['tracks'], ['old', 'new'])
        report, = f.window.findChildren(SkippedSongsDialog)
        self.addCleanup(report.close)
        f.app.processEvents()
        self.assertTrue(report.isVisible())
        self.assertEqual(len(report.findChildren(SongDisclosure)), 50)
        self.assertTrue(all(not button.isChecked() for button in report.buttons))
        self.assertEqual(report.findChildren(QPlainTextEdit), [])
        self.assertGreater(report.scroll.verticalScrollBar().maximum(), 0)
        self.assertLessEqual(report.height(), 430)
        self.assertEqual(report.buttons[49].reason, 'Couldn’t read audio')
        report.buttons[0].click()
        f.app.processEvents()
        self.assertEqual(sum(b.isChecked() for b in report.buttons), 1)
        path_view, = report.findChildren(QPlainTextEdit)
        self.assertEqual(path_view.toPlainText(), str(gone / 'local0.wav'))
        with mock.patch('desktop.skipped_songs.QApplication.clipboard') as clipboard:
            next(b for b in report.findChildren(QPushButton) if b.text() == 'Copy Path').click()
            clipboard.return_value.setText.assert_called_once_with(str(gone / 'local0.wav'))
        report.buttons[0].click()
        self.assertFalse(path_view.isVisible())
        scroll = report.scroll.verticalScrollBar()
        scroll.setValue(scroll.maximum())
        report.buttons[-1].click()
        f.app.processEvents()
        f.app.processEvents()
        last, = [row for row in report.findChildren(QPlainTextEdit) if row.isVisible()]
        self.assertEqual(last.toPlainText(), str(f.fixture.sources / 'damaged.wav'))
        self.assertLess(last.mapTo(report.scroll.viewport(), last.rect().bottomLeft()).y(), report.scroll.height())
        self.assertEqual(local.keys, ['old', *keys, keys[0], 'new'])

    def test_bad_cloud_tail_keeps_other_songs_and_reports_once_after_last_save(self):
        import json
        from desktop.skipped_songs import SkippedSongsDialog
        from soundbox import dual_ipod
        f, path, sets, target = self._cloud_fixture()
        (f.fixture.sources / 'cloud5.wav').write_bytes(b'invalid')
        commit = dual_ipod.commit_dual_ipod_sync
        calls = []
        def save(plan, **kwargs):
            calls.append(plan)
            return commit(plan, **kwargs)
        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', save):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], preconfirmed=True, confirmed=True)
            f.until(lambda: target.request is None and not target.busy)
        self.assertFalse(target.native_session.model.snapshot().errors, f.messages)
        self.assertGreaterEqual(len(calls), 2)
        data = json.loads((Path(path) / '.soundbox/manifest.json').read_bytes())
        self.assertEqual(data['playlists']['sets']['tracks'], [k for k in sets.keys if k != 'cloud5'])
        report, = f.window.findChildren(SkippedSongsDialog)
        self.addCleanup(report.close)
        button, = report.buttons
        self.assertEqual(button.title, 'cloud5')
        self.assertFalse(button.isChecked())
        self.assertLess(report.height(), 220)

    def test_stock_missing_local_song_keeps_other_entries_and_reports_path(self):
        from desktop.skipped_songs import SkippedSongsDialog
        f = self.fixture
        path = f.paths[0]
        read = []
        f.manager.read(path, f.window._device_profiles[path], after_result=read.append)
        f.until(lambda: bool(read))
        target = f.manager.get(path)
        source = f.window.lib.tracks_by_id['new'].path
        source.rename(source.with_suffix('.moved'))
        f.manager.dispatch('_begin_stock_ipod_sync', path, [f.fixture.playlist])
        f.until(lambda: target.request is None and not target.busy)
        self.assertNotIsInstance(target.result, Exception, f.messages)
        report, = f.window.findChildren(SkippedSongsDialog)
        self.addCleanup(report.close)
        self.assertEqual(len(report.buttons), 1)
        self.assertEqual(target.native_session.skipped.songs['new'].source, source)
        self.assertIn('old', target.native_session.plan.extension_track_sources)

    def test_entire_missing_folder_still_exports_sibling_playlist(self):
        import json
        from desktop.skipped_songs import SkippedSongsDialog
        f, path, sets, target = self._cloud_fixture()
        for n in range(6):
            source = f.fixture.sources / f'cloud{n}.wav'
            source.rename(source.with_suffix('.moved'))
        f.manager.dispatch('_begin_dual_ipod_sync', path, [sets, f.fixture.playlist],
                           preconfirmed=True, confirmed=True)
        f.until(lambda: target.request is None and not target.busy)
        self.assertNotIsInstance(target.result, Exception, f.messages)
        data = json.loads((Path(path) / '.soundbox/manifest.json').read_bytes())
        self.assertEqual(data['playlists']['stock-test']['tracks'], ['old', 'new'])
        report, = f.window.findChildren(SkippedSongsDialog)
        self.addCleanup(report.close)
        self.assertEqual(len(report.buttons), 6)

    def test_all_failed_cloud_tail_reports_and_keeps_initial_save(self):
        from desktop.skipped_songs import SkippedSongsDialog
        from soundbox import cloud_export
        import json
        f, path, sets, target = self._cloud_fixture()
        warm = cloud_export._warm
        def fetch(source, *args):
            if source.stem in ('cloud4', 'cloud5'):
                raise FileNotFoundError(2, 'File not found', str(source))
            return warm(source, *args)
        with mock.patch.object(cloud_export, '_warm', fetch):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], preconfirmed=True, confirmed=True)
            f.until(lambda: target.request is None and not target.busy)
        self.assertFalse(target.native_session.model.snapshot().errors, f.messages)
        data = json.loads((Path(path) / '.soundbox/manifest.json').read_bytes())
        self.assertEqual(data['playlists']['sets']['tracks'], [*sets.keys[:4], 'cloud0'])
        report, = f.window.findChildren(SkippedSongsDialog)
        self.addCleanup(report.close)
        self.assertEqual({b.title for b in report.buttons}, {'cloud4', 'cloud5'})
        self.assertFalse(target.native_session.incomplete_ids)

    def test_clean_ipod_drop_and_chooser_export_without_sync_prompt(self):
        import json
        from desktop import export_dialog
        f, path, sets, target = self._cloud_fixture()
        w = f.window
        local = Playlist('Local', [], ['old', 'new'], pid='local')
        w.lib.playlists.append(local)
        w._sync_playlists_cache = None
        self.assertTrue(w._save_state(invalidate_views=False))
        catalog = Path(path) / '.soundbox/manifest.json'
        self.assertFalse(w._device_primary_is_sync(path, 'dual_boot'))
        with mock.patch('desktop.ipod_playlist_preview._export_choice',
                        side_effect=AssertionError('Unexpected Sync prompt')) as ask:
            with mock.patch.object(w, '_resolve_jobs', return_value=[local]):
                w._on_device_drop(path, [('rbid', local.pid)])
            f.until(lambda: target.request is None and not target.busy)
            self.assertEqual(json.loads(catalog.read_bytes())['playlists']['local']['tracks'], local.keys)
            self.assertFalse(w._device_primary_is_sync(path, 'dual_boot'))
            chosen = dict(path=path, kind='dual_boot', token=target.identity.mount_token,
                          uuid=f.facts[path].volume_uuid, attachment=target.identity)
            with mock.patch.object(export_dialog, 'device_facts', side_effect=lambda p, **kw: f.facts[p]), \
                    mock.patch.object(export_dialog.ExportDialog, 'exec', return_value=1), \
                    mock.patch.object(export_dialog.ExportDialog, 'selection', return_value=([sets.pid], [chosen])):
                w._show_export_dialog(path)
            f.until(lambda: target.request is None and not target.busy)
            self.assertEqual(json.loads(catalog.read_bytes())['playlists']['sets']['tracks'], sets.keys)
            ask.assert_not_called()

    def test_drop_after_later_offers_cancel_export_only_and_combined_retry(self):
        import json
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QMessageBox
        from soundbox import dual_ipod
        f, path, sets, target = self._cloud_fixture()
        w = f.window
        local = Playlist('Local', [], ['old', 'new', 'old'], pid='local')
        w.lib.playlists.append(local)
        w._sync_playlists_cache = None
        self.assertTrue(w._save_state(invalidate_views=False))
        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=RuntimeError('stopped')):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], confirmed=True)
            f.until(lambda: target.request is None and not target.busy)
        self.assertTrue(f.manager.needs_sync(path))
        observed = []
        def choose(label):
            def click():
                box = next(b for b in w.findChildren(QMessageBox) if b.isVisible())
                observed.append((box.text(), box.informativeText()))
                button = next((b for b in box.buttons() if b.text().replace('&&', '&') == label), None)
                if button is None:
                    box.reject()
                else:
                    button.click()
            QTimer.singleShot(0, w, click)
            with mock.patch.object(w, '_resolve_jobs', return_value=[local]):
                w._on_device_drop(path, [('rbid', local.pid)])
            self.assertEqual(observed[-1], (f'Sync pending changes to {Path(path).name} with this export?',
                                             'Unfinished playlists\nSets'))
            f.until(lambda: target.request is None and not target.requests and not target.busy)
        catalog = Path(path) / '.soundbox/manifest.json'
        choose('Cancel')
        self.assertFalse(catalog.exists())
        choose('Export Only')
        self.assertEqual(set(json.loads(catalog.read_bytes())['playlists']), {'local'})
        self.assertTrue(f.manager.needs_sync(path))
        choose('Sync & Export')
        saved = json.loads(catalog.read_bytes())['playlists']
        self.assertEqual(saved['local']['tracks'], local.keys)
        self.assertEqual(saved['sets']['tracks'], sets.keys)
        self.assertFalse(f.manager.needs_sync(path), (f.messages, target.result))
        self.assertEqual(len(observed), 3)

    def test_sync_with_export_reconciles_changed_catalog_before_new_drop(self):
        import json
        f, path, sets, target = self._cloud_fixture()
        w = f.window
        local = Playlist('Local', [], ['old'], pid='local')
        w.lib.playlists.append(local)
        w._sync_playlists_cache = None
        self.assertTrue(w._save_state(invalidate_views=False))
        w._start_confirmed_dual_jobs(path, [local])
        f.until(lambda: target.request is None and not target.busy)
        local.keys.append('new')
        w._sync_playlists_cache = None
        self.assertTrue(w._save_state(invalidate_views=False))
        w._drift_cache[path] = 1
        with mock.patch('desktop.ipod_playlist_preview._export_choice', return_value='both') as ask, \
                mock.patch.object(w, '_resolve_jobs', return_value=[sets]):
            w._on_device_drop(path, [('rbid', sets.pid)])
            f.until(lambda: target.request is None and not target.requests and not target.busy)
            ask.assert_called_once()
        saved = json.loads((Path(path) / '.soundbox/manifest.json').read_bytes())['playlists']
        self.assertEqual(saved['local']['tracks'], local.keys, (target.result, f.messages))
        self.assertEqual(saved['sets']['tracks'], sets.keys, (target.result, f.messages))

    def test_export_chooser_does_not_follow_replaced_ipod_during_prompt(self):
        from soundbox.device_operations import DeviceSessionIdentity
        from desktop import export_dialog
        f, path, sets, target = self._cloud_fixture()
        w = f.window
        w._drift_cache[path] = 1
        def replace_mount(*args):
            w._disconnect_attachment(path)
            w._device_coordinator.observe(DeviceSessionIdentity(path, Path(path).stat().st_dev))
            return 'both'
        def selection(dialog):
            return [sets.pid], [dict(path=path, kind='dual_boot', token=target.identity.mount_token,
                uuid=f.facts[path].volume_uuid, attachment=target.identity)]
        with mock.patch.object(export_dialog, 'device_facts', side_effect=lambda p, **kw: f.facts[p]), \
                mock.patch.object(export_dialog.ExportDialog, 'exec', return_value=1), \
                mock.patch.object(export_dialog.ExportDialog, 'selection', selection), \
                mock.patch('desktop.ipod_playlist_preview._export_choice', side_effect=replace_mount) as ask, \
                mock.patch.object(f.manager, 'dispatch') as dispatch:
            w._show_export_dialog(path)
            ask.assert_called_once()
            dispatch.assert_not_called()

    def test_stock_destination_eio_blocks_same_attachment_and_keeps_selection(self):
        import errno
        from soundbox import device_staging
        f = self.fixture
        path = f.paths[0]
        target = f.manager.get(path)
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_fs', return_value='msdos'))
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_facts', return_value=f.facts[path]))
        reads = []
        f.manager.read(path, f.window._device_profiles[path], after_result=reads.append)
        f.until(lambda: bool(reads))
        self.assertEqual(reads, [None])
        failure = device_staging.DestinationWriteError(errno.EIO, 'device offline')
        with mock.patch.object(device_staging.NewFilePublication, 'publish', side_effect=failure) as publish:
            f.window._begin_stock_ipod_sync(path, [f.fixture.playlist])
            f.until(lambda: target.request is None and not target.busy)
        self.assertEqual(publish.call_count, 1, (target.result, f.messages))
        self.assertEqual(f.window._ipod_write_failures[path], target.identity)
        self.assertTrue(f.manager.needs_sync(path))
        self.assertFalse(f.manager.dispatch('_begin_stock_ipod_sync', path, [f.fixture.playlist]))
        self.assertFalse(f.manager.owned(path))
        self.assertLess(target.progress.value(), 1000)

    def test_stock_export_only_leaves_other_playlist_edits_pending(self):
        f = self.fixture
        path, w = f.paths[0], f.window
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_fs', return_value='msdos'))
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_facts', return_value=f.facts[path]))
        reads = []
        f.manager.read(path, w._device_profiles[path], after_result=reads.append)
        f.until(lambda: bool(reads))
        target = f.manager.get(path)
        original = f.fixture.playlist
        added = Playlist('Additional', [], ['new'], pid='additional')
        w.lib.playlists.append(added)
        w._sync_playlists_cache = None
        self.assertTrue(w._save_state(invalidate_views=False))
        w._begin_stock_ipod_sync(path, [original])
        f.until(lambda: target.request is None and not target.busy)
        count = len(original.effective_keys)
        original.keys.append('old')
        w._sync_playlists_cache = None
        self.assertTrue(w._save_state(invalidate_views=False))
        for choice, expected in [('only', count), ('both', count + 1)]:
            w._drift_cache[path] = 1
            with mock.patch('desktop.ipod_playlist_preview._export_choice', return_value=choice) as ask, \
                    mock.patch.object(w, '_resolve_jobs', return_value=[added]):
                w._on_device_drop(path, [('rbid', added.pid)])
                f.until(lambda: target.request is None and not target.busy)
                ask.assert_called_once()
            self.assertNotIsInstance(target.result, Exception, f.messages)
            lists = {p.title: len(p.entries) for p in w._stock_view_cache[path][0].playlists}
            self.assertEqual(lists[added.name], 1)
            self.assertEqual(lists[original.name], expected)

    def test_failed_selection_shows_sync_and_asks_once_per_attachment(self):
        from soundbox import dual_ipod
        from soundbox.device_operations import DeviceSessionIdentity
        f, path, sets, target = self._cloud_fixture()
        w = f.window
        w._current_device_path = path
        w._current_device_role = ''
        w._on_stock_device_view(path, w._stock_view_cache[path])
        pages = w.stock_ipod_pages
        tree = pages.playlist_tree

        def pending():
            return [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())
                    if tree.topLevelItem(i).text(2) == 'Needs Sync']

        def reconnect():
            w._disconnect_attachment(path)
            w._device_coordinator.observe(DeviceSessionIdentity(path, Path(path).stat().st_dev))
            owner = f.manager.get(path)
            reads = []
            f.manager.read(path, w._device_profiles[path], after_result=reads.append)
            f.until(lambda: bool(reads))
            self.assertEqual(reads, [None])
            f.until(lambda: owner.sync_prompt is not None)
            return owner

        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=RuntimeError('writer stopped')):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], confirmed=True)
            f.until(lambda: target.request is None and not target.busy)
        self.assertTrue(f.manager.needs_sync(path))
        self.assertEqual(pending(), [sets.name])
        self.assertEqual(pages._managed_playlist_order(), pages._committed_playlist_order)
        self.assertEqual((w.device_sync_btn.text(), pages.sync_playlist_button.text()), ('Sync', 'Sync'))
        self.assertIsNone(target.sync_prompt)
        owner = reconnect()
        self.assertIn(sets.name, owner.sync_prompt.informativeText())
        owner.sync_prompt.defaultButton().click()
        reads = []
        f.manager.read(path, w._device_profiles[path], after_result=reads.append)
        f.until(lambda: bool(reads))
        self.assertIsNone(owner.sync_prompt)
        self.assertEqual(pending(), [sets.name])
        self.assertFalse(f.manager.owned(path))
        old = reconnect()
        owner = reconnect()
        self.assertIsNone(old.sync_prompt)
        next(b for b in owner.sync_prompt.buttons() if b.text() == 'Sync').click()
        f.until(lambda: owner.request is None and not owner.busy and owner.result is not None)
        self.assertFalse(f.manager.needs_sync(path), (owner.result, f.messages))
        self.assertEqual(pending(), [])
        self.assertEqual((w.device_sync_btn.text(), pages.sync_playlist_button.text()), ('Export', 'Export'))

    def test_device_write_failure_stops_refresh_and_sync_resumes_after_remount(self):
        import errno
        import json
        import os
        from soundbox import device_staging
        from soundbox.device_operations import DeviceSessionIdentity
        from tests.test_dual_ipod import _wave
        f, path, sets, target = self._cloud_fixture()
        for n in range(6):
            _wave(f.fixture.sources / f'cloud{n}.wav', 1900 + n * 100, 550, width=3)
        local = Playlist('Local', [], ['new', 'old', 'new'], pid='local')
        f.window.lib.playlists.append(local)
        f.window._sync_playlists_cache = None
        self.assertTrue(f.window._save_state(invalidate_views=False))
        f.manager.dispatch('_begin_dual_ipod_sync', path, [f.fixture.playlist], confirmed=True)
        f.until(lambda: target.request is None and not target.busy)
        catalog = Path(path) / '.soundbox/manifest.json'
        baseline = catalog.read_bytes()
        publish = device_staging.NewFilePublication.publish
        sync = os.fsync
        attempts = []
        blocked, release = Event(), Event()
        reads = []
        def interrupt(publication):
            if publication.destination.is_relative_to(Path(path) / 'Music'):
                attempts.append(publication.destination)
                if len(attempts) == 2:
                    blocked.set()
                    if not release.wait(10):
                        raise AssertionError('Timed out waiting for queued refresh')
                    def fail(fd):
                        if fd == publication.handle:
                            raise OSError(errno.EIO, 'simulated device failure')
                        return sync(fd)
                    with mock.patch.object(os, 'fsync', fail):
                        return publish(publication)
            return publish(publication)
        with mock.patch.object(device_staging.NewFilePublication, 'publish', interrupt), \
                mock.patch.object(target, '_refresh_device_surfaces', wraps=target._refresh_device_surfaces) as refresh:
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets, local], preconfirmed=True, confirmed=True)
            try:
                f.until(blocked.is_set)
                f.manager.read(path, after_result=reads.append)
                self.assertIn(path, target._stock_view_pending)
            finally:
                release.set()
            f.until(lambda: target.request is None and not target.busy)
            refresh.assert_not_called()
            self.assertFalse(f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], confirmed=True))
        f.until(lambda: len(reads) == 1)
        f.manager.read(path, after_result=reads.append)
        self.assertIsNone(target._stock_view_worker)
        f.until(lambda: len(reads) == 2)
        for error in reads:
            self.assertIn('Reconnect the iPod', str(error))
        self.assertEqual(len(attempts), 2)
        self.assertTrue(target.result.device_write_interrupted)
        self.assertFalse(f.manager.owned(path))
        self.assertEqual(catalog.read_bytes(), baseline)
        self.assertTrue(f.manager.needs_sync(path))
        self.assertLess(target.progress.value(), 1000)
        self.assertIn('use Sync', str(f.messages))
        self.assertNotIn('Final device refresh also failed', str(f.messages))
        f.window._disconnect_attachment(path)
        f.window._device_coordinator.observe(DeviceSessionIdentity(path, Path(path).stat().st_dev))
        target = f.manager.get(path)
        read = []
        f.manager.read(path, f.window._device_profiles[path], after_result=read.append)
        f.until(lambda: bool(read))
        self.assertTrue(f.manager.needs_sync(path))
        f.window._sync_device(path)
        f.until(lambda: target.request is None and not target.busy and target.result is not None)
        self.assertFalse(f.manager.needs_sync(path), (target.result, f.messages))
        self.assertEqual(target.result.recovered_media, 1)
        self.assertEqual(target.result.copied_media, 5)
        self.assertEqual(json.loads(catalog.read_bytes())['playlists']['sets']['tracks'], sets.keys)
        self.assertEqual(json.loads(catalog.read_bytes())['playlists']['local']['tracks'], local.keys)
        self.assertEqual(target.progress.value(), 1000)

    def test_desktop_retry_adopts_one_rockbox_file_and_copies_remaining_media(self):
        self._desktop_retry(damaged=False)

    def test_desktop_retry_routes_bad_copy_and_publishes_queued_playlist(self):
        self._desktop_retry(damaged=True)

    def test_retry_footer_follows_redirected_song_and_ordinary_copy(self):
        self._desktop_retry(damaged=True, queue=False)

    def _desktop_retry(self, *, damaged, queue=True):
        from dataclasses import replace
        import hashlib
        import json
        from soundbox import dual_ipod
        from tests.test_dual_ipod import _wave
        from desktop.device_progress import IpodPendingCounts
        f = self.fixture
        path = f.paths[0]
        root = Path(path)
        (root / '.rockbox').mkdir()
        f.window._device_profiles[path] = replace(f.window._device_profiles[path],
            kind='dual_boot', has_rockbox=True, rockbox_export=True)
        for key in ('landed', 'remaining'):
            source = f.fixture.sources / (key + '.wav')
            _wave(source, 1323, 300 if key == 'landed' else 400, width=3)
            f.window.lib.tracks_by_id[key] = fixtures.Track(key, key, 'Fixture', source.as_uri())
        sets = Playlist('Sets', [], ['landed', 'remaining'], pid='sets')
        f.window.lib.playlists.append(sets)
        f.window.__dict__['art_cache'] = f.window.art_cache.for_library(f.window.lib)
        f.window._sync_playlists_cache = None
        self.assertTrue(f.window._save_state(invalidate_views=False))
        read = []
        f.manager.read(path, f.window._device_profiles[path], after_result=read.append)
        f.until(lambda: bool(read))
        target = f.manager.get(path)
        def export(row):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [row], preconfirmed=True, confirmed=True)
            f.until(lambda: target.request is None and not target.busy)
        export(f.fixture.playlist)
        manifest = root / '.soundbox/manifest.json'
        baseline = manifest.read_bytes()
        digest = hashlib.sha256(baseline).hexdigest()
        extra = Playlist('Additional', [], ['remaining', 'landed'], pid='extra')
        if damaged:
            # The export can retire before its device identity preference finishes saving.
            f.until(lambda: not f.window._state_committer.pending)
            f.window.lib.playlists.append(extra)
            f.window._sync_playlists_cache = None
            self.assertTrue(f.window._save_state(invalidate_views=False))
        occupied = {}
        def interrupt(plan, **kwargs):
            item = next(row for row in plan.media_copies if row.source.stem == 'landed')
            prepared = plan.rockbox_media_cache.materialize(item.media_plan)
            try:
                landed = root / item.relative_path
                landed.parent.mkdir(parents=True, exist_ok=True)
                data = bytearray(prepared.payload.read_bytes())
                if damaged:
                    data[len(data)//2] ^= 1
                    occupied[landed] = bytes(data)
                landed.write_bytes(data)
            finally:
                plan.rockbox_media_cache.discard(prepared)
            recovery = root / '.soundbox/dual-recovery' / f'20260802-120000-{digest[:12]}'
            recovery.mkdir(parents=True)
            (recovery / 'plan.json').write_text(json.dumps(plan.summary()))
            raise OSError('interrupted after first file')
        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=interrupt):
            export(sets)
        self.assertIn('interrupted after first file', str(target.result))
        self.assertEqual(manifest.read_bytes(), baseline)
        self.assertTrue(f.manager.needs_sync(path))
        observed = []
        from_plan = IpodPendingCounts.from_plan
        def capture_counts(plan):
            counts = from_plan(plan)
            observed.append(counts)
            return counts
        with mock.patch.object(IpodPendingCounts, 'from_plan', side_effect=capture_counts), \
                mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', wraps=dual_ipod.commit_dual_ipod_sync) as commit:
            if damaged and not queue:
                samples = []
                bar = target.progress
                apply = bar.apply_snapshot
                def record(snapshot):
                    accepted = apply(snapshot)
                    if accepted and snapshot.has_plan and bar.value() < 1000:
                        samples.append((snapshot.completed, bar.session_view.counter, bar.value()))
                    return accepted
                with mock.patch.object(bar, 'apply_snapshot', side_effect=record):
                    export(sets)
                self.assertNotIsInstance(target.result, Exception, f.messages)
                self.assertTrue(any(n == 1 and counter == '1/2' and 100 < value < 990
                                    for n, counter, value in samples), samples[-8:])
                self.assertIn((2, '2/2', 990), samples)
                self.assertEqual(bar.value(), 1000)
                return
            if damaged:
                entered, release = Event(), Event()
                verify = dual_ipod.InterruptedFileVerifier.verify
                def pause(verifier, *args, **kwargs):
                    entered.set()
                    if not release.wait(10):
                        raise AssertionError('Missing queued playlist')
                    return verify(verifier, *args, **kwargs)
                with mock.patch.object(dual_ipod.InterruptedFileVerifier, 'verify', pause):
                    f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], preconfirmed=True, confirmed=True)
                    try:
                        f.until(entered.is_set)
                        f.manager.dispatch('_begin_dual_ipod_sync', path, [extra], preconfirmed=True, confirmed=True)
                    finally:
                        release.set()
                    f.until(lambda: target.request is None and not target.busy)
                self.assertEqual(commit.call_count, 2, (target.result, f.messages))
                catalog = json.loads(manifest.read_bytes())
                self.assertEqual(catalog['playlists']['extra']['tracks'], extra.keys)
                self.assertEqual(catalog['playlists']['sets']['tracks'], sets.keys)
                for old, data in occupied.items():
                    self.assertEqual(old.read_bytes(), data)
                    self.assertNotIn('/' + str(old.relative_to(root)), catalog['files'])
                self.assertFalse(f.manager.needs_sync(path))
                self.assertFalse(f.manager.owned(path))
                self.assertEqual(target.progress.value(), 1000)
                self.assertEqual(target.progress.session_view.counter, '2/2')
                return
            export(sets)
        commit.assert_called_once()
        plan = commit.call_args.args[0]
        counts, = observed
        self.assertEqual(len(counts.unmeasured), 1)
        self.assertEqual(len(counts.steps), 1)
        self.assertEqual(len(plan.file_adoptions), 1)
        self.assertEqual([item.source.stem for item in plan.media_copies], ['remaining'])
        self.assertEqual(json.loads(manifest.read_bytes())['playlists']['sets']['tracks'], sets.keys)
        self.assertFalse(f.manager.needs_sync(path))
        self.assertFalse(f.manager.owned(path))
        self.assertEqual(target.progress.value(), 1000)

    def test_stock_planner_launch_failure_keeps_saved_request(self):
        from desktop.workers import OneShotTask
        f = self.fixture
        path = f.paths[0]
        read = []
        f.manager.read(path, f.window._device_profiles[path], after_result=read.append)
        f.until(lambda: bool(read))
        target = f.manager.get(path)
        start = OneShotTask.start
        def launch(task, *args, **kwargs):
            if task is target._stock_plan_worker:
                raise RuntimeError('planner launch failed')
            return start(task, *args, **kwargs)
        with mock.patch.object(OneShotTask, 'start', launch):
            f.manager.dispatch('_begin_stock_ipod_sync', path, [f.fixture.playlist])
            f.until(lambda: target.request is None and not target.busy)
        self.assertIn('planner launch failed', str(target.result))
        self.assertTrue(f.manager.needs_sync(path))
        self.assertFalse(f.manager.owned(path))
        self.assertLess(target.progress.value(), 1000)

    def test_stock_session_asset_failure_releases_target_and_keeps_intention(self):
        from desktop.ipod_export_session import NativeExportSession
        f = self.fixture
        path = f.paths[0]
        read = []
        f.manager.read(path, f.window._device_profiles[path], after_result=read.append)
        f.until(lambda: bool(read))
        target = f.manager.get(path)
        with mock.patch.object(NativeExportSession, '_assets', side_effect=ValueError('bad plan assets')), \
                mock.patch.object(stock_ipod, 'commit_stock_ipod_sync') as commit:
            f.manager.dispatch('_begin_stock_ipod_sync', path, [f.fixture.playlist])
            f.until(lambda: target.request is None and not target.busy)
            commit.assert_not_called()
        self.assertIn('bad plan assets', str(target.result))
        self.assertTrue(f.manager.needs_sync(path))
        self.assertFalse(f.manager.owned(path))
        self.assertLess(target.progress.value(), 1000)

    def test_cloud_cleanup_launch_failure_drains_once_without_restarting(self):
        from desktop.workers import OneShotTask
        from soundbox.cloud_export import CloudExportReads
        f, path, sets, target = self._cloud_fixture()
        attempts = []
        start = OneShotTask.start
        def launch(task, *args, **kwargs):
            if getattr(task.fn, '__func__', None) is CloudExportReads.close:
                attempts.append(task)
                if len(attempts) == 1:
                    raise RuntimeError('cleanup thread unavailable')
            return start(task, *args, **kwargs)
        with mock.patch.object(OneShotTask, 'start', launch):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], preconfirmed=True, confirmed=True)
            f.until(lambda: target.request is None and not target.busy)
        self.assertEqual(len(attempts), 1)
        self.assertFalse(target.native_session.cloud_reads.active)
        self.assertFalse(f.manager.owned(path))
        self.assertFalse(f.manager.needs_sync(path))
        self.assertEqual(target.progress.value(), 1000)

    def test_retired_copy_timer_cannot_start_an_unowned_writer(self):
        from desktop.workers import ProgressTask
        from soundbox import dual_ipod
        f, path, sets, target = self._cloud_fixture()
        coordinator = f.window._device_coordinator
        allowed = coordinator.copy_allowed
        render = target._update_device_action_state
        refused = []
        def copy_allowed(command, **kwargs):
            if command.intent == 'commit':
                return bool(refused)
            return allowed(command, **kwargs)
        def refresh():
            if isinstance(target._dual_commit_worker, ProgressTask) and not refused:
                refused.append(True)
                raise RuntimeError('queued setup failed')
            return render()
        with mock.patch.object(coordinator, 'copy_allowed', side_effect=copy_allowed), \
                mock.patch.object(target, '_update_device_action_state', side_effect=refresh), \
                mock.patch.object(dual_ipod, 'commit_dual_ipod_sync') as commit:
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], preconfirmed=True, confirmed=True)
            f.until(lambda: target.request is None and not target.busy)
            commit.assert_not_called()
        self.assertTrue(refused)
        self.assertIn('queued setup failed', str(target.result))
        self.assertTrue(f.manager.needs_sync(path))
        self.assertFalse(f.manager.owned(path))

    def test_dual_writer_launch_failure_does_not_leave_session_at_ten_percent(self):
        from desktop.workers import ProgressTask
        from soundbox import dual_ipod
        f, path, sets, target = self._cloud_fixture()
        start = ProgressTask.start
        launches = []
        def launch(task):
            if task is target._dual_commit_worker:
                launches.append(task.log_label)
                raise RuntimeError('writer launch failed')
            return start(task)
        with mock.patch.object(ProgressTask, 'start', launch), \
                mock.patch.object(dual_ipod, 'commit_dual_ipod_sync') as commit:
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], preconfirmed=True, confirmed=True)
            f.until(lambda: target.request is None and not target.busy)
            self.assertEqual(launches, ['Dual iPod commit'])
            commit.assert_not_called()
        self.assertIn('writer launch failed', str(target.result))
        self.assertEqual(target.result.recovery_status, 'not needed')
        self.assertTrue(f.manager.needs_sync(path))
        self.assertFalse(f.manager.owned(path))
        self.assertFalse(target.native_session.cloud_reads.active)
        self.assertLess(target.progress.value(), 1000)

    def test_cloud_successor_setup_failure_keeps_verified_batch_and_pending_request(self):
        import json
        from desktop.ipod_exports import PENDING
        f, path, sets, target = self._cloud_fixture()
        start = target._commit_dual_ipod_plan
        attempts = []
        def launch(*args, **kwargs):
            attempts.append(args[1])
            if len(attempts) == 2:
                raise RuntimeError('successor setup failed')
            return start(*args, **kwargs)
        with mock.patch.object(target, '_commit_dual_ipod_plan', side_effect=launch):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], preconfirmed=True, confirmed=True)
            f.until(lambda: target.request is None and not target.busy)
        self.assertEqual(len(attempts), 2)
        self.assertIn('successor setup failed', str(target.native_session.model.snapshot().errors))
        self.assertTrue(f.manager.needs_sync(path))
        self.assertFalse(f.manager.owned(path))
        self.assertFalse(target.native_session.cloud_reads.active)
        self.assertLess(target.progress.value(), 1000)
        pending, = f.window.settings[PENDING].values()
        self.assertEqual(pending['selection'][0]['keys'], sets.keys)
        catalog = json.loads((Path(path) / '.soundbox/manifest.json').read_bytes())
        self.assertEqual(catalog['playlists']['sets']['tracks'], [*sets.keys[:4], 'cloud0'])

    def test_cloud_folder_starts_copy_before_last_download_and_restores_occurrences(self):
        import json
        from soundbox import cloud_export, dual_ipod
        f, path, sets, target = self._cloud_fixture(range(1, 5))
        entered, release, fetching = Event(), Event(), Event()
        f.releases.append(release)
        real = dual_ipod.commit_dual_ipod_sync
        warm = cloud_export._warm
        plans = []
        def commit(plan, *args, **kwargs):
            plans.append(plan)
            result = real(plan, *args, **kwargs)
            if len(plans) == 1:
                entered.set()
                if not release.wait(6):
                    raise AssertionError('First batch writer never released')
            return result
        def fetch(source, stopped, *args):
            if source.stem in {'cloud0', 'cloud5'}:
                fetching.set()
                if not release.wait(6):
                    raise AssertionError('Last download never released')
            return warm(source, stopped, *args)
        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=commit), \
                mock.patch.object(cloud_export, '_warm', side_effect=fetch):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets, f.fixture.playlist],
                               preconfirmed=True, confirmed=True)
            f.until(lambda: (entered.is_set() and fetching.is_set()) or target.request is None)
            self.assertTrue(entered.is_set() and fetching.is_set(), (target.result, f.messages))
            first = json.loads((Path(path) / '.soundbox/manifest.json').read_bytes())['playlists']
            self.assertEqual(first['stock-test']['tracks'], ['old', 'new'])
            self.assertEqual(first['sets']['tracks'], sets.keys[1:5])
            f.until(lambda: target.native_session.model.snapshot().completed > 0)
            self.assertFalse(target.progress.session_view.uncertain)
            self.assertGreater(target.progress.value(), 100)
            self.assertLess(target.progress.value(), 990)
            self.assertTrue(target._dual_commit_worker.isRunning())
            release.set()
            f.until(lambda: target.request is None and not target.busy)
        self.assertFalse(target.native_session.model.snapshot().errors, f.messages)
        self.assertEqual(len(plans), 2)
        self.assertEqual(len(plans[-1].stock.copies), 2)
        self.assertFalse(f.manager.needs_sync(path))
        data = json.loads((Path(path) / '.soundbox/manifest.json').read_bytes())
        self.assertEqual(data['playlists']['sets']['tracks'], sets.keys)
        self.assertEqual(data['playlist_order'], ['sets', 'stock-test'])
        self.assertFalse(target.native_session.cloud_reads._held)

    def test_separate_local_playlist_runs_between_cloud_batches(self):
        import json
        from soundbox import dual_ipod, cloud_export
        f, path, sets, target = self._cloud_fixture()
        entered, release = Event(), Event()
        f.releases.append(release)
        warm = cloud_export._warm
        real = dual_ipod.commit_dual_ipod_sync
        plans = []
        def commit(plan, *args, **kwargs):
            plans.append(json.loads(plan.manifest_payload)['playlists'])
            return real(plan, *args, **kwargs)
        def fetch(source, stopped, *args):
            entered.set()
            if not release.wait(6):
                raise AssertionError('Initial download never released')
            return warm(source, stopped, *args)
        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=commit), \
                mock.patch.object(cloud_export, '_warm', side_effect=fetch):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], preconfirmed=True, confirmed=True)
            f.until(entered.is_set)
            f.manager.dispatch('_begin_dual_ipod_sync', path, [f.fixture.playlist], preconfirmed=True, confirmed=True)
            release.set()
            f.until(lambda: target.request is None and not target.busy)
        self.assertFalse(target.native_session.model.snapshot().errors, f.messages)
        self.assertEqual(len(plans), 3, (target.result, f.messages))
        self.assertEqual(plans[1]['stock-test']['tracks'], ['old', 'new'])
        self.assertNotIn('cloud5', plans[1]['sets']['tracks'])
        self.assertEqual(plans[2]['sets']['tracks'], sets.keys)
        self.assertFalse(f.manager.needs_sync(path))

    def test_cloud_tail_failure_keeps_full_request_and_earlier_readback(self):
        import json
        from desktop.ipod_exports import PENDING
        from soundbox import dual_ipod
        f, path, sets, target = self._cloud_fixture()
        original = dual_ipod._filtered_playlists
        def missing(library, rows, **kwargs):
            effective, absent, unsupported = original(library, rows, **kwargs)
            for row in effective:
                if 'cloud4' in row.keys:
                    row.keys.remove('cloud4')
            return effective, absent, unsupported
        with mock.patch.object(dual_ipod, '_filtered_playlists', side_effect=missing):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], preconfirmed=True, confirmed=True)
            f.until(lambda: target.request is None and not target.busy)
        self.assertIn('cloud file became unavailable', str(target.native_session.model.snapshot().errors))
        self.assertTrue(f.manager.needs_sync(path))
        self.assertLess(target.progress.value(), 1000)
        pending, = f.window.settings[PENDING].values()
        self.assertEqual(pending['selection'][0]['keys'], sets.keys)
        manifest = json.loads((Path(path) / '.soundbox/manifest.json').read_bytes())
        self.assertEqual(manifest['playlists']['sets']['tracks'], [*sets.keys[:4], 'cloud0'])
        self.assertFalse(target.native_session.cloud_reads._held)

    def test_cancel_between_cloud_batches_leaves_full_request(self):
        from desktop.ipod_exports import PENDING
        from soundbox import cloud_export
        f, path, sets, target = self._cloud_fixture()
        entered, release = Event(), Event()
        f.releases.append(release)
        original = cloud_export._warm
        def blocked(source, stopped, *args):
            if source.stem in {'cloud4', 'cloud5'}:
                entered.set()
                if not release.wait(6):
                    raise AssertionError('Blocked cloud fetch never released')
            return original(source, stopped, *args)
        with mock.patch.object(cloud_export, '_warm', side_effect=blocked):
            f.manager.dispatch('_begin_dual_ipod_sync', path, [sets], preconfirmed=True, confirmed=True)
            f.until(lambda: entered.is_set() and target.native_session.deferred is not None)
            target.cancel()
            release.set()
            f.until(lambda: target.request is None and not target.busy)
        self.assertTrue(f.manager.needs_sync(path))
        pending, = f.window.settings[PENDING].values()
        self.assertEqual(pending['selection'][0]['keys'], sets.keys)
        self.assertFalse(target.native_session.cloud_reads._held)
        self.assertLess(target.progress.value(), 1000)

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
            first_id = target._custody_id

            def held(*args, **kwargs):
                # A queued preference can commit while the copy is held.
                if stage in ('ack', 'admission'):
                    additions, removals = args[0].edits()
                    if stage == 'ack':
                        matches = ('settings', PENDING, first_id) in removals
                    else:
                        matches = any(len(key) == 3 and key[:2] == ('settings', PENDING)
                                      and key[2] != first_id
                                      for key in additions)
                    if not matches:
                        return original(*args, **kwargs)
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
        with w._state_repository.area.lock:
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

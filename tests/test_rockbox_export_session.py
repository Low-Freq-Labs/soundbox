"""Continuous standalone Rockbox exports through actual isolated desktop routes."""
from collections import Counter
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from threading import Event
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from desktop.devices import DeviceFacts
from soundbox.device_operations import DeviceSessionIdentity
from soundbox.device_profile import DeviceProfile
from soundbox.library import Playlist, Track
from soundbox.manifest import playlist_key
from tests import test_ipod_target_integration as desktop_support


class StandaloneRockboxSessions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.case = desktop_support.NativeTargetIntegration()
        self.case.app = self.app
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.window = self.case.window
        self.enterContext(mock.patch('desktop.app.QMessageBox.information',
            side_effect=lambda *args:self.case.messages.append(args[1:])))
        self.manager = self.case.manager
        self.target_path = self.case.fixture.base.resolve()/'ROCKBOX'
        self.target_path.mkdir()
        (self.target_path/'.rockbox').mkdir()
        self.path = str(self.target_path)
        identity = DeviceSessionIdentity(self.path, self.target_path.stat().st_dev)
        self.window._device_coordinator.observe(identity)
        self.window._device_mount_tokens[self.path] = identity.mount_token
        self.case.facts[self.path] = DeviceFacts(volume_uuid='generated-standalone-rockbox',
            filesystem_name='msdos', writable=True, free_bytes=900_000_000,
            capacity_bytes=1_000_000_000, device_identifier='disk90003s1')
        self.window._device_profiles[self.path] = DeviceProfile('rockbox', 'Rockbox', 'msdos',
            True, False, True, False, False)
        source = self.case.fixture.sources.resolve()/'third.wav'
        desktop_support.fixture_support._wave(source, 1764, 300)
        self.window.lib.tracks_by_id['third'] = Track('third', 'Third', 'Fixture Artist', source.as_uri())
        self.base = self.case.fixture.playlist
        self.addition = Playlist('Additional', [], ['new', 'third', 'new'], pid='additional')
        self.window.lib.playlists.append(self.addition)
        self.window._apply_loaded_library()
        self.collection = self.window._view_playlist('collection')
        self.collection_key = playlist_key(self.collection)
        self.assertTrue(self.window._save_state(invalidate_views=False))
        self.target = self.manager.get(self.path)
        self.preparations = []
        real_prepare = self.target.rockbox_media_cache.prepare
        def prepare(source, *args, **kwargs):
            self.preparations.append(Path(source).name)
            return real_prepare(source, *args, **kwargs)
        self.enterContext(mock.patch.object(self.target.rockbox_media_cache, 'prepare', side_effect=prepare))
        self.progress_values = []
        self.target.progress.valueChanged.connect(self.progress_values.append)
        self.before = {str(track.path):track.path.read_bytes() for track in self.window.lib.tracks_by_id.values()}

    def until(self, condition):
        self.case.until(condition)

    def start(self):
        self.assertTrue(self.window._begin_rockbox_ipod_sync(self.path, [self.base]))

    def add(self, rows):
        self.assertTrue(self.window._begin_rockbox_ipod_sync(self.path, rows))

    def hold_phase(self, stage='Rockbox song', ordinal=2):
        from soundbox import sync
        entered, release = Event(), Event()
        self.case.releases.append(release)
        actual = sync.phase_progress
        def phase(name, done, total, label):
            actual(name, done, total, label)
            if name == stage and done == ordinal and not entered.is_set():
                entered.set()
                if not release.wait(6):
                    raise AssertionError('Generated Rockbox copy was not released')
        self.enterContext(mock.patch.object(sync, 'phase_progress', side_effect=phase))
        return entered, release

    def finished(self):
        return self.target.request is None and not self.target.busy

    def durable_pending(self):
        from desktop.ipod_exports import PENDING
        from soundbox.state_repository import read_state
        return read_state(self.window._state_repository.path)['settings'].get(PENDING, {})

    def assert_content(self, expected, *, intended=None):
        manifest = json.loads((self.target_path/'.soundbox/manifest.json').read_bytes())
        self.assertEqual(set(manifest['playlists']), set(expected))
        for key, identities in expected.items():
            self.assertEqual(manifest['playlists'][key]['tracks'], (intended or expected)[key])
        audio = {path:row for path,row in manifest['files'].items() if row.get('kind') == 'track'}
        self.assertEqual(len(audio), len(set(identity for rows in expected.values() for identity in rows)))
        for path, row in audio.items():
            actual = self.target_path/path.lstrip('/')
            self.assertTrue(actual.is_file())
            self.assertEqual(hashlib.sha256(actual.read_bytes()).hexdigest(), row['sha256'])
        by_source = {str(track.path.resolve()):identity for identity,track in self.window.lib.tracks_by_id.items()}
        path_ids = {path:by_source[row['source']] for path,row in audio.items()}
        for key, identities in expected.items():
            playlists = [(path,row) for path,row in manifest['files'].items()
                         if row.get('kind') == 'playlist' and row.get('source') == key]
            self.assertTrue(playlists)
            for path, _row in playlists:
                rows = [line for line in (self.target_path/path.lstrip('/')).read_text().splitlines()
                        if line and not line.startswith('#')]
                self.assertEqual([path_ids[line] for line in rows], identities)
        for path, before in self.before.items():
            self.assertEqual(Path(path).read_bytes(), before)
        return manifest

    def test_sync_with_drop_refreshes_existing_rockbox_playlist(self):
        self.start()
        self.until(lambda: self.target.request is None and not self.target.busy)
        self.base.keys.append('old')
        self.window._sync_playlists_cache = None
        self.assertTrue(self.window._save_state(invalidate_views=False))
        self.window._drift_cache[self.path] = 1
        with mock.patch('desktop.ipod_playlist_preview._export_choice', return_value='both') as ask, \
                mock.patch.object(self.window, '_resolve_jobs', return_value=[self.addition]):
            self.window._on_device_drop(self.path, [('rbid', self.addition.pid)])
            self.until(lambda: self.target.request is None and not self.target.requests and not self.target.busy)
            ask.assert_called_once()
        self.assertFalse(self.case.messages, self.case.messages)
        data = json.loads((self.target_path / '.soundbox/manifest.json').read_bytes())
        for row in (self.base, self.addition):
            self.assertEqual(data['playlists'][playlist_key(row)]['tracks'], list(row.effective_keys))

    def test_remount_during_write_releases_old_request_and_retries_durable_selection(self):
        from soundbox.operation_control import OperationCancelled
        entered, release = self.hold_phase(ordinal=1)
        self.start()
        self.until(entered.is_set)
        pending = self.durable_pending()
        self.assertTrue(pending)
        self.window._disconnect_attachment(self.path)
        self.window._device_coordinator.observe(DeviceSessionIdentity(self.path, self.target_path.stat().st_dev))
        self.manager.kick()
        self.assertTrue(self.manager.owned(self.path))
        release.set()
        self.until(lambda: not self.target.busy)
        self.assertFalse(self.manager.owned(self.path))
        self.assertIsInstance(self.target.result, OperationCancelled)
        self.assertEqual(self.durable_pending(), pending)
        self.target = self.manager.get(self.path)
        self.window._sync_device(self.path)
        self.until(lambda: self.finished() and self.target.result is not None)
        self.assert_content({self.base.pid: self.base.keys})
        self.assertFalse(self.durable_pending())

    def test_interrupted_resync_suspends_the_exact_attachment(self):
        from soundbox.sync import SyncReport
        report = SyncReport(False, device_write_interrupted=True)
        with mock.patch.object(self.target, '_set_device_progress', side_effect=AssertionError('advanced interrupted sync')):
            self.target._on_resync_done(self.path, report)
        self.assertEqual(self.window._ipod_write_failures[self.path], self.target.identity)
        self.assertFalse(self.manager.dispatch('_begin_rockbox_ipod_sync', self.path, [self.base]))

    def test_standalone_destination_eio_blocks_same_attachment_and_keeps_selection(self):
        import errno
        from soundbox.device_staging import DestinationWriteError
        from soundbox.sync import DeviceSession
        failure = DestinationWriteError(errno.EIO, 'offline')
        with mock.patch.object(DeviceSession, 'atomic_copy', side_effect=failure):
            self.start()
            self.until(self.finished)
        self.assertEqual(self.window._ipod_write_failures[self.path], self.target.identity)
        self.assertFalse(self.manager.dispatch('_begin_rockbox_ipod_sync', self.path, [self.base]))
        pending, = self.durable_pending().values()
        self.assertEqual(pending['selection'][0]['keys'], self.base.keys)
        self.assertNotIn(1000, self.progress_values)

    def test_rockbox_launch_failure_has_no_reports_and_keeps_request(self):
        from desktop.workers import ExportWorker
        with mock.patch.object(ExportWorker, 'start', side_effect=RuntimeError('export launch failed')):
            self.start()
            self.until(lambda: self.finished() and self.target.result is not None)
        self.assertIn('export launch failed', str(self.target.result))
        self.assertIn('export launch failed', self.target.status_label.text())
        self.assertFalse(self.manager.owned(self.path))
        pending, = self.durable_pending().values()
        self.assertEqual(pending['selection'][0]['keys'], self.base.keys)
        self.assertFalse((self.target_path/'.soundbox/manifest.json').exists())
        self.assertNotIn(1000, self.progress_values)

    def test_refused_rockbox_setup_after_admission_keeps_request_and_releases_device(self):
        with mock.patch.object(self.target, '_validate_export_target', side_effect=ValueError('changed after save')):
            self.start()
            self.until(lambda: self.finished() and self.target.result is not None)
        self.assertIn('changed after save', str(self.target.result))
        self.assertFalse(self.manager.owned(self.path))
        pending, = self.durable_pending().values()
        self.assertEqual(pending['selection'][0]['keys'], self.base.keys)
        self.assertFalse((self.target_path/'.soundbox/manifest.json').exists())
        self.assertNotIn(1000, self.progress_values)

    def test_added_worker_launch_failure_releases_base_stream(self):
        from desktop.workers import OneShotTask
        entered, release = self.hold_phase()
        self.start()
        self.until(entered.is_set)
        session = self.target.native_session
        start = OneShotTask.start
        def launch(task, *args, **kwargs):
            if task is session.worker:
                raise RuntimeError('addition launch failed')
            return start(task, *args, **kwargs)
        with mock.patch.object(OneShotTask, 'start', launch):
            self.add([self.addition])
            self.until(lambda: bool(session.model.snapshot().errors))
            release.set()
            self.until(self.finished)
        self.assertIn('addition launch failed', str(session.model.snapshot().errors))
        self.assertFalse(self.manager.owned(self.path))
        self.assert_content({self.base.pid: self.base.keys})
        pending, = self.durable_pending().values()
        self.assertEqual(pending['selection'][0]['keys'], self.addition.keys)
        self.assertNotIn(1000, self.progress_values)

    def test_overlap_and_collection_extend_one_copy_session_without_preparing_old_songs(self):
        entered, release = self.hold_phase()
        self.start()
        self.until(entered.is_set)
        session = self.target.native_session
        self.until(lambda:session.model.snapshot().completed == 1)
        operation = session.model.operation_id
        worker = self.target.export_worker
        filename = self.target.progress.session_view.filename
        self.assertTrue(self.manager.needs_sync(self.path))
        self.add([self.addition])
        self.assertIs(self.target.export_worker, worker)
        self.assertIs(self.target.native_session, session)
        self.assertTrue(self.target.progress.session_view.uncertain)
        self.assertEqual(self.target.progress.session_view.counter, '2/5')
        self.assertEqual(self.target.progress.session_view.filename, filename)
        self.add([self.collection])
        self.until(lambda:session.worker is None and not session.capturing
                   and not session.pending and session.model.snapshot().total == 3)
        self.assertEqual(Counter(self.preparations), Counter({'existing.wav':1, 'third.wav':1}))
        self.assertNotIn(1000, self.progress_values)
        self.assertTrue(self.manager.needs_sync(self.path))
        self.assertEqual({playlist_key(Playlist(**row)) for record in self.durable_pending().values()
                          for row in record['selection']}, {self.base.pid, self.addition.pid, self.collection_key})
        self.assertTrue(any([self.collection_key, 'collection'] in record['view_bindings']
                            for record in self.durable_pending().values()))
        self.assertEqual(session.committed_ids, set())
        release.set()
        self.until(self.finished)
        self.assertEqual(self.target.native_session.model.operation_id, operation)
        self.assertEqual(self.target.progress.session_view.counter, '3/3')
        self.assertEqual(self.target.progress.value(), 1000,
            (self.target.result, self.target.progress.session_view, session.model.snapshot()))
        self.assertEqual(Counter(self.preparations), Counter({'existing.wav':1, 'new.wav':1, 'third.wav':1}))
        self.assertFalse(self.manager.needs_sync(self.path))
        self.assertEqual(self.durable_pending(), {})
        self.assert_content({self.base.pid:['old', 'new'], self.addition.pid:['new', 'third', 'new'],
                             self.collection_key:list(self.collection.keys)})

    def test_failed_addition_stops_only_its_spinner_and_retains_full_intention(self):
        entered, release = self.hold_phase()
        self.start()
        self.until(entered.is_set)
        session = self.target.native_session
        worker = self.target.export_worker
        original = self.target.rockbox_media_cache.prepare
        def fail_new_source(source, *args, **kwargs):
            if Path(source).name == 'third.wav':
                raise OSError('Generated new-source preparation failed')
            return original(source, *args, **kwargs)
        with mock.patch.object(self.target.rockbox_media_cache, 'prepare', side_effect=fail_new_source):
            self.add([self.addition])
            self.until(lambda:session.worker is None and bool(session.model.snapshot().errors))
            self.assertFalse(self.target.progress.session_view.uncertain)
            self.assertIn('Generated new-source preparation failed', self.target.progress.session_view.errors[0])
            self.assertIs(self.target.export_worker, worker)
            self.assertTrue(worker.isRunning())
            self.assertFalse(worker.cancellation.is_set())
            release.set()
            self.until(self.finished)
        self.assert_content({self.base.pid:['old', 'new']})
        pending = self.manager.pending(self.path)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]['selection'][0]['keys'], ['new', 'third', 'new'])
        self.assertEqual(pending[0]['selection'][0]['pid'], self.addition.pid)
        self.assertTrue(self.manager.needs_sync(self.path))
        self.assertEqual(tuple(self.durable_pending()), (pending[0]['id'],))

    def test_prepared_addition_refused_by_consumer_retains_only_its_durable_intention(self):
        from soundbox.export_session import SessionPhase
        entered, release = self.hold_phase()
        self.start()
        self.until(entered.is_set)
        session = self.target.native_session
        worker = self.target.export_worker
        self.add([self.addition])
        self.until(lambda:session.worker is None and not session.capturing and not session.pending
                   and session.model.snapshot().total == 3)
        self.assertIn('third.wav', self.preparations)
        refused = []
        def refuse_consumer():
            refused.append(True)
            raise RuntimeError('Generated fully prepared addition refused at consumption')
        with session.stream._condition:
            self.assertEqual(len(session.stream._deltas), 1)
            delta = session.stream._deltas.popleft()
            session.stream._deltas.append(replace(delta, validate_inputs=refuse_consumer))
        self.assertIs(self.target.export_worker, worker)
        self.assertFalse(worker.cancellation.is_set())
        self.assertEqual(len(self.durable_pending()), 2)
        release.set()
        self.until(self.finished)
        self.assertEqual(refused, [True])
        self.assertEqual(session.model.snapshot().phase, SessionPhase.FAILED)
        self.assertIn('Generated fully prepared addition refused at consumption', '\n'.join(session.model.snapshot().errors))
        self.assertNotIn(1000, self.progress_values)
        self.assertLess(self.target.progress.value(), 1000)
        self.assert_content({self.base.pid:['old', 'new']})
        self.assertEqual(len(list((self.target_path/'Playlists').rglob('*.m3u8'))), 1)
        pending = tuple(self.durable_pending().values())
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]['selection'][0]['pid'], self.addition.pid)
        self.assertEqual(pending[0]['selection'][0]['keys'], ['new', 'third', 'new'])
        self.assertTrue(self.manager.needs_sync(self.path))
        self.assertTrue(self.target.progress.session_view.errors)

    def test_cancel_waits_for_delta_planner_join_and_publishes_only_completed_base_media(self):
        entered, release = self.hold_phase()
        self.start()
        self.until(entered.is_set)
        session = self.target.native_session
        planned, finish_planner = Event(), Event()
        self.case.releases.append(finish_planner)
        original = self.target.rockbox_media_cache.prepare
        def hold_new_source(source, *args, **kwargs):
            if Path(source).name == 'third.wav':
                planned.set()
                if not finish_planner.wait(6):
                    raise AssertionError('Generated delta planner was not released')
            return original(source, *args, **kwargs)
        with mock.patch.object(self.target.rockbox_media_cache, 'prepare', side_effect=hold_new_source):
            self.add([self.addition])
            self.until(planned.is_set)
            planner = session.worker
            self.manager.cancel(self.path)
            self.assertTrue(planner.cancellation.is_set())
            self.assertTrue(planner.isRunning())
            self.assertIsNotNone(self.target.request)
            self.assertFalse(self.target.progress.session_view.uncertain)
            self.assertNotIn(1000, self.progress_values)
            release.set()
            self.until(lambda:self.target.export_worker is None)
            self.assertIsNotNone(self.target.request, 'Session released before its accepted planner joined')
            self.assertTrue(self.target.busy)
            finish_planner.set()
            self.until(self.finished)
        self.assertIsNone(session.worker)
        self.assertEqual(self.target.tasks.pending, 0)
        self.assertEqual(self.base.keys, ['old', 'new'])
        self.assertEqual(self.addition.keys, ['new', 'third', 'new'])
        self.assert_content({self.base.pid:['old']}, intended={self.base.pid:['old', 'new']})
        self.assertTrue(self.manager.needs_sync(self.path))
        self.assertEqual(len(self.manager.pending(self.path)), 2)
        self.assertEqual(len(self.durable_pending()), 2)

    def test_refused_successor_after_readback_keeps_only_addition_pending(self):
        from soundbox import sync
        published, release = Event(), Event()
        self.case.releases.append(release)
        actual = sync._verify_playlist_readback
        def hold(*args):
            published.set()
            if not release.wait(6):
                raise AssertionError('Base readback was not released')
            return actual(*args)
        with mock.patch.object(sync, '_verify_playlist_readback', side_effect=hold):
            self.start()
            self.until(published.is_set)
            session = self.target.native_session
            self.add([self.addition])
            self.until(lambda:session.worker is None and not session.capturing and not session.pending)
            with mock.patch.object(self.target, '_begin_rockbox_ipod_sync', side_effect=ValueError('refused successor')):
                release.set()
                self.until(self.finished)
        self.assertIn('refused successor', str(session.model.snapshot().errors))
        self.assert_content({self.base.pid: self.base.keys})
        pending, = self.durable_pending().values()
        self.assertEqual(pending['selection'][0]['keys'], self.addition.keys)
        self.assertNotIn(1000, self.progress_values)

    def test_addition_during_catalog_readback_continues_same_operation_without_old_preparation(self):
        from soundbox import sync
        published, finish_readback = Event(), Event()
        self.case.releases.append(finish_readback)
        actual = sync._verify_playlist_readback
        def held(session, path, expected):
            if not published.is_set():
                published.set()
                if not finish_readback.wait(6):
                    raise AssertionError('Generated manifest readback was not released')
            return actual(session, path, expected)
        with mock.patch.object(sync, '_verify_playlist_readback', side_effect=held):
            self.start()
            self.until(published.is_set)
            session = self.target.native_session
            operation = session.model.operation_id
            self.assertTrue((self.target_path/'.soundbox/manifest.json').is_file())
            self.assertTrue(self.manager.needs_sync(self.path))
            self.add([self.addition, self.collection])
            self.assertTrue(self.target.progress.session_view.uncertain)
            self.assertNotIn(1000, self.progress_values)
            self.until(lambda:session.worker is None and not session.capturing and not session.pending)
            finish_readback.set()
            self.until(self.finished)
        self.assertIs(self.target.native_session, session)
        self.assertEqual(session.model.operation_id, operation)
        self.assertEqual(Counter(self.preparations), Counter({'existing.wav':1, 'new.wav':1, 'third.wav':1}))
        self.assertEqual(self.target.progress.session_view.counter, '3/3')
        self.assertEqual(self.target.progress.value(), 1000,
            (self.target.result, self.target.progress.session_view, session.model.snapshot()))
        self.assertFalse(self.manager.needs_sync(self.path))
        self.assert_content({self.base.pid:['old', 'new'], self.addition.pid:['new', 'third', 'new'],
                             self.collection_key:list(self.collection.keys)})

    def test_foreign_manifest_change_after_base_readback_refuses_successor_and_retains_base_playlists(self):
        from soundbox import sync
        from soundbox.rockbox_export_stream import RockboxExportStream
        readback, finish_readback = Event(), Event()
        published, finish_publication = Event(), Event()
        self.case.releases.extend((finish_readback, finish_publication))
        actual_readback = sync._verify_playlist_readback
        actual_published = RockboxExportStream.published
        def held_readback(session, path, expected):
            if not readback.is_set():
                readback.set()
                if not finish_readback.wait(6):
                    raise AssertionError('Generated readback was not released')
            return actual_readback(session, path, expected)
        def held_publication(stream, snapshot, tickets=()):
            actual_published(stream, snapshot, tickets)
            if not published.is_set():
                published.set()
                if not finish_publication.wait(6):
                    raise AssertionError('Generated published base was not released')
        with mock.patch.object(sync, '_verify_playlist_readback', side_effect=held_readback), \
                mock.patch.object(RockboxExportStream, 'published', held_publication):
            self.start()
            self.until(readback.is_set)
            session = self.target.native_session
            operation = session.model.operation_id
            self.add([self.addition])
            self.until(lambda:session.worker is None and not session.capturing and not session.pending)
            finish_readback.set()
            self.until(published.is_set)
            manifest_path = self.target_path/'.soundbox/manifest.json'
            base = json.loads(manifest_path.read_bytes())
            playlists = {path:(self.target_path/path.lstrip('/')).read_bytes()
                         for path,row in base['files'].items() if row.get('kind') == 'playlist'}
            self.assertTrue(playlists)
            foreign = {**base, 'generation':int(base['generation'])+1}
            foreign_bytes = (json.dumps(foreign, sort_keys=True)+'\n').encode()
            manifest_path.write_bytes(foreign_bytes)
            finish_publication.set()
            self.until(self.finished)
        self.assertIs(self.target.native_session, session)
        self.assertEqual(session.model.operation_id, operation)
        self.assertEqual(manifest_path.read_bytes(), foreign_bytes)
        for path, before in playlists.items():
            self.assertEqual((self.target_path/path.lstrip('/')).read_bytes(), before)
        self.assertNotIn(1000, self.progress_values)
        self.assertTrue(self.manager.needs_sync(self.path))
        self.assertEqual(len(self.durable_pending()), 2)
        self.assert_content({self.base.pid:['old', 'new']})

    def test_foreign_manifest_change_during_successor_copy_preserves_final_publication_guard(self):
        from soundbox import sync
        readback, finish_readback = Event(), Event()
        copied, finish_copy = Event(), Event()
        self.case.releases.extend((finish_readback, finish_copy))
        actual_readback = sync._verify_playlist_readback
        actual_phase = sync.phase_progress
        def held_readback(session, path, expected):
            if not readback.is_set():
                readback.set()
                if not finish_readback.wait(6):
                    raise AssertionError('Generated predecessor readback was not released')
            return actual_readback(session, path, expected)
        def held_copy(name, done, total, label):
            actual_phase(name, done, total, label)
            if name == 'Rockbox song verified' and label.endswith('/Third/Third.wav'):
                copied.set()
                if not finish_copy.wait(6):
                    raise AssertionError('Generated successor copy was not released')
        with mock.patch.object(sync, '_verify_playlist_readback', side_effect=held_readback), \
                mock.patch.object(sync, 'phase_progress', side_effect=held_copy):
            self.start()
            self.until(readback.is_set)
            session = self.target.native_session
            operation = session.model.operation_id
            self.add([self.addition])
            self.until(lambda:session.worker is None and not session.capturing and not session.pending)
            finish_readback.set()
            self.until(copied.is_set)
            self.assertEqual(self.target.export_worker.device_command.operation_id, operation)
            manifest_path = self.target_path/'.soundbox/manifest.json'
            base = json.loads(manifest_path.read_bytes())
            playlists = {path:(self.target_path/path.lstrip('/')).read_bytes()
                         for path,row in base['files'].items() if row.get('kind') == 'playlist'}
            self.assertTrue(playlists)
            foreign_bytes = (json.dumps({**base, 'generation':int(base['generation'])+1}, sort_keys=True)+'\n').encode()
            manifest_path.write_bytes(foreign_bytes)
            finish_copy.set()
            self.until(self.finished)
        self.assertEqual(manifest_path.read_bytes(), foreign_bytes)
        for path, before in playlists.items():
            self.assertEqual((self.target_path/path.lstrip('/')).read_bytes(), before)
        self.assertNotIn(1000, self.progress_values)
        self.assertTrue(self.manager.needs_sync(self.path))
        self.assertEqual(len(self.durable_pending()), 2)
        self.assert_content({self.base.pid:['old', 'new']})

    def test_cancel_after_sealed_writer_join_during_addition_artwork_wait(self):
        from soundbox import sync
        from soundbox.export_session import SessionPhase
        entered, release = Event(), Event()
        self.case.releases.append(release)
        original = sync._verify_playlist_readback
        def hold(*args, **kwargs):
            entered.set()
            if not release.wait(6):
                raise AssertionError('Predecessor was never released')
            return original(*args, **kwargs)
        with mock.patch.object(sync, '_verify_playlist_readback', side_effect=hold):
            self.start()
            self.until(entered.is_set)
            with mock.patch('desktop.ipod_export_capture.selected_artwork_pending', return_value=True):
                self.add([self.addition])
                self.until(lambda: bool(self.target._source_sync_waiting))
                release.set()
                self.until(lambda: self.target.native_session.deferred is not None)
                self.manager.cancel(self.path)
                self.until(self.finished)
        self.assertEqual(self.target.native_session.model.snapshot().phase, SessionPhase.CANCELLED)
        self.assertIsNone(self.target.native_session.deferred)
        self.assertFalse(self.manager.owned(self.path))
        self.assertNotIn(1000, self.progress_values)
        self.assertIn('Cancelled — 1 playlist saved', self.target.status_label.text())
        self.assertFalse(self.durable_pending())
        self.assert_content({self.base.pid:['old', 'new']})

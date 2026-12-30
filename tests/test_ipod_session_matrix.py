"""Generated stock iPod sessions at the writer, final native read, and durable ACK."""
from dataclasses import replace
from pathlib import Path
from threading import Event
import unittest
from unittest import mock

from clickwheel.ipod import get_ipod_tracks, read_ipod

from desktop.ipod_exports import PENDING
from soundbox import stock_ipod, stock_ipod_capture
from soundbox.export_session import SessionPhase
from soundbox.library import Playlist, Track
from soundbox.state_repository import read_state
from soundbox.stock_ipod_info import read_stock_ipod_header
from tests import test_ipod_target_integration as integration
from tests import test_stock_ipod as fixtures


def _disk_state(repository):
    # A preference commit may follow the export ACK while the device is idle.
    with repository.area.lock:
        return read_state(repository.path)


class IpodSessionMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        integration.NativeTargetIntegration.setUpClass()

    @classmethod
    def tearDownClass(cls):
        integration.NativeTargetIntegration.tearDownClass()

    def test_writer_cancel_before_release(self):
        self._exercise('writer', 'before')

    def test_writer_cancel_after_release(self):
        self._exercise('writer', 'after')

    def test_writer_success(self):
        self._exercise('writer', 'success')

    def test_readback_cancel_before_release(self):
        self._exercise('readback', 'before')

    def test_readback_cancel_after_release(self):
        self._exercise('readback', 'after')

    def test_readback_success(self):
        self._exercise('readback', 'success')

    def test_ack_cancel_before_release(self):
        self._exercise('ack', 'before')

    def test_ack_cancel_after_release(self):
        self._exercise('ack', 'after')

    def test_ack_success(self):
        self._exercise('ack', 'success')

    def test_first_export_cancel_retries_pending_via_sync(self):
        self._exercise('writer', 'retry')

    def test_pending_sync_still_refuses_unverified_managed_links(self):
        self._exercise('writer', 'refuse')

    def test_dual_cancel_reconnect_sync_and_compare_apple_and_rockbox_occurrences(self):
        import json
        import wave
        from soundbox import dual_ipod
        from soundbox.manifest import playlist_key

        fixture = integration.NativeTargetIntegration()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        w, manager = fixture.window, fixture.manager
        path, sibling = fixture.paths
        root = Path(path)
        firmware = root / '.rockbox'
        firmware.mkdir()
        config = firmware / 'config.cfg'
        config.write_text('volume: -21\n')
        profile = replace(w._device_profiles[path], kind='dual_boot', has_rockbox=True,
                          rockbox_export=True, library_persistent_id=read_stock_ipod_header(path).library_persistent_id)
        w._device_profiles[path] = profile
        label, free, drift, _ = w._usb_device_rows[path]
        w._usb_device_rows[path] = (label, free, drift, profile)
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_fs', return_value='msdos'))
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_facts',
            side_effect=lambda device, **_options: fixture.facts[str(device)]))

        def read():
            ready = []
            w._read_stock_device_view(path, profile, after_result=ready.append)
            fixture.until(lambda: bool(ready))
            self.assertEqual(ready, [None])

        read()
        original = manager.get(path)
        database = root / 'iPod_Control/iTunes/iTunesDB'
        prior = database.read_bytes()
        entered, release = Event(), Event()
        fixture.releases.append(release)
        commit = dual_ipod.commit_dual_ipod_sync

        def held(plan, **kwargs):
            entered.set()
            if not release.wait(7):
                raise AssertionError('Held composite writer never released')
            return commit(plan, **kwargs)

        playlist = fixture.fixture.playlist
        sources = {key: track.path.read_bytes() for key, track in w.lib.tracks_by_id.items()}
        with mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=held):
            w._begin_dual_ipod_sync(path, [playlist], preconfirmed=True, confirmed=True)
            fixture.until(entered.is_set)
            manager.cancel(path)
            release.set()
            fixture.until(lambda: original.request is None and not original.busy)
        self.assertEqual(database.read_bytes(), prior)
        self.assertEqual(config.read_text(), 'volume: -21\n')
        self.assertFalse(list((root / 'Playlists').glob('*.m3u8')))
        self.assertTrue(manager.needs_sync(path))
        self.assertFalse(manager.needs_sync(sibling))
        target = self._reconnect_across_profiles(fixture, path, profile)
        self.assertIsNot(target, original)
        playlist.keys = ['new', 'old', 'new']
        self.assertEqual(manager.resume_selection(path)[0].keys, playlist.keys)
        w._sync_device(path)
        fixture.until(lambda: target.request is None and not target.busy and target.result is not None)
        self.assertNotIsInstance(target.result, Exception, fixture.messages)
        self.assertFalse(manager.needs_sync(path))
        self.assertFalse(_disk_state(w._state_repository)['settings'].get(PENDING))
        catalog = read_ipod(path)
        files = {row['trackID']: Path(*row['location'].strip(':').split(':'))
                 for row in get_ipod_tracks(catalog)}
        manifest = json.loads((root / '.soundbox/manifest.json').read_bytes())
        exported = manifest['playlists'][playlist_key(playlist)]
        self.assertEqual(exported['name'], playlist.name)
        self.assertEqual(exported['tracks'], playlist.keys)
        self.assertIn(exported['native_device_name'], [p.get('Title') for p in catalog['mhlp']])
        native = next(row for row in catalog['mhlp'] if row.get('Title') == exported['native_device_name'])
        apple = [files[item['trackID']] for item in native['items']]
        rockbox_file, = (root / 'Playlists').glob('*.m3u8')
        rockbox = [Path(line.lstrip('/')) for line in rockbox_file.read_text('utf-8-sig').splitlines()
                   if line and not line.startswith('#')]
        self.assertEqual(rockbox, apple)
        # Composite exports may tag the WAVE container. Verify the decoded
        # samples, format, ordering and duplicate reference independently.
        def pcm(file):
            with wave.open(str(file)) as audio:
                return audio.getparams(), audio.readframes(audio.getnframes())

        self.assertEqual(len(apple), 3)
        self.assertEqual(apple[0], apple[2])
        self.assertNotEqual(apple[0], apple[1])
        self.assertEqual([pcm(root / item) for item in apple],
                         [pcm(w.lib.tracks_by_id[key].path) for key in playlist.keys])
        self.assertEqual({key: track.path.read_bytes() for key, track in w.lib.tracks_by_id.items()}, sources)
        self.assertIn('volume: -21', config.read_text())
        self.assertEqual((Path(sibling) / database.relative_to(root)).read_bytes(), prior)

    def _reconnect_across_profiles(self, fixture, path, original):
        from soundbox.device_operations import DeviceSessionIdentity

        w, manager = fixture.window, fixture.manager
        pending = _disk_state(w._state_repository)['settings'][PENDING]
        root = Path(path)
        firmware = root / '.rockbox'
        parked = root / 'offline-firmware'
        dual = original.kind == 'dual_boot'
        other = replace(original, kind='stock_ipod' if dual else 'dual_boot',
                        has_rockbox=not dual, rockbox_export=not dual)
        for profile in (other, original):
            w._device_coordinator.disconnect(path)
            if profile.has_rockbox:
                if parked.exists():
                    parked.rename(firmware)
                else:
                    firmware.mkdir()
            else:
                firmware.rename(parked)
            w._device_profiles[path] = profile
            label, free, drift, _ = w._usb_device_rows[path]
            w._usb_device_rows[path] = (label, free, drift, profile)
            w._device_coordinator.observe(DeviceSessionIdentity(path, root.stat().st_dev))
            ready = []
            manager.read(path, profile, after_result=ready.append)
            fixture.until(lambda: bool(ready))
            self.assertEqual(ready, [None])
            self.assertEqual(manager.needs_sync(path), profile == original)
            self.assertEqual(bool(manager.resume_selection(path)), profile == original)
            self.assertEqual(_disk_state(w._state_repository)['settings'][PENDING], pending)
        return manager.get(path)

    def _exercise(self, boundary, outcome):
        for count in (1, 2):
            with self.subTest(additions=count):
                fixture = integration.NativeTargetIntegration()
                try:
                    fixture.setUp()
                    self._run_session(fixture, boundary, outcome, count)
                finally:
                    fixture.doCleanups()

    def _run_session(self, fixture, boundary, outcome, count):
        window = fixture.window
        path = fixture.paths[0]
        manager = fixture.manager
        target = manager.get(path)
        repository = window._state_repository
        extra = fixture.fixture.sources / 'extra.wav'
        fixtures._wave(extra, 2800, 329)
        tracks = window.lib.tracks_by_id
        tracks['extra'] = Track('extra', 'Extra', 'Artist', extra.as_uri())
        sources = {key: track.path.read_bytes() for key, track in tracks.items()}
        first = Playlist('Set A', [], ['new'], pid='list-A')
        second = Playlist('Set B', [], ['new', 'extra', 'new'], pid='list-B')
        third = Playlist('Set C', [], ['extra'], pid='list-C')
        additions = [second, third][:count]
        cancelled_before_write = boundary == 'writer' and outcome in ('before', 'retry', 'refuse')
        # A zero-write cancellation leaves no new witness. Start that case
        # with a real managed playlist to exercise immediate subsequent Sync.
        existing = [Playlist('Prior export', [], ['old'], pid='prior')] if boundary == 'writer' and outcome == 'before' else []
        window.lib.playlists = [*existing, first, second, third]
        window.__dict__['art_cache'] = window.art_cache.for_library(window.lib)
        window._sync_playlists_cache = None
        self.assertTrue(window._save_state(invalidate_views=False))
        # Discovery normally binds these facts to the mounted library.
        profile = replace(window._device_profiles[path],
                          library_persistent_id=read_stock_ipod_header(path).library_persistent_id)
        window._device_profiles[path] = profile
        label, free, drift, _ = window._usb_device_rows[path]
        window._usb_device_rows[path] = (label, free, drift, profile)
        fixture.enterContext(mock.patch('desktop.stock_catalog_sync.device_fs', return_value='msdos'))
        fixture.enterContext(mock.patch('desktop.stock_catalog_sync.device_facts',
            side_effect=lambda device, **_options: fixture.facts[str(device)]))
        ready = []
        manager.read(path, window._device_profiles[path], after_result=ready.append)
        fixture.until(lambda: bool(ready))
        self.assertEqual(ready, [None])
        if existing:
            window._begin_stock_ipod_sync(path, existing)
            fixture.until(lambda: target.request is None and not target.busy)
            self.assertEqual(target.native_session.model.snapshot().phase, SessionPhase.COMPLETE)

        entered, release = Event(), Event()
        fixture.releases.append(release)
        copies, reads, acks = [], [], []
        commit = stock_ipod.commit_stock_ipod_sync
        capture = stock_ipod_capture.capture_stock_ipod_native
        save = repository.commit_patch

        def hold(phase):
            if phase == boundary and not entered.is_set():
                entered.set()
                if not release.wait(7):
                    raise AssertionError(f'Generated iPod {phase} was not released')

        def write_device(plan, *args, **kwargs):
            copies.append(len(plan.copies))
            hold('writer')
            return commit(plan, *args, **kwargs)

        def read_device(*args, **kwargs):
            if target._device_finalization_refreshing:
                reads.append(target.native_session.model.operation_id)
                hold('readback')
            return capture(*args, **kwargs)

        def persist(patch, **kwargs):
            _, removals = patch.edits()
            if any(key[:2] == ('settings', PENDING) for key in removals):
                acks.append(tuple(removals))
                hold('ack')
            return save(patch, **kwargs)

        def settled():
            return target.request is None and not target.busy

        def check_disk(exported, pending):
            self.assertFalse(manager.owned(path))
            self.assertIsNotNone(target.native_session, (target.result, target.status_label.text(), fixture.messages))
            self.assertIsNone(target.native_session.deferred)
            self.assertIsNone(target._device_coordinator.active)
            self.assertFalse(target._exporting)
            state = _disk_state(repository)['settings'].get(PENDING, {})
            self.assertEqual(state, window.settings.get(PENDING, {}))
            self.assertEqual([(p['pid'], p['keys']) for row in state.values() for p in row['selection']],
                             [(p.pid, p.keys) for p in pending])
            database = read_ipod(path)
            native_tracks = get_ipod_tracks(database)
            names = {t.name: key for key, t in tracks.items()}
            by_id = {row['trackID']: names[row['title']] for row in native_tracks}
            expected_keys = {'old'}.union(*(p.keys for p in exported))
            self.assertCountEqual(by_id.values(), expected_keys)
            for row in native_tracks:
                media = Path(path).joinpath(*row['location'].strip(':').split(':'))
                self.assertEqual(media.read_bytes(), sources[by_id[row['trackID']]])
            playlists = [(p['Title'], [by_id[item['trackID']] for item in p['items']])
                         for p in database['mhlp'] if not p.get('isMaster')]
            self.assertEqual(playlists, [('Keep Me', ['old']), *((p.name, p.keys) for p in existing + exported)])
            self.assertEqual({key: t.path.read_bytes() for key, t in tracks.items()}, sources)

        fixture.enterContext(mock.patch.object(stock_ipod, 'commit_stock_ipod_sync', side_effect=write_device))
        fixture.enterContext(mock.patch.object(stock_ipod_capture, 'capture_stock_ipod_native', side_effect=read_device))
        fixture.enterContext(mock.patch.object(repository, 'commit_patch', side_effect=persist))
        window._begin_stock_ipod_sync(path, [first])
        fixture.until(entered.is_set)
        session = target.native_session
        with mock.patch('desktop.ipod_export_capture.selected_artwork_pending', return_value=True) as artwork:
            for playlist in additions:
                window._begin_stock_ipod_sync(path, [playlist])
                self.assertIs(target.native_session, session)
            fixture.until(lambda: bool(target._source_sync_waiting))
            if outcome in ('before', 'retry', 'refuse'):
                manager.cancel(path)
                release.set()
            else:
                release.set()
                fixture.until(lambda: target._device_coordinator.active is None
                              and not target._device_finalization_refreshing
                              and not target._pending_ack and session.deferred is not None)
                if outcome == 'after':
                    manager.cancel(path)
                else:
                    artwork.return_value = False
            fixture.until(settled)

        self.assertIs(target.native_session, session)
        if outcome == 'success':
            check_disk([first, *additions], [])
            self.assertEqual(session.model.snapshot().phase, SessionPhase.COMPLETE)
            self.assertEqual(target.progress.value(), 1000)
            self.assertEqual(sum(copies), 2)
            self.assertEqual(len(acks), 2 if boundary == 'ack' else 1)
            self.assertEqual(len(reads), 1 if boundary == 'writer' else 2)
            return

        published = [] if cancelled_before_write else [first]
        pending = [*existing, first] if cancelled_before_write else []
        check_disk(published, pending)
        self.assertEqual(session.model.snapshot().phase, SessionPhase.CANCELLED)
        self.assertNotIn('Completed', target.status_label.text())
        self.assertEqual(len(acks), len(published))
        self.assertTrue(reads or cancelled_before_write)
        self.assertEqual(copies, [1])

        if outcome in ('retry', 'refuse'):
            self.assertTrue(manager.needs_sync(path))
            self.assertEqual([row.pid for row in manager.resume_selection(path)], [first.pid])
            self.assertEqual(window._stock_view_cache[path][0].sync_state, 'untracked')
            self.assertIsNone(window._stock_catalog_witness_cache.get(path))
            if outcome == 'refuse':
                self._check_link_fences(target, path, manager.resume_selection(path))
                check_disk([], [first])
                self.assertEqual(copies, [1])
                return
            target = self._reconnect_across_profiles(fixture, path, profile)
            window._sync_device(path)
            fixture.until(lambda: target.native_session is not session and settled())
            check_disk([first], [])
            self.assertEqual(target.native_session.model.snapshot().phase, SessionPhase.COMPLETE)
            self.assertEqual(copies, [1, 1])
            self.assertEqual(len(acks), 1)
            return

        # Reuse the same owner without waiting for a discovery poll. Only an
        # explicit new C may publish, even if the cancelled intake included C.
        window._begin_stock_ipod_sync(path, [third])
        fixture.until(lambda: target.native_session is not session and settled())
        check_disk([*published, third], pending)
        self.assertEqual(target.native_session.model.snapshot().phase, SessionPhase.COMPLETE)
        self.assertEqual(copies, [1, 1])

    def _check_link_fences(self, target, path, selected):
        from desktop.stock_catalog_sync import stock_export_selection
        from soundbox.stock_ipod_catalog_state import StockCatalogWitness
        snapshot, *extras = target._stock_view_cache[path]
        library = target.lib
        source = (str(library.source), library.source_kind, library.source_library_id)
        wrong = StockCatalogWitness(source, snapshot.identity_key, '0' * 64, ())
        self.assertNotEqual(snapshot.database_sha256, wrong.database_sha256)
        for state, witness in [('local_changes', None), ('reconcile_required', None), ('untracked', wrong)]:
            with self.subTest(sync_state=state):
                cached = (replace(snapshot, sync_state=state), *extras)
                with mock.patch.dict(target._stock_view_cache, {path: cached}), \
                        mock.patch.dict(target._stock_catalog_witness_cache, {path: witness}):
                    with self.assertRaisesRegex(ValueError, 'current iPod playlist links'):
                        stock_export_selection(target, path, selected)

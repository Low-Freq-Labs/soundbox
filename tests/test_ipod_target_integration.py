"""Actual isolated desktop routes over two generated native device libraries."""
from pathlib import Path
from dataclasses import replace
from copy import deepcopy
import json
from time import monotonic, sleep
import shutil
import sys
from threading import Event
import unittest
from unittest import mock
import uuid

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication

from desktop.app import MainWindow
from desktop.devices import DeviceFacts
from desktop.ipod_exports import IpodExports
from soundbox.device_operations import DeviceSessionIdentity
from soundbox.device_profile import DeviceProfile
from soundbox.providers import Providers
from tests import test_stock_ipod as fixture_support

_REAL_DEVICE_REFRESH = MainWindow._refresh_devices


class NativeTargetIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous_test_mode = QStandardPaths.isTestModeEnabled()
        QStandardPaths.setTestModeEnabled(True)
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls):
        QStandardPaths.setTestModeEnabled(cls.previous_test_mode)

    def setUp(self):
        self.fixture = fixture = fixture_support.StockIpodSync()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.paths = (str(fixture.ipod), str(fixture.base / 'SECOND'))
        shutil.copytree(fixture.ipod, self.paths[1])
        self.enterContext(mock.patch.object(MainWindow, '_refresh_devices'))
        self.enterContext(mock.patch('soundbox.rekordbox_db.load_live', side_effect=AssertionError('Live source')))
        self.enterContext(mock.patch('desktop.player.NativeDeckBackend', side_effect=RuntimeError('silent fixture deck')))
        self.errors = []
        self.enterContext(mock.patch.object(sys, 'excepthook', side_effect=lambda *error:self.errors.append(error)))
        self.releases = []
        self.window = w = MainWindow(providers=Providers('public'), isolated_dir=fixture.base.resolve() / 'APP')
        self.addCleanup(self.dispose)
        for controller, method in ((w.graveyard_controller, 'prepare_library'),
                                   (w.native_analysis_controller, 'discover'), (w.media_controller, 'discover')):
            self.enterContext(mock.patch.object(controller, method))
        for method in ('_cache_library', '_arm_waveform_rechecks', '_schedule_stock_artwork',
                       '_resume_analysis_jobs', '_maybe_fill_waveforms'):
            self.enterContext(mock.patch.object(w, method))
        source = fixture.sources / 'library.xml'
        source.write_text('<generated fixture/>')
        fixture.library.source = str(source)
        fixture.library.source_kind = 'rekordbox-xml'
        w.lib = fixture.library
        w._apply_loaded_library()
        self.assertTrue(w._save_state(invalidate_views=False))
        self.facts = {path:DeviceFacts(volume_uuid='generated-' + Path(path).name,
            filesystem_name='msdos', protocol='USB', writable=True, capacity_bytes=1_000_000_000,
            free_bytes=900_000_000, usb_family='iPod Video', model_number='MA446',
            device_identifier='generated-' + Path(path).name) for path in self.paths}
        def facts(path, **_kwargs):
            if str(path) not in self.facts:
                raise AssertionError('A generated test probed another device')
            return self.facts[str(path)]
        for module in ('desktop.app', 'desktop.ipod_exports', 'desktop.ipod_export_capture', 'desktop.devices'):
            self.enterContext(mock.patch(module + '.device_facts', side_effect=facts))
        self.enterContext(mock.patch('desktop.app.device_fs', return_value='msdos'))
        self.enterContext(mock.patch('desktop.export_dialog.QMessageBox.question', return_value=16384))
        self.messages = []
        for method in ('warning', 'critical'):
            self.enterContext(mock.patch('desktop.app.QMessageBox.' + method,
                side_effect=lambda *args:self.messages.append(args[1:])))
        for path in self.paths:
            identity = DeviceSessionIdentity(path, Path(path).stat().st_dev)
            w._device_coordinator.observe(identity)
            w._device_mount_tokens[path] = identity.mount_token
            w._device_profiles[path] = DeviceProfile(kind='stock_ipod', label='Fixture iPod', model='MA446',
                has_stock_ipod=True, stock_write=True, filesystem='msdos', has_rockbox=False,
                rockbox_export=False, stock_preview=True)
            w._usb_device_rows[path] = (Path(path).name, self.facts[path].free_bytes, None, w._device_profiles[path])
        self.manager = IpodExports(w)
        w._ipod_exports = self.manager

    def dispose(self):
        for release in self.releases:
            release.set()
        w = self.window
        manager = vars(w).get('_ipod_exports')
        if manager is not None:
            manager.close()
            manager.drain()
        w.shutdown()
        w.close()
        w.deleteLater()
        self.app.processEvents()

    def until(self, condition):
        deadline = monotonic() + 8
        while not condition() and not self.errors:
            self.app.processEvents()
            self.assertLess(monotonic(), deadline,
                [(target.path, str(target.result), target.busy, target.status_label.text(),
                  target._pending_admission, target._pending_ack, bool(target._source_sync_waiting),
                  [(name, getattr(target, name, None) is not None) for name in
                   ('_stock_plan_worker', '_stock_commit_worker', '_stock_view_worker')])
                 for target in self.manager.targets.values()] +
                [(lane.path, lane.phase, lane.caption, str(lane.result))
                 for lane in getattr(vars(self.window).get('_cdj_exports'), 'lanes', {}).values()])
            sleep(.001)
        self.app.processEvents()
        self.assertEqual(self.errors, [], [(str(error[1])) for error in self.errors])

    def test_failed_initial_capture_cannot_export_early_addition_on_next_request(self):
        from clickwheel.ipod import read_ipod
        from desktop.tag_controller import device_blocks_library_work
        from soundbox.library import Playlist
        window = self.window
        path = self.paths[0]
        target = self.manager.get(path)
        lists = [Playlist('List ' + name, [], ['new'], pid=name) for name in 'ABC']
        window.lib.playlists = lists
        window._sync_playlists_cache = None
        self.assertTrue(window._save_state(invalidate_views=False))
        ready = []
        self.manager.read(path, window._device_profiles[path], after_result=ready.append)
        self.until(lambda: bool(ready))
        with mock.patch('desktop.ipod_export_capture.selected_artwork_pending', return_value=True) as artwork:
            window._begin_stock_ipod_sync(path, [lists[0]])
            self.assertTrue(target._source_sync_waiting)
            self.assertEqual(target.footer_panel.counter.text(), '0/1')
            self.assertFalse(target.footer_panel.counter.isHidden())
            self.assertFalse(device_blocks_library_work(window))
            window._begin_stock_ipod_sync(path, [lists[1]])
            self.assertTrue(target._early_additions)
            self.assertEqual(target.footer_panel.counter.text(), '0/2')
            artwork.side_effect = ValueError('Selected source file unavailable')
            self.until(lambda: not target.busy and target.request is None)
            self.assertIsInstance(target.result, Exception)
            self.assertFalse(target._early_additions)
        window._begin_stock_ipod_sync(path, [lists[2]])
        self.until(lambda: not target.busy and target.request is None)
        self.assertNotIsInstance(target.result, Exception)
        names = {row['Title'] for row in read_ipod(path)['mhlp']}
        self.assertEqual(names.intersection(p.name for p in lists), {'List C'})

    def test_two_actual_target_reads_publish_host_cache_without_borrowing_root_workers(self):
        self.window._usb_device_rows.clear()  # A demanded reader may precede completed sidebar facts.
        self.window._current_device_path = self.paths[0]
        self.window._current_device_role = ''
        self.window._stock_view_warming.update(self.paths)
        self.window._update_device_action_state()
        self.assertFalse(self.window.eject_btn.isEnabled())
        completed = []
        for path in self.paths:
            self.manager.read(path, self.window._device_profiles[path],
                              after_result=lambda error, path=path:completed.append((path, error)))
        self.until(lambda:len(completed) == 2)
        self.assertEqual({path for path,error in completed}, set(self.paths))
        self.assertTrue(all(error is None for path,error in completed), completed)
        self.assertTrue(all(path in self.window._stock_view_cache for path in self.paths))
        self.assertFalse(self.window._device_coordinator.operations)
        self.assertIsNone(self.window._stock_view_worker)
        self.assertTrue(all(not target.busy for target in self.manager.targets.values()))
        self.assertEqual(self.window._stock_view_warming, set())
        self.assertTrue(self.window.eject_btn.isEnabled())

    def test_dual_classic_apple_connection_prepares_rockbox_without_export(self):
        self._connect_empty_dual(existing_identity=True)

    def test_dual_classic_first_connection_enrolls_and_initializes_together(self):
        self._connect_empty_dual(existing_identity=False)

    def test_signed_reconnect_keeps_shared_history_and_rockbox_only_occurrences(self):
        import struct
        from soundbox.library import Track
        self._connect_empty_dual(existing_identity=False)
        path = self.paths[0]
        root = Path(path)
        w = self.window
        old = w._stock_view_cache[path][0]
        history = root / 'iPod_Control/iTunes/Play Counts'
        header = b'mhdp' + struct.pack('<III', 96, 28, 2) + bytes(80)
        history.write_bytes(header + struct.pack('<IIIIIII', 2, 0, 0, 0, 0, 0, 0) + bytes(28))
        source = self.fixture.sources / 'rockbox-only.wav'
        fixture_support._wave24(source, 1856)
        original = source.read_bytes()
        w.lib.tracks_by_id['extra'] = Track('extra', 'Extra', 'Fixture', source.as_uri())
        self.fixture.playlist.keys = ['old', 'extra', 'new', 'extra']
        w._apply_loaded_library()
        self.assertTrue(w._save_state(invalidate_views=False))
        w._disconnect_attachment(path)
        w._device_coordinator.observe(DeviceSessionIdentity(path, root.stat().st_dev))
        w._device_mount_tokens[path] = root.stat().st_dev
        w._stock_view_cache.pop(path, None)
        reads = []
        with self.assertLogs('soundbox', level='INFO') as logs:
            self.manager.read(path, w._device_profiles[path], after_result=reads.append)
            self.until(lambda: bool(reads))
        self.assertEqual(reads, [None], self.messages)
        self.assertTrue(any('iPod inspection usb_mode=rockbox ' in line for line in logs.output))
        self.assertTrue(w._stock_view_cache[path][0].stock_format.signature_verified)
        target = self.manager.get(path)
        w._begin_dual_ipod_sync(path, [self.fixture.playlist], preconfirmed=True, confirmed=True)
        self.until(lambda: target.request is None and not target.busy and target.result is not None)
        self.assertNotIsInstance(target.result, Exception, self.messages)
        current = w._stock_view_cache[path][0]
        self.assertTrue(current.stock_format.signature_verified)
        self.assertEqual(len(current.tracks), 2)
        self.assertEqual(sum(t.play_count for t in current.tracks), sum(t.play_count for t in old.tracks) + 2)
        self.assertTrue(any([entry.title for entry in row.entries] == ['Existing', 'New']
                            for row in current.playlists))
        manifest = json.loads((root / '.soundbox/manifest.json').read_bytes())
        self.assertEqual(manifest['playlists']['stock-test']['tracks'], self.fixture.playlist.keys)
        kinds = [row['kind'] for row in manifest['files'].values()]
        self.assertEqual(kinds.count('shared-stock-media'), 2)
        self.assertEqual(kinds.count('rockbox-media'), 1)
        playlist, = (root / 'Playlists').glob('*.m3u8')
        entries = [line for line in playlist.read_text().splitlines() if line and not line.startswith('#')]
        self.assertEqual(len(entries), 4)
        self.assertEqual(entries[1], entries[3])
        self.assertEqual(source.read_bytes(), original)

    def _connect_empty_dual(self, *, existing_identity):
        import struct
        from soundbox.device_profile import inspect_device
        from soundbox.stock_ipod_signing_identity import resolve_stock_signing_identity

        path = self.paths[0]
        root = Path(path)
        control = root / 'iPod_Control'
        control.rename(self.fixture.base / 'unused-control')
        for folder in ('Device', 'iTunes', 'Tones', 'Music/F00', 'Music/F49'):
            (control / folder).mkdir(parents=True)
        (root / '.rockbox').mkdir()
        protected = [root / '.rockbox/config.cfg', *(control / 'iTunes' / name
                     for name in ('iTunesControl', 'iTunesPrefs', 'iTunesPrefs.plist'))]
        for item in protected:
            item.write_bytes(b'original')
        guid = '0011223344556677'
        self.facts[path] = replace(self.facts[path], model_number='', usb_mode='apple',
            usb_family='iPod Classic', firmware_version='2.0.5', usb_serial=guid, firewire_guid=guid)
        w = self.window
        database = control / 'iTunes/iTunesDB'
        identity = root / '.soundbox/ipod-identity.txt'
        if existing_identity:
            identity.parent.mkdir(exist_ok=True)
            identity.write_text(json.dumps(dict(profile='soundbox-ipod-identity-v1', firewire_guid=guid)))
            sidecar = identity.with_name('._ipod-identity.txt')
            metadata = struct.pack('>II16sHIII', 0x51607, 0x20000, b'Mac OS X', 1, 9, 38, 1) + b'x'
            for companion in (sidecar, control / '._Music', control / 'Music/._F00',
                              control / 'iTunes/._iTunesPrefs'):
                companion.write_bytes(metadata)
                protected.append(companion)
        else:
            self.assertFalse(identity.exists())

        preserved = {item: item.read_bytes() for item in protected}

        def connect():
            profile = inspect_device(root, 'msdos', firewire_guid=guid)
            w._device_profiles[path] = profile
            w._usb_device_rows[path] = (root.name, self.facts[path].free_bytes, None, profile)
            completed = []
            self.manager.read(path, profile, after_result=completed.append)
            self.until(lambda: bool(completed))
            self.assertEqual(completed, [None], self.messages)
            return w._stock_view_cache[path][0]

        with mock.patch('desktop.app.QMessageBox.question', side_effect=AssertionError('unexpected prompt')):
            with self.assertLogs('soundbox', level='INFO') as logs:
                initial = connect()
            self.assertTrue(any('iPod inspection usb_mode=apple ' in line for line in logs.output))
            self.assertEqual(json.loads(identity.read_bytes())['firewire_guid'], guid)
            self.assertFalse(initial.tracks)
            self.assertIsNone(initial.first_export)
            self.assertTrue(initial.stock_format.writable)
            self.assertFalse((root / '.soundbox/manifest.json').exists())
            self.assertEqual({item: item.read_bytes() for item in protected}, preserved)
            journal, = (root / '.soundbox/stock-ipod-recovery').glob('*/plan.json')
            self.assertEqual(json.loads(journal.read_bytes())['transaction_state'], 'committed')
            before = database.read_bytes(), database.stat().st_ino
            self.assertEqual(connect().identity_key, initial.identity_key)
            candidate = resolve_stock_signing_identity(root, preferences_path=self.fixture.base / 'no-prefs')
            self.assertEqual(candidate, guid)
            self.facts[path] = replace(self.facts[path], usb_mode='rockbox', usb_serial='ROCKBOX',
                                       firewire_guid=candidate)
            w._stock_view_cache.pop(path)
            with self.assertLogs('soundbox', level='INFO') as logs:
                connected = connect()
            self.assertTrue(any('iPod inspection usb_mode=rockbox ' in line for line in logs.output))
            self.assertTrue(connected.stock_format.signature_verified)
            self.assertTrue(connected.stock_format.writable)
            self.assertEqual(before, (database.read_bytes(), database.stat().st_ino))
        w._begin_dual_ipod_sync(path, [self.fixture.playlist], preconfirmed=True, confirmed=True)
        target = self.manager.get(path)
        self.until(lambda: target.request is None and not target.busy and target.result is not None)
        self.assertNotIsInstance(target.result, Exception, self.messages)
        self.assertTrue((root / '.soundbox/manifest.json').is_file())
        self.assertEqual(len(w._stock_view_cache[path][0].tracks), 2)

    def test_empty_hfs_classic_first_export_and_followup_use_real_desktop_route(self):
        from soundbox.device_profile import inspect_device
        from soundbox.stock_ipod_capture import capture_stock_ipod_native
        from soundbox.stock_ipod_signing import verified_stock_signing_context
        path = self.paths[0]
        root = Path(path)
        (root / 'iPod_Control').rename(self.fixture.base / 'unused-control')
        control = root / 'iPod_Control'
        for folder in ('Device', 'iTunes', 'Music/F00'):
            (control / folder).mkdir(parents=True)
        (control / 'iTunes/iTunesControl').touch()
        (control / 'iTunes/iTunesLock').touch()
        guid = '0011223344556677'
        w = self.window
        self.facts[path] = replace(self.facts[path], model_number='MC293', usb_mode='apple',
            usb_family='iPod Classic', firmware_version='2.0.5', usb_serial=guid, firewire_guid=guid,
            filesystem_name='Mac OS Extended (Journaled)')
        self.enterContext(mock.patch('desktop.app.device_fs', return_value='hfs+'))
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_fs', return_value='hfs+'))
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_facts', return_value=self.facts[path]))
        profile = inspect_device(root, 'hfs+', firewire_guid=guid)
        w._device_profiles[path] = profile
        w._usb_device_rows[path] = (root.name, self.facts[path].free_bytes, None, profile)
        w._current_device_path = path
        w._current_device_role = ''
        w._stock_view_warming.add(path)
        completed = []
        self.manager.read(path, profile, after_result=completed.append)
        self.until(lambda:bool(completed))
        self.assertEqual(completed, [None])
        initial = w._stock_view_cache[path][0]
        self.assertIsNotNone(initial.first_export)
        self.assertTrue(w.device_sync_btn.isEnabled())
        self.assertFalse((control / 'iTunes/iTunesDB').exists())
        self.assertFalse((control / 'Artwork').exists())
        self.manager.dispatch('_begin_stock_ipod_sync', path, [self.fixture.playlist])
        target = self.manager.get(path)
        self.until(lambda:target.request is None and not target.busy)
        self.assertFalse(self.messages, self.messages)
        self.assertEqual(target.result.copied_tracks, 2)
        snapshot = w._stock_view_cache[path][0]
        self.assertIsNone(snapshot.first_export)
        self.assertEqual(snapshot.identity_key, initial.identity_key)
        self.assertEqual(w._stock_device_key(path), snapshot.identity_key)
        self.assertEqual(len(snapshot.tracks), 2)
        actual = capture_stock_ipod_native(path, include_artwork=True)
        verified_stock_signing_context(actual.database, guid)
        self.assertEqual(snapshot.database_sha256, actual.database_sha256)
        self.manager.dispatch('_begin_stock_ipod_sync', path, [self.fixture.playlist])
        self.until(lambda:target.request is None and not target.busy)
        self.assertFalse(self.messages, self.messages)
        self.assertEqual(len(w._stock_view_cache[path][0].tracks), 2)
        self.assertEqual(len(list((control / 'Music').rglob('*.wav'))), 2)

    def test_actual_source_capture_and_stock_writer_finish_with_target_local_results(self):
        completed = []
        for path in self.paths:
            self.manager.read(path, self.window._device_profiles[path],
                              after_result=lambda error:completed.append(error))
        self.until(lambda:len(completed) == 2)
        for path in self.paths:
            self.manager.dispatch('_begin_stock_ipod_sync', path, [self.fixture.playlist])
        self.until(lambda:all(target.request is None and not target.busy
                              and target._device_coordinator.last_result is not None
                              and target._device_coordinator.last_result.committed
                              for target in self.manager.targets.values()))
        for target in self.manager.targets.values():
            self.assertIsNotNone(target.result, 'Successful target discarded its actual writer result')
            self.assertNotIsInstance(target.result, Exception)
            self.assertEqual(target.result.copied_tracks, 1)
            self.assertEqual(target.progress.value(), 1000)
            self.assertFalse(target._device_finalization_refreshing)
            self.assertIsNone(target._device_finalization_token)
        self.assertIsNone(self.window._stock_commit_worker)
        self.assertFalse(self.window._device_coordinator.operations)


    def test_failed_canonical_ack_retains_usable_export_and_retry_needs_no_media_copy(self):
        from clickwheel.ipod import read_ipod
        from desktop.ipod_exports import PENDING
        from soundbox import stock_ipod_capture
        from soundbox.export_session import SessionPhase
        from soundbox.state_repository import StateRepository
        from soundbox.stock_ipod_info import read_stock_ipod_header
        from soundbox.sync import DeviceSession

        path = self.paths[0]
        # Ordinary discovery supplies the exact native library ID. This fixture
        # bypasses discovery, so capture it from this generated catalog too.
        profile = replace(self.window._device_profiles[path],
            library_persistent_id=read_stock_ipod_header(path).library_persistent_id)
        self.window._device_profiles[path] = profile
        label, free, drift, _profile = self.window._usb_device_rows[path]
        self.window._usb_device_rows[path] = (label, free, drift, profile)
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_fs', return_value='msdos'))
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_facts',
            side_effect=lambda device, **_options:self.facts[str(device)]))
        read = []
        self.manager.read(path, self.window._device_profiles[path], after_result=read.append)
        self.until(lambda:bool(read))
        self.assertEqual(read, [None])
        target = self.manager.get(path)
        repository = self.window._state_repository
        actual_commit = repository.commit_patch
        actual_capture = stock_ipod_capture.capture_stock_ipod_native
        native = Path(path) / 'iPod_Control/iTunes/iTunesDB'
        final_reads, failures = [], []
        ack_entered, ack_release = Event(), Event()
        self.releases.append(ack_release)

        def capture(*args, **kwargs):
            result = actual_capture(*args, **kwargs)
            if target._device_finalization_refreshing:
                final_reads.append(result)
            return result

        def fail_ack(patch, **kwargs):
            _replacements, removals = patch.edits()
            if any(leaf[:2] == ('settings', PENDING) for leaf in removals):
                self.assertEqual(len(final_reads), 1, 'ACK preceded actual native final readback')
                self.assertIsNone(target._stock_view_worker, 'ACK preceded reader retirement')
                self.assertIsNone(target._stock_commit_worker, 'ACK preceded writer retirement')
                self.assertEqual(target.result.copied_tracks, 1)
                failures.append((native.read_bytes(), target.result.committed_plan))
                ack_entered.set()
                if not ack_release.wait(4):
                    raise AssertionError('Generated canonical ACK was never released')
                raise OSError('Generated canonical export acknowledgement failure')
            return actual_commit(patch, **kwargs)

        with mock.patch.object(stock_ipod_capture, 'capture_stock_ipod_native', side_effect=capture), \
                mock.patch.object(repository, 'commit_patch', side_effect=fail_ack):
            self.manager.dispatch('_begin_stock_ipod_sync', path, [self.fixture.playlist])
            self.until(ack_entered.is_set)
            try:
                # Dispatch the visible final frame while the real canonical
                # worker still owns the unacknowledged saved intention.
                self.app.processEvents()
                self.assertTrue(target._pending_ack)
                self.assertLess(target.progress.value(), 1000)
                self.assertIsNotNone(target.request)
                self.assertTrue(self.manager.owned(path))
                self.assertIsNone(target._stock_commit_worker)
                self.assertIsNone(target._stock_view_worker)
                self.assertEqual(len(final_reads), 1)
                self.assertNotEqual(target.status_label.text(), 'Export Completed')
                self.assertRegex(target.status_label.text().casefold(), r'finaliz|finish',
                    'Unacknowledged export must still describe finalization')
            finally:
                ack_release.set()
            self.until(lambda:target.request is None and not target.busy and bool(failures))

        self.assertEqual(len(failures), 1)
        self.assertIsInstance(target.result, OSError)
        self.assertIn('Generated canonical export acknowledgement failure', str(target.result))
        self.assertEqual(target.native_session.model.snapshot().phase, SessionPhase.FAILED)
        self.assertLess(target.progress.value(), 1000)
        self.assertIn('acknowledgement needs attention', target.status_label.text())
        self.assertFalse(target.status_label.isHidden())
        self.assertFalse(self.window._device_coordinator.operations)
        self.assertFalse(target._device_finalization_refreshing)
        self.assertIsNone(target._device_finalization_token)
        self.assertFalse(self.manager.owned(path))
        self.assertTrue(self.manager.needs_sync(path))
        durable = StateRepository(self.window._data_file).load()['settings'][PENDING]
        self.assertEqual(durable, self.window.settings[PENDING])
        self.assertEqual(len(durable), 1)
        intention = next(iter(durable.values()))
        self.assertEqual(intention['selection'][0]['keys'], ['old', 'new'])
        self.assertEqual(native.read_bytes(), failures[0][0])
        published = read_ipod(path)
        playlist = next(row for row in published['mhlp'] if row['Title'] == self.fixture.playlist.name)
        self.assertEqual(len(playlist['items']), 2)
        copied = Path(path) / failures[0][1].copies[0].relative_path
        audio = copied.read_bytes()
        self.assertEqual(audio, self.fixture.new_source.read_bytes())

        witness = self.window._stock_catalog_witness_cache.get(path)
        self.assertIsNotNone(witness, failures[0][1].catalog_warning)
        self.assertEqual(witness.source, (str(self.window.lib.source), self.window.lib.source_kind,
            self.window.lib.source_library_id))
        self.assertEqual(witness.device_key, self.window._stock_view_cache[path][0].identity_key)
        self.assertEqual(witness.database_sha256, self.window._stock_view_cache[path][0].database_sha256)

        # A later explicit Sync resolves the retained source identity, accepts
        # the real no-write catalog proof, and durably acknowledges both leaves.
        selection = self.manager.resume_selection(path)
        self.assertEqual(selection[0].keys, ['old', 'new'])
        with mock.patch.object(DeviceSession, 'atomic_copy_verified',
                side_effect=AssertionError('An ACK retry copied audio again')):
            self.window._sync_device(path)
            self.until(lambda:target.request is None and not target.busy and not self.manager.needs_sync(path))
        self.assertNotIsInstance(target.result, Exception)
        self.assertEqual(target.result.copied_tracks, 0)
        self.assertFalse(target.result.committed_plan.requires_commit)
        self.assertEqual(target.progress.value(), 1000)
        self.assertEqual(target.native_session.model.snapshot().phase, SessionPhase.COMPLETE)
        self.assertEqual(StateRepository(self.window._data_file).load()['settings'][PENDING], {})
        self.assertEqual(native.read_bytes(), failures[0][0])
        self.assertEqual(copied.read_bytes(), audio)
        self.assertFalse(self.window._device_coordinator.operations)
        self.assertFalse(self.manager.owned(path))


    def test_addition_during_canonical_ack_keeps_one_session_until_unique_three_complete(self):
        from clickwheel.ipod import read_ipod
        from desktop.ipod_exports import PENDING
        from soundbox import stock_ipod, stock_ipod_capture
        from soundbox.export_session import SessionPhase
        from soundbox.library import Playlist, Track
        from soundbox.state_repository import StateRepository
        from soundbox.stock_ipod_info import read_stock_ipod_header

        path = self.paths[0]
        for identity, frames in (('second-new', 1950), ('third-new', 2200)):
            source = self.fixture.sources / (identity + '.wav')
            fixture_support._wave(source, frames, frames // 4)
            self.window.lib.tracks_by_id[identity] = Track(identity, identity, 'Fixture', source.as_uri(), total_time=1)
        first = Playlist('First admission', [], ['new', 'second-new'], pid='ack-first')
        added = Playlist('Added admission', ['Folder'],
            ['third-new', 'new', 'second-new'], pid='ack-added')
        self.window.lib.playlists = [first, added]
        self.window.__dict__['art_cache'] = self.window.art_cache.for_library(self.window.lib)
        self.window._sync_playlists_cache = None
        self.assertTrue(self.window._save_state(invalidate_views=False))
        profile = replace(self.window._device_profiles[path],
            library_persistent_id=read_stock_ipod_header(path).library_persistent_id)
        self.window._device_profiles[path] = profile
        label, free, drift, _profile = self.window._usb_device_rows[path]
        self.window._usb_device_rows[path] = (label, free, drift, profile)
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_fs', return_value='msdos'))
        self.enterContext(mock.patch('desktop.stock_catalog_sync.device_facts',
            side_effect=lambda device, **_options:self.facts[str(device)]))
        read = []
        self.manager.read(path, profile, after_result=read.append)
        self.until(lambda:bool(read))
        self.assertEqual(read, [None])
        target = self.manager.get(path)
        repository = self.window._state_repository
        actual_patch = repository.commit_patch
        actual_commit = stock_ipod.commit_stock_ipod_sync
        actual_capture = stock_ipod_capture.capture_stock_ipod_native
        actual_status = target._set_status_text
        ack_entered, ack_release = Event(), Event()
        self.releases.append(ack_release)
        plans, acknowledgements, final_reads, completions = [], [], [], []

        def commit(plan, *args, **kwargs):
            plans.append(plan)
            return actual_commit(plan, *args, **kwargs)

        def capture(*args, **kwargs):
            result = actual_capture(*args, **kwargs)
            if target._device_finalization_refreshing:
                final_reads.append(result)
            return result

        def patch(pending, **kwargs):
            _replacements, removals = pending.edits()
            if any(leaf[:2] == ('settings', PENDING) for leaf in removals):
                acknowledgements.append(removals)
                if len(acknowledgements) == 1:
                    ack_entered.set()
                    if not ack_release.wait(6):
                        raise AssertionError('Generated successful ACK was never released')
            return actual_patch(pending, **kwargs)

        def status(text, *args, **kwargs):
            before = target.status_label.text()
            result = actual_status(text, *args, **kwargs)
            if target.status_label.text() == 'Export Completed' and before != 'Export Completed':
                snapshot = target.native_session.model.snapshot()
                completions.append((snapshot.phase, snapshot.completed, snapshot.total,
                                    deepcopy(self.window.settings.get(PENDING, {}))))
            return result

        with mock.patch.object(repository, 'commit_patch', side_effect=patch), \
                mock.patch.object(stock_ipod, 'commit_stock_ipod_sync', side_effect=commit), \
                mock.patch.object(stock_ipod_capture, 'capture_stock_ipod_native', side_effect=capture), \
                mock.patch.object(target, '_set_status_text', side_effect=status):
            self.window._begin_stock_ipod_sync(path, [first])
            self.until(ack_entered.is_set)
            session = target.native_session
            operation_id = session.model.operation_id
            try:
                self.assertTrue(target._pending_ack)
                self.assertLess(target.progress.value(), 1000)
                self.assertIsNotNone(target.request)
                self.assertTrue(self.manager.owned(path))
                self.assertIsNone(target._stock_commit_worker)
                self.assertIsNone(target._stock_view_worker)
                self.assertEqual(len(final_reads), 1)
                self.assertEqual(len(plans), 1)
                self.assertEqual(completions, [])
                self.assertRegex(target.status_label.text().casefold(), r'finaliz|finish')
                self.window._begin_stock_ipod_sync(path, [added])
                self.assertIs(target.native_session, session)
                self.assertEqual(session.model.operation_id, operation_id)
                self.assertTrue(target.progress.session_view.uncertain)
                self.assertTrue(session.holding)
                self.app.processEvents()
                self.assertEqual(completions, [])
            finally:
                ack_release.set()
            self.until(lambda:target.request is None and not target.busy and not self.manager.needs_sync(path))

        self.assertEqual([len(plan.copies) for plan in plans], [2, 1])
        self.assertEqual(len(acknowledgements), 2)
        self.assertEqual(len(final_reads), 2)
        self.assertIs(target.native_session, session)
        self.assertEqual(session.model.operation_id, operation_id)
        self.assertEqual(session.model.snapshot().phase, SessionPhase.COMPLETE)
        self.assertEqual(session.model.snapshot().completed, 3)
        self.assertEqual(session.model.snapshot().total, 3)
        self.assertEqual(target.progress.value(), 1000)
        published = read_ipod(path)
        native = {row['Title']:row for row in published['mhlp']}
        from clickwheel.ipod import get_ipod_tracks
        titles = {row['trackID']:row['title'] for row in get_ipod_tracks(published)}
        self.assertEqual([titles[row['trackID']] for row in native[first.name]['items']],
                         ['New', 'second-new'])
        self.assertEqual([titles[row['trackID']] for row in native[added.name]['items']],
                         ['third-new', 'New', 'second-new'])
        self.assertEqual(target.result.catalog_warning, '')
        self.assertEqual(completions, [(SessionPhase.COMPLETE, 3, 3, {})],
            (target.status_label.text(), target._status_generation,
             target._ipod_export_progress, target._deferred_completion,
             getattr(target, '_ipod_completion', None), target.result.catalog_warning,
             target.result.shadow_warning, target.result.artwork_warning, target.result.catalog_notice))
        self.assertEqual(StateRepository(self.window._data_file).load()['settings'][PENDING], {})
        self.assertEqual(len(native[first.name]['items']), 2)
        self.assertEqual(len(native[added.name]['items']), 3)
        self.assertNotIn('Folder / ' + added.name, native)
        self.assertFalse(self.window._device_coordinator.operations)
        self.assertFalse(self.manager.owned(path))


    def test_actual_zero_song_cancel_retains_canonical_intention_across_reconnect(self):
        from desktop.ipod_exports import PENDING
        from soundbox import stock_ipod
        from soundbox.operation_control import OperationCancelled
        path = self.paths[0]
        completed = []
        for device in self.paths:
            self.manager.read(device, self.window._device_profiles[device], after_result=completed.append)
        self.until(lambda:len(completed) == 2)
        self.assertEqual(completed, [None, None])
        native = Path(path) / 'iPod_Control/iTunes/iTunesDB'
        before = native.read_bytes()
        entered, release = Event(), Event()
        sibling_entered, sibling_release = Event(), Event()
        self.releases.extend((release, sibling_release))
        real_commit = stock_ipod.commit_stock_ipod_sync
        def held_commit(plan, *args, **kwargs):
            if plan.target == Path(path).resolve():
                entered.set()
                if not release.wait(4):
                    raise AssertionError('Generated held writer was not released')
            elif plan.target == Path(self.paths[1]).resolve():
                sibling_entered.set()
                if not sibling_release.wait(4):
                    raise AssertionError('Generated sibling writer was not released')
            return real_commit(plan, *args, **kwargs)
        with mock.patch.object(stock_ipod, 'commit_stock_ipod_sync', side_effect=held_commit):
            self.manager.dispatch('_begin_stock_ipod_sync', path, [self.fixture.playlist])
            self.manager.dispatch('_begin_stock_ipod_sync', self.paths[1], [self.fixture.playlist])
            self.until(lambda:entered.is_set() and sibling_entered.is_set())
            target = self.manager.get(path)
            self.assertTrue(self.manager.needs_sync(path))
            records = tuple(self.window.settings[PENDING].values())
            self.assertTrue(records)
            captured = next(row for row in records if row['volume_uuid'] == self.facts[path].volume_uuid)
            self.assertEqual(captured['selection'][0]['keys'], ['old', 'new'])
            sibling = self.manager.get(self.paths[1])
            sibling_worker = sibling._stock_commit_worker
            sibling_caption = sibling.status_label.text()
            sibling_progress = sibling.progress.value()
            self.manager.cancel(path)
            self.assertFalse(sibling_worker.cancellation.is_set())
            release.set()
            self.until(lambda:target.request is None and not target.busy)
            self.assertIs(sibling._stock_commit_worker, sibling_worker)
            self.assertEqual(sibling.status_label.text(), sibling_caption)
            self.assertEqual(sibling.progress.value(), sibling_progress)
            sibling_release.set()
            self.until(lambda:sibling.request is None and not sibling.busy)
            self.assertIsNotNone(sibling.result)
            self.assertNotIsInstance(sibling.result, Exception)
            self.assertFalse(sibling.result.cancelled)
        self.assertIsInstance(target.result, OperationCancelled)
        self.assertEqual(native.read_bytes(), before)
        self.assertEqual(self.fixture.playlist.keys, ['old', 'new'])
        self.assertTrue(self.manager.needs_sync(path))
        self.window._device_coordinator.disconnect(path)
        self.window._device_coordinator.observe(DeviceSessionIdentity(path, Path(path).stat().st_dev))
        replacement = self.manager.get(path)
        self.assertIsNot(replacement, target)
        self.assertTrue(self.manager.needs_sync(path))
        self.fixture.playlist.keys = ['new', 'old', 'new']
        resumed = self.manager.resume_selection(path)
        self.assertEqual(resumed[0].keys, ['new', 'old', 'new'])
        self.assertEqual(captured['selection'][0]['keys'], ['old', 'new'])


    def test_root_dual_entry_routes_real_composite_writer_through_exact_target_owner(self):
        from soundbox.manifest import playlist_key
        path = self.paths[0]
        (Path(path) / '.rockbox').mkdir()
        self.window._device_profiles[path] = replace(self.window._device_profiles[path],
            kind='dual_boot', has_rockbox=True, rockbox_export=True)
        completed = []
        self.window._read_stock_device_view(path, self.window._device_profiles[path], after_result=completed.append)
        self.until(lambda:bool(completed))
        self.assertEqual(completed, [None])
        self.window._begin_dual_ipod_sync(path, [self.fixture.playlist], preconfirmed=True, confirmed=True)
        target = self.manager.get(path)
        self.until(lambda:target.request is None and not target.busy and target.result is not None)
        self.assertNotIsInstance(target.result, Exception, self.messages)
        self.assertFalse(target.result.cancelled)
        manifest = json.loads((Path(path) / '.soundbox/manifest.json').read_bytes())
        playlist = manifest['playlists'][playlist_key(self.fixture.playlist)]
        self.assertEqual(playlist['tracks'], ['old', 'new'])
        native = self.window._stock_view_cache[path][0]
        self.assertTrue(any(row.title == playlist['native_device_name'] for row in native.playlists))
        self.assertEqual(playlist['name'], self.fixture.playlist.name)
        self.assertEqual(target.progress.value(), 1000)
        self.assertIsNone(self.window._dual_commit_worker)
        self.assertIsNone(self.window._device_coordinator.primary)


    def _discover_generated_usb(self, busy):
        from desktop.trees import DEVPATH_ROLE
        from desktop.workers import OneShotTask
        w = self.window
        entered, release = Event(), Event()
        self.releases.append(release)
        target = self.manager.get(self.paths[0])
        worker = None
        if busy:
            def held():
                entered.set()
                if not release.wait(4):
                    raise AssertionError('Generated discovery owner was never released')
                return None
            worker = OneShotTask(held)
            target._stock_commit_worker = worker
            worker.finished.connect(lambda:target._finish_device_result_worker('_stock_commit_worker', worker, lambda _result:None))
            target._start_device_worker(worker, target.path, 'commit')
            self.until(entered.is_set)
        new_path = str(self.fixture.base / 'PLAIN-USB')
        Path(new_path).mkdir()
        self.facts[new_path] = replace(self.facts[self.paths[1]], volume_uuid='new-generic-usb')
        profiles = dict(w._device_profiles)
        profiles[new_path] = DeviceProfile(kind='generic_usb', label='USB', filesystem='msdos',
            has_rockbox=False, has_stock_ipod=False, rockbox_export=False, stock_preview=False, stock_write=False)
        calls = []
        def discovered(*, skip_paths=(), only_paths=None):
            calls.append((frozenset(skip_paths), frozenset(only_paths or ())))
            return [(Path(path).name, path, self.facts[path].free_bytes) for path in profiles
                    if path not in skip_paths and (only_paths is None or path in only_paths)]
        self.enterContext(mock.patch('desktop.devices.list_devices', side_effect=discovered))
        self.enterContext(mock.patch('desktop.devices.device_profile', side_effect=lambda path:profiles[path]))
        self.enterContext(mock.patch('desktop.devices.discovery_needs_retry', return_value=False))
        w._mount_snapshot = tuple((path, Path(path).stat().st_dev, 0, 'generated') for path in profiles)
        w._device_mount_refresh_pending = True
        if busy:
            # Exercise the production root busy gate; an accidentally admitted
            # legacy scanner refuses before it can inspect any actual mount.
            self.enterContext(mock.patch('desktop.app.DeviceScanWorker', side_effect=AssertionError('Busy root started full scanner')))
            w._isolated = False
            try:
                _REAL_DEVICE_REFRESH(w, force=True)
            finally:
                w._isolated = True
        else:
            w._schedule_device_connections()
        self.until(lambda:any(w.device_tree.topLevelItem(index).data(0, DEVPATH_ROLE) == new_path
                              for index in range(w.device_tree.topLevelItemCount())))
        self.assertIn(new_path, w._device_coordinator.mounts)
        self.assertEqual(w._device_profiles[new_path].kind, 'generic_usb')
        self.assertTrue(calls)
        if busy:
            self.assertIn(target.path, calls[0][0])
            self.assertNotIn(target.path, calls[0][1])
            self.assertIs(target._stock_commit_worker, worker)
            self.assertTrue(worker.isRunning())
            self.assertFalse(worker.cancellation.is_set())
            release.set()
            self.until(lambda:target._stock_commit_worker is None)

    def test_root_hotplug_discovers_other_usb_before_busy_owner_joins(self):
        self._discover_generated_usb(busy=True)

    def test_root_hotplug_discovers_ordinary_usb_while_idle(self):
        self._discover_generated_usb(busy=False)

    def _shared_generated_native_source(self):
        from tests import test_cdj_integration as cdj_support
        cdj_support.CdjIntegrationTests.setUpClass()
        case = cdj_support.CdjIntegrationTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.lib.source = str(case.root / 'generated-master.db')
        shared_audio = case.root / 'shared.wav'
        fixture_support._wave(shared_audio, 88_200, 200)
        case.lib.tracks_by_id['17'].location_uri = shared_audio.as_uri()
        case.lib.tracks_by_id['17'].source_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, 'generated-track-17'))
        case.request['tracks'][0].update(source_path=str(shared_audio), duration_sec=2,
            file_size=shared_audio.stat().st_size, bitrate=1411)
        case.lib.source_playlist_catalog = {'nodes':[dict(ID=case.playlist.pid,
            UUID=str(uuid.uuid5(uuid.NAMESPACE_URL, 'generated-cdj-playlist')), rb_local_deleted=0)]}
        for path in self.paths:
            self.facts[path] = replace(self.facts[path], volume_uuid=str(uuid.uuid5(uuid.NAMESPACE_URL, path)))
        self.window.lib = case.lib
        self.window._apply_loaded_library()
        self.assertTrue(self.window._save_state(invalidate_views=False))

        def captured(_library, tracks, **_kwargs):
            value = deepcopy(case.request)
            ids = {int(track.track_id) for track in tracks}
            value['tracks'] = [row for row in value['tracks'] if int(row['id']) in ids]
            value['track_extras'] = [row for row in value['track_extras'] if int(row['source_id']) in ids]
            return value

        # Only the source SQL boundary uses the required frozen native DTO.
        # All source/canonical capture, acquisition, rendering and writes run.
        self.enterContext(mock.patch('soundbox.cdj_source.capture_metadata', side_effect=captured))
        self.enterContext(mock.patch('desktop.cdj_exports.device_facts', side_effect=lambda path, **_kw:self.facts[str(path)]))
        completed = []
        for path in self.paths:
            self.manager.read(path, self.window._device_profiles[path], after_result=completed.append)
        self.until(lambda:len(completed) == 2)
        self.assertEqual(completed, [None, None])
        return case

    def _held_actual_native_copies(self):
        from soundbox import stock_ipod
        entered = {path:Event() for path in self.paths}
        releases = {path:Event() for path in self.paths}
        self.releases.extend(releases.values())
        actual = stock_ipod.commit_stock_ipod_sync

        def held(plan, on_track_committed=None, **kwargs):
            path = next(path for path in self.paths if Path(path).resolve() == plan.target)
            def copied(relative):
                if on_track_committed is not None:
                    on_track_committed(relative)
                self.assertTrue((plan.target / relative).is_file())
                if not entered[path].is_set():
                    entered[path].set()
                    if not releases[path].wait(8):
                        raise AssertionError('Generated native copy was not released')
            return actual(plan, copied, **kwargs)

        self.enterContext(mock.patch.object(stock_ipod, 'commit_stock_ipod_sync', side_effect=held))
        return entered, releases

    def _hold_actual_cdj_copy(self):
        from soundbox import cdj_transaction
        entered, release = Event(), Event()
        self.releases.append(release)
        actual = cdj_transaction.commit

        def held(plan, **kwargs):
            original = kwargs.get('on_progress', lambda *_args:None)
            def copied(done, total, label):
                original(done, total, label)
                if label.startswith('Contents/') and not entered.is_set():
                    self.assertTrue((plan.target / label).is_file())
                    entered.set()
                    if not release.wait(8):
                        raise AssertionError('Generated CDJ copy was not released')
            return actual(plan, **{**kwargs, 'on_progress':copied})

        self.enterContext(mock.patch.object(cdj_transaction, 'commit', side_effect=held))
        return entered, release

    def test_collection_import_during_planning_and_copy_keeps_both_final_reads_valid(self):
        from soundbox import stock_ipod
        from desktop.ipod_exports import PENDING
        w = self.window
        reads = []
        for path in self.paths:
            self.manager.read(path, w._device_profiles[path], after_result=reads.append)
        self.until(lambda: len(reads) == 2)
        self.assertEqual(reads, [None, None])
        entered, release = self._held_actual_native_copies()
        first, second = self.paths
        plan = stock_ipod.plan_stock_ipod_sync

        def hold_first(*args, **kwargs):
            result = plan(*args, **kwargs)
            if args[2] == first:
                entered[first].set()
                self.assertTrue(release[first].wait(8))
            return result

        self.enterContext(mock.patch.object(stock_ipod, 'plan_stock_ipod_sync', side_effect=hold_first))
        for path in self.paths:
            w._begin_stock_ipod_sync(path, [self.fixture.playlist])
        self.until(lambda: entered[first].is_set() and entered[second].is_set())
        w._show_collection()
        original = set(w.lib.tracks_by_id)
        audio = self.fixture.sources / 'unrelated.wav'
        fixture_support._wave(audio, 44100, 411)
        w._import_files([str(audio)])
        self.until(lambda: len(set(w.lib.tracks_by_id) - original) == 1)
        for event in release.values():
            event.set()
        self.until(lambda: all(t.request is None and not t.busy for t in self.manager.targets.values()))
        for path in self.paths:
            target = self.manager.get(path)
            self.assertNotIsInstance(target.result, Exception)
            self.assertEqual(target.result.copied_tracks, 1)
        self.assertFalse(w.settings.get(PENDING))
        self.assertFalse(self.messages)

    def test_remount_after_stock_copy_retires_only_disconnected_owner(self):
        from soundbox.operation_control import OperationCancelled
        case = self._shared_generated_native_source()
        entered, releases = self._held_actual_native_copies()
        for path in self.paths:
            self.window._begin_stock_ipod_sync(path, [case.playlist])
        self.until(lambda: all(event.is_set() for event in entered.values()))
        path, sibling = self.paths
        original = self.manager.get(path)
        self.window._disconnect_attachment(path)
        self.window._device_coordinator.observe(DeviceSessionIdentity(path, Path(path).stat().st_dev))
        self.manager.kick()
        self.assertTrue(self.manager.owned(path))
        releases[path].set()
        self.until(lambda: not original.busy)
        self.assertFalse(self.window._device_operation_owned(path, domain='ipod'))
        self.assertIsInstance(original.result, OperationCancelled)
        self.assertTrue(self.manager.needs_sync(path))
        self.assertTrue(self.manager.owned(sibling))
        releases[sibling].set()
        self.until(lambda: not self.manager.owned(sibling))
        self.assertEqual(self.manager.get(sibling).result.copied_tracks, 1)
        self.assertFalse(self.manager.needs_sync(sibling))

    def test_two_native_copy_streams_and_separate_usb_copy_run_concurrently(self):
        from soundbox.cdj_usb import read_library
        from soundbox.device_operations import Phase
        case = self._shared_generated_native_source()
        entered, releases = self._held_actual_native_copies()
        cdj_entered, cdj_release = self._hold_actual_cdj_copy()
        usb = str(self.fixture.base / 'THIRD-USB')
        Path(usb).mkdir()
        identity = DeviceSessionIdentity(usb, Path(usb).stat().st_dev)
        self.window._device_coordinator.observe(identity)
        self.window._device_mount_tokens[usb] = identity.mount_token
        self.facts[usb] = replace(self.facts[self.paths[1]], volume_uuid=str(uuid.uuid5(uuid.NAMESPACE_URL, usb)))
        self.window._device_profiles[usb] = DeviceProfile('generic_usb', 'USB', 'msdos',
            False, False, False, False, False)
        for path in self.paths:
            self.window._begin_stock_ipod_sync(path, [case.playlist])
        self.assertTrue(self.window._begin_cdj_export(usb, [case.playlist]))
        self.until(lambda:all(event.is_set() for event in entered.values()) and cdj_entered.is_set())
        states = tuple(self.window._device_coordinator.operations.values())
        self.assertEqual({state.command.target.path for state in states if state.phase == Phase.EXECUTING},
                         {*self.paths, usb})
        self.assertIsNone(self.window._stock_commit_worker)
        for release in releases.values():
            release.set()
        cdj_release.set()
        controller = self.window._cdj_exports
        self.until(lambda:all(target.request is None and not target.busy
                              for target in self.manager.targets.values())
                   and not controller.tasks.pending and all(lane.request is None for lane in controller.lanes.values()))
        for target in self.manager.targets.values():
            self.assertNotIsInstance(target.result, Exception)
            self.assertEqual(target.result.copied_tracks, 1)
        native = read_library(usb, identity.mount_token, check_pair=True)
        self.assertEqual({song.source_id for song in native.songs}, {'17'})

    def test_ipod_rejects_both_cdj_requests_during_native_copy(self):
        case = self._shared_generated_native_source()
        entered, releases = self._held_actual_native_copies()
        cdj_entered, cdj_release = self._hold_actual_cdj_copy()
        path = self.paths[0]
        self.window._begin_stock_ipod_sync(path, [case.playlist])
        self.until(entered[path].is_set)
        owner = self.manager.get(path)
        worker = owner._stock_commit_worker
        for role in ('ipod_usb', 'generic_usb'):
            self.assertFalse(self.window._begin_cdj_export(path, [case.playlist], target_role=role))
        self.assertFalse(cdj_entered.is_set())
        self.assertIs(owner._stock_commit_worker, worker)
        self.assertTrue(worker.isRunning())
        self.assertFalse(worker.cancellation.is_set())
        releases[path].set()
        self.until(lambda: not owner.busy)
        self.assertNotIsInstance(owner.result, Exception)
        self.assertFalse(cdj_entered.is_set())
        self.assertFalse((Path(path) / 'PIONEER').exists())

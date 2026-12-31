"""Actual Qt continuous native exports, successor rollback and joined refresh."""
from dataclasses import replace
from pathlib import Path
import json
from threading import Event
from time import monotonic
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from PySide6.QtCore import QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from desktop.app import MainWindow
from desktop.devices import DeviceFacts
from soundbox import dual_ipod, manifest, rekordbox_xml, stock_ipod
from soundbox.artwork import ArtCache, ArtResult
from soundbox.device_operations import DeviceSessionIdentity
from soundbox.device_profile import DeviceProfile
from soundbox.library import Playlist
from soundbox.providers import Providers
from soundbox.stock_ipod_capture import capture_stock_ipod_native
from clickwheel.ipod import read_ipod
from soundbox.stock_ipod_format import inspect_stock_write_format
from soundbox.stock_ipod_info import read_stock_ipod_header
from soundbox.sync import DeviceSession
from tests import test_dual_ipod as fixtures


class QueuedExportJourneys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def until(self, condition):
        # Let real Python writers run while Cocoa dispatches their queued
        # signals. Repeated QTest.qWait calls can starve those workers' GIL.
        deadline = monotonic() + 15
        loop = QEventLoop()
        timer = QTimer()
        timer.setInterval(5)
        def poll():
            if condition() or monotonic() >= deadline:
                loop.quit()
        timer.timeout.connect(poll)
        timer.start()
        try:
            if not condition():
                loop.exec()
        finally:
            timer.stop()
        self.assertTrue(condition(), 'Actual queued export did not finish')

    def prepare_window(self):
        f = fixtures.DualIpodSyncTests(); f.setUp(); self.addCleanup(f.doCleanups)
        first = replace(f.playlist, name='First child', folder_path=['GENRES'], keys=['safe'])
        second = Playlist('Second child', ['GENRES'], ['unsafe', 'safe', 'unsafe'], pid='second-child')
        f.library.playlists = [first, second]
        f.library.source = f.sources/'generated.xml'
        source = ET.Element('DJ_PLAYLISTS')
        collection = ET.SubElement(source,'COLLECTION')
        for tid,track in f.library.tracks_by_id.items():
            ET.SubElement(collection,'TRACK',TrackID=tid,Name=track.name,Artist=track.artist,Location=track.location_uri)
        folder = ET.SubElement(ET.SubElement(source,'PLAYLISTS'),'NODE',Type='0',Name='GENRES')
        for playlist in (first,second):
            node = ET.SubElement(folder,'NODE',Type='1',Name=playlist.name)
            for tid in playlist.keys:ET.SubElement(node,'TRACK',Key=tid)
        ET.ElementTree(source).write(f.library.source,encoding='utf-8',xml_declaration=True)
        loaded = rekordbox_xml.load(f.library.source)
        self.assertEqual([(p.name,p.keys) for p in loaded.playlists],[(p.name,p.keys) for p in f.library.playlists])
        f.library.source_playlist_catalog = {'nodes': [
            dict(ID='genres',UUID='generated-folder',Attribute=1,Name='GENRES',ParentID='root',rb_local_deleted=0),
            *[dict(ID=p.pid,UUID='generated-'+p.pid,Attribute=0,Name=p.name,ParentID='genres',rb_local_deleted=0)
              for p in (first,second)]]}
        w = MainWindow(providers=Providers('public'), isolated_dir=str(f.base/'desktop'))
        self.barriers = []
        def close():
            for barrier in self.barriers:
                barrier.set()
            result = w.shutdown()
            self.assertIsNot(result, False, 'Generated window refused joined shutdown')
            self.assertTrue(w._shutdown_complete)
            w.close()
            w.deleteLater()
            self.app.sendPostedEvents(None, QEvent.DeferredDelete)
            self.app.processEvents()
        self.addCleanup(close)
        w.lib = f.library
        w.rockbox_media_cache = f.media_cache
        w.rockbox_art_cache = f.rockbox_art_cache
        w.stock_art_cache = f.stock_art_cache
        w.stock_ipod_shadow_store = f.stock_shadow_store
        w.art_cache = ArtCache(f.base/'actual-cover-cache').for_library(w.lib)
        cover = next(iter(f.art_cache.values.values())).read_bytes()
        for key in ('safe','unsafe'):
            w.art_cache.store_ok(key, ArtResult(cover,'image/jpeg',1.,'file:///generated/cover','Fixture'),origin='manual')
        dev = str(f.ipod)
        fmt = inspect_stock_write_format(capture_stock_ipod_native(f.ipod).database, usb_family='iPod Video')
        profile = DeviceProfile('dual_boot','Generated dual iPod','msdos',True,True,True,True,True,
                                model='MA446',stock_format=fmt,
                                library_persistent_id=read_stock_ipod_header(f.ipod).library_persistent_id)
        facts = DeviceFacts(volume_uuid='generated-volume',filesystem_name='msdos',writable=True,
                            usb_family='iPod Video',capacity_bytes=10**9,free_bytes=10**9)
        w._device_profiles[dev] = profile
        w._device_mount_tokens[dev] = f.ipod.stat().st_dev
        w._device_coordinator.observe(DeviceSessionIdentity(dev,f.ipod.stat().st_dev))
        for module in ('desktop.app','desktop.workers','desktop.ipod_exports',
                       'desktop.ipod_export_capture','desktop.export_wait','desktop.devices'):
            self.enterContext(mock.patch(module+'.device_facts', return_value=facts))
        self.enterContext(mock.patch('desktop.app.device_fs',return_value='msdos'))
        self.enterContext(mock.patch('desktop.workers.device_profile',return_value=profile))
        self.enterContext(mock.patch('desktop.workers.list_devices',return_value=[('Generated',dev,10**9)]))
        self.enterContext(mock.patch('desktop.devices.list_devices',return_value=[('Generated',dev,10**9)]))
        self.enterContext(mock.patch('desktop.workers.refresh_device_mount'))
        self.enterContext(mock.patch('desktop.app.QMessageBox.warning'))
        self.enterContext(mock.patch('desktop.app.QMessageBox.critical'))
        target = w._native_device_exports().get(dev)
        completed = self.enterContext(mock.patch.object(target,'_device_completion_message'))
        failures = self.enterContext(mock.patch.object(target,'_show_dual_ipod_failure'))
        self.assertTrue(w._save_state())
        # Native target finalization reads the generated device even in isolated
        # mode; ordinary kernel discovery must remain disabled.
        self.assertTrue(w._isolated)
        return f, w, target, first, second, dev, completed, failures

    def barrier(self):
        barrier = Event()
        self.barriers.append(barrier)
        return barrier

    def assert_released(self, w, target):
        self.until(lambda:target.request is None and not target.busy)
        self.assertFalse(target._exporting)
        self.assertIsNone(target._dual_plan_worker)
        self.assertIsNone(target._dual_commit_worker)
        self.assertIsNone(target._stock_view_worker)
        self.assertFalse(target._device_finalization_refreshing)
        self.assertIsNone(target._device_finalization_token)
        self.assertIsNone(target._pending_device_operation)
        self.assertTrue(target.cancel_btn.isHidden())
        self.assertFalse(w._exporting)
        self.assertIsNone(w._dual_plan_worker)
        self.assertIsNone(w._dual_commit_worker)
        self.assertIsNone(w._stock_view_worker)
        self.assertIsNone(w._dev_scan_worker)
        self.assertFalse(w._device_coordinator.busy)
        self.assertFalse(w._device_operation_owned())
        self.assertFalse(w._device_finalization_refreshing)
        self.assertIsNone(w._device_finalization_token)
        self.assertIsNone(w._pending_device_operation)
        self.assertTrue(w.cancel_btn.isHidden())

    def test_folder_queued_during_real_commit_captures_preceding_manifest_and_joins_refresh(self):
        f, w, target, first, second, dev, completed, failures = self.prepare_window()
        release, entered = self.barrier(), Event()
        sidebar_release, sidebar_entered = self.barrier(), Event()
        actual_commit = dual_ipod.commit_dual_ipod_sync
        commits = []
        def commit(plan, **options):
            if not commits:
                entered.set()
                if not release.wait(10):raise RuntimeError('Generated queue barrier expired')
            result = actual_commit(plan, **options)
            commits.append((plan,result))
            return result
        self.enterContext(mock.patch.object(dual_ipod,'commit_dual_ipod_sync',side_effect=commit))
        from soundbox import stock_ipod_capture
        actual_capture = stock_ipod_capture.capture_stock_ipod_native
        def capture(*args, **kwargs):
            result = actual_capture(*args, **kwargs)
            if len(commits)==2 and target._device_finalization_refreshing:
                sidebar_entered.set()
                if not sidebar_release.wait(10):raise RuntimeError('Generated sidebar barrier expired')
            return result
        self.enterContext(mock.patch.object(stock_ipod_capture,'capture_stock_ipod_native',side_effect=capture))
        w._start_confirmed_dual_jobs(dev,[first])
        self.until(entered.is_set)
        initial_worker = target._dual_commit_worker
        self.assertTrue(initial_worker.isRunning())
        root = dict(kind='native',binding=dict(source=str(f.library.source),library_id=f.library.source_library_id,
                    id='genres',uuid='generated-folder',alias=None))
        items=[('rb',first.display_path),('rb',second.display_path),('folder-roots',json.dumps([root]))]
        projected=w._resolve_jobs(items)
        w._on_device_drop(dev,items)
        session = target.native_session
        operation_id = session.model.operation_id
        self.assertTrue(target.progress.session_view.uncertain)
        self.until(lambda:session.prepared is not None or bool(session.model.snapshot().errors))
        self.assertFalse(session.model.snapshot().errors)
        self.assertIs(target._dual_commit_worker, initial_worker)
        self.assertTrue(initial_worker.isRunning())
        self.assertEqual(len(commits), 0, 'The base writer must still be held during delta preparation')
        successor = session.prepared[0]
        self.assertEqual(len(successor.stock.copies), 0, 'Retained stock media was prepared again')
        self.assertEqual(len(successor.media_copies), 1, 'Only the new Rockbox asset needs copying')
        release.set()
        self.until(lambda: sidebar_entered.is_set() or failures.called)
        failures.assert_not_called()
        completed.assert_not_called()
        self.assertTrue(target._stock_view_worker.isRunning())
        self.assertTrue(target._device_finalization_refreshing)
        sidebar_release.set()
        self.until(lambda: completed.called or failures.called)
        failures.assert_not_called()
        self.assertEqual(len(commits),2)
        self.assertEqual(commits[1][0].generation,commits[0][0].generation+1)
        self.assertIsNone(commits[0][0].manifest_payload_before)
        self.assertEqual(json.loads(commits[1][0].manifest_payload_before)['generation'],commits[0][0].generation)
        self.assertEqual(commits[1][0].manifest_payload_before,commits[0][0].manifest_payload)
        self.assertIs(commits[0][1].stock.committed_plan, commits[0][0].stock)
        baseline = manifest.load_composite(f.ipod)
        self.assertEqual(set(baseline['playlists']),{'dual-test','second-child'})
        self.assert_released(w, target)
        self.assertEqual(session.model.operation_id, operation_id)
        self.assertEqual(session.model.snapshot().completed, 2)
        self.assertEqual(session.model.snapshot().total, 2)
        self.assertEqual(target.progress.value(), 1000)
        self.assertFalse(w._native_device_exports().needs_sync(dev), 'Durable ACK must retire both intentions')
        self.assertEqual(completed.call_args.args[0], 'iPod export complete')
        message = completed.call_args.args[1]
        self.assertIn('2 playlists complete', message)
        self.assertIn('2 songs ready', message)
        self.assertIn('Media copied: 1', message)
        self.assertIn('Media metadata refreshed: 1', message)
        self.assertNotIn('queued', message)
        native = {row['Title']:row for row in read_ipod(f.ipod)['mhlp']}
        playlist_files = {item.playlist_key:item.relative_path for plan,_result in commits for item in plan.playlists}
        for key,row in baseline['playlists'].items():
            self.assertEqual(len(native[row['native_device_name']]['items']),1)
            payload = (f.ipod/playlist_files[key]).read_text()
            entries = [line for line in payload.splitlines() if line and not line.startswith('#')]
            self.assertEqual(len(entries),1 if key=='dual-test' else 3)
            for entry in entries:self.assertTrue((f.ipod/entry.lstrip('/')).is_file())
        before_native = (f.ipod/'iPod_Control/iTunes/iTunesDB').read_bytes()
        before_manifest = (f.ipod/'.soundbox/manifest.json').read_bytes()
        completed.reset_mock()
        w._start_confirmed_dual_jobs(dev,[first,projected[1]])
        self.until(lambda: completed.called or failures.called)
        failures.assert_not_called()
        self.assertEqual(len(commits),3)
        q=commits[-1][0]
        self.assertFalse(q.requires_commit,'Repeat must pass verified no-op admission')
        self.assertEqual((f.ipod/'iPod_Control/iTunes/iTunesDB').read_bytes(),before_native)
        self.assertEqual((f.ipod/'.soundbox/manifest.json').read_bytes(),before_manifest)
        self.assert_released(w, target)

    def test_second_queued_catalog_failure_rolls_back_before_joined_refresh_and_eject(self):
        f, w, target, first, second, dev, completed, failures = self.prepare_window()
        release, entered = self.barrier(), Event()
        sidebar_release, sidebar_entered = self.barrier(), Event()
        actual_commit = dual_ipod.commit_dual_ipod_sync
        actual_write = DeviceSession.atomic_write
        actual_begin = dual_ipod.begin_recovery
        failed_recoveries = {}
        attempts = []
        first_contents = {}
        fault_paths = []
        second_active = False

        def contents():
            # Every leaf of this tiny generated device is known and disposable.
            # Keep catalog, artwork, playlist and media preservation independent
            # of the writer's own result objects and manifest projections.
            return {path.relative_to(f.ipod): path.read_bytes()
                    for path in f.ipod.rglob('*') if path.is_file()}

        def assert_first_preserved():
            current = contents()
            self.assertTrue(first_contents, 'No first committed device snapshot was captured')
            self.assertTrue(first_contents.keys() <= current.keys(), 'Rollback removed a first-export file')
            for path, payload in first_contents.items():
                self.assertTrue(current[path] == payload, f'Rollback changed first-export bytes: {path}')
            # A failed attempt deliberately retains compact recovery outcomes.
            # New music, covers, playlist files or retained payloads are forbidden.
            self.assertEqual(set(failed_recoveries), {'dual-recovery', 'stock-ipod-recovery'})
            expected = {row.directory / 'plan.json' for row in failed_recoveries.values()}
            stock_recovery = failed_recoveries['stock-ipod-recovery'].directory
            rendered = attempts[1].stock.rendered_artwork
            self.assertTrue(rendered.incremental)
            self.assertFalse(rendered.publish_artwork_db)
            self.assertEqual(rendered.range_writes, ())
            ranges_path = stock_recovery / 'artwork-ranges.json'
            expected.add(ranges_path)
            ranges = json.loads(current[ranges_path])
            self.assertEqual(set(ranges), {'ithmb_before', 'writes'})
            self.assertEqual(ranges['writes'], [])
            self.assertEqual(set(ranges['ithmb_before']), {'F1028_1.ithmb', 'F1029_1.ithmb'})
            for name, row in ranges['ithmb_before'].items():
                self.assertEqual(set(row), {'size', 'mtime_ns', 'final_size', 'exists'})
                size = len(first_contents[Path('iPod_Control/Artwork') / name])
                self.assertEqual(row['size'], size)
                self.assertEqual(row['final_size'], size)
                self.assertIs(row['exists'], True)
                self.assertGreater(row['mtime_ns'], 0)
            self.assertEqual(current.keys() - first_contents.keys(), expected,
                             'Rollback left files outside its exact expected outcome metadata')
            for recovery in failed_recoveries.values():
                outcome = json.loads(current[recovery.directory / 'plan.json'])
                self.assertEqual(outcome['target'], str(attempts[1].target))
                self.assertEqual(outcome['recovery'], str(recovery.directory))
                self.assertEqual(outcome['mount_identity'], list(recovery.mount_identity))
                self.assertEqual(outcome['transaction_state'], 'rolled back')
                self.assertIn('Injected second queued catalog publication failure', outcome['error'])
                retirement = outcome['payload_retirement']
                self.assertEqual(set(retirement), {'format', 'complete', 'retired_files', 'retired_bytes'})
                self.assertEqual(retirement['format'], 'soundbox-device-payload-retirement-v1')
                self.assertIs(retirement['complete'], True)
                self.assertIs(type(retirement['retired_files']), int)
                self.assertIs(type(retirement['retired_bytes']), int)
                self.assertGreaterEqual(retirement['retired_files'], 0)
                self.assertGreaterEqual(retirement['retired_bytes'], 0)
            dual_outcome = json.loads(current[failed_recoveries['dual-recovery'].directory / 'plan.json'])
            self.assertEqual(dual_outcome['generation'], attempts[1].generation)
            self.assertEqual(dual_outcome['baseline_manifest_sha256'], attempts[1].manifest_sha256_before)
            self.assertEqual(dual_outcome['intended_manifest_sha256'], attempts[1].manifest_digest)
            stock_outcome = json.loads(current[stock_recovery / 'plan.json'])
            self.assertEqual(stock_outcome['database_sha256_before'], attempts[1].stock.database_sha256_before)

        def commit(plan, **options):
            nonlocal second_active
            attempts.append(plan)
            second_active = len(attempts) == 2
            if len(attempts) == 1:
                entered.set()
                if not release.wait(10):
                    raise RuntimeError('Generated queue barrier expired')
            try:
                result = actual_commit(plan, **options)
                if len(attempts) == 1:
                    first_contents.update(contents())
                return result
            finally:
                second_active = False

        def write(session, destination, data, **kwargs):
            if second_active and destination.name == 'iTunesDB' and not fault_paths:
                fault_paths.append(destination)
                raise OSError('Injected second queued catalog publication failure')
            return actual_write(session, destination, data, **kwargs)

        def begin(session, directory):
            recovery = actual_begin(session, directory)
            if second_active:
                family = directory.parts[1]
                self.assertNotIn(family, failed_recoveries)
                failed_recoveries[family] = recovery
            return recovery

        self.enterContext(mock.patch.object(dual_ipod, 'commit_dual_ipod_sync', side_effect=commit))
        self.enterContext(mock.patch.object(DeviceSession, 'atomic_write', write))
        self.enterContext(mock.patch.object(dual_ipod, 'begin_recovery', side_effect=begin))
        self.enterContext(mock.patch.object(stock_ipod, 'begin_recovery', side_effect=begin))
        from soundbox import stock_ipod_capture
        actual_capture = stock_ipod_capture.capture_stock_ipod_native

        def capture(*args, **kwargs):
            result = actual_capture(*args, **kwargs)
            if fault_paths and target._device_finalization_refreshing:
                sidebar_entered.set()
                if not sidebar_release.wait(10):
                    raise RuntimeError('Generated sidebar barrier expired')
            return result

        self.enterContext(mock.patch.object(stock_ipod_capture, 'capture_stock_ipod_native', side_effect=capture))
        begin_eject = self.enterContext(mock.patch.object(w, '_begin_macos_eject'))
        w._current_device_path = dev
        w._current_device_role = ''
        w._start_confirmed_dual_jobs(dev, [first])
        self.until(entered.is_set)
        w._on_device_drop(dev, [('rb', second.display_path)])
        session = target.native_session
        self.until(lambda:session.prepared is not None or bool(session.model.snapshot().errors))
        self.assertFalse(session.model.snapshot().errors)
        self.assertEqual(len(attempts), 1)
        self.assertTrue(target._dual_commit_worker.isRunning())
        release.set()
        self.until(lambda: sidebar_entered.is_set() or failures.called)
        self.assertTrue(sidebar_entered.is_set(), 'Failure skipped its final real sidebar scan')
        failures.assert_not_called()
        completed.assert_not_called()
        self.assertEqual(len(attempts), 2)
        self.assertEqual(len(fault_paths), 1)
        self.assertTrue(target._stock_view_worker.isRunning())
        self.assertTrue(target._device_finalization_refreshing)
        self.assertTrue(w._device_operation_owned())
        self.assertFalse(w.eject_btn.isEnabled())
        w._eject(dev)
        begin_eject.assert_not_called()
        assert_first_preserved()
        sidebar_release.set()
        self.until(lambda: failures.called)
        completed.assert_not_called()
        failure = failures.call_args.args[0]
        self.assertIn('Injected second queued catalog publication failure', str(failure))
        self.assertEqual(failure.recovery_status, 'rolled back')
        self.assertTrue(failures.call_args.kwargs['queued'])
        self.assertTrue(failures.call_args.kwargs['earlier_exports_saved'])
        assert_first_preserved()
        baseline = manifest.load_composite(f.ipod)
        self.assertEqual(set(baseline['playlists']), {'dual-test'})
        native = {row['Title'] for row in read_ipod(f.ipod)['mhlp']}
        self.assertIn(baseline['playlists']['dual-test']['native_device_name'], native)
        self.assertNotIn('Second child', native)
        self.assert_released(w, target)
        self.assertFalse(target._dual_sync_queue)
        self.assertLess(target.progress.value(), 1000)
        self.assertTrue(w._native_device_exports().needs_sync(dev))
        self.assertTrue(w.eject_btn.isEnabled(), (w._current_device_path,
            w._device_coordinator.eject_pending, w._device_physical_owned(dev),
            w._device_operation_owned(dev), target.request, target.busy,
            tuple(w._device_coordinator.operations)))
        w._eject(dev)
        begin_eject.assert_called_once_with(dev)
        # The OS boundary is deliberately stubbed; retire only this generated
        # Eject owner so fixture shutdown does not invent a mounted real device.
        self.assertTrue(w._finish_eject_attempt(dev, identity=w._eject_session, owner=w._eject_owner))

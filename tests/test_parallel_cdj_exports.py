"""Two CDJ lanes may share one captured selection without sharing target state."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from threading import Event
from time import monotonic, sleep
import unittest
from unittest import mock
import uuid

from PySide6.QtWidgets import QMessageBox

from soundbox import cdj_export, cdj_source, cdj_transaction
from soundbox.cdj_usb import read_library
from soundbox.device_operations import DeviceSessionIdentity
from soundbox.device_profile import DeviceProfile
from soundbox.export_session import SessionPhase
from soundbox.library import Playlist, Track
from tests import test_ipod_target_integration as targets


class ParallelCdjExports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        targets.NativeTargetIntegration.setUpClass()
        cls.addClassCleanup(targets.NativeTargetIntegration.tearDownClass)

    def setUp(self):
        self.host = host = targets.NativeTargetIntegration()
        self.addCleanup(host.doCleanups)
        host.setUp()
        case = host._shared_generated_native_source()
        self.window = window = host.window
        usb = host.fixture.base.resolve() / 'USB'
        usb.mkdir()
        self.usb = str(usb)
        self.player = str(usb.parent / 'Second USB')
        Path(self.player).mkdir()
        host.facts[self.player] = replace(host.facts[host.paths[0]], usb_family='', model_number='')
        window._device_coordinator.observe(DeviceSessionIdentity(self.player, case.token))
        window._device_mount_tokens[self.player] = case.token
        window._device_profiles[self.player] = DeviceProfile('generic_usb', 'USB', 'msdos',
                                                             False, False, False, False, False)
        self.roles = {self.usb: 'generic_usb', self.player: 'generic_usb'}
        host.facts[self.player] = replace(host.facts[self.player], device_identifier='disk97s1')
        host.facts[self.usb] = replace(host.facts[self.player], device_identifier='disk98s1',
                                       volume_uuid=case.volume, usb_family='', model_number='')
        window._device_coordinator.observe(DeviceSessionIdentity(self.usb, case.token))
        window._device_mount_tokens[self.usb] = case.token
        window._device_profiles[self.usb] = DeviceProfile('generic_usb', 'USB', 'msdos',
                                                         False, False, False, False, False)
        window._mount_snapshot = tuple((p, Path(p).stat().st_dev, 0, '/dev/' + host.facts[p].device_identifier)
                                       for p in self.roles)
        for module in ('desktop.cdj', 'desktop.workers', 'desktop.usb_settings'):
            host.enterContext(mock.patch(module + '.device_facts',
                side_effect=lambda path, **kwargs: host.facts[str(path)]))
        self.confirm = host.enterContext(mock.patch('desktop.cdj_exports.QMessageBox.question',
                                                    return_value=QMessageBox.Yes))
        # Each generated source has unique audio and identity. Only the source
        # SQL acquisition is supplied by the frozen metadata fixture.
        total = 215 + 93 - 32
        keys = [str(n) for n in range(17, 17 + total)]
        for key in keys[1:]:
            number = int(key)
            path = case.root / f'{key}.wav'
            targets.fixture_support._wave(path, 4410, number)
            dto = deepcopy(case.request['tracks'][0])
            dto.update(id=number, source_path=str(path), title='Track ' + key, file_size=path.stat().st_size)
            extra = deepcopy(case.request['track_extras'][0])
            extra['source_id'] = number
            case.request['tracks'].append(dto)
            case.request['track_extras'].append(extra)
            case.lib.tracks_by_id[key] = Track(key, dto['title'], dto['artist'], path.as_uri(),
                source_uuid=str(uuid.uuid5(uuid.NAMESPACE_URL, key)), source_analysis_path=dto['analysis_source'])
        self.first = Playlist('Large', [], keys[:215], pid='1000')
        self.additional = Playlist('Overlap', [], keys[-93:], pid='1001')
        case.lib.playlists = [self.first, self.additional]
        case.lib.source_playlist_catalog = {'nodes': [
            dict(ID=p.pid, UUID=str(uuid.uuid5(uuid.NAMESPACE_URL, p.pid)), rb_local_deleted=0)
            for p in case.lib.playlists]}
        window.lib = case.lib
        window._apply_loaded_library()
        self.assertEqual([t.track_id for t in window.lib.resolve(self.first)], self.first.keys)
        self.assertTrue(window._save_state(invalidate_views=False))
        self.lanes = {}
        # Determine two natural ANLZ paths with the actual native renderer,
        # one per selection. Leave foreign files there on the generic drive.
        probe = replace(self.first, keys=[self.first.keys[1], self.additional.keys[-1]])
        clean = usb.with_name("Clean")
        clean.mkdir()
        dry_run = cdj_export.plan_export(case.lib, [probe], clean, token=case.token,
                                         volume_uuid=case.volume, recovery_root=case.recovery)
        self.foreign = {}
        try:
            for row in dry_run.manifest['view']['track_rows']:
                relative = row['analysis'].lstrip('/')
                destination = usb / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(b'foreign analysis')
                self.foreign[str(row['source_id'])] = (relative, destination.stat())
        finally:
            dry_run.close()
        self.assertCountEqual(self.foreign, probe.keys)

    def wait(self, condition):
        deadline = monotonic() + 120
        while not condition():
            self.host.app.processEvents()
            self.assertFalse(self.host.errors, [str(row[1]) for row in self.host.errors])
            for lane in self.lanes.values():
                self.assertNotIsInstance(lane.result, Exception, (lane.path, lane.caption, lane.result))
            self.assertLess(monotonic(), deadline, [(lane.path, lane.phase, lane.caption)
                                                   for lane in self.lanes.values()])
            sleep(.002)

    def start(self, path, playlist):
        role = self.roles[path]
        self.assertTrue(self.window._begin_cdj_export(path, [playlist], target_role=role))
        epoch = self.window._device_coordinator.mounts[path].mount_epoch
        self.lanes[path] = self.window._cdj_exports.lanes[path, role, epoch]
        return self.lanes[path]

    def verify(self, path, *playlists):
        lane = self.lanes[path]
        self.assertIsNone(lane.request)
        self.assertNotIsInstance(lane.result, Exception)
        self.assertEqual(lane.session.snapshot().phase, SessionPhase.COMPLETE)
        self.assertFalse((Path(path) / cdj_transaction.JOURNAL).exists())
        catalog = read_library(path, Path(path).stat().st_dev, check_pair=True)
        songs = {song.id: str(song.source_id) for song in catalog.songs}
        self.assertEqual([(p.title, [songs[k] for k in p.song_ids]) for p in catalog.playlists],
                         [(p.name, p.keys) for p in playlists])
        self.assertCountEqual(songs.values(), set().union(*(p.keys for p in playlists)))
        assets = {}
        for relative, original in self.foreign.values():
            orphan = Path(self.usb) / relative
            self.assertEqual(orphan.read_bytes(), b'foreign analysis')
            self.assertEqual(orphan.stat().st_ino, original.st_ino)
            self.assertEqual(orphan.stat().st_mtime_ns, original.st_mtime_ns)
        for song in catalog.songs:
            key = str(song.source_id)
            if key in self.foreign:
                natural, _ = self.foreign[key]
                if path == self.usb:
                    self.assertNotEqual(song.analysis.lstrip('/'), natural)
                else:
                    self.assertEqual(song.analysis.lstrip('/'), natural)
            media = Path(path) / song.path.lstrip('/')
            self.assertEqual(media.read_bytes(), self.window.lib.tracks_by_id[key].path.read_bytes())
            stat = media.stat()
            assets[key] = media, stat.st_ino, stat.st_mtime_ns
        return assets

    def test_shared_sources_finish_second_target_first_and_reuse_replacements(self):
        original = Path(self.host.paths[0]) / 'iPod_Control/iTunes/iTunesDB'
        before = original.read_bytes()
        entered, release = Event(), Event()
        overlap = Event()
        written, resume = Event(), Event()
        plan = cdj_export.plan_export
        metadata = cdj_source.capture_metadata
        commit = cdj_transaction.commit
        workspaces = {}
        transfers = {path: [] for path in self.roles}

        def capture(*args, **kwargs):
            if not entered.is_set():
                entered.set()
            elif not release.is_set():
                overlap.set()
            if not release.wait(120):
                raise AssertionError('Planners never released')
            return metadata(*args, **kwargs)

        def prepare(library, playlists, target, **kwargs):
            result = plan(library, playlists, target, **kwargs)
            workspaces.setdefault(target, result.candidate)
            return result

        def publish(candidate, **kwargs):
            path = next(p for p in self.roles if Path(p).resolve() == candidate.target)
            transfers[path].append(sum(1 for change in candidate.changes
                                       if change.new_sha256 and change.path.startswith('Contents/')))
            original_progress = kwargs['on_progress']
            def progress(done, total, relative):
                original_progress(done, total, relative)
                if path == self.usb and not written.wait(120):
                    raise AssertionError('First writer never copied media')
                if path == self.player and relative.startswith('Contents/') and not written.is_set():
                    written.set()
                    if not resume.wait(120):
                        raise AssertionError('First writer never released')
            return commit(candidate, **{**kwargs, 'on_progress': progress})

        self.enterContext(mock.patch.object(cdj_export, 'plan_export', side_effect=prepare))
        self.enterContext(mock.patch.object(cdj_source, 'capture_metadata', side_effect=capture))
        self.enterContext(mock.patch.object(cdj_transaction, 'commit', side_effect=publish))
        self.addCleanup(release.set)
        self.addCleanup(resume.set)
        self.addCleanup(written.set)
        first = self.start(self.player, self.first)
        self.wait(entered.is_set)
        second = self.start(self.usb, self.first)
        self.wait(overlap.is_set)
        self.assertTrue(first.worker.isRunning())
        self.assertTrue(second.worker.isRunning())
        self.assertIsNot(first.session, second.session)
        window = self.window
        window._current_device_path = self.usb
        window._current_device_role = 'generic_usb'
        window.stack.setCurrentIndex(1)
        window.device_content_stack.setCurrentIndex(2)
        from desktop.usb_device_view import UsbSnapshot
        window._usb_view_cache[self.usb] = UsbSnapshot(Path(self.usb), second.request.identity.mount_token,
            self.host.facts[self.usb], notice='Waiting to read this USB library')
        window._present_usb_device(self.usb)
        window._set_device_tab(1)
        pages = window.usb_device_pages
        tree = pages.playlist_tree
        release.set()
        self.wait(lambda: written.is_set() and self.usb in workspaces)
        self.assertNotEqual(workspaces[self.player], workspaces[self.usb])
        self.wait(lambda: second.request is None)
        self.assertEqual(pages.stack.currentIndex(), 1)
        self.assertEqual(tree.topLevelItem(0).text(0), self.first.name)
        self.assertEqual(tree.topLevelItem(0).text(1), '215')
        usb_before = self.verify(self.usb, self.first)
        self.assertTrue(first.worker.isRunning())
        self.start(self.usb, self.additional)
        self.wait(lambda: second.request is None)
        self.assertEqual(pages.stack.currentIndex(), 1)
        self.assertEqual(tree.topLevelItemCount(), 2)
        self.assertEqual(tree.topLevelItem(1).text(0), self.additional.name)
        self.assertEqual(tree.topLevelItem(1).text(1), '93')
        usb_after = self.verify(self.usb, self.first, self.additional)
        self.assertEqual(usb_before, {k: usb_after[k] for k in usb_before})
        self.assertTrue(first.worker.isRunning())
        resume.set()
        self.wait(lambda: first.request is None)
        self.verify(self.player, self.first)
        self.start(self.player, self.additional)
        self.wait(lambda: first.request is None)
        player_after = self.verify(self.player, self.first, self.additional)

        # Drop one exclusive and one shared song, add an already exported
        # song twice. Only the exclusive song should disappear.
        removed = self.first.keys[0]
        self.first.keys = self.first.keys[1:-1] + [self.additional.keys[-1]] * 2
        for path in self.roles:
            self.start(path, self.first)
        self.wait(lambda: all(lane.request is None for lane in self.lanes.values()))
        for path, previous in ((self.usb, usb_after), (self.player, player_after)):
            actual = self.verify(path, self.first, self.additional)
            orphan = previous.pop(removed)[0]
            self.assertFalse(orphan.exists())
            self.assertEqual(actual, previous)
            self.assertEqual(transfers[path], [215, 61, 0])
        self.assertEqual(self.confirm.call_count, 2)
        self.assertEqual(original.read_bytes(), before)
        self.assertFalse(self.host.messages)

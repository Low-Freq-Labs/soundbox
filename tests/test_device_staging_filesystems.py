"""Real generated FAT32/exFAT/HFS+ images; never discover or modify physical disks."""
import errno
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from soundbox import device_staging, manifest
from soundbox.cdj_transaction import CdjSession
from soundbox.sync import DeviceSession


class DeviceStagingFilesystems(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # mkdtemp has no destructor that could delete a still-mounted backing
        # image after a failed detach. Retain the entire area on cleanup error.
        cls.area = Path(tempfile.mkdtemp(prefix='sb-staging-filesystems-')).resolve()
        cls.images = []
        cls.addClassCleanup(cls._retire_images)
        for name, filesystem in (('fat32', 'MS-DOS FAT32'), ('exfat', 'ExFAT'), ('hfs', 'HFS+J')):
            image = cls.area / (name + '.dmg')
            mount = cls.area / (name + '-mount')
            mount.mkdir()
            fixture = dict(name=name, image=image, mount=mount, mounted=False,
                           uncertain_attachment=True)
            cls.images.append(fixture)
            cls._command('create', '-size', '128m', '-fs', filesystem,
                         '-layout', 'NONE', '-volname', 'SBTEST' + name.upper(),
                         '-nospotlight', str(image))
            with image.open('rb') as source:
                boot = source.read(1536)
            offset, signature = {'fat32': (82, b'FAT32   '), 'exfat': (3, b'EXFAT   '),
                                 'hfs': (1024, b'H+')}[name]
            if boot[offset:offset + len(signature)] != signature:
                raise AssertionError('Generated image has the wrong filesystem')
            # Creation can format through a temporary attachment too. Retain
            # uncertainty until the requested private mount is fully validated.
            try:
                attached = cls._command('attach', '-nobrowse', '-noautoopen',
                                        '-mountpoint', str(mount), '-plist', str(image))
            finally:
                # Even an attach/parser error must retire a partial own mount.
                fixture['mounted'] = mount.stat().st_dev != cls.area.stat().st_dev
            entities = plistlib.loads(attached)['system-entities']
            matches = [row for row in entities if row.get('mount-point') == str(mount)]
            if len(matches) != 1 or not fixture['mounted']:
                raise AssertionError('Generated image was not mounted at its private path')
            if matches[0].get('volume-kind') != ('msdos' if name == 'fat32' else name):
                raise AssertionError('Attached image has the wrong filesystem kind')
            fixture['identity'] = (mount.stat().st_dev, mount.stat().st_ino)
            fixture['uncertain_attachment'] = False

    @staticmethod
    def _command(*arguments):
        result = subprocess.run(['/usr/bin/hdiutil', *arguments],
                                capture_output=True, timeout=60)
        if result.returncode:
            raise AssertionError(result.stderr.decode(errors='replace')[-2000:])
        return result.stdout

    @classmethod
    def _retire_images(cls):
        errors = []
        for fixture in reversed(cls.images):
            if fixture['uncertain_attachment']:
                errors.append(f'Attachment state is uncertain for {fixture["image"]}')
                continue
            if not fixture['mounted']:
                continue
            try:
                # The exact private mountpoint came from our attach command;
                # never enumerate disks, guess a device node, or force detach.
                mount = fixture['mount']
                if mount.is_symlink() or mount.resolve(strict=True) != mount:
                    raise AssertionError('Generated image mount path was redirected')
                current = mount.stat()
                if (current.st_dev, current.st_ino) != fixture['identity']:
                    raise AssertionError('Generated image mount was replaced; refusing detach')
                cls._command('detach', str(fixture['mount']))
                if fixture['mount'].stat().st_dev != cls.area.stat().st_dev:
                    raise AssertionError('Generated image remains mounted')
                fixture['mounted'] = False
            except Exception as error:
                errors.append(str(error))
        if errors:
            raise AssertionError(f'Image cleanup failed; backing files retained at {cls.area}: {errors}')
        shutil.rmtree(cls.area)

    def targets(self):
        for fixture in self.images:
            mount = fixture['mount']
            self.assertEqual((mount.stat().st_dev, mount.stat().st_ino), fixture['identity'])
            target = mount / self._testMethodName
            target.mkdir()
            sources = self.area / ('sources-' + fixture['name']) / self._testMethodName
            sources.mkdir(parents=True)
            yield fixture['name'], target, sources

    @staticmethod
    def stages(target):
        return {str(path.relative_to(target)): path.read_bytes()
                for path in target.rglob('*.sbpart') if path.is_file()}

    def test_journaled_hfs_classic_exports_music_and_creates_artwork(self):
        from tests import test_stock_ipod_signing as classic
        from soundbox import stock_ipod
        from soundbox.device_profile import inspect_device
        from soundbox.library import Playlist
        from soundbox.stock_ipod_capture import capture_stock_ipod_native
        from soundbox.stock_ipod_info import read_stock_ipod_snapshot

        fixture = classic.ClassicSigningTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        f = fixture.fixture
        f.add_new_wave()
        f.images['new'] = f.images['alpha']
        mount = next(image['mount'] for image in self.images if image['name'] == 'hfs')
        target = mount / self._testMethodName
        db = target / 'iPod_Control/iTunes/iTunesDB'
        db.parent.mkdir(parents=True)
        db.write_bytes(fixture.db.read_bytes())
        profile = inspect_device(target, 'hfs+', firewire_guid=classic.GUID)
        self.assertTrue(profile.stock_write)
        self.assertFalse(profile.cdj_export)
        playlist = Playlist('New', [], ['new'], pid='new')
        plan = stock_ipod.plan_stock_ipod_sync(
            f.library, [playlist], target, model_number='', filesystem=profile.filesystem,
            firewire_guid=classic.GUID, usb_family='iPod Classic', art_cache=f.art,
            stock_art_cache=f.stock_art)
        self.assertEqual(plan.filesystem, 'hfs+')
        self.assertIsNotNone(plan.rendered_artwork)
        result = stock_ipod.commit_stock_ipod_sync(plan)
        self.assertEqual(result.copied_tracks, 1)
        captured = capture_stock_ipod_native(target, include_artwork=True)
        self.assertTrue(captured.artwork_database)
        snapshot = read_stock_ipod_snapshot(target, filesystem='Mac OS Extended (Journaled)',
            firewire_guid=classic.GUID, usb_family='iPod Classic', native_capture=captured)
        self.assertTrue(snapshot.stock_format.signature_verified)
        self.assertTrue(snapshot.stock_format.supports_artwork)
        self.assertIn('New', [row.title for row in snapshot.playlists])
        self.assertEqual(len(snapshot.tracks), len(fixture.snapshot.tracks) + 1)
        self.assertEqual(self.stages(target), {})

    def test_fresh_dual_classic_with_linked_music_folder_on_fat32(self):
        from tests.test_dual_ipod import DualIpodSyncTests
        from tests.test_stock_first_export import ClassicFirstExport
        from soundbox.dual_ipod import plan_dual_ipod_sync, commit_dual_ipod_sync
        from soundbox.stock_first_export import initialize_connected_dual
        from soundbox.stock_ipod_info import read_stock_ipod_snapshot

        empty = ClassicFirstExport()
        empty.setUp()
        self.addCleanup(empty.doCleanups)
        mount = next(image['mount'] for image in self.images if image['name'] == 'fat32')
        root = mount / self._testMethodName
        shutil.copytree(empty.root, root)
        empty.root = root
        empty.control = root / 'iPod_Control'
        initialize_connected_dual(root, empty.facts, 'msdos', **empty.dual_layout())
        f = DualIpodSyncTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        rows, preferred = f.symlink_collection()
        options = dict(model_number='MC297', filesystem='msdos', usb_family='iPod Classic',
                       firewire_guid=empty.guid, rockbox_media_cache=f.media_cache,
                       rockbox_art_cache=f.rockbox_art_cache, art_cache=f.art_cache,
                       stock_art_cache=f.stock_art_cache, stock_shadow_store=f.stock_shadow_store,
                       identity_key='generated-classic-dual', display_rows=rows)
        plan = plan_dual_ipod_sync(f.library, [f.playlist], root, **options)
        result = commit_dual_ipod_sync(plan)
        self.assertFalse(result.cleanup_failures)
        snapshot = read_stock_ipod_snapshot(root, filesystem='msdos',
            firewire_guid=empty.guid, usb_family='iPod Classic')
        self.assertTrue(snapshot.stock_format.signature_verified)
        self.assertEqual([track.title for track in snapshot.tracks], ['Safe'])
        self.assertEqual(len(list((empty.control / 'Music').rglob('*.wav'))), 1)
        self.assertEqual((root / plan.playlists[0].relative_path).read_text().count('/iPod_Control/Music/'), 3)
        self.assertEqual([row['source_sha256'] for row in plan.stock.shadow_artwork.values()],
                         [hashlib.sha256(preferred.read_bytes()).hexdigest()])
        self.assertFalse(plan_dual_ipod_sync(f.library, [f.playlist], root, **options).requires_commit)

    def test_empty_classic_first_export_on_journaled_hfs(self):
        from tests import test_stock_ipod_catalog as catalogs
        from soundbox import stock_ipod
        from soundbox.library import Playlist
        from soundbox.stock_first_export import prepare_first_export
        from soundbox.stock_ipod_capture import MissingStockDatabase, capture_stock_ipod_native
        from soundbox.stock_ipod_info import read_stock_ipod_snapshot

        f = catalogs.StockCatalogTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        audio = f.add_new_wave()
        f.images['new'] = f.images['alpha']
        mount = next(image['mount'] for image in self.images if image['name'] == 'hfs')
        root = mount / self._testMethodName
        control = root / 'iPod_Control'
        for folder in ('Device', 'iTunes', 'Music/F00', 'Music/F01'):
            (control / folder).mkdir(parents=True)
        db = control / 'iTunes/iTunesDB'
        artwork = control / 'Artwork/ArtworkDB'
        control_file = db.with_name('iTunesControl')
        control_file.write_bytes(b'preserved')
        db.with_name('iTunesLock').touch()
        guid = '0011223344556677'
        facts = SimpleNamespace(usb_mode='apple', usb_family='iPod Classic', firewire_guid=guid,
            usb_serial=guid, writable=True, identity_conflict=False, volume_uuid='fixture')
        first = prepare_first_export(root, facts, 'hfs+')
        playlist = Playlist('New', [], ['new'], pid='new')
        plan = stock_ipod.plan_stock_ipod_sync(f.library, [playlist], root,
            model_number='', filesystem='hfs+', usb_family=facts.usb_family, firewire_guid=guid,
            first_export=first, art_cache=f.art, stock_art_cache=f.stock_art)
        self.assertFalse(db.exists())
        self.assertFalse(artwork.exists())
        self.assertFalse((root / '.soundbox').exists())
        for foreign in (db, db.with_name('iTunesCDB'), control / 'Music/F00/other.mp3', artwork):
            with self.subTest(foreign=foreign):
                foreign.parent.mkdir(exist_ok=True)
                foreign.write_bytes(b'other')
                with self.assertRaises(MissingStockDatabase):
                    stock_ipod.commit_stock_ipod_sync(plan)
                self.assertEqual(foreign.read_bytes(), b'other')
                foreign.unlink()
        artwork.parent.rmdir()
        result = stock_ipod.commit_stock_ipod_sync(plan)
        self.assertEqual(result.copied_tracks, 1)
        self.assertEqual(control_file.read_bytes(), b'preserved')
        self.assertEqual(next((control / 'Music').rglob('*.wav')).read_bytes(), audio.read_bytes())
        captured = capture_stock_ipod_native(root, include_artwork=True)
        self.assertTrue(captured.artwork_database)
        snapshot = read_stock_ipod_snapshot(root, filesystem='Mac OS Extended (Journaled)',
            firewire_guid=guid, usb_family=facts.usb_family, native_capture=captured)
        self.assertTrue(snapshot.stock_format.signature_verified)
        self.assertTrue(snapshot.stock_format.supports_artwork)
        self.assertEqual([row.title for row in snapshot.tracks], ['New new'])
        self.assertIn('New', [row.title for row in snapshot.playlists])
        self.assertEqual(self.stages(root), {})

    def test_atomic_write_handles_empty_and_first_cluster_allocation(self):
        for filesystem, target, _sources in self.targets():
            with self.subTest(filesystem=filesystem):
                session = DeviceSession(target, [], create=False)
                for name, data in (('empty', b''), ('nonempty', b'generated bytes'),
                                   ('large', b'x' * 65536)):
                    session.atomic_write(target / name, data)
                    self.assertEqual((target / name).read_bytes(), data)
                self.assertEqual(self.stages(target), {})

    def test_atomic_copy_and_concat_publish_exact_generated_bytes(self):
        for filesystem, target, sources in self.targets():
            with self.subTest(filesystem=filesystem):
                first, second = sources / 'first', sources / 'second'
                first.write_bytes(b'a' * 32768)
                second.write_bytes(b'b' * 16384)
                session = DeviceSession(target, [first, second], create=False)
                session.atomic_copy(first, target / 'copy')
                session.atomic_concat([first, second], target / 'concat')
                self.assertEqual((target / 'copy').read_bytes(), first.read_bytes())
                self.assertEqual((target / 'concat').read_bytes(), first.read_bytes() + second.read_bytes())
                self.assertEqual(self.stages(target), {})

    def test_known_catalog_copy_from_the_same_private_volume_keeps_fresh_source_fences(self):
        for filesystem,target,_sources in self.targets():
            with self.subTest(filesystem=filesystem):
                session=DeviceSession(target,[],create=False)
                source=target/'current-catalog';payload=b'generated catalog bytes'*4096
                session.atomic_write(source,payload)
                session.atomic_copy(source,target/'transaction/old-catalog',
                                    expected_sha256=hashlib.sha256(payload).hexdigest())
                self.assertEqual(source.read_bytes(),payload)
                self.assertEqual((target/'transaction/old-catalog').read_bytes(),payload)
                self.assertEqual(self.stages(target),{})

    def test_rockbox_orphan_cleanup_on_fat32(self):
        from tests.test_resync import TestResync
        from soundbox import engine

        mount = next(image['mount'] for image in self.images if image['name'] == 'fat32')
        for case in ('audio', 'artwork', 'unchanged'):
            with self.subTest(case=case):
                fixture = TestResync()
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                fixture.dev = mount / ('orphan-' + case)
                fixture.dev.mkdir()
                path, kept = fixture._orphan_media(artwork=case != 'audio')
                if case == 'unchanged':
                    result = engine.resync_device(fixture._lib(kept), fixture.dev)
                    self.assertFalse(any(row.errors for row in result.playlists))
                    self.assertFalse(path.parent.exists())
                    continue
                before = path.stat()
                replacement = fixture.dev / 'arrival'
                replacement.write_bytes(path.read_bytes() if case == 'audio' else b'x' * before.st_size)
                os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
                replacement.replace(path)
                fixture._assert_media_preserved(path, kept)

    def test_completed_transaction_payload_retirement_on_private_filesystem_images(self):
        from soundbox import transaction_outcome as outcome
        for filesystem,target,_sources in self.targets():
            with self.subTest(filesystem=filesystem):
                session=DeviceSession(target,[],create=False)
                directory=Path('.soundbox/stock-ipod-recovery/generated-completed-transaction')
                evidence=outcome.begin_recovery(session,directory)
                session.atomic_write(directory/'plan.json',b'{"transaction_state":"executing"}')
                payloads=(directory/'catalog/iTunesDB.before',directory/'catalog/음악/音樂-é.before')
                for payload in payloads:session.atomic_write(payload,b'generated previous catalog'*4096)
                evidence=evidence.remember(session,payloads)
                outcome.record_outcome(session,directory,'committed')
                try:evidence.retire(session)
                except OSError as error:
                    # The exFAT image also
                    # verifies unsupported exclusive claims fail closed.
                    self.assertEqual(filesystem,'exfat')
                    self.assertIn(error.errno,(errno.ENOTSUP,errno.EOPNOTSUPP))
                    for payload in payloads:self.assertEqual((target/payload).read_bytes(),b'generated previous catalog'*4096)
                    self.assertFalse(json.loads((target/directory/'plan.json').read_bytes())['payload_retirement']['complete'])
                    self.assertEqual(self.stages(target),{})
                    continue
                self.assertFalse(any((target/payload).exists() for payload in payloads))
                self.assertTrue(json.loads((target/directory/'plan.json').read_bytes())['payload_retirement']['complete'])
                self.assertEqual(outcome.resume_completed_payload_retirement(session,'stock-ipod-recovery'),())
                self.assertEqual(self.stages(target),{})

    def test_manifest_save_reopens_through_the_same_device_session(self):
        for filesystem, target, _sources in self.targets():
            with self.subTest(filesystem=filesystem):
                session = DeviceSession(target, [], create=False)
                payload = dict(schema=2, playlists={'generated': {'name': 'Generated'}}, files={})
                manifest.save(target, payload, session=session)
                self.assertEqual(manifest.load(target, session=session)['playlists'], payload['playlists'])
                self.assertEqual(self.stages(target), {})

    def test_display_poll_rechecks_same_size_manifest_and_preserved_timestamp(self):
        from soundbox.device_manifest_capture import observe_drift, read_device_manifest
        from soundbox.engine import capture_device_drift_manifest
        for filesystem, target, _sources in self.targets():
            with self.subTest(filesystem=filesystem):
                state = target / '.soundbox'
                state.mkdir()
                path = state / 'manifest.json'
                path.write_bytes(b'{"playlists": {}, "updated": "a"}')
                first = observe_drift(target, 1, None, capture_device_drift_manifest)
                before = path.stat()
                updated = first.capture[1].replace(b'"a"', b'"b"')
                path.write_bytes(updated)
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
                self.assertEqual(read_device_manifest(target), updated)
                with mock.patch('soundbox.device_manifest_capture.time.monotonic',
                                return_value=first.observed_at + 21):
                    checked = observe_drift(target, 1, first, capture_device_drift_manifest)
                self.assertEqual(checked.capture[1], updated)
                self.assertEqual(observe_drift(target, 2, first, capture_device_drift_manifest).capture[1], updated)

    def test_cdj_catalog_flush_failure_requires_fresh_recovery(self):
        import stat
        import uuid
        from soundbox import cdj_transaction as tx
        from soundbox.cdj_usb import DATABASE_FILES
        for filesystem, target, sources in self.targets():
            if filesystem not in ('fat32', 'exfat'):
                continue
            with self.subTest(filesystem=filesystem):
                candidate = sources / 'candidate'
                for path in DATABASE_FILES:
                    for root, data in ((target, b'original'), (candidate, b'next')):
                        (root / path).parent.mkdir(parents=True, exist_ok=True)
                        (root / path).write_bytes(data)
                volume_uuid = str(uuid.uuid4())
                def connect():
                    return CdjSession(target, [], token=target.stat().st_dev,
                                      volume_uuid=volume_uuid)
                receipts = sources / 'receipts'
                plan = tx.make_plan(connect(), candidate, selection=[{'key': 'selected'}],
                    db_id=42, view={'tracks': 1, 'playlists': [{'folder': False}]}, recovery_root=receipts)
                copy = CdjSession.atomic_copy
                attempts = []
                sync = os.fsync
                device = target.stat().st_dev
                failures = []
                def fail_catalog_flush(fd):
                    info = os.fstat(fd)
                    # exFAT records a local claim before flushing the USB file.
                    if info.st_dev == device and stat.S_ISREG(info.st_mode):
                        failures.append(info.st_size)
                        raise OSError(errno.EIO, 'offline')
                    return sync(fd)
                def interrupt(session, source, destination, **kwargs):
                    attempts.append(destination)
                    if len(attempts) == 1:
                        return copy(session, source, destination, **kwargs)
                    with mock.patch.object(os, 'fsync', fail_catalog_flush):
                        return copy(session, source, destination, **kwargs)
                with mock.patch.object(CdjSession, 'atomic_copy', interrupt), \
                        mock.patch.object(tx, 'recover', side_effect=AssertionError('premature rollback')):
                    with self.assertRaises(device_staging.DestinationWriteError):
                        tx.commit(plan)
                self.assertEqual(len(attempts), 2)
                self.assertEqual(failures, [len(b'next')])
                self.assertTrue((target / tx.JOURNAL).exists())
                tx.recover(connect(), receipts)
                self.assertFalse((target / tx.JOURNAL).exists())
                for path in DATABASE_FILES:
                    self.assertEqual((target / path).read_bytes(), b'original')

    def test_cdj_write_and_copy_use_real_filesystem_publication(self):
        for filesystem, target, sources in self.targets():
            with self.subTest(filesystem=filesystem):
                source = sources / 'catalog'
                source.write_bytes(b'generated native catalog')
                session = CdjSession(target, [source], token=target.stat().st_dev,
                                     volume_uuid='generated-image-' + filesystem)
                written = target / 'PIONEER/rekordbox/written'
                copied = target / 'PIONEER/rekordbox/copied'
                session.atomic_write(written, b'generated settings')
                session.atomic_copy(source, copied,
                                    expected_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
                self.assertEqual(written.read_bytes(), b'generated settings')
                self.assertEqual(copied.read_bytes(), source.read_bytes())
                self.assertEqual(self.stages(target), {})

    def test_partial_failure_keeps_destination_and_retires_only_own_stage(self):
        for filesystem, target, sources in self.targets():
            with self.subTest(filesystem=filesystem):
                source, missing = sources / 'source', sources / 'missing'
                source.write_bytes(b'x' * 65536)
                destination = target / 'destination'
                destination.write_bytes(b'prior destination')
                foreign = target / '.soundbox-foreign.sbpart'
                foreign.write_bytes(b'other operation')
                before = self.stages(target)
                session = DeviceSession(target, [source, missing], create=False)
                with self.assertRaises(FileNotFoundError):
                    session.atomic_concat([source, missing], destination)
                self.assertEqual(destination.read_bytes(), b'prior destination')
                self.assertEqual(self.stages(target), before)

    def test_partial_cancel_keeps_destination_and_retires_only_own_stage(self):
        for filesystem, target, sources in self.targets():
            with self.subTest(filesystem=filesystem):
                source = sources / 'source'
                source.write_bytes(b'x' * (2 * 1024 * 1024))
                destination = target / 'PIONEER/rekordbox/destination'
                destination.parent.mkdir(parents=True)
                destination.write_bytes(b'prior destination')
                foreign = destination.parent / '.soundbox-foreign.sbpart'
                foreign.write_bytes(b'other operation')
                before = self.stages(target)
                session = CdjSession(target, [source], token=target.stat().st_dev,
                                     volume_uuid='generated-image-' + filesystem)
                calls = []

                def cancel():
                    calls.append(True)
                    return len(calls) == 2

                with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                    session.atomic_copy(source, destination, should_cancel=cancel)
                self.assertEqual(len(calls), 2)
                self.assertEqual(destination.read_bytes(), b'prior destination')
                self.assertEqual(self.stages(target), before)

    def test_regular_replacement_of_open_stage_is_neither_published_nor_removed(self):
        for filesystem, target, _sources in self.targets():
            with self.subTest(filesystem=filesystem):
                destination = target / 'destination'
                destination.write_bytes(b'prior destination')
                session = DeviceSession(target, [], create=False)
                owned = device_staging._owned
                replacements = []

                def replace_stage(fd, name, owner):
                    if not replacements:
                        os.unlink(name, dir_fd=fd)
                        descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                                             0o600, dir_fd=fd)
                        with os.fdopen(descriptor, 'wb') as output:
                            output.write(b'foreign replacement')
                        replacements.append(name)
                    return owned(fd, name, owner)

                with mock.patch.object(device_staging, '_owned', side_effect=replace_stage):
                    with self.assertRaisesRegex(RuntimeError, 'temporary file changed'):
                        session.atomic_write(destination, b'generated desired bytes')
                self.assertEqual(len(replacements), 1)
                self.assertEqual((target / replacements[0]).read_bytes(), b'foreign replacement')
                self.assertEqual(destination.read_bytes(), b'prior destination')


class DeviceImageLifecycle(unittest.TestCase):
    def fixture(self, area, *, uncertain=False, mismatch=False):
        root = Path(area).resolve()
        image = root / 'generated.dmg'
        image.write_bytes(b'generated unmounted fixture')
        mount = root / 'mount'
        mount.mkdir()
        current = mount.stat()
        fixture = dict(image=image, mount=mount, mounted=not uncertain,
                       uncertain_attachment=uncertain,
                       identity=(current.st_dev, current.st_ino + int(mismatch)))
        return SimpleNamespace(area=root, images=[fixture], _command=mock.Mock()), image

    def test_uncertain_attachment_retains_backing_without_detach_or_removal(self):
        with tempfile.TemporaryDirectory() as area:
            owner, image = self.fixture(area, uncertain=True)
            with mock.patch.object(shutil, 'rmtree') as remove:
                with self.assertRaisesRegex(AssertionError, 'Attachment state is uncertain'):
                    DeviceStagingFilesystems._retire_images.__func__(owner)
                owner._command.assert_not_called()
                remove.assert_not_called()
                self.assertTrue(image.exists())

    def test_replaced_mount_retains_backing_without_detaching_replacement(self):
        with tempfile.TemporaryDirectory() as area:
            owner, image = self.fixture(area, mismatch=True)
            with mock.patch.object(shutil, 'rmtree') as remove:
                with self.assertRaisesRegex(AssertionError, 'mount was replaced'):
                    DeviceStagingFilesystems._retire_images.__func__(owner)
                owner._command.assert_not_called()
                remove.assert_not_called()
                self.assertTrue(image.exists())

    def test_failed_nonforce_detach_retains_the_backing_image(self):
        with tempfile.TemporaryDirectory() as area:
            owner, image = self.fixture(area)
            owner._command.side_effect = AssertionError('generated detach busy')
            with mock.patch.object(shutil, 'rmtree') as remove:
                with self.assertRaisesRegex(AssertionError, 'generated detach busy'):
                    DeviceStagingFilesystems._retire_images.__func__(owner)
                owner._command.assert_called_once_with('detach', str(owner.images[0]['mount']))
                remove.assert_not_called()
                self.assertTrue(image.exists())

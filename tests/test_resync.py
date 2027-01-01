import errno
import json
import os
import tempfile
from unittest import mock
import unittest
from pathlib import Path
from urllib.parse import quote

from soundbox import engine, manifest
from soundbox.library import Library, Playlist, Track


class TestResync(unittest.TestCase):
    def setUp(self):
        self.dev = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="dev_")))
        self.src = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="src_")))
        for n in ("A.wav", "B.wav", "c.wav", "Shared.wav"):
            (self.src / n).write_bytes(b"RIFF" + n.encode())

    def _t(self, tid, name, fn):
        uri = "file://localhost" + quote(str(self.src / fn))
        return Track(track_id=tid, name=name, artist="Artist", location_uri=uri,
                     bpm="140.00", key="2A", total_time=200)

    def _lib(self, *pls):
        tracks = {k: self._t(k, k.upper(), f"{k}.wav") for k in ("a", "b", "c")}
        tracks["s"] = self._t("s", "Shared", "Shared.wav")
        return Library(tracks_by_id=tracks, playlists=list(pls), source=Path("x"))

    def _m3u8s(self):
        return sorted(str(p.relative_to(self.dev)) for p in (self.dev / "Playlists").rglob("*.m3u8"))

    def _music(self):
        return sorted(p.name for p in (self.dev / "Music").glob("*/*") if p.is_dir())

    def _sync_publications(self, playlist, keys):
        from soundbox.sync import DeviceSession

        playlist.keys[:] = keys
        path = manifest.manifest_path(self.dev.resolve())
        writes = []
        atomic_write = DeviceSession.atomic_write

        def record(session, destination, data, **options):
            result = atomic_write(session, destination, data, **options)
            if destination == path:
                self.assertEqual(path.read_bytes(), data)
                writes.append(json.loads(data))
            return result

        with mock.patch.object(DeviceSession, 'atomic_write', record):
            report = engine.resync_device(self._lib(playlist), self.dev)
        self.assertFalse(report.cancelled or report.device_write_interrupted)
        self.assertFalse([error for row in report.playlists for error in row.errors])
        if writes:
            self.assertEqual(writes[-1], json.loads(path.read_bytes()))
        return writes

    def test_manifest_publications_for_addition_repeat_and_retirement(self):
        playlist = Playlist('A', [], ['a'], pid='1')
        self.assertTrue(engine.export_playlists(self._lib(playlist), [playlist], self.dev).publication_complete)
        second = '/Music/Artist/B/B.wav'
        addition, = self._sync_publications(playlist, ['a', 'b'])
        self.assertEqual(addition['files'][second]['playlists'], ['1'])
        path = manifest.manifest_path(self.dev)
        before = path.stat()
        self.assertEqual(self._sync_publications(playlist, ['a', 'b']), [])
        self.assertEqual(path.stat().st_ino, before.st_ino)
        self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(json.loads(path.read_bytes()), addition)
        published, cleaned = self._sync_publications(playlist, ['a'])
        self.assertEqual(published['files'][second]['playlists'], [])
        self.assertNotIn(second, cleaned['files'])
        self.assertFalse((self.dev / second[1:]).exists())

    def test_forgetting_unowned_media_publishes_without_deleting_file(self):
        second = '/Music/Artist/B/B.wav'
        occupant = self.dev / second[1:]
        occupant.parent.mkdir(parents=True)
        payload = (self.src / 'B.wav').read_bytes()
        occupant.write_bytes(payload)
        original = occupant.stat()
        playlist = Playlist('A', [], ['a', 'b'], pid='1')
        self.assertTrue(engine.export_playlists(self._lib(playlist), [playlist], self.dev).publication_complete)
        self.assertFalse(manifest.load(self.dev)['files'][second]['owned'])
        published, cleaned = self._sync_publications(playlist, ['a'])
        self.assertIn(second, published['files'])
        self.assertNotIn(second, cleaned['files'])
        self.assertEqual(occupant.stat().st_ino, original.st_ino)
        self.assertEqual(occupant.read_bytes(), payload)
        self.assertEqual(self._sync_publications(playlist, ['a']), [])

    def test_forget_removed_playlist_without_owned_rows_or_media_pruning(self):
        from soundbox import sync
        from soundbox.sync import DeviceSession

        playlist = Playlist('A', [], ['a'], pid='1')
        manifest.record_export(self.dev, [playlist])
        self.assertIn('1', manifest.load(self.dev)['playlists'])
        path = manifest.manifest_path(self.dev.resolve())
        writes = []
        atomic_write = DeviceSession.atomic_write

        def record(session, destination, data, **options):
            result = atomic_write(session, destination, data, **options)
            if destination == path:
                self.assertEqual(path.read_bytes(), data)
                writes.append(json.loads(data))
            return result

        with mock.patch.object(DeviceSession, 'atomic_write', record):
            report = sync.resync(self._lib(), self.dev, prune=False)
        self.assertFalse(report.cancelled or report.device_write_interrupted)
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]['playlists'], {})
        self.assertEqual(manifest.load(self.dev)['playlists'], {})
        before = path.stat()
        with mock.patch.object(DeviceSession, 'atomic_write', record):
            repeat = sync.resync(self._lib(), self.dev, prune=False)
        self.assertFalse(repeat.cancelled or repeat.device_write_interrupted)
        self.assertEqual(len(writes), 1)
        self.assertEqual((path.stat().st_ino, path.stat().st_mtime_ns),
                         (before.st_ino, before.st_mtime_ns))

    def _cover_options(self):
        from PIL import Image
        from soundbox.rockbox_media import RockboxArtworkCache

        image = self.src / 'art.jpg'
        Image.new('RGB', (16, 16), (200, 40, 10)).save(image, 'JPEG')
        cache = mock.Mock()
        cache.image_path.return_value = image
        return dict(art_cache=cache), dict(art_cache=cache, rockbox_art_cache=RockboxArtworkCache(self.src / 'bmp'))

    def test_later_cover_keeps_all_shared_playlist_memberships(self):
        first = Playlist('One', [], ['s'], pid='1')
        second = Playlist('Two', [], ['s'], pid='2')
        lib = self._lib(first, second)
        for options in self._cover_options():
            with self.subTest(bmp='rockbox_art_cache' in options), tempfile.TemporaryDirectory() as area:
                self.dev = Path(area)
                engine.export_playlists(lib, [first], self.dev)
                engine.export_playlists(lib, [second], self.dev, **options)
                saved = manifest.load(self.dev)
                covers = [row for row in saved['files'].values() if row['kind'] == 'artwork']
                self.assertTrue(covers)
                for row in covers:
                    self.assertEqual(row['playlists'], ['1', '2'])
                self.assertFalse(engine.resync_device(lib, self.dev, **options).playlists)
                covers[0]['playlists'] = ['2']
                manifest.save(self.dev, saved)
                before = manifest.manifest_path(self.dev).read_bytes()
                refused = engine.resync_device(lib, self.dev, **options)
                errors = [error for row in refused.playlists for error in row.errors]
                self.assertTrue(any('One' in error and 'export' in error.lower() for error in errors), errors)
                self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), before)
                self.assertTrue(engine.export_playlists(lib, [first], self.dev, **options).publication_complete)
                self.assertFalse(engine.resync_device(lib, self.dev, **options).playlists)

    def test_cover_format_change_retires_only_obsolete_variants_and_converges(self):
        jpeg, bmp = self._cover_options()
        selected = Playlist('One', [], ['a'], pid='1')
        lib = self._lib(selected)
        for initial, current in ((jpeg, bmp), (bmp, jpeg)):
            with self.subTest(to_bmp=current is bmp), tempfile.TemporaryDirectory() as area:
                self.dev = Path(area)
                engine.export_playlists(lib, [selected], self.dev, **initial)
                folder = self.dev / 'Music/Artist/A'
                old = set(folder.glob('cover.*'))
                self.assertTrue(old)
                result = engine.resync_device(lib, self.dev, **current)
                self.assertFalse([error for row in result.playlists for error in row.errors])
                self.assertFalse(any(path.exists() for path in old))
                names = {p.name for p in folder.glob('cover.*')}
                self.assertEqual(names, {'cover.160x160.bmp', 'cover.116x116.bmp', 'cover.bmp'}
                                 if current is bmp else {'cover.jpg'})
                saved = manifest.load(self.dev)
                self.assertFalse(engine.resync_device(lib, self.dev, **current).playlists)
                self.assertEqual(manifest.load(self.dev), saved)

    def test_interrupted_cover_migration_requires_every_active_variant(self):
        from soundbox import sync

        jpeg, bmp = self._cover_options()
        selected = Playlist('One', [], ['a'], pid='1')
        lib = self._lib(selected)
        engine.export_playlists(lib, [selected], self.dev, **jpeg)
        old = self.dev / 'Music/Artist/A/cover.jpg'
        original = old.read_bytes()
        with mock.patch.object(sync, '_prune_manifest_owned', side_effect=sync.OperationCancelled('stop')):
            self.assertTrue(engine.resync_device(lib, self.dev, **bmp).cancelled)
        self.assertEqual(old.read_bytes(), original)
        saved = manifest.load(self.dev)
        missing = '/Music/Artist/A/cover.116x116.bmp'
        active = saved['files'].pop(missing)
        manifest.save(self.dev, saved)
        self._assert_incomplete_inventory(selected, **bmp)
        saved['files'][missing] = active
        manifest.save(self.dev, saved)
        current = self.dev / missing[1:]
        retained = self.dev / 'retained'
        current.rename(retained)
        self._assert_incomplete_inventory(selected, **bmp)
        current.write_bytes(retained.read_bytes())
        self._assert_incomplete_inventory(selected, **bmp)
        self.assertEqual(old.read_bytes(), original)
        current.rename(self.dev / 'substituted')
        retained.rename(current)
        replacement = self.dev / 'unrelated'
        replacement.write_bytes(original)
        replacement.replace(old)
        self._assert_incomplete_inventory(selected, **bmp)
        self.assertEqual(old.read_bytes(), original)

    def test_cancel_before_second_playlist_preserves_its_bindings(self):
        jpeg, _ = self._cover_options()
        one = Playlist('One', [], ['a'], pid='1')
        two = Playlist('Two', [], ['b'], pid='2')
        lib = self._lib(one, two)
        engine.export_playlists(lib, [one, two], self.dev, **jpeg)
        original = manifest.load(self.dev)
        saved = {p: r for p, r in original['files'].items() if '2' in r['playlists']}
        self.assertEqual({r['kind'] for r in saved.values()}, {'track', 'artwork', 'playlist'})
        one.keys.append('c')
        two.keys.append('s')
        ticks = []
        result = engine.resync_device(lib, self.dev, **jpeg,
                                      on_progress=lambda done, *_: ticks.append(done),
                                      should_cancel=lambda: 1 in ticks)
        self.assertTrue(result.cancelled)
        partial = manifest.load(self.dev)
        self.assertEqual(partial['playlists']['1']['sig'], 'partial')
        self.assertEqual(partial['playlists']['2'], original['playlists']['2'])
        self.assertEqual({p: partial['files'][p] for p in saved}, saved)
        self.assertTrue(engine.resync_device(lib, self.dev, **jpeg).publication_complete)
        self.assertEqual(set(self._music()), {'A', 'B', 'C', 'Shared'})
        self.assertFalse(engine.resync_device(lib, self.dev, **jpeg).playlists)

    def test_cancel_between_cover_variants_preserves_previous_membership(self):
        from soundbox import sync

        jpeg, bmp = self._cover_options()
        selected = Playlist('One', [], ['a'], pid='1')
        lib = self._lib(selected)
        engine.export_playlists(lib, [selected], self.dev, **jpeg)
        folder = self.dev / 'Music/Artist/A'
        original = folder / 'cover.jpg'
        before = original.stat().st_ino, original.read_bytes()
        cache = bmp['rockbox_art_cache']
        prepare = cache.prepare

        cancelled = False

        def interrupt(image, *, side):
            nonlocal cancelled
            if any(folder.glob('*.bmp')):
                cancelled = True
                raise sync.OperationCancelled('stop after first variant')
            return prepare(image, side=side)

        with mock.patch.object(cache, 'prepare', side_effect=interrupt):
            result = engine.resync_device(lib, self.dev, should_cancel=lambda: cancelled, **bmp)
            self.assertTrue(result.cancelled)
        self.assertEqual((original.stat().st_ino, original.read_bytes()), before)
        first, = folder.glob('*.bmp')
        initial = first.stat().st_ino, first.read_bytes()
        partial = manifest.load(self.dev)
        self.assertEqual(partial['files']['/Music/Artist/A/cover.jpg']['playlists'], ['1'])
        self.assertEqual(partial['playlists']['1']['sig'], 'partial')
        self.assertTrue(engine.resync_device(lib, self.dev, **bmp).publication_complete)
        self.assertEqual((first.stat().st_ino, first.read_bytes()), initial)
        self.assertEqual(len(list(folder.glob('*.bmp'))), 3)
        self.assertFalse(original.exists())
        self.assertFalse(engine.resync_device(lib, self.dev, **bmp).playlists)

    def test_local_cover_failure_retains_only_installed_variants_for_retry(self):
        for changed in (False, True):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as area:
                self.dev = Path(area)
                jpeg, bmp = self._cover_options()
                playlists = [Playlist('One', [], ['a'], pid='1'), Playlist('Two', [], ['b'], pid='2')]
                lib = self._lib(*playlists)
                engine.export_playlists(lib, playlists, self.dev, **jpeg)
                original = manifest.load(self.dev)
                if changed:
                    (self.src / 'A.wav').write_bytes(b'RIFF changed A')
                cache = bmp['rockbox_art_cache']
                prepare = cache.prepare
                calls = []

                def fail_second(image, *, side):
                    calls.append(side)
                    if len(calls) == 2:
                        raise OSError('local artwork error')
                    return prepare(image, side=side)

                with mock.patch.object(cache, 'prepare', side_effect=fail_second):
                    result = engine.resync_device(lib, self.dev, **bmp)
                self.assertTrue(any('local artwork error' in e for row in result.playlists for e in row.errors))
                self.assertFalse(result.publication_complete or result.device_write_interrupted)
                failed = manifest.load(self.dev)
                self.assertEqual(failed['playlists'], original['playlists'])
                installed = {p: (p.stat().st_ino, p.read_bytes()) for p in self.dev.rglob('*.bmp')}
                self.assertEqual(len(installed), 4)
                for path in installed:
                    row = failed['files']['/' + path.relative_to(self.dev).as_posix()]
                    self.assertEqual(row['published_entity'], manifest.playlist_entity(path.stat()))
                    self.assertEqual(row['playlists'], ['1' if path.parent.name == 'A' else '2'])
                self.assertTrue(engine.resync_device(lib, self.dev, **bmp).publication_complete)
                self.assertEqual(len(list(self.dev.rglob('*.bmp'))), 6)
                self.assertFalse(list(self.dev.rglob('cover.jpg')))
                self.assertEqual(installed, {p: (p.stat().st_ino, p.read_bytes()) for p in installed})
                self.assertFalse(engine.resync_device(lib, self.dev, **bmp).playlists)

    def test_recovery_cover_requires_saved_entity_and_bytes_before_retry(self):
        from PIL import Image

        for change in ('identical', 'different', 'edited'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as area:
                self.dev = Path(area)
                jpeg, bmp = self._cover_options()
                playlist = Playlist('One', [], ['a'], pid='1')
                lib = self._lib(playlist)
                engine.export_playlists(lib, [playlist], self.dev, **jpeg)
                cache = bmp['rockbox_art_cache']
                prepare = cache.prepare

                def fail_after_first(image, *, side):
                    if any(self.dev.rglob('*.bmp')):
                        raise OSError('local artwork error')
                    return prepare(image, side=side)

                with mock.patch.object(cache, 'prepare', side_effect=fail_after_first):
                    failure = engine.resync_device(lib, self.dev, **bmp)
                self.assertTrue(any(row.errors for row in failure.playlists))
                cover, = self.dev.rglob('*.bmp')
                payload = cover.read_bytes()
                if change == 'edited':
                    cover.write_bytes(b'x' * len(payload))
                else:
                    cover.rename(cover.with_suffix('.kept'))
                    cover.write_bytes(payload if change == 'identical' else b'x' * len(payload))
                if change == 'different':
                    Image.new('RGB', (16, 16), (10, 20, 30)).save(self.src / 'art.jpg', 'JPEG')

                def snapshot():
                    return {p: (p.stat().st_ino, p.read_bytes()) for p in self.dev.rglob('*') if p.is_file()}

                before = snapshot()
                retry = engine.resync_device(lib, self.dev, **bmp)
                self.assertEqual(snapshot(), before)
                self.assertFalse(retry.publication_complete)
                self.assertTrue(any('recovery cover' in e for row in retry.playlists for e in row.errors))

    def test_interrupted_cover_retry_keeps_guard_until_commit(self):
        from PIL import Image
        from soundbox import sync

        for first_error, repeat in ((False, False), (False, True), (True, True)):
            with self.subTest(first_error=first_error, repeat=repeat), tempfile.TemporaryDirectory() as area:
                self.dev = Path(area)
                jpeg, bmp = self._cover_options()
                selected = Playlist('One', [], ['a'], pid='1')
                lib = self._lib(selected)
                engine.export_playlists(lib, [selected], self.dev, **jpeg)
                folder = self.dev / 'Music/Artist/A'
                cache = bmp['rockbox_art_cache']
                prepare = cache.prepare

                def interrupt(local_error):
                    calls = []

                    def stop(image, *, side):
                        calls.append(side)
                        if len(calls) == 2:
                            if local_error:
                                raise OSError('local preparation failed')
                            raise sync.OperationCancelled('cancel second cover')
                        return prepare(image, side=side)

                    with mock.patch.object(cache, 'prepare', side_effect=stop):
                        result = engine.resync_device(lib, self.dev, **bmp,
                            should_cancel=lambda: not local_error and len(calls) == 2)
                    self.assertEqual(result.cancelled, not local_error)
                    self.assertEqual(any(row.errors for row in result.playlists), local_error)

                interrupt(first_error)
                if repeat:
                    interrupt(False)
                cover, = folder.glob('*.bmp')
                old = cover.read_bytes()
                cover.rename(cover.with_suffix('.saved'))
                cover.write_bytes(old if repeat else b'x' * len(old))
                arrival = cover.stat()
                Image.new('RGB', (16, 16), (10, 20, 30)).save(self.src / 'art.jpg', 'JPEG')
                retry = engine.resync_device(lib, self.dev, **bmp)
                self.assertTrue(os.path.samestat(arrival, cover.stat()))
                self.assertEqual(cover.read_bytes(), old if repeat else b'x' * len(old))
                self.assertEqual(cover.with_suffix('.saved').read_bytes(), old)
                self.assertFalse(retry.publication_complete)
                self.assertTrue(any('recovery cover' in e for row in retry.playlists for e in row.errors))

    def test_cancelled_membership_loss_survives_another_cancel_before_cleanup(self):
        from soundbox import sync

        initial = Playlist('One', [], ['a', 'b'], pid='1')
        wanted = Playlist('One', [], ['b', 'c'], pid='1')
        engine.export_playlists(self._lib(initial), [initial], self.dev)
        lib = self._lib(wanted)
        ticks = []
        partial = engine.resync_device(lib, self.dev, on_progress=lambda done, *_: ticks.append(done),
                                       should_cancel=lambda: 1 in ticks)
        self.assertTrue(partial.cancelled)
        song = self.dev / 'Music/Artist/A/A.wav'
        self.assertTrue(song.is_file())
        self.assertEqual(manifest.load(self.dev)['files']['/Music/Artist/A/A.wav']['playlists'], [])
        with mock.patch.object(sync, '_prune_manifest_owned', side_effect=sync.OperationCancelled('stop')):
            self.assertTrue(engine.resync_device(lib, self.dev).cancelled)
        self.assertTrue(song.is_file())
        current = manifest.load(self.dev)
        self.assertNotEqual(current['playlists']['1']['sig'], 'partial')
        self.assertFalse(any(row.errors for row in engine.resync_device(lib, self.dev).playlists))
        self.assertFalse(song.exists())
        self.assertEqual(self._music(), ['B', 'C'])
        self.assertNotIn('/Music/Artist/A/A.wav', manifest.load(self.dev)['files'])
        self.assertFalse(engine.resync_device(lib, self.dev).playlists)

    def test_cancelled_cover_change_retries_without_rewriting_active_set(self):
        from soundbox import sync

        jpeg, bmp = self._cover_options()
        selected = Playlist('One', [], ['a'], pid='1')
        lib = self._lib(selected)
        engine.export_playlists(lib, [selected], self.dev, **jpeg)
        with mock.patch.object(sync, '_prune_manifest_owned', side_effect=sync.OperationCancelled('stop')):
            self.assertTrue(engine.resync_device(lib, self.dev, **bmp).cancelled)
        folder = self.dev / 'Music/Artist/A'
        active = {p: (p.stat().st_ino, p.read_bytes()) for p in folder.glob('*.bmp')}
        self.assertTrue((folder / 'cover.jpg').is_file())
        self.assertEqual(len(active), 3)
        with mock.patch.object(bmp['rockbox_art_cache'], 'prepare', side_effect=AssertionError('already prepared')):
            retry = engine.resync_device(lib, self.dev, **bmp)
            self.assertFalse(any(row.errors for row in retry.playlists))
            self.assertFalse((folder / 'cover.jpg').exists())
            self.assertFalse(engine.resync_device(lib, self.dev, **bmp).playlists)
        self.assertEqual(active, {p: (p.stat().st_ino, p.read_bytes()) for p in folder.glob('*.bmp')})

    def test_explicit_cover_migration_does_not_request_cleanup_on_unchanged_sync(self):
        jpeg, bmp = self._cover_options()
        selected = Playlist('One', [], ['a'], pid='1')
        lib = self._lib(selected)
        for options in (jpeg, bmp):
            result = engine.export_playlists(lib, [selected], self.dev, **options)
            self.assertTrue(result.publication_complete)
        old = self.dev / 'Music/Artist/A/cover.jpg'
        before = old.stat().st_ino, old.read_bytes(), manifest.manifest_path(self.dev).read_bytes()
        self.assertFalse(engine.resync_device(lib, self.dev, **bmp).playlists)
        self.assertEqual((old.stat().st_ino, old.read_bytes(), manifest.manifest_path(self.dev).read_bytes()), before)

    def test_legacy_cover_sets_do_not_block_an_unrelated_addition(self):
        jpeg, bmp = self._cover_options()
        first = Playlist('One', [], ['a'], pid='1')
        second = Playlist('Two', [], ['b'], pid='2')
        lib = self._lib(first, second)
        engine.export_playlists(lib, [first], self.dev, **jpeg)
        engine.export_playlists(lib, [first, second], self.dev, **bmp)
        saved = manifest.load(self.dev)
        for row in saved['files'].values():
            row.pop('published_entity', None)
        manifest.save(self.dev, saved)
        folder = self.dev / 'Music/Artist/A'
        before = {p: (p.stat().st_ino, p.read_bytes()) for p in folder.iterdir()}
        second.keys.append('c')
        result = engine.resync_device(lib, self.dev, **bmp)
        self.assertTrue(any('Preserved legacy file' in error for row in result.playlists for error in row.errors))
        self.assertNotIn('/Music/Artist/A/cover.jpg', manifest.load(self.dev)['files'])
        self.assertTrue((self.dev / 'Music/Artist/C/C.wav').is_file())
        self.assertFalse(engine.resync_device(lib, self.dev, **bmp).playlists)
        self.assertEqual(before, {p: (p.stat().st_ino, p.read_bytes()) for p in folder.iterdir()})

    def test_cleanup_manifest_read_failure_retains_new_copy_and_stops_prune(self):
        from soundbox import sync
        removed = Playlist('Removed', [], ['a'], pid='1')
        kept = Playlist('Kept', [], ['b'], pid='2')
        engine.export_playlists(self._lib(removed, kept), [removed, kept], self.dev, dry_run=False)
        kept.keys.append('c')
        load, run = manifest.load, sync.run
        published = []
        def publish(*args, **kwargs):
            report = run(*args, **kwargs)
            self.assertTrue(report.publication_complete)
            published.append(report.completed_media)
            return report
        def inspect(*args, **kwargs):
            if published:
                raise OSError(errno.EIO, 'cleanup manifest unavailable')
            return load(*args, **kwargs)
        with (
            mock.patch.object(manifest, 'load', inspect),
            mock.patch.object(sync, 'run', publish),
            mock.patch.object(sync, '_prune_manifest_owned') as prune,
            mock.patch.object(sync, 'clean_applefiles') as clean,
        ):
            report = engine.resync_device(self._lib(kept), self.dev)
        self.assertTrue(report.device_write_interrupted)
        self.assertFalse(report.publication_complete)
        self.assertTrue(report.completed_media)
        self.assertEqual(published, [report.completed_media])
        self.assertIn('cleanup manifest unavailable', report.playlists[0].errors[0])
        prune.assert_not_called()
        clean.assert_not_called()
        self.assertIn('1', manifest.load(self.dev)['playlists'])

    def _export_orphan(self):
        playlist = Playlist('Removed', [], ['a'], pid='1')
        engine.export_playlists(self._lib(playlist), [playlist], self.dev, dry_run=False)
        relative, = self._m3u8s()
        return self.dev / relative, '/' + relative

    def _orphan_media(self, *, artwork=False):
        removed = Playlist('Removed', [], ['a', 's'], pid='1')
        kept = Playlist('Kept', [], ['s'], pid='2')
        art = None
        if artwork:
            cover = self.src / 'cover.jpg'
            cover.write_bytes(b'generated cover')
            art = mock.Mock()
            art.image_path.side_effect = lambda key: cover if key == 'a' else None
        report = engine.export_playlists(self._lib(removed, kept), [removed, kept], self.dev,
                                         dry_run=False, art_cache=art)
        self.assertTrue(report.publication_complete)
        path = self.dev / 'Music/Artist/A' / ('cover.jpg' if artwork else 'A.wav')
        return path, kept

    def _assert_media_preserved(self, path, kept):
        payload = path.read_bytes()
        original = path.stat()
        before = manifest.manifest_path(self.dev).read_bytes()
        shared = next((self.dev / 'Music/Artist/Shared').glob('*.wav'))
        for _ in range(2):
            report = engine.resync_device(self._lib(kept), self.dev)
            self.assertTrue(path.is_file(), 'Cleanup deleted a disputed file')
            self.assertTrue(os.path.samestat(path.stat(), original))
            self.assertEqual(path.read_bytes(), payload)
            self.assertEqual(shared.read_bytes(), (self.src / 'Shared.wav').read_bytes())
            self.assertFalse(report.publication_complete)
            self.assertFalse(report.device_write_interrupted)
            self.assertTrue(any(row.errors for row in report.playlists))
            self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), before)

    def test_ambiguous_membership_cannot_retire_wanted_files(self):
        selected = Playlist('Active', [], ['a'], pid='1')
        sibling = Playlist('Sibling', [], ['b'], pid='2')
        cover = self.src / 'cover.jpg'
        cover.write_bytes(b'generated cover')
        art = mock.Mock()
        art.image_path.side_effect = lambda key: cover if key == 'a' else None
        for path in ('/Music/Artist/A/cover.jpg', '/Playlists/Active.m3u8', '/Music/Artist/A/A.wav'):
            for members in ('missing', None, [], ['2']):
                for remove in (True, False):
                    with self.subTest(path=path, members=members, remove=remove), tempfile.TemporaryDirectory() as area:
                        self.dev = Path(area)
                        both = [selected, sibling]
                        report = engine.export_playlists(self._lib(*both), both, self.dev, art_cache=art)
                        self.assertTrue(report.publication_complete)
                        saved = manifest.load(self.dev)
                        row = saved['files'][path]
                        if members == 'missing':
                            del row['playlists']
                        else:
                            row['playlists'] = members
                        manifest.save(self.dev, saved)
                        wanted = [selected] if remove else both
                        self._assert_incomplete_inventory(*wanted, art_cache=art)
                        self.assertTrue((self.dev / path.lstrip('/')).is_file())

    def test_orphan_identical_audio_replacement_is_not_owned(self):
        path, kept = self._orphan_media()
        before = path.stat()
        replacement = self.dev / 'replacement'
        replacement.write_bytes(path.read_bytes())
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        replacement.replace(path)
        self._assert_media_preserved(path, kept)

    def test_orphan_matching_unowned_track_is_neither_claimed_nor_read(self):
        song = self.dev / 'Music/Artist/A/A.wav'
        song.parent.mkdir(parents=True)
        song.write_bytes((self.src / 'A.wav').read_bytes())
        before = song.stat()
        path, kept = self._orphan_media()
        row = manifest.load(self.dev)['files']['/Music/Artist/A/A.wav']
        self.assertFalse(row['owned'])
        self.assertNotIn('published_entity', row)
        pread = os.pread

        def observe(handle, size, offset):
            self.assertFalse(os.path.samestat(os.fstat(handle), before))
            return pread(handle, size, offset)

        with mock.patch.object(os, 'pread', observe):
            report = engine.resync_device(self._lib(kept), self.dev)
        self.assertFalse(any(row.errors for row in report.playlists))
        self.assertTrue(os.path.samestat(path.stat(), before))
        self.assertEqual(path.read_bytes(), (self.src / 'A.wav').read_bytes())
        self.assertNotIn('/Music/Artist/A/A.wav', manifest.load(self.dev)['files'])

    def test_orphan_same_size_cover_replacement_survives(self):
        path, kept = self._orphan_media(artwork=True)
        before = path.stat()
        replacement = self.dev / 'replacement'
        replacement.write_bytes(b'x' * before.st_size)
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        replacement.replace(path)
        self._assert_media_preserved(path, kept)

    def test_orphan_same_inode_audio_edit_requires_saved_digest(self):
        path, kept = self._orphan_media()
        before = path.stat()
        path.write_bytes(b'x' * before.st_size)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(path.stat().st_ino, before.st_ino)
        self._assert_media_preserved(path, kept)

    def test_orphan_invalid_identity_is_preserved(self):
        path, kept = self._orphan_media()
        saved = manifest.load(self.dev)
        saved['files']['/Music/Artist/A/A.wav']['published_entity'] = None
        manifest.save(self.dev, saved)
        self._assert_media_preserved(path, kept)

    def test_orphan_legacy_audio_without_identity_is_preserved(self):
        cover, kept = self._orphan_media(artwork=True)
        path = cover.parent / 'A.wav'
        before = path.stat(), path.read_bytes()
        saved = manifest.load(self.dev)
        relative = '/Music/Artist/A/A.wav'
        del saved['files'][relative]['published_entity']
        manifest.save(self.dev, saved)
        report = engine.resync_device(self._lib(kept), self.dev)
        self.assertTrue(any(relative in error for row in report.playlists for error in row.errors))
        self.assertFalse(report.publication_complete)
        self.assertFalse(report.device_write_interrupted)
        self.assertFalse(cover.exists())
        after = manifest.load(self.dev)
        self.assertNotIn(relative, after['files'])
        self.assertEqual(set(after['playlists']), {'2'})
        retry = engine.resync_device(self._lib(kept), self.dev)
        self.assertFalse(any(row.errors for row in retry.playlists))
        self.assertEqual(manifest.load(self.dev), after)
        self.assertTrue(os.path.samestat(path.stat(), before[0]))
        self.assertEqual(path.read_bytes(), before[1])
        self.assertEqual((self.dev / 'Music/Artist/Shared/Shared.wav').read_bytes(),
                         (self.src / 'Shared.wav').read_bytes())

    def test_orphan_legacy_audio_with_changed_bytes_stops_cleanup(self):
        path, kept = self._orphan_media()
        saved = manifest.load(self.dev)
        saved['files']['/Music/Artist/A/A.wav'].pop('published_entity', None)
        manifest.save(self.dev, saved)
        path.write_bytes(b'x' * path.stat().st_size)
        self._assert_media_preserved(path, kept)

    def test_legacy_orphan_with_unresolved_claim_stops_cleanup(self):
        from soundbox.playlist_retirement import media_claim

        path, kept = self._orphan_media()
        saved = manifest.load(self.dev)
        relative = path.relative_to(self.dev)
        del saved['files']['/' + relative.as_posix()]['published_entity']
        manifest.save(self.dev, saved)
        claim = self.dev / media_claim(relative)
        claim.write_bytes(b'unrelated')
        self._assert_media_preserved(path, kept)
        self.assertEqual(claim.read_bytes(), b'unrelated')

    def test_partial_move_retries_with_and_without_successor_marker(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as area:
                self.dev = Path(area)
                initial = Playlist('Bass', ['crates'], ['a'], pid='2')
                moved = Playlist('Bass', ['sets'], ['a', 'b', 'c'], pid='2')
                engine.export_playlists(self._lib(initial), [initial], self.dev)
                progress = []
                result = engine.resync_device(self._lib(moved), self.dev,
                    on_progress=lambda done, *_: progress.append(done),
                    should_cancel=lambda: 1 in progress)
                self.assertTrue(result.cancelled)
                old, current = '/Playlists/crates/Bass.m3u8', '/Playlists/sets/Bass.m3u8'
                saved = manifest.load(self.dev)
                self.assertEqual(saved['playlists']['2']['sig'], 'partial')
                self.assertIn('# CANCELLED:', (self.dev / current[1:]).read_text())
                if legacy:
                    saved['files'][old].pop('superseded_by', None)
                    identity = saved['files'][current].pop('published_entity')
                    manifest.save(self.dev, saved)
                    self._assert_incomplete_inventory(moved)
                    saved['files'][current]['published_entity'] = identity
                    manifest.save(self.dev, saved)
                else:
                    self.assertEqual(saved['files'][old].get('superseded_by'), current)
                retry = engine.resync_device(self._lib(moved), self.dev)
                self.assertFalse([error for row in retry.playlists for error in row.errors])
                self.assertEqual(self._music(), ['A', 'B', 'C'])
                self.assertEqual(self._m3u8s(), [current[1:]])
                self.assertNotIn('# CANCELLED:', (self.dev / current[1:]).read_text())

    def test_returning_missing_shared_track_repairs_only_omitted_membership(self):
        self._repair_missing_shared_track(False)

    def test_returning_shared_and_untracked_sources_repair_both_layouts(self):
        self._repair_missing_shared_track(True)

    def test_unrelated_legacy_source_return_needs_no_membership_exemption(self):
        solo = Playlist('Solo', [], ['b', 'c'], pid='3')
        (self.src / 'c.wav').rename(self.src / 'third')
        engine.export_playlists(self._lib(solo), [solo], self.dev)
        prior = manifest.load(self.dev)
        del prior['files']['/Playlists/Solo.m3u8']['published_entity']
        manifest.save(self.dev, prior)
        (self.src / 'third').rename(self.src / 'c.wav')
        self._repair_missing_shared_track(False, solo=solo)
        self.assertNotIn('# MISSING:', (self.dev / 'Playlists/Solo.m3u8').read_text())

    def _repair_missing_shared_track(self, multiple, *, solo=None):
        from soundbox import sync

        first = Playlist('One', ['Folder'], ['a', 's', 'b'] if multiple else ['a', 's'], pid='1')
        second = Playlist('Two', [], ['s'], pid='2')
        source = self.src / 'Shared.wav'
        source.rename(self.src / 'offline')
        if multiple:
            (self.src / 'b.wav').rename(self.src / 'other')
        sync.run(self._lib(first), [first], self.dev, layout='both' if multiple else 'tree',
                 concise_playlists=True, dry_run=False)
        active = self.dev / 'Playlists/Folder/One.m3u8'
        self.assertIn('# MISSING:', active.read_text())
        if multiple:
            self.assertEqual(len(self._m3u8s()), 2)
            (self.src / 'other').rename(self.src / 'b.wav')
        (self.src / 'offline').rename(source)
        engine.export_playlists(self._lib(first, second), [second], self.dev)
        shared = '/Music/Artist/Shared/Shared.wav'
        self.assertEqual(manifest.load(self.dev)['files'][shared]['playlists'], ['2'])
        wanted = [first, second] if multiple else [first]
        if solo:
            wanted.append(solo)
        if not multiple:
            prior = manifest.load(self.dev)
            row = prior['files']['/' + active.relative_to(self.dev).as_posix()]
            identity = row.pop('published_entity')
            manifest.save(self.dev, prior)
            self._assert_incomplete_inventory(*wanted)
            row['published_entity'] = identity
            manifest.save(self.dev, prior)
        report = engine.resync_device(self._lib(*wanted), self.dev)
        self.assertFalse([error for row in report.playlists for error in row.errors])
        self.assertIn(shared, active.read_text())
        self.assertEqual((self.dev / shared[1:]).read_bytes(), source.read_bytes())
        saved = manifest.load(self.dev)
        self.assertEqual(set(saved['files'][shared]['playlists']), {'1', '2'} if multiple else {'1'})
        self.assertNotIn('# MISSING:', active.read_text())
        retry = engine.resync_device(self._lib(*wanted), self.dev)
        self.assertFalse(retry.playlists)
        self.assertEqual(manifest.load(self.dev), saved)

    def test_explicit_export_repairs_legacy_omission_after_safe_refusal(self):
        first = Playlist('One', [], ['a', 's'], pid='1')
        second = Playlist('Two', [], ['s'], pid='2')
        source = self.src / 'Shared.wav'
        source.rename(self.src / 'offline')
        engine.export_playlists(self._lib(first), [first], self.dev)
        (self.src / 'offline').rename(source)
        engine.export_playlists(self._lib(first, second), [second], self.dev)
        prior = manifest.load(self.dev)
        for row in prior['files'].values():
            row.pop('published_entity', None)
        manifest.save(self.dev, prior)
        self._assert_incomplete_inventory(first, second)
        self._assert_explicit_repair(first, second)

    def test_explicit_export_repairs_legacy_partial_move_after_safe_refusal(self):
        initial = Playlist('Bass', ['crates'], ['a'], pid='2')
        moved = Playlist('Bass', ['sets'], ['a', 'b', 'c'], pid='2')
        engine.export_playlists(self._lib(initial), [initial], self.dev)
        ticks = []
        report = engine.resync_device(self._lib(moved), self.dev,
            on_progress=lambda done, *_: ticks.append(done), should_cancel=lambda: 1 in ticks)
        self.assertTrue(report.cancelled)
        prior = manifest.load(self.dev)
        for row in prior['files'].values():
            row.pop('published_entity', None)
            row.pop('superseded_by', None)
        manifest.save(self.dev, prior)
        self._assert_incomplete_inventory(moved)
        self._assert_explicit_repair(moved)

    def _assert_explicit_repair(self, selected, *others):
        lib = self._lib(selected, *others)
        media = {p: (p.stat().st_ino, p.read_bytes()) for p in self.dev.rglob('*.wav')}
        result = engine.export_playlists(lib, [selected], self.dev)
        self.assertTrue(result.publication_complete)
        self.assertFalse(any(row.errors for row in result.playlists))
        for path, original in media.items():
            self.assertEqual((path.stat().st_ino, path.read_bytes()), original)
        active = self.dev.joinpath('Playlists', *selected.folder_path, selected.name + '.m3u8')
        self.assertEqual(len(active.read_text().splitlines()[1:]), len(selected.keys))
        self.assertNotIn('# MISSING:', active.read_text())
        self.assertNotIn('# CANCELLED:', active.read_text())
        saved = manifest.load(self.dev)
        self.assertFalse(engine.resync_device(lib, self.dev).playlists)
        self.assertEqual(manifest.load(self.dev), saved)

    def test_orphan_late_arrival_before_claim_cannot_be_disposed(self):
        from soundbox import stock_delete
        path, kept = self._orphan_media()
        move = stock_delete._exclusive_move
        replacement = self.dev / 'replacement'
        replacement.write_bytes(b'foreign')
        info = replacement.stat()

        unlink = os.unlink

        def arrive(parent, name, holding, claim, **options):
            if name == path.name:
                replacement.replace(path)
            move(parent, name, holding, claim, **options)

        def arrive_before_unlink(name, *args, **kwargs):
            if name == path.name:
                replacement.replace(path)
            unlink(name, *args, **kwargs)

        with mock.patch.object(stock_delete, '_exclusive_move', arrive), \
                mock.patch.object(os, 'unlink', arrive_before_unlink):
            report = engine.resync_device(self._lib(kept), self.dev)
        self.assertFalse(replacement.exists())
        self.assertTrue(path.exists(), 'Cleanup discarded the late arrival')
        self.assertFalse(report.publication_complete)
        self.assertTrue(os.path.samestat(path.stat(), info))
        self._assert_media_preserved(path, kept)

    def test_disputed_media_claim_never_restores_a_later_occupant(self):
        from soundbox import playlist_retirement

        for rejected in (False, True):
            with self.subTest(rejected=rejected), tempfile.TemporaryDirectory() as area:
                self.dev = Path(area)
                path, kept = self._orphan_media(artwork=rejected)
                claim = self.dev / playlist_retirement.media_claim(path.relative_to(self.dev))
                displaced = self.dev / 'displaced'
                original = path.stat()
                payload = path.read_bytes()
                arrivals = []
                verify = playlist_retirement._verify_bytes

                def exchange_after_admission(row, handle):
                    verify(row, handle)
                    if not arrivals and claim.exists():
                        self.assertTrue(os.path.samestat(original, claim.stat()))
                        claim.rename(displaced)
                        with claim.open('xb') as output:
                            output.write(payload)
                        arrivals.append(claim.stat())
                        if rejected:
                            raise OSError('admission interrupted after the exchange')

                with mock.patch.object(playlist_retirement, '_verify_bytes', exchange_after_admission):
                    result = engine.resync_device(self._lib(kept), self.dev)
                arrival, = arrivals
                self.assertFalse(result.publication_complete)
                self.assertTrue(any(row.errors for row in result.playlists))
                self.assertFalse(path.exists(), 'A disputed claim was moved into the library')
                self.assertTrue(os.path.samestat(arrival, claim.stat()))
                self.assertEqual(claim.read_bytes(), payload)
                self.assertTrue(os.path.samestat(original, displaced.stat()))
                self.assertEqual(displaced.read_bytes(), payload)

    def test_media_claim_exclusive_move_boundaries(self):
        from soundbox import device_staging, playlist_retirement

        for boundary in ('occupied', 'slot_arrival', 'public_arrival', 'after_move', 'unsupported'):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as area:
                self.dev = Path(area)
                path, kept = self._orphan_media()
                claim = self.dev / playlist_retirement.media_claim(path.relative_to(self.dev))
                held = self.dev / 'held'
                original = path.stat()
                payload = path.read_bytes()
                replacement = self.dev / 'replacement'
                replacement.write_bytes(payload)
                arrival = replacement.stat()
                if boundary == 'occupied':
                    replacement.rename(claim)
                rename = device_staging._exclusive_rename_call()
                calls = []

                def intercept(parent, name, holding, destination, flags):
                    if destination != os.fsencode(claim.name):
                        return rename(parent, name, holding, destination, flags)
                    self.assertEqual(flags, 4)
                    self.assertTrue(os.path.samestat(os.fstat(holding), claim.parent.stat()))
                    calls.append(name)
                    if boundary == 'unsupported':
                        raise OSError(errno.ENOTSUP, 'unsupported exclusive rename')
                    if boundary == 'slot_arrival':
                        replacement.rename(claim)
                    elif boundary == 'public_arrival':
                        path.rename(held)
                        replacement.rename(path)
                    code = rename(parent, name, holding, destination, flags)
                    if boundary == 'after_move':
                        self.assertEqual(code, 0)
                        claim.rename(held)
                        replacement.rename(claim)
                    return code

                with mock.patch.object(device_staging, '_exclusive_rename_call', return_value=intercept):
                    result = engine.resync_device(self._lib(kept), self.dev)
                self.assertFalse(result.publication_complete)
                self.assertTrue(any(row.errors for row in result.playlists))
                if boundary != 'occupied':
                    self.assertEqual(calls, [os.fsencode(path.name)])
                if boundary in ('public_arrival', 'after_move'):
                    # The first observation cannot establish which leaf moved.
                    # A disputed arrival is retained, never republished or deleted.
                    self.assertFalse(path.exists())
                    saved = held
                else:
                    saved = path
                self.assertTrue(os.path.samestat(saved.stat(), original))
                self.assertEqual(saved.read_bytes(), payload)
                occupant = replacement if boundary == 'unsupported' else claim
                self.assertTrue(os.path.samestat(occupant.stat(), arrival))
                self.assertEqual(occupant.read_bytes(), payload)

    def test_orphan_cancel_after_playlist_removal_keeps_media_for_retry(self):
        path, kept = self._orphan_media(artwork=True)
        playlist = self.dev / 'Playlists/Removed.m3u8'
        self.assertTrue(playlist.exists())
        before = manifest.manifest_path(self.dev).read_bytes()
        report = engine.resync_device(self._lib(kept), self.dev, should_cancel=lambda: not playlist.exists())
        self.assertTrue(report.cancelled)
        self.assertTrue(path.is_file())
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), before)
        result = engine.resync_device(self._lib(kept), self.dev)
        self.assertFalse(any(row.errors for row in result.playlists))
        self.assertFalse(path.parent.exists())
        self.assertEqual((self.src / 'cover.jpg').read_bytes(), b'generated cover')

    def test_orphan_media_claim_failure_retains_evidence_and_stops_other_removals(self):
        from soundbox import stock_delete
        from soundbox.playlist_retirement import media_claim

        path, kept = self._orphan_media(artwork=True)
        song = path.with_name('A.wav')
        before = manifest.manifest_path(self.dev).read_bytes()
        move = stock_delete._exclusive_move
        moves = []

        def interrupt(parent, name, holding, claim, **options):
            move(parent, name, holding, claim, **options)
            if name in (path.name, song.name):
                moves.append(name)
                raise OSError(errno.EIO, 'lost media claim acknowledgement')

        with mock.patch.object(stock_delete, '_exclusive_move', interrupt):
            result = engine.resync_device(self._lib(kept), self.dev)
        self.assertTrue(result.device_write_interrupted)
        self.assertEqual(len(moves), 1)
        moved = path.with_name(moves[0])
        other = song if moved == path else path
        claim = self.dev / media_claim(moved.relative_to(self.dev))
        self.assertEqual(claim.read_bytes(), (self.src / moved.name).read_bytes())
        self.assertTrue(other.is_file())
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), before)
        self._assert_incomplete_inventory(kept)

    def test_explicit_tree_move_does_not_request_cleanup_on_unchanged_sync(self):
        for marked in (False, True):
            with self.subTest(marked=marked), tempfile.TemporaryDirectory() as area:
                self.dev = Path(area)
                if marked:
                    (self.dev / '.rockbox').mkdir()
                initial = Playlist('Bass', ['crates'], ['a', 'b'], pid='2')
                moved = Playlist('Bass', ['sets'], ['b'], pid='2')
                for item in (initial, moved):
                    result = engine.export_playlists(self._lib(item), [item], self.dev)
                    self.assertTrue(result.publication_complete)
                before = {p: p.read_bytes() for p in self.dev.rglob('*') if p.is_file()}
                result = engine.resync_device(self._lib(moved), self.dev)
                self.assertFalse(any(row.errors for row in result.playlists))
                self.assertEqual({p: p.read_bytes() for p in self.dev.rglob('*') if p.is_file()}, before)
                changed = Playlist('Bass', ['sets'], ['b', 'c'], pid='2')
                result = engine.resync_device(self._lib(changed), self.dev)
                self.assertFalse(any(row.errors for row in result.playlists))
                self.assertEqual(self._m3u8s(), ['Playlists/sets/Bass.m3u8'])
                self.assertEqual(self._music(), ['B', 'C'])

    def test_cancelled_tree_move_retires_only_superseded_paths_on_retry(self):
        from soundbox import sync

        initial = Playlist('Bass', ['crates'], ['a', 'b'], pid='2')
        moved = Playlist('Bass', ['sets'], ['b'], pid='2')
        result = sync.run(self._lib(initial), [initial], self.dev, layout='tree', dry_run=False)
        self.assertTrue(result.publication_complete)
        prune = sync._prune_manifest_owned
        stopped = False

        def cancel(*args, **kwargs):
            nonlocal stopped
            stopped = True
            return prune(*args, **kwargs)

        with mock.patch.object(sync, '_prune_manifest_owned', cancel):
            result = engine.resync_device(self._lib(moved), self.dev, should_cancel=lambda: stopped)
        self.assertTrue(result.cancelled)
        old = self.dev / 'Playlists/crates/Bass.m3u8'
        active = self.dev / 'Playlists/sets/Bass.m3u8'
        song = self.dev / 'Music/Artist/A/A.wav'
        self.assertTrue(old.exists())
        self.assertTrue(song.exists())
        self.assertEqual(manifest.load(self.dev)['files']['/Playlists/crates/Bass.m3u8']['playlists'], [])
        current = active.stat(), active.read_bytes()
        result = engine.resync_device(self._lib(moved), self.dev)
        self.assertFalse([error for row in result.playlists for error in row.errors])
        self.assertFalse(old.exists())
        self.assertFalse(song.exists())
        self.assertTrue(os.path.samestat(active.stat(), current[0]))
        self.assertEqual(active.read_bytes(), current[1])
        self.assertEqual(self._music(), ['B'])

    def test_orphan_cancel_after_membership_publication_retries_without_new_drift(self):
        initial = Playlist('Kept', [], ['a', 'b'], pid='1')
        engine.export_playlists(self._lib(initial), [initial], self.dev)
        kept = Playlist('Kept', [], ['b'], pid='1')
        song = self.dev / 'Music/Artist/A/A.wav'
        from soundbox import sync
        prune = sync._prune_manifest_owned
        stopped = False

        def cancel(*args, **kwargs):
            nonlocal stopped
            stopped = True
            return prune(*args, **kwargs)

        with mock.patch.object(sync, '_prune_manifest_owned', cancel):
            result = engine.resync_device(self._lib(kept), self.dev, should_cancel=lambda: stopped)
        self.assertTrue(result.cancelled)
        self.assertTrue(song.is_file())
        self.assertEqual(manifest.load(self.dev)['files']['/Music/Artist/A/A.wav']['playlists'], [])
        result = engine.resync_device(self._lib(kept), self.dev)
        self.assertFalse(any(row.errors for row in result.playlists))
        self.assertFalse(song.exists())
        self.assertNotIn('/Music/Artist/A/A.wav', manifest.load(self.dev)['files'])

    def _assert_playlist_conflict(self, path, expected):
        before = manifest.manifest_path(self.dev).read_bytes()
        report = engine.resync_device(self._lib(), self.dev)
        self.assertTrue(path.is_file(), 'Cleanup discarded the disputed playlist')
        self.assertEqual(path.read_bytes(), expected)
        self.assertFalse(report.publication_complete)
        self.assertFalse(report.device_write_interrupted)
        self.assertTrue(any('Playlist cleanup stopped' in error
                            for item in report.playlists for error in item.errors))
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), before)
        self.assertEqual(self._music(), ['A'])

    def test_orphan_legacy_playlist_requires_saved_bytes(self):
        path, key = self._export_orphan()
        saved = manifest.load(self.dev)
        saved['files'][key].pop('published_entity')
        manifest.save(self.dev, saved)
        replacement = self.dev / 'replacement'
        payload = b'x' * path.stat().st_size
        replacement.write_bytes(payload)
        replacement.replace(path)
        self._assert_playlist_conflict(path, payload)

    def test_orphan_playlist_same_entity_and_timestamp_require_saved_bytes(self):
        path, key = self._export_orphan()
        info = path.stat()
        payload = b'x' * info.st_size
        with path.open('r+b') as output:
            output.write(payload)
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertEqual(path.stat().st_ino, info.st_ino)
        self.assertEqual(manifest.load(self.dev)['files'][key]['published_entity'],
                         manifest.playlist_entity(path.stat()))
        self._assert_playlist_conflict(path, payload)

    def test_orphan_playlist_substitution_after_stat_is_preserved(self):
        path, _ = self._export_orphan()
        replacement = self.dev / 'replacement'
        replacement.write_bytes(b'foreign')
        stat = os.stat
        swaps = []

        def substitute(name, *args, **kwargs):
            result = stat(name, *args, **kwargs)
            if not swaps and kwargs.get('dir_fd') is not None and name == path.name:
                swaps.append(name)
                replacement.replace(path)
            return result

        with mock.patch.object(os, 'stat', substitute):
            self._assert_playlist_conflict(path, b'foreign')
        self.assertEqual(swaps, [path.name])

    def test_orphan_same_inode_edit_during_claim_preserves_playlist_and_media(self):
        from soundbox import stock_delete
        path, _ = self._export_orphan()
        info = path.stat()
        changed = b'z' * info.st_size
        move = stock_delete._exclusive_move
        edits = []

        def edit(parent, name, holding, claim, **options):
            if name == path.name:
                edits.append(name)
                writer.write(changed)
                os.utime(writer.fileno(), ns=(info.st_atime_ns, info.st_mtime_ns))
            move(parent, name, holding, claim, **options)

        with path.open('r+b', buffering=0) as writer, mock.patch.object(stock_delete, '_exclusive_move', edit):
            self._assert_playlist_conflict(path, changed)
        self.assertEqual(edits, [path.name])
        self.assertEqual(path.stat().st_ino, info.st_ino)

    def test_orphan_claim_digest_eio_never_restores_or_deletes(self):
        from soundbox import stock_delete
        path, _ = self._export_orphan()
        payload = path.read_bytes()
        baseline = manifest.manifest_path(self.dev).read_bytes()
        read = os.pread
        move = stock_delete._exclusive_move
        moves = []
        faults = []

        def claim(*args, **options):
            move(*args, **options)
            moves.append(args[-1])

        def fail(handle, size, offset):
            if moves:
                faults.append(offset)
                raise OSError(errno.EIO, 'claim unavailable')
            return read(handle, size, offset)

        with mock.patch.object(stock_delete, '_exclusive_move', claim), mock.patch.object(os, 'pread', fail):
            result = engine.resync_device(self._lib(), self.dev)
        self.assertTrue(result.device_write_interrupted)
        self.assertEqual(faults, [0])
        retained, = moves
        self.assertFalse(path.exists())
        self.assertEqual((self.dev / '.soundbox' / retained).read_bytes(), payload)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), baseline)
        self.assertEqual(self._music(), ['A'])

    def _interrupt_replacement(self, *siblings):
        from soundbox import device_staging
        playlist = Playlist('Removed', [], ['a'], pid='1')
        selected = [playlist, *siblings]
        engine.export_playlists(self._lib(*selected), selected, self.dev)
        path = self.dev / 'Playlists/Removed.m3u8'
        baseline = manifest.manifest_path(self.dev).read_bytes()
        payload = path.read_bytes()
        rename = device_staging._rename_new
        claims = []

        def lose_ack(parent, source, destination):
            rename(parent, source, destination)
            if source == path.name:
                claims.append(path.with_name(destination))
                raise OSError(errno.EIO, 'lost replacement claim acknowledgement')

        with mock.patch.object(device_staging, '_rename_new', lose_ack):
            result = engine.export_playlists(self._lib(playlist), [playlist], self.dev)
        self.assertTrue(result.device_write_interrupted)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), baseline)
        claim, = claims
        self.assertEqual(claim.read_bytes(), payload)
        self.assertFalse(path.exists())
        return path, claim, payload

    def test_removal_after_interrupted_replacement_keeps_claim_and_media(self):
        path, claim, payload = self._interrupt_replacement()
        self._assert_playlist_conflict(claim, payload)
        self.assertFalse(path.exists())

    def test_removal_preserves_live_legacy_playlist_beside_replacement_claim(self):
        path, claim, payload = self._interrupt_replacement()
        saved = manifest.load(self.dev)
        saved['files']['/' + path.relative_to(self.dev).as_posix()].pop('published_entity')
        manifest.save(self.dev, saved)
        path.write_bytes(payload)
        self._assert_playlist_conflict(claim, payload)
        self.assertEqual(path.read_bytes(), payload)

    def test_removal_rechecks_replacement_claim_after_move(self):
        from soundbox import device_staging, stock_delete
        path, _ = self._export_orphan()
        payload = path.read_bytes()
        claim = path.with_name(device_staging.previous_claim(path.name))
        move = stock_delete._exclusive_move

        def arrive(parent, name, holding, destination, **options):
            move(parent, name, holding, destination, **options)
            if name == path.name:
                claim.write_bytes(b'earlier generation')

        with mock.patch.object(stock_delete, '_exclusive_move', arrive):
            self._assert_playlist_conflict(path, payload)
        self.assertEqual(claim.read_bytes(), b'earlier generation')

    def test_restore_reports_a_substitution_inside_exclusive_rename(self):
        from soundbox import device_staging, playlist_retirement
        path, _ = self._export_orphan()
        payload = path.read_bytes()
        original = path.stat()
        held = self.dev / 'displaced'
        claim = self.dev / playlist_retirement.retirement_claim(path.relative_to(self.dev))
        previous = path.with_name(device_staging.previous_claim(path.name))
        before = manifest.manifest_path(self.dev).read_bytes()
        rename = device_staging._exclusive_rename_call()
        arrivals = []

        def intercept(parent, name, holding, destination, flags):
            if name == os.fsencode(claim.name):
                self.assertEqual(destination, os.fsencode(path.name))
                self.assertTrue(os.path.samestat(original, claim.stat()))
                claim.rename(held)
                with claim.open('xb') as output:
                    output.write(payload)
                arrivals.append(claim.stat())
            code = rename(parent, name, holding, destination, flags)
            if destination == os.fsencode(claim.name):
                self.assertEqual(code, 0)
                with previous.open('xb') as output:
                    output.write(b'earlier generation')
            return code

        with mock.patch.object(device_staging, '_exclusive_rename_call', return_value=intercept):
            result = engine.resync_device(self._lib(), self.dev)
        arrival, = arrivals
        self.assertFalse(result.publication_complete)
        self.assertTrue(os.path.samestat(original, held.stat()))
        self.assertEqual(held.read_bytes(), payload)
        self.assertTrue(os.path.samestat(arrival, path.stat()))
        self.assertEqual(path.read_bytes(), payload)
        self.assertEqual(previous.read_bytes(), b'earlier generation')
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), before)
        self.assertTrue(any('changed during restoration' in message
                            for row in result.playlists for message in row.errors))

    def test_replacement_claim_lookup_eio_stops_removal(self):
        self._assert_claim_lookup_eio(self._interrupt_replacement(), self._lib())

    def test_retirement_claim_lookup_eio_stops_returning_playlist(self):
        playlist = Playlist('Removed', [], ['a', 'b'], pid='1')
        self._assert_claim_lookup_eio(self._interrupt_removal(), self._lib(playlist))

    def _assert_claim_lookup_eio(self, interrupted, library):
        path, claim, payload = interrupted
        baseline = manifest.manifest_path(self.dev).read_bytes()
        stat = os.stat
        faults = []

        def fail(name, *args, **kwargs):
            if name == claim.name and kwargs.get('dir_fd') is not None:
                faults.append(name)
                raise OSError(errno.EIO, 'unreadable claim')
            return stat(name, *args, **kwargs)

        with mock.patch.object(os, 'stat', fail):
            result = engine.resync_device(library, self.dev)
        self.assertEqual(faults, [claim.name])
        self.assertTrue(result.device_write_interrupted)
        self.assertFalse(path.exists())
        self.assertEqual(claim.read_bytes(), payload)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), baseline)
        self.assertEqual(self._music(), ['A'])

    def _interrupt_removal(self):
        from soundbox import stock_delete
        path, _ = self._export_orphan()
        payload = path.read_bytes()
        baseline = manifest.manifest_path(self.dev).read_bytes()
        move = stock_delete._exclusive_move

        def lose_ack(*args, **options):
            move(*args, **options)
            raise OSError(errno.EIO, 'lost claim acknowledgement')

        with mock.patch.object(stock_delete, '_exclusive_move', lose_ack):
            report = engine.resync_device(self._lib(), self.dev)
        self.assertTrue(report.device_write_interrupted)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), baseline)
        claim, = (self.dev / '.soundbox').glob('playlist-retire-*.m3u8')
        self.assertFalse(path.exists())
        self.assertEqual(claim.read_bytes(), payload)
        return path, claim, payload

    def test_orphan_playlist_lost_claim_ack_keeps_evidence_on_retry(self):
        _, claim, payload = self._interrupt_removal()
        self._assert_playlist_conflict(claim, payload)

    def _assert_return_blocked(self, interrupted, *, explicit, keys, name='Removed'):
        path, claim, payload = interrupted
        baseline = manifest.manifest_path(self.dev).read_bytes()
        playlist = Playlist(name, [], keys, pid='1')
        lib = self._lib(playlist)
        result = (engine.export_playlists(lib, [playlist], self.dev)
                  if explicit else engine.resync_device(lib, self.dev))
        self.assertFalse(result.publication_complete)
        self.assertFalse(result.device_write_interrupted)
        self.assertTrue(any(claim.name in error for item in result.playlists for error in item.errors))
        self.assertFalse(path.exists())
        self.assertEqual(claim.read_bytes(), payload)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), baseline)
        self.assertEqual(self._music(), ['A'])

    def test_explicit_export_after_interrupted_removal_keeps_claim(self):
        self._assert_return_blocked(self._interrupt_removal(), explicit=True, keys=['a', 'b'])

    def test_changed_resync_after_interrupted_removal_keeps_claim(self):
        self._assert_return_blocked(self._interrupt_removal(), explicit=False, keys=['a', 'b'])

    def _interrupt_disposal(self, *siblings, media=False, legacy=False):
        removed = Playlist('Removed', [], ['a'], pid='1')
        selected = [removed, *siblings]
        engine.export_playlists(self._lib(*selected), selected, self.dev)
        path = self.dev / 'Playlists/Removed.m3u8'
        original = path.read_bytes()
        if legacy:
            saved = manifest.load(self.dev)
            saved['files']['/Playlists/Removed.m3u8'].pop('published_entity')
            manifest.save(self.dev, saved)
        before = manifest.manifest_path(self.dev).read_bytes()
        from soundbox.playlist_retirement import media_claim
        song, = (self.dev / 'Music/Artist/A').glob('*.wav')
        claim = media_claim(song.relative_to(self.dev))
        unlink = os.unlink
        attempts = []

        def lose_ack(name, *args, **kwargs):
            unlink(name, *args, **kwargs)
            selected_leaf = name == claim.name if media else str(name).startswith('playlist-retire-')
            if selected_leaf:
                attempts.append(name)
                raise OSError(errno.EIO, 'lost disposal acknowledgement')

        with mock.patch.object(os, 'unlink', lose_ack):
            result = engine.resync_device(self._lib(*siblings), self.dev)
        self.assertEqual(len(attempts), 1)
        self.assertTrue(result.device_write_interrupted)
        self.assertFalse(path.exists())
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), before)
        return removed, path, original

    def _assert_incomplete_inventory(self, *wanted, **options):
        before = {path: path.read_bytes() for path in self.dev.rglob('*') if path.is_file()}
        result = engine.resync_device(self._lib(*wanted), self.dev, **options)
        self.assertFalse(result.publication_complete)
        self.assertFalse(result.device_write_interrupted)
        self.assertTrue(any(row.errors for row in result.playlists))
        self.assertEqual({path: path.read_bytes() for path in self.dev.rglob('*') if path.is_file()}, before)

    def test_unchanged_return_after_playlist_disposal_cannot_skip_missing_output(self):
        removed, _, _ = self._interrupt_disposal()
        self._assert_incomplete_inventory(removed)

    def test_missing_return_stops_changed_sibling_before_copy(self):
        removed, _, _ = self._interrupt_disposal(Playlist('Sibling', [], ['b'], pid='2'))
        self._assert_incomplete_inventory(Playlist('Sibling', [], ['b', 's'], pid='2'), removed)

    def test_changed_return_after_media_disposal_cannot_reuse_stale_inventory(self):
        removed, _, _ = self._interrupt_disposal(media=True)
        removed.keys.append('b')
        self._assert_incomplete_inventory(removed)

    def test_recreated_playlist_after_media_disposal_is_not_the_original(self):
        removed, path, original = self._interrupt_disposal(media=True)
        path.write_bytes(original)
        self._assert_incomplete_inventory(removed)

    def test_legacy_playlist_alone_cannot_prove_missing_media(self):
        removed, path, original = self._interrupt_disposal(media=True, legacy=True)
        path.write_bytes(original)
        self._assert_incomplete_inventory(removed)

    def test_changed_legacy_playlist_cannot_reuse_missing_audio(self):
        removed, path, original = self._interrupt_disposal(media=True, legacy=True)
        path.write_bytes(original)
        removed.keys.append('b')
        self._assert_incomplete_inventory(removed)

    def test_linked_playlist_cannot_pass_unchanged_sync(self):
        path, _ = self._export_orphan()
        os.link(path, self.dev / 'other.m3u8')
        self._assert_incomplete_inventory(Playlist('Removed', [], ['a'], pid='1'))

    def test_surviving_sibling_cannot_adopt_missing_orphan_audio(self):
        sibling = Playlist('Sibling', [], ['b'], pid='2')
        self._interrupt_disposal(sibling, media=True)
        sibling.keys.append('a')
        self._assert_incomplete_inventory(sibling)

    def test_surviving_sibling_cannot_adopt_same_size_foreign_audio(self):
        sibling = Playlist('Sibling', [], ['b'], pid='2')
        self._interrupt_disposal(sibling, media=True)
        song = self.dev / 'Music/Artist/A/A.wav'
        song.write_bytes(b'x' * (self.src / 'A.wav').stat().st_size)
        sibling.keys.append('a')
        self._assert_incomplete_inventory(sibling)

    def test_legacy_membership_cannot_exempt_new_sibling_from_digest_check(self):
        sibling = Playlist('Sibling', [], ['b'], pid='2')
        removed, path, original = self._interrupt_disposal(sibling, media=True, legacy=True)
        path.write_bytes(original)
        song = self.dev / 'Music/Artist/A/A.wav'
        song.write_bytes(b'x' * (self.src / 'A.wav').stat().st_size)
        before = {leaf: leaf.read_bytes() for leaf in self.dev.rglob('*') if leaf.is_file()}
        with mock.patch.object(os, 'pread', side_effect=AssertionError('unexpected payload read')):
            report = engine.resync_device(self._lib(removed, sibling), self.dev)
        self.assertFalse(any(row.errors for row in report.playlists))
        self.assertEqual({leaf: leaf.read_bytes() for leaf in self.dev.rglob('*') if leaf.is_file()}, before)
        issues = engine.verify_export(self.dev, deep=True)['managed_issues']
        self.assertIn('checksum mismatch: /Music/Artist/A/A.wav', issues)
        sibling.keys.append('a')
        self._assert_incomplete_inventory(removed, sibling)

    def test_healthy_legacy_noop_does_not_rehash_audio_or_promote_identity(self):
        _, key = self._export_orphan()
        saved = manifest.load(self.dev)
        saved['files'][key].pop('published_entity')
        manifest.save(self.dev, saved)
        before = manifest.manifest_path(self.dev).read_bytes()
        with mock.patch.object(os, 'pread', side_effect=AssertionError('unexpected payload read')):
            result = engine.resync_device(self._lib(Playlist('Removed', [], ['a'], pid='1')), self.dev)
        self.assertFalse(any(row.errors for row in result.playlists))
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), before)

    def test_bound_playlist_cannot_reuse_track_without_saved_digest(self):
        self._export_orphan()
        saved = manifest.load(self.dev)
        saved['files']['/Music/Artist/A/A.wav'].pop('sha256')
        manifest.save(self.dev, saved)
        self._assert_incomplete_inventory(Playlist('Removed', [], ['a', 'b'], pid='1'))

    def test_bound_playlist_refuses_nonhex_track_digest(self):
        self._export_orphan()
        saved = manifest.load(self.dev)
        saved['files']['/Music/Artist/A/A.wav']['sha256'] = 'z' * 64
        manifest.save(self.dev, saved)
        self._assert_incomplete_inventory(Playlist('Removed', [], ['a', 'b'], pid='1'))

    def test_transfer_requires_orphan_digest(self):
        sibling = Playlist('Sibling', [], ['b'], pid='2')
        self._interrupt_disposal(sibling)
        saved = manifest.load(self.dev)
        saved['files']['/Music/Artist/A/A.wav'].pop('sha256')
        manifest.save(self.dev, saved)
        sibling.keys.append('a')
        self._assert_incomplete_inventory(sibling)

    def test_transfer_read_fault_preserves_orphan_and_allows_verified_retry(self):
        sibling = Playlist('Sibling', [], ['b'], pid='2')
        self._interrupt_disposal(sibling)
        sibling.keys.append('a')
        song = self.dev / 'Music/Artist/A/A.wav'
        original = song.stat().st_ino, song.read_bytes()
        before = manifest.manifest_path(self.dev).read_bytes()
        read = os.pread
        faults = []

        def offline(fd, count, offset):
            if os.fstat(fd).st_ino == original[0]:
                faults.append(offset)
                raise OSError(errno.EIO, 'orphan read failed')
            return read(fd, count, offset)

        with mock.patch.object(os, 'pread', offline):
            result = engine.resync_device(self._lib(sibling), self.dev)
        self.assertEqual(faults, [0])
        self.assertTrue(result.device_write_interrupted)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), before)
        result = engine.resync_device(self._lib(sibling), self.dev)
        self.assertTrue(result.publication_complete, result.playlists)
        self.assertEqual((song.stat().st_ino, song.read_bytes()), original)
        self.assertIn('A.wav', (self.dev / 'Playlists/Sibling.m3u8').read_text())

    def test_healthy_playlist_keeps_managed_audio_unprobed(self):
        path, _ = self._export_orphan()
        original = os.stat

        def observe(name, *args, **kwargs):
            if kwargs.get('dir_fd') is not None:
                self.assertNotEqual(name, 'A.wav')
            return original(name, *args, **kwargs)

        with mock.patch.object(os, 'stat', observe), mock.patch.object(os, 'pread', side_effect=AssertionError):
            result = engine.resync_device(self._lib(Playlist('Removed', [], ['a'], pid='1')), self.dev)
        self.assertFalse(any(row.errors for row in result.playlists))
        self.assertTrue(path.is_file())

    def test_restored_membership_cannot_adopt_missing_orphan_audio(self):
        initial = Playlist('Kept', [], ['a', 'b'], pid='1')
        engine.export_playlists(self._lib(initial), [initial], self.dev)
        from soundbox.playlist_retirement import media_claim
        claim = media_claim(Path('Music/Artist/A/A.wav'))
        unlink = os.unlink

        def lose_ack(name, *args, **kwargs):
            unlink(name, *args, **kwargs)
            if name == claim.name:
                raise OSError(errno.EIO, 'lost media disposal acknowledgement')

        with mock.patch.object(os, 'unlink', lose_ack):
            report = engine.resync_device(self._lib(Playlist('Kept', [], ['b'], pid='1')), self.dev)
        self.assertTrue(report.device_write_interrupted)
        self.assertFalse((self.dev / 'Music/Artist/A/A.wav').exists())
        self.assertEqual(manifest.load(self.dev)['files']['/Music/Artist/A/A.wav']['playlists'], [])
        self._assert_incomplete_inventory(initial)

    def test_surviving_sibling_checks_orphan_artwork_with_and_without_source(self):
        self._interrupted_cover_transfer(replaced=False)

    def test_surviving_sibling_refuses_same_size_foreign_cover(self):
        self._interrupted_cover_transfer(replaced=True)

    def _interrupted_cover_transfer(self, *, replaced):
        removed = Playlist('Removed', [], ['a'], pid='1')
        sibling = Playlist('Sibling', [], ['b'], pid='2')
        cover = self.src / 'cover.jpg'
        cover.write_bytes(b'generated cover')
        art = mock.Mock()
        art.image_path.side_effect = lambda key: cover if key == 'a' else None
        engine.export_playlists(self._lib(removed, sibling), [removed, sibling], self.dev, art_cache=art)
        # Model an existing manifest whose cover is retired before the audio.
        import json
        saved = manifest.load(self.dev)
        rows = saved['files']
        from soundbox.playlist_retirement import media_claim
        cover_key = '/Music/Artist/A/cover.jpg'
        claim = media_claim(Path(cover_key.lstrip('/')))
        saved['files'] = {cover_key: rows.pop(cover_key), **rows}
        manifest.manifest_path(self.dev).write_bytes(json.dumps(saved).encode())
        unlink = os.unlink

        def lose_ack(name, *args, **kwargs):
            unlink(name, *args, **kwargs)
            if name == claim.name:
                raise OSError(errno.EIO, 'lost artwork disposal acknowledgement')

        with mock.patch.object(os, 'unlink', lose_ack):
            report = engine.resync_device(self._lib(sibling), self.dev, art_cache=art)
        self.assertTrue(report.device_write_interrupted)
        directory = self.dev / 'Music/Artist/A'
        self.assertFalse((directory / 'cover.jpg').exists())
        self.assertTrue((directory / 'A.wav').exists())
        if replaced:
            (directory / 'cover.jpg').write_bytes(b'x' * cover.stat().st_size)
        sibling.keys.append('a')
        self._assert_incomplete_inventory(sibling, art_cache=art)
        self._assert_incomplete_inventory(sibling)

    def test_continued_removal_after_playlist_disposal_can_finish(self):
        self._interrupt_disposal()
        result = engine.resync_device(self._lib(), self.dev)
        self.assertFalse(any(row.errors for row in result.playlists))
        self.assertEqual(self._music(), [])
        self.assertEqual(manifest.load(self.dev)['files'], {})

    def test_unchanged_playlist_metadata_eio_interrupts_before_writes(self):
        path, _ = self._export_orphan()
        before = manifest.manifest_path(self.dev).read_bytes()
        original = os.stat
        faults = []

        def offline(name, *args, **kwargs):
            if name == path.name and kwargs.get('dir_fd') is not None:
                faults.append(name)
                raise OSError(errno.EIO, 'offline')
            return original(name, *args, **kwargs)

        with mock.patch.object(os, 'stat', offline):
            result = engine.resync_device(self._lib(Playlist('Removed', [], ['a'], pid='1')), self.dev)
        self.assertEqual(faults, [path.name])
        self.assertTrue(result.device_write_interrupted)
        self.assertFalse(result.publication_complete)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), before)

    def test_unchanged_resync_reports_interrupted_removal(self):
        self._assert_return_blocked(self._interrupt_removal(), explicit=False, keys=['a'])

    def test_unchanged_resync_reports_interrupted_replacement(self):
        self._assert_return_blocked(self._interrupt_replacement(), explicit=False, keys=['a'])

    def test_unchanged_resync_replacement_claim_eio(self):
        playlist = Playlist('Removed', [], ['a'], pid='1')
        self._assert_claim_lookup_eio(self._interrupt_replacement(), self._lib(playlist))

    def test_case_only_rename_preserves_original_replacement_claim(self):
        self._assert_return_blocked(self._interrupt_replacement(), explicit=True, keys=['a'], name='REMOVED')
        self.assertEqual(self._m3u8s(), [])

    def test_displaced_claim_stops_two_changed_playlists_before_first_install(self):
        sibling = Playlist('Sibling', [], ['b'], pid='2')
        path, claim, payload = self._interrupt_replacement(sibling)
        baseline = manifest.manifest_path(self.dev).read_bytes()
        other = self.dev / 'Playlists/Sibling.m3u8'
        original = other.read_bytes()
        changed = Playlist('Sibling', [], ['b', 's'], pid='2')
        renamed = Playlist('REMOVED', [], ['a'], pid='1')
        result = engine.export_playlists(self._lib(changed, renamed), [changed, renamed], self.dev)
        self.assertFalse(result.publication_complete)
        self.assertTrue(any(claim.name in error for item in result.playlists for error in item.errors))
        self.assertEqual(other.read_bytes(), original)
        self.assertFalse(path.exists())
        self.assertEqual(claim.read_bytes(), payload)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), baseline)
        self.assertEqual(self._music(), ['A', 'B'])

        exact = Playlist('Removed', [], ['a'], pid='1')
        retry = engine.export_playlists(self._lib(changed, exact), [changed, exact], self.dev)
        self.assertTrue(retry.publication_complete, retry.playlists)
        self.assertFalse(claim.exists())
        self.assertEqual(path.read_bytes(), payload)
        self.assertNotEqual(other.read_bytes(), original)

    def test_removed_playlist_claim_stops_changed_sibling_before_copy(self):
        sibling = Playlist('Sibling', [], ['b'], pid='2')
        path, claim, payload = self._interrupt_replacement(sibling)
        baseline = manifest.manifest_path(self.dev).read_bytes()
        other = self.dev / 'Playlists/Sibling.m3u8'
        original = other.read_bytes()
        changed = Playlist('Sibling', [], ['b', 's'], pid='2')
        result = engine.resync_device(self._lib(changed), self.dev)
        self.assertFalse(result.publication_complete)
        self.assertTrue(any(claim.name in error for item in result.playlists for error in item.errors))
        self.assertEqual(other.read_bytes(), original)
        self.assertFalse(path.exists())
        self.assertEqual(claim.read_bytes(), payload)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), baseline)
        self.assertEqual(self._music(), ['A', 'B'])

    def test_retirement_claim_arriving_during_export_prevents_install(self):
        path, claim, payload = self._interrupt_removal()
        baseline = manifest.manifest_path(self.dev).read_bytes()
        claim.rename(path)
        playlist = Playlist('Removed', [], ['a'], pid='1')

        def arrive(*args):
            if path.exists() and not claim.exists():
                path.rename(claim)

        result = engine.export_playlists(self._lib(playlist), [playlist], self.dev, on_progress=arrive)
        self.assertFalse(result.publication_complete)
        self.assertTrue(any(claim.name in error for item in result.playlists for error in item.errors))
        self.assertFalse(path.exists())
        self.assertEqual(claim.read_bytes(), payload)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), baseline)
        self.assertEqual(self._music(), ['A'])

    def test_orphan_playlist_stat_eio_stops_before_next_unlink_and_manifest_save(self):
        selected = [Playlist('First', [], ['a'], pid='1'), Playlist('Second', [], ['b'], pid='2')]
        engine.export_playlists(self._lib(*selected), selected, self.dev, dry_run=False)
        baseline = manifest.manifest_path(self.dev).read_bytes()
        playlists = self._m3u8s()
        self.assertEqual(len(playlists), 2)
        live_names = {Path(path).name for path in playlists}
        original = os.stat
        attempts = []

        def observe(name, *args, **kwargs):
            if kwargs.get('dir_fd') is not None and name in live_names:
                attempts.append(name)
                raise OSError(errno.EIO, 'playlist unavailable')
            return original(name, *args, **kwargs)

        with mock.patch.object(os, 'stat', observe):
            report = engine.resync_device(self._lib(), self.dev)
        self.assertEqual(len(attempts), 1)
        self.assertTrue(report.device_write_interrupted)
        self.assertFalse(report.publication_complete)
        self.assertEqual(self._m3u8s(), playlists)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(), baseline)

    def test_rename_move_add_remove_and_shared_safety(self):
        P1 = Playlist(name="SONNY.AIF", folder_path=[], keys=["a", "s"], pid="1")
        P2 = Playlist(name="Bass", folder_path=["crates"], keys=["b", "s"], pid="2")
        engine.export_playlists(self._lib(P1, P2), [P1, P2], self.dev, dry_run=False)
        self.assertEqual(self._music(), ["A", "B", "Shared"])  # shared deduped

        # rekordbox: P1 renamed+moved, P2 swaps shared->c
        P1b = Playlist(name="SONNY.AIF v7", folder_path=["sets"], keys=["a", "s"], pid="1")
        P2b = Playlist(name="Bass", folder_path=["crates"], keys=["b", "c"], pid="2")
        lib2 = self._lib(P1b, P2b)

        dr = engine.device_drift(lib2, self.dev)
        self.assertEqual([k for k, *_ in dr.renamed], ["1"])
        self.assertEqual([k for k, *_ in dr.moved], ["1"])
        self.assertEqual([k for k, *_ in dr.changed], ["2"])

        engine.resync_device(lib2, self.dev)
        self.assertEqual(self._m3u8s(),
                         ["Playlists/Bass.m3u8", "Playlists/SONNY.AIF v7.m3u8",
                          "Playlists/crates/Bass.m3u8", "Playlists/sets/SONNY.AIF v7.m3u8"])
        self.assertEqual(self._music(), ["A", "B", "C", "Shared"])  # shared kept (P1 still uses it)

    def test_only_drifted_playlist_is_reexported(self):
        # Two synced playlists; change ONE track in ONE of them. Resync must touch
        # only the drifted playlist (its report entry present, the other absent).
        P1 = Playlist(name="One", folder_path=[], keys=["a"], pid="1")
        P2 = Playlist(name="Two", folder_path=[], keys=["b"], pid="2")
        engine.export_playlists(self._lib(P1, P2), [P1, P2], self.dev, dry_run=False)

        P2b = Playlist(name="Two", folder_path=[], keys=["b", "c"], pid="2")  # +c
        lib2 = self._lib(P1, P2b)
        rep = engine.resync_device(lib2, self.dev)
        names = [pr.name for pr in rep.playlists]
        self.assertEqual(names, ["Two"])                     # only the drifted one ran
        self.assertEqual(self._music(), ["A", "B", "C"])     # c copied in
        self.assertEqual(self._m3u8s(), ["Playlists/One.m3u8", "Playlists/Two.m3u8"])

    def test_pure_add_does_not_prune(self):
        # Adding a track (no removals anywhere) must NOT prune — _dropped_tracks False.
        from soundbox import manifest, sync
        P1 = Playlist(name="A", folder_path=[], keys=["a"], pid="1")
        engine.export_playlists(self._lib(P1), [P1], self.dev, dry_run=False)
        m = manifest.load(self.dev)
        by_key = {manifest.playlist_key(p): p
                  for p in self._lib(Playlist(name="A", folder_path=[], keys=["a", "b"], pid="1")).playlists}
        drift = manifest.diff(m, self._lib(Playlist(name="A", folder_path=[], keys=["a", "b"], pid="1")))
        self.assertFalse(sync._dropped_tracks(m.get("playlists", {}), by_key, drift.changed))

    def test_custom_playlist_not_deleted_as_removed(self):
        # A custom SoundBox playlist (pid="" -> key "cust:<name>") is NOT in
        # lib.playlists. Without passing it as `extra`, drift would flag it 'removed'
        # and resync would delete it. It must survive (and update) when passed in.
        rb = Playlist(name="RB", folder_path=[], keys=["a"], pid="1")
        cust = Playlist(name="My Mix", folder_path=[], keys=["b", "s"], pid="")
        engine.export_playlists(self._lib(rb), [rb, cust], self.dev, dry_run=False)
        self.assertIn("cust:My Mix", manifest.load(self.dev)["playlists"])

        lib2 = self._lib(rb)  # rekordbox unchanged; custom lives only in the app
        # Without extra: custom looks removed (the bug).
        self.assertEqual([k for k, *_ in engine.device_drift(lib2, self.dev).removed],
                         ["cust:My Mix"])
        # With extra: no drift, nothing removed.
        self.assertFalse(engine.device_drift(lib2, self.dev, [cust]).any())

        engine.resync_device(lib2, self.dev, extra=[cust])
        self.assertEqual(self._m3u8s(), ["Playlists/My Mix.m3u8", "Playlists/RB.m3u8"])
        self.assertEqual(self._music(), ["A", "B", "Shared"])  # custom's tracks kept
        self.assertIn("cust:My Mix", manifest.load(self.dev)["playlists"])  # still tracked

    def test_delete_playlist_prunes_its_orphans_only(self):
        P1 = Playlist(name="A", folder_path=[], keys=["a", "s"], pid="1")
        P2 = Playlist(name="B", folder_path=[], keys=["b", "c"], pid="2")
        engine.export_playlists(self._lib(P1, P2), [P1, P2], self.dev, dry_run=False)

        lib2 = self._lib(P1)  # P2 deleted in rekordbox
        dr = engine.device_drift(lib2, self.dev)
        self.assertEqual([k for k, *_ in dr.removed], ["2"])

        engine.resync_device(lib2, self.dev)
        self.assertEqual(self._m3u8s(), ["Playlists/A.m3u8"])
        self.assertEqual(self._music(), ["A", "Shared"])   # b, c pruned; a, shared kept
        self.assertEqual(list(manifest.load(self.dev)["playlists"]), ["1"])  # key 2 forgotten

    def test_soundbox_delete_drifts_and_syncs_both_ways(self):
        # Two planes of data (Sonny, 2026-07-02): rekordbox is king, but a
        # SoundBox delete vetoes a track — an already-exported playlist must go
        # "out of date", Sync prunes the file, restore re-drifts and re-adds it.
        P = Playlist(name="SET", folder_path=[], keys=["a", "b"], pid="1")
        lib = self._lib(P)
        engine.export_playlists(lib, [P], self.dev)
        self.assertFalse(engine.device_drift(lib, self.dev).any())

        lib.hidden_ids = {"b"}  # user deletes b from SoundBox
        dr = engine.device_drift(lib, self.dev)
        self.assertEqual([k for k, _ in dr.changed], ["1"])
        engine.resync_device(lib, self.dev)
        self.assertFalse((self.dev / "Music/Artist/B").exists())  # pruned
        text = (self.dev / "Playlists/SET.m3u8").read_text()
        self.assertNotIn("B.wav", text)
        self.assertFalse(engine.device_drift(lib, self.dev).any())

        lib.hidden_ids = set()  # user restores it
        dr = engine.device_drift(lib, self.dev)
        self.assertEqual([k for k, _ in dr.changed], ["1"])
        engine.resync_device(lib, self.dev)
        self.assertTrue((self.dev / "Music/Artist/B").is_dir())   # re-copied
        self.assertIn("B.wav", (self.dev / "Playlists/SET.m3u8").read_text())
        self.assertFalse(engine.device_drift(lib, self.dev).any())


    def test_playlist_removal_drifts_and_syncs(self):
        # Remove-from-playlist (veto keyed by pid) must behave like the delete
        # plane: drift → Sync rewrites m3u8 + prunes ONLY if orphaned. A track
        # still wanted by another playlist is never pruned.
        P1 = Playlist(name="ONE", folder_path=[], keys=["a", "s"], pid="1")
        P2 = Playlist(name="TWO", folder_path=[], keys=["s"], pid="2")
        lib = self._lib(P1, P2)
        engine.export_playlists(lib, [P1, P2], self.dev)

        lib.removed_by_playlist = {"1": {"s"}}   # remove shared from ONE only
        dr = engine.device_drift(lib, self.dev)
        self.assertEqual([k for k, _ in dr.changed], ["1"])
        engine.resync_device(lib, self.dev)
        self.assertNotIn("Shared.wav", (self.dev / "Playlists/ONE.m3u8").read_text())
        self.assertIn("Shared.wav", (self.dev / "Playlists/TWO.m3u8").read_text())
        self.assertTrue((self.dev / "Music/Artist/Shared").is_dir())  # TWO still wants it
        self.assertFalse(engine.device_drift(lib, self.dev).any())


if __name__ == "__main__":
    unittest.main()

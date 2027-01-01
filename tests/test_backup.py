"""Full-backup export/restore: zip roundtrip, folder + library.json inputs,
preserving existing history, invalid input."""

import json
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from soundbox import backup, state_records, state_repository


def _make_data_dir(root: Path) -> Path:
    d = root / "appdata"
    (d / "backups").mkdir(parents=True)
    (d / "art").mkdir()
    (d / "library.json").write_text(json.dumps(
        {"custom": {"MIX": ["1"]}, "artist_overrides": {"1": "WODD"},
         "title_overrides": {}, "hidden_tracks": [], "settings": {}}))
    (d / "backups" / "library-20260701-000000.json").write_text("{}")
    (d / "art" / "index.json").write_text("{}")
    (d / "art" / "1.jpg").write_bytes(b"\xff\xd8fakejpeg")
    (d / "art" / "defaults").mkdir()
    (d / "art" / "defaults" / "index.json").write_text(
        '{"schema": 1, "seed": "abc", "photos": {}}')
    (d / "art" / "defaults" / "pool.jpg").write_bytes(b"\xff\xd8default")
    return d


class BackupRoundtrip(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory(prefix="bk_")
        self.addCleanup(area.cleanup)
        self.tmp = Path(area.name)
        self.data = _make_data_dir(self.tmp)

    def test_export_lookup_errors_preserve_existing_archive(self):
        import errno
        import os
        from functools import partial

        dest = self.tmp / 'previous.zip'
        backup.export_backup(self.data, dest)
        original = dest.read_bytes()
        inode = dest.stat().st_ino
        missing = self.tmp / 'missing'
        missing.mkdir()
        with self.assertRaisesRegex(ValueError, 'No valid library.json'):
            backup.export_backup(missing, dest)
        self.assertEqual(dest.read_bytes(), original)

        def lookup(call, path, *args, **kwargs):
            if armed and not failed and isinstance(path, Path) and path.name == item:
                if (path.parent == self.data) == source:
                    failed.append(path)
                    raise OSError(errno.EIO, 'lookup failed')
            return call(path, *args, **kwargs)

        def arm(*args, **kwargs):
            nonlocal armed
            result = original_method(*args, **kwargs)
            armed = True
            return result

        for source in (True, False):
            owner, method = (backup, '_validate_bundle') if source else (zipfile.ZipFile, 'writestr')
            # Arm after validation for source capture, or after README for compression.
            original_method = getattr(owner, method)
            for item in ('library.json', 'art', 'backups'):
                armed, failed = False, []
                with (self.subTest(source=source, item=item),
                      patch.object(owner, method, arm),
                      patch('os.stat', partial(lookup, os.stat)),
                      patch('os.lstat', partial(lookup, os.lstat))):
                    with self.assertRaises(OSError) as error:
                        backup.export_backup(self.data, dest)
                    self.assertTrue(failed)
                    self.assertEqual(error.exception.errno, errno.EIO)
                    self.assertEqual(dest.read_bytes(), original)
                    self.assertEqual(dest.stat().st_ino, inode)

    def test_finished_archive_limits_include_readme_and_keep_previous_backup(self):
        reference = self.tmp / 'reference.zip'
        backup.export_backup(self.data, reference)
        with zipfile.ZipFile(reference) as archive:
            sizes = [item.file_size for item in archive.infolist()]
            self.assertEqual(archive.getinfo('README.txt').file_size, max(sizes))
        limits = {'_MAX_FILES': len(sizes), '_MAX_BYTES': sum(sizes), '_MAX_FILE_BYTES': max(sizes)}
        for key, size in limits.items():
            for offset in (1, 0, -1):
                folder = self.tmp / f'{key}-{offset}'
                folder.mkdir()
                dest = folder / 'manual.zip'
                dest.write_bytes(b'prior archive')
                before = dest.stat()
                with self.subTest(key=key, offset=offset), patch.object(backup, key, size + offset):
                    if offset < 0:
                        with self.assertRaisesRegex(ValueError, 'archive exceeds'):
                            backup.export_backup(self.data, dest)
                        self.assertEqual(list(folder.iterdir()), [dest])
                        self.assertEqual(dest.read_bytes(), b'prior archive')
                        self.assertEqual(dest.stat().st_ino, before.st_ino)
                        self.assertEqual(dest.stat().st_mtime_ns, before.st_mtime_ns)
                    else:
                        backup.export_backup(self.data, dest)
                        backup.restore_backup(folder / 'clean', dest)
                        self.assertEqual(state_repository.read_state(folder / 'clean/library.json'),
                                         state_repository.read_state(self.data / 'library.json'))

    def test_restore_checks_next_save_capacity_and_preserves_legacy_export(self):
        row = {'title': 'Été "東京"'}
        pending = [{'id': 'first'}, {'id': 'second'}]
        records = {'pending_prep_edits': pending,
                   'source_truth_alias_targets': {str(i): row for i in range(7)},
                   'source_truth_artist_origins': {'🎵': row}}
        large = {'settings': records, 'choice': 'A'}
        compact = {'settings': {}, 'choice': 'A', 'custom': {'List': [str(i) for i in range(75)]}}
        # Empty record namespaces stay inline at the exact logical byte limit.
        empty = {'choice': 'A', 'settings': {key: [] if kind == 'list' else {}
                                            for key, kind in state_records.NAMESPACES.items()}}
        calibration = self.tmp / 'calibrate/library.json'
        state_repository.StateRepository(calibration).save(large)
        physical = calibration.stat().st_size
        self.assertGreater(physical, len(state_records.encode(large)))
        cases = ((large, state_records, 'MAX_RECORDS', 10),
                 (large, state_repository, '_MAX_STATE_BYTES', physical),
                 (compact, state_repository, '_MAX_STATE_BYTES', len(state_records.encode(compact))),
                 (empty, state_repository, '_MAX_STATE_BYTES', len(state_records.encode(empty))))
        for index, (data, module, key, limit) in enumerate(cases):
            source = self.tmp / f'legacy-{index}'
            source.mkdir()
            raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
            (source / 'library.json').write_bytes(raw)
            for offset in (1, 0, -1):
                target = self.tmp / f'restore-{index}-{offset}'
                current = target / 'library.json'
                previous = {'settings': {'pending_prep_edits': pending}} if data is large else {}
                state_repository.StateRepository(current).save({**previous, 'choice': 'X'})
                original = current.read_bytes()
                archive = self.tmp / f'rescue-{index}-{offset}.zip'
                with self.subTest(index=index, offset=offset), patch.object(module, key, limit + offset):
                    backup.export_backup(source, archive)
                    with zipfile.ZipFile(archive) as saved:
                        self.assertEqual(saved.read('library.json'), raw)
                    if offset < 0:
                        with self.assertRaises(state_repository.InvalidState):
                            backup.restore_backup(target, archive)
                        self.assertEqual(current.read_bytes(), original)
                        continue
                    backup.restore_backup(target, archive)
                    owner = state_repository.StateRepository(current)
                    self.assertEqual(owner.load(), data)
                    owner.save({'choice': 'B'})
                    self.assertEqual(state_repository.read_state(current), {**data, 'choice': 'B'})

    def test_export_zip_contents(self):
        z = self.tmp / "b.zip"
        n = backup.export_backup(self.data, z)
        self.assertEqual(n, 6)  # library + history + track art + default pool
        names = set(zipfile.ZipFile(z).namelist())
        self.assertIn("library.json", names)
        self.assertIn("README.txt", names)
        self.assertIn("art/1.jpg", names)
        self.assertIn("art/defaults/index.json", names)
        self.assertIn("art/defaults/pool.jpg", names)

    def _fresh_target(self) -> Path:
        t = self.tmp / "fresh"
        (t / "backups").mkdir(parents=True)
        (t / "library.json").write_text(json.dumps({"custom": {}, "settings": {}}))
        return t

    def _assert_restored(self, target: Path, res: dict):
        data = json.loads((target / "library.json").read_text())
        self.assertEqual(data["artist_overrides"], {"1": "WODD"})
        self.assertTrue((target / "art" / "1.jpg").is_file())
        self.assertTrue((target / "art" / "defaults" / "pool.jpg").is_file())
        self.assertEqual(res["overrides"], 1)
        self.assertEqual(res["art_files"], 4)
        self.assertEqual((target / "backups/library-20260701-000000.json").read_bytes(), b"{}")
        self.assertFalse(list((target / "backups").glob("pre-restore-*.json")))

    def test_restore_from_zip(self):
        z = self.tmp / "b.zip"
        backup.export_backup(self.data, z)
        t = self._fresh_target()
        self._assert_restored(t, backup.restore_backup(t, z))

    def test_restore_from_folder(self):
        t = self._fresh_target()
        self._assert_restored(t, backup.restore_backup(t, self.data))

    def test_restore_from_library_json_path(self):
        t = self._fresh_target()
        self._assert_restored(
            t, backup.restore_backup(t, self.data / "library.json"))

    def test_portable_history_survives_all_restore_inputs_after_native_row_is_absent(self):
        from copy import deepcopy
        from soundbox import graveyard
        from soundbox.rekordbox_write import _connect
        from tests.test_graveyard import GraveyardCatalog
        source=GraveyardCatalog();source.setUp();self.addCleanup(source.doCleanups)
        observed=source.catalog()['1']
        history=dict(format=graveyard.RECOVERED_FORMAT,source=str(source.db),library_id='123',tracks={
            '1':dict(id='1',uuid=observed['native']['uuid'],path=observed['path'],source=str(source.db),
                library_id='123',display=deepcopy(observed['display']),proof=deepcopy(observed['proof']))})
        path=graveyard.archive_path(self.data,source.db,'123');path.parent.mkdir()
        path.write_text(json.dumps(history))
        state=json.loads((self.data/'library.json').read_bytes());state['hidden_tracks']={'1':'2026-12-01'}
        (self.data/'library.json').write_text(json.dumps(state))
        archive=self.tmp/'historical.zip';backup.export_backup(self.data,archive)
        conn=_connect(source.db)
        try:conn.execute("DELETE FROM djmdContent WHERE ID='1'")
        finally:conn.close()
        for name,selected in (('zip',archive),('folder',self.data),('json',self.data/'library.json')):
            with self.subTest(input=name):
                target=self.tmp/('empty-'+name);target.mkdir()
                backup.restore_backup(target,selected)
                restored=graveyard.archive_path(target,source.db,'123')
                self.assertTrue(restored.is_file())
                self.assertEqual(json.loads(restored.read_bytes()),history)
                row=source.catalog(remembered=json.loads(restored.read_bytes())['tracks'])['1']
                self.assertEqual((row['path'],row['native']['uuid'],row['display'],row['proof']),
                    (observed['path'],observed['native']['uuid'],observed['display'],observed['proof']))
                self.assertFalse(row['native']['active'])

    @staticmethod
    def _put_history(root,document):
        from soundbox import graveyard_history
        path=root/graveyard_history.DIRECTORY/graveyard_history.filename(document['source'],document['library_id'])
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(graveyard_history.encode(document))
        return path

    def test_history_restore_merges_sources_and_disjoint_rows_with_reused_local_ids(self):
        from tests.test_graveyard_history import document
        from soundbox import graveyard_history
        first=document(local='incoming');same_scope=document(local='current',native='2')
        foreign=document(library='another-library',local='incoming')
        first_path=self._put_history(self.data,first);target=self._fresh_target()
        self._put_history(target,same_scope);foreign_path=self._put_history(target,foreign)
        foreign_bytes=foreign_path.read_bytes()
        backup.restore_backup(target,self.data)
        _,merged=graveyard_history.read(target/first_path.relative_to(self.data))
        self.assertEqual(merged['tracks'],{**same_scope['tracks'],**first['tracks']})
        self.assertEqual(foreign_path.read_bytes(),foreign_bytes)
        self.assertEqual(graveyard_history.read(foreign_path)[1],foreign)

    def test_conflicting_same_scope_history_refuses_restore_and_preserves_every_current_file(self):
        from tests.test_graveyard_history import document
        from copy import deepcopy
        original=document();self._put_history(self.data,original)
        selected=self.tmp/'conflict.zip';backup.export_backup(self.data,selected)
        archive_bytes=selected.read_bytes()
        for field,value in (('uuid','different-uuid'),('path','/different/song.wav'),
                ('display',{'title':'Current name'}),('proof',{})):
            with self.subTest(field=field):
                target=self.tmp/('conflict-'+field);target.mkdir()
                (target/'library.json').write_text('{"settings":{"theme":"current"}}')
                changed=deepcopy(original);changed['tracks']['local'][field]=value
                self._put_history(target,changed)
                before={str(p.relative_to(target)):p.read_bytes() for p in target.rglob('*') if p.is_file()}
                with self.assertRaisesRegex(ValueError,'conflict'):backup.restore_backup(target,selected)
                self.assertEqual({str(p.relative_to(target)):p.read_bytes() for p in target.rglob('*') if p.is_file()},before)
                self.assertEqual(selected.read_bytes(),archive_bytes)

    def test_old_backup_without_history_preserves_current_and_identical_records_keep_original_bytes(self):
        from tests.test_graveyard_history import document
        from soundbox import graveyard_history
        target=self._fresh_target();value=document();path=self._put_history(target,value)
        raw=json.dumps(value,indent=2).encode();path.write_bytes(raw)
        backup.restore_backup(target,self.data);self.assertEqual(path.read_bytes(),raw)
        self._put_history(self.data,value)
        backup.restore_backup(target,self.data);self.assertEqual(path.read_bytes(),raw)
        self.assertEqual(graveyard_history.read(path)[1],value)

    def test_invalid_history_backup_preserves_existing_archive_and_restore_state(self):
        from tests.test_graveyard_history import document
        value=document();path=self._put_history(self.data,value)
        destination=self.tmp/'existing.zip';destination.write_bytes(b'keep previous backup')
        target=self._fresh_target();before=(target/'library.json').read_bytes()
        raw=path.read_bytes();path.rename(path.with_name('wrong-scope.json'))
        with self.assertRaisesRegex(ValueError,'filename'):backup.export_backup(self.data,destination)
        with self.assertRaisesRegex(ValueError,'filename'):backup.restore_backup(target,self.data)
        self.assertEqual(destination.read_bytes(),b'keep previous backup')
        self.assertEqual((target/'library.json').read_bytes(),before)
        self.assertEqual(path.with_name('wrong-scope.json').read_bytes(),raw)

    def test_invalid_inputs_raise(self):
        t = self._fresh_target()
        with self.assertRaises(ValueError):
            backup.restore_backup(t, self.tmp / "nope")
        bad = self.tmp / "bad"
        bad.mkdir()
        with self.assertRaises(ValueError):
            backup.restore_backup(t, bad)  # folder without library.json

    def scoped_art(self):
        from PIL import Image
        from soundbox.artwork import ArtCache, ArtResult
        from soundbox.library import Library, Track

        def library(name):
            track = Track('1', name, 'Artist', f'file:///synthetic/{name}.wav',
                          source_uuid=f'uuid-{name}')
            return Library({'1': track}, [], f'/synthetic/{name}.xml',
                           source_kind='xml', source_library_id=name)

        def picture(color):
            stream = BytesIO()
            Image.new('RGB', (16, 16), color).save(stream, format='PNG')
            return ArtResult(stream.getvalue(), 'image/png', 1, 'manual', color)

        a, b = library('A'), library('B')
        legacy = ArtCache(self.data / 'art')
        legacy.store_ok('1', picture('red'))
        first = legacy.adopt_legacy(a)
        second = first.for_library(b)
        self.assertIsNone(second.image_path('1'))
        second.store_ok('1', picture('blue'))
        return a, b, first, second

    def test_full_backup_restores_distinct_source_art_and_adoption_ownership(self):
        from soundbox.artwork import ArtCache

        a, b, first, second = self.scoped_art()
        expected = [cache.image_path('1').read_bytes() for cache in (first, second)]
        self.assertNotEqual(*expected)
        archive = self.tmp / 'scoped.zip'
        backup.export_backup(self.data, archive)
        target = self._fresh_target()
        backup.restore_backup(target, archive)
        restored = ArtCache(target / 'art')
        self.assertEqual([restored.for_library(lib).image_path('1').read_bytes()
                          for lib in (a, b)], expected)
        self.assertEqual((target / 'art' / 'ownership.json').read_bytes(),
                         (self.data / 'art' / 'ownership.json').read_bytes())

    def test_restore_rejects_missing_scoped_image_before_replacing_state(self):
        _a, _b, _first, second = self.scoped_art()
        second.canonical_image_path('1').unlink()
        target = self._fresh_target()
        before = (target / 'library.json').read_bytes()
        with self.assertRaises(ValueError):
            backup.restore_backup(target, self.data)
        self.assertEqual((target / 'library.json').read_bytes(), before)

    def test_old_owned_backup_replaces_current_source_art_and_preserves_other_source(self):
        from PIL import Image
        from soundbox import source_truth
        from soundbox.artwork import ArtCache, ArtResult

        a, b, _first, second = self.scoped_art()
        other = second.image_path('1').read_bytes()
        old = _make_data_dir(self.tmp / 'old')
        document = json.loads((old / 'library.json').read_text())
        track = a.tracks_by_id['1']
        document['settings'][source_truth.CURATION] = {
            'format': 'soundbox-source-truth-v1',
            'active': {'scope': source_truth.scope(a), 'pins': {'1': {
                'native_id': track.native_id, 'uuid': track.source_uuid,
                'path': str(track.native_path)}}, 'playlist_pins': {},
                'unbound': [], 'unbound_playlists': []}, 'partitions': {}}
        (old / 'library.json').write_text(json.dumps(document))
        stream = BytesIO()
        Image.new('RGB', (16, 16), 'green').save(stream, format='PNG')
        legacy = ArtCache(old / 'art')
        legacy.store_ok('1', ArtResult(stream.getvalue(), 'image/png', 1, 'manual', 'green'))
        expected = legacy.image_path('1').read_bytes()
        backup.restore_backup(self.data, old)
        restored = ArtCache(self.data / 'art')
        self.assertEqual(restored.for_library(a).image_path('1').read_bytes(), expected)
        self.assertEqual(restored.for_library(b).image_path('1').read_bytes(), other)

    def test_old_art_without_saved_owner_cannot_overwrite_bound_current_state(self):
        from soundbox.artwork import ArtCache

        a, _b, first, _second = self.scoped_art()
        expected = first.image_path('1').read_bytes()
        old = _make_data_dir(self.tmp / 'unowned')
        (old / 'art' / 'index.json').write_text(json.dumps({'1': {'status': 'ok', 'ext': 'jpg'}}))
        before = (self.data / 'library.json').read_bytes()
        with self.assertRaisesRegex(ValueError, 'saved artwork owner'):
            backup.restore_backup(self.data, old)
        self.assertEqual((self.data / 'library.json').read_bytes(), before)
        self.assertEqual(ArtCache(self.data / 'art').for_library(a).image_path('1').read_bytes(), expected)

    def test_old_backup_preserves_registered_stable_import_artwork_identity(self):
        from PIL import Image
        from soundbox import source_truth
        from soundbox.artwork import ArtCache, ArtResult
        from soundbox.library import Library, Track

        tid = 'sb-012345abcdef'
        track = Track(tid, 'Imported', 'Artist', 'file:///synthetic/converted.mp3',
                      source_uuid='registered-native-uuid')
        library = Library({tid: track}, [], Path('/synthetic/library.db'),
                          source_kind='rekordbox-db', source_library_id='one-library')

        def picture(color):
            stream = BytesIO()
            Image.new('RGB', (16, 16), color).save(stream, format='PNG')
            return ArtResult(stream.getvalue(), 'image/png', 1, 'manual', color)

        current = ArtCache(self.data / 'art').for_library(library)
        current.store_ok(tid, picture('red'))
        old = _make_data_dir(self.tmp / 'old-stable')
        document = json.loads((old / 'library.json').read_text())
        document['settings'][source_truth.CURATION] = {
            'format': 'soundbox-source-truth-v1',
            'active': {'scope': source_truth.scope(library), 'pins': {tid: {
                'native_id': track.native_id, 'uuid': track.source_uuid,
                'path': str(track.native_path)}}, 'playlist_pins': {},
                'unbound': [], 'unbound_playlists': []}, 'partitions': {}}
        (old / 'library.json').write_text(json.dumps(document))
        selected = ArtCache(old / 'art')
        selected.store_ok(tid, picture('blue'))
        expected = selected.image_path(tid).read_bytes()

        backup.restore_backup(self.data, old)
        restored = ArtCache(self.data / 'art').for_library(library)
        self.assertEqual(restored._bindings[tid], ('local-id', tid))
        self.assertEqual(restored.cover_snapshot(tid).data, expected)
        self.assertEqual(restored.image_path(tid), current.image_path(tid))

    def test_old_art_with_missing_saved_song_pin_cannot_borrow_current_owner(self):
        from PIL import Image
        from soundbox import source_truth
        from soundbox.artwork import ArtCache, ArtResult

        a, _b, _first, _second = self.scoped_art()
        old = _make_data_dir(self.tmp / 'missing-song-owner')
        document = json.loads((old / 'library.json').read_text())
        document['settings'][source_truth.CURATION] = {
            'format': 'soundbox-source-truth-v1',
            'active': {'scope': source_truth.scope(a), 'pins': {},
                       'playlist_pins': {}, 'unbound': [], 'unbound_playlists': []},
            'partitions': {}}
        (old / 'library.json').write_text(json.dumps(document))
        stream = BytesIO()
        Image.new('RGB', (16, 16), 'green').save(stream, format='PNG')
        ArtCache(old / 'art').store_ok(
            '1', ArtResult(stream.getvalue(), 'image/png', 1, 'manual', 'unproved'))
        before = {str(p.relative_to(self.data)): p.read_bytes()
                  for p in self.data.rglob('*') if p.is_file()}

        with self.assertRaisesRegex(ValueError, 'unproved song owner'):
            backup.restore_backup(self.data, old)

        self.assertEqual({str(p.relative_to(self.data)): p.read_bytes()
                          for p in self.data.rglob('*') if p.is_file()}, before)


if __name__ == "__main__":
    unittest.main()

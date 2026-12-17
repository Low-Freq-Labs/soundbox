"""Generated production exports restore the user's arrangement through Delete/Save.

No live devices or source databases; no byte-identical catalog serialization claim.
"""
import hashlib
import unittest

from clickwheel.ipod import get_ipod_tracks, read_ipod

from soundbox import manifest
from soundbox.dual_ipod import commit_dual_ipod_sync
from soundbox.library import Playlist, Track
from soundbox.native_export_extension import extend_dual_export, bind_dual_successor
from soundbox.operation_control import (CancellationEvent, CancellationReason,
    OperationCancelled, operation_scope, request_cancel, user_cancelled)
from tests import test_dual_ipod as fixtures


class ProductionPlaylistRestoration(unittest.TestCase):
    def setUp(self):
        self.fixture = f = fixtures.DualIpodSyncTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.baseline = [
            Playlist('Baseline A', [], ['safe', 'unsafe', 'safe'], pid='baseline-a'),
            Playlist('Baseline B', [], ['unsafe', 'safe'], pid='baseline-b'),
        ]
        f.library.playlists = list(self.baseline)
        commit_dual_ipod_sync(f._plan(self.baseline))
        config = f.ipod / '.rockbox/config.cfg'
        config.write_bytes(config.read_bytes() + b'volume: -12\nrepeat: off\n')
        settings = f.ipod / 'PIONEER/DEVSETTING.DAT'
        settings.parent.mkdir()
        settings.write_bytes(b'excluded CDJ settings fixture')
        self.native_before = read_ipod(f.ipod)
        self.manifest_before = manifest.load_composite(f.ipod)
        self.sources_before = {path: path.read_bytes() for path in (f.safe, f.unsafe)}
        paths = {f.ipod / path.lstrip('/') for path, row in self.manifest_before['files'].items()
                 if row['kind'] != 'playlist'}
        paths.update(f.ipod / row['location'].lstrip(':').replace(':', '/')
                     for row in get_ipod_tracks(self.native_before))
        paths.update(path for path in (f.ipod / 'iPod_Control/Artwork').iterdir() if path.is_file())
        paths.update((config, settings))
        self.protected = {path: self.file_proof(path) for path in paths}
        self.m3u_before = {path: (f.ipod / path.lstrip('/')).read_bytes()
                          for path, row in self.manifest_before['files'].items()
                          if row['kind'] == 'playlist'}

    @staticmethod
    def file_proof(path):
        details = path.stat()
        return (hashlib.sha256(path.read_bytes()).hexdigest(), details.st_size,
                details.st_ino, details.st_mtime_ns)

    @staticmethod
    def regular_playlists(native):
        persistent = {row['trackID']: row['dbid'] for row in get_ipod_tracks(native)}
        return [(row['playlistID'], row['Title'],
                 tuple(persistent[item['trackID']] for item in row.get('items', ())))
                for row in native['mhlp']
                if not row.get('isMaster') and not row.get('isSmartPlaylist')]

    @staticmethod
    def track_metadata(native):
        # MHIT trackID is a transient catalog list index; persistent dbid and
        # every musical/history field remain part of the restoration proof.
        return {row['dbid']: {key: value for key, value in row.items() if key != 'trackID'}
                for row in get_ipod_tracks(native)}

    def assert_no_old_media_mutations(self, plan, *, new_paths=()):
        self.assertFalse(plan.stock.rewrites)
        self.assertFalse(plan.stock.adoptions)
        self.assertFalse(plan.stock.artwork_delete_paths)
        self.assertEqual(plan.stock.artwork_bytes_to_copy, 0)
        self.assertFalse(plan.media_copies)
        self.assertFalse(plan.artwork_copies)
        self.assertFalse(plan.file_adoptions)
        self.assertFalse(plan.file_rewrites)
        self.assertIsNone(plan.title_display_update)
        allowed = set(new_paths)
        self.assertTrue({item.relative_path for item in plan.stock.media_deletes} <= allowed)
        self.assertTrue({item.relative_path for item in plan.orphan_deletes} <= allowed)
        self.assertTrue(all(item.kind == 'playlist' for item in plan.file_deletes))
        for item in plan.stock.copies:
            self.assertIn(item.relative_path, allowed)

    def save_order(self, rows):
        f = self.fixture
        current = manifest.load_composite(f.ipod)
        plan = f._plan(rows, reconcile=True, respect_selected_order=True,
            playlist_order_only=True, audit_existing=False,
            expected_manifest=current, expected_playlist_rows=current['playlists'])
        self.assert_no_old_media_mutations(plan)
        commit_dual_ipod_sync(plan)
        self.assertEqual(manifest.load_composite(f.ipod)['playlist_order'],
                         [manifest.playlist_key(row) for row in rows])

    def delete_temporary_and_restore_order(self, *, new_paths=()):
        f = self.fixture
        f.library.playlists = list(self.baseline)
        current = manifest.load_composite(f.ipod)
        remaining = [row for key in current['playlist_order']
                     for row in self.baseline if manifest.playlist_key(row) == key]
        plan = f._plan(remaining, reconcile=True, audit_existing=False,
            expected_manifest=current,
            expected_playlist_rows={manifest.playlist_key(row):
                current['playlists'][manifest.playlist_key(row)] for row in remaining})
        self.assert_no_old_media_mutations(plan, new_paths=new_paths)
        self.assertFalse(plan.stock.copies)
        commit_dual_ipod_sync(plan)
        self.save_order(self.baseline)
        native = read_ipod(f.ipod)
        self.assertEqual(self.regular_playlists(native), self.regular_playlists(self.native_before))
        self.assertEqual(self.track_metadata(native), self.track_metadata(self.native_before))
        observed = manifest.load_composite(f.ipod)
        self.assertEqual(observed['playlists'], self.manifest_before['playlists'])
        self.assertEqual(observed['playlist_order'], self.manifest_before['playlist_order'])
        self.assertEqual({path: (f.ipod / path.lstrip('/')).read_bytes()
                          for path, row in observed['files'].items() if row['kind'] == 'playlist'},
                         self.m3u_before)
        for path, proof in self.protected.items():
            self.assertEqual(self.file_proof(path), proof, str(path))
        for path in new_paths:
            self.assertFalse((f.ipod / path).exists(), str(path))
        for path, payload in self.sources_before.items():
            self.assertEqual(path.read_bytes(), payload)

    def test_prepared_additions_order_save_and_supported_delete_restore_existing_arrangement(self):
        f = self.fixture
        first = Playlist('Hardware temporary A', [], ['safe', 'unsafe', 'safe'], pid='temporary-a')
        second = Playlist('Hardware temporary B', [], ['unsafe', 'safe', 'unsafe'], pid='temporary-b')
        f.library.playlists = [*self.baseline, first, second]
        base = f._plan([first], audit_existing=False)
        self.assert_no_old_media_mutations(base)
        successor = extend_dual_export(base, f.library, [second], art_cache=f.art_cache,
            stock_art_cache=f.stock_art_cache, rockbox_art_cache=f.rockbox_art_cache)
        self.assert_no_old_media_mutations(successor)
        result = commit_dual_ipod_sync(base)
        successor = bind_dual_successor(successor, result)
        commit_dual_ipod_sync(successor)
        self.assertEqual(set(manifest.load_composite(f.ipod)['playlists']),
                         {'baseline-a', 'baseline-b', 'temporary-a', 'temporary-b'})
        self.save_order([second, self.baseline[1], first, self.baseline[0]])
        # Put surviving original names/ordinals back before deleting temporary
        # tails; renumbering survivors during Delete can allocate new native IDs.
        self.save_order([*self.baseline, first, second])
        self.delete_temporary_and_restore_order()

    def copy_and_delete(self, *, cancel):
        f = self.fixture
        keys = []
        for index in range(3):
            key = f'new-{index}'
            path = f.sources / (key + '.wav')
            fixtures._wave(path, 1323 + index * 100, 300 + index)
            f.library.tracks_by_id[key] = Track(key, key, 'Hardware fixture', path.as_uri())
            self.sources_before[path] = path.read_bytes()
            keys.append(key)
        temporary = Playlist('Hardware new songs', [], list(keys), pid='temporary-new')
        f.library.playlists = [*self.baseline, temporary]
        plan = f._plan([temporary], audit_existing=False)
        new_paths = {item.relative_path for item in plan.stock.copies}
        self.assertEqual(len(new_paths), 3)
        self.assert_no_old_media_mutations(plan, new_paths=new_paths)
        event = CancellationEvent()
        verified = []

        def progress(stage, done, _total, _name):
            if stage == 'iPod song verified':
                verified.append(done)
                if cancel:
                    request_cancel(event, CancellationReason.USER_CANCEL)

        with operation_scope(event, progress):
            result = commit_dual_ipod_sync(plan, should_finalize_partial=user_cancelled)
        self.assertEqual(result.cancelled, cancel)
        self.assertEqual(verified, [1] if cancel else [1, 2, 3])
        self.assertEqual(temporary.keys, keys)
        current = manifest.load_composite(f.ipod)
        self.assertEqual(current['playlists']['temporary-new']['tracks'], keys[:1] if cancel else keys)
        self.assertEqual(sum((f.ipod / path).is_file() for path in new_paths), 1 if cancel else 3)
        # Unrelated baseline rows remain clean after partial Cancel, so the
        # ordinary selected-playlist Delete can restore them without copying
        # the uncompleted temporary songs merely to make cleanup admissible.
        self.delete_temporary_and_restore_order(new_paths=new_paths)
        self.assertEqual(temporary.keys, keys)

    def test_successful_new_supported_media_export_and_production_delete_restore_arrangement(self):
        self.copy_and_delete(cancel=False)

    def test_usable_partial_user_cancel_and_production_delete_restore_arrangement(self):
        self.copy_and_delete(cancel=True)

    def test_cancel_before_any_requested_song_is_usable_preserves_original_arrangement(self):
        f = self.fixture
        source = f.sources / 'zero-usable.wav'
        fixtures._wave(source, 1323, 300)
        source_before = source.read_bytes()
        f.library.tracks_by_id['zero'] = Track('zero', 'Zero usable', 'Fixture', source.as_uri())
        temporary = Playlist('Cancelled addition', [], ['zero'], pid='temporary-zero')
        f.library.playlists = [*self.baseline, temporary]
        plan = f._plan([temporary], audit_existing=False)
        new_paths = {item.relative_path for item in plan.stock.copies}
        self.assertEqual(len(new_paths), 1)
        self.assert_no_old_media_mutations(plan, new_paths=new_paths)
        database = f.ipod / plan.stock.database_relative_path
        before = database.read_bytes(), (f.ipod / '.soundbox/manifest.json').read_bytes()
        catalog_proofs = {path: self.file_proof(path) for path in
                          (database, f.ipod / '.soundbox/manifest.json')}
        shadow = f.stock_shadow_store.load('fixture-device')
        self.assertEqual(set(plan.partial_requested_playlist_keys), {'temporary-zero'})
        self.assertEqual(set(plan.stock.partial_requested_playlist_keys), {'temporary-zero'})
        event = CancellationEvent()
        request_cancel(event, CancellationReason.USER_CANCEL)
        with operation_scope(event), self.assertRaises(OperationCancelled):
            commit_dual_ipod_sync(plan, should_finalize_partial=user_cancelled)
        self.assertEqual((database.read_bytes(), (f.ipod / '.soundbox/manifest.json').read_bytes()), before)
        self.assertEqual(f.stock_shadow_store.load('fixture-device'), shadow)
        for path, proof in catalog_proofs.items():
            self.assertEqual(self.file_proof(path), proof)
        self.assertEqual(temporary.keys, ['zero'])
        self.assertEqual(source.read_bytes(), source_before)
        for path in new_paths:
            self.assertFalse((f.ipod / path).exists())
        for path, proof in self.protected.items():
            self.assertEqual(self.file_proof(path), proof)

    def test_zero_usable_successor_preserves_completed_predecessor_catalog_and_shadow(self):
        f = self.fixture
        source = f.sources / 'successor-zero.wav'
        fixtures._wave(source, 1323, 400)
        f.library.tracks_by_id['zero'] = Track('zero', 'Zero', 'Fixture', source.as_uri())
        first = Playlist('Completed addition', [], ['safe'], pid='completed-addition')
        second = Playlist('Unusable successor', [], ['zero'], pid='unusable-successor')
        f.library.playlists = [*self.baseline, first, second]
        base = f._plan([first], audit_existing=False)
        successor = extend_dual_export(base, f.library, [second], art_cache=f.art_cache,
            stock_art_cache=f.stock_art_cache, rockbox_art_cache=f.rockbox_art_cache)
        result = commit_dual_ipod_sync(base)
        successor = bind_dual_successor(successor, result)
        self.assertEqual(set(successor.partial_requested_playlist_keys), {'unusable-successor'})
        self.assertEqual(set(successor.stock.partial_requested_playlist_keys), {'unusable-successor'})
        database = f.ipod / successor.stock.database_relative_path
        before = database.read_bytes(), (f.ipod / '.soundbox/manifest.json').read_bytes()
        catalog_proofs = {path: self.file_proof(path) for path in
                          (database, f.ipod / '.soundbox/manifest.json')}
        shadow = f.stock_shadow_store.load('fixture-device')
        event = CancellationEvent()
        request_cancel(event, CancellationReason.USER_CANCEL)
        with operation_scope(event), self.assertRaises(OperationCancelled):
            commit_dual_ipod_sync(successor, should_finalize_partial=user_cancelled)
        self.assertEqual((database.read_bytes(), (f.ipod / '.soundbox/manifest.json').read_bytes()), before)
        self.assertEqual(f.stock_shadow_store.load('fixture-device'), shadow)
        for path, proof in catalog_proofs.items():
            self.assertEqual(self.file_proof(path), proof)
        self.assertEqual(second.keys, ['zero'])
        self.assertTrue(all(not (f.ipod / item.relative_path).exists() for item in successor.stock.copies))
        self.delete_temporary_and_restore_order()

    def test_requested_reused_song_remains_usable_without_marking_baseline_playlists_partial(self):
        f = self.fixture
        source = f.sources / 'pending.wav'
        fixtures._wave(source, 1323, 500)
        f.library.tracks_by_id['pending'] = Track('pending', 'Pending', 'Fixture', source.as_uri())
        temporary = Playlist('Usable reused selection', [], ['safe', 'pending'], pid='reused-request')
        f.library.playlists = [*self.baseline, temporary]
        plan = f._plan([temporary], audit_existing=False)
        before_shadow = f.stock_shadow_store.load('fixture-device')
        event = CancellationEvent()
        request_cancel(event, CancellationReason.USER_CANCEL)
        with operation_scope(event):
            result = commit_dual_ipod_sync(plan, should_finalize_partial=user_cancelled)
        self.assertTrue(result.cancelled)
        self.assertEqual((result.saved_tracks, result.intended_tracks), (1, 2))
        observed = manifest.load_composite(f.ipod)
        self.assertEqual(observed['playlists']['reused-request']['tracks'], ['safe'])
        self.assertEqual(temporary.keys, ['safe', 'pending'])
        shadow = f.stock_shadow_store.load('fixture-device')
        for key, row in self.manifest_before['playlists'].items():
            self.assertEqual(observed['playlists'][key], row)
            self.assertEqual(shadow.playlists[key], before_shadow.playlists[key])
        self.assertTrue(all(not (f.ipod / item.relative_path).exists() for item in plan.stock.copies))
        self.delete_temporary_and_restore_order()

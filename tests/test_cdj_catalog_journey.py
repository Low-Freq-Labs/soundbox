"""Replay changes against two native catalogs with an independent ordered model."""
import hashlib
import json
from random import Random
import unittest

from soundbox import cdj_export, cdj_transaction
from soundbox.cdj_usb import read_library
from soundbox.library import Playlist
from tests import test_cdj_integration as fixtures


def fingerprint(path):
    with path.open('rb') as audio:
        return hashlib.file_digest(audio, 'sha256').hexdigest()


class CatalogJourney(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.CdjIntegrationTests.setUpClass()

    def setUp(self):
        self.case = case = fixtures.CdjIntegrationTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.sources = {'17': fingerprint(case.lib.tracks_by_id['17'].path)}
        for tid in ('18', '19', '20'):
            case.extra_track(tid)
            path = case.lib.tracks_by_id[tid].path
            with path.open('r+b') as stream:
                stream.seek(-1, 2)
                stream.write(bytes([int(tid)]))
            self.sources[tid] = fingerprint(path)
        self.assertEqual(len(set(self.sources.values())), 4)
        self.assets = {}

    def verify(self, expected):
        case = self.case
        native = read_library(case.target, case.token, check_pair=True)
        self.assertFalse(native.catalog['divergent_playlists'])
        songs = {song.id: song.source_id for song in native.songs}
        self.assertEqual([(row.title, [songs[i] for i in row.song_ids]) for row in native.playlists],
                         list(expected.items()))
        self.assertCountEqual(songs.values(), set().union(*expected.values()))
        assets = {}
        for song in native.songs:
            tid = song.source_id
            paths = [case.target / relative.lstrip('/') for relative in (song.path, song.analysis)]
            self.assertEqual(fingerprint(paths[0]), self.sources[tid])
            assets[tid] = [(path, stat.st_ino, stat.st_size, stat.st_mtime_ns)
                           for path in paths for stat in [path.stat()]]
            if tid in self.assets:
                self.assertEqual(assets[tid], self.assets[tid], tid)
        self.assets = assets
        self.assertEqual({p for p in (case.target / 'Contents').rglob('*') if p.is_file()},
                         {rows[0][0] for rows in assets.values()})
        self.assertFalse((case.target / cdj_transaction.JOURNAL).exists())
        manifest = json.loads((case.target / cdj_transaction.MANIFEST).read_bytes())
        for name, entry in manifest['files'].items():
            self.assertEqual(fingerprint(case.target / name), entry['sha256'], name)
        return native

    def test_repeated_reorder_remove_readd_overwrite_and_noop(self):
        rng = Random(742699)
        case = self.case
        expected = {name: ['17', tid, '17'] for name, tid in zip('ABCD', self.sources, strict=True)}
        playlists = {name: Playlist(name, [], keys.copy(), pid='set-' + name) for name, keys in expected.items()}
        case.lib.playlists = list(playlists.values())
        initial = case.selected(case.lib.playlists)
        cdj_transaction.commit(initial)
        initial.close()
        native = self.verify(expected)
        for cycle in range(3):
            for action in ('reorder', 'delete', 'overwrite', 'restore', 'repeat'):
                with self.subTest(cycle=cycle, action=action, order=list(expected)):
                    ids = {row.title: row.id for row in native.playlists}
                    options = dict(volume_uuid=case.volume, token=case.token, recovery_root=case.recovery,
                                   expected_catalog_files=native.files)
                    if action == 'reorder':
                        order = rng.sample(list(expected), len(expected))
                        if order == list(expected):
                            order.reverse()
                        expected = {key: expected[key] for key in order}
                        plan = cdj_export.plan_playlist_reorder(case.target, [ids[k] for k in order], **options)
                    elif action == 'delete':
                        removed = list(expected)[:2]
                        plan = cdj_export.plan_playlist_delete(case.target, [ids[k] for k in removed], **options)
                        for name in removed:
                            del expected[name]
                    elif action == 'overwrite':
                        name = rng.choice(list(expected))
                        expected[name] = ['17', *rng.choices(list(self.sources), k=4)]
                        playlists[name].keys = expected[name].copy()
                        plan = case.selected([playlists[name]])
                    else:
                        if action == 'restore':
                            for name in reversed(removed):
                                expected[name] = playlists[name].keys.copy()
                        plan = case.selected([playlists[name] for name in reversed(removed)])
                    try:
                        self.assertEqual(plan.requires_commit, action != 'repeat')
                        if plan.requires_commit:
                            cdj_transaction.commit(plan)
                    finally:
                        plan.close()
                    native = self.verify(expected)

    def test_unlisted_analysis_survives_new_export_and_repeat(self):
        case = self.case
        first = Playlist('Keep', [], ['17'], pid='keep')
        second = Playlist('Add', [], ['18', '19', '20'], pid='add')
        case.lib.playlists = [first, second]
        cdj_transaction.commit(case.selected([first]))
        before = case.selected([second])
        paths = [case.target / row['analysis'].lstrip('/') for row in before.manifest['view']['track_rows']
                 if str(row['source_id']) in second.keys]
        self.assertEqual(len(paths), 3)
        before.close()
        occupied = {}
        for path, suffix in zip(paths, ('.DAT', '.EXT', '.2EX'), strict=True):
            leaf = path.with_suffix(suffix)
            leaf.parent.mkdir(parents=True, exist_ok=True)
            leaf.write_bytes(b'foreign analysis')
            occupied[leaf] = leaf.stat().st_ino
        for repeat in (False, True):
            plan = case.selected([second])
            if repeat:
                self.assertFalse(plan.changes)
            cdj_transaction.commit(plan)
            native = self.verify({'Keep': first.keys, 'Add': second.keys})
            self.assertTrue(set(paths).isdisjoint(case.target / song.analysis.lstrip('/') for song in native.songs))
            for leaf, inode in occupied.items():
                self.assertEqual(leaf.read_bytes(), b'foreign analysis')
                self.assertEqual(leaf.stat().st_ino, inode)
                self.assertNotIn(leaf.relative_to(case.target).as_posix(), plan.manifest['files'])
            plan.close()

    def test_orphan_cover_variant_and_new_case_aliases_do_not_block_export(self):
        from io import BytesIO
        from types import SimpleNamespace
        from PIL import Image
        from soundbox.cdj_incremental import artwork_paths
        case = self.case
        first = Playlist('Keep', [], ['17'], pid='keep')
        second = Playlist('Add', [], ['18', '19'], pid='add')
        case.lib.playlists = [first, second]
        cdj_transaction.commit(case.selected([first]))
        image = BytesIO()
        Image.new('RGB', (20, 20), 'red').save(image, format='JPEG')
        art = SimpleNamespace(export_image_snapshot=lambda _tid: image.getvalue())
        for dto in case.request['tracks']:
            if dto['id'] in (18, 19):
                dto.update(artist='Alias' if dto['id'] == 18 else 'ALIAS',
                           album='Album' if dto['id'] == 18 else 'album')
        occupied = case.target / artwork_paths(1)[-1]
        occupied.parent.mkdir(parents=True, exist_ok=True)
        occupied.write_bytes(b'older cover')
        plan = case.selected([second], art_cache=art)
        cdj_transaction.commit(plan)
        native = self.verify({'Keep': first.keys, 'Add': second.keys})
        added = [song for song in native.songs if song.source_id in second.keys]
        self.assertEqual(len({song.path.rsplit('/', 1)[0] for song in added}), 1)
        self.assertTrue(all(song.artwork and song.artwork.lstrip('/') not in artwork_paths(1) for song in added))
        self.assertEqual(occupied.read_bytes(), b'older cover')
        self.assertNotIn(occupied.relative_to(case.target).as_posix(), plan.manifest['files'])

    def test_unlisted_audio_without_companions_is_never_replaced(self):
        case = self.case
        first = Playlist('A', [], ['17'], pid='A')
        case.lib.playlists = [first]
        before = case.selected([first])
        audio, = [case.target / p for p in before.manifest['files'] if p.startswith('Contents/')]
        before.close()
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b'other recording')
        plan = case.selected([first])
        cdj_transaction.commit(plan)
        native = read_library(case.target, case.token, check_pair=True)
        song, = native.songs
        self.assertEqual(audio.read_bytes(), b'other recording')
        self.assertEqual(fingerprint(case.target / song.path.lstrip('/')), self.sources['17'])
        self.assertFalse(case.selected([first]).changes)

"""Folder overlap and interrupted retries through real CDJ catalogs/transactions."""
from dataclasses import replace
import io
import json
from types import SimpleNamespace
import unittest
from unittest import mock

from PIL import Image

from soundbox import cdj_transaction as tx
from soundbox.cdj_usb import DATABASE_FILES, read_library
from soundbox.library import Playlist
from soundbox.operation_control import OperationCancelled
from tests import test_cdj_integration as fixtures


class CdjExportEdges(unittest.TestCase):
    def setUp(self):
        self.fixture = f = fixtures.CdjIntegrationTests()
        f.setUpClass(); f.setUp()
        self.addCleanup(f.doCleanups)
        f.playlist.folder_path = ['Folder']
        self.other = Playlist('Another child', ['Folder'], ['18', '17', '18'], pid='another-child')
        f.lib.playlists.append(self.other)
        f.extra_track('18')
        self.image = io.BytesIO()
        Image.new('RGB', (30, 30), 'purple').save(self.image, format='JPEG')
        self.art = SimpleNamespace(export_image_snapshot=lambda _tid: self.image.getvalue())

    def catalogs(self):
        f = self.fixture
        return {path: (f.target/path).read_bytes() for path in DATABASE_FILES}

    def seed(self):
        f = self.fixture
        first = f.selected([f.playlist], art_cache=self.art)
        tx.commit(first)
        native = read_library(f.target, f.token)
        song = next(row for row in native.songs if row.source_id == '17')
        paths = [song.path.lstrip('/')]
        paths.extend(path for path, row in first.manifest['files'].items()
                     if path.startswith('PIONEER/Artwork/'))
        return native, {path: (f.target/path).read_bytes() for path in paths}

    def assert_folder(self):
        f = self.fixture
        native = read_library(f.target, f.token)
        self.assertEqual({song.source_id for song in native.songs}, {'17', '18'})
        by_title = {row.title: row for row in native.playlists}
        self.assertEqual(len(by_title[f.playlist.name].entries), 2)
        self.assertEqual(len(by_title[self.other.name].entries), 3)
        self.assertEqual(by_title[f.playlist.name].parent, by_title[self.other.name].parent)
        classic = {row['title']: row for row in native.catalog['classic_playlists']}
        self.assertEqual(len(classic[f.playlist.name]['entries']), 2)
        self.assertEqual(len(classic[self.other.name]['entries']), 3)
        self.assertEqual(len([row for row in native.playlists if row.folder]), 1)
        return native

    def test_first_export_avoids_unlisted_analysis_and_keeps_its_alternate_path_on_retry(self):
        f = self.fixture
        initial = f.selected([f.playlist])
        row, = initial.manifest['view']['track_rows']
        orphan = f.target / row['analysis'].lstrip('/')
        orphan.parent.mkdir(parents=True)
        orphan.write_bytes(b'foreign analysis without a catalog')
        original = (orphan.stat().st_ino, orphan.read_bytes())
        plan = f.selected([f.playlist])
        fresh, = plan.manifest['view']['track_rows']
        self.assertNotEqual(fresh['analysis'], row['analysis'])
        self.assertNotEqual(fresh['audio'], row['audio'])
        self.assertNotIn(orphan.relative_to(f.target).as_posix(), plan.manifest['files'])

        def interrupt(_done, _total, path):
            if path == fresh['analysis'].lstrip('/'):
                raise OperationCancelled('Interrupted after copying analysis')

        with self.assertRaises(OperationCancelled):
            tx.commit(plan, on_progress=interrupt)
        self.assertFalse((f.target / tx.MANIFEST).exists())
        self.assertFalse(any((f.target / path).exists() for path in DATABASE_FILES))
        paths = [fresh[field].lstrip('/') for field in ('audio', 'analysis')]
        before = {path: (f.target / path).stat().st_ino for path in paths}
        retry = f.selected([f.playlist])
        self.assertFalse(any(change.path in paths for change in retry.changes))
        self.assertTrue(all(retry.manifest['files'][path]['owned'] for path in paths))
        tx.commit(retry)
        song, = read_library(f.target, f.token, check_pair=True).songs
        self.assertEqual((song.path, song.analysis), (fresh['audio'], fresh['analysis']))
        self.assertEqual({path: (f.target / path).stat().st_ino for path in paths}, before)
        self.assertFalse(f.selected([f.playlist]).requires_commit)
        self.assertEqual((orphan.stat().st_ino, orphan.read_bytes()), original)

    def test_late_foreign_analysis_blocks_first_export_without_publishing(self):
        f = self.fixture
        plan = f.selected([f.playlist])
        row, = plan.manifest['view']['track_rows']
        destination = f.target / row['analysis'].lstrip('/')
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b'new foreign arrival')
        with self.assertRaisesRegex(ValueError, 'new destination is occupied'):
            tx.commit(plan)
        self.assertEqual(destination.read_bytes(), b'new foreign arrival')
        self.assertFalse((f.target / row['audio'].lstrip('/')).exists())
        self.assertFalse((f.target / tx.JOURNAL).exists())
        self.assertFalse((f.target / tx.MANIFEST).exists())

    def test_interrupted_blank_drive_keeps_both_duplicate_filename_placements(self):
        f = self.fixture
        f.lib.tracks_by_id['18'] = replace(f.lib.tracks_by_id['18'],
            location_uri=f.lib.tracks_by_id['17'].location_uri)
        f.request['tracks'][1]['source_path'] = f.request['tracks'][0]['source_path']
        plan = f.selected([f.playlist, self.other])
        paths = {row['audio'].lstrip('/') for row in plan.manifest['view']['track_rows']}
        self.assertEqual(len(paths), 2)

        def interrupt(_done, _total, path):
            if path.startswith('PIONEER/USBANLZ/'):
                raise OperationCancelled('Interrupted after both audio files were written')

        with self.assertRaises(OperationCancelled):
            tx.commit(plan, on_progress=interrupt)
        before = {path: (f.target / path).stat().st_ino for path in paths}
        retry = f.selected([f.playlist, self.other])
        self.assertFalse(any(change.path.startswith('Contents/') for change in retry.changes))
        tx.commit(retry)
        native = self.assert_folder()
        self.assertEqual({song.path.lstrip('/') for song in native.songs}, paths)
        self.assertEqual({path: (f.target / path).stat().st_ino for path in paths}, before)

    def test_folder_over_existing_child_preserves_shared_audio_art_and_duplicate_occurrences(self):
        f = self.fixture
        # Distinct source records intentionally reference the same exact file.
        f.lib.tracks_by_id['18'] = replace(f.lib.tracks_by_id['18'],
            location_uri=f.lib.tracks_by_id['17'].location_uri)
        f.request['tracks'][1]['source_path'] = f.request['tracks'][0]['source_path']
        prior, assets = self.seed()
        original = next(row for row in prior.playlists if row.title == f.playlist.name)
        folder = f.selected([f.playlist, self.other], art_cache=self.art)
        self.assertFalse(any(change.path in assets for change in folder.changes))
        tx.commit(folder)
        after = self.assert_folder()
        self.assertEqual(next(row.id for row in after.playlists if row.title == f.playlist.name), original.id)
        self.assertEqual({path: (f.target/path).read_bytes() for path in assets}, assets)
        repeat = f.selected([f.playlist, self.other], art_cache=self.art)
        self.assertFalse(repeat.requires_commit)
        self.assertEqual(repeat.changes, ())

    def test_cancel_folder_after_new_audio_keeps_existing_child_and_retry_converges(self):
        f = self.fixture
        _prior, assets = self.seed()
        catalogs = self.catalogs()
        folder = f.selected([f.playlist, self.other], art_cache=self.art)
        stop = [False]
        def progress(*_event):
            stop[0] = True
        with self.assertRaises(OperationCancelled):
            tx.commit(folder, should_cancel=lambda: stop[0], on_progress=progress)
        self.assertEqual(self.catalogs(), catalogs)
        self.assertEqual({path: (f.target/path).read_bytes() for path in assets}, assets)
        retry = f.selected([f.playlist, self.other], art_cache=self.art)
        self.assertFalse(any(change.path in assets for change in retry.changes))
        tx.commit(retry)
        self.assert_folder()
        self.assertFalse(f.selected([f.playlist, self.other], art_cache=self.art).requires_commit)

    def test_interrupted_folder_manifest_publication_recovers_then_retries_without_losing_child(self):
        f = self.fixture
        _prior, assets = self.seed()
        catalogs = self.catalogs()
        old_manifest = (f.target/tx.MANIFEST).read_bytes()
        folder = f.selected([f.playlist, self.other], art_cache=self.art)
        class Interrupted(BaseException):
            pass
        original = tx.CdjSession.atomic_write
        def stop_before_manifest(session, destination, raw):
            if destination.relative_to(f.target).as_posix() == tx.MANIFEST:
                raise Interrupted()
            return original(session, destination, raw)
        with mock.patch.object(tx.CdjSession, 'atomic_write', stop_before_manifest):
            with self.assertRaises(Interrupted):
                tx.commit(folder)
        self.assertTrue((f.target/tx.JOURNAL).is_file())
        session = tx.CdjSession(f.target, [], token=f.token, volume_uuid=f.volume)
        tx.recover(session, f.recovery, retain_new=True)
        self.assertEqual(self.catalogs(), catalogs)
        self.assertEqual((f.target/tx.MANIFEST).read_bytes(), old_manifest)
        self.assertEqual({path: (f.target/path).read_bytes() for path in assets}, assets)
        retry = f.selected([f.playlist, self.other], art_cache=self.art)
        tx.commit(retry)
        self.assert_folder()
        current = json.loads((f.target/tx.MANIFEST).read_bytes())
        self.assertNotEqual(current['generation'], json.loads(old_manifest)['generation'])
        self.assertFalse((f.target/tx.JOURNAL).exists())

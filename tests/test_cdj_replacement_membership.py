"""Same-name admission is local to one unambiguous destination folder."""
import unittest

from soundbox import cdj_transaction as tx
from soundbox.cdj_usb import read_library
from soundbox.library import Playlist
from tests import test_cdj_integration as fixtures


class CdjNamedReplacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.CdjIntegrationTests.setUpClass()

    def setUp(self):
        self.case=case=fixtures.CdjIntegrationTests();case.setUp()
        self.addCleanup(case.doCleanups)
        case.extra_track('18')

    def test_new_source_identity_same_name_replaces_in_same_folder(self):
        case=self.case
        tx.commit(case.selected([case.playlist]))
        native=read_library(case.target,case.token)
        before=next(row.id for row in native.playlists if not row.folder)
        replacement=Playlist(case.playlist.name,list(case.playlist.folder_path),keys=['18'],pid='replacement')
        case.lib.playlists.append(replacement)
        tx.commit(case.selected([replacement]))
        native=read_library(case.target,case.token,check_pair=True)
        rows=[row for row in native.playlists if not row.folder]
        self.assertEqual(len(rows),1);self.assertEqual(rows[0].id,before)
        self.assertEqual([song.source_id for song in native.songs],['18'])

    def test_same_name_in_another_folder_is_independent(self):
        case=self.case
        tx.commit(case.selected([case.playlist]))
        other=Playlist(case.playlist.name,['Another'],keys=['18'],pid='other')
        case.lib.playlists.append(other)
        tx.commit(case.selected([other]))
        native=read_library(case.target,case.token,check_pair=True)
        self.assertEqual(len([row for row in native.playlists if not row.folder]),2)
        self.assertEqual({song.source_id for song in native.songs},{'17','18'})

    def test_ambiguous_same_folder_native_names_refuse_replacement(self):
        case=self.case
        duplicate=Playlist(case.playlist.name,list(case.playlist.folder_path),keys=['18'],pid='duplicate')
        case.lib.playlists.append(duplicate)
        tx.commit(case.selected([case.playlist,duplicate]))
        replacement=Playlist(case.playlist.name,list(case.playlist.folder_path),keys=['17'],pid='third')
        case.lib.playlists.append(replacement)
        with self.assertRaisesRegex(ValueError,'Ambiguous same-name'):
            case.selected([replacement])

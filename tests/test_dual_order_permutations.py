"""Actual order-only transactions retain folder projections and native history."""
from __future__ import annotations

from dataclasses import replace
import itertools
import unittest

from clickwheel.ipod import get_ipod_tracks, read_ipod

from soundbox import manifest
from soundbox.dual_ipod import commit_dual_ipod_sync
from soundbox.dual_playlist_order import PlaylistOrderNeedsSync
from soundbox.library import Playlist
from soundbox.stock_ipod_native_preserve import _datasets
from tests.support.ipod import play_counts
from tests import test_dual_ipod as dual_fixture


class DualOrderPermutationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = dual_fixture.DualIpodSyncTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.device = self.fixture.ipod
        self.database = self.device / 'iPod_Control/iTunes/iTunesDB'

    def seed(self, count):
        rows = [Playlist(f'Playlist {index:02}', ['Library', 'Genres'],
                         ['safe', 'unsafe'], pid=f'playlist-{index}')
                for index in range(count)]
        self.fixture.library.playlists = rows
        selected = [replace(row, export_folder_path=['Genres']) for row in rows]
        commit_dual_ipod_sync(self.fixture._plan(selected))
        counts = self.device / 'iPod_Control/iTunes/Play Counts'
        counts.write_bytes(play_counts([(2, 1, 80, 12000)] *
            len(get_ipod_tracks(read_ipod(self.device)))))
        config = self.device / '.rockbox/config.cfg'
        config.write_bytes(b'# user setting\nvolume: -10\n')
        return rows

    def snapshot_protected(self):
        roots = ('iPod_Control/Music', 'iPod_Control/Artwork', 'Music')
        paths = [path for root in roots for path in (self.device / root).rglob('*')
                 if path.is_file()]
        paths.extend([self.device / 'iPod_Control/iTunes/Play Counts',
                      self.device / '.rockbox/config.cfg'])
        return {path: (path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns)
                for path in paths}

    def order(self, rows):
        before = manifest.load_composite(self.device)
        return self.fixture._plan(rows, reconcile=True, respect_selected_order=True,
            playlist_order_only=True, audit_existing=False, expected_manifest=before,
            expected_playlist_rows=before['playlists'])

    def assert_order(self, rows):
        observed = manifest.load_composite(self.device)
        keys = [manifest.playlist_key(row) for row in rows]
        self.assertEqual(observed['playlist_order'], keys)
        native = read_ipod(self.device)
        managed = {entry['native_device_name'] for entry in observed['playlists'].values()}
        self.assertEqual([row['Title'] for row in native['mhlp']
                          if row.get('Title') in managed],
                         [observed['playlists'][key]['native_device_name'] for key in keys])
        for key, row in observed['playlists'].items():
            self.assertEqual(row['export_folder_path'], ['Genres'])
            playlist_paths = [path for path, entry in observed['files'].items()
                              if entry.get('kind') == 'playlist' and entry.get('source') == key]
            self.assertEqual(len(playlist_paths), 1)
            payload = (self.device / playlist_paths[0].lstrip('/')).read_text()
            self.assertEqual(len([line for line in payload.splitlines()
                                  if line and not line.startswith('#')]), 2)

    def test_twenty_one_rows_fixed_points_cycles_and_undo_preserve_committed_assets(self):
        rows = self.seed(21)
        source = {path: path.read_bytes() for path in self.fixture.sources.iterdir()}
        protected = self.snapshot_protected()
        native_datasets = _datasets(self.database.read_bytes())[1]
        baseline = manifest.load_composite(self.device)
        swaps = [rows[1], rows[0], *rows[2:]]
        cycle = [rows[-1], *rows[:-1]]
        for sequence in (swaps, cycle, list(reversed(rows)), rows):
            with self.subTest(order=[row.pid for row in sequence]):
                plan = self.order(sequence)
                self.assertFalse(plan.stock.copies or plan.stock.rewrites or plan.media_copies)
                commit_dual_ipod_sync(plan)
                self.assert_order(sequence)
                current = _datasets(self.database.read_bytes())[1]
                for kind, data in native_datasets.items():
                    if kind not in {2, 3}:
                        self.assertEqual(current[kind], data)
                self.assertEqual(self.snapshot_protected(), protected)
                self.assertEqual({path: path.read_bytes() for path in source}, source)
        final = manifest.load_composite(self.device)
        self.assertEqual(final['playlists'], baseline['playlists'])
        self.assertFalse(self.order(rows).requires_commit)

    def test_all_four_row_permutations_accept_source_snapshots_without_destination_field(self):
        rows = self.seed(4)
        for sequence in itertools.permutations(rows):
            with self.subTest(order=[row.pid for row in sequence]):
                commit_dual_ipod_sync(self.order(list(sequence)))
                self.assert_order(sequence)

    def test_destination_projection_is_retained_only_for_unchanged_source_ancestry(self):
        rows = self.seed(3)
        before_manifest = (self.device / '.soundbox/manifest.json').read_bytes()
        before_database = self.database.read_bytes()
        changed_projection = [replace(rows[1], export_folder_path=['Library', 'Genres']),
                              rows[0], rows[2]]
        changed_ancestry = [replace(rows[1], folder_path=['Other', 'Genres']), rows[0], rows[2]]
        for sequence in (changed_projection, changed_ancestry):
            with self.subTest(sequence=sequence):
                with self.assertRaises((PlaylistOrderNeedsSync, RuntimeError)):
                    self.order(sequence)
                self.assertEqual((self.device / '.soundbox/manifest.json').read_bytes(), before_manifest)
                self.assertEqual(self.database.read_bytes(), before_database)

    def test_membership_and_metadata_changes_still_require_export(self):
        rows = self.seed(3)
        for changed in (['unsafe', 'safe'], ['safe', 'unsafe', 'safe']):
            with self.subTest(members=changed):
                sequence = [replace(rows[1], keys=changed), rows[0], rows[2]]
                with self.assertRaises((PlaylistOrderNeedsSync, RuntimeError)):
                    self.order(sequence)
        self.fixture.library.tracks_by_id['safe'].name = 'Pending source title'
        with self.assertRaises((PlaylistOrderNeedsSync, RuntimeError)):
            self.order([rows[1], rows[0], rows[2]])

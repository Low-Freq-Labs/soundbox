import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from soundbox import file_locations


class CoreFoundationBookmarks(unittest.TestCase):
    def test_bookmark_follows_parent_folder_rename_without_search(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_dir = root / "Sets"
            old_dir.mkdir()
            old = old_dir / "AHEE Lost Lands.m4a"
            old.write_bytes(b"audio")
            bookmark = file_locations.create_bookmark(old)
            if bookmark is None:
                self.skipTest("Core Foundation bookmarks unavailable")

            new_dir = root / "Music Library" / "Sets"
            new_dir.parent.mkdir()
            old_dir.rename(new_dir)

            resolved = file_locations.resolve_bookmark(bookmark)
            self.assertIsNotNone(resolved)
            self.assertEqual(resolved.resolve(), (new_dir / old.name).resolve())

    def test_corrupt_bookmark_fails_closed(self):
        self.assertIsNone(file_locations.resolve_bookmark("not base64!"))


class SpotlightMigration(unittest.TestCase):
    def test_exact_unique_name_and_size_match(self):
        with tempfile.TemporaryDirectory() as td:
            candidate = Path(td) / "Moved Set.m4a"
            candidate.write_bytes(b"12345")
            completed = subprocess.CompletedProcess(
                args=[], returncode=0,
                stdout=str(candidate).encode() + b"\0", stderr=b"")
            records = {
                "sb-a": {"path": "/gone/Moved Set.m4a", "size": 5},
            }
            with mock.patch(
                    "soundbox.file_locations.subprocess.run",
                    return_value=completed) as run:
                found = file_locations.spotlight_matches(records)
            self.assertEqual(found, {"sb-a": candidate})
            argv = run.call_args.args[0]
            self.assertEqual(argv[:2], ["/usr/bin/mdfind", "-0"])
            self.assertIn('kMDItemFSName == "Moved Set.m4a"cd', argv[2])
            self.assertIn("kMDItemFSSize == 5", argv[2])

    def test_duplicate_match_is_never_guessed(self):
        with tempfile.TemporaryDirectory() as td:
            one = Path(td) / "one" / "Set.m4a"
            two = Path(td) / "two" / "Set.m4a"
            one.parent.mkdir(); two.parent.mkdir()
            one.write_bytes(b"same"); two.write_bytes(b"same")
            completed = subprocess.CompletedProcess(
                args=[], returncode=0,
                stdout=(str(one).encode() + b"\0"
                        + str(two).encode() + b"\0"), stderr=b"")
            with mock.patch(
                    "soundbox.file_locations.subprocess.run",
                    return_value=completed):
                found = file_locations.spotlight_matches({
                    "sb-a": {"path": "/gone/Set.m4a", "size": 4},
                })
            self.assertEqual(found, {})

    def test_unknown_size_never_enters_automatic_index_query(self):
        with mock.patch(
                "soundbox.file_locations.subprocess.run") as run:
            found = file_locations.spotlight_matches({
                "sb-a": {"path": "/gone/Set.m4a", "size": 0},
            })
        self.assertEqual(found, {})
        run.assert_not_called()


class LocationRepair(unittest.TestCase):
    def test_legacy_spotlight_match_is_only_an_unresolved_suggestion(self):
        with tempfile.TemporaryDirectory() as td:
            candidate=Path(td)/'set.m4a';candidate.write_bytes(b'wrong song')
            record={'path':'/gone/set.m4a','size':candidate.stat().st_size}
            with mock.patch.object(file_locations,'spotlight_matches',return_value={'sb-a':candidate}), \
                    mock.patch.object(file_locations,'create_bookmark',side_effect=AssertionError('Unverified audio promoted')):
                repaired=file_locations.repair_locations({'sb-a':record})
            self.assertEqual(repaired.updates,{})
            self.assertEqual(repaired.suggestions,{'sb-a':candidate})
            self.assertEqual(repaired.unresolved_count,1)
            self.assertEqual(repaired.moved_count,0)

    def test_bookmark_resolution_precedes_spotlight_and_refreshes_locator(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_dir = root / "Sets"
            old_dir.mkdir()
            old = old_dir / "set.m4a"
            old.write_bytes(b"content")
            bookmark = file_locations.create_bookmark(old)
            if bookmark is None:
                self.skipTest("Core Foundation bookmarks unavailable")
            record = {
                "path": str(old), "size": len(b"content"),
                file_locations.BOOKMARK_KEY: bookmark,
            }
            new_dir = root / "Somewhere Else"
            old_dir.rename(new_dir)

            with mock.patch(
                    "soundbox.file_locations.spotlight_matches") as spotlight:
                repaired = file_locations.repair_locations({"sb-a": record})
            spotlight.assert_not_called()
            update = repaired.updates["sb-a"]
            self.assertEqual(update.expected_path, str(old))
            self.assertEqual(update.path.resolve(), (new_dir / old.name).resolve())
            self.assertTrue(update.bookmark)
            self.assertEqual(update.identity,'bookmark')
            self.assertEqual(update.file_epoch,file_locations.file_epoch(update.path))
            self.assertEqual(repaired.missing_count, 1)
            self.assertEqual(repaired.unresolved_count, 0)

    def test_healthy_bookmarked_record_does_no_resolution_or_query(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "set.m4a"
            path.write_bytes(b"x")
            record = {
                "path": str(path), "size": 1,
                file_locations.BOOKMARK_KEY: "opaque",
            }
            with (
                mock.patch("soundbox.file_locations.resolve_bookmark") as resolve,
                mock.patch("soundbox.file_locations.spotlight_matches") as spotlight,
            ):
                repaired = file_locations.repair_locations({"sb-a": record})
            resolve.assert_not_called()
            spotlight.assert_not_called()
            self.assertEqual(repaired.updates, {})
            self.assertEqual(repaired.missing_count, 0)


class ReconnectSearch(unittest.TestCase):
    def test_matching_title_does_not_auto_accept_a_conflicting_artist_or_mix(self):
        import struct
        from tests.support.audio import wave

        def tagged(path, title, artist):
            wave(path)
            original = path.read_bytes()
            fields = b''
            for key, value in ((b'INAM', title), (b'IART', artist)):
                raw = value.encode() + b'\0'
                fields += key + struct.pack('<I', len(raw)) + raw
                if len(raw) % 2:
                    fields += b'\0'
            chunk = b'INFO' + fields
            result = original + b'LIST' + struct.pack('<I', len(chunk)) + chunk
            path.write_bytes(result[:4] + struct.pack('<I', len(result) - 8) + result[8:])

        facts = dict(title='Track', artist='DJ André', seconds=1, sample_rate=44100)
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            clear = root / 'renamed.wav'
            tagged(clear, 'Track', 'DJ Andre')
            self.assertTrue(file_locations.recording_matches(clear, **facts))
            self.assertFalse(file_locations.recording_matches(clear, **facts, expected_format='.mp3'))
            tagged(clear, 'Track', 'DJ Other')
            self.assertFalse(file_locations.recording_matches(clear, **facts))
            tagged(clear, 'Track', '')
            self.assertTrue(file_locations.recording_matches(clear, **facts))
            tagged(clear, 'Tràck!', 'DJ Andre feat. Friend')
            self.assertTrue(file_locations.recording_matches(clear, **facts))
            tagged(clear, 'Track', 'DJ Andre, Friend')
            self.assertTrue(file_locations.recording_matches(
                clear, **{**facts, 'artist': 'DJ André & Friend'}))
            version = root / 'Track VIP.wav'
            tagged(version, 'Track', 'DJ Andre')
            self.assertFalse(file_locations.recording_matches(version, **facts))
            tagged(version, 'Track VIP', 'DJ Andre')
            self.assertTrue(file_locations.recording_matches(version, **{**facts, 'title': 'Track VIP'}))
            remix = root / 'Track (Other Cool Remix).wav'
            tagged(remix, 'Track (Some Cool Remix)', 'DJ Andre')
            self.assertFalse(file_locations.recording_matches(remix, **{**facts, 'title': 'Track (Some Cool Remix)'}))
            tagged(remix, 'Track (Other Cool Remix)', 'DJ Andre')
            self.assertTrue(file_locations.recording_matches(remix, **{**facts, 'title': 'Track (Other Cool Remix)'}))
            plain = root / 'Track - Other Cool Remix.wav'
            tagged(plain, 'Track', 'DJ Andre')
            self.assertFalse(file_locations.recording_matches(plain, **facts))
            self.assertFalse(file_locations.recording_matches(
                plain, **{**facts, 'title': 'Track - Some Cool Remix'}))
            tagged(plain, 'Track - Other Cool Remix', 'DJ Andre')
            self.assertTrue(file_locations.recording_matches(
                plain, **{**facts, 'title': 'Track - Other Cool Remix'}))
            bracket = root / 'Track [VIP].wav'
            tagged(bracket, 'Track', 'DJ Andre')
            self.assertFalse(file_locations.recording_matches(bracket, **facts))
            bracket = root / 'Track [Other Cool Remix].wav'
            tagged(bracket, 'Track', 'DJ Andre')
            self.assertFalse(file_locations.recording_matches(bracket, **facts))
            tagged(bracket, 'Track (Other Cool Remix)', 'DJ Andre')
            self.assertTrue(file_locations.recording_matches(
                bracket, **{**facts, 'title': 'Track (Other Cool Remix)'}))
            with self.subTest('VIP behind trailing label'):
                trailing = root / 'Track (VIP) [Label].wav'
                tagged(trailing, 'Track', 'DJ Andre')
                self.assertFalse(file_locations.recording_matches(trailing, **facts))
                tagged(trailing, 'Track (VIP) [Label]', 'DJ Andre')
                self.assertTrue(file_locations.recording_matches(
                    trailing, **{**facts, 'title': 'Track (VIP) [Label]'}))
            with self.subTest('radio edit before year'):
                trailing = root / 'Track [Radio Edit] (2026).wav'
                tagged(trailing, 'Track', 'DJ Andre')
                self.assertFalse(file_locations.recording_matches(trailing, **facts))
                tagged(trailing, 'Track [Radio Edit] (2026)', 'DJ Andre')
                self.assertTrue(file_locations.recording_matches(
                    trailing, **{**facts, 'title': 'Track [Radio Edit] (2026)'}))
            for label in ('Radio-Edit', 'Radio_Edit'):
                for stem in (f'Track [{label}]', f'Track - {label}'):
                    with self.subTest('punctuated radio label', stem=stem):
                        versioned = root / f'{stem}.wav'
                        tagged(versioned, 'Tràck', 'DJ Andre')
                        self.assertFalse(file_locations.recording_matches(versioned, **facts))
                        title = ('Track [Radio Edit]' if '[' in stem else 'Track - Radio Edit')
                        tagged(versioned, title, 'DJ Andre')
                        self.assertTrue(file_locations.recording_matches(
                            versioned, **{**facts, 'title': title}))
            with self.subTest('plain VIP before trailing label'):
                trailing = root / 'Track VIP [Label].wav'
                tagged(trailing, 'Track', 'DJ Andre')
                self.assertFalse(file_locations.recording_matches(trailing, **facts))
                tagged(trailing, 'Track VIP [Label]', 'DJ Andre')
                self.assertTrue(file_locations.recording_matches(
                    trailing, **{**facts, 'title': 'Track VIP [Label]'}))
            with self.subTest('hyphenated VIP'):
                trailing = root / 'Track-VIP.wav'
                tagged(trailing, 'Track', 'DJ Andre')
                self.assertFalse(file_locations.recording_matches(trailing, **facts))
                tagged(trailing, 'Track-VIP', 'DJ Andre')
                self.assertTrue(file_locations.recording_matches(
                    trailing, **{**facts, 'title': 'Track-VIP'}))
            with self.subTest('VIP with bracket padding'):
                trailing = root / 'Track (VIP ).wav'
                tagged(trailing, 'Track', 'DJ Andre')
                self.assertFalse(file_locations.recording_matches(trailing, **facts))
                tagged(trailing, 'Track (VIP )', 'DJ Andre')
                self.assertTrue(file_locations.recording_matches(
                    trailing, **{**facts, 'title': 'Track (VIP )'}))
            for label in ('Extended Mix', 'Club Mix', 'Instrumental'):
                with self.subTest('different bracketed version', label=label):
                    versioned = root / f'Track ({label}).wav'
                    tagged(versioned, 'Track (Original Mix)', 'DJ Andre')
                    self.assertFalse(file_locations.recording_matches(
                        versioned, **{**facts, 'title': 'Track (Original Mix)'}))
                    tagged(versioned, f'Track ({label})', 'DJ Andre')
                    self.assertTrue(file_locations.recording_matches(
                        versioned, **{**facts, 'title': f'Track ({label})'}))
                with self.subTest('different plain version', label=label):
                    versioned = root / f'Track - {label}.wav'
                    tagged(versioned, 'Track (Original Mix)', 'DJ Andre')
                    self.assertFalse(file_locations.recording_matches(
                        versioned, **{**facts, 'title': 'Track (Original Mix)'}))
                    tagged(versioned, f'Track - {label}', 'DJ Andre')
                    self.assertTrue(file_locations.recording_matches(
                        versioned, **{**facts, 'title': f'Track - {label}'}))
                with self.subTest('different plain version name', label=label):
                    versioned = root / f'Track - Other {label}.wav'
                    tagged(versioned, f'Track - Some {label}', 'DJ Andre')
                    self.assertFalse(file_locations.recording_matches(
                        versioned, **{**facts, 'title': f'Track - Some {label}'}))
            for label in ('Original Mix', 'Radio Edit', 'VIP'):
                with self.subTest('different existing plain version name', label=label):
                    versioned = root / f'Track - Other {label}.wav'
                    tagged(versioned, f'Track - Some {label}', 'DJ Andre')
                    self.assertFalse(file_locations.recording_matches(
                        versioned, **{**facts, 'title': f'Track - Some {label}'}))
                    tagged(versioned, f'Track - Other {label}', 'DJ Andre')
                    self.assertTrue(file_locations.recording_matches(
                        versioned, **{**facts, 'title': f'Track - Other {label}'}))
            with self.subTest('equivalent bracket and plain version'):
                versioned = root / 'Track - Original Mix.wav'
                tagged(versioned, 'Track (Original Mix)', 'DJ Andre')
                self.assertTrue(file_locations.recording_matches(
                    versioned, **{**facts, 'title': 'Track (Original Mix)'}))
            with self.subTest('plain remix after unrelated label'):
                trailing = root / '[Label] Track - Other Remix.wav'
                tagged(trailing, 'Track - Some Remix', 'DJ Andre')
                self.assertFalse(file_locations.recording_matches(
                    trailing, **{**facts, 'title': 'Track - Some Remix'}))
                tagged(trailing, '[Label] Track - Other Remix', 'DJ Andre')
                self.assertTrue(file_locations.recording_matches(
                    trailing, **{**facts, 'title': '[Label] Track - Other Remix'}))
            with self.subTest('hyphenated plain remix'):
                trailing = root / 'Track-Remix.wav'
                tagged(trailing, 'Track', 'DJ Andre')
                self.assertFalse(file_locations.recording_matches(trailing, **facts))
                tagged(trailing, 'Track-Remix', 'DJ Andre')
                self.assertTrue(file_locations.recording_matches(
                    trailing, **{**facts, 'title': 'Track-Remix'}))
            with self.subTest('different explicit featured artists'):
                tagged(clear, 'Track', 'DJ Andre ft. B')
                self.assertFalse(file_locations.recording_matches(
                    clear, **{**facts, 'artist': 'DJ André feat. A'}))
                tagged(clear, 'Track', 'DJ Andre ft. A')
                self.assertTrue(file_locations.recording_matches(
                    clear, **{**facts, 'artist': 'DJ André feat. A'}))
            tagged(clear, 'Track', 'DJ Andre')
            self.assertTrue(file_locations.recording_matches(
                clear, **{**facts, 'artist': 'DJ André feat. A'}))
            with self.subTest('punctuation in artist surname'):
                tagged(clear, 'Track', 'DJ Andre, Jr.')
                self.assertTrue(file_locations.recording_matches(
                    clear, **{**facts, 'artist': 'DJ André Jr.'}))
            with self.subTest('slash is still a collaborator credit'):
                tagged(clear, 'Track', 'DJ Andre A B')
                self.assertFalse(file_locations.recording_matches(
                    clear, **{**facts, 'artist': 'DJ André A/B'}))
            with self.subTest('name suffix before another word is still a collaborator'):
                tagged(clear, 'Track', 'DJ Andre Jr Smith')
                self.assertFalse(file_locations.recording_matches(
                    clear, **{**facts, 'artist': 'DJ André, Jr Smith'}))
            with self.subTest('bracketed source to plain named remix'):
                equivalent = root / 'Track - Some Cool Remix.wav'
                tagged(equivalent, 'Track (Some Cool Remix)', 'DJ Andre')
                self.assertTrue(file_locations.recording_matches(
                    equivalent, **{**facts, 'title': 'Track (Some Cool Remix)'}))
            with self.subTest('plain source to bracketed named remix'):
                reverse = root / 'Track (Some Cool Remix).wav'
                tagged(reverse, 'Track - Some Cool Remix', 'DJ Andre')
                self.assertTrue(file_locations.recording_matches(
                    reverse, **{**facts, 'title': 'Track - Some Cool Remix'}))
            with self.subTest('different named remixes still conflict'):
                conflicting = root / 'Track - Other Cool Remix.wav'
                tagged(conflicting, 'Track (Some Cool Remix)', 'DJ Andre')
                self.assertFalse(file_locations.recording_matches(
                    conflicting, **{**facts, 'title': 'Track (Some Cool Remix)'}))
                conflicting = root / 'Track (Other Cool Remix).wav'
                tagged(conflicting, 'Track - Some Cool Remix', 'DJ Andre')
                self.assertFalse(file_locations.recording_matches(
                    conflicting, **{**facts, 'title': 'Track - Some Cool Remix'}))
            tagged(clear, 'Track', 'DJ Andre')
            with self.subTest('explicitly unknown old format'):
                self.assertFalse(file_locations.recording_matches(
                    clear, **facts, expected_format=''))
                self.assertTrue(file_locations.recording_matches(
                    clear, **facts, expected_format='.wav'))
            symbols = root / 'symbols.wav'
            tagged(symbols, '...', '!!!')
            self.assertFalse(file_locations.recording_matches(
                symbols, **{**facts, 'title': '!!!', 'artist': '...'}))

    def test_nearby_exact_names_are_suggestions_even_with_metadata_changes(self):
        with tempfile.TemporaryDirectory() as root:
            old = Path(root) / 'song.wav'
            moved = old.parent / 'Old Ver' / old.name
            moved.parent.mkdir()
            moved.write_bytes(b'new metadata')
            with mock.patch.object(file_locations.sys, 'platform', 'other'):
                self.assertEqual(file_locations.relocation_candidates(old, 99), [moved])
                self.assertTrue(file_locations.is_missing(old))
                self.assertFalse(file_locations.is_missing(moved))

    def test_title_duration_and_sample_rate_match_despite_extra_wave_tags(self):
        import struct
        from tests.support.audio import wave
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'renamed.wav'
            wave(path)
            data = path.read_bytes()
            title = b'Artist - Track\0\0'
            info = b'INFOINAM' + struct.pack('<I', len(title)) + title
            tagged = data + b'LIST' + struct.pack('<I', len(info)) + info
            path.write_bytes(tagged[:4] + struct.pack('<I', len(tagged)-8) + tagged[8:])
            self.assertEqual(path.stat().st_size, len(data)+36)
            facts = dict(title='track', artist='Artist', seconds=1, sample_rate='44100')
            self.assertTrue(file_locations.recording_matches(path, **facts))
            for change in (dict(title='Different'), dict(seconds=2), dict(sample_rate='48000')):
                self.assertFalse(file_locations.recording_matches(path, **{**facts, **change}))


class OriginalAudioMoves(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.old = self.root / 'missing.wav'
        self.new = self.root / 'moved.wav'
        self.new.write_bytes(b'audio')
        self.data = self.root / 'state'
        self.data.mkdir()
        self.records = {'song': dict(path=str(self.old), size=5, file_bookmark='owned')}
        self.resolve = self.enterContext(mock.patch.object(file_locations, 'resolve_bookmark', return_value=self.new))
        self.create = self.enterContext(mock.patch.object(file_locations, 'create_bookmark', return_value='new'))
        self.enterContext(mock.patch.object(file_locations, 'spotlight_matches', return_value={}))

    def test_backup_alias_and_private_stages_cannot_become_active_recordings(self):
        backup = self.data / 'wave-conversion-originals' / 'original.wav'
        backup.parent.mkdir()
        backup.hardlink_to(self.new)
        with self.assertRaises(ValueError):
            file_locations.require_safe_move(self.old, self.new, self.data)
        for prefix in ('.soundbox-wave-', '.soundbox-media-'):
            stage = self.root / (prefix + 'stage.wav')
            stage.write_bytes(b'audio')
            with self.assertRaises(ValueError):
                file_locations.require_safe_move(self.old, stage, self.data)
        self.assertEqual(backup.read_bytes(), b'audio')

    def test_unreadable_original_is_never_replaced_by_a_bookmark(self):
        import errno
        real = Path.lstat
        for code in (errno.EIO, errno.EACCES):
            def fault(path):
                if path == self.old:
                    raise OSError(code, 'Cannot inspect original')
                return real(path)
            with self.subTest(code=code), mock.patch.object(Path, 'lstat', fault):
                self.assertFalse(file_locations.repair_locations(self.records).updates)
                with self.assertRaises(ValueError):
                    file_locations.require_safe_move(self.old, self.new, self.data)
        self.resolve.assert_not_called()

    def test_wrong_size_and_dangling_link_are_occupied(self):
        self.old.write_bytes(b'other bytes')
        self.assertFalse(file_locations.repair_locations(self.records).updates)
        self.old.unlink()
        self.old.symlink_to(self.root / 'absent')
        self.assertFalse(file_locations.repair_locations(self.records).updates)
        self.resolve.assert_not_called()

    def test_backup_even_through_directory_alias_cannot_become_active(self):
        for name in ('media-conversion-originals', 'wave-conversion-originals'):
            folder = self.data / name / 'operation'
            folder.mkdir(parents=True)
            backup = folder / 'original.wav'
            backup.write_bytes(b'audio')
            alias = self.root / name
            alias.symlink_to(folder, target_is_directory=True)
            for candidate in (backup, alias / backup.name):
                with self.subTest(candidate=candidate):
                    self.resolve.return_value = candidate
                    result = file_locations.repair_locations(self.records, data_root=self.data)
                    self.assertFalse(result.updates)
                    with self.assertRaises(ValueError):
                        file_locations.require_safe_move(self.old, candidate, self.data)
            self.assertEqual(backup.read_bytes(), b'audio')
        self.create.assert_not_called()

    def test_missing_parent_allows_clean_move_but_broken_parent_does_not(self):
        parent = self.root / 'renamed'
        file_locations.require_safe_move(parent / self.old.name, self.new, self.data)
        parent.symlink_to(self.root / 'missing', target_is_directory=True)
        with self.assertRaises(ValueError):
            file_locations.require_safe_move(parent / self.old.name, self.new, self.data)

    def publish(self, settings, *, candidate=None, before_save=None):
        from types import SimpleNamespace
        from desktop.app import MainWindow
        candidate = candidate or self.new
        self.resolve.return_value = candidate
        result = file_locations.repair_locations(self.records)
        self.assertEqual(result.moved_count, 1)
        if before_save:
            before_save()
        window = SimpleNamespace(_shutting_down=False, _state_maintenance=False, lib=None,
            _relink_scope_current=lambda *_: True, imported=self.records, settings=settings,
            tag_controller=SimpleNamespace(data_root=self.data), _save_state=mock.Mock(return_value=True),
            _flash_status=mock.Mock())
        MainWindow._on_import_locations_repaired(window, result, expected={'records': self.records})
        return window

    def assert_refused(self, window):
        window._save_state.assert_not_called()
        window._flash_status.assert_not_called()
        self.assertIs(window.imported, self.records)
        self.assertEqual(self.records['song']['path'], str(self.old))

    def test_original_reappears_after_worker_observation(self):
        self.assert_refused(self.publish({}, before_save=lambda: self.old.write_bytes(b'audio')))
        self.assertEqual(self.old.read_bytes(), b'audio')

    def test_publication_rejects_recovery_alias_even_without_pending_rows(self):
        folder = self.data / 'media-conversion-originals' / 'operation'
        folder.mkdir(parents=True)
        backup = folder / 'displaced.wav'
        backup.write_bytes(b'audio')
        alias = self.root / 'alias'
        alias.symlink_to(folder, target_is_directory=True)
        self.assert_refused(self.publish({}, candidate=alias / backup.name))
        self.assertEqual(backup.read_bytes(), b'audio')

    def test_pending_import_and_legacy_output_keep_original_keys(self):
        from types import SimpleNamespace
        from uuid import uuid4
        from soundbox import shared_imports, media_conversion_jobs
        library = SimpleNamespace(source=self.root / 'master.db', source_library_id='456')
        pending = shared_imports.admit([], library, [SimpleNamespace(track_id='song', path=self.old)],
                                       {'kind': 'collection'}, {})
        self.assert_refused(self.publish({shared_imports.KEY: pending}))
        other = dict(id=str(uuid4()), source=str(library.source), library_id='456', ids=['other'],
                     path=str(self.new.with_suffix('.flac')), native=[], error='')
        self.assert_refused(self.publish({media_conversion_jobs.KEY: [other]}))
        other['path'] = str(self.root / 'elsewhere.flac')
        window = self.publish({media_conversion_jobs.KEY: [other]})
        window._save_state.assert_called_once_with()
        self.assertEqual(window.imported['song']['path'], str(self.new))

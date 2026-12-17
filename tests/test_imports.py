"""Imported (non-rekordbox) tracks: soundbox.imports + the untracked exemption."""

import tempfile
import hashlib
import os
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from soundbox import imports
from soundbox.library import Library, Playlist, Track


def _write_wav(path: Path, seconds: float = 2.0, rate: int = 8000) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))


class Ids(unittest.TestCase):
    def test_prefixed_and_unique(self):
        ids = {imports.new_id() for _ in range(100)}
        self.assertEqual(len(ids), 100)
        for i in ids:
            self.assertTrue(i.startswith("sb-"))  # never collides with rekordbox

    def test_is_audio(self):
        self.assertTrue(imports.is_audio(Path("/x/Liveset (Rezz) 2026.MP3")))
        self.assertTrue(imports.is_audio(Path("/x/set.m4a")))
        self.assertFalse(imports.is_audio(Path("/x/notes.txt")))
        self.assertFalse(imports.is_audio(Path("/x/folder")))


class Probe(unittest.TestCase):
    def test_explicit_import_records_stable_audio_digest_without_changing_header_only_probe(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'original.wav'
            _write_wav(path)
            expected = hashlib.sha256(path.read_bytes()).hexdigest()
            observation = imports.observe_import(path)
            self.assertIsNotNone(observation)
            self.assertEqual(observation.record[imports.AUDIO_SHA256_KEY], expected)
            self.assertTrue(observation.current())
            with mock.patch.object(imports, '_payload_digest', side_effect=AssertionError('Startup hashed audio')):
                self.assertNotIn(imports.AUDIO_SHA256_KEY, imports.observe_probe(path).record)
                record = dict(path=str(path), time=0, size=0)
                self.assertEqual(imports.refresh_metadata({'sb-original': record}), 1)
            self.assertNotIn(imports.AUDIO_SHA256_KEY, record)

    def test_explicit_import_refuses_replacement_between_header_and_hash(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'original.wav'
            _write_wav(path)
            digest = imports._payload_digest
            def replace(candidate, size, **options):
                other = Path(td) / 'other.wav'
                _write_wav(other)
                other.replace(path)
                return digest(candidate, size, **options)
            with mock.patch.object(imports, '_payload_digest', side_effect=replace):
                self.assertIsNone(imports.observe_import(path))

    def test_explicit_import_hash_failure_and_cancellation_publish_no_observation(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'original.wav'
            _write_wav(path)
            with mock.patch.object(imports, '_payload_digest', side_effect=OSError('fixture unreadable')):
                self.assertIsNone(imports.observe_import(path))
            with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                imports.observe_import(path, should_cancel=lambda: True)

    def test_reads_duration_and_size(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "set.wav"
            _write_wav(f, seconds=3.0)
            rec = imports.probe(f)
            self.assertEqual(rec["path"], str(f))
            self.assertEqual(rec["time"], 3)
            self.assertGreater(rec["size"], 0)
            self.assertRegex(rec["added"], r"^\d{4}-\d{2}-\d{2}$")

    def test_never_raises_on_unreadable(self):
        rec = imports.probe(Path("/nope/does-not-exist.m4a"))
        self.assertEqual(rec["time"], 0)
        self.assertEqual(rec["size"], 0)

    def test_alac_aac_uses_container_metadata_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "set.m4a"
            path.write_bytes(b"container fixture")
            audio = SimpleNamespace(info=SimpleNamespace(length=6839.75))
            with (
                mock.patch("soundfile.info", side_effect=RuntimeError("unsupported")),
                mock.patch("mutagen.File", return_value=audio),
            ):
                rec = imports.probe(path)
        self.assertEqual(rec["time"], 6839)
        self.assertEqual(rec["size"], len(b"container fixture"))


class MakeTrack(unittest.TestCase):
    def test_path_round_trips_through_uri(self):
        # Spaces, unicode and parens — liveset filenames are messy.
        p = Path("/tmp/Livesets/Übel & Good (Live @ EDC) [2026].mp3")
        t = imports.make_track("sb-abc", {"path": str(p), "added": "2026-07-06",
                                          "time": 5400, "size": 9})
        self.assertEqual(t.path, p)
        self.assertEqual(t.name, p.stem)  # title = filename stem
        self.assertTrue(t.imported)
        self.assertEqual(t.total_time, 5400)
        self.assertEqual(t.duration_str, "01:30:00")
        self.assertEqual(t.date_added, "2026-07-06")

    def test_never_swept_as_untracked(self):
        # No BPM, no key, even 0:00 — the exact profile hide-untracked hunts.
        t = imports.make_track("sb-x", {"path": "/tmp/set.mp3"})
        self.assertFalse(t.is_untracked(nokey=True, short=True, short_secs=10**6))


class Inject(unittest.TestCase):
    def _lib(self) -> Library:
        # bpm set: a real rekordbox track always has one from analysis.
        return Library(tracks_by_id={"1": Track("1", "A", "B", "file:///t/a.wav",
                                                bpm="140.00")},
                       playlists=[], source="synthetic")

    def test_joins_pool_and_is_idempotent(self):
        lib = self._lib()
        imported = {"sb-a": {"path": "/t/set one.mp3", "added": "2026-07-06"}}
        imports.inject(lib, imported)
        imports.inject(lib, imported)  # refresh re-injection must not dupe
        self.assertEqual(set(lib.tracks_by_id), {"1", "sb-a"})
        self.assertEqual(lib.tracks_by_id["sb-a"].name, "set one")

    def test_resolves_in_playlist_despite_hide_untracked(self):
        lib = self._lib()
        imports.inject(lib, {"sb-a": {"path": "/t/set.mp3"}})
        lib.hide_untracked = True  # would sweep any keyless no-BPM rekordbox row
        pl = Playlist("LIVE", [], keys=["sb-a", "1"])
        self.assertEqual([t.track_id for t in lib.resolve(pl)], ["sb-a", "1"])

    def test_backfills_existing_zero_time_record_before_injection(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "existing.m4a"
            path.write_bytes(b"old imported record")
            imported = {"sb-a": {"path": str(path), "time": 0, "size": 0}}
            audio = SimpleNamespace(info=SimpleNamespace(length=3594.9))
            with (
                mock.patch("soundfile.info", side_effect=RuntimeError("unsupported")),
                mock.patch("mutagen.File", return_value=audio),
            ):
                changed = imports.inject(self._lib(), imported)
            self.assertEqual(changed, 1)
            self.assertEqual(imported["sb-a"]["time"], 3594)
            self.assertEqual(imported["sb-a"]["size"], len(b"old imported record"))

    def test_complete_typed_metadata_needs_no_path_or_source_observation(self):
        record = dict(path='/missing/retained.wav', time=240, size=1234)
        with mock.patch.object(imports, 'Path', side_effect=AssertionError('Observed complete metadata')):
            self.assertEqual(imports.refresh_metadata({'sb-retained': record}), 0)
        self.assertEqual(record, dict(path='/missing/retained.wav', time=240, size=1234))

    def _backfill_during_file_change(self,kind):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'old.wav';_write_wav(path,seconds=1)
            original=path.stat();record=dict(path=str(path),time=0,size=0,added_ts=123)
            before=dict(record);imported={'sb-a':record};lib=self._lib();duration=imports.duration_seconds
            def changed(candidate):
                value=duration(candidate)
                if kind=='replace':
                    other=Path(td)/'next.wav';_write_wav(other,seconds=2);other.replace(path)
                    self.assertNotEqual(path.stat().st_ino,original.st_ino)
                elif kind=='rewrite':
                    _write_wav(path,seconds=2,rate=4000)
                    os.utime(path,ns=(original.st_atime_ns,original.st_mtime_ns))
                    current=path.stat();self.assertEqual((current.st_ino,current.st_size,current.st_mtime_ns),
                        (original.st_ino,original.st_size,original.st_mtime_ns))
                    self.assertNotEqual(current.st_ctime_ns,original.st_ctime_ns)
                elif kind=='missing':path.unlink()
                else:raise AssertionError('Unknown fixture mutation')
                return value
            with mock.patch.object(imports,'duration_seconds',side_effect=changed):
                self.assertEqual(imports.inject(lib,imported),0)
            self.assertEqual(record,before)
            self.assertEqual((lib.tracks_by_id['sb-a'].total_time,lib.tracks_by_id['sb-a'].size),(0,0))
            if kind=='missing':_write_wav(path,seconds=2)
            self.assertEqual(imports.inject(lib,imported),1)
            self.assertEqual((record['time'],record['size'],record['added_ts']),(2,path.stat().st_size,123))
            self.assertEqual((lib.tracks_by_id['sb-a'].total_time,lib.tracks_by_id['sb-a'].size),
                             (2,path.stat().st_size))

    def test_backfill_cannot_combine_duration_and_size_across_replacement(self):
        self._backfill_during_file_change('replace')

    def test_backfill_rejects_same_inode_size_and_mtime_rewrite(self):
        self._backfill_during_file_change('rewrite')

    def test_backfill_cannot_publish_duration_after_file_disappears(self):
        self._backfill_during_file_change('missing')

    def test_size_only_backfill_keeps_legacy_duration_without_header_or_bookmark_work(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'size.wav';_write_wav(path,seconds=2)
            record=dict(path=str(path),time='999',size=0,file_bookmark='retained')
            with mock.patch.object(imports,'duration_seconds',side_effect=AssertionError('Read known duration')), \
                    mock.patch('soundbox.file_locations.create_bookmark',side_effect=AssertionError('Startup bookmark work')):
                self.assertEqual(imports.refresh_metadata({'sb-a':record}),1)
            self.assertEqual(record,dict(path=str(path),time='999',size=path.stat().st_size,file_bookmark='retained'))

    def test_duration_only_backfill_preserves_existing_size_and_skips_bookmark_work(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'time.wav';_write_wav(path,seconds=2)
            record=dict(path=str(path),time=0,size='123',added_ts=456)
            with mock.patch('soundbox.file_locations.create_bookmark',side_effect=AssertionError('Startup bookmark work')):
                self.assertEqual(imports.refresh_metadata({'sb-a':record}),1)
            self.assertEqual(record,dict(path=str(path),time=2,size='123',added_ts=456))

    def test_backfill_repairs_healthy_batch_entries_without_mixing_a_changed_entry(self):
        with tempfile.TemporaryDirectory() as td:
            first=Path(td)/'first.wav';second=Path(td)/'second.wav'
            _write_wav(first,seconds=1);_write_wav(second,seconds=3)
            records={name:dict(path=str(path),time=0,size=0) for name,path in (('a',first),('b',second))}
            original=dict(records['a']);duration=imports.duration_seconds
            def changed(path):
                value=duration(path)
                if path==first:
                    other=Path(td)/'next.wav';_write_wav(other,seconds=2);other.replace(first)
                return value
            with mock.patch.object(imports,'duration_seconds',side_effect=changed):
                self.assertEqual(imports.refresh_metadata(records),1)
            self.assertEqual(records['a'],original)
            self.assertEqual((records['b']['time'],records['b']['size']),(3,second.stat().st_size))

    def test_complete_missing_reference_still_joins_the_pool(self):
        lib = self._lib()
        imported = {'sb-retained': dict(path='/missing/retained.wav', time=240, size=1234)}
        with mock.patch.object(Path, 'is_file', side_effect=AssertionError('Unneeded health stat')):
            self.assertEqual(imports.inject(lib, imported), 0)
        self.assertEqual(lib.tracks_by_id['sb-retained'].path, Path('/missing/retained.wav'))
        self.assertEqual(lib.tracks_by_id['sb-retained'].total_time, 240)
        self.assertEqual(lib.tracks_by_id['sb-retained'].size, 1234)

    def test_incomplete_and_legacy_scalar_values_keep_their_original_repair_path(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'audio.wav';path.write_bytes(b'fixture')
            for time_value, size_value in ((0, 7), (12, 0), ('12', '7'), (True, 7), (12.5, 7), (None, 7)):
                with self.subTest(time=time_value, size=size_value):
                    record = dict(path=str(path), time=time_value, size=size_value)
                    with (mock.patch.object(Path, 'is_file', return_value=True) as observed,
                          mock.patch.object(imports, 'duration_seconds', return_value=12)):
                        changed = imports.refresh_metadata({'sb-a': record})
                    observed.assert_called_once()
                    self.assertEqual(changed, int(time_value in (0, None) or size_value == 0))
                    self.assertEqual(record['time'], 12 if time_value in (0, None) else time_value)
                    self.assertEqual(record['size'], 7 if size_value == 0 else size_value)

    def test_malformed_metadata_keeps_missing_file_precedence_and_existing_file_error(self):
        for field in ('time', 'size'):
            with self.subTest(field=field):
                record = dict(path='/generated/audio.wav', time=12, size=7)
                record[field] = 'malformed'
                with mock.patch.object(Path, 'is_file', return_value=False):
                    self.assertEqual(imports.refresh_metadata({'sb-a': record}), 0)
                with mock.patch.object(Path, 'is_file', return_value=True):
                    with self.assertRaises(ValueError):
                        imports.refresh_metadata({'sb-a': record})



class FixLinks(unittest.TestCase):
    """find_moved: relocate imported files the user moved — subfolder moves,
    renames (size rescue), duplicates, and honest refusal when ambiguous."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _rec(self, path: Path, size: int = 0) -> dict:
        return {"path": str(path), "size": size}

    def test_missing_detects_gone_files(self):
        live = self.root / "here.mp3"
        live.write_bytes(b"x")
        imp = {"a": self._rec(live), "b": self._rec(self.root / "gone.mp3")}
        self.assertEqual(set(imports.missing(imp)), {"b"})

    def test_moved_into_subfolder(self):
        new = self.root / "pt.1" / "AHEE Lost Lands 2024.m4a"
        new.parent.mkdir()
        new.write_bytes(b"abc")
        lost = {"a": self._rec(self.root / "AHEE Lost Lands 2024.m4a", 3)}
        result=imports.find_moved(lost,[self.root])
        self.assertEqual(result,{})
        self.assertEqual(result.suggestions,{'a':new})

    def test_case_insensitive_name_match(self):
        new = self.root / "sub" / "SET ONE.MP3"
        new.parent.mkdir()
        new.write_bytes(b"abcd")
        lost = {"a": self._rec(self.root / "Set One.mp3", 4)}
        result=imports.find_moved(lost,[self.root])
        self.assertEqual(result,{})
        self.assertEqual(result.suggestions,{'a':new})

    def test_legacy_renamed_file_is_not_identified_by_unique_size(self):
        new = self.root / "renamed completely.m4a"
        new.write_bytes(b"12345678")
        lost = {"a": self._rec(self.root / "original name.m4a", 8)}
        self.assertEqual(imports.find_moved(lost, [self.root]), {})

    def test_same_name_wrong_size_is_rejected_and_original_record_is_preserved(self):
        new = self.root / "sub" / "set.m4a"
        new.parent.mkdir()
        new.write_bytes(b"different-size")
        lost = {"a": self._rec(self.root / "set.m4a", 3)}
        before=dict(lost['a'])
        result=imports.find_moved(lost,[self.root])
        self.assertEqual(result,{})
        self.assertEqual(result.suggestions,{})
        self.assertEqual(lost['a'],before)

    def test_ambiguous_same_name_no_size_is_skipped(self):
        (self.root / "d1").mkdir(); (self.root / "d2").mkdir()
        (self.root / "d1" / "set.m4a").write_bytes(b"one")
        (self.root / "d2" / "set.m4a").write_bytes(b"twoo")
        lost = {"a": self._rec(self.root / "set.m4a", 0)}  # size unknown
        self.assertEqual(imports.find_moved(lost, [self.root]), {})

    def test_duplicate_copies_pick_shallowest(self):
        (self.root / "deep" / "er").mkdir(parents=True)
        top = self.root / "set.m4a"
        top.write_bytes(b"same")
        (self.root / "deep" / "er" / "set.m4a").write_bytes(b"same")
        lost = {"a": self._rec(self.root / "old" / "set.m4a", 4)}
        self.assertEqual(imports.find_moved(lost,[self.root]),{})
        # Independent prior bytes are necessary even when current copies agree.
        lost['a'][imports.AUDIO_SHA256_KEY]=hashlib.sha256(b'same').hexdigest()
        self.assertEqual(imports.find_moved(lost, [self.root]), {"a": top})

    def test_same_name_and_size_with_different_audio_stays_unresolved(self):
        (self.root / 'one').mkdir(); (self.root / 'two').mkdir()
        first, second = self.root / 'one/set.m4a', self.root / 'two/set.m4a'
        first.write_bytes(b'one!'); second.write_bytes(b'two!')
        lost = {'a': self._rec(self.root / 'gone/set.m4a', 4)}
        self.assertEqual(imports.find_moved(lost, [self.root]), {})
        self.assertEqual(first.read_bytes(), b'one!')
        self.assertEqual(second.read_bytes(), b'two!')

    def test_unique_legacy_name_and_size_remains_a_suggestion_without_hashing_audio(self):
        candidate = self.root / 'set.m4a'; candidate.write_bytes(b'audio')
        lost = {'a': self._rec(self.root / 'gone/set.m4a', 5)}
        with mock.patch.object(imports, '_payload_digest', side_effect=AssertionError('unneeded payload read')):
            result=imports.find_moved(lost,[self.root])
        self.assertEqual(result,{})
        self.assertEqual(result.suggestions,{'a':candidate})

    def test_unstable_duplicate_proof_never_selects_a_path(self):
        (self.root / 'one').mkdir(); (self.root / 'two').mkdir()
        (self.root / 'one/set.m4a').write_bytes(b'same')
        (self.root / 'two/set.m4a').write_bytes(b'same')
        lost = {'a': self._rec(self.root / 'gone/set.m4a', 4)}
        lost['a'][imports.AUDIO_SHA256_KEY]=hashlib.sha256(b'same').hexdigest()
        with mock.patch.object(imports, '_payload_digest', side_effect=['verified', None]):
            self.assertEqual(imports.find_moved(lost, [self.root]), {})

    def test_prior_audio_identity_can_relocate_renamed_file_and_reject_equal_size_impostor(self):
        original=self.root/'original.m4a';original.write_bytes(b'original audio')
        record=self._rec(original,original.stat().st_size)
        record[imports.AUDIO_SHA256_KEY]=hashlib.sha256(original.read_bytes()).hexdigest()
        moved=self.root/'renamed.m4a';original.rename(moved)
        before=dict(record)
        result=imports.find_moved({'a':record},[self.root])
        self.assertEqual(result,{'a':moved});self.assertTrue(result.complete)
        self.assertEqual(result.proofs['a'],imports.relink_file_epoch(moved))
        moved.write_bytes(b'different song')
        self.assertEqual(imports.find_moved({'a':record},[self.root]),{})
        self.assertEqual(record,before)

    def test_recorded_duration_is_required_for_a_legacy_suggestion(self):
        candidate=self.root/'set.wav';_write_wav(candidate,2)
        record=self._rec(self.root/'gone/set.wav',candidate.stat().st_size)
        record['time']=3
        self.assertEqual(imports.find_moved({'a':record},[self.root]).suggestions,{})
        record['time']=2
        result=imports.find_moved({'a':record},[self.root])
        self.assertEqual(result,{})
        self.assertEqual(result.suggestions,{'a':candidate})

    def test_partial_budget_or_unreadable_subtree_cannot_assert_uniqueness(self):
        candidate=self.root/'set.m4a';candidate.write_bytes(b'original audio')
        record=self._rec(self.root/'gone/set.m4a',candidate.stat().st_size)
        record[imports.AUDIO_SHA256_KEY]=hashlib.sha256(candidate.read_bytes()).hexdigest()
        blocked=self.root/'unreadable';blocked.mkdir()
        (blocked/'another.m4a').write_bytes(b'original audio')
        index=imports._index
        with mock.patch.object(imports,'_index',side_effect=lambda roots:index(roots,cap=1)):
            partial=imports.find_moved({'a':record},[self.root])
        self.assertFalse(partial.complete);self.assertEqual(partial,{})
        self.assertEqual(partial.suggestions,{})
        scan=os.scandir
        def guarded(directory):
            if Path(directory)==blocked:raise PermissionError('owned unreadable fixture')
            return scan(directory)
        with mock.patch.object(imports.os,'scandir',side_effect=guarded):
            partial=imports.find_moved({'a':record},[self.root])
        self.assertFalse(partial.complete);self.assertEqual(partial,{})

    def test_prior_hash_never_overrides_known_size_mismatch_or_accepts_symlink(self):
        candidate=self.root/'set.m4a';candidate.write_bytes(b'original audio')
        record=self._rec(self.root/'gone/set.m4a',candidate.stat().st_size+1)
        record[imports.AUDIO_SHA256_KEY]=hashlib.sha256(candidate.read_bytes()).hexdigest()
        self.assertEqual(imports.find_moved({'a':record},[self.root]),{})
        target=self.root/'payload.bin';candidate.rename(target);candidate.symlink_to(target)
        record['size']=target.stat().st_size
        self.assertEqual(imports.find_moved({'a':record},[self.root]),{})

    def test_payload_proof_rejects_a_same_size_path_replacement(self):
        candidate, replacement = self.root / 'set.m4a', self.root / 'replacement.m4a'
        candidate.write_bytes(b'old!'); replacement.write_bytes(b'new!')
        observe = os.fstat
        observations = 0
        def replaced_after_read(fd):
            nonlocal observations
            value = observe(fd)
            observations += 1
            if observations == 2:
                os.replace(replacement, candidate)
            return value
        with mock.patch.object(imports.os, 'fstat', side_effect=replaced_after_read):
            self.assertIsNone(imports._payload_digest(candidate, 4))
        self.assertEqual(candidate.read_bytes(), b'new!')

    def test_hidden_dirs_and_non_audio_ignored(self):
        (self.root / ".Trash").mkdir()
        (self.root / ".Trash" / "set.m4a").write_bytes(b"xx")
        (self.root / "set.txt").write_bytes(b"xx")
        lost = {"a": self._rec(self.root / "set.m4a", 2)}
        self.assertEqual(imports.find_moved(lost, [self.root]), {})

    def test_hidden_subtrees_are_never_opened(self):
        hidden = self.root / '.hidden'; hidden.mkdir()
        (hidden / 'set.mp3').write_bytes(b'audio')
        scan = os.scandir
        def guarded(path):
            self.assertNotEqual(Path(path), hidden)
            return scan(path)
        with mock.patch.object(imports.os, 'scandir', side_effect=guarded):
            self.assertEqual(imports._index([self.root]), ({}, {}, True))

    def test_scan_budget_counts_unrelated_files(self):
        for index in range(10):
            (self.root / f'{index}.txt').write_text('unrelated')
        with mock.patch.object(imports, 'is_audio', wraps=imports.is_audio) as classify:
            self.assertEqual(imports._index([self.root], cap=3), ({}, {}, False))
        self.assertEqual(classify.call_count, 3)

    def test_search_roots_nearest_existing_ancestor(self):
        gone = self.root / "Sets" / "x.m4a"  # Sets/ was renamed away
        keep = self.root / "Other" / "y.m4a"
        keep.parent.mkdir()
        keep.write_bytes(b"x")
        imp = {"a": self._rec(gone), "b": self._rec(keep)}
        roots = imports.search_roots(imp)
        self.assertIn(self.root, roots)          # nearest survivor for x.m4a
        self.assertNotIn(keep.parent, roots)     # contained in root — deduped


class DeviceImport(unittest.TestCase):
    def test_equal_sized_collision_and_occupied_fallback_are_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / 'device' / 'set.mp3'
            source.parent.mkdir()
            source.write_bytes(b'new!')
            artist = root / 'media' / 'Unknown Artist'
            artist.mkdir(parents=True)
            original = artist / source.name
            suffix = hashlib.sha1(os.fsencode(source.resolve())).hexdigest()[:6]
            fallback = artist / f'set_{suffix}.mp3'
            original.write_bytes(b'old!')
            fallback.write_bytes(b'keep')
            with mock.patch('soundbox.source_acquisition.record_metric') as metrics:
                result = imports.copy_from_device([source], artist.parent)
            canonical_bytes = sum(call.args[1] for call in metrics.call_args_list
                                  if call.args[0] == 'canonical_bytes_read')
            self.assertEqual(canonical_bytes, source.stat().st_size)
            self.assertEqual(result, [artist / f'set_{suffix}-2.mp3'])
            self.assertEqual(original.read_bytes(), b'old!')
            self.assertEqual(fallback.read_bytes(), b'keep')
            self.assertEqual(result[0].read_bytes(), b'new!')
            self.assertEqual(source.read_bytes(), b'new!')

    def test_exact_existing_payload_is_reused_without_publication(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / 'set.mp3'
            source.write_bytes(b'exact bytes')
            media = root / 'media'
            first = imports.copy_from_device([source, source], media)
            before = first[0].stat()
            with mock.patch('soundbox.mac_trash.exclusive_move', side_effect=AssertionError('repeat wrote')):
                second = imports.copy_from_device([source], media)
            self.assertEqual(second, first)
            self.assertEqual(first[0].stat().st_mtime_ns, before.st_mtime_ns)
            self.assertEqual(first[0].read_bytes(), source.read_bytes())

    def test_exclusive_name_race_does_not_overwrite_occupant(self):
        from soundbox.mac_trash import exclusive_move
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / 'set.mp3'
            source.write_bytes(b'new!')
            raced = []
            def publish(stage, target):
                if not raced:
                    target.write_bytes(b'keep')
                    raced.append(target)
                exclusive_move(stage, target)
            with mock.patch('soundbox.mac_trash.exclusive_move', side_effect=publish):
                result = imports.copy_from_device([source], root / 'media')
            self.assertEqual(raced[0].read_bytes(), b'keep')
            self.assertNotEqual(result, raced)
            self.assertEqual(result[0].read_bytes(), b'new!')
            self.assertEqual(source.read_bytes(), b'new!')

    def test_symlink_occupant_is_preserved_and_not_reused(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / 'set.mp3'
            source.write_bytes(b'same')
            outside = root / 'outside.mp3'
            outside.write_bytes(b'same')
            artist = root / 'media' / 'Unknown Artist'
            artist.mkdir(parents=True)
            link = artist / source.name
            link.symlink_to(outside)
            result = imports.copy_from_device([source], artist.parent)
            self.assertTrue(link.is_symlink())
            self.assertNotEqual(result, [link])
            self.assertEqual(outside.read_bytes(), b'same')
            self.assertEqual(result[0].read_bytes(), b'same')

    def test_cancel_and_publication_failure_leave_no_partial_payload(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / 'set.mp3'
            source.write_bytes(b'original' * 200000)
            media = root / 'media'
            with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                imports.copy_from_device([source], media, should_cancel=lambda: True)
            self.assertFalse(media.exists())
            with mock.patch('soundbox.mac_trash.exclusive_move', side_effect=OSError('publish refused')):
                with self.assertRaisesRegex(OSError, 'publish refused'):
                    imports.copy_from_device([source], media)
            self.assertEqual(list((media / 'Unknown Artist').iterdir()), [])
            self.assertEqual(source.read_bytes(), b'original' * 200000)

    def test_long_unicode_collision_keeps_valid_bounded_filename(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / (('漢' * 82) + '.mp3')
            source.write_bytes(b'new')
            artist = root / 'media' / 'Unknown Artist'
            artist.mkdir(parents=True)
            (artist / source.name).write_bytes(b'old')
            result = imports.copy_from_device([source], artist.parent)
            self.assertLessEqual(len(os.fsencode(result[0].name)), 255)
            self.assertEqual(result[0].read_bytes(), b'new')
            self.assertEqual((artist / source.name).read_bytes(), b'old')

    def test_cancellation_during_source_capture_removes_only_its_staging(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / 'set.mp3'
            source.write_bytes(b'a' * (3 * 1024 * 1024))
            media = root / 'media'
            def cancel_after_chunk():
                return any(path.stat().st_size for path in media.rglob('set.mp3'))
            with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                imports.copy_from_device([source], media, should_cancel=cancel_after_chunk)
            self.assertEqual(list((media / 'Unknown Artist').iterdir()), [])
            self.assertEqual(source.read_bytes(), b'a' * (3 * 1024 * 1024))

    def test_playlist_order_copies_to_soundbox_media_without_touching_device(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            device = root / "DEVICE"
            media = root / "SoundBox Media"
            music = device / "Music"
            music.mkdir(parents=True)
            first = music / "one.mp3"
            second = music / "two.mp3"
            first.write_bytes(b"one")
            second.write_bytes(b"two")
            playlist = device / "Playlists" / "set.m3u8"
            playlist.parent.mkdir()
            playlist.write_text(
                "#EXTM3U\n/Music/two.mp3\n/Music/one.mp3\n",
                encoding="utf-8")
            before = {
                path.relative_to(device): path.read_bytes()
                for path in device.rglob("*") if path.is_file()
            }
            copied = imports.copy_from_device([playlist], media)
            self.assertEqual([path.name for path in copied],
                             ["two.mp3", "one.mp3"])
            self.assertTrue(all(
                path.parent == media / "Unknown Artist"
                for path in copied))
            after = {
                path.relative_to(device): path.read_bytes()
                for path in device.rglob("*") if path.is_file()
            }
            self.assertEqual(after, before)

    def test_playlist_parent_escape_is_refused_before_copy(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            device = root / "DEVICE"
            media = root / "SoundBox Media"
            playlist = device / "Playlists" / "host.m3u8"
            playlist.parent.mkdir(parents=True)
            outside = root / "private.mp3"
            outside.write_bytes(b"private")
            playlist.write_text("../../private.mp3\n", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "outside.*device"):
                imports.copy_from_device([playlist], media)

            self.assertFalse(media.exists())

    def test_playlist_symlink_escape_is_refused_before_copy(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            device = root / "DEVICE"
            media = root / "SoundBox Media"
            playlist = device / "Playlists" / "host.m3u8"
            playlist.parent.mkdir(parents=True)
            outside = root / "private"
            outside.mkdir()
            (outside / "private.mp3").write_bytes(b"private")
            (device / "Music").symlink_to(outside, target_is_directory=True)
            playlist.write_text("/Music/private.mp3\n", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "outside.*device"):
                imports.copy_from_device([playlist], media)

            self.assertFalse(media.exists())

if __name__ == "__main__":
    unittest.main()

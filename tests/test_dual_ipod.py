"""Composite single-copy dual-boot planner and rollback tests."""

from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock
import wave
from dataclasses import replace
from contextlib import contextmanager
import builtins
import io

from PIL import Image

from clickwheel.ipod import get_ipod_tracks, read_ipod
from clickwheel.ipod.ipod_models import capabilities_for_family_gen
from clickwheel.ipod.itunesdb_writer import (
    ChecksumType,
    PlaylistInfo,
    TrackInfo,
    write_itunesdb,
)

from soundbox.dual_ipod import (
    DUAL_MANIFEST_SCHEMA,
    DualIpodError,
    commit_dual_ipod_sync,
    plan_dual_ipod_sync,
)
from soundbox import dual_ipod, engine, manifest as device_manifest, stock_ipod
from soundbox.library import Library, Playlist, Track
from soundbox.rockbox_media import (
    RockboxArtworkCache,
    RockboxMediaCache,
    _riff_info_values,
)
from soundbox.stock_artwork import StockArtworkCache
from soundbox.stock_ipod_shadow import StockIpodShadowStore
from soundbox.source_verification import SourceVerificationCache
from soundbox.sync import DeviceSession


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _wave(path: Path, frames: int, value: int, width: int = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(width)
        output.setframerate(44_100)
        if width == 2:
            sample = struct.pack("<h", value)
        else:
            sample = int(value).to_bytes(3, "little", signed=True)
        output.writeframes(sample * 2 * frames)


class _ArtCache:
    def __init__(self, values: dict[str, Path]):
        self.values = values

    def image_path(self, track_id: str) -> Path | None:
        return self.values.get(track_id)


class CompositeDriftEfficiencyTests(unittest.TestCase):
    def test_sidecar_cleanup_pins_each_written_directory_once_and_preserves_unrelated_files(self):
        from soundbox.dual_ipod import _clean_exact_appledouble
        from soundbox.sync import DeviceSession
        with tempfile.TemporaryDirectory() as area:
            root = Path(area).resolve()
            session = DeviceSession(root, [])
            paths = set()
            for name in ('Music', 'Playlists'):
                folder = root / name
                folder.mkdir()
                paths.update(Path(name) / str(i) for i in range(1200))
                (folder / '._3').write_bytes(b'Finder')
                (folder / '._unrelated').write_bytes(b'keep')
                (folder / '._4').symlink_to(folder / '._unrelated')
                (folder / '3').write_bytes(b'original')
            with mock.patch.object(session, 'parent_fd', wraps=session.parent_fd) as opened:
                self.assertEqual(_clean_exact_appledouble(session, paths), 2)
                self.assertEqual(opened.call_count, 2)
            for name in ('Music', 'Playlists'):
                folder = root / name
                self.assertFalse((folder / '._3').exists())
                self.assertTrue((folder / '._4').is_symlink())
                self.assertEqual((folder / '._unrelated').read_bytes(), b'keep')
                self.assertEqual((folder / '3').read_bytes(), b'original')


    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.source = self.base / "source.wav"
        self.source.write_bytes(b"read-only status fixture")
        self.target = self.base / "synthetic-device"
        self.target.mkdir()
        # Distinct native identities sharing a file must retain distinct
        # metadata; repeated memberships must retain their exact order.
        self.library = Library({
            "a": Track("a", "First identity", "Fixture", self.source.as_uri()),
            "b": Track("b", "Second identity", "Fixture", self.source.as_uri()),
        }, [Playlist(f"Playlist {index}", [], ["a", "b", "a"], pid=str(index))
            for index in range(12)], self.base / "source.xml")
        device_manifest.save(self.target, {
            "schema": 3,
            "profile": dual_ipod.DUAL_EXPORT_PROFILE,
            "playlists": {
                device_manifest.playlist_key(playlist):
                    dual_ipod.composite_playlist_entry(self.library, playlist)
                for playlist in self.library.playlists},
            "files": {},
            "rockbox_artwork_sides": [116, 160],
        })

    def test_poll_stops_at_first_playlist_io_failure(self):
        import errno
        files = {'/' + key: dict(source=key, kind='playlist', owned=True, size=3)
                 for key in ('first', 'second')}
        catalog = dict(files=files, playlists=dict(first={}, second={}))
        second = self.target / 'second'
        second.write_bytes(b'123')
        self.assertEqual(dual_ipod._changed_managed_playlist_keys(self.target, catalog), {'first'})
        observed = []
        root = self.target.resolve()
        original = Path.stat
        def probe(path, **kwargs):
            if path.parent == root and path.name in ('first', 'second'):
                observed.append(path.name)
                raise OSError(errno.EIO, 'offline')
            return original(path, **kwargs)
        with mock.patch.object(Path, 'stat', probe), self.assertRaises(OSError) as failure:
            dual_ipod._changed_managed_playlist_keys(self.target, catalog)
        self.assertEqual(failure.exception.errno, errno.EIO)
        self.assertEqual(observed, ['first'])

    def test_overlap_reuses_observations_only_within_each_poll(self):
        real_is_file = Path.is_file
        source_checks = []

        def is_file(path):
            if path == self.source:
                source_checks.append(path)
            return real_is_file(path)

        with mock.patch.object(Path, "is_file", is_file), mock.patch.object(
                dual_ipod, "_effective_display_metadata",
                wraps=dual_ipod._effective_display_metadata) as display:
            drift = dual_ipod.composite_device_drift(self.library, self.target)
            self.assertFalse(drift.any())
            self.assertEqual(len(source_checks), 1)
            self.assertEqual(display.call_count, 2)

            source_checks.clear()
            display.reset_mock()
            changed = dual_ipod.composite_device_drift(
                self.library, self.target,
                title_overrides={"b": "Updated second identity"})
            self.assertEqual(len(changed.changed), 12)
            self.assertEqual(len(source_checks), 1)
            self.assertEqual(display.call_count, 2)

        # Cache reuse must not suppress a membership order change.
        self.library.playlists[0].keys = ["a", "a", "b"]
        drift = dual_ipod.composite_device_drift(self.library, self.target)
        self.assertEqual([row[0] for row in drift.changed], ["0"])

    def test_next_poll_rechecks_missing_recreated_and_relocated_sources(self):
        self.assertFalse(dual_ipod.composite_device_drift(
            self.library, self.target).any())
        self.source.unlink()
        self.assertEqual(len(dual_ipod.composite_device_drift(
            self.library, self.target).changed), 12)
        self.source.write_bytes(b"read-only status fixture")
        self.assertFalse(dual_ipod.composite_device_drift(
            self.library, self.target).any())
        self.library.tracks_by_id["b"].location_uri = (
            self.base / "new-missing-location.wav").as_uri()
        self.assertEqual(len(dual_ipod.composite_device_drift(
            self.library, self.target).changed), 12)

    def test_dashboard_capture_is_reused_without_mutating_or_rereading_manifest(self):
        observation = device_manifest.read_composite(self.target)
        before = json.dumps(observation[0], sort_keys=True)
        with mock.patch.object(device_manifest, "read_composite",
                               side_effect=AssertionError("dashboard reread manifest")):
            drift = dual_ipod.composite_device_drift(
                self.library, self.target, captured_manifest=observation)
        self.assertFalse(drift.any())
        self.assertEqual(json.dumps(observation[0], sort_keys=True), before)


class CompositeDedupEfficiencyTests(unittest.TestCase):
    def test_equal_sized_unique_sources_use_linear_digest_comparisons(self):
        class CountedDigest(str):
            comparisons = 0

            def __eq__(self, other):
                type(self).comparisons += 1
                return super().__eq__(other)

            __hash__ = str.__hash__

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tracks = {}
            count = 256
            for index in range(count):
                path = root / f"{index}.wav"
                path.write_bytes(index.to_bytes(4, "little"))
                tracks[str(index)] = Track(str(index), "Same title", "Fixture", path.as_uri())
            duplicate = root / "duplicate.wav"
            duplicate.write_bytes((root / "0.wav").read_bytes())
            tracks["duplicate"] = Track("duplicate", "Different title", "Other", duplicate.as_uri())
            unique_size = root / "unique-size.wav"
            unique_size.write_bytes(b"12345")
            tracks["unique-size"] = Track("unique-size", "Unique size", "Fixture", unique_size.as_uri())
            library = Library(tracks, [], root)
            verifier = SourceVerificationCache(root / "proofs")
            real_verify = verifier.verify

            def verify(*args):
                digest, stat = real_verify(*args)
                return CountedDigest(digest), stat

            with mock.patch.object(verifier, "verify", side_effect=verify) as reads:
                kept = dual_ipod._unique_playlist_tracks(
                    library, [*tracks, "0", "duplicate"], {}, verifier)
            self.assertEqual(kept, [*map(str, range(count)), "unique-size"])
            self.assertEqual(reads.call_count, count + 1)
            self.assertEqual(verifier.bytes_read, (count + 1) * 4)
            self.assertLess(CountedDigest.comparisons, count * 4)


class DualIpodSyncTests(unittest.TestCase):
    def test_native_adopted_custom_retains_device_identity_through_planning_and_rename(self):
        self.playlist.pid='1000';self.playlist.export_key='cust:Original'
        commit_dual_ipod_sync(self._plan())
        before=device_manifest.load_composite(self.ipod)
        self.assertEqual(set(before['playlists']),{'cust:Original'})
        self.playlist.name='Renamed in native library'
        plan=self._plan(reconcile=True)
        commit_dual_ipod_sync(plan)
        after=device_manifest.load_composite(self.ipod)
        self.assertEqual(set(after['playlists']),{'cust:Original'})
        self.assertEqual(after['playlists']['cust:Original']['name'],self.playlist.name)
        self.assertEqual(len(after['files']),len(before['files']))
        self.assertFalse(engine.device_drift(self.library,self.ipod).any())
    @contextmanager
    def _forbid_device_inventory_reads(self, allowed=()):
        roots = [str(self.ipod.absolute()), str(self.ipod.resolve())]
        manifest = device_manifest.load_composite(self.ipod)
        forbidden = {root + key for root in roots
                     for key, row in manifest["files"].items()
                     if row["kind"] in {"shared-stock-media", "rockbox-media", "rockbox-artwork"}}
        forbidden.difference_update(root + key for root in roots for key in allowed)
        music_roots = [root + suffix for root in roots
                       for suffix in ("/Music", "/iPod_Control/Music")]

        def guard(original, scanning=False):
            def call(path, *args, **kwargs):
                if isinstance(path, (str, os.PathLike)):
                    value = os.path.abspath(path)
                    if value in forbidden or (scanning and any(
                            value == root or value.startswith(root + "/") for root in music_roots)):
                        raise AssertionError(f"Unchanged device inventory was inspected: {path}")
                return original(path, *args, **kwargs)
            return call

        with mock.patch("os.stat", guard(os.stat)), mock.patch("os.lstat", guard(os.lstat)), \
                mock.patch("os.scandir", guard(os.scandir, scanning=True)):
            yield

    @contextmanager
    def _forbid_audio_reads(self, paths):
        forbidden = {p.resolve() for p in paths}

        def guard(original):
            def opening(file, mode="r", *args, **kwargs):
                if isinstance(file, (str, os.PathLike)) and (
                        "r" in mode or "+" in mode):
                    if Path(file).resolve() in forbidden:
                        raise AssertionError(f"Unchanged audio was opened: {file}")
                return original(file, mode, *args, **kwargs)
            return opening

        with mock.patch("builtins.open", guard(builtins.open)), \
                mock.patch("io.open", guard(io.open)):
            yield

    def setUp(self):
        dual_pacer = mock.patch.object(dual_ipod, "_pace_classic_usb")
        stock_pacer = mock.patch.object(stock_ipod, "_pace_classic_usb")
        self.dual_usb_pace = dual_pacer.start()
        self.stock_usb_pace = stock_pacer.start()
        self.addCleanup(dual_pacer.stop)
        self.addCleanup(stock_pacer.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.ipod = self.base / "IPOD"
        self.sources = self.base / "sources"
        self.ipod.mkdir()
        self.sources.mkdir()
        (self.ipod / ".rockbox").mkdir()

        self.safe = self.sources / "safe.wav"
        _wave(self.safe, 441, 100)
        existing_media = self.ipod / "iPod_Control/Music/F00/AAAA.wav"
        existing_media.parent.mkdir(parents=True)
        existing_media.write_bytes(self.safe.read_bytes())

        itunes = self.ipod / "iPod_Control/iTunes"
        itunes.mkdir(parents=True)
        capabilities = capabilities_for_family_gen("iPod Video", "5.5th Gen")
        self.assertIsNotNone(capabilities)
        existing = TrackInfo(
            title="Safe",
            artist="Fixture",
            location=":iPod_Control:Music:F00:AAAA.wav",
            size=existing_media.stat().st_size,
            length=10,
            filetype="wav",
            sample_rate=44_100,
            dbid=101,
        )
        self.assertTrue(write_itunesdb(
            str(self.ipod),
            [existing],
            backup=False,
            force_checksum=ChecksumType.NONE,
            playlists=[PlaylistInfo("Existing", [101], playlist_id=202)],
            capabilities=capabilities,
        ))

        self.unsafe = self.sources / "unsafe24.wav"
        _wave(self.unsafe, 882, 200, width=3)
        self.unsupported = self.sources / "notes.xyz"
        self.unsupported.write_bytes(b"not audio")
        self.missing = self.sources / "missing.mp3"
        tracks = {
            "safe": Track("safe", "Safe", "Fixture", self.safe.as_uri()),
            "unsafe": Track(
                "unsafe", "Unsafe 24", "Fixture", self.unsafe.as_uri()),
            "unsupported": Track(
                "unsupported", "Notes", "Fixture", self.unsupported.as_uri()),
            "missing": Track(
                "missing", "Missing", "Fixture", self.missing.as_uri()),
        }
        self.playlist = Playlist(
            "Dual Test", [], list(tracks), pid="dual-test")
        self.library = Library(tracks, [self.playlist], self.sources)

        cover = self.base / "art" / "cover.jpg"
        cover.parent.mkdir()
        Image.new("RGB", (500, 500), (20, 80, 140)).save(
            cover, "JPEG", quality=90, progressive=False)
        self.art_cache = _ArtCache({"safe": cover, "unsafe": cover})
        self.media_cache = RockboxMediaCache(self.base / "rockbox-media")
        self.rockbox_art_cache = RockboxArtworkCache(
            self.base / "rockbox-art")
        self.stock_art_cache = StockArtworkCache(self.base / "stock-art")
        self.stock_shadow_store = StockIpodShadowStore(
            self.base / "stock-shadow")

    def _plan(self, selected=None, **kwargs):
        return plan_dual_ipod_sync(
            self.library,
            list([self.playlist] if selected is None else selected),
            self.ipod,
            model_number="MA446",
            filesystem="msdos",
            rockbox_media_cache=self.media_cache,
            rockbox_art_cache=self.rockbox_art_cache,
            art_cache=self.art_cache,
            stock_art_cache=self.stock_art_cache,
            stock_shadow_store=self.stock_shadow_store,
            identity_key="fixture-device",
            **kwargs,
            usb_family='iPod Video',
        )

    def symlink_collection(self):
        from soundbox.artwork import ArtCache, ArtResult

        link = self.base / "Music Library"
        link.symlink_to(self.sources, target_is_directory=True)
        linked = link / self.safe.name
        self.library.source_kind = "rekordbox-db"
        self.library.source_library_id = "fixture"
        direct = replace(self.library.tracks_by_id["safe"], source_uuid="uuid-A",
                         location_uri=self.safe.resolve().as_uri())
        alias = replace(direct, track_id="alias", source_uuid="uuid-B",
                        source_native_path=str(linked), location_uri=linked.resolve().as_uri())
        self.library.tracks_by_id.update(safe=direct, alias=alias)
        self.playlist.keys = ["safe", "alias", "safe"]
        rows = {tid: dict(track.to_row(), id=tid) for tid, track in self.library.tracks_by_id.items()}
        self.art_cache = ArtCache(self.base / "collection" / "art").for_library(self.library)
        for tid, color, origin in [("alias", "blue", "manual"), ("safe", "red", "auto")]:
            data = io.BytesIO()
            Image.new("RGB", (256, 256), color).save(data, "JPEG")
            self.art_cache.store_ok(tid, ArtResult(data.getvalue(), "image/jpeg", 1.,
                                                  "https://example.test/cover", "Cover"), origin=origin)
        preferred = self.art_cache.canonical_image_path("alias")
        self.assertEqual(self.art_cache.image_path("safe"), preferred)
        return rows, preferred

    def test_symlink_and_direct_records_share_collection_cover_on_both_outputs(self):
        rows, preferred = self.symlink_collection()
        plan = self._plan(display_rows=rows)
        self.assertEqual(plan.stock.shadow_artwork["101"]["source_sha256"], _hash(preferred))
        commit_dual_ipod_sync(plan)
        tracks = get_ipod_tracks(read_ipod(self.ipod))
        self.assertEqual(len(tracks), 1)
        self.assertTrue((self.ipod / "iPod_Control/Artwork/ArtworkDB").is_file())
        manifest = device_manifest.load_composite(self.ipod)
        covers = [path for path, row in manifest["files"].items() if row["kind"] == "rockbox-artwork"]
        self.assertTrue(covers)
        for path in covers:
            self.assertEqual(manifest["files"][path]["source_sha256"], _hash(preferred))
            with Image.open(self.ipod / path.lstrip("/")) as picture:
                self.assertGreater(picture.convert("RGB").getpixel((0, 0))[2], 230)
        drift = dual_ipod.composite_device_drift(self.library, self.ipod, art_cache=self.art_cache,
                                                 display_rows=rows)
        self.assertFalse(drift.changed)
        self.assertFalse(self._plan(display_rows=rows).requires_commit)

    def test_small_playlist_capture_is_reused_only_within_plan(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        relative = next(path for path, row in manifest["files"].items()
                        if row["kind"] == "playlist")
        playlist_path = (self.ipod / relative.lstrip("/")).resolve()
        original_open = Path.open
        opened = []

        def opening(path, *args, **kwargs):
            if path == playlist_path:
                opened.append(path)
            return original_open(path, *args, **kwargs)

        original_fdopen = os.fdopen
        baseline = playlist_path.stat()

        def opening_descriptor(fd, *args, **kwargs):
            if os.path.samestat(os.fstat(fd), baseline):
                opened.append(playlist_path)
            return original_fdopen(fd, *args, **kwargs)

        with mock.patch.object(Path, "open", opening), mock.patch.object(os, "fdopen", opening_descriptor):
            plan = self._plan(reconcile=True, audit_existing=False)
            self.assertFalse(plan.requires_commit)
            self.assertEqual(len(opened), 1)
            # A captured planning read never replaces commit's fresh check.
            playlist_path.write_bytes(playlist_path.read_bytes() + b"# edited\n")
            with self.assertRaisesRegex(DualIpodError, "playlist changed"):
                commit_dual_ipod_sync(plan)

    def test_managed_selection_and_precondition_share_one_manifest_capture(self):
        custom = Playlist("Custom", [], ["unsafe"], pid="cust:custom")
        commit_dual_ipod_sync(self._plan(selected=[self.playlist, custom]))
        expected = device_manifest.load_composite(self.ipod)
        with mock.patch.object(dual_ipod, "_read_existing_manifest",
                               wraps=dual_ipod._read_existing_manifest) as capture:
            plan = plan_dual_ipod_sync(
                self.library, None, self.ipod, model_number="MA446", filesystem="msdos",
                rockbox_media_cache=self.media_cache, rockbox_art_cache=self.rockbox_art_cache,
                art_cache=self.art_cache, stock_art_cache=self.stock_art_cache,
                stock_shadow_store=self.stock_shadow_store, identity_key="fixture-device",
                reconcile=True, extra_playlists=(custom,), expected_manifest=expected,
                audit_existing=False, usb_family='iPod Video')
        self.assertEqual(capture.call_count, 1)
        self.assertFalse(plan.requires_commit)
        self.assertEqual(set(json.loads(plan.manifest_payload)["playlists"]),
                         {"dual-test", "cust:custom"})

    def test_managed_selection_requires_reconcile_and_an_existing_manifest(self):
        for reconcile in (False, True):
            with self.subTest(reconcile=reconcile), self.assertRaisesRegex(
                    DualIpodError, "existing ownership manifest"):
                plan_dual_ipod_sync(
                    self.library, None, self.ipod, model_number="MA446", filesystem="msdos",
                    rockbox_media_cache=self.media_cache, rockbox_art_cache=self.rockbox_art_cache,
                    reconcile=reconcile, usb_family='iPod Video')

    def test_stale_manifest_precondition_refuses_before_media_work(self):
        commit_dual_ipod_sync(self._plan())
        expected = device_manifest.load_composite(self.ipod)
        path = device_manifest.manifest_path(self.ipod)
        changed = {**expected, "generation": expected["generation"] + 1}
        path.write_text(json.dumps(changed))
        before = path.read_bytes()
        with mock.patch.object(self.media_cache, "plan_from_committed",
                               side_effect=AssertionError("stale plan reached media work")), \
                mock.patch.object(DeviceSession, "atomic_write",
                                  side_effect=AssertionError("stale plan wrote device")):
            with self.assertRaisesRegex(DualIpodError, "manifest changed before planning"):
                plan_dual_ipod_sync(
                    self.library, None, self.ipod, model_number="MA446", filesystem="msdos",
                    rockbox_media_cache=self.media_cache, rockbox_art_cache=self.rockbox_art_cache,
                    reconcile=True, expected_manifest=expected, usb_family='iPod Video')
        self.assertEqual(path.read_bytes(), before)

    def test_overlapping_playlist_metadata_scales_with_tracks_and_preserves_order(self):
        playlists = [Playlist(f"Overlap {index}", [], ["safe", "unsafe", "safe"],
                              pid=f"overlap-{index}") for index in range(20)]
        with mock.patch.object(dual_ipod, "_effective_display_metadata",
                               wraps=dual_ipod._effective_display_metadata) as display:
            plan = self._plan(selected=playlists)
        # One desired-display derivation and one signature encoding per track,
        # regardless of repeated references within/across the selected playlists.
        self.assertEqual(display.call_count, 4)
        rows = json.loads(plan.manifest_payload)["playlists"]
        self.assertTrue(all(row["tracks"] == ["safe", "unsafe", "safe"]
                            for row in rows.values()))
        self.assertEqual(len(plan.media_plans), 2)
        self.assertEqual(len(plan.playlists), 20)

    def test_playlist_order_uses_identity_from_initial_read(self):
        initial = self._plan()
        commit_dual_ipod_sync(initial)
        leaf = initial.target / initial.playlists[0].relative_path
        old = leaf.stat().st_mtime - 600
        os.utime(leaf, (old, old))
        read = dual_ipod._read_historical_playlist_identities

        def substitute(*args, **kwargs):
            result = read(*args, **kwargs)
            saved = leaf.rename(leaf.with_suffix('.saved'))
            leaf.write_bytes(saved.read_bytes())
            os.utime(leaf, (old, old))
            return result

        with mock.patch.object(dual_ipod, '_read_historical_playlist_identities', substitute):
            plan = self._plan(reconcile=True)
        before = leaf.stat()
        with self.assertRaisesRegex(DualIpodError, 'playlist changed'):
            commit_dual_ipod_sync(plan)
        self.assertTrue(os.path.samestat(before, leaf.stat()))
        self.assertEqual(before.st_mtime_ns, leaf.stat().st_mtime_ns)

    def test_historical_playlist_rejects_hard_link(self):
        plan = self._plan()
        commit_dual_ipod_sync(plan)
        leaf = plan.target / plan.playlists[0].relative_path
        os.link(leaf, plan.target / 'other.m3u8')
        with self.assertRaisesRegex(DualIpodError, 'regular file'):
            self._plan(reconcile=True)

    def _check_playlist_order_conflict(self, kind, phase):
        initial = self._plan()
        leaf = initial.target / initial.playlists[0].relative_path
        manifest = device_manifest.manifest_path(initial.target)
        if phase == 'published':
            plan = initial
        else:
            commit_dual_ipod_sync(initial)
            old = leaf.stat().st_mtime - 600
            os.utime(leaf, (old, old))
            plan = self._plan(reconcile=True)
            item, = plan.playlists
            self.assertTrue(item.order_changed)
            self.assertFalse(item.changed)

        other = plan.target / 'other.m3u8'
        saved = plan.target / 'saved.m3u8'
        original = plan.playlists[0].payload
        arrivals = []
        def arrive():
            if kind == 'hardlink':
                os.link(leaf, other)
            else:
                other.write_bytes(original)
                leaf.rename(saved)
                if kind == 'identical':
                    os.utime(other, ns=(saved.stat().st_mtime_ns,) * 2)
                    other.rename(leaf)
                else:
                    leaf.symlink_to(os.path.relpath(other, leaf.parent))
            if kind != 'identical':
                self.assertTrue(leaf.samefile(other))
            arrivals.append(leaf.stat())

        write = DeviceSession.atomic_write
        def publish(session, path, data, **options):
            if phase == 'rollback' and path == manifest:
                arrive()
                raise OSError('manifest failure')
            result = write(session, path, data, **options)
            if phase == 'published' and path == leaf:
                arrive()
            return result

        if phase == 'planned':
            arrive()
        with mock.patch.object(DeviceSession, 'atomic_write', publish):
            with self.assertRaises(DualIpodError) as caught:
                commit_dual_ipod_sync(plan)
        before, = arrivals
        self.assertTrue(os.path.samestat(before, leaf.stat()))
        self.assertEqual(before.st_mtime_ns, leaf.stat().st_mtime_ns)
        self.assertEqual(leaf.read_bytes(), original)
        if phase != 'planned':
            self.assertEqual(caught.exception.recovery_status, 'recovery required')

    def test_playlist_order_rejects_identical_arrival(self):
        self._check_playlist_order_conflict('identical', 'planned')

    def test_playlist_order_rejects_hard_link(self):
        self._check_playlist_order_conflict('hardlink', 'planned')

    def test_playlist_order_rejects_symlink(self):
        self._check_playlist_order_conflict('symlink', 'planned')

    def test_playlist_order_rollback_preserves_identical_arrival(self):
        self._check_playlist_order_conflict('identical', 'rollback')

    def test_playlist_order_rollback_preserves_hard_link(self):
        self._check_playlist_order_conflict('hardlink', 'rollback')

    def test_playlist_order_rollback_preserves_symlink(self):
        self._check_playlist_order_conflict('symlink', 'rollback')

    def test_playlist_order_preserves_replaced_publication(self):
        self._check_playlist_order_conflict('identical', 'published')

    def _check_failed_timestamp(self, kind):
        initial = self._plan()
        manifest = device_manifest.manifest_path(initial.target)
        leaf = initial.target / initial.playlists[0].relative_path
        plan = initial
        if kind != 'new':
            commit_dual_ipod_sync(initial)
            if kind == 'order':
                old = int(leaf.stat().st_mtime) - 600
                os.utime(leaf, (old, old))
            else:
                self.playlist.keys = ['unsafe', 'safe']
            plan = self._plan(reconcile=True)
        item, = plan.playlists
        self.assertTrue(item.order_changed)
        self.assertEqual(item.changed, kind != 'order')
        previous = (leaf.read_bytes(), leaf.stat().st_mtime_ns) if leaf.exists() else None
        prior_manifest = manifest.read_bytes() if manifest.exists() else None
        update = os.utime
        stat_fd = os.fstat
        calls = []
        failures = []
        def interrupted(fd):
            if (kind in ('transient', 'persistent') and len(calls) == 1 and fd == calls[0][0]
                    and len(failures) < (2 if kind == 'persistent' else 1)):
                failures.append(fd)
                raise OSError(errno.EAGAIN, 'transient stat')
            return stat_fd(fd)

        def shifted(fd, times=None, **options):
            if not calls and isinstance(fd, int) and os.path.samestat(os.fstat(fd), leaf.stat()):
                update(fd, times if kind in ('transient', 'persistent') else (times[0], times[1] - 30))
                if kind == 'edited':
                    leaf.write_bytes(b'x' * len(item.payload))
                elif kind == 'substituted':
                    leaf.rename(leaf.with_suffix('.moved'))
                    leaf.write_bytes(item.payload)
                calls.append((fd, leaf.stat()))
                return
            return update(fd, **options) if times is None else update(fd, times, **options)

        with mock.patch.object(os, 'utime', shifted), mock.patch.object(os, 'fstat', interrupted), self.assertRaises(
                (DualIpodError, OSError)) as caught:
            commit_dual_ipod_sync(plan)
        (_, changed), = calls
        error = caught.exception
        cause = error.__cause__ or error
        self.assertRegex(str(cause), 'transient stat' if failures else 'timestamp failed verification')
        self.assertEqual(manifest.read_bytes() if manifest.exists() else None, prior_manifest)
        if kind in ('edited', 'substituted', 'persistent'):
            self.assertEqual(error.recovery_status, 'recovery required')
            self.assertTrue(os.path.samestat(changed, leaf.stat()))
            self.assertEqual(leaf.stat().st_mtime_ns, changed.st_mtime_ns)
            self.assertEqual(leaf.read_bytes(), b'x' * len(item.payload) if kind == 'edited' else item.payload)
        else:
            self.assertEqual(caught.exception.recovery_status, 'rolled back')
            self.assertEqual((leaf.read_bytes(), leaf.stat().st_mtime_ns) if leaf.exists() else None, previous)

    def test_failed_timestamp_restores_order(self):
        self._check_failed_timestamp('order')

    def test_failed_timestamp_restores_rewrite(self):
        self._check_failed_timestamp('rewrite')

    def test_failed_timestamp_retires_new_file(self):
        self._check_failed_timestamp('new')

    def test_failed_timestamp_preserves_same_inode_edit(self):
        self._check_failed_timestamp('edited')

    def test_failed_timestamp_preserves_same_bytes_arrival(self):
        self._check_failed_timestamp('substituted')

    def test_failed_timestamp_restores_after_transient_stat(self):
        self._check_failed_timestamp('transient')

    def test_failed_timestamp_preserves_unverified_file(self):
        self._check_failed_timestamp('persistent')

    def test_historical_playlist_stat_fault_is_not_reported_as_missing(self):
        import errno
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        relative = next(path for path, row in manifest['files'].items() if row['kind'] == 'playlist')
        playlist = (self.ipod / relative.lstrip('/')).resolve()
        original_stat = os.stat
        calls = []

        def failed_stat(path, *args, **kwargs):
            if path == playlist or (path == playlist.name and 'dir_fd' in kwargs):
                calls.append(playlist)
                raise OSError(errno.EIO, 'playlist metadata read failed')
            return original_stat(path, *args, **kwargs)

        with mock.patch.object(os, 'stat', failed_stat), self.assertRaises(OSError) as caught:
            dual_ipod._read_historical_playlist_identities(self.ipod, manifest, self.library)
        self.assertEqual(caught.exception.errno, errno.EIO)
        self.assertEqual(calls, [playlist])
        playlist.unlink()
        with self.assertRaisesRegex(DualIpodError, 'playlist is missing'):
            dual_ipod._read_historical_playlist_identities(self.ipod, manifest, self.library)

    def test_managed_playlist_distinguishes_missing_parent_and_disappearing_leaf(self):
        session = DeviceSession(self.ipod, [], create=False)
        playlist = self.ipod / 'Playlists' / 'First.m3u8'

        def capture():
            return dual_ipod._read_managed_playlist(session, '/Playlists/First.m3u8', 'first')

        with self.subTest(step='parent'), self.assertRaises(FileNotFoundError):
            capture()
        playlist.parent.mkdir()
        with self.assertRaisesRegex(DualIpodError, 'playlist is missing') as missing:
            capture()
        self.assertIsInstance(missing.exception.__cause__, FileNotFoundError)

        playlist.write_bytes(b'#EXTM3U\n')
        held = self.base / 'held'
        original_stat = os.stat
        for step in ('before', 'while'):
            def disappear(name, *args, **kwargs):
                if name == playlist.name and 'dir_fd' in kwargs:
                    if step == 'while' and observed:
                        playlist.rename(held)
                    info = original_stat(name, *args, **kwargs)
                    observed.append(info)
                    if step == 'before':
                        playlist.rename(held)
                    return info
                return original_stat(name, *args, **kwargs)

            observed = []
            with self.subTest(step=step), mock.patch.object(os, 'stat', disappear):
                with self.assertRaisesRegex(DualIpodError, f'playlist changed {step} reading') as changed:
                    capture()
                self.assertIsInstance(changed.exception.__cause__, FileNotFoundError)
                self.assertEqual(len(observed), 1)
                self.assertEqual(held.read_bytes(), b'#EXTM3U\n')
            held.rename(playlist)
        self.assertEqual(capture().payload, b'#EXTM3U\n')

    def test_managed_playlist_keeps_descriptor_errors_after_open(self):
        session = DeviceSession(self.ipod, [], create=False)
        playlist = self.ipod / 'First.m3u8'
        playlist.write_bytes(b'#EXTM3U\n')
        original_fdopen = os.fdopen
        for step in ('read', 'close'):
            error = FileNotFoundError(errno.ENOENT, step)

            @contextmanager
            def faulty_stream(fd, *args, **kwargs):
                with original_fdopen(fd, *args, **kwargs) as stream:
                    if step == 'read':
                        stream.read = mock.Mock(side_effect=error)
                    yield stream
                if step == 'close':
                    raise error

            with self.subTest(step=step), mock.patch.object(os, 'fdopen', faulty_stream):
                with self.assertRaises(FileNotFoundError) as caught:
                    dual_ipod._read_managed_playlist(session, '/First.m3u8', 'first')
                self.assertIs(caught.exception, error)
                self.assertEqual(playlist.read_bytes(), b'#EXTM3U\n')

    def test_playlist_replacement_before_open_cannot_supply_unrelated_bytes(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        relative = next(path for path, row in manifest['files'].items() if row['kind'] == 'playlist')
        playlist = (self.ipod / relative.lstrip('/')).resolve()
        other = self.base / 'unrelated'
        other.write_bytes(b'unrelated')
        original_stat = os.stat
        swapped = []

        def redirect(path, *args, **kwargs):
            info = original_stat(path, *args, **kwargs)
            if not swapped and (path == playlist or (path == playlist.name and 'dir_fd' in kwargs)):
                swapped.append(path)
                playlist.rename(playlist.with_suffix('.saved'))
                playlist.symlink_to(other)
            return info

        with mock.patch.object(os, 'stat', redirect), mock.patch.object(
                os, 'fdopen', side_effect=AssertionError('redirected playlist opened')):
            with self.assertRaises(OSError) as caught:
                dual_ipod._read_historical_playlist_identities(self.ipod, manifest, self.library)
        self.assertEqual(len(swapped), 1)
        import errno
        self.assertEqual(caught.exception.errno, errno.ELOOP)
        self.assertEqual(other.read_bytes(), b'unrelated')

    def test_growing_playlist_capture_is_bounded(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        relative = next(path for path, row in manifest["files"].items()
                        if row["kind"] == "playlist")
        playlist_path = (self.ipod / relative.lstrip("/")).resolve()
        original_open = os.fdopen
        reads = []

        def opening(fd, *args, **kwargs):
            stream = original_open(fd, *args, **kwargs)
            if os.path.samestat(os.fstat(fd), playlist_path.stat()):
                with playlist_path.open("ab") as growing:
                    growing.write(b"x" * (dual_ipod._MAX_MANAGED_PLAYLIST_BYTES + 100))
                original_read = stream.read

                def read(size=-1):
                    reads.append(size)
                    return original_read(size)

                stream.read = read
            return stream

        with mock.patch.object(os, "fdopen", opening), self.assertRaisesRegex(
                DualIpodError, "too large"):
            dual_ipod._read_historical_playlist_identities(self.ipod, manifest, self.library)
        self.assertEqual(reads, [dual_ipod._MAX_MANAGED_PLAYLIST_BYTES + 1])

    def test_playlist_parent_redirect_is_rejected_before_payload_read(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        original = self.ipod / "Playlists"
        reserved = self.ipod / "PIONEER"
        original.rename(reserved)
        original.symlink_to(reserved, target_is_directory=True)
        with mock.patch.object(Path, "open", side_effect=AssertionError(
                "redirected playlist payload was opened")):
            with self.assertRaisesRegex(RuntimeError, "reserved for rekordbox/CDJ"):
                dual_ipod._read_historical_playlist_identities(self.ipod, manifest, self.library)
            with self.assertRaisesRegex(RuntimeError, "reserved for rekordbox/CDJ"):
                dual_ipod._changed_managed_playlist_keys(self.ipod, manifest)

    def test_cancel_between_media_files_rolls_back_and_records_outcome(self):
        from threading import Event
        from soundbox.operation_control import operation_scope, OperationCancelled
        plan = self._plan()
        before = _hash(self.ipod / "iPod_Control/iTunes/iTunesDB")
        stop = Event()
        with operation_scope(stop), self.assertRaises(OperationCancelled):
            commit_dual_ipod_sync(plan, on_progress=lambda *_args: stop.set())
        self.assertEqual(_hash(self.ipod / "iPod_Control/iTunes/iTunesDB"), before)
        self.assertFalse((self.ipod / ".soundbox/manifest.json").exists())
        journals = list((self.ipod / ".soundbox/dual-recovery").glob("*/plan.json"))
        self.assertEqual(json.loads(journals[0].read_text())["transaction_state"], "rolled back")
        self.assertFalse(list(self.media_cache.root.rglob("*.wav")))

    def test_cancellation_after_manifest_publication_keeps_committed_result(self):
        from threading import Event
        from soundbox.operation_control import operation_scope
        plan = self._plan()
        stop = Event()
        real_write = DeviceSession.atomic_write

        def write(session, destination, data, **kwargs):
            result = real_write(session, destination, data, **kwargs)
            if destination.name == "manifest.json":
                stop.set()
            return result

        with mock.patch.object(DeviceSession, "atomic_write", write), operation_scope(stop):
            result = commit_dual_ipod_sync(plan)
        self.assertTrue(result.manifest_sha256)
        journal = next((self.ipod / ".soundbox/dual-recovery").glob("*/plan.json"))
        self.assertEqual(json.loads(journal.read_text())["transaction_state"], "committed")

    def test_unchanged_sync_opens_no_source_audio_and_copies_no_media(self):
        commit_dual_ipod_sync(self._plan())
        real_open = Path.open
        sources = {self.safe.resolve(), self.unsafe.resolve()}

        def guarded(path, *args, **kwargs):
            if path.resolve() in sources:
                raise AssertionError("unchanged Sync reopened source audio")
            return real_open(path, *args, **kwargs)

        with mock.patch.object(Path, "open", guarded):
            plan = self._plan(reconcile=True)
            self.assertFalse(plan.requires_commit)
            self.assertFalse(plan.media_copies or plan.stock.copies or plan.file_rewrites)

    def test_plan_and_commit_share_stock_media_and_keep_unsafe_rockbox_only(self):
        before_database = _hash(self.ipod / "iPod_Control/iTunes/iTunesDB")
        before_files = sorted(
            str(path.relative_to(self.ipod)) for path in self.ipod.rglob("*")
            if path.is_file())

        plan = self._plan()

        self.assertEqual(
            sorted(str(path.relative_to(self.ipod)) for path in self.ipod.rglob("*")
                   if path.is_file()),
            before_files,
        )
        self.assertEqual(_hash(self.ipod / "iPod_Control/iTunes/iTunesDB"), before_database)
        self.assertEqual(plan.stock_safe_sources, 1)
        self.assertEqual(plan.rockbox_only_sources, 1)
        self.assertEqual(len(plan.missing), 1)
        self.assertEqual(len(plan.unsupported), 1)
        self.assertEqual(len(plan.media_copies), 1)
        self.assertEqual(len(plan.artwork_copies), 6)
        self.assertEqual(plan.progress_total, 2)
        playlist_text = plan.playlists[0].payload.decode("utf-8")
        self.assertIn("/iPod_Control/Music/F00/AAAA.wav", playlist_text)
        self.assertIn("/Music/Fixture/Unsafe 24/Unsafe 24.wav", playlist_text)
        self.assertNotIn("Missing", playlist_text)
        self.assertNotIn("Notes", playlist_text)
        self.assertIn(
            Path("iPod_Control/Music/F00/AAAA.160x160.bmp"),
            {item.relative_path for item in plan.artwork_copies},
        )
        self.assertIn(
            Path("iPod_Control/Music/F00/AAAA.116x116.bmp"),
            {item.relative_path for item in plan.artwork_copies},
        )
        self.assertIn(
            Path("iPod_Control/Music/F00/AAAA.bmp"),
            {item.relative_path for item in plan.artwork_copies},
        )
        self.assertIn(
            Path("Music/Fixture/Unsafe 24/Unsafe 24.160x160.bmp"),
            {item.relative_path for item in plan.artwork_copies},
        )

        progress = []
        result = commit_dual_ipod_sync(
            plan,
            on_progress=lambda done, total, _label: progress.append(
                (done, total)),
        )

        self.assertEqual(result.copied_media, 1)
        self.assertEqual(result.copied_artwork, 6)
        self.dual_usb_pace.assert_called_once_with()
        self.assertEqual(progress, [(0, 2), (1, 2), (2, 2)])
        database_tracks = get_ipod_tracks(read_ipod(self.ipod))
        self.assertEqual(len(database_tracks), 1)
        self.assertEqual(database_tracks[0]["dbid"], 101)
        rockbox_media = self.ipod / plan.media_copies[0].relative_path
        self.assertTrue(rockbox_media.is_file())
        self.assertNotIn(
            str(plan.media_copies[0].relative_path).replace("/", ":"),
            {str(item.get("location") or "") for item in database_tracks},
        )
        self.assertEqual(
            _riff_info_values(self.ipod / "iPod_Control/Music/F00/AAAA.wav"),
            ("Safe", "Fixture"),
        )
        self.assertEqual(
            _riff_info_values(rockbox_media),
            ("Unsafe 24", "Fixture"),
        )
        manifest = json.loads(
            (self.ipod / ".soundbox/manifest.json").read_text())
        self.assertEqual(manifest["schema"], DUAL_MANIFEST_SCHEMA)
        self.assertTrue(
            manifest["files"]["/iPod_Control/Music/F00/AAAA.wav"]["owned"])
        self.assertEqual(
            manifest["files"][
                "/iPod_Control/Music/F00/AAAA.160x160.bmp"
            ]["playlists"],
            ["dual-test"],
        )
        self.assertEqual((self.ipod / ".rockbox/config.cfg").read_bytes(),
                         b"playlist viewer track display: title from tags\n")

    def test_stock_rejected_wavex_stays_in_rockbox_after_export_and_repeat_sync(self):
        import numpy as np
        import soundfile as sf
        sf.write(self.unsafe, np.arange(1764, dtype=np.int32).reshape(-1, 2) * 256,
                 44_100, format='WAVEX', subtype='PCM_24')
        original = self.unsafe.read_bytes()
        expected, rate = sf.read(self.unsafe, dtype='int32')
        # Warm the actual stock-only negative memo before the composite export.
        # Neither it nor the stock planner's omission can filter Rockbox media.
        self.assertIn('PCM_24', stock_ipod._stock_wav_header_omission(self.unsafe.resolve()))
        plan = self._plan()
        self.assertEqual(plan.stock_safe_sources, 1)
        self.assertEqual(plan.rockbox_only_sources, 1)
        self.assertNotIn(str(self.unsafe.resolve()), plan.stock.source_device_paths)
        self.assertEqual(len(plan.media_copies), 1)
        exported = self.ipod / plan.media_copies[0].relative_path
        self.assertEqual(plan.media_copies[0].relative_path.parts[0], 'Music')
        self.assertIn('/' + plan.media_copies[0].relative_path.as_posix(),
                      plan.playlists[0].payload.decode())
        commit_dual_ipod_sync(plan)
        observed, observed_rate = sf.read(exported, dtype='int32')
        np.testing.assert_array_equal(observed, expected)
        self.assertEqual(observed_rate, rate)
        self.assertEqual(sf.info(exported).subtype, 'PCM_24')
        self.assertEqual(_riff_info_values(exported), ('Unsafe 24', 'Fixture'))
        self.assertEqual(len(get_ipod_tracks(read_ipod(self.ipod))), 1)
        manifest = json.loads((self.ipod / '.soundbox/manifest.json').read_text())
        self.assertEqual(manifest['files']['/' + plan.media_copies[0].relative_path.as_posix()]['kind'],
                         'rockbox-media')
        repeated = self._plan(reconcile=True)
        self.assertFalse(repeated.requires_commit)
        self.assertFalse(repeated.media_copies or repeated.file_rewrites or repeated.stock.copies)
        self.assertTrue(exported.is_file())
        self.assertEqual(self.unsafe.read_bytes(), original)

    def test_sync_sets_playlist_titles_and_preserves_other_firmware_preferences(self):
        config = self.ipod / ".rockbox/config.cfg"
        before = b"tagcache_autoupdate: off\r\nmax files in playlist: 5000\r\nplaylist viewer track display: track name\r\n"
        changed = before + b"shuffle: on\r\n"
        config.write_bytes(changed)
        pending = config.with_name("config.cfg.new")
        pending.write_bytes(b"volume: -30\n")
        first = self._plan()
        self.assertIsNotNone(first.title_display_update)
        commit_dual_ipod_sync(first)
        expected = changed
        self.assertEqual(config.read_bytes(), expected)
        self.assertEqual(pending.read_bytes(),
                         b"volume: -30\nplaylist viewer track display: title from tags\n")
        self.assertFalse(engine.device_drift(self.library, self.ipod).any())
        repeated = self._plan(reconcile=True)
        self.assertIsNone(repeated.title_display_update)
        self.assertFalse(repeated.requires_commit)
        commit_dual_ipod_sync(repeated)
        self.assertEqual(config.read_bytes(), expected)
        self.assertFalse(list(self.ipod.rglob("config.cfg.before")))

    def test_changed_rockbox_preferences_refuse_before_any_media_or_catalog_write(self):
        config = self.ipod / '.rockbox/config.cfg'
        config.write_bytes(b'playlist viewer track display: track name\nvolume: -30\n')
        plan = self._plan()
        config.write_bytes(b'playlist viewer track display: track name\nvolume: -20\n')
        before = {path: path.read_bytes() for path in self.ipod.rglob('*') if path.is_file()}
        with self.assertRaisesRegex(RuntimeError, 'preferences changed after planning'):
            commit_dual_ipod_sync(plan)
        self.assertEqual({path: path.read_bytes() for path in self.ipod.rglob('*') if path.is_file()}, before)

    def test_commit_refuses_same_name_target_replacement_after_plan(self):
        plan = self._plan()
        original = self.base / "original-ipod"
        self.ipod.rename(original)
        self.ipod.mkdir()

        with self.assertRaisesRegex(DualIpodError, "remounted after dry-run"):
            commit_dual_ipod_sync(plan)

        self.assertEqual(list(self.ipod.iterdir()), [])
        self.assertTrue((original / "iPod_Control/iTunes/iTunesDB").is_file())

    def test_plan_reports_monotonic_visible_progress(self):
        events = []

        plan = self._plan(
            on_progress=lambda done, total, label:
            events.append((done, total, label)))

        self.assertIsNotNone(plan)
        self.assertGreater(len(events), 4)
        self.assertEqual(events[0][0], 0)
        self.assertEqual(events[-1][0], events[-1][1])
        self.assertTrue(all(
            current[0] <= following[0]
            and current[1] == following[1]
            for current, following in zip(events, events[1:])
        ))

    def test_delete_plan_verifies_retained_playlists_in_worker_plan(self):
        key = device_manifest.playlist_key(self.playlist)
        expected = dual_ipod.composite_playlist_entry(
            self.library, self.playlist)
        expected["name"] = "Stale name"

        with self.assertRaisesRegex(
                dual_ipod.DualIpodError,
                "pending changes"):
            self._plan(expected_playlist_rows={key: expected})

    def test_no_write_plan_retains_specs_not_full_audio_derivatives(self):
        plan = self._plan()

        self.assertFalse(list(self.media_cache.root.rglob("*.wav")))
        self.assertTrue(plan.media_copies[0].media_plan is not None)
        stock_media = plan.stock.copies + plan.stock.rewrites
        self.assertTrue(stock_media[0].media_plan is not None)
        self.assertEqual(
            plan.media_copies[0].source,
            plan.media_copies[0].media_plan.source,
        )
        self.assertEqual(
            stock_media[0].source,
            stock_media[0].media_plan.source,
        )

    def test_committed_noop_plan_reuses_media_without_derivative_rebuild(self):
        commit_dual_ipod_sync(self._plan())

        with mock.patch.object(
                self.media_cache,
                "plan",
                side_effect=AssertionError("unchanged media was rebuilt"),
        ):
            plan = self._plan(reconcile=True)

        self.assertFalse(plan.requires_commit)

    def test_recognized_rockbox_append_becomes_sync_and_is_adopted_once(self):
        second = Playlist(
            "Device Picks", [], ["unsafe"], pid="device-picks")
        self.library.playlists.append(second)
        commit_dual_ipod_sync(self._plan(selected=[self.playlist, second]))
        manifest = device_manifest.load_composite(self.ipod)
        playlist_path = next(
            self.ipod / device_path.lstrip("/")
            for device_path, row in manifest["files"].items()
            if row.get("kind") == "playlist"
            and row.get("source") == "device-picks"
        )
        safe_device_path = next(
            device_path
            for device_path, row in manifest["files"].items()
            if row.get("kind") == "shared-stock-media"
            and row.get("source") == str(self.safe.resolve())
        )
        with playlist_path.open("a", encoding="utf-8") as output:
            output.write("/<HDD0>" + safe_device_path + "\n")

        drift = engine.device_drift(self.library, self.ipod)
        self.assertIsNotNone(drift)
        self.assertEqual(drift.count(), 1)
        self.assertEqual(drift.changed[0][0], "device-picks")

        plan = self._plan(
            selected=[self.playlist, second],
            reconcile=True,
            adoptable_playlist_keys={"dual-test", "device-picks"},
        )
        self.assertEqual(
            plan.playlist_additions,
            (dual_ipod.DualPlaylistAddition("device-picks", ("safe",)),),
        )
        self.assertFalse(plan.media_copies)
        device_write = next(
            item for item in plan.playlists
            if item.playlist_key == "device-picks")
        # Rockbox's volume-qualified spelling is recognized as the same owned
        # media path, then normalized back to SoundBox's canonical M3U8 form.
        self.assertTrue(device_write.changed)
        commit_dual_ipod_sync(plan)

        updated = device_manifest.load_composite(self.ipod)
        self.assertEqual(
            updated["playlists"]["device-picks"]["tracks"],
            ["unsafe", "safe"],
        )
        second.added_keys = ["safe"]
        self.assertFalse(engine.device_drift(self.library, self.ipod).any())

    def test_duplicate_rockbox_append_is_removed_without_app_addition(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        playlist_path = next(
            self.ipod / device_path.lstrip("/")
            for device_path, row in manifest["files"].items()
            if row.get("kind") == "playlist"
            and row.get("source") == "dual-test"
        )
        safe_device_path = next(
            device_path
            for device_path, row in manifest["files"].items()
            if row.get("kind") == "shared-stock-media"
            and row.get("source") == str(self.safe.resolve())
        )
        with playlist_path.open("a", encoding="utf-8") as output:
            output.write("/<HDD0>" + safe_device_path + "\n")

        drift = engine.device_drift(self.library, self.ipod)
        self.assertEqual(drift.count(), 1)
        plan = self._plan(
            reconcile=True,
            adoptable_playlist_keys={"dual-test"},
        )
        self.assertFalse(plan.playlist_additions)
        playlist_write = plan.playlists[0]
        self.assertTrue(playlist_write.changed)
        self.assertEqual(
            playlist_write.payload.decode("utf-8").count(safe_device_path),
            1,
        )
        commit_dual_ipod_sync(plan)
        self.assertEqual(
            playlist_path.read_text(encoding="utf-8").count(safe_device_path),
            1,
        )
        self.assertFalse(engine.device_drift(self.library, self.ipod).any())

    def _append_device_track(self, identity, source, repeats=1):
        manifest = device_manifest.load_composite(self.ipod)
        playlist_path = next(
            self.ipod / path.lstrip("/")
            for path, row in manifest["files"].items()
            if row.get("kind") == "playlist" and row.get("source") == identity)
        media_path = next(
            path for path, row in manifest["files"].items()
            if row.get("kind") in {"shared-stock-media", "rockbox-media"}
            and row.get("source") == str(source.resolve()))
        with playlist_path.open("a") as handle:
            handle.write(("/<HDD0>" + media_path + "\n") * repeats)
        return playlist_path

    def test_append_survives_removed_baseline_source(self):
        picks = Playlist("Picks", [], ["safe"], pid="cust:Picks")
        commit_dual_ipod_sync(self._plan(selected=[self.playlist, picks]))
        self._append_device_track("cust:Picks", self.unsafe, repeats=2)
        # The old baseline song is gone from the current library.
        del self.library.tracks_by_id["safe"]
        self.safe.unlink()
        plan = self._plan(selected=[self.playlist, picks], reconcile=True,
                          adoptable_playlist_keys={"cust:Picks"})
        self.assertEqual(plan.playlist_additions, (
            dual_ipod.DualPlaylistAddition("cust:Picks", ("unsafe",)),))
        self.assertEqual(plan.playlist_updates, (
            dual_ipod.DualPlaylistUpdate("cust:Picks", ("safe",), ("safe", "unsafe")),))
        self.assertEqual(picks.keys, ["safe"], "planning mutated app membership")
        commit_dual_ipod_sync(plan)
        manifest = device_manifest.load_composite(self.ipod)
        self.assertEqual(manifest["playlists"]["cust:Picks"]["tracks"], ["unsafe"])

    def test_relocated_sources_reuse_owned_media_and_adopt_append(self):
        picks = Playlist("Picks", [], ["safe"], pid="cust:Picks")
        commit_dual_ipod_sync(self._plan(selected=[self.playlist, picks]))
        before = device_manifest.load_composite(self.ipod)
        self._append_device_track("cust:Picks", self.unsafe, repeats=2)
        for key, old in (("safe", self.safe), ("unsafe", self.unsafe)):
            moved = self.sources / ("relocated-" + old.name)
            old.rename(moved)
            self.library.tracks_by_id[key].location_uri = moved.as_uri()
        with mock.patch.object(self.media_cache, "plan",
                               side_effect=AssertionError("unchanged moved audio rebuilt")):
            plan = self._plan(selected=[self.playlist, picks], reconcile=True,
                              adoptable_playlist_keys={"cust:Picks"})
        self.assertFalse(plan.media_copies)
        self.assertFalse(plan.file_rewrites)
        self.assertFalse(plan.stock.rewrites)
        self.assertEqual(plan.playlist_updates[0].after, ("safe", "unsafe"))
        commit_dual_ipod_sync(plan)
        after = device_manifest.load_composite(self.ipod)
        for path, row in before["files"].items():
            if row.get("kind") in {"shared-stock-media", "rockbox-media"}:
                self.assertEqual(after["files"][path]["sha256"], row["sha256"])
                self.assertNotEqual(after["files"][path]["source"], row["source"])
        self.assertEqual(after["playlists"]["cust:Picks"]["tracks"], ["safe", "unsafe"])
        picks.keys = ["safe", "unsafe"]
        self.assertFalse(self._plan(selected=[self.playlist, picks], reconcile=True,
                                   adoptable_playlist_keys={"cust:Picks"}).requires_commit)

    def test_relocated_duplicate_sources_converge_without_duplicate_membership(self):
        alias = self.sources / "safe-copy.wav"
        alias.write_bytes(self.safe.read_bytes())
        self.library.tracks_by_id["alias"] = Track("alias", "Safe", "Fixture", alias.as_uri())
        self.playlist.keys.append("alias")
        commit_dual_ipod_sync(self._plan())
        moved = self.sources / "relocated-safe.wav"
        self.safe.rename(moved)
        alias.unlink()
        for tid in ("safe", "alias"):
            self.library.tracks_by_id[tid].location_uri = moved.as_uri()
        plan = self._plan(reconcile=True, adoptable_playlist_keys={"dual-test"})
        self.assertFalse(plan.media_copies)
        self.assertNotIn("alias", plan.playlist_updates[0].after)
        commit_dual_ipod_sync(plan)
        self.playlist.keys = list(plan.playlist_updates[0].after)
        self.assertFalse(self._plan(reconcile=True,
                                   adoptable_playlist_keys={"dual-test"}).requires_commit)

    def test_relocated_proofs_survive_plan_retry_without_audio_rehash(self):
        commit_dual_ipod_sync(self._plan())
        moved = self.sources / "relocated-safe.wav"
        self.safe.rename(moved)
        self.library.tracks_by_id["safe"].location_uri = moved.as_uri()
        first = self._plan(reconcile=True)
        original_hash = dual_ipod._sha256

        def no_source_read(path):
            if path == moved.resolve():
                self.fail("completed relocation proof was rehashed on retry")
            return original_hash(path)

        with mock.patch.object(dual_ipod, "_sha256", side_effect=no_source_read):
            retry = self._plan(reconcile=True)
        self.assertEqual(first.manifest_payload, retry.manifest_payload)
        self.assertFalse(retry.stock.rewrites)
        commit_dual_ipod_sync(retry)

    def test_unchanged_stock_payload_never_reopens_audio_for_compatibility(self):
        commit_dual_ipod_sync(self._plan())
        original = stock_ipod._stock_media_omission

        def check(path):
            if path == self.safe.resolve():
                self.fail("unchanged manifest-proven stock source was reopened")
            return original(path)

        with mock.patch.object(stock_ipod, "_stock_media_omission", side_effect=check):
            self.assertFalse(self._plan(reconcile=True).requires_commit)

    def test_changed_stock_format_does_not_reuse_old_compatibility(self):
        commit_dual_ipod_sync(self._plan())
        _wave(self.safe, 441, 100, width=3)
        with mock.patch.object(stock_ipod, "_stock_media_omission",
                               wraps=stock_ipod._stock_media_omission) as probe:
            plan = self._plan(reconcile=True)
        self.assertIn(self.safe.name, [call.args[0].name for call in probe.call_args_list])
        self.assertNotIn(self.safe.resolve(), [call.args[0] for call in probe.call_args_list])
        self.assertNotIn(str(self.safe.resolve()), plan.stock.source_device_paths)

    def test_timestamp_only_source_drift_reuses_derivative(self):
        commit_dual_ipod_sync(self._plan())
        stat = self.safe.stat()
        os.utime(self.safe, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        with mock.patch.object(self.media_cache, "plan",
                               side_effect=AssertionError("unchanged bytes rebuilt")):
            plan = self._plan(reconcile=True)
        self.assertFalse(plan.stock.rewrites)
        commit_dual_ipod_sync(plan)
        self.assertFalse(self._plan(reconcile=True).requires_commit)

    def test_local_metadata_churn_keeps_manifest_and_never_opens_audio(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        before = (self.ipod / ".soundbox/manifest.json").read_bytes()
        sources = (self.safe, self.unsafe)
        media_paths = [self.ipod / key.lstrip("/")
                       for key, row in manifest["files"].items()
                       if row["kind"] in {"shared-stock-media", "rockbox-media"}]
        for source in sources:
            source.chmod(0o400)
        with self._forbid_audio_reads([*sources, *media_paths]):
            plan = self._plan(reconcile=True, audit_existing=False)
            self.assertFalse(plan.requires_commit)
            for source in sources:
                source.chmod(0o600)
            commit_dual_ipod_sync(plan)
        self.assertEqual((self.ipod / ".soundbox/manifest.json").read_bytes(), before)

    def test_normal_sync_and_poll_do_not_inspect_unchanged_device_inventory(self):
        commit_dual_ipod_sync(self._plan())
        with self._forbid_device_inventory_reads(), self._forbid_audio_reads([self.safe, self.unsafe]):
            self.assertFalse(engine.device_drift(self.library, self.ipod).any())
            plan = self._plan(reconcile=True, audit_existing=False)
            self.assertFalse(plan.requires_commit)
            commit_dual_ipod_sync(plan)

    def test_custom_dedup_reuses_committed_hashes_without_reading_unchanged_sources(self):
        other = self.sources / "different.wav"
        _wave(other, 441, 1234)
        self.library.tracks_by_id["other"] = Track("other", "Different", "Fixture", other.as_uri())
        self.playlist.keys.append("other")
        commit_dual_ipod_sync(self._plan())
        for path in (self.safe, self.unsafe, other):
            path.chmod(0o400)
        with self._forbid_audio_reads([self.safe, self.unsafe, other]):
            plan = self._plan(reconcile=True, audit_existing=False,
                              adoptable_playlist_keys={"dual-test"})
            self.assertFalse(plan.requires_commit)
            self.assertFalse(plan.playlist_updates)

    def test_incremental_preflight_still_refuses_changed_source_bytes(self):
        commit_dual_ipod_sync(self._plan())
        plan = self._plan(reconcile=True, audit_existing=False,
                          title_overrides={"unsafe": "Changed"})
        before = {p.relative_to(self.ipod): p.read_bytes()
                  for p in self.ipod.rglob("*") if p.is_file()}
        _wave(self.safe, 441, 101)
        with self.assertRaisesRegex(DualIpodError, "source changed after dry-run"):
            commit_dual_ipod_sync(plan)
        self.assertEqual(before, {p.relative_to(self.ipod): p.read_bytes()
                                 for p in self.ipod.rglob("*") if p.is_file()})

    def test_missing_payload_is_reported_by_verify_and_planned_by_repair(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        path = next(self.ipod / key.lstrip("/") for key, row in manifest["files"].items()
                    if row["kind"] == "rockbox-media")
        path.unlink()
        fast = self._plan(reconcile=True, audit_existing=False)
        self.assertFalse(fast.requires_commit)
        self.assertTrue(engine.verify_export(self.ipod)["managed_issues"])
        repair = self._plan(reconcile=True, audit_existing=True)
        self.assertEqual(len(repair.media_copies), 1)
        commit_dual_ipod_sync(repair)
        self.assertFalse(engine.verify_export(self.ipod, deep=True)["managed_issues"])

    def test_deep_verify_checks_composite_bytes_while_sync_trusts_inventory(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        path = next(self.ipod / key.lstrip("/") for key, row in manifest["files"].items()
                    if row["kind"] == "rockbox-media")
        payload = path.read_bytes()
        path.write_bytes(payload[:-1] + bytes([payload[-1] ^ 1]))
        self.assertFalse(self._plan(reconcile=True, audit_existing=False).requires_commit)
        self.assertFalse(engine.verify_export(self.ipod).get("managed_issues"))
        self.assertTrue(any("checksum mismatch" in issue for issue in
                            engine.verify_export(self.ipod, deep=True)["managed_issues"]))

    def test_title_edit_never_reads_unaffected_local_audio_despite_metadata_churn(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        other = next((key, row) for key, row in manifest["files"].items()
                     if row.get("source") == str(self.unsafe.resolve())
                     and row["kind"] == "rockbox-media")
        self.unsafe.chmod(0o400)
        changed_paths = [key for key, row in manifest["files"].items()
                         if row.get("source") == str(self.safe.resolve())]
        with self._forbid_audio_reads([
                self.unsafe, self.ipod / other[0].lstrip("/")]), \
                self._forbid_device_inventory_reads(allowed=changed_paths):
            plan = self._plan(reconcile=True, audit_existing=False,
                              title_overrides={"safe": "Fixed title"})
            self.assertEqual(len(plan.stock.rewrites), 1)
            self.assertEqual(plan.progress_total, 1)
            self.unsafe.chmod(0o600)
            progress = []
            commit_dual_ipod_sync(plan, on_progress=lambda done, total, _label:
                                 progress.append((done, total)))
            self.assertEqual(progress, [(0, 1), (1, 1)])
        after = device_manifest.load_composite(self.ipod)
        self.assertEqual(after["files"][other[0]], other[1])
        with self._forbid_audio_reads([self.safe, self.unsafe]):
            self.assertFalse(self._plan(
                reconcile=True, audit_existing=False,
                title_overrides={"safe": "Fixed title"}).requires_commit)

    def test_fast_sync_adopts_existing_ipod_track_using_playlists_without_audio_reads(self):
        self.playlist.keys = ["safe"]
        other = Playlist("Other", [], ["unsafe"], pid="other")
        self.library.playlists.append(other)
        commit_dual_ipod_sync(self._plan([self.playlist, other]))
        manifest = device_manifest.load_composite(self.ipod)
        media = next(key for key, row in manifest["files"].items()
                     if row["kind"] == "rockbox-media")
        playlist_path = next(self.ipod / key.lstrip("/")
                             for key, row in manifest["files"].items()
                             if row["kind"] == "playlist" and row["source"] == "dual-test")
        with playlist_path.open("a") as handle:
            handle.write(media + "\n")
        with self._forbid_device_inventory_reads(), self._forbid_audio_reads([self.safe, self.unsafe]):
            plan = self._plan([self.playlist, other], reconcile=True, audit_existing=False,
                              adoptable_playlist_keys={"dual-test"})
            self.assertEqual(plan.playlist_additions[0].track_ids, ("unsafe",))
            self.assertFalse(plan.media_copies or plan.stock.copies or plan.stock.rewrites)
            self.playlist.keys.append("unsafe")  # app-side publication precedes commit
            commit_dual_ipod_sync(plan)
        self.assertIn(media, playlist_path.read_text())

    def test_eviction_between_media_and_stock_planning_keeps_verified_compatibility(self):
        commit_dual_ipod_sync(self._plan())
        original = dual_ipod.plan_stock_ipod_sync

        def evict_then_plan(*args, **kwargs):
            stat = self.safe.stat()
            os.utime(self.safe, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
            return original(*args, **kwargs)

        with mock.patch.object(dual_ipod, "plan_stock_ipod_sync", evict_then_plan):
            plan = self._plan(reconcile=True)
        self.assertFalse(plan.stock.rewrites)
        commit_dual_ipod_sync(plan)
        self.assertFalse(self._plan(reconcile=True).requires_commit)

    def test_later_hydration_does_not_revoke_earlier_exact_byte_proof(self):
        plan = self._plan()
        for source in (self.safe, self.unsafe):
            stat = source.stat()
            os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        original = dual_ipod.SourceVerificationCache.verify
        earlier = []

        def verify(cache, path, digest):
            result = original(cache, path, digest)
            for previous in earlier:
                stat = previous.stat()
                os.utime(previous, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
            earlier.append(path)
            return result

        with mock.patch.object(dual_ipod.SourceVerificationCache, "verify", verify):
            result = commit_dual_ipod_sync(plan)
        self.assertTrue(result.manifest_sha256)

    def test_commit_reproves_timestamp_changes_and_publishes_current_baseline(self):
        plan = self._plan()
        for source in (self.safe, self.unsafe):
            stat = source.stat()
            os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        before = plan.manifest_payload
        commit_dual_ipod_sync(plan)
        self.assertEqual(plan.manifest_payload, before, "commit mutated caller's plan")
        self.assertFalse(self._plan(reconcile=True).requires_commit)

    def test_cloud_failure_in_commit_preflight_has_path_and_no_write_outcome(self):
        plan = self._plan()
        stat = self.safe.stat()
        os.utime(self.safe, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        before = {p.relative_to(self.ipod): p.read_bytes()
                  for p in self.ipod.rglob("*") if p.is_file()}
        with mock.patch.object(dual_ipod.SourceVerificationCache, "verify",
                               side_effect=OSError(81, "Need authenticator")):
            with self.assertRaises(DualIpodError) as raised:
                commit_dual_ipod_sync(plan)
        self.assertIn(str(self.safe.resolve()), str(raised.exception))
        self.assertEqual(raised.exception.recovery_status, "not needed")
        self.assertEqual(before, {p.relative_to(self.ipod): p.read_bytes()
                                 for p in self.ipod.rglob("*") if p.is_file()})

    def test_commit_rejects_changed_source_bytes_before_any_device_write(self):
        plan = self._plan()
        before = {p.relative_to(self.ipod): p.read_bytes()
                  for p in self.ipod.rglob("*") if p.is_file()}
        _wave(self.safe, 441, 101)
        with self.assertRaisesRegex(DualIpodError, "source changed after dry-run"):
            commit_dual_ipod_sync(plan)
        after = {p.relative_to(self.ipod): p.read_bytes()
                 for p in self.ipod.rglob("*") if p.is_file()}
        self.assertEqual(after, before)

    def test_commit_rejects_continuing_source_metadata_changes(self):
        plan = self._plan()
        stat = self.safe.stat()
        os.utime(self.safe, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        original = dual_ipod._sha256

        def changing(path):
            digest = original(path)
            if path == self.safe.resolve():
                st = path.stat()
                os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
            return digest

        with mock.patch.object(dual_ipod, "_sha256", side_effect=changing):
            with self.assertRaisesRegex(DualIpodError, "Source changed while verifying"):
                commit_dual_ipod_sync(plan)
        self.assertFalse((self.ipod / ".soundbox/manifest.json").exists())

    def test_overlapping_playlists_probe_each_source_once(self):
        other = Playlist("Overlap", [], list(self.playlist.keys), pid="overlap")
        with mock.patch.object(stock_ipod, "_stock_media_omission",
                               wraps=stock_ipod._stock_media_omission) as probe:
            self._plan(selected=[self.playlist, other])
        sources = [call.args[0] for call in probe.call_args_list]
        self.assertEqual(len(sources), len(set(sources)))

    def test_relocated_changed_audio_is_rewritten_not_reused(self):
        commit_dual_ipod_sync(self._plan())
        moved = self.sources / "relocated-safe.wav"
        self.safe.rename(moved)
        _wave(moved, 441, 101)
        self.library.tracks_by_id["safe"].location_uri = moved.as_uri()
        plan = self._plan(reconcile=True)
        self.assertEqual(len(plan.stock.rewrites), 1)
        commit_dual_ipod_sync(plan)
        self.assertFalse(self._plan(reconcile=True).requires_commit)

    def test_distinct_old_audio_cannot_be_guessed_into_one_relocated_source(self):
        other = self.sources / "other.wav"
        _wave(other, 441, 999)
        self.library.tracks_by_id["other"] = Track("other", "Other", "Fixture", other.as_uri())
        self.playlist.keys.append("other")
        commit_dual_ipod_sync(self._plan())
        self.library.tracks_by_id["other"].location_uri = self.safe.as_uri()
        with self.assertRaisesRegex(DualIpodError, "conflicting managed device files"):
            self._plan(reconcile=True)

    def test_relocated_hydration_rehashes_once_and_rejects_continuing_changes(self):
        commit_dual_ipod_sync(self._plan())
        moved = self.sources / "relocated-safe.wav"
        self.safe.rename(moved)
        self.library.tracks_by_id["safe"].location_uri = moved.as_uri()
        original_hash = dual_ipod._sha256
        for keep_changing in (False, True):
            st = moved.stat()
            os.utime(moved, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
            reads = []

            def hydrate(path):
                digest = original_hash(path)
                if path == moved.resolve():
                    reads.append(path)
                    if len(reads) == 1 or keep_changing:
                        st = path.stat()
                        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
                return digest

            with mock.patch.object(dual_ipod, "_sha256", side_effect=hydrate):
                if keep_changing:
                    with self.assertRaisesRegex(DualIpodError, "Source changed while verifying"):
                        self._plan(reconcile=True)
                else:
                    plan = self._plan(reconcile=True)
                    self.assertFalse(plan.stock.rewrites)
            self.assertEqual(len(reads), 2)

    def test_unreadable_relocated_source_names_file_and_leaves_device_unchanged(self):
        commit_dual_ipod_sync(self._plan())
        before = _hash(self.ipod / ".soundbox/manifest.json")
        moved = self.sources / "relocated-safe.wav"
        self.safe.rename(moved)
        self.library.tracks_by_id["safe"].location_uri = moved.as_uri()
        original_hash = dual_ipod._sha256

        def unavailable(path):
            if path == moved.resolve():
                raise OSError(81, "Need authenticator")
            return original_hash(path)

        with mock.patch.object(dual_ipod, "_sha256", side_effect=unavailable):
            with self.assertRaisesRegex(DualIpodError, "Cannot read source:.*relocated-safe"):
                self._plan(reconcile=True)
        self.assertEqual(_hash(self.ipod / ".soundbox/manifest.json"), before)

    def test_rekordbox_append_is_not_adopted(self):
        commit_dual_ipod_sync(self._plan())
        path = self._append_device_track("dual-test", self.safe)
        before = path.read_bytes()
        with self.assertRaisesRegex(DualIpodError, "only into SoundBox playlists"):
            self._plan(reconcile=True, adoptable_playlist_keys=set())
        self.assertEqual(path.read_bytes(), before)

    def test_custom_exact_duplicates_removed_but_distinct_version_retained(self):
        copy = self.sources / "another-copy.wav"
        copy.write_bytes(self.safe.read_bytes())
        remix = self.sources / "remix.wav"
        _wave(remix, 441, 101)  # Same size/title, different audio.
        self.library.tracks_by_id["copy"] = Track("copy", "Safe", "Fixture", copy.as_uri())
        self.library.tracks_by_id["remix"] = Track("remix", "Safe", "Fixture", remix.as_uri())
        picks = Playlist("Picks", [], ["safe", "safe", "copy", "remix"], pid="cust:Picks")
        plan = self._plan(selected=[picks], adoptable_playlist_keys={"cust:Picks"})
        self.assertEqual(plan.playlist_updates[0].after, ("safe", "remix"))
        self.assertEqual(picks.keys, ["safe", "safe", "copy", "remix"])
        commit_dual_ipod_sync(plan)
        manifest = device_manifest.load_composite(self.ipod)
        self.assertEqual(manifest["playlists"]["cust:Picks"]["tracks"], ["safe", "remix"])

    def test_changed_baseline_reorder_still_fails_closed(self):
        commit_dual_ipod_sync(self._plan())
        path = self._append_device_track("dual-test", self.safe)
        lines = path.read_text().splitlines(keepends=True)
        indices = [i for i, line in enumerate(lines) if line.startswith("/")]
        a, b = indices[:2]
        lines[a], lines[b] = lines[b], lines[a]
        path.write_text("".join(lines))
        with self.assertRaises(DualIpodError):
            self._plan(reconcile=True, adoptable_playlist_keys={"dual-test"})

    def test_unrecognized_rockbox_append_does_not_import(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        playlist_path = next(
            self.ipod / device_path.lstrip("/")
            for device_path, row in manifest["files"].items()
            if row.get("kind") == "playlist"
        )
        with playlist_path.open("a", encoding="utf-8") as output:
            output.write("/Music/Unknown/New Song.wav\n")

        self.assertEqual(engine.device_drift(
            self.library, self.ipod).count(), 1)
        with self.assertRaisesRegex(
                dual_ipod.DualIpodError,
                "automatic device imports are not enabled"):
            self._plan(
                reconcile=True,
                adoptable_playlist_keys={"dual-test"},
            )

    def test_nonprimary_rockbox_volume_does_not_acquire_ownership(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        playlist_path = next(
            self.ipod / device_path.lstrip("/")
            for device_path, row in manifest["files"].items()
            if row.get("kind") == "playlist"
        )
        safe_device_path = next(
            device_path
            for device_path, row in manifest["files"].items()
            if row.get("kind") == "shared-stock-media"
            and row.get("source") == str(self.safe.resolve())
        )
        with playlist_path.open("a", encoding="utf-8") as output:
            output.write("/<HDD1>" + safe_device_path + "\n")

        with self.assertRaisesRegex(
                dual_ipod.DualIpodError, "unrecognized song"):
            self._plan(
                reconcile=True,
                adoptable_playlist_keys={"dual-test"},
            )

    def test_committed_noop_plan_does_not_hash_unchanged_device_artwork(self):
        commit_dual_ipod_sync(self._plan())
        real_verify = dual_ipod._verify_owned_before

        def reject_unchanged_art(root, device_path, row):
            if row.get("kind") == "rockbox-artwork":
                raise AssertionError(
                    f"unchanged artwork was read from the device: {device_path}")
            return real_verify(root, device_path, row)

        with mock.patch(
                "soundbox.dual_ipod._verify_owned_before",
                side_effect=reject_unchanged_art):
            plan = self._plan(reconcile=True)

        self.assertFalse(plan.requires_commit)

    def test_additive_playlist_does_not_rehash_manifest_proven_stock_media(self):
        first = self._plan()
        commit_dual_ipod_sync(first)
        manifest = device_manifest.load_composite(self.ipod)
        stock_path = next(
            self.ipod / device_path.lstrip("/")
            for device_path, row in manifest["files"].items()
            if row.get("kind") == "shared-stock-media"
        )
        second = Playlist(
            "Safe Again", ["GENRES"], ["safe"], pid="safe-again")
        self.library.playlists.append(second)
        real_sha256 = stock_ipod._sha256

        def reject_manifest_proven_media(path):
            if Path(path) == stock_path:
                raise AssertionError(
                    f"manifest-proven stock media was rehashed: {path}")
            return real_sha256(path)

        with mock.patch(
                "soundbox.stock_ipod._sha256",
                side_effect=reject_manifest_proven_media):
            plan = self._plan([second])

        self.assertTrue(plan.requires_commit)
        self.assertEqual(plan.stock_safe_sources, 1)

    def test_source_stat_change_marks_owning_playlist_for_sync(self):
        commit_dual_ipod_sync(self._plan())
        before = self.unsafe.stat()
        os.utime(
            self.unsafe,
            ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000),
        )

        drift = engine.device_drift(self.library, self.ipod)

        self.assertIsNotNone(drift)
        self.assertIn(("dual-test", "Dual Test"), drift.changed)

    def test_legacy_media_profile_marks_owning_playlist_for_sync(self):
        commit_dual_ipod_sync(self._plan())
        manifest_path = device_manifest.manifest_path(self.ipod)
        manifest = device_manifest.load_composite(self.ipod)
        media = next(
            row for row in manifest["files"].values()
            if row.get("kind") in {"shared-stock-media", "rockbox-media"}
        )
        media["media_profile"] = (
            "rockbox-no-embedded-art-normalized-tags-v4")
        manifest_path.write_text(json.dumps(
            manifest, indent=2, sort_keys=True), encoding="utf-8")

        drift = engine.device_drift(self.library, self.ipod)

        self.assertIsNotNone(drift)
        self.assertIn(("dual-test", "Dual Test"), drift.changed)

    def test_native_genre_change_needs_sync_and_keeps_audio(self):
        commit_dual_ipod_sync(self._plan())
        self.library.tracks_by_id["safe"].genre = "House"
        drift = engine.device_drift(self.library, self.ipod)
        self.assertIn(("dual-test", "Dual Test"), drift.changed)
        plan = self._plan(reconcile=True)
        self.assertTrue(plan.requires_commit)
        self.assertFalse(plan.stock.copies)
        commit_dual_ipod_sync(plan)
        self.assertFalse(engine.device_drift(self.library, self.ipod).any())

    def test_previous_title_only_baseline_still_detects_title_changes(self):
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        manifest["playlists"]["dual-test"].pop("catalog_sig")
        device_manifest.manifest_path(self.ipod).write_text(json.dumps(manifest))
        self.assertFalse(engine.device_drift(self.library, self.ipod).any())
        drift = engine.device_drift(self.library, self.ipod, title_overrides={"safe": "Changed"})
        self.assertIn(("dual-test", "Dual Test"), drift.changed)

    def test_effective_title_change_is_drift_and_rewrites_wav_info(self):
        commit_dual_ipod_sync(self._plan())
        clean = engine.device_drift(
            self.library,
            self.ipod,
            title_overrides={"safe": "Safe"},
        )
        self.assertIsNotNone(clean)
        self.assertEqual(clean.count(), 0)

    def test_active_theme_size_gets_exact_art_and_prior_sizes_are_retained(self):
        theme_dir = self.ipod / ".rockbox/wps"
        theme_dir.mkdir(parents=True)
        (theme_dir / "theme.wps").write_text(
            "%Cl(4,4,200,200)%Cd\n", encoding="utf-8")
        config = self.ipod / ".rockbox/config.cfg"
        config.write_text(
            "wps: /.rockbox/wps/theme.wps\n", encoding="utf-8")

        first = self._plan()
        self.assertEqual(len(first.artwork_copies), 8)
        self.assertIn(
            Path("iPod_Control/Music/F00/AAAA.200x200.bmp"),
            {item.relative_path for item in first.artwork_copies},
        )
        commit_dual_ipod_sync(first)
        manifest = device_manifest.load_composite(self.ipod)
        self.assertEqual(manifest["rockbox_artwork_sides"], [200, 160, 116])

        (theme_dir / "new.wps").write_text(
            "%Cl(4,4,180,180)%Cd\n", encoding="utf-8")
        config.write_text(
            config.read_text(encoding="utf-8").replace(
                "theme.wps", "new.wps"),
            encoding="utf-8",
        )
        drift = engine.device_drift(self.library, self.ipod)
        self.assertIsNotNone(drift)
        self.assertIn(
            ("rockbox-theme-art", "Rockbox theme artwork"), drift.changed)

        second = self._plan(reconcile=True)
        self.assertEqual(len(second.artwork_copies), 2)
        self.assertTrue(all(
            item.relative_path.name.endswith(".180x180.bmp")
            for item in second.artwork_copies))
        self.assertFalse(any(
            item.relative_path.name.endswith(".200x200.bmp")
            for item in second.orphan_deletes))

    def test_exact_size_bmp_profile_replaces_owned_legacy_art_paths(self):
        commit_dual_ipod_sync(self._plan())
        manifest_path = device_manifest.manifest_path(self.ipod)
        manifest = device_manifest.load_composite(self.ipod)
        manifest["profile"] = "dual-single-copy-no-embedded-rgb160-tags-v3"
        for row in manifest["playlists"].values():
            row["export_profile"] = manifest["profile"]
            row.pop("metadata_sig", None)

        rewritten_files = {}
        legacy_paths = []
        for device_path, row in manifest["files"].items():
            if row.get("kind") != "rockbox-artwork":
                rewritten_files[device_path] = row
                continue
            current = self.ipod / device_path.lstrip("/")
            legacy = current.with_name(current.name + ".legacy.jpg")
            current.rename(legacy)
            legacy_device_path = "/" + str(legacy.relative_to(self.ipod))
            rewritten_files[legacy_device_path] = row
            legacy_paths.append(legacy)
        manifest["files"] = rewritten_files
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True))

        plan = self._plan(reconcile=True)
        self.assertEqual(len(plan.artwork_copies), 6)
        self.assertEqual(sum(
            item.kind == "rockbox-artwork" for item in plan.orphan_deletes), 6)
        commit_dual_ipod_sync(plan)
        self.assertTrue(all(not path.exists() for path in legacy_paths))
        migrated = device_manifest.load_composite(self.ipod)
        artwork_paths = {
            path for path, row in migrated["files"].items()
            if row.get("kind") == "rockbox-artwork"
        }
        self.assertEqual(len(artwork_paths), 6)
        self.assertTrue(any(path.endswith("AAAA.bmp") for path in artwork_paths))
        self.assertTrue(any(
            path.endswith("Unsafe 24.bmp") for path in artwork_paths))

        titles = {"safe": "Visible edited title"}
        drift = engine.device_drift(
            self.library,
            self.ipod,
            title_overrides=titles,
        )
        self.assertIsNotNone(drift)
        self.assertEqual(drift.count(), 1)

        changed = self._plan(
            title_overrides=titles,
            reconcile=True,
        )
        self.assertTrue(changed.requires_commit)
        self.assertEqual(len(changed.stock.rewrites), 1)
        commit_dual_ipod_sync(changed)
        self.assertEqual(
            _riff_info_values(self.ipod / "iPod_Control/Music/F00/AAAA.wav"),
            ("Visible edited title", "Fixture"),
        )
        clean = engine.device_drift(
            self.library,
            self.ipod,
            title_overrides=titles,
        )
        self.assertIsNotNone(clean)
        self.assertEqual(clean.count(), 0)

    def test_manifest_failure_rolls_back_stock_and_all_new_rockbox_files(self):
        before_database = _hash(self.ipod / "iPod_Control/iTunes/iTunesDB")
        before_media = _hash(self.ipod / "iPod_Control/Music/F00/AAAA.wav")
        config = self.ipod / ".rockbox/config.cfg"
        config.write_bytes(b"tagcache_autoupdate: off\nmax files in playlist: 5000\n")
        before_config = config.read_bytes()
        plan = self._plan()
        real_write = DeviceSession.atomic_write

        def fail_manifest(session, destination, data, **kwargs):
            if Path(destination).name == "manifest.json":
                saved=list((self.ipod/'.soundbox/stock-ipod-recovery').glob('*/iTunesDB.before'))
                self.assertTrue(saved,'Inner stock rollback must survive until the entire composite commit')
                self.assertTrue(any(_hash(path)==before_database for path in saved))
                raise OSError("injected manifest failure")
            return real_write(session, destination, data, **kwargs)

        with mock.patch.object(DeviceSession, "atomic_write", fail_manifest):
            with self.assertRaisesRegex(OSError, "injected manifest failure"):
                commit_dual_ipod_sync(plan)

        self.assertEqual(_hash(self.ipod / "iPod_Control/iTunes/iTunesDB"), before_database)
        self.assertEqual(_hash(self.ipod / "iPod_Control/Music/F00/AAAA.wav"), before_media)
        self.assertFalse((self.ipod / ".soundbox/manifest.json").exists())
        self.assertEqual(config.read_bytes(), before_config)
        for item in plan.media_copies + plan.artwork_copies:
            self.assertFalse((self.ipod / item.relative_path).exists())
        for item in plan.playlists:
            self.assertFalse((self.ipod / item.relative_path).exists())
        self.assertFalse(list((self.ipod/'.soundbox').rglob('*.before')))

    def test_completed_later_rollback_receipt_is_clean_but_unfinished_or_unknown_markers_stay_guarded(self):
        commit_dual_ipod_sync(self._plan())
        original_name=self.playlist.name;original_keys=list(self.playlist.keys)
        source=self.sources/'later.wav';_wave(source,441,321,width=3)
        self.library.tracks_by_id['later']=Track('later','Later track','Fixture',source.as_uri())
        self.playlist.keys.append('later');self.playlist.name='Changed later generation'
        later=self._plan(reconcile=True);self.assertTrue(later.requires_commit)
        self.assertTrue(later.media_copies)
        def fail_stock(*_args,**_kwargs):
            self.assertTrue(all((self.ipod/item.relative_path).is_file() for item in later.media_copies))
            raise OSError('Generated later-generation failure')
        with mock.patch.object(dual_ipod,'commit_stock_ipod_sync',side_effect=fail_stock):
            with self.assertRaisesRegex(OSError,'later-generation failure'):commit_dual_ipod_sync(later)
        self.playlist.name=original_name;self.playlist.keys=original_keys;self.library.tracks_by_id.pop('later')
        self.assertTrue(all(not (self.ipod/item.relative_path).exists() for item in later.media_copies))
        manifest,raw=device_manifest.read_composite(self.ipod.resolve())
        baseline=hashlib.sha256(raw).hexdigest()
        candidates=list((self.ipod/'.soundbox/dual-recovery').glob(f'*-{baseline[:12]}/plan.json'))
        self.assertEqual(len(candidates),1);receipt=candidates[0]
        completed=json.loads(receipt.read_bytes())
        self.assertEqual(completed['transaction_state'],'rolled back')
        self.assertTrue(completed['payload_retirement']['complete'])
        self.assertIsNone(dual_ipod._matching_interrupted_recovery(self.ipod.resolve(),manifest,baseline,{}))
        self.assertFalse(engine.device_drift(self.library,self.ipod).any())
        self.assertFalse(self._plan(reconcile=True).requires_commit)
        for marker,state in (({**completed['payload_retirement'],'complete':False},'executing'),
                             ({'format':'unrecognized','complete':True},'rolled back'),
                             (completed['payload_retirement'],'executing')):
            with self.subTest(marker=marker,state=state):
                receipt.write_text(json.dumps({**completed,'payload_retirement':marker,'transaction_state':state}))
                self.assertEqual(dual_ipod._matching_interrupted_recovery(self.ipod.resolve(),manifest,baseline,{}),receipt.parent.resolve())
                self.assertIn('interrupted-transaction',[key for key,_name in engine.device_drift(self.library,self.ipod).changed])

    def test_completed_composite_keeps_only_metadata_and_does_not_rehash_new_payloads(self):
        plan=self._plan();new_paths={(self.ipod/item.relative_path).resolve() for item in plan.media_copies+plan.artwork_copies}
        original=dual_ipod._sha256
        def hashed(path):
            if Path(path) in new_paths:raise AssertionError('Redundant new-copy device readback')
            return original(path)
        with mock.patch.object(dual_ipod,'_sha256',side_effect=hashed):result=commit_dual_ipod_sync(plan)
        self.assertEqual(result.cleanup_failures,())
        self.assertFalse(list((self.ipod/'.soundbox').rglob('*.before')))
        self.assertFalse(list((self.ipod/'.soundbox').rglob('Play Counts.consumed')))
        for path in (self.ipod/'.soundbox/stock-ipod-recovery').glob('*/plan.json'):
            self.assertTrue(json.loads(path.read_bytes())['payload_retirement']['complete'])
        for path in (self.ipod/'.soundbox/dual-recovery').glob('*/plan.json'):
            self.assertTrue(json.loads(path.read_bytes())['payload_retirement']['complete'])

    def test_new_copy_exclusive_publication_preserves_a_late_foreign_occupant(self):
        plan=self._plan();wanted=(self.ipod/plan.media_copies[0].relative_path).resolve()
        original=DeviceSession.atomic_copy_verified
        @contextmanager
        def occupied(session,source,destination,**kwargs):
            if destination==wanted:
                destination.parent.mkdir(parents=True,exist_ok=True);destination.write_bytes(b'foreign occupant')
            with original(session,source,destination,**kwargs) as receipt:yield receipt
        with mock.patch.object(DeviceSession,'atomic_copy_verified',occupied):
            with self.assertRaises(FileExistsError):commit_dual_ipod_sync(plan)
        self.assertEqual(wanted.read_bytes(),b'foreign occupant')
        self.assertFalse((self.ipod/'.soundbox/manifest.json').exists())
        self.assertFalse(list(self.ipod.rglob('*.sbpart')))

    def test_late_foreign_replacement_is_retained_and_reports_incomplete_rollback(self):
        plan=self._plan();wanted=self.ipod/plan.media_copies[0].relative_path
        original=DeviceSession.atomic_write
        def fail_manifest(session,destination,data,**kwargs):
            if Path(destination).name=='manifest.json':
                replacement=wanted.with_suffix('.foreign');replacement.write_bytes(b'foreign replacement')
                replacement.replace(wanted)
                raise OSError('Generated late manifest failure')
            return original(session,destination,data,**kwargs)
        with mock.patch.object(DeviceSession,'atomic_write',fail_manifest):
            with self.assertRaises(DualIpodError) as error:commit_dual_ipod_sync(plan)
        self.assertEqual(error.exception.recovery_status,'recovery required')
        self.assertEqual(wanted.read_bytes(),b'foreign replacement')
        self.assertTrue(list((self.ipod/'.soundbox/stock-ipod-recovery').glob('*/iTunesDB.before')))

    def test_reconcile_plan_does_not_stream_managed_device_audio(self):
        commit_dual_ipod_sync(self._plan())
        real_dual_hash = __import__(
            "soundbox.dual_ipod", fromlist=["_sha256"])._sha256
        real_stock_hash = stock_ipod._sha256

        def forbid_device_audio(real_hash):
            def guarded(path):
                candidate = Path(path)
                if (
                    candidate.is_relative_to(self.ipod)
                    and candidate.suffix.lower() in {".mp3", ".wav"}
                ):
                    raise AssertionError(
                        f"planner streamed managed device audio: {candidate}")
                return real_hash(candidate)
            return guarded

        with (
            mock.patch(
                "soundbox.dual_ipod._sha256",
                side_effect=forbid_device_audio(real_dual_hash),
            ),
            mock.patch(
                "soundbox.stock_ipod._sha256",
                side_effect=forbid_device_audio(real_stock_hash),
            ),
        ):
            plan = plan_dual_ipod_sync(
                self.library,
                [self.playlist],
                self.ipod,
                model_number="MA446",
                filesystem="msdos",
                rockbox_media_cache=self.media_cache,
                rockbox_art_cache=self.rockbox_art_cache,
                art_cache=self.art_cache,
                stock_art_cache=self.stock_art_cache,
                stock_shadow_store=self.stock_shadow_store,
                identity_key="fixture-device",
                title_overrides={
                    "safe": "Safe renamed",
                    "unsafe": "Unsafe renamed",
                },
                reconcile=True,
                usb_family='iPod Video',
            )

        self.assertEqual(len(plan.stock.rewrites), 1)
        self.assertEqual(
            sum(item.kind == "rockbox-media" for item in plan.file_rewrites),
            1,
        )
        result = commit_dual_ipod_sync(plan)
        self.assertFalse(list(
            (result.stock.recovery_directory / "media").rglob("*.before")))
        dual_recovery = self.ipod / ".soundbox/dual-recovery"
        self.assertFalse([
            path for path in dual_recovery.rglob("*.before")
            if "/files/Music/" in str(path).replace("\\", "/")
        ])
    def test_incremental_playlist_add_accumulates_then_repeats_as_noop(self):
        first = self._plan()
        commit_dual_ipod_sync(first)

        safe_two = self.sources / "safe-two.wav"
        unsafe_two = self.sources / "unsafe-two.wav"
        _wave(safe_two, 661, 300)
        _wave(unsafe_two, 771, 400, width=3)
        self.library.tracks_by_id.update({
            "safe-two": Track(
                "safe-two", "Safe Two", "Fixture", safe_two.as_uri()),
            "unsafe-two": Track(
                "unsafe-two", "Unsafe Two", "Fixture", unsafe_two.as_uri()),
        })
        second_playlist = Playlist(
            "Second Test", [], ["safe-two", "unsafe-two"], pid="second-test")
        self.library.playlists.append(second_playlist)

        second = self._plan([second_playlist])
        self.assertEqual(second.generation, 2)
        self.assertEqual(len(second.playlists), 2)
        self.assertEqual(
            sum(item.changed for item in second.playlists), 1)
        self.assertEqual(second.stock_safe_sources, 2)
        self.assertEqual(second.rockbox_only_sources, 2)
        self.assertEqual(len(second.stock.copies), 1)
        self.assertEqual(len(second.media_copies), 1)
        commit_dual_ipod_sync(second)

        manifest = json.loads(
            (self.ipod / ".soundbox/manifest.json").read_text())
        self.assertEqual(manifest["generation"], 2)
        self.assertEqual(
            manifest["playlist_order"], ["dual-test", "second-test"])
        database_tracks = get_ipod_tracks(read_ipod(self.ipod))
        self.assertEqual(len(database_tracks), 2)
        playlist_paths = {
            row["source"]: self.ipod / path.lstrip("/")
            for path, row in manifest["files"].items()
            if row["kind"] == "playlist"
        }
        second_text = playlist_paths["second-test"].read_text()
        self.assertIn("/iPod_Control/Music/", second_text)
        self.assertIn("/Music/Fixture/Unsafe Two/Unsafe Two.wav", second_text)
        self.assertTrue(playlist_paths["dual-test"].is_file())

        unchanged = self._plan([second_playlist])
        self.assertEqual(unchanged.generation, 2)
        self.assertFalse(unchanged.requires_commit)
        self.assertFalse(unchanged.stock.requires_commit)
        self.assertFalse(any(item.changed for item in unchanged.playlists))

    def test_device_playlist_names_use_leaf_and_refuse_duplicate_names(self):
        unique = [
            Playlist("Dubstep", ["GENRES"], [], pid="dubstep"),
            Playlist("House", ["GENRES"], [], pid="house"),
        ]
        self.assertEqual(
            dual_ipod._device_playlist_names(unique),
            ["Dubstep", "House"],
        )

        duplicated = [
            Playlist("Warmup", ["HOUSE"], [], pid="house-warmup"),
            Playlist("Warmup", ["DUBSTEP"], [], pid="dubstep-warmup"),
        ]
        with self.assertRaisesRegex(DualIpodError, 'must be unique'):
            dual_ipod._device_playlist_names(duplicated)

    def test_numbered_device_names_sort_numerically_past_nine_and_preserve_real_prefixes(self):
        from soundbox.playlist_names import numbered_playlist_names
        names=['1. Intro', *[f'Playlist {i}' for i in range(2,13)]]
        numbered=numbered_playlist_names(names)
        self.assertEqual(numbered[0],'01. 1. Intro')
        self.assertEqual(numbered[-1],'12. Playlist 12')
        self.assertEqual(sorted(numbered),numbered)

    def test_legacy_clean_native_and_hyphen_catalogue_names_migrate_without_audio_copies(self):
        calls=[]
        def legacy(names):
            rows=list(names);calls.append(rows)
            return rows if len(calls)==1 else [f'{i:02d} - {name}' for i,name in enumerate(rows,1)]
        with mock.patch('soundbox.playlist_names.numbered_playlist_names',side_effect=legacy):
            legacy_plan=self._plan()
        commit_dual_ipod_sync(legacy_plan)
        manifest_path=self.ipod/'.soundbox/manifest.json'
        legacy_manifest=json.loads(manifest_path.read_text())
        for row in legacy_manifest['playlists'].values():row.pop('native_device_name',None)
        manifest_path.write_text(json.dumps(legacy_manifest))
        media={str(path):path.read_bytes() for path in (self.ipod/'iPod_Control/Music').rglob('*') if path.is_file()}
        media.update({str(path):path.read_bytes() for path in (self.ipod/'Music').rglob('*') if path.is_file()})
        migrated=self._plan(reconcile=True)
        self.assertEqual(migrated.stock.copies,());self.assertEqual(migrated.stock.rewrites,())
        self.assertEqual(migrated.media_copies,());self.assertEqual(migrated.file_rewrites,())
        self.assertEqual(migrated.playlists[0].relative_path,Path('Playlists/1. Dual Test.m3u8'))
        commit_dual_ipod_sync(migrated)
        self.assertEqual({name:Path(name).read_bytes() for name in media},media)
        manifest=device_manifest.load_composite(self.ipod)
        row=manifest['playlists']['dual-test']
        self.assertEqual(row['device_name'],'Dual Test')
        self.assertEqual(row['native_device_name'],'1. Dual Test')
        self.assertFalse((self.ipod/'Playlists/01 - Dual Test.m3u8').exists())
        self.assertIn('1. Dual Test',{row.get('Title') for row in read_ipod(self.ipod).get('mhlp',())})
        self.assertFalse(self._plan(reconcile=True).requires_commit)

    def test_commit_song_events_use_original_names_and_one_total_across_both_media_stores(self):
        from threading import Event
        from soundbox.operation_control import operation_scope
        plan=self._plan();events=[]
        expected=[item.source.name for item in plan.media_copies if item.kind=='rockbox-media']
        expected += [item.source.name for item in plan.file_rewrites if item.kind=='rockbox-media']
        expected += [item.source.name for item in plan.stock.copies+plan.stock.rewrites]
        with operation_scope(Event(),lambda *event:events.append(event)):
            commit_dual_ipod_sync(plan)
        starts=[event[1:] for event in events if event[0]=='iPod song']
        verified=[event[1:] for event in events if event[0]=='iPod song verified']
        self.assertEqual(starts,[(i,len(expected),name) for i,name in enumerate(expected,1)])
        self.assertEqual(verified,starts)
        self.assertTrue(all(not name.startswith('AAAA') for _,_,name in starts))

    def test_explicit_order_save_changes_only_native_titles_order_and_playlist_files_with_history_preserved(self):
        from soundbox.stock_ipod_native_preserve import _datasets
        from tests.support.ipod import play_counts
        commit_dual_ipod_sync(self._plan())
        second=Playlist('Second Test',[],['safe'],pid='second-test')
        self.library.playlists.append(second)
        commit_dual_ipod_sync(self._plan([second]))
        counts=self.ipod/'iPod_Control/iTunes/Play Counts'
        history=play_counts([(2,1,80,12000)]*len(get_ipod_tracks(read_ipod(self.ipod))))
        counts.write_bytes(history);counts_epoch=(counts.stat().st_ino,counts.stat().st_mtime_ns)
        config=self.ipod/'.rockbox/config.cfg'
        config.write_bytes(b'# User setting\nplaylist viewer track display: full path\nvolume: -10\n')
        before=device_manifest.load_composite(self.ipod)
        database=self.ipod/'iPod_Control/iTunes/iTunesDB'
        native_before=database.read_bytes()
        broad=self._plan([second,self.playlist],reconcile=True,respect_selected_order=True,
            expected_manifest=before,expected_playlist_rows=before['playlists'],playlist_order_only=True)
        narrowed=broad
        self.assertIsNone(narrowed.title_display_update)
        self.assertTrue(narrowed.stock.preserve_play_counts)
        commit_dual_ipod_sync(narrowed)
        self.assertEqual(counts.read_bytes(),history)
        self.assertEqual((counts.stat().st_ino,counts.stat().st_mtime_ns),counts_epoch)
        self.assertEqual(config.read_bytes(),b'# User setting\nplaylist viewer track display: full path\nvolume: -10\n')
        old=_datasets(native_before)[1];new=_datasets(database.read_bytes())[1]
        for kind in old:
            if kind not in {2,3}:self.assertEqual(old[kind],new[kind])
        self.assertEqual([row.get('Title') for row in read_ipod(self.ipod).get('mhlp',()) if row.get('Title') in
            {'1. Second Test','2. Dual Test'}],['1. Second Test','2. Dual Test'])

    def test_captured_order_save_renews_comparison_links_against_preserved_native_payload(self):
        from soundbox.ipod_export_witness import verify_export_witness
        rows={tid:dict(track.to_row(),id=tid) for tid,track in self.library.tracks_by_id.items()}
        first=commit_dual_ipod_sync(self._plan(display_rows=rows))
        second=Playlist('Second Test',[],['safe'],pid='second-test')
        self.library.playlists.append(second)
        added=commit_dual_ipod_sync(self._plan([second],display_rows=rows,
            catalog_witness=first.stock.catalog_witness))
        before=device_manifest.load_composite(self.ipod)
        plan=self._plan([second,self.playlist],reconcile=True,respect_selected_order=True,
            expected_manifest=before,expected_playlist_rows=before['playlists'],playlist_order_only=True,
            display_rows=rows,catalog_witness=added.stock.catalog_witness)
        self.assertIsNotNone(plan.stock.catalog_witness)
        self.assertEqual(plan.stock.catalog_witness.database_sha256,
                         hashlib.sha256(plan.stock.rendered_database).hexdigest(),
                         'Order Save retained the broader renderer comparison digest')
        verify_export_witness(plan.stock.catalog_witness,plan.stock.rendered_database,
                              plan.stock.catalog_witness.artwork_database_sha256)
        result=commit_dual_ipod_sync(plan)
        self.assertEqual(result.stock.catalog_warning,'')
        witness=result.stock.catalog_witness
        self.assertIsNotNone(witness)
        actual=(self.ipod/'iPod_Control/iTunes/iTunesDB').read_bytes()
        verify_export_witness(witness,actual,witness.artwork_database_sha256)
        native={row['Title']:int(row['playlistID']) for row in read_ipod(self.ipod)['mhlp']}
        self.assertEqual({row.name:row.device_playlist_id for row in witness.bindings},
            {name:native[name] for name in ('1. Second Test','2. Dual Test')})

    def test_folder_adds_shared_file_alias_with_identical_separate_art_without_reexporting_audio(self):
        import shutil
        commit_dual_ipod_sync(self._plan())
        alias=replace(self.library.tracks_by_id['safe'],track_id='alias')
        self.library.tracks_by_id['alias']=alias
        image=self.base/'art/alias.jpg';shutil.copy2(self.art_cache.values['safe'],image)
        self.art_cache.values['alias']=image
        child=Playlist('Another child',[],['alias'],pid='alias-child')
        self.library.playlists.append(child)
        rows={tid:dict(track.to_row(),id=tid) for tid,track in self.library.tracks_by_id.items()}
        before=device_manifest.load_composite(self.ipod)
        audio={self.ipod/path.lstrip('/'): (self.ipod/path.lstrip('/')).read_bytes()
            for path,row in before['files'].items() if row['kind'] in {'shared-stock-media','rockbox-media'}}
        try:
            plan=self._plan([self.playlist,child],display_rows=rows)
        except stock_ipod.StockIpodError as exc:
            if 'different metadata or artwork' not in str(exc):
                raise
            self.fail('Folder export rejected identical artwork under different library-entry filenames')
        self.assertFalse(plan.stock.copies);self.assertFalse(plan.stock.rewrites)
        self.assertFalse(plan.media_copies);self.assertFalse(plan.file_rewrites)
        commit_dual_ipod_sync(plan)
        self.assertEqual({path:path.read_bytes() for path in audio},audio)
        after=device_manifest.load_composite(self.ipod)
        native={row['Title']:row for row in read_ipod(self.ipod)['mhlp']}
        self.assertEqual(len(native[after['playlists']['alias-child']['native_device_name']]['items']),1)
        self.assertIn('/iPod_Control/Music/',(self.ipod/plan.playlists[1].relative_path).read_text())
        repeated=self._plan([self.playlist,child],display_rows=rows)
        self.assertFalse(repeated.requires_commit)

    def test_order_save_manifest_failure_rolls_back_exact_native_catalog_and_keeps_play_counts(self):
        from tests.support.ipod import play_counts
        commit_dual_ipod_sync(self._plan())
        second=Playlist('Second Test',[],['safe'],pid='second-test')
        self.library.playlists.append(second);commit_dual_ipod_sync(self._plan([second]))
        counts=self.ipod/'iPod_Control/iTunes/Play Counts'
        history=play_counts([(2,1,80,12000)]*len(get_ipod_tracks(read_ipod(self.ipod))))
        counts.write_bytes(history)
        manifest_before=(self.ipod/'.soundbox/manifest.json').read_bytes()
        database=self.ipod/'iPod_Control/iTunes/iTunesDB';native_before=database.read_bytes()
        old_playlists={p.name:p.read_bytes() for p in (self.ipod/'Playlists').iterdir() if p.is_file()}
        plan=self._plan([second,self.playlist],reconcile=True,respect_selected_order=True,playlist_order_only=True)
        write=DeviceSession.atomic_write
        def fail(session,path,data,**kwargs):
            if Path(path).name=='manifest.json':raise OSError('Generated order publication refusal')
            return write(session,path,data,**kwargs)
        with mock.patch.object(DeviceSession,'atomic_write',new=fail):
            with self.assertRaisesRegex(OSError,'Generated order publication refusal'):commit_dual_ipod_sync(plan)
        self.assertEqual(database.read_bytes(),native_before)
        self.assertEqual(counts.read_bytes(),history)
        self.assertEqual((self.ipod/'.soundbox/manifest.json').read_bytes(),manifest_before)
        self.assertEqual({p.name:p.read_bytes() for p in (self.ipod/'Playlists').iterdir() if p.is_file()},old_playlists)

    def test_engine_order_only_refuses_same_media_membership_changes_without_ui_preconditions(self):
        commit_dual_ipod_sync(self._plan())
        manifest=(self.ipod/'.soundbox/manifest.json').read_bytes()
        database=(self.ipod/'iPod_Control/iTunes/iTunesDB').read_bytes()
        original=list(self.playlist.keys)
        for changed in (list(reversed(original)),original+[original[0]]):
            with self.subTest(members=changed):
                self.playlist.keys=changed
                with self.assertRaisesRegex(ValueError,'pending playlist changes'):
                    self._plan(reconcile=True,respect_selected_order=True,playlist_order_only=True)
                self.assertEqual((self.ipod/'.soundbox/manifest.json').read_bytes(),manifest)
                self.assertEqual((self.ipod/'iPod_Control/iTunes/iTunesDB').read_bytes(),database)

    def test_reordered_manifest_sequence_drives_stock_and_rockbox_order(self):
        commit_dual_ipod_sync(self._plan())
        second = Playlist(
            "Second Test", ["GENRES"], ["safe"], pid="second-test")
        self.library.playlists.append(second)
        commit_dual_ipod_sync(self._plan([second]))

        reordered = self._plan(
            [second, self.playlist],
            reconcile=True,
            respect_selected_order=True,
        )
        self.assertTrue(reordered.requires_commit)
        self.assertTrue(all(item.changed for item in reordered.playlists))
        self.assertEqual(
            [item.relative_path.name for item in reordered.playlists],
            ["1. Second Test.m3u8", "2. Dual Test.m3u8"],
        )
        self.assertTrue(any(
            item.order_changed for item in reordered.playlists))
        commit_dual_ipod_sync(reordered)

        manifest = device_manifest.load_composite(self.ipod)
        self.assertEqual(
            manifest["playlist_order"], ["second-test", "dual-test"])
        playlist_paths = {
            row["source"]: self.ipod / path.lstrip("/")
            for path, row in manifest["files"].items()
            if row.get("kind") == "playlist"
        }
        self.assertLess(
            playlist_paths["second-test"].stat().st_mtime,
            playlist_paths["dual-test"].stat().st_mtime,
        )
        parsed = read_ipod(self.ipod)
        managed_names = [
            str(row.get("Title") or "")
            for row in (parsed.get("mhlp") or [])
            if not row.get("isMaster")
            and str(row.get("Title") or "") in {"1. Second Test", "2. Dual Test"}
        ]
        self.assertEqual(managed_names, ["1. Second Test", "2. Dual Test"])

        noop = self._plan(
            [second, self.playlist],
            reconcile=True,
            respect_selected_order=True,
        )
        self.assertFalse(noop.requires_commit)

    def test_delete_immediately_after_reorder_uses_reordered_generation(self):
        commit_dual_ipod_sync(self._plan())
        second = Playlist(
            "Second Test", ["GENRES"], ["safe"], pid="second-test")
        self.library.playlists.append(second)
        commit_dual_ipod_sync(self._plan([second]))
        commit_dual_ipod_sync(self._plan(
            [second, self.playlist],
            reconcile=True,
            respect_selected_order=True,
        ))

        manifest = device_manifest.load_composite(self.ipod)
        expected = {"dual-test": dict(manifest["playlists"]["dual-test"])}
        deletion = self._plan(
            [self.playlist],
            reconcile=True,
            expected_playlist_rows=expected,
        )

        self.assertTrue(deletion.requires_commit)
        commit_dual_ipod_sync(deletion)
        final = device_manifest.load_composite(self.ipod)
        self.assertEqual(final["playlist_order"], ["dual-test"])

    def _check_playlist_rollback_arrival(self, case_only):
        initial = self._plan()
        commit_dual_ipod_sync(initial)
        leaf = initial.target / initial.playlists[0].relative_path
        manifest = device_manifest.manifest_path(initial.target)
        before = manifest.read_bytes()
        if case_only:
            self.playlist.name = 'DUAL TEST'
        else:
            self.playlist.keys = ['unsafe', 'safe']
        plan = self._plan(reconcile=True)
        item, = plan.playlists
        self.assertTrue(item.changed)
        self.assertEqual(item.relative_path_before is not None, case_only)
        write, copy = DeviceSession.atomic_write, DeviceSession.atomic_copy
        arrivals = []

        def fail_manifest(session, destination, data, **kwargs):
            if destination == manifest:
                raise OSError('manifest failure')
            return write(session, destination, data, **kwargs)

        def replace_before_restore(session, source, destination, **kwargs):
            if destination == leaf:
                self.assertEqual(leaf.exists(), not case_only)
                if not case_only:
                    leaf.rename(leaf.with_suffix('.retained'))
                leaf.write_bytes(item.payload)
                arrivals.append(leaf.stat())
            return copy(session, source, destination, **kwargs)

        with (mock.patch.object(DeviceSession, 'atomic_write', fail_manifest),
              mock.patch.object(DeviceSession, 'atomic_copy', replace_before_restore),
              self.assertRaises(DualIpodError) as caught):
            commit_dual_ipod_sync(plan)
        arrival, = arrivals
        self.assertEqual(caught.exception.recovery_status, 'recovery required')
        self.assertTrue(os.path.samestat(leaf.stat(), arrival))
        self.assertEqual(leaf.stat().st_mtime_ns, arrival.st_mtime_ns)
        self.assertEqual(leaf.read_bytes(), item.payload)
        self.assertEqual(manifest.read_bytes(), before)

    def test_playlist_rollback_preserves_late_replacement(self):
        self._check_playlist_rollback_arrival(case_only=False)

    def test_case_rename_rollback_preserves_late_arrival(self):
        self._check_playlist_rollback_arrival(case_only=True)

    def test_incremental_playlist_rewrite_rolls_back_on_manifest_failure(self):
        commit_dual_ipod_sync(self._plan())
        manifest_path = self.ipod / ".soundbox/manifest.json"
        manifest_before = manifest_path.read_bytes()
        playlist_path = self.ipod / "Playlists/1. Dual Test.m3u8"
        playlist_before = playlist_path.read_bytes()
        database_before = _hash(self.ipod / "iPod_Control/iTunes/iTunesDB")

        self.playlist.keys = ["unsafe", "safe"]
        changed = self._plan()
        self.assertTrue(changed.requires_commit)
        self.assertEqual(sum(item.changed for item in changed.playlists), 1)
        real_write = DeviceSession.atomic_write

        def fail_manifest(session, destination, data, **kwargs):
            if Path(destination).name == "manifest.json":
                raise OSError("injected later-generation manifest failure")
            return real_write(session, destination, data, **kwargs)

        with mock.patch.object(DeviceSession, "atomic_write", fail_manifest):
            with self.assertRaisesRegex(
                    OSError, "later-generation manifest failure"):
                commit_dual_ipod_sync(changed)

        self.assertEqual(manifest_path.read_bytes(), manifest_before)
        self.assertEqual(playlist_path.read_bytes(), playlist_before)
        self.assertEqual(
            _hash(self.ipod / "iPod_Control/iTunes/iTunesDB"), database_before)

    def test_unchanged_reconnect_and_rockbox_restart_do_not_signal_sync(self):
        commit_dual_ipod_sync(self._plan())
        self.assertFalse(engine.device_drift(self.library, self.ipod).any())
        remounted = self.ipod.with_name("IPOD-reconnected")
        self.ipod.rename(remounted)
        # Firmware may update its own cache and rewrite unchanged preferences.
        (remounted / ".rockbox/database_0.tcd").write_bytes(b"firmware cache")
        config = remounted / ".rockbox/config.cfg"
        config.write_bytes(b"tagcache_autoupdate: off\nmax files in playlist: 5000\nvolume: -20\n")
        self.safe.chmod(0o400)
        self.assertFalse(engine.device_drift(self.library, remounted).any())
        self.library.tracks_by_id["safe"].name = "A real SoundBox title change"
        self.assertTrue(engine.device_drift(self.library, remounted).any())

    def test_ctime_only_change_does_not_signal_sync_needed(self):
        commit_dual_ipod_sync(self._plan())
        before = self.safe.stat()
        self.safe.chmod(0o400 if before.st_mode & 0o200 else 0o600)
        after = self.safe.stat()
        self.assertNotEqual(before.st_ctime_ns, after.st_ctime_ns)
        self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)
        self.assertFalse(engine.device_drift(self.library, self.ipod).any())

    def test_content_modification_still_signals_sync_needed(self):
        commit_dual_ipod_sync(self._plan())
        before = self.safe.stat()
        os.utime(self.safe, ns=(before.st_atime_ns, before.st_mtime_ns + 1000000000))
        self.assertTrue(engine.device_drift(self.library, self.ipod).any())

    def test_unchanged_sync_without_stock_shadow_preserves_database(self):
        self.stock_shadow_store = None
        self.art_cache = _ArtCache({})
        commit_dual_ipod_sync(self._plan())
        before = (self.ipod / 'iPod_Control/iTunes/iTunesDB').read_bytes()
        plan = self._plan(reconcile=True)
        self.assertFalse(plan.requires_commit)
        self.assertEqual(
            (self.ipod / 'iPod_Control/iTunes/iTunesDB').read_bytes(), before)

    def test_missing_owned_rockbox_audio_and_covers_are_recreated(self):
        commit_dual_ipod_sync(self._plan())
        manifest = json.loads((self.ipod / '.soundbox/manifest.json').read_text())
        missing = []
        for name, row in manifest['files'].items():
            if row['kind'] == 'rockbox-media' or (
                    row['kind'] == 'rockbox-artwork' and name.startswith('/Music/')):
                path = self.ipod / name.lstrip('/')
                missing.append((path, path.read_bytes()))
                path.unlink()
        self.assertTrue(missing)
        plan = self._plan(reconcile=True)
        self.assertEqual(len(plan.media_copies), 1)
        self.assertEqual(len(plan.artwork_copies), len(missing) - 1)
        commit_dual_ipod_sync(plan)
        for path, payload in missing:
            self.assertEqual(path.read_bytes(), payload)
        self.assertFalse(self._plan(reconcile=True).requires_commit)

    def test_missing_media_repair_refuses_a_new_occupant(self):
        commit_dual_ipod_sync(self._plan())
        manifest = json.loads((self.ipod / '.soundbox/manifest.json').read_text())
        name = next(name for name, row in manifest['files'].items()
                    if row['kind'] == 'rockbox-media')
        target = self.ipod / name.lstrip('/')
        target.unlink()
        plan = self._plan(reconcile=True)
        target.write_bytes(b'new unowned occupant')
        with self.assertRaisesRegex(DualIpodError, 'no longer free'):
            commit_dual_ipod_sync(plan)
        self.assertEqual(target.read_bytes(), b'new unowned occupant')

    def test_incremental_media_repair_is_recovery_backed(self):
        commit_dual_ipod_sync(self._plan())
        manifest_path = self.ipod / ".soundbox/manifest.json"
        manifest_before = manifest_path.read_bytes()
        manifest = json.loads(manifest_before)
        media_device_path = next(
            path for path, row in manifest["files"].items()
            if row["kind"] == "rockbox-media")
        live_media = self.ipod / media_device_path.lstrip("/")
        media_before = live_media.read_bytes()

        _wave(self.unsafe, 991, 900, width=3)
        changed = self._plan()
        self.assertEqual(len(changed.file_rewrites), 1)
        real_write = DeviceSession.atomic_write

        def fail_manifest(session, destination, data):
            if Path(destination).name == "manifest.json":
                raise OSError("injected media-generation failure")
            return real_write(session, destination, data)

        with mock.patch.object(DeviceSession, "atomic_write", fail_manifest):
            with self.assertRaisesRegex(
                    OSError, "media-generation failure"):
                commit_dual_ipod_sync(changed)

        self.assertEqual(manifest_path.read_bytes(), manifest_before)
        self.assertEqual(live_media.read_bytes(), media_before)

    def test_composite_drift_and_sync_reconcile_both_playlist_views(self):
        commit_dual_ipod_sync(self._plan())
        # Missing/unsupported-by-both members were intentionally omitted, so
        # they do not create permanent phantom drift after a completed export.
        self.assertFalse(engine.device_drift(self.library, self.ipod).any())

        self.playlist.name = "Dual Renamed"
        self.playlist.folder_path = ["Sets"]
        self.playlist.keys = ["unsafe", "safe", "unsupported", "missing"]
        drift = engine.device_drift(self.library, self.ipod)
        self.assertEqual(drift.count(), 1)
        self.assertEqual([row[0] for row in drift.renamed], ["dual-test"])
        self.assertEqual([row[0] for row in drift.moved], ["dual-test"])
        self.assertEqual([row[0] for row in drift.changed], ["dual-test"])

        current = device_manifest.managed_current_playlists(
            device_manifest.load_composite(self.ipod), self.library)
        plan = plan_dual_ipod_sync(
            self.library,
            current,
            self.ipod,
            model_number="MA446",
            filesystem="msdos",
            rockbox_media_cache=self.media_cache,
            rockbox_art_cache=self.rockbox_art_cache,
            art_cache=self.art_cache,
            stock_art_cache=self.stock_art_cache,
            stock_shadow_store=self.stock_shadow_store,
            identity_key="fixture-device",
            reconcile=True,
            usb_family='iPod Video',
        )
        self.assertEqual(len(plan.file_deletes), 1)
        old_playlist = self.ipod / plan.file_deletes[0].relative_path
        self.assertTrue(old_playlist.is_file())
        new_playlist = self.ipod / plan.playlists[0].relative_path
        self.assertEqual(
            plan.playlists[0].relative_path,
            Path("Playlists/1. Dual Renamed.m3u8"),
        )
        commit_dual_ipod_sync(plan)

        self.assertFalse(old_playlist.exists())
        self.assertTrue(new_playlist.is_file())
        self.assertLess(
            new_playlist.read_text().index("/Music/Fixture/Unsafe 24/Unsafe 24.wav"),
            new_playlist.read_text().index("/iPod_Control/Music/F00/AAAA.wav"),
        )
        parsed = read_ipod(self.ipod)
        regular_names = {
            str(row.get("Title") or "")
            for row in (parsed.get("mhlp") or []) if not row.get("isMaster")
        }
        self.assertIn("1. Dual Renamed", regular_names)
        self.assertNotIn("1. Dual Test", regular_names)
        self.assertFalse(engine.device_drift(self.library, self.ipod).any())

    def test_case_only_playlist_rename_publishes_requested_fat_spelling(self):
        commit_dual_ipod_sync(self._plan())
        old_relative = Path("Playlists/1. Dual Test.m3u8")
        old_payload = (self.ipod / old_relative).read_bytes()

        self.playlist.name = "DUAL TEST"
        plan = self._plan(reconcile=True)

        self.assertTrue(plan.requires_commit)
        self.assertEqual(
            plan.playlists[0].relative_path,
            Path("Playlists/1. DUAL TEST.m3u8"),
        )
        self.assertEqual(plan.playlists[0].relative_path_before, old_relative)
        self.assertFalse(any(
            item.kind == "playlist" for item in plan.file_deletes))

        commit_dual_ipod_sync(plan)

        playlist_names = {
            path.name for path in (self.ipod / "Playlists").iterdir()
            if path.is_file()
        }
        self.assertIn("1. DUAL TEST.m3u8", playlist_names)
        self.assertNotIn("1. Dual Test.m3u8", playlist_names)
        self.assertEqual(
            (self.ipod / "Playlists/1. DUAL TEST.m3u8").read_bytes(),
            old_payload,
        )
        manifest = device_manifest.load_composite(self.ipod)
        self.assertIn(
            "/Playlists/1. DUAL TEST.m3u8", manifest["files"])
        self.assertNotIn(
            "/Playlists/1. Dual Test.m3u8", manifest["files"])
        self.assertEqual(
            manifest["playlists"]["dual-test"]["device_name"],
            "DUAL TEST",
        )
        self.assertFalse(engine.device_drift(self.library, self.ipod).any())

    def test_case_only_playlist_rename_rolls_back_name_and_bytes(self):
        commit_dual_ipod_sync(self._plan())
        manifest_path = device_manifest.manifest_path(self.ipod)
        manifest_before = manifest_path.read_bytes()
        database_path = self.ipod / "iPod_Control/iTunes/iTunesDB"
        database_before = _hash(database_path)
        old_relative = Path("Playlists/1. Dual Test.m3u8")
        old_playlist = self.ipod / old_relative
        old_payload = old_playlist.read_bytes()
        old_mtime = old_playlist.stat().st_mtime
        self.playlist.name = "DUAL TEST"
        plan = self._plan(reconcile=True)
        real_write = DeviceSession.atomic_write

        def fail_manifest(session, destination, data, **kwargs):
            if Path(destination).name == "manifest.json":
                raise OSError("injected case-rename manifest failure")
            return real_write(session, destination, data, **kwargs)

        with mock.patch.object(DeviceSession, "atomic_write", fail_manifest):
            with self.assertRaisesRegex(
                    OSError, "case-rename manifest failure"):
                commit_dual_ipod_sync(plan)

        playlist_names = {
            path.name for path in (self.ipod / "Playlists").iterdir()
            if path.is_file()
        }
        self.assertIn("1. Dual Test.m3u8", playlist_names)
        self.assertNotIn("1. DUAL TEST.m3u8", playlist_names)
        self.assertEqual(old_playlist.read_bytes(), old_payload)
        self.assertAlmostEqual(old_playlist.stat().st_mtime, old_mtime, delta=2.1)
        self.assertEqual(manifest_path.read_bytes(), manifest_before)
        self.assertEqual(_hash(database_path), database_before)

    def test_legacy_nested_playlist_migrates_into_catalogue_root(self):
        self.playlist.folder_path = ["GENRES"]
        commit_dual_ipod_sync(self._plan())
        flat = self.ipod / "Playlists/1. Dual Test.m3u8"
        legacy_flat = self.ipod / "Playlists/GENRES - Dual Test.m3u8"
        nested = self.ipod / "Playlists/GENRES/Dual Test.m3u8"
        nested.parent.mkdir(parents=True)
        flat.rename(nested)

        manifest_path = device_manifest.manifest_path(self.ipod)
        manifest = device_manifest.load_composite(self.ipod)
        legacy_profile = (
            "dual-single-copy-no-embedded-universal-bmp-early-riffinfo-v8")
        manifest["profile"] = legacy_profile
        for row in manifest["playlists"].values():
            row["export_profile"] = legacy_profile
        file_row = manifest["files"].pop(
            "/Playlists/1. Dual Test.m3u8")
        manifest["files"]["/Playlists/GENRES/Dual Test.m3u8"] = file_row
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True))

        plan = self._plan()
        self.assertEqual(
            [item.relative_path for item in plan.playlists],
            [Path("Playlists/1. Dual Test.m3u8")],
        )
        self.assertIn(
            Path("Playlists/GENRES/Dual Test.m3u8"),
            {item.relative_path for item in plan.file_deletes},
        )
        commit_dual_ipod_sync(plan)

        self.assertTrue(flat.is_file())
        self.assertFalse(legacy_flat.exists())
        self.assertFalse(nested.exists())
        self.assertEqual(
            device_manifest.load_composite(self.ipod)["profile"],
            device_manifest.COMPOSITE_EXPORT_PROFILE,
        )

    def test_current_profile_unnumbered_playlist_migrates_on_normal_sync(self):
        commit_dual_ipod_sync(self._plan())
        numbered = self.ipod / "Playlists/1. Dual Test.m3u8"
        unnumbered = self.ipod / "Playlists/Dual Test.m3u8"
        numbered.rename(unnumbered)

        manifest_path = device_manifest.manifest_path(self.ipod)
        manifest = device_manifest.load_composite(self.ipod)
        self.assertEqual(
            manifest["profile"], device_manifest.COMPOSITE_EXPORT_PROFILE)
        file_row = manifest["files"].pop(
            "/Playlists/1. Dual Test.m3u8")
        manifest["files"]["/Playlists/Dual Test.m3u8"] = file_row
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True))

        plan = self._plan()

        self.assertTrue(plan.requires_commit)
        self.assertEqual(
            [item.relative_path for item in plan.playlists],
            [Path("Playlists/1. Dual Test.m3u8")],
        )
        self.assertIn(
            Path("Playlists/Dual Test.m3u8"),
            {item.relative_path for item in plan.file_deletes},
        )
        commit_dual_ipod_sync(plan)
        self.assertTrue(numbered.is_file())
        self.assertFalse(unnumbered.exists())

    def test_composite_sync_removes_deleted_playlist_and_orphan_media(self):
        commit_dual_ipod_sync(self._plan())
        manifest_before = device_manifest.load_composite(self.ipod)
        playlist_path = next(
            self.ipod / path.lstrip("/")
            for path, row in manifest_before["files"].items()
            if row.get("kind") == "playlist"
        )
        media_paths = {
            row.get("kind"): self.ipod / path.lstrip("/")
            for path, row in manifest_before["files"].items()
            if row.get("kind") in {"shared-stock-media", "rockbox-media"}
        }
        self.library.playlists.clear()
        self.assertEqual(engine.device_drift(self.library, self.ipod).count(), 1)
        plan = plan_dual_ipod_sync(
            self.library,
            [],
            self.ipod,
            model_number="MA446",
            filesystem="msdos",
            rockbox_media_cache=self.media_cache,
            rockbox_art_cache=self.rockbox_art_cache,
            art_cache=self.art_cache,
            stock_art_cache=self.stock_art_cache,
            stock_shadow_store=self.stock_shadow_store,
            identity_key="fixture-device",
            reconcile=True,
            usb_family='iPod Video',
        )
        self.assertEqual(len(plan.file_deletes), 1)
        self.assertTrue(any(
            item.kind == "rockbox-media" for item in plan.orphan_deletes))
        self.assertGreater(plan.retained_stale_files, 0)
        result = commit_dual_ipod_sync(plan)

        self.assertFalse(playlist_path.exists())
        self.assertTrue(media_paths["shared-stock-media"].is_file())
        self.assertFalse(media_paths["rockbox-media"].exists())
        self.assertGreater(result.deleted_orphans, 0)
        self.assertFalse(result.cleanup_failures)
        parsed = read_ipod(self.ipod)
        regular_names = {
            str(row.get("Title") or "")
            for row in (parsed.get("mhlp") or []) if not row.get("isMaster")
        }
        self.assertEqual(regular_names, {"Existing"})
        self.assertFalse(device_manifest.load_composite(self.ipod)["playlists"])
        shadow = self.stock_shadow_store.load("fixture-device")
        self.assertIsNotNone(shadow)
        assert shadow is not None
        self.assertFalse(shadow.playlists)
        self.assertFalse(shadow.sources)
        self.assertFalse(shadow.artwork)
        self.assertIsNone(engine.device_drift(self.library, self.ipod))

    def _plan_sync_to_zero(self):
        capabilities = capabilities_for_family_gen("iPod Video", "5.5th Gen")
        self.assertIsNotNone(capabilities)
        existing_media = self.ipod / "iPod_Control/Music/F00/AAAA.wav"
        self.assertTrue(write_itunesdb(
            str(self.ipod),
            [TrackInfo(
                title="Safe",
                artist="Fixture",
                location=":iPod_Control:Music:F00:AAAA.wav",
                size=existing_media.stat().st_size,
                length=10,
                filetype="wav",
                sample_rate=44_100,
                dbid=101,
            )],
            backup=False,
            force_checksum=ChecksumType.NONE,
            playlists=[],
            capabilities=capabilities,
        ))
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.load_composite(self.ipod)
        managed_media = [
            self.ipod / path.lstrip("/")
            for path, row in manifest["files"].items()
            if row.get("kind") in {"shared-stock-media", "rockbox-media"}
        ]
        # Deletion is authorized by the exact manifest/live baseline. It must
        # not depend on regenerating an old artwork profile or on sources that
        # are no longer selected for export.
        for source in self.art_cache.values.values():
            source.unlink(missing_ok=True)
        self.library.playlists.clear()
        return self._plan([], reconcile=True), managed_media

    def test_composite_sync_to_zero_cancels_after_catalog_staging(self):
        from threading import Event
        from soundbox.operation_control import operation_scope, OperationCancelled

        plan, media = self._plan_sync_to_zero()
        stop = Event()
        write = DeviceSession.atomic_write
        paths = media + [plan.target / path for path in plan.stock.artwork_delete_paths]
        paths.extend([plan.target / "iPod_Control/iTunes/iTunesDB", plan.target / ".soundbox/manifest.json"])
        before = {path: _hash(path) for path in paths}

        def cancel(session, destination, data, **kwargs):
            result = write(session, destination, data, **kwargs)
            if Path(destination).name == "iTunesDB.before":
                stop.set()
            return result

        with mock.patch.object(DeviceSession, "atomic_write", cancel), operation_scope(stop):
            with self.assertRaises(OperationCancelled):
                commit_dual_ipod_sync(plan, should_finalize_partial=lambda: True)
        for path, expected in before.items():
            self.assertEqual(_hash(path), expected, path)
        recovery = plan.target / ".soundbox/stock-ipod-recovery"
        self.assertFalse(list(recovery.rglob("*.before")))
        self.assertEqual(json.loads((recovery / "pending-retirement.json").read_bytes())["directories"], {})

    def test_composite_sync_to_zero_stops_on_late_artwork_change(self):
        self._assert_changed_artwork_stops_sync(identical=False)

    def test_composite_sync_to_zero_retires_staging_after_identical_replacement(self):
        self._assert_changed_artwork_stops_sync(identical=True)

    def _assert_changed_artwork_stops_sync(self, *, identical):
        plan, media = self._plan_sync_to_zero()
        artwork = plan.target / plan.stock.artwork_delete_paths[0]
        before = {path: _hash(path) for path in media + [
            plan.target / "iPod_Control/iTunes/iTunesDB",
            plan.target / ".soundbox/manifest.json",
        ]}
        replacement = artwork.read_bytes() if identical else b"x" * artwork.stat().st_size
        original = self.ipod / "original"
        incoming = self.ipod / "incoming"
        incoming.write_bytes(replacement)
        identity = incoming.stat()
        write = DeviceSession.atomic_write

        def replace_artwork(session, destination, data, **kwargs):
            result = write(session, destination, data, **kwargs)
            if Path(destination).name == "iTunesDB.before":
                if identical:
                    artwork.rename(original)
                    incoming.rename(artwork)
                else:
                    artwork.write_bytes(replacement)
            return result

        with mock.patch.object(DeviceSession, "atomic_write", replace_artwork):
            error = stock_ipod.stock_delete.IndexedDeleteError if identical else stock_ipod.StockIpodError
            message = "Indexed file changed" if identical else "Managed artwork changed"
            with self.assertRaisesRegex(error, message):
                commit_dual_ipod_sync(plan)
        self.assertEqual(artwork.read_bytes(), replacement)
        for path, expected in before.items():
            self.assertEqual(_hash(path), expected, path)

        recovery = plan.target / ".soundbox/stock-ipod-recovery"
        self.assertFalse(list(recovery.rglob("*.before")))
        pending = recovery / "pending-retirement.json"
        self.assertEqual(json.loads(pending.read_bytes())["directories"], {})
        if identical:
            self.assertTrue(os.path.samestat(artwork.stat(), identity))
            # The external writer restores the original before a fresh sync.
            artwork.rename(incoming)
            original.rename(artwork)
            commit_dual_ipod_sync(self._plan([], reconcile=True))
            self.assertFalse(artwork.exists())
            self.assertTrue(os.path.samestat(incoming.stat(), identity))
            self.assertEqual(json.loads(pending.read_bytes())["directories"], {})

    def test_composite_sync_to_zero_restores_artwork_on_manifest_failure(self):
        plan, media = self._plan_sync_to_zero()
        artwork = [plan.target / path for path in plan.stock.artwork_delete_paths]
        self.assertEqual(len(artwork), 3)
        before = {path: _hash(path) for path in artwork + media + [
            plan.target / "iPod_Control/iTunes/iTunesDB",
            plan.target / ".soundbox/manifest.json",
        ]}
        write = DeviceSession.atomic_write

        def fail_manifest(session, destination, data, **kwargs):
            if Path(destination).name == "manifest.json":
                self.assertTrue(all(not path.exists() for path in artwork))
                raise OSError("injected manifest failure")
            return write(session, destination, data, **kwargs)

        with mock.patch.object(DeviceSession, "atomic_write", fail_manifest):
            with self.assertRaisesRegex(OSError, "injected manifest failure"):
                commit_dual_ipod_sync(plan)
        for path, expected in before.items():
            self.assertEqual(_hash(path), expected, path)

    def test_composite_sync_to_zero_removes_shared_media_and_stock_artwork(self):
        plan, managed_media = self._plan_sync_to_zero()
        self.assertEqual(plan.stock.removed_track_count, 1)
        self.assertEqual(plan.stock.final_track_count, 0)
        self.assertEqual(len(plan.stock.media_deletes), 1)
        self.assertEqual(len(plan.stock.artwork_delete_paths), 3)
        self.assertTrue(any(
            item.kind == "shared-stock-media" for item in plan.orphan_deletes))
        self.assertEqual(sum(
            item.kind == "stock-artwork" for item in plan.file_deletes), 3)
        progress = []
        self.assertEqual(plan.progress_total, 2)
        artwork_paths = {plan.target / path for path in plan.stock.artwork_delete_paths}
        staged = []
        copy = DeviceSession.atomic_copy

        def observe_copy(session, source, destination, **kwargs):
            if source in artwork_paths:
                staged.append(source)
            return copy(session, source, destination, **kwargs)

        with mock.patch.object(DeviceSession, "atomic_copy", observe_copy):
            result = commit_dual_ipod_sync(
                plan,
                on_progress=lambda done, total, _label: progress.append(
                    (done, total)),
            )

        self.assertCountEqual(staged, artwork_paths)
        self.assertEqual(get_ipod_tracks(read_ipod(self.ipod)), [])
        self.assertEqual(progress, [(0, 2), (1, 2), (2, 2)])
        self.assertTrue(all(not path.exists() for path in managed_media))
        artwork = self.ipod / "iPod_Control/Artwork"
        self.assertTrue(all(not (artwork / name).exists() for name in (
            "ArtworkDB", "F1028_1.ithmb", "F1029_1.ithmb")))
        self.assertGreaterEqual(result.deleted_orphans, 2)
        self.assertFalse(list(
            (self.ipod / ".soundbox/dual-recovery").rglob(
                "orphans/**/*.before")))

    def test_collection_delete_prunes_orphan_on_next_composite_sync(self):
        commit_dual_ipod_sync(self._plan())
        manifest_before = device_manifest.load_composite(self.ipod)
        unsafe_path = next(
            self.ipod / path.lstrip("/")
            for path, row in manifest_before["files"].items()
            if row.get("kind") == "rockbox-media"
        )
        unsafe_source_hash = _hash(self.unsafe)
        self.library.hidden_ids.add("unsafe")

        current = device_manifest.managed_current_playlists(
            manifest_before, self.library)
        plan = plan_dual_ipod_sync(
            self.library,
            current,
            self.ipod,
            model_number="MA446",
            filesystem="msdos",
            rockbox_media_cache=self.media_cache,
            rockbox_art_cache=self.rockbox_art_cache,
            art_cache=self.art_cache,
            stock_art_cache=self.stock_art_cache,
            stock_shadow_store=self.stock_shadow_store,
            identity_key="fixture-device",
            reconcile=True,
            usb_family='iPod Video',
        )

        self.assertTrue(any(
            item.relative_path == unsafe_path.relative_to(self.ipod)
            for item in plan.orphan_deletes))
        result = commit_dual_ipod_sync(plan)
        self.assertFalse(unsafe_path.exists())
        self.assertGreater(result.deleted_orphans, 0)
        self.assertEqual(_hash(self.unsafe), unsafe_source_hash)
        playlist_path = next(
            self.ipod / path.lstrip("/")
            for path, row in device_manifest.load_composite(
                self.ipod)["files"].items()
            if row.get("kind") == "playlist"
        )
        self.assertNotIn("Unsafe 24.wav", playlist_path.read_text())

    def test_empty_composite_plan_removes_appledouble_clutter_and_empty_dirs(self):
        commit_dual_ipod_sync(self._plan())
        self.library.playlists.clear()
        commit_dual_ipod_sync(self._plan([], reconcile=True))

        stale_dir = self.ipod / "Music" / "Old Artist"
        stale_dir.mkdir(parents=True)
        (stale_dir / "._Old Song.wav").write_bytes(b"AppleDouble")
        (self.ipod / "Music" / "._Old Artist").write_bytes(b"AppleDouble")

        drift = engine.device_drift(self.library, self.ipod)
        self.assertIsNone(drift)

        plan = self._plan([], reconcile=True)
        clutter = [
            item for item in plan.orphan_deletes
            if item.kind == "rockbox-clutter"
        ]
        self.assertEqual(len(clutter), 2)
        self.assertEqual(plan.summary()["rockbox_clutter_files"], 2)
        self.assertTrue(plan.requires_commit)

        result = commit_dual_ipod_sync(plan)
        self.assertEqual(result.deleted_orphans, 2)
        self.assertFalse(list((self.ipod / "Music").rglob("._*")))
        self.assertFalse(stale_dir.exists())

    def test_unrelated_partial_drift_does_not_roll_back_playlist(self):
        folder = self.ipod / 'Music' / 'Other'
        folder.mkdir(parents=True)
        early, late, gone = [folder / (name + '.sbpart') for name in ('early', 'late', 'gone')]
        for path in (early, late, gone):
            path.write_bytes(b'old')
        plan = self._plan()
        self.assertEqual(plan.summary()['rockbox_clutter_files'], 3)
        early.write_bytes(b'new')

        def change_during_copy(done, total, label):
            if done and gone.exists():
                late.write_bytes(b'changed')
                gone.unlink()

        result = commit_dual_ipod_sync(plan, on_progress=change_during_copy)
        self.assertEqual(result.deleted_orphans, 0)
        self.assertFalse(gone.exists())
        self.assertEqual(early.read_bytes(), b'new')
        self.assertEqual(late.read_bytes(), b'changed')
        self.assertEqual((self.ipod / '.soundbox/manifest.json').read_bytes(), plan.manifest_payload)

    def test_unrelated_partial_sidecar_cannot_abort_playlist_export(self):
        folder = self.ipod / 'Music' / 'Unrelated' / 'Other set'
        folder.mkdir(parents=True)
        partial = folder / ('.soundbox-' + 'a' * 32 + '.sbpart')
        partial.write_bytes(b'interrupted')
        sidecar = folder / ('._' + partial.name)
        sidecar.write_bytes(b'AppleDouble')
        finder = folder / '._Other'
        (folder / 'Other').write_bytes(b'Unmanaged')
        finder.write_bytes(b'Finder')
        plan = self._plan()

        def during_copy(done, total, label):
            if done and sidecar.exists():
                sidecar.unlink()

        result = commit_dual_ipod_sync(plan, on_progress=during_copy)
        self.assertFalse(sidecar.exists())
        self.assertEqual(result.deleted_orphans, 1)
        self.assertFalse(partial.exists())
        self.assertEqual(finder.read_bytes(), b'Finder')
        sidecar.write_bytes(b'recreated')
        self.assertFalse(self._plan().requires_commit)
        self.assertFalse(any(sidecar.name in issue for issue in
                             engine.verify_export(self.ipod, deep=True)['managed_issues']))

    def test_unjournaled_interrupted_write_is_found_by_explicit_verify(self):
        commit_dual_ipod_sync(self._plan())
        music = self.ipod / "Music"
        (music / "._Finder metadata").write_bytes(b"AppleDouble")

        clean = engine.device_drift(self.library, self.ipod)
        self.assertIsNotNone(clean)
        self.assertFalse(clean.any())

        (music / "interrupted.wav.sbpart").write_bytes(b"partial")
        drift = engine.device_drift(self.library, self.ipod)
        self.assertIsNotNone(drift)
        self.assertFalse(drift.any())
        verified = engine.verify_export(self.ipod)
        self.assertTrue(any("interrupted.wav.sbpart" in issue
                            for issue in verified["managed_issues"]))

    def test_repeat_export_ignores_finder_sidecars_but_keeps_partial_cleanup(self):
        commit_dual_ipod_sync(self._plan())
        music = self.ipod / "Music"
        sidecar = music / "._Artist"
        sidecar.write_bytes(b"AppleDouble")
        repeat = self._plan()
        self.assertFalse(repeat.requires_commit)
        self.assertEqual(commit_dual_ipod_sync(repeat).deleted_orphans, 0)
        self.assertTrue(sidecar.exists())
        (music / "unfinished.sbpart").write_bytes(b"partial")
        self.assertTrue(self._plan().requires_commit)

    def test_source_io_error_does_not_suspend_destination(self):
        import errno
        commit_dual_ipod_sync(self._plan())
        source = self.sources / 'extra.wav'
        _wave(source, 1323, 310, width=3)
        self.library.tracks_by_id['extra'] = Track('extra', 'Extra', 'Fixture', source.as_uri())
        self.playlist.keys.append('extra')
        plan = self._plan()
        self.assertEqual(len(plan.media_copies), 1)
        with mock.patch.object(self.media_cache, 'materialize', side_effect=OSError(errno.EIO, 'source read failed')):
            with self.assertRaisesRegex((OSError, DualIpodError), 'source read failed') as failure:
                commit_dual_ipod_sync(plan)
        self.assertFalse(getattr(failure.exception, 'device_write_interrupted', False))
        self.assertEqual(commit_dual_ipod_sync(self._plan()).copied_media, 1)

    def test_payload_write_error_suspends_only_on_destination_io_failure(self):
        import errno
        from soundbox import device_staging
        commit_dual_ipod_sync(self._plan())
        source = self.sources / 'payload.wav'
        _wave(source, 1323, 310, width=3)
        self.library.tracks_by_id['payload'] = Track('payload', 'Payload', 'Fixture', source.as_uri())
        self.playlist.keys.append('payload')
        write = device_staging.NewFilePublication.write
        for code in (errno.ENOSPC, errno.EIO):
            plan = self._plan()
            target = self.ipod.resolve() / plan.media_copies[0].relative_path
            def reject(publication, block):
                if publication.destination != target:
                    return write(publication, block)
                with mock.patch.object(publication.output, 'write', side_effect=OSError(code, 'rejected')):
                    return write(publication, block)
            with mock.patch.object(device_staging.NewFilePublication, 'write', reject):
                with self.assertRaises((OSError, DualIpodError)) as failure:
                    commit_dual_ipod_sync(plan)
            self.assertEqual(getattr(failure.exception, 'device_write_interrupted', False), code == errno.EIO)
            self.assertFalse(target.exists())

    def test_first_dual_payload_eio_retains_executing_journal_and_unchanged_catalog(self):
        import errno
        from soundbox import device_staging
        database = self.ipod / 'iPod_Control/iTunes/iTunesDB'
        before = database.read_bytes()
        plan = self._plan()
        self.assertIsNone(plan.manifest_sha256_before)
        failure = device_staging.DestinationWriteError(errno.EIO, 'offline')
        with mock.patch.object(device_staging.NewFilePublication, 'publish', side_effect=failure):
            with self.assertRaises(DualIpodError) as caught:
                commit_dual_ipod_sync(plan)
        self.assertTrue(caught.exception.device_write_interrupted)
        self.assertEqual(database.read_bytes(), before)
        self.assertFalse(device_manifest.manifest_path(self.ipod).exists())
        journal = caught.exception.recovery_directory / 'plan.json'
        self.assertEqual(json.loads(journal.read_bytes())['transaction_state'], 'executing')
        self.assertEqual(len(list((self.media_cache.root/'transaction-outcomes-v1').glob('*.json'))), 1)
        self.assertFalse(self._plan().file_adoptions)

    def _interrupt_first_export(self):
        import errno
        from soundbox import device_staging
        extra = self.sources / 'another.wav'
        _wave(extra, 1323, 333, width=3)
        self.library.tracks_by_id['extra'] = Track('extra', 'Another', 'Fixture', extra.as_uri())
        selected = [Playlist('Fresh', [], ['unsafe', 'extra'], pid='fresh')]
        plan = self._plan(selected, preserve_conflicts=True)
        first, second = plan.media_copies
        publish = device_staging.NewFilePublication.publish
        def interrupt(publication):
            if publication.destination == self.ipod.resolve() / second.relative_path:
                raise device_staging.DestinationWriteError(errno.EIO, 'offline')
            return publish(publication)
        with mock.patch.object(device_staging.NewFilePublication, 'publish', interrupt):
            with self.assertRaises(dual_ipod.InterruptedMediaWrite):
                commit_dual_ipod_sync(plan)
        self.assertFalse(device_manifest.manifest_path(self.ipod).exists())
        self.assertEqual(_hash(self.ipod / first.relative_path), first.sha256)
        return selected, first, second

    def test_copy_custody_eio_never_retires_the_verified_payload(self):
        import errno
        plan = self._plan()
        first = plan.media_copies[0]
        path = plan.target / first.relative_path
        capture = dual_ipod.stock_delete.capture
        faults = []

        def observe(session, relative, **kwargs):
            if session.target == plan.target and relative == first.relative_path and path.exists():
                faults.append(relative)
                raise OSError(errno.EIO, 'copy custody unavailable')
            return capture(session, relative, **kwargs)

        with mock.patch.object(dual_ipod.stock_delete, 'capture', observe):
            with self.assertRaises(dual_ipod.InterruptedMediaWrite) as caught:
                commit_dual_ipod_sync(plan)
        self.assertEqual(faults, [first.relative_path])
        self.assertEqual(_hash(path), first.sha256)
        journal = caught.exception.recovery_directory / 'plan.json'
        self.assertEqual(json.loads(journal.read_bytes())['transaction_state'], 'executing')
        self.assertFalse(device_manifest.manifest_path(plan.target).exists())

    def test_cancelled_partial_plan_eio_preserves_verified_media(self):
        self._assert_partial_write_interrupted('plan.json')

    def test_cancelled_partial_receipt_eio_preserves_verified_media(self):
        self._assert_partial_write_interrupted('partial-export.json')

    def _assert_partial_write_interrupted(self, fault_name):
        import errno
        from threading import Event
        from soundbox.operation_control import operation_scope
        extra = self.sources / 'another24.wav'
        _wave(extra, 1323, 300, width=3)
        self.library.tracks_by_id['another'] = Track('another', 'Another', 'Fixture', extra.as_uri())
        self.playlist.keys = ['safe', 'unsafe', 'another']
        plan = self._plan()
        first, second = plan.media_copies
        self.assertFalse(plan.file_rewrites)
        database = plan.target / plan.stock.database_relative_path
        before = database.read_bytes()
        cancel = Event()
        faults = []
        later = []
        write = DeviceSession.atomic_write
        retire = dual_ipod.stock_delete.retire

        def progress(done, _total, _name):
            if done:
                cancel.set()

        def fail(session, path, data, **kwargs):
            if session.target == plan.target:
                if faults:
                    later.append(path)
                elif cancel.is_set() and Path(path).name == fault_name:
                    faults.append(path)
                    raise OSError(errno.EIO, 'partial publication failed')
            return write(session, path, data, **kwargs)

        def observe(session, item, claim, **kwargs):
            if faults and session.target == plan.target:
                later.append(item.relative_path)
            return retire(session, item, claim, **kwargs)

        with operation_scope(cancel), mock.patch.object(DeviceSession, 'atomic_write', fail), \
                mock.patch.object(dual_ipod.stock_delete, 'retire', observe):
            with self.assertRaises(dual_ipod.InterruptedMediaWrite) as caught:
                commit_dual_ipod_sync(plan, progress, should_finalize_partial=cancel.is_set)
        self.assertEqual(len(faults), 1)
        self.assertEqual(later, [])
        self.assertEqual(_hash(plan.target / first.relative_path), first.sha256)
        self.assertFalse((plan.target / second.relative_path).exists())
        self.assertEqual(database.read_bytes(), before)
        self.assertFalse(device_manifest.manifest_path(plan.target).exists())
        journal = caught.exception.recovery_directory / 'plan.json'
        self.assertEqual(json.loads(journal.read_bytes())['transaction_state'], 'executing')

    def test_pre_catalog_adoption_eio_retains_staged_media_and_journal(self):
        import errno
        selected, first, second = self._interrupt_first_export()
        retry = self._plan(selected, preserve_conflicts=True)
        adopted = retry.target / first.relative_path
        staged = retry.target / second.relative_path
        database = retry.target / 'iPod_Control/iTunes/iTunesDB'
        before = database.read_bytes()
        original = Path.lstat
        faults = []

        def observe(path, *args, **kwargs):
            if path == adopted and staged.exists():
                faults.append(path)
                raise OSError(errno.EIO, 'adopted file unavailable')
            return original(path, *args, **kwargs)

        with mock.patch.object(Path, 'lstat', observe):
            with self.assertRaises(dual_ipod.InterruptedMediaWrite) as caught:
                commit_dual_ipod_sync(retry)
        self.assertEqual(faults, [adopted])
        self.assertEqual(database.read_bytes(), before)
        self.assertEqual(_hash(staged), second.sha256)
        journal = caught.exception.recovery_directory / 'plan.json'
        self.assertEqual(json.loads(journal.read_bytes())['transaction_state'], 'executing')
        self.assertFalse(device_manifest.manifest_path(self.ipod).exists())

    def test_first_export_rejects_identical_replacement_at_plan_and_preflight(self):
        selected, first, _ = self._interrupt_first_export()
        retry = self._plan(selected, preserve_conflicts=True)
        self.assertEqual(len(retry.file_adoptions), 1)
        live = self.ipod / first.relative_path
        foreign = live.with_suffix('.other')
        foreign.write_bytes(live.read_bytes())
        foreign.replace(live)
        before = live.stat()
        self.assertFalse(self._plan(selected, preserve_conflicts=True).file_adoptions)
        result = commit_dual_ipod_sync(retry)
        self.assertEqual(result.recovered_media, 0)
        self.assertEqual(live.stat().st_ino, before.st_ino)
        self.assertNotIn('/' + first.relative_path.as_posix(), device_manifest.load(self.ipod)['files'])

    def _replace_first_adoption_at_publication(self, *, after):
        selected, first, _ = self._interrupt_first_export()
        retry = self._plan(selected, preserve_conflicts=True)
        self.assertEqual(len(retry.file_adoptions), 1)
        live = self.ipod / first.relative_path
        foreign = live.with_suffix('.other')
        foreign.write_bytes(live.read_bytes())
        identity = foreign.stat().st_ino
        manifest = device_manifest.manifest_path(self.ipod.resolve())
        original = DeviceSession.atomic_write

        def publish(session, path, data, **options):
            if path == manifest and not after:
                foreign.replace(live)
            result = original(session, path, data, **options)
            if path == manifest and after:
                foreign.replace(live)
            return result

        with mock.patch.object(DeviceSession, 'atomic_write', publish):
            with self.assertRaisesRegex(DualIpodError, 'adopted file changed'):
                commit_dual_ipod_sync(retry)
        self.assertEqual(live.stat().st_ino, identity)
        self.assertFalse(manifest.exists())

    def test_first_adoption_rechecked_before_manifest_rename(self):
        self._replace_first_adoption_at_publication(after=False)

    def test_first_adoption_rechecked_after_manifest_rename(self):
        self._replace_first_adoption_at_publication(after=True)

    def test_first_export_only_recovers_locally_witnessed_publications(self):
        selected, first, second = self._interrupt_first_export()
        # The incomplete journal alone cannot establish ownership of either file.
        receipt, = (self.media_cache.root / 'transaction-outcomes-v1').glob('*.json')
        proof = receipt.read_bytes()
        receipt.unlink()
        self.assertFalse(self._plan(selected, preserve_conflicts=True).file_adoptions)
        receipt.write_bytes(proof)
        foreign = self.ipod / second.relative_path
        foreign.parent.mkdir(parents=True, exist_ok=True)
        prepared = self.media_cache.materialize(second.media_plan)
        try:
            foreign.write_bytes(prepared.payload.read_bytes())
        finally:
            self.media_cache.discard(prepared)
        self.assertEqual(_hash(foreign), second.sha256)
        retry = self._plan(selected, preserve_conflicts=True)
        self.assertEqual([item.relative_path for item in retry.file_adoptions], [first.relative_path])
        self.assertEqual(len(retry.media_copies), 1)
        self.assertNotEqual(retry.media_copies[0].relative_path, second.relative_path)
        result = commit_dual_ipod_sync(retry)
        self.assertEqual((result.recovered_media, result.copied_media), (1, 1))
        self.assertEqual(_hash(foreign), second.sha256)
        self.assertNotIn('/' + second.relative_path.as_posix(), device_manifest.load(self.ipod)['files'])

    def test_two_destination_flush_failures_resume_only_freshly_proven_copies(self):
        import errno
        from soundbox import device_staging
        commit_dual_ipod_sync(self._plan())
        manifest = device_manifest.manifest_path(self.ipod)
        database = self.ipod / 'iPod_Control/iTunes/iTunesDB'
        baseline = manifest.read_bytes(), database.read_bytes()
        tracks = []
        for n in range(5):
            key = f'set{n}'
            source = self.sources / (key + '.wav')
            _wave(source, 1323, 300 + n, width=3)
            self.library.tracks_by_id[key] = Track(key, key, 'Fixture', source.as_uri())
            tracks.append(key)
        sets = Playlist('Sets', [], [*tracks, tracks[0]], pid='sets')
        self.library.playlists.append(sets)
        publish = device_staging.NewFilePublication.publish
        original_sync = os.fsync
        original_close = os.close
        for attempt in range(2):
            failed_handles = set()
            def close(fd):
                original_close(fd)
                if fd in failed_handles:
                    failed_handles.remove(fd)
                    raise OSError(errno.EIO, 'secondary close failure')
            plan = self._plan([sets])
            self.assertEqual(len(plan.file_adoptions), 2 * attempt)
            self.assertEqual(len(plan.media_copies), 5 - 2 * attempt)
            fail = plan.media_copies[2].relative_path
            def interrupt(publication):
                if publication.destination != self.ipod.resolve() / fail:
                    return publish(publication)
                def sync(fd):
                    if fd == publication.handle:
                        if attempt:
                            failed_handles.add(fd)
                        raise OSError(errno.EIO, 'device stopped accepting writes')
                    return original_sync(fd)
                with mock.patch.object(os, 'fsync', sync):
                    return publish(publication)
            with mock.patch.object(os, 'close', close), \
                    mock.patch.object(device_staging.NewFilePublication, 'publish', interrupt), \
                    mock.patch.object(dual_ipod.stock_delete, 'retire', wraps=dual_ipod.stock_delete.retire) as retire:
                with self.assertRaises(DualIpodError) as failure:
                    commit_dual_ipod_sync(plan)
                self.assertFalse(any(isinstance(call.args[0], DeviceSession) for call in retire.call_args_list))
            self.assertTrue(failure.exception.device_write_interrupted)
            if attempt:
                self.assertIn('secondary close failure', str(failure.exception.__cause__))
            self.assertEqual(failure.exception.recovery_status, 'recovery required')
            self.assertEqual((manifest.read_bytes(), database.read_bytes()), baseline)
            self.assertFalse((self.ipod / fail).exists())
            for item in plan.media_copies[:2]:
                self.assertEqual(_hash(self.ipod / item.relative_path), item.sha256)
            journal = failure.exception.recovery_directory / 'plan.json'
            self.assertEqual(json.loads(journal.read_bytes())['transaction_state'], 'executing')
            local = [json.loads(path.read_bytes()) for path in
                     (self.media_cache.root / 'transaction-outcomes-v1').glob('*.json')]
            self.assertEqual(sum(row['transaction_state'] == 'recovery required' for row in local), attempt + 1)
        retry = self._plan([sets])
        self.assertEqual(len(retry.file_adoptions), 4)
        self.assertEqual(len(retry.media_copies), 1)
        result = commit_dual_ipod_sync(retry)
        self.assertEqual((result.recovered_media, result.copied_media), (4, 1))
        self.assertEqual(json.loads(manifest.read_bytes())['playlists']['sets']['tracks'], sets.keys)
        for _ in range(3):
            repeat = self._plan([sets])
            self.assertFalse(repeat.requires_commit)
            self.assertEqual(commit_dual_ipod_sync(repeat).copied_media, 0)

    def test_interrupted_completed_media_is_verified_and_adopted_on_retry(self):
        commit_dual_ipod_sync(self._plan())
        second_source = self.sources / "second-unsafe24.wav"
        _wave(second_source, 1_323, 300, width=3)
        self.library.tracks_by_id["second-unsafe"] = Track(
            "second-unsafe", "Second Unsafe", "Fixture", second_source.as_uri())
        second = Playlist(
            "Second", [], ["second-unsafe"], pid="second")

        interrupted = self._plan([second])
        media = next(
            item for item in interrupted.media_copies
            if item.kind == "rockbox-media")
        prepared = self.media_cache.materialize(media.media_plan)
        try:
            landed = self.ipod / media.relative_path
            landed.parent.mkdir(parents=True, exist_ok=True)
            landed.write_bytes(prepared.payload.read_bytes())
        finally:
            self.media_cache.discard(prepared)
        manifest_path = device_manifest.manifest_path(self.ipod)
        baseline = _hash(manifest_path)
        recovery = (
            self.ipod / ".soundbox/dual-recovery"
            / f"20260802-120000-{baseline[:12]}"
        )
        recovery.mkdir(parents=True)
        journal = interrupted.summary()
        # Playlist membership may legitimately change between the interrupted
        # attempt and retry; exact overlapping files remain recoverable.
        journal["stock_safe_sources"] += 1
        (recovery / "plan.json").write_text(json.dumps(
            journal, indent=2, sort_keys=True))

        drift = engine.device_drift(self.library, self.ipod)
        self.assertIsNotNone(drift)
        self.assertIn(
            ("interrupted-transaction", "Interrupted iPod sync recovery"),
            drift.changed,
        )

        retry = self._plan([second])
        self.assertEqual(len(retry.media_copies), 0)
        self.assertEqual(len(retry.file_adoptions), 1)
        self.assertEqual(
            retry.summary()["recovered_rockbox_media_files"], 1)
        self.assertEqual(
            retry.progress_total,
            len(retry.stock.copies) + 1,
        )

        self.dual_usb_pace.reset_mock()
        progress = []
        result = commit_dual_ipod_sync(
            retry,
            on_progress=lambda done, total, label: progress.append(
                (done, total, label)),
        )
        self.dual_usb_pace.assert_not_called()
        self.assertEqual(result.copied_media, 0)
        self.assertEqual(result.recovered_media, 1)
        self.assertIn(
            (1, retry.progress_total, str(media.relative_path)),
            progress,
        )
        manifest = device_manifest.load_composite(self.ipod)
        device_path = "/" + str(media.relative_path).replace(os.sep, "/")
        self.assertEqual(
            manifest["files"][device_path]["sha256"], media.sha256)

    def test_no_journal_never_claims_or_replaces_an_unindexed_song(self):
        commit_dual_ipod_sync(self._plan())
        source = self.sources / 'other24.wav'
        _wave(source, 1323, 310, width=3)
        self.library.tracks_by_id['other'] = Track('other', 'Other', 'Fixture', source.as_uri())
        other = Playlist('Other', [], ['other'], pid='other')
        self.library.playlists.append(other)
        initial = self._plan([other])
        item, = initial.media_copies
        existing = self.ipod / item.relative_path
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_bytes(b'x' * item.size)
        retry = self._plan([other], preserve_conflicts=True)
        self.assertFalse(retry.file_adoptions)
        self.assertNotEqual(retry.media_copies[0].relative_path, item.relative_path)
        result = commit_dual_ipod_sync(retry)
        self.assertEqual((result.recovered_media, result.copied_media), (0, 1))
        self.assertEqual(existing.read_bytes(), b'x' * item.size)
        self.assertEqual(_hash(self.ipod / retry.media_copies[0].relative_path), item.sha256)
        self.assertFalse(self._plan([other], preserve_conflicts=True).requires_commit)

    def test_recovery_inventory_skips_indexed_stock_song_stats(self):
        commit_dual_ipod_sync(self._plan())
        catalog = device_manifest.load_composite(self.ipod)
        indexed = {self.ipod.resolve() / name.lstrip('/') for name, row in catalog['files'].items()
                   if row['kind'] == 'shared-stock-media'}
        self.assertTrue(indexed)
        baseline = _hash(device_manifest.manifest_path(self.ipod))
        recovery = self.ipod / '.soundbox/dual-recovery' / f'20260802-120000-{baseline[:12]}'
        recovery.mkdir(parents=True)
        journal = self._plan().summary()
        journal['generation'] = catalog['generation'] + 1
        (recovery / 'plan.json').write_text(json.dumps(journal))
        is_file = Path.is_file
        def check(path):
            self.assertNotIn(path, indexed)
            return is_file(path)
        with mock.patch.object(Path, 'is_file', check):
            plan = self._plan(audit_existing=False)
        self.assertIsNotNone(plan.interrupted_verifier)

    def test_retry_preserves_multiple_bad_copies_and_rebinds_artwork_and_playlists(self):
        commit_dual_ipod_sync(self._plan())
        keys = []
        for index in range(5):
            key = f'set{index}'
            source = self.sources / (key + '.wav')
            _wave(source, 1323, 300 + index, width=3)
            self.library.tracks_by_id[key] = Track(key, key, 'Fixture', source.as_uri())
            self.art_cache.values[key] = self.art_cache.values['unsafe']
            keys.append(key)
        sets = Playlist('Sets', [], keys + [keys[0]], pid='sets')
        other = Playlist('Other', [], keys[:2], pid='other')
        self.library.playlists.extend([sets, other])
        playlists = [sets, other]
        initial = self._plan(playlists)
        baseline = _hash(device_manifest.manifest_path(self.ipod))
        recovery = self.ipod / '.soundbox/dual-recovery' / f'20260802-120000-{baseline[:12]}'
        recovery.mkdir(parents=True)
        (recovery / 'plan.json').write_text(json.dumps(initial.summary()))
        originals = {}
        for index, item in enumerate(initial.media_copies[:4]):
            path = self.ipod / item.relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            prepared = self.media_cache.materialize(item.media_plan)
            try:
                data = bytearray(prepared.payload.read_bytes())
            finally:
                self.media_cache.discard(prepared)
            if index < 2:
                data[len(data)//2] ^= 1
            if index == 2:
                data.pop()
            path.write_bytes(data)
            originals[path] = bytes(data)
        for image in initial.artwork_copies:
            if image.relative_path.parent == initial.media_copies[0].relative_path.parent:
                path = self.ipod / image.relative_path
                path.write_bytes(image.source.read_bytes())
                originals[path] = path.read_bytes()
        blocked = self.ipod / initial.media_copies[0].relative_path.parent.parent / (
            'SoundBox-' + initial.media_copies[0].sha256[:16] + '-1')
        blocked.mkdir()
        retry = self._plan(playlists, preserve_conflicts=True)
        result = commit_dual_ipod_sync(retry)
        self.assertEqual((result.recovered_media, result.copied_media), (1, 4))
        self.assertFalse(list(blocked.iterdir()))
        for path, data in originals.items():
            self.assertEqual(path.read_bytes(), data)
        catalog = device_manifest.load_composite(self.ipod)
        media = {}
        for name, row in catalog['files'].items():
            path = self.ipod / name.lstrip('/')
            self.assertEqual(_hash(path), row['sha256'])
            if row['kind'] == 'rockbox-media':
                media[Path(row['source']).stem] = name
        for playlist in playlists:
            entry = next(item for item in result.resolved_plan.playlists if item.playlist_key == playlist.pid)
            lines = (self.ipod / entry.relative_path).read_text().splitlines()
            self.assertEqual([line for line in lines if line.startswith('/')], [media[k] for k in playlist.keys])
        self.assertFalse(self._plan(playlists, preserve_conflicts=True).requires_commit)

    def test_interrupted_completed_media_is_verified_before_commit_writes(self):
        commit_dual_ipod_sync(self._plan())
        second_source = self.sources / "second-unsafe24.wav"
        _wave(second_source, 1_323, 300, width=3)
        self.library.tracks_by_id["second-unsafe"] = Track(
            "second-unsafe", "Second Unsafe", "Fixture", second_source.as_uri())
        second = Playlist("Second", [], ["second-unsafe"], pid="second")
        interrupted = self._plan([second])
        media = next(
            item for item in interrupted.media_copies
            if item.kind == "rockbox-media")
        landed = self.ipod / media.relative_path
        landed.parent.mkdir(parents=True, exist_ok=True)
        landed.write_bytes(b"x" * media.size)
        baseline = _hash(device_manifest.manifest_path(self.ipod))
        recovery = (
            self.ipod / ".soundbox/dual-recovery"
            / f"20260802-120001-{baseline[:12]}"
        )
        recovery.mkdir(parents=True)
        (recovery / "plan.json").write_text(json.dumps(
            interrupted.summary(), indent=2, sort_keys=True))

        manifest_path = device_manifest.manifest_path(self.ipod)
        manifest_before = manifest_path.read_bytes()
        retry = self._plan([second])
        self.assertEqual(len(retry.file_adoptions), 1)

        with self.assertRaisesRegex(
                RuntimeError, "changed after dry-run"):
            commit_dual_ipod_sync(retry)
        self.assertEqual(manifest_path.read_bytes(), manifest_before)
        self.assertEqual(landed.read_bytes(), b"x" * media.size)

    def test_inner_stock_failure_keeps_both_existing_catalogs(self):
        import errno
        from soundbox import device_staging
        commit_dual_ipod_sync(self._plan())
        source = self.sources / 'new-stock.wav'
        _wave(source, 1323, 300)
        self.library.tracks_by_id['new'] = Track('new', 'New', 'Fixture', source.as_uri())
        selected = [Playlist('Second', [], ['new'], pid='second')]
        plan = self._plan(selected)
        database = self.ipod / 'iPod_Control/iTunes/iTunesDB'
        manifest = device_manifest.manifest_path(self.ipod)
        baseline = database.read_bytes(), manifest.read_bytes()
        original = device_staging.NewFilePublication.publish
        failed = self.ipod.resolve() / plan.stock.copies[0].relative_path
        def publish(output):
            if output.destination == failed:
                raise device_staging.DestinationWriteError(errno.EIO, 'stock offline')
            original(output)
        with mock.patch.object(device_staging.NewFilePublication, 'publish', publish):
            with self.assertRaises(dual_ipod.InterruptedMediaWrite) as caught:
                commit_dual_ipod_sync(plan)
        self.assertTrue(caught.exception.device_write_interrupted)
        self.assertEqual((database.read_bytes(), manifest.read_bytes()), baseline)
        self.assertFalse(failed.exists())
        commit_dual_ipod_sync(self._plan(selected))
        self.assertNotEqual(database.read_bytes(), baseline[0])
        self.assertNotEqual(manifest.read_bytes(), baseline[1])

    def test_interrupted_stock_media_is_verified_and_adopted_on_retry(self):
        commit_dual_ipod_sync(self._plan())
        second_source = self.sources / "second-safe.wav"
        _wave(second_source, 1_323, 300)
        self.library.tracks_by_id["second-safe"] = Track(
            "second-safe", "Second Safe", "Fixture", second_source.as_uri())
        second = Playlist("Second", [], ["second-safe"], pid="second")
        interrupted = self._plan([second])
        stock_copy = interrupted.stock.copies[0]
        landed = self.ipod / stock_copy.relative_path
        landed.parent.mkdir(parents=True, exist_ok=True)
        if stock_copy.media_plan is not None:
            prepared = self.media_cache.materialize(stock_copy.media_plan)
            try:
                landed.write_bytes(prepared.payload.read_bytes())
            finally:
                self.media_cache.discard(prepared)
        else:
            landed.write_bytes(stock_copy.source.read_bytes())
        baseline = _hash(device_manifest.manifest_path(self.ipod))
        recovery = (
            self.ipod / ".soundbox/dual-recovery"
            / f"20260802-120002-{baseline[:12]}"
        )
        recovery.mkdir(parents=True)
        (recovery / "plan.json").write_text(json.dumps(
            interrupted.summary(), indent=2, sort_keys=True))

        retry = self._plan([second])
        self.assertEqual(len(retry.stock.copies), 0)
        self.assertEqual(len(retry.stock.adoptions), 1)
        self.assertEqual(retry.summary()["recovered_stock_tracks"], 1)

        from threading import Event
        from soundbox.operation_control import operation_scope
        events = []
        with operation_scope(Event(), lambda *event: events.append(event)):
            result = commit_dual_ipod_sync(retry)
        self.assertEqual([event[3] for event in events if event[0] == 'iPod recovery verified'],
                         [stock_copy.relative_path.as_posix()])
        self.assertEqual(result.stock.copied_tracks, 0)
        self.assertEqual(result.stock.recovered_tracks, 1)
        tracks = get_ipod_tracks(read_ipod(self.ipod))
        self.assertIn(
            stock_copy.location,
            {str(item.get("location") or "") for item in tracks},
        )

    def test_collection_removal_keeps_media_referenced_by_another_playlist(self):
        commit_dual_ipod_sync(self._plan())
        second = Playlist(
            "Second Unsafe", [], ["unsafe"], pid="second-unsafe")
        self.library.playlists.append(second)
        commit_dual_ipod_sync(self._plan([second]))
        manifest_before = device_manifest.load_composite(self.ipod)
        unsafe_path = next(
            self.ipod / path.lstrip("/")
            for path, row in manifest_before["files"].items()
            if row.get("kind") == "rockbox-media"
        )
        self.library.removed_by_playlist[self.playlist.pid] = {"unsafe": "now"}
        current = device_manifest.managed_current_playlists(
            manifest_before, self.library)

        plan = plan_dual_ipod_sync(
            self.library,
            current,
            self.ipod,
            model_number="MA446",
            filesystem="msdos",
            rockbox_media_cache=self.media_cache,
            rockbox_art_cache=self.rockbox_art_cache,
            art_cache=self.art_cache,
            stock_art_cache=self.stock_art_cache,
            stock_shadow_store=self.stock_shadow_store,
            identity_key="fixture-device",
            reconcile=True,
            usb_family='iPod Video',
        )

        self.assertFalse(any(
            item.relative_path == unsafe_path.relative_to(self.ipod)
            for item in plan.orphan_deletes))
        commit_dual_ipod_sync(plan)
        self.assertTrue(unsafe_path.is_file())
        manifest_after = device_manifest.load_composite(self.ipod)
        row = manifest_after["files"][
            "/" + str(unsafe_path.relative_to(self.ipod))]
        self.assertEqual(row["playlists"], ["second-unsafe"])

    def test_orphan_cleanup_waits_for_manifest_publication(self):
        commit_dual_ipod_sync(self._plan())
        manifest_path = device_manifest.manifest_path(self.ipod)
        manifest_before = manifest_path.read_bytes()
        database = self.ipod / "iPod_Control/iTunes/iTunesDB"
        database_before = database.read_bytes()
        manifest = device_manifest.load_composite(self.ipod)
        unsafe_path = next(
            self.ipod / path.lstrip("/")
            for path, row in manifest["files"].items()
            if row.get("kind") == "rockbox-media"
        )
        self.library.hidden_ids.add("unsafe")
        current = device_manifest.managed_current_playlists(
            manifest, self.library)
        plan = plan_dual_ipod_sync(
            self.library,
            current,
            self.ipod,
            model_number="MA446",
            filesystem="msdos",
            rockbox_media_cache=self.media_cache,
            rockbox_art_cache=self.rockbox_art_cache,
            art_cache=self.art_cache,
            stock_art_cache=self.stock_art_cache,
            stock_shadow_store=self.stock_shadow_store,
            identity_key="fixture-device",
            reconcile=True,
            usb_family='iPod Video',
        )
        real_write = DeviceSession.atomic_write

        def fail_manifest(session, destination, data, **kwargs):
            if Path(destination).name == "manifest.json":
                raise OSError("injected orphan manifest failure")
            return real_write(session, destination, data, **kwargs)

        with mock.patch.object(DeviceSession, "atomic_write", fail_manifest):
            with self.assertRaisesRegex(OSError, "orphan manifest failure"):
                commit_dual_ipod_sync(plan)

        self.assertTrue(unsafe_path.is_file())
        self.assertEqual(manifest_path.read_bytes(), manifest_before)
        self.assertEqual(database.read_bytes(), database_before)

    def test_orphan_cleanup_failure_rolls_back_before_manifest(self):
        commit_dual_ipod_sync(self._plan())
        manifest_path = device_manifest.manifest_path(self.ipod)
        manifest_before = manifest_path.read_bytes()
        database_path = self.ipod / "iPod_Control/iTunes/iTunesDB"
        database_before = database_path.read_bytes()
        manifest = device_manifest.load_composite(self.ipod)
        unsafe_path = next(
            self.ipod / path.lstrip("/")
            for path, row in manifest["files"].items()
            if row.get("kind") == "rockbox-media"
        )
        self.library.hidden_ids.add("unsafe")
        current = device_manifest.managed_current_playlists(
            manifest, self.library)
        plan = plan_dual_ipod_sync(
            self.library,
            current,
            self.ipod,
            model_number="MA446",
            filesystem="msdos",
            rockbox_media_cache=self.media_cache,
            rockbox_art_cache=self.rockbox_art_cache,
            art_cache=self.art_cache,
            stock_art_cache=self.stock_art_cache,
            stock_shadow_store=self.stock_shadow_store,
            identity_key="fixture-device",
            reconcile=True,
            usb_family='iPod Video',
        )
        real_replace = os.replace

        def fail_unsafe_replace(source, destination, **kwargs):
            if Path(source).resolve() == unsafe_path.resolve():
                raise OSError("injected orphan cleanup failure")
            return real_replace(source, destination, **kwargs)

        with mock.patch("soundbox.dual_ipod.os.replace", fail_unsafe_replace):
            with self.assertRaisesRegex(OSError, "orphan cleanup failure"):
                commit_dual_ipod_sync(plan)

        self.assertTrue(unsafe_path.is_file())
        self.assertEqual(manifest_path.read_bytes(), manifest_before)
        self.assertEqual(database_path.read_bytes(), database_before)

    def test_composite_rename_delete_rolls_back_if_manifest_publish_fails(self):
        commit_dual_ipod_sync(self._plan())
        manifest_path = device_manifest.manifest_path(self.ipod)
        manifest_before = manifest_path.read_bytes()
        database_before = _hash(self.ipod / "iPod_Control/iTunes/iTunesDB")
        old_playlist = self.ipod / "Playlists/1. Dual Test.m3u8"
        old_payload = old_playlist.read_bytes()
        self.playlist.name = "Moved"
        self.playlist.folder_path = ["Other"]
        plan = plan_dual_ipod_sync(
            self.library,
            [self.playlist],
            self.ipod,
            model_number="MA446",
            filesystem="msdos",
            rockbox_media_cache=self.media_cache,
            rockbox_art_cache=self.rockbox_art_cache,
            art_cache=self.art_cache,
            stock_art_cache=self.stock_art_cache,
            stock_shadow_store=self.stock_shadow_store,
            identity_key="fixture-device",
            reconcile=True,
            usb_family='iPod Video',
        )
        new_playlist = self.ipod / plan.playlists[0].relative_path
        real_write = DeviceSession.atomic_write

        def fail_manifest(session, destination, data, **kwargs):
            if Path(destination).name == "manifest.json":
                raise OSError("injected reconcile manifest failure")
            return real_write(session, destination, data, **kwargs)

        with mock.patch.object(DeviceSession, "atomic_write", fail_manifest):
            with self.assertRaisesRegex(
                    OSError, "reconcile manifest failure"):
                commit_dual_ipod_sync(plan)

        self.assertEqual(manifest_path.read_bytes(), manifest_before)
        self.assertEqual(old_playlist.read_bytes(), old_payload)
        self.assertFalse(new_playlist.exists())
        self.assertEqual(
            _hash(self.ipod / "iPod_Control/iTunes/iTunesDB"), database_before)


if __name__ == "__main__":
    unittest.main()

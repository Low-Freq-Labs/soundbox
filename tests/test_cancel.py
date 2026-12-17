"""Cancel semantics — a cancelled export must leave the device USABLE and
RESUMABLE, never a lie:
  • completed playlists (earlier jobs) stay fully complete;
  • the interrupted playlist gets an honest m3u8 of only what's on the device;
  • its manifest sig is poisoned so drift flags it and the next Sync finishes;
  • the finishing Sync restores the full m3u8 + a clean manifest.
"""

import tempfile
import unittest
from unittest import mock
from threading import Event
from pathlib import Path
from urllib.parse import quote

from soundbox import engine, manifest
from soundbox.library import Library, Playlist, Track


class TestCancelSemantics(unittest.TestCase):
    def setUp(self):
        self.dev = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="dev_")))
        self.src = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="src_")))
        for n in ("a.wav", "B.wav", "c.wav"):
            (self.src / n).write_bytes(b"RIFF" + n.encode())

    def _t(self, tid, fn):
        uri = "file://localhost" + quote(str(self.src / fn))
        return Track(track_id=tid, name=tid.upper(), artist="Artist",
                     location_uri=uri, bpm="140.00", key="2A", total_time=200)

    def _lib(self, *pls):
        tracks = {k: self._t(k, f"{k}.wav") for k in ("a", "b", "c")}
        return Library(tracks_by_id=tracks, playlists=list(pls), source=Path("x"))

    def _m3u8(self, rel):
        return (self.dev / "Playlists" / rel).read_text(encoding="utf-8")

    def test_cancel_mid_copy_is_usable_and_resumable(self):
        pl = Playlist(name="BIG", folder_path=[], keys=["a", "b", "c"], pid="1")
        lib = self._lib(pl)

        # Cancel after the first file has been copied.
        copied = 0

        def on_progress(done, total, label):
            nonlocal copied
            copied = done

        rep = engine.export_playlists(lib, [pl], self.dev,
                                      on_progress=on_progress,
                                      should_cancel=lambda: copied >= 1)
        self.assertTrue(rep.cancelled)

        # m3u8 exists, lists ONLY what's on the device, and says why.
        text = self._m3u8("BIG.m3u8")
        self.assertIn("/Music/Artist/A/A.wav", text)
        self.assertNotIn("/Music/Artist/C/C.wav", text)
        self.assertIn("# CANCELLED: 2 track(s) not exported", text)

        # Manifest records the playlist but with a poisoned sig → drift flags it.
        m = manifest.load(self.dev)
        self.assertEqual(m["playlists"]["1"]["sig"], "partial")
        dr = engine.device_drift(lib, self.dev)
        self.assertEqual([k for k, _ in dr.changed], ["1"])

        # One Sync finishes the job: full m3u8, real sig, no more drift.
        engine.resync_device(lib, self.dev)
        text = self._m3u8("BIG.m3u8")
        for t in ("A", "B", "C"):
            self.assertIn(f"/Music/Artist/{t}/{t}.wav", text)
        self.assertNotIn("CANCELLED", text)
        self.assertEqual(manifest.load(self.dev)["playlists"]["1"]["sig"],
                         manifest.playlist_sig(pl))
        self.assertFalse(engine.device_drift(lib, self.dev).any())

    def test_completed_playlist_before_cancel_stays_complete(self):
        # A fully saved selection survives Cancel before any requested song
        # in a later selection is usable. No empty replacement is published.
        p1 = Playlist(name="DONE", folder_path=[], keys=["a"], pid="1")
        p2 = Playlist(name="CUT", folder_path=[], keys=["b", "c"], pid="2")
        lib = self._lib(p1, p2)
        engine.export_playlists(lib, [p1], self.dev)
        manifest_path = self.dev / '.soundbox/manifest.json'
        before = manifest_path.read_bytes(), manifest_path.stat().st_ino, manifest_path.stat().st_mtime_ns
        rep = engine.export_playlists(lib, [p2], self.dev,
                                      should_cancel=lambda: True)
        self.assertTrue(rep.cancelled)

        self.assertIn("/Music/Artist/A/A.wav", self._m3u8("DONE.m3u8"))
        m = manifest.load(self.dev)
        self.assertEqual(m["playlists"]["1"]["sig"], manifest.playlist_sig(p1))
        self.assertNotIn("2", m["playlists"])
        self.assertFalse((self.dev / 'Playlists/CUT.m3u8').exists())
        self.assertEqual((manifest_path.read_bytes(), manifest_path.stat().st_ino,
                          manifest_path.stat().st_mtime_ns), before)
        self.assertEqual(p2.keys, ['b', 'c'])
        # Unstarted source intention is complete; no new managed binding was saved.
        self.assertFalse(engine.device_drift(lib, self.dev).any())

    def test_cancel_with_everything_already_present_is_clean(self):
        # Cancelling a RE-export (all files already on device) loses nothing:
        # entries all exist → full m3u8, no partial flag.
        pl = Playlist(name="AGAIN", folder_path=[], keys=["a", "b"], pid="1")
        lib = self._lib(pl)
        engine.export_playlists(lib, [pl], self.dev)
        from soundbox.sync import DeviceSession
        from soundbox.operation_control import operation_scope
        saved=manifest.manifest_path(self.dev).read_bytes();previous=self._m3u8('AGAIN.m3u8')
        stopped=Event()
        def stop(_done,_total,_label):stopped.set()
        with mock.patch.object(DeviceSession,'atomic_write',side_effect=AssertionError('Cancelled untouched export wrote a playlist')):
            with operation_scope(stopped):
                rep = engine.export_playlists(lib, [pl], self.dev,on_progress=stop,should_cancel=stopped.is_set)
        self.assertTrue(rep.cancelled)
        text = self._m3u8("AGAIN.m3u8")
        self.assertIn("/Music/Artist/A/A.wav", text)
        self.assertIn("/Music/Artist/B/B.wav", text)
        self.assertNotIn("CANCELLED", text)
        self.assertEqual(manifest.load(self.dev)["playlists"]["1"]["sig"],
                         manifest.playlist_sig(pl))
        self.assertEqual(self._m3u8('AGAIN.m3u8'),previous)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(),saved)

    def test_cancelled_partial_playlist_never_adopts_an_unknown_existing_audio_path(self):
        pl=Playlist('PARTIAL',[],['a','b','c'],pid='1');lib=self._lib(pl)
        foreign=self.dev/'Music/Artist/B/B.wav';foreign.parent.mkdir(parents=True);foreign.write_bytes(b'foreign recording')
        entity=foreign.stat().st_ino;done=0
        def progress(current,_total,_label):
            nonlocal done
            done=current
        report=engine.export_playlists(lib,[pl],self.dev,on_progress=progress,should_cancel=lambda:done>=1)
        self.assertTrue(report.cancelled);text=self._m3u8('PARTIAL.m3u8')
        self.assertIn('/Music/Artist/A/A.wav',text.splitlines())
        self.assertNotIn('/Music/Artist/B/B.wav',text.splitlines())
        self.assertEqual(foreign.read_bytes(),b'foreign recording');self.assertEqual(foreign.stat().st_ino,entity)
        self.assertEqual(manifest.load(self.dev)['playlists']['1']['sig'],'partial')

    def test_immediate_cancel_preserves_same_owner_tree_flat_alias_without_writes(self):
        from soundbox import sync as sync_mod
        from soundbox.operation_control import operation_scope
        pl=Playlist('ROOT',[],['a','b'],pid='root');lib=self._lib(pl)
        sync_mod.run(lib,[pl],self.dev,layout='both',dry_run=False)
        before=manifest.manifest_path(self.dev).read_bytes();text=self._m3u8('ROOT.m3u8');stopped=Event()
        def stop(_done,_total,_label):stopped.set()
        with operation_scope(stopped),mock.patch.object(sync_mod.DeviceSession,'atomic_write',side_effect=AssertionError('Unchanged cancelled playlist was rewritten')):
            report=sync_mod.run(lib,[pl],self.dev,layout='both',dry_run=False,on_progress=stop,should_cancel=stopped.is_set)
        self.assertTrue(report.cancelled);self.assertEqual(self._m3u8('ROOT.m3u8'),text)
        self.assertEqual(manifest.manifest_path(self.dev).read_bytes(),before)


if __name__ == "__main__":
    unittest.main()


class TestResyncCancel(unittest.TestCase):
    def setUp(self):
        self.dev = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="dev_")))
        self.src = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="src_")))
        for n in ("a.wav", "B.wav"):
            (self.src / n).write_bytes(b"RIFF" + n.encode())

    def _t(self, tid, fn):
        uri = "file://localhost" + quote(str(self.src / fn))
        return Track(track_id=tid, name=tid.upper(), artist="Artist",
                     location_uri=uri, bpm="140.00", key="2A", total_time=200)

    def test_cancelled_resync_defers_prune_and_forget(self):
        # Export two playlists, then delete one from rekordbox. A CANCELLED resync
        # must not prune its music or forget it — the next Sync finishes cleanup.
        tracks = {k: self._t(k, f"{k}.wav") for k in ("a", "b")}
        p1 = Playlist(name="KEEP", folder_path=[], keys=["a"], pid="1")
        p2 = Playlist(name="GONE", folder_path=[], keys=["b"], pid="2")
        lib1 = Library(tracks_by_id=tracks, playlists=[p1, p2], source=Path("x"))
        engine.export_playlists(lib1, [p1, p2], self.dev)

        lib2 = Library(tracks_by_id=tracks, playlists=[p1], source=Path("x"))
        rep = engine.resync_device(lib2, self.dev, should_cancel=lambda: True)
        self.assertTrue(rep.cancelled)
        # music NOT pruned, manifest NOT forgotten → still resumable
        self.assertTrue((self.dev / "Music/Artist/B").is_dir())
        self.assertIn("2", manifest.load(self.dev)["playlists"])

        # The next (uncancelled) Sync completes the cleanup.
        engine.resync_device(lib2, self.dev)
        self.assertFalse((self.dev / "Music/Artist/B").exists())
        self.assertNotIn("2", manifest.load(self.dev)["playlists"])
        self.assertTrue((self.dev / "Music/Artist/A").is_dir())  # shared-safe keep

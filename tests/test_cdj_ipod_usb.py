"""Stale CDJ requests cannot publish to stock or Rockbox trees."""
from dataclasses import replace
import unittest

from soundbox import cdj_transaction as tx
from tests import test_cdj_transaction as fixtures


class CdjIpodUsb(unittest.TestCase):
    def setUp(self):
        self.case=fixtures.CdjTransactionTests();self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.target=self.case.target
        self.plan=self.case.plan()
        for name in ('iPod_Control/iTunes/iTunesDB','iPod_Control/Artwork/ArtworkDB',
                     'iPod_Control/Artwork/F1060_1.ithmb','iPod_Control/Music/F00/OLD.wav',
                     '.rockbox/config.cfg','.soundbox/manifest.json','Music/rockbox.wav','Playlists/old.m3u8'):
            self.case.put(self.target/name,('protected '+name).encode())
        self.before=self.protected()


    def session(self):
        return tx.CdjSession(self.target,[],token=self.case.token,volume_uuid=self.case.volume,target_role='ipod_usb')

    def protected(self):
        result={}
        for tree in ('iPod_Control','.rockbox','.soundbox','Music','Playlists'):
            for path in (self.target/tree).rglob('*'):
                if path.is_file():
                    info=path.stat();result[path.relative_to(self.target).as_posix()]=(path.read_bytes(),info.st_ino,info.st_mode,info.st_mtime_ns)
        return result

    def test_legacy_plan_and_generic_plan_both_refuse_before_publication(self):
        for role in ('generic_usb','ipod_usb'):
            with self.subTest(role=role), self.assertRaises(ValueError):
                tx.commit(replace(self.plan,target_role=role))
            self.case.assert_old_generation()
            self.assertFalse((self.target/tx.JOURNAL).exists())
            self.assertEqual(self.protected(),self.before)

    def test_default_role_and_unknown_role_do_not_admit_an_ipod(self):
        for role in ('generic_usb','stock_ipod','ipod_usb',True):
            with self.subTest(role=role), self.assertRaises(ValueError):
                tx.CdjSession(self.target,[],token=self.case.token,volume_uuid=self.case.volume,target_role=role)
        self.assertEqual(self.protected(),self.before)

    def test_explicit_role_refuses_missing_false_linked_or_case_aliased_layout(self):
        marker=self.target/'iPod_Control';saved=self.target/'held-stock';marker.rename(saved)
        for shape in ('missing','file','symlink','case'):
            with self.subTest(shape=shape):
                if shape=='file':marker.write_bytes(b'not an iPod directory')
                elif shape=='symlink':marker.symlink_to(saved,target_is_directory=True)
                elif shape=='case':(self.target/'ipod_control').mkdir()
                with self.assertRaises(ValueError):self.session()
                if shape=='case':(self.target/'ipod_control').rmdir()
                elif marker.exists() or marker.is_symlink():marker.unlink()
        saved.rename(marker)
        self.assertEqual(self.protected(),self.before)

    def test_marker_replacement_after_plan_refuses_before_publication(self):
        plan=self.plan;marker=self.target/'iPod_Control';marker.rename(self.target/'saved-stock');marker.mkdir()
        with self.assertRaisesRegex(ValueError,'generic USB'):tx.commit(plan)
        self.case.assert_old_generation()
        marker.rmdir();(self.target/'saved-stock').rename(marker)
        self.assertEqual(self.protected(),self.before)

    def test_live_session_revalidates_layout_and_rejects_other_firmware_destinations(self):
        for path in ('iPod_Control/iTunes/iTunesDB','.rockbox/config.cfg','.soundbox/manifest.json',
                     'Music/rockbox.wav','Playlists/old.m3u8',
                     '.soundbox-cdj/../iPod_Control/iTunes/iTunesDB',
                     'PIONEER/../iPod_Control/iTunes/iTunesDB'):
            with self.subTest(path=path),self.assertRaisesRegex(ValueError,'generic USB'):
                self.case.session.atomic_write(self.target/path,b'forbidden')
        (self.target/'.PIONEER').mkdir()
        with self.assertRaises(ValueError):self.case.session.guard(self.target/'Contents/new.wav')
        (self.target/'.PIONEER').rmdir()
        self.assertEqual(self.protected(),self.before)

    def test_role_preserves_source_and_mount_guards(self):
        with self.assertRaises(ValueError):
            tx.CdjSession(self.target,[],token=self.case.token+1,volume_uuid=self.case.volume,target_role='ipod_usb')
        with self.assertRaises(ValueError):
            tx.CdjSession(self.target,[self.target/'iPod_Control/Music/source.wav'],token=self.case.token,
                          volume_uuid=self.case.volume,target_role='ipod_usb')
        self.assertEqual(self.protected(),self.before)

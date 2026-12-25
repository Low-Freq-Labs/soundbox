"""Live export facts never masquerade as committed device catalog counts."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QTreeWidgetItem

from desktop.device_progress import IpodPendingCounts
from desktop.stock_device_view import StockIpodPages, DeviceSongRow
from soundbox.device_operations import DeviceSessionIdentity
from soundbox.manifest import COMPOSITE_EXPORT_PROFILE


def media(name, path, kind='rockbox-media'):
    return SimpleNamespace(source=Path('/generated/source') / name,
                           relative_path=Path(path), kind=kind)


def stock(copies=(), rewrites=(), adoptions=()):
    return SimpleNamespace(target=Path('/generated/device'), target_mount_identity=(7, 8),
        identity_key='generated-native', copies=copies, rewrites=rewrites, adoptions=adoptions,
        final_track_count=2, existing_track_count=1, playlist_names=('Set',))


def manifest(tracks, files):
    return json.dumps(dict(schema=3, profile=COMPOSITE_EXPORT_PROFILE,
                           playlists={'set':dict(tracks=tracks)}, files=files)).encode()


def dual():
    existing = {'/iPod_Control/Music/F00/OLD.wav':dict(kind='shared-stock-media', dbid=1)}
    new = dict(existing)
    new['/iPod_Control/Music/F00/NEW.wav'] = dict(kind='shared-stock-media', dbid=2)
    new['/Music/new.flac'] = dict(kind='rockbox-media')
    native = stock(copies=(media('native.wav', 'iPod_Control/Music/F00/NEW.wav'),))
    return SimpleNamespace(target=native.target, target_mount_identity=(7, 8), stock=native,
        media_copies=(media('rockbox.flac', 'Music/new.flac'),), file_rewrites=(), file_adoptions=(),
        artwork_copies=(media('cover.bmp', 'iPod_Control/Music/F00/NEW.bmp', 'rockbox-artwork'),),
        manifest_payload=manifest(['old', 'new', 'rockbox', 'new'], new),
        manifest_payload_before=manifest(['old', 'old'], existing))


class PendingCountEvents(unittest.TestCase):
    def verify(self, counts, index, name, total):
        counts.observe('iPod song', index, total, name)
        counts.observe('iPod song verified', index, total, name)

    def test_dual_counts_follow_actual_rockbox_then_native_order_without_io(self):
        with mock.patch.object(Path, 'open', side_effect=AssertionError('pending UI read')):
            counts = IpodPendingCounts.from_plan(dual())
            self.assertEqual(counts.committed, dict(managed=1, itunes=1, rockbox=0, playlists=1))
            self.assertEqual(counts.planned, dict(managed=3, itunes=2, rockbox=1, playlists=1))
            self.verify(counts, 1, 'rockbox.flac', 2)
            rows = dict(counts.rows())
            self.assertIn('1/1 new verified', rows['Pending Rockbox-only tracks'])
            self.assertIn('0/1 new verified', rows['Pending iTunes tracks'])
            self.assertTrue(counts.observe('Copying to device', 0, 26678, 'NEW.bmp'))
            self.assertEqual(counts.activity, 'Copying Rockbox artwork')
            self.assertTrue(counts.observe('Verifying device copy', 0, 26678, 'NEW.bmp'))
            self.assertEqual(counts.activity, 'Verifying Rockbox artwork')
            self.verify(counts, 2, 'native.wav', 2)
            self.assertIn('1/1 new verified', dict(counts.rows())['Pending iTunes tracks'])
            self.assertEqual(counts.committed['itunes'], 1)
            self.assertTrue(all('not yet saved' in value for key,value in counts.rows() if key.startswith('Pending ') and key != 'Pending playlist catalog'))

    def test_recovered_rockbox_file_has_only_a_device_path_and_no_copy_event(self):
        from soundbox.dual_ipod import DualFileAdoption
        plan = dual()
        plan.media_copies = ()
        plan.file_adoptions = (DualFileAdoption(Path('Music/new.flac'), 123, 'a' * 64, 'rockbox-media'),)
        counts = IpodPendingCounts.from_plan(plan)
        self.assertEqual(counts.unmeasured, {('rockbox', 'Music/new.flac', False, 'new.flac')})
        self.assertEqual(len(counts.steps), 1)
        self.verify(counts, 1, 'native.wav', 1)
        rows = dict(counts.rows())
        self.assertIn('1/1 new verified', rows['Pending iTunes tracks'])
        self.assertIn('0/1 new verified', rows['Pending Rockbox-only tracks'])
        self.assertEqual(counts.committed['rockbox'], 0)

    def test_redirect_inserts_once_before_stock_and_verification_is_not_a_copy(self):
        from soundbox.dual_ipod import DualFileAdoption
        plan = dual()
        plan.media_copies = ()
        plan.file_adoptions = (DualFileAdoption(Path('Music/new.flac'), 123, 'a' * 64, 'rockbox-media'),)
        counts = IpodPendingCounts.from_plan(plan)
        for _ in range(2):
            counts.observe('iPod recovery copy', 1, 1, 'Music/new.flac')
        self.verify(counts, 1, 'new.flac', 2)
        self.verify(counts, 2, 'native.wav', 2)
        self.assertIn('2/2 new verified', dict(counts.rows())['Pending managed tracks'])
        counts = IpodPendingCounts.from_plan(plan)
        self.assertTrue(counts.observe('iPod recovery verified', 1, 1, 'Music/new.flac'))
        self.assertFalse(counts.observe('iPod recovery verified', 1, 1, 'Music/new.flac'))
        self.verify(counts, 1, 'native.wav', 1)
        self.assertIn('2/2 new verified', dict(counts.rows())['Pending managed tracks'])

    def test_optional_count_failure_is_logged_and_disables_only_the_display(self):
        with mock.patch.object(IpodPendingCounts, 'from_plan', side_effect=AttributeError('missing field')):
            with self.assertLogs('soundbox', level='ERROR') as log:
                self.assertIsNone(IpodPendingCounts.for_display(dual()))
        self.assertIn('missing field', log.output[0])

    def test_aliases_repeated_occurrences_and_replayed_events_cannot_double_count(self):
        plan = stock(copies=(media('alias-a.wav', 'Music/one.wav'), media('alias-b.wav', 'Music/one.wav')),
                     rewrites=(media('update.wav', 'Music/existing.wav'),),
                     adoptions=(media('adopt.wav', 'Music/adopt.wav'),))
        counts = IpodPendingCounts.from_plan(plan)
        self.verify(counts, 1, 'alias-a.wav', 3)
        self.verify(counts, 2, 'alias-b.wav', 3)
        self.assertIn('1/2 new verified', dict(counts.rows())['Pending iTunes tracks'])
        self.verify(counts, 3, 'update.wav', 3)
        self.assertFalse(counts.observe('iPod song verified', 3, 3, 'update.wav'))
        self.assertIn('1/1 updates verified', dict(counts.rows())['Pending iTunes tracks'])
        self.assertEqual(len(counts.unmeasured), 1)
        self.assertEqual(counts.committed['itunes'], 1)

    def test_unbound_and_mismatched_verified_events_are_ignored(self):
        counts = IpodPendingCounts.from_plan(stock(copies=(media('new.wav', 'Music/new.wav'),)))
        baseline = counts.rows()
        for args in (('iPod song verified', 1, 1, 'new.wav'),
                     ('iPod song', 1, 2, 'new.wav'), ('iPod song', 1, 1, 'another.wav')):
            self.assertFalse(counts.observe(*args))
        self.assertEqual(counts.rows(), baseline)
        counts.observe('iPod song', 1, 1, 'new.wav')
        self.assertFalse(counts.observe('iPod song verified', 1, True, 'new.wav'))
        self.assertIn('0/1 new verified', dict(counts.rows())['Pending iTunes tracks'])


class PendingCountPresentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.pages = StockIpodPages()
        self.addCleanup(self.pages.deleteLater)
        self.counts = IpodPendingCounts.from_plan(dual())
        self.attachment = DeviceSessionIdentity(self.counts.target, 7)
        self.pages._presented_snapshot = SimpleNamespace(target=Path(self.counts.target), identity_key='generated-native')
        self.pages._set_detail_rows('Database', (('Managed tracks', '1'), ('iTunes tracks', '1')))

    def rows(self):
        tree = self.pages.detail_trees['Database']
        return {tree.topLevelItem(at).text(0):tree.topLevelItem(at).text(1)
                for at in range(tree.topLevelItemCount())}

    def test_updates_preserve_committed_rows_song_and_playlist_selection_and_drafts(self):
        model = self.pages.music_model
        model.tracks = (DeviceSongRow('Title', '', 'FLAC', 10, None, 0, 0, '/Music/a.flac', 0, 'Rockbox'),)
        self.pages.music_table.setCurrentIndex(model.index(0, 0))
        reset = QSignalSpy(model.modelReset)
        root = QTreeWidgetItem(self.pages.playlist_tree, ['Set'])
        root.setSelected(True)
        self.pages._draft_playlist_order = ('set',)
        self.assertTrue(self.pages.set_export_counts(self.counts, attachment=self.attachment))
        self.counts.observe('iPod song', 1, 2, 'rockbox.flac')
        self.counts.observe('iPod song verified', 1, 2, 'rockbox.flac')
        self.assertTrue(self.pages.set_export_counts(self.counts, attachment=self.attachment))
        self.assertEqual(self.rows()['Managed tracks'], '1')
        self.assertEqual(self.rows()['iTunes tracks'], '1')
        self.assertEqual(reset.count(), 0)
        self.assertEqual(self.pages.music_table.currentIndex(), model.index(0, 0))
        self.assertTrue(root.isSelected())
        self.assertEqual(self.pages._draft_playlist_order, ('set',))

    def test_overview_keeps_only_device_notices_during_export_and_on_clear(self):
        notice = self.pages.overview.notice
        for message in ('', 'Recovery needs review'):
            notice.setText(message)
            notice.setVisible(bool(message))
            for counts in (self.counts, None):
                self.assertTrue(self.pages.set_export_counts(counts, attachment=self.attachment))
                self.assertEqual(notice.text(), message)
                self.assertEqual(notice.isHidden(), not message)

    def test_wrong_mount_and_stale_attachment_cannot_update_or_clear_counts(self):
        self.assertFalse(self.pages.set_export_counts(self.counts,
            attachment=DeviceSessionIdentity(self.counts.target, 9)))
        self.assertNotIn('Export activity', self.rows())
        self.pages.set_export_counts(self.counts, attachment=self.attachment)
        replacement = DeviceSessionIdentity(self.counts.target, 7)
        self.assertFalse(self.pages.set_export_counts(None, attachment=replacement))
        self.assertIn('Export activity', self.rows())
        self.assertTrue(self.pages.set_export_counts(None, attachment=self.attachment))
        self.assertEqual(self.rows(), {'Managed tracks':'1', 'iTunes tracks':'1'})

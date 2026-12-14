"""Visible browser actions and source-bound, committed playback occurrences."""
from dataclasses import replace
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QItemSelectionModel, QModelIndex, Qt
from PySide6.QtTest import QTest

from desktop.cdj import CdjDeviceMixin
from desktop.model import COLUMNS
from desktop.playback_navigation import capture,rebind_path,song_pin,source_scope
from desktop.browser_playback import BrowserPlaybackRows, table_selection_stamp
from soundbox.library import Library, Track
from tests import test_browser_readiness as fixtures


class BrowserPlaybackNavigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.LibraryBrowserReadiness.setUpClass()
        cls.app = fixtures.LibraryBrowserReadiness.app

    def setUp(self):
        fixture = fixtures.LibraryBrowserReadiness()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.w = fixture.window
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tracks = {}
        for identity, name in [('a', 'Alpha'), ('b', 'Bravo'), ('c', 'Charlie')]:
            path = root / (identity + '.wav')
            path.write_bytes(b'Generated placeholder; never decoded')
            tracks[identity] = Track(identity, name, 'Artist ' + identity, path.as_uri(),
                                     source_uuid='uuid-' + identity, added_ts=1)
        self.w.lib = Library(tracks, [], '/synthetic/source-A.xml')
        self.w._build_artist_registry()
        self.w._invalidate_rows()
        self.w._prepare_artists()
        self.rows(['a', 'a', 'b', 'c'])
        self.enterContext(mock.patch.object(self.w, '_sync_cue_editing'))
        self.enterContext(mock.patch.object(self.w, '_analysis_result', return_value=None))
        self.enterContext(mock.patch.object(self.w.player_bar, 'play_track', side_effect=self.play))
        self.pending_rebind = self.enterContext(mock.patch.object(
            self.w.player_bar, 'rebind_pending_path', side_effect=self.rebind_pending, create=True))
        self.loads = []
        self.pending = None
        self.deferred = False

    def rows(self, identities, *, native=False):
        self.w.stack.setCurrentIndex(0)
        self.w._view_key = 'sb:Authored set'
        rows = self.w._rows_for([self.w.lib.tracks_by_id[key] for key in identities])
        if native:
            for index, row in enumerate(rows):
                row['_native_occurrence'] = ('captured-membership', index)
        self.w.model.set_rows(rows)

    def play(self, identity, path, **options):
        if self.pending is not None:
            cancelled=self.pending[2].get('on_cancelled')
            if cancelled:cancelled()
        self.pending = identity, str(path), options
        self.loads.append(self.pending)
        if not self.deferred:
            self.start()

    def start(self):
        identity, path, options = self.pending
        self.pending = None
        self.w.player_bar._track_id = identity
        self.w.player_bar._src_path = path
        started=options.get('on_started')
        if started:started()

    def cancel(self):
        pending, self.pending = self.pending, None
        cancelled=pending[2].get('on_cancelled')
        if cancelled:cancelled()

    def rebind_pending(self, identity, old, new):
        if self.pending is None or self.pending[:2] != (identity, old):
            return False
        self.pending = identity, new, self.pending[2]
        return True

    def load_row(self, row):
        self.w._play_row(self.w.model.index(row, 0))

    def selected_row(self):
        return self.w.table.currentIndex().row()

    def usb_preparation(self):
        from desktop.devices import DeviceFacts
        from desktop.usb_device_view import UsbSnapshot
        from soundbox.cdj_usb import CdjSong
        self.app.processEvents()  # retire the fixture's initial unavailable-deck notice
        target=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.w.usb_device_pages._snapshot=UsbSnapshot(target,9,DeviceFacts(volume_uuid='generated-usb'))
        song=CdjSong('7','/Contents/song.wav','Exported song','Exported artist',14000)
        started=[]
        self.enterContext(mock.patch.object(self.w,'_defer_device_operation_until_scan_finishes',return_value=False))
        self.enterContext(mock.patch.object(self.w,'_device_operation_owned',return_value=False))
        self.enterContext(mock.patch.object(self.w,'_start_device_worker',side_effect=lambda worker,*_:started.append(worker)))
        prepare=self.enterContext(mock.patch('soundbox.cdj_usb.prepare_playback',return_value=(target/'Contents/song.wav',None)))
        return song,started,prepare

    def finish_usb(self,worker):
        worker.run();worker.finished.emit();self.app.processEvents()

    def test_late_usb_preparation_cannot_replace_a_newer_accepted_collection_load(self):
        self.load_row(0);song,workers,prepare=self.usb_preparation()
        self.w._load_usb_song(song);self.assertEqual(len(workers),1)
        self.load_row(2);context=self.w._autoplay_context;cursor=self.w._navigation().committed
        with mock.patch.object(self.w,'_flash_status') as status:self.finish_usb(workers[0])
        prepare.assert_called_once()
        self.assertEqual([load[0] for load in self.loads],['a','b'])
        self.assertEqual(self.w.player_bar.current_track(),'b')
        self.assertIs(self.w._autoplay_context,context);self.assertIs(self.w._navigation().committed,cursor)
        status.assert_not_called();self.assertIsNone(self.w._cdj_worker)

    def test_stop_retires_pending_usb_load_without_publishing_its_context(self):
        self.load_row(0);song,workers,_prepare=self.usb_preparation()
        context=self.w._autoplay_context;self.w._load_usb_song(song)
        self.w.player_bar.stop()
        with mock.patch.object(self.w,'_flash_status') as status:self.finish_usb(workers[0])
        self.assertEqual([load[0] for load in self.loads],['a'])
        self.assertIs(self.w._autoplay_context,context);status.assert_not_called()

    def test_stale_usb_failure_cannot_replace_the_newer_load_status(self):
        song,workers,prepare=self.usb_preparation();self.w._load_usb_song(song)
        self.load_row(2);prepare.side_effect=OSError('generated old USB failure')
        with mock.patch.object(self.w,'_flash_status') as status:self.finish_usb(workers[0])
        self.assertEqual([load[0] for load in self.loads],['b']);status.assert_not_called()

    def test_current_usb_load_publishes_context_only_after_its_accepted_fade(self):
        self.load_row(0);song,workers,_prepare=self.usb_preparation()
        context=self.w._autoplay_context;self.w._load_usb_song(song);self.deferred=True
        with mock.patch.object(self.w,'_flash_status') as status:
            self.finish_usb(workers[0]);self.assertIs(self.w._autoplay_context,context)
            status.assert_not_called();self.start()
        self.assertEqual(self.w.player_bar.current_track(),'usb:generated-usb:7')
        self.assertEqual(self.w._autoplay_order,['usb:generated-usb:7'])
        self.assertIsNone(self.w._autoplay_context);self.assertIsNone(self.w._navigation().committed)
        status.assert_called_once_with('Loaded from USB',5)

    def test_rejected_local_or_busy_usb_gesture_preserves_the_admitted_usb_request(self):
        song,workers,_prepare=self.usb_preparation();self.w._load_usb_song(song)
        request=self.w.player_bar._load_request_token
        track=self.w.lib.tracks_by_id['b']
        self.assertFalse(self.w._open_track(replace(track,location_uri='file:///generated/missing.wav'),False))
        with mock.patch.object(self.w,'_device_operation_owned',return_value=True):self.w._load_usb_song(song)
        self.assertTrue(self.w.player_bar.load_request_current(request));self.assertEqual(len(workers),1)
        self.finish_usb(workers[0])
        self.assertEqual([load[0] for load in self.loads],['usb:generated-usb:7'])

    def test_deferred_usb_gesture_keeps_its_original_snapshot_without_reviving_after_new_local_load(self):
        song,workers,prepare=self.usb_preparation();deferred=[]
        def wait(callback,**_):deferred.append(callback);return True
        with mock.patch.object(self.w,'_defer_device_operation_until_scan_finishes',side_effect=wait):
            self.w._load_usb_song(song)
        self.assertEqual(len(deferred),1);self.assertEqual(workers,[])
        self.load_row(2);deferred[0]()
        self.assertEqual(workers,[]);prepare.assert_not_called()
        self.assertEqual([load[0] for load in self.loads],['b'])

    def test_current_deferred_usb_request_uses_original_device_after_page_changes(self):
        from desktop.devices import DeviceFacts
        from desktop.usb_device_view import UsbSnapshot
        song,workers,prepare=self.usb_preparation();snapshot=self.w.usb_device_pages._snapshot;deferred=[]
        with mock.patch.object(self.w,'_defer_device_operation_until_scan_finishes',
                side_effect=lambda callback,**_:deferred.append(callback) or True):
            self.w._load_usb_song(song)
        self.w.usb_device_pages._snapshot=UsbSnapshot(Path('/generated/other-usb'),88,DeviceFacts(volume_uuid='other'))
        deferred[0]();self.assertEqual(len(workers),1);self.finish_usb(workers[0])
        prepare.assert_called_once_with(snapshot.target,snapshot.mount_token,song)
        self.assertEqual([load[0] for load in self.loads],['usb:generated-usb:7'])

    def test_unloaded_navigation_refresh_does_not_project_browser_rows(self):
        self.w.player_bar._track_id = None
        navigation = self.w._navigation()
        navigation.committed = None
        navigation.requested = None
        with mock.patch.object(
                self.w, '_browser_playback_rows',
                side_effect=AssertionError('An unloaded deck needs no browser projection')):
            self.w._update_player_navigation()
        self.assertFalse(self.w.player_bar.previous_btn.isEnabled())
        self.assertFalse(self.w.player_bar.next_btn.isEnabled())

    def test_arrow_refresh_validates_only_loaded_or_requested_song_without_full_capture(self):
        self.load_row(1)
        for pending in (False, True):
            if pending:
                self.deferred = True
                self.w._play_relative(1)
            current = self.w._navigation().requested or self.w._navigation().committed
            expected_track_id = current.entry.song[0]
            pinned = []

            def pin(track):
                pinned.append(track.track_id)
                self.assertEqual(track.track_id, expected_track_id)
                return song_pin(track)

            with self.subTest(pending=pending), mock.patch(
                    'desktop.browser_playback.capture_rows',
                    side_effect=AssertionError('Arrow refresh must not freeze a supplying order')), mock.patch(
                    'desktop.playback_navigation.song_pin', side_effect=pin):
                self.w._update_player_navigation()
            self.assertEqual(pinned, [expected_track_id])
            self.assertTrue(self.w.player_bar.previous_btn.isEnabled())
            self.assertTrue(self.w.player_bar.next_btn.isEnabled())

    def test_next_and_previous_walk_duplicate_occurrences_and_restart_the_second_copy(self):
        self.load_row(0)
        self.w._play_relative(1)
        self.assertEqual(self.selected_row(), 1)
        self.assertEqual(self.w._autoplay_index, 1)
        self.assertTrue(self.loads[-1][2]['force_reload'])
        self.w._play_relative(1)
        self.assertEqual(self.selected_row(), 2)
        self.w._play_relative(1)
        self.assertEqual(self.selected_row(), 3)
        self.w._play_relative(-1)
        self.assertEqual(self.selected_row(), 2)
        self.assertEqual([value[0] for value in self.loads], ['a', 'a', 'b', 'c', 'b'])

    def test_loading_the_second_occurrence_keeps_its_highlight_and_direction(self):
        self.load_row(1)
        self.assertEqual(self.selected_row(), 1)
        self.w._highlight_now_playing('a')
        self.assertEqual(self.selected_row(), 1)
        self.assertEqual(self.w._autoplay_index, 1)
        self.w._play_relative(1)
        self.assertEqual(self.loads[-1][0], 'b')

    def test_rapid_next_uses_requested_cursor_and_stale_cancel_cannot_undo_latest_start(self):
        self.load_row(0)
        self.deferred = True
        self.w._play_relative(1)
        obsolete = self.pending[2]
        self.w._play_relative(1)
        self.assertEqual([value[0] for value in self.loads], ['a', 'a', 'b'])
        self.assertEqual(self.w._autoplay_index, 0)
        self.assertEqual(self.w.player_bar.current_track(), 'a')
        self.start()
        obsolete['on_started']()
        obsolete['on_cancelled']()
        self.assertEqual(self.w.player_bar.current_track(), 'b')
        self.assertEqual(self.selected_row(), 2)
        self.assertEqual(self.w._autoplay_index, 2)

    def test_cancelled_fade_restores_committed_cursor_without_replacing_autoplay(self):
        self.load_row(0)
        old_order = self.w._autoplay_context
        self.deferred = True
        self.w._play_relative(1)
        self.cancel()
        self.assertIs(self.w._autoplay_context, old_order)
        self.assertEqual(self.w._autoplay_index, 0)
        self.w._play_relative(1)
        self.assertEqual(self.w._navigation().requested.index, 1)

    def test_failed_preflight_and_accepted_later_error_do_not_rewind_other_occurrences(self):
        self.load_row(0)
        track = self.w.lib.tracks_by_id['b']
        missing = replace(track, location_uri='file:///generated/missing.wav')
        self.assertFalse(self.w._load_track(missing))
        self.assertEqual(self.w._autoplay_index, 0)
        self.load_row(2)
        with mock.patch.object(self.w, '_flash_status'):
            self.w._on_playback_error('Synthetic decoder error after accepted load')
        self.assertEqual(self.w._autoplay_index, 2)
        self.assertEqual(self.w._navigation().committed.index, 2)

    def test_stale_track_object_with_existing_old_file_cannot_adopt_current_identity(self):
        self.load_row(0)
        track = self.w.lib.tracks_by_id['b']
        target = track.path.with_name('replacement-b.wav')
        target.write_bytes(b'Generated replacement; never decoded')
        self.w.lib.tracks_by_id['b'] = replace(
            track, location_uri=target.as_uri(), source_uuid='replacement-b')
        self.assertTrue(track.path.is_file())
        self.assertFalse(self.w._load_track(track))
        self.assertEqual(len(self.loads), 1)
        self.assertEqual(self.w._autoplay_index, 0)

    def test_late_start_does_not_steal_a_newer_browser_selection(self):
        self.load_row(0)
        self.deferred = True
        self.w._play_relative(1)
        self.w.table.setCurrentIndex(self.w.model.index(3, 0))
        self.start()
        self.assertEqual(self.selected_row(), 3)
        self.assertEqual(self.w._autoplay_index, 1)

    def test_same_occurrence_ack_during_fade_does_not_suppress_the_committed_highlight(self):
        self.load_row(0)
        self.deferred = True
        self.w._play_relative(1)
        before = self.w._selection_revision
        self.w._restore_browser_seat(self.w._browser_seat())
        self.assertGreater(self.w._selection_revision, before)
        self.start()
        self.assertEqual(self.selected_row(), 1)
        self.assertEqual(self.w._autoplay_index, 1)

    def test_source_replacement_blocks_navigation_and_autoplay_with_reused_ids(self):
        self.load_row(0)
        self.w._autoplay_mode = 'down'
        old = self.w.lib
        self.w.lib = replace(old, source='/synthetic/source-B.xml', tracks_by_id={
            key: replace(track, source_uuid='other-' + key) for key, track in old.tracks_by_id.items()})
        self.w._play_relative(1)
        self.w._advance_autoplay('a')
        self.assertEqual(len(self.loads), 1)
        self.w._update_player_navigation()
        self.assertFalse(self.w.player_bar.next_btn.isEnabled())

    def test_compatible_library_ack_preserves_context_but_changed_target_identity_is_not_adopted(self):
        self.load_row(1)
        old = self.w.lib
        self.w.lib = replace(old, tracks_by_id={key: replace(track, name=track.name + ' ACK')
                                             for key, track in old.tracks_by_id.items()})
        self.w._play_relative(1)
        self.assertEqual(self.loads[-1][0], 'b')
        self.w._autoplay_mode = 'down'
        self.w.lib.tracks_by_id['c'] = replace(self.w.lib.tracks_by_id['c'], source_uuid='replacement-c')
        self.assertFalse(self.w._autoplay_playable(3))

    def test_accepted_native_registration_keeps_stable_import_occurrences_and_autoplay(self):
        from soundbox.native_identity import Binding, project
        identity = 'sb-0123456789ab'
        track = replace(self.w.lib.tracks_by_id['a'], track_id=identity, source_uuid='', imported=True)
        self.w.lib = replace(self.w.lib, source_kind='rekordbox-db', source_library_id='123',
                             tracks_by_id={identity:track,'b':self.w.lib.tracks_by_id['b']})
        self.rows([identity, identity, 'b'])
        self.load_row(0)
        uuid = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        native = replace(track, track_id='42', imported=False, source_uuid=uuid)
        incoming = replace(self.w.lib, tracks_by_id={'42':native,'b':self.w.lib.tracks_by_id['b']})
        self.w.lib = project(incoming, [Binding(identity, str(incoming.source), '123', '42', uuid,
                                                 str(track.path))])
        self.assertEqual(self.w.lib.tracks_by_id[identity].native_id, '42')
        self.assertTrue(self.w._autoplay_playable(0))
        self.w._play_relative(1)
        self.assertEqual(self.w._autoplay_index, 1)
        self.assertTrue(self.loads[-1][2]['force_reload'])
        self.w._autoplay_mode = 'down'
        self.w._advance_autoplay(identity)
        self.assertEqual(self.loads[-1][0], 'b')

    def test_loading_same_song_in_another_browser_view_does_not_restart_audio(self):
        self.load_row(0)
        self.w._show_artists()
        self.w._load_track(self.w.lib.tracks_by_id['a'])
        self.assertFalse(self.loads[-1][2]['force_reload'])

    def accepted_path(self, identity, *, native_reference=None):
        track = self.w.lib.tracks_by_id[identity]
        old = str(track.path)
        previous = source_scope(self.w.lib), song_pin(track)
        target = track.path.with_name('converted-' + track.path.name)
        target.write_bytes(b'Generated converted placeholder; never decoded')
        self.w.lib.tracks_by_id[identity] = replace(
            track, location_uri=target.as_uri(), source_native_path=str(target))
        self.w._rebind_playback_path(identity, old, str(target), previous=previous,native_reference=native_reference)
        return old, target

    def native_alias(self):
        track=self.w.lib.tracks_by_id['a'];raw=str(track.path.parent/'native-alias')+'//original.flac'
        self.w.lib=replace(self.w.lib,source='/synthetic/master.db',source_kind='rekordbox-db',source_library_id='123',
            tracks_by_id={**self.w.lib.tracks_by_id,'a':replace(track,source_native_id='42',source_native_path=raw)})
        return dict(id='42',uuid=track.source_uuid,path=raw)

    def test_accepted_raw_alias_conversion_keeps_duplicate_cursor_without_reloading_decoder(self):
        reference=self.native_alias();self.load_row(1)
        before=self.w._autoplay_context;sequence=self.w._navigation().sequence
        token=self.w.player_bar._load_request_token
        with mock.patch.object(Path,'resolve',side_effect=AssertionError('Playback must not resolve the native alias')):
            old,target=self.accepted_path('a',native_reference=reference)
        self.assertEqual(self.w.player_bar._src_path,old)
        self.assertEqual(self.w._navigation().sequence,sequence)
        self.assertIs(self.w.player_bar._load_request_token,token)
        self.assertEqual(self.w._autoplay_index,1)
        self.assertEqual([entry.token for entry in self.w._autoplay_context.entries],[entry.token for entry in before.entries])
        self.assertEqual(self.w._navigation().committed.entry.song,song_pin(self.w.lib.tracks_by_id['a']))
        self.w._play_relative(-1)
        self.assertEqual(self.loads[-1][:2],('a',str(target)))
        self.assertTrue(self.loads[-1][2]['force_reload'])

    def test_accepted_raw_alias_conversion_rebinds_only_the_current_pending_occurrence(self):
        reference=self.native_alias();self.load_row(0);self.deferred=True
        self.w._play_relative(1);token=self.w.player_bar._load_request_token
        old,target=self.accepted_path('a',native_reference=reference)
        self.pending_rebind.assert_called_once_with('a',old,str(target))
        self.assertIs(self.w.player_bar._load_request_token,token)
        self.start()
        self.assertEqual(self.w.player_bar._src_path,str(target))
        self.assertEqual(self.w._autoplay_index,1)
        self.assertTrue(self.w._navigation().committed.order.valid(self.w.lib,1))

    def test_alias_completion_cannot_retarget_a_later_pending_song(self):
        reference=self.native_alias();self.load_row(0);self.deferred=True
        self.w._play_relative(1);self.load_row(2)
        pending=self.pending;sequence=self.w._navigation().sequence;token=self.w.player_bar._load_request_token
        self.accepted_path('a',native_reference=reference)
        self.assertEqual(self.pending,pending);self.pending_rebind.assert_not_called()
        self.assertEqual(self.w._navigation().sequence,sequence)
        self.assertIs(self.w.player_bar._load_request_token,token)
        self.start()
        self.assertEqual(self.w.player_bar.current_track(),'b')
        self.assertEqual(self.w._autoplay_index,2)

    def test_accepted_conversion_preserves_duplicate_cursor_order_and_decoder_ownership(self):
        self.load_row(1)
        before = self.w._autoplay_context
        old, target = self.accepted_path('a')
        self.assertEqual(self.w.player_bar._src_path, old)  # The conversion owner alone changes the decoder.
        self.assertEqual(self.w._autoplay_index, 1)
        self.assertEqual([entry.token for entry in self.w._autoplay_context.entries],
                         [entry.token for entry in before.entries])
        self.assertEqual(self.w._navigation().committed.entry.song[3], str(target))
        self.w._play_relative(-1)
        self.assertEqual(self.loads[-1][:2], ('a', str(target)))
        self.assertTrue(self.loads[-1][2]['force_reload'])
        self.assertEqual(self.w._autoplay_index, 0)

    def test_accepted_future_conversion_retains_captured_autoplay_while_browsing_elsewhere(self):
        self.load_row(1)
        self.w._autoplay_mode = 'down'
        self.w.search.setText('Charlie')
        _old, target = self.accepted_path('b')
        self.assertEqual(self.w._autoplay_order, ['a', 'a', 'b', 'c'])
        self.assertTrue(self.w._autoplay_playable(2))
        self.w._advance_autoplay('a')
        self.assertEqual(self.loads[-1][:2], ('b', str(target)))
        self.assertEqual(self.w._autoplay_index, 2)

    def test_accepted_path_change_during_fade_commits_the_rebound_requested_context(self):
        self.load_row(0)
        self.deferred = True
        self.w._play_relative(1)
        _old, target = self.accepted_path('a')
        self.assertEqual(self.w._navigation().requested.entry.song[3], str(target))
        self.pending_rebind.assert_called_once_with('a', _old, str(target))
        self.start()
        self.assertEqual(self.w.player_bar._src_path, str(target))
        self.assertEqual(self.w._autoplay_context.entries[1].song[3], str(target))
        self.assertTrue(self.w._autoplay_context.valid(self.w.lib, 1))
        self.assertEqual(self.w._autoplay_index, 1)

    def test_path_rebind_does_not_adopt_changed_source_uuid_native_id_or_unknown_paths(self):
        self.load_row(0)
        library = self.w.lib
        track = library.tracks_by_id['a']
        before = self.w._autoplay_context
        previous = source_scope(library), song_pin(track)
        target = track.path.with_name('accepted-target.wav')
        converted = replace(track, location_uri=target.as_uri(), source_native_path=str(target))
        for drift in ('source', 'uuid', 'native-id', 'old-path', 'new-path', 'native-path'):
            with self.subTest(drift=drift):
                self.w.lib = replace(library, tracks_by_id={**library.tracks_by_id, 'a': converted})
                old_path, new_path = str(track.path), str(target)
                if drift == 'source':
                    self.w.lib.source_library_id = 'another-source'
                elif drift == 'uuid':
                    self.w.lib.tracks_by_id['a'] = replace(converted, source_uuid='another-song')
                elif drift == 'native-id':
                    self.w.lib.tracks_by_id['a'] = replace(converted, source_native_id='different')
                elif drift == 'old-path':
                    old_path = '/unobserved/path.wav'
                elif drift == 'new-path':
                    new_path = '/unaccepted/target.wav'
                else:
                    self.w.lib.tracks_by_id['a'] = replace(converted, source_native_path='/foreign/native.wav')
                self.w._rebind_playback_path('a', old_path, new_path, previous=previous)
                self.assertIs(self.w._autoplay_context, before)
                self.assertEqual(self.w._navigation().committed.entry.song, song_pin(track))

    def test_filter_sort_and_stable_native_occurrence_keep_the_exact_loaded_copy(self):
        self.rows(['a', 'a', 'b', 'c'], native=True)
        self.load_row(1)
        title = next(i for i, row in enumerate(COLUMNS) if row[0] == 'title')
        self.w.table.sortByColumn(title, Qt.DescendingOrder)
        self.w._highlight_now_playing('a')
        self.assertEqual(self.w.model._rows[self.selected_row()]['_native_occurrence'],
                         ('captured-membership', 1))
        self.w.search.setText('Bravo')
        self.w._play_relative(1)
        self.assertEqual(len(self.loads), 1)
        self.w.search.clear()
        self.w.table.sortByColumn(-1, Qt.AscendingOrder)
        self.w._play_relative(1)
        self.assertEqual(self.loads[-1][0], 'b')

    def test_autoplay_commits_its_new_index_only_after_the_replacement_starts(self):
        self.load_row(0)
        self.w._autoplay_mode = 'down'
        self.deferred = True
        self.w._advance_autoplay('a')
        self.assertEqual(self.w._autoplay_index, 0)
        self.start()
        self.assertEqual(self.w._autoplay_index, 1)
        self.assertEqual(self.selected_row(), 1)
        self.w._advance_autoplay('a')
        self.assertEqual(self.pending[0], 'b')
        self.cancel()
        self.assertEqual(self.w._autoplay_index, 1)

    def test_artists_keyboard_load_uses_visible_leaf_and_group_does_not_load_stale_table(self):
        self.load_row(2)
        self.w._show_artists()
        item = self.w._artists_browser._tracks['a']
        item.parent().setExpanded(True)
        self.w.artists_view.setCurrentItem(item, 0, QItemSelectionModel.ClearAndSelect)
        self.w._dispatch_keyboard_action('browser.load')
        deadline = time.monotonic() + 3
        while len(self.loads) < 2 and time.monotonic() < deadline:
            QTest.qWait(2)
        self.assertEqual(self.loads[-1][0], 'a')
        self.w.artists_view.setCurrentItem(item.parent())
        self.w._dispatch_keyboard_action('browser.load')
        self.assertEqual(len(self.loads), 2)

    def test_hidden_artists_leaf_cannot_supply_info_and_loaded_fallback_stays_explicit(self):
        self.w._show_artists()
        item = self.w._artists_browser._tracks['a']
        item.parent().setExpanded(True)
        self.w.artists_view.setCurrentItem(item)
        self.w.search.setText('Bravo')
        self.assertTrue(item.isHidden())
        self.assertIsNone(self.w._selected_track())
        with mock.patch('desktop.track_info._exec_info') as info:
            self.w._open_track_info()
            info.assert_not_called()
        self.w._load_track(self.w.lib.tracks_by_id['b'])
        deadline = time.monotonic() + 3
        while self.w._loaded_info_track() is None and time.monotonic() < deadline:
            QTest.qWait(2)
        self.assertIs(self.w._loaded_info_track(), self.w.lib.tracks_by_id['b'])
        self.w.artists_view.setCurrentItem(item)
        self.assertIsNone(self.w._selected_track())
        opened = []
        def info(dialog):
            opened.append(dialog.row['id'])
            dialog.deleteLater()
        with mock.patch('desktop.track_info._exec_info', side_effect=info):
            self.w._open_track_info()
            deadline = time.monotonic() + 3
            while not opened and time.monotonic() < deadline:
                self.app.processEvents()
                QTest.qWait(1)
        self.assertEqual(opened, ['b'])

    def clear_selection(self):
        self.w.stack.setCurrentIndex(0)
        self.w.table.clearSelection()
        self.w.table.setCurrentIndex(QModelIndex())
        self.assertIsNone(self.w._selected_track())

    def test_unselected_info_keeps_the_accepted_loaded_song_in_the_same_source(self):
        self.load_row(0)
        self.clear_selection()
        self.assertIs(self.w._loaded_info_track(), self.w.lib.tracks_by_id['a'])
        opened = []
        def info(dialog):
            opened.append(dialog.row['id']);dialog.deleteLater()
        with mock.patch('desktop.track_info._exec_info', side_effect=info):
            self.w._open_track_info()
            deadline = time.monotonic() + 3
            while not opened and time.monotonic() < deadline:
                self.app.processEvents()
                QTest.qWait(1)
        self.assertEqual(opened, ['a'])

    def test_unselected_info_rejects_replaced_source_song_uuid_or_player_path(self):
        self.load_row(0)
        self.clear_selection()
        library = self.w.lib
        for drift in ('source', 'uuid', 'player-path'):
            with self.subTest(drift=drift):
                self.w.lib = library
                self.w.player_bar._src_path = str(library.tracks_by_id['a'].path)
                if drift == 'source':
                    self.w.lib = replace(library, source='/synthetic/other-source.xml')
                elif drift == 'uuid':
                    self.w.lib = replace(library, tracks_by_id={**library.tracks_by_id,
                        'a':replace(library.tracks_by_id['a'], source_uuid='other-a')})
                else:
                    self.w.player_bar._src_path = '/synthetic/other-a.wav'
                self.assertIsNone(self.w._loaded_info_track())
                with mock.patch('desktop.track_info._exec_info') as info:
                    self.w._open_track_info()
                    info.assert_not_called()

    def test_unselected_info_does_not_infer_an_unbound_player_id(self):
        self.clear_selection()
        self.w.player_bar._track_id = 'a'
        self.w.player_bar._src_path = str(self.w.lib.tracks_by_id['a'].path)
        self.assertIsNone(self.w._loaded_info_track())
        with mock.patch('desktop.track_info._exec_info') as info:
            self.w._open_track_info()
            info.assert_not_called()

    def test_pending_audition_does_not_clear_the_old_context_until_accepted(self):
        self.load_row(0)
        previous = self.w._autoplay_context
        self.deferred = True
        self.w._open_track(self.w.lib.tracks_by_id['b'], autoplay=None,
                           capture_autoplay=False, audition=True)
        self.assertIs(self.w._autoplay_context, previous)
        self.cancel()
        self.assertIs(self.w._autoplay_context, previous)
        self.w._open_track(self.w.lib.tracks_by_id['b'], autoplay=None,
                           capture_autoplay=False, audition=True)
        self.start()
        self.assertEqual(self.w._autoplay_order, [])

    def test_usb_load_keeps_its_bound_route_and_other_device_pages_ignore_desktop_selection(self):
        tree = SimpleNamespace(currentItem=lambda: 'usb-song')
        usb = SimpleNamespace(playlist_tree=tree, _activate_song=mock.Mock())
        stack = SimpleNamespace(currentIndex=lambda: 1, currentWidget=lambda: 'device')
        host = SimpleNamespace(stack=stack, device_content_stack=SimpleNamespace(currentIndex=lambda: 2),
                               usb_device_pages=usb, artists_view='artists', _play_row=mock.Mock())
        CdjDeviceMixin._load_browser_selection(host)
        usb._activate_song.assert_called_once_with('usb-song')
        host.device_content_stack.currentIndex = lambda: 1
        CdjDeviceMixin._load_browser_selection(host)
        host._play_row.assert_not_called()


class RawAliasPathRebinding(unittest.TestCase):
    def setUp(self):
        self.old='/generated/audio.flac';self.target='/generated/audio.wav'
        self.raw='/generated/native-alias//audio.flac'
        self.track=Track('local','Generated','Artist',Path(self.old).as_uri(),source_native_id='42',
                         source_uuid='accepted-uuid',source_native_path=self.raw)
        other=Track('other','Other','Artist','file:///generated/other.wav',source_uuid='other-uuid')
        library=Library({'local':self.track,'other':other},[],'/generated/master.db',
                        source_kind='rekordbox-db',source_library_id='123')
        self.order=capture(library,('playlist','selected'),[{'id':key} for key in ('local','local','other')],
                           lambda row:('track',row['id']))
        self.previous=source_scope(library),song_pin(self.track)
        self.current=replace(self.track,location_uri=Path(self.target).as_uri(),source_native_path=self.target)
        self.library=replace(library,tracks_by_id={**library.tracks_by_id,'local':self.current})
        self.reference=dict(id='42',uuid='accepted-uuid',path=self.raw)

    def test_exact_raw_before_witness_preserves_occurrences_and_detaches_the_old_order(self):
        with mock.patch.object(Path,'resolve',side_effect=AssertionError('Alias witness must remain a raw scalar')):
            result=rebind_path(self.order,self.library,self.previous,self.old,self.target,native_reference=self.reference)
        self.assertIsNot(result,self.order)
        self.assertEqual([entry.token for entry in result.entries],[entry.token for entry in self.order.entries])
        self.assertEqual([entry.song for entry in result.entries[:2]],[song_pin(self.current)]*2)
        self.assertIs(result.entries[2],self.order.entries[2])
        self.assertEqual(self.order.entries[0].song,self.previous[1])
        self.assertTrue(result.valid(self.library,0));self.assertTrue(result.valid(self.library,1))

    def test_missing_wrong_or_normalized_raw_witness_cannot_adopt_the_alias(self):
        references=(None,{},dict(self.reference,id='other'),dict(self.reference,uuid='other'),
                    dict(self.reference,path='/generated/foreign/audio.flac'),
                    dict(self.reference,path=str(Path(self.raw))),dict(self.reference,path=''),
                    dict(self.reference,id=42),dict(self.reference,extra='unproved'))
        for reference in references:
            with self.subTest(reference=reference):
                result=rebind_path(self.order,self.library,self.previous,self.old,self.target,native_reference=reference)
                self.assertIs(result,self.order)

    def test_witness_cannot_adopt_changed_source_song_native_identity_or_target(self):
        for drift in ('source','source-kind','uuid','native-id','local-id','old-path','new-path','new-raw','old-native-path'):
            with self.subTest(drift=drift):
                library=replace(self.library,tracks_by_id=dict(self.library.tracks_by_id))
                previous=self.previous;old,target=self.old,self.target
                if drift=='source':library.source_library_id='other'
                elif drift=='source-kind':library.source_kind='xml'
                elif drift=='uuid':library.tracks_by_id['local']=replace(self.current,source_uuid='later-uuid')
                elif drift=='native-id':library.tracks_by_id['local']=replace(self.current,source_native_id='43')
                elif drift=='local-id':library.tracks_by_id.pop('local')
                elif drift=='old-path':old='/generated/unaccepted.flac'
                elif drift=='new-path':target='/generated/unaccepted.wav'
                elif drift=='new-raw':library.tracks_by_id['local']=replace(self.current,source_native_path='/generated/foreign.wav')
                else:
                    pin=list(previous[1]);pin[4]='/unproved/native.flac';previous=previous[0],tuple(pin)
                result=rebind_path(self.order,library,previous,old,target,native_reference=self.reference)
                self.assertIs(result,self.order)

    def test_later_same_local_id_with_replacement_identity_keeps_its_own_order(self):
        replacement=replace(self.track,source_uuid='later-uuid')
        before=replace(self.library,tracks_by_id={'local':replacement})
        order=capture(before,('playlist','later'),[{'id':'local'}],lambda row:('track',row['id']))
        current=replace(before,tracks_by_id={'local':replace(replacement,location_uri=Path(self.target).as_uri(),
                                                          source_native_path=self.target)})
        self.assertIs(rebind_path(order,current,self.previous,self.old,self.target,
                                  native_reference=self.reference),order)


class BrowserPlaybackCaptures(unittest.TestCase):
    def setUp(self):
        self.library = Library({
            identity: Track(identity, identity, 'Generated artist',
                            f'file:///generated/{identity}.wav', source_uuid='uuid-' + identity)
            for identity in ('a', 'b')
        }, [], '/generated/library.xml')
        self.rows = [{'id': identity} for identity in ('a', 'missing', 'a', 'b')]
        self.identity = lambda row: ('track', row['id'])
        self.view = ('table', 'generated-playlist')

    def test_row_correspondence_preserves_duplicate_ordinals_and_missing_row_positions(self):
        captured = BrowserPlaybackRows(
            self.view, self.rows, self.identity, table=True).capture(self.library)
        self.assertEqual(captured.table_rows, (0, 2, 3))
        self.assertEqual([entry.token for entry in captured.order.entries],
                         [('track', 'a', 0), ('track', 'a', 1), ('track', 'b', 0)])
        self.assertEqual(captured.cursor_for('a', row=2).index, 1)
        # The legacy cursor counts admitted rows before the preferred seat;
        # a stale unknown row can therefore refer to the following occurrence.
        self.assertEqual(captured.cursor_for('a', row=1).index, 1)
        self.assertEqual(captured.cursor_for('a', row=-1).index, 0)
        self.assertEqual(captured.cursor_for('b', row=0).index, 2)
        self.assertIsNone(captured.cursor_for('missing', row=1))

    def test_selection_stamp_is_token_only_and_distinguishes_duplicate_seats(self):
        def stamp(rows, current=2, selected=(0, 2), search=''):
            return table_selection_stamp(
                self.library, self.view, rows, self.identity, search, current, selected)

        with mock.patch('desktop.playback_navigation.song_pin',
                        side_effect=AssertionError('Selection stamping must not pin every song')):
            before = stamp(self.rows)
            self.assertEqual(before, stamp([dict(row) for row in self.rows]))
            self.assertNotEqual(before, stamp(self.rows, current=0))
            self.assertNotEqual(before, stamp(self.rows, selected=(2,)))
            self.assertNotEqual(before, stamp(self.rows, search='new filter'))
            self.library.source = '/generated/replacement.xml'
            self.assertNotEqual(before, stamp(self.rows))

    def test_selection_stamp_reads_only_required_prefix_and_preserves_invalid_seats(self):
        rows = [*self.rows, *({'id': 'unused'} for _ in range(10000))]
        calls = []
        def identity(row):
            calls.append(row['id'])
            if row['id'] == 'unused':
                raise AssertionError('Unselected suffix was inspected')
            return self.identity(row)
        actual = table_selection_stamp(self.library, self.view, rows, identity, '', 2, (0, 2, -1, 20000))
        expected = table_selection_stamp(self.library, self.view, self.rows, self.identity, '', 2, (0, 2, -1, 20000))
        self.assertEqual(actual, expected)
        self.assertEqual(calls, ['a', 'missing', 'a'])
        calls.clear()
        table_selection_stamp(self.library, self.view, rows, identity, '', -1, ())
        self.assertFalse(calls)

    def test_native_path_spelling_and_inplace_media_changes_keep_fresh_order_guards(self):
        track = self.library.tracks_by_id['a']
        track.source_native_path = '/generated//native/./a.wav'
        rows = BrowserPlaybackRows(self.view, self.rows, self.identity, table=True)
        original = rows.capture(self.library).order
        self.assertTrue(original.valid(self.library, 0))
        normalized = str(track.native_path)
        track.source_native_path = '/generated/native/a.wav'
        self.assertEqual(str(track.native_path), normalized)
        self.assertFalse(original.valid(self.library, 0), 'Raw source spelling lost its separate guard')
        latest = rows.capture(self.library).order
        self.assertTrue(latest.valid(self.library, 0))
        track.source_native_path = ''
        track.location_uri = 'file:///generated/replacement.wav'
        self.assertEqual(track.native_path, track.path)
        self.assertFalse(latest.valid(self.library, 0))
        changed = rows.capture(self.library).order
        self.assertTrue(changed.valid(self.library, 0))
        track.source_native_path = '/generated/another-native.wav'
        self.assertEqual(str(track.native_path), '/generated/another-native.wav')
        self.assertFalse(changed.valid(self.library, 0))

    def test_custom_occurrence_tokens_do_not_require_hashing(self):
        class Marker:
            def __hash__(self):
                raise AssertionError('Opaque non-track tokens must not be hashed')
        token = ('custom', Marker())
        rows = BrowserPlaybackRows(self.view, [{'id': 'a'}], lambda row: token)
        before = rows.capture(self.library)
        after = rows.capture(self.library)
        self.assertEqual(before.order.entries[0].token, token)
        self.assertEqual(after.order.entries[0].token, token)
        self.assertIsNot(before.order.entries[0], after.order.entries[0])

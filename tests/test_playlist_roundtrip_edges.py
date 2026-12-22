"""Selected native occurrences and queued sibling order on isolated copies only."""
from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from test_playlist_transaction import fixture
from desktop.rekordbox_playlists import NativePlaylistsMixin,PlaylistEditController
from soundbox import playlist_presentation, rekordbox_cue_store as cues
from soundbox import rekordbox_playlist_store as store, rekordbox_playlist_plan as planner
from soundbox.library import Library, LibraryTag, Playlist, Track
from soundbox.rekordbox_tags import NATIVE_VERSION, _schema
from soundbox.rekordbox_write import _connect, ConflictError, WriteProofError


class NativeOccurrenceRemoval(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = self.root / 'source'; source.mkdir(); fixture(source)
        self.database = source / 'master.db'
        conn = _connect(self.database, readonly=True)
        try:schema = _schema(conn)
        finally:conn.close()
        for name, value in (('_closed', None), ('_installed_version', NATIVE_VERSION)):
            self.enterContext(mock.patch.object(cues, name, return_value=value))
        authority = store.PlaylistAuthority(str(self.database), 'synthetic-playlists', schema, True)
        self.writer = store.PlaylistStore(authority, self.root / 'recovery')
        self.a = SimpleNamespace(track_id='track', source_uuid='uuid')
        self.b = SimpleNamespace(track_id='track-two', source_uuid='uuid-two')
        self.writer.apply(store.request_for(self.writer.snapshot(), 'append', identity='1000',
                                          tracks=[self.a, self.b, self.a], allow_duplicate=True))

    def members(self):
        return sorted(self.writer.snapshot()['members'], key=lambda row: row['TrackNo'])

    def test_selected_later_duplicate_roundtrips_without_removing_first_occurrence(self):
        before = self.members(); selected = before[-1]
        request = store.request_for(self.writer.snapshot(), 'remove', identity='1000',
                                    tracks=[self.a], memberships=[selected])
        self.assertEqual(request['tracks'][0]['membership_id'], selected['ID'])
        self.writer.apply(request)
        remaining = self.members()
        self.assertEqual([row['ID'] for row in remaining], [row['ID'] for row in before[:2]])
        self.assertEqual([row['ContentID'] for row in remaining], ['track', 'track-two'])
        exact = self.database.read_bytes(), self.writer.xml.read_bytes()
        self.writer.apply(request)
        self.assertEqual((self.database.read_bytes(), self.writer.xml.read_bytes()), exact)

    def test_stale_selected_occurrence_cannot_remove_another_duplicate_after_retry(self):
        selected = self.members()[-1]
        request = store.request_for(self.writer.snapshot(), 'remove', identity='1000',
                                   tracks=[self.a], memberships=[selected])
        self.writer.apply(request)
        renewed = {**request, 'operation_id': 'a' * 32, 'revision': self.writer.snapshot()['revision']}
        before = self.database.read_bytes(), self.writer.xml.read_bytes()
        with self.assertRaises(ConflictError):self.writer.apply(renewed)
        self.assertEqual((self.database.read_bytes(), self.writer.xml.read_bytes()), before)
        self.assertEqual([row['ContentID'] for row in self.members()], ['track', 'track-two'])

    def host(self):
        class Host(NativePlaylistsMixin):pass
        host = Host(); host.settings = {}; host._flash_status = mock.Mock()
        tracks = {'alias-a': Track('alias-a', 'A', 'Artist', 'file:///unavailable/a.wav',
                                  source_native_id='track', source_uuid='uuid'),
                  'alias-b': Track('alias-b', 'B', 'Artist', 'file:///unavailable/b.wav',
                                  source_native_id='track-two', source_uuid='uuid-two')}
        host.lib = Library(tracks, [Playlist('Existing', [], ['alias-a', 'alias-b', 'alias-a'], '1000')],
            self.database, source_kind='rekordbox-db', source_library_id='synthetic-playlists',
            source_playlist_catalog=self.writer.snapshot())
        controller = SimpleNamespace(window=host,pending=[], queue_error=lambda: '', reason=lambda: '',
                                     enqueue=mock.Mock(return_value=True))
        controller.presentation_tag_inputs=PlaylistEditController.presentation_tag_inputs.__get__(controller)
        host.playlist_controller = controller
        return host

    def test_display_duplicates_get_independent_pins_and_stale_menu_rejects_before_queue(self):
        host = self.host(); cached_a = dict(id='alias-a', title='A'); cached_b = dict(id='alias-b', title='B')
        rows = [cached_a, cached_a, cached_b]
        projected = host._native_membership_rows(host.lib.playlists[0], rows)
        self.assertIsNot(projected[0], projected[1]); self.assertNotIn('_native_membership', cached_a)
        first, _, second = self.members()
        self.assertEqual(projected[0]['_native_membership']['ID'], first['ID'])
        self.assertEqual(projected[1]['_native_membership']['ID'], second['ID'])
        captured = host._native_capture_remove('Existing', ['alias-a'], [projected[1]])
        self.assertTrue(host._native_submit_remove(captured))
        saved = host.playlist_controller.enqueue.call_args.args[0]
        self.assertEqual(saved['tracks'][0]['membership_id'], second['ID'])
        host.playlist_controller.enqueue.reset_mock()
        host.lib.source_playlist_catalog['members'] = [row for row in host.lib.source_playlist_catalog['members']
                                                       if row['ID'] != second['ID']]
        self.assertFalse(host._native_submit_remove(captured))
        host.playlist_controller.enqueue.assert_not_called()

    def test_reversed_duplicate_selection_survives_reopen_and_rejects_replacement(self):
        host = self.host()
        playlist = host.lib.playlists[0]
        rows = host._native_membership_rows(playlist, [{'id': key} for key in playlist.keys])
        first, middle, last = rows
        chosen = [last, first]
        captured = host._native_capture_remove('Existing', ['alias-a', 'alias-a'], chosen)
        self.assertTrue(host._native_submit_remove(captured))
        request = host.playlist_controller.enqueue.call_args.args[0]
        self.assertEqual([track['membership_id'] for track in request['tracks']],
                         [row['_native_membership']['ID'] for row in chosen])
        jobs = [dict(source=str(self.database), library_id=host.lib.source_library_id,
                     error='', request=request)]
        projected = playlist_presentation.project(host.lib, jobs)
        self.assertEqual(projected.playlists[0].keys, ['alias-b'])
        self.writer.apply(request)
        reopened = store.PlaylistStore(self.writer.authority, self.writer.root)
        saved = reopened.snapshot()
        self.assertEqual([(row['ID'], row['TrackNo']) for row in saved['members']],
                         [(middle['_native_membership']['ID'], 1)])
        # An identically named track at the same visible position now has
        # another membership. A retained menu must never target that row.
        reopened.apply(store.request_for(saved, 'append', identity='1000',
                                         tracks=[self.a, self.a], allow_duplicate=True))
        host.lib.source_playlist_catalog = reopened.snapshot()
        playlist.keys = ['alias-b', 'alias-a', 'alias-a']
        host.playlist_controller.enqueue.reset_mock()
        self.assertFalse(host._native_submit_remove(captured))
        host.playlist_controller.enqueue.assert_not_called()
        before = self.database.read_bytes(), reopened.xml.read_bytes()
        stale = dict(request, operation_id='a' * 32,
                     revision=host.lib.source_playlist_catalog['revision'])
        with self.assertRaises(ConflictError):
            reopened.apply(stale)
        self.assertEqual((self.database.read_bytes(), reopened.xml.read_bytes()), before)

    def test_projection_removes_selected_duplicate_and_preserves_source_catalog(self):
        host = self.host(); before = deepcopy(host.lib.source_playlist_catalog)
        selected = self.members()[-1]
        request = store.request_for(before, 'remove', identity='1000', tracks=[self.a], memberships=[selected])
        jobs = [dict(source=str(host.lib.source), library_id=host.lib.source_library_id, error='', request=request)]
        projected = playlist_presentation.project(host.lib, jobs)
        self.assertEqual(projected.playlists[0].keys, ['alias-a', 'alias-b'])
        self.assertEqual(host.lib.source_playlist_catalog, before)
        for bad in ({**selected, 'UUID': '00000000-0000-4000-8000-000000000999'},
                    {**selected, 'PlaylistID': '999'}):
            with self.subTest(bad=bad), self.assertRaises(WriteProofError):
                store.request_for(before, 'remove', identity='1000', tracks=[self.a], memberships=[bad])


class QueuedDeleteSiblingOrder(unittest.TestCase):
    def test_regular_delete_compacts_siblings_before_next_smart_creation_capture(self):
        def node(identity, seq, attribute, parent='root'):
            return dict(ID=str(identity), UUID=f'00000000-0000-4000-8000-{identity:012d}', Seq=seq,
                Name=str(identity), ParentID=parent, Attribute=attribute, SmartList=None,
                rb_data_status=0, rb_local_data_status=0, rb_local_deleted=0, rb_local_synced=0,
                usn=None, rb_local_usn=1)
        nodes = [node(100, 1, 1), node(200, 1, 0, '100'), node(300, 2, 4, '100')]
        nodes[-1]['SmartList'] = planner.smart_tag_rule('300', ['20'])
        catalog = dict(nodes=nodes, members=[]); catalog['revision'] = planner.revision(nodes, [])
        library = Library({}, [Playlist('200', ['100'], [], '200'), Playlist('300', ['100'], [], '300')],
                          '/synthetic/master.db', source_kind='rekordbox-db', source_library_id='library',
                          source_playlist_catalog=catalog)
        request = store.request_for(catalog, 'delete', identity='200')
        projected = playlist_presentation.project(library,
            [dict(source=str(library.source), library_id='library', error='', request=request)])
        self.assertEqual(next(row['Seq'] for row in projected.source_playlist_catalog['nodes'] if row['ID']=='300'), 1)
        tags = [LibraryTag('20', 'Tag', 'Category', '00000000-0000-4000-8000-000000000020',
                           '10', '00000000-0000-4000-8000-000000000010')]
        smart = store.request_for(projected.source_playlist_catalog, 'create_smart', parent='100', name='Next', tags=tags)
        self.assertEqual(set(smart['smart_clocks']['sibling_timestamps']), {'300'})
        self.assertEqual(nodes[-1]['Seq'], 2)


class NativeOccurrenceContextMenu(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        from PySide6.QtCore import QStandardPaths
        from desktop.app import MainWindow
        from soundbox.providers import Providers
        self.enterContext(mock.patch.object(QStandardPaths, 'isTestModeEnabled', return_value=True))
        self.enterContext(mock.patch.object(MainWindow, '_refresh_devices'))
        self.enterContext(mock.patch('soundbox.rekordbox_db.load_live', side_effect=AssertionError('live source')))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        win = MainWindow(providers=Providers('public'), isolated_dir=root)
        self.addCleanup(win.deleteLater); self.addCleanup(win.close); self.addCleanup(win.shutdown)
        node = dict(ID='1000', UUID='00000000-0000-4000-8000-000000001000', Name='List', ParentID='root',
                    Seq=1, Attribute=0, rb_local_deleted=0)
        members = [dict(ID=str(index), UUID=f'00000000-0000-4000-8000-{index:012d}', PlaylistID='1000',
                        ContentID=content, TrackNo=index, rb_local_deleted=0)
                   for index, content in enumerate(('42', '43', '42', '44'), 1)]
        catalog = dict(nodes=[node], members=members); catalog['revision'] = planner.revision([node], members)
        tracks = {key: Track(key, key.upper(), 'Artist', f'file:///unavailable/{key}.wav',
                            source_native_id=native, source_uuid='uuid-' + key, added_ts=1)
                  for key, native in (('a','42'),('b','43'),('c','44'))}
        win.lib = Library(tracks, [Playlist('List', [], ['a', 'b', 'a', 'c'], '1000')], '/synthetic/master.db',
            source_kind='rekordbox-db', source_library_id='library', source_playlist_catalog=catalog)
        controller = SimpleNamespace(window=win,pending=[], queue_error=lambda: '', reason=lambda: '',
                                     enqueue=mock.Mock(return_value=True), stop=mock.Mock())
        controller.presentation_tag_inputs=PlaylistEditController.presentation_tag_inputs.__get__(controller)
        win.playlist_controller = controller; win._active_native_playlist_id = '1000'; win._view_key = 'rb:List'
        rows = win._native_membership_rows(win.lib.playlists[0],
            [dict(id=key, title=key.upper(), artist='Artist', bpm=bpm) for key,bpm in
             (('a','100'),('b','200'),('a','100'),('c','300'))])
        win.model.set_rows(rows); win.show(); self.app.processEvents()
        return win, rows

    def select(self, win, membership):
        from PySide6.QtCore import QItemSelectionModel
        index = next(index for index,row in enumerate(win.model._rows)
                     if row['_native_membership']['ID'] == membership)
        win.table.selectionModel().setCurrentIndex(win.model.index(index,0),
            QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)

    def selected(self, win):
        return [win.model._rows[index.row()]['_native_membership']['ID']
                for index in win.table.selectionModel().selectedRows()]

    def test_right_click_later_duplicate_captures_clicked_row_outside_existing_selection(self):
        win, rows = self.window(); win.model.set_rows([rows[0],rows[2],rows[1],rows[3]])
        self.select(win,'1')
        def choose(menu, _position):
            action = next(action for action in menu.actions() if action.text() == 'Remove from Playlist')
            self.assertTrue(action.isEnabled()); action.trigger()
        with mock.patch('desktop.app.exec_transient_menu', side_effect=choose):
            win._table_context(win.table.visualRect(win.model.index(1, 0)).center())
        request = win.playlist_controller.enqueue.call_args.args[0]
        self.assertEqual(request['tracks'][0]['membership_id'], '3')
        self.assertEqual(len(request['tracks']), 1)
        self.assertEqual([row['ID'] for row in win.lib.source_playlist_catalog['members']], ['1','2','3','4'])

    def test_sidebar_memory_follows_native_membership_after_reorder_and_rejects_replacement(self):
        win, rows = self.window()
        self.select(win, '3')
        win._stash_view()
        win._view_key = 'sb:Collection'
        win.model.set_rows([rows[0], rows[2], rows[1], rows[3]])
        win._restore_view('rb:List')
        self.assertEqual(self.selected(win), ['3'])
        win._stash_view()
        win._view_key = 'sb:Collection'
        replaced = deepcopy(rows)
        replaced[2]['_native_membership']['UUID'] = 'replacement'
        win.model.set_rows(replaced)
        win._restore_view('rb:List')
        self.assertEqual(self.selected(win), [])

    def test_refresh_sort_filter_and_analysis_reset_preserve_only_selected_occurrence(self):
        from PySide6.QtCore import Qt
        from desktop.model import COLUMNS
        win, rows = self.window(); win.model.set_filter('Artist')
        bpm = next(index for index,column in enumerate(COLUMNS) if column[0] == 'bpm')
        win.model.sort(bpm, Qt.AscendingOrder); self.select(win,'3')
        seat = win._browser_seat()
        with mock.patch.object(win,'_schedule_artists_refresh'), mock.patch.object(win,'_row_for',
                return_value=dict(bpm='350',key='',bpm_estimated=False)):
            win._refresh_analysis_row('a')
        self.assertEqual(self.selected(win),['3'])
        self.assertEqual(win._browser_seat()['current'],seat['current'])
        win._update_browser_bpm('a','450')
        self.assertEqual(self.selected(win),['3'])
        updated = deepcopy(win.model._all_rows)
        with mock.patch.object(win,'_render_current_view', side_effect=lambda:win.model.set_rows(updated)):
            win._reload_current_view()
        self.assertEqual(self.selected(win),['3'])
        self.assertNotIn('_native_membership',win._row_cache.get('a',{}))
        self.assertEqual([row['ID'] for row in win.lib.source_playlist_catalog['members']], ['1','2','3','4'])

    def test_tag_and_created_library_publication_preserve_one_duplicate_occurrence(self):
        win, rows=self.window()
        def refreshed(library,*,prepared_native_ids):
            self.assertEqual(prepared_native_ids,())
            win.lib=library;win.model.set_rows(deepcopy(rows))
        for name in ('_tag_saved','_publish_created_library'):
            win.model.set_rows(deepcopy(rows));self.select(win,'3')
            with self.subTest(publisher=name), mock.patch.object(win,'_on_refresh_done',side_effect=refreshed), \
                    mock.patch.object(win,'_finish_tag_refresh'),mock.patch.object(win,'_finish_edit_status'):
                getattr(win,name)(win.lib)
                self.assertEqual(self.selected(win),['3'])

    def test_old_membership_seat_cannot_select_same_track_in_another_source(self):
        win, rows = self.window(); self.select(win,'3'); seat=win._browser_seat()
        other=deepcopy(rows)
        for row in other:row['_native_membership']['library_id']='different-library'
        win.model.set_rows(other); win._restore_browser_seat(seat)
        self.assertEqual(self.selected(win),[])


class LocalOccurrenceRemoval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_device_navigation_publication import DeviceNavigationPublication
        DeviceNavigationPublication.setUpClass()
        cls.fixture = DeviceNavigationPublication

    def setUp(self):
        from PySide6.QtCore import QTimer
        from desktop.trees import CUSTOM_ROLE
        case = self.fixture()
        self.addCleanup(case.doCleanups)
        case.setUp()
        w = self.w = case.window
        for timer in w.findChildren(QTimer):
            timer.stop()
        w.custom = {'Duplicates': ['1', '2', '1', '3', '1'], 'Other': ['1', '2']}
        self.assertTrue(w._save_state())
        w._refresh_custom()
        items = (w.sb_tree.topLevelItem(i) for i in range(w.sb_tree.topLevelItemCount()))
        w.sb_tree.setCurrentItem(next(item for item in items if item.data(0, CUSTOM_ROLE) == 'Duplicates'))
        w.show()
        case.app.processEvents()
        self.assertEqual([row['id'] for row in w.model._rows], w.custom['Duplicates'])

    def remove(self, clicked, label, before_trigger=None):
        w = self.w
        def choose(menu, _position):
            action = next(action for action in menu.actions() if action.text() == label)
            self.assertTrue(action.isEnabled())
            if before_trigger:
                before_trigger()
            action.trigger()
        with mock.patch('desktop.app.exec_transient_menu', side_effect=choose) as show:
            w._table_context(w.table.visualRect(w.model.index(clicked, 0)).center())
        show.assert_called_once()

    def assert_saved(self, expected):
        from PySide6.QtTest import QTest
        from soundbox.state_repository import StateRepository
        w = self.w
        for _ in range(3000):
            if not w._state_committer.pending:
                break
            QTest.qWait(5)
        self.assertFalse(w._state_committer.pending)
        self.assertEqual(w.custom, {'Duplicates': expected, 'Other': ['1', '2']})
        self.assertEqual(StateRepository(w._data_file).load()['custom'], w.custom)

    def test_filtered_right_click_removes_middle_copy_outside_selection(self):
        w = self.w
        w.model.set_filter('Song 1')
        self.assertEqual([row['id'] for row in w.model._rows], ['1'] * 3)
        w.table.selectRow(0)
        self.remove(1, 'Remove from Playlist')
        self.assert_saved(['1', '2', '3', '1'])

    def test_sorted_noncontiguous_selection_preserves_middle_copy(self):
        from PySide6.QtCore import QItemSelectionModel, Qt
        from desktop.model import COLUMNS
        w = self.w
        title = next(i for i, column in enumerate(COLUMNS) if column[0] == 'title')
        w.model.sort(title, Qt.DescendingOrder)
        self.assertEqual([row['id'] for row in w.model._rows], ['3', '2', '1', '1', '1'])
        w.table.selectRow(4)
        w.table.selectionModel().select(w.model.index(2, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        self.remove(2, 'Remove 2 tracks from Playlist')
        self.assert_saved(['2', '1', '3'])

    def test_admitted_predecessor_cannot_redirect_open_menu_to_another_entry(self):
        self.w.table.selectRow(2)
        self.remove(2, 'Remove from Playlist', lambda: self.w._remove_from_custom('Duplicates', ['2']))
        self.assert_saved(['1', '1', '3', '1'])

    def test_bpm_resort_filter_and_clear_preserve_exact_selection_until_copy_count_changes(self):
        from PySide6.QtCore import Qt
        from desktop.model import COLUMNS
        w = self.w
        def selected():
            return sorted(index.row() for index in w.table.selectionModel().selectedRows())
        for tid, bpm in [('1', '100'), ('2', '110'), ('3', '120')]:
            w._update_browser_bpm(tid, bpm)
        column = next(i for i, value in enumerate(COLUMNS) if value[0] == 'bpm')
        w.model.sort(column, Qt.AscendingOrder)
        w.table.selectRow(0)
        w._update_browser_bpm('1', '135')
        self.assertEqual([row['id'] for row in w.model._rows], ['2', '3', '1', '1', '1'])
        self.assertEqual(selected(), [2])
        self.assertEqual(w.table.currentIndex().row(), 2)
        w.table.selectAll()
        w._update_browser_bpm('1', '100')
        self.assertEqual(selected(), [0, 1, 2, 3, 4])
        w.table.selectRow(1)
        w._on_search('Song 1')
        self.assertEqual(selected(), [1])
        w._on_search('')
        self.assertEqual(selected(), [1])
        seat = w._browser_seat()
        w.model.set_rows(w.model._all_rows[1:])
        w._restore_browser_seat(seat)
        self.assertEqual(selected(), [])

    def test_duplicate_confirmation_cannot_reinstate_a_removal_awaiting_commit(self):
        w = self.w
        def during_prompt(name, duplicates):
            self.assertEqual(duplicates, ['1'])
            w._remove_from_custom(name, ['2'])
            self.assertEqual(w._state_committer.local.projected_playlist(name), ('1', '1', '3', '1'))
            return True
        with mock.patch.object(w, '_confirm_duplicate_add', side_effect=during_prompt):
            w._on_tracks_dropped('Duplicates', ['1'])
        self.assert_saved(['1', '1', '3', '1'])
        with mock.patch.object(w, '_confirm_duplicate_add', return_value=True):
            w._on_tracks_dropped('Duplicates', ['1'])
        self.assert_saved(['1', '1', '3', '1', '1'])

    def test_rename_cannot_orphan_two_pending_membership_edits_that_cancel_out(self):
        from soundbox.state_repository import StateRepository
        w = self.w
        before = deepcopy(w.custom)
        w._on_tracks_dropped('Other', ['3'])
        w._remove_from_custom('Other', ['3'])
        local = w._state_committer.local
        self.assertEqual(local.projected_playlist('Other'), tuple(before['Other']))
        w._rename_local_node('playlist', 'Other', 'Renamed')
        self.assertEqual(w.custom, before)
        self.assertTrue(local.flush())
        self.assertIsNone(local.error)
        self.assertEqual(StateRepository(w._data_file).load()['custom'], before)
        w._rename_local_node('playlist', 'Other', 'Renamed')
        self.assertEqual(StateRepository(w._data_file).load()['custom'],
                         {'Duplicates': before['Duplicates'], 'Renamed': ['1', '2']})

    def test_delete_confirmation_cannot_orphan_an_admitted_membership_edit(self):
        from PySide6.QtWidgets import QMessageBox
        w = self.w
        def during_prompt(*_args):
            w._remove_from_custom('Duplicates', ['2'])
            return QMessageBox.Yes
        with mock.patch.object(QMessageBox, 'question', side_effect=during_prompt) as prompt:
            w._delete_local_node('playlist', 'Duplicates')
        prompt.assert_called_once()
        self.assertIn('Duplicates', w.custom)
        self.assertTrue(w._state_committer.local.flush())
        self.assert_saved(['1', '1', '3', '1'])

    def test_same_name_same_members_after_rename_cannot_redirect_open_removal_menu(self):
        from soundbox.state_repository import StateRepository
        w = self.w
        before = deepcopy(w.custom)
        def replace_playlist():
            w._rename_local_node('playlist', 'Duplicates', 'Moved')
            w._rename_local_node('playlist', 'Moved', 'Duplicates')
            self.assertEqual(w.custom, before)
        w.table.selectRow(2)
        self.remove(2, 'Remove from Playlist', replace_playlist)
        self.assertFalse(w._state_committer and w._state_committer.local.pending)
        self.assertEqual(StateRepository(w._data_file).load()['custom'], before)

    def test_matching_playlist_cannot_inherit_another_playlists_duplicate_prompt(self):
        from soundbox.state_repository import StateRepository
        w = self.w
        members = list(w.custom['Duplicates'])
        w.custom['Other'] = list(members)
        self.assertTrue(w._save_state())
        def swap(*_args):
            w._rename_local_node('playlist', 'Duplicates', 'Moved')
            w._rename_local_node('playlist', 'Other', 'Duplicates')
            return True
        with mock.patch.object(w, '_confirm_duplicate_add', side_effect=swap) as prompt:
            w._on_tracks_dropped('Duplicates', ['2'])
        prompt.assert_called_once()
        self.assertFalse(w._state_committer.local.pending)
        self.assertEqual(StateRepository(w._data_file).load()['custom'], {'Moved': members, 'Duplicates': members})

    def test_matching_playlist_cannot_inherit_another_playlists_delete_confirmation(self):
        from PySide6.QtWidgets import QMessageBox
        from soundbox.state_repository import StateRepository
        w = self.w
        members = list(w.custom['Duplicates'])
        w.custom['Other'] = list(members)
        self.assertTrue(w._save_state())
        def swap(*_args):
            w._rename_local_node('playlist', 'Duplicates', 'Moved')
            w._rename_local_node('playlist', 'Other', 'Duplicates')
            return QMessageBox.Yes
        with mock.patch.object(QMessageBox, 'question', side_effect=swap) as prompt:
            w._delete_local_node('playlist', 'Duplicates')
        prompt.assert_called_once()
        self.assertEqual(StateRepository(w._data_file).load()['custom'], {'Moved': members, 'Duplicates': members})

    def switch(self, name):
        from desktop.trees import CUSTOM_ROLE
        tree = self.w.sb_tree
        items = (tree.topLevelItem(i) for i in range(tree.topLevelItemCount()))
        tree.setCurrentItem(next(item for item in items if item.data(0, CUSTOM_ROLE) == name))
        self.fixture.app.processEvents()

    def test_sidebar_return_restores_exact_copy_and_does_not_seed_other_playlist(self):
        w = self.w
        w.table.setCurrentIndex(w.model.index(2, 1))
        self.switch('Other')
        w.search.setText('Song 1')
        self.assertFalse(w.table.selectionModel().hasSelection())
        w.search.clear()
        w.table.selectRow(1)
        self.switch('Duplicates')
        self.assertEqual(w.table.currentIndex(), w.model.index(2, 1))
        self.remove(2, 'Remove from Playlist')
        self.assert_saved(['1', '2', '3', '1'])

    def test_hidden_duplicate_survives_search_clear_and_sidebar_return(self):
        w = self.w
        w.table.setCurrentIndex(w.model.index(4, 1))
        w.search.setText('Song 2')
        self.assertFalse(w.table.currentIndex().isValid())
        w.search.clear()
        self.assertEqual(w.table.currentIndex(), w.model.index(4, 1))
        w.search.setText('Song 2')
        self.switch('Other')
        self.switch('Duplicates')
        w.search.clear()
        self.assertEqual(w.table.currentIndex(), w.model.index(4, 1))

    def test_return_cannot_select_replacement_after_duplicate_inventory_changed(self):
        w = self.w
        w.table.selectRow(2)
        self.switch('Other')
        w.custom['Duplicates'].pop()
        w._refresh_custom()
        self.switch('Duplicates')
        self.assertFalse(w.table.selectionModel().hasSelection())
        self.assertFalse(w.table.currentIndex().isValid())

    def test_filter_hides_current_copy_without_replacing_surviving_selection_on_clear(self):
        from PySide6.QtCore import QItemSelectionModel
        w = self.w
        w.table.selectRow(2)
        selection = w.table.selectionModel()
        for row in (1, 3):
            selection.select(w.model.index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        w.search.setText('Song 3')
        self.assertEqual(w._selected_track().track_id, '3')
        w.search.clear()
        self.assertEqual([idx.row() for idx in selection.selectedRows()], [3])
        self.assertEqual(w._selected_track().track_id, '3')

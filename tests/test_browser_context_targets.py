"""Browser menus retain the clicked song through nested Qt publication."""
from dataclasses import replace
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent, QItemSelectionModel, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QLineEdit,
                               QMainWindow, QStackedWidget)

from desktop.app import MainWindow
from desktop.artists_browser import ArtistsBrowser, artist_rows
from desktop.model import COLUMNS, TrackModel
from desktop.track_menu import TrackMenuMixin
from desktop.trees import ArtistsTree, CellEditDelegate, TrackTable
from soundbox.library import Library, Track
from soundbox.providers import Providers


class _Window(QMainWindow, TrackMenuMixin):
    _table_context = MainWindow._table_context
    _artists_menu = MainWindow._artists_menu
    _table_edit_at = MainWindow._table_edit_at
    _add_track_file_actions = MainWindow._add_track_file_actions
    _add_track_reanalysis_action = MainWindow._add_track_reanalysis_action
    _add_track_removal_actions = MainWindow._add_track_removal_actions
    _native_row_identity = staticmethod(MainWindow._native_row_identity)

    def __init__(self):
        super().__init__()
        self.lib = Library({identity: Track(identity, 'Song '+identity, 'Artist '+identity,
            'file:///synthetic/'+identity+'.wav', source_uuid='uuid-'+identity)
            for identity in ('A', 'B', 'C')}, [], '/synthetic/library.xml',
            source_kind='rekordbox-xml', source_library_id='library')
        self.stack = QStackedWidget(self)
        self.setCentralWidget(self.stack)
        self.body_stack = SimpleNamespace(currentIndex=lambda: 0)
        self.table = TrackTable()
        self.model = TrackModel()
        self.model.setParent(self)
        self.table.setModel(self.model)
        self.table.setItemDelegate(CellEditDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.artists_view = ArtistsTree()
        self.artists_view.setColumnCount(len(COLUMNS))
        self.artists_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.artists_view.setItemDelegate(CellEditDelegate(self.artists_view))
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.artists_view)
        self._artists_browser = ArtistsBrowser(self.artists_view)
        self._view_key = 'sb:Collection'
        self._shutting_down = self._state_maintenance = False
        self.custom = {'Set': ['C']}
        self.imported = {}
        self.providers = Providers('public')
        self.art_cache = SimpleNamespace(canonical_image_path=lambda _: None)
        for name in ('_open_in_finder', '_analyze_tracks', '_on_tracks_dropped', '_delete_tracks',
                     '_remove_from_custom', '_art_pick', '_flash_status'):
            setattr(self, name, mock.Mock())
        self.fill()

    def fill(self, identities=('A', 'B', 'C')):
        rows = [self.lib.tracks_by_id[identity].to_row() for identity in identities]
        self.model.set_rows(rows)
        self._artists_browser.replace(artist_rows(rows))
        self.artists_view.expandAll()


class BrowserContextTargets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = _Window()
        self.window.resize(920, 500)
        self.window.show()
        self.settle()
        self.addCleanup(self.retire)

    def settle(self):
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def retire(self):
        self.window.close()
        self.window.deleteLater()
        self.settle()

    def test_relocate_follows_analyze_only_for_clicked_missing_song(self):
        w = self.window
        w._relocate_missing = mock.Mock()
        w.table.missing_tracks = {'A'}
        label = 'Relocate Missing File…'
        for row, missing in ((1, False), (0, True), (0, False)):
            def execute(menu, _position):
                actions = menu.actions()
                names = [action.text() for action in actions]
                self.assertEqual(names.count(label), int(missing))
                if missing:
                    index = names.index('Analyze Track') + 1
                    self.assertEqual(names[index], label)
                    actions[index].trigger()
            with mock.patch('desktop.app.exec_transient_menu', side_effect=execute):
                w._table_context(w.table.visualRect(w.model.index(row, 0)).center())
            if missing:
                w.table.missing_tracks = set()
        w._relocate_missing.assert_called_once_with('A')

    def table_menu(self, clicked='A', *, column=0, during=None, action='Edit', occurrence=0):
        w = self.window
        rows = [at for at, row in enumerate(w.model._rows) if row['id'] == clicked]
        position = w.table.visualRect(w.model.index(rows[occurrence], column)).center()
        def execute(menu, _position):
            if during:
                during()
            next(item for item in menu.actions() if item.text() == action).trigger()
        with mock.patch('desktop.app.exec_transient_menu', side_effect=execute):
            w._table_context(position)
        self.settle()

    def artist_menu(self, item, *, during=None, action='Open in Finder', submenu=False):
        w = self.window
        position = w.artists_view.visualItemRect(item).center()
        # The first column is the editable title, independent of its width.
        position.setX(20)
        def execute(menu, _position):
            if during:
                during()
            chosen = next(entry for entry in menu.actions() if entry.text() == action)
            (chosen.menu().actions()[0] if submenu else chosen).trigger()
        with mock.patch('desktop.app.exec_transient_menu', side_effect=execute):
            w._artists_menu(position)
        self.settle()

    def type_and_commit(self, view, value):
        editors = view.findChildren(QLineEdit)
        self.assertEqual(len(editors), 1)
        editor = editors[0]
        editor.selectAll()
        QTest.keyClicks(editor, value)
        self.assertTrue(editor.isModified())
        QTest.keyClick(editor, Qt.Key_Return)
        self.settle()

    def test_edit_after_nested_reset_types_into_the_original_song(self):
        w = self.window
        edits = mock.Mock()
        w.model.cell_edited.connect(edits)
        self.table_menu(during=lambda: w.model.set_rows([
            w.lib.tracks_by_id[identity].to_row() for identity in ('B', 'A', 'C')]))
        self.type_and_commit(w.table, 'Typed A edit')
        edits.assert_called_once_with('title', 'A', 'Typed A edit')

    def test_edit_refuses_a_replaced_source_uuid_path_or_native_id(self):
        w = self.window
        original = w.lib
        for changed in ('source', 'source_kind', 'source_library_id', 'source_uuid',
                        'location_uri', 'source_native_id', 'source_native_path'):
            with self.subTest(changed=changed):
                w.lib = replace(original, tracks_by_id=dict(original.tracks_by_id))
                w.fill()
                def replace_target():
                    if changed in ('source', 'source_kind', 'source_library_id'):
                        w.lib = replace(w.lib, **{changed: 'replacement-source'})
                    else:
                        value = 'file:///replacement.wav' if changed == 'location_uri' else 'replacement'
                        w.lib.tracks_by_id['A'] = replace(w.lib.tracks_by_id['A'], **{changed: value})
                self.table_menu(during=replace_target)
                self.assertFalse(w.table.findChildren(QLineEdit))

    def test_hidden_target_and_a_newer_view_are_not_replaced_by_edit(self):
        w = self.window
        self.table_menu(during=lambda: w.model.set_rows([w.lib.tracks_by_id['B'].to_row()]))
        self.assertFalse(w.table.findChildren(QLineEdit))
        w.fill()
        self.table_menu(during=lambda: setattr(w, '_view_key', 'sb:Set'))
        self.assertFalse(w.table.findChildren(QLineEdit))

    def test_native_duplicate_edit_resolves_the_exact_membership_after_reset(self):
        w = self.window
        def row(member):
            return {**w.lib.tracks_by_id['A'].to_row(), '_native_membership': dict(
                source='/synthetic/master.db', library_id='library', playlist_id='42',
                playlist_uuid='playlist-uuid', ID=member, UUID='member-'+member,
                ContentID='A', track_uuid='uuid-A')}
        first, second = row('1'), row('2')
        w.model.set_rows([first, second, w.lib.tracks_by_id['B'].to_row()])
        self.table_menu(occurrence=1, during=lambda: w.model.set_rows([second, first]))
        self.assertEqual(w.model._rows[w.table.currentIndex().row()]['_native_membership']['ID'], '2')
        self.type_and_commit(w.table, 'Second occurrence')

    def test_local_duplicate_edit_keeps_its_occurrence_through_view_sort(self):
        w = self.window
        w.fill(('A', 'B', 'A'))
        self.table_menu(occurrence=1, during=lambda: w.model.sort(0, Qt.DescendingOrder))
        self.assertIs(w.model._rows[w.table.currentIndex().row()], w.model._all_rows[2])
        self.type_and_commit(w.table, 'Later A')

    def test_cached_local_duplicate_rows_keep_the_later_shared_occurrence(self):
        w = self.window
        row = w.lib.tracks_by_id['A'].to_row()
        w.model.set_rows([row, w.lib.tracks_by_id['B'].to_row(), row])
        self.table_menu(occurrence=1, during=lambda: w.model.sort(0, Qt.DescendingOrder))
        self.assertEqual(w.table.currentIndex().row(), 2)
        QTest.keyClick(w.table.findChildren(QLineEdit)[0], Qt.Key_Escape)
        self.settle()

    def test_changed_local_duplicate_inventory_refuses_ambiguous_edit(self):
        w = self.window
        w.fill(('A', 'B', 'A'))
        self.table_menu(occurrence=1, during=lambda: w.fill(('A', 'A', 'B')))
        self.assertFalse(w.table.findChildren(QLineEdit))

    def test_same_identity_metadata_refresh_allows_genuine_edit(self):
        w = self.window
        def acknowledge():
            w.lib = replace(w.lib, tracks_by_id={**w.lib.tracks_by_id,
                'A': replace(w.lib.tracks_by_id['A'], name='Acknowledged A')})
            w.fill(('C', 'B', 'A'))
        self.table_menu(during=acknowledge)
        self.assertEqual(w.table.findChildren(QLineEdit)[0].text(), 'Acknowledged A')
        self.type_and_commit(w.table, 'New A')

    def test_right_click_outside_artists_selection_uses_clicked_song(self):
        w = self.window
        w.stack.setCurrentWidget(w.artists_view)
        w._view_key = 'sb:Artists'
        w.artists_view.setCurrentItem(w._artists_browser._tracks['A'])
        self.artist_menu(w._artists_browser._tracks['B'])
        w._open_in_finder.assert_called_once_with(('B',))
        self.artist_menu(w._artists_browser._tracks['B'], action='Add to Playlist', submenu=True)
        w._on_tracks_dropped.assert_called_once_with('Set', ['B'])

    def test_right_click_on_selected_artist_song_preserves_the_multiselection(self):
        w = self.window
        w.stack.setCurrentWidget(w.artists_view)
        w._view_key = 'sb:Artists'
        for identity in ('A', 'C'):
            w._artists_browser._tracks[identity].setSelected(True)
        self.artist_menu(w._artists_browser._tracks['C'])
        self.assertEqual(set(w._open_in_finder.call_args.args[0]), {'A', 'C'})
        self.assertEqual(len(w.artists_view.selectedItems()), 2)

    def test_artists_edit_after_regroup_targets_the_fresh_clicked_item(self):
        w = self.window
        w.stack.setCurrentWidget(w.artists_view)
        w._view_key = 'sb:Artists'
        def regroup():
            rows = [track.to_row() for track in w.lib.tracks_by_id.values()]
            rows[1]['artist'] = 'New group'
            w._artists_browser.replace(artist_rows(rows))
            w.artists_view.expandAll()
        self.artist_menu(w._artists_browser._tracks['B'], action='Edit', during=regroup)
        self.type_and_commit(w.artists_view, 'Typed B edit')
        self.assertEqual(w._artists_browser._tracks['B'].text(0), 'Typed B edit')
        self.assertEqual(w._artists_browser._tracks['A'].text(0), 'Song A')

    def test_artist_header_uses_its_full_group_outside_an_unrelated_selection(self):
        w = self.window
        w.stack.setCurrentWidget(w.artists_view)
        w._view_key = 'sb:Artists'
        rows = [track.to_row() for track in w.lib.tracks_by_id.values()]
        rows[2]['artist'] = rows[1]['artist']
        w._artists_browser.replace(artist_rows(rows))
        w.artists_view.expandAll()
        w.artists_view.setCurrentItem(w._artists_browser._tracks['A'])
        self.artist_menu(w._artists_browser._headers['Artist B'],
                         action='Add 2 to Playlist', submenu=True)
        w._on_tracks_dropped.assert_called_once_with('Set', ['B', 'C'])

    def test_artists_replaced_or_hidden_clicked_song_never_opens_an_editor(self):
        w = self.window
        w.stack.setCurrentWidget(w.artists_view)
        w._view_key = 'sb:Artists'
        self.artist_menu(w._artists_browser._tracks['B'], action='Edit', during=lambda:
            w._artists_browser._tracks['B'].setHidden(True))
        self.assertFalse(w.artists_view.findChildren(QLineEdit))
        w._artists_browser._tracks['B'].setHidden(False)
        self.artist_menu(w._artists_browser._tracks['B'], action='Edit', during=lambda:
            w.lib.tracks_by_id.update(B=replace(w.lib.tracks_by_id['B'], source_uuid='replacement')))
        self.assertFalse(w.artists_view.findChildren(QLineEdit))

    def test_playlist_actions_refuse_a_changed_destination_or_membership(self):
        w = self.window
        w.stack.setCurrentWidget(w.artists_view)
        w._view_key = 'sb:Artists'
        self.artist_menu(w._artists_browser._tracks['B'], action='Add to Playlist', submenu=True,
                         during=lambda: w.custom.pop('Set'))
        w._on_tracks_dropped.assert_not_called()
        w.custom['Set'] = ['A', 'B']
        w.stack.setCurrentWidget(w.table)
        w._view_key = 'sb:Set'
        self.table_menu(action='Remove from Playlist', during=lambda: w.custom['Set'].append('C'))
        w._remove_from_custom.assert_not_called()

    def _local_lane(self):
        from desktop.state_commit import StateCommitter
        from desktop.tag_controller import TagEditController
        w = self.window
        w.tag_controller = TagEditController(w._data_file.parent, w, store_factory=lambda _: None)
        w._state_committer = StateCommitter(w)
        w._submit_local_playlist = MainWindow._submit_local_playlist.__get__(w)
        w._reload_current_view = mock.Mock()
        def close():
            w._state_committer.local.timer.stop()
            w._state_committer.owner.drain()
            w.tag_controller.owner.drain()
        self.addCleanup(close)

    def _local_until(self, predicate):
        deadline = time.monotonic() + 4
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(1)
        self.assertTrue(predicate(), 'Local playlist intention did not settle')

    def test_local_playlist_remove_save_failure_preserves_membership_until_durable_retry(self):
        from soundbox.state_repository import StateRepository,read_state
        w=self.window
        area=tempfile.TemporaryDirectory();self.addCleanup(area.cleanup)
        w._data_file=Path(area.name)/'library.json';w._state_repository=StateRepository(w._data_file)
        w.custom={'Set':['A','B','A'],'Other':['C']}
        w.overrides={};w.titles={};w.hidden=set();w.hidden_dates={};w.removals={}
        w.playlist_additions={};w.aliases={};w._last_xml='';w.settings={}
        w._state_publication=False;w._settings_dirty_keys=set();w._state_committer=None
        for name in ('_save_state','_after_track_edit','_remove_from_custom'):
            setattr(w,name,getattr(MainWindow,name).__get__(w))
        for name in ('_refresh_custom','_apply_settings_to_lib','_populate_tree','_reload_current_view',
                     '_refresh_devices','_refresh_graveyard'):
            setattr(w,name,mock.Mock())
        w._view_key='sb:Set';self.assertTrue(w._save_state())
        self._local_lane()
        prior=w.custom;selected=w.custom['Set'];other=w.custom['Other'];before=read_state(w._data_file)
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=OSError('generated local playlist storage failure')):
            self.table_menu(clicked='A',action='Remove from Playlist')
            self._local_until(lambda: w._state_committer.local.error is not None)
        self.assertIs(w.custom,prior);self.assertIs(w.custom['Set'],selected);self.assertIs(w.custom['Other'],other)
        self.assertEqual(w.custom,{'Set':['A','B','A'],'Other':['C']})
        self.assertEqual(read_state(w._data_file),before)
        w._refresh_custom.assert_not_called();w._apply_settings_to_lib.assert_not_called()
        w._refresh_devices.assert_not_called();w._refresh_graveyard.assert_not_called()
        self.assertFalse(any('Removed' in call.args[0] for call in w._flash_status.call_args_list))
        self.assertTrue(any('needs attention' in call.args[0] for call in w._flash_status.call_args_list))
        self.assertEqual(w._state_committer.local.projected_playlist('Set'), ('B',))
        def publish():
            self.assertEqual(read_state(w._data_file)['custom'],{'Set':['B'],'Other':['C']})
        w._refresh_custom.side_effect=publish
        w._reload_current_view.side_effect=publish
        with mock.patch.object(w._state_repository,'commit_patch',wraps=w._state_repository.commit_patch) as commit:
            self.assertTrue(w._state_committer.local.retry())
            self._local_until(lambda: not w._state_committer.pending)
        commit.assert_called_once();w._refresh_custom.assert_called_once_with()
        w._reload_current_view.assert_called_once_with()
        self.assertEqual(w.custom,{'Set':['B'],'Other':['C']});self.assertIs(w.custom['Other'],other)
        self.assertEqual(w.hidden,set());self.assertEqual(set(w.lib.tracks_by_id),{'A','B','C'})

    def test_local_remove_menu_cannot_apply_after_terminal_native_adoption(self):
        w=self.window;w.custom={'Set':['A','B']};w._view_key='sb:Set';state=[None]
        w.unification_controller=SimpleNamespace(state=lambda:state[0])
        def adopt():
            state[0]=dict(customs_done=True,nodes={'custom:Set':dict(id='42',uuid='adopted')})
        self.table_menu(clicked='A',action='Remove from Playlist',during=adopt)
        w._remove_from_custom.assert_not_called();self.assertEqual(w.custom['Set'],['A','B'])

    def _local_add_storage(self):
        from soundbox.state_repository import StateRepository
        w=self.window;area=tempfile.TemporaryDirectory();self.addCleanup(area.cleanup)
        w._data_file=Path(area.name)/'library.json';w._state_repository=StateRepository(w._data_file)
        w.custom={'Set':['A'],'Other':['C']};w.settings={};w.overrides={};w.titles={}
        w.hidden=set();w.hidden_dates={};w.removals={};w.playlist_additions={};w.aliases={};w._last_xml=''
        w._state_publication=False;w._settings_dirty_keys=set();w._state_committer=None
        w.unification_controller=SimpleNamespace(state=lambda:None,schedule=mock.Mock())
        for name in ('_save_state','_on_tracks_dropped','_confirm_duplicate_add','_track_label'):
            setattr(w,name,getattr(MainWindow,name).__get__(w))
        w._title_junk=lambda:[];w._refresh_custom=mock.Mock();w._show_custom=mock.Mock()
        self.assertTrue(w._save_state())
        self._local_lane()
        return w

    def test_local_add_menu_retains_exact_owners_on_save_failure_then_publishes_after_retry(self):
        from soundbox.state_repository import read_state
        w=self._local_add_storage();prior=w.custom;bag=prior['Set'];other=prior['Other']
        before=read_state(w._data_file);w.stack.setCurrentWidget(w.artists_view)
        def add():self.artist_menu(w._artists_browser._tracks['B'],action='Add to Playlist',submenu=True)
        with mock.patch.object(w._state_repository,'commit_patch',side_effect=OSError('generated add storage failure')):
            add()
            self._local_until(lambda: w._state_committer.local.error is not None)
        self.assertIs(w.custom,prior);self.assertIs(w.custom['Set'],bag);self.assertIs(w.custom['Other'],other)
        self.assertEqual(read_state(w._data_file),before);self.assertEqual(w.custom['Set'],['A'])
        w._refresh_custom.assert_not_called();w._show_custom.assert_not_called()
        self.assertIn('needs attention',w._flash_status.call_args.args[0])
        self.assertEqual(w._state_committer.local.projected_playlist('Set'), ('A','B'))
        def publish():self.assertEqual(read_state(w._data_file)['custom'],{'Set':['A','B'],'Other':['C']})
        w._refresh_custom.side_effect=publish
        w._reload_current_view.side_effect=publish
        with mock.patch.object(w._state_repository,'commit_patch',wraps=w._state_repository.commit_patch) as commit:
            self.assertTrue(w._state_committer.local.retry())
            self._local_until(lambda: not w._state_committer.pending)
        commit.assert_called_once();w._refresh_custom.assert_called_once_with();self.assertIs(w.custom['Other'],other)
        w._reload_current_view.assert_called_once_with()

    def test_retained_recovery_menu_cannot_discard_a_later_playlist_failure(self):
        from desktop.choices import Menu
        from desktop.inline_drafts import add_recovery_actions
        from soundbox.state_repository import read_state
        w = self._local_add_storage()
        before = read_state(w._data_file)
        local = w._state_committer.local
        with mock.patch.object(w._state_repository, 'commit_patch', side_effect=OSError('Generated save failure')):
            self.assertTrue(w._submit_local_playlist('Set', ['A', 'B'], 'First saved'))
            self._local_until(lambda: local.error is not None)
            menu = Menu(w)
            self.addCleanup(menu.deleteLater)
            add_recovery_actions(w, menu)
            recovery = next(action.menu() for action in menu.actions() if action.text() == 'Pending playlist save')
            discard = next(action for action in recovery.actions() if action.text() == 'Discard unsaved playlist changes')
            self.assertTrue(local.discard())
            self.assertTrue(w._submit_local_playlist('Set', ['A', 'C'], 'Second saved'))
            self._local_until(lambda: local.error is not None)
            latest_error = local.error
            discard.trigger()
        self.assertIs(local.error, latest_error)
        self.assertTrue(local.pending)
        self.assertEqual(local.projected_playlist('Set'), ('A', 'C'))
        self.assertEqual(w.custom['Set'], ['A'])
        self.assertEqual(read_state(w._data_file), before)

    def _duplicate_add_during(self,change):
        from desktop.duplicate_dialog import DuplicateAddDialog
        w=self.window;failures=[]
        class Dialog(DuplicateAddDialog):
            def __init__(self,*args,**kwargs):
                super().__init__(*args,**kwargs);QTimer.singleShot(0,self,self.change_then_accept)
            def change_then_accept(self):
                try:
                    self_case.assertIs(QApplication.activeModalWidget(),self);change()
                except BaseException as exc:failures.append(exc)
                finally:self.accept()
        self_case=self
        with mock.patch('desktop.duplicate_dialog.DuplicateAddDialog',Dialog):w._on_tracks_dropped('Set',['A','B'])
        if failures:raise failures[0]

    def test_local_add_duplicate_modal_preserves_newer_membership_and_terminal_adoption(self):
        from soundbox.state_repository import read_state
        w=self._local_add_storage();before=read_state(w._data_file)
        def newer():w.custom['Set'].append('C')
        self._duplicate_add_during(newer)
        self.assertEqual(w.custom['Set'],['A','C']);self.assertEqual(read_state(w._data_file),before)
        w._refresh_custom.assert_not_called()
        state=dict(customs_done=True,nodes={'custom:Set':dict(id='42',uuid='native')})
        def adopt():w.unification_controller.state=lambda:state
        self._duplicate_add_during(adopt)
        self.assertEqual(w.custom['Set'],['A','C']);self.assertEqual(read_state(w._data_file),before)
        w._refresh_custom.assert_not_called()

    def test_local_add_duplicate_modal_preserves_replaced_song_and_restore_epoch(self):
        from soundbox.state_repository import read_state
        w=self._local_add_storage();before=read_state(w._data_file)
        self._duplicate_add_during(lambda:w.lib.tracks_by_id.update(B=replace(w.lib.tracks_by_id['B'],source_uuid='new-B')))
        self.assertEqual(w.custom['Set'],['A']);self.assertEqual(read_state(w._data_file),before)
        w._refresh_custom.assert_not_called()
        self._duplicate_add_during(lambda:setattr(w._state_repository.area,'generation',w._state_repository.area.generation+1))
        self.assertEqual(w.custom['Set'],['A']);self.assertEqual(read_state(w._data_file),before)
        w._refresh_custom.assert_not_called()

    def test_local_add_duplicate_skip_is_noop_and_deliberate_add_is_durable_before_view(self):
        from soundbox.state_repository import read_state
        w=self._local_add_storage();w._view_key='sb:Set';prior=w.custom
        with mock.patch.object(w,'_confirm_duplicate_add',return_value=False), \
                mock.patch.object(w._state_repository,'commit_patch',wraps=w._state_repository.commit_patch) as commit:
            w._on_tracks_dropped('Set',['A'])
        commit.assert_not_called();self.assertIs(w.custom,prior);w._refresh_custom.assert_not_called()
        def publish():
            self.assertEqual(read_state(w._data_file)['custom']['Set'],['A','A','B'])
        w._refresh_custom.side_effect=publish
        w._reload_current_view.side_effect=publish
        self._duplicate_add_during(lambda:None)
        self._local_until(lambda: not w._state_committer.pending)
        self.assertEqual(w.custom['Set'],['A','A','B']);w._reload_current_view.assert_called_once_with()

    def test_local_add_shutdown_maintenance_and_absent_playlist_do_not_prompt_or_save(self):
        w=self._local_add_storage()
        with mock.patch.object(w,'_confirm_duplicate_add') as prompt, \
                mock.patch.object(w._state_repository,'commit_patch') as commit:
            for flag in ('_shutting_down','_state_maintenance'):
                setattr(w,flag,True)
                try:w._on_tracks_dropped('Set',['A','B'])
                finally:setattr(w,flag,False)
            w._on_tracks_dropped('Absent',['A'])
        prompt.assert_not_called();commit.assert_not_called();self.assertNotIn('Absent',w.custom)

    def test_admitted_action_returns_its_existing_callback_result(self):
        from desktop.track_menu import capture_tracks
        w = self.window
        callback = mock.Mock(return_value=False)
        result = w._track_menu_action(capture_tracks(w, ('A',)), callback)()
        self.assertIs(result, False)
        callback.assert_called_once_with()

    def test_captured_multi_actions_refuse_a_replaced_selected_song(self):
        w = self.window
        selection = w.table.selectionModel()
        for at in (0, 1):
            selection.select(w.model.index(at, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        for action, observer in (('Open in Finder', w._open_in_finder),
                                 ('Analyze 2 Tracks', w._analyze_tracks),
                                 ('Remove 2 tracks from Collection', w._delete_tracks)):
            with self.subTest(action=action):
                w.lib.tracks_by_id['B'] = replace(w.lib.tracks_by_id['B'], source_uuid='uuid-B')
                self.table_menu(action=action, during=lambda: w.lib.tracks_by_id.update(
                    B=replace(w.lib.tracks_by_id['B'], source_uuid='replaced-B')))
                observer.assert_not_called()

    def test_clicked_artwork_is_independent_of_other_selected_rows(self):
        w = self.window
        selection = w.table.selectionModel()
        for at in (0, 1):
            selection.select(w.model.index(at, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        self.table_menu(action='Choose cover art…', during=lambda: w.lib.tracks_by_id.update(
            B=replace(w.lib.tracks_by_id['B'], source_uuid='replaced-B')))
        w._art_pick.assert_called_once_with('A')

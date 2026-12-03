"""Info-button targeting with distinct browser, deck and Graveyard selections."""
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication,QFrame,QPushButton,QStackedWidget,
                              QTabWidget,QTreeWidget,QTreeWidgetItem,QVBoxLayout,QWidget)

from desktop.track_info import TrackInfoDialog,TrackInfoMixin
from desktop.settings_page import _GRAVE_ROLE
from soundbox.library import Library,Track


class Host(TrackInfoMixin,QFrame):
    def __init__(self):
        super().__init__();layout=QVBoxLayout(self)
        self.info=QPushButton('i');layout.addWidget(self.info);self.info.clicked.connect(self._open_track_info)
        self.body=QStackedWidget();layout.addWidget(self.body)
        browser=QWidget();self.body.addWidget(browser);settings=QWidget();self.body.addWidget(settings)
        self.stack=QStackedWidget(browser);self.stack.addWidget(QWidget());self.stack.addWidget(QWidget())
        self.device_content_stack=SimpleNamespace(currentIndex=lambda:0)
        self.tabs=QTabWidget(settings);sl=QVBoxLayout(settings);sl.addWidget(self.tabs)
        self.tabs.addTab(QWidget(),'General');self._grave=QTreeWidget();self.tabs.addTab(self._grave,'Graveyard')
        self._grave.setSelectionMode(QTreeWidget.ExtendedSelection)
        tracks={tid:Track(tid,title,'',Path('/synthetic/'+tid+'.wav').as_uri()) for tid,title in (
            ('browser','Browser song'),('deck','Loaded song'),('grave-a','Hidden song'),('grave-b','Removed from playlist'))}
        self.lib=Library(tracks,[],Path('/synthetic/library.xml'))
        self._selected_track=mock.Mock(return_value=tracks['browser'])
        self.player_bar=SimpleNamespace(current_track=lambda:'deck')
        # This protocol host supplies a committed load; MainWindow's actual
        # source/song/path resolver has separate navigation regressions.
        self._loaded_info_track=mock.Mock(return_value=tracks['deck'])
        self._row_for=lambda track:dict(id=track.track_id,title=track.name,location=str(track.path))
        self.art_cache=SimpleNamespace(image_path=mock.Mock(return_value=None), scope_owner=object())
        self._art_pick=mock.Mock();self._save_track_info=mock.Mock();self._flash_status=mock.Mock()
        for tid,kind in (('grave-a','del'),('grave-b','rem')):
            item=QTreeWidgetItem([tracks[tid].name]);item.setData(0,_GRAVE_ROLE,(kind,tid,None if kind=='del' else 'playlist'))
            self._grave.addTopLevelItem(item)
        self.body.setCurrentIndex(1);self.tabs.setCurrentIndex(1)


class TrackInfoSelection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.host=Host();self.host.show();self.app.processEvents()
        self.dialog=mock.patch('desktop.track_info.TrackInfoDialog').start();self.addCleanup(mock.patch.stopall)
        self.addCleanup(self.host.close)

    def click_info(self):QTest.mouseClick(self.host.info,Qt.LeftButton);self.app.processEvents()

    def test_button_uses_highlighted_graveyard_song_after_focus_moves_off_the_list(self):
        h=self.host
        for index,tid in ((0,'grave-a'),(1,'grave-b')):
            h._grave.setCurrentItem(h._grave.topLevelItem(index));h._grave.setFocus();self.app.processEvents()
            self.click_info();self.assertEqual(self.dialog.call_args.args[0]['id'],tid)
            self.dialog.call_args.kwargs['save']({'album':'Edited'})
            h._save_track_info.assert_called_with(tid,{'album':'Edited'})
        h._selected_track.assert_not_called();h.art_cache.image_path.assert_not_called()

    def test_multiple_highlights_follow_current_selected_graveyard_row(self):
        h=self.host;first=h._grave.topLevelItem(0);second=h._grave.topLevelItem(1)
        h._grave.setCurrentItem(second);first.setSelected(True);second.setSelected(True)
        self.click_info();self.assertEqual(self.dialog.call_args.args[0]['id'],'grave-b')
        second.setSelected(False);self.click_info();self.assertEqual(self.dialog.call_args.args[0]['id'],'grave-a')

    def test_no_highlight_or_missing_track_never_shows_stale_browser_or_deck_info(self):
        h=self.host;h._grave.clearSelection();self.click_info()
        self.dialog.assert_not_called();h._selected_track.assert_not_called()
        missing=QTreeWidgetItem(['Missing']);missing.setData(0,_GRAVE_ROLE,('del','missing',None))
        h._grave.addTopLevelItem(missing);h._grave.setCurrentItem(missing);self.click_info()
        self.dialog.assert_not_called();h._flash_status.assert_called_with('Track is no longer in the library')

    def test_inactive_graveyard_selection_does_not_override_normal_browser_or_loaded_fallback(self):
        h=self.host;h._grave.setCurrentItem(h._grave.topLevelItem(0))
        for settings_visible in (True,False):
            h.tabs.setCurrentIndex(0);h.body.setCurrentIndex(1 if settings_visible else 0)
            self.click_info();self.assertEqual(self.dialog.call_args.args[0]['id'],'browser')
        h._selected_track.return_value=None;self.click_info()
        self.assertEqual(self.dialog.call_args.args[0]['id'],'deck')

    def test_native_deleted_historical_row_uses_recovered_info_without_writable_live_controls(self):
        h=self.host;h.lib.tracks_by_id.pop('grave-a')
        h.graveyard_controller=SimpleNamespace(entries={},
            _source_identity=(str(h.lib.source),h.lib.source_kind,h.lib.source_library_id),
            info=mock.Mock(return_value=dict(id='grave-a',title='Recovered',location='/exact.wav')))
        h._grave.setCurrentItem(h._grave.topLevelItem(0));self.click_info()
        self.assertEqual(self.dialog.call_args.args[0]['title'],'Recovered')
        self.assertIsNone(self.dialog.call_args.kwargs.get('save'));self.assertIsNone(self.dialog.call_args.kwargs.get('pick_art'))

    def test_open_dialog_rejects_source_or_song_replacement_before_saving(self):
        h=self.host;h.body.setCurrentIndex(0)
        original=h.lib;track=original.tracks_by_id['browser']
        changes={'title':'Intended title'}
        for changed in (replace(original,source=Path('/different/library.xml')),
                        replace(original,source_library_id='different'),
                        replace(original,source_kind='rekordbox-db'),
                        replace(original,tracks_by_id={**original.tracks_by_id,
                            'browser':replace(track,source_uuid='replacement')}),
                        replace(original,tracks_by_id={**original.tracks_by_id,
                            'browser':replace(track,source_native_id='replacement')}),
                        replace(original,tracks_by_id={**original.tracks_by_id,
                            'browser':replace(track,location_uri='file:///replacement.wav')}),
                        replace(original,tracks_by_id={**original.tracks_by_id,
                            'browser':replace(track,source_native_path='/native/replacement.wav')})):
            with self.subTest(source=changed.source,track=changed.tracks_by_id['browser']):
                h.lib=original;self.click_info()
                save=self.dialog.call_args.kwargs['save'];h.lib=changed
                self.assertFalse(save(changes));h._save_track_info.assert_not_called()
        h.lib=original

    def test_open_dialog_accepts_fresh_library_with_exact_same_song_identity(self):
        h=self.host;h.body.setCurrentIndex(0);self.click_info()
        save=self.dialog.call_args.kwargs['save']
        h.lib=replace(h.lib,tracks_by_id={tid:replace(track) for tid,track in h.lib.tracks_by_id.items()})
        save({'title':'Intended title'})
        h._save_track_info.assert_called_once_with('browser',{'title':'Intended title'})

    def test_open_dialog_rejects_restore_or_repository_replacement_even_when_the_song_identity_is_unchanged(self):
        h=self.host;h.body.setCurrentIndex(0)
        repository=SimpleNamespace(generation=1,area=SimpleNamespace(generation=1))
        for replacement in ('repository','generation','area'):
            with self.subTest(replacement=replacement):
                repository.generation=1;repository.area.generation=1;h._state_repository=repository
                self.click_info();callbacks=self.dialog.call_args.kwargs
                if replacement=='repository':h._state_repository=SimpleNamespace(generation=1,area=SimpleNamespace(generation=1))
                elif replacement=='generation':repository.generation+=1
                else:repository.area.generation+=1
                self.assertFalse(callbacks['save']({'title':'Stale intended title'}))
                self.assertIsNone(callbacks['pick_art']())
                self.assertFalse(callbacks['artwork_current']())
                self.assertIsNone(callbacks['artwork']())
                h._save_track_info.assert_not_called();h._art_pick.assert_not_called()

    def test_open_dialog_keeps_ordinary_save_revisions_but_refuses_maintenance_and_shutdown_actions(self):
        h=self.host;h.body.setCurrentIndex(0)
        h._state_repository=SimpleNamespace(generation=1,area=SimpleNamespace(generation=1),revision=1)
        self.click_info();callbacks=self.dialog.call_args.kwargs
        h._state_repository.revision+=1
        self.assertTrue(callbacks['artwork_current']())
        for flag in ('_state_maintenance','_state_publication','_shutting_down'):
            setattr(h,flag,True)
            if flag=='_state_publication':self.assertTrue(callbacks['artwork_current']())
            self.assertFalse(callbacks['save']({'title':'Held intended title'}))
            self.assertIsNone(callbacks['pick_art']())
            h._save_track_info.assert_not_called();h._art_pick.assert_not_called()
            setattr(h,flag,False)
        callbacks['save']({'title':'Current intended title'})
        h._save_track_info.assert_called_once_with('browser',{'title':'Current intended title'})

    def test_restore_during_manual_artwork_join_prevents_dialog_publication(self):
        h=self.host;h.body.setCurrentIndex(0)
        h._state_repository=SimpleNamespace(generation=1,area=SimpleNamespace(generation=1))
        def restore(_tid):h._state_repository.area.generation+=1
        h._art_requests=SimpleNamespace(wait_for_manual=restore)
        self.click_info()
        self.dialog.assert_not_called();h._save_track_info.assert_not_called()

    def test_native_dialog_detaches_opening_catalog_meanings_and_raw_cells_for_save_preconditions(self):
        from tests.test_metadata_catalog import key
        h=self.host;h.body.setCurrentIndex(0)
        h.lib.source_kind='rekordbox-db';h.lib.source_library_id='123'
        h.lib.source_metadata_catalogs={'key':[key('700','Am'),key('701','Em')]}
        track=h.lib.tracks_by_id['browser'];track.source_metadata_raw={'KeyID':'700','ReleaseYear':0}
        self.click_info();callbacks=self.dialog.call_args.kwargs
        self.assertEqual(callbacks['native_values']['key'],'700')
        self.assertEqual(callbacks['native_choices']['key'],[('700','8A (Am)'),('701','9A (Em)')])
        h.lib.source_metadata_catalogs['key'][1]['ScaleName']='Bm'
        track.source_metadata_raw['ReleaseYear']=2025
        callbacks['save']({'key':'701','year':'2026'})
        captured=h._save_track_info.call_args.kwargs
        self.assertEqual(captured['native_catalogs']['key'][1]['ScaleName'],'Em')
        self.assertEqual(captured['native_observations']['ReleaseYear'],0)


class TrackInfoMetadataEditors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def dialog(self,**kwargs):
        row=dict(id='1',title='Title',artist='Artist',key='8A',year='0',rating='0',playCount='0',
                 color='7',hotCueAutoLoad='Off',lyricist='Original lyricist',comments='')
        dialog=TrackInfoDialog(row,**kwargs);self.addCleanup(dialog.close)
        return dialog

    def test_native_key_and_lyricist_editors_submit_raw_catalog_id_and_exact_text_without_alias_normalization(self):
        save=mock.Mock(return_value=False)
        dialog=self.dialog(save=save,native_choices={'key':[('700','8A (Am)'),('701','9A (Em)')],
            'color':[('7','Blue'),('8','Purple')]},native_values={'key':'700','color':'7'})
        self.assertEqual(dialog.controls['key'].currentData(),'700')
        self.assertEqual(dialog.controls['key'].currentText(),'8A (Am)')
        self.assertEqual(dialog.controls['color'].currentData(),'7')
        dialog.controls['key'].setCurrentIndex(dialog.controls['key'].findData('701'))
        dialog.controls['lyricist'].setText('Exact new lyricist')
        dialog._save()
        save.assert_called_once_with({'key':'701','lyricist':'Exact new lyricist'})
        # Every information field occupies distinct cells after adding Lyricist.
        occupied=set()
        for widget in dialog.findChildren(QWidget):
            if not widget.property('infoField'):continue
            grid=widget.parentWidget().layout();index=grid.indexOf(widget)
            row,column,height,width=grid.getItemPosition(index)
            cells={(r,c) for r in range(row,row+height) for c in range(column,column+width)}
            self.assertFalse(cells & occupied);occupied.update(cells)

    def test_native_null_switch_and_integer_baselines_do_not_emit_unrequested_off_or_zero_saves(self):
        save=mock.Mock(return_value=False)
        dialog=self.dialog(save=save,native_values={'year':'','rating':'','hotCueAutoLoad':''})
        self.assertEqual(dialog.controls['year'].text(),'')
        self.assertEqual(dialog.controls['rating'].currentData(),'')
        self.assertEqual(dialog.controls['hotCueAutoLoad'].currentData(),'')
        dialog.controls['comments'].setPlainText('One requested edit')
        dialog._save()
        save.assert_called_once_with({'comments':'One requested edit'})

    def test_unknown_native_switch_spelling_is_not_presented_as_a_recognized_on_or_off_value(self):
        save=mock.Mock(return_value=False)
        dialog=self.dialog(save=save,native_values={'hotCueAutoLoad':'unknown'})
        self.assertEqual(dialog.controls['hotCueAutoLoad'].currentText(),'unknown')
        self.assertEqual(dialog.controls['hotCueAutoLoad'].currentData(),'unknown')
        dialog.controls['lyricist'].setText('One requested lyricist')
        dialog._save();save.assert_called_once_with({'lyricist':'One requested lyricist'})

    def test_native_uppercase_on_has_two_normal_choices_without_changing_its_raw_save_baseline(self):
        from desktop.track_info import _native_form
        track=Track('1','Title','Artist','file:///synthetic/song.wav',
            source_metadata_raw={'HotCueAutoLoad':'ON'})
        library=Library({'1':track},[],Path('/synthetic/master.db'),source_kind='rekordbox-db')
        _,values,_,raw=_native_form(SimpleNamespace(lib=library,settings={}),track)
        save=mock.Mock(return_value=False)
        dialog=self.dialog(save=save,native_values=values)
        control=dialog.controls['hotCueAutoLoad']
        self.assertEqual((control.count(),control.currentData(),control.currentText()),(2,'On','On'))
        self.assertEqual(raw['HotCueAutoLoad'],'ON')
        dialog.controls['lyricist'].setText('One requested lyricist')
        dialog._save();save.assert_called_once_with({'lyricist':'One requested lyricist'})
        self.assertEqual(track.source_metadata_raw['HotCueAutoLoad'],'ON')

    def test_non_native_key_and_lyricist_stay_read_only_without_native_admission_context(self):
        dialog=self.dialog(save=mock.Mock())
        self.assertNotIn('key',dialog.controls)
        self.assertNotIn('lyricist',dialog.controls)

    def test_pending_local_analysis_key_keeps_its_effective_display_without_inventing_native_catalog_identity(self):
        save=mock.Mock(return_value=False)
        dialog=self.dialog(save=save,native_choices={'key':[('700','8A (Am)'),('701','9A (Em)')]},native_values={'key':'0'})
        self.assertEqual(dialog.controls['key'].currentData(),'0')
        self.assertEqual(dialog.controls['key'].currentText(),'8A')
        dialog.controls['lyricist'].setText('One requested lyricist')
        dialog._save();save.assert_called_once_with({'lyricist':'One requested lyricist'})

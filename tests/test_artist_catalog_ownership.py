"""Modal catalog actions retain their opening source/song/restore ownership."""
from dataclasses import replace
from io import BytesIO
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from PIL import Image
from PySide6.QtCore import QObject,QTimer,Signal
from PySide6.QtWidgets import QApplication,QMainWindow

from desktop.app import MainWindow
from desktop.artistcatalog import ArtistCatalogDialog
from soundbox.artwork import ArtCache,ArtResult
from soundbox.library import Library,Track
from soundbox.state_repository import StateRepository


def avatar():
    data=BytesIO();Image.new('RGB',(16,16),'red').save(data,'JPEG')
    return ArtResult(data.getvalue(),'image/jpeg',1,'https://soundcloud.com/generated-artist','Generated avatar')


class Window(MainWindow):
    """Real source publication/artwork, with unrelated presentation suppressed."""
    def __init__(self,root,library,cache):
        QMainWindow.__init__(self)
        self.lib=library;self.settings={};self.overrides={};self.titles={};self.imported={}
        self.art_cache=cache.for_library(library);self.art_cache.store_ok('1',avatar())
        self._art_worker=None;self._state_repository=StateRepository(root/'library.json')
        self._art_requests=SimpleNamespace(manual_pending=lambda:False,handoff_cache=lambda *_:None)
        self._refresh_worker=None;self._refresh_pending=False;self._analysis_worker=None
        self._state_maintenance=False;self._state_publication=False;self._shutting_down=False
        self._rekordbox_source_verified=False;self._last_xml=''
        self.tag_controller=SimpleNamespace(owned=False,busy=False,checking=False,admission_paused=False,
            recover_before_read=lambda *_:None,update_status_text='',
            retry_native_support_after_refresh=mock.Mock())
        self.metadata_controller=None;self.native_reader=object()
        self.providers=SimpleNamespace(allows=lambda _:False)
        self.unification_controller=SimpleNamespace(schedule=lambda:None)
        self._device_coordinator=SimpleNamespace(finished=lambda _:None)
        self._keyboard_router=SimpleNamespace(keymap=SimpleNamespace(bindings=lambda _:()))
        for name in ('_start_pulse','_stop_pulse','_sync_rekordbox_connection','_sync_tags',
                     '_update_device_action_state','_refresh_devices','_cache_library',
                     '_arm_waveform_rechecks','_schedule_stock_artwork','_maybe_fill_waveforms',
                     '_resume_analysis_jobs','_flash_status','_refresh_model_art','_refresh_info_artwork'):
            setattr(self,name,mock.Mock())
        self._device_operation_owned=lambda:False

    def _save_state(self,**_options):
        self._state_repository.save({'settings':self.settings});return True

    def _apply_loaded_library(self,**_kwargs):
        self._bind_library_artwork()


class ArtistCatalogOwnership(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        area=tempfile.TemporaryDirectory();self.addCleanup(area.cleanup);self.root=Path(area.name).resolve()
        def library(name,artist):
            return Library({'1':Track('1','Generated '+name,artist,(self.root/name/'song.wav').as_uri(),
                source_uuid=name)},[],self.root/name/'master.db',source_kind='rekordbox-db',source_library_id=name)
        self.a=library('library-a','Artist A');self.b=library('library-b','Artist B')
        self.cache=ArtCache(self.root/'art');self.cache.for_library(self.b).store_ok('1',avatar())
        self.w=Window(self.root,self.a,self.cache);self.addCleanup(self.w.deleteLater)

    def in_catalog(self,action):
        """Run one deterministic callback inside the actual modal event loop."""
        case=self;failures=[]
        class Catalog(ArtistCatalogDialog):
            def __init__(self,*args,**kwargs):
                super().__init__(*args,**kwargs)
                self.list.setCurrentItem(self.list.topLevelItem(0))
                QTimer.singleShot(0,self,self.run_action)
            def run_action(self):
                try:
                    case.assertIs(QApplication.activeModalWidget(),self)
                    action(self)
                except BaseException as exc:failures.append(exc)
                finally:self.reject()
        with mock.patch('desktop.artistcatalog.ArtistCatalogDialog',Catalog):self.w._open_artist_catalog()
        if failures:raise failures[0]

    def admit_refresh(self,result):
        readers=[];previous=self.w.lib
        class Reader(QObject):
            finished=Signal()
            def __init__(self,_path):
                super().__init__();self.result=result;self.error='';self.metadata_changed_ids=();readers.append(self)
            def start(self):pass  # Held until the catalog's modal loop is running.
        patch=mock.patch('desktop.app.RefreshWorker',Reader);self.enterContext(patch)
        self.w._start_rekordbox_refresh(result.source,selection=True)
        self.assertIs(self.w.lib,previous);self.assertIs(self.w._refresh_worker,readers[0])
        return readers[0]

    def test_queued_source_selection_inside_modal_cannot_delete_new_library_avatar(self):
        reader=self.admit_refresh(self.b);before=self.cache.for_library(self.b).cover_snapshot('1')
        def action(dialog):
            self.assertEqual(dialog.list.currentItem().text(0),'Artist A')
            reader.finished.emit()
            self.assertEqual(self.w.lib.source,self.b.source)
            self.assertEqual(self.w.lib.source_library_id,self.b.source_library_id)
            dialog._delete()
            self.assertEqual(self.w.art_cache.cover_snapshot('1'),before)
            self.assertEqual(dialog.list.topLevelItemCount(),1)
            self.assertIn('reopen',dialog.status.text().lower())
        self.in_catalog(action)
        self.assertEqual(self.w.art_cache.status_kind('1'),'avatar')
        self.assertEqual(ArtCache(self.root/'art').for_library(self.a).status_kind('1'),'avatar')

    def test_same_source_exact_refresh_preserves_catalog_delete_admission(self):
        reader=self.admit_refresh(replace(self.a,tracks_by_id={'1':replace(self.a.tracks_by_id['1'])}))
        def action(dialog):
            reader.finished.emit();self.assertIsNot(self.w.lib,self.a)
            self.w.tag_controller.retry_native_support_after_refresh.assert_called_once_with()
            dialog._delete()
            self.assertEqual(self.w.art_cache.status_kind('1'),'blocked')
            self.assertEqual(dialog.list.topLevelItemCount(),0)
        self.in_catalog(action)

    def test_restore_generation_change_blocks_catalog_before_any_backend_action(self):
        def action(dialog):
            self.w._state_repository.area.generation+=1
            with mock.patch.object(self.w,'_on_catalog_action') as backend:
                dialog._delete();backend.assert_not_called()
            self.assertEqual(dialog.list.topLevelItemCount(),1)
            self.assertIn('reopen',dialog.status.text().lower())
        self.in_catalog(action)

    def _same_source_change_refuses(self,field,value):
        updated=replace(self.a,tracks_by_id={'1':replace(self.a.tracks_by_id['1'],**{field:value})})
        current=self.cache.for_library(updated);current.store_ok('1',avatar());before=current.cover_snapshot('1')
        reader=self.admit_refresh(updated)
        def action(dialog):
            reader.finished.emit()
            dialog._delete()
            self.assertEqual(self.w.art_cache.cover_snapshot('1'),before)
            self.assertEqual(dialog.list.topLevelItemCount(),1)
            self.assertIn('reopen',dialog.status.text().lower())
        self.in_catalog(action)

    def test_same_source_replaced_song_refuses_old_catalog_row(self):
        self._same_source_change_refuses('source_uuid','replacement-song')

    def test_same_source_artist_regrouping_refuses_old_catalog_row(self):
        self._same_source_change_refuses('artist','Later Artist')

    def test_actual_source_round_trip_cannot_revalidate_the_old_catalog(self):
        first=self.admit_refresh(self.b);before=self.w.art_cache.cover_snapshot('1')
        def action(dialog):
            first.finished.emit();second=self.admit_refresh(self.a);second.finished.emit()
            self.assertEqual(self.w.tag_controller.retry_native_support_after_refresh.call_count,2)
            self.assertEqual(self.w.lib.source,self.a.source)
            dialog._delete()
            self.assertEqual(self.w.art_cache.cover_snapshot('1'),before)
            self.assertEqual(dialog.list.topLevelItemCount(),1)
            self.assertIn('reopen',dialog.status.text().lower())
        self.in_catalog(action)

    def test_shutdown_and_maintenance_refuse_synchronous_catalog_actions(self):
        for flag in ('_shutting_down','_state_maintenance'):
            for kind in ('rename','delete'):
                with self.subTest(flag=flag,kind=kind):
                    def action(dialog):
                        setattr(self.w,flag,True)
                        try:
                            with mock.patch.object(self.w,'_on_catalog_action') as backend:
                                dialog._dispatch(dict(kind=kind,artist='Artist A',new='Other',tids=['1']))
                                backend.assert_not_called()
                            self.assertEqual(dialog.list.topLevelItemCount(),1)
                        finally:setattr(self.w,flag,False)
                    self.in_catalog(action)

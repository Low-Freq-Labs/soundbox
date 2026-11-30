"""Real application filter ordering at keyboard capture; silent test playback."""
from copy import deepcopy
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QDialog

from desktop.keyboard_page import BindingDialog
from desktop.native_deck import NativeGainControl, PlaybackState
from soundbox.state_repository import StateRepository
from tests.test_cue_gesture_hotpath import _Deck
from tests import test_device_navigation_publication as fixtures


class KeyboardCaptureLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        fixture=fixtures.DeviceNavigationPublication();fixture.setUp();self.addCleanup(fixture.doCleanups)
        self.w=fixture.window;pb=self.pb=self.w.player_bar
        self.original=pb.player;self.audio=pb.audio;self.deck=_Deck(pb)
        pb.player=self.deck;pb.audio=NativeGainControl(self.deck,pb)
        self.deck.positionChanged.connect(pb._on_pos);self.deck.playbackStateChanged.connect(pb._on_state)
        self.addCleanup(self.restore_deck);self.addCleanup(self.w._keyboard_router.release_all)
        def gain(end,_duration,completion=None):
            pb.audio.setVolume(end)
            if completion:completion()
        self.enterContext(mock.patch.object(pb,'_animate_gain',side_effect=gain))
        self.w.show();self.w.table.setFocus();self.app.processEvents()
        pb._track_id='1';pb._src_path='/synthetic/1.wav';pb._dur=60000;pb._pos=2000
        pb._playback_available=True;pb._native_error='';pb._pending_autoplay=False
        pb._retry_waiting_duration=False;pb._waveform_ready=True
        pb._ordinary_playback_requested=False;pb._transport_play_active=False
        pb._set_session_cue(500);pb.cue_panel.set_loaded(True)
        pb.cue_panel.set_cues([dict(kind='hot',slot=0,position_ms=500)])
        pb.cue_panel.pages.setCurrentIndex(0)
        self.assertTrue(self.w._save_state())

    def restore_deck(self):self.pb.player=self.original;self.pb.audio=self.audio

    def key(self,key,kind=QEvent.KeyPress,*,modifiers=Qt.NoModifier,repeat=False,target=None):
        event=QKeyEvent(kind,key,modifiers,'',repeat)
        self.app.sendEvent(target or self.w.table,event)
        return event

    def capture(self,during,*,action='transport.play'):
        errors=[];case=self
        class Dialog(BindingDialog):
            def __init__(self,*args,**kwargs):
                super().__init__(*args,**kwargs);QTimer.singleShot(0,self,self.run)
            def run(self):
                try:
                    case.assertIs(QApplication.activeModalWidget(),self);during(self)
                except BaseException as exc:errors.append(exc)
                finally:
                    if self.isVisible():self.reject()
        with mock.patch('desktop.keyboard_page.BindingDialog',Dialog):
            self.w._keyboard_page._capture(action)
        if errors:raise errors[0]

    def assert_hold_retired(self,key):
        before=deepcopy(self.w._keyboard_router.keymap.dump());canonical=self.w._data_file.read_bytes()
        self.key(key)
        self.assertTrue(self.w._keyboard_router.held)
        self.assertTrue(self.pb._cue_preview_active)
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)
        def during(dialog):
            self.assertFalse(self.w._keyboard_router.held)
            self.assertFalse(self.pb._cue_preview_active)
            self.assertFalse(self.pb._session_cue_held)
            self.assertFalse(self.pb.cue_panel._pressed_controls)
            self.assertEqual(self.deck.state,PlaybackState.PAUSED)
            self.key(key,QEvent.KeyRelease,target=dialog)
            dialog.reject()
        self.capture(during)
        self.assertFalse(self.w._keyboard_router.held)
        self.assertEqual(self.w._keyboard_router.keymap.dump(),before)
        self.assertEqual(self.w._data_file.read_bytes(),canonical)
        self.assertEqual(StateRepository(self.w._data_file).load()['settings'].get('keyboard'),
                         self.w.settings.get('keyboard'))

    def test_capture_retires_session_cue_before_consuming_its_old_key_release(self):
        self.assert_hold_retired(Qt.Key_C)

    def test_capture_retires_populated_hot_cue_before_consuming_its_old_key_release(self):
        self.assertIsNotNone(self.pb.cue_panel._cues['hot'][0])
        self.assert_hold_retired(Qt.Key_1)

    def test_shared_session_bindings_release_once_before_cancel_without_changing_the_map(self):
        page=self.w._keyboard_page
        page._change(lambda:page.keymap.assign('transport.cue','V'))
        before=self.w._data_file.read_bytes()
        self.key(Qt.Key_C);self.key(Qt.Key_V)
        self.assertEqual(len(self.w._keyboard_router.held),2)
        with mock.patch.object(self.pb,'_cue_release',wraps=self.pb._cue_release) as release:
            self.capture(lambda dialog:dialog.reject())
        release.assert_called_once();self.assertFalse(self.w._keyboard_router.held)
        self.assertEqual(self.deck.state,PlaybackState.PAUSED)
        self.assertEqual(self.w._data_file.read_bytes(),before)

    def test_capture_excludes_transport_modifiers_and_repeat_without_saving_on_cancel(self):
        before=self.w._data_file.read_bytes()
        def during(dialog):
            self.key(Qt.Key_Shift,modifiers=Qt.ShiftModifier,target=dialog)
            self.assertEqual(dialog.binding,'')
            self.key(Qt.Key_Space,repeat=True,target=dialog)
            self.assertEqual(dialog.binding,'')
            self.key(Qt.Key_V,target=dialog)
            self.assertEqual(dialog.binding,'V')
            self.key(Qt.Key_Space,repeat=True,target=dialog)
            self.assertEqual(dialog.binding,'V')
            self.assertTrue(self.key(Qt.Key_Space,QEvent.ShortcutOverride,target=dialog).isAccepted())
            self.key(Qt.Key_Space,QEvent.KeyRelease,target=dialog)
            self.assertEqual(self.deck.state,PlaybackState.PAUSED)
            self.assertEqual(self.deck.seeks,[])
            self.assertFalse(self.w._keyboard_router.held)
            dialog.reject()
        self.capture(during)
        self.assertEqual(self.w._data_file.read_bytes(),before)

    def test_refused_keymap_save_keeps_editor_runtime_and_canonical_map_without_restoring_holds(self):
        self.key(Qt.Key_C);self.assertTrue(self.w._keyboard_router.held)
        runtime=deepcopy(self.w._keyboard_router.keymap.dump())
        editor=deepcopy(self.w._keyboard_page.keymap.dump());canonical=self.w._data_file.read_bytes()
        def during(dialog):
            self.assertFalse(self.w._keyboard_router.held)
            self.assertEqual(self.deck.state,PlaybackState.PAUSED)
            self.key(Qt.Key_V,target=dialog);self.assertTrue(dialog.save.isEnabled())
            dialog.save.click()
        with mock.patch.object(self.w._state_repository,'save',side_effect=OSError('generated keyboard storage refusal')) as save:
            self.capture(during)
        save.assert_called_once()
        self.assertEqual(self.w._keyboard_router.keymap.dump(),runtime)
        self.assertEqual(self.w._keyboard_page.keymap.dump(),editor)
        self.assertIn('not saved',self.w._keyboard_page.message.text())
        self.assertEqual(self.w._data_file.read_bytes(),canonical)
        self.assertFalse(self.w._keyboard_router.held);self.assertFalse(self.pb._cue_preview_active)

    def test_ordinary_modal_still_delivers_release_to_existing_router_owner(self):
        self.key(Qt.Key_C);self.assertTrue(self.w._keyboard_router.held)
        dialog=QDialog(self.w);self.addCleanup(dialog.deleteLater);errors=[]
        def during():
            try:
                self.assertIs(QApplication.activeModalWidget(),dialog)
                self.key(Qt.Key_C,QEvent.KeyRelease,target=dialog)
                self.assertFalse(self.w._keyboard_router.held)
                self.assertEqual(self.deck.state,PlaybackState.PAUSED)
            except BaseException as exc:errors.append(exc)
            finally:dialog.reject()
        QTimer.singleShot(0,dialog,during);dialog.exec()
        if errors:raise errors[0]



if __name__=='__main__':unittest.main()

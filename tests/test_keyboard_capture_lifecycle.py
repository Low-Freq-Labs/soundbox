"""Real application filter ordering at keyboard capture; silent test playback."""
from copy import deepcopy
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QPoint, QTimer, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPlainTextEdit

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
        pb._update_transport()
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

    def populate_hot_cues(self):
        track = self.w.lib.tracks_by_id['1']
        track.source_cue_revision = 'a' * 64
        track.source_cues = [dict(kind='hot', slot=0, position_ms=500),
                             dict(kind='hot', slot=1, position_ms=1600)]
        self.pb.refresh_live_cues(track.track_id, track.path, track.source_cues)

    def test_alternating_hot_taps_and_overlap_preserve_playback(self):
        panel = self.pb.cue_panel
        self.populate_hot_cues()
        QTest.keyClick(self.w.table, Qt.Key_Space)
        self.assertEqual(self.deck.state, PlaybackState.PLAYING)
        self.deck.seeks.clear()
        expected = []
        for slot, key in [(0, Qt.Key_1), (1, Qt.Key_2)] * 4:
            self.key(key)
            expected.append((500, 1600)[slot])
            self.assertTrue(panel.hot_slots[slot].isDown())
            self.assertEqual(self.deck.seeks, expected)
            self.key(key, QEvent.KeyRelease)
            self.assertFalse(panel.hot_slots[slot].isDown())
            self.assertEqual(self.deck.state, PlaybackState.PLAYING)
            self.assertEqual(self.deck.seeks, expected)
        self.key(Qt.Key_2)
        self.key(Qt.Key_1)
        self.key(Qt.Key_2, QEvent.KeyRelease)
        self.assertTrue(panel.hot_slots[0].isDown())
        self.assertFalse(panel.hot_slots[1].isDown())
        self.assertEqual(self.deck.state, PlaybackState.PLAYING)
        self.key(Qt.Key_1, QEvent.KeyRelease)
        self.assertEqual(self.deck.seeks, expected + [1600, 500])
        self.assertEqual(self.deck.state, PlaybackState.PLAYING)
        self.assertFalse(self.w._keyboard_router.held)
        self.assertFalse(panel._pressed_controls)

    def test_search_and_reactivation_keep_late_release_off_new_preview(self):
        panel = self.pb.cue_panel
        self.populate_hot_cues()
        self.key(Qt.Key_1)
        QTest.mouseClick(self.w.search, Qt.LeftButton)
        QTest.keyClicks(self.w.search, '2 c')
        self.assertEqual(self.w.search.text(), '2 c')
        self.assertEqual(self.deck.seeks, [500])
        self.assertTrue(panel.hot_slots[0].isDown())
        self.app.sendEvent(self.app, QEvent(QEvent.ApplicationDeactivate))
        self.assertFalse(panel.hot_slots[0].isDown())
        self.assertEqual(self.deck.state, PlaybackState.PAUSED)
        self.app.sendEvent(self.app, QEvent(QEvent.ApplicationActivate))
        self.w.table.setFocus()
        self.app.processEvents()
        self.assertIs(QApplication.focusWidget(), self.w.table)
        self.key(Qt.Key_2)
        self.key(Qt.Key_1, QEvent.KeyRelease)
        self.assertEqual(self.deck.seeks, [500, 500, 1600])
        self.assertTrue(panel.hot_slots[1].isDown())
        self.assertEqual(self.deck.state, PlaybackState.PLAYING)
        self.key(Qt.Key_2, QEvent.KeyRelease)
        self.assertEqual(self.deck.seeks, [500, 500, 1600, 1600])
        self.assertEqual(self.deck.state, PlaybackState.PAUSED)
        self.assertFalse(panel.hot_slots[1].isDown())
        self.assertFalse(self.w._keyboard_router.held)

    def test_overlapping_page_holds_keep_newest_preview_and_space_latch(self):
        from desktop.keyboard import Keymap

        panel = self.pb.cue_panel
        panel.set_cues([dict(kind='hot', slot=0, position_ms=500),
                        dict(kind='memory', slot=1, position_ms=1600)])
        mapping = Keymap(self.w._keyboard_router.keymap.dump())
        mapping.assign('cues.slot.0', 'V', replace='1')
        self.assertTrue(self.w._save_keyboard(mapping.dump()))
        buttons = {Qt.Key_V: panel.hot_slots[0], Qt.Key_2: panel.memory_slots[1]}
        for first in buttons:
            for latch in (False, True):
                with self.subTest(release_first=first, latch=latch):
                    QTest.keyClick(self.w.table, Qt.Key_9)
                    self.deck.seeks.clear()
                    self.key(Qt.Key_V)
                    self.assertTrue(buttons[Qt.Key_V].isDown())
                    self.assertEqual(self.deck.seeks, [500])
                    QTest.keyClick(self.w.table, Qt.Key_0)
                    self.key(Qt.Key_2)
                    self.key(Qt.Key_2, QEvent.KeyRelease, repeat=True)
                    self.key(Qt.Key_2, repeat=True)
                    self.assertEqual(self.deck.seeks, [500, 1600])
                    self.assertEqual(panel._pressed_controls, {('hot', 0), ('memory', 1)})
                    self.assertTrue(buttons[Qt.Key_2].isDown())
                    if latch:
                        QTest.keyClick(self.w.table, Qt.Key_Space)
                    other = Qt.Key_V if first == Qt.Key_2 else Qt.Key_2
                    self.key(first, QEvent.KeyRelease)
                    self.assertFalse(buttons[first].isDown())
                    self.assertTrue(buttons[other].isDown())
                    self.assertEqual(self.pb._cue_preview_active, other == Qt.Key_2)
                    expected = PlaybackState.PLAYING if latch or other == Qt.Key_2 else PlaybackState.PAUSED
                    self.assertEqual(self.deck.state, expected)
                    self.key(other, QEvent.KeyRelease)
                    self.assertFalse(self.w._keyboard_router.held)
                    self.assertFalse(panel._pressed_controls)
                    self.assertFalse(buttons[other].isDown())
                    self.assertFalse(self.pb._cue_preview_active)
                    self.assertEqual(self.deck.seeks, [500, 1600] if latch else [500, 1600, 1600])
                    self.assertEqual(self.deck.state, PlaybackState.PLAYING if latch else PlaybackState.PAUSED)
                    if latch:
                        QTest.keyClick(self.w.table, Qt.Key_Space)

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

    def test_pointer_and_keyboard_share_one_preview_until_the_last_release(self):
        panel = self.pb.cue_panel
        panel.set_cues([dict(kind='hot', slot=0, position_ms=500),
                        dict(kind='memory', slot=0, position_ms=1000)])
        for kind, key, button in (('session', Qt.Key_C, self.pb.cue_btn),
                                  ('hot', Qt.Key_1, panel.hot_slots[0]),
                                  ('memory', Qt.Key_1, panel.memory_slots[0])):
            for first in ('mouse', 'key'):
                for last in ('mouse', 'key'):
                    with self.subTest(kind=kind, first=first, last=last):
                        panel.pages.setCurrentIndex(int(kind == 'memory'))
                        self.pb._set_session_cue(500)
                        if first == 'key':
                            self.key(key)
                        else:
                            QTest.mousePress(button, Qt.LeftButton)
                        self.assertTrue(self.pb._cue_preview_active)
                        seeks = list(self.deck.seeks)
                        if first == 'key':
                            QTest.mousePress(button, Qt.LeftButton)
                        else:
                            self.key(key)
                        self.assertEqual(self.deck.seeks, seeks)
                        panel.toggle_page()
                        if last == 'mouse':
                            self.key(key, QEvent.KeyRelease, modifiers=Qt.ShiftModifier)
                        else:
                            QTest.mouseRelease(button, Qt.LeftButton)
                        self.assertEqual(self.deck.state, PlaybackState.PLAYING)
                        self.assertTrue(self.pb._cue_preview_active)
                        if last == 'mouse':
                            QTest.mouseRelease(button, Qt.LeftButton, pos=QPoint(-3, -4))
                        else:
                            self.key(key, QEvent.KeyRelease)
                        self.assertEqual(self.deck.state, PlaybackState.PAUSED)
                        self.assertFalse(self.pb._cue_preview_active)
                        self.assertFalse(panel._pressed_controls)
                        self.assertFalse(button.isDown())

    def test_remap_releases_keyboard_owner_without_retiring_pointer_or_play_latch(self):
        from desktop.keyboard import Keymap
        button = self.pb.cue_panel.hot_slots[0]
        QTest.mousePress(button, Qt.LeftButton)
        self.key(Qt.Key_1)
        mapping = Keymap(self.w._keyboard_router.keymap.dump())
        mapping.assign('cues.slot.0', 'V', replace='1')
        self.assertTrue(self.w._save_keyboard(mapping.dump()))
        self.assertFalse(self.w._keyboard_router.held)
        self.assertTrue(self.pb._cue_preview_active)
        self.key(Qt.Key_1, QEvent.KeyRelease)
        self.key(Qt.Key_V)
        self.key(Qt.Key_Space)
        self.app.sendEvent(self.app, QEvent(QEvent.ApplicationDeactivate))
        self.key(Qt.Key_V, QEvent.KeyRelease)
        QTest.mouseRelease(button, Qt.LeftButton)
        self.assertFalse(self.pb._cue_preview_active)
        self.assertFalse(self.pb.cue_panel._pressed_controls)
        self.assertEqual(self.deck.state, PlaybackState.PLAYING)

    def test_overlapping_session_relocation_does_not_turn_into_audition(self):
        self.pb._arm_session_cue_relocation()
        self.key(Qt.Key_C)
        target = self.pb._cue_ms
        QTest.mousePress(self.pb.cue_btn, Qt.LeftButton)
        self.assertEqual(self.deck.state, PlaybackState.PAUSED)
        self.assertFalse(self.pb._cue_preview_active)
        self.key(Qt.Key_C, QEvent.KeyRelease)
        QTest.mouseRelease(self.pb.cue_btn, Qt.LeftButton)
        self.assertEqual(self.pb._cue_ms, target)
        self.assertFalse(self.pb._session_cue_held)
        self.key(Qt.Key_C)
        self.assertEqual(self.deck.state, PlaybackState.PLAYING)
        self.key(Qt.Key_C, QEvent.KeyRelease)
        self.assertEqual(self.deck.state, PlaybackState.PAUSED)

    def test_pointer_session_cue_retires_on_application_deactivation_and_late_release_is_inert(self):
        pb=self.pb
        QTest.mousePress(pb.cue_btn,Qt.LeftButton)
        self.assertTrue(pb._session_cue_held)
        self.assertTrue(pb._cue_preview_active)
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)
        self.app.sendEvent(self.app,QEvent(QEvent.ApplicationDeactivate))
        self.assertFalse(pb._session_cue_held)
        self.assertFalse(pb._cue_preview_active)
        self.assertFalse(pb.cue_btn.isDown())
        self.assertEqual(self.deck.state,PlaybackState.PAUSED)
        self.assertEqual(self.deck.seeks[-1],500)
        self.key(Qt.Key_Space)
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)
        QTest.mouseRelease(pb.cue_btn,Qt.LeftButton)
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)

    def test_pointer_hot_and_memory_preview_retire_original_page_owner_on_deactivation(self):
        pb=self.pb;panel=pb.cue_panel
        panel.set_cues([dict(kind='hot',slot=0,position_ms=500),
                        dict(kind='memory',slot=0,position_ms=1000)])
        for page,kind,target in ((0,'hot',500),(1,'memory',1000)):
            with self.subTest(kind=kind):
                panel.pages.setCurrentIndex(page);self.app.processEvents()
                button=(panel.hot_slots if kind=='hot' else panel.memory_slots)[0]
                QTest.mousePress(button,Qt.LeftButton)
                self.assertIn((kind,0),panel._pressed_controls)
                self.assertTrue(pb._cue_preview_active)
                panel.pages.setCurrentIndex(1-page)
                self.app.sendEvent(self.app,QEvent(QEvent.ApplicationDeactivate))
                self.assertFalse(panel._pressed_controls)
                self.assertFalse(button.isDown())
                self.assertFalse(pb._cue_preview_active)
                self.assertEqual(self.deck.state,PlaybackState.PAUSED)
                self.assertEqual(self.deck.seeks[-1],target)
                QTest.mouseRelease(button,Qt.LeftButton)

    def test_deactivation_retires_pointer_cue_hold_without_stopping_play_latched_transport(self):
        pb=self.pb
        QTest.mousePress(pb.cue_btn,Qt.LeftButton)
        self.key(Qt.Key_Space)
        self.assertTrue(pb._cue_preview_latched)
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)
        self.app.sendEvent(self.app,QEvent(QEvent.ApplicationDeactivate))
        self.assertFalse(pb._session_cue_held)
        self.assertFalse(pb._cue_preview_active)
        self.assertFalse(pb.cue_btn.isDown())
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)
        QTest.mouseRelease(pb.cue_btn,Qt.LeftButton)
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)

    def test_deactivation_retires_pointer_hot_control_but_preserves_ordinary_playback(self):
        pb=self.pb;panel=pb.cue_panel
        self.key(Qt.Key_Space)
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)
        QTest.mousePress(panel.hot_slots[0],Qt.LeftButton)
        self.assertTrue(pb._cue_preview_latched)
        self.app.sendEvent(self.app,QEvent(QEvent.ApplicationDeactivate))
        self.assertFalse(panel._pressed_controls)
        self.assertFalse(panel.hot_slots[0].isDown())
        self.assertFalse(pb._cue_preview_active)
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)
        QTest.mouseRelease(panel.hot_slots[0],Qt.LeftButton)
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)

    def test_pointer_beat_jump_deactivation_stops_repeat_and_retires_button_holds(self):
        pb=self.pb;pb._bpm=120;pb.set_jump_mode('4 BEATS')
        for button in (pb.beat_back_btn,pb.beat_forward_btn):
            with self.subTest(button=button.text()):
                pb._pos=10000
                QTest.mousePress(button,Qt.LeftButton)
                self.assertTrue(pb._jump_holds)
                self.app.sendEvent(self.app,QEvent(QEvent.ApplicationDeactivate))
                self.assertFalse(pb._jump_holds)
                self.assertFalse(button.isDown())
                seeks=tuple(self.deck.seeks)
                QTest.qWait(350)
                self.assertEqual(tuple(self.deck.seeks),seeks)
                QTest.mouseRelease(button,Qt.LeftButton)

    def test_every_settings_tab_keeps_loaded_deck_controls_and_browser_stationary(self):
        w=self.w;pb=self.pb
        mapping=w._keyboard_router.keymap
        mapping.assign('transport.back','Left');mapping.assign('transport.forward','Right')
        pb._bpm=120;pb.set_jump_mode('4 BEATS')
        pb.cue_panel.set_cues([dict(kind='hot',slot=0,position_ms=500),
                               dict(kind='memory',slot=0,position_ms=1000)])
        w._open_settings();self.app.processEvents()
        row=w.table.currentIndex()
        for tab in range(w._settings_tabs.count()):
            with self.subTest(tab=w._settings_tabs.tabText(tab)):
                QTest.mouseClick(w._settings_tabs,Qt.LeftButton,
                                 pos=w._settings_tabs.tabRect(tab).center())
                self.app.processEvents()
                target=QApplication.focusWidget()
                self.assertIsNotNone(target)
                self.assertIsNot(target,w._keyboard_page.search)
                QTest.keyClick(target,Qt.Key_Space)
                self.assertEqual(self.deck.state,PlaybackState.PLAYING)
                QTest.keyClick(target,Qt.Key_Space)
                self.assertEqual(self.deck.state,PlaybackState.PAUSED)
                for page_key in (Qt.Key_9,Qt.Key_0):
                    QTest.keyClick(target,page_key)
                    QTest.keyPress(target,Qt.Key_1)
                    self.assertTrue(w._keyboard_router.held)
                    self.assertEqual(self.deck.state,PlaybackState.PLAYING)
                    QTest.keyRelease(target,Qt.Key_1)
                    self.assertFalse(w._keyboard_router.held)
                    self.assertEqual(self.deck.state,PlaybackState.PAUSED)
                QTest.keyPress(target,Qt.Key_C)
                self.assertTrue(pb._session_cue_held)
                QTest.keyRelease(target,Qt.Key_C)
                self.assertFalse(pb._session_cue_held)
                for key,direction in ((Qt.Key_Right,1),(Qt.Key_Left,-1)):
                    start=pb._pos
                    QTest.keyClick(target,key)
                    self.assertEqual(self.deck.seeks[-1],max(0,start+direction*2000))
                    self.assertFalse(w._keyboard_router.held)
                QTest.keyClick(target,Qt.Key_Down)
                QTest.keyClick(target,Qt.Key_Up)
                self.assertEqual(w.table.currentIndex(),row)

    def test_keyboard_search_requires_click_and_typing_does_not_play(self):
        w=self.w;w._open_settings()
        tab=next(i for i in range(w._settings_tabs.count()) if w._settings_tabs.tabText(i)=='Keyboard')
        w._settings_tabs.setCurrentIndex(tab);self.app.processEvents()
        search=w._keyboard_page.search
        self.assertEqual(search.focusPolicy(),Qt.ClickFocus)
        self.assertIsNot(QApplication.focusWidget(),search)
        QTest.mouseClick(search,Qt.LeftButton);self.app.processEvents()
        self.assertIs(QApplication.focusWidget(),search)
        QTest.keyClicks(search,'space c 1')
        self.assertEqual(search.text(),'space c 1')
        self.assertEqual(self.deck.state,PlaybackState.PAUSED)
        self.assertFalse(w._keyboard_router.held)
        w._settings_tabs.setCurrentIndex(0);w._settings_tabs.setCurrentIndex(tab)
        self.app.processEvents()
        self.assertIsNot(QApplication.focusWidget(),search)
        QTest.keyClick(QApplication.focusWidget(),Qt.Key_Space)
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)

    def test_multiline_editor_keeps_typing_and_arrow_navigation(self):
        editor=QPlainTextEdit(self.w);self.addCleanup(editor.deleteLater)
        editor.show();editor.setFocus();self.app.processEvents()
        self.assertFalse(self.w._space_should_play(editor.viewport()))
        row=self.w.table.currentIndex()
        QTest.keyClicks(editor,'c 1');QTest.keyClick(editor,Qt.Key_Down)
        self.assertEqual(editor.toPlainText(),'c 1')
        self.assertEqual(self.w.table.currentIndex(),row)
        self.assertEqual(self.deck.state,PlaybackState.PAUSED)

    def test_receiving_editor_keeps_player_keys_when_focus_owner_is_the_browser(self):
        editor=QLineEdit(self.w);self.addCleanup(editor.deleteLater)
        editor.show()
        self.w.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(self.w, 2000))
        self.w.table.setFocus()
        self.app.processEvents()
        self.assertIs(QApplication.focusWidget(),self.w.table)
        QTest.keyClicks(editor,'Before Eject c 1')
        self.assertEqual(editor.text(),'Before Eject c 1')
        self.assertEqual(self.deck.state,PlaybackState.PAUSED)
        self.assertFalse(self.w._keyboard_router.held)

    def test_capture_cancel_and_save_immediately_restore_settings_controls(self):
        w=self.w;w._open_settings();self.app.processEvents()
        w._settings_tabs.setCurrentIndex(next(i for i in range(w._settings_tabs.count())
            if w._settings_tabs.tabText(i)=='Keyboard'))
        self.app.processEvents()
        for save in (False,True):
            with self.subTest(save=save):
                def during(dialog):
                    self.key(Qt.Key_V,target=dialog)
                    self.assertEqual(self.deck.state,PlaybackState.PAUSED)
                    if save:dialog.save.click()
                    else:dialog.reject()
                self.capture(during)
                w.activateWindow()
                self.app.processEvents()
                target=QApplication.focusWidget()
                self.assertIsNotNone(target)
                self.assertIs(target.window(),w)
                self.assertIsNone(QApplication.activeModalWidget())
                self.assertTrue(w._space_should_play(target),target.metaObject().className())
                self.assertEqual(self.pb.current_track(),'1')
                self.assertTrue(self.pb._waveform_ready)
                self.assertFalse(self.pb._pending_autoplay)
                QTest.keyClick(target,Qt.Key_V if save else Qt.Key_Space)
                self.assertEqual(self.deck.state,PlaybackState.PLAYING)
                QTest.keyClick(target,Qt.Key_V if save else Qt.Key_Space)
                self.assertEqual(self.deck.state,PlaybackState.PAUSED)

    def test_browser_arrows_survive_control_clicks_sidebar_focus_and_reactivation(self):
        w=self.w
        for name in ('play_btn','tree','sb_tree','device_tree','window'):
            control=(w.player_bar.play_btn if name=='play_btn' else w if name=='window' else getattr(w,name))
            with self.subTest(control=name):
                w.table.setCurrentIndex(w.model.index(0,0))
                control.setFocus();self.app.processEvents()
                self.app.sendEvent(self.app,QEvent(QEvent.ApplicationDeactivate))
                self.app.sendEvent(self.app,QEvent(QEvent.ApplicationActivate))
                QTest.keyClick(control,Qt.Key_Down)
                self.assertEqual(w.table.currentIndex().row(),1)
                QTest.keyClick(w.table,Qt.Key_Up)
                self.assertEqual(w.table.currentIndex().row(),0)

    def test_background_click_leaves_search_and_restores_browser_arrows(self):
        from PySide6.QtWidgets import QLabel
        w=self.w;label=QLabel('Background',w);self.addCleanup(label.deleteLater)
        label.show();w.search.setFocus();self.app.processEvents()
        self.assertIs(QApplication.focusWidget(),w.search)
        w.table.setCurrentIndex(w.model.index(0,0))
        QTest.mouseClick(label,Qt.LeftButton)
        self.assertIs(QApplication.focusWidget(),w.table)
        QTest.keyClick(w.table,Qt.Key_Down)
        self.assertEqual(w.table.currentIndex().row(),1)

    def test_sidebar_arrows_follow_visible_artists_instead_of_hidden_table(self):
        w=self.w;w._show_artists();self.app.processEvents()
        group=w.artists_view.topLevelItem(0);group.setExpanded(True)
        self.assertGreaterEqual(group.childCount(),2)
        w.artists_view.setCurrentItem(group.child(0))
        table_row=w.table.currentIndex()
        w.sb_tree.setFocus();self.app.processEvents()
        QTest.keyClick(w.sb_tree,Qt.Key_Down)
        self.assertIs(w.artists_view.currentItem(),group.child(1))
        self.assertEqual(w.table.currentIndex(),table_row)

    def test_browser_shift_selection_and_repeat_keep_the_same_sidebar_view(self):
        w=self.w;w.table.setCurrentIndex(w.model.index(0,0))
        sidebar=w.sb_tree.currentItem();w.sb_tree.setFocus();self.app.processEvents()
        QTest.keyPress(w.sb_tree,Qt.Key_Down,Qt.ShiftModifier)
        self.assertEqual(w.table.currentIndex().row(),1)
        self.key(Qt.Key_Down,modifiers=Qt.ShiftModifier,repeat=True,target=w.table)
        self.assertEqual(w.table.currentIndex().row(),2)
        QTest.keyRelease(w.table,Qt.Key_Down,Qt.ShiftModifier)
        self.assertEqual(len(w.table.selectionModel().selectedRows()),3)
        self.assertIs(w.sb_tree.currentItem(),sidebar)

    def test_custom_player_arrow_in_settings_does_not_move_hidden_browser(self):
        w=self.w;w._keyboard_router.keymap.assign('transport.play','Up',move=True)
        w._open_settings();self.app.processEvents();row=w.table.currentIndex()
        QTest.keyClick(w._settings_tabs,Qt.Key_Up)
        self.assertEqual(self.deck.state,PlaybackState.PLAYING)
        self.assertEqual(w.table.currentIndex(),row)

    def test_clicked_sidebar_routes_native_cocoa_arrows_to_songs(self):
        w=self.w;tree=w.sb_tree
        item=tree.currentItem();self.assertIsNotNone(item)
        tree.scrollToItem(item);self.app.processEvents()
        point=tree.visualItemRect(item).center()
        QTest.mouseClick(tree.viewport(),Qt.LeftButton,pos=point)
        w.table.setCurrentIndex(w.model.index(0,0))
        self.assertIs(QApplication.focusWidget(),tree)
        QTest.keyClick(w.windowHandle(),Qt.Key_Down,Qt.KeypadModifier)
        self.assertIs(tree.currentItem(),item)
        self.assertEqual(w.table.currentIndex().row(),1)
        QTest.keyClick(w.windowHandle(),Qt.Key_Up,Qt.KeypadModifier)
        self.assertEqual(w.table.currentIndex().row(),0)

    def test_custom_song_navigation_works_from_main_controls_and_never_in_settings(self):
        w=self.w;mapping=w._keyboard_router.keymap
        mapping.assign('browser.up','W',replace='Up');mapping.assign('browser.down','S',replace='Down')
        self.assertTrue(w._save_keyboard(mapping.dump()))
        for name in ('tree','sb_tree','device_tree','play_btn'):
            control=w.player_bar.play_btn if name=='play_btn' else getattr(w,name)
            with self.subTest(control=name):
                w.table.setCurrentIndex(w.model.index(0,0))
                control.setFocus();self.app.processEvents()
                QTest.keyClick(control,Qt.Key_S)
                self.assertEqual(w.table.currentIndex().row(),1)
                QTest.keyClick(w.table,Qt.Key_W)
                self.assertEqual(w.table.currentIndex().row(),0)
                QTest.keyClick(w.table,Qt.Key_Down,Qt.KeypadModifier)
                self.assertEqual(w.table.currentIndex().row(),0)
        w._open_settings();self.app.processEvents();row=w.table.currentIndex()
        QTest.keyClick(w._settings_tabs,Qt.Key_S)
        self.assertEqual(w.table.currentIndex(),row)

    def test_escape_closes_every_settings_tab_including_focused_keyboard_search(self):
        w=self.w
        for tab in range(w._settings_tabs.count()):
            with self.subTest(tab=w._settings_tabs.tabText(tab)):
                w._open_settings();w._settings_tabs.setCurrentIndex(tab);self.app.processEvents()
                target=QApplication.focusWidget()
                if w._settings_tabs.tabText(tab)=='Keyboard':
                    target=w._keyboard_page.search;QTest.mouseClick(target,Qt.LeftButton)
                QTest.keyClick(target,Qt.Key_Escape)
                self.assertEqual(w.body_stack.currentIndex(),0)
                self.assertIs(QApplication.focusWidget(),w.table)

    def test_escape_cancels_shortcut_recording_without_closing_settings(self):
        w=self.w;w._open_settings();self.app.processEvents()
        self.capture(lambda dialog:self.key(Qt.Key_Escape,target=dialog))
        self.assertEqual(w.body_stack.currentIndex(),1)

    def test_navigation_key_release_retires_cue_owner_after_modifier_is_released_first(self):
        w=self.w
        for binding,modifiers in (('Shift+Up',Qt.ShiftModifier),
                                  ('Shift+Num+Up',Qt.ShiftModifier|Qt.KeypadModifier)):
            with self.subTest(binding=binding):
                w._keyboard_router.keymap.assign('transport.cue',binding)
                w.table.setCurrentIndex(w.model.index(1,0))
                w.table.setFocus();self.app.processEvents();row=w.table.currentIndex()
                self.key(Qt.Key_Up,modifiers=modifiers)
                self.assertTrue(w._keyboard_router.held)
                self.assertTrue(self.pb._cue_preview_active)
                self.assertEqual(self.deck.state,PlaybackState.PLAYING)
                self.key(Qt.Key_Shift,QEvent.KeyRelease,modifiers=modifiers & ~Qt.ShiftModifier)
                self.key(Qt.Key_Up,modifiers=modifiers & ~Qt.ShiftModifier,repeat=True)
                self.assertEqual(w.table.currentIndex(),row)
                self.assertTrue(self.pb._cue_preview_active)
                self.key(Qt.Key_Up,QEvent.KeyRelease,modifiers=modifiers & ~Qt.ShiftModifier)
                self.assertFalse(w._keyboard_router.held)
                self.assertFalse(self.pb._cue_preview_active)
                self.assertEqual(self.deck.state,PlaybackState.PAUSED)
                self.assertEqual(w.table.currentIndex(),row)



if __name__=='__main__':unittest.main()

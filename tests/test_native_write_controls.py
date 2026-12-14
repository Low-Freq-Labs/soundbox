"""Cocoa controls remain independent through every held tag-save boundary."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import math
import struct
import tempfile
import threading
import unittest
import wave
from unittest import mock

from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtTest import QTest
from desktop.native_deck import NativeDeckBackend, NativeGainControl
from desktop.player import SessionCueState
from soundbox import track_analysis
from soundbox.library import LibraryTag
from tests import test_device_navigation_publication as fixture


class NativeWriteControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.DeviceNavigationPublication.setUpClass()
        cls.app = fixture.DeviceNavigationPublication.app

    def wait(self, predicate, seconds=8):
        import time
        deadline=time.monotonic()+seconds
        while not predicate() and time.monotonic()<deadline:
            QTest.qWait(5)
        self.assertTrue(predicate(), 'Native player boundary timed out')

    def test_controls_during_tag_admission(self):self.held_tag('admission')
    def test_controls_during_tag_source_write(self):self.held_tag('source')
    def test_controls_during_tag_readback(self):self.held_tag('readback')
    def test_controls_during_tag_acknowledgement(self):self.held_tag('ack')

    def held_tag(self,phase):
        self.enterContext(mock.patch('desktop.tag_controller.TagEditController._prepare_native_version'))
        case=fixture.DeviceNavigationPublication();case.setUp()
        self.addCleanup(case.doCleanups)
        w=case.window;pb=w.player_bar;tags=w.tag_controller
        for timer in w.findChildren(QTimer):timer.stop()
        self.enterContext(mock.patch.object(w.prep_controller,'schedule'))
        root=Path(self.enterContext(tempfile.TemporaryDirectory(prefix='native-write-controls-')))
        paths=[]
        rate=44100
        frames=b''.join(struct.pack('<hh',int(800*math.sin(i*.2)),int(800*math.sin(i*.3))) for i in range(rate*8))
        for tid in ('1','2','3'):
            path=root/(tid+'.wav')
            with wave.open(str(path),'wb') as out:
                out.setnchannels(2);out.setsampwidth(2);out.setframerate(rate);out.writeframes(frames)
            paths.append(path)
            track=w.lib.tracks_by_id[tid]
            w.lib.tracks_by_id[tid]=replace(track,location_uri=path.as_uri(),
                source_cues=[dict(kind=kind,slot=0,position_ms=1000) for kind in ('hot','memory')],
                source_cue_revision='a'*64,source_tag_ids=[])
            prepared=track_analysis.analyze_soundfile(path)
            self.assertIsNotNone(prepared)
            track_analysis.store(w._track_analysis_dir,tid,path,prepared)
        w.lib.source_tags=[LibraryTag('tag','Genre',source_uuid='tag-uuid')]
        source=deepcopy(w.lib)
        w._apply_loaded_library();w._show_collection()
        tags._requires_authority=False;tags._requires_cue_authority=False;tags._ready=True
        tags.configure(w.lib,True);tags._ready=True
        entered,release=threading.Event(),threading.Event()
        self.addCleanup(release.set)
        def hold():
            entered.set()
            if not release.wait(20):raise RuntimeError('Native control test hold expired')
        real_commit=w._state_repository.commit_patch
        def commit(patch,*args,**kwargs):
            jobs=patch.edits()[0].get(('settings','pending_tag_assignments'))
            if phase=='admission' and jobs or phase=='ack' and jobs==[]:hold()
            return real_commit(patch,*args,**kwargs)
        self.enterContext(mock.patch.object(w._state_repository,'commit_patch',side_effect=commit))
        class Store:
            def apply(self,request):
                if phase=='source':hold()
                for target in request.tracks:
                    track=source.tracks_by_id[target.track_id]
                    source.tracks_by_id[target.track_id]=replace(track,source_tag_ids=['tag'])
        def readback(_path):
            if phase=='readback':hold()
            return deepcopy(source)
        tags._store_factory=lambda _:Store();tags._loader=readback
        pb.player.close()
        pb.player=NativeDeckBackend(pb.wave,pb)
        pb._deck_volume=0.
        pb.audio=NativeGainControl(pb.player,pb);pb.audio.setVolume(0.)
        pb.player.positionChanged.connect(pb._on_backend_pos)
        pb.player.durationChanged.connect(pb._on_dur)
        pb.player.playbackStateChanged.connect(pb._on_state)
        pb.player.endOfMedia.connect(pb._on_end_of_media)
        pb.player.errorOccurred.connect(pb._on_error)
        pb._playback_available=True;pb._native_error=''
        pb.wave.set_native_rendering(True)
        w.resize(1200,900);w.show();self.app.processEvents()
        self.assertTrue(w._load_track(w.lib.tracks_by_id['1']))
        self.wait(lambda:pb._waveform_ready and not pb._pending_autoplay)
        self.assertTrue(tags.request(['1'],'tag',True));self.wait(entered.is_set)
        self.assertTrue(w._load_track(w.lib.tracks_by_id['2']))
        self.wait(lambda:pb.current_track()=='2' and pb._waveform_ready and not pb._pending_autoplay)
        self.assertTrue(tags.busy if phase in ('source','readback') else tags.state_commit_owned)
        for _ in range(3):
            QTest.mouseClick(pb.play_btn,Qt.LeftButton)
            self.wait(pb.is_playing)
            QTest.mouseClick(pb.play_btn,Qt.LeftButton)
            self.wait(lambda:not pb.is_playing() and not pb._pause_pending)
            for kind,button in (('hot',pb.cue_panel.hot_slots[0]),('memory',pb.cue_panel.memory_slots[0])):
                pb.cue_panel.pages.setCurrentIndex(0 if kind=='hot' else 1)
                QTest.mousePress(button,Qt.LeftButton)
                self.wait(pb.is_playing)
                QTest.mouseRelease(button,Qt.LeftButton)
                self.wait(lambda:not pb.is_playing() and not pb._pause_pending)
        w.table.setFocus(Qt.OtherFocusReason)
        w.activateWindow();self.app.processEvents()
        QTest.keyClick(w.table,Qt.Key_Space);self.wait(pb.is_playing)
        QTest.keyClick(w.table,Qt.Key_Space);self.wait(lambda:not pb.is_playing() and not pb._pause_pending)
        pb.cue_panel.hot_tab.click()
        QTest.keyPress(w.table,Qt.Key_1);self.wait(pb.is_playing)
        QTest.keyRelease(w.table,Qt.Key_1);self.wait(lambda:not pb.is_playing() and not pb._pause_pending)
        self.assertTrue(pb.cue_btn.isEnabled())
        self.assertEqual(pb._session_cue_state,SessionCueState.RELOCATION_PENDING)
        QTest.mouseClick(pb.cue_btn,Qt.LeftButton)
        self.assertEqual(pb._session_cue_state,SessionCueState.SET)
        self.assertFalse(pb.is_playing())
        QTest.mousePress(pb.cue_btn,Qt.LeftButton);self.wait(pb.is_playing)
        QTest.mouseRelease(pb.cue_btn,Qt.LeftButton)
        self.wait(lambda:not pb.is_playing() and not pb._pause_pending)
        w.table.setFocus(Qt.OtherFocusReason)
        QTest.keyPress(w.table,Qt.Key_C);self.wait(pb.is_playing)
        QTest.keyRelease(w.table,Qt.Key_C)
        self.wait(lambda:not pb.is_playing() and not pb._pause_pending)
        target=pb.wave._overview_time_at_x(pb.wave.width()//2)
        QTest.mouseClick(pb.wave,Qt.LeftButton,pos=QPoint(pb.wave.width()//2,8))
        self.wait(lambda:abs(pb.player.position()-target)<150)
        self.assertFalse(pb.is_playing())
        for button,expected in ((pb.next_btn,'1'),(pb.previous_btn,'2')):
            self.assertTrue(button.isEnabled())
            QTest.mouseClick(button,Qt.LeftButton)
            self.wait(lambda:pb.current_track()==expected and pb._waveform_ready and not pb._pending_autoplay)
        self.assertTrue(w._edit_cue('hot',1,'add'))
        self.assertTrue(w.prep_controller.admission_pending)
        release.set()
        self.wait(lambda:not tags.busy and not tags.tag_ack_pending and not tags.tag_state_lane.pending)
        self.assertEqual(pb.current_track(),'2')
        QTest.mouseClick(pb.play_btn,Qt.LeftButton);self.wait(pb.is_playing)
        QTest.mouseClick(pb.play_btn,Qt.LeftButton);self.wait(lambda:not pb.is_playing() and not pb._pause_pending)


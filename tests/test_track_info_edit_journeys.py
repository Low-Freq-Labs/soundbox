"""Actual Track Info gestures cross generated SQL and durable native acknowledgement."""
import os
import subprocess
import tempfile
import unittest

from scripts.check_tests import qt_test_python_command


JOURNEY = r'''
from dataclasses import replace
from contextlib import closing
from pathlib import Path
import sys,time,hashlib,wave
from unittest import mock
from PySide6.QtCore import QStandardPaths,Qt,QEventLoop,QTimer
QStandardPaths.setTestModeEnabled(True)
from PySide6.QtWidgets import QApplication,QPushButton
from PySide6.QtTest import QTest
from desktop.app import MainWindow
from desktop.metadata_controller import MetadataController,KEY,ACKS
from soundbox.providers import Providers
from soundbox import rekordbox_db,rekordbox_metadata_field_store as native,rekordbox_cue_store as cues,metadata_cleanup_policy
from soundbox.rekordbox_write import _connect
from tests.support.native_fixture_reader import fixture_readers
from soundbox.state_repository import read_state
from tests.test_metadata_batch import generated_source
root=Path(sys.argv[1]).resolve();mode=sys.argv[2]
schema=generated_source(root/'source',2)
source=root/'source/master.db'
audio=[]
for index in (1,2):
    path=root/f'song-{index}.wav'
    with wave.open(str(path),'wb') as stream:
        stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(44100);stream.writeframes(bytes([index,0])*441)
    audio.append(path)
with closing(_connect(source)) as connection:
    for index,path in enumerate(audio,1):connection.execute('UPDATE djmdContent SET FolderPath=? WHERE ID=?',(str(path),str(index)))
    opening=connection.execute("SELECT Title FROM djmdContent WHERE ID='1'").fetchone()[0]
    assert opening!='Journey title','Fixture must distinguish a stale title write'
    unrelated=connection.execute("SELECT * FROM djmdContent WHERE ID='2'").fetchone()
    connection.execute("UPDATE djmdContent SET Lyricist='Opening lyricist',Commnt='Opening note',ReleaseYear=0,Rating=0,HotCueAutoLoad='',Analysed=0,TrackInfoUpdated='1' WHERE ID='1'")
audio_hashes={str(path):hashlib.sha256(path.read_bytes()).hexdigest() for path in audio}
app=QApplication([])
with (
    fixture_readers(root, source),
    mock.patch('soundbox.mac_process.rekordbox_running', return_value=False),
    mock.patch.object(cues, '_installed_version', return_value=native.APPLICATION_VERSION),
):
    window=MainWindow(providers=Providers('public'),isolated_dir=root/'data')
    cold=None
    try:
        window.metadata_controller.stop()
        window.lib=rekordbox_db.load_live(source,resolve_media_paths=False)
        window.settings=metadata_cleanup_policy.with_choice(window.settings,window.lib,'original')
        window.settings.update(hide_nokey=False,hide_short=False)
        window._rekordbox_source_verified=True
        def factory(library,field):
            # Explicit fixture-only exact-source field grant; real store/CAS/journal/SQL/ACK below.
            if Path(library.source).resolve(strict=True) != source:
                raise AssertionError('Refusing a non-fixture metadata target')
            authority=native.FieldAuthority(str(library.source),library.source_library_id,schema,field,native.profile_for(field),True)
            return native.SourceMetadataFieldStore(authority,root/'data')
        controller=MetadataController(window,field_store_factory=factory,loader=lambda _source:window.native_reader.read_metadata(window.lib))
        window.metadata_controller=controller
        window._apply_loaded_library()
        window.tag_controller.lib=window.lib;window.tag_controller.verified=True
        overlapping=mode in ('playlist-first','metadata-first')
        if overlapping:
            window.custom={'Rotation':['1','2'],'Other':['2']}
        assert window._save_state()
        window.show();app.processEvents()
        dialog=window._make_track_info_dialog(window.lib.tracks_by_id['1'])
        assert dialog is not None
        dialog.prepare_artwork();dialog.show();dialog.tabs.setCurrentIndex(1);app.processEvents()
        title=dialog.controls['title'];title.setFocus();title.selectAll();QTest.keyClicks(title,'Journey title')
        lyricist=dialog.controls['lyricist'];lyricist.setFocus();lyricist.selectAll();QTest.keyClicks(lyricist,'Journey lyricist')
        comments=dialog.controls['comments'];comments.setFocus();comments.selectAll();QTest.keyClicks(comments,'Journey note')
        save=next(button for button in dialog.findChildren(QPushButton) if button.text()=='Save')
        if mode=='source-change':
            expected={'title':'Journey title','lyricist':'Journey lyricist','comments':'Journey note'}
            def check_draft(stage):
                actual={'title':title.text(),'lyricist':lyricist.text(),'comments':comments.toPlainText()}
                changed=[key for key in expected if actual[key]!=expected[key]]
                assert not changed,(stage,changed)

            check_draft('after typing')
            original=window.lib
            window.lib=replace(original,source=root/'other-source.db')
            check_draft('after source change')
            callback=dialog.save_callback
            attempts=[]
            def observe_save(changes):
                draft={key:changes.get(key) for key in expected}
                accepted=callback(changes)
                attempts.append((draft,accepted))
                return accepted

            with mock.patch.object(dialog,'save_callback',observe_save):
                QTest.mouseClick(save,Qt.LeftButton);app.processEvents()
            assert len(attempts)==1,'Expected exactly one Save attempt'
            draft,accepted=attempts[0]
            assert draft==expected,'Save did not receive the complete draft'
            assert accepted is False,'Changed source did not refuse Save'
            assert dialog.isVisible(),'Changed source accepted stale editor'
            check_draft('after refused Save')
            with closing(_connect(source)) as connection:
                row=connection.execute("SELECT Title,Lyricist,Commnt FROM djmdContent WHERE ID='1'").fetchone()
            assert tuple(row)==(opening,'Opening lyricist','Opening note'),'Refusal modified source metadata'
            assert not window.settings.get(KEY) and not window.settings.get(ACKS)
            assert not controller.admission_pending and not controller.pending,'Refusal queued metadata'
            settings=read_state(window._data_file)['settings']
            assert not settings.get(KEY) and not settings.get(ACKS),'Refusal persisted metadata work'
            window.lib=original
            check_draft('after returning to original source')
            dialog.close()
        else:
            # Force the second playlist gesture through recovery while native
            # metadata has its own three field writes and acknowledgements.
            def move_to_end():
                window._remove_from_custom('Rotation',['1'])
                window._on_tracks_dropped('Rotation',['1'])
                assert window._state_committer.local.projected_playlist('Rotation')==('2','1')
            if overlapping:
                commit=window._state_repository.commit_patch
                attempts=[]
                def fail_append(patch,**kwargs):
                    value=patch.edits()[0].get(('custom','Rotation'))
                    if value is not None:
                        attempts.append(value)
                        if len(attempts)==2:
                            raise OSError('Generated append failure')
                    return commit(patch,**kwargs)
                with mock.patch.object(window._state_repository,'commit_patch',side_effect=fail_append):
                    if mode=='playlist-first':move_to_end()
                    QTest.mouseClick(save,Qt.LeftButton)
                    if mode=='metadata-first':move_to_end()
                    window._show_artists()
                    window._show_collection()
                    window._view_key='sb:Rotation'
                    window._show_custom('Rotation')
                    local=window._state_committer.local
                    deadline=time.monotonic()+20
                    while local.error is None and time.monotonic()<deadline:
                        QTest.qWait(5)
                    assert attempts==[['2'],['2','1']],attempts
                    assert 'Generated append failure' in str(local.error),local.error
                    assert read_state(window._data_file)['custom']=={'Rotation':['2'],'Other':['2']}
                    assert local.projected_playlist('Rotation')==('2','1')
                    assert local.retry()
                    # Save-first can leave the native source owner in capture
                    # and SQL while the retry waits for the canonical lane.
                    # Bound that wait separately from the local commit itself.
                    handoff=time.monotonic()+40
                    while (local.pending and not local.active and local.error is None
                            and window.tag_controller.owned):
                        assert time.monotonic()<handoff,('Source never yielded to playlist retry',attempts)
                        QTest.qWait(5)
                    deadline=time.monotonic()+20
                    while local.pending and local.error is None and time.monotonic()<deadline:
                        QTest.qWait(5)
                    assert not local.pending,('Playlist retry stalled',local.error,local.active,attempts)
            else:
                QTest.mouseClick(save,Qt.LeftButton)
            app.processEvents()
            assert not dialog.isVisible(),'Accepted native save left editor open'
            def idle():
                return (not controller.admission_pending and not controller.pending
                    and not window.settings.get(ACKS) and not window.tag_controller.owned
                    and not controller.tasks.pending
                    and (window._state_committer is None or not window._state_committer.pending))
            # Three real source writes each have their own capture, SQL and durable
            # cursor ACK. Cocoa measurements reach cursors 1/2 at 8.6/15.2s and
            # complete at 22.9s; one 20s total budget falsely rejected healthy work.
            # Only monotonically advancing durable field cursors renew this bound.
            # Let Qt dispatch events while the Python metadata worker advances.
            save_wait=QEventLoop()
            deadline=time.monotonic()+20
            last_cursor=-1
            while time.monotonic()<deadline:
                app.processEvents()
                QTimer.singleShot(5,save_wait.quit)
                save_wait.exec()
                cursor=(controller.pending[0]['request']['cursor'] if controller.pending
                    else 3 if not controller.admission_pending else -1)
                assert -1 <= cursor <= 3
                if cursor>last_cursor:
                    last_cursor=cursor;deadline=time.monotonic()+20
                if idle() or any(job.get('error') for job in controller.pending):break
            assert not controller.pending,(controller.pending,window.tag_controller.metadata_update_status)
            assert idle(),'Native source/canonical ACK ownership did not retire'
            assert not controller.admission_error
            with closing(_connect(source)) as connection:
                row=connection.execute("SELECT Title,Lyricist,Commnt FROM djmdContent WHERE ID='1'").fetchone()
            assert row==('Journey title','Journey lyricist','Journey note'),row
            state=read_state(window._data_file)
            if overlapping:
                assert attempts==[['2'],['2','1'],['2','1']],attempts
                assert state['custom']=={'Rotation':['2','1'],'Other':['2']}
                assert window._view_key=='sb:Rotation'
                assert [r['id'] for r in window.model._rows]==['2','1']
            assert not state['settings'].get(KEY) and not state['settings'].get(ACKS)
            old_repository=window._state_repository
            old_library=window.lib
            dialog.close()
            assert window.shutdown() is not False,'Shutdown refused before reopen'
            assert window._shutdown_complete,'Shutdown incomplete before reopen'
            window.close()
            app.processEvents()
            cold=MainWindow(providers=Providers('public'),isolated_dir=root/'data')
            assert cold._state_repository is not old_repository
            assert read_state(cold._data_file)['settings'].get(KEY,[])==[]
            assert read_state(cold._data_file)['settings'].get(ACKS,[])==[]
            cold.lib=rekordbox_db.load_live(source,resolve_media_paths=False)
            assert cold.lib is not old_library
            assert cold.lib.tracks_by_id['1'].source_metadata_raw['Lyricist']=='Journey lyricist'
            assert cold.lib.tracks_by_id['1'].source_metadata_raw['Commnt']=='Journey note'
            cold._rekordbox_source_verified=True
            cold._apply_loaded_library()
            cold.tag_controller.lib=cold.lib;cold.tag_controller.verified=True
            cold.show();app.processEvents()
            if overlapping:
                cold._show_custom('Rotation')
                app.processEvents()
                assert cold.custom==state['custom']
                assert [r['id'] for r in cold.model._rows]==['2','1']
                assert cold.model._rows[1]['title']=='Journey title'
            reopened=cold._make_track_info_dialog(cold.lib.tracks_by_id['1'])
            assert reopened is not None
            reopened.prepare_artwork();reopened.show();app.processEvents()
            assert reopened.controls['title'].text()=='Journey title'
            assert reopened.controls['lyricist'].text()=='Journey lyricist'
            assert reopened.controls['comments'].toPlainText()=='Journey note'
            reopened.close()
        dialog.close()
        with closing(_connect(source)) as connection:
            assert connection.execute("SELECT * FROM djmdContent WHERE ID='2'").fetchone()==unrelated,'Unrelated source row changed'
        assert {str(path):hashlib.sha256(path.read_bytes()).hexdigest() for path in audio}==audio_hashes,'Source audio changed'
    finally:
        if cold is not None:cold.shutdown();cold.close()
        window.shutdown();window.close()
print('JOURNEY OK',mode)
'''


class TrackInfoEditJourneys(unittest.TestCase):
    def journey(self,mode):
        with tempfile.TemporaryDirectory(prefix='soundbox-info-journey-') as area:
            platform=os.environ.get('QT_QPA_PLATFORM','offscreen')
            result=subprocess.run(qt_test_python_command(JOURNEY,area,mode,platform=platform),
                env={**os.environ,'QT_QPA_PLATFORM':platform,'SOUNDBOX_PROFILE':'public'},
                text=True,capture_output=True,timeout=110)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('JOURNEY OK '+mode,result.stdout)

    def test_actual_editor_save_native_ack_and_reopen_keep_all_requested_values(self):
        self.journey('save')

    def test_changed_source_refuses_stale_editor_save_and_preserves_typed_draft(self):
        self.journey('source-change')

    def test_move_then_save_recovers_failed_append_and_preserves_navigation(self):
        self.journey('playlist-first')

    def test_save_then_move_recovers_failed_append_and_preserves_navigation(self):
        self.journey('metadata-first')


class TrackInfoCocoaCursor(unittest.TestCase):
    def test_real_wait_cursor_preserves_hotspot_and_themes_white_pixels(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QCursor, QImage, QPixmap
        from PySide6.QtWidgets import QApplication
        from desktop import track_info

        app = QApplication.instance() or QApplication([])
        self.assertEqual(app.platformName(), 'cocoa')
        native = QCursor(Qt.WaitCursor)
        source = QImage(':/qt-project.org/mac/cursors/images/spincursor.png')
        self.assertFalse(source.isNull())
        cursor = track_info._themed_wait_cursor()
        self.assertEqual(cursor.hotSpot(), native.hotSpot())
        actual = cursor.pixmap().toImage()
        self.assertEqual(actual.size(), source.size())
        white = 0
        for y in range(source.height()):
            for x in range(source.width()):
                color = source.pixelColor(x, y)
                if color.alpha() and color.name() == '#ffffff':
                    accent = QColor(track_info.theme.PURPLE)
                    accent.setAlpha(color.alpha())
                    source.setPixelColor(x, y, accent)
                    white += 1
        self.assertGreater(white, 0)
        self.assertEqual(actual, QPixmap.fromImage(source).toImage())

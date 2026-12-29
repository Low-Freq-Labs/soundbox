"""Quit waits for captured saves without stopping the usable application."""
from copy import deepcopy
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QEventLoop, QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow

from desktop.app import MainWindow
from soundbox.state_repository import read_state
from tests import test_device_navigation_publication as fixture


class _Window(MainWindow):
    def __init__(self):
        QMainWindow.__init__(self)
        self.settings = {}
        self._shutting_down = False
        self._state_maintenance = False
        self._shutdown_waiting = False
        self._analysis_worker = None
        self._import_tasks = SimpleNamespace(pending=0)
        self.tag_controller = SimpleNamespace(busy=False, _busy_kind='', _cue_queue=[])
        self.grid_controller = SimpleNamespace(_queue=[], _active=None)
        self.playlist_controller = SimpleNamespace(closing=False, pump=mock.Mock())
        self._flash_status = mock.Mock()
        self.shutdown = mock.Mock()


class SaveBeforeQuit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = _Window()
        self.addCleanup(self.window.deleteLater)

    def test_status_expiry_cannot_probe_retired_devices_during_shutdown(self):
        window = self.window
        window._set_status_count = mock.Mock()
        window._set_status_text = mock.Mock(return_value=True)
        window._status_generation = 1
        window._status_message = 'USB playlist order saved'
        window.status_label = mock.Mock()
        MainWindow._flash_status(window, window._status_message, seconds=0)
        window._shutting_down = True
        self.app.processEvents()
        window._set_status_text.assert_called_once_with(window._status_message)
        window._shutting_down = False
        MainWindow._flash_status(window, window._status_message, seconds=0)
        self.app.processEvents()
        window._set_status_text.assert_called_with('Ready')

    def test_queued_and_failed_saves_refuse_close_without_stopping_edits(self):
        from pathlib import Path
        from soundbox.library import Library,Track
        from tests.test_source_jobs import jobs
        track=Track('1','One','','file:///synthetic/one.wav',source_native_id='1',
            source_uuid='00000000-0000-4000-8000-000000000001')
        self.window.lib=Library({'1':track},[],Path('/synthetic/master.db'),
            source_kind='rekordbox-db',source_library_id='library')
        scoped=jobs(self.window.lib)
        for key in ('shared_import_jobs', 'analysis_jobs', 'native_analysis_jobs',
                    'media_conversion_jobs', 'pending_prep_edits', 'rekordbox_playlist_edits'):
            for error in ('', 'Exact source bytes changed'):
                with self.subTest(queue=key, error=error):
                    queue=deepcopy(scoped[key]) if key in scoped else [dict(error='')]
                    queue[0]['error']=error
                    if key=='analysis_jobs' and error:queue[0]['state']='failed'
                    self.window.settings = {key: queue}
                    before = deepcopy(self.window.settings)
                    event = QCloseEvent()
                    self.window.closeEvent(event)
                    self.assertFalse(event.isAccepted())
                    self.assertEqual(self.window.settings, before)
                    self.assertFalse(self.window._shutting_down)
                    self.assertFalse(self.window.playlist_controller.closing)
                    self.window.shutdown.assert_not_called()
                    status = self.window._flash_status.call_args.args[0]
                    self.assertIn(error or 'Finishing saves', status)

    def test_cmd_q_uses_the_same_gate_before_application_teardown(self):
        self.window.settings = {'pending_prep_edits': [dict(error='')]}
        event = QEvent(QEvent.Quit)
        self.assertTrue(self.window.eventFilter(self.app, event))
        self.assertFalse(event.isAccepted())
        self.window.shutdown.assert_not_called()
        self.assertFalse(self.window._shutting_down)

    def test_cmd_q_and_close_keep_active_backup_restore_ownership(self):
        self.window._state_maintenance=True
        event=QEvent(QEvent.Quit)
        self.assertTrue(self.window.eventFilter(self.app,event))
        close=QCloseEvent();self.window.closeEvent(close)
        self.assertFalse(close.isAccepted());self.window.shutdown.assert_not_called()

    def test_active_analysis_import_and_source_writes_defer_quit(self):
        mutations = (
            lambda: setattr(self.window, '_analysis_worker', object()),
            lambda: setattr(self.window._import_tasks, 'pending', 1),
            lambda: self.window.tag_controller._cue_queue.append(object()),
            lambda: self.window.grid_controller._queue.append(object()),
            lambda: setattr(self.window.grid_controller, '_active', object()),
            lambda: self.window.tag_controller.__dict__.update(busy=True, _busy_kind='registration'),
        )
        for mutate in mutations:
            with self.subTest(source=mutate):
                self.window._analysis_worker = None
                self.window._import_tasks.pending = 0
                self.window.tag_controller = SimpleNamespace(busy=False, _busy_kind='', _cue_queue=[])
                self.window.grid_controller = SimpleNamespace(_queue=[], _active=None)
                mutate()
                self.assertTrue(self.window._defer_quit_for_saves())
                self.window.shutdown.assert_not_called()

    def test_one_close_keeps_qt_alive_until_save_completion_then_closes_automatically(self):
        self.window.settings = {'shared_import_jobs': [dict(error='')]}
        initial = QCloseEvent()
        self.window.closeEvent(initial)
        self.assertFalse(initial.isAccepted())
        events = []
        loop = QEventLoop()
        def saved():
            self.window.settings['shared_import_jobs'].clear()
            events.append('saved while app stayed open')
            loop.quit()
        QTimer.singleShot(0, saved)
        loop.exec()
        self.assertEqual(events, ['saved while app stayed open'])
        self.window.shutdown.assert_not_called()
        QTest.qWait(100)
        self.window.shutdown.assert_called_once_with()
        self.assertFalse(self.window.eventFilter(self.app, QEvent(QEvent.Quit)))

    def test_read_only_background_work_does_not_block_quit(self):
        self.window._wf = object()
        self.window._art_worker = object()
        self.window._dev_scan_worker = object()
        self.window.tag_controller.__dict__.update(busy=True, _busy_kind='probe')
        self.assertEqual(self.window._pending_save_reason(), '')
        self.assertFalse(self.window._defer_quit_for_saves())

    def test_quit_guard_callbacks_keep_explicit_main_window_dispatch(self):
        self.window.settings = {'pending_prep_edits': [{'error': ''}]}
        with mock.patch.object(self.window, '_pending_save_reason',
                side_effect=AssertionError('Unexpected virtual pending gate')):
            with mock.patch.object(self.window, '_defer_quit_for_saves',
                    side_effect=AssertionError('Unexpected virtual defer gate')):
                with mock.patch.object(self.window, 'close') as close:
                    self.assertTrue(MainWindow._defer_quit_for_saves(self.window, auto_close=True))
                    guard = self.window._quit_saves
                    self.addCleanup(guard.timer.stop)
                    self.assertTrue(guard.requested)
                    self.window.settings['pending_prep_edits'].clear()
                    guard.poll()
                    self.assertFalse(guard.requested)
                    close.assert_called_once_with()

    def test_grid_probe_is_read_only_but_a_waiting_or_active_grid_edit_is_a_save(self):
        self.window.grid_controller._active = ('probe', 'track')
        for kind in ('probe', 'grid'):
            with self.subTest(worker=kind):
                self.window.tag_controller.__dict__.update(busy=True, _busy_kind=kind)
                self.assertFalse(self.window._defer_quit_for_saves())
        self.window.grid_controller._queue = [SimpleNamespace(track_id='track')]
        self.assertTrue(self.window._defer_quit_for_saves())
        self.window.grid_controller._queue = []
        self.window.grid_controller._active = SimpleNamespace(track_id='track')
        self.assertTrue(self.window._defer_quit_for_saves())

    def test_explicit_teardown_does_not_turn_into_a_permanent_quit_lock(self):
        self.window.settings = {'pending_prep_edits': [dict(error='Saved readback needs review')]}
        self.window._shutting_down = True
        self.assertFalse(self.window._defer_quit_for_saves())
        event = QCloseEvent()
        self.window.closeEvent(event)
        self.assertTrue(event.isAccepted())

    def test_confirmed_removal_and_invalid_saved_queue_stay_open(self):
        for settings in ({'graveyard_delete_intent': {'error': ''}},
                         {'native_analysis_jobs': {'unknown': 'evidence'}}):
            self.window.settings = settings
            self.assertTrue(self.window._defer_quit_for_saves())
            self.window.shutdown.assert_not_called()

    def test_unsaved_playlist_and_tag_definition_admissions_block_quit_source_switch_and_restore(self):
        for name in ('playlist_controller','tag_definition_controller'):
            with self.subTest(controller=name):
                controller=SimpleNamespace(admission_pending=True,admission_error='Generated unsaved intention')
                with mock.patch.object(self.window,name,controller,create=True):
                    event=QCloseEvent();self.window.closeEvent(event)
                    self.assertFalse(event.isAccepted());self.window.shutdown.assert_not_called()
                    self.assertIn('unsaved',self.window._source_selection_reason())
                    self.window._state_publication=False;self.window._backup_worker=None
                    self.assertFalse(self.window._begin_state_maintenance(restoring=True))

    def test_refused_preference_admission_cannot_authorize_close(self):
        self.window.settings={'columns_state':'Newest unsaved columns'}
        self.window._settings_dirty_keys={'columns_state'}
        self.window._state_committer=SimpleNamespace(queue_preferences=mock.Mock(return_value=False),
            preferences_error=None,pending=False)
        event=QCloseEvent();self.window.closeEvent(event)
        self.assertFalse(event.isAccepted());self.window.shutdown.assert_not_called()
        self.assertEqual(self.window._settings_dirty_keys,{'columns_state'})

    def test_idle_unadmitted_metadata_proof_allows_normal_quit_preserves_intentions_and_other_save_gates(self):
        self.window.settings={'pending_metadata_edits':[{'request':None,'error':''}],
            'source_truth_migration':{'order':['frozen-pair'],'cursor':0,'unresolved':[]}}
        self.window.metadata_controller=SimpleNamespace(planning_pending=True,migration_pending=True,
            queue_error=lambda:'',can_quit_with_unadmitted_metadata=lambda:True)
        before=deepcopy(self.window.settings)
        self.assertFalse(self.window._defer_quit_for_saves())
        self.assertFalse(self.window.eventFilter(self.app,QEvent(QEvent.Quit)))
        self.window.settings['pending_prep_edits']=[{'error':''}]
        self.assertTrue(self.window._defer_quit_for_saves())
        self.window.settings.pop('pending_prep_edits')
        self.window.tag_controller.busy=True;self.window.tag_controller._busy_kind='metadata'
        self.assertTrue(self.window._defer_quit_for_saves())
        self.window.tag_controller.busy=False
        event=QCloseEvent();self.window.closeEvent(event)
        self.assertTrue(event.isAccepted());self.window.shutdown.assert_called_once_with()
        self.assertEqual(self.window.settings,before)


class FailedSourceQuit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        fixture.DeviceNavigationPublication.setUpClass()

    def setUp(self):
        self.case=fixture.DeviceNavigationPublication();self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.w=self.case.window
        for timer in self.w.findChildren(QTimer):timer.stop()
        self.queue=[dict(error='Generated native conflict',operation_id='a'*32,
                         source='/synthetic/master.db',keep={'selection':['1','2']})]
        self.w.settings['rekordbox_playlist_edits']=deepcopy(self.queue)
        self.assertTrue(self.w._save_state())
        self.shutdown=self.enterContext(mock.patch.object(self.w,'shutdown'))

    def wait(self,predicate):
        for _ in range(1000):
            if predicate():return
            QTest.qWait(5)
        self.fail('Quit verification did not settle')

    def close(self):
        event=QCloseEvent();self.w.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertFalse(self.w._shutting_down)

    def seed_jobs(self):
        from dataclasses import replace
        from uuid import uuid4
        from tests.test_source_jobs import jobs
        w = self.w
        w.settings.pop('rekordbox_playlist_edits')
        w.lib.tracks_by_id['1'] = replace(w.lib.tracks_by_id['1'], source_uuid=str(uuid4()), source_native_id='1')
        w.tag_controller.prep_priority = True
        return jobs(w.lib)

    def test_cmd_q_parks_title_behind_prepared_grid_and_failed_conversion(self):
        from uuid import uuid4
        from soundbox import prep_edits
        w = self.w
        media = self.seed_jobs()['media_conversion_jobs']
        media[0].update(path='/synthetic/2.mp3', ids=['2'],
            error='This compressed format needs a verified timing-preserving conversion; original retained')
        uid = w.lib.tracks_by_id['1'].source_uuid
        path = '/synthetic/1.wav'
        scope = dict(source=str(w.lib.source), library_id=w.lib.source_library_id, native_id='1', path=path)
        title = dict(**scope, id=uuid4().hex, local_id='1', track_uuid=uid, field='title',
                     value='Saved title', request=None, retry=False, error='')
        grid = prep_edits.operation(dict(**scope, version=2, id=str(uuid4()), track_id='1',
            native_path=path, source_uuid=uid, native_ready=True, epoch=[1,2,3,4,5], sha256='',
            duration=1.01, grid=[[1,0,120.0],[2,500,120.0],[3,1000,120.0]], cues=[],
            operations=[], prepared=None, error=''), 'grid', 'double', 0)
        grid['prepared'] = dict(operation_id=grid['operations'][0]['id'], kind='grid',
            request=dict(track_id='1', track_uuid=uid, revision='a'*64, operation='double', value=0, nudges=[]))
        grid['error'] = 'Unverified grid/audio end bounds'
        prep_edits.validate([grid])
        saved = dict(media_conversion_jobs=media, pending_metadata_edits=[title], pending_prep_edits=[grid])
        w.settings.update(deepcopy(saved))
        self.assertFalse(w.metadata_controller.queue_error())
        self.assertTrue(w._save_state())
        self.assertTrue(w.eventFilter(self.app, QEvent(QEvent.Quit)))
        self.wait(lambda: self.shutdown.called)
        self.shutdown.assert_called_once_with()
        self.assertTrue({'media_conversion_jobs','pending_metadata_edits'} <= set(w._quit_saves.retained()))
        restarted = read_state(w._state_repository.path)['settings']
        for key in saved:
            self.assertEqual(restarted[key], saved[key])

    def test_close_preserves_combinations_of_idle_and_failed_source_jobs(self):
        from itertools import product
        from soundbox import rekordbox_tag_definitions
        from soundbox.rekordbox_playlist_store import request_for
        w = self.w
        queues = self.seed_jobs()
        scope = dict(source=str(w.lib.source), library_id=w.lib.source_library_id, error='')
        queues['rekordbox_playlist_edits'] = [dict(**scope, request=request_for(
            w.lib.source_playlist_catalog, 'create', name='Test playlist'))]
        queues['pending_tag_definitions'] = [dict(**scope, request=rekordbox_tag_definitions.request_for(
            w.lib.source_library_id, '1', '1', 'Test tag'))]
        for states in product(('absent','idle','failed'), repeat=len(queues)):
            if all(state == 'absent' for state in states):
                continue
            with self.subTest(states=states):
                saved = {}
                for key, state in zip(queues, states, strict=True):
                    w.settings.pop(key, None)
                    if state == 'absent':
                        continue
                    saved[key] = deepcopy(queues[key])
                    if state == 'failed':
                        saved[key][0]['error'] = 'Source unavailable'
                        if key == 'analysis_jobs':
                            saved[key][0]['state'] = 'failed'
                w.settings.update(deepcopy(saved))
                self.assertTrue(w._save_state())
                self.assertFalse(w.playlist_controller.queue_error())
                self.assertFalse(w.tag_definition_controller.queue_error())
                self.shutdown.reset_mock()
                self.close()
                self.wait(lambda: self.shutdown.called)
                self.shutdown.assert_called_once_with()
                restarted = read_state(w._state_repository.path)['settings']
                for key in saved:
                    self.assertEqual(restarted[key], saved[key])

    def test_idle_usb_preferences_can_park_but_active_usb_worker_must_join(self):
        from desktop.usb_settings import UsbSettingsController, QUEUE
        w = self.w
        self.enterContext(mock.patch.object(UsbSettingsController, 'schedule'))
        w.usb_settings_controller = usb = UsbSettingsController(w)
        saved = [dict(operation_id='test', device='/synthetic/usb', role='generic_usb',
                      uuid='device', token=1, mount_epoch='first', source=str(w.lib.source),
                      source_kind=w.lib.source_kind, library_id=w.lib.source_library_id,
                      repository_generation=1, changes=dict(device_name='Set'), error='')]
        w.settings[QUEUE] = deepcopy(saved)
        self.assertFalse(usb.queue_error())
        self.assertTrue(w._save_state())
        with mock.patch.object(usb, '_active', object()):
            self.close()
            QTest.qWait(80)
            self.shutdown.assert_not_called()
            self.assertIn('Finishing USB settings', w._quit_saves.wait_reason)
        self.wait(lambda: self.shutdown.called)
        self.assertIn(QUEUE, w._quit_saves.retained())
        self.assertEqual(read_state(w._state_repository.path)['settings'][QUEUE], saved)

    def test_parked_queues_wait_for_each_active_owner_then_close_once(self):
        w = self.w
        saved = self.seed_jobs()
        saved['media_conversion_jobs'][0]['error'] = 'Conversion needs review'
        w.settings.update(deepcopy(saved))
        self.assertTrue(w._save_state())
        # Explicit reconnect and evidence observation still own this shared lane.
        self.enterContext(mock.patch.object(w.tag_controller, '_busy_kind', 'media'))
        for controller, field, busy in (
                (w.tag_controller, 'busy', True),
                (w.native_analysis_controller, 'active', '1'),
                (w.shared_import_controller, 'cancelling', True),
                (w.shared_import_controller, 'conversion_tracks', {'1'}),
                (w.removal_controller, 'preparing', True),
                (w.metadata_controller, '_state_commit_pending', True)):
            with self.subTest(controller=type(controller).__name__, field=field):
                self.shutdown.reset_mock()
                with mock.patch.object(controller, field, busy):
                    self.close()
                    QTest.qWait(80)
                    self.shutdown.assert_not_called()
                    self.assertIsNone(w._quit_saves.checkpoint)
                    self.assertIn('Finishing', w._quit_saves.wait_reason)
                self.wait(lambda: self.shutdown.called)
                self.shutdown.assert_called_once_with()
                # New publication forces a fresh proof on the next iteration.
                self.assertTrue(w._save_state())

    def test_unsaved_idle_conversion_cannot_borrow_an_older_checkpoint(self):
        w = self.w
        jobs = self.seed_jobs()['media_conversion_jobs']
        w.settings['media_conversion_jobs'] = deepcopy(jobs)
        self.assertTrue(w._save_state())
        w.settings['media_conversion_jobs'][0]['path'] = '/synthetic/changed.mp3'
        self.close()
        self.wait(lambda: w._quit_saves.error is not None)
        self.shutdown.assert_not_called()
        self.assertEqual(read_state(w._state_repository.path)['settings']['media_conversion_jobs'], jobs)

    def test_repeated_quit_during_maintenance_waits_for_result_then_rechecks_saves(self):
        w = self.w
        for restoring in (False, True):
            with self.subTest(restoring=restoring):
                entered = threading.Event()
                release = threading.Event()
                self.addCleanup(release.set)
                def operation():
                    entered.set()
                    return release.wait(5)
                self.shutdown.reset_mock()
                callback = '_on_restore_done' if restoring else '_on_backup_done'
                with mock.patch.object(w, callback) as published:
                    w._run_state_task(operation, restoring=restoring)
                    self.wait(entered.is_set)
                    self.assertTrue(w.eventFilter(self.app, QEvent(QEvent.Quit)))
                    self.close()
                    self.shutdown.assert_not_called()
                    published.assert_not_called()
                    release.set()
                    self.wait(lambda: self.shutdown.called)
                    published.assert_called_once_with(True)
                    self.assertIsNone(w._backup_worker)
                    self.assertIn('rekordbox_playlist_edits', w._quit_saves.retained())
                    self.shutdown.assert_called_once_with()

    def test_failed_source_queue_is_verified_off_gui_retained_exactly_and_quit_finishes(self):
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        repository=self.w._state_repository;original=repository.verify_selected_values
        main=threading.get_ident();threads=[]
        def verify(*args,**kwargs):
            threads.append(threading.get_ident());entered.set()
            if not release.wait(5):raise RuntimeError('Generated verification was not released')
            return original(*args,**kwargs)
        with mock.patch.object(repository,'verify_selected_values',side_effect=verify):
            with mock.patch.object(self.w,'_save_state',side_effect=AssertionError('Quit performed full GUI save')):
                self.close();self.wait(entered.is_set)
                self.shutdown.assert_not_called()
                self.assertEqual(self.w.settings['rekordbox_playlist_edits'],self.queue)
                release.set();self.wait(lambda:self.shutdown.called)
        self.assertTrue(threads);self.assertTrue(all(thread!=main for thread in threads))
        self.assertEqual(read_state(repository.path)['settings']['rekordbox_playlist_edits'],self.queue)
        self.assertEqual(self.w.settings['rekordbox_playlist_edits'],self.queue)
        self.shutdown.assert_called_once_with()

    def test_cmd_q_uses_the_same_verified_failure_retention(self):
        event=QEvent(QEvent.Quit)
        self.assertTrue(self.w.eventFilter(self.app,event))
        self.wait(lambda:self.shutdown.called)
        self.assertEqual(read_state(self.w._state_repository.path)['settings']['rekordbox_playlist_edits'],self.queue)

    def test_unsaved_failed_queue_never_authorizes_quit_or_overwrites_durable_intent(self):
        self.w.settings['rekordbox_playlist_edits'][0]['error']='New unsaved error'
        current=deepcopy(self.w.settings['rekordbox_playlist_edits'])
        self.close();self.wait(lambda:self.w._quit_saves.error is not None)
        self.shutdown.assert_not_called()
        self.assertEqual(self.w.settings['rekordbox_playlist_edits'],current)
        self.assertEqual(read_state(self.w._state_repository.path)['settings']['rekordbox_playlist_edits'],self.queue)

    def test_changed_ram_after_checkpoint_capture_rejects_old_close_proof(self):
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        repository=self.w._state_repository;original=repository.verify_selected_values
        def verify(*args,**kwargs):
            entered.set()
            if not release.wait(5):raise RuntimeError('Generated verification was not released')
            return original(*args,**kwargs)
        with mock.patch.object(repository,'verify_selected_values',side_effect=verify):
            self.close();self.wait(entered.is_set)
            newer=[{**self.queue[0],'error':'Newer failed operation'}]
            self.w.settings['rekordbox_playlist_edits']=newer
            release.set();self.wait(lambda:self.w._quit_saves.error is not None)
        self.shutdown.assert_not_called()
        self.assertIs(self.w.settings['rekordbox_playlist_edits'],newer)

    def test_active_native_save_finishes_before_failed_queue_can_be_verified_for_quit(self):
        tags=self.w.tag_controller
        def clear():tags.busy=False;tags._busy_kind=''
        self.addCleanup(clear)
        tags.busy=True;tags._busy_kind='playlists'
        self.close();QTest.qWait(75)
        self.shutdown.assert_not_called();self.assertIsNone(self.w._quit_saves.checkpoint)
        tags.busy=False;tags._busy_kind='';tags.idle.emit()
        self.wait(lambda:self.shutdown.called)
        self.assertEqual(read_state(self.w._state_repository.path)['settings']['rekordbox_playlist_edits'],self.queue)

    def test_canonical_recovery_and_unsaved_ram_admission_refuse_quit(self):
        with mock.patch.object(self.w._state_repository,'recovery',object()):
            self.close();self.wait(lambda:self.w._quit_saves.error is not None)
        self.shutdown.assert_not_called()
        self.w.tag_controller.tag_state_lane.failed.append(({},OSError('Generated unsaved click')))
        self.close();QTest.qWait(75)
        self.shutdown.assert_not_called()
        self.assertTrue(self.w.tag_controller.tag_state_lane.failed)
        self.w.tag_controller.tag_state_lane.failed.clear()

    def failed_source_ack(self):
        key='rekordbox_playlist_edits';before=[{**self.queue[0],'error':''}]
        self.w.settings[key]=deepcopy(before);self.assertTrue(self.w._save_state())
        ack=self.w.playlist_controller.ack
        def failed(error):self.w.settings[key]=[{**before[0],'error':str(error)}]
        with mock.patch.object(self.w._state_repository,'commit_patch',side_effect=OSError('Generated ACK storage failure')):
            self.assertTrue(ack.start(before,[],mock.Mock(),failed))
            self.wait(lambda:bool(ack.error))
        self.assertTrue(self.w.tag_controller.source_ack_pending)
        self.assertTrue(self.w.settings[key][0]['error'])
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][key],before)
        return ack,key,before

    def test_failed_source_ack_can_quit_with_exact_original_canonical_queue_and_unsaved_error_marker(self):
        ack,key,before=self.failed_source_ack()
        self.close();self.wait(lambda:self.shutdown.called)
        self.assertFalse(ack.pending);self.assertFalse(self.w.tag_controller.source_ack_pending)
        self.assertEqual(self.w.settings[key],before)
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][key],before)

    def test_failed_source_ack_can_quit_after_proving_already_durable_ack_tail(self):
        ack,key,_before=self.failed_source_ack()
        self.w._state_repository.save({'settings':{**self.w.settings,key:[]}})
        self.close();self.wait(lambda:self.shutdown.called)
        self.assertFalse(ack.pending);self.assertFalse(self.w.tag_controller.source_ack_pending)
        self.assertEqual(self.w.settings[key],[])
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][key],[])

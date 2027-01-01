"""Owned ingress reuses semantic validation only for the exact current producer."""
from copy import deepcopy
import threading
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent, QStandardPaths
from PySide6.QtWidgets import QApplication, QFrame

from soundbox import backup, prep_edits, prep_grid_admission as admission
from soundbox.state_repository import StateRepository
from tests.test_grid_edit_intents import prep_job
from tests.test_prep_snapshot_reuse import ValidationRowVisits


class ThreadValidationVisits(ValidationRowVisits):
    def __enter__(self):
        self.main = threading.get_ident()
        self.gui = self.worker = 0
        return super().__enter__()

    def visit(self, _code, line):
        if line != self.line:
            return sys.monitoring.DISABLE
        self.rows += 1
        if threading.get_ident() == self.main:
            self.gui += 1
        else:
            self.worker += 1
        return None


class _IngressFixture:
    @classmethod
    def setUpClass(cls):
        QStandardPaths.setTestModeEnabled(True)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='prep-owned-ingress-'))).resolve()
        self.data_dir = self.root / 'app'
        self.repository = StateRepository(self.data_dir / 'library.json')
        self.jobs = [prep_job('selected'), prep_job('other')]

    def save(self, jobs=None):
        self.initial = {'title_overrides': {'selected': 'Curated generated title'},
            'settings': {prep_edits.KEY: deepcopy(self.jobs if jobs is None else jobs),
                         'theme_accent': '#1234ab'}}
        self.repository.save(self.initial)

    def load_owned(self):
        from desktop.state_commit import load_owned_prep_state
        return load_owned_prep_state(self.repository)

    def prepared_jobs(self):
        jobs = deepcopy(self.jobs)
        job = jobs[0]
        head = job['operations'][0]
        job['prepared'] = dict(operation_id=head['id'], kind='grid', request=dict(
            track_id=job['native_id'], track_uuid=job['source_uuid'], revision='a' * 64,
            operation=head['operation'], value=head['value'], nudges=[]))
        return jobs


class OwnedIngressController(_IngressFixture, unittest.TestCase):
    def controller(self, queue, owned=None, *, repository=True):
        from desktop.prep_controller import PrepEditController
        from desktop.tag_controller import TagEditController
        host = QFrame()
        host.settings = {prep_edits.KEY: queue}
        host.lib = None
        host._prep_owned_queue = owned
        if repository is not None:
            host._state_repository = self.repository if repository is True else repository
        host.tag_controller = TagEditController(self.root, host, store_factory=lambda _: None)
        controller = PrepEditController(host)
        controller.timer.stop()

        def close():
            controller.stop()
            controller._grid_capture_tasks.drain()
            host.tag_controller.owner.drain()
            host.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        self.addCleanup(close)
        return host, controller

    def test_actual_joined_producer_validates_on_worker_and_constructor_reuses_exact_queue(self):
        self.save()
        with ThreadValidationVisits() as visits:
            data, owned = self.load_owned()
            host, controller = self.controller(data['settings'][prep_edits.KEY], owned)
        self.assertEqual((visits.gui, visits.worker), (0, 4))
        self.assertIs(type(owned), admission.OwnedPrepQueue)
        self.assertIs(host.settings[prep_edits.KEY], owned.queue)
        self.assertIs(controller._owned_queue_capture().owned, owned)
        self.assertFalse(host.tag_controller.prep_priority)

    def test_owned_prepared_priority_scan_matches_raw_priority_without_schema_rewalk(self):
        jobs = self.prepared_jobs()
        self.save(jobs)
        data, owned = self.load_owned()
        with ThreadValidationVisits() as owned_visits:
            host, _controller = self.controller(data['settings'][prep_edits.KEY], owned)
        with ThreadValidationVisits() as raw_visits:
            raw, _raw_controller = self.controller(deepcopy(jobs))
        self.assertEqual((owned_visits.gui, raw_visits.gui), (0, 4))
        self.assertTrue(host.tag_controller.prep_priority)
        self.assertTrue(raw.tag_controller.prep_priority)

    def test_equal_copied_settings_list_declines_owned_validation_reuse(self):
        self.save()
        _data, owned = self.load_owned()
        copied = deepcopy(owned.queue)
        with ThreadValidationVisits() as visits:
            _host, controller = self.controller(copied, owned)
        self.assertEqual(visits.gui, 4)
        self.assertIsNone(controller._owned_queue_capture())

    def test_aliased_mutation_and_value_aba_keep_old_full_validation_route(self):
        self.save()
        _data, owned = self.load_owned()
        original = owned.queue[0]['grid'][0][1]
        owned.queue[0]['grid'][0][1] = original + 1
        owned.queue[0]['grid'][0][1] = original
        with ThreadValidationVisits() as visits:
            host, controller = self.controller(owned.queue, owned)
        self.assertEqual(visits.gui, 4)
        self.assertIsNone(controller._owned_queue_capture())
        self.assertFalse(host.tag_controller.prep_priority)

    def test_invalid_mutated_owned_grid_keeps_actionable_old_priority(self):
        self.save()
        _data, owned = self.load_owned()
        owned.queue[0]['grid'][0][2] = 0
        with ThreadValidationVisits() as visits:
            host, controller = self.controller(owned.queue, owned)
        self.assertEqual(visits.gui, 1)
        self.assertIsNone(controller._owned_queue_capture())
        self.assertTrue(host.tag_controller.prep_priority)
        self.assertEqual(host.settings[prep_edits.KEY][0]['grid'][0][2], 0)

    def test_inflight_observed_mutation_declines_owned_reuse_before_content_changes(self):
        self.save()
        _data, owned = self.load_owned()
        entered, release = threading.Event(), threading.Event()
        errors = []

        def incoming():
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Generated ingress mutation timed out')
            yield ('extra', 'retained')

        def mutate():
            try:
                owned.queue[0].update(incoming())
            except Exception as error:
                errors.append(error)

        worker = threading.Thread(target=mutate)
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            self.assertEqual(owned.queue.revision % 2, 1)
            with ThreadValidationVisits() as visits:
                host, controller = self.controller(owned.queue, owned)
            self.assertEqual(visits.gui, 4)
            self.assertIsNone(controller._owned_queue_capture())
            self.assertFalse(host.tag_controller.prep_priority)
        finally:
            release.set()
            worker.join()
        self.assertEqual(errors, [])

    def test_foreign_repository_missing_repository_and_fake_owners_use_original_route(self):
        self.save()
        _data, owned = self.load_owned()
        foreign = StateRepository(self.root / 'foreign/library.json')
        foreign.load()
        variants = [(owned, foreign), (owned, None), (object(), True),
                    (SimpleNamespace(), True),
                    (SimpleNamespace(queue=owned.queue, repository=self.repository), True)]
        for producer, repository in variants:
            with self.subTest(producer=type(producer).__name__, repository=repository), \
                    ThreadValidationVisits() as visits:
                host, controller = self.controller(owned.queue, producer, repository=repository)
            self.assertEqual(visits.gui, 4)
            self.assertIsNone(controller._owned_queue_capture())
            self.assertFalse(host.tag_controller.prep_priority)

    def test_restore_generation_invalidates_producer_even_after_repository_reload(self):
        self.save()
        _data, owned = self.load_owned()
        replacement = self.root / 'restore'
        restored = StateRepository(replacement / 'library.json')
        restored.save({'settings': {prep_edits.KEY: [self.jobs[1]]}})
        with self.assertRaisesRegex(ValueError, 'pending native edits'):
            backup.restore_backup(self.data_dir, replacement)
        restored.save({'settings': {prep_edits.KEY: self.jobs, 'restored': True}})
        backup.restore_backup(self.data_dir, replacement)
        self.repository.load()
        with ThreadValidationVisits() as visits:
            _host, controller = self.controller(owned.queue, owned)
        self.assertEqual(visits.gui, 4)
        self.assertIsNone(controller._owned_queue_capture())

    def test_raw_legacy_duplicate_and_invalid_queues_preserve_old_priority_and_values(self):
        legacy = deepcopy(self.jobs)
        legacy[1].update(version=True, native_ready=False, source='', library_id='', extra=['legacy'])
        for name in ('native_id', 'source_uuid', 'native_path'):
            legacy[1].pop(name)
        duplicate = deepcopy(self.jobs)
        duplicate[1]['id'] = duplicate[0]['id']
        invalid = [{'unexpected': ['raw', 'retained']}]
        for queue, priority, rows in ((legacy, False, 4), (duplicate, False, 4), (invalid, True, 0)):
            before = deepcopy(queue)
            with self.subTest(priority=priority, queue=queue), ThreadValidationVisits() as visits:
                host, controller = self.controller(queue)
            self.assertEqual(visits.gui, rows)
            self.assertEqual(host.tag_controller.prep_priority, priority)
            self.assertEqual(host.settings[prep_edits.KEY], before)
            self.assertIsNone(controller._owned_queue_capture())


class OwnedIngressMainWindow(_IngressFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        from desktop.app import MainWindow
        from desktop.native_deck import UnavailableDeckBackend
        self.enterContext(mock.patch.object(MainWindow, '_refresh_devices', new=lambda *_: None))
        self.enterContext(mock.patch('soundbox.rekordbox_db.db_available', return_value=False))
        for target in ('soundbox.rekordbox_db.load_live', 'sqlite3.connect', 'socket.socket',
                       'socket.create_connection', 'subprocess.Popen', 'subprocess.run', 'psutil.process_iter',
                       'soundbox.native_cipher.key_connection', 'soundbox.mac_process.rekordbox_running',
                       'desktop.app.DeviceScanWorker', 'desktop.grid_controller.PilotGridStore',
                       'desktop.prep_controller.validate_track_path'):
            self.enterContext(mock.patch(target, side_effect=AssertionError('Forbidden real ingress activity')))
        self.enterContext(mock.patch('desktop.player.NativeDeckBackend',
            new=lambda _wave, parent: UnavailableDeckBackend('Generated owned ingress', parent)))

    def window(self, **kwargs):
        from desktop.app import MainWindow
        from soundbox.providers import Providers
        win = MainWindow(providers=Providers('public'), isolated_dir=self.data_dir,
                         repository=self.repository, **kwargs)
        win.prep_controller.timer.stop()

        def close():
            win.shutdown()
            win.close()
            win.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        self.addCleanup(close)
        return win

    def test_actual_private_load_prepares_complete_first_state_without_gui_schema_row_walk(self):
        self.save(self.prepared_jobs())
        with ThreadValidationVisits() as visits:
            win = self.window()
        self.assertEqual((visits.gui, visits.worker), (0, 4))
        self.assertIs(win.settings[prep_edits.KEY], win._prep_owned_queue.queue)
        self.assertIs(win.prep_controller._owned_queue_capture().owned, win._prep_owned_queue)
        self.assertEqual(win.settings[prep_edits.KEY], self.initial['settings'][prep_edits.KEY])
        self.assertEqual(win.titles['selected'], 'Curated generated title')
        self.assertTrue(win.tag_controller.prep_priority)

    def test_caller_initial_state_stays_unowned_and_full_validating(self):
        self.save()
        supplied = deepcopy(self.initial)
        with ThreadValidationVisits() as visits:
            win = self.window(initial_state=supplied)
        self.assertIsNone(win._prep_owned_queue)
        self.assertGreaterEqual(visits.gui, 4)
        self.assertEqual(visits.worker, 0)
        self.assertEqual(win.settings[prep_edits.KEY], supplied['settings'][prep_edits.KEY])
        self.assertFalse(win.tag_controller.prep_priority)

    def test_duplicate_saved_producer_declines_optimization_without_changing_saved_queue(self):
        duplicate = deepcopy(self.jobs)
        duplicate[1]['id'] = duplicate[0]['id']
        self.save(duplicate)
        with ThreadValidationVisits() as visits:
            win = self.window()
        self.assertIsNone(win._prep_owned_queue)
        self.assertGreaterEqual(visits.gui, 4)
        self.assertEqual(win.settings[prep_edits.KEY], duplicate)
        self.assertFalse(win.tag_controller.prep_priority)

    def test_invalid_readable_saved_producer_keeps_raw_state_and_actionable_priority(self):
        invalid = [{'unexpected': ['raw', 'retained']}]
        self.save(invalid)
        win = self.window()
        self.assertIsNone(win._prep_owned_queue)
        self.assertEqual(win.settings[prep_edits.KEY], invalid)
        self.assertTrue(win.tag_controller.prep_priority)

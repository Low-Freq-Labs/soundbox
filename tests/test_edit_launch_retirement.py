"""A failed launch must retire without consuming a saved receipt or grid selection."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from desktop.metadata_controller import ACKS
from desktop.prep_controller import PrepEditController
from desktop.workers import OneShotTask
from soundbox import alias_intents, metadata, source_truth
from soundbox.state_repository import StateRepository, read_state
from tests import test_metadata_controller as fixtures


class EditLaunchRetirement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.phases = fixtures.MetadataPhases()
        self.phases.setUp()
        self.addCleanup(self.phases.doCleanups)

    def _check_receipts(self, count, *, refuse, completed=0):
        phases = self.phases
        phases.retirement_entries()
        phases.prepared()
        phases.pump()
        phases.deliver()
        ledger = phases.w.settings[ACKS]
        if count == 2:
            phases.controller.batch_size = count
            second = deepcopy(ledger[0])
            second['entry']['request']['operation_id'] = 'f' * 32
            ledger.append(second)
        expected = deepcopy([row['entry'] for row in ledger])
        owner = phases.controller.tasks
        with mock.patch('desktop.metadata_controller.native.retire_acknowledged_receipt',
                        side_effect=[None] * completed + [OSError()]) as compact:
            if refuse:
                with mock.patch.object(OneShotTask, 'start', side_effect=OSError('launch refused')):
                    try:
                        phases.pump()
                    except OSError as failure:
                        # A broken guard strands an unstarted task. Let fixture
                        # teardown drain it while preserving the original failure.
                        for worker in tuple(owner._workers):
                            worker.result = failure
                            owner._retire_worker(worker)
                        raise
                compact.assert_not_called()
            else:
                phases.pump()
            self.assertEqual(owner.pending, 1)
            owner.join()
            self.assertEqual(compact.call_count, 0 if refuse else completed + 1)
        self.assertEqual(owner.pending, 0)
        saved = phases.w.saved[-1]['settings'][ACKS]
        self.assertEqual(saved, phases.w.settings[ACKS])
        self.assertEqual([row['entry'] for row in saved], expected[completed:])
        self.assertTrue(saved[0]['error'])
        self.assertEqual(len(phases.writes), 1)

    def test_refused_single_receipt_launch(self):
        self._check_receipts(1, refuse=True)

    def test_refused_group_receipt_launch(self):
        self._check_receipts(2, refuse=True)

    def test_empty_error_does_not_consume_single_receipt(self):
        self._check_receipts(1, refuse=False)

    def test_empty_error_does_not_reschedule_group_as_success(self):
        self._check_receipts(2, refuse=False)

    def test_partial_group_retires_only_confirmed_prefix(self):
        self._check_receipts(2, refuse=False, completed=1)

    def _refuse_plan(self, key, error, expected):
        controller = self.phases.controller
        w = self.phases.w
        repository = StateRepository(Path(self.phases.area) / 'library.json')

        def persist():
            repository.save({'settings': deepcopy(w.settings)})
            return True

        with mock.patch.object(w, '_save_state', persist), mock.patch.object(
                OneShotTask, 'start', side_effect=error) as start:
            if key == source_truth.MIGRATION:
                resume = controller._resume_source_truth_build
                self.assertTrue(controller.begin_source_truth())
            else:
                track = w.lib.tracks_by_id['local-song']
                track.name, track.artist = 'Alpha - Song', ''
                resume = controller._resume_alias_build
                self.assertTrue(controller.change_alias('Alpha', 'Beta'))
                controller.timer.stop()
                resume()
            generation = w.settings[key]['id']
            controller.tasks.join()
            controller.timer.stop()
            self.assertFalse(controller.tasks.pending)
            saved = read_state(repository.path)['settings'][key]
            self.assertEqual(saved['id'], generation)
            self.assertEqual(saved['error'], expected)
            self.assertEqual(w.tag_controller.metadata_update_status, expected)
            resume()
            start.assert_called_once()
            self.assertFalse(controller.tasks.pending)
            self.assertFalse(self.phases.writes)

    def test_empty_source_launch_failure_blocks_relaunch(self):
        self._refuse_plan(source_truth.MIGRATION, OSError(), 'Frozen metadata plan failed')

    def test_whitespace_alias_launch_failure_blocks_relaunch(self):
        self._refuse_plan(alias_intents.NEXT, OSError('   '), 'Artist alias plan failed')

    def test_empty_derivation_launch_failure_preserves_dirty_track_and_backoff(self):
        controller = self.phases.controller
        w = self.phases.w
        registry = metadata.freeze_registry(metadata.build_registry([], [], {}))
        self.assertTrue(controller.publish_derived(
            w.lib, changed_ids=['local-song'], context=(registry, registry)))
        controller.timer.stop()
        with mock.patch.object(OneShotTask, 'start', side_effect=OSError()) as start:
            controller._resume_derived()
            controller.tasks.join()
            start.assert_called_once()
        self.assertFalse(controller.tasks.pending)
        self.assertTrue(controller.planning_pending)
        self.assertEqual(w.tag_controller.metadata_update_status, 'Metadata derivation failed')
        self.assertTrue(controller.timer.isActive())
        self.assertEqual(controller.timer.interval(), 2000)
        self.assertFalse(self.phases.writes)

    def test_refused_grid_capture_releases_owner_for_next_selection(self):
        prep = PrepEditController(self.phases.w)
        owner = prep._grid_capture_tasks
        prep._grid_capture_wanted = ('local-song', object(), object())
        with mock.patch.object(OneShotTask, 'start', side_effect=OSError('launch refused')):
            prep._start_grid_capture()
        owner.join()
        self.assertFalse(owner.pending)
        self.assertFalse(owner.stopping)
        self.assertFalse(prep._grid_selections)

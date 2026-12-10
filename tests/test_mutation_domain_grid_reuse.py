"""Exact unchanged grid children reuse one snapshot through changing parents."""
from copy import deepcopy
import gc
import math
import unittest
import weakref
from uuid import uuid4

from soundbox import mutation_domain as domain
from soundbox import prep_edits, prep_grid_admission as admission
from soundbox.state_io import StateChangedError
from tests import test_prep_grid_admission as fixtures


class GridSubtreeSnapshots(unittest.TestCase):
    def grid(self):
        return domain.observe([[index % 4 + 1, 39 + index * 500, 120.0] for index in range(4096)])

    def test_new_parent_snapshots_reuse_same_complete_grid_without_leaf_allocations(self):
        grid = self.grid()
        grid.frozen_snapshot()
        first = domain.observe({'grid': grid, 'cues': []}).frozen_snapshot()
        results = [domain.observe({'grid': grid, 'cues': [{'position': index}]}).frozen_snapshot()
                   for index in range(30)]
        self.assertTrue(all(value['grid'] is first['grid'] for value in results))
        self.assertIs(grid._frozen_cache[1], first['grid'])
        self.assertTrue(all(value['grid'][2048] is first['grid'][2048] for value in results))

    def test_descendant_edit_rebuilds_grid_without_retaining_scalar_row_caches(self):
        grid = self.grid()
        owner = domain.observe({'grid': grid})
        first = owner.frozen_snapshot()
        grid[1][1] += 7
        second = owner.frozen_snapshot()
        self.assertIsNot(second, first)
        self.assertIsNot(second['grid'], first['grid'])
        self.assertIsNot(second['grid'][1], first['grid'][1])
        self.assertEqual(second['grid'][2], first['grid'][2])
        self.assertTrue(all('_frozen_cache' not in vars(row) for row in grid))
        self.assertEqual(first['grid'][1][1], 539)
        self.assertEqual(second['grid'][1][1], 546)

    def test_new_cross_parent_aliases_preserve_one_frozen_object_in_either_order(self):
        for alias_first in (False, True):
            with self.subTest(alias_first=alias_first):
                grid = self.grid()
                grid.frozen_snapshot()
                original = domain.observe({'grid': grid}).frozen_snapshot()
                entries = [('alias', grid[2]), ('grid', grid)]
                if not alias_first:
                    entries.reverse()
                snapshot = domain.observe(dict(entries)).frozen_snapshot()
                self.assertIs(snapshot['alias'], snapshot['grid'][2])
                self.assertEqual(snapshot['grid'], original['grid'])

    def test_numeric_types_and_negative_zero_keep_exact_snapshot_cells(self):
        value = domain.observe({'grid': [[1, 0, -0.0], [2, 500, 120.0]], 'flag': True})
        first = value.frozen_snapshot()
        parent = domain.observe({'job': value}).frozen_snapshot()
        self.assertIs(parent['job'], first)
        self.assertIs(type(first['grid'][0][0]), int)
        self.assertIs(type(first['grid'][1][2]), float)
        self.assertEqual(math.copysign(1, first['grid'][0][2]), -1)
        self.assertIs(type(first['flag']), bool)

    def test_subtree_caches_do_not_retain_retired_observed_parents(self):
        grid = self.grid()
        owner = domain.observe({'grid': grid})
        owner.frozen_snapshot()
        reference = weakref.ref(owner._revision_node)
        del owner
        gc.collect()
        self.assertIsNone(reference())
        self.assertIs(grid.frozen_snapshot(), grid._frozen_cache[1])
        # Every live node retains just its current revision, never a history.
        for _ in range(20):
            grid[0][1] += 1
            grid.frozen_snapshot()
            self.assertEqual(grid._frozen_cache[0], grid.revision)

    def test_deepcopy_remains_detached_mutable_after_child_cache_population(self):
        grid = self.grid()
        owner = domain.observe({'grid': grid, 'alias': grid[0]})
        owner.frozen_snapshot()
        copied = deepcopy(owner)
        self.assertIs(copied['alias'], copied['grid'][0])
        copied['grid'][0][1] = 12345
        self.assertEqual(grid[0][1], 39)


class GridPublicationReuse(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.PrepGridAdmission()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.jobs[0]['grid'] = [[index % 4 + 1, index * 500, 120.0]
                                    for index in range(4096)]
        self.reset_capture()

    def reset_capture(self):
        case = self.case
        case.repository.save({'settings': {prep_edits.KEY: case.jobs}})
        case.owned = admission.prepare_owned_queue(deepcopy(case.jobs), case.repository)
        case.capture = admission.capture_queue(case.owned)
        case.selection = admission.capture_selection(case.capture, case.owner)

    def cue(self):
        selection = self.case.selection
        before = selection.frozen_job['cues']
        after = domain.observe(prep_edits.cue_edit(before, 'hot', 0, 'add', 1234)).frozen_snapshot()
        return admission.CueRequest(selection, str(uuid4()), 'hot', 0, 'add', 1234,
            selection.predecessor_ids, before, after)

    def test_cue_commit_reuses_exact_unchanged_owned_grid_and_snapshot(self):
        case = self.case
        old_grid = case.owned.queue[0]['grid']
        old_frozen = case.selection.rows
        prepared = case.compose(self.cue())
        self.assertIs(prepared.publication.queue[0]['grid'], old_grid)
        self.assertTrue(prepared.after_job['grid'] is old_frozen)
        ack = case.publish(prepared)
        self.assertIs(ack.selection.rows, old_frozen)
        self.assertEqual(case.canonical(), prepared.queue)
        old_grid[10][1] += 1
        self.assertFalse(admission.capture_current(case.capture))
        self.assertEqual(old_frozen[10][1], 5000)

    def test_native_prepared_ack_reuses_grid_without_changing_descriptor(self):
        case = self.case
        head = case.jobs[0]['operations'][0]['id']
        descriptor = domain.observe(dict(operation_id=head, kind='grid', request=dict(
            track_id=case.jobs[0]['native_id'], track_uuid=case.jobs[0]['source_uuid'],
            revision='a' * 64, operation='shift', value=1, nudges=[]))).frozen_snapshot()
        request = admission.SourceAckRequest(case.capture, case.selection.job_owner,
            head, 'prepared', None, descriptor, case.selection.predecessor_ids)
        prepared = case.compose(request)
        self.assertIs(prepared.publication.queue[0]['grid'], case.owned.queue[0]['grid'])
        self.assertTrue(prepared.after_job['grid'] is case.selection.rows)
        ack = case.publish(prepared)
        self.assertIs(ack.selection.rows, case.selection.rows)
        self.assertEqual(case.canonical()[0]['prepared'], descriptor)

    def test_alias_proof_refuses_shared_grid_or_any_shared_descendant(self):
        for shared_child in (False, True):
            grid = domain.observe([[1, 0, 120.0], [2, 500, 120.0]])
            selected = domain.observe({'grid': grid})
            other = domain.observe({'opaque': grid[0] if shared_child else grid})
            queue = domain.observe([selected, other])
            self.assertFalse(admission._exclusive_component(queue, selected, 'grid'))
        self.assertTrue(admission._exclusive_component(
            domain.observe([selected]), selected, 'grid'))

    def test_numeric_type_and_negative_zero_drift_never_earn_reuse(self):
        for original, replacement in ((120, 120.0), (120.0, 120)):
            with self.subTest(original=repr(original)):
                self.case.jobs[0]['grid'][0][2] = original
                self.reset_capture()
                canonical = self.case.canonical()
                canonical[0]['grid'][0][2] = replacement
                with self.assertRaises((ValueError, StateChangedError)):
                    admission.compose_request(self.cue(), canonical, capture=self.case.capture)
        # Negative zero is not a valid BPM; the exact-byte comparison must
        # still refuse it before any future schema can admit such a cell.
        self.assertFalse(admission._same_json([[1, 0, -0.0]], [[1, 0, 0.0]]))

    def test_in_place_grid_edit_refuses_old_capture_before_any_publication(self):
        request = self.cue()
        self.case.owned.queue[0]['grid'][2048][1] += 1
        with self.assertRaises((ValueError, StateChangedError)):
            self.case.compose(request)

"""Fresh canonical publication reuses only exact, current owned grid/cue trees."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from soundbox import mutation_domain, prep_edits, prep_grid_admission as admission
from soundbox.mutation_domain import ObservedList
from soundbox.state_io import StateChangedError
from soundbox.state_repository import StateRepository
from tests.test_grid_edit_intents import prep_job


class PrepQueuePublicationReuse(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='prep-publication-')))
        self.repository = StateRepository(self.root / 'library.json')
        self.jobs = [prep_job('selected'), prep_job('other')]
        self.jobs[0]['grid'] = [[index % 4 + 1, index * 500, 120.0] for index in range(15360)]
        self.jobs[0]['cues'] = [dict(kind='hot', slot=0, position_ms=1000, end_ms=-1, type='single', label='Opening')]
        self.owned = admission.prepare_owned_queue(deepcopy(self.jobs), self.repository)
        self.capture = admission.capture_queue(self.owned)

    def prepare(self, decoded, *, capture=None):
        return admission.prepare_owned_queue(decoded, self.repository,
            previous_capture=self.capture if capture is None else capture)

    def test_cue_only_change_reuses_large_grid_and_preserves_unrelated_job_components(self):
        decoded = deepcopy(self.jobs)
        decoded[0] = prep_edits.operation(decoded[0], 'cue', 'add',
            page='hot', slot=1, position=2000)
        original = json.dumps(decoded, separators=(',', ':'))
        published = self.prepare(decoded)
        self.assertIs(published.queue[0]['grid'], self.owned.queue[0]['grid'])
        self.assertIsNot(published.queue[0]['cues'], self.owned.queue[0]['cues'])
        for component in ('grid', 'cues'):
            self.assertIs(published.queue[1][component], self.owned.queue[1][component])
        self.assertIsNot(published.queue[0], self.owned.queue[0])
        self.assertEqual(published.queue, decoded)
        self.assertEqual(json.dumps(decoded, separators=(',', ':')), original)
        self.assertIs(type(decoded[0]['grid']), list)
        self.assertTrue(admission.capture_current(self.capture))
        self.assertTrue(admission.capture_current(admission.capture_queue(published)))

    def test_header_refresh_reuses_both_components_without_changing_old_revisions(self):
        decoded = deepcopy(self.jobs)
        decoded[0].update(error='New durable attention', sha256='b' * 64)
        before = (self.owned.queue.revision, self.owned.queue[0].revision,
                  self.owned.queue[0]['grid'].revision, self.owned.queue[0]['cues'].revision)
        published = self.prepare(decoded)
        for component in ('grid', 'cues'):
            self.assertIs(published.queue[0][component], self.owned.queue[0][component])
        self.assertEqual(before, (self.owned.queue.revision, self.owned.queue[0].revision,
            self.owned.queue[0]['grid'].revision, self.owned.queue[0]['cues'].revision))
        self.assertEqual(self.owned.queue[0]['error'], '')
        self.assertEqual(published.queue[0]['error'], 'New durable attention')

    def test_changed_grid_detaches_while_unchanged_cues_retain_only_the_proved_old_owner(self):
        decoded = deepcopy(self.jobs)
        decoded[0]['grid'][0][2] = 121.0
        published = self.prepare(decoded)
        self.assertIsNot(published.queue[0]['grid'], self.owned.queue[0]['grid'])
        self.assertIsNot(published.queue[0]['grid'][0], decoded[0]['grid'][0])
        self.assertIs(published.queue[0]['cues'], self.owned.queue[0]['cues'])
        current = admission.capture_queue(published)
        decoded[0]['grid'][0][2] = 122.0
        decoded[0]['operations'].clear()
        self.assertEqual(published.queue[0]['grid'][0][2], 121.0)
        self.assertTrue(published.queue[0]['operations'])
        self.assertTrue(admission.capture_current(current))
        self.owned.queue[0]['grid'][0][2] = 123.0
        self.assertFalse(admission.capture_current(self.capture))
        self.assertTrue(admission.capture_current(current))

    def test_shared_descendant_mutation_invalidates_both_old_and_new_captures(self):
        published = self.prepare(deepcopy(self.jobs))
        current = admission.capture_queue(published)
        self.assertIs(type(published.queue[0]['grid']), ObservedList)
        self.owned.queue[0]['grid'][10][2] = 128.0
        self.assertFalse(admission.capture_current(self.capture))
        self.assertFalse(admission.capture_current(current))
        self.assertEqual(published.queue[0]['grid'][10][2], 128.0)
        with self.assertRaises(StateChangedError):
            self.prepare(deepcopy(self.jobs), capture=current)

    def test_int_and_float_grid_representation_are_not_reused(self):
        decoded = deepcopy(self.jobs)
        decoded[0]['grid'][0][2] = 120
        self.assertEqual(decoded[0]['grid'], self.owned.queue[0]['grid'])
        published = self.prepare(decoded)
        self.assertIsNot(published.queue[0]['grid'], self.owned.queue[0]['grid'])
        self.assertIs(type(published.queue[0]['grid'][0][2]), int)
        self.assertIs(type(self.owned.queue[0]['grid'][0][2]), float)

    def test_signed_zero_and_bool_int_in_preserved_cue_json_are_not_reused(self):
        # Unknown captured cue fields remain wire JSON; Python equality must not
        # hide a numeric representation change inside such preserved fields.
        jobs = deepcopy(self.jobs)
        jobs[0]['cues'][0]['captured_extension'] = [0.0, False]
        owned = admission.prepare_owned_queue(jobs, self.repository)
        captured = admission.capture_queue(owned)
        for extension in ([-0.0, False], [0.0, 0]):
            decoded = deepcopy(jobs)
            decoded[0]['cues'][0]['captured_extension'] = extension
            self.assertEqual(decoded[0]['cues'], owned.queue[0]['cues'])
            with self.subTest(extension=json.dumps(extension)):
                published = self.prepare(decoded, capture=captured)
                self.assertIsNot(published.queue[0]['cues'], owned.queue[0]['cues'])
                self.assertEqual(json.dumps(published.queue[0]['cues']), json.dumps(decoded[0]['cues']))

    def test_stable_job_ids_select_components_across_queue_reordering(self):
        decoded = list(reversed(deepcopy(self.jobs)))
        published = self.prepare(decoded)
        self.assertEqual([job['id'] for job in published.queue], [job['id'] for job in decoded])
        self.assertIs(published.queue[0]['grid'], self.owned.queue[1]['grid'])
        self.assertIs(published.queue[1]['grid'], self.owned.queue[0]['grid'])

    def test_an_arbitrary_or_forged_previous_capture_cannot_supply_observed_children(self):
        forged_owned = object.__new__(admission.OwnedPrepQueue)
        for name, value in dict(queue=self.owned.queue, repository=self.repository,
                repository_generation=self.repository.generation, area_generation=self.repository.area.generation,
                revision=self.owned.queue.revision, _issuance=object()).items():
            object.__setattr__(forged_owned, name, value)
        for previous in (self.owned.queue, self.jobs, SimpleNamespace(owned=self.owned, revision=0),
                         admission.QueueCapture(forged_owned, 0), replace(self.capture, revision=2)):
            with self.subTest(previous=type(previous).__name__), self.assertRaises(StateChangedError):
                self.prepare(deepcopy(self.jobs), capture=previous)
        self.assertTrue(admission.capture_current(self.capture))

    def test_mutated_previous_capture_is_refused_even_when_new_canonical_bytes_match_it(self):
        self.owned.queue[0]['error'] = 'Unsaved GUI drift'
        matching = deepcopy(self.owned.queue)
        before = json.dumps(matching)
        with self.assertRaises(StateChangedError):
            self.prepare(matching)
        self.assertEqual(json.dumps(matching), before)
        self.assertEqual(self.owned.queue[0]['error'], 'Unsaved GUI drift')

    def test_foreign_repository_or_generation_changes_refuse_instead_of_renewing_capture(self):
        other = StateRepository(self.root / 'other/library.json')
        with self.assertRaises(StateChangedError):
            admission.prepare_owned_queue(deepcopy(self.jobs), other, previous_capture=self.capture)
        self.repository.generation += 1
        with self.assertRaises(StateChangedError):
            self.prepare(deepcopy(self.jobs))
        self.assertFalse(admission.capture_current(self.capture))

    def test_mutation_during_observe_refuses_before_issuing_the_new_queue(self):
        original = admission.observe
        def changed(value):
            self.owned.queue[0]['grid'][5][2] = 122.0
            return original(value)
        decoded = deepcopy(self.jobs)
        before = json.dumps(decoded)
        with mock.patch.object(admission, 'observe', side_effect=changed):
            with self.assertRaises(StateChangedError):
                self.prepare(decoded)
        self.assertFalse(admission.capture_current(self.capture))
        self.assertEqual(json.dumps(decoded), before)

    def test_restore_during_observe_refuses_before_issuing_the_new_queue(self):
        original = admission.observe
        def restored(value):
            self.repository.generation += 1
            return original(value)
        with mock.patch.object(admission, 'observe', side_effect=restored):
            with self.assertRaises(StateChangedError):
                self.prepare(deepcopy(self.jobs))

    def test_observe_exception_after_borrowed_mutation_cannot_enter_plain_decode_fallback(self):
        self.repository.save({'settings': {prep_edits.KEY: self.jobs}})
        saved_bytes = self.repository.path.read_bytes()
        decoded = json.loads(json.dumps(self.jobs))
        decoded_bytes = json.dumps(decoded)
        def interrupted(_value):
            self.owned.queue[0]['grid'][5][2] = 122.0
            raise mutation_domain.MutationChanged('Borrowed child began mutating during attachment')
        with mock.patch.object(admission, 'observe', side_effect=interrupted):
            with self.assertRaises(StateChangedError) as caught:
                self.prepare(decoded)
        self.assertIs(type(caught.exception), StateChangedError)
        self.assertIsInstance(caught.exception.__cause__, mutation_domain.MutationChanged)
        self.assertFalse(admission.capture_current(self.capture))
        self.assertEqual(json.dumps(decoded), decoded_bytes)
        self.assertEqual(self.repository.path.read_bytes(), saved_bytes)

    def test_fresh_canonical_validation_and_duplicate_ids_precede_any_component_reuse(self):
        for variant in ('invalid-later-row', 'duplicate-job-id'):
            decoded = deepcopy(self.jobs)
            if variant == 'invalid-later-row':
                decoded[1]['grid'][0][2] = 0
            else:
                decoded[1]['id'] = decoded[0]['id']
            with self.subTest(variant=variant), mock.patch.object(admission, '_same_json',
                    side_effect=AssertionError('No reuse before complete validation')):
                with self.assertRaises(admission.PrepCaptureIneligible):
                    self.prepare(decoded)
        self.assertTrue(admission.capture_current(self.capture))

    def test_original_two_argument_route_still_detaches_all_raw_descendants(self):
        decoded = deepcopy(self.jobs)
        published = admission.prepare_owned_queue(decoded, self.repository)
        self.assertEqual(published.queue, decoded)
        self.assertIsNot(published.queue[0]['grid'], decoded[0]['grid'])
        self.assertIsNot(published.queue[0]['grid'], self.owned.queue[0]['grid'])
        self.assertIsInstance(published.queue[0]['grid'][0], mutation_domain.ObservedList)

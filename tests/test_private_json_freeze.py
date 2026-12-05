"""Private JSON freezing validates grammar without creating mutable owners."""
from copy import deepcopy
import json
import math
import unittest
from unittest import mock

from soundbox import mutation_domain as domain


class PrivateJsonFreeze(unittest.TestCase):
    def test_exact_json_scalars_numeric_representation_and_key_order_survive(self):
        values = [None, True, False, 0, 10**60, 128.0, -0.0, 'private']
        for value in values:
            with self.subTest(value=value):
                frozen = domain.freeze_private_json(value)
                self.assertIs(type(frozen), type(value))
                self.assertEqual(json.dumps(frozen), json.dumps(value))
        raw = {'last': -0.0, 'first': [True, 1, 1.0, None], 'empty': {}}
        frozen = domain.freeze_private_json(raw)
        self.assertEqual(list(frozen), list(raw))
        self.assertEqual(json.dumps(frozen, separators=(',', ':')),
                         json.dumps(raw, separators=(',', ':')))
        self.assertEqual(math.copysign(1, frozen['last']), -1)

    def test_shared_aliases_remain_shared_and_distinct_equal_containers_remain_distinct(self):
        shared = {'grid': [[1, 39, 128.0]]}
        other = deepcopy(shared)
        raw = {'A': shared, 'nested': [shared, other], 'row': shared['grid'][0]}
        frozen = domain.freeze_private_json(raw)
        self.assertIs(frozen['A'], frozen['nested'][0])
        self.assertIs(frozen['A']['grid'][0], frozen['row'])
        self.assertEqual(frozen['A'], frozen['nested'][1])
        self.assertIsNot(frozen['A'], frozen['nested'][1])
        self.assertIsNot(frozen['row'], frozen['nested'][1]['grid'][0])
        self.assertIs(type(frozen), domain.FrozenDict)
        self.assertIs(type(frozen['nested']), domain.FrozenList)

    def test_mutation_after_return_is_detached_and_frozen_deepcopy_retains_identity(self):
        raw = {'grid': [[1, 39, 128.0]], 'metadata': {'present': None}}
        frozen = domain.freeze_private_json(raw)
        raw['grid'][0][1] = 999
        raw['metadata']['new'] = 'later'
        self.assertEqual(frozen, {'grid': [[1, 39, 128.0]], 'metadata': {'present': None}})
        self.assertIs(deepcopy(frozen), frozen)
        self.assertIsNot(frozen['grid'][0], raw['grid'][0])
        with self.assertRaises(TypeError):
            frozen['grid'][0][1] = 1000

    def test_cycle_refusal_precedes_visited_alias_shortcuts_and_any_freezing(self):
        direct = {}
        direct['self'] = direct
        sequence = []
        sequence.append(sequence)
        outer = []
        shared = {'back': outer}
        outer.extend([shared, shared])
        for raw in (direct, sequence, outer):
            with self.subTest(kind=type(raw).__name__), \
                    mock.patch.object(domain, '_freeze', side_effect=AssertionError('Unvalidated cycle frozen')), \
                    self.assertRaises(ValueError):
                domain.freeze_private_json(raw)

    def test_invalid_types_keys_subclasses_and_nonfinite_values_never_reach_freeze(self):
        class DictChild(dict):
            pass

        class ListChild(list):
            pass

        class IntChild(int):
            pass

        class FloatChild(float):
            pass

        class StrChild(str):
            pass

        observed = domain.observe({'grid': [[1, 39, 128.0]]})
        frozen = observed.frozen_snapshot()
        values = [(), set(), b'bytes', object(), DictChild(a=1), ListChild([1]),
                  IntChild(1), FloatChild(1.0), StrChild('text'), {1: 'key'},
                  {StrChild('key'): 'value'}, float('nan'), float('inf'), float('-inf'),
                  {'valid': [[1, 39, 128.0]], 'late': {'bad': float('nan')}},
                  observed, frozen, {'nested': frozen['grid']}]
        for index, value in enumerate(values):
            with self.subTest(index=index, kind=type(value).__name__), \
                    mock.patch.object(domain, '_freeze', side_effect=AssertionError('Unvalidated data frozen')), \
                    self.assertRaises(ValueError):
                domain.freeze_private_json(value)

    def test_normal_plain_projection_creates_frozen_rows_without_observed_or_revision_objects(self):
        raw = {'grid': [[1, 39, 128.0], [2, 508, 128.0]], 'prepared': None}
        with mock.patch.object(domain, 'observe', side_effect=AssertionError('Created observed owner')), \
                mock.patch.object(domain, '_build', side_effect=AssertionError('Built observed descendants')), \
                mock.patch.object(domain, '_Revision', side_effect=AssertionError('Allocated mutable revision')):
            frozen = domain.freeze_private_json(raw)
        self.assertEqual(frozen, raw)
        self.assertIsNot(frozen, raw)
        for before, after in zip(raw['grid'], frozen['grid']):
            self.assertIs(type(after), domain.FrozenList)
            self.assertIsNot(after, before)
            self.assertFalse(hasattr(after, '_revision_node'))
        self.assertFalse(hasattr(frozen, '_revision_node'))

    def test_companion_accepts_trees_and_distinct_equal_containers_without_value_deduplication(self):
        raw = {'empty': {}, 'rows': [[1, 39, 128.0], [1, 39, 128.0]],
               'scalars': [None, True, 1, 1.0, -0.0, 'same', 'same']}
        frozen, alias_free = domain.freeze_private_json_with_alias_check(raw)
        self.assertIs(alias_free, True)
        self.assertEqual(json.dumps(frozen), json.dumps(raw))
        self.assertIsNot(frozen['rows'][0], frozen['rows'][1])
        self.assertIs(deepcopy(frozen), frozen)
        raw['rows'][0][1] = 1234
        self.assertEqual(frozen['rows'][0][1], 39)

    def test_companion_reports_every_mutable_alias_including_empty_unknown_fields(self):
        for shared in ([], {}, [[1, 39, 128.0]], {'nested': []}):
            with self.subTest(shared=shared):
                raw = {'known': shared, 'unknown': {'again': shared}}
                frozen, alias_free = domain.freeze_private_json_with_alias_check(raw)
                self.assertIs(alias_free, False)
                self.assertIs(frozen['known'], frozen['unknown']['again'])
                self.assertEqual(frozen, raw)
                self.assertEqual(domain.freeze_private_json(raw), frozen)

    def test_companion_keeps_validating_after_alias_and_rejects_later_invalid_or_cyclic_data(self):
        shared = []
        cycle = {}
        cycle['self'] = cycle
        for late in (float('nan'), {1: 'invalid key'}, object(), cycle):
            with self.subTest(kind=type(late).__name__), \
                    mock.patch.object(domain, '_freeze', side_effect=AssertionError('Invalid input frozen')), \
                    self.assertRaises(ValueError):
                domain.freeze_private_json_with_alias_check([shared, shared, late])

    def test_companion_uses_one_strict_validation_pass_and_no_observed_owners(self):
        shared = []
        raw = {'rows': [[1, 39, 128.0], [2, 508, 128.0]], 'extra': [shared, shared]}
        original = domain._validate_private_json
        entries = []

        def validate(value, active, visited):
            if type(value) in (dict, list):
                entries.append(id(value))
            return original(value, active, visited)

        with mock.patch.object(domain, '_validate_private_json', new=validate), \
                mock.patch.object(domain, 'observe', side_effect=AssertionError('Observed owner')), \
                mock.patch.object(domain, '_build', side_effect=AssertionError('Observed descendants')), \
                mock.patch.object(domain, '_Revision', side_effect=AssertionError('Mutable revision')):
            frozen, alias_free = domain.freeze_private_json_with_alias_check(raw)
        self.assertIs(alias_free, False)
        self.assertEqual(entries, [id(raw), id(raw['rows']), id(raw['rows'][0]),
                                  id(raw['rows'][1]), id(raw['extra']), id(shared), id(shared)])
        self.assertIs(frozen['extra'][0], frozen['extra'][1])
        self.assertIsNot(frozen['rows'][0], raw['rows'][0])

    def test_companion_refuses_nonplain_inputs_while_original_api_stays_independent(self):
        class DictChild(dict):
            pass

        for value in (DictChild(a=1), domain.observe({'x': []}),
                      domain.freeze_private_json({'x': []}), {'x': float('inf')}):
            with self.subTest(kind=type(value).__name__), self.assertRaises(ValueError):
                domain.freeze_private_json_with_alias_check(value)
        with mock.patch.object(domain, 'freeze_private_json_with_alias_check',
                               side_effect=AssertionError('Original API delegated')):
            self.assertEqual(domain.freeze_private_json({'x': [1, 2]}), {'x': [1, 2]})

"""Lossless raw CAS, display codecs and all-or-nothing metadata value preflight."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from soundbox import metadata_fields as fields, native_metadata_plan as text_plan
from soundbox import rekordbox_scalar_pilot as scalar
from soundbox import rekordbox_hot_cue_profile as analysed
from soundbox.rekordbox_write import WriteProofError


def profile(name):
    if name in ('title', 'artist'):
        return text_plan.UNICODE_PROFILE
    return {
        'album': fields.ALBUM_FIELD_PROFILE, 'genre': fields.GENRE_FIELD_PROFILE,
        'label': fields.LABEL_FIELD_PROFILE, 'year': fields.YEAR_FIELD_PROFILE,
        'release_date': fields.RELEASE_DATE_FIELD_PROFILE, 'comments': fields.COMMENTS_FIELD_PROFILE,
        'play_count': fields.PLAY_COUNT_FIELD_PROFILE, 'rating': fields.RATING_FIELD_PROFILE,
        'color': fields.COLOR_FIELD_PROFILE, 'hot_cue_auto_load': fields.HOT_CUE_AUTO_LOAD_FIELD_PROFILE,
        'key': fields.KEY_FIELD_PROFILE, 'lyricist': fields.LYRICIST_FIELD_PROFILE,
    }[name]


class MetadataFieldContracts(unittest.TestCase):
    def test_analysed_switch_codec_requires_explicit_profile_and_preserves_raw_noops(self):
        for before, display, after in (('on', 'On', 'on'), ('ON', 'On', 'ON'),
                                      ('', 'Off', ''), ('on', 'Off', ''), ('', 'On', 'ON')):
            prepared = fields.prepare_save_values({'hotCueAutoLoad': display},
                {'HotCueAutoLoad': before}, profiles={'hot_cue_auto_load': analysed.PROFILE})
            self.assertEqual(prepared['hot_cue_auto_load']['value'], after)
            self.assertEqual(prepared['hot_cue_auto_load']['raw_expected'], before)
        with self.assertRaises(WriteProofError):
            fields.prepare_save_values({'hotCueAutoLoad': 'Off'}, {'HotCueAutoLoad': 'ON'},
                                       profiles={'hot_cue_auto_load': analysed.PROFILE})
        with self.assertRaises(WriteProofError):
            fields.prepare_save_values({'hotCueAutoLoad': 'On'}, {'HotCueAutoLoad': ''},
                                       profiles={'hot_cue_auto_load': scalar.HOT_CUE_AUTO_LOAD_FIELD_PROFILE})

    def test_raw_observations_never_guess_missing_null_zero_or_display_types(self):
        for name in ('year', 'rating', 'play_count', 'color', 'hot_cue_auto_load', 'key', 'album', 'label'):
            column = fields.field_contract(name).column
            for raw in (None, '', 0, '0', 1, '1'):
                with self.subTest(field=name, raw=raw):
                    captured = fields.raw_value(name, {column: raw})
                    self.assertIs(type(captured), type(raw))
                    self.assertEqual(captured, raw)
            with self.assertRaises(WriteProofError):
                fields.raw_value(name, {})
            for raw in (True, False, 1.0, [], {}):
                with self.assertRaises(WriteProofError):
                    fields.raw_value(name, {column: raw})
        self.assertFalse(fields.same_raw(True, 1))
        self.assertFalse(fields.same_raw(1.0, 1))
        self.assertFalse(fields.same_raw('0', 0))
        self.assertFalse(fields.same_raw(None, ''))
        self.assertTrue(fields.same_raw('', ''))

    def test_presentation_does_not_turn_unknown_switch_values_into_off_or_hide_zero(self):
        for raw, display in ((None, ''), ('', 'Off'), ('on', 'On'), ('ON', 'On'), ('off', 'off'), ('On', 'On'), (0, '0')):
            self.assertEqual(fields.display_value('hot_cue_auto_load', raw), display)
        for name in ('year', 'rating', 'play_count'):
            self.assertEqual(fields.display_value(name, 0), '0')
            self.assertEqual(fields.display_value(name, None), '')
        self.assertEqual(fields.display_value('key', '700', related_text='Am / 8A'), 'Am / 8A')
        self.assertEqual(fields.display_value('color', '7', related_text='Blue'), 'Blue')
        self.assertEqual(fields.raw_value('key', {'KeyID': '700'}), '700')

    def test_all_measured_scalar_references_round_trip_with_the_original_raw_types(self):
        filenames = ('scalar', 'release-date', 'comments', 'play-count', 'rating', 'color',
                     'hot-cue-auto-load', 'key', 'lyricist')
        root = Path(__file__).parent / 'fixtures'
        for filename in filenames:
            document = json.loads((root / f'native-{filename}-pilot-688.json').read_text())
            for case in document['cases']:
                name = case['field']
                contract = fields.field_contract(name)
                before, after = case['target_before'][contract.column], case['target_after'][contract.column]
                # Catalog controls submit currentData (raw ID), not itemText.
                display = fields.display_value(name, after)
                with self.subTest(field=name, raw=after):
                    prepared = fields.prepare_save_values({contract.editor: display}, case['target_before'],
                                                         profiles={name: profile(name)})
                    value = prepared[name]
                    self.assertTrue(fields.same_raw(value['raw_expected'], before))
                    self.assertTrue(fields.same_raw(value['value'], after))
                    # The independently bounded scalar request consumes precisely
                    # the same values; no journal reconstruction is widened.
                    scalar.validate_request(dict(operation_id='a' * 32, library_id='123', track_id='1',
                        track_uuid='00000000-0000-4000-8000-000000000001', path='/synthetic/song.wav',
                        field=name, expected=value['expected'], value=value['value'],
                        timestamp=case['target_after']['updated_at']))

    def test_integer_editors_accept_canonical_text_only_and_do_not_expand_measured_ranges(self):
        for name, good in (('year', '2026'), ('play_count', '2'), ('rating', '5')):
            contract = fields.field_contract(name)
            decoded = fields.decode_editor_changes({contract.editor: good}, profiles={name: profile(name)})
            self.assertIs(type(decoded[name]), int)
            for bad in ('', '0', '01', '+1', '-1', '1.0', ' 1', '1 ', '１', '١', True, 1, 1.0, None):
                with self.subTest(field=name, bad=bad), self.assertRaises(WriteProofError):
                    fields.decode_editor_changes({contract.editor: bad}, profiles={name: profile(name)})
        for name, bad in (('year', '10000'), ('play_count', '3'), ('rating', '255')):
            with self.assertRaises(WriteProofError):
                fields.decode_editor_changes({fields.field_contract(name).editor: bad}, profiles={name: profile(name)})

    def test_key_and_color_display_aliases_cannot_become_native_ids(self):
        for name, good, bads in (('key', '700', ('Am', '8A', 'Am / 8A', '0700', '0', '')),
                                 ('color', '7', ('Blue', '07', '0', '9', ''))):
            self.assertEqual(fields.decode_editor_changes({name: good}, profiles={name: profile(name)}), {name: good})
            for bad in bads:
                with self.subTest(field=name, bad=bad), self.assertRaises(WriteProofError):
                    fields.decode_editor_changes({name: bad}, profiles={name: profile(name)})

    def test_exact_switch_directions_round_trip_but_null_literal_off_and_boolean_predecessors_refuse(self):
        for before, display, after in (('on', 'On', 'on'), ('on', 'Off', '')):
            result = fields.prepare_save_values({'hotCueAutoLoad': display}, {'HotCueAutoLoad': before},
                                               profiles={'hot_cue_auto_load': profile('hot_cue_auto_load')})
            self.assertEqual(result['hot_cue_auto_load']['value'], after)
            self.assertEqual(result['hot_cue_auto_load']['raw_expected'], before)
        for bad in (None, True, False, 'Off', 'off', 'ON', 0, ''):
            with self.assertRaises(WriteProofError):
                fields.prepare_save_values({'hotCueAutoLoad': 'On'}, {'HotCueAutoLoad': bad},
                                           profiles={'hot_cue_auto_load': profile('hot_cue_auto_load')})

    def test_analysed_native_checkbox_presentation_preserves_exact_raw_and_does_not_expand_bare_profile(self):
        reference = json.loads((Path(__file__).parent / 'fixtures' /
            'native-hot-cue-auto-load-analysed-688.json').read_bytes())
        cases = reference['cases']
        self.assertEqual([(case['target_before']['HotCueAutoLoad'], case['target_after']['HotCueAutoLoad'])
                          for case in cases], [('on', ''), ('', 'ON')])
        self.assertEqual(cases[0]['target_after'], cases[1]['target_before'])
        for case in cases:
            for side in ('target_before', 'target_after'):
                target = case[side]
                raw = fields.raw_value('hot_cue_auto_load', target)
                self.assertEqual(fields.display_value('hot_cue_auto_load', raw), 'Off' if raw == '' else 'On')
                self.assertEqual(fields.raw_value('hot_cue_auto_load', target), raw)
                self.assertEqual(target['Analysed'], 105)
            self.assertEqual(case['counter_after'], case['counter_before'] + 2)
            self.assertEqual(int(case['target_after']['TrackInfoUpdated']), int(case['target_before']['TrackInfoUpdated']) + 1)
            self.assertEqual(case['target_after']['DeliveryControl'], case['target_before']['DeliveryControl'])
        with self.assertRaises(WriteProofError):
            fields.prepare_save_values({'hotCueAutoLoad': 'Off'}, cases[1]['target_after'],
                profiles={'hot_cue_auto_load': profile('hot_cue_auto_load')})

    def test_related_names_retain_independent_raw_identity_and_field_specific_blank_rules(self):
        for name, raw in (('album', ''), ('label', None), ('genre', '10'), ('album', '10'), ('label', '10')):
            observations = {fields.field_contract(name).column: raw}
            result = fields.prepare_save_values({name: 'New name'}, observations, profiles={name: profile(name)},
                                               related_names={name: 'Old name'})
            self.assertTrue(fields.same_raw(result[name]['raw_expected'], raw))
            self.assertEqual(result[name]['expected'], '' if raw in (None, '') else 'Old name')
        for name, raw in (('album', None), ('label', ''), ('genre', None), ('genre', ''), ('genre', '0')):
            with self.subTest(field=name, raw=raw), self.assertRaises(WriteProofError):
                fields.prepare_save_values({name: 'New name'}, {fields.field_contract(name).column: raw},
                                           profiles={name: profile(name)})
        with self.assertRaises(WriteProofError):
            fields.prepare_save_values({'album': 'New name'}, {'AlbumID': '10'}, profiles={'album': profile('album')})

    def test_complete_date_and_ascii_text_boundaries_do_not_inherit_title_unicode_scope(self):
        for name, editor, bads in (
            ('release_date', 'releaseDate', ('', '2026', '2026-12', '2026-2-1', '2026-02-30', '20261202')),
            ('comments', 'comments', ('', 'Café', 'line\nbreak', ' padded ', 'tab\tvalue')),
            ('lyricist', 'lyricist', ('', 'Café', 'line\nbreak', ' padded ')),
            ('album', 'album', ('', 'Café')), ('genre', 'genre', ('', 'Café')), ('label', 'label', ('', 'Café')),
        ):
            for bad in bads:
                with self.subTest(field=name, bad=bad), self.assertRaises(WriteProofError):
                    fields.decode_editor_changes({editor: bad}, profiles={name: profile(name)})
        self.assertEqual(fields.decode_editor_changes({'title': 'Café'}, profiles={'title': profile('title')}),
                         {'title': 'Café'})

    def test_each_field_needs_its_own_explicit_profile_including_related_artist_vs_album(self):
        samples = {'title': 'Title', 'artist': 'Artist', 'album': 'Album', 'genre': 'Genre', 'label': 'Label',
                   'year': '2026', 'release_date': '2026-12-02', 'comments': 'Comments', 'play_count': '2',
                   'rating': '5', 'color': '7', 'hot_cue_auto_load': 'Off', 'key': '700', 'lyricist': 'Lyricist'}
        for name, value in samples.items():
            editor = fields.field_contract(name).editor
            for supplied in (None, '', profile('album') if name != 'album' else text_plan.ALBUM_PROFILE):
                with self.subTest(field=name, profile=supplied), self.assertRaises(WriteProofError):
                    fields.decode_editor_changes({editor: value}, profiles={name: supplied})

    def test_legacy_title_artist_predecessors_keep_their_original_request_framing(self):
        for old in ('', 'Café', ' padded ', 'x' * 256):
            result = fields.prepare_save_values({'title': 'New title'}, {'Title': old},
                                               profiles={'title': text_plan.LOCAL_PROFILE})
            self.assertEqual(result['title']['expected'], old)
            self.assertEqual(result['title']['raw_expected'], old)
            result = fields.prepare_save_values({'artist': 'New artist'}, {'ArtistID': '10'},
                profiles={'artist': text_plan.LOCAL_PROFILE}, related_names={'artist': old})
            self.assertEqual(result['artist']['expected'], old)

    def test_a_bad_last_field_or_predecessor_refuses_the_whole_mixed_save_without_mutating_inputs(self):
        changes = {'title': 'New title', 'year': '2026', 'rating': '4', 'hotCueAutoLoad': 'Off', 'album': 'New album'}
        observations = dict(Title='Old title', ReleaseYear=0, Rating=0, HotCueAutoLoad='on', AlbumID='')
        profiles = {name: profile(name) for name in ('title', 'year', 'rating', 'hot_cue_auto_load', 'album')}
        before = deepcopy((changes, observations, profiles))
        prepared = fields.prepare_save_values(changes, observations, profiles=profiles)
        self.assertEqual(list(prepared), ['title', 'year', 'rating', 'hot_cue_auto_load', 'album'])
        self.assertEqual((prepared['year']['value'], prepared['rating']['value']), (2026, 4))
        for bad_changes, bad_raw in (({**changes, 'publishInfo': 'On'}, observations),
                                     ({**changes, 'album': 'Unicode café'}, observations),
                                     (changes, {**observations, 'AlbumID': None}),
                                     (changes, {**observations, 'Rating': '0'})):
            with self.assertRaises(WriteProofError):
                fields.prepare_save_values(bad_changes, bad_raw, profiles=profiles)
        self.assertEqual((changes, observations, profiles), before)


if __name__ == '__main__':
    unittest.main()

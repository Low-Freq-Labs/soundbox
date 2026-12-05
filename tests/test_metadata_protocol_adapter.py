"""Literal ordinary/historical request frames and closed protocol ownership."""
from copy import deepcopy
import unittest

from soundbox import rekordbox_metadata_field_store as fields
from soundbox import rekordbox_metadata_store as text
from soundbox import rekordbox_album_pilot as album, rekordbox_genre_pilot as genre
from soundbox import rekordbox_label_pilot as label, rekordbox_scalar_pilot as scalar
from soundbox import rekordbox_hot_cue_profile as analysed
from soundbox.rekordbox_write import WriteProofError


IDENTITY = dict(operation_id='a' * 32, library_id='123', track_id='1',
    track_uuid='00000000-0000-4000-8000-000000000001', path='/synthetic/song.wav',
    timestamp='2026-12-03 01:59:01.369 +00:00')
SEED_UUID = '00000000-0000-4000-8000-000000000600'
PRIOR_UUID = '00000000-0000-4000-8000-000000000500'


def literal_frames():
    """Build the ordinary wrapper from independently specified historical frames."""
    year = dict(IDENTITY, field='year', expected=0, value=2026)
    title = dict(IDENTITY, field='title', expected='Before', value='After',
                 artist_seed=None, artist_pins={})
    artist = dict(IDENTITY, field='artist', expected='Old', value='New',
        artist_seed=dict(ID='600', UUID=SEED_UUID, timestamp='2026-12-03 01:59:01.368 +00:00'),
        artist_pins={'500': PRIOR_UUID, '600': SEED_UUID})
    album_frame = dict(IDENTITY, field='album', expected='Old', value='New',
        album_seed=dict(ID='600', UUID=SEED_UUID, created_at='2026-12-03 01:59:01.368 +00:00',
                        updated_at='2026-12-03 01:59:01.368 +00:00'),
        album_pins={'500': PRIOR_UUID, '600': SEED_UUID})
    color = dict(IDENTITY, field='color', expected='0', value='7')
    old_switch = dict(IDENTITY, field='hot_cue_auto_load', expected='on', value='')
    new_switch = dict(IDENTITY, field='hot_cue_auto_load', expected='', value='ON')
    return (
        ('integer', dict(year, raw_expected=0), year),
        ('text', dict(title, raw_expected='Before'), title),
        ('artist', dict(artist, raw_expected='500'), artist),
        ('album', dict(album_frame, raw_expected='500'), album_frame),
        ('catalog', dict(color, raw_expected='0',
            catalog_expected=[{'ID': '7', 'rb_local_deleted': 0, 'Commnt': 'Blue'}]), color),
        ('bare-switch', dict(old_switch, raw_expected='on'), old_switch),
        ('analysed-switch', dict(new_switch, raw_expected='',
            format=analysed.REQUEST_FORMAT, profile=analysed.PROFILE), new_switch),
    )


class OrdinaryProtocolAdapter(unittest.TestCase):
    def adapters(self):
        return fields.protocol_request, fields._inner

    def test_literal_full_historical_frames_preserve_all_nonwrapper_values_and_types(self):
        for name, ordinary, historical in literal_frames():
            fields.validate_request(ordinary)
            before = deepcopy(ordinary)
            for adapter in self.adapters():
                with self.subTest(frame=name, adapter=adapter.__name__):
                    actual = adapter(ordinary)
                    self.assertEqual(actual, historical)
                    self.assertEqual({key: type(value) for key, value in actual.items()},
                                     {key: type(value) for key, value in historical.items()})
                    self.assertEqual(ordinary, before)
                    self.assertIsNot(actual, ordinary)

    def test_unknown_keys_remain_visible_for_each_historical_closed_validator(self):
        for name, ordinary, historical in literal_frames():
            changed = dict(ordinary, future_unknown={'opaque': 'preserve for refusal'})
            for adapter in self.adapters():
                with self.subTest(frame=name, adapter=adapter.__name__):
                    self.assertEqual(adapter(changed), dict(historical,
                        future_unknown={'opaque': 'preserve for refusal'}))
            with self.subTest(frame=name), self.assertRaises(WriteProofError):
                fields.validate_request(changed)

    def test_incomplete_capture_framing_is_projected_without_early_protocol_validation(self):
        frames = (
            ({'field': 'year', 'raw_expected': 0}, {'field': 'year'}),
            ({'field': 'hot_cue_auto_load', 'raw_expected': 'on', 'value': ''},
             {'field': 'hot_cue_auto_load', 'value': ''}),
            ({'field': 'hot_cue_auto_load', 'raw_expected': '', 'value': 'ON',
              'format': analysed.REQUEST_FORMAT, 'profile': analysed.PROFILE},
             {'field': 'hot_cue_auto_load', 'value': 'ON'}),
        )
        for ordinary, historical in frames:
            for adapter in self.adapters():
                with self.subTest(frame=ordinary, adapter=adapter.__name__):
                    self.assertEqual(adapter(ordinary), historical)

    def test_unknown_or_mixed_v2_markers_never_enter_a_historical_profile(self):
        ordinary = literal_frames()[-1][1]
        for changes in ({'profile': scalar.HOT_CUE_AUTO_LOAD_FIELD_PROFILE}, {'format': 'unknown'},
                        {'field': 'year'}, {'profile': None}, {'format': True}):
            for adapter in self.adapters():
                with self.subTest(changes=changes, adapter=adapter.__name__), self.assertRaises(WriteProofError):
                    adapter({**ordinary, **changes})
        for remove in ('format', 'profile'):
            changed = {key: value for key, value in ordinary.items() if key != remove}
            for adapter in self.adapters():
                with self.subTest(missing=remove, adapter=adapter.__name__), self.assertRaises(WriteProofError):
                    adapter(changed)

    def test_raw_cas_types_and_switch_case_remain_strict_after_projection(self):
        year = literal_frames()[0][1]
        for raw in (False, True, 0.0, '0', None, ''):
            with self.subTest(raw=raw), self.assertRaises(WriteProofError):
                fields.validate_request({**year, 'raw_expected': raw})
        new_switch = literal_frames()[-1][1]
        for changes in ({'expected': 'ON', 'raw_expected': 'ON', 'value': ''},
                        {'expected': '', 'raw_expected': '', 'value': 'on'},
                        {'expected': None, 'raw_expected': None}):
            with self.subTest(changes=changes), self.assertRaises(WriteProofError):
                fields.validate_request({**new_switch, **changes})

    def test_bare_reverse_projection_preserves_historical_reconstruction_without_ordinary_admission(self):
        reverse = dict(IDENTITY, field='hot_cue_auto_load', expected='', value='on', raw_expected='')
        historical = dict(IDENTITY, field='hot_cue_auto_load', expected='', value='on')
        for adapter in self.adapters():
            self.assertEqual(adapter(reverse), historical)
        scalar.validate_request(historical)
        with self.assertRaises(WriteProofError):
            fields.validate_request(reverse)

    def test_public_protocol_lookup_retains_original_module_and_text_owner_identities(self):
        self.assertIs(fields.protocol_for('title'), fields.protocol_for('artist'))
        self.assertIs(fields.protocol_for('title'), fields._text_protocol)
        for field, expected in (('album', album), ('genre', genre), ('label', label),
                                ('year', scalar), ('hot_cue_auto_load', scalar)):
            with self.subTest(field=field):
                self.assertIs(fields.protocol_for(field), expected)
        self.assertIs(fields.protocol_for('hot_cue_auto_load', profile=analysed.PROFILE), analysed)
        for field, profile in fields.PROFILE_PAIRS:
            owner = fields.protocol_for(field, profile=profile)
            self.assertTrue(all(callable(getattr(owner, name))
                for name in ('validate_request', 'snapshot', 'plan', 'value', 'apply_rows')))
        self.assertIs(fields.protocol_for('title').validate_request, fields._TextProtocol.validate_request)
        self.assertIsNot(fields.protocol_for('title').validate_request, text.validate_request)

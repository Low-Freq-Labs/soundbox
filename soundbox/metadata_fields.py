"""Raw/display contracts for the separately measured native metadata fields.

Codecs and value validation are pure preflight, never source permission. Related
row eligibility, identity seeds, clocks and full-row CAS still belong to each
native protocol. Missing observations are not NULL; display text is never CAS.
"""
from dataclasses import dataclass
from datetime import date

from . import native_metadata_plan as text_plan
from . import rekordbox_hot_cue_profile as analysed_switch
from . import rekordbox_ordinary_scalar as ordinary
from . import rekordbox_ordinary_related as related
from .rekordbox_metadata_pilot import (
    ALBUM_FIELD_PROFILE, GENRE_FIELD_PROFILE, LABEL_FIELD_PROFILE,
    YEAR_FIELD_PROFILE, RELEASE_DATE_FIELD_PROFILE, COMMENTS_FIELD_PROFILE,
    PLAY_COUNT_FIELD_PROFILE, RATING_FIELD_PROFILE, COLOR_FIELD_PROFILE,
    HOT_CUE_AUTO_LOAD_FIELD_PROFILE, KEY_FIELD_PROFILE, LYRICIST_FIELD_PROFILE,
)
from .rekordbox_write import WriteProofError
from .rekordbox_metadata_store import _native_id


@dataclass(frozen=True)
class Field:
    name: str
    editor: str
    column: str
    profiles: frozenset[str]
    encoding: str = 'text'


FIELDS = (
    Field('title', 'title', 'Title', text_plan.PROFILES),
    Field('artist', 'artist', 'ArtistID', text_plan.PROFILES, 'related'),
    Field('album', 'album', 'AlbumID', frozenset((ALBUM_FIELD_PROFILE, related.PROFILE)), 'related'),
    Field('genre', 'genre', 'GenreID', frozenset((GENRE_FIELD_PROFILE, related.PROFILE)), 'related'),
    Field('label', 'label', 'LabelID', frozenset((LABEL_FIELD_PROFILE, related.PROFILE)), 'related'),
    Field('year', 'year', 'ReleaseYear', frozenset((YEAR_FIELD_PROFILE, ordinary.PROFILE)), 'integer'),
    Field('release_date', 'releaseDate', 'ReleaseDate', frozenset((RELEASE_DATE_FIELD_PROFILE,))),
    Field('comments', 'comments', 'Commnt', frozenset((COMMENTS_FIELD_PROFILE, ordinary.PROFILE))),
    Field('play_count', 'playCount', 'DJPlayCount', frozenset((PLAY_COUNT_FIELD_PROFILE,)), 'integer'),
    Field('rating', 'rating', 'Rating', frozenset((RATING_FIELD_PROFILE, ordinary.PROFILE)), 'integer'),
    Field('color', 'color', 'ColorID', frozenset((COLOR_FIELD_PROFILE, ordinary.PROFILE)), 'catalog'),
    Field('hot_cue_auto_load', 'hotCueAutoLoad', 'HotCueAutoLoad',
          frozenset((HOT_CUE_AUTO_LOAD_FIELD_PROFILE, analysed_switch.PROFILE)), 'switch'),
    Field('key', 'key', 'KeyID', frozenset((KEY_FIELD_PROFILE, ordinary.PROFILE)), 'catalog'),
    Field('lyricist', 'lyricist', 'Lyricist', frozenset((LYRICIST_FIELD_PROFILE,))),
)
_BY_NAME = {field.name: field for field in FIELDS}
_BY_EDITOR = {field.editor: field for field in FIELDS}


def field_contract(name):
    if type(name) is not str or name not in _BY_NAME:
        raise WriteProofError('This field has no measured native metadata contract')
    return _BY_NAME[name]


def related_uuid_column(name):
    if field_contract(name).encoding != 'related':
        raise WriteProofError('This metadata field has no related UUID observation')
    return 'djmd' + name.capitalize() + '.UUID'


def _profile(field, profile):
    if type(profile) is not str or profile not in field.profiles:
        raise WriteProofError('Metadata field exceeds its independently measured profile')


def raw_value(name, observations):
    """Return only an actual observed cell, preserving its exact scalar type."""
    column = field_contract(name).column
    if type(observations) is not dict or column not in observations:
        raise WriteProofError('The raw native metadata cell is unavailable; refresh before saving')
    value = observations[column]
    if value is not None and type(value) not in (str, int):
        raise WriteProofError('Unsupported raw native metadata type')
    return value


def same_raw(left, right):
    """Python's True == 1 / 1.0 == 1 is not native scalar identity."""
    return type(left) is type(right) and left == right


def display_value(name, raw, *, related_text=None):
    """Encode an observation for presentation, without admitting it for writes.

    Related names/captions are supplied separately from their raw foreign keys.
    Native On spellings share presentation only; raw CAS and write profiles
    remain exact. Unknown switch strings must not masquerade as Off.
    """
    field = field_contract(name)
    if raw is not None and type(raw) not in (str, int):
        raise WriteProofError('Unsupported raw native metadata type')
    if field.encoding in ('related', 'catalog'):
        if related_text is not None and type(related_text) is not str:
            raise WriteProofError('Invalid native related display text')
        return related_text if related_text is not None else ('' if raw is None else str(raw))
    if field.encoding == 'switch':
        if type(raw) is str and raw in ('', 'on', 'ON'):
            return 'Off' if raw == '' else 'On'
    return '' if raw is None else str(raw)


def _year(value, *, expected=False):
    if type(value) is not int or not (0 if expected else 1) <= value <= 9999:
        raise WriteProofError('Year pilot requires an exact native integer; clearing is unmeasured')


def _release_date(value, *, expected=False):
    if type(value) is not str or len(value) != 10:
        raise WriteProofError('Release Date pilot requires a complete native calendar date')
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise WriteProofError('Invalid native Release Date') from exc
    if parsed.isoformat() != value:
        raise WriteProofError('Release Date pilot requires canonical YYYY-MM-DD')


def _comments(value, *, expected=False):
    if type(value) is not str:
        raise WriteProofError('Comments pilot requires exact native text')
    text_plan._text(value, empty=expected)


def _play_count(value, *, expected=False):
    if type(value) is not int or not (0 if expected else 1) <= value <= 2:
        raise WriteProofError('DJ Play Count pilot admits only exact approved small integers; reset is unmeasured')


def _rating(value, *, expected=False):
    if type(value) is not int or not (0 if expected else 1) <= value <= 5:
        raise WriteProofError('Rating pilot requires exact native star integers; clearing is unmeasured')


def _color_id(value, *, expected=False):
    if type(value) is not str or value not in tuple(str(x) for x in range(0 if expected else 1, 9)):
        raise WriteProofError('Color pilot requires a native catalog ID string; clearing is unmeasured')


def _hot_cue_auto_load(value, *, expected=False):
    if type(value) is not str or value not in ('', 'on'):
        raise WriteProofError('Hot Cue Auto Load requires its exact native switch strings')


def _key_id(value, *, expected=False):
    if expected and type(value) is str and value == '0':
        return
    _native_id(value)


def _lyricist(value, *, expected=False):
    if type(value) is not str:
        raise WriteProofError('Lyricist pilot requires exact native text')
    text_plan._text(value, empty=expected)


# Existing scalar profiles keep their exact validators and journal meanings.
SCALAR_VALIDATORS = {
    'year': _year, 'release_date': _release_date, 'comments': _comments,
    'play_count': _play_count, 'rating': _rating, 'color': _color_id,
    'hot_cue_auto_load': _hot_cue_auto_load, 'key': _key_id, 'lyricist': _lyricist,
}


def validate_value(name, value, *, profile, expected=False):
    """Validate protocol values; related protocols still require raw ID CAS."""
    field = field_contract(name)
    _profile(field, profile)
    if profile == ordinary.PROFILE:
        ordinary.validate_value(name, value, expected=expected)
    elif profile == related.PROFILE:
        related.validate_value(name, value, expected=expected)
    elif expected and name in ('title', 'artist'):
        # Historical requests frame the captured predecessor independently of
        # the desired text profile. An empty/Unicode/padded prior Title must not
        # acquire new desired-value restrictions when old requests reconstruct.
        if type(value) is not str or len(value) > 4096 or '\0' in value:
            raise WriteProofError('Invalid captured native metadata text')
    elif name in SCALAR_VALIDATORS:
        if name == analysed_switch.FIELD and profile == analysed_switch.PROFILE:
            analysed_switch.validate_value(value)
        else:
            SCALAR_VALIDATORS[name](value, expected=expected)
    else:
        # Artist/title legacy profiles and their reset behavior stay separate
        # from the new bare ASCII related-row profiles.
        unicode = profile in (text_plan.UNICODE_PROFILE, text_plan.RETIREMENT_PROFILE, text_plan.ALBUM_PROFILE)
        text_plan._text(value, empty=(name == 'artist' or expected and name in ('album', 'label')),
                        unicode=unicode)


def decode_editor_changes(changes, *, profiles, raw_predecessors=None):
    """Decode a complete Save before returning any intent.

    Title/Artist values here are resolved native intentions. Their existing
    editor reset gestures must first resolve frozen automatic origins in the
    controller; an empty Artist passed here is a literal native clear.
    Profiles are explicit protocol choices, not permissions. Catalog controls
    submit their selected raw ID, never their label or musical-key alias. This
    is value preflight only: no queue/overlay publication or source mutation.
    """
    if type(changes) is not dict or not changes or type(profiles) is not dict:
        raise WriteProofError('A complete metadata Save and explicit field profiles are required')
    result = {}
    for editor, value in changes.items():
        if type(editor) is not str or editor not in _BY_EDITOR:
            raise WriteProofError('Those metadata fields need their separate native save profile')
        field = _BY_EDITOR[editor]
        if type(value) is not str or '\0' in value or len(value) > 4096:
            raise WriteProofError('Invalid metadata editor value')
        if field.encoding == 'integer':
            if value == '' and profiles.get(field.name) == ordinary.PROFILE:
                value = '0'
            if not value.isascii() or not value.isdecimal() or len(value) > 10 or str(int(value)) != value:
                raise WriteProofError('Metadata integer display must be canonical decimal text')
            value = int(value)
        elif field.encoding == 'switch':
            if value not in ('On', 'Off'):
                raise WriteProofError('Invalid Hot Cue Auto Load display value')
            if profiles.get(field.name) == analysed_switch.PROFILE:
                if type(raw_predecessors) is not dict or field.name not in raw_predecessors:
                    raise WriteProofError('Analysed switch encoding needs its exact raw predecessor')
                value = analysed_switch.encode_switch(value, raw_predecessors[field.name])
            else:
                value = 'on' if value == 'On' else ''
        validate_value(field.name, value, profile=profiles.get(field.name))
        result[field.name] = value
    return result


def prepare_save_values(changes, observations, *, profiles, related_names=None, causal_values=None):
    """Preflight every desired value and raw predecessor, or refuse the whole Save.

    Related protocols compare names today; carry the independently observed raw
    FK alongside that name for later exact identity/CAS binding. No missing cell
    or unknown related name is reconstructed from a displayed row or overlay.
    Full row/profile planning and durable queue admission must follow before SQL.
    """
    causal_values = {} if causal_values is None else causal_values
    if type(causal_values) is not dict:
        raise WriteProofError('Metadata causal values require their exact latest field predecessors')
    raw_predecessors = {}
    if type(changes) is dict:
        for editor in changes:
            field = _BY_EDITOR.get(editor)
            if field is not None:
                raw_predecessors[field.name] = causal_values.get(field.name, raw_value(field.name, observations))
    decoded = decode_editor_changes(changes, profiles=profiles, raw_predecessors=raw_predecessors)
    related_names = {} if related_names is None else related_names
    if type(related_names) is not dict:
        raise WriteProofError('Observed related metadata names are required')
    result = {}
    for name, value in decoded.items():
        field = field_contract(name)
        raw = raw_value(name, observations)
        expected = raw
        if field.encoding == 'related':
            ordinary_related = profiles[name] == related.PROFILE
            empty = related.empty_raw(name, raw) if ordinary_related else raw in (None, '')
            if not empty:
                _native_id(raw)
                if name not in related_names or type(related_names[name]) is not str:
                    raise WriteProofError('The related native name is unavailable; refresh before saving')
                expected = related_names[name]
            else:
                expected = ''
            if not ordinary_related and (name == 'album' and raw is None or name == 'genre' and raw in (None, '')
                    or name == 'label' and raw == ''):
                raise WriteProofError('The raw related predecessor is outside its measured profile')
            if ordinary_related:
                related.validate_predecessor(name, expected, raw)
        validate_value(name, expected, profile=profiles[name], expected=True)
        if name == analysed_switch.FIELD and profiles[name] == analysed_switch.PROFILE:
            analysed_switch.validate_transition(raw_predecessors[name], value, allow_noop=True)
        elif name == 'hot_cue_auto_load' and value == 'on' and not same_raw(raw, value):
            # The bare reference measures Off only. The independently observed
            # analysed checkbox writes uppercase ON; it cannot validate a bare
            # lowercase On transition. Same-value readback remains harmless.
            raise WriteProofError('Hot Cue Auto Load On needs its separately measured native profile')
        result[name] = dict(profile=profiles[name], raw_expected=raw, expected=expected, value=value)
    return result

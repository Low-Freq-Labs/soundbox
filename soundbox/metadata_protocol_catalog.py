"""Package metadata semantics; exact user/library permission is separate.

The retained native writes establish the individual field and bookkeeping laws.
Ordinary scalar profiles parameterize those laws with the common native setter
and existing analysed-row machinery. This is not a claim of new native reopen
tests for every value, nor permission to borrow another user's authority.
"""
from dataclasses import asdict, dataclass
import hashlib
import json

from .rekordbox_write import WriteProofError


APPLICATION_VERSION = '6.8.8.0308'
PROPERTY_VERSION = '6000'
SCHEMA_SHA256 = 'c3255e959e179e46cd15e6ae2da50543427c03c8399b11b7a6809515f06e8c08'
FIELDS = ('album', 'genre', 'year', 'comments', 'rating', 'label', 'color', 'key')

# Compact accepted native source-write/reopen witnesses contain no user data.
_NATIVE_WITNESSES = {
    'title': '8cb5ef2915cda5f5a8ecacf28204601b0db424f6d08fed0917891faf76e1f37e',
    'artist': '8cb5ef2915cda5f5a8ecacf28204601b0db424f6d08fed0917891faf76e1f37e',
    'album': '3b24249d31ddee58bc1a1ef3ce8830cbe8e8d0de1bbe3754e5e78a6ca3fdd006',
    'genre': 'dc8e5649eb0bb3cdd3dcfd2379b12a3c7383905de0efc1658405f35f8553b7e1',
    'year': '8b34fdf8e78f810197a9b352c354b552c9c5768ed56ef3f871920b33b39e5a5e',
    'comments': '237fd5377979ff0cac091aa4d4c674de1981e1c38487c8de7a52fa73954c95b4',
    'rating': '00e7292f84c71719d03a04a3d0d638d819197a75de3f0dd1e2e362dcfea41064',
    'label': '1e669e7cb78533e3a56d4776f08210428d60411ef85c5e028015232b24a91990',
    'color': 'e7b221370a414ef5d830b1622c17303afa8689381d4573074244a3cbfba0e882',
    'key': 'bd7b777f7812e847b801add24e4e16316f7278a2360ce0b61912859e34b68b1c',
}


@dataclass(frozen=True)
class ProtocolQualification:
    field: str
    profile: str
    application_version: str
    property_version: str
    schema_sha256: str
    native_witness: str
    semantics: str

    @property
    def digest(self):
        raw = json.dumps(asdict(self), sort_keys=True, separators=(',', ':')).encode()
        return hashlib.sha256(raw).hexdigest()


def qualified_pairs():
    from . import rekordbox_metadata_field_store as native
    from . import rekordbox_ordinary_scalar as ordinary
    from . import rekordbox_ordinary_related as related
    from . import rekordbox_ordinary_text as text
    return (tuple((name, native.profile_for(name)) for name in FIELDS)
            + tuple((name, ordinary.PROFILE) for name in ordinary.FIELDS)
            + tuple((name, related.PROFILE) for name in related.FIELDS)
            + tuple((name, text.PROFILE) for name in text.FIELDS))


def qualification_for(field, profile):
    from . import rekordbox_metadata_field_store as native
    from . import rekordbox_ordinary_scalar as ordinary
    from . import rekordbox_ordinary_related as related
    from . import rekordbox_ordinary_text as text
    if (field, profile) not in qualified_pairs():
        raise WriteProofError('This metadata field/profile is outside the supported package scope')
    native.validate_profile(field, profile)
    semantics = ('established album-aware Unicode Title/Artist protocol, captured actor identities '
                 'and clocks, unchanged planner and SQL with typed raw predecessor binding'
                 if profile == text.PROFILE else
                 'ordinary related assignment: exact active name/UUID and complete rows, '
                 'shared references preserved, native field-specific creation clocks and bounded cleanup'
                 if profile == related.PROFILE else
                 'ordinary scalar: exact selected cell/catalog, active local row, '
                 'preserved analysis/sync metadata, full-row CAS and native revision/counter law'
                 if profile == ordinary.PROFILE else
                 'retained pilot semantics: original value, row and related identity guards')
    return ProtocolQualification(field, profile, APPLICATION_VERSION, PROPERTY_VERSION,
                                 SCHEMA_SHA256, _NATIVE_WITNESSES[field], semantics)

"""Explicit frozen-request metadata pilots, independent of normal permissions.

The ordinary authority loader never discovers this capability. A reviewed pilot
binds the actual shared recovery root and physical source, and reuses metadata's
existing guarded transaction/recovery implementation without recapturing intents.
"""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from . import rekordbox_metadata_store as metadata
from .native_transaction import NativeTransactionLease
from .rekordbox_analysis_store import shared_root
from .rekordbox_write import ConflictError, WriteProofError, _digest, _state

PILOT_VERSION = '6.8.8.0308'
FORMAT = 'soundbox-native-metadata-pilot-authority-v1'
_PROFILES = frozenset((metadata.UNICODE_PROFILE, metadata.RETIREMENT_PROFILE))
ALBUM_FIELD_PROFILE = 'ascii-local-bare-album-create-replace-v1'
GENRE_FIELD_PROFILE = 'ascii-local-bare-genre-replace-v1'
YEAR_FIELD_PROFILE = 'local-bare-year-v1'
RELEASE_DATE_FIELD_PROFILE = 'local-bare-complete-release-date-v1'
COMMENTS_FIELD_PROFILE = 'ascii-local-bare-comments-v1'
PLAY_COUNT_FIELD_PROFILE = 'local-bare-dj-play-count-0-2-v1'
RATING_FIELD_PROFILE = 'local-bare-star-rating-v1'
LABEL_FIELD_PROFILE = 'ascii-local-bare-label-create-replace-v1'
COLOR_FIELD_PROFILE = 'local-bare-color-catalog-v1'
HOT_CUE_AUTO_LOAD_FIELD_PROFILE = 'local-bare-hot-cue-auto-load-v1'
KEY_FIELD_PROFILE = 'local-bare-existing-key-catalog-v1'
LYRICIST_FIELD_PROFILE = 'ascii-local-bare-lyricist-v1'


def _sha(value):
    return type(value) is str and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


@dataclass(frozen=True)
class MetadataPilotAuthority:
    database: str
    library_id: str
    schema_sha256: str
    recovery_root: str
    source_file_id: tuple[int, int]
    request_hashes: tuple[tuple[str, str], ...]
    source_state_hashes: tuple[tuple[str, str], ...]
    profile: str
    accepted: bool = False
    application_version: str = PILOT_VERSION
    format: str = FORMAT

    def __post_init__(self):
        if (any(type(value) is not str or not value or len(value) > 4096 or '\0' in value
                for value in (self.database, self.library_id, self.recovery_root))
                or not Path(self.database).is_absolute() or Path(self.database).name != 'master.db'
                or not Path(self.recovery_root).is_absolute() or not _sha(self.schema_sha256)
                or type(self.source_file_id) is not tuple or len(self.source_file_id) != 2
                or any(type(value) is not int or value <= 0 for value in self.source_file_id)
                or type(self.accepted) is not bool or self.application_version != PILOT_VERSION
                or self.format != FORMAT or type(self.profile) is not str
                or self.profile not in _PROFILES | {ALBUM_FIELD_PROFILE, GENRE_FIELD_PROFILE, YEAR_FIELD_PROFILE,
                                                  RELEASE_DATE_FIELD_PROFILE, COMMENTS_FIELD_PROFILE, PLAY_COUNT_FIELD_PROFILE,
                                                  RATING_FIELD_PROFILE, LABEL_FIELD_PROFILE, COLOR_FIELD_PROFILE,
                                                  HOT_CUE_AUTO_LOAD_FIELD_PROFILE, KEY_FIELD_PROFILE, LYRICIST_FIELD_PROFILE}
                or type(self.request_hashes) is not tuple or not 1 <= len(self.request_hashes) <= 4):
            raise WriteProofError('Invalid independently scoped metadata pilot authority')
        seen = set()
        for pin in self.request_hashes:
            if (type(pin) is not tuple or len(pin) != 2 or not metadata._operation(pin[0])
                    or not _sha(pin[1]) or pin[0] in seen):
                raise WriteProofError('Metadata pilot requires unique complete request fingerprints')
            seen.add(pin[0])
        if type(self.source_state_hashes) is not tuple or len(self.source_state_hashes)!=len(seen):
            raise WriteProofError('Metadata pilot requires one frozen database state per request')
        states=set()
        for pin in self.source_state_hashes:
            if (type(pin) is not tuple or len(pin)!=2 or not metadata._operation(pin[0])
                    or not _sha(pin[1]) or pin[0] in states):
                raise WriteProofError('Invalid frozen metadata pilot database state')
            states.add(pin[0])
        if states!=seen:raise WriteProofError('Pilot requests and frozen database states differ')

    @property
    def pilot_operation_ids(self):
        return tuple(operation for operation, _fingerprint in self.request_hashes)


class _PilotLease(metadata._Lease):
    def __init__(self, store):
        # Reuse only metadata's lease guards and established encrypted-baseline
        # mechanics. The pilot has its own authority; no cue authority is made.
        self.store = store
        NativeTransactionLease.__init__(self, store.authority, store.root)

    def _native_version(self):
        observed = super()._native_version()
        if observed != PILOT_VERSION:
            raise WriteProofError('The frozen metadata pilot requires its exact native reference version')
        return observed

    def grid_snapshot(self):
        raise WriteProofError('Metadata pilot infrastructure has no grid API')


class SourceMetadataPilotStore(metadata.SourceMetadataStore):
    authority: MetadataPilotAuthority

    def __init__(self, authority, data_root, *, before_write=None):
        if type(authority) is not MetadataPilotAuthority:
            raise WriteProofError('Metadata pilot requires its own frozen-request authority')
        self.authority = authority
        self.database = Path(authority.database)
        self.root = shared_root(Path(data_root).absolute(), self.database, authority.library_id)
        self.xml = self.database.with_name('masterPlaylists6.xml')
        self.journal = self.root / 'transaction.json'
        info = self.database.stat()
        self.file_id = info.st_dev, info.st_ino
        self._verified_before = None
        self._before_write = before_write
        self._accepted()
        self.lease = _PilotLease(self)

    def _accepted(self):
        if (type(self.authority) is not MetadataPilotAuthority or self.authority.accepted is not True
                or self.authority.application_version != PILOT_VERSION or self.authority.profile not in _PROFILES
                or self.file_id != self.authority.source_file_id
                or str(self.root) != self.authority.recovery_root):
            raise WriteProofError('Metadata pilot lost its accepted source or shared recovery binding')
        super()._accepted()

    def _scope(self, request):
        super()._scope(request)
        if dict(self.authority.request_hashes).get(request['operation_id']) != _digest(request):
            raise WriteProofError('Metadata request differs from the complete accepted pilot request')

    def capture_request(self, *args, **kwargs):
        raise WriteProofError('Metadata pilots cannot capture or renew unapproved requests')

    def retry_request(self, request):
        self._scope(request)
        return deepcopy(request)

    def _before_apply(self, conn, request):
        self._scope(request)
        expected=dict(self.authority.source_state_hashes)[request['operation_id']]
        if _digest(_state(conn))!=expected:
            raise ConflictError('Whole native library changed since the frozen pilot precondition')
        if self._before_write is not None:self._before_write(deepcopy(request))

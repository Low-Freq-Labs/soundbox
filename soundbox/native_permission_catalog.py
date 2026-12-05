"""Closed released native protocols, separate from any user's source permission.

Witnesses identify retained protocol evidence. They never transfer a personal
authority, track, account or native acceptance flag into another library.
"""
from dataclasses import asdict, dataclass
import hashlib
from importlib import import_module
import json
from pathlib import Path
from uuid import UUID

from .metadata_protocol_catalog import APPLICATION_VERSION, PROPERTY_VERSION, SCHEMA_SHA256
from .rekordbox_write import WriteProofError

# Domain, original filename, defining module, authority class, wire-format mode.
# A blank mode has no format field; "external" removes the wire format before
# construction. All other authorities retain their own dataclass format field.
_DOMAINS = {
    'cues': ('rekordbox-cue-authority.json', 'rekordbox_cue_store', 'CueLibraryAuthority', ''),
    'grid': ('rekordbox-grid-authority.json', 'rekordbox_grid_store', 'GridLibraryAuthority', ''),
    'tags': ('rekordbox-tag-authority.json', 'rekordbox_tags', 'TagWriteAuthority', ''),
    'tag-create': ('rekordbox-tag-definition-authority.json', 'rekordbox_tag_definitions', 'TagDefinitionAuthority', 'internal'),
    'tag-delete': ('rekordbox-tag-definition-delete-authority.json', 'rekordbox_tag_definitions', 'TagDeletionAuthority', 'internal'),
    'tag-rename': ('rekordbox-tag-definition-rename-authority.json', 'rekordbox_tag_rename', 'TagRenameAuthority', 'internal'),
    'tag-order': ('rekordbox-tag-order-authority.json', 'rekordbox_tag_order', 'TagOrderAuthority', 'internal'),
    'playlists': ('rekordbox-playlist-authority.json', 'rekordbox_playlist_store', 'PlaylistAuthority', ''),
    'registration': ('rekordbox-registration-authority.json', 'rekordbox_registration_store', 'RegistrationAuthority', 'external'),
    'wav-analysis': ('rekordbox-analysis-authority.json', 'rekordbox_analysis_store', 'AnalysisAuthority', 'external'),
    'cbr-analysis': ('rekordbox-cbr-analysis-authority.json', 'rekordbox_cbr_analysis_store', 'CBRAnalysisAuthority', 'external'),
    'conversion': ('rekordbox-media-conversion-authority.json', 'media_conversion_store', 'ConversionAuthority', 'external'),
    'locator': ('rekordbox-media-locator-authority.json', 'rekordbox_locator_store', 'LocatorAuthority', 'external'),
    'metadata': ('rekordbox-metadata-authority.json', 'rekordbox_metadata_store', 'MetadataAuthority', 'internal'),
    'removal': ('rekordbox-removal-authority.json', 'rekordbox_removal_store', 'RemovalAuthority', 'external'),
}
DOMAINS = tuple(_DOMAINS)

# Literal release evidence only: no runtime dependency on logs/docs/tests.
# Documented hashes are classified separately from directly verified receipt bytes.
_REFERENCE_CATALOG = {'cue-native': ('compact-historical-receipt',
                '01d52db2cf046d14c89751019bdbcdbf79aa1bd16c65f46274ce8a911adbd7f2'),
 'tags-native': ('compact-historical-receipt',
                 '601f58c738f9b97ee68ba2bd535aad1b65ef5ef95bb347619bb9b4923addd543'),
 'grid-native': ('compact-historical-receipt',
                 '2efe3e46133880bfb76421d352cf743823835dbe1dc4930b7f2a32f0c2455380'),
 'grid-bpm-native': ('compact-historical-receipt',
                     '80f0d514b33985b9d789e020e77b4bbe7f4bd4dd4b5656a87732cfab9454f2b1'),
 'manual-bpm-native': ('compact-historical-receipt',
                       'd194f96870b6819a7a5a96ae5a00b331cb170db001e4f404b0d3e6455c55a702'),
 'tag-smart-create-native': ('compact-historical-receipt',
                             '9b801e2eb1644562f9e48971ef10f2a6f6b7bbf963367ad90ad09edd179009a4'),
 'ordinary-playlist-native': ('compact-historical-receipt',
                              '41e067a4a8cb37769d9cb575724472639662f737d1ddb10253928377dfe58259'),
 'initial-playlist-pilot': ('compact-historical-receipt',
                            '922af9520465c2ec0856ef1cab2ce1eaac5806fbc7722e30aaf61dab97bf3fdf'),
 'registration-pilot': ('compact-historical-receipt',
                        'f12d91ed1feba75c3178849458d7e92b12f24c94cd3ac2e135a4f22d56f63c05'),
 'wav-analysis-pilot': ('compact-historical-receipt',
                        '39c69afc61e2680085e84a08fe2fe56b49c688dfd23a4d2e6a798c8ac7638221'),
 'cbr-native': ('compact-historical-receipt',
                '48a2134d188351bd9e5b2a2a6da027d1f6b00975bbaa46e99add489f8203adea'),
 'conversion-native': ('compact-historical-receipt',
                       'd7fffeaf16e3ed2df4dc8435a7ed89867887523ea11a337d6d9b43fdccf16236'),
 'locator-native': ('compact-historical-receipt',
                    '8b7118639ce150f430ec1bbe97b35d03a4c4dadf04e15d006c67755bf471e1b3'),
 'removal-native': ('compact-historical-receipt',
                    '8e5b50438aa62ac8dbb5097f95ca6646ceeb567a13e1664e54eb308ce494c19c'),
 'prep': ('maintained-or-dated-document', '2e27e6cc590f9ba2668f4da403eee9fb047d8df05abd3298d6d31e7a6465a488'),
 'playlist-order': ('maintained-or-dated-document',
                    '2cc786671cefa4d4d708b9cda8bef7efd845c9cb6b1099ba19043859bcf4c939'),
 'runtime': ('maintained-or-dated-document',
             '411649c94fbe20c1e3f2c9f2fb10ad2b5ebafc80a3604107c2d176501dc583f2'),
 'playlist-analysis': ('maintained-or-dated-document',
                       '240f9ec6305266e1ebb180bd010a0b3f66d75c5ee367028d72cff97e45a9be4e'),
 'cbr': ('maintained-or-dated-document', '80dabb5e941a50010fea99c6727351b08d6b3b3bb9c39870bef4d6c1ce7f6ba6'),
 'shared-workflow': ('maintained-or-dated-document',
                     '5958ba27dda693b2bc93a066a1c20290788159ace6f0fe13360b9490e93decfd'),
 'shared-audit': ('maintained-or-dated-document',
                  '94839bda5f253cca81e91eeac9b976d041b3567bf68346c8e25aae0d54b3b80c'),
 'handoff-1120': ('maintained-or-dated-document',
                  'ab6615196358339fa84bf2444a233f36c270429c61dae2b3133bd267f90a6f17'),
 'rename-smart-final-native': ('document-recorded-native-verification-digest',
                               '3fc1e4fbaa03a7e0b3cd9b8663656fdc8b2d59809bc3bfb51b198fb4009144ad'),
 'node-placement-native': ('document-recorded-native-verification-digest',
                           '0de0bc3e5ee1b7f24795cf92ece1d530b44ce44021ea5fba24619134087da0f8'),
 'node-placement-final': ('document-recorded-native-verification-digest',
                          '8a0a7f00b79d7a2031b35503aab4f57b2688a9888fcc4499fff1f4f4e9939efc')}
_CAPABILITY_REFERENCES = {'cues': (('existing-native-cue-v2',
           ('cue-native', 'prep'),
           'native-observation-plus-bounded-released-protocol'),),
 'grid': (('constant-grid-corrections',
           ('grid-native', 'grid-bpm-native', 'prep'),
           'native-observation-plus-bounded-released-protocol'),
          ('constant-grid-manual-bpm',
           ('manual-bpm-native', 'prep'),
           'native-observation-plus-bounded-released-protocol')),
 'tags': (('native-assignment-add',
           ('tags-native', 'prep'),
           'native-observation-plus-bounded-released-protocol'),
          ('native-local-remove',
           ('tags-native', 'prep'),
           'native-observation-plus-bounded-released-protocol'),
          ('native-synced-tombstone',
           ('tags-native', 'prep'),
           'native-observation-plus-bounded-released-protocol')),
 'tag-create': (('native-leaf-create-and-name-v1',
                 ('tag-smart-create-native', 'prep'),
                 'native-observation-plus-bounded-released-protocol'),),
 'tag-delete': (('native-local-and-synced-leaf-delete-v2',
                 ('runtime', 'shared-audit', 'handoff-1120'),
                 'bounded-native-reference-candidate; local-only source acceptance documented separately'),),
 'tag-rename': (('rekordbox-6.8.7.0303-active-leaf-rename-v1',
                 ('prep', 'handoff-1120', 'rename-smart-final-native'),
                 'native-observation-plus-bounded-released-protocol'),),
 'tag-order': (('rekordbox-6.8.7.0303-local-historical-leaf-adjacent-order-v2',
                ('runtime', 'handoff-1120'),
                'native-observation-plus-bounded-released-protocol'),),
 'playlists': (('ordinary-crud-membership',
                ('ordinary-playlist-native', 'initial-playlist-pilot', 'playlist-analysis'),
                'native-observation-plus-bounded-released-protocol'),
               ('native-sibling-reorder',
                ('playlist-order',),
                'native-observation-plus-bounded-released-protocol'),
               ('rekordbox-6.8.7.0303-mytag-smart-create-v1',
                ('tag-smart-create-native', 'prep'),
                'native-observation-plus-bounded-released-protocol'),
               ('rekordbox-6.8.7.0303-mytag-smart-append-create-v1',
                ('playlist-order', 'prep', 'handoff-1120'),
                'native-observation-plus-bounded-released-protocol'),
               ('rekordbox-6.8.7.0303-local-normalized-smart-create-v1',
                ('playlist-order', 'handoff-1120'),
                'native-observation-plus-bounded-released-protocol'),
               ('rekordbox-6.8.7.0303-local-smart-delete-v2',
                ('runtime', 'handoff-1120'),
                'native-observation-plus-bounded-released-protocol'),
               ('rekordbox-6.8.7.0303-local-smart-inline-rename-v1',
                ('playlist-order', 'handoff-1120'),
                'native-observation-plus-bounded-released-protocol'),
               ('rekordbox-6.8.7.0303-local-mixed-sibling-reorder-v1',
                ('playlist-order', 'handoff-1120'),
                'native-observation-plus-bounded-released-protocol'),
               ('rekordbox-6.8.7.0303-local-smart-cross-parent-move-v1',
                ('playlist-order', 'prep', 'handoff-1120', 'rename-smart-final-native'),
                'native-observation-plus-bounded-released-protocol'),
               ('rekordbox-6.8.7.0303-local-node-placement-v1',
                ('playlist-order', 'handoff-1120', 'node-placement-native', 'node-placement-final'),
                'native-observation-plus-bounded-released-protocol'),
               ('rekordbox-6.8.7.0303-local-normalized-ordinary-create-v1',
                ('playlist-order', 'handoff-1120', 'rename-smart-final-native'),
                'native-observation-plus-bounded-released-protocol'),
               ('rekordbox-6.8.7.0303-local-normalized-folder-create-v1',
                ('playlist-order', 'handoff-1120'),
                'native-observation-plus-bounded-released-protocol')),
 'registration': (('existing-bare-registration-filetypes-1-4-5-6-11-12',
                   ('registration-pilot', 'runtime', 'prep'),
                   'limited-native-pilot plus documented released parameterization'),),
 'wav-analysis': (('initial-stereo-pcm16-24-wav-44100-48000-v1',
                   ('wav-analysis-pilot', 'prep', 'cbr'),
                   'limited-native-pilot plus documented released parameterization'),),
 'cbr-analysis': (('initial-mpeg1-cbr-no-info-stereo-44100-v1',
                   ('cbr-native', 'cbr'),
                   'native-observation-plus-bounded-released-protocol'),),
 'conversion': (('existing-source-preserving-conversion',
                 ('conversion-native', 'runtime'),
                 'native-observation-plus-bounded-released-protocol'),),
 'locator': (('explicit-frozen-conversion-track-scope',
              ('locator-native', 'runtime'),
              'native-observation-plus-bounded-released-protocol'),),
 'metadata': (('unicode-album-cloud-metadata-v5',
               ('prep',),
               'native-observation-plus-bounded-released-protocol'),),
 'removal': (('existing-confirmed-synced-removal',
              ('removal-native', 'runtime'),
              'native-observation-plus-bounded-released-protocol'),
             ('existing-confirmed-unsynced-removal',
              ('removal-native', 'runtime'),
              'sync-class evidence unresolved in inspected compact receipt'))}
_METADATA_NATIVE_WITNESS = '8cb5ef2915cda5f5a8ecacf28204601b0db424f6d08fed0917891faf76e1f37e'

_LAWS = {
    'cues': ('Existing cue-v2 row/identity, sync-state, revision and counter laws; '
             'existing codec/track guards and exact local/ANLZ preservation remain mandatory.'),
    'grid': ('Existing constant-grid nudge/stretch/first-beat and separately measured manual-BPM '
             'laws; native endpoint/rounding, exact DAT/EXT and bound contentFile guards remain.'),
    'tags': ('Exact native assignment insertion, local association deletion and historical synced '
             'association tombstones; selected track/tag UUIDs and unrelated associations remain exact.'),
    'tag-create': ('Only measured leaf constructor plus separate name update; no category create, '
                   'general rename or provisional aggregate constructor protocol.'),
    'tag-delete': ('Native local and synced leaf-history deletion reference combined with generated '
                   'exact row/counter/recovery verification; no new historical source-pilot claim, '
                   'category or cross-category permission.'),
    'tag-rename': ('Existing active-leaf rename law, preserving definitions, assignments, category '
                   'identity, unselected leaves and original clocks.'),
    'tag-order': ('Compose measured adjacent leaf swaps within one category, including the released '
                  'NULL-remote-clock local/synced shapes; never move across categories.'),
    'playlists': ('Only the enumerated ordinary CRUD/membership, sibling placement and smart '
                  'constructor/mutation profiles. Each original profile keeps exact raw states, '
                  'XML clock chains, counter law and confirmation scope. No unknown rules/profile.'),
    'registration': ('Parameterize retained native registration law for existing released file-types '
                     '1/4/5/6/11/12 under actual technical/media inspection and generated full-row '
                     'and recovery proofs; not a claim of a new native pilot for every codec.'),
    'wav-analysis': ('Only bare unlocked stereo PCM16/24 WAV at 44.1/48 kHz; initial complete '
                     'BPM/Grid/Key/packets under the original accepted profile, no replacement/gain.'),
    'cbr-analysis': ('Only bare unlocked MPEG-1 CBR stereo 44.1 kHz without Info/Xing, original '
                     'complete initial-analysis profile; no VBR, 48 kHz or existing-analysis replacement.'),
    'conversion': ('Parameterize native same-path WAVE/unregistered-lossless and two FLAC-to-WAVE '
                   'references through existing codec inspection and source-preserving output laws. '
                   'Every original-byte, alias, all-reference, output and recovery guard still applies.'),
    'locator': ('Parameterize retained two-FLAC locator law through existing full-row identity, '
                'all-reference, path, output-byte and counter guards; general technical qualification '
                'is inferred/tested, not newly observed for every codec. Enrollment must hash the '
                'actual durable conversion intention; no caller-supplied native-reference digest.'),
    'metadata': ('Established album-aware Unicode Title/Artist, captured actor reuse/retirement and '
                 'Album bookkeeping; unchanged native planner, SQL and request/recovery envelopes.'),
    'removal': ('Existing confirmed collection removal law: synced tombstones and generated-verified '
                'unsynced physical removal, exact resource/playlist/counter/recovery guards. Native '
                'reopen reference does not itself prove real-file disposal or each target sync state.'),
}
_GENERATED_PROOFS = {
    'cues': ('cue-full-row-counters-and-process-exit-recovery',),
    'grid': ('grid-whole-DAT-EXT-SQL-rounding-and-process-exit-recovery',),
    'tags': ('tag-assignment-local-synced-row-and-process-exit-recovery',),
    'tag-create': ('definition-constructor-naming-full-row-and-recovery',),
    'tag-delete': ('definition-local-synced-history-delete-full-row-and-recovery',),
    'tag-rename': ('active-leaf-rename-full-row-and-recovery',),
    'tag-order': ('adjacent-local-historical-leaf-order-full-row-and-recovery',),
    'playlists': ('ordinary-smart-normalized-placement-XML-counter-and-recovery',),
    'registration': ('bare-registration-format-whole-row-ACK-and-recovery',),
    'wav-analysis': ('complete-initial-WAV-packets-row-counter-and-recovery',),
    'cbr-analysis': ('complete-initial-CBR-packets-row-counter-and-recovery',),
    'conversion': ('conversion-original-output-all-references-and-process-exit-recovery',),
    'locator': ('locator-full-row-all-references-no-musical-SQL-and-process-exit-recovery',),
    'metadata': ('Unicode-actor-Album-whole-row-Save-ACK-and-recovery',),
    'removal': ('synced-unsynced-collection-resources-counter-confirmation-and-recovery',),
}


def domain_definition(domain):
    if type(domain) is not str or domain not in _DOMAINS:
        raise WriteProofError('Unknown native permission domain')
    return _DOMAINS[domain]


def _module(domain):
    return import_module('.' + domain_definition(domain)[1], __package__)


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise WriteProofError('Native permission has duplicate JSON keys')
        result[key] = value
    return result


def decode_authority(domain, raw):
    """Decode an existing wire record without broadening its original limits."""
    _filename, _name, authority_name, mode = domain_definition(domain)
    module = _module(domain)
    data = json.loads(raw, object_pairs_hook=_unique)
    if type(data) is not dict:
        raise WriteProofError('Native permission must be a JSON object')
    if mode:
        expected = module.DELETE_AUTHORITY_FORMAT if domain == 'tag-delete' else module.AUTHORITY_FORMAT
        if data.get('format') != expected:
            raise WriteProofError('Native permission has an unknown domain format')
        if mode == 'external':
            data.pop('format')
    for key in ('pilot_operation_ids', 'pilot_playlist_ids', 'track_ids', 'file_types'):
        if key in data:
            if type(data[key]) is not list:
                raise WriteProofError('Native permission has an invalid identity list')
            data[key] = tuple(data[key])
    authority = getattr(module, authority_name)(**data)
    if domain in ('metadata', 'tag-create', 'tag-delete', 'tag-rename', 'tag-order'):
        if not authority.accepted:
            raise WriteProofError('Native permission is disabled')
        if domain == 'metadata':
            from .native_metadata_plan import PROFILES
            if authority.profile not in PROFILES:
                raise WriteProofError('Unknown native metadata profile')
        else:
            protocols = module.VERIFIED_DELETE_PROTOCOLS if domain == 'tag-delete' else module.VERIFIED_PROTOCOLS
            if authority.protocol_profile not in protocols:
                raise WriteProofError('Unknown native tag protocol')
    return authority


def encode_authority(domain, authority):
    body = asdict(authority)
    if domain_definition(domain)[3] == 'external':
        body['format'] = _module(domain).AUTHORITY_FORMAT
    raw = _encode(body)
    if decode_authority(domain, raw) != authority:
        raise WriteProofError('Native permission did not preserve its original wire record')
    return raw


def capabilities_for(domain):
    module = _module(domain)
    if domain == 'cues':
        return ('existing-native-cue-v2',)
    if domain == 'grid':
        return ('constant-grid-corrections', 'constant-grid-manual-bpm')
    if domain == 'tags':
        return ('native-assignment-add', 'native-local-remove', 'native-synced-tombstone')
    if domain == 'tag-create':
        return (module.NATIVE_CREATE_PROFILE.profile,)
    if domain == 'tag-delete':
        return (module.NATIVE_HISTORY_DELETE_PROFILE.profile,)
    if domain == 'tag-rename':
        return (module.NATIVE_RENAME_PROFILE.profile,)
    if domain == 'tag-order':
        return (module.NATIVE_ORDER_PROFILE.profile,)
    if domain == 'playlists':
        return ('ordinary-crud-membership', 'native-sibling-reorder', module.SMART_CREATE_PROFILE,
                module.SMART_APPEND_CREATE_PROFILE, module.SMART_NORMALIZED_CREATE_PROFILE,
                module.SMART_LOCAL_DELETE_PROFILE, module.SMART_RENAME_PROFILE,
                module.SMART_REORDER_PROFILE, module.SMART_MOVE_PROFILE, module.NODE_MOVE_PROFILE,
                module.NORMALIZED_CREATE_PROFILE, module.NORMALIZED_FOLDER_CREATE_PROFILE)
    if domain == 'registration':
        return ('existing-bare-registration-filetypes-1-4-5-6-11-12',)
    if domain == 'wav-analysis':
        return (module.INITIAL_WAV_PROFILE,)
    if domain == 'cbr-analysis':
        return (module.PROFILE,)
    if domain == 'conversion':
        return ('existing-source-preserving-conversion',)
    if domain == 'locator':
        return ('explicit-frozen-conversion-track-scope',)
    if domain == 'metadata':
        return (module.ALBUM_PROFILE,)
    if domain == 'removal':
        return ('existing-confirmed-synced-removal', 'existing-confirmed-unsynced-removal')
    raise WriteProofError('Unknown native permission domain')


@dataclass(frozen=True)
class CapabilityEvidence:
    capability: str
    references: tuple[tuple[str, str, str], ...]
    observation_classification: str


@dataclass(frozen=True)
class DomainQualification:
    domain: str
    capabilities: tuple[str, ...]
    native_witnesses: tuple[str, ...]
    evidence: tuple[CapabilityEvidence, ...]
    semantics: str
    generated_proofs: tuple[str, ...]
    basis: str = 'closed parameterized technical composition; measured references plus tested laws'
    schema_sha256: str = SCHEMA_SHA256
    property_version: str = PROPERTY_VERSION
    application_version: str = APPLICATION_VERSION

    @property
    def available(self):
        return (tuple(item.capability for item in self.evidence) == self.capabilities
                and all(item.references for item in self.evidence))

    @property
    def digest(self):
        return hashlib.sha256(_encode(asdict(self))).hexdigest()


def qualification_for(domain):
    domain_definition(domain)
    evidence = tuple(CapabilityEvidence(capability,
        tuple((name, *_REFERENCE_CATALOG[name]) for name in references), classification)
        for capability, references, classification in _CAPABILITY_REFERENCES[domain])
    native = tuple(dict.fromkeys(digest for item in evidence for _name, kind, digest in item.references
        if kind in ('compact-historical-receipt', 'document-recorded-native-verification-digest')))
    if domain == 'metadata':
        native = (_METADATA_NATIVE_WITNESS,)
    return DomainQualification(domain, capabilities_for(domain), native, evidence,
                               _LAWS[domain], _GENERATED_PROOFS[domain])


def authority_capabilities(domain, authority):
    """Describe an existing authority's actual limits without promoting it."""
    module = _module(domain)
    if domain == 'grid':
        return (('constant-grid-corrections', 'constant-grid-manual-bpm')
                if authority.manual_bpm_accepted else ('constant-grid-corrections',))
    if domain == 'tags':
        result = ('native-assignment-add', 'native-local-remove')
        return result + ('native-synced-tombstone',) if authority.synced_removal else result
    if domain in ('tag-create', 'tag-delete', 'tag-rename', 'tag-order'):
        return (authority.protocol_profile,)
    if domain == 'metadata':
        return (authority.profile,)
    if domain == 'playlists':
        playlist_capabilities = ['ordinary-crud-membership']
        if authority.reorder_accepted:
            playlist_capabilities.append('native-sibling-reorder')
        pairs = (
            ('smart_create', module.SMART_CREATE_PROFILE),
            ('smart_append_create', module.SMART_APPEND_CREATE_PROFILE),
            ('smart_normalized_create', module.SMART_NORMALIZED_CREATE_PROFILE),
            ('smart_delete', module.SMART_LOCAL_DELETE_PROFILE),
            ('smart_rename', module.SMART_RENAME_PROFILE),
            ('smart_reorder', module.SMART_REORDER_PROFILE),
            ('smart_move', module.SMART_MOVE_PROFILE),
            ('node_move', module.NODE_MOVE_PROFILE),
            ('normalized_create', module.NORMALIZED_CREATE_PROFILE),
            ('normalized_folder_create', module.NORMALIZED_FOLDER_CREATE_PROFILE),
        )
        for name, profile in pairs:
            if getattr(authority, name + '_accepted') and getattr(authority, name + '_profile') == profile:
                playlist_capabilities.append(profile)
        if authority.smart_delete_accepted and authority.smart_delete_profile == module.SMART_DELETE_PROFILE:
            playlist_capabilities.append(module.SMART_DELETE_PROFILE)
        return tuple(playlist_capabilities)
    if domain == 'removal' and not authority.unsynced_accepted:
        return ('existing-confirmed-synced-removal',)
    if domain == 'registration':
        return ('existing-bare-registration-filetypes-' + '-'.join(map(str, authority.file_types)),)
    return capabilities_for(domain)


def locator_scope_digest(scope, facts):
    """Bind enrollment to the existing detached, durable conversion intention."""
    keys = {'source', 'library_id', 'operation_id', 'path', 'target', 'native'}
    if (type(scope) is not dict or set(scope) != keys
            or (scope['source'], scope['library_id']) != (facts.database, facts.library_id)
            or type(scope['native']) is not list or not 1 <= len(scope['native']) <= 4096):
        raise WriteProofError('Locator permission needs its exact existing conversion intention')
    try:
        if type(scope['operation_id']) is not str or str(UUID(scope['operation_id'])) != scope['operation_id']:
            raise ValueError('Invalid operation')
        for key in ('path', 'target'):
            value = scope[key]
            if (type(value) is not str or not value or len(value) > 4096 or '\0' in value
                    or not Path(value).is_absolute() or '..' in Path(value).parts):
                raise ValueError('Invalid locator path')
        path, target = Path(scope['path']), Path(scope['target'])
        if (path.suffix.lower() not in ('.aif', '.aiff', '.flac', '.m4a', '.mp3', '.aac')
                or target != path.with_suffix('.wav')):
            raise ValueError('Invalid conversion target')
        identities = set()
        for reference in scope['native']:
            if (type(reference) is not dict or set(reference) != {'id', 'uuid'}
                    or type(reference['id']) is not str or not reference['id'].isascii()
                    or not reference['id'].isdecimal() or reference['id'] in identities
                    or type(reference['uuid']) is not str
                    or str(UUID(reference['uuid'])) != reference['uuid']):
                raise ValueError('Invalid native locator reference')
            identities.add(reference['id'])
    except (ValueError, TypeError, AttributeError) as error:
        raise WriteProofError('The frozen conversion intention has invalid locator identities') from error
    return hashlib.sha256(_encode(scope)).hexdigest()


def issue_authority(domain, facts, *, observed_version, locator_scope=None):
    """The publisher alone binds the closed released domain to actual facts."""
    qualification = qualification_for(domain)
    if not qualification.available:
        raise WriteProofError('The released native domain needs its retained qualification witness')
    module = _module(domain)
    common = dict(database=facts.database, library_id=facts.library_id,
                  schema_sha256=facts.schema_sha256, application_version=observed_version)
    if domain == 'cues':
        return module.CueLibraryAuthority(**common, accepted=True)
    if domain == 'grid':
        return module.GridLibraryAuthority(**common, accepted=True, manual_bpm_accepted=True)
    if domain == 'tags':
        return module.TagWriteAuthority(**common, synced_removal=True)
    if domain == 'tag-create':
        return module.TagDefinitionAuthority(**common, accepted=True, protocol_profile=module.NATIVE_CREATE_PROFILE.profile)
    if domain == 'tag-delete':
        return module.TagDeletionAuthority(**common, accepted=True, protocol_profile=module.NATIVE_HISTORY_DELETE_PROFILE.profile)
    if domain == 'tag-rename':
        return module.TagRenameAuthority(**common, accepted=True, protocol_profile=module.NATIVE_RENAME_PROFILE.profile)
    if domain == 'tag-order':
        return module.TagOrderAuthority(**common, accepted=True, protocol_profile=module.NATIVE_ORDER_PROFILE.profile)
    if domain == 'playlists':
        return module.PlaylistAuthority(**common, accepted=True, reorder_accepted=True,
            smart_create_accepted=True, smart_create_profile=module.SMART_CREATE_PROFILE,
            smart_append_create_accepted=True, smart_append_create_profile=module.SMART_APPEND_CREATE_PROFILE,
            smart_normalized_create_accepted=True, smart_normalized_create_profile=module.SMART_NORMALIZED_CREATE_PROFILE,
            smart_delete_accepted=True, smart_delete_profile=module.SMART_LOCAL_DELETE_PROFILE,
            smart_rename_accepted=True, smart_rename_profile=module.SMART_RENAME_PROFILE,
            smart_reorder_accepted=True, smart_reorder_profile=module.SMART_REORDER_PROFILE,
            smart_move_accepted=True, smart_move_profile=module.SMART_MOVE_PROFILE,
            node_move_accepted=True, node_move_profile=module.NODE_MOVE_PROFILE,
            normalized_create_accepted=True, normalized_create_profile=module.NORMALIZED_CREATE_PROFILE,
            normalized_folder_create_accepted=True, normalized_folder_create_profile=module.NORMALIZED_FOLDER_CREATE_PROFILE)
    reference = qualification.native_witnesses[0]
    if domain == 'registration':
        return module.RegistrationAuthority(**common, accepted=True, accepted_reference_sha256=reference,
                                          file_types=(1, 4, 5, 6, 11, 12))
    if domain == 'wav-analysis':
        return module.AnalysisAuthority(**common, accepted=True, accepted_reference_sha256=reference)
    if domain == 'cbr-analysis':
        return module.CBRAnalysisAuthority(**common, accepted=True, accepted_reference_sha256=reference)
    if domain == 'conversion':
        return module.ConversionAuthority(**common, accepted=True, accepted_reference_sha256=reference)
    if domain == 'locator':
        return module.LocatorAuthority(**common,
            authorization_sha256=locator_scope_digest(locator_scope, facts),
            native_reference_sha256=reference)
    if domain == 'metadata':
        return module.MetadataAuthority(**common, accepted=True, profile=module.ALBUM_PROFILE)
    if domain == 'removal':
        return module.RemovalAuthority(**common, accepted=True, accepted_reference_sha256=reference,
                                      unsynced_accepted=True)
    raise WriteProofError('Unknown native permission domain')

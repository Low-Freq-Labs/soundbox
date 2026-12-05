"""Detached whole-Save intentions and exact field-owned readback/overlay ACKs.

This versioned record is separate from historical Title/Artist queue rows. It
does not enqueue, write a source or grant authority. A coordinator must durably
save the complete record and captured overlay tokens before dispatch; all native
requests must then be validated/frozen together before the first source apply.
"""
from copy import deepcopy
from pathlib import Path
from uuid import UUID, uuid4

from . import metadata_catalog, metadata_fields as fields, metadata_provenance, rekordbox_metadata_store as legacy
from . import rekordbox_hot_cue_profile as analysed_switch
from . import rekordbox_ordinary_scalar as ordinary
from . import rekordbox_ordinary_related as related
from .rekordbox_write import WriteProofError

FORMAT = 'soundbox-native-metadata-save-v1'
_ROOT = {'format', 'id', 'scope', 'binding', 'fields', 'cursor', 'results', 'error'}
_FIELD = {'field', 'profile', 'operation_id', 'raw_expected', 'expected', 'value', 'overlay', 'request', 'noop', 'predecessor', 'catalog', 'curation'}


def _text(value):
    return type(value) is str and bool(value) and len(value) <= 4096 and '\0' not in value


def _binding(scope, binding):
    if (type(scope) is not dict or set(scope) != {'source', 'kind', 'library_id'}
            or scope['kind'] != 'rekordbox-db' or not _text(scope['source'])
            or not Path(scope['source']).is_absolute() or not _text(scope['library_id'])
            or type(binding) is not dict or set(binding) != {'local_id', 'native_id', 'track_uuid', 'path'}
            or not all(_text(value) for value in binding.values()) or not Path(binding['path']).is_absolute()):
        raise WriteProofError('Metadata Save requires its exact native source/song binding')
    legacy._native_id(binding['native_id'])
    try:
        valid = str(UUID(binding['track_uuid'])) == binding['track_uuid']
    except (ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise WriteProofError('Invalid metadata Save song UUID')


def _overlay(proof):
    if (type(proof) is not dict or set(proof) != {'present', 'value', 'token'}
            or type(proof['present']) is not bool
            or proof['present'] and (type(proof['value']) is not str or '\0' in proof['value']
                                    or len(proof['value']) > 4096 or not legacy._operation(proof['token']))
            or not proof['present'] and (proof['value'] is not None or proof['token'] != '')):
        raise WriteProofError('Metadata overlay requires its exact captured leaf and edit token')


def capture_overlays(info, tokens, local_id, editors):
    """Stage tokens for legacy leaves with the Save; mutate neither input map.

    New gestures must renew their leaf token even when the text is unchanged.
    A value comparison alone cannot distinguish an older equal-text gesture.
    """
    if type(info) is not dict or type(tokens) is not dict or not _text(local_id):
        raise WriteProofError('Invalid metadata overlay owners')
    row = info.get(local_id, {})
    prior = tokens.get(local_id, {})
    if type(row) is not dict or type(prior) is not dict:
        raise WriteProofError('Invalid metadata overlay row')
    updated = dict(prior)
    proofs = {}
    for editor in editors:
        if editor in row:
            token = prior.get(editor)
            if token is not None and not legacy._operation(token):
                raise WriteProofError('Invalid current metadata edit token')
            updated[editor] = token or uuid4().hex
            proof = dict(present=True, value=row[editor], token=updated[editor])
        else:
            proof = dict(present=False, value=None, token='')
        _overlay(proof)
        proofs[editor] = proof
    result = dict(tokens)
    if updated:
        result[local_id] = updated
    return proofs, result


def _same_song(left, right):
    return left['scope'] == right['scope'] and all(left['binding'][key] == right['binding'][key]
        for key in ('native_id', 'track_uuid', 'path'))


def _modern_artist_album(rows):
    selected = {row['field']: row for row in rows if row['field'] in ('artist', 'album')}
    return (set(selected) == {'artist', 'album'}
            and selected['artist']['profile'] == legacy.ALBUM_PROFILE
            and selected['album']['profile'] == related.PROFILE)


def _causal_transition(row, previous):
    if row['field'] == 'hot_cue_auto_load':
        if row['profile'] == analysed_switch.PROFILE:
            analysed_switch.validate_transition(previous['value'], row['value'], allow_noop=True)
            return
        # An initially unchanged On must not strand an older committed Off
        # during ACK/rebase. Check its eventual raw predecessor at admission.
        fields.prepare_save_values({'hotCueAutoLoad': fields.display_value(
            'hot_cue_auto_load', row['value'])}, {'HotCueAutoLoad': previous['value']},
            profiles={'hot_cue_auto_load': row['profile']})


def build(scope, binding, changes, observations, *, profiles, overlays, related_names=None, predecessors=(), catalogs=None, curation=None):
    """Build the entire detached gesture, refusing before any state publication."""
    _binding(scope, binding)
    if type(overlays) is not dict or set(overlays) != set(changes):
        raise WriteProofError('Every metadata field needs its captured overlay ownership')
    if type(predecessors) not in (list, tuple):
        raise WriteProofError('Metadata predecessors must be an ordered frozen FIFO')
    for prior in predecessors:
        validate(prior)
    latest = {}
    identity = dict(scope=scope, binding=binding)
    for prior in predecessors:
        if _same_song(identity, prior):
            for row in prior['fields'][prior['cursor']:]:
                latest[row['field']] = (prior['id'], row)
    causal_values = {name: row['value'] for name, (_, row) in latest.items()
                     if name == analysed_switch.FIELD and profiles.get(name) == analysed_switch.PROFILE}
    values = fields.prepare_save_values(changes, observations, profiles=profiles,
        related_names=related_names, causal_values=causal_values)
    curation={} if curation is None else curation
    if type(curation) is not dict or set(curation)-{'title','artist'}:
        raise WriteProofError('Unknown legacy metadata curation snapshot')
    rows = []
    for name, value in values.items():
        editor = fields.field_contract(name).editor
        _overlay(overlays[editor])
        rows.append(dict(field=name, operation_id=uuid4().hex, **value, overlay=deepcopy(overlays[editor]),
                         request=None, noop=fields.same_raw(value['expected'], value['value']), predecessor=None,
                         catalog=(metadata_catalog.selected(catalogs,name,value['raw_expected'],value['value'])
                                  if name in metadata_catalog.TABLES else None),curation=deepcopy(curation.get(name))))
    result = dict(format=FORMAT, id=uuid4().hex, scope=deepcopy(scope), binding=deepcopy(binding),
                  fields=rows, cursor=0, results=[], error='')
    for row in rows:
        if row['field'] in latest:
            save_id, pending = latest[row['field']]
            _causal_transition(row, pending)
            row['predecessor'] = dict(save_id=save_id, operation_id=pending['operation_id'])
    changed = {row['field'] for row in rows if not row['noop'] or row['predecessor'] is not None}
    if 'artist' in changed and _modern_artist_album(rows):
        artist = next(row for row in rows if row['field'] == 'artist')
        album = next(row for row in rows if row['field'] == 'album')
        if rows.index(artist) > rows.index(album):
            rows.remove(artist)
            rows.insert(rows.index(album), artist)
    validate(result)
    return result


def _validate_request(save, row, request):
    name = row['field']
    if name in ('title', 'artist') and 'raw_expected' not in request:
        legacy.validate_request(request)
    else:
        from .rekordbox_metadata_field_store import validate_request
        validate_request(request, field=name, profile=row['profile'])
        if (not fields.same_raw(request['raw_expected'], row['raw_expected'])
                and not _causal_empty_album(save, row, request)):
            raise WriteProofError('Captured metadata raw predecessor differs from the complete Save')
        if name in metadata_catalog.TABLES and not metadata_catalog.same_rows(request['catalog_expected'],row['catalog']):
            raise WriteProofError('Captured native catalog differs from the approved Save selection')
    expected = dict(operation_id=row['operation_id'], library_id=save['scope']['library_id'],
                    track_id=save['binding']['native_id'], track_uuid=save['binding']['track_uuid'],
                    path=save['binding']['path'], field=name, expected=row['expected'], value=row['value'])
    if any(not fields.same_raw(request[key], value) for key, value in expected.items()):
        raise WriteProofError('Captured metadata request differs from the complete Save')


def _causal_empty_album(save, row, request):
    """Retain NULL observation while freezing its exact Artist-caused empty ID."""
    if (row['field'] != 'album' or not _modern_artist_album(save['fields'])
            or row['raw_expected'] is not None or row['expected'] != ''
            or request['expected'] != '' or not fields.same_raw(request['raw_expected'], '')):
        return False
    artist = next(candidate for candidate in save['fields'] if candidate['field'] == 'artist')
    order = [candidate['field'] for candidate in save['fields']]
    captured = artist['request']
    return (order.index('artist') < order.index('album') and not artist['noop']
            and captured is not None and 'album_expected' in captured
            and captured['album_expected'] is None)


def assertion_raw(save, row):
    """Return a no-op's raw cell after its acknowledged exact Artist prefix."""
    if (not row['noop'] or row['field'] != 'album'
            or not _causal_empty_album(save, row, dict(expected='', raw_expected=''))):
        return row['raw_expected']
    artist_index = next(at for at, candidate in enumerate(save['fields'])
                        if candidate['field'] == 'artist')
    if artist_index >= save['cursor'] or artist_index >= len(save['results']):
        return row['raw_expected']
    artist = save['fields'][artist_index]
    result = save['results'][artist_index]
    if (type(result) is not dict or set(result) != {'operation_id', 'raw_value'}
            or result['operation_id'] != artist['operation_id']):
        raise WriteProofError('The Album no-op lost its exact acknowledged Artist prefix')
    _verify_result(artist, result['raw_value'], save=save)
    return ''


def validate(save):
    if (type(save) is not dict or set(save) != _ROOT or save['format'] != FORMAT
            or not legacy._operation(save['id']) or type(save['fields']) is not list
            or not 1 <= len(save['fields']) <= len(fields.FIELDS)
            or type(save['cursor']) is not int or not 0 <= save['cursor'] <= len(save['fields'])
            or type(save['results']) is not list or len(save['results']) != save['cursor']
            or type(save['error']) is not str or len(save['error']) > 4096 or '\0' in save['error']):
        raise WriteProofError('Unknown or malformed complete metadata Save')
    _binding(save['scope'], save['binding'])
    seen = set()
    operations = set()
    for row in save['fields']:
        if (type(row) is not dict or set(row) != _FIELD or not legacy._operation(row['operation_id'])
                or row['operation_id'] in operations or type(row['noop']) is not bool):
            raise WriteProofError('Invalid metadata Save field intention')
        contract = fields.field_contract(row['field'])
        if contract.name in seen:
            raise WriteProofError('Duplicate metadata field in one Save')
        fields.validate_value(contract.name, row['expected'], profile=row['profile'], expected=True)
        fields.validate_value(contract.name, row['value'], profile=row['profile'])
        observations = {contract.column: row['raw_expected']}
        # Re-run the same full value/predecessor contract on persisted records;
        # schema-shaped but semantically altered raw IDs cannot pass reload.
        if contract.name == analysed_switch.FIELD and row['profile'] == analysed_switch.PROFILE and row['predecessor'] is not None:
            if not fields.same_raw(row['raw_expected'], row['expected']):
                raise WriteProofError('Dependent metadata switch lost its opening raw predecessor')
            prepared = {contract.name: dict(expected=row['expected'], value=row['value'])}
        else:
            prepared = fields.prepare_save_values({contract.editor: fields.display_value(contract.name, row['value'])
                                   if contract.encoding not in ('related', 'catalog') else row['value']},
                observations, profiles={contract.name: row['profile']}, related_names={contract.name: row['expected']})
        if not fields.same_raw(prepared[contract.name]['expected'], row['expected']):
            raise WriteProofError('Metadata predecessor text differs from its raw observed cell')
        if (contract.name == analysed_switch.FIELD and row['profile'] == analysed_switch.PROFILE
                and not fields.same_raw(prepared[contract.name]['value'], row['value'])):
            raise WriteProofError('Metadata switch result differs from its exact profile encoding')
        _overlay(row['overlay'])
        if row['curation'] is not None:
            if contract.name not in ('title','artist'):
                raise WriteProofError('Only legacy text fields can own legacy curation snapshots')
            metadata_provenance.validate_snapshot(row['curation'])
        if contract.name in metadata_catalog.TABLES:
            selected = metadata_catalog.selected({contract.name:row['catalog']},contract.name,row['raw_expected'],row['value'])
            if not metadata_catalog.same_rows(selected,row['catalog']):
                raise WriteProofError('Metadata catalog evidence exceeds its exact selected identities')
        elif row['catalog'] is not None:
            raise WriteProofError('This metadata field has no native catalog selection evidence')
        predecessor = row['predecessor']
        if predecessor is not None and (type(predecessor) is not dict
                or set(predecessor) != {'save_id', 'operation_id'}
                or not all(legacy._operation(value) for value in predecessor.values())
                or predecessor['save_id'] == save['id'] or predecessor['operation_id'] == row['operation_id']):
            raise WriteProofError('Invalid exact metadata predecessor operation')
        if row['noop'] != fields.same_raw(row['expected'], row['value']):
            raise WriteProofError('Metadata no-op differs from its exact intended value')
        if row['noop'] and row['request'] is not None:
            raise WriteProofError('An unchanged metadata value cannot acquire a source request')
        if row['request'] is not None:
            _validate_request(save, row, row['request'])
        seen.add(contract.name)
        operations.add(row['operation_id'])
    if save['cursor'] and not all(row['noop'] or row['request'] is not None for row in save['fields']):
        raise WriteProofError('A partial metadata request set cannot have acknowledged fields')
    if any(row['predecessor'] is not None for row in save['fields']) and (save['cursor']
            or any(row['request'] is not None for row in save['fields'])):
        raise WriteProofError('A dependent metadata Save cannot capture or acknowledge before its predecessor')
    changed = {row['field'] for row in save['fields'] if not row['noop'] or row['predecessor'] is not None}
    if {'artist', 'album'} <= changed:
        order = [row['field'] for row in save['fields']]
        if not _modern_artist_album(save['fields']) or order.index('artist') > order.index('album'):
            raise WriteProofError('Combined Artist and Album changes require their ordered modern transition chain')
    if 'artist' in changed and _modern_artist_album(save['fields']):
        order = [row['field'] for row in save['fields']]
        if order.index('artist') > order.index('album'):
            raise WriteProofError('The modern Artist dependency must precede its Album no-op')
    for row, result in zip(save['fields'], save['results']):
        if (type(result) is not dict or set(result) != {'operation_id', 'raw_value'}
                or result['operation_id'] != row['operation_id']):
            raise WriteProofError('Metadata completion prefix lost its exact field operation')
        _verify_result(row, result['raw_value'], save=save)
    return save


def validate_fifo(pending):
    """Resolve dependencies only against earlier exact unacknowledged operations."""
    if type(pending) not in (list, tuple) or len(pending) > 256:
        raise WriteProofError('Invalid complete metadata Save FIFO')
    seen: set[str] = set()
    operations: set[str] = set()
    prior: list[dict] = []
    for save in pending:
        validate(save)
        if save['id'] in seen or any(row['operation_id'] in operations for row in save['fields']):
            raise WriteProofError('Duplicate metadata Save or operation identity')
        for row in save['fields']:
            latest = None
            latest_row = None
            for predecessor in prior:
                if _same_song(save, predecessor):
                    for previous in predecessor['fields'][predecessor['cursor']:]:
                        if previous['field'] == row['field']:
                            latest = dict(save_id=predecessor['id'], operation_id=previous['operation_id'])
                            latest_row = previous
            if row['predecessor'] != latest:
                raise WriteProofError('Metadata Save lost its exact preceding same-field operation')
            if latest_row is not None:
                _causal_transition(row, latest_row)
        seen.add(save['id'])
        operations.update(row['operation_id'] for row in save['fields'])
        prior.append(save)
    return pending


def resolve_predecessor(successor, predecessor):
    """Transfer a known own raw result with the predecessor's canonical ACK.

    Preserve the successor's intended values, operation IDs and captured drafts.
    A coordinator commits this successor update in the same patch as the older
    cursor/result; no refresh, external edit or value-only match grants a rebase.
    """
    validate(successor)
    validate(predecessor)
    affected = [row for row in successor['fields'] if row['predecessor'] is not None
                and row['predecessor']['save_id'] == predecessor['id']]
    if not affected:
        return successor
    if not _same_song(successor, predecessor):
        raise WriteProofError('Metadata predecessor belongs to another source/song identity')
    completed = {row['operation_id']: (row, result) for row, result in zip(predecessor['fields'], predecessor['results'])}
    result = deepcopy(successor)
    for row in result['fields']:
        dependency = row['predecessor']
        if dependency is None or dependency['save_id'] != predecessor['id']:
            continue
        match = completed.get(dependency['operation_id'])
        if match is None:
            continue
        previous, effect = match
        if previous['field'] != row['field']:
            raise WriteProofError('Metadata predecessor operation belongs to another field')
        if row['field'] in metadata_catalog.TABLES:
            combined = {item['ID']:item for item in row['catalog']}
            for item in previous['catalog']:
                if item['ID'] in combined and not metadata_catalog.same_rows(combined[item['ID']],item):
                    raise WriteProofError('The queued native catalog meaning changed before its causal rebase')
                combined[item['ID']] = item
            row['catalog'] = metadata_catalog.selected({row['field']:list(combined.values())},row['field'],
                                                        effect['raw_value'],row['value'])
        row['raw_expected'] = effect['raw_value']
        row['expected'] = previous['value']
        row['noop'] = fields.same_raw(row['expected'], row['value'])
        row['predecessor'] = None
    validate(result)
    return result


def freeze_requests(save, requests):
    """Validate the complete request set before returning any dispatchable owner."""
    validate(save)
    if any(row['predecessor'] is not None for row in save['fields']):
        raise WriteProofError('Wait for the exact preceding metadata Save before capturing this gesture')
    if save['cursor'] or any(row['request'] is not None for row in save['fields']):
        raise WriteProofError('Captured metadata requests cannot be recaptured or replaced')
    wanted = {row['field'] for row in save['fields'] if not row['noop']}
    if type(requests) is not dict or set(requests) != wanted:
        raise WriteProofError('Every changed metadata field must be captured before source dispatch')
    result = deepcopy(save)
    for row in result['fields']:
        if not row['noop']:
            _validate_request(result, row, requests[row['field']])
            row['request'] = deepcopy(requests[row['field']])
    validate(result)
    return result


def next_field(save):
    """Caller still needs a fresh exact canonical verification before dispatch."""
    validate(save)
    if save['error'] or save['cursor'] == len(save['fields']):
        return None
    if any(row['predecessor'] is not None for row in save['fields']):
        raise WriteProofError('Wait for the exact preceding metadata Save before source dispatch')
    if not all(row['noop'] or row['request'] is not None for row in save['fields']):
        raise WriteProofError('The whole metadata Save must be captured before its first source write')
    return deepcopy(save['fields'][save['cursor']])


def durable_next_field(save, repository, path):
    """Worker preflight against the actual saved whole record, never RAM alone.

    The coordinator retains the returned repository proof through its source
    admission and must recheck current_verification before entering SQL. Later
    source/Restore/repository ownership changes remain independent fences.
    """
    row = next_field(save)
    proof = repository.verify_selected_values({path: save})
    if not repository.current_verification(proof):
        raise WriteProofError('Metadata Save canonical ownership changed before dispatch')
    return row, proof


def _verify_result(row, raw, *, save=None):
    name = row['field']
    contract = fields.field_contract(name)
    fields.raw_value(name, {contract.column: raw})
    if contract.encoding == 'related':
        if row['noop']:
            required = assertion_raw(save, row) if save is not None else row['raw_expected']
        elif row['profile'] == related.PROFILE:
            from .rekordbox_metadata_field_store import protocol_request
            required = related.result_raw(protocol_request(row['request']))
        elif name in ('album', 'genre', 'label'):
            required = row['request'][name + '_seed']['ID']
        elif row['request']['artist_seed'] is not None:
            required = row['request']['artist_seed']['ID']
        elif not row['value']:
            required = ''
        else:
            required = raw
            if raw not in (None, ''):
                legacy._native_id(raw)
                if raw not in row['request']['artist_pins']:
                    raise WriteProofError('Native Artist readback lost its captured identity')
            elif row['value']:
                raise WriteProofError('Native Artist readback lost its nonempty related identity')
    else:
        required = row['value']
    if not fields.same_raw(raw, required):
        raise WriteProofError('Native metadata result differs from its exact intended raw identity/value')


def result_related_uuid(row, raw):
    """A captured own seed/pin identifies a related result beyond its row ID."""
    if fields.field_contract(row['field']).encoding!='related' or row['request'] is None or raw in (None,''):
        return None
    if row['profile'] == related.PROFILE:
        from .rekordbox_metadata_field_store import protocol_request
        return related.result_uuid(protocol_request(row['request']))
    return row['request'][row['field']+'_pins'].get(raw)


def _verify_related_uuid(row, raw, observed_raw):
    expected=result_related_uuid(row,raw)
    if expected is not None and not fields.same_raw(observed_raw.get(fields.related_uuid_column(row['field'])),expected):
        raise WriteProofError('Native related metadata readback changed its captured UUID')


def acknowledge(save, *, scope, binding, observed_raw, written_raw, related_names, info, tokens, observed_catalogs=None):
    """Stage one verified ACK, preserving newer same-field and unrelated drafts.

    `written_raw` is the store's exact resulting Content row, not display text.
    Fresh readback must match it and the intended value. The returned Save and
    overlay/token maps must commit together before publication or compaction.
    """
    row = next_field(save)
    if row is None:
        raise WriteProofError('This metadata Save has no field to acknowledge')
    _binding(scope, binding)
    if scope != save['scope'] or binding != save['binding']:
        raise WriteProofError('Metadata readback belongs to another source/song identity')
    for native_row in (observed_raw, written_raw):
        expected_identity = dict(ID=binding['native_id'], UUID=binding['track_uuid'], FolderPath=binding['path'])
        if type(native_row) is not dict or any(not fields.same_raw(native_row.get(key), value)
                                              for key, value in expected_identity.items()):
            raise WriteProofError('Native metadata row belongs to another song identity/path')
    if any(item['profile'] == analysed_switch.PROFILE for item in save['fields']):
        analysed_switch.validate_eligibility(observed_raw)
    if any(item['profile'] == ordinary.PROFILE for item in save['fields']):
        ordinary.validate_eligibility(observed_raw)
    if any(item['profile'] == related.PROFILE for item in save['fields']):
        related.validate_eligibility(observed_raw)
    if row['profile'] == analysed_switch.PROFILE and not row['noop']:
        analysed_switch.validate_eligibility(written_raw)
    if row['profile'] == ordinary.PROFILE and not row['noop']:
        ordinary.validate_eligibility(written_raw)
    if row['profile'] == related.PROFILE and not row['noop']:
        related.validate_eligibility(written_raw)
    # A later field cannot complete the gesture while fresh readback already
    # contradicts an earlier acknowledged part of that same Save.
    for previous, result in zip(save['fields'], save['results']):
        name = previous['field']; contract = fields.field_contract(name)
        if not fields.same_raw(fields.raw_value(name, observed_raw), result['raw_value']):
            raise WriteProofError('A completed metadata field changed before the whole Save finished')
        _verify_related_uuid(previous,result['raw_value'],observed_raw)
        if contract.encoding == 'related' and related_names.get(name) != previous['value']:
            raise WriteProofError('A completed related metadata name changed before the whole Save finished')
        if name in metadata_catalog.TABLES:
            approved = metadata_catalog.selected({name:previous['catalog']},name,result['raw_value'],previous['value'])
            observed = metadata_catalog.selected(observed_catalogs,name,result['raw_value'],previous['value'])
            if not metadata_catalog.same_rows(approved,observed):
                raise WriteProofError('A completed catalog selection changed before the whole Save finished')
    name = row['field']
    contract = fields.field_contract(name)
    actual = fields.raw_value(name, observed_raw)
    written = fields.raw_value(name, written_raw)
    if not fields.same_raw(actual, written):
        raise WriteProofError('Native metadata readback differs from the exact writer result')
    _verify_result(row, actual, save=save)
    _verify_related_uuid(row,actual,observed_raw)
    if name in metadata_catalog.TABLES:
        selected = metadata_catalog.selected(observed_catalogs,name,row['raw_expected'],row['value'])
        if not metadata_catalog.same_rows(selected,row['catalog']):
            raise WriteProofError('Native catalog readback differs from its approved display/identity selection')
    if contract.encoding == 'related':
        if type(related_names) is not dict or related_names.get(name) != row['value']:
            raise WriteProofError('Native related metadata readback differs from its intended name')
    result = deepcopy(save)
    result['cursor'] += 1
    result['results'].append(dict(operation_id=row['operation_id'], raw_value=actual))
    updated_info, updated_tokens = info, tokens
    local = binding['local_id']
    editor = contract.editor
    proof = row['overlay']
    if (proof['present'] and type(info) is dict and type(tokens) is dict
            and type(info.get(local)) is dict and type(tokens.get(local)) is dict
            and info[local].get(editor) == proof['value'] and tokens[local].get(editor) == proof['token']):
        updated_info = dict(info)
        updated_tokens = dict(tokens)
        info_row, token_row = dict(info[local]), dict(tokens[local])
        info_row.pop(editor)
        token_row.pop(editor)
        if info_row:
            updated_info[local] = info_row
        else:
            updated_info.pop(local)
        if token_row:
            updated_tokens[local] = token_row
        else:
            updated_tokens.pop(local)
    return result, updated_info, updated_tokens

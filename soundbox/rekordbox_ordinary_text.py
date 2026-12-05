"""Adapt the established Title/Artist protocol to complete metadata Saves.

The existing pure planner, captured actor/album identities and SQL remain the
authority for text behavior. Pure Title/Artist edits with an existing legacy
permission keep their original controller path.
"""
from copy import deepcopy

from . import rekordbox_metadata_store as metadata
from .rekordbox_write import ConflictError, WriteProofError


PROFILE = metadata.ALBUM_PROFILE
REQUEST_FORMAT = 'soundbox-native-ordinary-text-request-v1'
FIELDS = ('title', 'artist')
snapshot = metadata._snapshot
value = metadata._value
validate_request = metadata.validate_request


def plan(observed, request, *, profile):
    if profile != PROFILE:
        raise WriteProofError('Text metadata requires its established album-aware profile')
    return metadata._plan(observed, request, profile=PROFILE)


def apply_rows(connection, changes, field, *, profile):
    if profile != PROFILE:
        raise WriteProofError('Text metadata lost its established SQL profile')
    return metadata._apply(connection, changes, field, profile=PROFILE)


def capture_request(connection, base):
    """Prepare the legacy capture on the caller's already guarded connection."""
    field = base['field']
    request = metadata.request_for(base['library_id'], base['track_id'], base['track_uuid'],
        base['path'], field, base['value'], base['expected'], operation_id=base['operation_id'])
    observed = snapshot(connection, request)
    if observed['target'] is None:
        raise ConflictError('The native metadata track is missing')
    if field == 'artist' and base['value'] != base['expected'] and observed['target'].get('AlbumID'):
        album = metadata._one(connection, 'djmdAlbum', observed['target']['AlbumID'])
        if album is None:
            raise ConflictError('The native metadata album is unavailable')
        request['album_context'] = dict(ID=album['ID'], UUID=album['UUID'], timestamp=metadata._stamp())
        request['timestamp'] = metadata._stamp()
        observed = snapshot(connection, request)
    if field == 'artist':
        request['artist_pins'] = {row['ID']: row['UUID'] for row in observed['artists']}
        matches = [row for row in observed['artists']
                   if row['Name'] == base['value'] and row['rb_local_deleted'] == 0]
        if base['value'] and not matches:
            seed = metadata.new_artist_seed()
            request['artist_pins'][seed['ID']] = seed['UUID']
            context = deepcopy(request.get('album_context'))
            if context:
                context['timestamp'] = metadata._stamp()
            request = metadata.request_for(base['library_id'], base['track_id'], base['track_uuid'],
                base['path'], field, base['value'], base['expected'], artist_seed=seed,
                operation_id=base['operation_id'], artist_pins=request['artist_pins'], album_context=context)
            observed = snapshot(connection, request)
        if base['value'] != base['expected']:
            prior = next((row for row in observed['artists']
                          if row['ID'] == observed['target']['ArtistID']), None)
            if (prior is not None and prior.get('rb_local_synced') == 1
                    and observed['references'].get(prior['ID']) == 1):
                request = metadata.request_for(base['library_id'], base['track_id'], base['track_uuid'],
                    base['path'], field, base['value'], base['expected'], artist_seed=request['artist_seed'],
                    operation_id=base['operation_id'], artist_pins=request['artist_pins'],
                    retirement_clock=metadata._stamp(), album_context=request.get('album_context'))
    plan(observed, request, profile=PROFILE)
    captured = {**request, 'raw_expected': base['raw_expected']}
    if field == 'artist':
        captured['album_expected'] = observed['target']['AlbumID']
    return captured

"""Bind existing table editors to the Track Info save path and prepared facts."""
from soundbox import metadata_catalog, metadata_fields
from soundbox.rekordbox_write import WriteProofError
from soundbox.track_info import EDITABLE

from .model import InlineMetadataContext
from .track_info import _edit_current, _edit_identity, _edit_owner, _native_form


_EDITORS = frozenset(('album', 'genre', 'year', 'comments', 'rating', 'label', 'color', 'key'))


def editable(window, track_id, field):
    """Use prepared source/song facts only; editing never opens the database."""
    library = getattr(window, 'lib', None)
    if (library is None or track_id not in library.tracks_by_id
            or getattr(window, '_shutting_down', False)
            or getattr(window, '_state_maintenance', False)):
        return False
    if library.source_kind != 'rekordbox-db':
        return field in _EDITORS and field in EDITABLE
    tags = getattr(window, 'tag_controller', None)
    if (field not in _EDITORS or tags is None or not tags.verified
            or track_id in library.source_binding_issues):
        return False
    track = library.tracks_by_id[track_id]
    contract = next(row for row in metadata_fields.FIELDS if row.editor == field)
    return (not track.imported and bool(track.source_uuid)
            and contract.column in track.source_metadata_raw
            and (field not in metadata_catalog.TABLES
                 or bool(library.source_metadata_catalogs.get(field))))


def _owner(window, track):
    tags = getattr(window, 'tag_controller', None)
    return (_edit_identity(window.lib, track), _edit_owner(window),
            getattr(tags, 'metadata_permission_epoch', None))


def current(window, context):
    library = getattr(window, 'lib', None)
    if library is None or not isinstance(context, InlineMetadataContext):
        return False
    track = library.tracks_by_id.get(context.track_id)
    if track is None or context.owner is None:
        return False
    return (_edit_current(window, context.owner[1])
            and _owner(window, track) == context.owner
            and editable(window, context.track_id, context.field))


def capture(window, track_id, field):
    if not editable(window, track_id, field):
        return None
    track = window.lib.tracks_by_id[track_id]
    row = next((row for row in window.model._rows if row.get('id') == track_id), None)
    if row is None:
        return None
    choices, values, catalogs, observations = _native_form(window, track)
    if values is not None and field in metadata_catalog.TABLES and not choices.get(field):
        return None
    baseline = (values or {}).get(field, row.get(field))
    value = '' if baseline is None else str(baseline)
    displayed = row.get(field)
    display_value = '' if displayed is None else str(displayed)
    display_values = ()
    options = ()
    if field in choices:
        options = tuple(choices[field])
        if field in metadata_catalog.TABLES and all(token != '0' for token, _caption in options):
            options = (('0', 'None'), *options)
        if field == 'key':
            display_values = (('0', ''), *tuple((item['ID'], metadata_catalog.label(field, item))
                                   for item in catalogs[field]
                                   if any(token == item.get('ID') for token, _ in options)))
        else:
            display_values = tuple((token, token) for token, _ in options)
    elif field == 'color' and values is None:
        options = tuple((str(token), caption) for token, caption in enumerate(metadata_catalog.COLOR_NAMES))
    elif field == 'rating':
        options = tuple((str(token), 'Unrated' if token == 0 else '★' * token) for token in range(6))
    # Missing native IDs remain visible as their exact baseline, never inferred
    # from a musical alias, color caption or display placeholder.
    if options and all(token != value for token, _ in options):
        options = (*options, (value, str(row.get(field) or 'None')))
        display_values = (*display_values, (value, str(row.get(field) or '')))
    return InlineMetadataContext(field, track_id, value, display_value,
                                 options, display_values, catalogs, observations, _owner(window, track))


def save(window, context, field, track_id, value):
    if (not current(window, context) or context.field != field
            or context.track_id != track_id):
        window._flash_status('The song or library changed; reopen this editor', 8)
        return False
    try:
        accepted = window._save_track_info(track_id, {field: value},
                                          native_catalogs=context.catalogs,
                                          native_observations=context.observations)
        # Acceptance detaches a bound intent before its eventual durable save.
        # The original editor owner still fences a reentrant source/Restore.
        return bool(accepted) and current(window, context)
    except (ValueError, WriteProofError) as error:
        window._flash_status(str(error), 12)
        return False

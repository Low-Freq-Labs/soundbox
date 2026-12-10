"""BPM/key refresh admission through the existing prep and metadata writers."""
from copy import deepcopy
from dataclasses import asdict
from uuid import uuid4

from soundbox import metadata_catalog, prep_edits as edits, reanalysis, local_grid
from soundbox.pcm_endpoint import capture_pcm_endpoint
from soundbox.rekordbox_grid import AmbiguousGridEnd, GridEdit, read_grid, transform_grid
from soundbox.rekordbox_write import WriteProofError, assert_rekordbox_closed


def _key_owner(window, track):
    controller = getattr(window, 'metadata_controller', None)
    admission = getattr(controller, 'admission', None)
    binding = (track.track_id, track.native_id, track.source_uuid, track.source_native_path or str(track.path))
    operations = list(admission._operations(binding)) if admission is not None else []
    info = window.settings.get('track_info', {}).get(track.track_id, {})
    tokens = window.settings.get('metadata_field_tokens', {}).get(track.track_id, {})
    return dict(raw=deepcopy(track.source_metadata_raw.get('KeyID')), source_value=str(track.key or ''),
                bpm_overlay_present='bpm' in info, bpm_overlay=info.get('bpm'), bpm_token=tokens.get('bpm'),
                overlay_present='key' in info, overlay=info.get('key'), token=tokens.get('key'), operations=operations)


def capture(window, track, preferences):
    native = bool(not track.imported and track.source_analysis_path and window.lib.source_kind == 'rekordbox-db')
    metadata = getattr(window, 'metadata_controller', None)
    profile = ''
    catalogs = {}
    if native and preferences['key']:
        if metadata is None:
            raise ValueError('Key saving is unavailable for this library')
        profile = metadata.whole_saves._profiles(window.lib, track, ('key',))['key']
        catalogs = {'key': deepcopy(window.lib.source_metadata_catalogs.get('key', []))}
        metadata_catalog.validate(catalogs)
    prep = getattr(window, 'prep_controller', None)
    view = prep.grid_view(track.track_id) if prep is not None else None
    projected_bpm = f'{view[1]:.2f}' if view is not None else str(track.bpm or '')
    draft = reanalysis.draft_owner(window._analysis_result(track))
    if draft is not None and prep is not None:
        steps = sum(row.get('grid_steps', 0) for row in prep.state_lane.queue
                    if row.get('kind') == 'admit' and row.get('tid') == track.track_id)
        if steps:draft = {**draft, 'revision': draft['revision'] + steps}
    result = dict(format=reanalysis.FORMAT, session=reanalysis.SESSION, native=native, bpm=projected_bpm,
        key_raw=deepcopy(track.source_metadata_raw.get('KeyID')), catalogs=catalogs, key_profile=profile,
        key_owner=_key_owner(window, track),
        grid_epoch=getattr(prep, '_analysis_grid_epochs', {}).get(track.track_id, 0),
        key_epoch=getattr(metadata, '_analysis_key_epochs', {}).get(track.track_id, 0),
        draft=draft)
    return reanalysis.validate(result)


def epoch(window):
    repository = getattr(window, '_state_repository', None)
    source = getattr(window, '_prep_source_occurrence', None)
    return (repository, getattr(repository, 'generation', None),
        getattr(getattr(repository, 'area', None), 'generation', None), source() if callable(source) else window.lib)


def current(window, track, captured, *, component):
    reanalysis.validate(captured)
    if captured['session'] != reanalysis.SESSION:
        raise ValueError('Interrupted Analyze needs a fresh request; earlier saved results are preserved')
    if component == 'key':
        metadata = getattr(window, 'metadata_controller', None)
        if (getattr(metadata, '_analysis_key_epochs', {}).get(track.track_id, 0) != captured['key_epoch']
                or {name: value for name, value in _key_owner(window, track).items() if not name.startswith('bpm_')}
                    != {name: value for name, value in captured['key_owner'].items() if not name.startswith('bpm_')}):
            raise ValueError('Key was edited after Analyze; the newer edit is preserved')
    else:
        prep = getattr(window, 'prep_controller', None)
        if getattr(prep, '_analysis_grid_epochs', {}).get(track.track_id, 0) != captured['grid_epoch']:
            raise ValueError('BPM/grid was edited after Analyze; the newer edit is preserved')
        if captured['native'] and round(float(track.bpm or 0) * 100) != round(float(captured['bpm'] or 0) * 100):
            raise ValueError('The saved BPM changed after Analyze; analyze the current version again')
        if not captured['native']:
            if reanalysis.draft_owner(window._analysis_result(track)) != captured['draft']:
                raise ValueError('BPM/grid was edited after Analyze; the newer edit is preserved')
            owner = _key_owner(window, track)
            for name in ('bpm_overlay_present', 'bpm_overlay', 'bpm_token'):
                if owner.get(name) != captured['key_owner'].get(name):
                    raise ValueError('BPM was edited after Analyze; the newer edit is preserved')


def native_grid_snapshot(factory, library, track, captured):
    """Worker-only predecessor observation before DSP, never a write grant."""
    if not captured['native']:
        return None
    assert_rekordbox_closed()
    grid = factory(library, track)
    authority = getattr(grid, 'authority', None)
    if authority is not None and not getattr(authority, 'manual_bpm_accepted', False):
        raise ValueError('Detected BPM saving requires this library’s manual-BPM permission')
    snapshot = grid.snapshot()
    if snapshot is not None and (snapshot.track['ID'], snapshot.track['UUID'], snapshot.track['FolderPath']) != (
            track.native_id, track.source_uuid, str(track.native_path)):
        raise ValueError('The saved grid belongs to another native song')
    if snapshot is None:
        raise ValueError('The saved beat grid is unavailable')
    if snapshot.track['BPM'] != round(float(captured['bpm']) * 100):
        raise ValueError('The saved BPM changed before analysis; refresh and analyze again')
    if snapshot.track['KeyID'] != captured['key_raw']:
        raise ValueError('The saved Key changed before analysis; refresh and analyze again')
    if snapshot.track['Analysed'] & 0x80:
        raise ValueError('Analysis Lock is on in rekordbox')
    return snapshot


def native_grid_intention(track, detected, snapshot):
    """Pure existing bpm request, using captured native rows and native EOF rules."""
    if not detected.get('beats') or detected.get('bpm') is None:
        return None
    value = round(detected['bpm'] * 100)
    request = GridEdit(track.native_id, track.source_uuid, snapshot.revision, 'bpm', value)
    try:
        dat, _ext = transform_grid(snapshot.dat, snapshot.ext, 'bpm', value)
    except AmbiguousGridEnd:
        endpoint = capture_pcm_endpoint(str(track.path))
        dat, _ext = transform_grid(snapshot.dat, snapshot.ext, 'bpm', value, exact_end_ms=endpoint['end_ms'])
    before = [[b.number, b.time_ms, b.tempo / 100] for b in read_grid(snapshot.dat)]
    after = [[b.number, b.time_ms, b.tempo / 100] for b in read_grid(dat)]
    if before == after:
        return None
    operation_id = str(uuid4())
    operation = dict(id=operation_id, kind='grid', operation='bpm', value=value,
        page='', slot=0, position=None, before=edits.digest(before), after=edits.digest(after))
    job = dict(analysis_audio=True, version=2, id=str(uuid4()), track_id=track.track_id, path=str(track.path),
        epoch=list(detected['epoch']), native_ready=True, sha256=detected['sha256'],
        duration=detected['duration'], source='',
        library_id='', grid=after, cues=[], operations=[operation],
        prepared=dict(operation_id=operation_id, kind='grid', request={**asdict(request), 'nudges': list(request.nudges)}), error='',
        native_id=track.native_id, source_uuid=track.source_uuid, native_path=str(track.native_path))
    return job


def stage_local_grid(window, track, record, raw):
    """Append the fresh tempo after pre-Analyze local prep, preserving cue FIFO."""
    prep = getattr(window, 'prep_controller', None)
    prior = prep.job(track.track_id) if prep is not None else None
    if prior is None or prior.get('native_ready') or not raw.get('beats') or raw.get('bpm') is None:
        return
    base = prior
    if not base['grid']:
        old = local_grid.effective_result(record)
        base = {**base, 'grid': deepcopy(old['beats'])}
    after = edits.operation(base, 'grid', 'bpm', round(raw['bpm'] * 100))
    if after != prior:
        window.settings[edits.KEY] = [after if job['track_id'] == track.track_id else job
                                     for job in window.settings.get(edits.KEY, [])]


def stage(window, track, job, raw, grid_intention):
    """Stage source intentions into the caller's one analysis checkpoint save."""
    captured = job['reanalysis']
    component = 'bpm' if job['preferences']['bpm'] and job.get('phase', 'bpm') == 'bpm' else 'key'
    if not captured['native']:
        updates = {}
        if component == 'bpm' and raw.get('beats') and raw.get('bpm') is not None:
            updates['bpm'] = f"{raw['bpm']:.2f}"
        if component == 'key' and raw.get('key') is not None:
            updates['key'] = raw['key']
        if updates:
            rows = window.settings.get('track_info', {})
            window.settings['track_info'] = {**rows, track.track_id: {**rows.get(track.track_id, {}), **updates}}
        return
    current(window, track, captured, component=component)
    if component == 'bpm':
        if grid_intention is None:
            return
        prep = window.prep_controller
        if prep.job(track.track_id) is not None or prep.state_lane.job(track.track_id) is not None:
            raise ValueError('Newer cue/grid edits are pending; Analyze did not replace them')
        selected = {**grid_intention, 'source': str(window.lib.source), 'library_id': window.lib.source_library_id,
                    'cues': edits.cues(track.source_cues or [])}
        queue = [*window.settings.get(edits.KEY, []), selected]
        edits.validate(queue)
        window.settings[edits.KEY] = queue
    elif raw.get('key') is not None:
        rows = [row for row in captured['catalogs'].get('key', [])
                if row.get('rb_local_deleted') == 0 and metadata_catalog.label('key', row) == raw['key']]
        if len(rows) != 1:
            raise WriteProofError('The detected key has no unique existing native Key identity')
        window.metadata_controller.whole_saves.stage_analysis_key(track, rows[0]['ID'], captured,
            {'sha256': raw['sha256'], 'epoch': raw['epoch']})

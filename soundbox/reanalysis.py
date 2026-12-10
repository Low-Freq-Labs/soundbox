"""Captured BPM/key refresh policy; no source mutation or desktop dependencies."""
from copy import deepcopy
from uuid import uuid4

from . import analysis, local_grid

FORMAT = 'soundbox-bpm-key-refresh-v1'
SESSION = uuid4().hex
_FIELDS = {'format', 'native', 'bpm', 'key_raw', 'catalogs', 'key_profile',
           'key_owner', 'grid_epoch', 'key_epoch', 'draft', 'session'}


def validate(capture):
    if type(capture) is not dict or set(capture) != _FIELDS or capture['format'] != FORMAT:
        raise ValueError('Unknown BPM/key refresh capture')
    if (type(capture['session']) is not str or len(capture['session']) != 32
            or any(c not in '0123456789abcdef' for c in capture['session'])
            or type(capture['native']) is not bool or type(capture['bpm']) is not str
            or len(capture['bpm']) > 128 or type(capture['key_profile']) is not str
            or any(type(capture[k]) is not int or capture[k] < 0 for k in ('grid_epoch', 'key_epoch'))
            or type(capture['key_owner']) is not dict or type(capture['catalogs']) is not dict):
        raise ValueError('Invalid BPM/key refresh ownership')
    from . import metadata_catalog
    metadata_catalog.validate(capture['catalogs'])
    draft = capture['draft']
    if draft is not None and (type(draft) is not dict or set(draft) != {'sha256', 'revision'}
            or type(draft['sha256']) is not str or len(draft['sha256']) != 64
            or any(c not in '0123456789abcdef' for c in draft['sha256'])
            or type(draft['revision']) is not int or not 0 <= draft['revision'] < 2**63):
        raise ValueError('Invalid captured local grid owner')
    return capture


def draft_owner(record):
    if record is None:
        return None
    return {'sha256': record['sha256'], 'revision': (record.get('grid_draft') or {}).get('revision', 0)}


def merge_local(previous, detected, preferences, capture):
    """Refresh only the captured local tempo; retain its beat anchor and cues."""
    validate(capture)
    result = analysis.merge_result(previous, detected, preferences)
    if (not preferences['bpm'] or not detected.get('beats') or detected.get('bpm') is None
            or not previous or previous['sha256'] != detected['sha256']
            or draft_owner(previous) != capture['draft']):
        return result
    old = local_grid.effective_result(previous)
    if not old.get('beats'):
        return result
    # Use the same constant-grid/hundredths arithmetic as a manual BPM entry.
    updated = local_grid.edit(previous, 'bpm', round(detected['bpm'] * 100))
    if updated.get('grid_draft'):
        result['grid_draft'] = deepcopy(updated['grid_draft'])
    else:
        result['grid_draft'] = dict(origin='manual', base_sha256=result['sha256'],
            revision=(previous.get('grid_draft') or {}).get('revision', 0) + 1,
            beats=deepcopy(old['beats']), bpm=round(detected['bpm'] * 100) / 100)
    # Explicit Analyze never changes the optional first cue or cue ownership.
    if previous.get('cue_draft') is None and previous.get('first_cue') is not None:
        from .local_cues import cues
        result['cue_draft'] = dict(origin='manual', base_sha256=result['sha256'],
            revision=1, cues=cues(previous))
    result['first_cue'] = None
    analysis.validate_result(result)
    return result


def validate_audio(proof):
    if (type(proof) is not dict or set(proof) != {'sha256', 'epoch'}
            or type(proof['sha256']) is not str or len(proof['sha256']) != 64
            or any(c not in '0123456789abcdef' for c in proof['sha256'])
            or type(proof['epoch']) is not list or len(proof['epoch']) != 5
            or any(type(value) is not int or value < 0 for value in proof['epoch'])
            or proof['epoch'][2] <= 0):
        raise ValueError('Invalid detected audio ownership')
    return proof


def check_audio_epoch(path, proof):
    """Fresh selected-file guard; no newer bytes inherit a detected result."""
    from pathlib import Path
    validate_audio(proof)
    if analysis.identity(Path(path).stat()) != proof['epoch']:
        raise ValueError('Audio changed after analysis; analyze the current file again')


def verify_audio(path, proof):
    """Worker-only stable SHA acquisition before a detector-owned source save."""
    from pathlib import Path
    import tempfile
    from .source_acquisition import SourceContract, acquire_source
    check_audio_epoch(path, proof)
    canonical = Path(path).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='soundbox-detected-audio-') as directory:
        with acquire_source(SourceContract(canonical, proof['epoch'][2], proof['sha256']),
                            Path(directory).resolve()) as captured:
            if analysis.identity(captured.observation) != proof['epoch']:
                raise ValueError('Audio changed after analysis; analyze the current file again')
    check_audio_epoch(path, proof)
    if Path(path).resolve(strict=True) != canonical:
        raise ValueError('Audio path changed after analysis; analyze the current file again')



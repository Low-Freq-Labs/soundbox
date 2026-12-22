"""Durable working intentions, not a second musical library or source authority."""
from copy import deepcopy
import hashlib
import json
import math
from uuid import UUID, uuid4

from .grid_tempo_intents import plan_grid_step, update_history, valid_bits, valid_halves
from .rekordbox_grid import (Beat, inverse_half, shift_grid, timed_grid_edit,
                             transform_beats, valid_inverse, valid_pickups)

KEY = 'pending_prep_edits'


def _hex(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def _uuid(value):
    try:return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:return False


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def cues(values):
    return sorted([dict(kind=c['kind'], slot=c['slot'], position_ms=c['position_ms'],
                        end_ms=c.get('end_ms', -1), type=c.get('type', 'single'),
                        label=c.get('label', c.get('comment', ''))) for c in values or []],
                  key=lambda c: (c['kind'], c['slot']))


def cue_end_ms(duration):
    """Last whole ms in audio, allowing one float step for seconds conversion."""
    return math.floor(math.nextafter(duration * 1000, math.inf))


def cue_edit(values, page, slot, operation, position=None):
    if page not in ('hot', 'memory') or type(slot) is not int or not 0 <= slot < 8:
        raise ValueError('Invalid cue slot')
    result = cues(values)
    target = next((c for c in result if (c['kind'], c['slot']) == (page, slot)), None)
    if operation == 'delete':
        if target is None:return result
        result.remove(target)
    elif operation == 'add':
        if target is not None:return result
        if type(position) is not int or position < 0:raise ValueError('Invalid cue position')
        if page == 'memory' and any(c['kind'] == page and c['position_ms'] == position for c in result):return result
        result.append(dict(kind=page, slot=slot, position_ms=position, end_ms=-1, type='single', label=''))
    else:raise ValueError('Invalid cue operation')
    memory = sorted((c for c in result if c['kind'] == 'memory'), key=lambda c: c['position_ms'])
    for i, cue in enumerate(memory):cue['slot'] = i
    if page=='memory' and operation=='add' and len(memory) > 8:raise ValueError('All memory cue slots are occupied')
    return cues([c for c in result if c['kind'] == 'hot']+memory)


def grid_edit(rows, operation, value, duration, *, native=False, pickups=(), inverse=None):
    before = tuple(Beat(r[0], round(r[2]*100), r[1]) for r in rows)
    milliseconds = duration * 1000
    end = math.floor(milliseconds)
    if inverse is not None:
        after = inverse_half(before, operation, value, inverse)
    elif pickups:
        if operation != 'shift':
            raise ValueError('Only a shift can restore clipped beats')
        after = shift_grid(before, value, pickups=pickups)
    elif native and operation in ('double', 'bpm'):
        # Seconds serialized from whole milliseconds can round a single
        # floating-point step to either side of the exact timestamp.
        end = math.floor(math.nextafter(milliseconds, math.inf))
        fractional = math.nextafter(milliseconds, -math.inf) > end
        after = timed_grid_edit(before, operation, value, end, fractional=fractional)
    else:
        after = transform_beats(before, operation, value, end_bounds_ms=(end, end))
    # Native shifts retain the terminal grid row even after it moves past EOF.
    # That row may return inside the audio on a later left nudge.
    if not native:after = tuple(b for b in after if b.time_ms <= end)
    if not after:raise ValueError('Grid edit extends beyond the captured audio')
    return [[b.number, b.time_ms, b.tempo/100] for b in after]


def retryable_grid_endpoint(job):
    """A validated prepared tempo head rejected by the old endpoint check.

    A new prep gesture can resume this exact request. The writer must still
    verify its revision, audio end and intended output before publication.
    """
    if not job or job.get('error') != 'Unverified grid/audio end bounds':
        return False
    prepared = job.get('prepared')
    if job['version'] != 2 or not prepared or prepared['kind'] != 'grid':
        return False
    request = prepared['request']
    return (request['operation'] in ('double', 'bpm')
            and request['track_id'] == job.get('native_id')
            and request['track_uuid'] == job.get('source_uuid'))


def operation(job, kind, action, value=0, *, page='', slot=0, position=None):
    before = job['grid'] if kind == 'grid' else job['cues']
    if kind == 'grid':
        action, value, pickups, history, inverse = plan_grid_step(before, action, value, job)
    after = (grid_edit(before, action, value, job['duration'], native=job['version']==2,
                       pickups=pickups, inverse=inverse) if kind == 'grid'
             else cue_edit(before, page, slot, action, position))
    if after == before:return deepcopy(job)
    if kind == 'cue' and position is not None and position > cue_end_ms(job['duration']):
        raise ValueError('Cue is outside the loaded audio')
    # A grid transform already owns fresh rows. Do not copy the entire old grid
    # merely to replace that copy; all retained fields still detach normally.
    result = deepcopy({key:item for key,item in job.items() if key != 'grid'}) if kind == 'grid' else deepcopy(job)
    if kind == 'grid':
        update_history(result, history)
    if retryable_grid_endpoint(job):
        result['error'] = ''
    result['operations'].append(dict(id=str(uuid4()), kind=kind, operation=action, value=value,
        page=page, slot=slot, position=position, before=digest(before), after=digest(after)))
    if kind == 'grid' and pickups:
        result['operations'][-1]['pickups'] = pickups
    if kind == 'grid' and inverse:
        result['operations'][-1]['inverse'] = inverse
    result['grid' if kind == 'grid' else 'cues'] = after
    validate([result])
    return result


def validate(queue):
    if not isinstance(queue, list) or len(queue) > 256:raise ValueError('Invalid pending prep queue')
    seen = set()
    for job in queue:
        if (not isinstance(job, dict) or job.get('version') not in (1,2)
                or not all(isinstance(job.get(k), str) for k in ('id','track_id','source','library_id','path','sha256','error'))
                or not job['track_id'] or job['track_id'] in seen or not job['path'].startswith('/')
                or not isinstance(job.get('epoch'),list) or len(job['epoch']) != 5 or any(type(n) is not int or n < 0 for n in job['epoch'])
                or not _uuid(job['id']) or type(job.get('native_ready')) is not bool
                or type(job.get('duration')) not in (int,float) or not math.isfinite(job['duration']) or not 0 < job['duration'] <= 86400
                or not valid_pickups(job.get('pickups', ()))
                or not valid_halves(job)
                or 'rebuild_tempo' in job and (job['rebuild_tempo'] is not True or not job.get('tempo_bits'))
                or not valid_bits(job.get('tempo_bits', ''))
                or not isinstance(job.get('grid'), list) or len(job['grid']) > 400000
                or not isinstance(job.get('cues'), list) or len(job['cues']) > 32
                or not isinstance(job.get('operations'), list) or not 0 < len(job['operations']) <= 2048
                or job.get('prepared') is not None and not isinstance(job['prepared'], dict)):
            raise ValueError('Invalid pending prep identity')
        if job['version']==2 and not job['native_ready']:raise ValueError('Native prep requires registered analysis')
        if 'analysis_audio' in job:
            if job['analysis_audio'] is not True or job['version'] != 2:
                raise ValueError('Invalid detected BPM audio ownership')
            from .reanalysis import validate_audio
            validate_audio({'sha256': job['sha256'], 'epoch': list(job['epoch'])})
        binding_keys=('native_id','source_uuid','native_path')
        if any(key in job for key in binding_keys):
            if (any(not isinstance(job.get(key),str) or not job[key] or '\0' in job[key]
                    for key in binding_keys)
                    or len(job['native_id'])>128 or len(job['source_uuid'])>128
                    or len(job['native_path'])>32768 or not job['native_path'].startswith('/')):
                raise ValueError('Invalid captured prep track binding')
        if (type(job.get('identity_pending',False)) is not bool or job.get('identity_pending') and
                (job['version']!=1 or not _hex(job['sha256']) or job['prepared'] is not None)):
            raise ValueError('Invalid pending prep audio proof')
        seen.add(job['track_id'])
        if job['sha256'] and not _hex(job['sha256']):
            raise ValueError('Invalid pending audio digest')
        capture_end = cue_end_ms(job['duration'])
        # Existing native points and loop ends can round up to the displayed
        # duration. Preserve them verbatim. New operations still use capture_end.
        cue_end = round(job['duration'] * 1000) if job['version'] == 2 else capture_end
        cue_ids = set()
        for cue in job['cues']:
            if (not isinstance(cue,dict) or cue.get('kind') not in ('hot','memory')
                    or type(cue.get('slot')) is not int or not 0 <= cue['slot'] < 32
                    or cue['kind']=='hot' and cue['slot'] >= 16
                    or type(cue.get('position_ms')) is not int or not 0 <= cue['position_ms'] <= cue_end
                    or type(cue.get('end_ms')) is not int
                    or cue.get('type') not in ('single','loop') or not isinstance(cue.get('label'),str)
                    or (cue['type']=='single' and cue['end_ms']!=-1)
                    or (cue['type']=='loop' and not cue['position_ms'] < cue['end_ms'] <= cue_end)
                    or (cue['kind'],cue['slot']) in cue_ids):
                raise ValueError('Invalid pending cue')
            cue_ids.add((cue['kind'],cue['slot']))
        previous = -1
        for row in job['grid']:
            if (not isinstance(row, list) or len(row) != 3 or type(row[0]) is not int or row[0] not in (1,2,3,4)
                    or type(row[1]) is not int or not previous < row[1] <= (0xffffffff if job['version']==2 else job['duration']*1000)
                    or type(row[2]) not in (int,float) or not math.isfinite(row[2]) or not 0.01 <= row[2] <= 655.35):
                raise ValueError('Invalid pending grid')
            previous = row[1]
        ids = set()
        for op in job['operations']:
            if (not isinstance(op,dict) or op.get('kind') not in ('grid','cue')
                    or not _uuid(op.get('id')) or op['id'] in ids
                    or op.get('operation') not in (('shift','downbeat','bpm','double','halve') if op['kind']=='grid' else ('add','delete'))
                    or type(op.get('value')) is not int
                    or any(not _hex(op.get(k)) for k in ('before','after'))
                    or op['kind']=='cue' and (op.get('page') not in ('hot','memory')
                        or type(op.get('slot')) is not int or not 0 <= op['slot'] < 8
                        or op.get('position') is not None and (type(op['position']) is not int or not 0 <= op['position'] <= capture_end)
                        or op['operation']=='add' and op.get('position') is None)):
                raise ValueError('Invalid pending prep operation')
            if 'pickups' in op and (op['kind'] != 'grid' or op['operation'] != 'shift'
                    or not op['value'] or not op['pickups'] or not valid_pickups(op['pickups'])):
                raise ValueError('Invalid clipped grid prefix')
            if 'inverse' in op and (op['kind'] != 'grid' or op['operation'] not in ('double', 'bpm')
                    or not valid_inverse(op['inverse'])):
                raise ValueError('Invalid inverse Half operation')
            ids.add(op['id'])
        prepared=job['prepared']
        if prepared is not None:
            first=job['operations'][0];request=prepared.get('request')
            if (prepared.get('operation_id')!=first['id'] or prepared.get('kind')!=first['kind']
                    or not isinstance(request,dict) or not _hex(request.get('revision'))
                    or not isinstance(request.get('track_id'),str) or not request['track_id']
                    or not _uuid(request.get('track_uuid')) or request.get('operation')!=first['operation']):
                raise ValueError('Invalid prepared prep request')
            expected=({'track_id','track_uuid','revision','operation','value','nudges'} if first['kind']=='grid'
                      else {'track_id','track_uuid','revision','page','slot','operation','position_ms','cue_id','cue_uuid'})
            if 'pickups' in first:
                expected.add('pickups')
                if request.get('pickups') != first['pickups'] or not valid_pickups(request['pickups']):
                    raise ValueError('Prepared shift changed its clipped beats')
            if 'inverse' in first:
                expected.add('inverse')
                if request.get('inverse') != first['inverse'] or not valid_inverse(request['inverse']):
                    raise ValueError('Prepared inverse changed its Half evidence')
            if (set(request)!=expected or first['kind']=='grid' and (request['value']!=first['value'] or request['nudges'] not in ([],()))
                    or first['kind']=='cue' and (request['page']!=first['page'] or request['slot']!=first['slot']
                        or request['position_ms']!=first['position']
                        or not all(isinstance(request[k],str) for k in ('cue_id','cue_uuid')))):
                raise ValueError('Prepared prep request differs from the intention')
    return queue


def upgrade_native(job, rows, cue_rows, *, committed=False):
    """Replay proven legacy intentions with native EOF semantics; never source SQL.

    A committed prepared request must already have a verified native receipt.
    Positive shift is exactly invertible, then its BEFORE digest proves the base.
    Other ambiguous committed transformations retain their evidence for review.
    """
    validate([job]);result=deepcopy(job)
    if result['version']==2:return result
    grid=deepcopy(rows);cue_values=cues(cue_rows);first=result['operations'][0]
    if committed:
        if first['kind']!='grid' or first['operation']!='shift' or first['value']<=0:
            raise ValueError('Legacy committed prep needs an exact invertible base')
        grid=grid_edit(grid,'shift',-first['value'],result['duration'],native=True)
        if digest(grid)!=first['before']:raise ValueError('Legacy prep original grid cannot be proven')
    legacy_grid=deepcopy(grid);legacy_cues=deepcopy(cue_values)
    for op in result['operations']:
        is_grid=op['kind']=='grid'
        before=legacy_grid if is_grid else legacy_cues
        if digest(before)!=op['before']:raise ValueError('Legacy prep intention chain changed')
        after=(grid_edit(before,op['operation'],op['value'],result['duration'],pickups=op.get('pickups', ()),
                         inverse=op.get('inverse')) if is_grid else
               cue_edit(before,op['page'],op['slot'],op['operation'],op['position']))
        if digest(after)!=op['after']:raise ValueError('Legacy prep operation cannot be verified')
        native_before=grid if is_grid else cue_values
        native_after=(grid_edit(grid,op['operation'],op['value'],result['duration'],native=True,
                                pickups=op.get('pickups', ()), inverse=op.get('inverse')) if is_grid else after)
        op['before']=digest(native_before);op['after']=digest(native_after)
        if is_grid:legacy_grid=after;grid=native_after
        else:legacy_cues=after;cue_values=native_after
    if (any(op['kind']=='grid' for op in job['operations']) and legacy_grid!=job['grid']
            or legacy_cues!=cues(job['cues'])):
        raise ValueError('Legacy prep final view changed')
    result.update(version=2,native_ready=True,grid=grid,cues=cue_values,error='')
    validate([result]);return result

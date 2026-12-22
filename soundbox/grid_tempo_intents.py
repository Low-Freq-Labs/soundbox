"""Keep the low bits lost to PQTZ hundredth-BPM storage across grid gestures."""
import json

from .state_io import atomic_bytes
from .rekordbox_grid import Beat, _validated, capture_half, inverse_half, valid_inverse, valid_pickups
from .rekordbox_write import WriteProofError


def resolve_grid_gesture(rows, operation, value=0):
    """Use real manual BPM for doubling beyond the qualified short lead-in.

    Manual BPM preserves the captured first beat and bar phase. Ordinary
    doubling retains its distinct native behavior, including leading half-beats.
    Invalid grids keep their original operation and ordinary refusal path.
    """
    if operation != 'double' or type(value) is not int or value != 0 or not rows:
        return operation, value
    try:
        first = rows[0]
        tempo = round(first[2] * 100)
        if not 1 <= tempo <= 32767:
            return operation, value
        # A single surviving anchor cannot supply a midpoint. Only use
        # the separately authorized constant-BPM rebuild for a short lead.
        long_lead = first[1] * tempo >= 6000000
        if len(rows) == 1 and long_lead:
            return operation, value
        if len(rows) > 1 and not long_lead:
            return operation, value
        beats = _validated(tuple(Beat(row[0], round(row[2] * 100), row[1]) for row in rows))
        if any(beat.tempo != tempo for beat in beats):
            return operation, value
    except (IndexError, TypeError, ValueError, OverflowError, WriteProofError):
        return operation, value
    return 'bpm', tempo * 2


def valid_bits(bits):
    return (isinstance(bits, str) and len(bits) <= 15
            and (not bits or bits.startswith('1')) and not set(bits) - {'0', '1'})


def tempo_step(rows, operation, value, bits):
    """Return the native operation, its value and the next remainder stack."""
    if not valid_bits(bits):
        raise ValueError('Invalid pending grid tempo history')
    if operation == 'double' and value != 0:
        raise WriteProofError('Invalid grid operation')
    if operation == 'bpm':
        return operation, value, ''
    if not rows or type(value) is not int or value != 0 or operation not in ('halve', 'double'):
        return operation, value, bits
    tempo = round(rows[0][2] * 100)
    if operation == 'halve':
        return operation, value, (bits + str(tempo % 2)).lstrip('0')
    resolved, target = resolve_grid_gesture(rows, operation, value)
    if bits.endswith('1'):
        target = tempo * 2 + 1
    return resolved, target, bits[:-1]


def pickup_step(rows, action, value, prior):
    """Return exact prefix for this edit and still-negative beats for the next."""
    if action != 'shift' or not rows or type(value) is not int:
        return [], []
    if value >= 0:
        return list(prior) if value else [], [[t + value, bpm] for t, bpm in prior if t + value < 0]
    pending = [[t + value, bpm] for t, bpm in prior]
    if rows[0][1] + value < 0:
        for row in rows:
            if row[1] + value >= 0:
                break
            pending.append([row[1] + value, round(row[2] * 100)])
    return pending[len(prior):], pending


def grid_step(rows, operation, value, prior):
    """Resolve a gesture and its continuation from the same projected rows."""
    action, target, bits = tempo_step(rows, operation, value, prior.get('tempo_bits', ''))
    # Once a single anchor forced a rebuild, midpoint subdivision would
    # magnify the timing error of the rounded slow BPM across the track.
    # Re-anchor at each restored tempo until all lost bits are recovered.
    rebuild = prior.get('rebuild_tempo', False)
    if operation == 'double' and rebuild and action == 'double':
        action, target = 'bpm', target or round(rows[0][2] * 100) * 2
    pickups, pending = pickup_step(rows, action, target, prior.get('pickups', ()))
    history = {}
    if bits:
        history['tempo_bits'] = bits
        if rebuild or action == 'bpm':
            history['rebuild_tempo'] = True
    if pending:
        history['pickups'] = pending
    return action, target, pickups, history


def valid_halves(job):
    frames = job.get('halves', ())
    return (type(job.get('manual_phase', False)) is bool
            and isinstance(frames, (list, tuple)) and len(frames) <= 15
            and all(valid_inverse(frame) for frame in frames))


def plan_grid_step(rows, operation, value, prior):
    """The projected preview and worker composition use the same exact parent."""
    action, target, pickups, history = grid_step(rows, operation, value, prior)
    frames = prior.get('halves', ())
    inverse = None
    if operation == 'halve' and rows:
        frame = capture_half(rows, prior.get('pickups', ()))
        frames = [*frames, frame] if frame and not prior.get('manual_phase') else []
    elif operation == 'shift':
        frames = [[(offset or 0) + value, data] for offset, data in frames]
        if prior.get('manual_phase'):
            history['manual_phase'] = True
    elif operation == 'double' and frames:
        frame = frames[-1]
        frames = frames[:-1]
        before = tuple(Beat(row[0], round(row[2] * 100), row[1]) for row in rows)
        clipped: list[list[int]] = []
        try:
            inverse_half(before, action, target, frame, clipped=clipped)
        except WriteProofError:
            # A clipped local tail or external edit can invalidate a parent.
            # Discard that lineage and use only the ordinary authorized edit.
            frames = []
        else:
            inverse = list(frame)
            history.pop('rebuild_tempo', None)
            if clipped:
                history['pickups'] = clipped
    else:
        frames = []
    # A late manual rebuild deliberately anchors the first beat. The
    # deferred lane may already have resolved Double into the BPM request.
    if action == 'bpm' and not inverse and rows and rows[0][1] * target >= 6000000:
        history['manual_phase'] = True
    if frames:
        history['halves'] = frames
    return action, target, pickups, history, inverse


def update_history(destination, source):
    for key in ('tempo_bits', 'pickups', 'rebuild_tempo', 'halves', 'manual_phase'):
        if source.get(key):
            destination[key] = ([list(row) for row in source[key]]
                                if key in ('pickups', 'halves') else source[key])
        else:
            destination.pop(key, None)


def _receipt(root, job):
    from .prep_edits import digest
    identity = [job.get(key) for key in ('source', 'library_id', 'native_id', 'source_uuid', 'path')]
    return root / 'grid-tempo' / (digest(identity) + '.json')


def resume_tempo(root, job):
    """Only a matching saved timeline can seed the first gesture of a job."""
    from .prep_edits import digest
    if (root is None or not job.get('source_uuid') or not job.get('native_ready')
            or 'tempo_bits' in job or any(op['kind'] == 'grid' for op in job['operations'])):
        return job
    try:
        receipt = json.loads(_receipt(root, job).read_bytes())
    except (FileNotFoundError, UnicodeError, json.JSONDecodeError):
        return job
    if (isinstance(receipt, dict) and valid_bits(receipt.get('bits', ''))
            and valid_pickups(receipt.get('pickups', []))
            and valid_halves(receipt)
            and type(receipt.get('rebuild_tempo', False)) is bool
            and receipt.get('grid') == digest(job['grid'])):
        return {**job, **{key: receipt[field] for key, field in
                           (('tempo_bits', 'bits'), ('pickups', 'pickups'), ('halves', 'halves'),
                            ('manual_phase', 'manual_phase'),
                            ('rebuild_tempo', 'rebuild_tempo')) if receipt.get(field)}}
    return job


def confirm_tempo(root, job, operation):
    """Write after verified native readback, before retiring the durable job."""
    if root is None or not job.get('source_uuid') or operation['kind'] != 'grid':
        return
    if any(op['kind'] == 'grid' for op in job['operations'][1:]):
        return
    path = _receipt(root, job)
    bits = job.get('tempo_bits', '')
    pickups = job.get('pickups', [])
    if bits or pickups or job.get('halves') or job.get('manual_phase'):
        receipt = dict(grid=operation['after'], bits=bits, pickups=pickups,
                       rebuild_tempo=job.get('rebuild_tempo', False))
        if job.get('halves'):
            receipt['halves'] = job['halves']
        if job.get('manual_phase'):
            receipt['manual_phase'] = True
        atomic_bytes(path, json.dumps(receipt).encode())
    elif path.exists():
        # An obsolete receipt must not reappear if manual entry later
        # recreates the same rounded grid. Clear only this track's record.
        atomic_bytes(path, b'{}')

"""Resolve unsupported tempo gestures through existing accepted operations.

This prepares intentions only. It grants no native capability and does not
change the qualified native grid transforms or their source-write protocols.
"""
from .rekordbox_grid import Beat, _validated
from .rekordbox_write import WriteProofError


def resolve_grid_gesture(rows, operation, value=0):
    """Use real manual BPM for doubling beyond the qualified short lead-in.

    Manual BPM preserves the captured first beat and bar phase. Ordinary
    doubling retains its distinct native behavior, including leading half-beats.
    Invalid grids keep their original operation and ordinary refusal path.
    """
    if operation != 'double' or type(value) is not int or value != 0 or len(rows) < 2:
        return operation, value
    try:
        first = rows[0]
        tempo = round(first[2] * 100)
        if first[1] * tempo < 6000000 or not 1 <= tempo <= 32767:
            return operation, value
        beats = _validated(tuple(Beat(row[0], round(row[2] * 100), row[1]) for row in rows))
        if any(beat.tempo != tempo for beat in beats):
            return operation, value
    except (IndexError, TypeError, ValueError, OverflowError, WriteProofError):
        return operation, value
    return 'bpm', tempo * 2

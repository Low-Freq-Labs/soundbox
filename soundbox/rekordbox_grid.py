"""Pure grid-byte planning from native references; no file or database access.

This module grants no source-write authority. Transaction/recovery and native
acceptance must precede desktop integration. Opaque analysis sections are copied
verbatim rather than round-tripped through a general ANLZ serializer.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import base64
import hashlib
import re
import struct
from typing import Any
from urllib.parse import quote

from .rekordbox_write import ConflictError, WriteProofError, _cell, _digest


@dataclass(frozen=True)
class Beat:
    number: int
    tempo: int  # native hundredths of BPM
    time_ms: int


class AmbiguousGridEnd(WriteProofError):
    """A tempo row needs stronger EOF evidence than the 150-Hz stream."""


@dataclass(frozen=True)
class GridSnapshot:
    track: dict[str, Any]
    dat: bytes
    ext: bytes
    content_file: dict[str, Any] | None = None

    @property
    def revision(self) -> str:
        data: dict[str, Any] = {'track': {k: _cell(v) for k, v in self.track.items()},
                        'dat': hashlib.sha256(self.dat).hexdigest(),
                        'ext': hashlib.sha256(self.ext).hexdigest()}
        if self.content_file is not None:
            data['content_file'] = {k: _cell(v) for k, v in self.content_file.items()}
        return _digest(data)


@dataclass(frozen=True)
class GridEdit:
    track_id: str
    track_uuid: str
    revision: str
    operation: str
    value: int = 0
    nudges: tuple[int, ...] = ()


@dataclass(frozen=True)
class PickupShift(GridEdit):
    """A nudge with exact, previously clipped timestamps and tempos."""
    pickups: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class InverseHalf(GridEdit):
    """The exact parent of a verified Half, plus subsequent translation."""
    inverse: tuple[int | None, str] = field(kw_only=True)


def decode_grid_edit(request):
    fields = {**request, 'nudges': tuple(request['nudges'])}
    if 'pickups' in fields:
        return PickupShift(**{**fields, 'pickups': tuple(map(tuple, fields['pickups']))})
    if 'inverse' in fields:
        if not valid_inverse(fields['inverse']):
            raise WriteProofError('Invalid saved inverse Half')
        return InverseHalf(**{**fields, 'inverse': tuple(fields['inverse'])})
    return GridEdit(**fields)


@dataclass(frozen=True)
class GridDelta:
    table: str
    key: str
    before: dict[str, Any]
    after: dict[str, Any]


@dataclass(frozen=True)
class GridCandidate:
    dat: bytes
    ext: bytes
    changes: tuple[GridDelta, ...]


@dataclass(frozen=True)
class AnalysisSection:
    kind: bytes
    header_size: int
    raw: bytes


@dataclass(frozen=True)
class AnalysisImage:
    header: bytes
    sections: tuple[AnalysisSection, ...]

    @classmethod
    def parse(cls, raw: bytes) -> AnalysisImage:
        if type(raw) is not bytes or len(raw) < 12 or raw[:4] != b'PMAI':
            raise WriteProofError('Invalid analysis container')
        header_size, total = struct.unpack_from('>II', raw, 4)
        if not 12 <= header_size <= total == len(raw):
            raise WriteProofError('Invalid analysis container length')
        sections = []
        offset = header_size
        while offset < total:
            if total - offset < 12:
                raise WriteProofError('Truncated analysis section')
            kind = raw[offset:offset + 4]
            header, size = struct.unpack_from('>II', raw, offset + 4)
            if (any(c < 32 or c > 126 for c in kind)
                    or not 12 <= header <= size <= total - offset):
                raise WriteProofError('Invalid analysis section length/type')
            sections.append(AnalysisSection(kind, header, raw[offset:offset + size]))
            offset += size
        return cls(raw[:header_size], tuple(sections))

    def section(self, kind: bytes) -> AnalysisSection:
        matches = [s for s in self.sections if s.kind == kind]
        if len(matches) != 1:
            raise WriteProofError('Missing or ambiguous grid section')
        return matches[0]

    def replacing(self, kind: bytes, replacement: bytes) -> bytes:
        self.section(kind)
        if len(replacement) < 12 or replacement[:4] != kind:
            raise WriteProofError('Invalid replacement section')
        header, size = struct.unpack_from('>II', replacement, 4)
        if not 12 <= header <= size == len(replacement):
            raise WriteProofError('Invalid replacement section length')
        body = b''.join(replacement if s.kind == kind else s.raw for s in self.sections)
        header_bytes = bytearray(self.header)
        struct.pack_into('>I', header_bytes, 8, len(header_bytes) + len(body))
        return bytes(header_bytes) + body


def _validated(beats: tuple[Beat, ...]) -> tuple[Beat, ...]:
    if not beats:
        raise WriteProofError('A grid needs at least one beat')
    previous = -1
    for i, beat in enumerate(beats):
        if not isinstance(beat, Beat):
            raise WriteProofError('Invalid or discontinuous primary grid')
        number, tempo, time_ms = beat.number, beat.tempo, beat.time_ms
        if (type(number) is not int or type(tempo) is not int
                or type(time_ms) is not int
                or not 1 <= beat.number <= 4 or not 1 <= beat.tempo <= 65535
                or not previous < beat.time_ms <= 0xffffffff
                or (i and beat.number != beats[i - 1].number % 4 + 1)):
            raise WriteProofError('Invalid or discontinuous primary grid')
        previous = beat.time_ms
    return beats


def native_grid_rows(beats: tuple[Beat, ...]) -> tuple[Beat, ...]:
    """Keep the first anchor when a native file repeats its final timestamp."""
    end = len(beats)
    while end > 1 and beats[end - 1].time_ms == beats[end - 2].time_ms:
        previous, current = beats[end - 2:end]
        if current.tempo != previous.tempo or current.number != previous.number % 4 + 1:
            raise WriteProofError('Conflicting beats at the native grid endpoint')
        end -= 1
    if end == 1 and len(beats) > 1:
        raise WriteProofError('Repeated grid endpoint has no earlier anchor')
    return _validated(beats[:end])


def read_grid(raw: bytes) -> tuple[Beat, ...]:
    section = AnalysisImage.parse(raw).section(b'PQTZ')
    if section.header_size != 24:
        raise WriteProofError('Unverified primary grid header')
    count = struct.unpack_from('>I', section.raw, 20)[0]
    if len(section.raw) != 24 + count * 8:
        raise WriteProofError('Primary grid count/length mismatch')
    return native_grid_rows(tuple(Beat(*row) for row in
                                  struct.iter_unpack('>HHI', section.raw[24:])))


def replace_grid(raw: bytes, beats: tuple[Beat, ...]) -> bytes:
    read_grid(raw)
    _validated(beats)
    image = AnalysisImage.parse(raw)
    header = bytearray(image.section(b'PQTZ').raw[:24])
    struct.pack_into('>I', header, 8, 24 + 8 * len(beats))
    struct.pack_into('>I', header, 20, len(beats))
    replacement = bytes(header) + b''.join(
        struct.pack('>HHI', b.number, b.tempo, b.time_ms) for b in beats)
    return image.replacing(b'PQTZ', replacement)


def clear_secondary_grid(raw: bytes) -> bytes:
    """Native 6.8.7 invalidation, preserving every unrelated EXT byte."""
    image = AnalysisImage.parse(raw)
    # Some native EXT files have no secondary grid at all. Recognize only
    # the complete observed layouts. Never synthesize a section or accept
    # a duplicate, truncated or unrecognized layout as an empty grid.
    layout = tuple(s.kind for s in image.sections)
    without_grid = (b'PPTH', b'PWV3', b'PCOB', b'PCOB', b'PCO2', b'PCO2', b'PWV5', b'PWV4')
    if layout in (without_grid, without_grid + (b'PSSI',)):
        duration_bounds(raw)
        return raw
    section = image.section(b'PQT2')
    if (section.header_size != 56 or len(section.raw) < 56
            or section.raw[12:24] != bytes.fromhex('000000000100000200000000')
            or len(section.raw) != 56 + 2 * struct.unpack_from('>I', section.raw, 40)[0]):
        raise WriteProofError('Unverified secondary grid header/count')
    header = bytearray(section.raw[:56])
    struct.pack_into('>I', header, 8, 56)
    header[24:] = bytes(32)
    return image.replacing(b'PQT2', bytes(header))


def _translate(beats: tuple[Beat, ...], delta_ms: int) -> tuple[Beat, ...]:
    """Translate existing rows only, including for explicit bar placement."""
    _validated(beats)
    if type(delta_ms) is not int:
        raise WriteProofError('Grid offset must be integer milliseconds')
    return _validated(tuple(Beat(b.number, b.tempo, b.time_ms + delta_ms)
                            for b in beats if b.time_ms + delta_ms >= 0))


def valid_pickups(rows):
    if not isinstance(rows, (list, tuple)) or len(rows) > 400000:
        return False
    previous = -0x100000000
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            return False
        time, tempo = row
        if (type(time) is not int or not previous < time < 0
                or type(tempo) is not int or not 1 <= tempo <= 65535):
            return False
        previous = time
    return True


def shift_grid(beats: tuple[Beat, ...], delta_ms: int, *, pickups=()) -> tuple[Beat, ...]:
    """Continue a regular grid back to zero without moving its surviving rows."""
    shifted = _translate(beats, delta_ms)
    first = shifted[0]
    if pickups:
        if (not delta_ms or not valid_pickups(pickups)
                or len(shifted) + len(pickups) > 400000):
            raise WriteProofError('Invalid clipped grid prefix')
        if delta_ms < 0:
            clipped = tuple((b.time_ms + delta_ms, b.tempo) for b in beats if b.time_ms + delta_ms < 0)
            if tuple(map(tuple, pickups)) != clipped:
                raise WriteProofError('Clipped grid prefix differs from the source')
            return shifted
        # Negative rows live only in the local intention. Until the last one
        # crosses zero, extrapolating any further would invent a beat.
        restored = tuple(Beat((first.number - 1 - len(pickups) + i) % 4 + 1,
                              bpm, t + delta_ms)
                         for i, (t, bpm) in enumerate(pickups) if t + delta_ms >= 0)
        shifted = _validated(restored + shifted)
        if len(restored) < len(pickups):
            return shifted
    return _extend_opening(shifted) if delta_ms else shifted


def _extend_opening(shifted):
    first = shifted[0]
    tempo = first.tempo
    period = 6_000_000  # milliseconds scaled by hundredths of BPM
    if first.time_ms < period // tempo or len(shifted) < 2:
        return shifted
    if any(beat.tempo != tempo for beat in shifted):
        return shifted

    # Rounded timestamps constrain the true phase to within half a millisecond
    # of each residual. Use the midpoint of their overlap so fractional periods
    # like 60000/145 do not accumulate rounding errors across repeated nudges.
    low = high = first.time_ms * tempo
    low_time = first.time_ms
    # An exact integral opening interval needs no phase estimate. A later
    # segment drifting by one ms must not change that interval. Keep the
    # rounding tolerance for files already alternating at the opening.
    exact_opening = (shifted[1].time_ms - first.time_ms) * tempo == period
    max_spread = 0 if exact_opening else tempo
    for index, beat in enumerate(shifted):
        residual = beat.time_ms * tempo - index * period
        if max(high, residual) - min(low, residual) > max_spread:
            if index == 1:
                return shifted
            # Later anchors can start a separate timing segment.
            break
        if residual < low:
            low = residual
            low_time = beat.time_ms
        high = max(high, residual)
    # A full millisecond of spread means exact half-ms ties round both
    # ways. Keep their observed parity even after an odd-ms translation.
    phase = low + high + tempo
    count = phase // (2 * period)
    if not count:
        return shifted
    if len(shifted) + count > 400_000:
        raise WriteProofError('Grid nudge exceeds the supported row count')
    prefix = []
    for step in range(1, count + 1):
        time_ms, remainder = divmod(phase - 2 * step * period, 2 * tempo)
        if high - low == tempo and remainder == 0 and (time_ms - low_time) % 2:
            time_ms -= 1
        if time_ms < 0:
            break
        prefix.append(Beat((first.number - 1 - step) % 4 + 1, tempo, time_ms))
    return _validated(tuple(reversed(prefix)) + shifted)


def set_bar_start(beats: tuple[Beat, ...], position_ms: int) -> tuple[Beat, ...]:
    """Translate the nearest beat and relabel phase, retaining earlier bars."""
    _validated(beats)
    if type(position_ms) is not int or not 0 <= position_ms <= 0xffffffff:
        raise WriteProofError('Invalid downbeat position')
    # Exact ties require a native reference before accepting either direction.
    distances = [abs(b.time_ms - position_ms) for b in beats]
    nearest = min(distances)
    if distances.count(nearest) != 1:
        raise WriteProofError('Equidistant downbeat anchor has no native reference')
    anchor = beats[distances.index(nearest)]
    shifted = _translate(beats, position_ms - anchor.time_ms)
    return _validated(tuple(Beat((b.number - anchor.number) % 4 + 1,
                                  b.tempo, b.time_ms) for b in shifted))


def duration_bounds(raw: bytes) -> tuple[int, int]:
    """Conservative audio-end bounds from a complete native 150-Hz stream.

    Grid edits need no source-audio decode. A candidate in the final waveform
    sampling interval remains ambiguous and is rejected rather than guessed.
    """
    section = AnalysisImage.parse(raw).section(b'PWV3')
    if section.header_size != 24:
        raise WriteProofError('Unverified detail duration header')
    width, count, rate = struct.unpack_from('>III', section.raw, 12)
    if width != 1 or rate != 0x960000 or not count or len(section.raw) != 24 + count:
        raise WriteProofError('Unverified detail duration stream')
    return (count - 1) * 1000 // 150, (count * 1000 + 149) // 150


def double_grid(beats: tuple[Beat, ...], *, restored_tempo: int = 0,
                end_bounds_ms: tuple[int, int] | None = None, fractional_end: bool = False) -> tuple[Beat, ...]:
    _validated(beats)
    if len(beats) < 2:
        raise WriteProofError('Tempo doubling needs two verified grid rows')
    if len({b.tempo for b in beats}) != 1 or beats[0].tempo > 32767:
        raise WriteProofError('Unverified variable/out-of-range tempo doubling')
    if beats[0].time_ms * beats[0].tempo >= 6000000:
        raise WriteProofError('Unverified grid lead-in longer than one beat')
    tempo = beats[0].tempo * 2
    # Only the single hundredth discarded by integer halving can be restored.
    # Keep the normal midpoint, pickup and endpoint math for every timestamp.
    if type(restored_tempo) is not int or restored_tempo not in (0, tempo + 1):
        raise WriteProofError('Invalid grid operation')
    tempo = restored_tempo or tempo
    result = []
    for i, beat in enumerate(beats):
        number = (beat.number - 1) * 2 % 4 + 1
        result.append(Beat(number, tempo, beat.time_ms))
        if i + 1 < len(beats):
            result.append(Beat(number % 4 + 1, tempo,
                               (beat.time_ms + beats[i + 1].time_ms) // 2))
    # Native doubling also fills the available half-beat before the first row.
    # Keep integer floor arithmetic, including the 45 -> 90 BPM 705 -> 38 ms case.
    preceding = 3 * beats[0].time_ms - beats[1].time_ms
    if preceding >= 0:
        result.insert(0, Beat((result[0].number - 2) % 4 + 1, tempo,
                              preceding // 2))
    if end_bounds_ms is not None:
        lower, upper = end_bounds_ms
        if (type(lower) is not int or type(upper) is not int
                or not 0 <= lower <= upper <= 0xffffffff
                or beats[-1].time_ms > upper):
            raise WriteProofError('Unverified grid/audio end bounds')
        if beats[-1].time_ms > lower:
            raise AmbiguousGridEnd('Saved final beat falls in an unverified audio-end interval')
        following = (3 * beats[-1].time_ms - beats[-2].time_ms) // 2
        if following < lower or (fractional_end and following == lower == upper):
            result.append(Beat(result[-1].number % 4 + 1, tempo, following))
        # At a proven integer endpoint there is no audio starting at EOF.
        # A nonzero uncertainty interval still requires source evidence.
        elif following <= upper and lower != upper:
            raise AmbiguousGridEnd('Final beat falls in an unverified audio-end interval')
    return _validated(tuple(result))


def halve_grid(beats: tuple[Beat, ...]) -> tuple[Beat, ...]:
    """Retain odd-numbered beats; anchor the first full bar at beat 1."""
    _validated(beats)
    if len({b.tempo for b in beats}) != 1 or beats[0].tempo < 2:
        raise WriteProofError('Unverified variable or unrepresentable tempo halving')
    retained = [b for b in beats if b.number in (1, 3)]
    if not retained:
        raise WriteProofError('Tempo halving would leave no verified grid')
    first = 0 if retained[0].number == 1 else 3
    return _validated(tuple(Beat((first + i) % 4 + 1, b.tempo // 2, b.time_ms)
                            for i, b in enumerate(retained)))


def valid_inverse(frame):
    return (isinstance(frame, (tuple, list)) and len(frame) == 2
            and (frame[0] is None or type(frame[0]) is int and abs(frame[0]) <= 0xffffffff)
            and isinstance(frame[1], str) and 60 <= len(frame[1]) <= 2_133_388)


def _saved_interval(spacing, tempo, edge):
    # Native midpoint rounding may differ by two milliseconds. A sequence
    # of Halves can multiply that error along with the period, so limit
    # the relative drift of slow intervals to 1/256 beat as well.
    # Some native sources truncate the first or final interval. A saved edge
    # can be shorter than a period, never longer than the ordinary bound.
    if edge and 0 < spacing * tempo <= 6000000:
        return True
    tolerance = max(2, 6000000 // (256 * tempo))
    return (spacing + tolerance) * (tempo + 1) >= 6000000 >= (spacing - tolerance) * tempo


def capture_half(rows, pickups=()):
    """Store only fixed-width timestamps and constant phase, never DAT bytes."""
    tempo = round(rows[0][2] * 100)
    if (not 2 <= tempo <= 65535 or len(rows) + len(pickups) > 400000
            or rows[0][0] not in (1, 2, 3, 4) or rows[0][1] < 0 or rows[-1][1] > 0xffffffff
            or not valid_pickups(pickups) or any(bpm != tempo for _, bpm in pickups)):
        return None
    for i in range(1, len(rows)):
        spacing = rows[i][1] - rows[i - 1][1]
        if spacing <= 0 or not _saved_interval(spacing, tempo, i in (1, len(rows) - 1)):
            return None
    raw = struct.pack('>BHI', rows[0][0], tempo, len(pickups))
    raw += struct.pack(f'>{len(pickups)}I', *(-time for time, _ in pickups))
    raw += struct.pack(f'>{len(rows)}I', *(row[1] for row in rows))
    return [None, base64.b64encode(hashlib.sha256(raw).digest() + raw).decode('ascii')]


def _translate_parent(beats, offset, prefix=()):
    if offset is None:
        return beats
    if offset == 0:
        # A nudge and its reverse may expose a legitimate earlier pickup.
        # A direct Half/Double without a nudge never extrapolates one.
        return beats if prefix else _extend_opening(beats)
    if offset < 0 and beats[0].time_ms + offset < 0:
        # Same as a nudge with a captured negative prefix: inferred earlier
        # rows must not replace a beat known to be just before zero.
        return _translate(beats, offset)
    return shift_grid(beats, offset, pickups=prefix if offset > 0 else ())


def inverse_half(beats, operation, value, frame, *, clipped=None):
    """Prove the entire current grid before recovering any discarded beat."""
    if not valid_inverse(frame) or operation not in ('bpm', 'double') or type(value) is not int:
        raise WriteProofError('Invalid inverse Half request')
    offset, encoded = frame
    try:
        packed = base64.b64decode(encoded, validate=True)
    except ValueError as error:
        raise WriteProofError('Invalid saved Half encoding') from error
    raw = packed[32:]
    if (len(raw) < 11 or len(raw) > 1_600_007 or len(raw) % 4 != 3
            or hashlib.sha256(raw).digest() != packed[:32]):
        raise WriteProofError('Damaged saved Half timestamps')
    first, tempo, count = struct.unpack_from('>BHI', raw)
    if (first not in (1, 2, 3, 4) or 7 + 4 * count >= len(raw)
            or value != (tempo if operation == 'bpm' or tempo % 2 else 0)):
        raise WriteProofError('Invalid inverse Half tempo or phase')
    times = struct.iter_unpack('>I', raw[7:])
    prefix = [(-next(times)[0], tempo) for _ in range(count)]
    if not valid_pickups(prefix):
        raise WriteProofError('Invalid inverse Half pickup')
    parent = tuple(Beat((first - 1 + i) % 4 + 1, tempo, time)
                   for i, (time,) in enumerate(times))
    half = halve_grid(parent)
    for i, (time, _) in enumerate(prefix):
        following = prefix[i + 1][0] if i + 1 < count else parent[0].time_ms
        if not _saved_interval(following - time, tempo, i == 0):
            raise WriteProofError('Irregular inverse Half pickup')
    for i, (left, right) in enumerate(zip(parent, parent[1:]), 1):
        spacing = right.time_ms - left.time_ms
        if not _saved_interval(spacing, tempo, i in (1, len(parent) - 1)):
            raise WriteProofError('Irregular inverse Half interval')
    translated = _translate_parent(half, offset)
    if translated != beats:
        raise WriteProofError('Saved Half does not match the current grid')
    short = beats[0].time_ms * beats[0].tempo < 6000000
    if (operation == 'double') != (len(beats) >= 2 and short):
        raise WriteProofError('Invalid inverse Half operation')
    if clipped is not None:
        delta = offset or 0
        clipped.extend([time + delta, tempo] for time, tempo in prefix if time + delta < 0)
        for beat in parent:
            if beat.time_ms + delta >= 0:
                break
            clipped.append([beat.time_ms + delta, beat.tempo])
    return _translate_parent(parent, offset, prefix)


def set_grid_bpm(beats: tuple[Beat, ...], tempo: int, *,
                 end_bounds_ms: tuple[int, int] | None = None) -> tuple[Beat, ...]:
    """Native constant-BPM entry: rebuild rows, then extend from rounded tail."""
    _validated(beats)
    if type(tempo) is not int or not 1 <= tempo <= 65535 or len({b.tempo for b in beats}) != 1:
        raise WriteProofError('Manual BPM requires a constant grid and 0.01–655.35 BPM')
    if tempo == beats[0].tempo:
        return beats
    lower, upper = end_bounds_ms if end_bounds_ms is not None else (beats[-1].time_ms,) * 2
    if (type(lower) is not int or type(upper) is not int
            or not 0 <= lower <= upper <= 0xffffffff or beats[-1].time_ms > upper):
        raise WriteProofError('Unverified grid/audio end bounds')
    if beats[-1].time_ms > lower:
        raise AmbiguousGridEnd('Saved final beat falls in an unverified audio-end interval')
    result: list[Beat] = []
    anchor, base_index = beats[0].time_ms, 0
    # The extension starts from the rounded rebuilt tail, rather than carrying
    # submillisecond phase beyond the original row count (native 45.01→90/90→91).
    for index in range(1 + (upper - anchor) * tempo // 6000000 + len(beats)):
        if index == len(beats):
            anchor, base_index = result[-1].time_ms, index - 1
        time_ms = anchor + ((index - base_index) * 12000000 + tempo) // (2 * tempo)
        if time_ms > lower:
            if time_ms <= upper:
                raise AmbiguousGridEnd('Final beat falls in an unverified audio-end interval')
            break
        result.append(Beat((beats[0].number - 1 + index) % 4 + 1, tempo, time_ms))
    return _validated(tuple(result))


def _tempo_input(beats: tuple[Beat, ...], end: int) -> tuple[Beat, ...]:
    """Rebuild tempo from the audible prefix after a translation across EOF."""
    if beats[-1].time_ms <= end:
        return beats
    _validated(beats)
    tempo = beats[0].tempo
    if any(b.tempo != tempo for b in beats):
        raise WriteProofError('Cannot rebuild a variable-tempo grid across audio end')
    stop = len(beats)
    while stop > 1 and beats[stop - 1].time_ms > end:
        spacing = beats[stop - 1].time_ms - beats[stop - 2].time_ms
        # Native midpoints floor adjacent rounded timestamps. A second
        # doubling can leave the final spacing one more millisecond off.
        if abs(spacing * tempo - 6000000) > 2 * tempo:
            raise WriteProofError('Irregular grid extends beyond audio end')
        stop -= 1
    if stop < 2:
        raise WriteProofError('Tempo change needs two beats inside the audio')
    return beats[:stop]


def transform_beats(beats: tuple[Beat, ...], operation: str, value: int = 0,
                    nudges: tuple[int, ...] = (), *,
                    end_bounds_ms: tuple[int, int] | None = None) -> tuple[Beat, ...]:
    """Shared row arithmetic; RAM previews alone may lack native end metadata."""
    if type(value) is not int:
        raise WriteProofError('Grid edit value must be an integer')
    if nudges and (operation != 'shift' or value != 0 or len(nudges) > 1024):
        raise WriteProofError('Invalid grouped grid nudges')
    if operation == 'shift':
        edited = beats
        for delta in nudges or (value,):
            edited = shift_grid(edited, delta)
    elif operation == 'downbeat':
        edited = set_bar_start(beats, value)
    elif operation == 'double':
        edited = double_grid(beats, restored_tempo=value, end_bounds_ms=end_bounds_ms)
    elif operation == 'halve' and value == 0:
        edited = halve_grid(beats)
    elif operation == 'bpm':
        edited = set_grid_bpm(beats, value, end_bounds_ms=end_bounds_ms)
    else:
        raise WriteProofError('Invalid grid operation')
    return edited


def timed_grid_edit(beats: tuple[Beat, ...], operation: str, value: int, end: int, *,
                    fractional: bool) -> tuple[Beat, ...]:
    """Shared preview and verified-source arithmetic at known audio duration."""
    if beats and (operation == 'double' or operation == 'bpm' and value != beats[0].tempo):
        doubling = operation == 'double'
        if doubling and len(beats) >= 3 and beats[-2].time_ms <= end < beats[-1].time_ms:
            # Repeated halving keeps original timestamps but floors the BPM.
            # A short final interval can therefore miss the nominal period.
            # Both anchors survive when their midpoint falls inside the audio.
            left, right = beats[-2:]
            midpoint = (left.time_ms + right.time_ms) // 2
            if ((right.time_ms - left.time_ms) * left.tempo <= 6_000_000
                    and (midpoint < end or fractional and midpoint == end)):
                return double_grid(beats, restored_tempo=value)
        audible = _tempo_input(beats, end)
        if doubling:
            if len(audible) < len(beats):
                # Keep a shifted terminal anchor for a subsequent reverse
                # nudge when the inserted midpoint is still inside the audio.
                anchor = beats[len(audible)]
                midpoint = (audible[-1].time_ms + anchor.time_ms) // 2
                if midpoint < end or fractional and midpoint == end:
                    return double_grid(beats[:len(audible) + 1], restored_tempo=value)
                return double_grid(audible, restored_tempo=value)
            return double_grid(beats, restored_tempo=value, end_bounds_ms=(end, end), fractional_end=fractional)
        beats = audible
    return transform_beats(beats, operation, value, end_bounds_ms=(end, end))


def transform_grid(dat: bytes, ext: bytes, operation: str, value: int = 0,
                   nudges: tuple[int, ...] = (), *,
                   exact_end_ms: int | None = None,
                   pcm_frames: tuple[int, int] | None = None,
                   require_pcm_tail: bool = False, pickups=(), inverse=()) -> tuple[bytes, bytes]:
    """Source planning always supplies the verified native duration bounds."""
    beats = read_grid(dat)
    bounds = duration_bounds(ext) if operation in ('double', 'bpm') else None
    if inverse:
        if pickups or nudges or pcm_frames is not None or exact_end_ms is not None:
            raise WriteProofError('Invalid inverse Half combination')
        edited = inverse_half(beats, operation, value, inverse)
    elif pickups:
        if operation != 'shift' or nudges or pcm_frames is not None or exact_end_ms is not None:
            raise WriteProofError('Invalid clipped grid operation')
        edited = shift_grid(beats, value, pickups=pickups)
    elif pcm_frames is not None:
        frames, rate = pcm_frames
        if (nudges or exact_end_ms is not None or bounds is None
                or type(frames) is not int or type(rate) is not int or frames <= 0 or rate <= 0):
            raise WriteProofError('PCM frame endpoint disagrees with native analysis bounds')
        # A WAV may include the sample exactly on the final 150 Hz boundary.
        # Accept that one frame only when the boundary itself is integral,
        # never an extra frame beyond a rounded-up millisecond estimate.
        boundary_sample = (bounds[1] * 150 % 1000 == 0
                           and (frames - 1) * 1000 == bounds[1] * rate)
        if not boundary_sample and not bounds[0] * rate <= frames * 1000 <= bounds[1] * rate:
            raise WriteProofError('PCM frame endpoint disagrees with native analysis bounds')
        # Native timestamps are whole milliseconds. Do not round a partial
        # millisecond up to make another beat fit.
        end = frames * 1000 // rate
        edited = timed_grid_edit(beats, operation, value, end, fractional=bool(frames * 1000 % rate))
    elif exact_end_ms is not None:
        if (operation != 'bpm' or type(exact_end_ms) is not int or bounds is None
                or not bounds[0] <= exact_end_ms <= bounds[1]):
            raise WriteProofError('Exact PCM endpoint disagrees with native analysis bounds')
        edited = transform_beats(beats, operation, value, nudges, end_bounds_ms=(exact_end_ms, exact_end_ms))
    else:
        if (bounds and beats[-1].time_ms > bounds[1]
                and (operation == 'double' or value != beats[0].tempo)):
            # A translated tail can extend past the entire PWV3 interval.
            # With a fixed audible prefix, Double has only one midpoint
            # decision and BPM can only append more rows as the end advances.
            # Equal results at both extremes therefore prove every endpoint
            # in between, including fractional milliseconds.
            lower, upper = bounds
            if require_pcm_tail or nudges or any(lower < beat.time_ms <= upper for beat in beats):
                raise AmbiguousGridEnd('Shifted grid needs a verified audio endpoint')
            edited = timed_grid_edit(beats, operation, value, lower, fractional=False)
            latest = timed_grid_edit(beats, operation, value, upper, fractional=False)
            if edited != latest:
                raise AmbiguousGridEnd('Shifted grid needs a verified audio endpoint')
        else:
            edited = transform_beats(beats, operation, value, nudges, end_bounds_ms=bounds)
    if edited == beats:
        return dat, ext
    return replace_grid(dat, edited), clear_secondary_grid(ext)


def _primary_file(snapshot: GridSnapshot) -> dict[str, Any]:
    track = snapshot.track
    file = snapshot.content_file
    path = track.get('AnalysisDataPath')
    if (not file or type(path) is not str or not path.startswith('/PIONEER/USBANLZ/')
            or file.get('ID') != track['UUID'] + '_' + quote(path, safe='')
            or file.get('ContentID') != track['ID'] or file.get('Path') != path
            or not file.get('UUID') or not re.fullmatch('[0-9a-f]{32}', file.get('Hash') or '')
            or type(file.get('Size')) is not int or file['Size'] <= 0
            or any(file.get(k) != 0 for k in ('rb_data_status', 'rb_local_data_status',
                'rb_local_deleted', 'rb_file_hash_dirty', 'rb_file_size_dirty',
                'rb_local_file_status', 'rb_in_progress', 'rb_process_type'))
            or file.get('rb_local_synced') not in (0, 1)
            or any(file.get(k) is not None for k in
                   ('usn', 'rb_insync_hash', 'rb_insync_local_usn', 'rb_temp_path'))):
        raise WriteProofError('Unverified manual BPM analysis-file metadata')
    return file


def mp3_grid_target(snapshot: GridSnapshot) -> int | None:
    """Recognize a verified half-time MP3 grid without guessing the user's intent."""
    track = snapshot.track
    bpm = track.get('BPM')
    if (track.get('FileType') != 1 or type(bpm) is not int
            or not 1 <= bpm <= 65535 or not snapshot.content_file):
        return None
    beats = read_grid(snapshot.dat)
    first, last = beats[0], beats[-1]
    if len(beats) < 2 or bpm != 2 * first.tempo or any(b.tempo != first.tempo for b in beats):
        return None
    # The primary-file catalog must still describe these exact native bytes.
    # A cleared or disagreeing secondary grid cannot corroborate this case.
    try:
        file = _primary_file(snapshot)
        secondary = AnalysisImage.parse(snapshot.ext).section(b'PQT2')
    except WriteProofError:
        return None
    if (file['Size'] != len(snapshot.dat) or file['Hash'] != hashlib.md5(snapshot.dat).hexdigest()
            or secondary.header_size != 56 or len(secondary.raw) != 56 + 2 * len(beats)
            or struct.unpack_from('>HHIHHII', secondary.raw, 24) != (
                first.number, first.tempo, first.time_ms, last.number, last.tempo, last.time_ms, len(beats))):
        return None
    return bpm


def plan_grid_edit(snapshot: GridSnapshot, counter: dict[str, Any], edit: GridEdit,
                   *, timestamp: str, exact_end_ms: int | None = None,
                   pcm_frames: tuple[int, int] | None = None) -> GridCandidate:
    """Plan exact target-only bytes/rows; callers own authority and durability."""
    track = snapshot.track
    if (not edit.track_id or not edit.track_uuid or track.get('ID') != edit.track_id
            or track.get('UUID') != edit.track_uuid or track.get('rb_local_deleted')
            or snapshot.revision != edit.revision):
        raise ConflictError('Loaded track or grid changed; refresh before editing')
    if type(track.get('Analysed')) is not int or track['Analysed'] < 0:
        raise WriteProofError('Unverified analysis flags')
    if track['Analysed'] & 0x80:
        raise WriteProofError('Analysis Lock is on')
    if type(track.get('FileType')) is not int or track['FileType'] not in (1, 11, 12):
        raise WriteProofError('Unverified grid format')
    dat, ext = transform_grid(snapshot.dat, snapshot.ext, edit.operation, edit.value, edit.nudges,
                              exact_end_ms=exact_end_ms, pcm_frames=pcm_frames,
                              require_pcm_tail=track['FileType'] == 11,
                              pickups=edit.pickups if isinstance(edit, PickupShift) else (),
                              inverse=edit.inverse if isinstance(edit, InverseHalf) else ())
    if (dat, ext) == (snapshot.dat, snapshot.ext):
        return GridCandidate(dat, ext, ())
    beats, edited = read_grid(snapshot.dat), read_grid(dat)
    changes: tuple[GridDelta, ...] = ()
    if edit.operation in ('double', 'halve', 'bpm'):
        # Grid translation/phase edits never change the DB BPM, even when a
        # variable-tempo grid loses its first row at the negative boundary.
        try:
            if (type(timestamp) is not str or not re.fullmatch(
                    r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3} \+00:00', timestamp)):
                raise ValueError('Invalid timestamp shape')
            datetime.fromisoformat(timestamp.replace(' +', '+'))
        except ValueError as exc:
            raise WriteProofError('Unverified grid metadata timestamp') from exc
        # A present SQL NULL is the initial revision on untouched imports.
        # Never replace a conflicting SQL tempo. The only exception aligns
        # the two verified analysis grids to that exact, explicitly chosen BPM.
        count = track.get('TrackInfoUpdated')
        if count is None and 'TrackInfoUpdated' in track:
            count = '0'
        if (type(track.get('BPM')) is not int
                or not isinstance(count, str) or len(count) > 18
                or not count.isascii() or not count.isdigit()):
            raise WriteProofError('Unverified or stale BPM metadata')
        if track['BPM'] != beats[0].tempo:
            target = mp3_grid_target(snapshot)
            if target is None or edit.operation not in ('double', 'bpm') or edited[0].tempo != target:
                raise WriteProofError('Unverified or stale BPM metadata')
        increment = 4 if edit.operation == 'bpm' else 2
        if (counter.get('registry_id') != 'localUpdateCount'
                or type(counter.get('int_1')) is not int
                or not 0 <= counter['int_1'] < 2**63 - increment):
            raise WriteProofError('Invalid grid update counter')
        after = {**track, 'BPM': edited[0].tempo, 'TrackInfoUpdated': str(int(count) + 1),
                 'rb_local_usn': counter['int_1'] + increment, 'updated_at': timestamp}
        if edit.operation == 'bpm':
            analysis = track.get('AnalysisUpdated')
            if (not isinstance(analysis, str) or not analysis.isascii() or not analysis.isdigit()
                    or len(analysis) > 18):
                raise WriteProofError('Unverified manual BPM analysis revision')
            after['AnalysisUpdated'] = str(int(analysis) + 1)
        changes = (GridDelta('djmdContent', edit.track_id, track, after),
                   GridDelta('agentRegistry', 'localUpdateCount', counter,
                             {**counter, 'int_1': counter['int_1'] + increment}))
        if edit.operation == 'bpm':
            file = _primary_file(snapshot)
            changed_file = {**file, 'Hash': hashlib.md5(dat).hexdigest(), 'Size': len(dat),
                            'rb_local_usn': counter['int_1'] + 2, 'updated_at': timestamp}
            changes += (GridDelta('contentFile', file['ID'], file, changed_file),)
    return GridCandidate(dat, ext, changes)

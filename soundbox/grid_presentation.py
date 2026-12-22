"""Disposable immutable beat geometry; no source or persistence authority."""
from __future__ import annotations

from array import array
from collections import OrderedDict
from dataclasses import dataclass, field
import threading

from .mutation_domain import FrozenList, numeric_triple

_CACHE_LIMIT = 2
_cache: OrderedDict[int, PreparedGridGeometry] = OrderedDict()
_cache_lock = threading.Lock()


def _frozen_list(values):
    # This producer owns every value: geometry consists only of immutable
    # scalars/tuples, so there are no caller-owned mutable descendants.
    result = list.__new__(FrozenList)
    list.__init__(result, values)
    return result


@dataclass(frozen=True, slots=True)
class PreparedGridGeometry:
    rows: object = field(repr=False)
    times: FrozenList
    positions: FrozenList
    paint_times: FrozenList
    paint_positions: FrozenList
    _native: tuple[bytes, bytes] | None = field(default=None, repr=False, compare=False)


def _remember(geometry):
    with _cache_lock:
        key = id(geometry.rows)
        _cache[key] = geometry
        _cache.move_to_end(key)
        while len(_cache) > _CACHE_LIMIT:
            _cache.popitem(last=False)


def prepare_edited_grid(rows):
    """Detach freshly transformed rows and prepare the complete player view.

    A successful grid edit owns a new, ordered list of numeric triples. Build
    immutable cells, paint geometry and native buffers together on the worker.
    This never supplies the canonical worker's independent transform or proof.
    """
    if type(rows) is not list:
        raise ValueError('Expected private edited grid rows')
    frozen = list.__new__(FrozenList)
    positions = list.__new__(FrozenList)
    times = list.__new__(FrozenList)
    seconds = array('d')
    numbers = bytearray()
    bar = 0
    previous = -1
    for row in rows:
        cells = numeric_triple(row) if type(row) is list else None
        if cells is None:
            raise ValueError('Invalid edited grid cells')
        beat, time, _ = cells
        if not 1 <= beat <= 4 or time <= previous:
            raise ValueError('Invalid edited grid order or beat')
        previous = time
        if beat == 1:
            bar += 1
        list.append(frozen, _frozen_list(cells))
        list.append(times, time)
        list.append(positions, (time, bar, beat))
        seconds.append(time / 1000)
        numbers.append(beat)
    _remember(PreparedGridGeometry(frozen, times, positions, times, positions,
                                   (seconds.tobytes(), bytes(numbers))))
    return frozen


def prepare_grid_geometry(rows):
    """Reuse only an exact deep-frozen row inventory, with bounded retention.

    Mutable or caller-defined subclasses always rebuild. Retaining the original
    frozen object alongside its identity prevents recycled IDs earning reuse.
    """
    frozen = type(rows) is FrozenList
    if frozen:
        with _cache_lock:
            cached = _cache.get(id(rows))
            if cached is not None and cached.rows is rows:
                _cache.move_to_end(id(rows))
                return cached
    positions = []
    bar = 0
    for index, row in enumerate(rows):
        if len(row) < 2:
            continue
        beat = int(row[0])
        if beat not in (1, 2, 3, 4):
            beat = index % 4 + 1
        if beat == 1:
            bar += 1
        positions.append((int(row[1]), bar, beat))
    ordered = sorted(positions, key=lambda position: position[0])
    times = _frozen_list(position[0] for position in ordered)
    geometry = PreparedGridGeometry(rows if frozen else None, times, _frozen_list(positions),
                                    times, _frozen_list(ordered))
    if frozen:
        _remember(geometry)
    return geometry


def native_grid_buffers(rows):
    """Return ABI-compatible native-endian seconds and wrapped beat numbers."""
    geometry = prepare_grid_geometry(rows) if type(rows) is FrozenList else None
    if geometry is not None and geometry._native is not None:
        return geometry._native
    seconds = array('d', (float(row[1]) / 1000 for row in rows)).tobytes()
    numbers = bytes(int(row[0]) % 256 for row in rows)
    result = seconds, numbers
    if geometry is not None:
        with _cache_lock:
            object.__setattr__(geometry, '_native', result)
    return result

"""Resident browser queries over bounded display facts, never source authority.

The helper receives scalar rows and authored occurrence offsets. It never opens
its root or a source, loads Qt, queries devices or publishes musical state. Every
capture/query binds one version, nonce and generation; failed pipes retain their
exact process owner until WorkerProcess joins it before retry or shutdown.
"""
from __future__ import annotations

from array import array
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
import threading
from typing import Any

from .browser_values import _haystack, _sort_value
from .track_info import FIELDS
from .worker_process import WorkerProcess
from .worker_protocol import PipeChannel, ProtocolError

MODE = 'browser'
VERSION = 2
READY = ('ready', MODE, VERSION)
MAX_BYTES = 256 * 1024**2
MAX_ROWS = 1_000_000
MAX_VIEWS = 16_384
MAX_ENTRIES = 16_000_000
MAX_KEYS_BYTES = 2 * 1024**2
MAX_ROW_BYTES = 64 * 1024**2
MAX_MESSAGE_BYTES = MAX_ROW_BYTES + 8 * 1024**2
BATCH_ROWS = 128
BATCH_BYTES = 256 * 1024
BATCH_INDICES = 16_384
CACHE_BYTES = 64 * 1024**2
RESPONSE_TIMEOUT = 30.0
_DISPLAY_FIELDS = frozenset(('title', 'artist', 'art', 'bpm', 'key', 'time', 'format',
    'bitrate', 'genre', 'dateAdded', 'id', 'bpm_estimated', *(key for key, _label in FIELDS)))
ViewKey = tuple[str, ...]


def _exact(value: Any, expected: tuple | None) -> bool:
    def same(left, right):
        if type(left) is not type(right):
            return False
        if type(right) is tuple:
            return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right))
        return left == right

    return expected is not None and same(value, expected)


def _number(value: Any) -> bool:
    return type(value) is int and 0 <= value < 2**63


def _text_bytes(value: str) -> int:
    return len(value.encode('utf-8', errors='surrogatepass'))


def _key(value: Any) -> int:
    if (type(value) is not tuple or not value or value[0] not in ('collection', 'custom', 'native')
            or len(value) != (1 if value[0] == 'collection' else 2)
            or any(type(part) is not str or not part or '\0' in part or len(part) > 4096 for part in value)):
        raise ProtocolError('Invalid browser view identity')
    return sum(_text_bytes(part) + 16 for part in value)


def _columns(value: Any) -> tuple[str, ...]:
    if (type(value) is not tuple or not 1 <= len(value) <= len(_DISPLAY_FIELDS)
            or any(type(key) is not str or key not in _DISPLAY_FIELDS for key in value)
            or len(set(value)) != len(value)):
        raise ProtocolError('Invalid browser column schema')
    return value


def _row(value: Any) -> tuple[dict, int]:
    if type(value) is not dict or not value or len(value) > len(_DISPLAY_FIELDS) + 1:
        raise ProtocolError('Invalid browser display row')
    result = {}
    cost = 32
    for key, cell in value.items():
        if key == '_hay':
            continue  # A sender's stale search cache is never an indexed fact.
        if type(key) is not str or key not in _DISPLAY_FIELDS:
            raise ProtocolError('Browser rows accept display fields only')
        if key == 'bpm_estimated':
            valid = type(cell) is bool
        elif key == 'size' and type(cell) in (int, float):
            valid = type(cell) is int and 0 <= cell < 2**64
        else:
            valid = type(cell) is str
        if not valid:
            raise ProtocolError('Invalid browser display cell type')
        cost += _text_bytes(key) + (_text_bytes(cell) if type(cell) is str else 32) + 16
        if cost > MAX_ROW_BYTES:
            raise ProtocolError('Browser display row exceeds its byte budget')
        result[key] = cell
    identity = result.get('id')
    if type(identity) is not str or not identity or len(identity) > 4096 or '\0' in identity:
        raise ProtocolError('Invalid browser row identity')
    return result, cost


def _indices(raw: Any, *, count: int | None = None, maximum: int | None = None) -> array:
    if (type(raw) is not bytes or len(raw) % 4 or count is not None and len(raw) != count * 4
            or maximum is not None and len(raw) > maximum * 4):
        raise ProtocolError('Invalid browser offset packet')
    result = array('I')
    if result.itemsize != 4:
        raise ProtocolError('Browser offsets require32-bit unsigned integers')
    result.frombytes(raw)
    return result


def _query(text: Any, sorting: Any, columns: tuple[str, ...]) -> None:
    if type(text) is not str or len(text) > 32_767:
        raise ProtocolError('Invalid browser query text')
    if sorting is not None and (type(sorting) is not tuple or len(sorting) != 2
            or type(sorting[0]) is not int or not 0 <= sorting[0] < len(columns)
            or type(sorting[1]) is not bool):
        raise ProtocolError('Invalid browser sort request')


def _descriptor(row_count: Any, specs: Any, columns: Any) -> tuple[dict[ViewKey, int], tuple[str, ...], int]:
    if not _number(row_count) or row_count > MAX_ROWS or type(specs) is not tuple or len(specs) > MAX_VIEWS:
        raise ProtocolError('Browser inventory exceeds its declared record bounds')
    columns = _columns(columns)
    expected = {}
    keys_bytes = 0
    entries = 0
    for spec in specs:
        if type(spec) is not tuple or len(spec) != 2 or not _number(spec[1]):
            raise ProtocolError('Invalid browser view declaration')
        key, count = spec
        keys_bytes += _key(key)
        if key in expected:
            raise ProtocolError('Duplicate browser view declaration')
        entries += count
        if keys_bytes > MAX_KEYS_BYTES or entries > MAX_ENTRIES:
            raise ProtocolError('Browser views exceed their aggregate budget')
        expected[key] = count
    return expected, columns, keys_bytes + entries * 4


class BrowserQueryProcess:
    """Use only from an adopted worker; retain failed actors through actual join."""
    def __init__(self, root, *, command=None, startup_timeout: float = 5):
        self.worker = WorkerProcess(MODE, Path(root), command=command, startup_timeout=startup_timeout)
        self.lock = threading.Lock()
        self._nonce = 0
        self._actor: Any = None
        self._generation: int | None = None
        self._columns: tuple[str, ...] = ()
        self._ids: list[str] = []
        self._row_bytes = array('Q')
        self._views: dict[ViewKey, array] = {}
        self._specs: tuple = ()
        self._bytes = 0

    @property
    def process(self):
        return self.worker.process

    @property
    def available(self):
        return self.worker.available

    def _start(self):
        if not _exact(self.worker.start(), READY):
            error = ProtocolError('Browser helper version changed')
            self.worker.invalidate(error)
            raise error
        if self._actor is not self.worker.process:
            self._actor = self.worker.process
            self._nonce = 0
            self._generation = None
            self._views = {}
            self._ids = []
            self._row_bytes = array('Q')

    def start(self):
        with self.lock:
            self._start()

    def close(self):
        with self.lock:
            self.worker.close()

    def _fail(self, error):
        self._generation = None
        self._views = {}
        self._ids = []
        self._row_bytes = array('Q')
        self.worker.invalidate(error)

    def _next(self):
        self._nonce += 1
        if not _number(self._nonce):
            raise ProtocolError('Browser request nonce exhausted')
        return self._nonce

    def _reply(self, expected):
        reply, _size = self.worker.channel.receive(timeout=RESPONSE_TIMEOUT, max_bytes=MAX_KEYS_BYTES + 4096)
        if not _exact(reply, expected):
            raise ProtocolError('Browser publication acknowledgement changed')

    def replace(self, generation, rows, views, columns):
        """Atomically install a complete inventory and every authored view order."""
        with self.lock:
            if not _number(generation) or self._generation is not None and generation <= self._generation:
                raise ProtocolError('Browser inventory needs a newer generation')
            if type(rows) not in (list, tuple) or type(views) is not dict:
                raise ProtocolError('Invalid browser capture containers')
            specs = tuple((key, len(order)) for key, order in views.items())
            _expected, columns, budget = _descriptor(len(rows), specs, columns)
            self._start()
            nonce = self._next()
            prefix = (MODE, VERSION, nonce, generation)
            total = 0
            sequence = 0
            ids: list[str] = []
            known = set()
            sizes = array('Q')
            orders = {}
            try:
                total += self.worker.channel.send(('begin', *prefix, len(rows), specs, columns))
                self._reply(('ack', *prefix, sequence))

                def emit(kind, *payload):
                    nonlocal sequence, total
                    sequence += 1
                    total += self.worker.channel.send((kind, *prefix, sequence, *payload))
                    if total > MAX_BYTES:
                        raise ProtocolError('Browser capture exceeds its aggregate byte budget')
                    self._reply(('ack', *prefix, sequence))

                batch: list[dict] = []
                batch_bytes = 0
                for source in rows:
                    row, size = _row(dict(source))
                    if row['id'] in known:
                        raise ProtocolError('Duplicate browser row identity')
                    if batch and (len(batch) >= BATCH_ROWS or batch_bytes + size > BATCH_BYTES):
                        emit('rows', len(ids) - len(batch), tuple(batch))
                        batch = []
                        batch_bytes = 0
                    ids.append(row['id'])
                    known.add(row['id'])
                    sizes.append(size)
                    budget += size
                    if budget > MAX_BYTES:
                        raise ProtocolError('Browser capture exceeds its display byte budget')
                    batch.append(row)
                    batch_bytes += size
                if batch:
                    emit('rows', len(ids) - len(batch), tuple(batch))
                for key, source in views.items():
                    order = array('I')
                    for offset in range(0, len(source), BATCH_INDICES):
                        batch_indices = source[offset:offset + BATCH_INDICES]
                        if any(type(index) is not int or not 0 <= index < len(ids) for index in batch_indices):
                            raise ProtocolError('Browser view exceeds its captured row inventory')
                        part = array('I', batch_indices)
                        emit('view', key, offset, part.tobytes())
                        order.extend(part)
                    orders[key] = order
                sequence += 1
                self.worker.channel.send(('publish', *prefix, sequence))
                self._reply(('indexed', *prefix, sequence, len(ids), specs))
                self._generation = generation
                self._columns = columns
                self._ids = ids
                self._row_bytes = sizes
                self._views = orders
                self._specs = specs
                self._bytes = budget
            except Exception as error:
                self._fail(error)
                raise

    def query(self, generation, text, sorting):
        """Return global matching rows and exact occurrence offsets for every view."""
        import numpy as np

        with self.lock:
            if not _number(generation) or generation != self._generation:
                raise ProtocolError('Browser query does not own the indexed generation')
            _query(text, sorting, self._columns)
            nonce = self._next()
            prefix = (MODE, VERSION, nonce, generation)
            try:
                self.worker.channel.send(('query', *prefix, text, sorting))
                bound = min(MAX_BYTES, (len(self._ids) + sum(len(order) for order in self._views.values())) * 4
                            + MAX_KEYS_BYTES + len(self._views) * 128 + 4096)
                reply, _size = self.worker.channel.receive(timeout=RESPONSE_TIMEOUT, max_bytes=bound)
                if (type(reply) is not tuple or len(reply) != 7
                        or not _exact(reply[:5], ('result', *prefix)) or type(reply[6]) is not dict
                        or reply[6].keys() != self._views.keys()):
                    raise ProtocolError('Browser query result identity or complete views changed')
                matches = _indices(reply[5], maximum=len(self._ids))
                selected = {}
                matching = np.frombuffer(matches, dtype=np.uint32)
                if (np.any(matching >= len(self._ids))
                        or np.any(matching[1:] <= matching[:-1])):
                    raise ProtocolError('Browser matching-row offsets are invalid')
                mask = np.zeros(len(self._ids), dtype=np.bool_)
                mask[matching] = True
                if not text.split() and len(matches) != len(mask):
                    raise ProtocolError('Unfiltered browser matching-row inventory is incomplete')
                for key, order in self._views.items():
                    offsets = _indices(reply[6][key], maximum=len(order))
                    selected_offsets = np.frombuffer(offsets, dtype=np.uint32)
                    authored = np.frombuffer(order, dtype=np.uint32)
                    if np.any(selected_offsets >= len(order)):
                        raise ProtocolError('Browser occurrence offsets exceed their captured view')
                    repeated = (np.any(selected_offsets[1:] <= selected_offsets[:-1]) if sorting is None
                                else np.bincount(selected_offsets).max(initial=0) > 1)
                    if repeated or not np.all(mask[authored[selected_offsets]]):
                        raise ProtocolError('Browser occurrence offsets changed their view binding')
                    if np.count_nonzero(mask[authored]) != len(offsets):
                        raise ProtocolError('Browser occurrence result is incomplete')
                    selected[key] = offsets
                return matches, selected
            except Exception as error:
                self._fail(error)
                raise

    def patch(self, generation, new_generation, changed):
        """Replace full scalar rows by index; IDs and authored orders stay exact."""
        with self.lock:
            if (not _number(generation) or generation != self._generation or not _number(new_generation)
                    or new_generation <= generation or type(changed) is not dict):
                raise ProtocolError('Browser patch does not own its indexed generation')
            nonce = self._next()
            prefix = (MODE, VERSION, nonce, new_generation)
            sequence = 0
            budget = self._bytes
            sizes = array('Q', self._row_bytes)
            try:
                self.worker.channel.send(('patch', *prefix, generation, len(changed)))
                self._reply(('ack', *prefix, 0))
                batch: list[tuple[int, dict]] = []
                batch_bytes = 0
                total = 0
                for index, source in changed.items():
                    if type(index) is not int or not 0 <= index < len(self._ids):
                        raise ProtocolError('Browser patch row offset changed')
                    row, size = _row(dict(source))
                    if row['id'] != self._ids[index]:
                        raise ProtocolError('Browser patch changed its indexed row identity')
                    budget += size - sizes[index]
                    sizes[index] = size
                    if budget > MAX_BYTES:
                        raise ProtocolError('Browser patch exceeds its aggregate display budget')
                    if batch and (len(batch) >= BATCH_ROWS or batch_bytes + size > BATCH_BYTES):
                        sequence += 1
                        total += self.worker.channel.send(('changes', *prefix, sequence, tuple(batch)))
                        self._reply(('ack', *prefix, sequence))
                        batch = []
                        batch_bytes = 0
                    batch.append((index, row))
                    batch_bytes += size
                if batch:
                    sequence += 1
                    total += self.worker.channel.send(('changes', *prefix, sequence, tuple(batch)))
                    self._reply(('ack', *prefix, sequence))
                if total > MAX_BYTES:
                    raise ProtocolError('Browser patch exceeds its aggregate wire budget')
                sequence += 1
                self.worker.channel.send(('publish', *prefix, sequence))
                self._reply(('indexed', *prefix, sequence, len(self._ids), self._specs))
                self._generation = new_generation
                self._row_bytes = sizes
                self._bytes = budget
            except Exception as error:
                self._fail(error)
                raise


@dataclass
class _Inventory:
    generation: int
    columns: tuple[str, ...]
    rows: list
    views: dict[ViewKey, array]
    row_bytes: array
    budget: int
    cache: OrderedDict = field(default_factory=OrderedDict)
    sorted_orders: OrderedDict = field(default_factory=OrderedDict)
    cache_bytes: int = 0
    sort_bytes: int = 0
    whole_offsets: dict[int, bytes] = field(default_factory=dict)

    def _whole_offsets(self, count):
        raw = self.whole_offsets.get(count)
        if raw is None:
            raw = array('I', range(count)).tobytes()
            self.whole_offsets[count] = raw
        return raw

    def _orders(self, sorting):
        if sorting is None:
            return None
        cached = self.sorted_orders.get(sorting)
        if cached is not None:
            self.sorted_orders.move_to_end(sorting)
            return cached
        column, descending = sorting
        keys = [_sort_value(self.columns[column], row) for _hay, row in self.rows]
        orders = {}
        for name, indices in self.views.items():
            def sort_key(offset: int):
                return keys[indices[offset]]
            orders[name] = array('I', sorted(range(len(indices)), key=sort_key, reverse=descending))
        size = sum(len(order) * 4 for order in orders.values())
        if size <= CACHE_BYTES:
            while self.sorted_orders and (len(self.sorted_orders) >= 2 or self.sort_bytes + size > CACHE_BYTES):
                _key, retired = self.sorted_orders.popitem(last=False)
                self.sort_bytes -= sum(len(order) * 4 for order in retired.values())
            self.sorted_orders[sorting] = orders
            self.sort_bytes += size
        return orders

    def query(self, text, sorting):
        text = ' '.join(text.strip().lower().split())
        key = (text, sorting)
        cached = self.cache.get(key)
        if cached is not None:
            self.cache.move_to_end(key)
            return cached[0]
        terms = text.split()
        orders = self._orders(sorting)
        if not terms:
            matched_raw = self._whole_offsets(len(self.rows))
            selected = ({name: self._whole_offsets(len(indices)) for name, indices in self.views.items()}
                        if orders is None else {name: offsets.tobytes() for name, offsets in orders.items()})
        else:
            matched = array('I', (index for index, (hay, _row) in enumerate(self.rows)
                                 if all(term in hay for term in terms)))
            mask = bytearray(len(self.rows))
            for index in matched:
                mask[index] = 1
            selected = {}
            for name, indices in self.views.items():
                order = range(len(indices)) if orders is None else orders[name]
                selected[name] = array('I', (offset for offset in order if mask[indices[offset]])).tobytes()
            matched_raw = matched.tobytes()
        result = (matched_raw, selected)
        size = len(result[0]) + sum(len(raw) for raw in selected.values())
        if size <= CACHE_BYTES:
            while self.cache and (len(self.cache) >= 8 or self.cache_bytes + size > CACHE_BYTES):
                _key, (_retired, retired_size) = self.cache.popitem(last=False)
                self.cache_bytes -= retired_size
            self.cache[key] = (result, size)
            self.cache_bytes += size
        return result


class _Capture:
    def __init__(self, generation, count, specs, columns):
        self.expected, self.columns, self.budget = _descriptor(count, specs, columns)
        self.generation = generation
        self.count = count
        self.specs = specs
        self.rows: list = []
        self.ids: set[str] = set()
        self.sizes = array('Q')
        self.views = {key: array('I') for key in self.expected}
        self.wire_bytes = 0

    def add_rows(self, offset, values):
        if (type(offset) is not int or offset != len(self.rows) or type(values) is not tuple
                or not 0 < len(values) <= BATCH_ROWS or offset + len(values) > self.count):
            raise ProtocolError('Browser row batch differs from its captured counts')
        for value in values:
            row, size = _row(value)
            if row['id'] in self.ids:
                raise ProtocolError('Duplicate browser row identity')
            self.ids.add(row['id'])
            self.budget += size
            if self.budget > MAX_BYTES:
                raise ProtocolError('Browser inventory exceeds its aggregate display budget')
            self.rows.append((_haystack(row), row))
            self.sizes.append(size)

    def add_view(self, key, offset, raw):
        _key(key)
        if key not in self.views or type(offset) is not int or offset != len(self.views[key]):
            raise ProtocolError('Browser view packet identity or offset changed')
        part = _indices(raw)
        if (not 0 < len(part) <= BATCH_INDICES or offset + len(part) > self.expected[key]
                or any(index >= len(self.rows) for index in part)):
            raise ProtocolError('Browser view exceeds its captured counts')
        self.views[key].extend(part)

    def finish(self):
        if len(self.rows) != self.count or any(len(self.views[key]) != count for key, count in self.expected.items()):
            raise ProtocolError('Incomplete browser inventory publication')
        return _Inventory(self.generation, self.columns, self.rows, self.views, self.sizes, self.budget)


class _Patch:
    def __init__(self, inventory, generation, count):
        if not _number(count) or count > len(inventory.rows):
            raise ProtocolError('Browser patch exceeds its captured row count')
        self.previous = inventory
        self.generation = generation
        self.count = count
        self.changed = {}
        self.budget = inventory.budget
        self.wire_bytes = 0

    def add(self, values):
        if type(values) is not tuple or not 0 < len(values) <= BATCH_ROWS or len(self.changed) + len(values) > self.count:
            raise ProtocolError('Browser patch batch exceeds its captured count')
        for value in values:
            if type(value) is not tuple or len(value) != 2:
                raise ProtocolError('Invalid browser patch record')
            index, raw = value
            if type(index) is not int or not 0 <= index < len(self.previous.rows) or index in self.changed:
                raise ProtocolError('Browser patch repeats or exceeds a captured row offset')
            row, size = _row(raw)
            if row['id'] != self.previous.rows[index][1]['id']:
                raise ProtocolError('Browser patch changed a captured song identity')
            self.budget += size - self.previous.row_bytes[index]
            if self.budget > MAX_BYTES:
                raise ProtocolError('Browser patch exceeds its aggregate display budget')
            self.changed[index] = (row, size)

    def finish(self):
        if len(self.changed) != self.count:
            raise ProtocolError('Incomplete browser patch publication')
        rows = list(self.previous.rows)
        sizes = array('Q', self.previous.row_bytes)
        for index, (row, size) in self.changed.items():
            rows[index] = (_haystack(row), row)
            sizes[index] = size
        return _Inventory(self.generation, self.previous.columns, rows, self.previous.views, sizes, self.budget)


def serve(channel: PipeChannel, _root: Path) -> int:
    channel.send(READY)
    inventory = None
    staging: _Capture | _Patch | None = None
    active = None
    last_nonce = 0
    sequence = 0
    while True:
        request, size = channel.receive(max_bytes=MAX_MESSAGE_BYTES)
        if _exact(request, ('stop',)):
            channel.send(('stopped', MODE))
            return 0
        if (type(request) is not tuple or len(request) < 5 or type(request[0]) is not str
                or not _exact(request[1:3], (MODE, VERSION))
                or not _number(request[3]) or not _number(request[4])):
            raise ProtocolError('Invalid browser protocol envelope')
        kind, _mode, _version, nonce, generation = request[:5]
        prefix = request[1:5]
        if kind in ('begin', 'patch', 'query'):
            if staging is not None or nonce != last_nonce + 1:
                raise ProtocolError('Browser request nonce or ownership changed')
            last_nonce = nonce
            if kind == 'query':
                if len(request) != 7 or inventory is None or generation != inventory.generation:
                    raise ProtocolError('Browser query does not own its indexed generation')
                _query(request[5], request[6], inventory.columns)
                matches, selected = inventory.query(request[5], request[6])
                channel.send(('result', *prefix, matches, selected))
                continue
            if inventory is not None and generation <= inventory.generation:
                raise ProtocolError('Browser publication does not advance its generation')
            if kind == 'begin' and len(request) == 8:
                staging = _Capture(generation, request[5], request[6], request[7])
            elif (kind == 'patch' and len(request) == 7 and inventory is not None
                    and type(request[5]) is int and request[5] == inventory.generation):
                staging = _Patch(inventory, generation, request[6])
            else:
                raise ProtocolError('Invalid browser publication header')
            staging.wire_bytes = size
            active = prefix
            sequence = 0
            channel.send(('ack', *prefix, 0))
            continue
        if (staging is None or not _exact(prefix, active) or len(request) < 6
                or type(request[5]) is not int or request[5] != sequence + 1):
            raise ProtocolError('Browser part sequence or captured generation changed')
        sequence += 1
        staging.wire_bytes += size
        if staging.wire_bytes > MAX_BYTES:
            raise ProtocolError('Browser publication exceeds its aggregate wire budget')
        if kind == 'rows' and len(request) == 8 and isinstance(staging, _Capture):
            staging.add_rows(request[6], request[7])
        elif kind == 'view' and len(request) == 9 and isinstance(staging, _Capture):
            staging.add_view(request[6], request[7], request[8])
        elif kind == 'changes' and len(request) == 7 and isinstance(staging, _Patch):
            staging.add(request[6])
        elif kind == 'publish' and len(request) == 6:
            inventory = staging.finish()
            specs = tuple((key, len(order)) for key, order in inventory.views.items())
            channel.send(('indexed', *prefix, sequence, len(inventory.rows), specs))
            staging = active = None
            continue
        else:
            raise ProtocolError('Invalid browser publication part')
        channel.send(('ack', *prefix, sequence))

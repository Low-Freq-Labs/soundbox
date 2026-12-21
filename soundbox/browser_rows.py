"""Stable display handles over disposable scalar cells, never source authority.

Workers detach replacement cells; the presentation owner publishes their one
dictionary pointer. Authored occurrences and complete projections keep their
same handles. Callers serialize publication and ordinary cell mutations.
"""
from collections.abc import Mapping, MutableMapping
from types import MappingProxyType


_SCALARS = (str, int, float, bool, type(None))
_PREPARED_ISSUER = object()


def _cells(identity, cells):
    if type(identity) is not str or not identity or not isinstance(cells, Mapping):
        raise ValueError('Browser display cells require a mapping')
    result = {}
    for key, value in cells.items():
        if type(key) is not str or type(value) not in _SCALARS:
            raise ValueError('Browser display cells require string keys and scalar values')
        if key != '_hay':
            result[key] = value
    if type(result.get('id')) is not str or result['id'] != identity:
        raise ValueError('Browser display cells must retain their exact logical identity')
    return result


class _PreparedRows:
    __slots__ = ('_owner', '_inventory', '_data', '_issuer')

    def __init__(self, owner, inventory, data, *, _issuer=None):
        if _issuer is not _PREPARED_ISSUER:
            raise ValueError('Browser replacement requires its private detached producer')
        self._owner = owner
        self._inventory = inventory
        self._data = data
        self._issuer = _issuer

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        memo[id(self)] = self
        return self

    def __reduce_ex__(self, _protocol):
        raise TypeError('Prepared browser replacements cannot transfer their owner through serialization')


class _ScalarCells:
    __slots__ = ('data',)

    def __init__(self, data):
        self.data = data


class TrackRow(MutableMapping):
    """One logical track's display cells, shared by every occurrence.

    The logical ``id`` is always present and cannot change or be deleted.
    ``clear`` preserves that one cell; all other operations follow mapping
    semantics. Complete replacement uses ``replace_cells`` without exposing an
    empty intermediate row to asynchronous ordering readers.
    """
    __slots__ = ('_box', '_identity')

    def __init__(self, box, identity):
        self._box = box
        self._identity = identity

    def __getitem__(self, key):
        return self._box.data[self._identity][key]

    def get(self, key, default=None):
        return self._box.data[self._identity].get(key, default)

    def __setitem__(self, key, value):
        if type(key) is not str or type(value) not in _SCALARS:
            raise ValueError('Browser display cells require string keys and scalar values')
        if key == 'id' and (type(value) is not str or value != self._identity):
            raise ValueError('Browser display handles cannot be retargeted')
        cells = self._box.data[self._identity]
        cells[key] = value
        if key != '_hay':
            cells.pop('_hay', None)

    def __delitem__(self, key):
        if key == 'id':
            raise ValueError('Browser display identity cannot be deleted')
        cells = self._box.data[self._identity]
        del cells[key]
        if key != '_hay':
            cells.pop('_hay', None)

    def __iter__(self):
        return iter(self._box.data[self._identity])

    def __len__(self):
        return len(self._box.data[self._identity])

    def clear(self):
        self._box.data[self._identity] = {'id': self._identity}

    def update(self, *args, **kwargs):
        updates = dict(*args, **kwargs)
        if not updates:
            return
        current = self._box.data[self._identity]
        # Validate the whole update before publishing any selected cell.
        merged = _cells(self._identity, {**current, **updates})
        if set(updates) == {'_hay'}:
            value = updates['_hay']
            if type(value) not in _SCALARS:
                raise ValueError('Browser display cells require scalar values')
            merged['_hay'] = value
        self._box.data[self._identity] = merged

    def replace_cells(self, cells):
        self._box.data[self._identity] = _cells(self._identity, cells)


class RowStore(Mapping):
    """Own detached scalar data and exactly one stable handle per logical ID.

    ``patch`` replaces selected complete rows. ``prepare_replace`` performs
    O(rows/cells) detachment and validation on the preparation lane. Publishing
    that exact prepared result through ``replace`` is O(1), consumes it once,
    and returns the old raw dictionary for deliberate off-handler retirement.
    Passing a raw mapping to ``replace`` performs preparation in that call.
    """
    __slots__ = ('_box', '_handles', '_inventory', '_token', 'rows')

    def __init__(self, rows):
        if not isinstance(rows, Mapping):
            raise ValueError('Browser rows require an identity mapping')
        data = {}
        for identity, cells in rows.items():
            if type(identity) is not str or not identity:
                raise ValueError('Browser rows require nonempty string identities')
            data[identity] = _cells(identity, cells)
        self._box = _ScalarCells(data)
        self._inventory = frozenset(data)
        self._token = object()
        self._handles = {identity: TrackRow(self._box, identity) for identity in data}
        self.rows = MappingProxyType(self._handles)

    @property
    def _data(self):
        return self._box.data

    def __getitem__(self, identity):
        return self._handles[identity]

    def __iter__(self):
        return iter(self._handles)

    def __len__(self):
        return len(self._handles)

    def patch_changed(self, updates):
        """Retain search text and row ownership for identical displayed cells."""
        prepared = {}
        for identity, cells in updates.items():
            fresh = _cells(identity, cells)
            old = self._box.data[identity]
            if len(fresh) != len(old) - ('_hay' in old) or any(
                    key not in old or type(old[key]) is not type(value) or old[key] != value
                    for key,value in fresh.items()):
                prepared[identity] = fresh
        self._box.data.update(prepared)
        return prepared.keys()

    def patch(self, updates):
        if not isinstance(updates, Mapping):
            raise ValueError('Browser row updates require an identity mapping')
        prepared = {}
        for identity, cells in updates.items():
            if type(identity) is not str or identity not in self._inventory:
                raise ValueError('Browser updates cannot introduce logical identities')
            prepared[identity] = _cells(identity, cells)
        # Every row is detached/validated before any live row changes.
        self._box.data.update(prepared)

    def prepare_replace(self, rows):
        if not isinstance(rows, Mapping) or rows.keys() != self._inventory:
            raise ValueError('Browser replacement must retain the exact ID inventory')
        data = {identity: _cells(identity, cells) for identity, cells in rows.items()}
        if data.keys() != self._inventory:
            raise ValueError('Browser replacement inventory changed during preparation')
        return _PreparedRows(self._token, self._inventory, data, _issuer=_PREPARED_ISSUER)

    def replace(self, rows):
        prepared = rows if type(rows) is _PreparedRows else self.prepare_replace(rows)
        if (prepared._issuer is not _PREPARED_ISSUER or prepared._owner is not self._token
                or prepared._inventory is not self._inventory
                or prepared._data is None):
            raise ValueError('Browser replacement has a different or consumed owner')
        previous = self._box.data
        self._box.data = prepared._data
        prepared._data = None
        return previous

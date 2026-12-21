"""Prepared Artists data with native cells allocated only for visible rows.

The item handles retain the browser's identity-based interaction interface. They
are created on demand; QModelIndex uses integer group positions, so installing a
large library does not allocate a Python/Qt item for every song and every cell.
"""
from __future__ import annotations

from collections.abc import Mapping
import weakref

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt, Signal

from .model import COLUMNS, row_display_value

ARTIST_ROLE = Qt.UserRole + 8
ARTIST_TRACK_ROLE = Qt.UserRole + 9
ARTIST_IDS_ROLE = Qt.UserRole + 10
_DISPLAY = int(Qt.DisplayRole)
_EDIT = int(Qt.EditRole)
_ALIGNMENT = int(Qt.TextAlignmentRole)
_ROLES = (_DISPLAY, _EDIT, _ALIGNMENT, ARTIST_ROLE, ARTIST_IDS_ROLE, ARTIST_TRACK_ROLE)
_CENTER = int(Qt.AlignHCenter | Qt.AlignVCenter)
_RIGHT = int(Qt.AlignRight | Qt.AlignVCenter)
_DISPLAY_ROLES = (_DISPLAY, _EDIT)
_GROUP_FLAGS = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled
_TRACK_FLAGS = _GROUP_FLAGS | Qt.ItemIsEditable


class ArtistItem:
    """A stable, lightweight reference to one prepared group or track."""
    __slots__ = ('_owner', 'kind', 'key')

    def __init__(self, model, kind, key):
        self._owner = weakref.ref(model)
        self.kind = kind
        self.key = key

    def _model(self):
        return self._owner()

    def treeWidget(self):
        model = self._model()
        if model is None:
            return None
        current = self.key in (model.positions if self.kind == 'track' else model.groups)
        return model.view() if current else None

    def data(self, column, role):
        model = self._model()
        return model.item_data(self, column, role) if model is not None else None

    def text(self, column):
        value = self.data(column, Qt.DisplayRole)
        return '' if value is None else str(value)

    def setText(self, column, value):
        model = self._model()
        if model is not None:
            model.set_item_text(self, column, value)

    def childCount(self):
        model = self._model()
        return len(model.groups.get(self.key, ())) if model is not None and self.kind == 'artist' else 0

    def child(self, row):
        model = self._model()
        children = model.groups.get(self.key, ()) if model is not None and self.kind == 'artist' else ()
        return model.tracks[children[row]['id']] if 0 <= row < len(children) else None

    def parent(self):
        model = self._model()
        position = model.positions.get(self.key) if model is not None and self.kind == 'track' else None
        return model.headers[position[0]] if position is not None else None

    def isExpanded(self):
        model = self._model()
        view = model.view() if model is not None else None
        return bool(view is not None and view.isExpanded(model.item_index(self)))

    def setExpanded(self, expanded):
        model = self._model()
        view = model.view() if model is not None else None
        if view is not None:
            view.setExpanded(model.item_index(self), expanded)

    def isSelected(self):
        model = self._model()
        view = model.view() if model is not None else None
        return bool(view is not None and view.selectionModel().isSelected(model.item_index(self)))

    def setSelected(self, selected):
        from PySide6.QtCore import QItemSelectionModel
        model = self._model()
        view = model.view() if model is not None else None
        if view is not None:
            command = QItemSelectionModel.Select if selected else QItemSelectionModel.Deselect
            view.selectionModel().select(model.item_index(self), command | QItemSelectionModel.Rows)

    def isHidden(self):
        model = self._model()
        return model is None or not model.item_index(self).isValid()

    def setHidden(self, hidden):
        model = self._model()
        if model is not None:
            model.set_item_hidden(self, hidden)


class ArtistItems(Mapping):
    """Expose all track keys without eagerly constructing their handles."""
    def __init__(self, model):
        self._owner = weakref.ref(model)
        self._handles = {}

    def __getitem__(self, identity):
        model = self._owner()
        if model is None or identity not in model.positions:
            raise KeyError(identity)
        item = self._handles.get(identity)
        if item is None:
            item = ArtistItem(model, 'track', identity)
            self._handles[identity] = item
        return item

    def __iter__(self):
        model = self._owner()
        return iter(model.positions if model is not None else ())

    def __len__(self):
        model = self._owner()
        return len(model.positions) if model is not None else 0

    def retain(self):
        model = self._owner()
        if model is not None:
            self._handles = {identity: item for identity, item in self._handles.items()
                             if identity in model.positions}


class ArtistsModel(QAbstractItemModel):
    itemEdited = Signal(object, int)

    def __init__(self, view):
        super().__init__(view)
        self._view = weakref.ref(view)
        self.groups = {}
        self.positions = {}
        self.headers = {}
        self.tracks = ArtistItems(self)
        self._all_names = []
        self._all_positions = {}
        self._names = []
        self._name_positions = {}
        self._visible = {}
        self._visible_positions = {}
        self._matches = None
        self._hidden_tracks = set()
        self._hidden_groups = set()
        self._edited_text = {}
        self._labels = [label for _key, label, _hidden in COLUMNS]
        self._columns = len(COLUMNS)

    def view(self):
        return self._view()

    def columnCount(self, parent=QModelIndex()):
        return self._columns

    def rowCount(self, parent=QModelIndex()):
        if not parent.isValid():
            return len(self._names)
        if parent.column() or parent.internalId():
            return 0
        return len(self._visible.get(self._names[parent.row()], ()))

    def index(self, row, column, parent=QModelIndex()):
        if not 0 <= column < self._columns or row < 0:
            return QModelIndex()
        if not parent.isValid():
            return self.createIndex(row, column, 0) if row < len(self._names) else QModelIndex()
        if parent.column() or parent.internalId() or parent.row() >= len(self._names):
            return QModelIndex()
        name = self._names[parent.row()]
        if row >= len(self._visible[name]):
            return QModelIndex()
        return self.createIndex(row, column, self._all_positions[name] + 1)

    def parent(self, index):
        if not index.isValid() or not index.internalId():
            return QModelIndex()
        name = self._all_names[index.internalId() - 1]
        return self.index(self._name_positions[name], 0)

    def item(self, index):
        if not index.isValid() or index.model() is not self:
            return None
        if not index.internalId():
            return self.headers.get(self._names[index.row()]) if index.row() < len(self._names) else None
        group = index.internalId() - 1
        if group >= len(self._all_names):
            return None
        rows = self._visible.get(self._all_names[group], ())
        return self.tracks[rows[index.row()]['id']] if index.row() < len(rows) else None

    def item_index(self, item, column=0):
        if item is None or item._model() is not self or not 0 <= column < self._columns:
            return QModelIndex()
        if item.kind == 'artist':
            row = self._name_positions.get(item.key)
            return self.index(row, column) if row is not None else QModelIndex()
        position = self._visible_positions.get(item.key)
        if position is None:
            return QModelIndex()
        name, row = position
        return self.createIndex(row, column, self._all_positions[name] + 1)

    def item_data(self, item, column, role):
        if not 0 <= column < self._columns:
            return None
        if item.kind == 'artist':
            rows = self.groups.get(item.key)
            if rows is None:
                return None
            if role == ARTIST_ROLE and column == 0:
                return item.key
            if role == ARTIST_IDS_ROLE and column == 0:
                return [row['id'] for row in rows]
            return f'{item.key}  ({len(rows)})' if role in (Qt.DisplayRole, Qt.EditRole) and not column else None
        position = self.positions.get(item.key)
        if position is None:
            return None
        row = self.groups[position[0]][position[1]]
        if role == ARTIST_TRACK_ROLE and column == 0:
            return item.key
        if role in (Qt.DisplayRole, Qt.EditRole):
            edited = self._edited_text.get((item.key, column))
            if edited is not None:
                return edited
            return str(row_display_value(row, COLUMNS[column][0]) or '')
        if role == Qt.TextAlignmentRole:
            key = COLUMNS[column][0]
            if key == 'art':
                return int(Qt.AlignHCenter | Qt.AlignVCenter)
            if key in {'bpm', 'time', 'bitrate'}:
                return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def data(self, index, role=_DISPLAY):
        if role not in _ROLES or not index.isValid():
            return None
        column = index.column()
        group = index.internalId()
        if not group:
            if column or index.row() >= len(self._names):
                return None
            name = self._names[index.row()]
            if role in _DISPLAY_ROLES:
                return f'{name}  ({len(self.groups[name])})'
            if role == ARTIST_ROLE:
                return name
            if role == ARTIST_IDS_ROLE:
                return [row['id'] for row in self.groups[name]]
            return None
        if group > len(self._all_names):
            return None
        rows = self._visible[self._all_names[group-1]]
        if index.row() >= len(rows):
            return None
        row = rows[index.row()]
        if role == ARTIST_TRACK_ROLE and not column:
            return row['id']
        if role in _DISPLAY_ROLES:
            edited = self._edited_text.get((row['id'], column))
            return edited if edited is not None else str(row_display_value(row, COLUMNS[column][0]) or '')
        if role == _ALIGNMENT:
            key = COLUMNS[column][0]
            if key == 'art':
                return _CENTER
            if key in ('bpm', 'time', 'bitrate'):
                return _RIGHT
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and 0 <= section < len(self._labels):
            return self._labels[section]
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        return _TRACK_FLAGS if index.internalId() else _GROUP_FLAGS

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or not index.isValid():
            return False
        item = self.item(index)
        return self.set_item_text(item, index.column(), value)

    def set_item_text(self, item, column, value):
        if item is None or item.kind != 'track' or item.key not in self.positions or not 0 <= column < len(COLUMNS):
            return False
        value = str(value)
        if self.item_data(item, column, Qt.DisplayRole) == value:
            return True
        self._edited_text[item.key, column] = value
        index = self.item_index(item, column)
        if index.isValid():
            self.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.EditRole])
        self.itemEdited.emit(item, column)
        return True

    def _visibility(self):
        if self._matches is None and not self._hidden_tracks and not self._hidden_groups:
            self._names = self._all_names
            self._name_positions = self._all_positions
            self._visible = self.groups
            self._visible_positions = self.positions
            self._prepare_playback_rows()
            return
        self._names = []
        self._visible = {}
        self._visible_positions = {}
        for name, rows in self.groups.items():
            if name in self._hidden_groups:
                continue
            visible = [row for row in rows if row['id'] not in self._hidden_tracks
                       and (self._matches is None or row['id'] in self._matches)]
            if self._matches is not None and not visible:
                continue
            self._names.append(name)
            self._visible[name] = visible
            self._visible_positions.update((row['id'], (name, at)) for at, row in enumerate(visible))
        self._name_positions = {name: at for at, name in enumerate(self._names)}
        self._prepare_playback_rows()

    def _prepare_playback_rows(self):
        from .browser_playback import ArtistPlaybackRows
        self.playback_rows = ArtistPlaybackRows(self._visible, self._visible_positions)

    def replace(self, groups):
        same_structure = (list(groups) == self._all_names and all(
            len(rows) == len(self.groups[name]) and all(a['id'] == b['id']
                for a, b in zip(rows, self.groups[name])) for name, rows in groups.items()))
        if same_structure:
            changed = [row for name, rows in groups.items() for before, row in zip(self.groups[name], rows)
                       if before != row]
            self.update_rows(changed)
            return False
        self.beginResetModel()
        self.groups = groups
        self._edited_text.clear()
        self._all_names = list(groups)
        self._all_positions = {name: at for at, name in enumerate(self._all_names)}
        self.positions = {row['id']: (name, at) for name, rows in groups.items() for at, row in enumerate(rows)}
        self.headers = {name: self.headers.get(name) or ArtistItem(self, 'artist', name) for name in groups}
        self.tracks.retain()
        self._hidden_tracks.intersection_update(self.positions)
        self._hidden_groups.intersection_update(groups)
        self._visibility()
        self.endResetModel()
        return True

    def update_rows(self, rows):
        for row in rows:
            identity = row['id']
            if self._edited_text:
                for key in tuple(self._edited_text):
                    if key[0] == identity:
                        self._edited_text.pop(key)
            name, at = self.positions[identity]
            self.groups[name][at] = row
            visible = self._visible_positions.get(identity)
            if visible is not None:
                self._visible[name][visible[1]] = row
                left = self.createIndex(visible[1], 0, self._all_positions[name] + 1)
                right = self.createIndex(visible[1], self._columns - 1, self._all_positions[name] + 1)
                self.dataChanged.emit(left, right, [Qt.DisplayRole, Qt.EditRole, Qt.TextAlignmentRole])

    def set_matches(self, matches):
        if matches is self._matches or matches == self._matches:
            return False
        self.beginResetModel()
        self._matches = matches
        self._visibility()
        self.endResetModel()
        return True

    def set_item_hidden(self, item, hidden):
        hidden_set = self._hidden_tracks if item.kind == 'track' else self._hidden_groups
        if (item.key in hidden_set) == bool(hidden):
            return
        view = self.view()
        expanded = [header for header in self.headers.values() if header.isExpanded()]
        current = view.currentItem() if view is not None else None
        column = max(0, view.currentColumn()) if view is not None else 0
        selected = view.selectedItems() if view is not None else []
        self.beginResetModel()
        if hidden:
            hidden_set.add(item.key)
        else:
            hidden_set.discard(item.key)
        self._visibility()
        self.endResetModel()
        if view is not None:
            from PySide6.QtCore import QItemSelectionModel
            for header in expanded:
                header.setExpanded(True)
            view.setCurrentItem(current, column, QItemSelectionModel.NoUpdate)
            for selected_item in selected:
                selected_item.setSelected(True)

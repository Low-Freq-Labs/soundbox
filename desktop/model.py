"""Qt table model for the track browser (fast for thousands of rows)."""

from __future__ import annotations

import json
from bisect import bisect_left
from dataclasses import dataclass
from typing import Callable
from collections import defaultdict, deque

from PySide6.QtCore import QAbstractTableModel, QMimeData, Qt, Signal

from soundbox.metadata import UNKNOWN_ARTIST
from soundbox.paths import ARTIST_MAX, TITLE_MAX

# Manual edits are clamped to the DEVICE budgets so the title/artist shown in
# the app is exactly what the exported file is named — a 500-char paste can't
# silently diverge from the 80-char on-device name.
_EDIT_MAX = {"title": TITLE_MAX, "artist": ARTIST_MAX}

# (row-key, header label, hidden-by-default)
COLUMNS: list[tuple[str, str, bool]] = [
    ("title", "Track Title", False),
    ("artist", "Artist", False),
    ("art", "Art", False),
    ("bpm", "BPM", False),
    ("key", "Key", False),
    ("time", "Time", False),
    ("format", "Format", False),
    ("bitrate", "Bitrate", True),
    ("genre", "Genre", True),
    ("dateAdded", "Date Added", True),
]
from soundbox.track_info import FIELDS as INFO_FIELDS
COLUMNS.extend((key,label,True) for key,label in INFO_FIELDS
               if key not in ('hotCueAutoLoad', 'publishInfo'))

_RIGHT = {"bpm", "time", "bitrate"}


_EDITABLE = {"title", "artist"}

# These columns already have native Track Info contracts. The composition root
# supplies prepared editability and original raw/catalog facts; model flags do
# not discover a source or manufacture write permission.
_METADATA_EDITABLE = frozenset(('album', 'genre', 'year', 'comments',
    'rating', 'label', 'color', 'key'))


@dataclass(frozen=True, init=False)
class InlineMetadataContext:
    field: str
    track_id: str
    value: str
    display_value: str
    choices: tuple[tuple[str, str], ...]
    display_values: tuple[tuple[str, str], ...]
    owner: object
    _catalogs: bytes | None
    _observations: bytes | None

    def __init__(self, field, track_id, value, display_value='', choices=(),
                 display_values=(), catalogs=None, observations=None, owner=None):
        if (field not in _METADATA_EDITABLE or type(track_id) is not str or not track_id
                or type(value) is not str or type(display_value) is not str):
            raise ValueError('Invalid inline metadata field binding')
        for name, rows in (('choices', choices), ('display_values', display_values)):
            if (type(rows) not in (tuple, list) or any(type(row) not in (tuple, list)
                    or len(row) != 2 or any(type(cell) is not str for cell in row) for row in rows)
                    or len({row[0] for row in rows}) != len(rows)):
                raise ValueError('Inline metadata choices need unique exact string tokens')
            object.__setattr__(self, name, tuple(tuple(row) for row in rows))
        if field == 'key' and any(token not in dict(self.display_values) for token, _caption in self.choices):
            raise ValueError('Native Key choices need their exact prepared row display')
        for name, observed in (('_catalogs', catalogs), ('_observations', observations)):
            if observed is not None and not isinstance(observed, dict):
                raise ValueError('Inline metadata observations must be detached JSON objects')
            raw = (json.dumps(observed, ensure_ascii=False, allow_nan=False,
                              separators=(',', ':')).encode() if observed is not None else None)
            object.__setattr__(self, name, raw)
        for name, item in (('field', field), ('track_id', track_id), ('value', value),
                           ('display_value', display_value), ('owner', owner)):
            object.__setattr__(self, name, item)

    @property
    def catalogs(self):
        return json.loads(self._catalogs) if self._catalogs is not None else None

    @property
    def observations(self):
        return json.loads(self._observations) if self._observations is not None else None

    def row_value(self, value: str) -> str:
        if self.choices and value not in dict(self.choices):
            raise ValueError('The selected metadata token is not in its prepared choices')
        return dict(self.display_values).get(value, value)


# These are fixed Qt roles. Resolve the binding's enum aliases once rather than
# on every delegate request; most paint roles have no custom value at all.
_DISPLAY_ROLE = int(Qt.DisplayRole)
_EDIT_ROLE = int(Qt.EditRole)
_TOOLTIP_ROLE = int(Qt.ToolTipRole)
_ALIGNMENT_ROLE = int(Qt.TextAlignmentRole)
_DATA_ROLES = (_DISPLAY_ROLE, _EDIT_ROLE, _TOOLTIP_ROLE, _ALIGNMENT_ROLE)
_HORIZONTAL = Qt.Horizontal
_CENTER_ALIGNMENT = int(Qt.AlignHCenter | Qt.AlignVCenter)
_RIGHT_ALIGNMENT = int(Qt.AlignRight | Qt.AlignVCenter)

# Fields the search bar looks in — the whole musically-meaningful row, not just
# the title. Matching an artist, genre, key, BPM or format is the whole point
# (searching "rezz" must find Rezz's sets even when her name isn't in the title).
from soundbox.browser_values import _haystack, row_matches, _sort_value


# Art status ("art" row key) → glyph + tooltip. Status set by the app from the
# art cache; sorting groups covers → avatars → managed defaults → blanks.
ART_COL = next(i for i, c in enumerate(COLUMNS) if c[0] == "art")
_ART_GLYPH = {"cover": "●", "avatar": "◐", "default": "◆",
              "miss": "○", "blocked": "⊘", "": ""}
_ART_TIP = {"cover": "Cover art found",
            "avatar": "Artist avatar (no track cover found — improve the title/artist "
                      "and re-scan, or set art manually)",
            "default": "Managed default photo (the real cover is missing or was "
                       "deliberately removed)",
            "miss": "No art found (improve the title/artist and re-scan, or set art manually)",
            "blocked": "Art removed by you — auto-fetch skips this track "
                       "(Choose/Fetch cover art overrides)",
            "": "Not fetched yet"}
_ART_RANK = {"cover": 0, "avatar": 1, "default": 2,
             "miss": 3, "blocked": 4, "": 5}

def row_display_value(row: dict, key: str):
    """Shared display text for the table and Artists-tree track rows."""
    val = row.get(key, "")
    if key == "art":
        return _ART_GLYPH.get(val, "")
    if key == "artist" and val == UNKNOWN_ARTIST:
        return ""
    if key == "artist" and not val:
        return "—"
    if key == 'size' and str(val).isdigit():
        from .devices import human
        return human(int(val))
    if key == 'rating' and str(val).isdigit():return '★'*min(5,int(val))
    if key == 'sampleRate' and val:return str(val)+' Hz'
    if key == 'color' and str(val).isdigit():
        colors=('None','Pink','Red','Orange','Yellow','Green','Aqua','Blue','Purple')
        return colors[int(val)] if int(val)<len(colors) else str(val)
    return val


class TrackModel(QAbstractTableModel):
    cell_edited = Signal(str, str, str)  # (field, track_id, new_value) for overrides

    def __init__(self, rows: list[dict] | None = None):
        super().__init__()
        self._all_rows = list(rows or [])   # full playlist, in sacred rekordbox order
        self._rows = list(self._all_rows)   # what's shown (after filter + sort)
        self._filter = ""
        self._sort: tuple[str, bool] | None = None  # (row key, descending) — view-only
        self._sort_dirty = False
        self._projection = None
        self.query_request = None
        self.query_pending = False
        self._published_projection = None
        self._published_filter = ''
        self._published_objects = None
        self._published_revision = None
        self._pending_projection = None
        self.view_key = None
        self._pending_view_key = None
        self.metadata_editable: Callable[[str, str], bool] | None = None
        self.metadata_context: Callable[[str, str], InlineMetadataContext | None] | None = None
        self.metadata_context_current: Callable[[InlineMetadataContext], bool] | None = None
        self._committing_metadata_context: InlineMetadataContext | None = None
        self._metadata_commit_result: bool | None = None

    def set_rows(self, rows: list[dict]) -> None:
        self._projection = None
        self._pending_projection = None
        self._pending_view_key = None
        self.view_key = None
        self._all_rows = list(rows)
        for r in self._all_rows:
            r.pop("_hay", None)  # force a fresh search index (title/artist may have changed)
        self._apply_filter()

    def set_projection(self, projection, *, reset_sort=False, view_key=None):
        """Select complete retained data without copying or indexing every row."""
        sort_changed = reset_sort and self._sort is not None
        if reset_sort:
            self._sort = None
        self._pending_projection = None
        self._pending_view_key = None
        if self._projection is projection and view_key is not None:
            self.view_key = view_key
        if self._projection is projection and not self._sort_dirty and not sort_changed:
            if self._published_revision != projection.revision:
                self._apply_filter()
                if self._rows:
                    self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows)-1, len(COLUMNS)-1),
                                          [Qt.DisplayRole, Qt.EditRole])
            return
        changed = self._projection is not projection
        self._pending_projection = projection if changed else None
        if changed:
            self._pending_view_key = view_key
        elif view_key is not None:
            self.view_key = view_key
        self._apply_filter(switching=changed)

    def prepared_positions(self):
        projection = self._projection
        if projection is None:
            return None
        if self._rows is projection.rows:
            return projection.seats
        for key, rows in projection.filtered.items():
            if rows is self._rows:
                return projection.filtered_positions.get(key)
        return None

    def _authored_offsets(self, track_id):
        """None means no current index. An empty tuple means no match."""
        projection = self._projection
        if projection is None or projection.rows is not self._all_rows:
            return None
        first = projection.positions.get(track_id)
        if first is None:
            return ()
        return projection.duplicate_positions.get(track_id, (first,))

    def _track_occurrences(self, track_id):
        offsets = self._authored_offsets(track_id)
        if offsets is None:
            return (row for row in self._all_rows if row.get('id') == track_id)
        return (self._all_rows[index] for index in offsets)

    def first_track_row(self, track_id):
        """Return the first authored occurrence, even when filtered out."""
        return next(self._track_occurrences(track_id), None)

    def visible_track_rows(self, track_id):
        offsets = self._authored_offsets(track_id)
        if not offsets or self._rows is self._all_rows:
            return offsets
        projection = self._projection
        from soundbox.browser_views import ProjectedRows
        if isinstance(self._rows, ProjectedRows) and self._rows.baseline is projection.rows:
            return tuple(position for offset in offsets
                         if (position := self._rows.position_of_base(offset)) is not None)
        return None

    def patch_prepared_rows(self, updates):
        """Update shared scalar cells without traversing authored occurrences."""
        projection = self._projection
        if projection is None or projection.rows is not self._all_rows:
            return False
        if any(identity not in projection.positions or row.get('id') != identity for identity, row in updates.items()):
            return False
        visible = {identity: self.visible_track_rows(identity) for identity in updates}
        if any(indices is None for indices in visible.values()):
            return False
        fields = set()
        for identity, cells in updates.items():
            row = self._all_rows[projection.positions[identity]]
            base = row.base if hasattr(row, 'base') else row
            changed = {key for key, value in cells.items() if key != '_hay' and base.get(key) != value}
            for key in changed:
                base[key] = cells[key]
            if changed:
                base.pop('_hay', None)
            fields.update(changed)
        if not fields:
            return True
        projection.revision += 1
        projection.filtered.clear()
        projection.filtered_positions.clear()
        projection.filtered_objects.clear()
        if self._filter or self._sort and self._sort[0] in fields:
            self._sort_dirty = True
            self._apply_filter(unchanged_ok=True)
        for indices in visible.values():
            for index in indices:
                if index < len(self._rows):
                    self.dataChanged.emit(self.index(index, 0), self.index(index, len(COLUMNS)-1),
                                          [Qt.DisplayRole, Qt.EditRole, Qt.ToolTipRole])
        return True

    def patch_rows(self, updates: dict[str, dict]) -> bool:
        """Patch a unique-song inventory; reset only if visible order changes.

        Return False without mutation for an occurrence-based/obsolete target,
        so the caller can retain its ordinary complete rendering path.
        """
        if self._projection is not None:
            self._projection.revision += 1
            self._projection.filtered.clear()
        by_id={row.get('id'):row for row in self._all_rows}
        if (len(by_id)!=len(self._all_rows) or any(type(key) is not str or not key for key in by_id)
                or updates.keys()-by_id.keys()
                or any(row.get('id')!=key for key,row in updates.items())):
            return False
        clean=lambda row:{key:value for key,value in row.items() if key!='_hay'}
        changed={key:clean(row) for key,row in updates.items() if clean(row)!=clean(by_id[key])}
        if not changed:return True
        terms=self._filter.split()
        membership_changed=bool(terms and any(
            row_matches(by_id[key],terms)!=row_matches(row,terms) for key,row in changed.items()))
        order_changed=False
        if not membership_changed and self._sort:
            field,descending=self._sort
            if self._sort_dirty or any(_sort_value(field,by_id[key])!=_sort_value(field,row)
                                       for key,row in changed.items()):
                visible=[changed.get(row['id'],row) for row in self._all_rows
                         if not terms or row_matches(changed.get(row['id'],row),terms)]
                visible.sort(key=lambda row:_sort_value(field,row),reverse=descending)
                order_changed=[row['id'] for row in visible]!=[row['id'] for row in self._rows]
        for key,row in changed.items():
            previous = by_id[key]
            base = previous.base if hasattr(previous, 'base') else previous
            replace_cells = getattr(base, 'replace_cells', None)
            if callable(replace_cells):
                replace_cells(row)
            else:
                base.clear()
                base.update(row)
        if membership_changed or order_changed:
            self._apply_filter()
        else:
            self._sort_dirty=False
            for index,row in enumerate(self._rows):
                if row['id'] in changed:
                    self.dataChanged.emit(self.index(index,0),self.index(index,len(COLUMNS)-1),
                                          [Qt.DisplayRole,Qt.EditRole,Qt.ToolTipRole])
        return True

    def set_filter(self, text: str) -> None:
        """Live-filter the visible rows. Multi-field (title/artist/genre/key/bpm/
        format) and multi-term: each whitespace-separated word must match SOME
        field, so 'rezz edc' finds a Rezz set titled '… @ EDC'. Case-insensitive
        substring per term."""
        normalized = (text or "").strip().lower()
        if normalized == self._filter:
            return
        self._filter = normalized
        self._apply_filter(unchanged_ok=True)

    def sort(self, column: int, order=Qt.AscendingOrder) -> None:
        """Header-click sort — VIEW ONLY (export always uses rekordbox order).
        column -1 (indicator cleared) restores the original playlist order."""
        sorting = None if column < 0 else (COLUMNS[column][0], order == Qt.DescendingOrder)
        if sorting == self._sort and not self._sort_dirty:
            return
        self._sort = sorting
        self._apply_filter(unchanged_ok=True,reorder=True)

    def _apply_filter(self, *, unchanged_ok=False, reorder=False, switching=False) -> None:
        projection = self._pending_projection or self._projection
        cache_key = (self._filter, self._sort)
        cached = projection.filtered.get(cache_key) if projection is not None else None
        if (cached is None and projection is not None and self.query_request is not None
                and (self._filter or self._sort)
                and self.query_request(self._filter, self._sort)):
            return
        if self._pending_projection is not None:
            self._projection = projection
            self._all_rows = projection.rows
            self.view_key = self._pending_view_key
            self._pending_view_key = None
            self._pending_projection = None
        if cached is not None and not self._sort_dirty:
            rows = cached
        elif self._filter:
            terms = self._filter.split()
            if len(terms) == 1:
                term = terms[0]
                rows = [r for r in self._all_rows if term in _haystack(r)]
            else:
                rows = [r for r in self._all_rows if row_matches(r, terms)]
        else:
            rows = self._all_rows if not self._sort else list(self._all_rows)
        if self._sort and (cached is None or self._sort_dirty):
            key, desc = self._sort
            rows.sort(key=lambda r: _sort_value(key, r), reverse=desc)
        if projection is not None:
            if len(projection.filtered) >= 8:
                projection.filtered.clear()
                projection.filtered_positions.clear()
                projection.filtered_objects.clear()
            projection.filtered[cache_key] = rows
        self._sort_dirty = False
        self.query_pending = False
        prepared_objects = (projection.objects if projection is not None and rows is projection.rows else
                            projection.filtered_objects.get(cache_key) if projection is not None else None)
        previous_objects = self._published_objects
        prepared_reorder = (reorder and projection is not None and projection is self._published_projection
                            and self._filter == self._published_filter
                            and projection.revision == self._published_revision
                            and len(rows) == len(self._rows)
                            and prepared_objects is not None and previous_objects is not None)
        self._published_projection = projection
        self._published_filter = self._filter
        self._published_objects = prepared_objects
        self._published_revision = projection.revision if projection is not None else None
        if rows is self._rows:
            return
        if not prepared_reorder and unchanged_ok and len(rows)==len(self._rows) and all(a is b for a,b in zip(rows,self._rows)):
            return
        if prepared_reorder:
            self._row_layout_change(self.layoutAboutToBeChanged)
            previous = self.persistentIndexList()
            revised = []
            for index in previous:
                identity = id(self._rows[index.row()])
                old = previous_objects[identity]
                new = prepared_objects[identity]
                ordinal = bisect_left(old, index.row()) if isinstance(old, tuple) else 0
                position = new[ordinal] if isinstance(new, tuple) else new
                revised.append(self.index(position, index.column()))
            self._rows = rows
            self.changePersistentIndexList(previous, revised)
            self._row_layout_change(self.layoutChanged)
            return
        if reorder and self._reorder_rows(rows):return
        self.beginResetModel()
        self._rows=rows
        self.endResetModel()

    def _row_layout_change(self, signal):
        # Both reorder paths preserve columns. Qt can retain vertical selection
        # ranges without expanding thousands of selected rows into every cell.
        signal['QList<QPersistentModelIndex>', 'QAbstractItemModel::LayoutChangeHint'].emit(
            [], self.LayoutChangeHint.VerticalSortHint)

    def _reorder_rows(self, rows, *, identity=id) -> bool:
        """A view-only permutation keeps persistent selection/editor indices."""
        if len(rows)!=len(self._rows):return False
        positions=defaultdict(deque)
        for at,row in enumerate(rows):positions[identity(row)].append(at)
        permutation=[]
        for row in self._rows:
            indices=positions.get(identity(row))
            if not indices:return False
            permutation.append(indices.popleft())
        self._row_layout_change(self.layoutAboutToBeChanged)
        previous=self.persistentIndexList()
        self._rows=rows
        self.changePersistentIndexList(previous,[self.index(permutation[index.row()],index.column())
                                                  for index in previous])
        self._row_layout_change(self.layoutChanged)
        return True

    def reorder_occurrences(self, rows, identity) -> bool:
        """Replace unchanged musical rows by their stable occurrence identity."""
        if self._filter or self._sort:return False
        if not self._reorder_rows(rows, identity=identity):return False
        self._projection = None
        self._pending_projection = None
        self._pending_view_key = None
        self.view_key = None
        self._published_projection = None
        self._published_objects = None
        self._all_rows = list(rows)
        self._sort_dirty = False
        return True

    def refresh_art(self, kind_for_id) -> None:
        """Update the art-status column in place as the background fill progresses
        (kind_for_id: track_id -> cover/avatar/default/miss/blocked/'').
        Cheap; no reset."""
        if self._projection is not None:
            self._projection.revision += 1
            self._projection.filtered.clear()
        changed = False
        for r in self._all_rows:
            k = kind_for_id(r.get("id", ""))
            if r.get("art", "") != k:
                r["art"] = k
                changed = True
        if changed and self._sort and self._sort[0] == 'art':
            self._sort_dirty = True
        if changed and self._rows:
            self.dataChanged.emit(self.index(0, ART_COL),
                                  self.index(len(self._rows) - 1, ART_COL),
                                  [Qt.DisplayRole, Qt.ToolTipRole])

    def update_bpm(self, track_id: str, bpm: str, *, estimated: bool = False) -> bool:
        """Update one track; reset only when filtering/BPM sorting can move it."""
        return self.update_analysis(track_id, bpm=bpm, bpm_estimated=estimated)

    def update_analysis(self, track_id: str, **values) -> bool:
        if (not values or set(values) - {'bpm', 'key', 'bpm_estimated'}
                or 'bpm_estimated' in values and type(values['bpm_estimated']) is not bool):
            raise ValueError('Invalid analysis columns')
        if self._projection is not None:
            self._projection.revision += 1
            self._projection.filtered.clear()
        changed: set[str] = set()
        for row in self._track_occurrences(track_id):
            fields = {k for k, v in values.items() if row.get(k) != v}
            if not fields:
                continue
            row.update(values)
            if fields & {'bpm', 'key'}:
                row.pop('_hay', None)
            changed.update(fields)
        if not changed:
            return False
        if (self._filter and changed & {'bpm', 'key'}
                or self._sort and self._sort[0] in changed):
            previous=self._rows
            self._apply_filter(unchanged_ok=True)
            if self._rows is not previous:return True
        columns = [i for i, (key, _label, _hidden) in enumerate(COLUMNS)
                   if key in changed or key == 'bpm' and 'bpm_estimated' in changed]
        visible = self.visible_track_rows(track_id)
        if visible is None:
            visible = (index for index, row in enumerate(self._rows) if row.get('id') == track_id)
        for index in visible:
            self.dataChanged.emit(self.index(index, min(columns)), self.index(index, max(columns)),
                                  [Qt.DisplayRole, Qt.ToolTipRole])
        return False

    def rowCount(self, parent=None) -> int:
        return len(self._rows)

    def columnCount(self, parent=None) -> int:
        return len(COLUMNS)

    def data(self, index, role=_DISPLAY_ROLE):
        if role not in _DATA_ROLES or not index.isValid():
            return None
        key = COLUMNS[index.column()][0]
        if role == _DISPLAY_ROLE:
            return row_display_value(self._rows[index.row()], key)
        if role == _EDIT_ROLE:  # editing starts from the real value, not "—"
            return self._rows[index.row()].get(key, "")
        if role == _TOOLTIP_ROLE and key == "art":
            return _ART_TIP.get(self._rows[index.row()].get(key, ""), "")
        if role == _TOOLTIP_ROLE and key == 'bpm':
            row = self._rows[index.row()]
            if row.get('bpm_estimated') and row.get('bpm'):
                return 'Estimated BPM from waveform'
        if role == _ALIGNMENT_ROLE:
            if key == "art":
                return _CENTER_ALIGNMENT
            if key in _RIGHT:
                return _RIGHT_ALIGNMENT
        return None

    @property
    def committing_metadata_context(self) -> InlineMetadataContext | None:
        return self._committing_metadata_context

    def context_is_current(self, context: InlineMetadataContext) -> bool:
        return (type(context) is InlineMetadataContext
                and self.metadata_context_current is not None
                and self.metadata_context_current(context) is True)

    def metadata_edit_context(self, index) -> InlineMetadataContext | None:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        field = COLUMNS[index.column()][0]
        if field not in _METADATA_EDITABLE or self.metadata_context is None:
            return None
        identity = self._rows[index.row()].get('id', '')
        context = self.metadata_context(identity, field)
        if (type(context) is not InlineMetadataContext
                or (context.field, context.track_id) != (field, identity)
                or not self.context_is_current(context)):
            return None
        return context

    def _can_edit(self, index) -> bool:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return False
        field = COLUMNS[index.column()][0]
        if field in _EDITABLE:
            return True
        return (field in _METADATA_EDITABLE and self.metadata_editable is not None
                and self.metadata_editable(self._rows[index.row()].get('id', ''), field) is True)

    def confirm_metadata_edit(self, context: InlineMetadataContext, accepted: bool) -> None:
        if context is self._committing_metadata_context and type(accepted) is bool:
            self._metadata_commit_result = accepted

    def set_metadata_data(self, index, value, context: InlineMetadataContext) -> bool:
        previous = self._committing_metadata_context
        previous_result = self._metadata_commit_result
        self._committing_metadata_context = context
        self._metadata_commit_result = None
        try:
            return self.setData(index, value, Qt.EditRole)
        finally:
            self._committing_metadata_context = previous
            self._metadata_commit_result = previous_result

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or not self._can_edit(index):
            return False
        key = COLUMNS[index.column()][0]
        row = self._rows[index.row()]
        track_id = row.get('id', '')
        metadata = key not in _EDITABLE
        if metadata:
            context = self._committing_metadata_context
            if context is None:
                context = self.metadata_edit_context(index)
                if context is None:
                    return False
                return self.set_metadata_data(index, value, context)
            if ((context.field, context.track_id) != (key, track_id)
                    or not self.context_is_current(context) or type(value) is not str):
                return False
            if value == context.value:
                return True
            try:
                displayed = context.row_value(value)
            except ValueError:
                return False
            # The existing synchronous handler confirms durable intent admission.
            # Rejected fields never receive an optimistic native-success echo.
            self.cell_edited.emit(key, track_id, value)
            # Admission may advance the repository's generation. The owner
            # confirms its own save after checking the resulting source owner.
            if self._metadata_commit_result is not True:
                return False
            v = displayed
        else:
            v = str(value).strip()[:_EDIT_MAX.get(key, 255)].rstrip()
        column = index.column()
        for candidate in self._all_rows:
            if candidate is row or track_id and candidate.get('id') == track_id:
                candidate[key] = v
                candidate.pop('_hay', None)
        if not metadata:
            self.cell_edited.emit(key, track_id, v)
        if self._filter or self._sort and self._sort[0] == key:
            self._apply_filter()
        else:
            for position, candidate in enumerate(self._rows):
                if candidate is row or track_id and candidate.get('id') == track_id:
                    current = self.index(position, column)
                    self.dataChanged.emit(current, current, [Qt.DisplayRole, Qt.EditRole])
        return True

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == _HORIZONTAL and role == _DISPLAY_ROLE:
            return COLUMNS[section][1]
        return None

    # --- drag support: rows carry their track ids ---
    def flags(self, index):
        f = super().flags(index)
        if index.isValid():
            f |= Qt.ItemIsDragEnabled
            if self._can_edit(index):  # prepared edit admission, never source IO
                f |= Qt.ItemIsEditable
        return f

    def mimeTypes(self):
        return ["text/plain"]

    def mimeData(self, indexes):
        ids = []
        seen = set()
        for idx in indexes:
            r = idx.row()
            if r not in seen:
                seen.add(r)
                ids.append(self._rows[r].get("id", ""))
        md = QMimeData()
        md.setText("trk\t" + ",".join(i for i in ids if i))
        return md

def selected_track_rows(selection) -> list[int]:
    """Read complete row ranges without asking Qt for every cell's flags."""
    if selection is None:
        return []
    if type(getattr(selection, "model", lambda: None)()) is TrackModel:
        # All TrackModel cells are selectable. Qt exposes non-overlapping
        # ranges in selection order, including distinct rows of the same song.
        spans = selection.selection()
        last = selection.model().columnCount() - 1
        if all(span.isValid() and span.left() == 0 and span.right() == last for span in spans):
            return [row for span in spans for row in range(span.top(), span.bottom() + 1)]
    return [index.row() for index in selection.selectedRows()]

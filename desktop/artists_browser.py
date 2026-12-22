"""Prepared artist groups over the desktop's existing track rows.

The window supplies derived rows when presentation changes. Opening a group
performs no metadata derivation or child construction. Updates reuse unaffected
items, so a finished song never reconstructs the complete Qt tree.
"""
from __future__ import annotations

from PySide6.QtCore import QItemSelectionModel
from PySide6.QtWidgets import QTreeWidgetItem

from .artists_model import ArtistItem

from soundbox.browser_values import _haystack, row_matches
from .trees import ARTIST_ROLE, ARTIST_TRACK_ROLE


def artist_rows(rows: list[dict]) -> list[dict]:
    """Stable artist/title ordering, with Unknown Artist after named artists."""
    return sorted(rows, key=lambda row: (
        row['artist'] == 'Unknown Artist', row['artist'].casefold(),
        row['title'].casefold()))


def _identity(item):
    if item is None:
        return None
    track_id = item.data(0, ARTIST_TRACK_ROLE)
    return ('track', track_id) if track_id else ('artist', item.data(0, ARTIST_ROLE))


def _clean(row):
    values = dict(row)
    values.pop('_hay', None)
    return values


class ArtistsBrowser:
    def __init__(self, view):
        self.view = view
        self.model = view.model()
        self.children: dict[str, list[dict]] = {}
        self._groups: dict[str, list[dict]] = {}
        self._headers = self.model.headers
        self._tracks = self.model.tracks
        self._positions: dict[str, tuple[str, int]] = {}

    def _seat(self):
        view = self.view
        return ({name for name, item in self._headers.items() if item.isExpanded()},
                {_identity(item) for item in view.selectedItems()},
                _identity(view.currentItem()), max(0, view.currentColumn()),
                view.verticalScrollBar().value(), view.horizontalScrollBar().value())

    def _restore(self, seat):
        expanded, selected, current, column, scroll, horizontal = seat
        def find(token):
            if token is None:
                return None
            return (self._tracks if token[0] == 'track' else self._headers).get(token[1])
        for name in expanded:
            item = self._headers.get(name)
            if item is not None:
                item.setExpanded(True)
        current_item = find(current)
        if current_item is not None and current_item.parent() is not None:
            current_item.parent().setExpanded(True)
        self.view.setCurrentItem(current_item, column, QItemSelectionModel.NoUpdate)
        for token in selected:
            item = find(token)
            if item is not None:
                item.setSelected(True)
        # Model reset schedules layout. Expanding or restoring the current
        # item may already have run it. Only force pending work for a saved
        # offset that needs the new scrollbar range immediately.
        if scroll or horizontal:
            self.view.executeDelayedItemsLayout()
        self.view.verticalScrollBar().setValue(scroll)
        self.view.horizontalScrollBar().setValue(horizontal)

    def replace(self, rows: list[dict]) -> None:
        """Install complete prepared groups without allocating Qt track items."""
        groups: dict[str, list[dict]] = {}
        for row in rows:
            groups.setdefault(row['artist'], []).append(_clean(row))
        if list(groups) == list(self._groups) and groups == self._groups:
            return
        # Compare the detached model rows before replace can update them in
        # place. Match by song, since a title change can move many positions.
        children = {name: [dict(row) for row in tracks] for name, tracks in groups.items()}
        if len(rows) < 10_000:
            for tracks in children.values():
                for row in tracks:
                    position = self._positions.get(row['id'])
                    if position is not None:
                        name, at = position
                        if self._groups[name][at] == row:
                            cached = self.children[name][at].get('_hay')
                            if cached is not None:
                                row['_hay'] = cached
                                continue
                    _haystack(row)
        view = self.view
        seat = self._seat()
        blocked = view.blockSignals(True)
        updates = view.updatesEnabled()
        view.setUpdatesEnabled(False)
        try:
            structural = self.model.replace(groups)
            self._groups = self.model.groups
            self._headers = self.model.headers
            self._positions = self.model.positions
            self.children = children
            if structural:
                self._restore(seat)
        finally:
            view.setUpdatesEnabled(updates)
            view.blockSignals(blocked)

    def reset_navigation(self) -> None:
        """A fresh visit starts collapsed, matching the existing Artists view."""
        self.view.collapseAll()
        self.view.clearSelection()
        self.view.setCurrentItem(None)
        self.view.verticalScrollBar().setValue(0)
        self.view.horizontalScrollBar().setValue(0)

    def update_rows(self, rows: list[dict]) -> None:
        """Refresh fields of songs whose artist/title and order are unchanged."""
        prepared = [_clean(row) for row in rows]
        self.model.update_rows(prepared)
        for row in prepared:
            name, at = self._positions[row['id']]
            child = dict(row)
            self.children[name][at] = child

    def refresh_art(self, kinds: dict[str, str]) -> dict[str, str]:
        """Update prepared status cells without constructing any track handles."""
        changed = {}
        updates = []
        for name, tracks in self._groups.items():
            for at, row in enumerate(tracks):
                kind = kinds.get(row['id'], row.get('art', ''))
                if kind != row.get('art', ''):
                    updates.append({**row, 'art': kind})
                    self.children[name][at]['art'] = kind
                    changed[row['id']] = kind
        self.model.update_rows(updates)
        return changed

    def filter(self, terms: list[str]) -> None:
        matches = ({row['id'] for rows in self.children.values() for row in rows
                    if row_matches(row, terms)} if terms else None)
        self.filter_matches(matches)

    def filter_matches(self, matches) -> None:
        """Apply shared prepared results without another metadata search."""
        if matches == self.model._matches:
            return
        seat = self._seat()
        blocked = self.view.blockSignals(True)
        try:
            if self.model.set_matches(matches):
                self._restore(seat)
        finally:
            self.view.blockSignals(blocked)

    def filter_children(self, item: QTreeWidgetItem | ArtistItem, terms: list[str]) -> None:
        # Every group is a projection of the same prepared match result.
        self.filter(terms)

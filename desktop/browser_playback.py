"""Captured browser occurrences and playlist-relative autoplay selection.

The host reads Qt widgets and publishes highlight/transport changes. These
helpers receive source-bound records and scalar selection state, never a window.
Captures are local to one synchronous operation, not a model or source cache.
"""
from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .playback_navigation import (
    Cursor, Navigation, Order, capture_rows, occurrence_tokens, song_pin, source_scope,
)

if TYPE_CHECKING:
    from soundbox.library import Library


@dataclass(frozen=True)
class NavigationPosition:
    index: int | None
    total: int


@dataclass(frozen=True)
class BrowserPlaybackRows:
    view: tuple
    rows: Sequence[dict]
    identity: Callable[[dict], tuple]
    table: bool = False

    def capture(self, library: Library) -> BrowserPlaybackCapture:
        order, row_indices = capture_rows(library, self.view, self.rows, self.identity)
        return BrowserPlaybackCapture(
            order, len(self.rows), row_indices if self.table else None)

    def navigation_position(
            self, library: Library | None, navigation: Navigation,
            current_track_id: str, *, row: int | None = None) -> NavigationPosition:
        """Resolve arrow availability without pinning every visible song.

        A load captures the complete supplying order. An arrow refresh only
        needs its current owner, matching occurrence and visible row count.
        Every call observes fresh rows/source facts; no order cache is retained.
        """
        if library is None:
            return NavigationPosition(None, 0)
        cursor = navigation.requested or navigation.committed
        target = None
        if cursor is not None:
            if not cursor.order.valid(library, cursor.index):
                return NavigationPosition(None, 0)
            if navigation.requested is None and cursor.entry.song[0] != current_track_id:
                return NavigationPosition(None, 0)
            if cursor.order.source != source_scope(library):
                return NavigationPosition(None, 0)
            track_id = cursor.entry.song[0]
            target = library.tracks_by_id.get(track_id)
        else:
            track_id = current_track_id
        if not track_id:
            return NavigationPosition(None, 0)

        same_view = cursor is not None and cursor.order.view == self.view
        prefer_row = (cursor is None and self.table and row is not None
                      and 0 <= row < len(self.rows))
        preferred_ordinal = None
        preferred_match = None
        found = None
        total = 0
        for row_index, (entry_row, token) in enumerate(
                zip(self.rows, occurrence_tokens(self.rows, self.identity))):
            if prefer_row and row_index == row:
                preferred_ordinal = total
            track = library.tracks_by_id.get(entry_row.get('id'))
            if track is None:
                continue
            occurrence = total
            total += 1
            if track.track_id != track_id:
                continue
            if cursor is not None:
                # valid() already checked the canonical target object. A
                # malformed alternate mapping still needs its own exact pin.
                if track is not target and song_pin(track) != cursor.entry.song:
                    continue
                if same_view and token != cursor.entry.token:
                    continue
            if found is None:
                found = occurrence
            if prefer_row and occurrence == preferred_ordinal:
                preferred_match = occurrence
        return NavigationPosition(
            preferred_match if preferred_match is not None else found, total)


@dataclass(frozen=True)
class BrowserPlaybackCapture:
    order: Order
    row_count: int
    table_rows: tuple[int, ...] | None

    def cursor_for(self, track_id: str, *, row: int | None = None) -> Cursor | None:
        if (self.table_rows is not None and row is not None
                and 0 <= row < self.row_count):
            occurrence = bisect_left(self.table_rows, row)
            if (occurrence < len(self.order.entries)
                    and self.order.entries[occurrence].song[0] == track_id):
                return self.order.cursor(occurrence)
        for occurrence, entry in enumerate(self.order.entries):
            if entry.song[0] == track_id:
                return self.order.cursor(occurrence)
        return None

    def loaded_cursor(
            self, library: Library, committed: Cursor | None, track_id: str, *,
            row: int | None = None) -> Cursor | None:
        if committed is not None and committed.entry.song[0] == track_id:
            if not committed.order.valid(library, committed.index):
                return None
            occurrence = committed.locate(self.order)
            return self.order.cursor(occurrence) if occurrence is not None else None
        return self.cursor_for(track_id, row=row)

    def navigation_index(
            self, library: Library | None, navigation: Navigation,
            current_track_id: str, *, row: int | None = None) -> int | None:
        return navigation_index(
            library, navigation, self.order, current_track_id,
            fallback=lambda: self.cursor_for(current_track_id, row=row))


def navigation_index(
        library: Library | None, navigation: Navigation, order: Order,
        current_track_id: str, *, fallback: Callable[[], Cursor | None]) -> int | None:
    cursor = navigation.requested or navigation.committed
    if cursor is not None:
        if not cursor.order.valid(library, cursor.index):
            return None
        if navigation.requested is None and cursor.entry.song[0] != current_track_id:
            return None
        return cursor.locate(order)
    # An embedding host can supply a loaded player with no accepted cursor.
    cursor = fallback()
    return cursor.index if cursor is not None else None


def visible_artist_track_ids(
        groups: Sequence[tuple[bool, Sequence[dict]]], terms: list[str],
        matches: Callable[[dict, list[str]], bool]) -> list[str]:
    track_ids = []
    for hidden, rows in groups:
        if hidden:
            continue
        for row in rows:
            if terms and not matches(row, terms):
                continue
            track_id = row.get('id')
            if track_id:
                track_ids.append(track_id)
    return track_ids


def selection_stamp(
        library: Library, view: tuple, search_text: str | None,
        current: tuple | None, selected: frozenset) -> tuple:
    return source_scope(library), view, search_text, current, selected


def table_selection_stamp(
        library: Library, view: tuple, rows: Sequence[dict],
        identity: Callable[[dict], tuple], search_text: str,
        current_row: int, selected_rows: Sequence[int]) -> tuple:
    # A seat owns only selected/current occurrences. Preserve their exact
    # duplicate ordinals while leaving the unused suffix unobserved.
    wanted = {index for index in (current_row, *selected_rows) if 0 <= index < len(rows)}
    tokens = {}
    if wanted:
        last = max(wanted)
        for index, token in enumerate(occurrence_tokens(rows, identity)):
            if index in wanted:
                tokens[index] = token
            if index == last:
                break
    return selection_stamp(
        library, view, search_text, tokens.get(current_row),
        frozenset(tokens.get(row) for row in selected_rows))


@dataclass(frozen=True)
class AutoplayRequest:
    mode: str
    track_ids: Sequence[str]
    index: int | None
    random_seen: set[str]
    random_queue: list[int]


@dataclass(frozen=True)
class AutoplayStep:
    index: int | None
    random_seen: set[str]
    random_queue: list[int]


def next_autoplay(
        read_state: Callable[[], AutoplayRequest],
        publish_shuffle: Callable[[AutoplayStep], None],
        playable: Callable[[int], bool],
        shuffle: Callable[[list[int]], None]) -> AutoplayStep:
    """Select one candidate, publishing bag changes before availability checks.

    The synchronous candidate callback can reenter its host. Read its current
    scalar state between probes and preserve seen/bag publication order. A bag
    refill operates on identities only; it never probes every library path.
    """
    def result(index):
        state = read_state()
        return AutoplayStep(index, state.random_seen, state.random_queue)

    state = read_state()
    if state.index is None or not state.track_ids:
        return result(None)
    if state.mode in {'up', 'down'}:
        direction = -1 if state.mode == 'up' else 1
        index = state.index + direction
        while 0 <= index < len(read_state().track_ids):
            if playable(index):
                return result(index)
            index += direction
        return result(None)
    if state.mode != 'random':
        return result(None)

    checked = set()
    renewed = False
    while True:
        while read_state().random_queue:
            state = read_state()
            index = state.random_queue.pop()
            track_id = state.track_ids[index]
            if track_id not in state.random_seen and track_id not in checked:
                checked.add(track_id)
                if playable(index):
                    return result(index)

        state = read_state()
        unique: dict[str, int] = {}
        for index, track_id in enumerate(state.track_ids):
            unique.setdefault(track_id, index)
        candidates = [
            index for track_id, index in unique.items()
            if track_id not in state.random_seen and track_id not in checked
        ]
        if not candidates:
            if renewed:
                return result(None)
            renewed = True
            state = read_state()
            current = state.track_ids[state.index]
            publish_shuffle(AutoplayStep(None, {current}, state.random_queue))
            candidates = [
                index for track_id, index in unique.items()
                if track_id != current and track_id not in checked
            ]
        if not candidates:
            return result(None)
        shuffle(candidates)
        publish_shuffle(AutoplayStep(None, read_state().random_seen, candidates))


def autoplay_playable(
        library: Library | None, context: Order | None,
        track_ids: Sequence[str], index: int) -> bool:
    if library is None or not 0 <= index < len(track_ids):
        return False
    if (context is None or not context.valid(library, index)
            or context.entries[index].song[0] != track_ids[index]):
        return False
    track = library.tracks_by_id.get(track_ids[index])
    if track is None:
        return False
    try:
        return track.path.is_file()
    except OSError:
        return False

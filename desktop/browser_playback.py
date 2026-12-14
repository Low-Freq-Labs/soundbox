"""Captured browser occurrences and playlist-relative autoplay selection.

The host reads Qt widgets and publishes highlight/transport changes. These
helpers receive source-bound records and scalar selection state, never a window.
Captures are local to one synchronous operation, not a model or source cache.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Mapping, Sequence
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


class _ArtistPositions(Mapping):
    def __init__(self, rows):
        self.rows = rows

    def __getitem__(self, identity):
        name, offset = self.rows.group_positions[identity]
        if (name not in self.rows.starts or not 0 <= offset < len(self.rows.groups[name])
                or self.rows.groups[name][offset].get('id') != identity):
            raise KeyError(identity)
        return self.rows.starts[name] + offset

    def __iter__(self):
        return iter(self.rows.group_positions)

    def __len__(self):
        return len(self.rows.group_positions)


class _ArtistSeats(Mapping):
    def __init__(self, positions):
        self.positions = positions

    def __getitem__(self, token):
        if type(token) is not tuple or len(token) != 2 or token[0] != 'artist-track':
            raise KeyError(token)
        return self.positions[token[1]]

    def __iter__(self):
        return (('artist-track', identity) for identity in self.positions)

    def __len__(self):
        return len(self.positions)


class ArtistPlaybackRows(Sequence):
    """Flat prepared Artists rows without constructing one record per song.

    Construct when the model publishes visibility. Only group prefixes are
    added; the prepared group rows and song positions retain their ownership.
    Collapsed groups remain in playback order, matching the browser contract.
    """
    def __init__(self, groups, group_positions):
        self.groups = groups
        self.group_positions = group_positions
        self.names = tuple(groups)
        self.starts = {}
        self._prefixes = []
        count = 0
        for name in self.names:
            self.starts[name] = count
            self._prefixes.append(count)
            count += len(groups[name])
        self._count = count
        self.positions = _ArtistPositions(self)
        self.seats = _ArtistSeats(self.positions)

    def __len__(self):
        return self._count

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[position] for position in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        group = bisect_right(self._prefixes, index) - 1
        name = self.names[group]
        return self.groups[name][index - self.starts[name]]

    def __iter__(self):
        return (row for name in self.names for row in self.groups[name])


_UNPREPARED = object()


class PreparedNavigationIndex:
    """Candidate-only navigation over one complete prepared presentation.

    The publishing owner supplies complete identity maps from the same rows and
    source generation. Completeness is proved during preparation, not inferred
    from a fast lookup. This index grants no file freshness or source authority;
    current cursor song/source validation still precedes every indexed lookup.
    """
    def __init__(self, library, view, rows, *, positions, seats, objects=None,
                 baseline=None, complete=False, unique=False):
        self.library = library
        self.source = source_scope(library)
        self.mapping = library.tracks_by_id
        self.track_count = len(self.mapping)
        self.view = view
        self.rows = rows
        self.baseline = rows if baseline is None else baseline
        self.positions = positions
        self.seats = seats
        self.objects = objects
        self.unique = unique
        self.complete = bool(complete and positions is not None and seats is not None
                             and (unique or objects is not None))
        if type(seats) is dict and rows and not seats:
            self.complete = False

    def current(self, library, view, rows):
        return (self.complete and library is self.library and rows is self.rows and view == self.view
                and library.tracks_by_id is self.mapping and len(self.mapping) == self.track_count
                and source_scope(library) == self.source)

    def _row(self, position, track_id):
        if type(position) is not int or not 0 <= position < len(self.rows):
            return _UNPREPARED
        row = self.rows[position]
        return row if row.get('id') == track_id else _UNPREPARED

    def _candidates(self, track_id):
        position = self.positions.get(track_id)
        if position is None:
            return ()
        if type(position) is not int or not 0 <= position < len(self.baseline):
            return _UNPREPARED
        baseline_row = self.baseline[position]
        if baseline_row.get('id') != track_id:
            return _UNPREPARED
        if self.unique:
            return (position,)
        current = self.objects.get(id(baseline_row))
        if current is None:
            # Compact query views intentionally exclude filtered occurrences.
            return () if getattr(self.rows, 'baseline', None) is self.baseline else _UNPREPARED
        return current if type(current) is tuple else (current,)

    def token_for(self, library, view, rows, identity, position):
        if not self.current(library, view, rows) or not 0 <= position < len(rows):
            return _UNPREPARED
        row = rows[position]
        token = tuple(identity(row))
        if not token:
            return _UNPREPARED
        if token[0] != 'track':
            return token
        if self.objects is None:
            return (*token, 0) if self.unique else _UNPREPARED
        candidates = self.objects.get(id(row))
        if type(candidates) is int:
            return (*token, 0) if candidates == position else _UNPREPARED
        if type(candidates) is not tuple:
            return _UNPREPARED
        ordinal = bisect_left(candidates, position)
        if ordinal >= len(candidates) or candidates[ordinal] != position:
            return _UNPREPARED
        return (*token, ordinal)

    def position(self, library, view, rows, identity, track_id, cursor, target, *, row=None):
        if not self.current(library, view, rows):
            return None
        total = len(rows)
        same_view = cursor is not None and cursor.order.view == view
        if same_view:
            token = cursor.entry.token
            if not token:
                return None
            if token[0] == 'track':
                if len(token) < 2 or type(token[-1]) is not int or token[-1] < 0:
                    return None
                seat = self.seats.get(token[:-1])
                if seat is None:
                    return NavigationPosition(None, total)
                candidate = self._row(seat, track_id)
                if candidate is _UNPREPARED or tuple(identity(candidate)) != token[:-1]:
                    return None
                candidates = self.objects.get(id(candidate)) if self.objects is not None else seat
                if type(candidates) is int:
                    position = candidates if token[-1] == 0 else None
                elif type(candidates) is tuple:
                    position = candidates[token[-1]] if token[-1] < len(candidates) else None
                else:
                    return None
                if position is None:
                    return NavigationPosition(None, total)
            else:
                try:
                    position = self.seats.get(token)
                except TypeError:
                    return None
                if position is None:
                    return NavigationPosition(None, total)
        elif cursor is None and type(row) is int and 0 <= row < total and rows[row].get('id') == track_id:
            position = row
        else:
            candidates = self._candidates(track_id)
            if candidates is _UNPREPARED:
                return None
            if not candidates:
                return NavigationPosition(None, total)
            position = candidates[0]
        candidate = self._row(position, track_id)
        if candidate is _UNPREPARED:
            return None
        if same_view and self.token_for(library, view, rows, identity, position) != cursor.entry.token:
            return None
        track = library.tracks_by_id.get(candidate.get('id'))
        if track is None or track.track_id != track_id:
            return None
        if cursor is not None and track is not target and song_pin(track) != cursor.entry.song:
            return None
        return NavigationPosition(position, total)


@dataclass(frozen=True)
class BrowserPlaybackRows:
    view: tuple
    rows: Sequence[dict]
    identity: Callable[[dict], tuple]
    table: bool = False
    prepared: PreparedNavigationIndex | None = None

    def capture(self, library: Library) -> BrowserPlaybackCapture:
        order, row_indices = capture_rows(library, self.view, self.rows, self.identity)
        return BrowserPlaybackCapture(
            order, len(self.rows), row_indices if self.table else None)

    def loaded_row(self, library, committed, track_id, *, row=None):
        """Find the exact loaded occurrence without capturing the whole order."""
        cursor = committed if committed is not None and committed.entry.song[0] == track_id else None
        if cursor is not None and not cursor.order.valid(library, cursor.index):
            return None
        target = library.tracks_by_id.get(track_id)
        if target is None:
            return None
        if self.prepared is not None:
            position = self.prepared.position(library, self.view, self.rows, self.identity,
                track_id, cursor, target, row=row if self.table else None)
            if position is not None:
                return position.index
        first = None
        for index, (candidate, token) in enumerate(zip(self.rows, occurrence_tokens(self.rows, self.identity))):
            track = library.tracks_by_id.get(candidate.get('id'))
            if track is None or track.track_id != track_id:
                continue
            if cursor is not None:
                if song_pin(track) != cursor.entry.song:
                    continue
                if cursor.order.view == self.view and token != cursor.entry.token:
                    continue
            if first is None:
                first = index
            if cursor is None and self.table and index == row:
                return index
        return first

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
        if self.prepared is not None:
            prepared = self.prepared.position(
                library, self.view, self.rows, self.identity, track_id, cursor, target,
                row=row if prefer_row else None)
            if prepared is not None:
                return prepared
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
        current_row: int, selected_rows: Sequence[int], *,
        prepared: PreparedNavigationIndex | None = None) -> tuple:
    # A seat owns only selected/current occurrences. Preserve their exact
    # duplicate ordinals while leaving the unused suffix unobserved.
    wanted = {index for index in (current_row, *selected_rows) if 0 <= index < len(rows)}
    tokens = {}
    if prepared is not None:
        for index in wanted:
            token = prepared.token_for(library, view, rows, identity, index)
            if token is _UNPREPARED:
                tokens.clear()
                break
            tokens[index] = token
        if len(tokens) == len(wanted):
            return selection_stamp(library, view, search_text, tokens.get(current_row),
                frozenset(tokens.get(row) for row in selected_rows))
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

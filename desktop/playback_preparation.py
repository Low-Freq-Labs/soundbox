"""Joined preparation of large supplying orders before accepted deck submission.

Metadata pins are disposable presentation facts, not media freshness or native
write authority. The host supplies source/Restore ownership and final UI callbacks;
this owner never reads widgets or retargets a captured gesture to a newer source.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable, Mapping
import logging
from pathlib import Path
from types import MappingProxyType
import time

from PySide6.QtCore import QObject

from soundbox.operation_control import OperationCancelled, checkpoint
from .browser_playback import BrowserPlaybackCapture, BrowserPlaybackRows, _UNPREPARED
from .playback_loading import PlaybackLoadController, ReservedTrackLoad
from .playback_navigation import Cursor, Entry, Order, occurrence_tokens, song_pin, song_pin_values, source_scope
from .task_owner import TaskOwner
from .workers import OneShotTask

ASYNC_ORDER_ROWS = 10_000
BATCH_ROWS = 256
LOG = logging.getLogger('soundbox')


class PreparationChanged(RuntimeError):
    pass


@dataclass(frozen=True)
class SongPinSnapshot:
    library: object
    owner: object
    source: tuple
    mapping: object
    count: int
    pins: Mapping

    def current(self, library, owner):
        return (library is self.library and owner is self.owner and library.tracks_by_id is self.mapping
                and len(library.tracks_by_id) == self.count and source_scope(library) == self.source)


def prepare_song_pins(library, owner):
    """Prepare raw metadata in bounded batches; no stat, decoder or Qt access."""
    source = source_scope(library)
    mapping = library.tracks_by_id
    count = len(mapping)
    pins = {}
    for index, (identity, track) in enumerate(mapping.items()):
        if index % BATCH_ROWS == 0:
            checkpoint()
            time.sleep(0.0001)
        if identity != track.track_id:
            raise PreparationChanged('Library mapping changed while preparing playback')
        pins[identity] = song_pin_values(track.track_id, track.native_id, track.source_uuid,
                                        track.location_uri, track.source_native_path)
    if len(mapping) != count or library.tracks_by_id is not mapping or source_scope(library) != source:
        raise PreparationChanged('Library changed while preparing playback')
    return SongPinSnapshot(library, owner, source, mapping, count, MappingProxyType(pins))


def prepare_browser_order(snapshot, browser, *, selected_id, selected_row, selected_token):
    """Freeze authored occurrences against one already immutable source pin map."""
    entries = []
    row_indices = []
    selected = None
    count = len(browser.rows)
    for index, (row, token) in enumerate(zip(browser.rows, occurrence_tokens(browser.rows, browser.identity))):
        if index % BATCH_ROWS == 0:
            checkpoint()
            time.sleep(0.0001)
        pin = snapshot.pins.get(row.get('id'))
        if pin is None:
            raise PreparationChanged('Supplying browser rows no longer match their captured source')
        if index == selected_row:
            if pin[0] != selected_id or token != selected_token:
                raise PreparationChanged('Selected playback occurrence changed during preparation')
            selected = len(entries)
        entries.append(Entry(token, pin))
        row_indices.append(index)
    if len(entries) != count or len(browser.rows) != count or selected is None:
        raise PreparationChanged('Supplying playback order changed during preparation')
    order = Order(snapshot.source, browser.view, tuple(entries))
    captured = BrowserPlaybackCapture(order, count, tuple(row_indices) if browser.table else None)
    cursor = order.cursor(selected)
    path = Path(cursor.entry.song[3])
    try:
        available = path.is_file()
    except OSError:
        available = False
    if not available:
        raise PreparationChanged('File not on disk')
    checkpoint()
    return captured, cursor, path


@dataclass(frozen=True)
class PreparedBrowserLoad:
    captured: BrowserPlaybackCapture
    cursor: Cursor
    reservation: ReservedTrackLoad
    path: Path

    def current(self, library, player, navigation):
        return (player.load_request_current(self.reservation.load_request)
                and navigation.sequence == self.reservation.sequence
                and self.cursor.order.valid(library, self.cursor.index)
                and str(self.path) == self.cursor.entry.song[3])


@dataclass(frozen=True)
class _LoadRequest:
    library: object
    owner: object
    browser: BrowserPlaybackRows
    selected_id: str
    selected_row: int
    selected_token: tuple
    selected_pin: tuple
    reservation: ReservedTrackLoad
    current: Callable[[], bool]
    ready: Callable[[PreparedBrowserLoad], None]
    failed: Callable[[str], None]
    changed: Callable[[], None]


class PlaybackPreparation(QObject):
    """Reserve gestures immediately; publish only exact joined preparation."""
    def __init__(self, player, navigation, parent=None):
        super().__init__(parent)
        self.player = player
        self.navigation = navigation
        self.tasks = TaskOwner(self)
        self.tasks.drained.connect(self._pump)
        self.library = None
        self.source_owner = None
        self.snapshot = None
        self.requested = None
        self._pin_worker = None
        self._order_worker = None
        self._configuration = None
        self.closed = False
        self.error = None

    @property
    def pending(self):
        return self.requested is not None or self.tasks.pending

    def configure(self, library, owner):
        if self.closed:
            return
        if self.library is library and self.source_owner is owner:
            self._configuration = None
            return
        request = self.requested
        if (request is not None and self.source_owner is owner
                and library is not None and self.library is not None
                and source_scope(library) == source_scope(self.library)
                and self._current(request)):
            # Metadata publication must not replace the supplying order of an
            # accepted gesture. A newer gesture explicitly adopts this latest
            # configuration before deciding whether it needs asynchronous work.
            self._configuration = (library, owner)
            return
        self._apply_configuration(library, owner)

    def _apply_configuration(self, library, owner, *, notify=True):
        self._configuration = None
        previous = self.requested
        self.requested = None
        self.library, self.source_owner = library, owner
        self.snapshot = None
        self.error = None
        for worker in (self._pin_worker, self._order_worker):
            if worker is not None:
                worker.cancel()
        if previous is not None:
            if notify:
                self._fail(previous, PreparationChanged('Library changed while preparing playback; choose the track again'))
            else:
                self.navigation.cancel(previous.reservation.sequence)
        self._pump()

    def _new_gesture(self, library, owner):
        """Supersede first, including gestures taking the ordinary small route."""
        self.cancel()
        if self.library is not library or self.source_owner is not owner:
            self._apply_configuration(library, owner, notify=False)
        else:
            self._configuration = None

    @staticmethod
    def _prepared_browser(library, browser):
        return (len(browser.rows) >= ASYNC_ORDER_ROWS and browser.prepared is not None
                and browser.prepared.current(library, browser.view, browser.rows))

    def submit(self, library, owner, browser, track_id, *, row=None, current,
               ready, failed, changed=lambda: None):
        """Return False for the unchanged small/unprepared synchronous route."""
        if self.closed:
            return False
        self._new_gesture(library, owner)
        prepared = browser.prepared
        if not self._prepared_browser(library, browser):
            return False
        track = library.tracks_by_id.get(track_id)
        if track is None:
            return False
        position = prepared.position(library, browser.view, browser.rows, browser.identity,
                                     track_id, None, None, row=row)
        if position is None or position.index is None:
            return False
        token = prepared.token_for(library, browser.view, browser.rows, browser.identity, position.index)
        if token is _UNPREPARED:
            return False
        selected_pin = song_pin(track)
        provisional = Order(source_scope(library), browser.view, (Entry(token, selected_pin),)).cursor(0)
        reservation = PlaybackLoadController(self.player, self.navigation).reserve(provisional)
        request = _LoadRequest(library, owner, browser, track_id, position.index, token, selected_pin,
                               reservation, current, ready, failed, changed)
        self.requested = request
        self.error = None
        if self._order_worker is not None:
            self._order_worker.cancel()
        changed()
        self._pump()
        return True

    def submit_relative(self, library, owner, browser, current_track_id, direction, *,
                        row=None, current, ready, failed, changed=lambda: None):
        """Resolve one prepared adjacent seat without capturing the full order.

        True also consumes a prepared boundary/missing-seat gesture. It must not
        fall back to an expensive full capture just to discover the same limit.
        """
        if self.closed:
            return False
        cursor = self.navigation.requested or self.navigation.committed
        requested = self.navigation.requested is not None
        self._new_gesture(library, owner)
        if not self._prepared_browser(library, browser):
            return False
        track_id = cursor.entry.song[0] if cursor is not None else current_track_id
        if (cursor is not None and (not cursor.order.valid(library, cursor.index)
                or not requested and track_id != current_track_id)):
            changed()
            return True
        target = library.tracks_by_id.get(track_id)
        position = browser.prepared.position(library, browser.view, browser.rows,
            browser.identity, track_id, cursor, target, row=row if browser.table else None)
        if position is None:
            # A malformed/incomplete candidate has no prepared admission. The
            # host's unchanged synchronous route retains its existing behavior.
            return False
        if position.index is None:
            changed()
            return True
        adjacent = position.index + (-1 if direction < 0 else 1)
        if not 0 <= adjacent < position.total:
            changed()
            return True
        return self.submit(library, owner, browser, browser.rows[adjacent]['id'], row=adjacent,
            current=current, ready=ready, failed=failed, changed=changed)

    def _current(self, request, *, source=True):
        if (self.closed or not self.player.load_request_current(request.reservation.load_request)
                or self.navigation.sequence != request.reservation.sequence):
            return False
        if not source:
            return True
        try:
            return request.current() is True
        except Exception:
            LOG.exception('Could not verify captured playback preparation ownership')
            return False

    def _fail(self, request, error):
        if self.requested is request:
            self.requested = None
        self.navigation.cancel(request.reservation.sequence)
        if self._current(request):
            request.failed(str(error))
            request.changed()

    def _pump(self):
        if self.closed or self.tasks.stopping or self.library is None:
            return
        if self.requested is None and self._configuration is not None:
            library, owner = self._configuration
            self._apply_configuration(library, owner, notify=False)
            return
        if self.snapshot is None:
            if self._pin_worker is not None or self.error is not None:
                return
            library, owner = self.library, self.source_owner
            worker = OneShotTask(lambda: prepare_song_pins(library, owner))
            self._pin_worker = worker

            def prepared(task):
                if self._pin_worker is task:
                    self._pin_worker = None
                if self.closed or self.library is not library or self.source_owner is not owner:
                    return
                if isinstance(task.result, Exception):
                    self.error = task.result
                    request = self.requested
                    if request is not None:
                        self._fail(request, task.result)
                    return
                if not task.result.current(library, owner):
                    self.error = PreparationChanged('Playback source snapshot changed')
                    request = self.requested
                    if request is not None:
                        self._fail(request, self.error)
                    return
                self.snapshot = task.result
            self.tasks.start(worker, prepared)
            return
        request = self.requested
        if request is None or self._order_worker is not None:
            return
        if not self._current(request):
            self.requested = None
            self.navigation.cancel(request.reservation.sequence)
            return
        snapshot = self.snapshot
        if (request.library is not self.library or request.owner is not self.source_owner
                or not snapshot.current(request.library, request.owner)
                or snapshot.pins.get(request.selected_id) != request.selected_pin):
            self._fail(request, PreparationChanged('Captured playback source changed'))
            return
        worker = OneShotTask(lambda: prepare_browser_order(snapshot, request.browser,
            selected_id=request.selected_id, selected_row=request.selected_row, selected_token=request.selected_token))
        self._order_worker = worker

        def prepared_order(task):
            if self._order_worker is task:
                self._order_worker = None
            if self.requested is not request:
                return
            if not self._current(request):
                self.requested = None
                self.navigation.cancel(request.reservation.sequence)
                return
            if isinstance(task.result, Exception):
                if not isinstance(task.result, OperationCancelled):
                    self._fail(request, task.result)
                else:
                    self.requested = None
                    self.navigation.cancel(request.reservation.sequence)
                return
            captured, cursor, path = task.result
            track = request.library.tracks_by_id.get(request.selected_id)
            if (track is None or song_pin(track) != request.selected_pin
                    or cursor.entry.song != request.selected_pin
                    or not cursor.order.valid(request.library, cursor.index)):
                self._fail(request, PreparationChanged('Selected song identity changed during playback preparation'))
                return
            self.requested = None
            result = PreparedBrowserLoad(captured, cursor, request.reservation, path)
            request.ready(result)
        self.tasks.start(worker, prepared_order)

    def cancel(self):
        if self.requested is not None:
            self.navigation.cancel(self.requested.reservation.sequence)
        self.requested = None
        if self._order_worker is not None:
            self._order_worker.cancel()

    def suspend(self):
        """Join old source preparation without closing future admission."""
        self.configure(None, None)
        self.tasks.join()

    def close(self):
        self.cancel()
        self.closed = True
        self._configuration = None
        self.requested = None
        self.tasks.drain()

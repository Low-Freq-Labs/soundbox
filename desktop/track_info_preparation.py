"""One complete selected-track editor prepared before its opening gesture.

Selection warming is deferred and coalesced. Artwork stays on the existing
dialog worker, and an early open request returns while that worker finishes.
Prepared display state grants no native permission or persistence authority.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
import time

from PySide6.QtCore import QObject, QTimer

from soundbox.mutation_domain import FrozenDict, FrozenList, MutationChanged, ObservedDict, ObservedList
from .track_info import _edit_identity, _edit_owner, _native_form

LOG = logging.getLogger('soundbox')


def _freeze(value):
    """Keep exact opening values, including raw native scalar types."""
    kind = type(value)
    if kind in (ObservedDict, ObservedList):
        revision = value.revision
        if revision % 2:
            return object()
        try:
            captured = _freeze(value.snapshot())
        except (MutationChanged, RuntimeError):
            return object()
        return captured if value.revision == revision else object()
    if kind in (dict, FrozenDict):
        return ('dict', tuple((key, _freeze(item)) for key, item in sorted(value.items())))
    if kind in (list, tuple, FrozenList):
        return (list if kind is FrozenList else kind, tuple(_freeze(item) for item in value))
    if kind is float:
        return (float, value.hex())
    if kind in (str, int, bool, bytes, type(None)):
        return (kind, value)
    # Unknown mutable values do not establish a reusable editor baseline.
    return object()


def _artwork_stamp(cache):
    area = getattr(cache, '_area', None)
    return (getattr(cache, 'scope_owner', None), getattr(area, 'generation', None),
            getattr(area, 'art_revision', None), getattr(cache, '_revision', None),
            getattr(cache, '_retired', False), getattr(cache, '_writing', False))


@dataclass(frozen=True)
class _Opening:
    identity: tuple
    owner: tuple
    selection: tuple
    row: object
    native: object
    artwork: tuple
    cache: object

    def same(self, other):
        return (other is not None and self.owner[0] is other.owner[0]
                and self.owner[1:] == other.owner[1:] and self.cache is other.cache
                and (self.identity, self.selection, self.row, self.native, self.artwork)
                == (other.identity, other.selection, other.row, other.native, other.artwork))


class TrackInfoPreparation(QObject):
    """Retain at most one hidden dialog, joining superseded preparation first."""
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._prepare)
        self.dialog = None
        self.opening = None
        self.requested = None
        self.presenting = False
        self._visible = None
        self.closed = False
        self._devices = []
        requests = getattr(window, '_art_requests', None)
        if requests is not None:
            requests.changed.connect(self.schedule)

    def _selected(self):
        window = self.window
        if (self.closed or window._shutting_down or window._state_maintenance or window.lib is None
                or window.stack.currentIndex() == 1):
            return None
        selected = window._selected_track()
        return selected if selected is not None else window._loaded_info_track()

    def _selection(self):
        window = self.window
        track = self._selected()
        return (getattr(window, '_view_key', None), window.stack.currentIndex(),
                _edit_identity(window.lib, track) if track is not None else None)

    def _opening(self, track):
        window = self.window
        selected = window.lib.tracks_by_id.get(track.track_id) if window.lib is not None else None
        if selected is None or _edit_identity(window.lib, selected) != _edit_identity(window.lib, track):
            return None
        return _Opening(_edit_identity(window.lib, selected), _edit_owner(window), self._selection(),
                        _freeze(window._row_for(selected)), _freeze(_native_form(window, selected)),
                        _artwork_stamp(window.art_cache), window.art_cache)

    def schedule(self):
        """Selection/metadata/artwork changes coalesce outside the gesture."""
        if not self.closed and not self.presenting:
            self.timer.start(0 if self.requested is not None else 80)

    def _request_current(self):
        if self.requested is None:
            return False
        identity, owner, selection = self.requested
        current_owner = _edit_owner(self.window)
        selected = self._selected()
        return (selected is not None and _edit_identity(self.window.lib, selected) == identity
                and owner[0] is current_owner[0] and owner[1:] == current_owner[1:]
                and self._selection() == selection)

    def open(self, track):
        """Open prepared contents, or return while a cold request prepares."""
        if self.closed:
            return False
        if self.presenting:
            return True
        opening = self._opening(track)
        if opening is None:
            return False
        self.requested = (opening.identity, opening.owner, opening.selection)
        if (self.dialog is not None and self.dialog._art_ready and not self.dialog._art_invalid
                and not self.dialog._owner.pending and self.opening.same(opening)):
            self._show()
        else:
            self.window._flash_status('Preparing track information…', 6)
            self.timer.start(0)
        return True

    def _retire(self):
        dialog = self.dialog
        if dialog is None:
            return True
        dialog._owner.stop()
        if dialog._owner.pending:
            return False
        self.dialog = None
        self.opening = None
        dialog.deleteLater()
        return True

    def _prepare(self):
        if self.closed or self.presenting:
            return
        if self.requested is not None and not self._request_current():
            self.requested = None
        # During bulk edits, avoid constructing a hidden editor for every
        # transient selection. Explicit opens still take the immediate route.
        if self.requested is None:
            remaining = getattr(self.window, '_background_library_not_before', 0) - time.monotonic()
            controller = getattr(self.window, 'metadata_controller', None)
            if remaining > 0 and controller is not None and controller.migration_pending:
                self.timer.start(int(remaining * 1000) + 1)
                return
        track = self._selected()
        if track is None:
            self._retire()
            return
        requests = getattr(self.window, '_art_requests', None)
        if requests is not None and requests.manual_pending(track.track_id):
            return
        opening = self._opening(track)
        if self.dialog is not None and self.opening.same(opening) and not self.dialog._owner.stopping:
            if self.dialog._art_ready:
                self._prepared(self.dialog)
            return
        if not self._retire():
            return
        try:
            dialog = self.window._make_track_info_dialog(track, wait_manual=False)
        except (OSError, ValueError, RuntimeError):
            LOG.exception('Could not prepare selected track information')
            self.requested = None
            return
        if dialog is None:
            return
        self.dialog = dialog
        self.opening = opening
        dialog._owner.drained.connect(lambda captured=dialog: self._prepared(captured))
        dialog._load_artwork()
        if not dialog._owner.pending:
            self._prepared(dialog)

    def _prepared(self, dialog):
        if self.dialog is not dialog:
            return
        if dialog._owner.pending:
            return
        if self.closed:
            self._retire()
            return
        track = self._selected()
        opening = self._opening(track) if track is not None else None
        if (dialog._owner.stopping or dialog._art_invalid or not self.opening.same(opening)):
            if self._retire():
                self.schedule()
            return
        if self.requested is not None:
            if self._request_current():
                self._show()
            else:
                self.requested = None

    def _show(self):
        if (not self._request_current() or self.dialog is None or not self.dialog._art_ready
                or self.dialog._art_invalid or self.dialog._owner.pending):
            self.requested = None
            return
        dialog = self.dialog
        self.dialog = None
        self.opening = None
        self.requested = None
        self.presenting = True
        self._visible = dialog
        try:
            from .track_info import _exec_info
            _exec_info(dialog)
        finally:
            self._visible = None
            self.presenting = False
            self.schedule()

    def attach_device(self, pages):
        """Device pages are lazy; retain only their selected-cover worker."""
        from .device_track_info import DeviceInfoPreparation
        preparation = DeviceInfoPreparation(self.window, pages)
        pages._info_preparation = preparation
        self._devices.append(preparation)

    def close(self):
        self.closed = True
        for preparation in self._devices:
            preparation.close()
        self.suspend()

    def suspend(self):
        self.requested = None
        self.timer.stop()
        if self._visible is not None:
            self._visible.reject()
        if self.dialog is not None:
            self.dialog._owner.drain()
            self._retire()

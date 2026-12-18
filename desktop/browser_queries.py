"""Joined background search/sort over complete disposable browser inventories."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from contextlib import nullcontext

from PySide6.QtCore import QObject, QTimer

from soundbox.browser_query import BrowserQueryProcess
from soundbox.browser_views import ProjectedRows
from .model import COLUMNS
from .task_owner import TaskOwner
from .workers import OneShotTask

LOG = logging.getLogger('soundbox')
ASYNC_ROWS = 10_000


def selection_fingerprint(bindings):
    data = json.dumps(bindings, separators=(',', ':')).encode()
    return hashlib.sha256(data).hexdigest()


class SelectionSummary:
    """Prepared log data only. Saved targets always come from live selection."""
    def __init__(self, tracks, identities):
        self.by_id = {identity: (track.native_id, track.source_uuid or '')
                      for identity in identities if (track := tracks.get(identity)) is not None}
        self.order = list(self.by_id)
        self.bindings = tuple(sorted(set(self.by_id.values())))
        self.fingerprint = selection_fingerprint(self.bindings)

    def matches(self, tracks, selected):
        if len(selected) != len(self.order):
            return False
        # The ordinary full Collection is already in this exact order. For
        # sorted views, also prove membership without accepting duplicates.
        if selected != self.order and self.by_id.keys() != set(selected):
            return False
        for identity, (native_id, uuid) in self.by_id.items():
            track = tracks.get(identity)
            if track is None or native_id != track.native_id or uuid != (track.source_uuid or ''):
                return False
        return True


class BrowserQueries(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.owner = TaskOwner(self)
        self.owner.drained.connect(self._pump)
        self.service = BrowserQueryProcess(window._data_file.parent)
        self.views = None
        self.generation = 0
        self.indexed = None
        self.requested = None
        self.active = False
        self.closed = False
        self.error = None
        self._serial = 0
        self._service_views = None
        self._service_generation = None
        self.indices = None
        self.selection_summary = None
        self._patches = {}

    def _scope(self):
        window = self.window
        repository = window._state_repository
        library = window.lib
        return (repository, repository.generation, repository.area.generation, id(library),
                (str(library.source), library.source_kind, library.source_library_id) if library else None)

    @property
    def pending(self):
        return self.active or self.requested is not None

    def configure(self, views):
        if self.closed:
            return
        self.views = views
        self.selection_summary = None
        self.scope = self._scope()
        self.generation += 1
        self.indexed = None
        self._patches = {}
        self.error = None
        self.requested = None
        self.window.model.query_pending = False
        if views is not None and (self.window.model._filter or self.window.model._sort):
            self._serial += 1
            self.requested = (self._serial, self.window.model._filter, self.window.model._sort)
            self.window.model.query_pending = True
        self._pump()

    def update_rows(self, views, updates):
        """Publish small display deltas without resending a library inventory."""
        if self.closed:
            return
        if self.views is not views or self.error is not None:
            self.configure(views)
            return
        self.scope = self._scope()
        if not updates:
            return
        self.generation += 1
        for identity in updates:
            self._patches[identity] = self.generation
        if self.window.model._filter or self.window.model._sort:
            self._serial += 1
            self.requested = (self._serial, self.window.model._filter, self.window.model._sort)
            self.window.model.query_pending = True
        else:
            self.requested = None
            self.window.model.query_pending = False
        self._pump()

    def request(self, text, sorting):
        if self.closed or self.views is None:
            return False
        if self.error is not None:
            self.configure(self.views)
        self._serial += 1
        if not text and sorting is None:
            serial, generation = self._serial, self.generation
            self.requested = (serial, text, sorting)
            self.window.model.query_pending = True
            QTimer.singleShot(0, self, lambda: self._publish_blank(serial, generation))
            return True
        self.requested = (self._serial, text, sorting)
        self.window.model.query_pending = True
        self._pump()
        return True

    def _publish_blank(self, serial, generation):
        window = self.window
        if (self.closed or generation != self.generation or self.requested is None
                or self.requested[0] != serial or self._scope() != self.scope
                or window._browser_views is not self.views or window._browser_views_owner is not window.lib
                or window._shutting_down or window._state_maintenance):
            return
        if window.model._filter or window.model._sort:
            self.request(window.model._filter, window.model._sort)
            return
        self.requested = None
        window.model.query_pending = False
        seat = window._browser_seat()
        seat['anchor_current'] = bool(window.model._published_filter)
        previous = window.model._rows
        drafts = vars(window).get('_inline_drafts')
        with drafts.preserve() if drafts is not None and drafts.sessions else nullcontext():
            window.model._apply_filter(unchanged_ok=True)
            self._restore_seat(seat, previous)
        window._artists_browser.filter_matches(None)
        window._update_player_navigation()

    def _restore_seat(self, seat, previous):
        window = self.window
        pending = vars(window).get('_pending_view_restore')
        if pending is not None and window.model._pending_projection is None:
            vars(window).pop('_pending_view_restore', None)
            if pending == (window._view_key, window._selection_revision):
                window._restore_view(pending[0], prepared=True)
                return
        if window.model._rows is not previous:
            window._restore_browser_seat(seat)

    @staticmethod
    def _projections(views):
        return {('collection',): views.collection,
                **{('custom', name): projection for name, projection in views.custom.items()},
                **{('native', identity): projection for identity, projection in views.native.items()}}

    def _pump(self):
        if self.active or self.closed or self.views is None or self.owner.stopping or self.error is not None:
            return
        window = self.window
        views, generation = self.views, self.generation
        if window._browser_views is not views or window._browser_views_owner is not window.lib:
            return
        if self._scope() != self.scope or window._shutting_down or window._state_maintenance:
            self.requested = None
            window.model.query_pending = False
            return
        projections = self._projections(views)
        if self.indexed != generation:
            self.active = True
            if self._service_views is views and self.indices is not None and self._patches:
                captured = dict(self._patches)
                previous_generation = self._service_generation
                indices = self.indices
                def patch():
                    self.service.patch(previous_generation, generation, {
                        indices[identity]: dict(views.rows_by_id[identity]) for identity in captured})
                    return None
                def patched(task):
                    self.active = False
                    if isinstance(task.result, Exception):
                        if self.views is views and not self.closed:
                            self._failed(task.result)
                        return
                    self._service_generation = generation
                    self.indexed = generation
                    for identity, revision in captured.items():
                        if self._patches.get(identity) == revision:
                            del self._patches[identity]
                worker = OneShotTask(patch)
                self.owner.start(worker, patched)
                return
            tracks = window.lib.tracks_by_id

            def build():
                unique = {}
                for projection in projections.values():
                    for row in projection.rows:
                        unique.setdefault(row['id'], row.base if hasattr(row, 'base') else row)
                identities = list(unique)
                rows = [dict(row) for row in unique.values()]
                indices = {identity: index for index, identity in enumerate(identities)}
                orders = {}
                for key, projection in projections.items():
                    orders[key] = [indices[row['id']] for row in projection.rows]
                    time.sleep(0)
                self.service.replace(generation, rows, orders, tuple(key for key, _label, _hidden in COLUMNS))
                return identities, indices, SelectionSummary(tracks, views.collection.order_ids)
            def indexed(task):
                self.active = False
                if isinstance(task.result, Exception):
                    if self.views is views and not self.closed:
                        self._failed(task.result)
                    return
                self.identities, self.indices, summary = task.result
                if self.views is views and not self.closed:
                    self.selection_summary = summary
                self._service_views = views
                self._service_generation = generation
                self.indexed = generation
                for identity, revision in tuple(self._patches.items()):
                    if revision <= generation:
                        del self._patches[identity]
            worker = OneShotTask(build)
            self.owner.start(worker, indexed)
            return
        if self.requested is None:
            return
        request = self.requested
        serial, text, sorting = request
        if not text and sorting is None:
            return
        self.active = True
        identities = self.identities
        def query():
            native_sort = None if sorting is None else (
                next(index for index, column in enumerate(COLUMNS) if column[0] == sorting[0]), sorting[1])
            matches, selected = self.service.query(generation, text, native_sort)
            result = {}
            for key, offsets in selected.items():
                projection = projections[key]
                if sorting is None and len(offsets) == len(projection.rows):
                    result[key] = projection.rows, projection.seats, projection.objects
                else:
                    visible = ProjectedRows(projection, offsets, sorted_rows=sorting is not None)
                    result[key] = visible, visible.seats, visible.objects
                time.sleep(0)
            return None if len(matches) == len(identities) else {identities[index] for index in matches}, result
        def completed(task):
            self.active = False
            if (self.closed or self.generation != generation or self.views is not views
                    or self.requested is None or self.requested[0] != serial
                    or window._browser_views is not views
                    or window._browser_views_owner is not window.lib
                    or self._scope() != self.scope or window._shutting_down or window._state_maintenance):
                return
            if isinstance(task.result, Exception):
                self._failed(task.result)
                return
            if window.model._filter != text or window.model._sort != sorting:
                self.request(window.model._filter, window.model._sort)
                return
            matches, results = task.result
            self.requested = None
            for key, (rows, positions, objects) in results.items():
                projection = projections[key]
                if len(projection.filtered) >= 8:
                    projection.filtered.clear()
                    projection.filtered_positions.clear()
                    projection.filtered_objects.clear()
                projection.filtered[text, sorting] = rows
                projection.filtered_positions[text, sorting] = positions
                projection.filtered_objects[text, sorting] = objects
            window.model.query_pending = False
            seat = window._browser_seat()
            seat['anchor_current'] = bool(not text and window.model._published_filter)
            previous = window.model._rows
            window.model._sort_dirty = False
            drafts = vars(window).get('_inline_drafts')
            with drafts.preserve() if drafts is not None and drafts.sessions else nullcontext():
                window.model._apply_filter(unchanged_ok=True)
                self._restore_seat(seat, previous)
            window._artists_browser.filter_matches(None if not text else matches)
            window._update_player_navigation()
        worker = OneShotTask(query)
        self.owner.start(worker, completed)

    def _failed(self, error):
        self.error = error
        self.requested = None
        self.indexed = None
        self.window.model.query_pending = False
        LOG.error('Prepared browser query failed: %s', error)
        self.window._flash_status('Browser search needs attention — '+str(error), 15)

    def close(self):
        self.closed = True
        self.requested = None
        self.window.model.query_pending = False
        self.owner.drain()
        # The normal window helper shutdown joins this actor off the GUI.

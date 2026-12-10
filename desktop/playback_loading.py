"""Bind a prepared browser load to accepted transport and navigation ownership.

MainWindow captures browser inputs and publishes the resulting GUI state. This
controller only stages occurrences and submits transport requests; it has no
window, widget-tree, source-writer or persistence access.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .playback_navigation import Cursor, Navigation

if TYPE_CHECKING:
    from .player import PlayerBar


@dataclass(frozen=True)
class PreparedTrackLoad:
    track_id: str
    path: Path
    title: str
    bpm: str
    analysis_path: str
    autoplay: bool | None
    detected_analysis: dict | None
    cues: list[dict] | None
    selection_stamp: tuple | None


@dataclass(frozen=True)
class StartedTrackLoad:
    prepared: PreparedTrackLoad
    load_request: object
    cursor: Cursor


@dataclass(frozen=True)
class ReservedTrackLoad:
    load_request: object
    sequence: int
    previous: Cursor | None


class PlaybackLoadController:
    """One submission's transport adapter; Navigation retains shared cursors."""

    def __init__(self, player: PlayerBar, navigation: Navigation):
        self.player = player
        self.navigation = navigation

    def reserve(self, occurrence: Cursor | None = None) -> ReservedTrackLoad:
        load_request = self.player.reserve_load_request()
        previous = self.navigation.committed
        sequence = self.navigation.reserve(occurrence)
        return ReservedTrackLoad(load_request, sequence, previous)

    def load(
            self, occurrence: Cursor, *,
            prepare: Callable[[], PreparedTrackLoad],
            on_started: Callable[[StartedTrackLoad], None],
            on_navigation_changed: Callable[[], None],
            reservation: ReservedTrackLoad | None = None) -> bool:
        if reservation is None:
            load_request = self.player.reserve_load_request()
            previous = self.navigation.committed
            sequence = self.navigation.stage(occurrence)
        else:
            load_request, sequence, previous = reservation.load_request, reservation.sequence, reservation.previous
            if (not self.player.load_request_current(load_request)
                    or not self.navigation.stage_reserved(sequence, occurrence)):
                return False
        # Capture only after reserving/staging: a preparation callback can reenter
        # the GUI, and a newer accepted intent must keep its own token/sequence.
        prepared = prepare()
        if (not self.player.load_request_current(load_request)
                or self.navigation.sequence != sequence
                or self.navigation.requested is None):
            return False

        def started():
            if not self.navigation.start(sequence):
                return
            # Conversion may have rebound the requested path during the fade.
            # Publish the committed cursor, rather than the original occurrence.
            on_started(StartedTrackLoad(
                prepared, load_request, self.navigation.committed))

        def cancelled():
            if self.navigation.cancel(sequence):
                on_navigation_changed()

        self.player.play_track(
            prepared.track_id, prepared.path,
            title=prepared.title, bpm=prepared.bpm,
            analysis_path=prepared.analysis_path,
            autoplay=prepared.autoplay,
            detected_analysis=prepared.detected_analysis,
            cues=prepared.cues,
            on_started=started, on_cancelled=cancelled,
            load_request=load_request,
            force_reload=bool(
                previous and previous.order.view == occurrence.order.view
                and previous.entry.song == occurrence.entry.song
                and previous.entry.token != occurrence.entry.token))
        on_navigation_changed()
        return True

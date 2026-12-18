"""Waveform presentation, marker geometry and source-local pointer gestures.

The native child view owns production pixels; this widget retains Qt interaction
and the prepared model. PlayerBar owns transport, loading and worker lifetime.
"""
from __future__ import annotations

from array import array
from bisect import bisect_left, bisect_right
from math import ceil, exp, floor
import sys

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from soundbox.grid_presentation import prepare_grid_geometry
from soundbox.mutation_domain import FrozenList

from . import theme
from .cue_panel import _HOT_CUE_FALLBACKS, _MEMORY_CUE_COLOR

_REST = QColor(255, 255, 255, 55)    # dim — unplayed portion
_HEAD = QColor(255, 255, 255, 200)   # playhead line
_WAVE_BG = QColor("#0d0e12")
_PIXELS_PER_SECOND = 92.0
_OVERVIEW_HEIGHT = 28
_RULER_TOP = 31
_ZOOM_TOP = 49
_HEIGHT_ENCODING_U16 = "linear-u16le"
_WAVEFORM_DISPLAY_EXPONENT = 1.4
_WAVEFORM_DISPLAY_SCALE = 0.84
_WAVEFORM_VISIBILITY_SHOULDER = 1.0 / 128.0
_WAVEFORM_VISIBILITY_KNEE = 4.0 / 65535.0
# The last stop is intentionally close to Rekordbox's maximum: at the
# 140–175 BPM range common in this library, a typical detail deck shows about
# three beats across its full width. These are renderer scales, not rebuilt
# caches, so switching levels remains instant.
_ZOOM_LEVELS = (
    24.0, 32.0, 48.0, 64.0, 92.0, 128.0, 184.0, 256.0,
    384.0, 576.0, 864.0, 1152.0, 1500.0,
)
_SESSION_CUE_COLOR = QColor("#f08a19")


def _display_waveform_height(linear: float) -> float:
    """Map current linear geometry to a visible, continuous display height."""
    value = max(0.0, min(1.0, float(linear)))
    if value == 0.0:
        return 0.0
    companded = value ** _WAVEFORM_DISPLAY_EXPONENT
    visibility = 1.0 - exp(-value / _WAVEFORM_VISIBILITY_KNEE)
    return min(
        1.0,
        _WAVEFORM_DISPLAY_SCALE * (
            companded
        + _WAVEFORM_VISIBILITY_SHOULDER
        * (1.0 - companded) * visibility),
    )


def _rasterize_rgb(heights: list, colors: list, sample_rate: float,
                   pixels_per_second: float = _PIXELS_PER_SECOND) -> list:
    """Downsample PWV5 once into stable, song-anchored display columns.

    The old renderer chose a peak from a moving sample window for every screen
    pixel on every frame. At 150 source samples/sec that made the chosen color
    change as the fractional window moved, producing visible shimmer. These
    bins are anchored to absolute song time, so playback only translates them.
    """
    n = min(len(heights), len(colors))
    if not n or sample_rate <= 0 or pixels_per_second <= 0:
        return []
    count = ceil(n * pixels_per_second / sample_rate)
    columns = []
    for column in range(count):
        start = int(column * sample_rate / pixels_per_second)
        end = min(n, max(start + 1, int(
            (column + 1) * sample_rate / pixels_per_second)))
        peak = max(range(start, end), key=heights.__getitem__)
        columns.append([float(heights[peak]), list(colors[peak])])
    return columns


class WaveformBar(QWidget):
    """Zoomed scrolling waveform with rekordbox RGB detail and beat grid."""
    seeked = Signal(float)  # 0..1
    previewed = Signal(float)  # live drag timestamp; decoder still seeks once
    drag_started = Signal()
    drag_finished = Signal()
    zoom_changed = Signal(float)
    PIXELS_PER_SECOND = _PIXELS_PER_SECOND

    def __init__(self):
        super().__init__()
        self._native_rendering = False
        self._peaks: list[float] = []
        self._pos = 0.0  # 0..1
        self._position_ms = 0
        self._duration_ms = 0
        self._rgb_heights: list[float] = []
        self._rgb_colors: list[list[int]] = []
        self._rgb_rate = 150.0
        self._rgb_columns: list[tuple[float, QColor]] = []
        self._rgb_detail: list[tuple[float, QColor]] = []
        self._audio_detail = b""
        self._audio_detail_rate = 0.0
        self._audio_detail_scale = 255.0
        self._audio_detail_companded = False
        self._beats: list[list[float]] = []  # [beat-in-bar, position-ms, bpm]
        self._beat_times: list[int] = []
        self._beat_positions: list[tuple[int, int, int]] = []
        self._paint_grid_times = []
        self._paint_grid_positions = []
        self._cues: list[dict] = []
        self._memory_times: list[int] = []
        self.beat_count_mode = 0
        self._session_cue_ms: int | None = None
        self._overview_cache_width = 0
        self._overview_columns: list[tuple[float, QColor]] = []
        self._active = False  # no track loaded yet → scrubbing disabled
        self._overview_drag = False
        self._zoom_level = _ZOOM_LEVELS.index(_PIXELS_PER_SECOND)
        self._drag_origin_x = 0.0
        self._drag_last_x = 0.0
        self._drag_origin_ms: float | None = None
        self._drag_preview_ms: float | None = None
        self._drag_moved = False
        # paintEvent fills every pixel. Declaring that explicitly prevents the
        # previous translucent waveform frame from surviving in the backing
        # store and visually blending with the next one.
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        # Whole-track overview → ruler → zoomed waveform, each with its own
        # pixels so navigation never crowds the beat labels or detail view.
        self.setMinimumHeight(132)
        self.set_zoom(_PIXELS_PER_SECOND, emit=False)

    def set_native_rendering(self, active: bool):
        """Let the child Metal NSView own pixels while Qt keeps mouse input."""
        self._native_rendering = bool(active)
        self.update()

    def _repaint(self):
        """Repaint only when Qt actually owns these pixels.

        ``paintEvent`` early-returns while the Metal child view is rendering,
        so a Qt repaint composites the window and produces nothing. The
        transport calls ``set_timing`` twenty times a second, and that waste
        measured at roughly three dropped display frames per second at
        maximum zoom in the real app -- each one a doubled scroll step.
        Metal already draws the playhead, grid, cues, and zoom buttons.
        """
        if self._native_rendering:
            return
        self.update()

    def set_active(self, on: bool):
        """Arm/disarm scrubbing. Until a track is loaded there is nothing to
        seek in — clicks are ignored and the cursor stays a plain arrow."""
        self._active = on
        self.setCursor(Qt.OpenHandCursor if on else Qt.ArrowCursor)

    def set_zoom(self, pixels_per_second: float, emit: bool = True):
        """Select a stable detail scale; overview geometry never changes."""
        value = float(pixels_per_second)
        index = min(
            range(len(_ZOOM_LEVELS)),
            key=lambda i: abs(_ZOOM_LEVELS[i] - value))
        changed = index != self._zoom_level
        if changed and self.is_dragging() and not self._overview_drag:
            # Only future pointer travel uses the new scale.
            self._drag_origin_x = self._drag_last_x
            self._drag_origin_ms = self._drag_preview_ms
        self._zoom_level = index
        self.PIXELS_PER_SECOND = _ZOOM_LEVELS[index]
        self._repaint()
        if emit and changed:
            self.zoom_changed.emit(self.PIXELS_PER_SECOND)

    def _step_zoom(self, direction: int):
        index = min(
            len(_ZOOM_LEVELS) - 1,
            max(0, self._zoom_level + (1 if direction > 0 else -1)))
        self.set_zoom(_ZOOM_LEVELS[index])

    @staticmethod
    def _zoom_button_at(x: float, y: float) -> int:
        if not (_RULER_TOP <= y < _ZOOM_TOP):
            return 0
        if 0 <= x < 26:
            return -1
        if 30 <= x < 56:
            return 1
        return 0

    def is_dragging(self) -> bool:
        """True while the user owns the visual playhead with the mouse."""
        return self._drag_origin_ms is not None

    def set_peaks(self, peaks: list[float]):
        self._peaks = peaks or []
        self._repaint()

    def set_analysis(self, data: dict):
        """Install read-only PQTZ/PWV5 data for the loaded track."""
        self.set_audio_detail(data.get("_audio_detail"))
        packed_heights = data.get("_overview_heights")
        packed_rgb = data.get("_overview_rgb")
        if (isinstance(packed_heights, bytes)
                and isinstance(packed_rgb, bytes)
                and self._native_rendering):
            # Metal already owns the packed overview. Keep the Qt input/model
            # side compact instead of expanding a long set into nested lists.
            self._rgb_heights = []
            self._rgb_colors = []
        elif (isinstance(packed_heights, bytes)
              and isinstance(packed_rgb, bytes)):
            encoding = str(data.get("_height_encoding") or "")
            if encoding == _HEIGHT_ENCODING_U16:
                values = array("H")
                values.frombytes(
                    packed_heights[:len(packed_heights) // 2 * 2])
                if sys.byteorder != "little":
                    values.byteswap()
                scale = 65535.0
            else:
                values = packed_heights
                scale = 255.0
            count = min(len(values), len(packed_rgb) // 3)
            self._rgb_heights = [
                (_display_waveform_height(value / scale)
                 if encoding == _HEIGHT_ENCODING_U16
                 else value / scale)
                for value in values[:count]]
            self._rgb_colors = [
                [packed_rgb[i], packed_rgb[i + 1], packed_rgb[i + 2]]
                for i in range(0, count * 3, 3)
            ]
        else:
            self._rgb_heights = list(data.get("heights") or [])
            self._rgb_colors = list(data.get("colors") or [])
        self._rgb_rate = float(data.get("sample_rate") or 150.0)
        prepared_detail = data.get("_detail_columns")
        if prepared_detail is None:
            prepared_detail = [
                (float(height), self._rgb_color(color))
                for height, color in zip(
                    self._rgb_heights, self._rgb_colors)
            ]
            bands = data.get("_detail_bands")
            if (isinstance(bands, bytes)
                    and len(bands) >= len(prepared_detail) * 3):
                prepared_detail = [
                    (
                        max(bands[i * 3] & 0x7f,
                            bands[i * 3 + 1] & 0x7f,
                            bands[i * 3 + 2] & 0x7f) / 127,
                        color,
                    )
                    for i, (_height, color) in enumerate(prepared_detail)
                ]
            data["_detail_columns"] = prepared_detail
        self._rgb_detail = prepared_detail
        prepared_columns = data.get("_display_columns")
        if prepared_columns is None:
            columns = data.get("columns")
            if columns is None:
                columns = _rasterize_rgb(
                    self._rgb_heights, self._rgb_colors, self._rgb_rate,
                    self.PIXELS_PER_SECOND)
            prepared_columns = [
                (float(row[0]), self._rgb_color(row[1]))
                for row in columns
                if isinstance(row, (list, tuple)) and len(row) >= 2
            ]
            # Keep prepared Qt columns with this resident analysis payload;
            # repeated presentation need not rebuild them or persist Qt objects.
            data["_display_columns"] = prepared_columns
        self._rgb_columns = prepared_columns
        self._overview_cache_width = 0
        self._overview_columns = []
        self.set_cues(list(data.get("cues") or []), repaint=False)
        beats = data.get("beats") or []
        prepared_times = data.get("_beat_times")
        if prepared_times is None:
            prepared_times = (prepare_grid_geometry(beats).times
                              if type(beats) is FrozenList else sorted(
                                  int(row[1]) for row in beats
                                  if isinstance(row, (list, tuple)) and len(row) >= 2))
            data["_beat_times"] = prepared_times
        self.set_grid(beats, prepared_times=prepared_times)

    def set_grid(self, beats, *, prepared_times=None):
        """Replace only timing metadata, retaining waveform and cue geometry."""
        incoming = beats if beats is not None else []
        geometry = prepare_grid_geometry(incoming)
        self._beats = incoming if type(incoming) is FrozenList else list(incoming)
        self._beat_times = (prepared_times if prepared_times is not None else
                            geometry.times)
        self._beat_positions = geometry.positions
        self._paint_grid_times = geometry.paint_times
        self._paint_grid_positions = geometry.paint_positions
        self._repaint()

    def set_cues(self, cues: list[dict], repaint: bool = True):
        """Install cue markers without changing waveform or grid ownership."""
        prepared = []
        for cue in cues or []:
            if not isinstance(cue, dict) or cue.get("kind") not in (
                    "hot", "memory"):
                continue
            try:
                position = max(0, int(cue.get("position_ms", 0)))
                slot = int(cue.get("slot", -1))
            except (TypeError, ValueError):
                continue
            if cue.get("kind") == "hot" and not 0 <= slot < 8:
                continue
            prepared.append({**cue, "position_ms": position, "slot": slot})
        self._cues = sorted(
            prepared,
            key=lambda cue: (
                int(cue["position_ms"]),
                0 if cue["kind"] == "hot" else 1,
                int(cue["slot"]),
            ),
        )
        self._memory_times = sorted(c["position_ms"] for c in self._cues if c["kind"] == "memory")
        if repaint:
            self._repaint()

    def set_session_cue(self, position_ms: int | None):
        """Show the loaded deck's transient CUE point without persisting it."""
        self._session_cue_ms = (
            None if position_ms is None else max(0, int(position_ms)))
        self._repaint()

    def set_audio_detail(self, detail):
        """Install an additive Soundbox-owned high-resolution envelope."""
        if self._native_rendering:
            # Metal already owns the exact signed ranges. Materializing the
            # unused Qt envelope here walks every 1-ms cell on the UI thread.
            self._audio_detail = b""
            self._audio_detail_rate = 0.0
            return
        if isinstance(detail, dict):
            minimum_levels = detail.get("range_min_mips")
            maximum_levels = detail.get("range_max_mips")
            divisors = detail.get("mip_divisors")
            if (
                    detail.get("encoding")
                    == "song-anchored-extrema-i16le-v1"
                    and isinstance(minimum_levels, list)
                    and isinstance(maximum_levels, list)
                    and isinstance(divisors, list)
                    and minimum_levels and maximum_levels and divisors):
                minimum = array("h")
                maximum = array("h")
                minimum.frombytes(minimum_levels[0])
                maximum.frombytes(maximum_levels[0])
                if sys.byteorder != "little":
                    minimum.byteswap()
                    maximum.byteswap()
                count = min(len(minimum), len(maximum))
                values = array("H", (
                    min(65535, max(abs(minimum[index]), maximum[index]) * 2)
                    for index in range(count)
                ))
                rate = float(detail.get("rate") or 0)
                divisor = int(divisors[0] or 0)
                if values and rate > 0 and divisor > 0:
                    self._audio_detail = values
                    self._audio_detail_scale = 65535.0
                    self._audio_detail_companded = True
                    self._audio_detail_rate = rate / divisor
                    self._repaint()
                    return
            heights = detail.get("heights")
            rate = float(detail.get("rate") or 0)
            if isinstance(heights, bytes) and heights and rate > 0:
                encoding = str(detail.get("encoding") or "")
                if encoding == _HEIGHT_ENCODING_U16:
                    values = array("H")
                    values.frombytes(heights[:len(heights) // 2 * 2])
                    if sys.byteorder != "little":
                        values.byteswap()
                    self._audio_detail = values
                    self._audio_detail_scale = 65535.0
                    self._audio_detail_companded = True
                else:
                    self._audio_detail = heights
                    self._audio_detail_scale = 255.0
                    self._audio_detail_companded = False
                self._audio_detail_rate = rate
                self._repaint()
                return
        self._audio_detail = b""
        self._audio_detail_rate = 0.0
        self._audio_detail_scale = 255.0
        self._audio_detail_companded = False
        self._repaint()

    def set_position(self, frac: float):
        self._pos = min(1.0, max(0.0, frac))
        if self._duration_ms:
            self._position_ms = int(self._pos * self._duration_ms)
        self._repaint()

    def set_timing(self, position_ms: int | float, duration_ms: int):
        self._position_ms = max(0, position_ms)
        self._duration_ms = max(0, duration_ms)
        self._pos = (self._position_ms / self._duration_ms
                     if self._duration_ms else 0.0)
        self._repaint()

    def _snap_to_beat(self, target_ms: int) -> int:
        """Magnetize close scrubs to rekordbox's exact beat timestamp."""
        if not self._beat_times:
            return target_ms
        i = bisect_right(self._beat_times, target_ms)
        nearby = self._beat_times[max(0, i - 1):min(len(self._beat_times), i + 1)]
        if not nearby:
            return target_ms
        closest = min(nearby, key=lambda ms: abs(ms - target_ms))
        threshold_ms = round(7 / self.PIXELS_PER_SECOND * 1000)
        return closest if abs(closest - target_ms) <= threshold_ms else target_ms

    def _bounded_ms(self, target: int | float) -> float:
        return min(self._duration_ms, max(0, target))

    def _preview_to_ms(self, target: int | float):
        """Move only the display while dragging; decoding stays untouched."""
        target = self._bounded_ms(target)
        self._drag_preview_ms = target
        self.set_timing(target, self._duration_ms)
        self.previewed.emit(target)

    def reanchor_drag(self, position_ms: int | float):
        """Replace the coarse Qt mouse-down time with Metal's exact hold."""
        if self._drag_origin_ms is None:
            return
        position = self._bounded_ms(position_ms)
        self._drag_origin_ms = position
        self._drag_preview_ms = position
        self.set_timing(position, self._duration_ms)

    def cancel_drag(self):
        """Release mouse ownership without committing an obsolete seek."""
        self._drag_origin_ms = None
        self._drag_preview_ms = None
        self._drag_moved = False
        self._overview_drag = False
        self.setCursor(Qt.CursorShape.OpenHandCursor if self._active else Qt.CursorShape.ArrowCursor)

    def _seek_to_ms(self, target: int | float, snap: bool = True):
        if not self._duration_ms:
            return
        target = self._bounded_ms(target)
        if snap:
            target = self._snap_to_beat(round(target))
        self.set_timing(target, self._duration_ms)
        self.seeked.emit(target / self._duration_ms)

    def mousePressEvent(self, ev):
        if ev.button()!=Qt.LeftButton:
            ev.ignore()
            return
        point = ev.position()
        point_y = point.y() if hasattr(point, "y") else _ZOOM_TOP
        zoom_direction = self._zoom_button_at(point.x(), point_y)
        if zoom_direction:
            self._step_zoom(zoom_direction)
            ev.accept()
            return
        if not self._active or not self._duration_ms:
            return
        self._drag_origin_x = self._drag_last_x = point.x()
        self._drag_origin_ms = self._position_ms
        self._drag_preview_ms = self._position_ms
        self._drag_moved = False
        self._overview_drag = point_y < _OVERVIEW_HEIGHT
        self.setCursor(Qt.ClosedHandCursor)
        if self._overview_drag:
            # The overview remains an absolute click/drag navigation surface.
            # Its first preview therefore owns transport immediately.
            self.drag_started.emit()
            self._preview_to_ms(self._overview_time_at_x(point.x()))
        else:
            # A playing detail waveform freezes and begins its clean pause as
            # soon as the hand closes. Release always lands/resumes at the held
            # timestamp, even when the pointer never crosses the drag threshold.
            self.drag_started.emit()
        ev.accept()

    def mouseMoveEvent(self, ev):
        if (not self._active or self._drag_origin_ms is None
                or not ev.buttons() & Qt.LeftButton):
            return
        if self._overview_drag:
            self._drag_moved = True
            self._preview_to_ms(self._overview_time_at_x(ev.position().x()))
            ev.accept()
            return
        self._drag_last_x = ev.position().x()
        delta_x = self._drag_last_x - self._drag_origin_x
        if delta_x != 0:
            self._drag_moved = True
        if self._drag_moved:
            # Grab semantics: drag the waveform right to reveal earlier audio,
            # left to reveal later audio. Use a fixed origin per zoom so
            # repeated move events never compound or accelerate. This is a
            # VISUAL preview only: asking the decoder to seek on every mouse
            # event made the hand interaction stutter and queued stale seeks.
            target = (
                self._drag_origin_ms
                - delta_x / self.PIXELS_PER_SECOND * 1000.0)
            self._preview_to_ms(target)
        ev.accept()

    def mouseReleaseEvent(self, ev):
        if ev.button()!=Qt.LeftButton:
            ev.ignore()
            return
        if self._drag_origin_ms is None:
            return
        self.finish_drag(ev.position().x() if self._overview_drag else None)
        ev.accept()

    def finish_drag(self, overview_x: float | None = None):
        """Commit the last preview if focus leaves before the button comes up."""
        if not self.is_dragging():
            return
        target = (self._overview_time_at_x(overview_x)
                  if overview_x is not None else self._drag_preview_ms)
        self.cancel_drag()
        if target is not None:
            # Every completed grab lands on the exact held timestamp. A
            # playing deck resumes only after its one authoritative seek.
            self._seek_to_ms(target, snap=False)
            self.drag_finished.emit()

    def _overview_time_at_x(self, x: float) -> int:
        """Absolute song timestamp under the whole-track overview."""
        if not self._duration_ms or self.width() <= 1:
            return 0
        fraction = min(1.0, max(0.0, float(x) / self.width()))
        return round(fraction * self._duration_ms)

    def paintEvent(self, _ev):
        if self._native_rendering:
            return
        p = QPainter(self)
        # The built-in display is 120 Hz / 2× Retina. Integer coordinates made
        # 92 px/s motion advance in obvious whole-logical-pixel stair-steps.
        # Fractional coordinates resolve at physical-pixel precision; leaving
        # antialiasing off keeps the RGB waveform razor-sharp and comfortably
        # inside an 8.33 ms frame budget.
        p.setRenderHint(QPainter.Antialiasing, False)
        w, h = self.width(), self.height()
        mid = _ZOOM_TOP + (h - _ZOOM_TOP) / 2
        head_x = w // 2
        p.fillRect(self.rect(), _WAVE_BG)
        self._paint_overview(p, w)
        if self._rgb_columns:
            self._paint_rgb(p, head_x, mid)
        elif self._peaks and self._duration_ms:
            self._paint_fallback(p, head_x, mid)
        else:
            p.setPen(_REST); p.drawLine(0, int(mid), w, int(mid))
        # Grid belongs over the waveform, as on a deck. Drawing it last keeps
        # beat/downbeat markers legible now that RGB columns are fully opaque.
        self._paint_grid(p, head_x, h)
        self._paint_cues(p, head_x, h)
        self._paint_current_beat(p, head_x)
        self._paint_zoom_controls(p)

        # Fixed playhead: the waveform and beat grid move beneath it.
        p.setPen(QPen(QColor(46, 51, 61, 185), 1))
        p.drawLine(0, _OVERVIEW_HEIGHT, w, _OVERVIEW_HEIGHT)
        p.drawLine(0, _ZOOM_TOP - 1, w, _ZOOM_TOP - 1)
        if self._duration_ms:
            overview_x = self._position_ms / self._duration_ms * w
            p.setPen(QPen(QColor("#18c8ff"), 1))
            p.drawLine(QPointF(overview_x, 1),
                       QPointF(overview_x, _OVERVIEW_HEIGHT - 1))
        p.setPen(QPen(QColor("#18c8ff"), 1))
        p.drawLine(head_x, _ZOOM_TOP, head_x, h)
        p.setBrush(QColor("#18c8ff"))
        p.setPen(Qt.NoPen)
        p.drawPolygon(QPolygonF([
            QPointF(head_x - 5, _ZOOM_TOP),
            QPointF(head_x + 5, _ZOOM_TOP),
            QPointF(head_x, _ZOOM_TOP + 7),
        ]))

    def _time_at_x(self, x: int, head_x: int) -> float:
        return self._position_ms / 1000 + (x - head_x) / self.PIXELS_PER_SECOND

    @staticmethod
    def _rgb_color(raw: list[int]) -> QColor:
        """Expand PWV5's compact channel intensities into a vivid screen color."""
        r, g, b = (list(raw) + [0, 0, 0])[:3]
        rr = min(255, int(r * 18))
        gg = min(255, int(g * 36))
        bb = min(255, int(b * 36))
        brightest = max(rr, gg, bb)
        if 0 < brightest < 155:
            boost = 155 / brightest
            rr, gg, bb = (min(255, int(v * boost)) for v in (rr, gg, bb))
        return QColor(rr, gg, bb)

    def _paint_rgb(self, p: QPainter, head_x: int, mid: float):
        audio_detail = (
            self._audio_detail
            if self._audio_detail_rate > 0
            else b""
        )
        color_detail = self._rgb_detail or self._rgb_columns
        color_rate = (
            self._rgb_rate if self._rgb_detail else _PIXELS_PER_SECOND
        )
        n = len(audio_detail) if audio_detail else len(color_detail)
        if not n:
            return
        samples_per_second = (
            self._audio_detail_rate if audio_detail else color_rate
        )
        half = max(4.0, (self.height() - _ZOOM_TOP) / 2 - 7)
        for x in range(self.width()):
            seconds = self._time_at_x(x, head_x)
            position = seconds * samples_per_second
            column = floor(position)
            if not 0 <= column < n:
                continue
            footprint = max(
                1.0, samples_per_second / self.PIXELS_PER_SECOND)
            start = max(0, floor(position - footprint * 0.5))
            end = min(n, max(start + 1, ceil(
                position + footprint * 0.5)))
            if footprint <= 1.0:
                phase = position - column
                if audio_detail:
                    a_height = (
                        audio_detail[column] / self._audio_detail_scale)
                    b_height = (
                        audio_detail[min(column + 1, n - 1)]
                        / self._audio_detail_scale)
                else:
                    a_height = color_detail[column][0]
                    b_height = color_detail[min(column + 1, n - 1)][0]
                height = a_height + (b_height - a_height) * phase
            elif audio_detail:
                height = (
                    max(audio_detail[start:end]) / self._audio_detail_scale)
            else:
                height = max(
                    row[0] for row in color_detail[start:end])
            if audio_detail and self._audio_detail_companded:
                height = _display_waveform_height(height)
            color_position = seconds * color_rate
            color_column = floor(color_position)
            if not 0 <= color_column < len(color_detail):
                continue
            color_footprint = max(
                1.0, color_rate / self.PIXELS_PER_SECOND)
            color_start = max(
                0, floor(color_position - color_footprint * 0.5))
            color_end = min(
                len(color_detail),
                max(color_start + 1, ceil(
                    color_position + color_footprint * 0.5)))
            color_window = color_detail[color_start:color_end]
            energy = sum(max(0.0, row[0]) for row in color_window)
            if energy > 0:
                color = QColor(
                    round(sum(
                        row[1].red() * max(0.0, row[0])
                        for row in color_window) / energy),
                    round(sum(
                        row[1].green() * max(0.0, row[0])
                        for row in color_window) / energy),
                    round(sum(
                        row[1].blue() * max(0.0, row[0])
                        for row in color_window) / energy),
                )
            else:
                color = color_detail[color_column][1]
            if color_footprint <= 1.0 and color_column + 1 < len(color_detail):
                phase = color_position - color_column
                next_color = color_detail[color_column + 1][1]
                color = QColor(
                    round(color.red() + (
                        next_color.red() - color.red()) * phase),
                    round(color.green() + (
                        next_color.green() - color.green()) * phase),
                    round(color.blue() + (
                        next_color.blue() - color.blue()) * phase),
                )
            amp = max(1.0, height * half)
            p.setPen(color)
            p.drawLine(QPointF(x, mid - amp), QPointF(x, mid + amp))

    def _song_x(self, position_ms: int | float) -> float:
        """Continuous absolute raster coordinate for one song timestamp."""
        return float(position_ms) / 1000 * self.PIXELS_PER_SECOND

    def _song_column(self, position_ms: int) -> int:
        """Nearest absolute raster column for one song timestamp."""
        return int(self._song_x(position_ms) + 0.5)

    def _paint_fallback(self, p: QPainter, head_x: int, mid: float):
        """Scrolling amplitude-only fallback for XML/imported tracks."""
        n = len(self._peaks)
        half = max(4.0, (self.height() - _ZOOM_TOP) / 2 - 7)
        played = QColor(theme.PURPLE_LIGHT)
        for x in range(self.width()):
            sec = self._time_at_x(x, head_x)
            idx = int(sec / (self._duration_ms / 1000) * n)
            if not 0 <= idx < n:
                continue
            amp = max(1.0, self._peaks[idx] * half)
            p.setPen(played if x <= head_x else _REST)
            p.drawLine(x, int(mid - amp), x, int(mid + amp))

    def _paint_overview(self, p: QPainter, width: int):
        """Stable whole-track envelope used for absolute song navigation."""
        if width <= 0:
            return
        if self._rgb_columns:
            if self._overview_cache_width != width:
                source = self._rgb_columns
                overview = []
                for x in range(width):
                    start = x * len(source) // width
                    end = max(start + 1, (x + 1) * len(source) // width)
                    end = min(len(source), end)
                    overview.append(max(
                        source[start:end], key=lambda row: row[0]))
                self._overview_columns = overview
                self._overview_cache_width = width
            center = _OVERVIEW_HEIGHT / 2
            half = center - 3
            for x, (height, color) in enumerate(self._overview_columns):
                amp = max(1.0, height * half)
                p.setPen(color)
                p.drawLine(QPointF(x, center - amp),
                           QPointF(x, center + amp))
            return
        if not self._peaks:
            p.setPen(_REST)
            p.drawLine(0, _OVERVIEW_HEIGHT // 2,
                       width, _OVERVIEW_HEIGHT // 2)
            return
        center = _OVERVIEW_HEIGHT / 2
        half = center - 3
        for x in range(width):
            start = x * len(self._peaks) // width
            end = min(
                len(self._peaks),
                max(start + 1, (x + 1) * len(self._peaks) // width))
            amp = max(1.0, max(self._peaks[start:end]) * half)
            p.setPen(_REST)
            p.drawLine(QPointF(x, center - amp),
                       QPointF(x, center + amp))

    def _paint_grid(self, p: QPainter, head_x: int, height: int):
        if not self._beats:
            return
        center = self._song_x(self._position_ms)
        # Visible geometry is independent of the total track length. Include
        # exact boundary candidates; the existing pixel guard retains ownership
        # of half-open clipping and fractional waveform coordinates.
        scale = self.PIXELS_PER_SECOND
        # Match the native ordinary-guide width: wide views favor the waveform,
        # while close views give beat work a full-width, steady timing guide.
        focus = max(0.0, min(1.0, (scale - 64.0) / 320.0))
        focus = focus * focus * (3.0 - 2.0 * focus)
        ordinary_width = 0.9 * (1.0 + focus)
        contrast = max(0.0, min(1.0, (scale - 128.0) / 128.0))
        contrast = contrast * contrast * (3.0 - 2.0 * contrast)
        left = self._position_ms - head_x * 1000 / scale
        right = self._position_ms + (self.width() - head_x) * 1000 / scale
        hot_cue_times = {int(cue["position_ms"]) for cue in self._cues
                         if cue["kind"] == "hot"}
        start = bisect_left(self._paint_grid_times, left)
        stop = bisect_right(self._paint_grid_times, right)
        for ms, bar, beat in self._paint_grid_positions[start:stop]:
            # Use the same continuous song coordinate as the RGB raster, so
            # waveform and grid translate as one phase-locked surface.
            x = head_x + self._song_x(ms) - center
            if not 0 <= x < self.width():
                continue
            downbeat = beat == 1
            if downbeat:
                marker_color = QColor(255, 55, 88)
                line_width = 1.0 + contrast
                tick_height = 4
            else:
                marker_color = QColor(125, 132, 148)
                line_width = ordinary_width
                tick_height = 3
            if scale <= 128.0:
                tick_focus = max(0.0, min(1.0, (scale - 24.0) / 104.0))
                tick_focus = tick_focus * tick_focus * (3.0 - 2.0 * tick_focus)
                line_width = (1.1 + 0.3 * tick_focus if downbeat
                              else 0.9 + 0.25 * tick_focus)
                tick_height += 3.0 * tick_focus
            color = QColor(255, 255, 255)
            if ms in hot_cue_times and scale > 128.0:
                pass  # A coincident cue owns the stem, including edge coverage.
            elif scale <= 128.0:
                p.setPen(QPen(marker_color if downbeat else color, line_width))
                p.drawLine(QPointF(x, _ZOOM_TOP), QPointF(x, min(height, _ZOOM_TOP + tick_height)))
                p.drawLine(QPointF(x, max(_ZOOM_TOP, height - tick_height)), QPointF(x, height))
            else:
                p.setPen(QPen(QColor(5, 6, 8), line_width + contrast))
                p.drawLine(QPointF(x, _ZOOM_TOP), QPointF(x, height))
                p.setPen(QPen(color, line_width))
                p.drawLine(QPointF(x, _ZOOM_TOP), QPointF(x, height))
            if scale > 128.0:
                marker_scale = (0.55 + 0.45 * contrast if downbeat
                                else 0.5 + 0.5 * focus)
                marker_half = 4 * marker_scale
                marker_depth = 5 * marker_scale
                p.setPen(Qt.NoPen)
                p.setBrush(marker_color)
                p.drawPolygon(QPolygonF([
                    QPointF(x - marker_half, _ZOOM_TOP),
                    QPointF(x + marker_half, _ZOOM_TOP),
                    QPointF(x, _ZOOM_TOP + marker_depth),
                ]))
                p.drawPolygon(QPolygonF([
                    QPointF(x - marker_half, height),
                    QPointF(x + marker_half, height),
                    QPointF(x, height - marker_depth),
                ]))

    @staticmethod
    def _hot_cue_color(cue: dict) -> QColor:
        try:
            slot = max(0, min(7, int(cue.get("slot", 0))))
        except (TypeError, ValueError):
            slot = 0
        # Imported RGB remains part of the canonical cue record for export,
        # while the deck always uses one stable visual identity per A–H slot.
        return QColor(_HOT_CUE_FALLBACKS[slot])

    @staticmethod
    def _bounded_marker_left(anchor: float, marker_width: float,
                             total_width: int) -> float:
        return min(
            max(0.0, anchor - marker_width / 2),
            max(0.0, total_width - marker_width),
        )

    def _paint_hot_cue(self, p: QPainter, cue: dict, anchor: float,
                       top: float, marker_width: float,
                       marker_height: float, line_bottom: float, *,
                       stem_width: float = 1.0, stem_clip: QPainterPath | None = None):
        color = self._hot_cue_color(cue)
        if stem_clip is not None:
            # Bottom beat markers cover the stem's actual shape; the flag
            # keeps its existing precedence outside this saved clip.
            p.save()
            p.setClipPath(stem_clip, Qt.IntersectClip)
        p.setPen(QPen(color, stem_width))
        p.drawLine(
            QPointF(anchor, top + marker_height),
            QPointF(anchor, line_bottom))
        if stem_clip is not None:
            p.restore()
        left = self._bounded_marker_left(
            anchor, marker_width, self.width())
        box = QRectF(left, top, marker_width, marker_height)
        p.setPen(QPen(QColor("#050608"), 1))
        p.setBrush(color)
        p.drawRect(box)
        p.setPen(QColor("#050608"))
        try:
            slot = max(0, min(7, int(cue.get("slot", 0))))
        except (TypeError, ValueError):
            slot = 0
        p.drawText(box, Qt.AlignCenter, chr(ord("A") + slot))

    @staticmethod
    def _paint_memory_cue(p: QPainter, anchor: float,
                          apex_y: float, base_y: float):
        p.setPen(QPen(QColor("#050608"), 1))
        p.setBrush(_MEMORY_CUE_COLOR)
        p.drawPolygon(QPolygonF([
            QPointF(anchor, apex_y),
            QPointF(anchor - 6, base_y),
            QPointF(anchor + 6, base_y),
        ]))

    def _hot_cue_stem_clip(self, position: int, anchor: float, height: int,
                           stem_width: float, drawable_scale: float) -> QPainterPath | None:
        """Let nearby bottom marker shapes show in front of a complete stem."""
        scale = self.PIXELS_PER_SECOND
        fringe = 1.0 / max(1.0, drawable_scale)
        cue_half = stem_width * 0.5
        radius_ms = (4.0 + cue_half + fringe) * 1000.0 / scale
        first = bisect_left(self._paint_grid_times, position - radius_ms)
        last = bisect_right(self._paint_grid_times, position + radius_ms)
        bottom_markers = QPainterPath()
        bottom_markers.setFillRule(Qt.WindingFill)
        for index in range(first, last):
            millis, _bar, beat = self._paint_grid_positions[index]
            downbeat = beat == 1
            if scale <= 128.0:
                focus = max(0.0, min(1.0, (scale - 24.0) / 104.0))
                focus = focus * focus * (3.0 - 2.0 * focus)
                marker_half = (0.55 + 0.15 * focus if downbeat
                               else 0.45 + 0.125 * focus)
                marker_depth = (4.0 if downbeat else 3.0) + 3.0 * focus
            else:
                if downbeat:
                    focus = (scale - 128.0) / 128.0
                    minimum_scale = 0.55
                    scale_growth = 0.45
                else:
                    focus = (scale - 64.0) / 320.0
                    minimum_scale = 0.5
                    scale_growth = 0.5
                focus = max(0.0, min(1.0, focus))
                focus = focus * focus * (3.0 - 2.0 * focus)
                marker_scale = minimum_scale + scale_growth * focus
                marker_half = 4.0 * marker_scale
                marker_depth = 5.0 * marker_scale
            distance = abs(millis - position) * scale / 1000.0
            if distance > marker_half + cue_half + fringe:
                continue
            marker_x = anchor + (millis - position) * scale / 1000.0
            marker = QPainterPath()
            if scale <= 128.0:
                marker.moveTo(marker_x, height - marker_depth)
                marker.lineTo(marker_x, height)
                stroke = QPainterPathStroker()
                stroke.setWidth(2.0 * marker_half)
                stroke.setCapStyle(Qt.SquareCap)
                bottom_markers.addPath(stroke.createStroke(marker))
            else:
                marker.addPolygon(QPolygonF([
                    QPointF(marker_x - marker_half, height),
                    QPointF(marker_x + marker_half, height),
                    QPointF(marker_x, height - marker_depth),
                ]))
                marker.closeSubpath()
                bottom_markers.addPath(marker)
        if bottom_markers.isEmpty():
            return None
        clip = QPainterPath()
        clip.addRect(QRectF(0.0, 0.0, float(self.width()), float(height)))
        return clip.subtracted(bottom_markers)

    def _paint_cues(self, p: QPainter, head_x: int, height: int):
        """Draw hot-cue identity and memory arrows in both waveform scales."""
        if self._duration_ms <= 0:
            return
        center = self._song_x(self._position_ms)
        if self._session_cue_ms is not None:
            position = self._session_cue_ms
            overview_x = position / self._duration_ms * self.width()
            detail_x = head_x + self._song_x(position) - center
            self._paint_session_cue_arrow(
                p, overview_x, _OVERVIEW_HEIGHT - 10.0,
                _OVERVIEW_HEIGHT + 0.5)
            if -7 <= detail_x <= self.width() + 7:
                self._paint_session_cue_arrow(
                    p, detail_x, height - 10.0, height + 0.5)
        for cue in self._cues:
            position = int(cue["position_ms"])
            overview_x = position / self._duration_ms * self.width()
            detail_x = head_x + self._song_x(position) - center
            if cue["kind"] == "hot":
                self._paint_hot_cue(
                    p, cue, overview_x, 0.0, 18.0, 15.0,
                    _OVERVIEW_HEIGHT - 1.0)
                if -12 <= detail_x <= self.width() + 12:
                    focus = max(0.0, min(1.0, (self.PIXELS_PER_SECOND - 128.0) / 128.0))
                    focus = focus * focus * (3.0 - 2.0 * focus)
                    stem_width = 1.1 + 0.9 * focus
                    stem_clip = self._hot_cue_stem_clip(
                        position, detail_x, height, stem_width, p.device().devicePixelRatioF())
                    self._paint_hot_cue(
                        p, cue, detail_x, float(_ZOOM_TOP),
                        22.0, 17.0, float(height), stem_width=stem_width, stem_clip=stem_clip)
            else:
                self._paint_memory_cue(
                    p, overview_x,
                    _OVERVIEW_HEIGHT - 11.0, _OVERVIEW_HEIGHT + 0.5)
                if -7 <= detail_x <= self.width() + 7:
                    self._paint_memory_cue(
                        p, detail_x, height - 11.0, height + 0.5)

    @staticmethod
    def _paint_session_cue_arrow(
            p: QPainter, anchor: float, apex_y: float, base_y: float):
        p.setPen(QPen(QColor("#050608"), 1))
        p.setBrush(_SESSION_CUE_COLOR)
        p.drawPolygon(QPolygonF([
            QPointF(anchor, apex_y),
            QPointF(anchor - 5.5, base_y),
            QPointF(anchor + 5.5, base_y),
        ]))

    def _paint_current_beat(self, p: QPainter, head_x: int):
        """Show one uncluttered bar.beat count, anchored to the playhead."""
        if not self._beat_positions:
            return
        index = bisect_right(self._beat_times, self._position_ms) - 1
        if index < 0:
            return
        _ms, bar, beat = self._beat_positions[
            min(index, len(self._beat_positions) - 1)]
        left, right = str(bar), str(beat)
        mode = self.beat_count_mode
        if mode:
            from soundbox.beat_count import countdown
            remaining = countdown(self._beat_times, self._memory_times, self._position_ms)
            if remaining is None:
                return
            left, right = ((str(remaining), '') if mode == 2
                           else (str(remaining // 4), str(remaining % 4)))
        color = QColor("#18c8ff")
        p.setPen(color)
        p.drawText(QPointF(
            head_x - 1 - p.fontMetrics().horizontalAdvance(left),
            _RULER_TOP + 14), left)
        if not right:
            return
        p.fillRect(QRectF(
            head_x - 1, _RULER_TOP + 11, 2, 2), color)
        p.drawText(QPointF(head_x + 2, _RULER_TOP + 14), right)

    def _paint_zoom_controls(self, p: QPainter):
        """Small screen-anchored controls; only the detail view is scaled."""
        for direction, rect in (
                (-1, QRectF(0, _RULER_TOP + 1, 26, 16)),
                (1, QRectF(30, _RULER_TOP + 1, 26, 16))):
            enabled = (
                self._zoom_level > 0 if direction < 0
                else self._zoom_level < len(_ZOOM_LEVELS) - 1)
            border = QColor(82, 88, 103, 210) if enabled else QColor(55, 59, 69)
            glyph = QColor(205, 210, 220) if enabled else QColor(78, 82, 92)
            p.fillRect(rect, QColor(17, 19, 25, 235))
            p.setPen(QPen(border, 1))
            p.drawRect(rect)
            p.setPen(QPen(glyph, 1))
            center = rect.center()
            p.drawLine(
                QPointF(center.x() - 4, center.y()),
                QPointF(center.x() + 4, center.y()))
            if direction > 0:
                p.drawLine(
                    QPointF(center.x(), center.y() - 4),
                    QPointF(center.x(), center.y() + 4))



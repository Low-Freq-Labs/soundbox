"""In-app transport + read-only Rekordbox/audio waveform deck.

PlayerBar uses the native CoreAudio/Metal backend. Selected-track preparation
lives in waveform_preparation; audio_decode supplies Qt analysis decoding.
Playback reads local library files without writing Rekordbox analysis or audio.

See ``docs/PLAYER.md`` for interaction semantics, architecture, renderer
invariants and validation references.
"""

from __future__ import annotations

from bisect import bisect_right
from enum import Enum
from math import floor, inf, isfinite, nextafter
from time import perf_counter

from PySide6.QtCore import (
    QElapsedTimer, QPointF, QRectF, QSize, Qt, Signal, QTimer, QUrl,
)
from PySide6.QtGui import (
    QColor, QIcon, QPainter, QPixmap, QPolygonF,
)
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)
from soundbox.mutation_domain import FrozenList
from soundbox.grid_presentation import prepare_grid_geometry

from .choices import ComboBox as QComboBox, Menu as QMenu
from .task_owner import TaskOwner
# Retain the existing import surface for tools and integrations.
from .audio_decode import qt_detail_peaks as qt_detail_peaks
from .waveform_preparation import WaveformWorker, _apply_loaded_grid_contract
from .native_deck import (
    NativeGainControl, NativeDeckBackend, PlaybackState,
    UnavailableDeckBackend,
)

from .cue_panel import HoldButton, CuePanel, _HOT_CUE_FALLBACKS
from .waveform_view import (
    WaveformBar, _PIXELS_PER_SECOND, _ZOOM_LEVELS,
    _display_waveform_height, _rasterize_rgb,
)

_WAVEFORM_MODES = ("BLUE", "RGB", "3BAND")

__all__ = [
    'PlayerBar', 'PlayerLayoutSelector', 'SessionCueState', 'WaveformBar',
    'CuePanel', 'WaveformWorker', 'qt_detail_peaks',
    '_HOT_CUE_FALLBACKS', '_ZOOM_LEVELS', '_display_waveform_height', '_rasterize_rgb',
]


_JUMP_MODES = {
    "4 BEATS": 4,
    "8 BEATS": 8,
    "16 BEATS": 16,
    "4 BARS": 16,
    "8 BARS": 32,
    "16 BARS": 64,
    "32 BARS": 128,
}


def _cue_end_ms(bar):
    """Deck time rounds to nearest ms. A saved cue must still fit the audio."""
    duration = getattr(bar.player, 'prep_duration_seconds', None)
    if callable(duration):
        seconds = duration()
        if type(seconds) in (int, float) and 0 < seconds and isfinite(seconds):
            ms = seconds * 1000
            if round(ms) == bar._dur:
                return floor(nextafter(ms, inf))
    return bar._dur


def _track_nav_icon(direction: int) -> QIcon:
    """Crisp previous/next glyphs rendered as exact mirrored twins."""
    pixmap = QPixmap(36, 28)
    pixmap.setDevicePixelRatio(2.0)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#F5F6FA"))
    # Draw the approved previous-track shape once. Pixel-mirroring the finished
    # raster guarantees that the next-track icon cannot drift by a point or
    # acquire a differently antialiased edge.
    painter.drawPolygon(QPolygonF([
        QPointF(3.0, 7.0), QPointF(10.5, 2.5), QPointF(10.5, 11.5),
    ]))
    painter.drawRoundedRect(QRectF(12.0, 2.5, 2.0, 9.0), 0.7, 0.7)
    painter.end()
    if direction > 0:
        image = pixmap.toImage().flipped(Qt.Horizontal)
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(2.0)
    return QIcon(pixmap)


def _thread_running(w) -> bool:
    """Safe isRunning() — False even if the C++ QThread was already deleted."""
    try:
        return w is not None and w.isRunning()
    except RuntimeError:
        return False


class SessionCueState(str, Enum):
    UNSET = "unset"
    SET = "set"
    RELOCATION_PENDING = "relocation_pending"
    PREVIEWING = "previewing"
    LATCHED_PLAYBACK = "latched_playback"


class PlayerLayoutSelector(QComboBox):
    """A symmetric field with a popup bounded to the same width."""
    popup_matches_field = True
    label_alignment = Qt.AlignHCenter
    popup_text_insets = (6, 23)

    def showPopup(self):
        self.view().setMinimumWidth(0)
        super().showPopup()
        popup = self.view().window()
        popup.setFixedWidth(self.width())
        popup.move(self.mapToGlobal(QPointF(0, 0).toPoint()).x(), popup.y())


class PlayerBar(QWidget):
    """DJ-style transport deck backed exclusively by CoreAudio + Metal."""

    FADE_OUT_MS = 24
    FADE_IN_MS = 28

    playback_error = Signal(str)  # surfaced by the app's status bar
    previous_requested = Signal()  # MainWindow owns the visible track order
    next_requested = Signal()
    track_ended = Signal(str)
    now_playing_changed = Signal(str)
    playback_active_changed = Signal(bool)
    playback_time_changed = Signal(str)
    source_changed = Signal(str)
    jump_mode_changed = Signal(str)
    waveform_zoom_changed = Signal(float)
    load_diagnostic = Signal(str, float)  # phase, milliseconds since load intent
    track_ready = Signal()
    grid_ready = Signal()

    def __init__(
            self, jump_mode: str = "16 BEATS",
            waveform_zoom: float = _PIXELS_PER_SECOND,
            waveform_mode: str = "3BAND", *, embedded_cues: bool = True,
            embedded_transport: bool = True):
        super().__init__()
        self.track_analysis_dir = None  # canonical SoundBox-owned V5 records
        self._deck_volume = 0.9
        self._gain_completion = None
        self._gain_epoch = 0
        self._transport_epoch = 0
        self._load_request_token = None
        self._load_request_intent = None
        self._pause_pending = False
        self._pause_clock = QElapsedTimer()
        self._pause_floor_ms = 0
        self._deck_drag_active = False
        self._deck_drag_resume = False
        self._deck_drag_target: float | None = None
        self._track_id: str | None = None
        self._src_path: str | None = None
        self._analysis_path = ""
        self._pending_track_load = None
        self._retry_waiting_duration = False
        self._live_cues: list[dict] | None = None
        self._live_grid = None
        self.quantize_enabled = False
        self.detected_analysis = None
        self._dur = 0
        self._pos = 0
        self.playback_time_text = "0:00/0:00"
        self._time_signature = (0, 0)
        self._bpm = 0.0
        self._cue_ms = 0
        self._session_cue_state = SessionCueState.UNSET
        self._cue_preview_active = False
        self._session_cue_held = False
        self._cue_preview_latched = False
        self._cue_preview_target = 0
        self._cue_preview_control: tuple[str, int] | None = None
        self._cue_preview_token = 0
        # This is deliberately transport intent, not backend playing state.
        # Momentary cue preview runs the decoder without visually engaging
        # PLAY; Space while held promotes that preview into transport playback.
        self._transport_play_active = False
        self._ordinary_playback_requested = False
        # Sentinel: never equal to a real signature, so the first call applies.
        self._transport_button_state: tuple | None = None
        self._pending_autoplay = False
        self._pending_should_play = True
        self._pending_start_ms: int | None = None
        self._pending_position_explicit = False
        self._pending_positioned_ms: int | float | None = None
        self._waveform_ready = True
        self._waveform_error = ''
        self._beat_grid: list[int] = []
        self._analysis_generation = 0
        self._analysis_parts: dict = {}
        self._load_started = 0.0
        self._jump_mode = "16 BEATS"
        self._jump_beats = 16
        self._waveform_mode = (
            waveform_mode if waveform_mode in _WAVEFORM_MODES else "3BAND")
        # This monotonic clock keeps transport text/buttons coherent between
        # authoritative native snapshots. Metal uses the CoreAudio clock itself.
        self._transport_clock = QElapsedTimer()
        self._transport_anchor_ms = 0.0
        self._transport_running = False
        self._transport_slew_ms = 0.0
        self._wf: WaveformWorker | None = None
        # Strong refs to EVERY in-flight decode worker until it finishes — a
        # rapid track change starts a new one before the old returns, and
        # dropping the old Python ref mid-run GC's a running QThread → SIGABRT.
        self._wf_pending: list[WaveformWorker] = []
        self._waveform_tasks = TaskOwner(self)
        self._waveform_serial = 0
        self._waveform_waiting: WaveformWorker | None = None

        # Compact transport stack, modeled after a CDJ/rekordbox deck:
        # track navigation → selectable beat/bar jump → cue/play. MainWindow handles track
        # order; all within-track operations stay local to this player.
        self.previous_btn = self._button("", "TransportBtn", "Previous track")
        self.next_btn = self._button("", "TransportBtn", "Next track")
        self.previous_btn.setIcon(_track_nav_icon(-1))
        self.next_btn.setIcon(_track_nav_icon(1))
        self.previous_btn.setIconSize(QSize(20, 16))
        self.next_btn.setIconSize(QSize(20, 16))
        self.beat_back_btn = self._button("◀", "TransportBtn", "Jump backward", HoldButton)
        self.beat_forward_btn = self._button("▶", "TransportBtn", "Jump forward", HoldButton)
        self.cue_btn = self._button("Cue", "CueBtn",
                                    "Hold to preview Cue · Space latches · C", HoldButton)
        self.play_btn = self._button("▶", "DeckPlayBtn", "Play / pause")
        self.cue_btn.setProperty("active", False)
        self.play_btn.setProperty("playing", False)
        for b in (self.previous_btn, self.next_btn, self.beat_back_btn,
                  self.beat_forward_btn):
            b.setFixedSize(42, 28)
        self.cue_btn.setFixedSize(48, 48)
        self.play_btn.setFixedSize(48, 48)
        self.previous_btn.clicked.connect(
            lambda _checked=False: self.previous_requested.emit())
        self.next_btn.clicked.connect(
            lambda _checked=False: self.next_requested.emit())
        self._jump_holds = {}
        for button,direction in ((self.beat_back_btn,-1),(self.beat_forward_btn,1)):
            button.hold_started.connect(lambda b=button,d=direction: self._press_jump_button(b,d))
            button.hold_ended.connect(lambda b=button: self._release_jump_button(b))
        self.cue_btn.hold_started.connect(lambda: self._cue_press())
        self.cue_btn.hold_ended.connect(lambda: self._cue_release())
        self.play_btn.clicked.connect(self.toggle)

        self.beat_selector_btn = self._button(
            "16 BEATS", "BeatSelectorBtn", "Choose beat/bar jump length")
        self.beat_selector_btn.setFixedHeight(17)
        self._jump_menu = QMenu(self.beat_selector_btn)
        self._jump_menu.setProperty('compactChoice', True)
        self._jump_menu.setStyleSheet('QMenu::item { padding: 5px 8px; }')
        self._jump_menu.aboutToShow.connect(
            lambda: self._jump_menu.setFixedWidth(self.beat_selector_btn.width()))
        for label in _JUMP_MODES:
            action = self._jump_menu.addAction(label)
            action.triggered.connect(
                lambda _checked=False, mode=label: self.set_jump_mode(mode))
        self.beat_selector_btn.setMenu(self._jump_menu)
        self.set_jump_mode(jump_mode, emit=False)

        deck = QWidget()
        self.transport_deck = deck
        deck.setObjectName("TransportDeck")
        # The top-bar's former 14px outer inset made this group look shifted
        # right inside its visual section. Keep the divider in the same place,
        # but let the deck own that width and center the controls within it.
        deck.setFixedWidth(116)
        dl = QVBoxLayout(deck)
        dl.setContentsMargins(13, 0 if embedded_transport else 12, 14,
                              0 if embedded_transport else 3)
        dl.setSpacing(5)
        self.layout_selector = None
        if not embedded_transport:
            self.layout_selector = PlayerLayoutSelector()
            self.layout_selector.setAccessibleName('Player layout')
            self.layout_selector.setFocusPolicy(Qt.NoFocus)
            self.layout_selector.setFixedHeight(28)
            self.layout_selector.setMinimumContentsLength(8)
            self.layout_selector.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            for label, layout in (('Single', '1 Player'), ('Dual', '2 Player'),
                                  ('Simple', 'Simple'), ('Browser', 'Browser')):
                self.layout_selector.addItem(label, layout)
            self.layout_selector.setToolTip('Player layout · additional layouts are not available yet')
            for index in range(1, self.layout_selector.count()):
                self.layout_selector.model().item(index).setEnabled(False)
            dl.addWidget(self.layout_selector)
        dl.addStretch(1)
        nav = QHBoxLayout(); nav.setSpacing(5)
        nav.addWidget(self.previous_btn); nav.addWidget(self.next_btn)
        dl.addLayout(nav)
        jump = QHBoxLayout(); jump.setSpacing(5)
        jump.addWidget(self.beat_back_btn); jump.addWidget(self.beat_forward_btn)
        dl.addLayout(jump)
        dl.addWidget(self.beat_selector_btn)
        dl.addSpacing(12)
        bottom = QVBoxLayout(); bottom.setSpacing(6)
        bottom.addWidget(self.cue_btn, 0, Qt.AlignHCenter)
        bottom.addWidget(self.play_btn, 0, Qt.AlignHCenter)
        dl.addLayout(bottom)
        if embedded_transport:
            dl.addStretch(1)

        self.wave = WaveformBar()
        self.wave.setMinimumHeight(132)
        self.wave.set_zoom(waveform_zoom, emit=False)
        self.wave.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)  # eat all slack
        self.cue_panel = CuePanel()
        self.cue_panel.cue_pressed.connect(self._marker_cue_press)
        self.cue_panel.cue_released.connect(self._marker_cue_release)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 4, 4, 4)
        lay.setSpacing(0)
        if embedded_transport:
            lay.addWidget(deck, 0)
            lay.addSpacing(12)
        lay.addWidget(self.wave, 1)
        if embedded_cues:
            lay.addSpacing(10)
            lay.addWidget(self.cue_panel, 0)

        self._playback_available = True
        self._native_error = ""
        try:
            self.player = NativeDeckBackend(self.wave, self)
        except Exception as exc:  # noqa: BLE001
            self._playback_available = False
            self._native_error = (
                "Player disabled: the native CoreAudio/Metal deck could not "
                f"initialize ({exc}). Library management remains available."
            )
            self.player = UnavailableDeckBackend(self._native_error, self)
        self.audio = NativeGainControl(self.player, self)
        self.audio.setVolume(self._deck_volume)
        self.player.errorOccurred.connect(self._on_error)
        self.wave.set_native_rendering(self._playback_available)
        applied_zoom = self.player.set_zoom(self.wave.PIXELS_PER_SECOND)
        self.wave.set_zoom(applied_zoom, emit=False)
        if hasattr(self.player, "set_waveform_mode"):
            self.player.set_waveform_mode(self._waveform_mode)

        self.wave.seeked.connect(self._seek)
        self.wave.previewed.connect(self._on_wave_preview)
        self.wave.drag_started.connect(self._on_wave_drag_started)
        self.wave.drag_finished.connect(self._on_wave_drag_finished)
        self.wave.zoom_changed.connect(self._on_wave_zoom_changed)
        self.player.positionChanged.connect(self._on_backend_pos)
        self.player.durationChanged.connect(self._on_dur)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.endOfMedia.connect(self._on_end_of_media)
        self._update_transport()
        self.set_track_navigation(False, False)
        if self._native_error:
            QTimer.singleShot(
                0, self, lambda: self.playback_error.emit(self._native_error))

    # ---- public API ----
    @staticmethod
    def _button(text: str, object_name: str, tooltip: str, button_type=QPushButton):
        b = button_type(text)
        b.setObjectName(object_name)
        b.setToolTip(tooltip)
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)
        return b

    def set_beat_count_mode(self, mode):
        mode = mode if type(mode) is int and 0 <= mode <= 2 else 0
        self.wave.beat_count_mode = mode
        self.wave._repaint()
        self.player.set_beat_count_mode(mode)

    def set_waveform_mode(self, mode: str):
        normalized = str(mode).upper()
        if normalized not in _WAVEFORM_MODES:
            normalized = "3BAND"
        self._waveform_mode = normalized
        if hasattr(self.player, "set_waveform_mode"):
            self.player.set_waveform_mode(normalized)

    @staticmethod
    def _set_dynamic_property(
            button: QPushButton, name: str, value: bool):
        value = bool(value)
        if button.property(name) == value:
            return
        button.setProperty(name, value)
        style = button.style()
        style.unpolish(button)
        style.polish(button)
        button.update()

    def _sync_deck_button_states(self):
        """Keep cue gating visually separate from transport playback."""
        if not hasattr(self, "cue_btn") or not hasattr(self, "play_btn"):
            return
        # The glyph follows the same explicit transport intent as the accent
        # outline. Momentary cue preview may run the decoder, but it must continue
        # to show Play until Space promotes it into normal playback.
        self.play_btn.setText(
            "❚❚" if self._transport_play_active else "▶")
        self._set_dynamic_property(
            self.cue_btn, "active", self._session_cue_held or self._cue_preview_active)
        self._set_dynamic_property(
            self.play_btn, "playing", self._transport_play_active)
        panel=getattr(self,'cue_panel',None)
        self.cue_btn.setEnabled(bool(self._src_path) and self._playback_available
                                and not (panel and panel._pressed_controls))

    def sizeHint(self) -> QSize:
        # Prefer a 200pt view (151pt scrolling lane), keeping the existing
        # overview/ruler. Retain the smaller minimum so short windows fit.
        # Metal derives its vertical geometry from the actual allocated size.
        hint = super().sizeHint()
        hint.setHeight(max(hint.height(), 208))  # view plus layout margins
        return hint

    def current_track(self) -> str | None:
        return self._track_id

    def capture_cue_position(self) -> int | None:
        """Capture the authoritative native playhead, with source-generation guard."""
        identity = (self._track_id, self._src_path, self._analysis_generation)
        if (not self._track_id or not self._src_path or self._pending_autoplay
                or self._native_error or not self.cue_panel._loaded):
            return None
        self.player.synchronize()
        if (identity != (self._track_id, self._src_path, self._analysis_generation)
                or self._pending_autoplay or self._native_error):
            return None
        position = self.player.position()
        if type(position) is not int or not 0 <= position <= self._dur:
            return None
        return min(position, _cue_end_ms(self))

    def quantize_cue_position(self, position_ms):
        """Nearest current grid row, with earlier-beat ties and no extrapolation."""
        end = _cue_end_ms(self)
        position_ms = min(position_ms, end)
        if not self.quantize_enabled or not self._beat_grid:
            return position_ms
        index = bisect_right(self._beat_grid, position_ms)
        nearby = self._beat_grid[max(0, index - 1):index + 1]
        valid = [beat for beat in nearby if 0 <= beat <= end]
        return min(valid, key=lambda beat: (abs(beat - position_ms), beat)) if valid else position_ms

    def capture_grid_position(self) -> int | None:
        """A paused grid edit belongs to the visible cursor, not a clock refresh."""
        if (not self._track_id or not self._src_path or self._pending_autoplay
                or self._native_error or not self.cue_panel._loaded):
            return None
        if self.is_playing() or self._pause_pending:
            return self.capture_cue_position()
        position = self.wave._position_ms
        return round(position) if isfinite(position) and 0 <= position <= self._dur else None

    def refresh_live_cues(self, track_id: str, path, cues):
        """Publish a fresh DB snapshot without reloading or moving the deck."""
        if (track_id != self._track_id or str(path) != self._src_path
                or cues is None):
            return
        prepared = list(cues)
        if prepared == self._live_cues:
            return
        self._live_cues = prepared
        self._analysis_parts["cues"] = list(cues)
        self.wave.set_cues(self._live_cues)
        self.cue_panel.set_cues(self._live_cues)
        self.player.set_cues(self._live_cues)

    def refresh_live_grid(self, track_id: str, path, beats, bpm):
        """Apply verified/session grid metadata without touching transport/waves."""
        if track_id != self._track_id or str(path) != self._src_path or beats is None:
            return False
        # Prepared rows are deeply immutable; presentation only reads their cells.
        if type(beats) is FrozenList:
            rows = beats
        else:
            rows = [list(r) for r in beats]
        self._live_grid = (rows, float(bpm or 0))
        self._bpm = float(bpm or 0)
        self._analysis_parts.update(self._with_live_grid({}))
        self.wave.set_grid(rows, prepared_times=self._analysis_parts['_beat_times'])
        self._beat_grid = self.wave._beat_times
        result = self.player.set_grid(rows, self._analysis_generation)
        self._update_transport()
        return result

    def _with_live_grid(self, data):
        if self._live_grid is None:
            return data
        rows, bpm = self._live_grid
        times = (prepare_grid_geometry(rows).times if type(rows) is FrozenList
                 else sorted(int(r[1]) for r in rows))
        return {**data, 'beats': rows if type(rows) is FrozenList else list(rows), '_beat_times': times,
                '_detected_bpm': bpm}

    def clear_live_grid(self):
        if self._live_grid is not None:
            self.player.set_grid(self._live_grid[0], self._analysis_generation, pinned=False)
            self._live_grid = None
            self._analysis_parts.pop('_beat_times', None)

    def review_overview(self, track_id):
        """Sample the active deck's prepared overview for a small review scrubber."""
        if track_id != self._track_id or not self._waveform_ready:
            return ()
        raw = self._analysis_parts.get('_overview_heights')
        if not raw:
            return ()
        wide = self._analysis_parts.get('_height_encoding') == 'linear-u16le'
        values = memoryview(raw).cast('H') if wide else raw
        step = max(1, len(values) // 512)
        scale = 65535 if wide else 255
        return [(values[i] / scale) ** 0.5 for i in range(0, len(values), step)]

    def review_transport_state(self) -> dict:
        """Read-only compact transport view over the same native playback source."""
        # Transient PAUSED/refill observations retain ordinary Play intent.
        # Requested or audible playback must expose a working Pause;
        # an explicit pending pause takes precedence for a quick resume.
        return dict(track_id=self._track_id, position=self.player.position(), duration=self._dur,
                    requested=bool(self._pending_should_play if self._pending_autoplay
                                   else self._transport_play_active
                                   or (self.is_playing() and not self._pause_pending)),
                    loading=self._pending_autoplay, available=not self._native_error)

    def pause(self):
        """Pause with the ordinary gain ramp and cancel pending load/play intent."""
        self._begin_transport_intent()
        self._pending_should_play = False
        self._ordinary_playback_requested = False
        self._transport_play_active = False
        self._reset_cue_preview()
        self._pause_clean(lambda: None)
        self._sync_deck_button_states()

    def resume(self):
        """Keep a pending grid/source load authoritative when resuming review."""
        if self._pending_autoplay:
            self._pending_should_play = True
            self._transport_play_active = True
            self._try_pending_autoplay()
            self._sync_deck_button_states()
        elif self._pause_pending or not self.is_playing():
            self.toggle()

    def seek_ms(self, position: int):
        """Seek through the same clickless transport as the deck waveform."""
        if self._dur > 0:
            self._move_clean(max(0, min(self._dur, int(position))))
        elif self._retry_waiting_duration:
            # Retain an explicit target while the same source reopens. The
            # pending gate clamps it against the new authoritative duration.
            self._move_clean(max(0, int(position)))

    def set_jump_mode(self, mode: str, emit: bool = True):
        """Select the grid-aware transport jump and refresh edge availability."""
        mode = mode if mode in _JUMP_MODES else "16 BEATS"
        changed = mode != self._jump_mode
        self._jump_mode = mode
        self._jump_beats = _JUMP_MODES[mode]
        if hasattr(self, "beat_selector_btn"):
            self.beat_selector_btn.setText(mode)
            self.beat_back_btn.setToolTip(f"Jump back {mode.lower()}")
            self.beat_forward_btn.setToolTip(f"Jump forward {mode.lower()}")
        if hasattr(self, "play_btn"):
            self._update_transport()
        if emit and changed:
            self.jump_mode_changed.emit(mode)

    def set_waveform_zoom(self, pixels_per_second: float, emit: bool = True):
        previous = self.wave.PIXELS_PER_SECOND
        self.wave.set_zoom(pixels_per_second, emit=False)
        if hasattr(self.player, "set_zoom"):
            applied = self.player.set_zoom(self.wave.PIXELS_PER_SECOND)
            self.wave.set_zoom(applied, emit=False)
        if emit and self.wave.PIXELS_PER_SECOND != previous:
            self.waveform_zoom_changed.emit(
                float(self.wave.PIXELS_PER_SECOND))

    def _on_wave_zoom_changed(self, pixels_per_second: float):
        if hasattr(self.player, "set_zoom"):
            pixels_per_second = self.player.set_zoom(pixels_per_second)
            self.wave.set_zoom(pixels_per_second, emit=False)
        self.waveform_zoom_changed.emit(float(pixels_per_second))

    def is_playing(self) -> bool:
        return self.player.playbackState() == PlaybackState.PLAYING

    def grid_nudge_ms(self) -> int:
        """Coarse-to-fine source-grid steps; the closest views retain 1 ms."""
        zoom = self.wave.PIXELS_PER_SECOND
        for limit, step in ((32, 50), (64, 25), (128, 10), (256, 5),
                            (576, 3), (864, 2)):
            if zoom <= limit:
                return step
        return 1

    def _wants_ordinary_playback(self) -> bool:
        return bool(
            (self._ordinary_playback_requested
             or (self._pending_autoplay and self._pending_should_play)
             or (self._pause_pending and self._transport_play_active))
            and (not self._cue_preview_active or self._cue_preview_latched))

    def reserve_load_request(self):
        """Own an accepted load gesture before deferred source preparation."""
        token=object();self._load_request_token=token
        self._load_request_intent=(self._transport_epoch,self._wants_ordinary_playback())
        self._cancel_pending_track_load()
        return token

    def load_request_current(self,token):
        return token is not None and self._load_request_token is token

    def _cancel_pending_track_load(self):
        pending,self._pending_track_load=self._pending_track_load,None
        if pending is not None and pending['on_cancelled'] is not None:
            pending['on_cancelled']()

    def play_track(self, track_id: str, path, title: str = "", bpm=None,
                   analysis_path: str = "", autoplay: bool | None = True,
                   cues: list[dict] | None = None, detected_analysis=None, *,
                   on_started=None, on_cancelled=None, force_reload: bool = False,
                   load_request=None):
        """Load a track, optionally starting once its first grid beat is known.

        ``autoplay=False`` still waits for prepared analysis and positions the
        paused deck on the first rekordbox beat. Browser loads use ``None`` to
        retain ordinary playback intent, including previous/next navigation.
        Optional callbacks distinguish accepted loads from canceled fade waits;
        readiness/audio and later decoder errors do not roll back acceptance.
        A new occurrence of the same song can explicitly request a fresh load.
        """
        if load_request is None:load_request=self.reserve_load_request()
        if not self.load_request_current(load_request):
            if on_cancelled is not None:on_cancelled()
            return
        path = str(path)
        changed = (force_reload or track_id != self._track_id or path != self._src_path
                   or analysis_path != self._analysis_path)
        if autoplay is None:
            # Resolve before the old source's fade clears its playback request.
            # A polled PAUSED snapshot during refill is not a user pause; a
            # momentary CUE preview is not ordinary playback either.
            epoch,wants_play=self._load_request_intent
            # An obsolete source fade may finish during USB preparation.
            # Keep its requested play state until a newer transport command.
            autoplay = (wants_play if epoch==self._transport_epoch else self._wants_ordinary_playback())
        self._begin_transport_intent()
        if changed:
            self._ordinary_playback_requested = False
        if changed and (self.is_playing() or self._pause_pending):
            # A held cue belongs to the outgoing song. Its release during
            # this fade must not cancel the accepted replacement load.
            if self._cue_preview_active or self._cue_preview_latched:
                self._reset_cue_preview()
                self._sync_deck_button_states()
            # Preserve the newest replacement intent across repeated browser
            # loads while the old source is still fading out.
            self._transport_play_active = autoplay
            # Never tear a live decoder/source out from under an audible
            # buffer. Fade to silence, phase-lock the stopped transport, then
            # perform the source change and its normal clickless fade-in.
            request = dict(track_id=track_id, path=path, on_cancelled=on_cancelled)
            self._pending_track_load = request

            def start():
                if self._pending_track_load is not request:
                    return
                # The continuation owns this load now. Clear its cancellation
                # hook before recursive admission advances the transport epoch.
                self._pending_track_load = None
                self.play_track(track_id, request['path'], title=title, bpm=bpm,
                    analysis_path=analysis_path, autoplay=autoplay, cues=cues,
                    detected_analysis=detected_analysis, on_started=on_started,
                    on_cancelled=on_cancelled, force_reload=force_reload,load_request=load_request)

            self._pause_clean(start)
            return
        self.detected_analysis = detected_analysis
        self._live_cues = list(cues) if cues is not None else None
        if changed:
            self._load_started = perf_counter()
            self._retry_waiting_duration = False
            self._analysis_generation += 1
            generation = self._analysis_generation
            self._track_id = track_id
            self._src_path = path
            self.source_changed.emit(path)
            self._analysis_path = analysis_path or ""
            self._pos = 0
            self._dur = 0
            self._emit_playback_time(0)
            self._cue_ms = 0
            self._session_cue_state = SessionCueState.UNSET
            self._analysis_parts = {}
            self._live_grid = None
            if hasattr(self.player, "begin_track"):
                self.player.begin_track(generation)
            self._set_session_cue(None)
            self._transport_play_active = False
            self._clear_cue_buttons()
            self.cue_panel._pressed_controls.clear()
            self._reset_cue_preview()
            self._pending_autoplay = True
            self._pending_should_play = autoplay
            self._pending_start_ms = None
            self._pending_position_explicit = False
            self._pending_positioned_ms = None
            self._waveform_ready = False
            self._waveform_error = ''
            self._beat_grid = []
            self.cue_panel.set_cues([])
            self._anchor_transport(0, False)
            self.player.setSource(QUrl.fromLocalFile(path))
            self._mark_load_phase("click-to-source")
            self.wave.set_analysis({})
            if (hasattr(self.player, "set_analysis")
                    and not hasattr(self.player, "begin_track")):
                self.player.set_analysis({})
            self.wave.set_peaks([])
            self.wave.set_timing(0, 0)
            self._start_waveform(path, self._analysis_path)
        if self._live_cues is not None:
            self.wave.set_cues(self._live_cues)
            self.cue_panel.set_cues(self._live_cues)
            if hasattr(self.player, "set_cues"):
                self.player.set_cues(self._live_cues)
        try:
            self._bpm = float(bpm or 0)
        except (TypeError, ValueError):
            self._bpm = 0.0
        self.now_playing_changed.emit(title)
        self.wave.set_active(True)  # a track is loaded — scrubbing is now live
        self._update_transport()
        if on_started is not None:
            epoch = self._transport_epoch
            on_started()
            if epoch != self._transport_epoch:
                return
        if not changed and autoplay:
            self._transport_play_active = True
            self._sync_deck_button_states()
            self._play_clean()
        elif not self._analysis_path:
            # Imported/non-rekordbox tracks have no grid to wait for.
            self._pending_start_ms = 0
            self._try_pending_autoplay()

    def rebind_pending_path(self, track_id: str, old_path: str, new_path: str) -> bool:
        """Retarget only an owned fade wait after a durable source conversion.

        The conversion controller verifies the exact library/source identity;
        this boundary does not admit a new load or change its transport intent.
        """
        pending = self._pending_track_load
        if (pending is None or pending['track_id'] != track_id
                or pending['path'] != str(old_path) or not new_path):
            return False
        pending['path'] = str(new_path)
        return True

    def set_track_navigation(self, can_previous: bool, can_next: bool):
        """MainWindow tells us whether adjacent tracks exist in the active view."""
        loaded = self._track_id is not None
        self.previous_btn.setEnabled(loaded and can_previous)
        self.next_btn.setEnabled(loaded and can_next)

    def _on_error(self, _err, err_string: str):
        self._begin_transport_intent()
        self._ordinary_playback_requested = False
        self._pending_autoplay = False
        # Cancel automatic start, but retain its exact positioning for an
        # explicit retry while the valid waveform may still be preparing.
        self._gain_completion = None
        self._pause_pending = False
        self._pause_clock.invalidate()
        self._transport_play_active = False
        self.player.pause()
        self._reset_cue_preview()
        self.playback_error.emit(err_string or "Playback error")

    def _animate_gain(self, end: float, duration_ms: int, completion=None):
        self._gain_epoch = self._transport_epoch
        self._gain_completion = completion
        ramp = getattr(self.player, "ramp_gain", None)
        if ramp is None:  # narrow protocol accommodation for hermetic test fakes
            self.audio.setVolume(end)
            self._on_gain_finished()
        else:
            ramp(end, duration_ms, self._on_gain_finished)

    def _on_gain_finished(self):
        completion = self._gain_completion
        self._gain_completion = None
        if (completion is not None
                and self._gain_epoch == self._transport_epoch):
            completion()

    def _begin_transport_intent(self) -> int:
        """Invalidate every completion created by an older user command."""
        self._transport_epoch += 1
        self._cancel_pending_track_load()
        if self._deck_drag_active or self._deck_drag_target is not None:
            self._deck_drag_active = False
            self._deck_drag_resume = False
            self._deck_drag_target = None
            self.wave.cancel_drag()
            # Grabbing a playing waveform muted/paused it synchronously. A
            # newer command now owns the clock and must also release its visual
            # hold; the obsolete mouse-up cannot restore the old preview.
            self.audio.setVolume(self._deck_volume)
            self._on_pos(self.player.position())
        return self._transport_epoch

    def _mark_load_phase(self, phase: str):
        if self._load_started:
            self.load_diagnostic.emit(
                phase, (perf_counter() - self._load_started) * 1000.0)

    def _play_clean(self, *, fade_ms=None):
        """Start/resume with a short click-prevention gain envelope."""
        if not self._src_path or not self._playback_available:
            return
        if self._pending_autoplay:
            self._pending_should_play = self._transport_play_active
        if not self._waveform_ready:
            # Decoding may prepare in parallel, but an audible start belongs
            # to the complete waveform. Preserve the newest transport/cue
            # request until that same generation's surface is accepted.
            self._pending_should_play = self._transport_play_active
            if not self._pending_autoplay:
                self._pending_autoplay = True
                if self._pending_start_ms is None and self._pending_positioned_ms is not None:
                    self._pending_start_ms = self._pos
            if self._waveform_error:
                self._waveform_error = ''
                self._pending_autoplay = True
                self._pending_start_ms = self._pos if self._pending_position_explicit else None
                self._start_waveform(self._src_path, self._analysis_path)
        if getattr(self.player, 'source_retry_needed', False):
            # Reopen only the failed decoder. Its new duration must arrive
            # before a nonzero seek/play; the resident waveform stays intact.
            if not self._pending_autoplay:
                self._pending_autoplay = True
                self._pending_start_ms = self._pos
                self._pending_position_explicit = True
            self._pending_should_play = self._transport_play_active
            self._pending_positioned_ms = None
            self._retry_waiting_duration = True
            self._paint_position(self._pos, update_transport=False)
            self.player.retry_source()
            return
        if self._retry_waiting_duration or not self._waveform_ready:
            return
        # Native PAUSED snapshots during seek/refill or wake describe the
        # engine, not a cancellation of the user's ordinary playback request.
        self._ordinary_playback_requested = (
            self._transport_play_active
            and (not self._cue_preview_active or self._cue_preview_latched))
        self._gain_completion = None
        self._pause_pending = False
        self._pause_clock.invalidate()
        if not self.is_playing():
            self.audio.setVolume(0.0)
            self.player.play()
        self._animate_gain(self._deck_volume, self.FADE_IN_MS if fade_ms is None else fade_ms)

    def _pause_clean(self, after=None, *, fade_ms=None, pin_position=True):
        """Fade out, pause, and pin backend + visual clocks to one position."""
        self._ordinary_playback_requested = False
        if self._pause_pending:
            # An explicit pause can supersede a cue's pending seek/start.
            # Retire that completion even when the new command has no `after`.
            finish = lambda: self._complete_pause(after, pin_position=pin_position)
            if fade_ms is not None:
                self._animate_gain(0.0, fade_ms, finish)
            else:
                self._gain_epoch = self._transport_epoch
                self._gain_completion = finish
            return
        if not self.is_playing():
            # Native Play can be requested before its first PLAYING poll.
            # Always cancel that request, even when no audible fade is needed.
            self._gain_completion = None
            self.player.pause()
            self.audio.setVolume(self._deck_volume)
            if after is not None:
                after()
            return
        self._pause_pending = True
        self._pause_floor_ms = max(
            self._pos, self._transport_position(), self.player.position())
        self._pause_clock.restart()
        self._animate_gain(
            0.0, self.FADE_OUT_MS if fade_ms is None else fade_ms,
            lambda: self._complete_pause(after, pin_position=pin_position))

    def _complete_pause(self, after=None, *, pin_position=True):
        if not pin_position:
            # A cue immediately seeks to its own exact target. Capturing and
            # seeking the fade endpoint first only flushes the decoder twice.
            self.player.pause()
            self.audio.setVolume(self._deck_volume)
            self._pause_pending = False
            self._pause_clock.invalidate()
            if after is not None:
                after()
            return
        # Capture Metal's exact newest committed/scheduled frame at the END of
        # the fade. The ordinary Python/backend positions are millisecond
        # snapshots and can trail the drawable by one refresh; seeking back to
        # either made pause settle a few pixels to the right and then snap
        # left. Native pause now shares the exact-frame hold used by waveform
        # grabbing. Non-native backends retain the interpolated fallback.
        exact_hold = None
        if hasattr(self.player, "begin_visual_hold"):
            exact_hold = float(self.player.begin_visual_hold())
        elapsed = (self._pause_clock.nsecsElapsed() / 1_000_000
                   if self._pause_clock.isValid() else 0.0)
        rate = max(0.0, float(self.player.playbackRate()))
        fade_end = round(self._pause_floor_ms + elapsed * rate)
        target = exact_hold if exact_hold is not None else max(
                fade_end,
                self._transport_position() if self._transport_running else 0,
                self.player.position(),
            )
        if self._dur:
            target = min(target, self._dur)
        if exact_hold is not None:
            # pause() emits PAUSED synchronously. Prevent _on_state from
            # painting an estimate and releasing the hold before its seek.
            self._anchor_transport(target, False)
        self.player.pause()
        self.player.setPosition(target)
        self.audio.setVolume(self._deck_volume)  # silent while paused; ready for cue
        self._pause_pending = False
        self._pause_clock.invalidate()
        self._on_pos(target)
        if (after is None
                and not self._cue_preview_active
                and not self._cue_preview_latched
                and not self._deck_drag_active):
            self._arm_session_cue_relocation()
        if after is not None:
            after()

    def toggle(self):
        held_playback = self._deck_drag_active and self._deck_drag_resume
        self._begin_transport_intent()
        if held_playback:
            # The grab paused the decoder, but PLAY still represents the
            # original ordinary playback intent. Space now explicitly pauses
            # that intent instead of starting audio underneath the hand.
            self._ordinary_playback_requested = False
            self._transport_play_active = False
            self._pause_clean()
            self._sync_deck_button_states()
            return
        if self._cue_preview_active and not self._cue_preview_latched:
            # Pressing play/Space while a cue is held converts the momentary
            # preview into normal playback. Releasing the cue will no longer
            # stop or return it.
            self._cue_preview_latched = True
            self._session_cue_state = SessionCueState.LATCHED_PLAYBACK
            self._transport_play_active = True
            self._ordinary_playback_requested = True
            if not self.is_playing() and not self._pause_pending:
                self._play_clean()
            self._sync_deck_button_states()
            return
        if self._cue_preview_latched:
            # The next play/Space press ends latched playback at its current
            # position; it deliberately does not jump back to the cue.
            self._ordinary_playback_requested = False
            self._cue_preview_active = False
            self._cue_preview_latched = False
            self._session_cue_state = (
                SessionCueState.SET if self._src_path
                else SessionCueState.UNSET)
            self._cue_preview_control = None
            self._cue_preview_token += 1
            self._transport_play_active = False
            if self._pending_autoplay:
                self._pending_should_play = False
            self._pause_clean()
            self._sync_deck_button_states()
            return
        if self._pending_autoplay:
            self._pending_should_play = not self._pending_should_play
            self._transport_play_active = self._pending_should_play
            self._try_pending_autoplay()
            self._sync_deck_button_states()
            return
        if self._pause_pending:
            self._transport_play_active = True
            self._play_clean()  # a quick second press cancels the pending pause
        elif self._wants_ordinary_playback() or self.is_playing():
            self._transport_play_active = False
            self._pause_clean()
        elif self._src_path:
            self._transport_play_active = True
            self._play_clean()
        self._sync_deck_button_states()

    def _cue_press(self):
        """Gate playback from the session cue until release or a Space latch.

        Cue state is session-only. Nothing is written to rekordbox or audio.
        """
        if not self._src_path or self.cue_panel._pressed_controls:
            return
        self._session_cue_held = True
        self._sync_deck_button_states()
        self._begin_transport_intent()
        if (not self.is_playing() and not self._pause_pending
                and self._session_cue_state
                == SessionCueState.RELOCATION_PENDING):
            if self._pending_autoplay:
                self._pending_should_play = False
                self._transport_play_active = False
            target = self.quantize_cue_position(self._pos)
            if target != self._pos:
                self._set_position(target)
            self._set_session_cue(target)
            return
        self._start_cue_preview(self._cue_ms, ("session", -1))

    def _cue_release(self):
        """Release the physical CUE control without disturbing another cue."""
        self._session_cue_held = False
        self._release_cue_preview(("session", -1))
        self._sync_deck_button_states()

    def _clear_cue_buttons(self):
        self.cue_btn.clear_holds()
        for button in self.cue_panel.hot_slots + self.cue_panel.memory_slots:
            button.clear_holds()

    def release_input_holds(self):
        """Retire pointer holds on application departure, preserving latched Play."""
        self.wave.finish_drag()
        self._clear_cue_buttons()
        self._cue_release()
        panel = self.cue_panel
        for kind, slot in tuple(panel._pressed_controls):
            panel._release(kind, slot)
        for button in tuple(self._jump_holds):
            button.clear_holds()
            self._release_jump_button(button)

    def _marker_cue_press(self, kind: str, slot: int, target: int):
        """Hot cues preserve ordinary playback; paused cues retain hold-preview."""
        keep_playing = kind == 'hot' and self._wants_ordinary_playback()
        self._begin_transport_intent()
        if keep_playing:
            self._start_cue_preview(target, (kind, slot), keep_playing=True)
        else:
            self._start_cue_preview(target, (kind, slot))
        self._sync_deck_button_states()

    def _marker_cue_release(self, kind: str, slot: int):
        self._release_cue_preview((kind, slot))
        self._sync_deck_button_states()

    def _start_cue_preview(
            self, target: int, control: tuple[str, int], *, keep_playing: bool = False):
        if not self._src_path:
            return
        target = max(0, min(int(target), self._dur) if self._dur else int(target))
        if control[0] == 'memory':
            self._set_session_cue(target)
        self._cue_preview_token += 1
        token = self._cue_preview_token
        self._cue_preview_active = True
        self._cue_preview_latched = keep_playing
        if control == ("session", -1):
            self._session_cue_state = SessionCueState.PREVIEWING
        self._transport_play_active = keep_playing
        self._cue_preview_target = target
        self._cue_preview_control = control

        def begin():
            # A very quick release or another cue press can arrive during the
            # cue fade. Never let that stale completion start playback.
            if (token != self._cue_preview_token
                    or not (self._cue_preview_active
                            or self._cue_preview_latched)
                    or self._cue_preview_control != control):
                return
            self._set_position(target)
            self._play_clean(fade_ms=3)

        if self.is_playing() or self._pause_pending:
            self._pause_clean(begin, fade_ms=3, pin_position=False)
        else:
            begin()
        self._update_transport()

    def _release_cue_preview(self, control: tuple[str, int]):
        if (not self._cue_preview_active
                or self._cue_preview_control != control):
            return
        target = self._cue_preview_target
        self._cue_preview_active = False
        self._sync_deck_button_states()
        if self._cue_preview_latched:
            # Keep the pending start token/control valid if Space was pressed
            # during the clickless seek fade and the button was released before
            # playback actually began.
            return
        self._begin_transport_intent()
        if control == ("session", -1):
            self._session_cue_state = SessionCueState.SET
        self._cue_preview_control = None
        self._cue_preview_token += 1

        def finish():
            self._set_position(target)

        if self.is_playing() or self._pause_pending:
            self._pause_clean(finish, fade_ms=3, pin_position=False)
        else:
            # A sub-poll tap can release before the native PLAYING edge reaches
            # Python. Cancel its pending decoder start too, or the refill would
            # resume after the physical control has already been released.
            self.player.pause()
            self.audio.setVolume(self._deck_volume)
            finish()

    def _reset_cue_preview(self):
        self._session_cue_held = False
        self._cue_preview_active = False
        self._cue_preview_latched = False
        self._cue_preview_target = 0
        self._cue_preview_control = None
        self._cue_preview_token += 1
        if self._src_path and self._session_cue_state in {
                SessionCueState.PREVIEWING,
                SessionCueState.LATCHED_PLAYBACK,
        }:
            self._session_cue_state = SessionCueState.SET
        self._sync_deck_button_states()

    def cue(self):
        """Compatibility entry point for a programmatic cue press."""
        self._cue_press()

    def stop(self):
        self._load_request_token = None
        self._load_request_intent = None
        self._ordinary_playback_requested = False
        self._begin_transport_intent()
        self._gain_completion = None
        self._pause_pending = False
        self._pause_clock.invalidate()
        self._transport_play_active = False
        self._retry_waiting_duration = False
        pending_position = self._pending_autoplay or not self._waveform_ready
        if pending_position:
            self._pending_should_play = False
            self._pending_start_ms = 0
            self._pending_position_explicit = True
            self._pending_positioned_ms = 0
        self._reset_cue_preview()
        self.audio.setVolume(self._deck_volume)
        self.player.stop()
        self._on_pos(0)

    def resynchronize_transport(self):
        """Rejoin controls to the authoritative native state on activation."""
        if hasattr(self.player, "synchronize"):
            self.player.synchronize()
        backend_position = self.player.position()
        backend_playing = self.is_playing()
        if not self._pause_pending:
            self._anchor_transport(backend_position, backend_playing)
            self._paint_position(backend_position, update_transport=False)
        if (not self._cue_preview_active
                and not self._cue_preview_latched
                and not self._pause_pending):
            self._transport_play_active = backend_playing or self._wants_ordinary_playback()
        self._update_transport()

    # ---- internals ----
    def _beat_delta_ms(self) -> int:
        """Milliseconds in the selected beat/bar jump at headline BPM."""
        return (round(self._jump_beats * 60_000 / self._bpm)
                if self._bpm > 0 else 0)

    def _beat_jump_target(self, direction: int) -> int | None:
        if not self._dur or (self._pos<=0 if direction<0 else self._pos>=self._dur):
            return None
        if self._beat_grid:
            # Preserve the playhead's offset within its current beat while using
            # rekordbox's exact timestamps. This remains correct across a
            # variable-tempo grid instead of assuming one headline BPM.
            anchor = bisect_right(self._beat_grid, self._pos) - 1
            target_idx = anchor + (
                -self._jump_beats if direction < 0 else self._jump_beats)
            if target_idx >= len(self._beat_grid):
                return self._dur
            # Audio can start before the first saved grid row (or a cue can be
            # one millisecond before it). Count that lead-in on the first beat
            # interval rather than clamping it to beat zero with a negative
            # offset, which makes the inverse jump count one beat too few.
            if anchor < 0 or target_idx < 0:
                if len(self._beat_grid) < 2:
                    return 0 if direction<0 else self._dur
                step = self._beat_grid[1] - self._beat_grid[0]
                if step <= 0:
                    return None
                if anchor < 0:
                    anchor = floor((self._pos - self._beat_grid[0]) / step)
                    target_idx = anchor + (
                        -self._jump_beats if direction < 0 else self._jump_beats)
                    if target_idx >= len(self._beat_grid):
                        return self._dur
                at = lambda index: (self._beat_grid[index] if index >= 0
                                    else self._beat_grid[0] + index * step)
                target = at(target_idx) + self._pos - at(anchor)
            else:
                target = self._beat_grid[target_idx] + self._pos - self._beat_grid[anchor]
            return max(0,min(self._dur,target))
        delta = self._beat_delta_ms()
        target = self._pos + (-delta if direction < 0 else delta)
        if not delta:
            return None
        return max(0,min(self._dur,target))

    def begin_beat_jump(self,direction):
        """Immediate step, then repeat until release, focus loss or track change."""
        timer=QTimer(self);timer.setSingleShot(True)
        load_request = self._load_request_token
        identity=(self._src_path,self.current_track(),self._analysis_generation)
        def release():
            timer.stop();timer.deleteLater()
        def repeat():
            if (self._load_request_token is not load_request
                    or (self._src_path,self.current_track(),self._analysis_generation)!=identity
                    or not self.window().isActiveWindow()
                    or QApplication.activeModalWidget() is not None
                    or QApplication.activePopupWidget() is not None
                    or self._beat_jump_target(direction) is None):
                timer.stop();return
            self._beat_jump(direction);timer.start(100)
        timer.timeout.connect(repeat)
        self._beat_jump(direction)
        if self._beat_jump_target(direction) is not None:timer.start(300)
        return release

    def _press_jump_button(self,button,direction):
        self._release_jump_button(button)
        self._jump_holds[button]=self.begin_beat_jump(direction)

    def _release_jump_button(self,button):
        release=self._jump_holds.pop(button,None)
        if release:release()

    def _beat_jump(self, direction: int):
        target = self._beat_jump_target(direction)
        if target is None:
            return
        self._move_clean(target)

    def _update_transport(self):
        # The transport position path calls this twenty times a second, but
        # every output here is discrete state that changes far more rarely.
        # Re-applying it anyway cost eight display frames per second at
        # maximum zoom in the real app -- each one a doubled scroll step that
        # reads as a shake. Nothing here may run unless something changed.
        loaded = bool(self._src_path) and self._playback_available
        state = (
            loaded,
            loaded and self._beat_jump_target(-1) is not None,
            loaded and self._beat_jump_target(1) is not None,
        )
        if state != self._transport_button_state:
            self._transport_button_state = state
            self.play_btn.setEnabled(loaded)
            self.cue_btn.setEnabled(loaded)
            if hasattr(self, "cue_panel"):
                self.cue_panel.set_loaded(loaded)
            self.beat_back_btn.setEnabled(state[1])
            self.beat_forward_btn.setEnabled(state[2])
        # Cue/play glyph state carries its own change guards and must never be
        # gated behind the signature above: a cue press changes it without
        # changing anything else here.
        self._sync_deck_button_states()

    def _seek(self, frac: float):
        if self._dur > 0:
            target = frac * self._dur
            if self._deck_drag_active:
                self._deck_drag_target = target
            else:
                self._move_clean(target)

    def _set_position(self, target: int | float):
        if self._pending_autoplay or not self._waveform_ready:
            self._pending_start_ms = target
            self._pending_position_explicit = True
            self._pending_positioned_ms = target
        self.player.setPosition(target)
        self._on_pos(target)

    def _take_move_intent(self):
        """A seek supersedes an audition, preserving only ordinary playback."""
        audition = self._cue_preview_active and not self._cue_preview_latched
        resume = self._wants_ordinary_playback() or (
            not audition and self.is_playing() and not self._pause_pending)
        self._begin_transport_intent()
        if self._cue_preview_active or self._cue_preview_latched:
            self._reset_cue_preview()
            self._sync_deck_button_states()
        # An audition may have requested Play but still be awaiting refill.
        # Its pending decoder start needs an explicit pause before moving.
        return resume, audition or self.is_playing() or self._pause_pending

    def _move_clean(self, target: int | float):
        """Move once at silence, resuming only if the deck was playing."""
        resume, needs_pause = self._take_move_intent()
        if needs_pause:
            def finish():
                self._set_position(target)
                if resume:
                    self._play_clean()
                else:
                    self._arm_session_cue_relocation()
            self._pause_clean(finish)
        else:
            self._set_position(target)
            self._arm_session_cue_relocation()

    def _arm_session_cue_relocation(self):
        """Make exactly the next paused deck-CUE press set, not preview."""
        if (self._src_path and not self.is_playing()
                and not self._pause_pending):
            self._session_cue_state = SessionCueState.RELOCATION_PENDING

    def _on_wave_drag_started(self):
        if self._deck_drag_active:
            return
        self._deck_drag_resume, needs_pause = self._take_move_intent()
        self._deck_drag_active = True
        self._deck_drag_target = None
        # Freeze Metal under the hand at its own continuous render clock, then
        # make that exact frame the waveform's relative-drag origin. The older
        # Python poll can lag between frames and caused a small click-side jerk.
        if hasattr(self.player, "begin_visual_hold"):
            exact = float(self.player.begin_visual_hold())
            self._pos = max(0, min(exact, self._dur) if self._dur else exact)
            self.wave.reanchor_drag(self._pos)
        elif hasattr(self.player, "set_visual_position"):
            self.player.set_visual_position(self._pos, True)
        if needs_pause:
            # A hand taking the moving waveform owns transport immediately.
            # The ordinary pause envelope intentionally advances to its fade
            # endpoint; using it here lets audio keep travelling after Metal
            # has frozen. Cancel any older ramp, hard-mute, and stop the native
            # clock synchronously at mouse-down. Release still performs the
            # sole decoder seek and uses the normal click-free fade-in.
            self._gain_completion = None
            self._pause_pending = False
            self._pause_clock.invalidate()
            self.audio.setVolume(0.0)
            self.player.pause()
        self._anchor_transport(self._pos, False)

    def _on_wave_preview(self, target: float):
        if (self._deck_drag_active
                and hasattr(self.player, "set_visual_position")):
            self.player.set_visual_position(target, True)
            self._emit_playback_time(target)

    def _after_drag_paused(self):
        if not self._deck_drag_active and self._deck_drag_target is not None:
            self._finish_wave_drag()

    def _on_wave_drag_finished(self):
        self._deck_drag_active = False
        if not self._pause_pending:
            self._finish_wave_drag()

    def _finish_wave_drag(self):
        target = self._deck_drag_target
        resume = self._deck_drag_resume
        self._deck_drag_target = None
        self._deck_drag_resume = False
        if target is None:
            return
        self._set_position(target)
        if resume:
            self._transport_play_active = True
            self._play_clean()
            self._sync_deck_button_states()
        else:
            self.audio.setVolume(self._deck_volume)
            self._arm_session_cue_relocation()

    def _on_pos(self, ms: int):
        """Apply an authoritative seek/position immediately."""
        self._anchor_transport(ms, self.is_playing())
        self._paint_position(ms)

    def _paint_position(self, ms: int, update_transport: bool = True):
        self._pos = max(0, ms)
        # While the mouse owns the waveform, backend/timer updates continue to
        # keep the transport clock honest but cannot fight the drag preview.
        visual_owned = (
            self.wave.is_dragging() or self._deck_drag_target is not None)
        if not visual_owned:
            self.wave.set_timing(ms, self._dur)
            self._emit_playback_time(ms)
        if not visual_owned and hasattr(self.player, "set_visual_position"):
            self.player.set_visual_position(ms, self._retry_waiting_duration)
        if update_transport:
            self._update_transport()

    def _emit_playback_time(self, position_ms: int | float | None = None):
        """Reuse transport updates; publish only when a displayed second changes."""
        total = max(0, int(self._dur)) // 1000
        position = max(0, self._pos if position_ms is None else position_ms)
        if self._dur > 0:
            position = min(position, self._dur)
        signature = (int(position) // 1000, total)
        if signature == self._time_signature:
            return
        self._time_signature = signature
        hours = max(signature) >= 3600

        def clock(seconds):
            if hours:
                return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
            return f"{seconds // 60}:{seconds % 60:02d}"

        self.playback_time_text = f"{clock(signature[0])}/{clock(total)}"
        self.playback_time_changed.emit(self.playback_time_text)

    def _anchor_transport(self, ms: int | float, running: bool):
        self._transport_anchor_ms = float(max(0, ms))
        self._transport_running = running
        self._transport_slew_ms = 0.0
        if running:
            self._transport_clock.restart()
        else:
            self._transport_clock.invalidate()

    def _transport_position(self) -> int:
        pos = self._transport_anchor_ms
        if self._transport_running and self._transport_clock.isValid():
            pos += self._transport_clock.elapsed() * self.player.playbackRate()
        if self._dur:
            pos = min(pos, self._dur)
        return max(0, round(pos))

    def _on_backend_pos(self, ms: int):
        """Keep the visual clock phase-locked to the real audio transport."""
        if self._retry_waiting_duration:
            # A decoder reopen temporarily reports zero. The user's exact
            # paused retry/seek/cue target owns the view until header readiness.
            return
        if not self._transport_running or not self.is_playing():
            self._anchor_transport(ms, False)
            self._paint_position(ms)
            return
        estimate = self._transport_position()
        drift = ms - estimate
        if abs(drift) > 400:
            # A seek, decoder discontinuity, or wake from sleep: hard re-anchor.
            self._anchor_transport(ms, True)
        else:
            # Never apply backend drift as a one-frame position jump. The 60 Hz
            # tick slews this correction at an imperceptible rate instead.
            self._transport_slew_ms = float(drift)
        self._paint_position(self._transport_position())

    def _on_dur(self, ms: int):
        if ms > 0 and self._retry_waiting_duration:
            self._retry_waiting_duration = False
            # Opening the new decoder can reset seeks made before its header.
            # Reissue only this retry's latest target against the new clock.
            self._pending_positioned_ms = None
        self._dur = ms
        self.wave.set_timing(self._pos, ms)
        preview = (self.wave._drag_preview_ms if self.wave.is_dragging()
                   else self._deck_drag_target)
        self._emit_playback_time(preview)
        self._update_transport()
        self._try_pending_autoplay()

    def _on_state(self, st):
        if (st != PlaybackState.PLAYING
                and not self._pause_pending
                and not self._deck_drag_active
                and not self._cue_preview_active
                and not self._cue_preview_latched):
            self._transport_play_active = self._wants_ordinary_playback()
        self._sync_deck_button_states()
        self.playback_active_changed.emit(st == PlaybackState.PLAYING)
        if st == PlaybackState.PLAYING:
            # Start interpolation from the backend's exact launch/seek point.
            self._anchor_transport(self.player.position(), True)
            self._mark_load_phase("first-audible-output")
        else:
            if self._transport_running:
                estimate = self._transport_position()
                backend = self.player.position()
                stopped = backend if abs(backend - estimate) > 120 else estimate
                self._anchor_transport(stopped, False)
                self._paint_position(stopped)

    def _on_end_of_media(self):
        """Forward only a genuine ordinary-playback terminal edge."""
        ordinary_transport = (
            self._ordinary_playback_requested
            and (not self._cue_preview_active or self._cue_preview_latched)
            and not self._deck_drag_active
            and not self._pause_pending)
        track_id = self._track_id
        self._ordinary_playback_requested = False
        if ordinary_transport and track_id:
            epoch = self._transport_epoch
            generation = self._analysis_generation

            def advance():
                if (epoch == self._transport_epoch
                        and generation == self._analysis_generation
                        and track_id == self._track_id):
                    self.track_ended.emit(track_id)

            QTimer.singleShot(0, self, advance)

    def _try_pending_autoplay(self):
        """Set a newly selected track on its first grid beat, then maybe play."""
        if not self._pending_autoplay or self._pending_start_ms is None:
            return
        if self._retry_waiting_duration:
            return
        # A nonzero seek is only reliable after the native decoder has reported
        # its duration. Grid parsing and decoder preparation race.
        if self._pending_start_ms > 0 and self._dur <= 0:
            return
        start = max(0, self._pending_start_ms)
        if self._dur:
            start = min(start, self._dur)
        # Position the paused deck from the immediate grid, before its complete
        # native surface can appear. Completion must not seek a second time or
        # replace a newer manual target. Audio/readiness retain their full gate.
        if self._pending_positioned_ms != start:
            self.player.setPosition(start)
            self._on_pos(start)
            self._pending_positioned_ms = start
        if not self._waveform_ready:
            return
        should_play = self._pending_should_play
        cue_preview = self._cue_preview_active
        self._pending_autoplay = False
        self._pending_should_play = True
        self._pending_start_ms = None
        if not self._pending_position_explicit:
            self._set_session_cue(start)
        elif self._session_cue_state == SessionCueState.UNSET:
            self._set_session_cue(self._beat_grid[0] if self._beat_grid else 0)
        if should_play or cue_preview:
            self._transport_play_active = should_play
            self._sync_deck_button_states()
            self._play_clean(fade_ms=3 if cue_preview else None)
        else:
            self._transport_play_active = False
            self._sync_deck_button_states()
        self.track_ready.emit()

    def _set_session_cue(self, position_ms: int | None):
        """Keep both renderers on one ephemeral deck-CUE timestamp."""
        if position_ms is not None:
            self._cue_ms = max(0, int(position_ms))
            self._session_cue_state = SessionCueState.SET
        else:
            self._session_cue_state = SessionCueState.UNSET
        self.wave.set_session_cue(position_ms)
        if hasattr(self.player, "set_session_cue"):
            self.player.set_session_cue(position_ms)

    def _start_waveform(self, path: str, analysis_path: str = ""):
        if self._waveform_tasks.stopping:
            return
        self._waveform_serial += 1
        if self._waveform_waiting is not None:
            self._waveform_waiting.deleteLater()
        self._waveform_waiting = None
        # Interrupt the previous decode first: rapid track changes must not pile
        # up multi-second AAC/ALAC analysis threads.
        for worker in self._wf_pending:
            if _thread_running(worker):
                worker.requestInterruption()
        w = WaveformWorker(
            path, analysis_path=analysis_path,
            track_id=self._track_id or "",
            track_analysis_dir=(None if (self._track_id or '').startswith('relocate:')
                                else self.track_analysis_dir),
            generation=self._analysis_generation,
            detected_analysis=self.detected_analysis,
            native_backend=(
                self.player if getattr(self.player, "is_native", False)
                else None))
        w.preparation_serial = self._waveform_serial
        admission = getattr(self, 'analysis_cache_admitted', None)
        if admission is not None and not admission(self._track_id):
            w.transient_analysis = True
        w.manifest_ready.connect(
            lambda src, gen, data:
            self._receive_waveform(w, self._on_analysis_manifest, src, gen, data))
        w.overview_ready.connect(
            lambda src, gen, data:
            self._receive_waveform(w, self._on_analysis_overview, src, gen, data))
        w.detail_ready.connect(
            lambda src, gen, data:
            self._receive_waveform(w, self._on_analysis_detail, src, gen, data))
        if any(worker.generation == w.generation for worker in self._wf_pending):
            # Same-source refreshes share the native generation. Wait for the
            # old uploader's actual join, retaining the resident complete wave.
            self._waveform_waiting = w
            return
        self._launch_waveform(w)

    def _launch_waveform(self, worker):
        admission = getattr(self, 'analysis_cache_admitted', None)
        if admission is not None and not admission(worker.track_id):
            worker.transient_analysis = True
        self._wf = worker
        self._wf_pending.append(worker)
        self._waveform_tasks.start(worker, self._wf_done)

    def _receive_waveform(self, worker, callback, path, generation, data):
        if worker.preparation_serial != self._waveform_serial:
            return
        if not self._analysis_is_current(path, worker.analysis_path, generation):
            return
        callback(path, worker.analysis_path, generation, data)

    def _wf_done(self, w):
        if self._wf is w:
            self._wf = None
        try:
            self._wf_pending.remove(w)
        except ValueError:
            pass
        if (not self._waveform_tasks.stopping
                and w.preparation_serial == self._waveform_serial
                and not w.isInterruptionRequested()
                and self._analysis_is_current(w.path, w.analysis_path, w.generation)):
            if not self._waveform_ready:
                self._waveform_error = ('Waveform preparation failed; press Play to retry'
                                        + (': ' + str(w.error) if w.error else ''))
                self._on_error(None, self._waveform_error)
            elif w.error:
                self.playback_error.emit('Waveform refresh failed: ' + str(w.error))
        waiting = self._waveform_waiting
        if waiting is None:
            return
        if not self._analysis_is_current(waiting.path, waiting.analysis_path, waiting.generation):
            self._waveform_waiting = None
            waiting.deleteLater()
            return
        if any(worker.generation == waiting.generation for worker in self._wf_pending):
            return
        self._waveform_waiting = None
        self._launch_waveform(waiting)

    def shutdown_waveforms(self):
        """Close admission and drain interactive work before native teardown."""
        self._waveform_serial += 1
        if self._waveform_waiting is not None:
            self._waveform_waiting.deleteLater()
        self._waveform_waiting = None
        self._waveform_tasks.drain()

    def cancel_analysis_cache_writes(self, track_ids):
        """Cancel matching interactive cooks; their workers delete on exit."""
        ids = {str(value) for value in track_ids if str(value)}
        waiting = self._waveform_waiting
        if waiting is not None and str(waiting.track_id) in ids:
            self._waveform_serial += 1
            self._waveform_waiting = None
            waiting.deleteLater()
        for worker in list(self._wf_pending):
            if str(getattr(worker, "track_id", "")) in ids:
                worker.discard_cached_record()

    def shutdown(self):
        """Release workers plus any native audio/display threads."""
        self._begin_transport_intent()
        self._gain_completion = None
        self.shutdown_waveforms()
        self.player.close()

    def _analysis_is_current(
            self, path: str, analysis_path: str, generation: int,
            preparation_serial: int | None = None) -> bool:
        return (
            not self._waveform_tasks.stopping
            and (preparation_serial is None or preparation_serial == self._waveform_serial)
            and generation == self._analysis_generation
            and path == self._src_path
            and analysis_path == self._analysis_path
        )

    def _on_analysis_manifest(
            self, path: str, analysis_path: str,
            generation: int, data: dict):
        if not self._analysis_is_current(path, analysis_path, generation):
            return
        serial = self._waveform_serial
        prepared = self._with_live_grid(_apply_loaded_grid_contract(dict(data), self._analysis_path))
        if prepared.get('_detected_bpm'):
            self._bpm = float(prepared['_detected_bpm'])
        if self._live_cues is not None:
            prepared = {**prepared, "cues": list(self._live_cues)}
        self._analysis_parts = dict(prepared)
        # Grid/cues become available immediately. Audible playback and a ready
        # deck wait for the complete overview/detail surface below.
        self.wave.set_analysis(prepared)
        cues = list(prepared.get("cues") or [])
        self.cue_panel.set_cues(cues)
        if hasattr(self.player, "set_cues"):
            self.player.set_cues(cues)
        self._beat_grid = self.wave._beat_times
        self._mark_load_phase("manifest-ready")
        if not self._analysis_is_current(path, analysis_path, generation, serial):
            return
        self._mark_load_phase("cues-grid-visible")
        if not self._analysis_is_current(path, analysis_path, generation, serial):
            return
        if self._pending_autoplay:
            if not self._pending_position_explicit:
                self._pending_start_ms = self._beat_grid[0] if self._beat_grid else 0
                if self._session_cue_state == SessionCueState.UNSET:
                    self._set_session_cue(self._pending_start_ms)
            self._try_pending_autoplay()
        if not self._analysis_is_current(path, analysis_path, generation, serial):
            return
        self._update_transport()
        self.grid_ready.emit()

    def _on_analysis_overview(
            self, path: str, analysis_path: str,
            generation: int, data: dict):
        if not self._analysis_is_current(path, analysis_path, generation):
            return
        self._analysis_parts.update(data)
        self._analysis_parts = self._with_live_grid(self._analysis_parts)
        if self._live_cues is not None:
            self._analysis_parts['cues'] = list(self._live_cues)
        self.wave.set_analysis(self._analysis_parts)
        if (hasattr(self.player, "set_analysis")
                and not data.get("_native_uploaded")):
            self.player.set_analysis(self._analysis_parts, generation)
        if self._live_cues is not None:
            self.player.set_cues(self._live_cues)
        self._mark_load_phase("first-colored-overview")

    def _on_analysis_detail(
            self, path: str, analysis_path: str,
            generation: int, data: dict):
        if not self._analysis_is_current(path, analysis_path, generation):
            return
        serial = self._waveform_serial
        self._analysis_parts.update(data)
        detail = data.get("_audio_detail")
        self.wave.set_audio_detail(detail)
        if (hasattr(self.player, "set_audio_detail")
                and not data.get("_native_uploaded")):
            accepted = self.player.set_audio_detail(detail, generation)
            if getattr(self.player, 'is_native', False) and accepted is not True:
                return
        self._mark_load_phase("ultra-detail-promoted")
        if not self._analysis_is_current(path, analysis_path, generation, serial):
            return
        if data.get('_waveform_complete'):
            self._waveform_ready = True
            self._waveform_error = ''
            self._mark_load_phase('complete-waveform-ready')
            if not self._analysis_is_current(path, analysis_path, generation, serial):
                return
            self._try_pending_autoplay()

    def _apply_analysis(self, data: dict):
        data = self._with_live_grid(_apply_loaded_grid_contract(data, self._analysis_path))
        if self._live_cues is not None:
            data = dict(data)
            data["cues"] = list(self._live_cues)
        self._analysis_parts.update(data)
        self.wave.set_analysis(data)
        self.cue_panel.set_cues(list(data.get("cues") or []))
        if hasattr(self.player, "set_analysis"):
            self.player.set_analysis(data)
        # WaveformBar already validated/sorted these timestamps. Reusing that
        # exact list avoids walking a thousand-beat grid twice on every load.
        self._beat_grid = self.wave._beat_times
        self._update_transport()
        if self._pending_autoplay:
            self._pending_start_ms = self._beat_grid[0] if self._beat_grid else 0
            self._try_pending_autoplay()
        self.grid_ready.emit()

    def refresh_audio_detail(self, path: str):
        """Apply a just-finished canonical V5 record to the current deck."""
        if path != self._src_path:
            return
        if self.track_analysis_dir and self._track_id:
            self._start_waveform(path, self._analysis_path)

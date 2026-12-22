"""Hot/Memory cue controls and shared cue presentation colors.

Signals report press-time cue identity and position; PlayerBar owns audition,
transport and edit admission. This view performs no source or cache I/O.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QGridLayout, QHBoxLayout, QPushButton, QSizePolicy,
    QStackedWidget, QVBoxLayout, QWidget,
)

_HOT_CUE_FALLBACKS = (
    "#ff376f", "#45acdb", "#7dc13d", "#aa72ff",
    "#30d26e", "#e0641b", "#305aff", "#c3af04",
)
_MEMORY_CUE_COLOR = QColor("#ff3434")


def _fmt(ms: int) -> str:
    s = max(0, ms // 1000)
    return f"{s // 60}:{s % 60:02d}"


class HoldButton(QPushButton):
    """Pair each control hold with one release, including outside mouse-up."""

    hold_started = Signal()
    hold_ended = Signal()

    def __init__(self, text=''):
        super().__init__(text)
        self._pointer = False
        self._keyboard = False
        self.pressed.connect(self._pointer_pressed)
        self.released.connect(self._pointer_released)

    def _pointer_pressed(self):
        if self._pointer:
            return
        self._pointer = True
        if not self._keyboard:
            self.hold_started.emit()

    def _pointer_released(self):
        if not self._pointer:
            return
        self._pointer = False
        if self._keyboard:
            self.setDown(True)
        else:
            self.hold_ended.emit()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        # Qt can omit released when the pointer jumps outside without a move.
        if event.button() == Qt.LeftButton:
            self._pointer_released()

    def keyboard_press(self):
        if self._keyboard:
            return
        self._keyboard = True
        if not self._pointer:
            # Keyboard routing retains the player's existing source and cue guards.
            if self.isEnabled():
                self.setDown(True)
            self.hold_started.emit()

    def keyboard_release(self):
        if not self._keyboard:
            return
        self._keyboard = False
        if not self._pointer:
            self.setDown(False)
            self.hold_ended.emit()

    def clear_holds(self):
        self._keyboard = False
        self._pointer = False
        self.setDown(False)


class CuePanel(QWidget):
    """Two compact 2×4 pages; empty-slot editing is explicitly admitted."""

    cue_pressed = Signal(str, int, int)  # kind, slot, absolute milliseconds
    cue_released = Signal(str, int)      # kind, slot
    # Compatibility observer for callers that only need the chosen position.
    cue_requested = Signal(int)
    empty_pressed = Signal(str, int)
    _HOT_COLORS = _HOT_CUE_FALLBACKS

    def __init__(self):
        super().__init__()
        self.setObjectName("CuePanel")
        self.setFixedWidth(198)
        self._loaded = False
        self._editable = False
        self._edit_reason = ''
        self._pressed_controls = set()
        self._cues = {"hot": [None] * 8, "memory": [None] * 8}

        self.pages = QStackedWidget()
        self.pages.setObjectName("CuePages")
        self.hot_slots = self._page("hot")
        self.memory_slots = self._page("memory")

        tabs = QHBoxLayout()
        tabs.setContentsMargins(0, 0, 0, 0)
        tabs.setSpacing(2)
        self.hot_tab = self._tab("Hot Cue", 0)
        self.memory_tab = self._tab("Memory Cue", 1)
        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.hot_tab)
        group.addButton(self.memory_tab)
        self.hot_tab.setChecked(True)
        tabs.addWidget(self.hot_tab)
        tabs.addWidget(self.memory_tab)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.pages, 1)
        layout.addLayout(tabs)
        self._refresh()

    def _page(self, kind: str) -> list[HoldButton]:
        page = QWidget()
        page.setObjectName('CuePage')
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(3)
        grid.setVerticalSpacing(3)
        slots = []
        for slot in range(8):
            button = HoldButton()
            button.setObjectName("CueSlot")
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.setMinimumHeight(20)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            button.hold_started.connect(
                lambda k=kind, s=slot: self._press(k, s))
            button.hold_ended.connect(
                lambda k=kind, s=slot: self._release(k, s))
            grid.addWidget(button, slot // 2, slot % 2)
            slots.append(button)
        for row in range(4):
            grid.setRowStretch(row, 1)
        self.pages.addWidget(page)
        return slots

    def _tab(self, text: str, page: int) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("CueTab")
        button.setCheckable(True)
        button.setFocusPolicy(Qt.NoFocus)
        button.setCursor(Qt.PointingHandCursor)
        button.setFixedHeight(28)
        button.clicked.connect(
            lambda _checked=False, index=page: self.pages.setCurrentIndex(index))
        return button

    def toggle_page(self):
        target = self.memory_tab if self.pages.currentIndex() == 0 else self.hot_tab
        target.click()

    def set_loaded(self, loaded: bool):
        loaded = bool(loaded)
        if loaded == self._loaded:
            return
        self._loaded = loaded
        self._refresh()

    def set_editable(self, editable: bool, reason: str = ''):
        if (self._editable, self._edit_reason) == (bool(editable), reason):
            return
        self._editable, self._edit_reason = bool(editable), reason
        self._refresh()

    def set_cues(self, cues: list[dict]):
        prepared = {"hot": [None] * 8, "memory": [None] * 8}
        for cue in cues or []:
            kind = cue.get("kind")
            try:
                slot = int(cue.get("slot", -1))
            except (TypeError, ValueError):
                continue
            if kind in prepared and 0 <= slot < 8:
                prepared[kind][slot] = dict(cue)
        if prepared == self._cues:
            return
        self._cues = prepared
        self._refresh()

    def _refresh(self):
        rendered = getattr(self, '_rendered_cues', {})
        for kind, buttons in (
                ("hot", self.hot_slots), ("memory", self.memory_slots)):
            for slot, button in enumerate(buttons):
                cue = self._cues[kind][slot]
                state = (cue, self._loaded, self._editable, self._edit_reason)
                previous = rendered.get((kind, slot))
                if previous == state:
                    continue
                rendered[kind, slot] = (
                    dict(cue) if cue else None,
                    self._loaded, self._editable, self._edit_reason)
                label = chr(ord("A") + slot) if kind == "hot" else str(slot + 1)
                filled_changed = button.property("filled") != (cue is not None)
                if filled_changed:
                    button.setProperty("filled", cue is not None)
                if cue is None:
                    if previous is None or previous[0] is not None:
                        button.setText(f"{label}   —")
                        button.setIcon(QIcon())
                        button.setStyleSheet('')
                    button.setToolTip(
                        'Set at the current position' if self._editable else
                        self._edit_reason or f"{'Hot' if kind == 'hot' else 'Memory'} Cue {label}")
                    button.setEnabled(self._loaded and self._editable)
                else:
                    position = max(0, int(cue.get("position_ms", 0)))
                    if previous is None or previous[0] != cue:
                        button.setText(f"{label}  {_fmt(position)}")
                        raw_color = (_MEMORY_CUE_COLOR if kind == "memory"
                                     else self._HOT_COLORS[slot])
                        color = (QColor(*raw_color) if isinstance(raw_color, list)
                                 else QColor(raw_color))
                        pixmap = QPixmap(20, 20)
                        pixmap.setDevicePixelRatio(2.0)
                        pixmap.fill(color)
                        button.setIcon(QIcon(pixmap))
                        button.setIconSize(QSize(10, 10))
                        rim = color.darker(160).name()
                        button.setStyleSheet(
                            f'QPushButton {{ border-color: {rim}; }}'
                            f'QPushButton:hover, QPushButton:pressed {{ border-color: {color.name()}; }}')
                    details = [cue.get("label") or "",
                               f"{'Loop' if cue.get('type') == 'loop' else 'Cue'}"
                               f" at {_fmt(position)}",
                               ("Jump while playing · Hold to preview while paused"
                                if kind == 'hot' else "Hold to preview · Space latches")]
                    button.setToolTip(" · ".join(part for part in details if part))
                    button.setEnabled(self._loaded)
                # Every filled/unfilled transition changes the local sheet,
                # which already repolishes after the property update. Avoid
                # querying its borrowed, replaced stylesheet-style wrapper.
        self._rendered_cues = rendered

    def _press(self, kind: str, slot: int):
        cue = self._cues[kind][slot]
        if self._loaded and cue is not None:
            self._pressed_controls.add((kind, slot))
            position = max(0, int(cue.get("position_ms", 0)))
            self.cue_requested.emit(position)
            self.cue_pressed.emit(kind, slot, position)
        elif self._loaded and self._editable:
            self.empty_pressed.emit(kind, slot)

    def _release(self, kind: str, slot: int):
        if (kind, slot) in self._pressed_controls:
            self._pressed_controls.discard((kind, slot))
            self.cue_released.emit(kind, slot)



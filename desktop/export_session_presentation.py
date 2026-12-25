"""Measured expanding-session counts and a visible-only uncertainty indicator."""
from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen

from soundbox.export_session import SessionPhase
from .device_progress import IpodExportProgress
from .progress import ThemeProgressBar
from . import theme


@dataclass(frozen=True)
class SessionView:
    counter: str
    filename: str
    value: int | None
    percent_text: str
    uncertain: bool
    errors: tuple[str, ...]


class ExportSessionPresentation:
    def __init__(self, *, native_ipod=False):
        self.native_ipod = native_ipod
        self.cloud_batch = False
        self.owner = None
        self.sequence = -1
        self._ordinal = 0
        self.view = None
        self.preparation = 0

    def update(self, snapshot):
        if self.owner is not None and self.owner != (snapshot.operation_id, snapshot.binding):
            return False
        if snapshot.event_sequence < self.sequence:
            return False
        # Playlist entries are known immediately. Only a resolved plan can
        # measure the transfers remaining after reuse and overlap.
        total = snapshot.known_total + snapshot.retained_tracks + snapshot.pending_tracks
        ordinal = snapshot.active_ordinal + snapshot.retained_tracks
        # An all-reused catalog stays at zero until publication, including
        # while another selection is being planned or rejected.
        if not snapshot.known_total and snapshot.phase != SessionPhase.COMPLETE:
            ordinal = 0
        # Admitted transfers and retained proofs only accumulate per operation.
        # Reject a regressive sample with its stale filename and meter intact.
        # The estimated denominator can still shrink after deduplication.
        if ordinal < self._ordinal:
            return False
        self.owner = snapshot.operation_id, snapshot.binding
        self.sequence = snapshot.event_sequence
        self._ordinal = ordinal
        recalculating = snapshot.planning and snapshot.has_plan and not self.cloud_batch
        if recalculating:
            value = None
        elif snapshot.phase == SessionPhase.COMPLETE:
            value = 1000
        elif self.native_ipod:
            # Reused songs belong in the counter, but only actual transfers
            # consume the copy portion of the meter.
            if not snapshot.has_plan:
                value = self.preparation
            elif not snapshot.active_ordinal:
                value = IpodExportProgress.PLAN_END
            else:
                fraction = (snapshot.active_work_done / snapshot.active_work_total
                            if snapshot.active_work_total else 0)
                remaining = snapshot.pending_tracks if self.cloud_batch else 0
                transfers = snapshot.known_total + remaining
                value = IpodExportProgress.song_value(
                    (snapshot.completed + fraction) / transfers,
                    verified=snapshot.completed == transfers)
        elif not snapshot.known_total:
            value = 0
        else:
            fraction = (snapshot.active_work_done / snapshot.active_work_total
                        if snapshot.active_work_total else 0)
            accounted = snapshot.completed + snapshot.retained_tracks + fraction
            value = min(990, round(1000 * accounted / total))
        # CDJ measures source staging and device checks before the first copy.
        if not self.native_ipod and self.preparation and value is not None and snapshot.phase != SessionPhase.COMPLETE:
            value = min(990, self.preparation + (1000 - self.preparation) * value // 1000)
        self.view = SessionView(f'{ordinal}/{total}', snapshot.current_filename,
            value, '' if value is None else f'{value // 10}%', recalculating, snapshot.errors)
        return True


class SessionProgressBar(ThemeProgressBar):
    """Keep the last measured fill; replace only its percent text while planning."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.presentation = ExportSessionPresentation()
        self.setRange(0, 1000)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._advance_spinner)

    @property
    def session_view(self):
        return self.presentation.view

    def apply_snapshot(self, snapshot):
        if not self.presentation.update(snapshot):
            return False
        view = self.session_view
        if view.value is not None:
            self.setValue(view.value)
            # valueChanged is synchronous and may publish a newer admission.
            if self.session_view is not view:
                return True
        self.setTextVisible(not view.uncertain)
        self.setFormat(view.percent_text if snapshot.total is None else '%p%')
        self.setAccessibleDescription('Planning additional songs' if view.uncertain else view.counter)
        self._sync_animation()
        self.update()
        return True

    def _sync_animation(self):
        animated = bool(self.session_view and self.session_view.uncertain and self.isVisible())
        if animated:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def _spinner_rect(self):
        side = min(10, max(2, self.height() - 4))
        return QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)

    def _advance_spinner(self):
        if not self.isVisible() or not self.session_view or not self.session_view.uncertain:
            self._timer.stop()
            return
        self._angle = (self._angle + 36) % 360
        self.update(self._spinner_rect().adjusted(-2, -2, 2, 2).toAlignedRect())

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_animation()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.session_view or not self.session_view.uncertain:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = theme.ON_ACCENT if self.value() >= 500 else theme.TEXT_HI
        painter.setPen(QPen(QColor(color), 1.7, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(self._spinner_rect(), self._angle * 16, 250 * 16)
        painter.end()

"""Independent attachment-bound progress controls in the shared status bar."""
import re

from PySide6.QtCore import QEasingCurve, QObject, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from soundbox.export_session import SessionPhase

from .export_session_presentation import SessionProgressBar
from .labels import ElidedLabel


def footer_message(text, fallback='Export failed'):
    """Keep filesystem diagnostics in the worker result, out of the status row."""
    message = ' '.join(text.split())
    lower = message.casefold()
    # A failure after publication must never imply that the copy was lost.
    if lower.startswith('export saved'):
        if 'acknowledgement needs attention' in lower:
            return 'Export saved · Sync acknowledgement needs attention'
        if 'cleanup' in lower:
            return 'Export saved · Cleanup incomplete'
        if 'addition' in lower or 'added playlists' in lower:
            return 'Export saved · Added playlists need attention'
        return 'Export saved · Finalization incomplete'
    if lower.startswith('ipod export stopped — earlier exports saved'):
        return 'Earlier exports saved · Latest export stopped'
    if ('[errno 81]' in lower or '[errno 80]' in lower or 'need authenticator' in lower
            or 'authentication error' in lower):
        return 'Cloud sign-in required'
    if 'no space left' in lower or '[errno 28]' in lower:
        return 'Not enough storage space'
    if 'permission denied' in lower or 'operation not permitted' in lower:
        return 'File access denied'
    if 'read-only file system' in lower:
        return 'Drive is read-only'
    if 'no such file' in lower:
        return 'File not found'
    if 'cannot read source' in lower:
        return 'Source file unavailable'
    if 'unowned cdj file conflicts' in lower and '/' in message:
        return 'USB file conflict'
    if 'input/output error' in lower:
        return 'File transfer error'
    if len(message) > 80 or '[errno ' in lower or re.search(r'(?<!\d)/|/(?!\d)|\\', message):
        return fallback
    return message


class ExportCaption(ElidedLabel):
    def setText(self, text):
        super().setText(footer_message(text))

    def setToolTip(self, text):
        super().setToolTip(footer_message(text))


class FooterProgress(SessionProgressBar):
    """Ease the last visible gap after success without changing measured work."""

    def __init__(self, parent):
        super().__init__(parent)
        self.sweep = QVariantAnimation(self)
        self.sweep.setDuration(320)
        self.sweep.setEasingCurve(QEasingCurve.InOutCubic)
        self.sweep.valueChanged.connect(self._display)
        self.sweep.finished.connect(self.reset_sweep)
        self._display_value = None

    def _display(self, value):
        self._display_value = value
        self.update()

    def reset_sweep(self):
        self.sweep.stop()
        self._display(None)

    def initStyleOption(self, option):
        super().initStyleOption(option)
        value = getattr(self, '_display_value', None)
        if value is not None:
            option.progress = value
            option.text = f'{value // 10}%'

    def apply_snapshot(self, snapshot):
        previous = self.session_view
        if not super().apply_snapshot(snapshot):
            return False
        if (snapshot.phase == SessionPhase.COMPLETE and self.session_view.value == 1000
                and previous is not None and previous.value is not None and previous.value < 990):
            self._display(previous.value)
            self.sweep.setStartValue(previous.value)
            self.sweep.setEndValue(1000)
            self.sweep.start()
        self.parentWidget().show_measurement(self.session_view)
        return True


class ExportPanel(QWidget):

    # Equal space after the rendered device name and the last count digit.
    _inset = 9

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('DeviceExportPanel')
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.name = ElidedLabel(parent=self)
        self.name.setMaximumWidth(110)
        self.shared_name = False
        self.shared_row = False
        self.progress = FooterProgress(self)
        self.progress.setFixedHeight(18)
        self.progress.setMinimumWidth(44)
        self.progress.setMaximumWidth(208)
        self.progress.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.counter = QLabel(self)
        self.counter.setAlignment(Qt.AlignCenter)
        self._counter_digits = 0
        self.counter.hide()
        self.cancel = QPushButton('Cancel', self)
        self.cancel.setObjectName('FooterCancel')
        self.cancel.setFixedHeight(20)
        self.caption = ExportCaption(parent=self)
        self.caption.setMaximumWidth(16777215)
        self.caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.name, 2)
        row.addWidget(self.progress, 5)
        row.addWidget(self.counter)
        row.addWidget(self.cancel)
        row.addWidget(self.caption, 6)
        self.error = ElidedLabel(parent=self)
        self.error.setMaximumWidth(16777215)
        self.error.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.error, 6)
        row.addStretch()
        self.notice = QLabel('!', self)
        self.notice.setAlignment(Qt.AlignCenter)
        self.notice.setFixedWidth(14)
        row.insertWidget(6, self.notice)
        self.notice.hide()
        self.failed = False
        self.failed_metrics = ()
        self.error.hide()
        self.active = False
        self.retired = False
        self.finalizing = False
        self.hide()

    def set_target(self, label):
        self.name.setText(label)
        self.name.setToolTip(label)
        self.cancel.setToolTip(f'Cancel {label} export')
        self.cancel.setAccessibleName(f'Cancel {label} export')

    def begin(self):
        self.progress.reset_sweep()
        self.active = True
        self.retired = False
        self.finalizing = False
        self.cancel.show()
        self.error.hide()
        self.error.setToolTip('')
        self.failed = False
        self.notice.hide()
        self.counter.hide()
        self._counter_digits = 0
        self.counter.setMinimumWidth(0)
        self.caption.hide()
        self.caption.setToolTip('')
        self.cancel.setEnabled(True)
        self.arrange()

    def show_measurement(self, view):
        if self.failed:
            return
        # Grow toward the bar, keeping the final digit and Cancel anchored.
        digits = len(view.counter.partition('/')[2])
        changed = digits > self._counter_digits
        if changed:
            self._counter_digits = digits
            # Cocoa's proportional figures differ by several pixels.
            metrics = self.counter.fontMetrics()
            width = max(metrics.horizontalAdvance(d * digits + '/' + d * digits) for d in '0123456789')
            self.counter.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.counter.setContentsMargins(0, 0, self._inset, 0)
            self.counter.setFixedWidth(width + self._inset)
        self.counter.setVisible(view.counter != '0/0')
        self.counter.setText(view.counter)
        self.counter.setToolTip(view.counter)
        if self.active:
            message = footer_message(view.errors[-1]) if view.errors else ''
            if changed or message != self.error.toolTip():
                self.error.setText(message)
                self.error.setToolTip(message)
                self.arrange()

    def finish(self, failed):
        self.active = False
        self.failed = failed
        self.failed_metrics = tuple(widget for widget in (self.progress, self.counter)
                                    if failed and not widget.isHidden())
        self.finalizing = False
        self.cancel.setEnabled(False)
        self.cancel.hide()
        if failed:
            self.progress.setToolTip('')
            if not self.caption.text() or self.caption.text().startswith('Planning '):
                self.caption.setText(self.error.toolTip() or 'Export failed')
        if not self.caption.toolTip():
            self.caption.setToolTip(self.caption.text())
        self.arrange()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def arrange(self):
        # The available width is per device. Never change the row height or
        # the window minimum, even with five long names and a pending error.
        width = self.width()
        label = self.name.toolTip()
        name, _, role = label.rpartition(' · ')
        short = role if self.shared_name else name or label
        detail = self.error.toolTip() if self.active else self.caption.toolTip() if self.failed else ''
        detail_width = self.error.fontMetrics().horizontalAdvance(detail) + 8
        spacing = 1 if width < 260 else 3
        full_name_width = min(110, self.name.fontMetrics().horizontalAdvance(label) + self._inset)
        short_name = width < 420 or (self.failed and detail_width + full_name_width + spacing > width)
        self.name.setText(short if short_name else label)
        text_width = self.name.fontMetrics().horizontalAdvance(self.name.text())
        desired = min(110, text_width + self._inset)
        self.name.setMaximumWidth(desired)
        reserved = desired + spacing
        compact = self.shared_row and width < 340
        notice = 'Failed' if self.failed else '!'
        self.notice.setText(notice)
        self.notice.setFixedWidth(max(14, self.notice.fontMetrics().horizontalAdvance(notice) + 4))
        if self.failed:
            metrics_width = sum(widget.minimumWidth() + 10 for widget in self.failed_metrics)
            keep = detail_width + reserved + metrics_width <= width
            compact_width = (desired + self.notice.width() + sum(
                widget.minimumWidth() + spacing for widget in self.failed_metrics) + spacing)
            for widget in self.failed_metrics:
                widget.setVisible((widget is self.counter or compact_width <= width) if compact else keep)
        self.caption.setMinimumWidth(
            min(detail_width, max(0, width - reserved)) if self.failed and not compact else 0)
        self.notice.setVisible(bool(detail) and compact)
        self.notice.setToolTip(detail)
        self.notice.setAccessibleName(detail)
        self.caption.setVisible((not self.active and not (compact and self.failed))
                                or (self.finalizing and not compact and not detail))
        self.error.setVisible(self.active and bool(detail) and not compact)
        self.layout().setSpacing(spacing)
        count_width = 0 if self.counter.isHidden() else self.counter.minimumWidth() + spacing
        room = width - count_width - spacing
        if not self.progress.isHidden():
            room -= self.progress.minimumWidth() + spacing
        if not self.notice.isHidden():
            room -= self.notice.width() + spacing
        icon = room < max(107, desired + 62)
        if icon != (self.cancel.text() == '×'):
            self.cancel.setText('×' if icon else 'Cancel')
            self.cancel.setStyleSheet('padding: 0px;' if icon else '')
        self.cancel.setFixedWidth(20 if icon else max(62, self.cancel.sizeHint().width()))
        available = room - (self.cancel.width() if not self.cancel.isHidden() else 0)
        self.name.setMinimumWidth(min(desired, max(0, available)))


class FooterStack(QWidget):
    """Keep selection for idle details while showing every live operation."""
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('DeviceExportPanel')
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(8)
        self.visible_panels = ()
        self.selected = None

    def currentWidget(self):
        return self.selected

    def display(self, selected, panels):
        self.selected = selected
        if panels == self.visible_panels:
            return
        for panel in self.visible_panels:
            self.row.removeWidget(panel)
            if panel not in panels:
                panel.hide()
        # A shared mount's two roles must stay distinguishable when compressed.
        names = [panel.name.toolTip().rpartition(' · ')[0]
                 for panel in panels if isinstance(panel, ExportPanel)]
        self.visible_panels = panels
        for panel in panels:
            if isinstance(panel, ExportPanel):
                panel.shared_row = len(panels) > 1
                panel.shared_name = names.count(panel.name.toolTip().rpartition(' · ')[0]) > 1
                panel.arrange()
            self.row.addWidget(panel, 1)
            panel.show()


class DeviceExportFooter(QObject):
    selection_changed = Signal(object)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.panels = {}
        self.live = {}
        self.failures = {}
        self.completions = {}
        self.current_key = None
        self.legacy = vars(host).get('_legacy_status_panel') or QWidget(host)
        self.legacy.setObjectName('DeviceExportPanel')
        layout = getattr(host, '_device_footer_layout', host._status_footer_layout)
        self.stack = FooterStack(host)
        layout.removeWidget(self.legacy)
        layout.addWidget(self.stack, 1)
        self.refresh()

    def register(self, key, label, panel):
        previous = self.panels.get(key)
        if previous is not None and previous is not panel:
            raise RuntimeError('A different device operation owns this footer')
        self.panels[key] = panel
        panel.setObjectName('DeviceExportPanel')
        if isinstance(panel, ExportPanel):
            panel.set_target(label)
        if panel.parentWidget() is not self.stack:
            panel.setParent(self.stack)
            panel.hide()

    def begin(self, key):
        panel = self.panels[key]
        if not (isinstance(key, tuple) and key[1].endswith('-delete')):
            self.dismiss_failures()
        if key not in self.live:
            for outcomes in (self.failures, self.completions):
                for previous in tuple(outcomes):
                    if self._target(previous) == self._target(key):
                        outcomes.pop(previous)
                        self.panels[previous].retired = True
            self.live[key] = panel
            panel.begin()
            self.refresh()

    def finish(self, key, failed=False, *, completed=False):
        panel = self.live.pop(key, None)
        if panel is not None:
            panel.finish(failed)
            if failed:
                token = object()
                self.failures[key] = token
                QTimer.singleShot(12000, self, lambda: self._retire_failure(key, token))
            elif completed or (key == self.current_key and not self.live and not self.failures):
                # A visible cancellation gets the same brief result window.
                token = object()
                self.completions[key] = token
                QTimer.singleShot(500, self, lambda: self._hide_metrics(key, token))
                QTimer.singleShot(1700, self, lambda: self._retire_completion(key, token))
            else:
                panel.retired = True
            self.refresh()
            if not self.live and (getattr(self.host, '_deferred_background_notice', None)
                                  or getattr(self.host, '_deferred_edit_status', '')):
                QTimer.singleShot(0, self, self.host._restore_edit_status)

    def dismiss_failures(self):
        for key, token in tuple(self.failures.items()):
            self._retire_failure(key, token)

    def _retire_failure(self, key, token):
        if self.failures.get(key) is not token:
            return
        del self.failures[key]
        self.panels[key].retired = True
        if self.current_key == key:
            self.current_key = None
        self.refresh()

    def _hide_metrics(self, key, token):
        if self.completions.get(key) is token:
            self.panels[key].progress.hide()
            self.panels[key].counter.hide()

    def _retire_completion(self, key, token):
        if self.completions.get(key) is not token:
            return
        del self.completions[key]
        self.panels[key].retired = True
        if self.current_key == key:
            self.current_key = None
        self.refresh()

    @staticmethod
    def _target(key):
        if isinstance(key, tuple) and len(key) == 3:
            path, role, epoch = key
            return path, role.removesuffix('-delete'), epoch
        return key

    def refresh(self):
        selected = self.panels.get(self.current_key, self.legacy)
        if isinstance(selected, ExportPanel) and selected.retired:
            selected = self.legacy
        panels = (*self.live.values(), *(self.panels[key] for key in self.failures))
        # Keep the most recent outcome alongside ongoing work. Older
        # completions yield their space to active counters and error text.
        if self.completions and len(panels) < 5:
            panels += (self.panels[next(reversed(self.completions))],)
        self.stack.display(selected, panels or (selected,))

    def select(self, key):
        self.current_key = key if key in self.panels else None
        self.refresh()
        self.selection_changed.emit(self.current_key)

    def retire_attachment(self, identity):
        """Drop idle role panels without clearing another device's failure."""
        for key in tuple(self.panels):
            if key[0] != identity.path or key[2] != identity.mount_epoch:
                continue
            if self.current_key == key:
                self.current_key = None
            if key in self.live:
                # Joined worker retirement still owns callbacks and errors.
                continue
            self.failures.pop(key, None)
            self.completions.pop(key, None)
            self.panels.pop(key)
        self.refresh()

    def remove(self, key):
        self.live.pop(key, None)
        self.failures.pop(key, None)
        self.completions.pop(key, None)
        self.panels.pop(key, None)
        if self.current_key == key:
            self.select(None)
        else:
            self.refresh()


def get_device_export_footer(host):
    footer = vars(host).get('_device_export_footer')
    if footer is None:
        footer = DeviceExportFooter(host)
        host._device_export_footer = footer
    return footer

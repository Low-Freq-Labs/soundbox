"""Single-song location chooser and read-only audition on the shared deck."""
from datetime import datetime
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QHeaderView, QHBoxLayout, QLabel,
    QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import theme
from .reviewplayer import ReviewPlayer, _Scrubber


class _LocationLabel(QLabel):
    """Reserve two lines and keep the complete path available on hover."""

    def __init__(self):
        super().__init__()
        self.setAccessibleName('File location')
        self.setTextFormat(Qt.PlainText)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.ensurePolished()
        self.setFixedHeight(self.fontMetrics().height() + self.fontMetrics().lineSpacing())
        self.path = ''

    def set_path(self, path):
        self.path = str(path)
        self.setToolTip(self.path)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        text = self.path.replace('\n', ' ').replace('\r', ' ')
        width = self.contentsRect().width()
        metrics = self.fontMetrics()
        if metrics.horizontalAdvance(text) <= width:
            self.setText(text)
            return
        layout = QTextLayout(text, self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        first = layout.createLine()
        first.setLineWidth(width)
        layout.endLayout()
        # Qt counts UTF-16 units, including surrogate pairs in file names.
        split = first.textLength() * 2
        raw = text.encode('utf-16-le')
        prefix = raw[:split].decode('utf-16-le')
        folder = prefix.rfind('/') + 1
        if folder and metrics.horizontalAdvance(text[folder:]) <= width:
            prefix = text[:folder]
        second = metrics.elidedText(text[len(prefix):], Qt.ElideRight, width)
        self.setText(prefix + '\n' + second)


class _Overview(_Scrubber):
    """A compact seek control over the loaded deck's actual overview."""

    def __init__(self, player):
        super().__init__(Qt.Horizontal)
        self.player = player
        self.track = None
        self.setFixedHeight(27)

    def paintEvent(self, event):
        heights = self.player.review_overview(self.track) if self.player and self.isEnabled() else ()
        if not heights:
            if self.isEnabled():
                return super().paintEvent(event)
            painter = QPainter(self)
            painter.fillRect(0, self.height() // 2, self.width(), 2, QColor(theme.CONTROL_BORDER))
            painter.end()
            return
        painter = QPainter(self)
        width = self.width()
        cursor = round(width * self.value() / max(1, self.maximum()))
        count = len(heights)
        for x in range(0, width, 3):
            first = x * count // width
            end = max(first + 1, (x + 3) * count // width)
            height = max(1, round(self.height() * max(heights[first:end])))
            color = QColor(theme.PURPLE if x < cursor else theme.TEXT_DIM)
            painter.fillRect(x, (self.height() - height) // 2, 2, height, color)
        painter.fillRect(min(cursor, width-1), 0, 1, self.height(), QColor(theme.TEXT_HI))
        painter.end()


class RelocationDialog(QDialog):
    search = Signal()
    browse = Signal()
    use_file = Signal()

    def __init__(self, window, title, artist, track, image, current):
        super().__init__(window)
        self.setWindowTitle('Relocate Missing File')
        self.setModal(True)
        self.setFixedWidth(min(536, self.screen().availableGeometry().width() - 36))
        self.window_owner = window
        self.current = current
        self.candidates = []
        self.prefix = 'relocate:' + uuid4().hex + ':'
        self.request = None
        self.player = getattr(window, 'player_bar', None)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        header = QHBoxLayout()
        header.setSpacing(12)
        cover = QLabel()
        cover.setFixedSize(54, 54)
        cover.setAlignment(Qt.AlignCenter)
        if image is not None and not image.isNull():
            pixmap = QPixmap.fromImage(image)
            pixmap.setDevicePixelRatio(max(image.width(), image.height()) / 54)
            cover.setPixmap(pixmap)
        else:
            cover.setPixmap(QApplication.windowIcon().pixmap(54, 54))
        header.addWidget(cover)
        description = QVBoxLayout()
        description.setSpacing(3)
        for text, role in ((title, 'DuplicateHeading'), (artist, ''), (self._format(track), 'SettingsSub')):
            label = QLabel()
            label.setTextFormat(Qt.PlainText)
            label.setObjectName(role)
            label.ensurePolished()
            label.setText(label.fontMetrics().elidedText(text, Qt.ElideRight, self.width()-115))
            label.setToolTip(text)
            description.addWidget(label)
        header.addLayout(description, 1)
        layout.addLayout(header)
        self.message = QLabel()
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.table = QTableWidget(0, 3)
        self.table.setObjectName('TrackTable')
        self.table.setAccessibleName('Possible recordings')
        self.table.setHorizontalHeaderLabels(['File name', 'Folder', 'Modified'])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(29)
        self.table.horizontalHeader().setFixedHeight(26)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setColumnWidth(1, 145)
        self.table.setColumnWidth(2, 98)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.currentCellChanged.connect(self._select)
        layout.addWidget(self.table)
        self.overview = _Overview(self.player)
        self.review = ReviewPlayer(self, player=self.player, start=self._start,
                                   scrubber=self.overview, owns_source=self._owns_source)
        self.review.stopped.connect(self._stopped)
        layout.addWidget(self.review)
        self.disclosure = QPushButton()
        self.disclosure.setObjectName('LocationDisclosure')
        self.disclosure.setMinimumHeight(24)
        self.disclosure.setCheckable(True)
        self.disclosure.setAutoDefault(False)
        self.disclosure.toggled.connect(self._show_location)
        details = QVBoxLayout()
        details.setSpacing(2)
        details.addWidget(self.disclosure, 0, Qt.AlignLeft)
        self.location = _LocationLabel()
        details.addWidget(self.location)
        layout.addLayout(details)
        actions = QHBoxLayout()
        self.choose = QPushButton('Choose File…')
        self.choose.clicked.connect(self.browse)
        actions.addWidget(self.choose)
        actions.addStretch()
        cancel = QPushButton('Cancel')
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.primary = QPushButton()
        self.primary.clicked.connect(self._action)
        actions.addWidget(self.primary)
        for button in (self.choose, cancel, self.primary):
            button.setAutoDefault(False)
        layout.addLayout(actions)
        self.idle(f'File not on disk · {track.path.name}')
        self.finished.connect(self._finish)

    @staticmethod
    def _format(track):
        rate = track.info.get('sampleRate')
        parts = [track.duration_str, track.path.suffix[1:].upper()]
        if rate and str(rate).isdigit():
            parts.append(f'{int(rate)/1000:g} kHz')
        return '  ·  '.join(filter(None, parts))

    def _action(self):
        if self.selected() is None:
            self.search.emit()
        else:
            self.use_file.emit()

    def _controls(self, listed):
        self.primary.setText('Relocate' if listed else 'Find Automatically')
        self.primary.setObjectName('' if listed else 'Primary')
        self.primary.style().unpolish(self.primary)
        self.primary.style().polish(self.primary)
        self.table.setVisible(listed)
        self.review.setVisible(listed)
        policy = self.location.sizePolicy()
        policy.setRetainSizeWhenHidden(listed)
        self.location.setSizePolicy(policy)
        self.disclosure.setVisible(listed)
        self._show_location(self.disclosure.isChecked())
        QTimer.singleShot(0, self, self.adjustSize)

    def _show_location(self, expanded):
        self.disclosure.setText('▾  Hide location' if expanded else '▸  Show location')
        self.location.setVisible(expanded and not self.table.isHidden())

    def idle(self, message):
        self.review.set_track(None)
        self.candidates = []
        self.message.setText(message)
        self._controls(False)
        self.busy(False)

    def busy(self, busy, message=None):
        if message:
            self.message.setText(message)
        for widget in (self.table, self.choose, self.primary, self.review):
            widget.setEnabled(not busy)

    def show_files(self, candidates, message):
        self.review.set_track(None)
        self.candidates = candidates
        self.message.setText(message)
        self.table.setRowCount(0)
        self.table.setRowCount(len(candidates))
        for row, (path, epoch) in enumerate(candidates):
            date = datetime.fromtimestamp(epoch[3]/1e9).strftime('%b %d, %Y')
            for column, value in enumerate((path.name, path.parent.name, date)):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(row, column, item)
        self.table.setFixedHeight(26 + min(6, len(candidates))*self.table.rowHeight(0))
        self.table.setCurrentCell(0, 0)
        self._controls(True)
        self.busy(False)
        self.table.setFocus()

    def selected(self):
        row = self.table.currentRow()
        return self.candidates[row] if 0 <= row < len(self.candidates) else None

    def _select(self, row, *_):
        if row < 0 or not self.selected():
            return
        path, _ = self.selected()
        self.location.set_path(path)
        self.overview.track = self.prefix + str(row)
        self.review.set_track(self.overview.track, follow_playback=True)
        self._show_location(self.disclosure.isChecked())

    def _owns_source(self):
        return self.player is not None and self.player.load_request_current(self.request)

    def _start(self, identity):
        from soundbox.file_locations import file_epoch
        if not self.current() or not self.selected() or identity != self.overview.track:
            return False
        path, epoch = self.selected()
        if file_epoch(path) != epoch:
            return False
        w = self.window_owner
        self.request = self.player.reserve_load_request()
        w._review_audition_active = True
        def started():
            if self._owns_source():
                w._capture_autoplay_context(identity)
                w._sync_cue_editing()
                w._update_player_navigation()
        self.player.play_track(identity, path, title=path.name, autoplay=True,
                               load_request=self.request, on_started=started)
        return True

    def _stopped(self):
        self.window_owner._review_audition_active = False

    def _finish(self, _result):
        self.review.shutdown()

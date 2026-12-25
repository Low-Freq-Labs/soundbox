"""One non-blocking, per-device report after a playlist export finishes."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QApplication, QBoxLayout, QDialog, QHBoxLayout, QLabel,
    QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from . import theme


class SongDisclosure(QPushButton):
    def __init__(self, title, reason):
        super().__init__()
        self.title = title
        self.reason = reason
        self.setAccessibleName(f'{title}. {reason}. File path')
        self.setToolTip(title)
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setFixedHeight(46)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        active = self.underMouse() or self.hasFocus()
        painter.fillRect(self.rect(), QColor(theme.PANEL if active else theme.BG))
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(0, 0, 30, self.height(), Qt.AlignCenter, '▾' if self.isChecked() else '▸')
        font = self.font()
        for text, y, size, color in ((self.title, 5, 13, theme.TEXT_HI if active else theme.TEXT),
                                     (self.reason, 23, 11, theme.TEXT_DIM)):
            font.setPixelSize(size)
            painter.setFont(font)
            painter.setPen(QColor(color))
            width = self.width() - 40
            painter.drawText(30, y, width, 18, Qt.AlignVCenter | Qt.AlignLeft,
                             painter.fontMetrics().elidedText(text, Qt.ElideRight, width))


class SongPath(QPlainTextEdit):
    """Use the outer list for scrolling, even for long wrapped filenames."""

    def __init__(self, source, fit):
        super().__init__()
        self.fit = fit
        self.setReadOnly(True)
        self.setAccessibleName('File path')
        self.setStyleSheet(f'border: none; background: {theme.BG}; color: {theme.TEXT}')
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.setPlainText(str(source))
        self.setFixedHeight(self.fontMetrics().height() + 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        document = self.document()
        block = document.begin()
        height = 0
        while block.isValid():
            height += document.documentLayout().blockBoundingRect(block).height()
            block = block.next()
        needed = int(height) + 1
        if needed != self.height():
            self.setFixedHeight(needed)
            QTimer.singleShot(0, self, self.fit)


class SkippedSongsDialog(QDialog):
    def __init__(self, parent, device, songs):
        super().__init__(parent)
        self.setWindowTitle('Skipped songs')
        self.setWindowModality(Qt.NonModal)
        self.setAttribute(Qt.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        count = len(songs)
        header = QLabel(f'{count} song skipped' if count == 1 else f'{count} songs skipped')
        header.setObjectName('SkippedHeading')
        heading = QHBoxLayout()
        heading.addWidget(header)
        heading.addStretch()
        label = QLabel()
        label.setObjectName('SettingsSub')
        label.setTextFormat(Qt.PlainText)
        label.setText(label.fontMetrics().elidedText(device, Qt.ElideMiddle, 205))
        label.setToolTip(device)
        heading.addWidget(label)
        layout.addLayout(heading)
        panel = QWidget()
        panel.setObjectName('TrackDetails')
        body = QVBoxLayout(panel)
        body.setContentsMargins(2, 3, 2, 3)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.contents = QWidget()
        rows = QVBoxLayout(self.contents)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        rows.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(self.contents)
        body.addWidget(self.scroll)
        layout.addWidget(panel)
        self.buttons = []
        for song in songs:
            button = SongDisclosure(song.title or song.source.name, song.reason)
            self.buttons.append(button)
            rows.addWidget(button)
            button.toggled.connect(lambda checked, b=button, s=song: self._toggle(b, s, checked))
        close = QPushButton('Close')
        close.setDefault(True)
        close.clicked.connect(self.accept)
        layout.addWidget(close, 0, Qt.AlignRight)
        close.setFocus()
        self.setFixedWidth(480)
        self._fit()

    def _fit(self):
        self.scroll.setFixedHeight(min(276, self.contents.layout().sizeHint().height()))
        self.adjustSize()

    def _toggle(self, button, song, checked):
        rows = self.contents.layout()
        if checked:
            details = QWidget()
            details.setObjectName('SongPath')
            def fit_path():
                self._fit()
                self.scroll.ensureWidgetVisible(details, 0, 0)
            path = SongPath(song.source, fit_path)
            copy = QPushButton('Copy Path')
            copy.setAutoDefault(False)
            copy.clicked.connect(lambda: QApplication.clipboard().setText(str(song.source)))
            path.ensurePolished()
            copy.ensurePolished()
            available = self.scroll.viewport().width() - 30 - 12 - 8 - copy.sizeHint().width()
            inline = path.fontMetrics().horizontalAdvance(str(song.source)) + 2 <= 2 * available
            box = QBoxLayout(QBoxLayout.LeftToRight if inline else QBoxLayout.TopToBottom, details)
            box.setContentsMargins(30, 2, 12, 8)
            box.setSpacing(8)
            box.addWidget(path, 1 if inline else 0)
            box.addWidget(copy, 0, Qt.AlignRight)
            rows.insertWidget(rows.indexOf(button)+1, details)
            details.show()
        else:
            details = rows.takeAt(rows.indexOf(button)+1).widget()
            details.hide()
            details.deleteLater()
        self._fit()
        if checked:
            # Wait for the scrollbar range to include the expanded last row.
            QTimer.singleShot(0, details, fit_path)

"""Read-only iPod summary. Uses only facts from the published device snapshot."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import theme
from .devices import ipod_capacity


_SECONDARY = '#a6a9b3'
_FILL = '#b68cf6'
_SYSTEM = '#82b5ee'
_FREE = '#42444d'


def _label(text='', size=13, *, color=theme.TEXT_HI, weight=400):
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setText(text)
    label.setStyleSheet(f'background: transparent; color: {color}; font-size: {size}px; font-weight: {weight};')
    return label


def _panel():
    box = QFrame()
    box.setObjectName('DeviceGroup')
    box.setStyleSheet('QFrame#DeviceGroup { background: #1c1e24; border: 1px solid #30323b; border-radius: 12px; }')
    body = QVBoxLayout(box)
    body.setContentsMargins(17, 3, 17, 3)
    body.setSpacing(0)
    return box, body


def _gradient(top, bottom, height):
    gradient = QLinearGradient(0, 0, 0, height)
    gradient.setColorAt(0, QColor(top))
    gradient.setColorAt(1, QColor(bottom))
    return gradient


def _icon(kind, accent=None):
    """Draw the small hardware and audio symbols at Retina resolution."""
    width, height = (62, 102) if kind == 'player' else (26, 26)
    pixmap = QPixmap(width * 2, height * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    if kind == 'player':
        p.setBrush(_gradient('#f7f7fa', '#858690', height))
        p.drawRoundedRect(QRectF(0, 0, 62, 102), 9, 9)
        p.setBrush(_gradient('#52545b', '#24252b', height))
        p.drawRoundedRect(QRectF(1, 1, 60, 99.5), 8, 8)
        p.setBrush(QColor('#101116'))
        p.drawRoundedRect(QRectF(5, 6, 52, 40), 3, 3)
        display = QLinearGradient(7, 8, 53, 44)
        for stop, color in ((0, '#ff9f73'), (.37, '#f25987'), (.68, '#914fe2'), (1, '#382a94')):
            display.setColorAt(stop, QColor(color))
        p.fillRect(7, 8, 48, 36, display)
        p.setBrush(QColor('#111216'))
        p.drawEllipse(QRectF(9, 51, 44, 44))
        p.setBrush(QColor('#37383e'))
        p.drawEllipse(QRectF(23, 65, 16, 16))
        p.setPen(QColor('#dddfe5'))
        font = p.font()
        font.setPixelSize(5)
        font.setBold(True)
        p.setFont(font)
        for x, y, text in ((31, 58, 'MENU'), (16, 73, '◀◀'), (46, 73, '▶▶'), (31, 88, '▶Ⅱ')):
            p.drawText(QRectF(x - 10, y - 4, 20, 8), Qt.AlignCenter, text)
        from .app_icon import accented_image
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        side = 38 * 0.8
        logo = QRectF(31 - side / 2, 26 - side / 2, side, side)
        p.drawImage(logo, accented_image(accent, 152, monogram=True))
    else:
        p.setBrush(_gradient('#ff697b', '#f2244d', 26) if kind == 'itunes'
                   else _gradient('#ffbe47', '#f17a19', 26))
        p.drawRoundedRect(QRectF(0, 0, 26, 26), 6, 6)
    p.setPen(Qt.NoPen)
    p.setBrush(Qt.white)
    if kind == 'rockbox':
        for i, length in enumerate((5, 11, 17, 9, 5)):
            p.drawRoundedRect(QRectF(5 + 3.5 * i, 13 - length / 2, 2, length), 1, 1)
    elif kind == 'itunes':
        p.shear(0, -.18)
        p.drawRoundedRect(QRectF(9, 8, 10, 3.5), 1, 1)
        for x in (9, 17.5):
            p.drawRect(QRectF(x, 10, 1.5, 9))
            p.drawEllipse(QRectF(x - 4, 16.5, 5.5, 4.5))
    p.end()
    label = _label()
    label.setPixmap(pixmap)
    return label


class StorageBar(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(18)
        self.fraction = 0
        self.system_fraction = 0

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), 5, 5)
        painter.fillPath(shape, QColor(_FREE))
        painter.setClipPath(shape)
        painter.fillRect(QRectF(0, 0, self.width() * self.fraction, self.height()), QColor(_FILL))
        if self.system_fraction:
            painter.fillRect(QRectF(self.width() * self.fraction, 0,
                                    self.width() * self.system_fraction, self.height()), QColor(_SYSTEM))


class FactGroup(QWidget):
    def __init__(self, title, keys, *, icons=()):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        layout.addWidget(_label(title, 15, weight=600))
        panel, body = _panel()
        layout.addWidget(panel)
        self.rows = {}
        for index, key in enumerate(keys):
            line = QFrame()
            line.setFixedHeight(1)
            line.setStyleSheet('background: #33353d;')
            body.addWidget(line)
            row = QWidget()
            row.setStyleSheet('background: transparent;')
            fields = QHBoxLayout(row)
            fields.setContentsMargins(0, 10, 0, 10)
            fields.setSpacing(10)
            if icons:
                fields.addWidget(_icon(icons[index]))
            caption = _label(key, color=theme.TEXT_HI if icons else _SECONDARY)
            fields.addWidget(caption)
            value = _label()
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            fields.addWidget(value, 1)
            body.addWidget(row)
            self.rows[key] = line, row, value

    def present(self, values):
        first = True
        for key, (line, row, value) in self.rows.items():
            active = key in values
            row.setVisible(active)
            line.setVisible(active and not first)
            if active:
                value.setText(values[key] or 'Not reported')
                first = False


class IpodOverview(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        surface = QWidget()
        self.setWidget(surface)
        outer = QVBoxLayout(surface)
        outer.setContentsMargins(24, 28, 24, 28)
        content = QWidget()
        self.content = content
        content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        outer.addWidget(content)
        outer.setAlignment(content, Qt.AlignHCenter)
        outer.addStretch()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(24)
        header = QHBoxLayout()
        header.setSpacing(21)
        self.player = _icon('player', theme.PURPLE)
        header.addWidget(self.player)
        names = QVBoxLayout()
        names.setSpacing(3)
        names.addStretch()
        self.name = _label(size=26, weight=600)
        self.name.setWordWrap(True)
        self.family = _label(size=15, weight=500)
        self.generation = _label(size=13, color=_SECONDARY)
        for label in (self.name, self.family, self.generation):
            names.addWidget(label)
        names.addStretch()
        header.addLayout(names, 1)
        layout.addLayout(header)
        storage, body = _panel()
        body.setContentsMargins(17, 15, 17, 15)
        body.setSpacing(12)
        heading = QHBoxLayout()
        heading.addWidget(_label('Storage', 15, weight=600))
        heading.addStretch()
        self.used = _label(color=_SECONDARY)
        heading.addWidget(self.used)
        body.addLayout(heading)
        self.bar = StorageBar()
        body.addWidget(self.bar)
        legend = QHBoxLayout()
        legend.setSpacing(6)
        self.legend = {}
        for key, color in (('Used', _FILL), ('System', _SYSTEM), ('Free', '#858792')):
            group = QWidget()
            group.setStyleSheet("background: transparent;")
            fields = QHBoxLayout(group)
            fields.setContentsMargins(0, 0, 8, 0)
            fields.setSpacing(5)
            legend.addWidget(group)
            dot = _label()
            dot.setFixedSize(10, 10)
            dot.setStyleSheet(f'background: {color}; border-radius: 5px;')
            fields.addWidget(dot)
            self.legend[key] = _label(size=12, color=theme.TEXT)
            fields.addWidget(self.legend[key])
        legend.addStretch()
        self.filesystem = _label(size=12, color=_SECONDARY)
        self.legend_layout = legend
        legend.addWidget(self.filesystem)
        body.addLayout(legend)
        self.storage_layout = body
        layout.addWidget(storage)
        self.groups = QGridLayout()
        self.groups.setSpacing(20)
        self.device = FactGroup('Device', ('Model', 'iPod firmware', 'DAC / codec', 'Serial number'))
        self.library = FactGroup('Library', ('Managed tracks', 'iTunes tracks', 'Rockbox-only tracks',
                                             'Managed playlists', 'User playlists', 'Smart playlists'))
        self.groups.addWidget(self.device, 0, 0)
        self.groups.addWidget(self.library, 0, 1)
        self.groups.setColumnStretch(0, 1)
        self.groups.setColumnStretch(1, 1)
        layout.addLayout(self.groups)
        self.audio = FactGroup('Supported audio', ('iTunes', 'Rockbox'), icons=('itunes', 'rockbox'))
        layout.addWidget(self.audio)
        self.message = ""
        self.notice = _label(color=theme.TEXT)
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)

    def set_accent(self, color):
        self.player.setPixmap(_icon('player', color).pixmap())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.content.setFixedWidth(max(0, min(780, self.viewport().width() - 48)))
        if self.viewport().width() < 565:
            if self.legend_layout.indexOf(self.filesystem) >= 0:
                self.storage_layout.addWidget(self.filesystem)
        elif self.storage_layout.indexOf(self.filesystem) >= 0:
            self.legend_layout.addWidget(self.filesystem)
        compact = self.viewport().width() < 725
        if self.groups.itemAtPosition(0, 1) is not None and compact:
            self.groups.addWidget(self.library, 1, 0)
            self.groups.setColumnStretch(1, 0)
        elif self.groups.itemAtPosition(1, 0) is not None and not compact:
            self.groups.addWidget(self.library, 0, 1)
            self.groups.setColumnStretch(1, 1)

    def set_storage(self, snapshot, sizes):
        capacity = snapshot.capacity_bytes
        free = snapshot.free_bytes
        total, caption = ipod_capacity(capacity)
        # Round the endpoints before subtracting so the three labels balance.
        def tenths(value):
            return (value + 50_000_000) // 100_000_000

        system = total - capacity
        used = sizes['Used']
        if system:
            used_tenths = max(0, tenths(total) - tenths(free))
            used = f'{used_tenths / 10:,.1f} GB'
        self.used.setText(f"{used} of {caption} used")
        self.bar.fraction = max(0, min(1, (capacity - free) / total)) if total else 0
        self.bar.system_fraction = system / total if total else 0
        system_tenths = tenths(total) - tenths(capacity)
        self.legend['System'].parentWidget().setVisible(system_tenths > 0)
        self.legend['System'].setText(f'System  {system_tenths / 10:.1f} GB')
        self.legend['System'].setToolTip('Estimated difference between nominal capacity and formatted volume size')
        self.bar.setToolTip(f'{max(0, capacity - free):,} of {capacity:,} bytes used')
        self.bar.setAccessibleName(self.used.text())
        self.bar.update()
        for key in ('Used', 'Free'):
            label = self.legend[key]
            label.setText(f'{key}  {sizes[key]}')
            label.setToolTip(f'{free if key == "Free" else max(0, capacity - free):,} bytes')
        self.used.setToolTip(f'{capacity:,} bytes')
        self.filesystem.setText(snapshot.filesystem or 'Unknown')

    def present(self, snapshot, identity, library, sizes, dual, message):
        self.name.setText(snapshot.volume_name)
        self.family.setText(snapshot.family)
        self.generation.setText(snapshot.generation)
        self.set_storage(snapshot, sizes)
        self.device.present(identity)
        self.library.present(library)
        formats = {'iTunes': 'MP3, WAV (16-bit PCM, 44.1 kHz, stereo)'}
        if dual:
            formats['Rockbox'] = 'MP3, WAV, AIFF, FLAC, M4A'
        self.audio.present(formats)
        self.message = message
        self.set_pending({})

    def set_pending(self, rows):
        lines = [self.message] if self.message else []
        lines.extend(f'{caption}  {value}' for caption, value in rows.items())
        self.notice.setText('\n'.join(lines))
        self.notice.setVisible(bool(lines))

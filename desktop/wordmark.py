"""User-supplied vector wordmark in the original 270 × 55 header footprint."""
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget

from . import theme


def wordmark_source() -> bytes:
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    return (root / 'assets/soundbox-wordmark.svg').read_bytes()


def renderable_wordmark(source: bytes, accent=None) -> QByteArray:
    """Resolve unsupported web CSS using the SVG's authored fallback fills."""
    svg = ET.fromstring(source)
    for child in list(svg):
        if child.tag.rsplit('}', 1)[-1] == 'style':
            svg.remove(child)
        elif accent is not None:
            if child.get('id') == 'box':
                child.set('fill', accent)
            elif child.get('id') == 'box-shine':
                child.set('stroke', accent)
            elif child.get('id') == 'sound':
                child.set('fill', '#ffffff')
    return QByteArray(ET.tostring(svg))


class Wordmark(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SoundboxWordmark")
        self.setAccessibleName("SoundBox")
        self.setFixedSize(270, 55)
        self._source = wordmark_source()
        self.renderer = QSvgRenderer(self)
        self.set_accent(theme.PURPLE)

    def set_accent(self, color):
        if getattr(self, '_accent', None) == color:
            return
        if not self.renderer.load(renderable_wordmark(self._source, color)):
            raise ValueError('SoundBox wordmark SVG could not be loaded')
        self.renderer.setViewBox(self.renderer.boundsOnElement('outline'))
        self.renderer.setAspectRatioMode(Qt.IgnoreAspectRatio)
        self._accent = color
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        self.renderer.render(painter, QRectF(self.rect()))
        painter.end()

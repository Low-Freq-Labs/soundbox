"""Manual cover-art picker: a thumbnail grid of SoundCloud candidates for one
track (the human judges — no confidence gate, unlike the auto-matcher), plus
paste-a-URL and choose-a-file escape hatches for the truly unfindable.

The dialog only CHOOSES; the caller does the real fetch/store (through
ArtCache.store_ok, which normalizes everything to Rockbox-safe baseline JPEG).
`choice` after exec():
    {"kind": "thumb", "cand": {title, uploader, thumb, url, ...}}
    {"kind": "page",  "url": str}
    {"kind": "file",  "path": str}
    None = cancelled
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)

from soundbox.art_sources import art_source_key
from soundbox.providers import ArtworkProvider, provider_operation
from .task_owner import TaskOwner

_COLS = 4
_THUMB = 150  # grid icon size; we download the light t200 variant for the grid


class _CoverScroll(QScrollArea):
    resized = Signal(int)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit(self.viewport().width())


class _CandidateSearch(QThread):
    """Searches SoundCloud and streams (candidate, small-thumb bytes) results.
    Network stays off the UI thread; pixmaps are built in the GUI-side slot."""
    found = Signal(dict, bytes)
    done = Signal(int)  # how many results total

    def __init__(self, artist: str, title: str, provider: ArtworkProvider, *, limit=None,
                 accept_preview=None):
        super().__init__()
        self.provider = provider
        self.artist = artist
        self.title = title
        self._stop = False
        self.limit = limit
        self.accept_preview = accept_preview

    def stop(self):
        self._stop = True

    def _preview(self, candidate):
        if self._stop:
            return None
        try:
            with provider_operation(self.provider, lambda: self._stop, timeout=10):
                return self.provider.preview_image(candidate)
        except Exception:
            return None

    def _picker(self):
        sources, thumbnails = set(), set()
        count = 0
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="cover-preview") as pool:
            def show_batch(candidates):
                nonlocal count
                jobs = {}
                for candidate in candidates:
                    if self._stop or count + len(jobs) >= 12:
                        break
                    source = art_source_key(candidate.get("url") or "")
                    thumb = candidate.get("thumb")
                    if source in sources or thumb in thumbnails:
                        continue
                    if source:
                        sources.add(source)
                    if thumb:
                        thumbnails.add(thumb)
                    jobs[pool.submit(self._preview, candidate)] = candidate
                for job in as_completed(jobs):
                    if self._stop:
                        return
                    if image := job.result():
                        self.found.emit(jobs[job], bytes(image))
                        count += 1

            try:
                with provider_operation(self.provider, lambda: self._stop, timeout=25):
                    stream = getattr(self.provider, "picker_candidates", None)
                    if callable(stream):
                        stream(self.artist, self.title, show_batch, lambda: self._stop or count >= 12)
                    else:
                        show_batch(self.provider.search_candidates(self.artist, self.title))
            except Exception:
                pass  # Preserve earlier batches and the local file/URL choices.
        if not self._stop:
            self.done.emit(count)

    def run(self):
        if self._stop:
            return
        if self.accept_preview is None and self.limit is None:
            return self._picker()
        try:
            with provider_operation(self.provider,lambda:self._stop):
                cands = self.provider.search_candidates(self.artist, self.title)
        except Exception:  # noqa: BLE001 — offline/blocked: URL + file still work
            cands = []
        n = 0
        for c in cands[:self.limit]:
            if self._stop:
                break
            try:
                with provider_operation(self.provider,lambda:self._stop):
                    got = self.provider.preview_image(c)
            except Exception:  # provider failures leave the local picker usable
                got = None
            if self._stop:
                break
            if got:
                if self.accept_preview is not None:
                    c, got = deepcopy(c), bytes(got)
                    if not self.accept_preview(c, got):
                        continue
                if self._stop:
                    break
                n += 1
                self.found.emit(c, got)
        if not self._stop:
            self.done.emit(n)


class ArtPickerDialog(QDialog):
    def __init__(self, artist: str, title: str, parent=None, *,
                 provider: ArtworkProvider | None = None):
        super().__init__(parent)
        self.setWindowTitle("Choose cover art")
        self.resize(810, 620)
        self._columns = _COLS
        self._buttons = []
        self.provider = provider
        self.choice: dict | None = None
        self._count = 0

        v = QVBoxLayout(self)
        head = QLabel(f"Cover art for:  {title}")
        head.setTextFormat(Qt.PlainText)
        head.setWordWrap(True)
        v.addWidget(head)

        self.status = QLabel("Searching SoundCloud…")
        v.addWidget(self.status)

        grid_host = QWidget()
        self.grid = QGridLayout(grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(8)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        scroll = _CoverScroll()
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.resized.connect(self._reflow)
        scroll.setWidgetResizable(True)
        scroll.setWidget(grid_host)
        v.addWidget(scroll, 1)

        # Escape hatches: a pasted SoundCloud URL, or any local image file.
        row = QHBoxLayout()
        self.url_edit = QLineEdit()
        # A TRACK url yields its cover; an ARTIST PROFILE url yields the avatar —
        # the escape hatch when an uploader's exclusive carries junk cover art.
        self.url_edit.setPlaceholderText(
            "Paste a SoundCloud URL — track = its cover, artist profile = avatar…")
        self.url_edit.returnPressed.connect(self._use_url)
        row.addWidget(self.url_edit, 1)
        use = QPushButton("Use URL")
        use.clicked.connect(self._use_url)
        row.addWidget(use)
        pick = QPushButton("Choose image file…")
        pick.clicked.connect(self._use_file)
        row.addWidget(pick)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        v.addLayout(row)

        self._tasks = TaskOwner(self)
        self._worker = None
        if provider is not None:
            self._worker = _CandidateSearch(artist, title, provider)
            self._worker.found.connect(self._add_candidate)
            self._worker.done.connect(self._search_done)
            if not self._tasks.start(self._worker):
                self.status.setText("Search could not start. Choose an image file or paste a URL.")
        else:
            self.status.setText("Choose an image from your Mac.")
            scroll.hide()
            self.url_edit.hide()
            use.hide()
            self.resize(620, 160)

    def shutdown(self):
        """Keep events alive until the exact search worker has retired."""
        self._tasks.drain()

    def done(self, result):
        self._tasks.stop()
        super().done(result)

    def closeEvent(self, ev):
        self._tasks.stop()
        super().closeEvent(ev)

    def _reflow(self, width):
        gap = self.grid.spacing()
        columns = max(1, min(_COLS, (width + gap) // (_THUMB + 20 + gap)))
        if columns == self._columns:
            return
        self._columns = columns
        for index, button in enumerate(self._buttons):
            self.grid.addWidget(button, *divmod(index, columns))

    def _add_candidate(self, cand: dict, img: bytes):
        if self._tasks.stopping:
            return
        pm = QPixmap()
        if not pm.loadFromData(img):
            return
        btn = QToolButton()
        btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        btn.setIcon(QIcon(pm))
        btn.setIconSize(QSize(_THUMB, _THUMB))
        btn.setFixedSize(_THUMB + 20, _THUMB + 52)
        t, u = cand["title"], cand["uploader"]
        btn.setText(btn.fontMetrics().elidedText(t, Qt.ElideRight, _THUMB).replace("&", "&&"))
        liked = "Liked on SoundCloud\n" if cand.get("liked") else ""
        btn.setToolTip(f"{liked}{t}\nby {u}\n{cand['url']}")
        btn.clicked.connect(lambda _=False, c=cand: self._use_thumb(c))
        self._buttons.append(btn)
        self.grid.addWidget(btn, *divmod(self._count, self._columns))
        self._count += 1
        self.status.setText(f"{self._count} result(s) — click one, or use a URL/file below")

    def _search_done(self, n: int):
        if self._tasks.stopping:
            return
        if not self._count:
            self.status.setText("No SoundCloud results — paste a track URL or choose a file.")

    def _use_thumb(self, cand: dict):
        if self.provider is None:
            return
        self.choice = {"kind": "thumb", "cand": cand}
        self.accept()

    def _use_url(self):
        if self.provider is None:
            return
        url = self.url_edit.text().strip()
        if url:
            self.choice = {"kind": "page", "url": url}
            self.accept()

    def _use_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose cover image", "", "Images (*.jpg *.jpeg *.png *.webp *.bmp)")
        if path:
            self.choice = {"kind": "file", "path": path}
            self.accept()

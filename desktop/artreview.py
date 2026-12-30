"""Human artwork review. Searches/previews never publish canonical artwork."""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
import io
from pathlib import Path
from collections import deque
from dataclasses import dataclass, replace
from functools import cached_property
from threading import Lock, Event

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap, QPainter, QColor
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QSplitter, QTabBar, QVBoxLayout, QWidget,
    QStackedWidget,
)
from .choices import ComboBox as QComboBox, Menu as QMenu

from soundbox.art_sources import account_name, excluded_source, same_art_source, profile_source
from soundbox.artwork import ArtResult, CoverSnapshot
from soundbox.metadata import UNKNOWN_ARTIST
from soundbox.art_review_scan import ReviewScanStore, context_stamp
from soundbox.providers import provider_operation
from .artpicker import ArtPickerDialog, _CandidateSearch
from .task_owner import TaskOwner
from .image_decode import read_image
from . import theme


def _unknown(artist):
    return not artist or artist == UNKNOWN_ARTIST


def _art_sample(data):
    """Exact original RGB/fit operation, detached as immutable worker input."""
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(data)) as image:
            return ImageOps.fit(image.convert("RGB"), (64, 64),
                                method=Image.Resampling.LANCZOS).tobytes()
    except (OSError, ValueError):
        return None


def _same_samples(original, preview):
    if original is None or preview is None:
        return False
    from PIL import Image, ImageChops, ImageStat, ImageFilter
    a = Image.frombytes("RGB", (64, 64), original)
    b = Image.frombytes("RGB", (64, 64), preview)
    if sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3 <= 3:
        return True
    # Preserve the original coarse layout/colour and correlation thresholds.
    a = a.resize((32, 32), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(1))
    b = b.resize((32, 32), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(1))
    if sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3 > 8:
        return False
    x, y = list(a.convert("L").get_flattened_data()), list(b.convert("L").get_flattened_data())
    mx, my = sum(x) / len(x), sum(y) / len(y)
    vx, vy = sum((v - mx) ** 2 for v in x), sum((v - my) ** 2 for v in y)
    if not vx or not vy:
        return False
    correlation = sum((u - mx) * (v - my) for u, v in zip(x, y)) / (vx * vy) ** .5
    return correlation >= .985


def _same_art(original, preview):
    """Omit effectively identical art, including different CDN image sizes."""
    return _same_samples(_art_sample(original), _art_sample(preview))


def _usable(candidate, snapshot, exclusions):
    return ((candidate.get("score", 0) >= .8 or candidate.get("possible") and candidate.get("score", 0) >= .65) and
            not excluded_source(candidate.get("uploader", ""), candidate.get("url", ""),
                                excluded_accounts=exclusions) and
            not same_art_source(candidate.get("url", ""), snapshot.entry.get("src", "")))


def _alternative(provider, artist, title, snapshot, candidate):
    policy = getattr(provider, "review_alternative", None)
    return not callable(policy) or policy(artist, title, snapshot.entry.get("src", ""), candidate)


class _PreviewComparison:
    """One worker's exact selected original, reused across its small previews."""
    def __init__(self, snapshot, exclusions, previous=None):
        self.snapshot = snapshot
        self.exclusions = tuple(exclusions)
        if previous is not None and previous.snapshot is snapshot and 'original' in vars(previous):
            self.original = previous.original

    @cached_property
    def original(self):
        return _art_sample(self.snapshot.data)

    def __call__(self, candidate, data):
        if len(data) > 512 * 1024 or not _usable(candidate, self.snapshot, self.exclusions):
            return False
        # An unreadable current image must not prevent choosing valid repair art.
        return not _same_samples(self.original, _art_sample(data))


class _ReviewScan(QThread):
    """Full-library, resumable checks. Metadata persists; previews stay bounded."""
    scanned = Signal(str, object)
    progress = Signal(int, int)
    restored = Signal(int, int, int, int)
    DELAY = .6  # only new online checks; resume/Keep/cache hits never sleep

    def __init__(self, cache, provider, rows, *, fresh=False, online=False):
        super().__init__()
        self.cache, self.provider, self.rows = cache, provider, rows
        self._stop = False
        self._cancel = Event()
        self.fresh = fresh
        self.online = online or fresh
        self.likes = None
        self.error = ""
        self.reused = self.kept = self.failed = self.policy_skips = 0
        self._pending = deque()
        self._priority = None
        self._lock = Lock()

    def stop(self):
        self._stop = True
        self._cancel.set()

    def prioritize(self, tid):
        with self._lock:
            self._priority = tid
            for row in self._pending:
                if row[0] == tid:
                    self._pending.remove(row)
                    self._pending.appendleft(row)
                    break

    def run(self):
        store = None
        try:
            store = ReviewScanStore(self.cache.root.parent / "art_review_scan")
            if self.fresh:
                store.invalidate()
            prepare = getattr(self.provider, "prepare_liked_review", None)
            if not self.online and callable(prepare):
                self.likes = prepare(lambda: self._stop)
            self._run_checks(store)
        except Exception as exc:
            self.error = str(exc)
        finally:
            if store is not None:
                store.close()

    def _saved_check(self, row, store, kept):
        tid, artist, title, _ = row
        snapshot = self.cache.review_snapshot(tid)
        exclusions = self.cache.source_exclusions()
        stamp = context_stamp(snapshot.entry, snapshot.digest, artist, title, exclusions)
        baseline = dict(entry=snapshot.entry, digest=snapshot.digest)
        decision = dict(**baseline, artist=artist, title=title)
        result = None
        if snapshot.entry.get("review_default"):
            result = dict(**baseline, choices=[], skipped="default")
        elif self.cache.source_excluded(tid):
            self.policy_skips += 1
            result = dict(**baseline, choices=[], skipped="excluded")
        elif kept.get(tid) == decision:
            self.kept += 1
            result = dict(**baseline, choices=[], skipped="kept")
        elif _unknown(artist):
            result = dict(**baseline, choices=[], offer_default=bool(self.cache.default_photos()))
        else:
            cached = store.get(tid, stamp)
            if cached is not None:
                self.reused += 1
            if self.likes is not None or cached is not None:
                # Combine a fresh local lookup and saved public alternatives. Never
                # record a local miss as a completed online search.
                candidates = self.likes(artist, title) if self.likes is not None else []
                if cached:
                    candidates.extend(c for c in cached["candidates"]
                                      if self.likes is None or not c.get("liked"))
                choices = []
                for candidate in candidates:
                    if not _usable(candidate, snapshot, exclusions):
                        continue
                    if not _alternative(self.provider, artist, title, snapshot, candidate):
                        continue
                    if any(same_art_source(candidate["url"], c["url"]) for c, _ in choices):
                        continue
                    preview = store.preview_get(candidate) or b""
                    if self.likes is not None and preview and _same_art(snapshot.data, preview):
                        continue
                    choices.append((candidate, preview))
                result = dict(**baseline, choices=choices, reused=True)
        return result, snapshot, exclusions, stamp

    def _run_checks(self, store):
        # Restore ALL exact saved contexts before any potentially slow search.
        # Otherwise a new first row can block ready comparisons later in the list.
        kept = self.cache.kept_covers()
        pending = []
        for number, row in enumerate(self.rows, 1):
            if self.likes is not None and number % 50 == 0:
                self.progress.emit(number, len(self.rows))
            if self._stop:
                return
            try:
                result, _, _, _ = self._saved_check(row, store, kept)
            except Exception as exc:
                self.failed += 1
                result = dict(error=str(exc))
            if result is None:
                pending.append(row)
            else:
                self.scanned.emit(row[0], result)
        if self._stop:
            return
        with self._lock:
            self._pending = deque(pending)
            priority = self._priority
        self.prioritize(priority)
        self.restored.emit(self.reused, self.kept, self.policy_skips, len(pending))
        self.progress.emit(0, len(pending))
        i = 0
        consecutive_failures = 0
        while not self._stop:
            with self._lock:
                if not self._pending:
                    break
                row = self._pending.popleft()
            tid, artist, title, _ = row
            i += 1
            try:
                online = False
                # Recheck current decisions/bytes: a Keep or Replace made while
                # restoration/search was running must not trigger another lookup.
                result, snapshot, exclusions, stamp = self._saved_check(row, store, self.cache.kept_covers())
                if result is None:
                    online = True
                    with provider_operation(self.provider,lambda:self._stop):
                        result = self._check_track(snapshot, exclusions, artist, title)
                    if self._stop:
                        break
                    store.put(tid, stamp, dict(candidates=[c for c, _ in result["choices"]]))
                    for candidate, preview in result["choices"]:
                        store.preview_put(candidate, preview)
            except Exception as exc:
                self.failed += 1
                result = dict(error=str(exc))
            consecutive_failures = consecutive_failures + 1 if "error" in result else 0
            if self._stop:
                break
            self.scanned.emit(tid, result)
            self.progress.emit(i, len(pending))
            if consecutive_failures >= 5:
                self.error = "Artwork search is unavailable after five consecutive failures. Completed checks are saved; resume to retry."
                break
            if online:
                self._cancel.wait(self.DELAY if "error" not in result else max(self.DELAY, 2))

    def _check_track(self, snapshot, exclusions, artist, title):
        choices = []
        compare = _PreviewComparison(snapshot, exclusions)
        for candidate in self.provider.search_candidates(artist, title)[:12]:
            if self._stop:
                break
            if not _usable(candidate, snapshot, exclusions):
                continue
            if not _alternative(self.provider, artist, title, snapshot, candidate):
                continue
            preview = self.provider.preview_image(candidate)
            if preview and compare(candidate, preview):
                choices.append((candidate, preview))
                break
        return dict(entry=snapshot.entry, digest=snapshot.digest, choices=choices)


class _ReviewPreview(QThread):
    found = Signal(dict, bytes)

    def __init__(self, provider, candidates, preview_root=None, *, accept_preview=None):
        super().__init__()
        self.provider, self.candidates = provider, deepcopy(candidates)
        self.accept_preview = accept_preview
        self._stop = False
        self.preview_root = preview_root
        self.filtered = 0
        self.error = ""

    def stop(self):
        self._stop = True

    def run(self):
        store = None
        try:
            if self.preview_root is not None:
                store = ReviewScanStore(self.preview_root)
            for candidate in self.candidates[:12]:
                if self._stop:
                    break
                try:
                    data = store.preview_get(candidate) if store else None
                    if not data:
                        with provider_operation(self.provider,lambda:self._stop):
                            data = self.provider.preview_image(candidate)
                        if data and store and not self._stop:
                            store.preview_put(candidate, data)
                except Exception:
                    continue
                if data and not self._stop:
                    data = bytes(data)
                    if self.accept_preview is not None and not self.accept_preview(candidate, data):
                        self.filtered += 1
                    elif not self._stop:
                        self.found.emit(candidate, data)
        except Exception as exc:
            self.error = str(exc)
        finally:
            if store is not None:
                store.close()


@dataclass(frozen=True)
class _CachedChoices:
    entry: dict
    digest: str
    choices: tuple


@dataclass(frozen=True)
class _CoverSelection:
    generation: int
    row: tuple
    cache: object
    artwork: object
    snapshot: CoverSnapshot
    exclusions: tuple = ()
    cached: _CachedChoices | None = None


class _ReviewCover(QThread):
    """Decode exactly the captured bytes; GUI retains pixmap conversion/scaling."""
    def __init__(self, selection, *, image=None, comparison=None):
        super().__init__()
        self.selection = selection
        self.image = QImage(image) if image is not None else QImage()
        self._decoded = image is not None
        self.comparison = comparison
        self.choices = None
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        if self._stop or self.isInterruptionRequested():
            return
        _ = self.selection.snapshot.digest
        if self._stop or self.isInterruptionRequested():
            return
        # Managed defaults have no stored cover. The GUI resolves the pool photo.
        if not self._decoded and self.selection.snapshot.data:
            image = read_image(self.selection.snapshot.data)
            if self._stop or self.isInterruptionRequested():
                return
            self.image = image
        selected = self.selection
        cached = selected.cached
        if cached is not None and cached.entry == selected.snapshot.entry and cached.digest == selected.snapshot.digest:
            self.comparison = _PreviewComparison(selected.snapshot, selected.exclusions, self.comparison)
            choices = []
            for candidate, data in cached.choices:
                if self._stop or self.isInterruptionRequested():
                    return
                if self.comparison(candidate, data):
                    choices.append((candidate, data))
            self.choices = tuple(choices)


class _Spinner(QWidget):
    def __init__(self, size=44):
        super().__init__()
        self.setFixedSize(size, size)
        self._step = 0
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._advance)

    def set_running(self, running):
        self._timer.start() if running else self._timer.stop()
        self.setVisible(running)

    def _advance(self):
        self._step = (self._step + 1) % 12
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(self.width()/2, self.height()/2)
        radius = self.width() * .33
        dot = self.width() * .055
        painter.setPen(Qt.NoPen)
        for i in range(12):
            color = QColor(theme.PURPLE_LIGHT)
            color.setAlpha(40 + ((i - self._step) % 12) * 19)
            painter.setBrush(color)
            painter.drawEllipse(int(radius), int(-dot), max(2,int(dot*2)), max(2,int(dot*2)))
            painter.rotate(30)


class _ReviewFetch(QThread):
    def __init__(self, provider, candidate):
        super().__init__()
        self.provider, self.candidate = provider, candidate
        self.result = None
        self.error = ""
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        if self._stop:
            return
        try:
            c = self.candidate
            if c.get("kind") == "file":
                path = Path(c["path"])
                if path.stat().st_size > 6 * 1024**2:
                    raise ValueError("Choose an image smaller than 6 MB")
                result = ArtResult(path.read_bytes(), "image/png" if path.suffix.lower() == ".png" else "image/jpeg",
                                   1, path.as_uri(), path.name)
            elif c.get("kind") == "artist-profile":
                fetch = getattr(self.provider, "fetch_profile_art", None)
                with provider_operation(self.provider,lambda:self._stop):
                    result = fetch(c["artist"]) if callable(fetch) else None
                if result is not None and (not profile_source(result.source_url) or result.confidence < .9):
                    raise ValueError("A matching artist profile could not be verified")
            elif c.get("kind") == "page":
                with provider_operation(self.provider,lambda:self._stop):
                    result = self.provider.fetch_by_url(c["url"])
            else:
                with provider_operation(self.provider,lambda:self._stop):
                    result = self.provider.fetch_thumb(c["thumb"], c["url"], c["title"])
            if not self._stop:
                self.result = result
        except Exception as exc:
            self.error = str(exc)


def _launch_failed(worker):
    # TaskOwner retires a refused launch with the exception in result.
    return isinstance(getattr(worker, "result", None), Exception)


class ArtReviewDialog(QDialog):
    changed = Signal(str)
    exclusions_changed = Signal()

    def __init__(self, cache, rows, parent=None, *, provider=None, player=None, play_track=None):
        """rows: (track ID, effective artist, effective title, provenance label)."""
        super().__init__(parent)
        self.cache, self.provider = cache, provider
        self._tasks = TaskOwner(self)
        self._busy = False
        self._worker = None
        self._prepare_worker = None
        self._preparing = False
        self._last_changed = None
        self._default_preview = None
        self._generation = 0
        self._cover_generation = 0
        self._cover_worker = None
        self._cover_pending = None
        self._cached = OrderedDict()
        self._metadata = {}
        self._checked = set()
        self._dismissed = set()
        self._advance_after = None
        self._rows = {row[0]: row for row in rows}
        self._suggested = set()
        self._targets = set(self._rows)  # every cover in All, regardless of origin/confidence
        self._failures = 0
        self._last_progress = (0, len(rows))
        self._saved_count = self._reviewed_count = 0
        self._snapshot = None
        self._row = None
        self.setWindowTitle("Review cover artwork")
        self.resize(1140, 760)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._views = QStackedWidget()
        outer.addWidget(self._views)
        self._loading_page = QWidget()
        loading = QVBoxLayout(self._loading_page)
        loading.addStretch()
        self._loading_spinner = _Spinner(64)
        loading.addWidget(self._loading_spinner, 0, Qt.AlignCenter)
        loading.addWidget(QLabel("Preparing cover suggestions…"), 0, Qt.AlignCenter)
        self._loading_progress = QLabel(f"Checking your whole library · {len(rows):,} covers")
        loading.addWidget(self._loading_progress, 0, Qt.AlignCenter)
        loading.addWidget(QLabel("Your covers stay unchanged. Completed checks are saved."), 0, Qt.AlignCenter)
        browse_loading = QPushButton("Browse All while checking")
        browse_loading.clicked.connect(lambda: self.tabs.setCurrentIndex(1))
        loading.addWidget(browse_loading, 0, Qt.AlignCenter)
        loading.addStretch()
        close_loading = QPushButton("Close")
        close_loading.clicked.connect(self.reject)
        loading.addWidget(close_loading, 0, Qt.AlignRight)
        self._views.addWidget(self._loading_page)
        self._review_page = QWidget()
        self._views.addWidget(self._review_page)
        layout = QVBoxLayout(self._review_page)
        intro = QLabel("Compare prepared suggestions. Keep your cover, replace it, or move to the next track.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        running = QHBoxLayout()
        self._inline_spinner = _Spinner(20)
        self._library_progress = QLabel()
        running.addWidget(self._inline_spinner)
        running.addWidget(self._library_progress, 1)
        layout.addLayout(running)
        self.tabs = QTabBar()
        self.tabs.setObjectName("ReviewTabs")
        self.tabs.setDrawBase(False)
        self.tabs.setDocumentMode(True)
        self.tabs.addTab("Suggested")
        self.tabs.addTab("All")
        layout.addWidget(self.tabs, 0, Qt.AlignLeft)
        split = QSplitter()
        layout.addWidget(split, 1)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 12, 0)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Find artist or title…")
        self.filter.textChanged.connect(self._browse_filter)
        lv.addWidget(self.filter)
        self.tracks = QListWidget()
        self.tracks.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tracks.setTextElideMode(Qt.ElideRight)
        lv.addWidget(self.tracks, 1)
        self.count = QLabel()
        self.count.setWordWrap(True)
        lv.addWidget(self.count)
        self.scan = QPushButton("Prepare suggestions")
        self.scan.clicked.connect(self._scan)
        self.scan.hide()
        self.stop_scan = QPushButton("Stop checking")
        self.stop_scan.clicked.connect(self._stop_scan)
        self.stop_scan.hide()
        lv.addWidget(self.stop_scan)
        # Keep the Python wrappers alive until Qt has removed the underlying
        # items. Delayed dialog teardown can otherwise recycle their addresses.
        self._track_items = []
        self._candidate_items = []
        for row in rows:
            item = QListWidgetItem(row[2])
            item.setData(Qt.UserRole, row)
            item.setToolTip(row[2])
            self._track_items.append(item)
            self.tracks.addItem(item)
        split.addWidget(left)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        rv.addWidget(self.title)
        images = QHBoxLayout()
        self.current = self._image_panel(images, "Current cover")
        self.proposed = self._image_panel(images, "Suggested cover")
        rv.addLayout(images)
        self.source = QLabel()
        self.source.setWordWrap(True)
        self.source.setTextFormat(Qt.PlainText)
        self.source.setTextInteractionFlags(Qt.TextSelectableByMouse)
        rv.addWidget(self.source)
        self.find = QPushButton("Check again")
        self.find.clicked.connect(self._search)
        self.find.hide()
        self.candidates = QListWidget(self)
        self.candidates.setIconSize(QSize(64, 64))
        self.candidates.currentItemChanged.connect(self._candidate_selected)
        self.candidates.hide()
        self.options = QComboBox()
        self.options.setMinimumContentsLength(15)
        self.options.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.options.currentIndexChanged.connect(self.candidates.setCurrentRow)
        self.options.hide()
        rv.addWidget(self.options)
        self.evidence = QLabel()
        self.evidence.setTextFormat(Qt.PlainText)
        self.evidence.setWordWrap(True)
        self.evidence.setTextInteractionFlags(Qt.TextSelectableByMouse)
        rv.addWidget(self.evidence)
        rv.addStretch(1)
        actions = QHBoxLayout()
        self.undo = QPushButton("Undo review change")
        self.undo.clicked.connect(self._undo)
        self.undo.hide()
        from .reviewplayer import ReviewPlayer
        self.audition = ReviewPlayer(player=player, start=play_track)
        actions.addWidget(self.audition, 1)
        self.keep = QPushButton("Keep")
        self.keep.clicked.connect(self._keep)
        actions.addWidget(self.keep)
        self.use = QPushButton("Replace")
        self.use.setAutoDefault(False)
        self.use.clicked.connect(self._approve)
        actions.addWidget(self.use)
        self.next = QPushButton("Next")
        self.next.clicked.connect(self._next)
        actions.addWidget(self.next)
        rv.addLayout(actions)
        split.addWidget(right)
        split.setSizes([370, 740])
        self.status = QLabel("Select a track to review. Searching and closing keep all artwork unchanged.")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        foot = QHBoxLayout()
        note = QLabel("Originals stay recoverable. More contains artist pictures and manual artwork choices.")
        note.setWordWrap(True)
        foot.addWidget(note, 1)
        foot.addWidget(self.undo)
        self.more = QPushButton("More…")
        self.more.setObjectName("ReviewMoreButton")
        self.more.setAutoDefault(False)
        menu = QMenu(self.more)
        self._choose_action = menu.addAction("Choose another cover…", self._choose_other)
        self._profile_action = menu.addAction("Use artist profile…", self._use_profile)
        self._refresh_action = menu.addAction("Refresh this comparison", self._search)
        self._resume_action = menu.addAction("Check remaining covers online", lambda: self._scan(online=True))
        self._rescan_action = menu.addAction("Recheck whole library online", lambda: self._scan(fresh=True))
        self._stop_action = menu.addAction("Stop preparing comparisons", self._stop_scan)
        self._exclude_action = menu.addAction("Exclude Uploader…", self._manage_exclusions)
        self.more.setMenu(menu)
        foot.addWidget(self.more)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        foot.addWidget(close)
        layout.addLayout(foot)
        self._empty_page = QWidget()
        empty = QVBoxLayout(self._empty_page)
        empty.addStretch()
        self._empty_title = QLabel("No new suggestions")
        self._empty_title.setAlignment(Qt.AlignCenter)
        empty.addWidget(self._empty_title)
        self._empty_detail = QLabel()
        self._empty_detail.setWordWrap(True)
        self._empty_detail.setAlignment(Qt.AlignCenter)
        empty.addWidget(self._empty_detail)
        browse_empty = QPushButton("Browse All covers")
        browse_empty.clicked.connect(lambda: self.tabs.setCurrentIndex(1))
        empty.addWidget(browse_empty, 0, Qt.AlignCenter)
        retry = QPushButton("Check remaining covers online")
        retry.setVisible(provider is not None)
        retry.clicked.connect(lambda: self._scan(online=True))
        empty.addWidget(retry, 0, Qt.AlignCenter)
        empty.addStretch()
        close_empty = QPushButton("Close")
        close_empty.clicked.connect(self.reject)
        empty.addWidget(close_empty, 0, Qt.AlignRight)
        self._views.addWidget(self._empty_page)
        self._list_refresh = QTimer(self)
        self._list_refresh.setSingleShot(True)
        self._list_refresh.setInterval(50)
        self._list_refresh.timeout.connect(self._filter)
        self.tracks.currentItemChanged.connect(self._selected)
        self.tabs.currentChanged.connect(self._browse_filter)
        self._filter()
        self._controls()
        if self._targets and (self.provider is not None or any(_unknown(row[1]) for row in rows)):
            self._loading_spinner.set_running(True)
            self._views.setCurrentWidget(self._loading_page)
            QTimer.singleShot(0, self._scan)
        else:
            self._inline_spinner.set_running(False)
            self._loading_spinner.set_running(False)
            self._show_empty("There are no existing covers to review." if not rows else
                             "No online artwork provider is connected. All keeps your existing covers available.")

    def _show_empty(self, detail):
        if self.tabs.currentIndex() == 1:
            return
        self._loading_spinner.set_running(False)
        self._empty_detail.setText(detail)
        self._views.setCurrentWidget(self._empty_page)

    def _reveal(self):
        if self._tasks.stopping or self._cover_worker is not None or self._cover_pending is not None:
            return
        self._loading_spinner.set_running(False)
        self._views.setCurrentWidget(self._review_page)

    def _reason(self, tid):
        entry = self.cache.index.get(tid, {})
        if excluded_source(url=entry.get("src", ""), excluded_accounts=self.cache.source_exclusions()):
            return "Excluded uploader — this existing cover needs a look"
        if entry.get("fallback") == "excluded-source":
            return ""  # intentional artist-profile default, not a cover-matching failure
        if entry.get("origin") == "auto":
            if self.cache._is_avatar(entry):
                return "Automatic artist picture — check for a track cover"
            if entry.get("conf", 1) < .8:
                return "Low-confidence automatic match"
        return ""

    @staticmethod
    def _image_panel(layout, title):
        box = QVBoxLayout()
        box.addWidget(QLabel(title), 0, Qt.AlignCenter)
        image = QLabel("—")
        image.setAlignment(Qt.AlignCenter)
        image.setMinimumSize(300, 300)
        image.setMaximumHeight(300)
        box.addWidget(image)
        layout.addLayout(box, 1)
        return image

    @staticmethod
    def _show_image(label, data):
        pix = QPixmap()
        pix.loadFromData(data)
        ArtReviewDialog._show_pixmap(label, pix)

    @staticmethod
    def _show_pixmap(label, pix):
        if not pix.isNull():
            ratio=label.devicePixelRatioF()
            pix=pix.scaled(round(300*ratio),round(300*ratio),Qt.KeepAspectRatio,Qt.SmoothTransformation)
            pix.setDevicePixelRatio(ratio)
            label.setPixmap(pix)
        else:
            label.setText('Artwork unavailable')

    def _browse_filter(self, *_):
        self._advance_after = None
        self._filter()

    def _filter(self, *_):
        text = self.filter.text()
        suggested = self._suggested - self._dismissed
        self.tabs.setTabText(0, f"Suggested ({len(suggested):,})")
        self.tabs.setTabText(1, f"All ({len(self._rows):,})")
        first, visible = None, 0
        for i in range(self.tracks.count()):
            item = self.tracks.item(i)
            row = item.data(Qt.UserRole)
            show = (self.tabs.currentIndex() == 1 or row[0] in suggested) and text.casefold() in (
                row[1] + " " + row[2]).casefold()
            item.setHidden(not show)
            if show:
                visible += 1
                if first is None and (self._advance_after is None or i > self._advance_after):
                    first = item
        self.count.setText(f"{visible:,} {'to look at' if self.tabs.currentIndex() == 0 else 'covers'} · "
                           f"{len(self._checked):,} completed · {self._reviewed_count:,} previously reviewed")
        current = self.tracks.currentItem()
        if current is None or current.isHidden():
            if first:
                self.tracks.setCurrentItem(first)
            else:
                self.tracks.setCurrentRow(-1)
        if self.tabs.currentIndex() == 1:
            self._reveal()
        elif not suggested:
            if self._preparing:
                self._loading_spinner.set_running(True)
                self._views.setCurrentWidget(self._loading_page)
            else:
                self._show_empty(f"{len(self._checked):,} covers checked. No unreviewed suggestions remain. "
                                 + (f"{self._failures:,} checks could not complete; resume to retry." if self._failures else
                                    "You can still browse every cover in All."))

    def eventFilter(self, watched, event):
        # Check before Qt selects a new row. A failure between press and
        # release must not start a second attempt from the same gesture.
        if (event.type() == QEvent.MouseButtonPress and watched is self.tracks.viewport()
                and event.button() == Qt.LeftButton and not self._tasks.stopping and not self._busy):
            item = self.tracks.itemAt(event.position().toPoint())
            if item is not None and item is self.tracks.currentItem():
                self._selected(item)
        return super().eventFilter(watched, event)

    def _selected(self, item, _old=None):
        self.tracks.viewport().removeEventFilter(self)
        row = tuple(item.data(Qt.UserRole)) if item else None
        if row == self._row:
            if self._cover_pending is not None:
                return  # only the newest row waits behind the one active decode
            if self._cover_worker is not None:
                selected = self._cover_worker.selection
                if selected.cache is self.cache and self.cache.selection_current(selected.artwork):
                    return  # newly scanned suggestions will be read on delivery
        self._generation += 1
        self._cover_generation += 1
        if isinstance(self._worker, (_CandidateSearch, _ReviewPreview)):
            self._worker.stop()
        self._snapshot = None
        previous_tid = self._row[0] if self._row else None
        self._row = row
        self._cover_pending = (self._cover_generation, row) if row else None
        if self._cover_worker is not None:
            self._cover_worker.stop()
        if item is not None:
            self._advance_after = None
        if (row[0] if row else None) != previous_tid:
            self.audition.set_track(None)
            if row is not None:
                self.status.setText("Preparing this comparison… Your current cover is unchanged.")
        self._controls()
        if row is None:
            self._clear_comparison()
        self._start_cover()

    def _clear_comparison(self):
        self._default_preview = None
        self.candidates.clear()
        self._candidate_items.clear()
        self.options.clear()
        self.options.hide()
        self.current.clear()
        self.proposed.setText("—")
        self.source.clear()
        self.title.clear()
        self.evidence.clear()

    def _cached_choices(self, tid):
        cached = self._cached.get(tid)
        if not cached:
            return None
        return _CachedChoices(deepcopy(cached.get('entry')), cached.get('digest'),
            tuple((deepcopy(candidate), bytes(data)) for candidate, data in cached.get('choices', ())))

    def _start_cover(self):
        if self._tasks.stopping or self._cover_worker is not None or self._cover_pending is None:
            return
        generation, row = self._cover_pending
        self._cover_pending = None
        try:
            artwork = self.cache.selection_token((row[0],))
            snapshot = self.cache.review_snapshot(row[0])
            if not self.cache.selection_current(artwork):
                raise ValueError("The cover changed. Select the track again.")
            selected = _CoverSelection(generation, row, self.cache, artwork, snapshot,
                tuple(self.cache.source_exclusions()), self._cached_choices(row[0]))
        except (OSError, ValueError) as exc:
            self._cover_failed(row, str(exc))
            return
        self._adopt_cover(selected)

    def _adopt_cover(self, selected, *, image=None, comparison=None):
        worker = _ReviewCover(selected, image=image, comparison=comparison)
        self._cover_worker = worker
        self._tasks.start(worker, self._cover_retired)

    def _cover_failed(self, row, message):
        self._snapshot = None
        self._clear_comparison()
        self.title.setText(row[2])
        self.title.setTextFormat(Qt.PlainText)
        self.current.setText("Artwork unavailable")
        self.status.setText(message)
        self._controls()
        self._reveal()

    def _cover_retired(self, worker):
        self._cover_worker = None
        selected = worker.selection
        try:
            if (not self._tasks.stopping and not worker._stop
                    and self._cover_generation == selected.generation and self._row == selected.row):
                if _launch_failed(worker):
                    # Only a refused launch needs a same-row retry. Ordinary
                    # cache failures keep the existing selection behavior.
                    self.tracks.viewport().installEventFilter(self)
                    self._cover_failed(selected.row, "Could not start loading the cover. Select the track again.")
                elif self.cache is selected.cache and self.cache.selection_current(selected.artwork):
                    cached = self._cached_choices(selected.row[0])
                    exclusions = tuple(self.cache.source_exclusions())
                    if cached != selected.cached or exclusions != selected.exclusions:
                        # A late scan/cache update needs comparison, never another
                        # full cover decode. Transfer only after the worker joins.
                        self._adopt_cover(replace(selected, cached=cached, exclusions=exclusions),
                            image=worker.image, comparison=worker.comparison)
                    else:
                        self._snapshot = selected.snapshot
                        self._paint_selected(worker.image, worker.choices, selected)
                else:
                    self._cover_failed(selected.row, "The cover changed. Select the track again.")
        except (OSError, ValueError) as exc:
            self._cover_failed(selected.row, str(exc))
        finally:
            worker.image = QImage()
            worker.selection = None
            worker.comparison = None
            worker.choices = None
        self._start_cover()

    def _paint_selected(self, image, choices, comparison):
        tid, artist, title, origin = self._row
        excluded = self.cache.source_excluded(tid)
        reason = self._reason(tid)
        origin = {"manual": "Manual", "auto": "Automatic"}.get(
            self._snapshot.entry.get("origin"), "Unrecorded history")
        self._clear_comparison()
        self.title.setTextFormat(Qt.PlainText)
        self.title.setText(title)
        self.audition.set_track(tid)
        if self._snapshot.entry.get("review_default"):
            self.source.setText("Default photos")
            path = self.cache.default_image_path(tid)
            if path:
                self._show_pixmap(self.current, QPixmap(str(path)))
            self.status.setText("Using Default photos. Undo restores the original cover.")
            self._controls()
            self._reveal()
            return
        if excluded:
            self.current.setText("Excluded source\nArtist profile art is being prepared")
        else:
            self._show_pixmap(self.current, QPixmap.fromImage(image))
        credit = "" if _unknown(artist) else f"{artist} · "
        self.source.setText(f"{credit}{origin} · protected" + (f"\n{reason}" if reason else "") + "\nCurrent source: "
                            f"{self._snapshot.entry.get('src') or 'Not recorded'}")
        if _unknown(artist):
            preview = self.cache.default_review_preview(tid) if not excluded else None
            if preview:
                self._show_image(self.proposed, preview)
                self._default_preview = preview
                self.evidence.setText("Default photos · No artist assigned")
                self.status.setText("Replace returns this track to the managed photo pool. Its photo can change as the pool rebalances.")
            else:
                self.status.setText("No artist assigned. No online artwork search was run.")
            self._reveal()
        elif choices is not None:
            for cand, data in choices:
                self._found(cand, data, comparison=comparison)
            if self.candidates.count():
                self.candidates.setCurrentRow(0)
            self._search_status()
        elif (meta := self._metadata.get(tid)) and meta["entry"] == self._snapshot.entry and meta["digest"] == self._snapshot.digest:
            if meta["candidates"]:
                self._load_preview(meta["candidates"])
            else:
                self._search_status()
        elif self._preparing and self._prepare_worker is not None:
            self._prepare_worker.prioritize(tid)
            self.status.setText("Preparing this comparison… Your current cover is unchanged.")
        elif self.provider is not None and not excluded and not (self._preparing and tid in self._targets):
            token = self._generation
            QTimer.singleShot(0, lambda: self._search() if token == self._generation and
                              not self._tasks.stopping else None)
        else:
            self._search_status()
        self._controls()
        if self.tabs.currentIndex() == 1:
            self._reveal()

    def refresh_profile(self, tid):
        if self._tasks.stopping:
            return
        self._cached.pop(tid, None)
        if not self._reason(tid):
            self._suggested.discard(tid)
        if not self._busy:
            self._filter()
            if self._row and self._row[0] == tid:
                self._selected(self.tracks.currentItem())

    def _controls(self):
        selected = self._snapshot is not None
        using_default = selected and self._snapshot.entry.get("review_default")
        searchable = selected and not using_default and not _unknown(self._row[1])
        replacing = isinstance(self._worker, _ReviewFetch)
        self.tracks.setEnabled(not replacing)
        self.filter.setEnabled(not replacing)
        self.tabs.setEnabled(not replacing)
        self.candidates.setEnabled(selected and not self._busy)
        self.options.setEnabled(selected and not self._busy)
        self.find.setEnabled(searchable and not self._busy and self.provider is not None)
        self.scan.setEnabled(not self._busy and self.provider is not None)
        self.more.setEnabled(not replacing)
        self.use.setEnabled(selected and not self._busy and not self.cache.read_only and
                            (self._default_preview is not None or self.candidates.currentItem() is not None))
        self.next.setEnabled(not replacing and self._row is not None)
        self.keep.setEnabled(selected and not using_default and not replacing and not self.cache.read_only)
        self.undo.setVisible(bool(using_default))
        undo_tid = self._undo_target()
        self.undo.setEnabled(not self._busy and not self.cache.read_only and
                             undo_tid is not None and self.cache.has_review_undo(undo_tid))
        self._exclude_action.setEnabled(not replacing)
        self._stop_action.setEnabled(self._preparing or isinstance(self._worker, (_CandidateSearch, _ReviewPreview)))
        self._choose_action.setEnabled(selected and not using_default and not self._busy)
        self._profile_action.setEnabled(searchable and not self._busy and not self.cache.read_only and
                                       callable(getattr(self.provider, "fetch_profile_art", None)))
        self._refresh_action.setEnabled(searchable and not self._busy and self.provider is not None)
        self._rescan_action.setEnabled(not self._preparing and not self._busy and self.provider is not None)
        self._resume_action.setEnabled(not self._preparing and not self._busy and self.provider is not None)

    def _search(self):
        if self._tasks.stopping or self._busy or not self._snapshot or self.provider is None:
            return
        if _unknown(self._row[1]) or self._snapshot.entry.get("review_default"):
            return
        if self.cache.source_excluded(self._row[0]):
            self._selected(self.tracks.currentItem())
            return
        if self._preparing and self._prepare_worker is not None and self._row[0] not in self._checked:
            self._prepare_worker.prioritize(self._row[0])
            return
        try:
            comparison = self._selected_comparison()
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        self._busy = True
        self._controls()
        self.status.setText("Finding suggestions… Your current cover stays unchanged.")
        _, artist, title, _ = self._row
        worker = _CandidateSearch(artist, title, self.provider, limit=12,
            accept_preview=_PreviewComparison(comparison.snapshot, comparison.exclusions))
        token = self._generation
        worker.found.connect(lambda cand, data, t=token, c=comparison: self._found(cand, data, t, comparison=c))
        self._worker = worker
        if not self._tasks.start(worker, lambda w: self._search_retired(w, token, comparison=comparison)):
            return
        self._default_preview = None
        self.candidates.clear()
        self._candidate_items.clear()
        self.options.clear()
        self.options.hide()
        self.proposed.setText("—")

    def _selected_comparison(self):
        return _CoverSelection(self._cover_generation, self._row, self.cache,
            self.cache.selection_token((self._row[0],)), self._snapshot,
            tuple(self.cache.source_exclusions()))

    def _comparison_current(self, comparison):
        return (comparison is not None and comparison.snapshot is self._snapshot
            and comparison.generation == self._cover_generation and comparison.row == self._row
            and comparison.cache is self.cache and self.cache.selection_current(comparison.artwork))

    def _found(self, cand, data, token=None, *, comparison=None):
        if self._tasks.stopping or not self._snapshot:
            return
        if token is not None and token != self._generation:
            return
        if not self._comparison_current(comparison):
            return
        if len(data) > 512 * 1024:
            return
        if not _alternative(self.provider, self._row[1], self._row[2], self._snapshot, cand):
            return
        if not _usable(cand, self._snapshot, self.cache.source_exclusions()):
            return
        pix = QPixmap()
        if not pix.loadFromData(data):
            return
        liked = "Liked · " if cand.get("liked") else ""
        item = QListWidgetItem(QIcon(pix), f"{liked}{cand['title']}\n{cand['uploader']}")
        item.setData(Qt.UserRole, (cand, data))
        item.setToolTip(cand["url"])
        self._candidate_items.append(item)
        self.candidates.addItem(item)
        self.options.addItem(f"{cand['title']} — {cand['uploader']}")
        self.options.setVisible(self.candidates.count() > 1)
        if self.candidates.count() == 1:
            self.candidates.setCurrentRow(0)
            self._reveal()

    def _load_preview(self, candidates):
        if self._busy or self.provider is None or self._tasks.stopping:
            return
        comparison = self._selected_comparison()
        worker = _ReviewPreview(self.provider, candidates, self.cache.root.parent / "art_review_scan",
            accept_preview=_PreviewComparison(comparison.snapshot, comparison.exclusions))
        self._worker = worker
        self._busy = True
        token = self._generation
        worker.found.connect(lambda c, data, t=token, p=comparison: self._found(c, data, t, comparison=p))
        self._controls()
        self.status.setText("Loading the prepared comparison…")
        # The current cover is decoded. A slow remote thumbnail need not
        # block navigation, playback or Keep on the loading page.
        self._reveal()
        self._tasks.start(worker, lambda w: self._search_retired(w, token, comparison=comparison))

    def _search_retired(self, _worker, token=None, *, comparison=None):
        if self._tasks.stopping:
            return
        self._busy = False
        self._worker = None
        self.stop_scan.setVisible(self._preparing)
        if token is not None and token != self._generation:
            self._controls()
            if self._row and self._row[0] not in self._cached:
                QTimer.singleShot(0, lambda: self._selected(self.tracks.currentItem())
                                  if not self._tasks.stopping else None)
            return
        if comparison is not None and not self._comparison_current(comparison):
            self._snapshot = None
            self.status.setText("The cover changed. Select the track again.")
            self._controls()
            return
        if _launch_failed(_worker):
            self.status.setText("Could not start the comparison. Use More → Refresh to retry.")
            self._controls()
            return
        if self._row and self._snapshot:
            tid = self._row[0]
            choices = [self.candidates.item(i).data(Qt.UserRole) for i in range(self.candidates.count())]
            preview_only = isinstance(_worker, _ReviewPreview)
            all_filtered = preview_only and _worker.filtered == len(_worker.candidates) and not _worker._stop
            if choices or not preview_only or all_filtered:
                self._remember(tid, dict(entry=self._snapshot.entry, digest=self._snapshot.digest, choices=choices))
                self._metadata[tid] = dict(entry=self._snapshot.entry, digest=self._snapshot.digest,
                                           candidates=[c for c, _ in choices])
            if not getattr(_worker, "_stop", False):
                self._checked.add(tid)
            if choices:
                self._suggested.add(tid)
            elif all_filtered:
                self._suggested.discard(tid)
        self._search_status()
        if isinstance(_worker, _ReviewPreview) and not self.candidates.count() and _worker.filtered < len(_worker.candidates):
            self.status.setText("The comparison is saved, but its preview could not load. Use More → Refresh to retry.")
        self._filter()
        if self.candidates.count():
            self.candidates.setCurrentRow(0)
        self._controls()
        if not self._preparing and self._suggested - self._dismissed:
            self._reveal()

    def _search_status(self):
        n = self.candidates.count()
        if n:
            message = "1 alternative" if n == 1 else f"{n} alternatives"
            self.status.setText(f"{message} to compare. Your current cover stays until you choose Replace.")
        else:
            self.status.setText("No different cover to compare. Use More to refresh this comparison.")

    def _remember(self, tid, result):
        self._cached[tid] = result
        self._cached.move_to_end(tid)
        while len(self._cached) > 256 or sum(
                len(data) for row in self._cached.values() for _, data in row["choices"]) > 16 * 1024**2:
            self._cached.popitem(last=False)

    def _scan(self, _checked=False, *, fresh=False, online=False):
        if self._preparing or self._tasks.stopping:
            return
        rows = [row for row in self._rows.values() if self.provider is not None or _unknown(row[1])]
        if not rows:
            self.status.setText("This list has been checked this session. Open All to check other covers.")
            return
        self._preparing = True
        worker = _ReviewScan(self.cache, self.provider, rows, fresh=fresh, online=online)
        worker.scanned.connect(self._scanned)
        worker.restored.connect(self._scan_restored)
        worker.progress.connect(self._scan_progress)
        self._prepare_worker = worker
        if not self._tasks.start(worker, self._scan_retired):
            return
        self._failures = 0
        self._checked.clear()
        self._saved_count = self._reviewed_count = 0
        if fresh:
            self._cached.clear()
            self._metadata.clear()
            self._suggested.clear()
            self._dismissed.clear()
        if not self._suggested - self._dismissed:
            self._views.setCurrentWidget(self._loading_page)
            self._loading_spinner.set_running(True)
        self._inline_spinner.set_running(True)
        self.stop_scan.show()
        self._controls()
        self.status.setText("Restoring saved review progress… Your covers stay unchanged.")
        self._loading_progress.setText("Restoring saved checks and decisions…")
        self._library_progress.setText("Restoring saved checks and decisions…")

    def _scanned(self, tid, result):
        if self._tasks.stopping:
            return
        if "error" in result:
            self._failures += 1
            return  # failed searches remain eligible for retry and are never cached as misses
        self._checked.add(tid)
        self._metadata[tid] = dict(entry=result["entry"], digest=result["digest"],
                                   candidates=[c for c, _ in result["choices"]],
                                   offer_default=result.get("offer_default", False))
        if all(data for _, data in result["choices"]):
            self._remember(tid, result)
        else:
            self._cached.pop(tid, None)
        if result["choices"] or result.get("offer_default"):
            if tid not in self._dismissed:
                self._suggested.add(tid)
        else:
            self._suggested.discard(tid)
        if not self._list_refresh.isActive():
            self._list_refresh.start()
        if self._row and self._row[0] == tid and not self._busy:
            self._selected(self.tracks.currentItem())

    def _scan_restored(self, reused, kept, excluded, pending):
        if self._tasks.stopping:
            return
        self._saved_count = reused + kept + excluded
        self._reviewed_count = kept
        self._scan_progress(0, pending)
        self._filter()

    def _scan_progress(self, i, n):
        if not self._tasks.stopping:
            self._last_progress = (i, n)
            saved = f"{self._saved_count:,} saved checks · {self._reviewed_count:,} reviewed"
            work = f"Checking remaining covers: {i:,} / {n:,}" if n else "No remaining checks"
            if self._prepare_worker and self._prepare_worker.likes is not None:
                work = f"Checking Likes and saved results · {i:,} / {n:,}" if n else "Likes checked"
            text = f"{saved} · {work} · {len(self._suggested - self._dismissed):,} suggestions"
            self._loading_progress.setText(text)
            self._library_progress.setText(text)

    def _scan_retired(self, worker):
        if self._tasks.stopping:
            return
        self._preparing = False
        self._prepare_worker = None
        self._inline_spinner.set_running(False)
        self._list_refresh.stop()
        self.stop_scan.hide()
        if _launch_failed(worker):
            self.status.setText("Could not start checking covers. Please try again.")
            if not self._suggested - self._dismissed:
                self._show_empty(self.status.text())
            self._controls()
            return
        self._filter()
        if self._row and not self._busy:
            self._selected(self.tracks.currentItem())
        if worker.error:
            self.status.setText(f"Could not finish checking: {worker.error}. Your covers are unchanged.")
            if not self._suggested:
                self._show_empty(self.status.text())
        elif worker._stop:
            self._generation += 1  # cancellation must not start a deferred selection search
            self.status.setText("Check stopped. Completed suggestions remain; no covers changed.")
        else:
            self.status.setText(f"Library check finished: {len(self._checked):,} checked, {worker.kept:,} already reviewed, "
                                f"{self._failures:,} could not complete. Choose Keep or Replace.")
            if worker.likes is not None:
                self._library_progress.setText(
                    f"Likes and saved results · {len(self._checked):,} checked · {worker.kept:,} reviewed")
                self.status.setText("Likes checked. Use More to search SoundCloud for other covers.")
            if not self._suggested - self._dismissed:
                if worker.likes is not None:
                    self.status.setText("No new suggestions from your Likes or saved checks. You can continue online.")
                self._show_empty(self.status.text())
        self._controls()

    def _stop_scan(self):
        if self._prepare_worker:
            self._prepare_worker.stop()
        if isinstance(self._worker, (_ReviewScan, _CandidateSearch, _ReviewPreview)):
            self._worker.stop()
            self.status.setText("Stopping after the current request. Completed suggestions stay available.")

    def _candidate_selected(self, item, _old=None):
        if item and self._snapshot is not None:
            cand, data = item.data(Qt.UserRole)
            self._show_image(self.proposed, data)
            evidence = "From your public likes on SoundCloud" if cand.get("liked") else "General SoundCloud search"
            if cand.get("possible"):
                evidence += " · " + (cand.get("reason") or "Possible match — please compare")
            elif cand.get("liked") and cand.get("reason"):
                evidence += " · " + cand["reason"]
            if cand.get("version_upload"):
                evidence += " · Uploader matches the credited version artist"
            elif cand.get("artist_upload"):
                evidence += " · Uploader name matches the artist"
            if cand.get("excerpt"):
                evidence += " · Artwork from a clip/preview upload"
            self.evidence.setText(f"{cand['title']}\n{cand['uploader']} · {evidence}\n{cand['url']}")
            self.options.blockSignals(True)
            self.options.setCurrentIndex(self.candidates.currentRow())
            self.options.blockSignals(False)
        self._controls()

    def _manage_exclusions(self):
        from .uploader_exclusions import UploaderExclusionsDialog
        item = self.candidates.currentItem() if self._snapshot is not None else None
        candidate = item.data(Qt.UserRole)[0] if item is not None else {}
        observed = set()
        for metadata in self._metadata.values():
            for value in metadata["candidates"]:
                if excluded_source(value.get("uploader", ""), value.get("url", "")):
                    if handle := account_name(value.get("url", "")):
                        observed.add(handle)
        dialog = UploaderExclusionsDialog(self.cache, self, selected_url=candidate.get("url", ""), observed=observed)
        dialog.changed.connect(self._exclusions_updated)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _exclusions_updated(self):
        if self._tasks.stopping:
            return
        self.exclusions_changed.emit()
        exclusions = self.cache.source_exclusions()
        def allowed(candidate):
            return not excluded_source(candidate.get("uploader", ""), candidate.get("url", ""),
                                       excluded_accounts=exclusions)
        # Keep unrelated ready comparisons and dismissals intact while removing
        # only sources the user just blocked. Publication checks exclusions again.
        for tid, metadata in self._metadata.items():
            metadata["candidates"] = [c for c in metadata["candidates"] if allowed(c)]
            if not metadata["candidates"] and not metadata.get("offer_default"):
                self._suggested.discard(tid)
        for value in self._cached.values():
            value["choices"] = [(c, data) for c, data in value["choices"] if allowed(c)]
        self._filter()
        if self._row and not self._busy:
            self._selected(self.tracks.currentItem())

    def _approve(self):
        if self._busy or not self.use.isEnabled():
            return
        if self._default_preview is not None:
            tid = self._row[0]
            try:
                self.cache.apply_review_default(tid, self._snapshot, self._default_preview)
            except (OSError, ValueError) as exc:
                self.status.setText(f"Cover unchanged: {exc}")
                return
            self._replacement_complete(tid)
            return
        cand, _ = self.candidates.currentItem().data(Qt.UserRole)
        # Replace is the explicit individual approval. A second modal would
        # merely repeat the comparison the user has already just approved.
        self._start_replace(cand)

    def _start_replace(self, cand):
        if self._tasks.stopping or self._busy or not self._snapshot:
            return
        worker = _ReviewFetch(self.provider, cand)
        self._worker = worker
        self._busy = True
        self._controls()
        self.status.setText("Fetching the approved cover…")
        tid, expected = self._row[0], self._snapshot
        self._tasks.start(worker, lambda w: self._apply_retired(w, tid, expected))

    def _choose_other(self):
        if self._busy or not self._row or self._snapshot is None:
            return
        _, artist, title, _ = self._row
        dialog = ArtPickerDialog(artist, title, self, provider=self.provider)
        try:
            dialog.exec()
        finally:
            try:
                dialog.shutdown()
                choice = deepcopy(dialog.choice)
            finally:
                dialog.deleteLater()
        if self._tasks.stopping or not choice:
            return
        self._start_replace(choice["cand"] if choice["kind"] == "thumb" else choice)

    def _use_profile(self):
        if self._tasks.stopping or not self._profile_action.isEnabled() or not self._row:
            return
        tid, artist, _, _ = self._row
        expected = self._snapshot
        worker = _ReviewFetch(self.provider, dict(kind="artist-profile", artist=artist))
        self._worker = worker
        self._busy = True
        self._controls()
        self.status.setText(f"Finding the artist profile for {artist}… Your cover stays unchanged.")
        self._tasks.start(worker, lambda w: self._profile_retired(w, tid, artist, expected))

    def _profile_retired(self, worker, tid, artist, expected):
        if self._tasks.stopping:
            return
        self._worker = None
        self._busy = False
        self._controls()
        result = worker.result
        if not self._row or self._row[0] != tid:
            self.status.setText("Selection changed. Your cover is unchanged.")
            return
        if _launch_failed(worker):
            self.status.setText("Could not start the profile search. Your cover is unchanged.")
            return
        if result is None:
            self.status.setText(worker.error or "No matching artist profile found. Your cover is unchanged.")
            return
        if excluded_source(url=result.source_url, excluded_accounts=self.cache.source_exclusions()):
            self.status.setText("This artist profile is excluded. Your cover is unchanged.")
            return
        pix = QPixmap()
        if not pix.loadFromData(result.data):
            self.status.setText("The artist picture could not load. Your cover is unchanged.")
            return
        box = QMessageBox(self)
        box.setWindowTitle("Use artist profile?")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"Use this artist picture for {artist}?")
        box.setInformativeText(f"{result.source_url}\nYour original picture is kept for recovery.")
        ratio=box.devicePixelRatioF()
        pix=pix.scaled(round(180*ratio),round(180*ratio),Qt.KeepAspectRatio,Qt.SmoothTransformation)
        pix.setDevicePixelRatio(ratio)
        box.setIconPixmap(pix)
        approve = box.addButton("Use profile", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        try:
            box.exec()
            approved = box.clickedButton() is approve
        finally:
            box.deleteLater()
        if (not self._tasks.stopping and self._row and self._row[0] == tid
                and approved):
            self._apply_retired(worker, tid, expected)
        elif not self._tasks.stopping:
            self.status.setText("Artist picture canceled. Your cover is unchanged.")

    def _apply_retired(self, worker, tid, expected):
        if self._tasks.stopping:
            return
        self._busy = False
        self._worker = None
        try:
            if _launch_failed(worker):
                raise ValueError("Could not start the download. Please try again.")
            if worker.result is None:
                raise ValueError(worker.error or "The suggested cover could not be downloaded.")
            row = self._rows[tid]
            self.cache.apply_review(tid, expected, worker.result, context=(row[1], row[2]))
        except (OSError, ValueError, KeyError) as exc:
            self.status.setText(f"Cover unchanged: {exc}")
            self._controls()
            return
        self._replacement_complete(tid)

    def _replacement_complete(self, tid):
        self.changed.emit(tid)
        self._last_changed = tid
        self._dismissed.add(tid)
        self._cached.pop(tid, None)
        self._next()
        if self._row and self._row[0] == tid:
            self._selected(self.tracks.currentItem())
        self._controls()
        self.status.setText("Cover replaced. The original picture is kept for recovery.")

    def _undo_target(self):
        selected = self._row[0] if self._snapshot and self._row else None
        if selected and self._snapshot.entry.get("review_default"):
            return selected
        return self._last_changed or selected

    def _undo(self):
        if self._busy or not self.undo.isEnabled():
            return
        tid = self._undo_target()
        if tid is None:
            return
        try:
            self.cache.undo_review(tid, self.cache.review_snapshot(tid))
        except (OSError, ValueError, KeyError) as exc:
            self.status.setText(f"Cover unchanged: {exc}")
            return
        self.changed.emit(tid)
        self._last_changed = None
        self._cached.pop(tid, None)
        self._dismissed.discard(tid)
        self._suggested.add(tid)
        self._filter()
        if self._row and self._row[0] == tid:
            self._selected(self.tracks.currentItem())
        self.status.setText("Original cover and its recorded history restored exactly.")

    def _next(self):
        if self._row and self.tabs.currentIndex() == 0:
            self._advance_after = self.tracks.currentRow()
            self._dismissed.add(self._row[0])
            self._filter()
            self._controls()
            self.status.setText("Current cover kept. Dismissed from Suggested for this session.")
            return
        for row in range(self.tracks.currentRow() + 1, self.tracks.count()):
            if not self.tracks.item(row).isHidden():
                self.tracks.setCurrentRow(row)
                self.status.setText("Current cover kept. Checking the next cover automatically.")
                return
        self.status.setText("End of this list. No cover was changed by moving through tracks.")

    def _keep(self):
        if not self.keep.isEnabled() or not self._row:
            return
        tid, artist, title, _ = self._row
        try:
            self.cache.keep_review(tid, self._snapshot, artist, title)
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        self._dismissed.add(tid)
        self._next()
        self.status.setText("Current cover kept. It will stay out of Suggested while this cover and artist stay unchanged.")

    def done(self, result):
        self.audition.shutdown()
        self._loading_spinner.set_running(False)
        self._inline_spinner.set_running(False)
        self._list_refresh.stop()
        self._tasks.stop()
        super().done(result)

    def closeEvent(self, event):
        self.audition.shutdown()
        self._loading_spinner.set_running(False)
        self._inline_spinner.set_running(False)
        self._list_refresh.stop()
        self._tasks.stop()
        super().closeEvent(event)

    def shutdown(self):
        self.audition.shutdown()
        self._tasks.drain()
        # Drain first, then invalidate items while both lists are still live.
        # A selection callback here would start a new cover request.
        with QSignalBlocker(self.tracks), QSignalBlocker(self.candidates):
            self.tracks.clear()
            self.candidates.clear()
        self._track_items.clear()
        self._candidate_items.clear()

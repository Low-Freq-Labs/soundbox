"""Detached device information and bounded selected USB-cover preparation."""
from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtGui import QImage

from soundbox.cdj_usb import CdjSong
from soundbox.device_operations import DeviceSessionIdentity
from .task_owner import TaskOwner


def selection(window):
    """Capture only already presented rows; this function performs no I/O."""
    if window.stack.currentIndex() != 1:
        return None
    surface = window.device_content_stack.currentIndex()
    name = 'stock_ipod_pages' if surface == 1 else 'usb_device_pages' if surface == 2 else ''
    pages = vars(window).get(name)
    if pages is None:
        return None
    snapshot = pages._presented_snapshot if surface == 1 else pages._snapshot
    if snapshot is None:
        return None
    if surface == 1:
        if pages.stack.currentIndex() == 1:
            index = pages.music_table.currentIndex()
            if not index.isValid() or not 0 <= index.row() < len(pages.music_model.tracks):
                return None
            song = pages.music_model.tracks[index.row()]
            occurrence = ('songs', index.row())
        elif pages.stack.currentIndex() == 2:
            item = pages.playlist_tree.currentItem()
            if item is None or item.parent() is None:
                return None
            song = item.data(0, Qt.UserRole + 5)
            if song is None:
                return None
            occurrence = (item.parent().data(0, Qt.UserRole), item.parent().indexOfChild(item))
        else:
            return None
        from .stock_device_view import _duration
        row = dict(title=song.title, artist=song.artist, format=song.filetype,
                   size=str(song.size), time=_duration(song.length_ms), playCount=str(song.play_count),
                   location=str(snapshot.target) + song.location)
        row.update(song.info)
        identity = (song.dbid, song.location)
    else:
        if pages.stack.currentIndex() != 1:
            return None
        item = pages.playlist_tree.currentItem()
        song = item.data(0, Qt.UserRole) if item is not None else None
        if not isinstance(song, CdjSong):
            return None
        row = dict(pages._display_rows.get(song.id, {}))
        row.update(location=str(snapshot.target) + song.path)
        occurrence = pages._token(item)
        identity = (song.id, song.path)
    target = str(snapshot.target)
    if target != getattr(window, '_current_device_path', ''):
        return None
    role = getattr(window, '_current_device_role', '')
    attachment = getattr(window, '_device_coordinator', None)
    attachment = getattr(attachment, 'mounts', {}).get(target)
    if (not isinstance(attachment, DeviceSessionIdentity)
            or getattr(snapshot, 'mount_token', attachment.mount_token) != attachment.mount_token):
        return None
    scope = (target, role, attachment, id(snapshot), identity, occurrence)
    return pages, snapshot, song, row, scope


def current(window, scope):
    if getattr(window, '_shutting_down', False) or getattr(window, '_state_maintenance', False):
        return False
    captured = selection(window)
    return captured is not None and captured[4] == scope


class DeviceInfoPreparation(QObject):
    """At most one selected native cover; opening Info never starts a read."""
    def __init__(self, window, pages):
        super().__init__(window)
        self.window = window
        self.pages = pages
        self.owner = TaskOwner(self)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.prepare)
        self.scope = None
        self.image = QImage()
        self.pending = False
        self.worker = None
        pages.playlist_tree.currentItemChanged.connect(self.schedule)
        pages.stack.currentChanged.connect(self.schedule)
        self.owner.drained.connect(self.resume)

    def schedule(self, *_args):
        if not self.owner.stopping:
            self.pending = True
            self.timer.start(80)

    def resume(self):
        if self.pending and not self.owner.stopping:
            self.timer.start(0)

    def prepare(self):
        if self.owner.stopping or getattr(self.window, '_shutting_down', False):
            return
        captured = selection(self.window)
        if captured is None or captured[0] is not self.pages:
            self.pending = False
            return
        _pages, snapshot, song, _row, scope = captured
        if scope == self.scope or not isinstance(song, CdjSong) or not song.artwork:
            self.pending = False
            return
        if self.owner.pending:
            return
        if self.window._device_operation_owned(str(snapshot.target)):
            self.pending = False
            return
        self.pending = False
        self.scope = scope
        self.image = QImage()
        from .track_info import ArtworkWorker
        from soundbox.cdj_usb import read_artwork
        worker = ArtworkWorker(lambda: read_artwork(snapshot.target, snapshot.mount_token, song))
        from soundbox.device_operations import DeviceCommand, Phase
        coordinator = self.window._device_coordinator
        command = DeviceCommand(scope[2], 'info-artwork', domain='cdj')
        try:
            state = coordinator.begin(command, worker, Phase.INSPECTING, independent=True)
        except RuntimeError:
            worker.deleteLater()
            return
        worker.cancellation = state.cancellation
        self.worker = worker
        def retired(finished):
            coordinator.finished(finished)
            self.worker = None
            if not self.owner.stopping and current(self.window, scope):
                self.image = finished.image
        self.owner.start(worker, retired)

    def prepared_image(self, scope):
        return self.image if scope == self.scope and not self.image.isNull() else None

    def close(self):
        self.pending = False
        self.timer.stop()
        self.owner.drain()

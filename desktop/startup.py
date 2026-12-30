"""Responsive launch: show branding, join preparation, then reveal a complete UI."""
from __future__ import annotations

from pathlib import Path
import sys

from PySide6.QtCore import QElapsedTimer, QLockFile, QMetaObject, QObject, QRectF, QStandardPaths, QThread, QTimer, Qt
from PySide6.QtGui import QCursor, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from .task_owner import TaskOwner
from .wordmark import renderable_wordmark, wordmark_source


class StartupSplash(QWidget):
    """A noninteractive splash that cannot dismiss the startup owner on click."""
    def __init__(self):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint)
        self.setWindowTitle('SoundBox')
        self.setAccessibleName('SoundBox is starting')
        self.setFixedSize(412, 85)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.logo = QSvgRenderer(renderable_wordmark(wordmark_source()), self)
        if not self.logo.isValid():
            raise RuntimeError('SoundBox splash artwork is unavailable')
        self.logo.setViewBox(self.logo.boundsOnElement('outline'))
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if screen is not None:
            self.setScreen(screen)
            # Materialize Cocoa's hidden window before assigning its origin.
            # Applying the position to an existing native surface avoids its
            # initial geometry adjustment moving the first painted frame.
            self.winId()
            self.move(screen.geometry().center() - self.rect().center())
        self.elapsed = QElapsedTimer()

    def showEvent(self, event):
        if not self.elapsed.isValid():
            self.elapsed.start()
        super().showEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        self.logo.render(painter, QRectF(self.rect()))
        painter.end()


class _Preparation(QThread):
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.operation()
        except Exception as error:
            self.error = error


def join_cleanup(parent, operation):
    """Cleanup is required even if Qt refuses to start a fresh worker."""
    owner = TaskOwner(parent)
    worker = _Preparation(operation)
    launched = owner.start(worker)
    owner.join()
    owner.deleteLater()
    if launched:
        if worker.error is not None:
            raise worker.error
        return

    # The refused worker never ran. Use a separate thread backend only on
    # this path, keeping the GUI dispatcher alive until the operation returns.
    from concurrent.futures import ThreadPoolExecutor
    from PySide6.QtCore import QCoreApplication, QEventLoop
    loop = QEventLoop()
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(operation)
        future.add_done_callback(lambda _: QMetaObject.invokeMethod(loop, 'quit', Qt.QueuedConnection))
        loop.exec(QEventLoop.ExcludeUserInputEvents)
        # Quit can interrupt exec while a helper still needs GUI delivery.
        while not future.done():
            QCoreApplication.processEvents(
                QEventLoop.ExcludeUserInputEvents | QEventLoop.WaitForMoreEvents)
        future.result()


def _prepare_runtime():
    # The splash already owns a live QApplication/event loop. These imports
    # define classes but construct no widgets or source/account services.
    from . import app
    from soundbox.desktop_runtime import prepare_desktop_runtime
    from soundbox.providers import runtime_providers

    return app, prepare_desktop_runtime(), runtime_providers()


class Startup(QObject):
    def __init__(self, application, *, isolated_dir=None):
        super().__init__(application)
        self.application = application
        self.isolated_dir = Path(isolated_dir) if isolated_dir is not None else None
        self.tasks = TaskOwner(self)
        self.splash = StartupSplash()
        self.window = None
        self.prepared = None
        self.stopping = False
        self.state_lock = None
        self.runtime = None
        self.application.setQuitOnLastWindowClosed(False)
        self.application.aboutToQuit.connect(self.stop)

    def start(self):
        self.splash.show()
        QTimer.singleShot(0, self, lambda: self._work(_prepare_runtime, self._runtime_ready))

    def _work(self, operation, complete):
        worker = _Preparation(operation)

        def retired(captured):
            if captured.error is not None:
                if not self.stopping:
                    self._preparation_failed(captured.error)
                return
            try:
                complete(captured.result)
            except Exception as error:
                self._preparation_failed(error)

        self.tasks.start(worker, retired)

    def _runtime_ready(self, runtime):
        if self.stopping:
            return
        self.runtime = runtime
        core, _, _ = runtime
        core.make_app()
        root = (self.isolated_dir if self.isolated_dir is not None else
                Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)))
        root.mkdir(parents=True, exist_ok=True)
        self.state_lock = QLockFile(str(root / 'application.lock'))
        self.state_lock.setStaleLockTime(0)
        if not self.state_lock.tryLock(0):
            self.splash.hide()
            QMessageBox.warning(None, 'SoundBox already running',
                                'Another SoundBox instance owns this library. Close it before opening another.')
            self._request_quit()
            return
        from .startup_preparation import prepare
        self._work(lambda: prepare(root), self._state_ready)

    def _state_ready(self, prepared):
        self.prepared = prepared
        if self.stopping:
            return
        core, errors, providers = self.runtime
        if not prepared.existing and prepared.repository.writable:
            from .onboarding import run_first_launch
            self.splash.hide()
            state = run_first_launch(prepared.repository, prepared.state)
            if state is None:
                self._request_quit()
                return
            prepared.state = state
            self.splash.show()
        if self.stopping:
            return
        self.window = core.MainWindow(providers=providers, startup=prepared,
                                      runtime_errors=errors, isolated_dir=self.isolated_dir,
                                      defer_settings=True)
        # The window owns the state, snapshot and services now. Retaining the
        # startup payload for the session would pin obsolete library generations.
        self.prepared = None
        self.application.aboutToQuit.connect(self.window.shutdown)
        destroyed = getattr(self.window, 'destroyed', None)
        if destroyed is not None:
            destroyed.connect(self.stop)
        # Building the collection and artist rows can take a full GUI turn
        # on its own. Keep the window hidden through all three stages.
        # A zero singleShot is a queued call; an actual timer lets overdue
        # splash/heartbeat timers run before the next construction phase.
        QTimer.singleShot(1, self, self._restore_library)

    def _restore_library(self):
        if self.stopping or self.window is None or self.window._shutting_down:
            return
        try:
            self.window._restore_startup_library()
        except Exception as error:
            self._preparation_failed(error)
            return
        QTimer.singleShot(1, self, self._finish_window)

    def _preparation_failed(self, error):
        sys.excepthook(type(error), error, error.__traceback__)
        self.splash.hide()
        QMessageBox.critical(None, 'SoundBox could not start', str(error) or type(error).__name__)
        self._request_quit()

    def _request_quit(self):
        # aboutToQuit drains the owner. Let the reporting worker retire first.
        QMetaObject.invokeMethod(self.application, 'quit', Qt.QueuedConnection)

    def _finish_window(self):
        if self.stopping or self.window is None:
            return
        if self.window._shutting_down:
            return
        try:
            self.window._finish_window_preparation()
        except Exception as error:
            self._preparation_failed(error)
            return
        delay = max(0, 1200 - self.splash.elapsed.elapsed())
        QTimer.singleShot(delay, self, self._reveal)

    def _reveal(self):
        if self.stopping or self.window is None:
            return
        if getattr(self.window, '_shutting_down', False):
            self.stop()
            return
        if not self.window._window_preparation_complete:
            return
        from .browser_preparation import presentation_ready
        if not presentation_ready(self.window):
            QTimer.singleShot(10, self, self._reveal)
            return
        self.window.show()
        self.splash.close()
        self.application.setQuitOnLastWindowClosed(True)

    def stop(self):
        if self.stopping:
            return
        self.stopping = True
        self.tasks.drain()
        if self.prepared is not None and not self.prepared.claimed:
            join_cleanup(self, self.prepared.close)
        self.splash.close()


def run():
    application = QApplication.instance() or QApplication(sys.argv)
    application.setOrganizationName('LowFreqLabs')
    application.setApplicationName('Soundbox')
    startup = Startup(application)
    # Retain the QObject and QLockFile for the entire desktop session.
    application._soundbox_startup = startup
    startup.start()
    raise SystemExit(application.exec())

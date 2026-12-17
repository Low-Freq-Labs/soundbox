"""Splash placement is final before Cocoa paints; startup hands off a ready UI."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from uuid import uuid4

from scripts.check_tests import qt_test_python_command


class SplashPositionTests(unittest.TestCase):
    def probe(self, code, platform):
        with tempfile.TemporaryDirectory(prefix='soundbox-splash-position-') as area:
            root = Path(area).resolve()
            home = root / 'home'
            home.mkdir()
            result = subprocess.run(qt_test_python_command(code, root, home,
                'SplashPosition' + uuid4().hex, platform=platform),
                env={**os.environ, 'QT_QPA_PLATFORM': platform, 'SOUNDBOX_PROFILE': 'public',
                     'CFFIXED_USER_HOME': str(home)}, capture_output=True, text=True, timeout=40)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_logical_screen_coordinates_and_native_creation_precede_hidden_position(self):
        self.probe(r'''
from types import SimpleNamespace
from unittest import mock
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication
from desktop.startup import StartupSplash
app = QApplication([])
for bounds, scale, fallback in ((QRect(0, 0, 1920, 1080), 1, False),
        (QRect(-2560, -180, 2560, 1440), 2, False),
        (QRect(1920, -1080, 1920, 1080), 1.5, True)):
    screen = SimpleNamespace(geometry=lambda: bounds, devicePixelRatio=lambda: scale)
    actions = []
    class ProbeSplash(StartupSplash):
        def setScreen(self, chosen):
            assert chosen is screen
            actions.append('screen')
        def winId(self):
            assert not self.isVisible()
            value = super().winId()
            actions.append('native')
            return value
        def move(self, position):
            assert not self.isVisible()
            actions.append('move')
            return super().move(position)
    with mock.patch.object(QApplication, 'screenAt', return_value=None if fallback else screen), \
            mock.patch.object(QApplication, 'primaryScreen', return_value=screen):
        splash = ProbeSplash()
    assert actions == ['screen', 'native', 'move'], actions
    assert splash.pos() == bounds.center() - splash.rect().center(), (bounds, scale, splash.geometry())
    delta = splash.geometry().center() - bounds.center()
    assert abs(delta.x()) <= 1 and abs(delta.y()) <= 1, (bounds, scale, splash.geometry())
    assert splash.size().width() == 412 and splash.size().height() == 85
    splash.close()
''', 'offscreen')

    def test_first_cocoa_frame_stays_centered_until_complete_startup_handoff(self):
        self.probe(r'''
import ctypes, sys
from contextlib import ExitStack
from pathlib import Path
from unittest import mock
from PySide6.QtCore import QCoreApplication, QStandardPaths, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication
QStandardPaths.setTestModeEnabled(True)
from desktop import startup as launch
from scripts.benchmark_startup import prepare
root, home, identifier = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
state = root / 'state'
state.mkdir()
prepare(state, None, 40)
QCoreApplication.setOrganizationName('SoundBoxSplashTests')
QCoreApplication.setApplicationName(identifier)
objc = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
selector = objc.sel_registerName
selector.argtypes = [ctypes.c_char_p]
selector.restype = ctypes.c_void_p
send = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
boolean = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
class Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_double) for name in ('x', 'y', 'width', 'height')]
rectangle = ctypes.CFUNCTYPE(Rect, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
foundation = ctypes.CDLL('/System/Library/Frameworks/Foundation.framework/Foundation')
foundation.NSHomeDirectory.restype = ctypes.c_void_p
utf8 = ctypes.CFUNCTYPE(ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
assert Path(utf8(foundation.NSHomeDirectory(), selector(b'UTF8String')).decode()).resolve() == home
app = QApplication([])
assert app.platformName() == 'cocoa'
trace, failures, paints, handoff = [], [], [], []
def unhandled(kind, error, traceback):
    failures.append(repr(error))
    sys.__excepthook__(kind, error, traceback)
    app.quit()
sys.excepthook = unhandled
def frame(splash, label):
    native = send(int(splash.winId()), selector(b'window'))
    assert native, 'Splash has no real Cocoa window'
    observed = rectangle(native, selector(b'frame'))
    row = (label, splash.geometry().getRect(),
           (observed.x, observed.y, observed.width, observed.height),
           boolean(native, selector(b'isVisible')))
    trace.append(row)
    return row
class TracedSplash(launch.StartupSplash):
    def showEvent(self, event):
        frame(self, 'show-before')
        super().showEvent(event)
        frame(self, 'show-after')
    def paintEvent(self, event):
        paints.append(frame(self, 'paint'))
        super().paintEvent(event)
    def moveEvent(self, event):
        super().moveEvent(event)
        if self.isVisible():
            frame(self, 'visible-move')
    def closeEvent(self, event):
        if self.isVisible():
            frame(self, 'handoff-close')
        super().closeEvent(event)
original_ready = launch.Startup._runtime_ready
def ready(self, runtime):
    core = runtime[0]
    for name in ('_refresh_devices', '_maybe_fill_waveforms', '_resume_analysis_jobs',
                 '_arm_waveform_rechecks', '_schedule_stock_artwork', '_repair_import_locations'):
        guards.enter_context(mock.patch.object(core.MainWindow, name))
    def make_app():
        from desktop.theme_controller import install
        app.setFont(QFontDatabase.systemFont(QFontDatabase.GeneralFont))
        install(app)
        return app
    guards.enter_context(mock.patch.object(core, 'make_app', side_effect=make_app))
    return original_ready(self, runtime)
with ExitStack() as guards:
    guards.enter_context(mock.patch('soundbox.rekordbox_db.db_available', return_value=False))
    guards.enter_context(mock.patch('soundbox.rekordbox_installations.installed_rekordbox', return_value=()))
    guards.enter_context(mock.patch('soundbox.metadata_save_admission.installed_rekordbox', return_value=()))
    guards.enter_context(mock.patch('desktop.workers.list_devices', return_value=[]))
    guards.enter_context(mock.patch.object(launch, 'StartupSplash', TracedSplash))
    guards.enter_context(mock.patch.object(launch.Startup, '_runtime_ready', ready))
    startup = launch.Startup(app, isolated_dir=state)
    expected = startup.splash.geometry().getRect()
    assert startup.splash.geometry().center() == startup.splash.screen().geometry().center()
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.objc_getClass.restype = ctypes.c_void_p
    index = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                            ctypes.c_ulong)(('objc_msgSend', objc))
    screens = send(objc.objc_getClass(b'NSScreen'), selector(b'screens'))
    primary = rectangle(index(screens, selector(b'objectAtIndex:'), 0), selector(b'frame'))
    qt_primary = app.primaryScreen().geometry()
    expected_native = (expected[0] + primary.x - qt_primary.x(),
        primary.y + primary.height + qt_primary.y() - expected[1] - expected[3],
        float(expected[2]), float(expected[3]))
    def tick():
        if startup.splash.isVisible():
            frame(startup.splash, 'timer')
        window = startup.window
        if window is not None and window.isVisible():
            assert window._window_preparation_complete
            assert window._settings_tabs.count() == 6
            assert window.model.rowCount() == 40
            assert not startup.splash.isVisible()
            handoff.append(True)
            app.quit()
    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(10)
    QTimer.singleShot(25000, app.quit)
    startup.start()
    app.exec()
assert not failures, failures
assert handoff and paints, (handoff, trace)
assert all(row[1] == expected for row in trace), [row for row in trace if row[1] != expected]
visible = [row for row in trace if row[3]]
assert visible and all(row[2] == expected_native for row in visible), [row for row in visible if row[2] != expected_native]
assert all(row[2] == expected_native for row in paints), paints
assert all(row[0] != 'visible-move' for row in trace), trace
assert startup.stopping and startup.tasks.pending == 0
assert startup.window._cache_process.process.poll() is not None
assert startup.window.native_reader.worker.process.poll() is not None
print('first Cocoa frame and every paint stayed fixed through complete startup handoff')
''', 'cocoa')

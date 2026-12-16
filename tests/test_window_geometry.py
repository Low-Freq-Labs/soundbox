"""Normal Cocoa window sizes survive durable close and privately prepared reopen.

Every window uses disposable canonical state, public providers and guarded
source/device discovery. No installed app or macOS saved-window state is read.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock
from uuid import uuid4

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QCoreApplication, QEvent, QRect, QStandardPaths
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

QStandardPaths.setTestModeEnabled(True)

from soundbox.providers import Providers
from soundbox.state_repository import StateRepository, read_state


class _Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_double) for name in ('x', 'y', 'width', 'height')]


def _native_dimensions(window):
    objc = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
    selector = objc.sel_registerName
    selector.argtypes = [ctypes.c_char_p]
    selector.restype = ctypes.c_void_p
    send = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
    rectangle = ctypes.CFUNCTYPE(_Rect, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
    view = int(window.winId())
    native = send(view, selector(b'window'))
    if not native:
        raise AssertionError('Shown synthetic window has no Cocoa NSWindow')
    frame = rectangle(native, selector(b'frame'))
    content = rectangle(view, selector(b'bounds'))
    return dict(frame=[frame.x, frame.y, frame.width, frame.height],
                content=[content.width, content.height])


def _startup_child(root, fixed_home, identifier, action, requested, report_path):
    """Owned normal-Startup probe without the runner's Cocoa restoration flags."""
    from contextlib import ExitStack
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFontDatabase
    QCoreApplication.setOrganizationName('LowFreqLabsGeometryTests')
    QCoreApplication.setOrganizationDomain('test.lowfreqlabs.geometry.' + identifier)
    QCoreApplication.setApplicationName(identifier)
    objc = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
    selector = objc.sel_registerName
    selector.argtypes = [ctypes.c_char_p]
    selector.restype = ctypes.c_void_p
    foundation = ctypes.CDLL('/System/Library/Frameworks/Foundation.framework/Foundation')
    foundation.NSHomeDirectory.restype = ctypes.c_void_p
    utf8 = ctypes.CFUNCTYPE(ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
    observed_home = Path(utf8(foundation.NSHomeDirectory(), selector(b'UTF8String')).decode()).resolve()
    if observed_home != fixed_home:
        raise AssertionError('Cocoa did not retain the private CFFIXED_USER_HOME')
    app = QApplication(sys.argv[:1])
    if app.platformName() != 'cocoa':
        raise AssertionError('Controlled normal Startup requires Cocoa')
    # The application has no QSettings calls. Cocoa's own persistence uses
    # Foundation's verified private home and this unique application identity.
    report = dict(action=action, foundation_home=str(observed_home), qt_application=app.applicationName(),
                  trace=[], timeout=False, startup_visible=False)
    def record(label, window):
        rectangle = window.geometry()
        handle = window.windowHandle()
        entry = dict(label=label, client=[rectangle.x(), rectangle.y(), rectangle.width(), rectangle.height()],
            settings_rect=getattr(window, 'settings', {}).get('window_rect'), visible=window.isVisible())
        if handle is not None:
            frame = handle.geometry()
            entry['qwindow'] = [frame.x(), frame.y(), frame.width(), frame.height()]
        if window.isVisible():
            entry['native'] = _native_dimensions(window)
        report['trace'].append(entry)
    with ExitStack() as guards:
        original_location = QStandardPaths.writableLocation
        guards.enter_context(mock.patch.object(QStandardPaths, 'writableLocation', side_effect=lambda kind:
            str(root) if kind == QStandardPaths.AppDataLocation else original_location(kind)))
        guards.enter_context(mock.patch('soundbox.rekordbox_db.db_available', return_value=False))
        guards.enter_context(mock.patch('soundbox.rekordbox_installations.installed_rekordbox', return_value=()))
        guards.enter_context(mock.patch('soundbox.metadata_save_admission.installed_rekordbox', return_value=()))
        guards.enter_context(mock.patch('desktop.workers.list_devices', return_value=[]))
        from desktop import app as core
        from desktop.startup import Startup
        from desktop.theme_controller import install
        base = core.MainWindow
        for name in ('_refresh_devices', '_maybe_fill_waveforms', '_resume_analysis_jobs',
                     '_arm_waveform_rechecks', '_schedule_stock_artwork', '_repair_import_locations'):
            guards.enter_context(mock.patch.object(base, name))
        class TracedMainWindow(base):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                record('constructor_complete', self)
            def _restore_window_geometry(self):
                record('before_restore', self)
                super()._restore_window_geometry()
                record('after_restore', self)
            def showEvent(self, event):
                record('before_show_event', self)
                super().showEvent(event)
                record('after_show_event', self)
            def resizeEvent(self, event):
                super().resizeEvent(event)
                record('resize_event', self)
        class TracedStartup(Startup):
            def _reveal(self):
                record('before_production_reveal', self.window)
                super()._reveal()
                record('after_production_reveal', self.window)
                QTimer.singleShot(0, self.window, lambda: record('queued_reveal', self.window))
        def isolated_make_app():
            # Keep production font/theme setup and this child's private Qt
            # namespace; production's fixed identity is the live app's owner.
            app.setFont(QFontDatabase.systemFont(QFontDatabase.GeneralFont))
            install(app)
            return app
        guards.enter_context(mock.patch.object(core, 'MainWindow', TracedMainWindow))
        guards.enter_context(mock.patch.object(core, 'make_app', side_effect=isolated_make_app))
        startup = TracedStartup(app, isolated_dir=root)
        timer = QTimer()
        timer.setInterval(30)
        begun = []
        def closed():
            record('before_actual_close', startup.window)
            report['manual_client'] = report['trace'][-1]['client']
            startup.window.close()
        def ready():
            if begun or startup.window is None or not startup.window.isVisible() or startup.splash.isVisible():
                return
            begun.append(True)
            timer.stop()
            report['startup_visible'] = True
            record('fully_ready', startup.window)
            report['ready_client'] = report['trace'][-1]['client']
            report['ready_native'] = report['trace'][-1]['native']
            report['native_backend'] = startup.window.player_bar.player.is_native
            if startup.window.lib is not None or not report['native_backend']:
                raise AssertionError('Controlled Startup must have no source and the actual native backend')
            if action == 'resize':
                startup.window.setGeometry(QRect(*requested))
            QTimer.singleShot(150, startup.window, closed)
        timer.timeout.connect(ready)
        def deadline():
            report['timeout'] = True
            app.quit()
        QTimer.singleShot(30000, deadline)
        timer.start()
        startup.start()
        app.exec()
        if startup.window is not None:
            record('after_event_loop', startup.window)
        report['saved_rect'] = read_state(root / 'library.json')['settings'].get('window_rect')
        report_path.write_text(json.dumps(report, indent=2))
        if report['timeout'] or not report['startup_visible']:
            raise AssertionError(report)


class WindowGeometryLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != 'cocoa':
            raise AssertionError('Window geometry lifecycle requires the Cocoa test phase')
        cls.app.setOrganizationName('LowFreqLabs')
        cls.app.setApplicationName('Soundbox')

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='soundbox-window-geometry-'))).resolve()
        self.data = self.root / 'state'
        self.data.mkdir()
        original_location = QStandardPaths.writableLocation
        self.enterContext(mock.patch.object(QStandardPaths, 'writableLocation', side_effect=lambda kind:
            str(self.data) if kind == QStandardPaths.AppDataLocation else original_location(kind)))
        self.enterContext(mock.patch('soundbox.rekordbox_db.db_available', return_value=False))
        self.enterContext(mock.patch('soundbox.rekordbox_installations.installed_rekordbox', return_value=()))
        self.enterContext(mock.patch('soundbox.metadata_save_admission.installed_rekordbox', return_value=()))
        self.enterContext(mock.patch('desktop.workers.list_devices', return_value=[]))
        self.enterContext(mock.patch('desktop.player.NativeDeckBackend',
            side_effect=RuntimeError('Synthetic geometry lifecycle disables audio')))
        from desktop.app import MainWindow
        self.window_class = MainWindow
        for name in ('_refresh_devices', '_maybe_fill_waveforms', '_resume_analysis_jobs',
                     '_arm_waveform_rechecks', '_schedule_stock_artwork', '_repair_import_locations'):
            self.enterContext(mock.patch.object(MainWindow, name))
        repository = StateRepository(self.data / 'library.json')
        repository.save({'settings': {'auto_artwork': False}})
        self.windows = []
        self.history = []
        self.previous_quit_policy = self.app.quitOnLastWindowClosed()
        self.app.setQuitOnLastWindowClosed(False)
        self.addCleanup(self.cleanup)

    def wait(self, predicate):
        deadline = time.monotonic() + 10
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(5)
        self.assertTrue(predicate(), repr(self.history))

    def settled(self, window, label):
        previous = None
        for _ in range(15):
            QTest.qWait(20)
            geometry = window.geometry()
            current = dict(client=[geometry.x(), geometry.y(), geometry.width(), geometry.height()],
                           native=_native_dimensions(window))
            if current == previous:
                self.history.append(dict(label=label, **current))
                self.assertEqual(current['native']['content'], [float(window.width()), float(window.height())])
                self.assertFalse(window.isMaximized())
                self.assertFalse(window.isFullScreen())
                return current
            previous = current
        self.fail('Synthetic Cocoa geometry did not settle: ' + repr(self.history))

    def open_prepared(self):
        """Use the same private worker preparation consumed by production Startup."""
        from desktop.startup_preparation import prepare
        from desktop.task_owner import TaskOwner
        from desktop.workers import OneShotTask
        owner = TaskOwner()
        completed = []
        worker = OneShotTask(lambda: prepare(self.data))
        owner.adopt(worker, lambda task: completed.append(task.result))
        worker.start()
        self.wait(lambda: bool(completed))
        owner.drain()
        owner.deleteLater()
        prepared = completed[0]
        if isinstance(prepared, Exception):
            raise prepared
        self.assertEqual(prepared.root, self.data)
        self.assertEqual(prepared.state, read_state(self.data / 'library.json'))
        window = self.window_class(providers=Providers('public'), isolated_dir=self.data,
                                   startup=prepared, runtime_errors=())
        self.windows.append(window)
        self.assertTrue(prepared.claimed)
        self.assertIsNone(window.lib)
        self.assertEqual(window._data_file, self.data / 'library.json')
        self.app.aboutToQuit.connect(window.shutdown)
        window.show()
        self.settled(window, 'fresh prepared show')
        return window

    def close_normally(self, window):
        window.close()  # Includes the actual pending-save gate and closeEvent.
        self.wait(lambda: not window.isVisible() and window._shutting_down
                  and not getattr(window, '_shutdown_waiting', False))
        document = read_state(self.data / 'library.json')
        self.assertFalse(window._settings_dirty_keys)
        self.assertFalse(getattr(window._state_committer, 'pending', False))
        return document

    def cleanup(self):
        for window in reversed(self.windows):
            self.app.aboutToQuit.disconnect(window.shutdown)
            if not window._shutting_down:
                self.close_normally(window)
            window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        self.app.setQuitOnLastWindowClosed(self.previous_quit_policy)

    def test_production_startup_reveal_in_private_normal_cocoa_processes_preserves_manual_size(self):
        fixed_home = self.root / 'cocoa-home'
        fixed_home.mkdir()
        identifier = 'SoundboxGeometryTest' + uuid4().hex
        available = self.app.primaryScreen().availableGeometry()
        def placed(width, height, offset_x, offset_y):
            self.assertLessEqual(width, available.width())
            self.assertLessEqual(height, available.height())
            x = min(available.left() + offset_x, available.right() - width + 1)
            y = min(available.top() + offset_y, available.bottom() - height + 1)
            rect = QRect(x, y, width, height)
            self.assertTrue(available.contains(rect))
            return [x, y, width, height]
        wanted = placed(1417, 917, 110, 100)
        previous = None
        for index, action in enumerate(('resize', 'reopen', 'resize', 'reopen')):
            report_path = self.root / ('startup-' + str(index) + '.json')
            environment = {**os.environ, 'QT_QPA_PLATFORM': 'cocoa', 'SOUNDBOX_PROFILE': 'public',
                           'CFFIXED_USER_HOME': str(fixed_home)}
            result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--geometry-startup-child',
                str(self.data), str(fixed_home), identifier, action, json.dumps(wanted), str(report_path)],
                env=environment, capture_output=True, text=True, timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            report = json.loads(report_path.read_text())
            self.history.append(report)
            self.assertFalse(report['timeout'], repr(report))
            self.assertEqual(report['foundation_home'], str(fixed_home))
            self.assertEqual(report['qt_application'], identifier)
            self.assertTrue(report['native_backend'])
            self.assertEqual(report['ready_native']['content'], report['ready_client'][2:])
            self.assertEqual(report['saved_rect'], report['manual_client'], repr(report))
            if action == 'resize':
                self.assertEqual(report['manual_client'], wanted, repr(report))
            if previous is not None:
                self.assertEqual(report['ready_client'], previous, repr(report))
            previous = report['saved_rect']
            wanted = placed(1320, 880, 70, 85)

    def test_normal_manual_sizes_survive_repeated_durable_close_and_fresh_prepared_windows(self):
        window = self.open_prepared()
        available = window.screen().availableGeometry()
        for index, size in enumerate(((1080, 740), (1180, 840), (1120, 780))):
            with self.subTest(cycle=index, size=size):
                width = max(size[0], window.minimumSizeHint().width())
                height = max(size[1], window.minimumSizeHint().height())
                window.setGeometry(QRect(available.left() + 80, available.top() + 90, width, height))
                expected = self.settled(window, 'manual normal size')
                repository = window._state_repository
                saved = self.close_normally(window)
                self.assertEqual(saved['settings']['window_rect'], expected['client'], repr(self.history))
                window = self.open_prepared()
                self.assertIsNot(window._state_repository, repository)
                restored = self.settled(window, 'reopened normal size')
                self.assertEqual(restored['client'], expected['client'], repr(self.history))
                self.assertEqual(restored['native']['content'], expected['native']['content'], repr(self.history))
                self.assertEqual(restored['native']['frame'][2:], expected['native']['frame'][2:], repr(self.history))

    def test_manual_near_screen_edge_size_survives_close_and_fresh_prepared_show(self):
        window = self.open_prepared()
        available = window.screen().availableGeometry()
        initial = self.settled(window, 'initial edge sizing facts')
        chrome = round(initial['native']['frame'][3] - initial['native']['content'][1])
        width = min(1296, available.width() - 100)
        height = available.height() - chrome
        window.setGeometry(QRect(available.right() - width + 1, available.top() + chrome, width, height))
        expected = self.settled(window, 'manual near-edge normal size')
        saved = self.close_normally(window)
        self.assertEqual(saved['settings']['window_rect'], expected['client'])
        window = self.open_prepared()
        restored = self.settled(window, 'reopened near-edge normal size')
        self.assertEqual(restored['client'], expected['client'], repr(self.history))
        self.assertEqual(restored['native']['frame'][2:], expected['native']['frame'][2:], repr(self.history))

    def test_close_then_about_to_quit_does_not_recapture_hidden_window_geometry(self):
        window = self.open_prepared()
        available = window.screen().availableGeometry()
        window.setGeometry(QRect(available.left() + 100, available.top() + 80, 1150, 790))
        expected = self.settled(window, 'manual before normal close')
        with mock.patch.object(window, '_save_columns', wraps=window._save_columns) as capture:
            saved = self.close_normally(window)
            self.assertEqual(saved['settings']['window_rect'], expected['client'])
            self.app.aboutToQuit.emit()  # Same connected shutdown slot as Startup.
            QTest.qWait(30)
            after_quit = read_state(self.data / 'library.json')
            self.assertEqual(after_quit['settings']['window_rect'], expected['client'], repr(self.history))
            self.assertEqual(capture.call_count, 1, 'One normal close must capture geometry exactly once')
        reopened = self.open_prepared()
        restored = self.settled(reopened, 'reopened after close and aboutToQuit')
        self.assertEqual(restored['client'], expected['client'], repr(self.history))


if __name__ == '__main__' and sys.argv[1:2] == ['--geometry-startup-child']:
    _startup_child(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5],
                   json.loads(sys.argv[6]), Path(sys.argv[7]))

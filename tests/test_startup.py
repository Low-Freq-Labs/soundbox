"""Startup paints before preparation and transfers complete, privately owned state."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.check_tests import qt_test_python_command


class StartupFlow(unittest.TestCase):
    def probe(self, code, *arguments):
        platform = os.environ.get('QT_QPA_PLATFORM', 'offscreen')
        result = subprocess.run(qt_test_python_command(code, *arguments, platform=platform),
                                env={**os.environ, 'QT_QPA_PLATFORM': platform, 'SOUNDBOX_PROFILE': 'public'},
                                capture_output=True, text=True, timeout=40)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_splash_is_centered_and_loading_does_not_import_the_desktop(self):
        self.probe('''
import sys
from PySide6.QtCore import QStandardPaths, Qt
QStandardPaths.setTestModeEnabled(True)
from PySide6.QtWidgets import QApplication
from desktop.startup import StartupSplash
assert 'desktop.app' not in sys.modules
assert 'numpy' not in sys.modules
app = QApplication([])
splash = StartupSplash()
splash.show()
app.processEvents()
assert not splash.grab().isNull()
assert splash.geometry().center() == splash.screen().geometry().center()
assert splash.logo.isValid()
assert splash.testAttribute(Qt.WA_TranslucentBackground)
assert splash.size().width() == 412
image = splash.grab().toImage()
assert image.pixelColor(0, 0).alpha() == 0
assert any(image.pixelColor(x, y).lightness() > 220 and image.pixelColor(x, y).alpha() > 200
           for y in range(image.height()) for x in range(image.width()))
for y in range(image.height()):
    for x in range(image.width()):
        color = image.pixelColor(x, y)
        if color.alpha():
            assert color.red() == color.green() == color.blue(), 'Splash retained an authored accent'
splash.close()
''')

    def test_complete_startup_keeps_events_alive_and_joins_both_helpers(self):
        with tempfile.TemporaryDirectory(prefix='soundbox-startup-test-') as area:
            self.probe('''
import json, sys, time
from pathlib import Path
from PySide6.QtCore import QStandardPaths, QTimer
from PySide6.QtWidgets import QApplication
QStandardPaths.setTestModeEnabled(True)
from scripts.benchmark_startup import prepare
from desktop.startup import Startup
root = Path(sys.argv[1])
prepare(root, None, 3740)
before = json.loads((root / 'library.json').read_text())
before.update(custom={'Curated': ['0', '1']}, title_overrides={'0': 'Saved title'},
              artist_overrides={'0': 'Saved artist'}, artist_aliases={'Old': 'New'})
from soundbox import libcache, source_truth
before = source_truth.stage_scope(before, libcache.load(root / 'libcache.json'), bootstrap=True)
(root / 'library.json').write_text(json.dumps(before))
app = QApplication([])
app.setOrganizationName('LowFreqLabs')
app.setApplicationName('Soundbox')
phases = []
returned = False
original_ready = Startup._state_ready
def state_ready(self, prepared):
    global returned
    window_type = self.runtime[0].MainWindow
    original_restore = window_type._restore_startup_library
    def restore(window):
        phases.append(('library', returned, window.isVisible()))
        return original_restore(window)
    window_type._restore_startup_library = restore
    original_finish = window_type._finish_window_preparation
    def finish(window):
        phases.append(('settings', returned, window.isVisible()))
        return original_finish(window)
    window_type._finish_window_preparation = finish
    original_ready(self, prepared)
    phases.append(('constructed', self.window._window_preparation_complete, self.window.isVisible()))
    returned = True
Startup._state_ready = state_ready
startup = Startup(app, isolated_dir=root)
ticks = []
report = {}
def tick():
    ticks.append(time.monotonic())
    if startup.window is None or not startup.window.isVisible():
        return
    window = startup.window
    report.update(rows=window.model.rowCount(), settings=window._settings_tabs.count(),
                  artwork=window.art_cache._area is window._state_repository.area,
                  prepared_released=startup.prepared is None, splash_closed=not startup.splash.isVisible(),
                  ticks=len(ticks), max_gap=max(b-a for a,b in zip(ticks,ticks[1:])))
    assert window._desktop_runtime_errors == ()
    assert window.native_reader.available and window._cache_process.available
    assert window._artists_generation is not None
    assert window._window_preparation_complete
    assert len(window._global_my_settings.controls) == 44
    assert window._keyboard_page is not None and window._analysis_controls is not None
    assert not window.grab().isNull()
    app.quit()
timer = QTimer()
timer.timeout.connect(tick)
timer.start(20)
QTimer.singleShot(25000, app.quit)
startup.start()
app.exec()
assert startup.window._shutdown_complete
assert report.get('rows') == 3740, report
assert report['settings'] == 6 and report['artwork'] and report['prepared_released'], report
assert report['splash_closed'] and report['ticks'] >= 2, report
assert report['max_gap'] < 2.0, report
assert phases == [('constructed', False, False), ('library', True, False), ('settings', True, False)], phases
from soundbox.state_repository import read_state
after = read_state(root / 'library.json')
for key in ('custom', 'title_overrides', 'artist_overrides', 'artist_aliases', 'imported'):
    assert after[key] == before[key], (key, before[key], after[key])
assert startup.window._cache_process.process.poll() is not None
assert startup.window.native_reader.worker.process.poll() is not None
(root / 'report.json').write_text(json.dumps(report))
''', area)
            report = json.loads((Path(area) / 'report.json').read_text())
            self.assertLess(report['max_gap'], 2.0)

    def test_quit_between_library_and_settings_preparation_closes_helpers_without_building_controls(self):
        with tempfile.TemporaryDirectory(prefix='soundbox-startup-quit-') as area:
            self.probe('''
import sys
from pathlib import Path
from PySide6.QtCore import QStandardPaths, QTimer
from PySide6.QtWidgets import QApplication
QStandardPaths.setTestModeEnabled(True)
from scripts.benchmark_startup import prepare
from desktop.startup import Startup
root = Path(sys.argv[1])
prepare(root, None, 40)
app = QApplication([])
app.setOrganizationName('LowFreqLabs')
app.setApplicationName('Soundbox')
original_finish = Startup._finish_window
def cancel_before_settings(self):
    assert self.window is not None and not self.window.isVisible()
    self.stop()
    original_finish(self)
    self.application.quit()
Startup._finish_window = cancel_before_settings
startup = Startup(app, isolated_dir=root)
QTimer.singleShot(25000, app.quit)
startup.start()
app.exec()
assert startup.stopping and startup.tasks.pending == 0
assert startup.prepared is None
assert not startup.window._window_preparation_complete
assert not getattr(startup.window, '_settings_page_created', False)
assert startup.window._cache_process.process.poll() is not None
assert startup.window.native_reader.worker.process.poll() is not None
''', area)

    def test_quit_during_preparation_drains_before_releasing_result(self):
        self.probe('''
import time
from threading import Event
from PySide6.QtCore import QStandardPaths, QTimer
from PySide6.QtWidgets import QApplication
QStandardPaths.setTestModeEnabled(True)
from desktop.startup import Startup
app = QApplication([])
startup = Startup(app)
entered = Event()
completed = []
def operation():
    entered.set()
    time.sleep(0.15)
    return 'joined'
startup._work(operation, completed.append)
def quit_when_started():
    if entered.is_set():
        app.quit()
    else:
        QTimer.singleShot(5, quit_when_started)
QTimer.singleShot(5, quit_when_started)
app.exec()
assert startup.stopping
assert startup.tasks.pending == 0
assert completed == ['joined']
assert startup.window is None
''')

    def test_settings_preparation_failure_reports_once_and_closes_owned_helpers(self):
        with tempfile.TemporaryDirectory(prefix='soundbox-startup-failure-') as area:
            self.probe('''
import sys
from pathlib import Path
from PySide6.QtCore import QStandardPaths, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
QStandardPaths.setTestModeEnabled(True)
from scripts.benchmark_startup import prepare
from desktop.startup import Startup
root = Path(sys.argv[1])
prepare(root, None, 40)
app = QApplication([])
app.setOrganizationName('LowFreqLabs')
app.setApplicationName('Soundbox')
messages = []
QMessageBox.critical = lambda parent,title,text: messages.append((title,text))
original_ready = Startup._state_ready
def state_ready(self, prepared):
    original_ready(self, prepared)
    def refused(): raise ValueError('Generated Settings preparation refusal')
    self.window._finish_window_preparation = refused
Startup._state_ready = state_ready
startup = Startup(app, isolated_dir=root)
QTimer.singleShot(25000, app.quit)
startup.start()
app.exec()
assert messages == [('SoundBox could not start', 'Generated Settings preparation refusal')], messages
assert startup.stopping and startup.tasks.pending == 0
assert startup.prepared is None and not startup.window.isVisible()
assert not startup.window._window_preparation_complete
assert startup.window._cache_process.process.poll() is not None
assert startup.window.native_reader.worker.process.poll() is not None
''', area)

    def test_startup_refusal_reports_once_and_closes_unclaimed_services(self):
        self.probe("""
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
from desktop.startup import Startup, _Preparation

app = QApplication([])
startup = Startup(app)
startup.prepared = SimpleNamespace(claimed=False, close=Mock())
with patch.object(_Preparation, 'start', side_effect=RuntimeError('launch refused')), \\
        patch.object(QMessageBox, 'critical') as report, patch('sys.excepthook') as hook:
    expired = []
    QTimer.singleShot(4000, lambda: (expired.append(True), app.quit()))
    startup.start()
    app.exec()
assert not expired, 'Startup failed to request shutdown'
report.assert_called_once_with(None, 'SoundBox could not start', 'launch refused')
hook.assert_called_once()
assert startup.stopping and not startup.tasks.pending
startup.prepared.close.assert_called_once_with()
assert startup.window is None
""")

    def test_hidden_quit_waits_for_saves_and_requires_helper_retirement(self):
        with tempfile.TemporaryDirectory(prefix='soundbox-hidden-quit-') as area:
            self.probe("""
import sys
from pathlib import Path
from unittest.mock import Mock
from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication
QStandardPaths.setTestModeEnabled(True)
from desktop.startup import Startup
from scripts.benchmark_startup import prepare
root = Path(sys.argv[1])
prepare(root, None, 40)
app = QApplication([])
events = []

def quit_before_restore(self):
    w = self.window
    assert not w._window_preparation_complete and not w.isVisible()
    close = w._cache_process.close
    def attempt_close():
        events.append('helper')
        if events.count('helper') < 3:
            raise ValueError('helper refused')
        close()
    w._cache_process.close = attempt_close
    w.player_bar.shutdown = Mock(wraps=w.player_bar.shutdown)
    app.aboutToQuit.connect(lambda: events.append('quit'))
    events.append('pending')
    w._state_maintenance = True
    app.quit()
    w._state_maintenance = w._quit_after_maintenance = False
    for n in range(3):
        events.append(n)
        app.quit()

Startup._restore_library = quit_before_restore
startup = Startup(app, isolated_dir=root)
startup.start()
app.exec()
w = startup.window
observed = list(events)
if not getattr(w, '_shutdown_complete', False):
    for _ in range(3):
        w.shutdown()
assert observed == ['pending', 0, 'helper', 1, 'helper', 2, 'helper', 'quit'], observed
assert w._shutdown_complete and not w._window_preparation_complete and not w.isVisible()
w.player_bar.shutdown.assert_called_once()
assert w._cache_process.process.poll() is not None
""", area)

    def test_required_join_runs_once_off_gui_for_refusal_before_or_after_launch(self):
        self.probe("""
import threading, time
from unittest.mock import patch
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from desktop.startup import join_cleanup, _Preparation

app = QApplication([])
original = _Preparation.start
gui = threading.get_ident()
for launched in (False, True):
    calls, ticks = [], []
    completed = threading.Event()
    threads = []
    def close():
        calls.append(threading.get_ident())
        if not launched:
            threads.append(threading.current_thread())
        time.sleep(.05)
        completed.set()
    def refuse(worker):
        if launched:
            threads.append(worker)
            original(worker)
        raise RuntimeError('launch refused')
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(True))
    timer.start(2)
    with patch.object(_Preparation, 'start', refuse):
        join_cleanup(app, close)
        assert completed.is_set()
        thread, = threads
        if launched:
            from shiboken6 import isValid
            assert not isValid(thread) or thread.wait(0)
        else:
            assert not thread.is_alive()
    timer.stop()
    assert len(calls) == 1 and calls[0] != gui, calls
    assert len(ticks) > 1, ticks
""")

    def test_refused_cleanup_keeps_dispatching_through_application_quit(self):
        self.probe("""
import threading
from unittest.mock import patch
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from desktop.startup import join_cleanup, _Preparation

app = QApplication([])
ack = threading.Event()
results = []

def close():
    QTimer.singleShot(0, app, interrupt)
    results.append(ack.wait(2))

def interrupt():
    QTimer.singleShot(0, app, ack.set)
    app.quit()

def start():
    with patch.object(_Preparation, 'start', side_effect=RuntimeError('refused')):
        join_cleanup(app, close)

QTimer.singleShot(0, app, start)
expired = []
QTimer.singleShot(4000, app, lambda: (expired.append(True), app.quit()))
app.exec()
assert not expired
assert results == [True], results
""")

    def test_prepared_state_refuses_another_area_or_second_consumer(self):
        from unittest import mock
        from desktop.startup_preparation import PreparedStartup
        root = Path('/synthetic/state')
        data = PreparedStartup(root, True, mock.Mock(path=root / 'library.json'), {}, None,
                               mock.Mock(), None, mock.Mock(), mock.Mock())
        with self.assertRaises(ValueError):
            data.claim(Path('/another/state'))
        data.claim(root)
        with self.assertRaises(ValueError):
            data.claim(root)
        data.close()
        data.cache_process.close.assert_not_called()
        data.native_reader.close.assert_not_called()

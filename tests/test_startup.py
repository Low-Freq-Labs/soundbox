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
    assert not window.grab().isNull()
    app.quit()
timer = QTimer()
timer.timeout.connect(tick)
timer.start(20)
QTimer.singleShot(25000, app.quit)
startup.start()
app.exec()
assert report.get('rows') == 3740, report
assert report['settings'] == 6 and report['artwork'] and report['prepared_released'], report
assert report['splash_closed'] and report['ticks'] >= 2, report
assert report['max_gap'] < 2.0, report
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

"""Application setup and explicit disposable diagnostic entry points.

Production launch is owned by startup; internal engine helpers bypass desktop.
"""
from __future__ import annotations

from pathlib import Path
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

def make_app() -> QApplication:
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication
    from .app import LOG, setup_logging

    logpath = setup_logging()
    LOG.info("Soundbox starting (log: %s)", logpath)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setOrganizationName("LowFreqLabs")
    app.setApplicationName("Soundbox")
    app.setFont(QFontDatabase.systemFont(QFontDatabase.GeneralFont))  # real system font
    from .theme_controller import install
    install(app)
    return app


def main():
    if not (sys.argv[1:2] in (['--isolated-trash-check'], ['--benchmark-startup'], ['--isolated-check'])):
        from .startup import run
        run()
        return
    from PySide6.QtCore import QStandardPaths, QTimer
    from .app import MainWindow

    if len(sys.argv) == 3 and sys.argv[1] == '--isolated-trash-check':
        from soundbox.mac_trash import check_synthetic
        check_synthetic(Path(sys.argv[2]).resolve())
        return
    if len(sys.argv) == 4 and sys.argv[1] == '--benchmark-startup':
        from .startup_check import run
        run(Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve())
        return
    # Explicit packaged smoke check: fresh disposable state, no library/device
    # discovery, no production log. The report is the only retained output.
    if len(sys.argv) == 3 and sys.argv[1] == "--isolated-check":
        import tempfile
        import json
        report_dir = Path(sys.argv[2]).resolve()
        report_dir.mkdir(parents=True, exist_ok=True)
        QStandardPaths.setTestModeEnabled(True)
        app = make_app()
        with tempfile.TemporaryDirectory(prefix="soundbox-isolated-") as area:
            win = MainWindow(isolated_dir=area)
            app.aboutToQuit.connect(win.shutdown)
            win.show()
            def finish_check():
                from soundbox import mac_process
                from .startup_check import runtime_crypto_check, runtime_sql_check
                win.grab().save(str(report_dir / "window.png"))
                report = {"python": sys.version,
                          "python_gil_enabled": sys._is_gil_enabled(),
                          "profile": win.providers.profile,
                          "modules": list(win.providers.modules),
                          "actions": list(win.providers.actions),
                          "native": bool(win.player_bar.player.is_native),
                          "native_process_guard": mac_process._native_function() is not None,
                          "native_process_query": type(mac_process.rekordbox_running()) is bool,
                          "private_sql_orm": runtime_sql_check(),
                          "private_aes": runtime_crypto_check(),
                          "devices": win.device_tree.topLevelItemCount(),
                          "library_loaded": win.lib is not None,
                          "art_worker": win._art_worker is not None}
                (report_dir / "runtime.json").write_text(json.dumps(report, indent=2))
                app.quit()
            QTimer.singleShot(1500, finish_check)
            app.exec()
        return

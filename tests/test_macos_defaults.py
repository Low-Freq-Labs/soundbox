import subprocess
from pathlib import Path
import runpy
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

from soundbox import macos_defaults


class MacOSDefaultsTests(unittest.TestCase):
    def test_packaged_macos_sets_only_soundbox_bundle_default(self):
        with (patch.object(macos_defaults.sys, "platform", "darwin"),
              patch.object(macos_defaults.sys, "frozen", True, create=True),
              patch.object(macos_defaults.sys, "argv", ['Soundbox']),
              patch.object(macos_defaults.subprocess, "run") as run):
            macos_defaults.disable_packaged_press_and_hold()

        run.assert_called_once_with(
            [
                "/usr/bin/defaults", "write", "com.lowfreqlabs.soundbox",
                "ApplePressAndHoldEnabled", "-bool", "false",
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )

    def test_declared_disposable_diagnostics_never_invoke_defaults(self):
        for flag in ('--isolated-check', '--benchmark-startup', '--isolated-trash-check'):
            with self.subTest(flag=flag), \
                    patch.object(macos_defaults.sys, 'platform', 'darwin'), \
                    patch.object(macos_defaults.sys, 'frozen', True, create=True), \
                    patch.object(macos_defaults.sys, 'argv', ['Soundbox', flag, '/private/generated']), \
                    patch.object(macos_defaults.subprocess, 'run') as run:
                macos_defaults.disable_packaged_press_and_hold()
                run.assert_not_called()

    def test_unknown_or_later_diagnostic_arguments_keep_the_same_bundle_command(self):
        for arguments in (['--unknown'], ['--isolated-check-extra'], ['song.wav', '--isolated-check']):
            with self.subTest(arguments=arguments), \
                    patch.object(macos_defaults.sys, 'platform', 'darwin'), \
                    patch.object(macos_defaults.sys, 'frozen', True, create=True), \
                    patch.object(macos_defaults.sys, 'argv', ['Soundbox', *arguments]), \
                    patch.object(macos_defaults.subprocess, 'run') as run:
                macos_defaults.disable_packaged_press_and_hold()
                run.assert_called_once_with(
                    ['/usr/bin/defaults', 'write', 'com.lowfreqlabs.soundbox',
                     'ApplePressAndHoldEnabled', '-bool', 'false'],
                    check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0)

    def test_actual_packaged_entry_keeps_defaults_before_application_and_diagnostics_private(self):
        entry = Path(__file__).resolve().parents[1] / 'soundbox_app.py'
        for arguments in ([], ['--unknown'], ['--isolated-check', '/private/generated'],
                          ['--benchmark-startup', '/private/generated', '/private/report'],
                          ['--isolated-trash-check', '/private/generated']):
            events = []
            application = ModuleType('desktop.application')
            application.main = lambda: events.append('application')
            with self.subTest(arguments=arguments), \
                    patch.object(sys, 'platform', 'darwin'), \
                    patch.object(sys, 'frozen', True, create=True), \
                    patch.object(sys, 'argv', ['Soundbox', *arguments]), \
                    patch.dict(sys.modules, {'desktop.application': application}), \
                    patch.object(macos_defaults.subprocess, 'run', side_effect=lambda *_args, **_kwargs: events.append('defaults')):
                runpy.run_path(str(entry), run_name='__main__')
            self.assertEqual(events, ['defaults', 'application'] if not arguments or arguments[0] == '--unknown'
                             else ['application'])

    def test_source_launch_does_not_mutate_user_defaults(self):
        with (patch.object(macos_defaults.sys, "platform", "darwin"),
              patch.object(macos_defaults.sys, "frozen", False, create=True),
              patch.object(macos_defaults.subprocess, "run") as run):
            macos_defaults.disable_packaged_press_and_hold()

        run.assert_not_called()

    def test_defaults_failure_does_not_block_launch(self):
        with (patch.object(macos_defaults.sys, "platform", "darwin"),
              patch.object(macos_defaults.sys, "frozen", True, create=True),
              patch.object(
                  macos_defaults.subprocess, "run",
                  side_effect=subprocess.TimeoutExpired("defaults", 2.0))):
            macos_defaults.disable_packaged_press_and_hold()

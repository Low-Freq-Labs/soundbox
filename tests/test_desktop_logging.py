"""Bounded Finder diagnostics with isolated child processes and generated edits."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock


def _exercise_packaged_logging(mode):
    """Child process only. Exercise real global handlers without redirecting the runner."""
    import errno
    import faulthandler
    import os
    from desktop import app

    def phase(label):
        print(mode, label, file=sys.__stderr__, flush=True)

    assert Path.home().resolve() == Path(sys.argv[2]).resolve()
    assert not app.LOG.handlers
    original = sys.stderr
    managed = Path.home() / 'Library/Logs/Soundbox/diagnostics-v1'
    real_open = os.open
    real_write = os.write
    failed = []

    def owned(fd, path):
        return fd is not None and os.path.samestat(os.fstat(fd), path.stat())

    def open_file(name, *args, **kwargs):
        if (mode == 'denied' and name == 'desktop.log'
                and owned(kwargs.get('dir_fd'), managed)):
            failed.append('open')
            raise PermissionError(errno.EACCES, 'denied')
        return real_open(name, *args, **kwargs)
    def trim_write(fd, data):
        if mode == 'trim-full' and owned(fd, managed / 'crash.pending'):
            failed.append('trim')
            raise OSError(errno.ENOSPC, 'full')
        return real_write(fd, data)
    with (mock.patch.object(os, 'open', open_file),
          mock.patch.object(os, 'write', trim_write),
          mock.patch.object(app.QStandardPaths, 'isTestModeEnabled', return_value=False),
          mock.patch.object(sys, 'frozen', True, create=True),
          mock.patch.object(faulthandler, 'enable', wraps=faulthandler.enable) as enable):
        if mode == 'enable':
            enable.side_effect = RuntimeError('trace unavailable')
        path = app.setup_logging()
    phase('configured')
    if mode == 'enable':
        assert enable.called and path
        app.LOG.warning('trace unavailable')
        return
    if mode == 'denied':
        assert failed == ['open']
    if mode in ('denied', 'blocked'):
        assert path is None and sys.stderr is original
    else:
        assert path and sys.stdout is sys.stderr and sys.stderr is not original
    if mode in ('pending', 'trim-full'):
        assert not enable.called
        assert failed == (['trim'] if mode == 'trim-full' else [])
        app.LOG.error('desktop remains available')
        return
    if mode == 'retry':
        assert enable.called
        faulthandler.dump_traceback(file=enable.call_args.args[0])
        return
    if mode == 'shared':
        target = Path.home() / 'other'
        target.hardlink_to(path)
        app.LOG.error('no longer private')
        assert not target.read_bytes()
        return
    if mode == 'small':
        app.LOG.error('small new entry')
        return
    if mode == 'loop':
        assert faulthandler.is_enabled()
        stream = enable.call_args.args[0]
        for index in range(2200):
            app.LOG.error('error %s %s', index, 'ø' * 512)
        print('界' * 400000)
        print('stdout survived')
        print('stderr survived', file=sys.stderr)
        sys.excepthook(ValueError, ValueError('uncaught survived'), None)
        app.LOG.info('handler survived')
        faulthandler.dump_traceback(file=stream)
        return

    from PySide6.QtCore import QEvent
    from soundbox.prep_edits import KEY
    from soundbox.state_repository import read_state
    from tests.test_prep_grid_fast_path import PrepGridFastPath

    PrepGridFastPath.setUpClass()
    case = PrepGridFastPath()
    try:
        case.setUp()
        case.ready_selection()
        window = case.window
        before = read_state(case.repository.path)['settings'][KEY]
        def save_and_quit():
            app.LOG.warning('write failure')
            print('redirected failure', file=sys.stderr)
            assert window._edit_grid('shift', 1, track_id='7')
            phase('grid admitted')
            case.app.sendEvent(case.app, QEvent(QEvent.Quit))
            phase('quit dispatched')
            case.wait(lambda: getattr(window, '_shutdown_complete', False))
            phase('shutdown complete')
        if mode in ('full', 'rotation'):
            real_replace = os.replace
            if mode == 'rotation':
                path.write_bytes(b'x' * (1024 * 1024))
            def write(fd, data):
                if mode == 'full' and owned(fd, path):
                    failed.append('write')
                    raise OSError(errno.ENOSPC, 'full')
                return real_write(fd, data)
            def replace(src, dest, *args, **kwargs):
                if (mode == 'rotation' and src == 'desktop.log' and dest == 'desktop.previous.log'
                        and owned(kwargs.get('src_dir_fd'), managed)
                        and owned(kwargs.get('dst_dir_fd'), managed)):
                    failed.append('rotate')
                    raise OSError(errno.ENOSPC, 'full')
                return real_replace(src, dest, *args, **kwargs)
            with mock.patch.object(os, 'write', write), mock.patch.object(os, 'replace', replace):
                save_and_quit()
                assert failed == ['write' if mode == 'full' else 'rotate'], failed
        else:
            save_and_quit()
        after = read_state(case.repository.path)['settings'][KEY]
        assert len(after[0]['operations']) == len(before[0]['operations']) + 1
    finally:
        case.doCleanups()


class PackagedLogging(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.logs = self.home / 'Library/Logs/Soundbox'
        self.logs.mkdir(parents=True)
        self.managed = self.logs / 'diagnostics-v1'

    def launch(self, mode):
        import os
        import subprocess
        code = ("import sys, faulthandler; sys.path.insert(0, 'tests'); "
                "faulthandler.dump_traceback_later(15, file=sys.__stderr__); "
                "from tests.test_desktop_logging import _exercise_packaged_logging; "
                "_exercise_packaged_logging(sys.argv[1]); faulthandler.cancel_dump_traceback_later()")
        try:
            result = subprocess.run(
                [sys.executable, '-B', '-c', code, mode, str(self.home)],
                cwd=Path(__file__).resolve().parents[1],
                env=dict(os.environ, HOME=str(self.home), CFFIXED_USER_HOME=str(self.home),
                         TMPDIR=str(self.home), QT_QPA_PLATFORM='offscreen'),
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=20)
        except subprocess.TimeoutExpired as error:
            self.fail(f'{mode} child timed out after 20 seconds. {(error.stderr or b"")[-8000:]!r}')
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])

    def test_error_loop_and_redirects_share_a_bound_across_launches(self):
        limit = 1024 * 1024
        legacy = {}
        for name in ('soundbox.log', 'crash-stacks.log'):
            path = self.logs / name
            path.write_bytes(name.encode())
            legacy[path] = (path.stat().st_ino, path.read_bytes())
        self.managed.mkdir(mode=0o700)
        crash = self.managed / 'crash.log'
        crash.touch(mode=0o600)
        crash.write_bytes(b'x' * (limit + 1) + b'recent crash')
        for _ in range(3):
            self.launch('loop')
            for path, identity in legacy.items():
                self.assertEqual((path.stat().st_ino, path.read_bytes()), identity)
            self.assertEqual(set(p.name for p in self.managed.iterdir()),
                             {'desktop.log', 'desktop.previous.log', 'crash.log'})
            for name in ('desktop.log', 'desktop.previous.log'):
                self.assertLessEqual((self.managed / name).stat().st_size, limit)
            text = (self.managed / 'desktop.log').read_text()
            for marker in ('handler', 'stdout', 'stderr', 'uncaught'):
                self.assertIn(marker + ' survived', text)
            trace = crash.read_bytes()
            self.assertIn(b'recent crash', trace)
            self.assertIn(b'_exercise_packaged_logging', trace)
            self.assertLess(len(trace), limit + 4096)

    def test_failed_logging_does_not_block_grid_edit_and_quit(self):
        self.managed.write_bytes(b'unavailable')
        self.launch('blocked')
        self.assertEqual(self.managed.read_bytes(), b'unavailable')
        self.managed.rename(self.home / 'sentinel')
        self.launch('denied')
        self.launch('full')
        current = self.managed / 'desktop.log'
        self.launch('rotation')
        self.assertEqual(current.stat().st_size, 1024 * 1024)

    def test_linked_log_is_not_followed(self):
        self.managed.mkdir(mode=0o700)
        target = self.home / 'prior'
        target.write_bytes(b'prior')
        (self.managed / 'desktop.log').symlink_to(target)
        self.launch('blocked')
        self.assertEqual(target.read_bytes(), b'prior')

    def test_startup_uses_existing_size_and_refuses_late_hardlink(self):
        self.managed.mkdir(mode=0o700)
        current = self.managed / 'desktop.log'
        self.launch('shared')
        self.assertEqual(current.read_bytes(), b'')
        current.rename(self.home / 'shared')
        current.touch(mode=0o600)
        current.write_bytes(b'x' * (1024 * 1024 - 1))
        self.launch('small')
        self.assertIn(b'small new entry', current.read_bytes())
        self.assertEqual((self.managed / 'desktop.previous.log').stat().st_size, 1024 * 1024 - 1)

    def test_failed_crash_trim_preserves_trace_and_independent_logging(self):
        self.managed.mkdir(mode=0o700)
        crash = self.managed / 'crash.log'
        crash.touch(mode=0o600)
        crash.write_bytes(b'x' * (1024 * 1024) + b'recent')
        identity = crash.stat().st_ino, crash.read_bytes()
        pending = self.managed / 'crash.pending'
        self.launch('trim-full')
        self.assertFalse(pending.exists())
        pending.write_bytes(b'unknown')
        retry = self.managed / 'crash.retry'
        retry.write_bytes(b'other')
        self.launch('pending')
        self.assertEqual(retry.read_bytes(), b'other')
        self.assertEqual(pending.read_bytes(), b'unknown')
        self.assertEqual((crash.stat().st_ino, crash.read_bytes()), identity)
        self.assertEqual((self.managed / 'desktop.log').read_bytes().count(
            b'desktop remains available'), 2)
        retry.rename(self.home / 'retained')
        self.launch('retry')
        self.assertEqual(pending.read_bytes(), b'unknown')
        self.assertIn(b'recent', crash.read_bytes())
        self.assertIn(b'_exercise_packaged_logging', crash.read_bytes())
        self.assertFalse(retry.exists())

    def test_public_directory_is_refused(self):
        self.managed.mkdir()
        self.managed.chmod(0o755)
        self.launch('blocked')
        self.assertEqual(list(self.managed.iterdir()), [])

    def test_unavailable_fault_handler_leaves_desktop_logging_usable(self):
        self.launch('enable')
        self.assertIn(b'trace unavailable', (self.managed / 'desktop.log').read_bytes())

    def test_unexpected_oversized_log_cannot_replace_its_predecessor(self):
        self.managed.mkdir(mode=0o700)
        active = self.managed / 'desktop.log'
        prior = self.managed / 'desktop.previous.log'
        for path in (active, prior):
            path.touch(mode=0o600)
        active.write_bytes(b'x' * (1024 * 1024 + 1))
        prior.write_bytes(b'previous')
        self.launch('small')
        self.assertEqual(prior.stat().st_size, len(b'previous'))
        self.assertEqual(prior.read_bytes(), b'previous')
        self.assertEqual(active.stat().st_size, 1024 * 1024 + 1)

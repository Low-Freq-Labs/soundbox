"""Current state, interrupted publication and pre-policy recovery evidence."""
import json
from pathlib import Path
import tempfile
import unittest

from soundbox import backup
from soundbox.state_repository import StateRepository, read_state


class StateRetention(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'data/library.json'
        self.repo = StateRepository(self.path)

    def test_repeated_current_edits_preserve_all_legacy_files(self):
        import os
        history = self.path.parent / 'backups'
        history.mkdir()
        for i in range(12):
            item = history / f'library-20000101-0000{i:02d}-00000000.json'
            item.write_text(json.dumps({'custom': {str(i): []}}))
            os.utime(item, (946684800, 946684800))
        def evidence():
            return {p.name: (p.stat().st_ino, p.read_bytes()) for p in history.iterdir()}
        before = evidence()
        for i in range(4):
            expected = {'custom': {'active': [str(i)]}}
            self.repo.save(expected)
            self.assertEqual(StateRepository(self.path).load(), expected)
        self.assertEqual(evidence(), before)

    def test_successful_restore_does_not_accumulate_snapshots(self):
        self.repo.save({'custom': {'old': []}})
        source = self.root / 'selected/library.json'
        incoming = {'custom': {'new': []}}
        StateRepository(source).save(incoming)
        history = self.path.parent / 'backups'
        history.mkdir()
        prior = history / 'library-existing.json'
        prior.write_bytes(b'{}')
        before = prior.stat()
        for _ in range(4):
            backup.restore_backup(self.path.parent, source)
            self.assertEqual(read_state(self.path), incoming)
            self.assertEqual(list(history.iterdir()), [prior])
            self.assertEqual(prior.read_bytes(), b'{}')
            self.assertEqual(prior.stat().st_ino, before.st_ino)
            self.assertEqual(prior.stat().st_mtime_ns, before.st_mtime_ns)

    def test_restore_refuses_ambiguous_existing_history(self):
        self.repo.save({'custom': {'current': []}})
        source = self.root / 'selected/library.json'
        StateRepository(source).save({'custom': {'new': []}})
        for index, path in enumerate((self.path, source)):
            history = path.parent / 'backups'
            history.mkdir()
            (history / 'library-old.json').write_text(json.dumps({'index': index}))
        with self.assertRaises(ValueError):
            backup.restore_backup(self.path.parent, source)
        self.assertEqual(read_state(self.path), {'custom': {'current': []}})
        self.assertEqual((self.path.parent / 'backups/library-old.json').read_text(), '{"index": 0}')

    def test_restore_history_io_error_is_not_absence(self):
        import errno
        from unittest.mock import patch
        self.repo.save({'custom': {'old': []}})
        source = self.root / 'selected/library.json'
        StateRepository(source).save({'custom': {'new': []}})
        for path, payload in ((self.path, b'old'), (source, b'new')):
            (path.parent / 'backups').mkdir()
            (path.parent / 'backups/library-old.json').write_bytes(payload)
        item = self.path.parent / 'backups/library-old.json'
        original = Path.lstat
        failed = False
        def stat(path):
            nonlocal failed
            if not failed and path == item:
                failed = True
                raise OSError(errno.EIO, 'unreadable')
            return original(path)
        with patch.object(Path, 'lstat', stat), self.assertRaises(OSError) as caught:
            backup.restore_backup(self.path.parent, source)
        self.assertEqual(caught.exception.errno, errno.EIO)
        self.assertEqual(item.read_bytes(), b'old')
        self.assertEqual(read_state(self.path), {'custom': {'old': []}})

    def test_combined_history_limit_and_dangling_link(self):
        from unittest.mock import patch
        self.repo.save({'custom': {'old': []}})
        source = self.root / 'selected/library.json'
        StateRepository(source).save({'custom': {'new': []}})
        for index, path in enumerate((self.path, source)):
            history = path.parent / 'backups'
            history.mkdir()
            (history / f'library-{index}.json').write_bytes(b'{}')
        with patch.object(backup, '_MAX_FILES', 2), self.assertRaisesRegex(ValueError, 'too many files'):
            backup.restore_backup(self.path.parent, source)
        link = self.path.parent / 'backups/library-1.json'
        link.symlink_to(self.root / 'absent')
        with self.assertRaises(ValueError):
            backup.restore_backup(self.path.parent, source)
        self.assertTrue(link.is_symlink())
        self.assertEqual(read_state(self.path), {'custom': {'old': []}})

    def test_current_stat_failure_never_authorizes_save_or_skips_backup(self):
        import errno
        import os
        from unittest.mock import patch

        self.repo.save({'settings': {'zoom': 1}})
        self.repo.load()
        original, original_link = os.stat, os.lstat
        for operation in (lambda: self.repo.save({'settings': {'zoom': 2}}), self.repo.backup):
            with self.subTest(operation=operation):
                self.path.write_bytes(b'{damaged')
                failures = []
                def fail_once(call, path, *args, **kwargs):
                    if not failures and not isinstance(path, int) and Path(path) == self.path:
                        failures.append(path)
                        raise OSError(errno.EIO, 'current state unavailable')
                    return call(path, *args, **kwargs)
                from functools import partial
                with (patch('os.stat', partial(fail_once, original)),
                      patch('os.lstat', partial(fail_once, original_link)),
                      self.assertRaises(OSError) as caught):
                    operation()
                self.assertEqual(caught.exception.errno, errno.EIO)
                self.assertEqual(len(failures), 1)
                self.assertEqual(self.path.read_bytes(), b'{damaged')
                self.assertFalse((self.path.parent / 'backups').exists())

    def test_explicit_backup_refuses_occupied_name(self):
        from unittest.mock import patch
        self.repo.save({'custom': {'new': []}})
        history = self.path.parent / 'backups'
        history.mkdir()
        prior = history / 'library-fixed-id.json'
        prior.write_bytes(b'preserve')
        with patch('soundbox.state_repository.time.strftime', return_value='fixed'), \
                patch('soundbox.state_repository.uuid.uuid4') as fresh:
            fresh.return_value.hex = 'id'
            with self.assertRaises(FileExistsError):
                self.repo.backup()
        self.assertEqual(prior.read_bytes(), b'preserve')

    def test_late_staging_stat_error_never_orphans_current_records(self):
        import errno
        import os
        from unittest.mock import patch
        from tests.test_state_records import values
        old = values(1)
        self.repo.save(old)
        source = self.root / 'selected/library.json'
        StateRepository(source).save({'custom': {'new': []}})
        original, original_link = os.stat, os.lstat
        staged = []
        failed = []
        def read(path):
            document = read_state(path)
            if path.parent.name == 'merged':
                staged.append(path)
            return document
        def stat(call, path, *args, **kwargs):
            if len(staged) == 2 and not failed and path == staged[-1]:
                failed.append(path)
                raise OSError(errno.EIO, 'late staging error')
            return call(path, *args, **kwargs)
        from functools import partial
        with (patch.object(backup, 'read_state', read),
              patch('os.stat', partial(stat, original)), patch('os.lstat', partial(stat, original_link)),
              self.assertRaises(OSError) as error):
            backup.restore_backup(self.path.parent, source)
        self.assertEqual(error.exception.errno, errno.EIO)
        self.assertTrue(failed)
        self.assertEqual(read_state(self.path), old)

    def test_read_failure_is_not_a_damaged_library(self):
        import errno
        from unittest.mock import patch
        from soundbox.state_repository import _read_document
        old = {'custom': {'old': []}}
        self.repo.save(old)
        source = self.root / 'selected/library.json'
        StateRepository(source).save({'custom': {'new': []}})
        def read(path):
            if path == self.path:
                raise OSError(errno.EIO, 'unreadable')
            return _read_document(path)
        with patch('soundbox.state_repository._read_document', read), self.assertRaises(OSError):
            backup.restore_backup(self.path.parent, source)
        self.assertEqual(read_state(self.path), old)
        self.assertFalse((self.path.parent / 'backups').exists())

    def test_history_slot_must_be_a_directory(self):
        self.repo.save({'custom': {'old': []}})
        before = self.path.read_bytes()
        selected = self.root / 'selected'
        selected.mkdir()
        (selected / 'library.json').write_text('{}')
        (selected / 'backups').write_bytes(b'not a directory')
        with self.assertRaises(ValueError):
            backup.restore_backup(self.path.parent, selected)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.path.parent / 'backups').exists())

    def test_finder_history_metadata_neither_conflicts_nor_replaces_local_files(self):
        self.repo.save({'custom': {'old': []}})
        selected = self.root / 'selected'
        for directory in (selected, self.path.parent):
            folder = directory / 'backups'
            folder.mkdir(parents=True)
            (folder / '.DS_Store').write_bytes(directory.name.encode())
        (selected / 'library.json').write_text('{}')
        (selected / 'backups/saved.json').write_text('{}')
        metadata = self.path.parent / 'backups/.DS_Store'
        original = metadata.stat()
        backup.restore_backup(self.path.parent, selected)
        self.assertEqual(metadata.read_bytes(), b'data')
        self.assertEqual(metadata.stat().st_ino, original.st_ino)
        self.assertEqual((self.path.parent / 'backups/saved.json').read_bytes(), b'{}')
        self.assertEqual(read_state(self.path), {})

    def test_nested_damage_history_synced_before_commit_and_failure_rolls_back(self):
        from unittest.mock import patch
        from soundbox import state_io
        self.path.write_bytes(b'damaged')
        selected = self.root / 'selected/library.json'
        StateRepository(selected).save({'custom': {'new': []}})
        history = self.repo.area.root / 'backups'
        sync = state_io.sync_dir
        publish = state_io.atomic_bytes
        events = []

        def observe(path):
            events.append(path)
            sync(path)

        def mark(path, data):
            if path == self.repo.area.journal / 'journal.json':
                events.append('journal')
            if path == self.repo.area.journal / 'committed':
                events.append('committed')
            publish(path, data)

        def fail(path):
            if path == history:
                raise OSError('history sync')
            sync(path)

        with patch.object(state_io, 'sync_dir', fail), self.assertRaisesRegex(OSError, 'history sync'):
            backup.restore_backup(self.path.parent, selected)
        self.assertEqual(self.path.read_bytes(), b'damaged')
        self.repo.area.recover()
        with patch.object(state_io, 'sync_dir', observe), patch.object(state_io, 'atomic_bytes', mark):
            backup.restore_backup(self.path.parent, selected)
        before = events[:events.index('journal')]
        self.assertIn(history, before)
        self.assertIn(self.repo.area.root, before[before.index(history)+1:])
        self.assertIn(history, events[:events.index('committed')])
        damaged, = history.glob('pre-restore-*-damaged/library.json')
        self.assertEqual(damaged.read_bytes(), b'damaged')

    def test_cold_rollback_with_missing_new_parent_keeps_io_errors_visible(self):
        from unittest.mock import patch
        from soundbox import state_io
        area = self.repo.area
        area.journal.mkdir()
        rows = [{'path': 'library.json', 'existed': True},
                {'path': 'backups/damage/library.json', 'existed': False}]
        (area.journal / 'journal.json').write_text(json.dumps(rows))
        (area.journal / 'old-0').write_bytes(b'damaged')
        self.path.write_bytes(b'{}')
        history = area.root / 'backups'
        history.mkdir()
        sync = state_io.sync_dir

        def fail(path):
            if path == history:
                raise OSError('history unavailable')
            sync(path)

        with patch.object(state_io, 'sync_dir', fail), self.assertRaisesRegex(OSError, 'history unavailable'):
            state_io.StateArea(area.root)
        self.assertEqual((area.journal / 'old-0').read_bytes(), b'damaged')
        state_io.StateArea(area.root)
        self.assertEqual(self.path.read_bytes(), b'damaged')
        self.assertFalse(area.journal.exists())
        self.assertFalse((history / 'damage').exists())

    def test_missing_library_with_history_needs_explicit_selection(self):
        history = self.path.parent / 'backups'
        history.mkdir()
        (history / '.DS_Store').write_bytes(b'Finder metadata')
        self.assertEqual(self.repo.load(), {})
        self.assertTrue(self.repo.writable)
        selected = history / 'library-old.json'
        selected.write_text('{"custom":{"Old":[]}}')
        self.assertEqual(self.repo.load(), {})
        self.assertFalse(self.repo.writable)
        self.assertIsNone(self.repo.recovery.damaged)
        with self.assertRaises(OSError):
            self.repo.save({'settings': {}})
        self.assertFalse(self.path.exists())
        backup.restore_backup(self.path.parent, selected)
        self.assertEqual(self.repo.load(), {'custom': {'Old': []}})
        self.assertTrue(self.repo.writable)

    def test_legacy_history_never_silently_replaces_a_damaged_library(self):
        self.path.write_bytes(b'damaged')
        history = self.path.parent / 'backups'
        history.mkdir()
        selected = history / 'library-old.json'
        selected.write_bytes(b'{"custom":{"Old":[]}}')
        original = selected.stat()
        for _ in range(2):
            owner = StateRepository(self.path)
            self.assertEqual(owner.load(), {})
            self.assertFalse(owner.writable)
            self.assertEqual(self.path.read_bytes(), b'damaged')
            self.assertEqual(owner.recovery.damaged.read_bytes(), b'damaged')
            with self.assertRaises(OSError):
                owner.save({'settings': {}})
        self.assertEqual(len(list(self.path.parent.glob('library.corrupt-*.json'))), 1)
        backup.restore_backup(self.path.parent, selected)
        self.assertEqual(owner.load(), {'custom': {'Old': []}})
        self.assertEqual(selected.stat().st_ino, original.st_ino)
        self.assertEqual(selected.stat().st_mtime_ns, original.st_mtime_ns)

    def test_recovery_does_not_follow_a_linked_library(self):
        decoy = self.root / 'decoy.json'
        decoy.write_bytes(b'outside')
        self.path.symlink_to(decoy)
        with self.assertRaisesRegex(ValueError, 'regular file'):
            self.repo.load()
        self.assertFalse(self.repo.writable)
        self.assertFalse(list(self.path.parent.glob('library.corrupt-*')))
        self.assertTrue(self.path.is_symlink())

    def test_recovery_refuses_linked_damage_evidence(self):
        import hashlib
        payload = b'broken'
        self.path.write_bytes(payload)
        decoy = self.root / 'decoy.json'
        decoy.write_bytes(payload)
        evidence = self.path.with_name(f'library.corrupt-{hashlib.sha256(payload).hexdigest()}.json')
        evidence.symlink_to(decoy)
        with self.assertRaisesRegex(ValueError, 'Symlink in state path'):
            self.repo.load()
        self.assertFalse(self.repo.writable)
        self.assertTrue(evidence.is_symlink())

    def test_recovery_does_not_bypass_the_capture_limit(self):
        from unittest.mock import patch
        from soundbox import state_records
        self.repo.save({'settings': {}})
        self.repo.load()
        selected = self.root / 'selected/library.json'
        selected.parent.mkdir()
        selected.write_bytes(b'{}')
        original = self.path.read_bytes()
        with patch.object(state_records, 'MAX_BYTES', len(original) - 1):
            with self.assertRaisesRegex(ValueError, 'safety limit'):
                self.repo.load()
            self.assertFalse(self.repo.writable)
            with self.assertRaisesRegex(ValueError, 'safety limit'):
                backup.restore_backup(self.path.parent, selected)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse(list(self.path.parent.glob('library.corrupt-*')))

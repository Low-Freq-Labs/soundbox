"""Generated historical evidence across real state publication and joined callbacks.

The small Qt host uses production presentation, commit and maintenance methods.
Snapshot encoding stays in-process; these tests do not exercise helper transport,
native source readers/writers, a real application or device discovery.
"""
from contextlib import ExitStack
import builtins
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
from threading import Event, get_ident
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame

from desktop.app import MainWindow
from desktop.graveyard_presentation import GraveyardPresentation
from desktop.settings_page import SettingsPageMixin
from desktop.tag_controller import TagEditController
from desktop.task_owner import TaskOwner
from soundbox import backup, browser_cache, graveyard, graveyard_history, libcache, source_truth
from soundbox.library import Library, Track
from soundbox.state_repository import StateRepository, read_state


RETIRED = '/unavailable-p17-ownership'
SOURCE = RETIRED + '/library/master.db'
UUID = '00000000-0000-4000-8000-000000000001'


def historical_document():
    return dict(format=graveyard_history.FORMAT, source=SOURCE, library_id='123', tracks={
        'local': dict(id='1', uuid=UUID, path=RETIRED + '/canonical/song.wav',
            source=SOURCE, library_id='123', display=dict(title='Historical title', artist='Artist', size=123),
            proof=dict(kind='retained-exact-native-row',
                provenance=RETIRED + '/retired-diagnostic/rows.json', row_sha256='a' * 64))})


class GeneratedSnapshotEncoder:
    """Use the real cache codec, with a deterministic first preparation barrier."""
    available = True

    def __init__(self, root):
        self.root = root
        self.entered = Event()
        self.release = Event()
        self.hold_first = False
        self.calls = []

    def prepare(self, library):
        self.calls.append((get_ident(), tuple(library.tracks_by_id)))
        if self.hold_first and len(self.calls) == 1:
            self.entered.set()
            if not self.release.wait(5):
                raise AssertionError('Generated snapshot preparation was not released')
        path = self.root / ('encoded-' + str(len(self.calls)) + '.json')
        libcache.dump(library, path)
        return path.read_bytes()

    def write_browser(self, _inputs, rows, *, key=None):
        if key is not None:
            browser_cache.dump(self.root / 'browsercache.json', key, rows)


class LegacyHistoryRestoreOwnership(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = self.enterContext(tempfile.TemporaryDirectory(prefix='p17-owners-'))
        self.root = Path(self.temporary).resolve()
        self.data = self.root / 'state'
        self.data.mkdir()
        self.history = historical_document()
        self.history_path = graveyard.archive_path(self.data, SOURCE, '123')
        self.history_path.parent.mkdir()
        # Deliberately retain formatting as well as logical proof values.
        self.history_bytes = (json.dumps(self.history, indent=3) + '\n').encode()
        self.history_path.write_bytes(self.history_bytes)
        self.base = Library({'2': Track('2', 'Current', 'Artist',
            'file://' + RETIRED + '/other.wav', source_native_id='2',
            source_uuid='00000000-0000-4000-8000-000000000002')}, [], SOURCE,
            source_kind='rekordbox-db', source_library_id='123')
        receipt = dict(format=graveyard.DISPOSAL_FORMAT, kind='track-disposal',
            source=SOURCE, source_kind='rekordbox-db', library_id='123', local_id='local',
            native_id='1', uuid=UUID, path=RETIRED + '/canonical/song.wav',
            native_path=RETIRED + '/raw-alias/song.wav', operation_id='original-confirmed-operation',
            trash=RETIRED + '/Trash/song.wav', kept=False, plan_sha256='b' * 64)
        settings = {graveyard.DISPOSAL_KEY: graveyard.remember_disposal({}, receipt),
            source_truth.CURATION: dict(format=source_truth._FORMAT, active=dict(
                scope=source_truth.scope(self.base), pins={'local': dict(native_id='1', uuid=UUID,
                    path=receipt['native_path'])}))}
        settings[graveyard.PRESENTATION_KEY] = graveyard.prepare_presentation(
            self.base, self.base, settings, {'local'}, imported={})
        repository = StateRepository(self.data / 'library.json')
        repository.save(dict(settings=settings, hidden_tracks={'local': '2026-12-02'},
            title_overrides={'local': 'Preserved curation'}, imported={}))
        libcache.dump(self.base, self.data / 'libcache.json')
        w = self.window = QFrame()
        w.lib = self.base
        w.settings = deepcopy(settings)
        w._state_repository = repository
        w._data_file = repository.path
        w.imported = {}; w.custom = {}; w.titles = {'local': 'Preserved curation'}
        w.overrides = {}; w.aliases = {}; w.removals = {}; w.playlist_additions = {}
        w.hidden = {'local'}; w.hidden_dates = {'local': '2026-12-02'}; w._last_xml = ''
        w._state_committer = None; w._state_publication = False
        w._state_maintenance = False; w._shutting_down = False
        w._rekordbox_source_verified = True
        w._refresh_worker = None; w._libcache_worker = None; w._libcache_pending = None
        w._cache_tasks = TaskOwner(w); w._oneshots = []
        w.tag_controller = TagEditController(self.data, w, store_factory=lambda _: None)
        w.tag_controller.verified = True
        w._cache_gen = w._display_input_generation = 1
        w._display_inputs = w._browser_cache_inputs = (frozenset({('2', 'Current', 'Artist')}), 'policy', '[]')
        w._browser_cache_key = browser_cache.fingerprint(w._display_inputs)
        w._row_cache = {'2': self.base.tracks_by_id['2'].to_row()}
        self.encoder = GeneratedSnapshotEncoder(self.data)
        w._cache_process = self.encoder
        self.presentation = GraveyardPresentation(w)
        w.graveyard_presentation = self.presentation
        for name in ('_cache_library', '_start_library_cache', '_save_state'):
            setattr(w, name, getattr(MainWindow, name).__get__(w))
        w._flash_status = mock.Mock()
        self.addCleanup(self.close)
        self.guards = self.enterContext(ExitStack())
        self._guard_retired_paths()
        self.guards.enter_context(mock.patch('soundbox.native_transaction.NativeTransactionLease.__init__',
            side_effect=AssertionError('Historical evidence cannot acquire native authority')))

    def _guard_retired_paths(self):
        def reject(path):
            if not isinstance(path, int) and os.fsdecode(os.fspath(path)).startswith(RETIRED):
                raise AssertionError('Historical source/audio/provenance IO: ' + str(path))
        for name in ('open', 'resolve', 'stat', 'lstat'):
            original = getattr(Path, name)
            def guarded(path, *args, _original=original, **kwargs):
                reject(path)
                return _original(path, *args, **kwargs)
            self.guards.enter_context(mock.patch.object(Path, name, guarded))
        for owner, names in ((os, ('open', 'stat', 'lstat', 'scandir', 'readlink')),
                             (builtins, ('open',))):
            for name in names:
                original = getattr(owner, name)
                def guarded_io(path, *args, _original=original, **kwargs):
                    reject(path)
                    return _original(path, *args, **kwargs)
                self.guards.enter_context(mock.patch.object(owner, name, guarded_io))
        self.guards.enter_context(mock.patch('soundbox.graveyard._connect',
            side_effect=AssertionError('Historical evidence cannot open a native source')))

    def close(self):
        self.encoder.release.set()
        self.presentation.stop()
        self.presentation.tasks.drain()
        committer = self.window._state_committer
        if committer is not None:
            committer.owner.drain()
        self.window._cache_tasks.drain()
        self.window.tag_controller.owner.drain()
        self.window.deleteLater()
        self.app.processEvents()

    def wait(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(5)
        self.assertTrue(condition(), 'Generated ownership callback did not settle')

    def settled(self):
        committer = self.window._state_committer
        return (not self.presentation.tasks.pending and not self.presentation.active
            and self.presentation.requested is None and (committer is None or not committer.pending))

    def candidate(self, identity='3'):
        return replace(self.base, tracks_by_id={**self.base.tracks_by_id,
            identity: Track(identity, 'New ' + identity, 'Artist',
                'file://' + RETIRED + '/' + identity + '.wav', source_native_id=identity,
                source_uuid='00000000-0000-4000-8000-' + identity.zfill(12))})

    def hold_preparation(self):
        self.encoder.hold_first = True
        self.window.lib = self.candidate()
        self.window._cache_library()
        self.wait(self.encoder.entered.is_set)
        self.assertEqual(self.presentation.tasks.pending, 1)
        self.assertEqual(len(self.window._oneshots), 1)
        self.assertFalse(self.window._state_publication)

    def retained_files(self):
        names = ['library.json', 'libcache.json', str(self.history_path.relative_to(self.data))]
        names += [str(path.relative_to(self.data)) for path in (self.data / '.state-records').glob('*.json')]
        return {name: (self.data / name).read_bytes() for name in names}

    def assert_history(self):
        self.assertEqual(self.history_path.read_bytes(), self.history_bytes)
        self.assertEqual(graveyard_history.read(self.history_path)[1], self.history)
        proof = self.history['tracks']['local']['proof']
        self.assertFalse(graveyard._absence_proof(proof))
        self.assertNotIn('database_sha256', proof)
        self.assertFalse(list(self.data.glob('*authority*')))

    def selected_backup(self):
        root = self.root / 'selected'
        root.mkdir()
        settings = deepcopy(read_state(self.window._state_repository.path)['settings'])
        settings['theme_accent'] = 'restored-choice'
        StateRepository(root / 'library.json').save(dict(settings=settings,
            title_overrides={'local': 'Restored musical edit'}, hidden_tracks={'local': 'restored'}, imported={}))
        history = graveyard.archive_path(root, SOURCE, '123')
        history.parent.mkdir()
        history.write_bytes(self.history_bytes)
        return root

    def test_same_owner_revision_retries_and_preserves_newer_canonical_curation(self):
        self.hold_preparation()
        w = self.window
        w.settings['theme_accent'] = 'newer-choice'
        w.titles['local'] = 'Newer musical edit'
        w._state_repository.save(dict(settings=w.settings, title_overrides=w.titles))
        self.encoder.release.set()
        self.wait(self.settled)
        saved = read_state(w._state_repository.path)
        self.assertEqual(saved['title_overrides']['local'], 'Newer musical edit')
        self.assertEqual(saved['settings']['theme_accent'], 'newer-choice')
        self.assertEqual(len(self.encoder.calls), 2)
        self.assertTrue(all(thread != get_ident() for thread, _ids in self.encoder.calls))
        cold = libcache.load(self.data / 'libcache.json')
        self.assertEqual(set(cold.tracks_by_id), {'2', '3'})
        self.assertEqual(graveyard.disposed_ids(cold, saved['settings'], {'local'}, imported={}), {'local'})
        self.assertEqual(self.presentation.error, '')
        self.assertFalse(w.tag_controller.state_commit_owned)
        self.assert_history()

    def test_engine_restore_during_preparation_fences_old_callback_without_gui_drain(self):
        self.hold_preparation()
        w = self.window
        epoch = w._state_repository.area.generation
        backup.restore_backup(self.data, self.selected_backup())
        self.assertGreater(w._state_repository.area.generation, epoch)
        # A newer accepted refresh must not be replaced by the held old bytes.
        libcache.dump(self.candidate('4'), self.data / 'libcache.json')
        expected = self.retained_files()
        self.encoder.release.set()
        self.wait(self.settled)
        self.assertEqual(self.retained_files(), expected)
        self.assertEqual(len(self.encoder.calls), 1)
        self.assertEqual(read_state(w._state_repository.path)['title_overrides']['local'], 'Restored musical edit')
        self.assertEqual(self.presentation.error, '')
        self.assert_history()

    def test_repository_replacement_generation_and_source_fences_preserve_newer_files(self):
        # Each variant starts a distinct owned worker; no variant borrows a
        # previous callback's source/request/repository identity.
        for change in ('repository', 'repository-generation', 'source', 'source-activity'):
            with self.subTest(owner=change):
                self.encoder.calls.clear(); self.encoder.entered.clear(); self.encoder.release.clear()
                old = StateRepository(self.data / 'library.json')
                old.load(); self.window._state_repository = old
                self.window.lib = self.base
                self.hold_preparation()
                settings = {**read_state(old.path)['settings'], 'theme_accent': change}
                old.save({'settings': settings})
                self.window.settings = settings
                if change == 'repository':
                    replacement = StateRepository(old.path)
                    replacement.load(); self.window._state_repository = replacement
                elif change == 'repository-generation':
                    old.generation += 1  # Independent in-memory owner fence.
                elif change == 'source':
                    self.window.lib = replace(self.base, source=RETIRED + '/B/master.db', source_library_id='456')
                else:
                    self.window.tag_controller.busy = True
                    self.window.tag_controller.changed.emit()
                    self.window.tag_controller.busy = False
                libcache.dump(self.candidate('4'), self.data / 'libcache.json')
                expected = self.retained_files()
                self.encoder.release.set(); self.wait(self.settled)
                self.assertEqual(self.retained_files(), expected)
                self.assertEqual(len(self.encoder.calls), 1)
                self.assertEqual(self.presentation.error, '')
                self.assert_history()

    def test_restore_after_prepared_pair_commit_prevents_late_gui_ack(self):
        w = self.window
        w.lib = self.candidate()
        selected = self.selected_backup()
        committed = Event()
        release = Event()
        self.addCleanup(release.set)
        commit = w._state_repository.commit_patch

        def hold_after_durability(*args, **kwargs):
            result = commit(*args, **kwargs)
            committed.set()
            if not release.wait(5):
                raise AssertionError('Durable prepared pair did not release its callback')
            return result

        with mock.patch.object(w._state_repository, 'commit_patch', side_effect=hold_after_durability):
            w._cache_library()
            self.wait(committed.is_set)
            self.assertTrue(w._state_publication)
            self.assertTrue(self.presentation.active)
            self.assertIn('3', libcache.load(self.data / 'libcache.json').tracks_by_id)
            # Engine-only fault ordering: ordinary GUI Restore refuses this
            # active publication. Its late durable result still needs fencing.
            backup.restore_backup(self.data, selected)
            restored = read_state(w._state_repository.path)
            w.settings = restored['settings']
            w.titles = restored['title_overrides']
            settings_owner = w.settings
            title_owner = w.titles
            w.lib = self.candidate('4')
            libcache.dump(w.lib, self.data / 'libcache.json')
            expected = self.retained_files()
            release.set()
            self.wait(self.settled)
        self.assertEqual(self.retained_files(), expected)
        self.assertIs(w.settings, settings_owner)
        self.assertIs(w.titles, title_owner)
        self.assertFalse(w._state_publication)
        self.assertFalse(w.tag_controller.state_commit_owned)
        self.assertEqual(self.presentation.error, '')
        self.assert_history()

    def test_new_request_survives_competing_old_prepared_callback(self):
        self.hold_preparation()
        w = self.window
        newer = self.candidate('4')
        w.lib = newer
        self.presentation.request(newer, w._display_inputs, w._row_cache, key=w._browser_cache_key)
        newest_request = self.presentation.requested
        self.encoder.release.set()
        self.wait(self.settled)
        self.assertEqual(len(self.encoder.calls), 2)
        self.assertIs(newest_request[0], newer)
        self.assertIs(w.lib, newer)
        self.assertEqual(set(libcache.load(self.data / 'libcache.json').tracks_by_id), {'2', '4'})
        self.assertEqual(self.presentation.error, '')
        self.assert_history()

    def test_restore_maintenance_joins_prepared_worker_before_final_save_and_restore(self):
        self.hold_preparation()
        w = self.window
        w._backup_worker = None
        w._device_coordinator = SimpleNamespace(active=None)
        w._settings_dirty_keys = set()
        w._start_pulse = mock.Mock(); w._stop_pulse = mock.Mock()
        for name in ('_settings_save_timer', '_dev_timer', '_warm_timer',
                     '_waveform_recheck_timer', '_volume_refresh_timer'):
            setattr(w, name, QTimer(w))
        w._end_state_maintenance = SettingsPageMixin._end_state_maintenance.__get__(w)
        selected = self.selected_backup()
        worker = next(iter(self.presentation.tasks._workers))
        with mock.patch.object(worker, 'wait', wraps=worker.wait) as joined:
            QTimer.singleShot(0, self.encoder.release.set)
            self.assertTrue(SettingsPageMixin._begin_state_maintenance(w, restoring=True))
            self.assertGreaterEqual(joined.call_count, 1)
        self.assertEqual(self.presentation.tasks.pending, 0)
        self.assertEqual(w._oneshots, [])
        self.assertTrue(w._state_maintenance)
        self.assertTrue(w._state_publication)
        self.assertIsNone(self.presentation.requested)
        backup.restore_backup(self.data, selected)
        restored = self.retained_files()
        w._end_state_maintenance()
        self.app.processEvents(); self.app.processEvents()
        self.assertEqual(self.retained_files(), restored)
        self.assertEqual(read_state(w._data_file)['title_overrides']['local'], 'Restored musical edit')
        self.assert_history()

    def test_deferred_refresh_keeps_compatible_revision_but_rejects_replaced_owners(self):
        w = self.window
        w._on_refresh_done = mock.Mock()
        incoming = self.candidate('4')
        self.presentation.defer_refresh(incoming, {'selection_path': SOURCE})
        w._state_repository.save({'title_overrides': {'local': 'Newer preference-compatible edit'}})
        self.presentation._deliver_refresh()
        w._on_refresh_done.assert_called_once_with(incoming, selection_path=SOURCE)
        for change in ('restore', 'repository', 'source'):
            with self.subTest(owner=change):
                w._on_refresh_done.reset_mock()
                current = StateRepository(self.data / 'library.json')
                current.load(); w._state_repository = current; w.lib = self.base
                self.presentation.defer_refresh(incoming, {'selection_path': SOURCE})
                if change == 'restore':
                    backup.restore_backup(self.data, self.selected_backup())
                elif change == 'repository':
                    replacement = StateRepository(current.path)
                    replacement.load(); w._state_repository = replacement
                else:
                    w.lib = replace(self.base, source=RETIRED + '/B/master.db', source_library_id='456')
                expected = self.retained_files()
                self.presentation._deliver_refresh()
                w._on_refresh_done.assert_not_called()
                self.assertEqual(self.retained_files(), expected)
                self.assert_history()


if __name__ == '__main__':
    unittest.main()

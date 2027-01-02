"""Default desktop writers on isolated encrypted synthetic user libraries.

The explicit fixture schema pin qualifies test mechanics only. It is not a new
rekordbox-native acceptance witness. No user config, process or source is read.
"""
from contextlib import contextmanager
from dataclasses import asdict, replace
from copy import deepcopy
from hashlib import sha256
import errno
import time
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from PySide6.QtCore import QEventLoop, QStandardPaths, QTimer
from PySide6.QtWidgets import QApplication

from desktop.app import MainWindow
from desktop.metadata_controller import ACKS, KEY
from soundbox import alias_intents, metadata_cleanup_policy, metadata_protocol_catalog as catalog
from soundbox import rekordbox_metadata_field_store as fields
from soundbox.providers import Providers
from soundbox.rekordbox_installations import RekordboxInstallation
from soundbox.rekordbox_write import _connect
from soundbox.state_repository import StateRepository, read_state
from soundbox.worker_protocol import ProtocolError
from tests.support.native_fixture_reader import fixture_readers
from tests.test_metadata_batch import generated_source


class FixtureReaderIsolation(unittest.TestCase):
    def test_parent_refuses_discovery_and_both_readers_refuse_foreign_paths(self):
        from pyrekordbox import config
        from soundbox import rekordbox_db

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        local = root / "fixture"
        local.mkdir()
        outside = root / "other"
        outside.mkdir()
        alias = local / "alias"
        alias.symlink_to(outside, target_is_directory=True)
        # A broken fixture guard must fail here before any real discovery or read.
        self.enterContext(mock.patch.object(config, "update_config",
                                            side_effect=AssertionError("Discovery escaped fixture")))
        self.enterContext(mock.patch.object(rekordbox_db, "load_live",
                                            side_effect=AssertionError("Read escaped fixture")))
        with fixture_readers(local, local / "master.db") as create:
            with self.assertRaisesRegex(AssertionError, "Unexpected configuration discovery"):
                config.update_config()
            with self.assertRaisesRegex(ValueError, "Outside the generated library tree"):
                rekordbox_db.load_live()
            reader = create(local)
            try:
                for path in (outside / "master.db", alias / "master.db"):
                    with self.subTest(path=path):
                        with self.assertRaisesRegex(ValueError, "Outside the generated library tree"):
                            rekordbox_db.load_live(path)
                        with self.assertRaisesRegex(ProtocolError, "Outside the generated library tree"):
                            reader.read_preview(path)
            finally:
                reader.close()


class GeneratedMetadataWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def open_generated(self, count):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.schema = generated_source(self.root / 'sources', count)
        self.source = self.root / 'sources/master.db'
        self._populate(self.source)
        self.versions = ('6.8.8.0308',)
        installed = lambda: tuple(RekordboxInstallation(self.root / ('app-' + v), v) for v in self.versions)
        self.enterContext(mock.patch.object(catalog, 'SCHEMA_SHA256', self.schema))
        self.enterContext(mock.patch('soundbox.rekordbox_installations.installed_rekordbox', side_effect=installed))
        self.enterContext(mock.patch('soundbox.metadata_save_admission.installed_rekordbox', side_effect=installed))
        for name in ('soundbox.rekordbox_cue_store._closed', 'soundbox.metadata_save_admission._closed',
                     'desktop.metadata_controller.assert_rekordbox_closed',
                     'desktop.metadata_save_controller.assert_rekordbox_closed'):
            self.enterContext(mock.patch(name))
        self.enterContext(mock.patch.object(QStandardPaths, 'isTestModeEnabled', return_value=True))
        for name in ('_refresh_devices', '_maybe_fill_waveforms', '_resume_analysis_jobs',
                     '_arm_waveform_rechecks', '_schedule_stock_artwork', '_repair_import_locations'):
            self.enterContext(mock.patch.object(MainWindow, name))
        self.enterContext(mock.patch('desktop.player.NativeDeckBackend', side_effect=RuntimeError('Isolated metadata test')))
        self.enterContext(fixture_readers(self.root, self.source))
        self.windows = []
        self.addCleanup(self._close_windows)
        self.w = self.open_window(self.root / 'ユーザー α')
        self.select_source(self.w, self.source)

    @staticmethod
    def _populate(source):
        conn = _connect(source)
        try:
            def insert(table, **values):
                row = {cell[1]: (0 if 'INT' in cell[2].upper() else '')
                       for cell in conn.execute(f'PRAGMA table_info("{table}")')}
                row.update(created_at='2026-11-17 01:02:03.000 +00:00',
                           updated_at='2026-11-17 01:02:03.000 +00:00', rb_local_usn=40,
                           rb_data_status=0, rb_local_data_status=0, rb_local_deleted=0,
                           rb_local_synced=1, usn=None)
                row.update(values)
                conn.execute(f'INSERT INTO "{table}" (' + ','.join('"'+key+'"' for key in row) +
                             ') VALUES (' + ','.join('?' for _ in row) + ')', tuple(row.values()))
            for table, identity, name in (('djmdArtist','900','Shared Artist'),
                    ('djmdAlbum','800','Shared Album'), ('djmdGenre','500','Shared Genre'),
                    ('djmdLabel','600','Shared Label')):
                extra = dict(AlbumArtistID='900', Compilation=0, ImagePath=None, SearchStr=None) if table=='djmdAlbum' else {}
                insert(table, ID=identity, Name=name, UUID=f'00000000-0000-4000-8000-{int(identity):012d}', **extra)
            for identity, name in (('700','Am'),('701','Em')):
                insert('djmdKey', ID=identity, ScaleName=name, Seq=int(identity))
            for identity, name in (('7','Blue'),('8','Purple')):
                insert('djmdColor', ID=identity, Commnt=name, ColorCode=int(identity), SortKey=int(identity))
            conn.execute("UPDATE djmdContent SET ArtistID='900',AlbumID='800',GenreID='500',LabelID='600',"
                         "Analysed=105,ReleaseYear=2026,Commnt='Original',Rating=2,KeyID='700',ColorID='7',rb_local_synced=1")
        finally:
            conn.close()

    def open_window(self, root):
        root.mkdir(parents=True, exist_ok=True)
        repo = StateRepository(root / 'library.json')
        state = repo.load()
        state.setdefault('settings', {})['auto_artwork'] = False
        repo.save(state)
        w = MainWindow(providers=Providers('public'), isolated_dir=root,
                       repository=repo, initial_state=repo.load())
        self.windows.append(w)
        return w

    def _close_windows(self):
        for w in reversed(self.windows):
            w.shutdown()
            w.deleteLater()
        self.app.processEvents()

    def select_source(self, w, source):
        library = w.native_reader.read_preview(source)
        w.settings = metadata_cleanup_policy.with_choice(w.settings, library, 'original')
        self.assertTrue(w._on_refresh_done(library, selection_path=str(source)))
        self.wait(lambda: w.tag_controller.observed_native_version is not None and
                  not getattr(w._state_committer, 'pending', False) and not w.tag_controller.owned, w)

    def wait(self, predicate, w=None, seconds=20):
        w = w or self.w
        loop = QEventLoop()
        poll = QTimer(); poll.setInterval(10)
        errors = []
        def tick():
            try:
                if predicate(): loop.quit()
            except Exception as exc:
                errors.append(exc)
                loop.quit()
        poll.timeout.connect(tick)
        timeout = QTimer(); timeout.setSingleShot(True); timeout.timeout.connect(loop.quit)
        poll.start(); timeout.start(int(seconds * 1000))
        if not predicate(): loop.exec()
        poll.stop(); timeout.stop()
        if errors: raise errors[0]
        self.assertTrue(predicate(), repr(w.settings.get(KEY)) + ' / ' + w.tag_controller.metadata_update_status)

    def idle(self, w=None):
        w = w or self.w
        return (not w.metadata_controller.admission_pending and not w.metadata_controller.pending and not w.settings.get(ACKS) and
                not w.tag_controller.owned and not getattr(w._state_committer, 'pending', False) and
                not w.metadata_controller.tasks.pending and not w._metadata_registry_tasks.pending)


class InitialArtistOrigins(GeneratedMetadataWindow):
    def setUp(self):
        self.open_generated(1)

    def refresh(self):
        fresh = self.w.native_reader.read_preview(self.source)
        self.assertTrue(self.w._on_refresh_done(fresh, metadata_changed_ids=('1',)))

    def _close_windows(self):
        super()._close_windows()
        for window in self.windows:
            self.assertTrue(getattr(window, "_shutdown_complete", False))

    @contextmanager
    def held_origins(self):
        w = self.w
        repo = w._state_repository
        controller = w.metadata_controller
        origin = alias_intents.ORIGINS
        gui = threading.get_ident()
        entered = threading.Event()
        release = threading.Event()
        writes = []
        save = repo.save
        commit = repo.commit_patch

        def observe(changes, **kwargs):
            if changes.get('settings', {}).get(origin):
                writes.append(('save', threading.get_ident()))
                entered.set()
            return save(changes, **kwargs)

        def hold(patch, *args, **kwargs):
            if ('settings', origin) in patch.edits()[0]:
                writes.append(('patch', threading.get_ident()))
                entered.set()
                if threading.get_ident() != gui and not release.wait(5):
                    raise RuntimeError('Origin commit was not released')
            return commit(patch, *args, **kwargs)

        with mock.patch.object(repo, 'save', observe), mock.patch.object(repo, 'commit_patch', hold):
            try:
                self.refresh()
                self.wait(entered.is_set)
                self.assertNotEqual(writes[0][1], gui, 'First artist origin saved on GUI thread')
                self.assertEqual(writes[0][0], 'patch')
                self.assertTrue(controller.planning_pending)
                self.assertTrue(controller._state_commit_pending)
                self.assertTrue(w.tag_controller.state_commit_owned)
                self.assertTrue(w._state_publication)
                self.assertFalse(w.settings.get(origin))
                yield
            finally:
                release.set()
            self.wait(self.idle)
        self.assertEqual(len(writes), 1)

    def test_first_origin_only_commit_keeps_qt_available_and_preserves_preferences(self):
        w = self.w
        repo = w._state_repository
        controller = w.metadata_controller
        origin = alias_intents.ORIGINS
        self.assertFalse(w.settings.get(origin))
        self.assertFalse(read_state(repo.path)['settings'].get(origin))
        self.assertEqual(set(w.lib.tracks_by_id), {'1'})
        self.assertTrue(w.tag_controller.verified)
        self.assertNotEqual(w.settings.get('beat_jump_mode'), '16 BARS')
        with self.held_origins():
            turn = []
            QTimer.singleShot(0, w, lambda: turn.append(w._state_publication))
            self.wait(lambda: bool(turn), seconds=2)
            self.assertEqual(turn, [True])
            w._on_jump_mode_changed('16 BARS')
            self.assertTrue(w._flush_settings_preferences())
            self.assertTrue(w._defer_quit_for_saves())
            self.assertFalse(w._shutting_down)
        self.assertFalse(controller.planning_pending)
        saved = read_state(repo.path)['settings']
        self.assertEqual(saved[origin], w.settings[origin])
        self.assertEqual(len(saved[origin]), 1)
        row, = saved[origin].values()
        self.assertEqual(row['local_id'], '1')
        self.assertEqual(row['uuid'], w.lib.tracks_by_id['1'].source_uuid)
        self.assertEqual(saved['beat_jump_mode'], '16 BARS')
        self.assertEqual(w.settings['beat_jump_mode'], '16 BARS')
        for key in (alias_intents.NEXT, alias_intents.TARGETS, KEY, ACKS):
            self.assertFalse(saved.get(key), key)

    def test_refresh_waits_for_first_origins_then_reads_once(self):
        w = self.w
        self.assertEqual(w._rekordbox_database_path(), self.source)
        complete = w._on_refresh_done
        observed = []

        def record(library, **options):
            result = complete(library, **options)
            observed.append((Path(library.source), result))
            return result

        with mock.patch.object(w, '_on_refresh_done', record):
            with self.held_origins():
                self.assertEqual(len(observed), 1)
                w._refresh_rekordbox()
                w._refresh_rekordbox()
                self.assertTrue(w._refresh_pending)
                self.assertIsNone(w._refresh_worker)
            self.wait(lambda: len(observed) >= 2 and w._refresh_worker is None and self.idle())
        self.assertEqual(observed, [(self.source, True)] * 2)
        self.assertFalse(w._refresh_pending)
        self.assertFalse(w.metadata_controller.queue_error())
        self.assertEqual(w.settings[alias_intents.ORIGINS],
                         read_state(w._state_repository.path)['settings'][alias_intents.ORIGINS])

    def test_newer_dirty_epoch_is_derived_again_before_retirement(self):
        from soundbox import metadata_provenance
        controller = self.w.metadata_controller
        with mock.patch.object(metadata_provenance, 'derive', wraps=metadata_provenance.derive) as derive:
            with self.held_origins():
                previous = controller._derived_dirty['1']
                self.assertTrue(controller.publish_derived(
                    self.w.lib, changed_ids=['1'], context=controller._derived_context[1]))
                self.assertGreater(controller._derived_dirty['1'], previous)
            self.wait(lambda: self.idle() and not controller.planning_pending)
        self.assertEqual(derive.call_count, 2)
        self.assertFalse(controller.queue_error())

    def test_new_origin_owner_survives_late_durable_result_and_blocks_quit(self):
        w = self.w
        replacement = {}
        with self.held_origins():
            self.assertTrue(w._defer_quit_for_saves(auto_close=True))
            self.assertTrue(w._quit_saves.requested)
            w.settings[alias_intents.ORIGINS] = replacement
        self.wait(lambda: not w._quit_saves.requested)
        self.assertFalse(w._shutting_down)
        self.assertIs(w.settings[alias_intents.ORIGINS], replacement)
        self.assertFalse(replacement)
        self.assertEqual(len(read_state(w._state_repository.path)['settings'][alias_intents.ORIGINS]), 1)
        self.assertTrue(w.metadata_controller.queue_error())
        self.assertFalse(w.metadata_controller.can_defer_planning())
        self.assertIn('attention', w._pending_save_reason())

    def test_refused_then_full_storage_retries_without_a_synchronous_fallback(self):
        w = self.w
        repo = w._state_repository
        controller = w.metadata_controller
        original = w._commit_verified_metadata_state
        commit = repo.commit_patch
        attempts = []
        writes = []

        def refuse_once(library, *args, **kwargs):
            attempts.append(time.monotonic())
            if len(attempts) == 1:
                return False
            return original(library, *args, **kwargs)

        def full_once(patch, **kwargs):
            if ('settings', alias_intents.ORIGINS) in patch.edits()[0]:
                writes.append(time.monotonic())
                if len(writes) == 1:
                    raise OSError(errno.ENOSPC, 'generated storage full')
            return commit(patch, **kwargs)

        with mock.patch.object(w, '_commit_verified_metadata_state', refuse_once), mock.patch.object(repo, 'commit_patch', full_once):
            self.refresh()
            self.wait(lambda: writes and self.idle())
            self.assertTrue(controller.planning_pending)
            self.assertFalse(controller.queue_error())
            self.assertFalse(w.settings.get(alias_intents.ORIGINS))
            self.assertFalse(read_state(repo.path)['settings'].get(alias_intents.ORIGINS))
            self.wait(lambda: self.idle() and not controller.planning_pending)
        self.assertEqual(len(attempts), 3)
        self.assertEqual(len(writes), 2)
        self.assertGreaterEqual(writes[1] - writes[0], 2)
        self.assertEqual(len(read_state(repo.path)['settings'][alias_intents.ORIGINS]), 1)

    def test_transient_io_and_permission_failure_before_publication_retry(self):
        w = self.w
        repo = w._state_repository
        publish = repo.area.publish
        attempts = []

        def transient(changes):
            if 'library.json' in changes and alias_intents.ORIGINS in json.loads(changes['library.json']).get('records', {}):
                attempts.append(time.monotonic())
                if len(attempts) <= 2:
                    raise OSError((errno.EIO, errno.EPERM)[len(attempts)-1], 'generated before publication')
            return publish(changes)

        with mock.patch.object(repo.area, 'publish', transient):
            self.refresh()
            for count in (1, 2):
                self.wait(lambda: len(attempts) >= count and self.idle())
                self.assertFalse(w.metadata_controller.queue_error())
                self.assertFalse(w.settings.get(alias_intents.ORIGINS))
                self.assertFalse(read_state(repo.path)['settings'].get(alias_intents.ORIGINS))
            self.wait(lambda: self.idle() and not w.metadata_controller.planning_pending)
        self.assertEqual(len(attempts), 3)
        self.assertTrue(all(b-a >= 2 for a, b in zip(attempts, attempts[1:])))
        self.assertEqual(len(read_state(repo.path)['settings'][alias_intents.ORIGINS]), 1)

    def test_first_origins_pair_missing_graveyard_presentation_in_same_commit(self):
        from soundbox import graveyard, graveyard_legacy, libcache
        from test_graveyard_legacy import evidence, encoded

        w = self.w
        self.wait(lambda: self.idle() and not w._cache_tasks.pending)
        repo = w._state_repository
        plan, result, old = evidence()
        scope = dict(source='/source/master.db', kind='rekordbox-db', library_id='123')
        history = graveyard_legacy.adopt({'local': old}, scope, [1, 2], encoded(plan), encoded(result))
        w.settings[graveyard.DISPOSAL_KEY] = history
        self.assertTrue(w._save_unverified_state())
        self.assertNotIn(graveyard.PRESENTATION_KEY, read_state(repo.path)['settings'])
        commit = repo.commit_patch
        calls = []

        def observe(patch, **kwargs):
            edits = patch.edits()[0]
            if ('settings', alias_intents.ORIGINS) in edits:
                calls.append((edits.get(('settings', graveyard.PRESENTATION_KEY)), kwargs.get('library_cache')))
            return commit(patch, **kwargs)

        with mock.patch.object(repo, 'commit_patch', observe):
            self.assertTrue(w.metadata_controller.publish_derived(
                w.lib, changed_ids=['1'], context=(w.lib.artist_registry, w._metadata_unaliased_registry)))
            self.wait(lambda: self.idle() and not w.metadata_controller.planning_pending)
        (receipt, payload), = calls
        self.assertTrue(payload)
        self.assertTrue(receipt)
        self.assertEqual((repo.path.parent / 'libcache.json').read_bytes(), payload)
        settings = read_state(repo.path)['settings']
        self.assertEqual(settings[graveyard.DISPOSAL_KEY], history)
        self.assertEqual(settings[graveyard.PRESENTATION_KEY], receipt)
        self.assertEqual(w.settings[graveyard.PRESENTATION_KEY], receipt)
        self.assertEqual(len(settings[alias_intents.ORIGINS]), 1)
        self.assertTrue(graveyard.presentation_matches(libcache.decode(payload), settings, {'local'}, imported={}))

    def check_blocked_delivery(self, error, *, durable=False):
        w = self.w
        repo = w._state_repository
        controller = w.metadata_controller
        commit = repo.commit_patch
        attempts = []

        def fail(patch, **kwargs):
            if ('settings', alias_intents.ORIGINS) not in patch.edits()[0]:
                return commit(patch, **kwargs)
            attempts.append(patch)
            if durable:
                commit(patch, **kwargs)
            raise error

        with mock.patch.object(repo, 'commit_patch', fail):
            self.refresh()
            self.wait(lambda: attempts and self.idle())
            self.assertTrue(controller.queue_error())
            self.assertTrue(controller.planning_pending)
            self.assertFalse(controller.can_defer_planning())
            controller.pump()
            self.assertFalse(controller.tasks.pending)
        self.assertEqual(len(attempts), 1)
        origins = read_state(repo.path)['settings'].get(alias_intents.ORIGINS, {})
        self.assertEqual(len(origins), int(durable))
        self.assertFalse(w.settings.get(alias_intents.ORIGINS))

    def test_recovery_required_remains_blocked_even_with_a_storage_errno(self):
        from soundbox.state_io import StateRecoveryRequired
        self.check_blocked_delivery(StateRecoveryRequired(errno.ENOSPC, 'generated uncertain rollback'))

    def test_invalid_storage_request_does_not_retry(self):
        self.check_blocked_delivery(OSError(errno.EINVAL, 'generated invalid request'))

    def test_changed_revision_does_not_retry_even_with_a_storage_errno(self):
        from soundbox.state_io import StateChangedError
        self.check_blocked_delivery(StateChangedError(errno.EIO, 'generated changed owner'))

    def test_durable_write_followed_by_storage_error_never_retries(self):
        self.check_blocked_delivery(OSError(errno.ENOSPC, 'generated delivery failure after commit'), durable=True)


class DefaultMetadataEditing(GeneratedMetadataWindow):
    def setUp(self):
        self.open_generated(2)

    def enqueue_durable(self, identity, changes, *, w=None):
        """Join actual local admission before inspecting/faulting source phases."""
        w = w or self.w
        controller = w.metadata_controller
        blocked = controller.timer.blockSignals(True)
        try:
            accepted = controller.enqueue(identity, changes)
            controller.timer.stop()
            if accepted and controller.admission_pending:
                self.wait(lambda: not controller.admission_pending or bool(controller.admission_error), w)
            self.assertFalse(controller.admission_error)
            return bool(accepted)
        finally:
            controller.timer.stop()
            controller.timer.blockSignals(blocked)
            controller.schedule()

    @staticmethod
    def rows(source):
        conn = _connect(source)
        try:
            result = {}
            for table in ('djmdContent','djmdArtist','djmdAlbum','djmdGenre','djmdLabel','djmdKey','djmdColor'):
                cursor = conn.execute(f'SELECT * FROM "{table}" ORDER BY ID')
                names = [column[0] for column in cursor.description]
                result[table] = [dict(zip(names, row, strict=True)) for row in cursor]
            return result
        finally: conn.close()

    def test_default_year_creates_only_actual_source_grant_and_retires_canonical_ack(self):
        from tests.support.native_retention import validated_field_markers
        from soundbox.native_ack import pending_acks
        markers = validated_field_markers(self)
        w = self.w
        before = self.rows(self.source)
        self.assertFalse(list((self.root / 'ユーザー α').rglob('*authority*')))
        self.assertIsNone(w.metadata_controller.factory)
        self.assertIsNone(w.metadata_controller.loader)
        self.assertTrue(self.enqueue_durable('1', {'year': '2027'}))
        operation = w.metadata_controller.pending[0]['request']['fields'][0]['operation_id']
        self.wait(self.idle)
        self.assertEqual(self.rows(self.source)['djmdContent'][0]['ReleaseYear'], 2027)
        self.assertEqual(self.rows(self.source)['djmdContent'][1], before['djmdContent'][1])
        for table in before.keys()-{'djmdContent'}:
            self.assertEqual(self.rows(self.source)[table], before[table])
        saved = read_state(w._state_repository.path)
        self.assertFalse(saved['settings'].get(KEY))
        self.assertFalse(saved['settings'].get(ACKS))
        self.assertEqual(w.lib.tracks_by_id['1'].source_metadata_raw['ReleaseYear'], 2027)
        from soundbox import rekordbox_ordinary_scalar as scalar
        granted = fields.load_profile_authorities(w.tag_controller.data_root, self.source, '123')
        self.assertEqual(set(granted),{('year',scalar.PROFILE)})
        authority = granted['year',scalar.PROFILE]
        self.assertEqual((authority.database,authority.library_id,authority.schema_sha256,authority.application_version),
                         (str(self.source),'123',self.schema,'6.8.8.0308'))
        from soundbox.rekordbox_analysis_store import shared_root
        recovery = shared_root(w.tag_controller.data_root,self.source,'123')
        marker = markers[operation]
        self.wait(lambda: not pending_acks(w._state_repository) and self.idle())
        self.assertFalse((recovery / 'edit-results' / operation).exists())
        self.assertFalse(list(recovery.rglob('baseline.db')))
        self.assertEqual(marker['format'],fields.ACK_FORMAT_V3)
        self.assertEqual((marker['operation_id'],marker['field'],marker['value']),(operation,'year',2027))
        self.assertNotIn('before',marker)
        self.assertFalse((recovery/'transaction.json').exists())
        self.assertEqual(self.source.with_name('masterPlaylists6.xml').read_bytes(), b'<opaque preserved="yes"/>')

    def test_all_ten_normal_fields_mixed_save_readback_clear_and_restart(self):
        from soundbox import rekordbox_ordinary_related as related
        from soundbox import rekordbox_ordinary_scalar as scalar
        from soundbox import rekordbox_ordinary_text as text
        w = self.w
        original = self.rows(self.source)
        changes = dict(title='夜の Track', artist='新しい Artist', album='深い Album',
                       genre='Dub Techno', year='2027', comments='Unicode 日本語\nsecond line',
                       rating='5', label='Low Freq', color='8', key='701')
        with mock.patch.object(w, '_flash_status', wraps=w._flash_status) as status:
            accepted = self.enqueue_durable('1', changes)
        self.assertTrue(accepted,repr(status.call_args_list))
        staged = w.metadata_controller.pending[0]['request']['fields']
        self.assertEqual({row['field']: row['profile'] for row in staged}, {
            **{name:text.PROFILE for name in ('title','artist')},
            **{name: related.PROFILE for name in related.FIELDS},
            **{name: scalar.PROFILE for name in scalar.FIELDS}})
        self.wait(self.idle)
        rows = self.rows(self.source)
        target = rows['djmdContent'][0]
        self.assertEqual((target['Title'], target['ReleaseYear'], target['Commnt'], target['Rating'],
                          target['KeyID'], target['ColorID']),
                         ('夜の Track',2027,'Unicode 日本語\nsecond line',5,'701','8'))
        changed_columns = {'Title','ArtistID','AlbumID','GenreID','LabelID','ReleaseYear','Commnt',
                           'Rating','KeyID','ColorID','TrackInfoUpdated','rb_local_usn','updated_at'}
        self.assertEqual({key:value for key,value in target.items() if key not in changed_columns},
                         {key:value for key,value in original['djmdContent'][0].items() if key not in changed_columns})
        self.assertEqual(rows['djmdContent'][1], original['djmdContent'][1])
        for table in ('djmdArtist','djmdGenre','djmdLabel'):
            prior = original[table][0]
            self.assertIn(prior, rows[table])
        prior_album = original['djmdAlbum'][0]
        observed_album = next(row for row in rows['djmdAlbum'] if row['ID']==prior_album['ID'])
        self.assertEqual({key:value for key,value in observed_album.items() if key not in ('rb_local_usn','updated_at')},
                         {key:value for key,value in prior_album.items() if key not in ('rb_local_usn','updated_at')})
        self.assertEqual(observed_album['rb_local_usn'],45)
        track = w.lib.tracks_by_id['1']
        self.assertEqual((track.name,track.artist,track.info['album'],track.genre,track.info['label']),
                         ('夜の Track','新しい Artist','深い Album','Dub Techno','Low Freq'))
        self.assertTrue(self.enqueue_durable('1', dict(color='0',key='0',comments='',year='0',rating='0')))
        self.wait(self.idle)
        target = self.rows(self.source)['djmdContent'][0]
        self.assertEqual((target['ColorID'],target['KeyID'],target['Commnt'],target['ReleaseYear'],target['Rating']),
                         ('0','0','',0,0))
        root = w.tag_controller.data_root
        permissions = {path: path.read_bytes() for path in root.rglob('*.json') if 'permission' in str(path) or 'authority' in path.name}
        reader_pid = w.native_reader.worker.process.pid
        w.shutdown(); self.windows.remove(w); w.deleteLater(); self.app.processEvents()
        self.w = self.open_window(root)
        self.select_source(self.w, self.source)
        self.assertNotEqual(self.w.native_reader.worker.process.pid,reader_pid)
        self.assertEqual(self.w.lib.tracks_by_id['1'].name,'夜の Track')
        self.assertFalse(self.w.metadata_controller.pending)
        self.assertFalse(self.w.settings.get(ACKS))
        self.assertEqual({path:path.read_bytes() for path in permissions}, permissions)
        self.assertEqual(self.w.lib.tracks_by_id['1'].source_metadata_raw['KeyID'],'0')

    def test_new_artist_and_year_uses_default_established_text_and_preserves_shared_artist(self):
        original = self.rows(self.source)
        self.assertTrue(self.enqueue_durable('1',dict(artist='Étoile 新',year='1999')))
        self.wait(self.idle)
        rows = self.rows(self.source)
        self.assertIn(original['djmdArtist'][0], rows['djmdArtist'])
        self.assertEqual(rows['djmdContent'][1],original['djmdContent'][1])
        self.assertEqual((self.w.lib.tracks_by_id['1'].artist,
                          self.w.lib.tracks_by_id['1'].source_metadata_raw['ReleaseYear']),('Étoile 新',1999))

    def test_unsupported_native_observation_refuses_before_durable_intent_or_source_change(self):
        before = self.source.read_bytes()
        for versions in (('7.0.0',), (), ('6.8',), ('6.8.8','7.0.0')):
            with self.subTest(versions=versions):
                self.versions = versions
                tags = self.w.tag_controller
                tags.configure(self.w.lib, False)
                tags.configure(self.w.lib, True)
                self.wait(lambda: tags.observed_native_version is not None)
                state = read_state(self.w._state_repository.path)
                for changes in (dict(year='2030'),dict(title='Unavailable title'),
                                dict(artist='Unavailable Artist',year='2030')):
                    self.assertFalse(self.w.metadata_controller.enqueue('1',changes))
                self.assertEqual(read_state(self.w._state_repository.path), state)
                self.assertEqual(self.source.read_bytes(), before)
                self.assertFalse(list(tags.data_root.rglob('*authority*')))

    def test_two_unicode_user_roots_and_source_roundtrip_never_borrow_or_change_foreign_source(self):
        first = self.source
        second = self.root / '第二 source/master.db'
        second.parent.mkdir()
        second.write_bytes(first.read_bytes())
        second.with_name('masterPlaylists6.xml').write_bytes(b'<opaque preserved="yes"/>')
        initial = first.read_bytes()
        self.assertTrue(self.enqueue_durable('1',dict(year='2001')))
        self.wait(self.idle)
        first_after = first.read_bytes()
        self.assertEqual(second.read_bytes(),initial)
        self.select_source(self.w,second)
        self.assertFalse(fields.load_profile_authorities(self.w.tag_controller.data_root, second, '123'))
        self.assertTrue(self.enqueue_durable('1',dict(year='2002')))
        self.wait(self.idle)
        second_after = second.read_bytes()
        self.assertEqual(first.read_bytes(),first_after)
        self.select_source(self.w,first)
        self.assertEqual(self.w.lib.tracks_by_id['1'].source_metadata_raw['ReleaseYear'],2001)
        self.assertTrue(self.enqueue_durable('1',dict(year='2003')))
        self.wait(self.idle)
        self.assertEqual(second.read_bytes(),second_after)
        other = self.open_window(self.root / 'utilisateur β')
        self.select_source(other, second)
        self.assertFalse(fields.load_profile_authorities(other.tag_controller.data_root,second,'123'))
        self.assertTrue(self.enqueue_durable('1',dict(year='2004'),w=other))
        self.wait(lambda:self.idle(other), other)
        self.assertEqual(self.rows(first)['djmdContent'][0]['ReleaseYear'],2003)
        self.assertEqual(self.rows(second)['djmdContent'][0]['ReleaseYear'],2004)

    def test_schema_departure_after_enqueue_preserves_pending_intent_without_permission_or_sql(self):
        self.assertTrue(self.enqueue_durable('1',dict(year='2031')))
        self.w.metadata_controller.timer.stop()
        conn = _connect(self.source)
        try: conn.execute('CREATE TABLE unexpected_schema(value TEXT)')
        finally: conn.close()
        before = self.source.read_bytes()
        self.w.metadata_controller.schedule()
        self.wait(lambda: bool(self.w.metadata_controller.pending[0]['error']) and not self.w.tag_controller.owned)
        self.assertIn('schema',self.w.metadata_controller.pending[0]['error'])
        self.assertEqual(self.source.read_bytes(), before)
        pending = read_state(self.w._state_repository.path)['settings'][KEY]
        self.assertEqual(pending[0]['request']['fields'][0]['value'],2031)
        self.assertIsNone(pending[0]['request']['fields'][0]['request'])
        self.assertFalse(list(self.w.tag_controller.data_root.rglob('*authority*')))

    def test_actual_database_identity_departure_preserves_durable_pending_intent(self):
        self.assertTrue(self.enqueue_durable('1',dict(year='2031')))
        self.w.metadata_controller.timer.stop()
        conn = _connect(self.source)
        try: conn.execute("UPDATE djmdProperty SET DBID='other-library'")
        finally: conn.close()
        before = self.source.read_bytes()
        self.w.metadata_controller.schedule()
        self.wait(lambda: bool(self.w.metadata_controller.pending[0]['error']) and not self.w.tag_controller.owned)
        self.assertIn('identity',self.w.metadata_controller.pending[0]['error'])
        self.assertEqual(self.source.read_bytes(),before)
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][KEY][0]['request']['cursor'],0)
        self.assertFalse(list(self.w.tag_controller.data_root.rglob('*authority*')))

    def test_canonical_intent_departure_at_permission_publication_refuses_all_grants_and_sql(self):
        from soundbox import metadata_permission_repository as permissions
        original = permissions.publish_permission_slots
        entered = []
        def departed(*args, **kwargs):
            entered.append(True)
            foreign = StateRepository(self.w._state_repository.path)
            value = foreign.load()
            value['settings'][KEY][0]['request']['fields'][0]['value'] = 2044
            foreign.save(value)
            return original(*args, **kwargs)
        before = self.source.read_bytes()
        with mock.patch.object(permissions, 'publish_permission_slots', side_effect=departed):
            self.assertTrue(self.enqueue_durable('1',dict(year='2031')))
            self.wait(lambda: (bool(self.w.metadata_controller._state_commit_error) or
                      bool(self.w.metadata_controller.pending[0]['error'])) and not self.w.tag_controller.owned)
        self.assertTrue(entered)
        self.assertEqual(self.source.read_bytes(),before)
        self.assertFalse(list(self.w.tag_controller.data_root.rglob('*authority*')))
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][KEY][0]['request']['fields'][0]['value'],2044)

    def test_combined_modern_artist_album_transition_preserves_shared_predecessors(self):
        original = self.rows(self.source)
        self.assertTrue(self.enqueue_durable('1',dict(artist='Artist change',album='Album change')))
        self.assertEqual([row['field'] for row in self.w.metadata_controller.pending[0]['request']['fields']],
                         ['artist','album'])
        self.wait(self.idle)
        self.assertEqual((self.w.lib.tracks_by_id['1'].artist,self.w.lib.tracks_by_id['1'].info['album']),
                         ('Artist change','Album change'))
        rows = self.rows(self.source)
        self.assertIn(original['djmdArtist'][0],rows['djmdArtist'])
        prior_album = original['djmdAlbum'][0]
        observed_album = next(row for row in rows['djmdAlbum'] if row['ID']==prior_album['ID'])
        # The established Artist setter advances the captured Album clock.
        clocks = {'rb_local_usn','updated_at'}
        self.assertEqual({key:value for key,value in observed_album.items() if key not in clocks},
                         {key:value for key,value in prior_album.items() if key not in clocks})
        self.assertEqual(observed_album['rb_local_usn'],43)
        self.assertGreater(observed_album['updated_at'],prior_album['updated_at'])
        self.assertEqual(rows['djmdContent'][1],original['djmdContent'][1])

    def test_existing_personal_legacy_authority_keeps_default_pure_text_protocol(self):
        from soundbox import rekordbox_metadata_store as legacy
        authority = legacy.MetadataAuthority(str(self.source),'123',self.schema,True,legacy.ALBUM_PROFILE)
        path = self.w.tag_controller.data_root / 'rekordbox-metadata-authority.json'
        original = (json.dumps(asdict(authority))+'\n').encode()
        path.write_bytes(original)
        self.w.tag_controller.configure(self.w.lib,True)
        self.assertIsNone(self.w.tag_controller._native_permission_candidate)
        controller = self.w.metadata_controller
        blocked = controller.timer.blockSignals(True)
        try:
            with mock.patch.object(legacy,'load_authority',
                    side_effect=AssertionError('No permission IO during the prepared gesture')):
                self.assertTrue(controller.enqueue('1',dict(title='Legacy personal title')))
            self.wait(lambda:not controller.admission_pending or bool(controller.admission_error))
            self.assertFalse(controller.admission_error)
            self.assertNotEqual(controller.pending[0]['field'],'save')
        finally:
            controller.timer.stop();controller.timer.blockSignals(blocked)
        load = legacy.load_authority
        readers = []
        main_thread = threading.get_ident()
        def fresh(*args,**kwargs):
            readers.append(threading.get_ident())
            return load(*args,**kwargs)
        with mock.patch.object(legacy,'load_authority',side_effect=fresh):
            controller.schedule()
            self.wait(self.idle)
        self.assertTrue(any(reader != main_thread for reader in readers), 'Source worker must reload actual legacy authority')
        self.assertEqual(self.w.lib.tracks_by_id['1'].name,'Legacy personal title')
        self.assertEqual(path.read_bytes(),original)
        self.assertEqual(fields.load_profile_authorities(self.w.tag_controller.data_root,self.source,'123'),{})

    def test_cached_legacy_authority_cannot_be_borrowed_by_foreign_scope_without_source_refresh(self):
        from soundbox import rekordbox_metadata_store as legacy
        authority = legacy.MetadataAuthority(str(self.source),'123',self.schema,True,legacy.ALBUM_PROFILE)
        path = self.w.tag_controller.data_root/'rekordbox-metadata-authority.json'
        path.write_text(json.dumps(asdict(authority)))
        tags = self.w.tag_controller
        tags.configure(self.w.lib,True)
        self.assertIsNotNone(tags._legacy_metadata_authority)
        library = self.w.lib
        cached = tags._legacy_metadata_authority
        before = read_state(self.w._state_repository.path)
        source_bytes = self.source.read_bytes()
        variants = (
            (library,replace(cached,database=str(self.root/'foreign.db'))),
            (library,replace(cached,library_id='foreign-library')),
            (replace(library,source=str(self.root/'foreign.db')),cached),
            (replace(library,source_library_id='foreign-library'),cached),
            (library,replace(cached,accepted=False)),
        )
        try:
            for current, grant in variants:
                with self.subTest(source=str(current.source),library_id=current.source_library_id,grant=grant):
                    self.w.lib=current;tags._legacy_metadata_authority=grant
                    with mock.patch.object(legacy,'load_authority',side_effect=AssertionError('No gesture permission IO')), \
                            mock.patch.object(self.w.metadata_controller,'_store',side_effect=AssertionError('No source IO')):
                        self.assertFalse(self.w.metadata_controller.enqueue('1',dict(title='Foreign cached edit')))
                    self.assertFalse(self.w.metadata_controller.admission_pending)
                    self.assertFalse(self.w.metadata_controller.pending)
                    self.assertEqual(read_state(self.w._state_repository.path),before)
                    self.assertEqual(self.source.read_bytes(),source_bytes)
        finally:
            self.w.lib=library;tags._legacy_metadata_authority=cached

    def test_legacy_grant_revoked_after_ram_admission_is_reloaded_before_sql_and_retries_same_operation(self):
        from soundbox import rekordbox_metadata_store as legacy
        authority = legacy.MetadataAuthority(str(self.source),'123',self.schema,True,legacy.ALBUM_PROFILE)
        path = self.w.tag_controller.data_root/'rekordbox-metadata-authority.json'
        original = (json.dumps(asdict(authority))+'\n').encode()
        path.write_bytes(original)
        self.w.tag_controller.configure(self.w.lib,True)
        controller = self.w.metadata_controller
        source_before = self.source.read_bytes()
        with mock.patch.object(controller,'schedule'):
            self.assertTrue(self.enqueue_durable('1',dict(title='Legacy delayed title')))
            queued = deepcopy(controller.pending[0])
        load = legacy.load_authority
        main_thread = threading.get_ident()
        revoked = []
        def revoke_before_worker_load(*args,**kwargs):
            if threading.get_ident()!=main_thread and not revoked:
                path.write_text(json.dumps(asdict(replace(authority,accepted=False))))
                revoked.append(True)
            return load(*args,**kwargs)
        with mock.patch.object(legacy,'load_authority',side_effect=revoke_before_worker_load):
            controller.schedule()
            self.wait(lambda:bool(controller.pending[0]['error']) and not self.w.tag_controller.owned
                and not getattr(self.w._state_committer,'pending',False))
        self.assertTrue(revoked,'The source worker must freshly reload authority')
        self.assertEqual(self.source.read_bytes(),source_before)
        self.assertEqual({**controller.pending[0],'error':''},queued)
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][KEY],controller.pending)
        path.write_bytes(original)
        self.w.tag_controller.configure(self.w.lib,True)
        apply = legacy.SourceMetadataStore.apply
        applied = []
        def checked(store,request):
            applied.append(deepcopy(request))
            return apply(store,request)
        with mock.patch.object(legacy.SourceMetadataStore,'apply',checked):
            self.assertTrue(controller.retry())
            self.wait(self.idle)
        self.assertEqual(len(applied),1)
        self.assertEqual(applied[0]['operation_id'],queued['id'])
        self.assertEqual(self.w.lib.tracks_by_id['1'].name,'Legacy delayed title')
        self.assertEqual(path.read_bytes(),original)

    def test_revoked_and_incomplete_source_slots_never_reenable_on_default_save(self):
        from soundbox import metadata_permission_repository as permissions
        from soundbox import rekordbox_ordinary_scalar as scalar
        self.assertTrue(self.enqueue_durable('1',dict(year='2027')))
        self.wait(self.idle)
        root = self.w.tag_controller.data_root
        slot = permissions.capture_permission_slot(root,self.source,'123','year',scalar.PROFILE)
        self.assertTrue(slot.scoped_precedence)
        path = slot.active_file.path
        value = json.loads(path.read_bytes()); value['accepted'] = False
        path.write_text(json.dumps(value))
        self.w.tag_controller.configure(self.w.lib,True)
        before = self.source.read_bytes()
        revoked = path.read_bytes()
        self.assertFalse(self.w.metadata_controller.enqueue('1',dict(year='2028')))
        self.assertEqual(path.read_bytes(),revoked)
        path.unlink()  # Simulate an incomplete existing namespace, never absence.
        self.w.tag_controller.configure(self.w.lib,True)
        self.assertFalse(self.w.metadata_controller.enqueue('1',dict(year='2029')))
        self.assertFalse(path.exists())
        self.assertEqual(self.source.read_bytes(),before)
        self.assertFalse(self.w.metadata_controller.pending)

    def test_recovery_observation_rejects_wrong_retired_and_fabricated_source_owner(self):
        from soundbox.native_recovery_scope import pending_read_scopes
        from soundbox.native_source_ownership import source_writer_ownership
        from soundbox.rekordbox_write import WriteProofError
        root = self.w.tag_controller.data_root
        with source_writer_ownership(self.source) as owner:
            self.assertEqual(pending_read_scopes(self.source,root,source_owner=owner),())
            with self.assertRaises(WriteProofError):
                pending_read_scopes(self.root/'other/master.db',root,source_owner=owner)
        with self.assertRaises(WriteProofError):
            pending_read_scopes(self.source,root,source_owner=owner)
        with self.assertRaises(WriteProofError):
            pending_read_scopes(self.source,root,source_owner=mock.Mock(verify=lambda:None,database=self.source))

    def test_source_departure_during_permission_publication_refuses_grant_and_sql(self):
        from soundbox import metadata_permission_repository as permissions
        entered = threading.Event(); release = threading.Event()
        self.addCleanup(release.set)
        original = permissions.publish_permission_slots
        def held(*args, **kwargs):
            entered.set()
            if not release.wait(10): raise RuntimeError('Fixture source departure release timeout')
            return original(*args, **kwargs)
        before = self.source.read_bytes()
        with mock.patch.object(permissions,'publish_permission_slots',side_effect=held):
            self.assertTrue(self.enqueue_durable('1',dict(year='2031')))
            self.wait(entered.is_set)
            self.w.tag_controller.verified = False
            release.set()
            self.wait(lambda: not self.w.tag_controller.owned and not self.w.metadata_controller.tasks.pending)
        self.assertIn('Refresh',self.w.tag_controller.metadata_update_status)
        self.assertEqual(self.source.read_bytes(),before)
        self.assertFalse(list(self.w.tag_controller.data_root.rglob('*authority*')))
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][KEY][0]['request']['cursor'],0)

    def test_default_save_cursor_commits_prefix_and_refuses_later_sql_after_native_drift(self):
        controller = self.w.metadata_controller
        with mock.patch.object(controller,'schedule'):
            self.assertTrue(self.enqueue_durable('1',dict(title='Durable prefix',year='2028')))
            controller.timer.stop(); controller.pump()
            self.wait(lambda: bool(controller.pending[0]['request']['fields'][0]['request']) and
                      not self.w.tag_controller.owned and not getattr(self.w._state_committer,'pending',False))
            controller.pump()
            self.wait(lambda: controller.pending[0]['request']['cursor']==1 and
                      not self.w.tag_controller.owned and not self.w._state_committer.pending)
            self.assertEqual(read_state(self.w._state_repository.path)['settings'][KEY][0]['request']['cursor'],1)
            conn = _connect(self.source)
            try: conn.execute("UPDATE djmdContent SET Title='Foreign prefix' WHERE ID='1'")
            finally: conn.close()
            controller.pump()
            self.wait(lambda: not self.w.settings.get(ACKS) and not self.w.tag_controller.owned and
                      not self.w._state_committer.pending)
            controller.pump()
            self.wait(lambda: bool(controller.pending[0]['error']) and not self.w.tag_controller.owned)
        self.assertEqual(self.rows(self.source)['djmdContent'][0]['ReleaseYear'],2026)
        self.assertEqual(self.rows(self.source)['djmdContent'][0]['Title'],'Foreign prefix')
        self.assertEqual(controller.pending[0]['request']['cursor'],1)

    def test_default_older_ack_preserves_newer_overlay_token_and_independent_comment(self):
        from desktop.metadata_save_controller import TOKENS
        entered = threading.Event(); release = threading.Event()
        self.addCleanup(release.set)
        apply = fields.SourceMetadataFieldStore.apply
        def held(store, request, **kwargs):
            entered.set()
            if not release.wait(10): raise RuntimeError('Fixture overlay release timeout')
            return apply(store,request,**kwargs)
        self.w.settings['track_info'] = {'1':dict(year='2020',comments='Keep')}
        self.assertTrue(self.w._save_state())
        with mock.patch.object(fields.SourceMetadataFieldStore,'apply',held):
            self.assertTrue(self.enqueue_durable('1',dict(year='2028')))
            self.wait(entered.is_set)
            tokens = deepcopy(self.w.settings[TOKENS]); tokens['1']['year']='f'*32
            self.w.settings = {**self.w.settings,TOKENS:tokens,
                'track_info':{'1':dict(year='2020',comments='Newer independent comment')}}
            self.assertTrue(self.w._save_state())
            release.set(); self.wait(self.idle)
        self.assertEqual(self.w.settings['track_info'],{'1':dict(year='2020',comments='Newer independent comment')})
        self.assertEqual(self.w.settings[TOKENS]['1']['year'],'f'*32)
        saved=read_state(self.w._state_repository.path)
        self.assertEqual(saved['settings']['track_info'],self.w.settings['track_info'])
        self.assertEqual(self.rows(self.source)['djmdContent'][0]['ReleaseYear'],2028)

    def test_physical_source_replacement_at_permission_publication_refuses_grants_and_sql(self):
        from soundbox import metadata_permission_repository as permissions
        original = permissions.publish_permission_slots
        before = self.source.read_bytes()
        replaced = []
        def swapped(*args, **kwargs):
            replacement = self.source.with_name('replacement.db')
            replacement.write_bytes(before)
            replacement.replace(self.source)
            replaced.append(self.source.stat().st_ino)
            return original(*args, **kwargs)
        inode = self.source.stat().st_ino
        with mock.patch.object(permissions,'publish_permission_slots',side_effect=swapped):
            self.assertTrue(self.enqueue_durable('1',dict(year='2031')))
            self.wait(lambda: bool(self.w.metadata_controller.pending[0]['error']) and not self.w.tag_controller.owned)
        self.assertTrue(replaced)
        self.assertNotEqual(inode,self.source.stat().st_ino)
        self.assertEqual(sha256(self.source.read_bytes()).digest(),sha256(before).digest())
        self.assertFalse(list(self.w.tag_controller.data_root.rglob('*authority*')))
        self.assertEqual(read_state(self.w._state_repository.path)['settings'][KEY][0]['request']['cursor'],0)

    def test_null_album_new_artist_album_and_year_preserve_typed_gesture_and_complete_default_save(self):
        conn = _connect(self.source)
        try: conn.execute("UPDATE djmdContent SET AlbumID=NULL WHERE ID='1'")
        finally: conn.close()
        self.select_source(self.w,self.source)
        self.assertIsNone(self.w.lib.tracks_by_id['1'].source_metadata_raw['AlbumID'])
        before = self.rows(self.source)
        self.assertTrue(self.enqueue_durable('1',dict(artist='NULL album Artist',
                                                                  album='First Album',year='2029')))
        staged = self.w.metadata_controller.pending[0]['request']['fields']
        album = next(row for row in staged if row['field']=='album')
        self.assertIsNone(album['raw_expected'])
        self.assertIsNone(album['request'])
        self.wait(self.idle)
        track = self.w.lib.tracks_by_id['1']
        self.assertEqual((track.artist,track.info['album'],track.source_metadata_raw['ReleaseYear']),
                         ('NULL album Artist','First Album',2029))
        rows = self.rows(self.source)
        self.assertEqual(rows['djmdContent'][1],before['djmdContent'][1])
        self.assertIn(before['djmdArtist'][0],rows['djmdArtist'])
        self.assertIn(before['djmdAlbum'][0],rows['djmdAlbum'])
        self.assertFalse(read_state(self.w._state_repository.path)['settings'].get(KEY))
        self.assertFalse(read_state(self.w._state_repository.path)['settings'].get(ACKS))

    def test_existing_legacy_title_permission_refuses_unsupported_or_unknown_version_before_intent(self):
        from soundbox import rekordbox_metadata_store as legacy
        authority = legacy.MetadataAuthority(str(self.source),'123',self.schema,True,legacy.ALBUM_PROFILE)
        path = self.w.tag_controller.data_root/'rekordbox-metadata-authority.json'
        original = (json.dumps(asdict(authority))+'\n').encode()
        path.write_bytes(original)
        tags = self.w.tag_controller
        before = self.source.read_bytes()
        for versions in (('7.0.0',),(),('6.8.8','7.0.0')):
            with self.subTest(versions=versions):
                self.versions = versions
                tags.configure(self.w.lib,False); tags.configure(self.w.lib,True)
                self.wait(lambda: tags.observed_native_version is not None)
                self.assertEqual(tags.observed_native_version,'7.0.0' if len(versions)==1 else '')
                saved = read_state(self.w._state_repository.path)
                self.assertFalse(self.w.metadata_controller.enqueue('1',dict(title='Unavailable legacy title')))
                self.assertEqual(read_state(self.w._state_repository.path),saved)
                self.assertEqual(self.source.read_bytes(),before)
                self.assertEqual(path.read_bytes(),original)

    def test_null_album_noop_after_artist_normalization_keeps_original_intent_and_acknowledges(self):
        conn = _connect(self.source)
        try: conn.execute("UPDATE djmdContent SET AlbumID=NULL WHERE ID='1'")
        finally: conn.close()
        self.select_source(self.w,self.source)
        self.assertTrue(self.enqueue_durable('1',dict(artist='Artist with no Album',album='',year='2029')))
        staged = self.w.metadata_controller.pending[0]['request']['fields']
        album = next(row for row in staged if row['field']=='album')
        self.assertTrue(album['noop'])
        self.assertIsNone(album['raw_expected'])
        self.wait(self.idle)
        track = self.w.lib.tracks_by_id['1']
        self.assertEqual((track.artist,track.info['album'],track.source_metadata_raw['AlbumID'],
                          track.source_metadata_raw['ReleaseYear']),('Artist with no Album','','',2029))
        self.assertFalse(read_state(self.w._state_repository.path)['settings'].get(KEY))
        self.assertFalse(read_state(self.w._state_repository.path)['settings'].get(ACKS))

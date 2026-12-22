"""Unregistered-grid drafts: durable data, native separation and late delivery."""
from copy import deepcopy
from contextlib import contextmanager
import hashlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from soundbox import analysis, local_cues, local_grid
from soundbox.library import Library, Track
from soundbox.state_repository import StateRepository


class _LocalGridFixture:
    def setUp(self):
        self.area = tempfile.TemporaryDirectory()
        self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name).resolve()
        self.audio = self.root / 'synthetic.wav'
        self.audio.write_bytes(b'synthetic captured identity; never decoded')
        self.record = dict(engine=analysis.ENGINE, path=str(self.audio),
            epoch=analysis.identity(self.audio.stat()), size=self.audio.stat().st_size,
            sha256=hashlib.sha256(self.audio.read_bytes()).hexdigest(), duration=131.536,
            bpm=119.85444071310947, key='7A', first_cue=227,
            beats=[[(i % 4) + 1, round(227 + i * 60000 / 119.85), 119.85] for i in range(262)])
        analysis.validate_result(self.record)


class LocalGridDrafts(_LocalGridFixture, unittest.TestCase):
    def test_browser_projection_preserves_draft_scalars_without_copying_beat_rows(self):
        after = local_grid.edit(self.record, 'bpm', 12000)
        before = deepcopy(after)
        expected = local_grid.effective_result(after)
        with mock.patch('soundbox.local_grid.deepcopy', side_effect=AssertionError('Browser copied beat rows')):
            display = local_grid.display_fields(after)
        self.assertEqual(display, {'bpm': expected['bpm'], 'key': expected['key'], 'grid_draft': True})
        self.assertEqual(after, before)
        self.assertIsNone(local_grid.display_fields(None))
        self.assertIs(local_grid.display_fields(self.record), self.record)
        # A malformed musical grid must still fail even though the browser
        # only consumes its BPM. Mutation cannot reuse an earlier validation.
        after['grid_draft']['beats'][-1][1] = -1
        with self.assertRaises(ValueError):
            local_grid.display_fields(after)

    def test_browser_row_keeps_native_draft_and_track_info_precedence(self):
        from types import SimpleNamespace
        from desktop.app import MainWindow
        after = local_grid.edit(self.record, 'bpm', 12000)
        track = Track('fixture', 'Synthetic', 'Artist', self.audio.as_uri(), bpm='90.00', key='8A')
        baseline = {'id': track.track_id, 'bpm': '90.00', 'key': '8A'}
        host = SimpleNamespace(lib=None, _row_cache={track.track_id: baseline},
            settings={'track_info': {track.track_id: {'bpm': '100.00', 'key': '9A'}}},
            _analysis_result=lambda _track: after, _waveform_bpm=lambda _track: 150)
        with mock.patch('soundbox.local_grid.deepcopy', side_effect=AssertionError('Browser copied beat rows')):
            native = MainWindow._row_for(host, track)
            track.imported = True
            imported = MainWindow._row_for(host, track)
        self.assertEqual((native['bpm'], native['key']), ('100.00', '9A'))
        self.assertEqual((imported['bpm'], imported['key']), ('120.00', '9A'))
        self.assertFalse(native['bpm_estimated'])
        self.assertFalse(imported['bpm_estimated'])
        self.assertEqual(baseline, {'id': track.track_id, 'bpm': '90.00', 'key': '8A'})

    def test_fractional_local_draft_survives_shift_and_manual_override(self):
        edited = local_grid.edit(self.record, 'bpm', 14397)
        half = local_grid.edit(edited, 'halve')
        shifted = local_grid.edit(deepcopy(half), 'shift', 1)
        restored = local_grid.edit(shifted, 'double')
        self.assertEqual(local_grid.effective_result(restored)['bpm'], 143.97)
        override = local_grid.edit(shifted, 'bpm', 7200)
        self.assertEqual(local_grid.effective_result(local_grid.edit(override, 'double'))['bpm'], 144)

    def test_manual_bpm_preserves_detector_and_anchor_and_survives_restart_and_native_mapping(self):
        before = deepcopy(self.record)
        after = local_grid.edit(self.record, 'bpm', 12000)
        self.assertEqual(self.record, before)
        self.assertEqual(after['bpm'], before['bpm'])
        self.assertEqual(after['beats'], before['beats'])
        self.assertEqual(after['first_cue'], 227)
        effective = local_grid.effective_result(after)
        self.assertEqual(effective['bpm'], 120)
        self.assertEqual(effective['beats'][:3], [[1,227,120], [2,727,120], [3,1227,120]])
        self.assertTrue(all(r[2] == 120 for r in effective['beats']))
        repo = StateRepository(self.root / 'library.json'); repo.load()
        repo.save({'settings': {'analysis_results': {analysis.result_key(self.audio): after}}})
        restored = StateRepository(repo.path).load()['settings']['analysis_results']
        native = Track('native-id', 'Synthetic', '', self.audio.as_uri(), source_uuid='new-uuid')
        self.assertEqual(analysis.saved_result(restored, native), after)
        played = analysis.playback_data({'cues': [{'position_ms': 333, 'kind': 'memory'}]}, after, self.audio)
        self.assertEqual(played['beats'], effective['beats'])
        self.assertEqual(played['cues'], [{'position_ms':333, 'kind':'memory'}])
        self.assertEqual(played['provenance']['grid'], 'soundbox-manual')
        source = dict(beats=[[1,0,90]], provenance={'grid':'rekordbox'})
        self.assertEqual(analysis.playback_data(source, after, self.audio), source)
        # Deleting the optional first-beat cue must survive reload/reanalysis;
        # an explicit empty cue draft cannot fall through to auto-creation.
        deleted = local_cues.edit(after, 'memory', 0, 'delete')
        self.assertEqual(analysis.playback_data({}, deleted, self.audio)['cues'], [])
        merged = analysis.merge_result(deleted, self.record, dict(bpm=True,key=True))
        self.assertEqual(analysis.playback_data({}, merged, self.audio)['cues'], [])

    def test_late_reanalysis_keeps_latest_manual_revision_but_changed_audio_does_not_inherit_it(self):
        first = local_grid.edit(self.record, 'bpm', 12000)
        latest = local_grid.edit(first, 'shift', 3)
        stale = analysis.merge_result(first, self.record, dict(bpm=True, key=True))
        merged = analysis.merge_result(latest, stale, dict(bpm=True, key=True))
        self.assertEqual(merged['grid_draft'], latest['grid_draft'])
        self.assertEqual(merged['grid_draft']['revision'], 2)
        changed = {**self.record, 'sha256':'0'*64}
        self.assertNotIn('grid_draft', analysis.merge_result(latest, changed, dict(bpm=True, key=True)))

    def test_fractional_input_variable_grid_and_reversible_opening_are_preserved(self):
        fractional = local_grid.edit(self.record, 'bpm', 12013)
        self.assertEqual(local_grid.effective_result(fractional)['bpm'],120.13)
        variable = deepcopy(self.record); variable['beats'][100][2] = 121
        with self.assertRaisesRegex(RuntimeError, 'constant grid'):
            local_grid.edit(variable, 'bpm',12000)
        shifted = local_grid.edit(self.record, 'shift', -228)
        restored = local_grid.edit(shifted, 'shift', 228)
        self.assertEqual(local_grid.effective_result(shifted)['beats'][0][0], 2)
        self.assertEqual(local_grid.effective_result(restored)['beats'], self.record['beats'])
        downbeat = local_grid.edit(self.record, 'downbeat', 250)
        self.assertEqual(local_grid.effective_result(downbeat)['beats'][0], [1,250,119.85])
        doubled = local_grid.edit(self.record, 'double')
        self.assertEqual(local_grid.effective_result(doubled)['bpm'],239.7)
        halved = local_grid.edit(self.record, 'halve')
        self.assertEqual(local_grid.effective_result(halved)['bpm'],59.92)

    def test_invalid_drafts_and_changed_capture_fail_closed(self):
        after = local_grid.edit(self.record,'bpm',12000)
        for patch in ({'revision':0}, {'base_sha256':'0'*64}, {'bpm':None}, {'origin':'detector'}, {'beats':[]}):
            with self.assertRaises(ValueError):
                analysis.validate_result({**after, 'grid_draft':{**after['grid_draft'], **patch}})
        self.audio.write_bytes(b'replaced')
        self.assertEqual(analysis.playback_data({}, after, self.audio),{})


class LocalGridDesktop(_LocalGridFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_admission(self, controller):
        for _ in range(1000):
            if not controller.admission_pending:break
            QTest.qWait(5)
        self.assertFalse(controller.admission_pending)

    def test_import_cue_first_then_grid_uses_analyzed_rows_immediately_and_after_restart(self):
        from desktop.app import MainWindow
        from desktop.model import TrackModel
        track = Track('sb-local', 'Synthetic', '', self.audio.as_uri(), imported=True)
        key = analysis.result_key(self.audio)

        @contextmanager
        def loaded(folder, *, first=False):
            with mock.patch('soundbox.rekordbox_db.db_available', return_value=False), \
                    mock.patch.object(MainWindow, '_refresh_devices'):
                win = MainWindow(isolated_dir=folder)
            try:
                win.lib = Library({track.track_id: track}, [], 'synthetic')
                if first:
                    win.settings['analysis_results'] = {key: deepcopy(self.record)}
                    self.assertTrue(win._save_state())
                win.tag_controller.configure(win.lib, False)
                win.grid_controller.configure()
                pb = win.player_bar
                pb._track_id, pb._src_path = track.track_id, str(self.audio)
                pb._pending_autoplay, pb._native_error = False, ''
                pb.cue_panel._loaded = True
                record = win.settings['analysis_results'][key]
                pb._analysis_parts = analysis.playback_data({}, record, self.audio)
                win.model = TrackModel([win._row_for(track)])
                with mock.patch.object(pb.player, 'set_grid'), mock.patch.object(pb.player, 'set_cues'), \
                        mock.patch.object(pb, '_update_transport'):
                    yield win
            finally:
                win.shutdown()
                win.close()
                win.deleteLater()
                self.app.processEvents()

        def edit(win):
            controller = win.prep_controller
            self.assertTrue(win._edit_grid('halve'))
            self.assertTrue(win._edit_grid('double'))
            self.assertEqual(win.player_bar._bpm, 119.85)
            self.wait_admission(controller)
            self.assertFalse(controller.admission_error)
            saved = StateRepository(win._state_repository.path).load()['settings']['analysis_results'][key]
            self.assertEqual(saved['beats'], self.record['beats'])
            self.assertEqual(saved['grid_draft']['beats'][0], [1, 227, 119.85])
            self.assertEqual([(cue['kind'], cue['position_ms']) for cue in local_cues.cues(saved)],
                             [('hot', 1234), ('memory', 227)])

        for restart in (False, True):
            with self.subTest(restart=restart):
                folder = self.root / ('reopened' if restart else 'immediate')
                with loaded(folder, first=True) as win:
                    self.assertTrue(win._edit_local_cue(track, 'hot', 0, 'add', 1234))
                    self.assertTrue(win.prep_controller.admission_pending)
                    if not restart:
                        edit(win)
                        continue
                    self.wait_admission(win.prep_controller)
                with loaded(folder) as win:
                    edit(win)

    def test_prep_field_updates_real_rows_without_reload_and_retains_failed_intent_for_retry(self):
        from desktop.app import MainWindow
        from desktop.model import TrackModel
        with mock.patch('soundbox.rekordbox_db.db_available', return_value=False), \
                mock.patch.object(MainWindow, '_refresh_devices'):
            win = MainWindow(isolated_dir=self.root / 'app')
        try:
            track = Track('sb-local', 'Synthetic', '', self.audio.as_uri(), imported=True)
            win.lib = Library({track.track_id:track}, [], 'synthetic')
            win.settings['analysis_results'] = {analysis.result_key(self.audio):deepcopy(self.record)}
            self.assertTrue(win._save_state())
            win.tag_controller.configure(win.lib, False)
            win.grid_controller.configure()
            pb = win.player_bar
            pb._track_id = track.track_id; pb._src_path = str(self.audio)
            pb._pending_autoplay = False; pb._native_error = ''
            pb.cue_panel._loaded = True
            pb._analysis_parts = analysis.playback_data({}, self.record, self.audio)
            win.model = TrackModel([win._row_for(track)])
            with mock.patch.object(pb.player, 'set_grid') as grid, \
                    mock.patch.object(pb, '_update_transport'), \
                    mock.patch.object(pb, 'play_track') as reload_audio, \
                    mock.patch.object(win.tag_controller, 'run_grid_job') as native_job:
                self.assertTrue(win._edit_grid('bpm',12000))
                self.assertEqual(win.model._rows[0]['bpm'],'120.00')
                self.assertEqual(pb._bpm,120)
                self.assertEqual(pb._analysis_parts['beats'][1],[2,727,120])
                grid.assert_called_once()
                native_job.assert_not_called(); reload_audio.assert_not_called()
                # An old manifest's BPM must not disagree with the pinned rows.
                late = pb._with_live_grid({'beats':self.record['beats'], '_detected_bpm':119.85})
                self.assertEqual(late['_detected_bpm'],120)
                self.assertEqual(late['beats'],pb._analysis_parts['beats'])
                controller=win.prep_controller
                self.wait_admission(controller)
                self.assertFalse(controller.admission_error)
                saved = deepcopy(win.settings['analysis_results'])
                disk_before=win._data_file.read_bytes()
                calls=grid.call_count
                with mock.patch.object(win._state_repository,'commit_patch',side_effect=OSError('fixture disk full')):
                    self.assertTrue(win._edit_grid('bpm',12100))
                    intended=deepcopy(controller.state_lane.queue[-1]['job'])
                    self.assertEqual(pb._bpm,121)
                    self.assertEqual(win.model._rows[0]['bpm'],'121.00')
                    self.assertEqual(grid.call_count,calls+1)
                    self.wait_admission(controller)
                    self.assertIn('fixture disk full',controller.admission_error)
                self.assertEqual(win.settings['analysis_results'],saved)
                self.assertEqual(win._data_file.read_bytes(),disk_before)
                self.assertEqual(controller.state_lane.failed[0][0]['job'],intended)
                self.assertEqual(grid.call_count,calls+1)
                controller.retry();self.wait_admission(controller)
                self.assertFalse(controller.admission_error)
                self.assertEqual(controller.pending[0],intended)
                self.assertEqual(pb._bpm,121)
                self.assertEqual(win.model._rows[0]['bpm'],'121.00')
                native_job.assert_not_called();reload_audio.assert_not_called()
            state = StateRepository(win._state_repository.path).load()
            record = state['settings']['analysis_results'][analysis.result_key(self.audio)]
            self.assertEqual(record['beats'],self.record['beats'])
            self.assertEqual(local_grid.effective_result(record)['bpm'],121)
        finally:
            win.shutdown(); win.close(); win.deleteLater(); self.app.processEvents()


class LiveGridPreparedTimes(_LocalGridFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def host(self, result=False):
        from desktop.player import PlayerBar, WaveformBar

        class InertDeck:
            def __init__(self):
                self.calls = []

            def set_grid(self, rows, generation, *, pinned=True):
                self.calls.append((rows, generation, pinned))
                return result

        wave = WaveformBar()
        self.addCleanup(wave.deleteLater)
        self.addCleanup(wave.close)
        host = SimpleNamespace(_track_id='generated', _src_path=str(self.audio),
            _analysis_generation=17, _analysis_parts={'_beat_times': [-999]},
            _live_grid=None, _bpm=90, wave=wave, player=InertDeck(),
            _update_transport=mock.Mock())
        host._with_live_grid = lambda data: PlayerBar._with_live_grid(host, data)
        return host

    def test_refresh_reuses_fresh_private_times_with_exact_geometry_and_native_result(self):
        from desktop.player import PlayerBar
        host = self.host(result=False)
        rows = [[2, 10, 128.0], [1, 20, 128.0], [4, 30, 128.0]]
        original = deepcopy(rows)
        columns = host.wave._rgb_columns
        host.wave._memory_times = [15]
        with mock.patch.object(host.wave, 'set_grid', wraps=host.wave.set_grid) as install:
            self.assertFalse(PlayerBar.refresh_live_grid(host, 'generated', self.audio, rows, 128))
        times = host._analysis_parts['_beat_times']
        self.assertEqual(times, [10, 20, 30])
        self.assertIs(install.call_args.kwargs['prepared_times'], times)
        self.assertIs(host.wave._beat_times, times)
        self.assertIs(host._beat_grid, times)
        self.assertEqual(host.wave._beat_positions, [(10, 0, 2), (20, 1, 1), (30, 1, 4)])
        self.assertEqual(host.wave._memory_times, [15])
        self.assertIs(host.wave._rgb_columns, columns)
        native_rows, generation, pinned = host.player.calls[0]
        self.assertEqual(native_rows, original)
        self.assertIs(native_rows, host._live_grid[0])
        self.assertEqual((generation, pinned), (17, True))
        host._update_transport.assert_called_once_with()
        rows[0][1] = 999
        self.assertEqual(host.wave._beats, original)
        self.assertEqual(native_rows, original)

    def test_observed_grid_uses_exact_prepared_revision_after_reopening(self):
        from desktop.prep_controller import _preview_rows
        from desktop.player import PlayerBar
        from soundbox.mutation_domain import observe

        host = self.host(result=True)
        beats = observe([[1, 10, 128.0], [2, 480, 128.0]])
        for position in (10, 20):
            beats[0][1] = position
            prepared = beats.frozen_snapshot()
            rows = _preview_rows(beats)
            self.assertTrue(PlayerBar.refresh_live_grid(host, 'generated', self.audio, rows, 128))
            self.assertIs(host.wave._beats, prepared)
            self.assertIs(host.player.calls[-1][0], prepared)
            self.assertEqual(host.wave._beat_times[0], position)
        self.assertEqual(host.player.calls[0][0][0][1], 10)

    def test_successive_refresh_replaces_times_and_preserves_exact_generation_and_native_success(self):
        from desktop.player import PlayerBar
        host = self.host(result=True)
        self.assertTrue(PlayerBar.refresh_live_grid(host, 'generated', self.audio,
                                                   [[1, 10, 120]], 120))
        prior_times = host.wave._beat_times
        host._analysis_generation = 18
        self.assertTrue(PlayerBar.refresh_live_grid(host, 'generated', self.audio,
                                                   [[1, 30, 121], [2, 40, 121]], 121))
        self.assertEqual(prior_times, [10])
        self.assertIsNot(host.wave._beat_times, prior_times)
        self.assertIs(host.wave._beat_times, host._analysis_parts['_beat_times'])
        self.assertEqual(host.wave._beat_times, [30, 40])
        self.assertEqual([(generation, pinned) for _, generation, pinned in host.player.calls],
                         [(17, True), (18, True)])
        self.assertEqual(host._update_transport.call_count, 2)

    def test_mismatched_track_path_or_absent_beats_cannot_publish_times_or_native_work(self):
        from desktop.player import PlayerBar
        host = self.host()
        before = host._analysis_parts
        for tid, path, rows in (('other', self.audio, [[1, 10, 120]]),
                                ('generated', self.root / 'other.wav', [[1, 10, 120]]),
                                ('generated', self.audio, None)):
            with self.subTest(track=tid, path=str(path), beats=rows), \
                    mock.patch.object(host.wave, 'set_grid', wraps=host.wave.set_grid) as install:
                self.assertFalse(PlayerBar.refresh_live_grid(host, tid, path, rows, 120))
            install.assert_not_called()
        self.assertIs(host._analysis_parts, before)
        self.assertEqual(before, {'_beat_times': [-999]})
        self.assertIsNone(host._live_grid)
        self.assertEqual(host.player.calls, [])
        host._update_transport.assert_not_called()

    def test_late_analysis_keeps_live_rows_and_clear_unpins_exact_native_generation(self):
        from desktop.player import PlayerBar
        host = self.host()
        PlayerBar.refresh_live_grid(host, 'generated', self.audio, [[1, 20, 128]], 128)
        rows = host._live_grid[0]
        late = host._with_live_grid({'beats': [[1, 0, 90]], '_beat_times': [0], '_detected_bpm': 90})
        self.assertEqual(late['beats'], [[1, 20, 128]])
        self.assertEqual(late['_beat_times'], [20])
        self.assertEqual(late['_detected_bpm'], 128)
        PlayerBar.clear_live_grid(host)
        self.assertIsNone(host._live_grid)
        self.assertNotIn('_beat_times', host._analysis_parts)
        self.assertIs(host.player.calls[-1][0], rows)
        self.assertEqual(host.player.calls[-1][1:], (17, False))
        after_clear = {'beats': [[1, 0, 90]], '_beat_times': [0]}
        self.assertIs(host._with_live_grid(after_clear), after_clear)

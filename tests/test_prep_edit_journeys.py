"""Actual prep widgets and canonical ACKs bridge disposable encrypted native stores.

Physical decoding, provider discovery and installed-app observations are isolated.
The SQLCipher stores, source snapshots, DAT/EXT writes, journals and ACKs are real.
"""
import hashlib
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desktop.app import MainWindow
from desktop.model import TrackModel
from desktop.native_deck import UnavailableDeckBackend
from soundbox import analysis, prep_edits, rekordbox_db
from soundbox import rekordbox_cue_store as cue_store
from soundbox import rekordbox_grid as grid
from soundbox import rekordbox_grid_store as grid_store
from soundbox import rekordbox_tags as tags
from soundbox import rekordbox_write as writer
from soundbox.library import Library, Track
from soundbox.providers import Providers
from soundbox import native_permission_catalog as permissions
from soundbox.state_repository import StateRepository, read_state
from tests import test_rekordbox_cue_store as source_fixture
from tests import test_grid_tempo_roundtrip as tempo_fixture
from tests import test_rekordbox_grid as binary_fixture
from tests.test_pcm_endpoint import wave_bytes


class NativePrepJourneys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        QStandardPaths.setTestModeEnabled(True)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='prep-native-journey-'))).resolve()
        self.source = self.root/'source/master.db'
        self.source.parent.mkdir()
        conn = source_fixture.fixture(self.source)
        for name, kind in (('BPM','INTEGER'),('Analysed','INTEGER'),('AnalysisUpdated','TEXT'),
                           ('TrackInfoUpdated','TEXT'),('AnalysisDataPath','TEXT')):
            conn.execute(f'ALTER TABLE djmdContent ADD COLUMN {name} {kind}')
        self.audio = self.root/'generated.wav'
        self.audio.write_bytes(wave_bytes(frames=31*8000, rate=8000, channels=1, bits=16))
        self.audio_hash = hashlib.sha256(self.audio.read_bytes()).hexdigest()
        self.uid = '11111111-2222-4333-8444-555555555555'
        relative = f'/PIONEER/USBANLZ/{self.uid[:3]}/{self.uid[3:]}/ANLZ0000.DAT'
        conn.execute("UPDATE djmdContent SET UUID=?,FolderPath=?,Length=31,BPM=9000,Analysed=105,"
                     "AnalysisUpdated='2',TrackInfoUpdated='6',AnalysisDataPath=?,rb_local_usn=41 WHERE ID='2'",
                     (self.uid,str(self.audio),relative))
        self.dat_path = self.source.parent/'share'/relative.lstrip('/')
        self.dat_path.parent.mkdir(parents=True)
        self.initial_rows = tempo_fixture.original_rows()
        self.dat_path.write_bytes(binary_fixture.primary(tuple(grid.Beat(row[0],9000,row[1]) for row in self.initial_rows)))
        self.ext_path = self.dat_path.with_suffix('.EXT')
        self.ext_path.write_bytes(tempo_fixture.native_ext())
        track_row = dict(zip([row[1] for row in conn.execute('PRAGMA table_info(djmdContent)')],
                             conn.execute("SELECT * FROM djmdContent WHERE ID='2'").fetchone()))
        content = binary_fixture.content_file(track_row,self.dat_path.read_bytes(),str(self.dat_path))
        conn.execute('CREATE TABLE contentFile ('+','.join('"'+key+'"' for key in content)+')')
        conn.execute('INSERT INTO contentFile VALUES ('+','.join('?' for _ in content)+')',tuple(content.values()))
        schema = tags._schema(conn)
        self.source_before = writer._state(conn)
        self.other_content = [row for row in writer._rows(conn,'djmdContent') if row['ID']!='2']
        self.other_cues = [row for row in writer._rows(conn,'djmdCue') if row['ContentID']!='2']
        conn.close()
        self.ext_before = self.ext_path.read_bytes()
        self.extra_path = self.dat_path.with_suffix('.2EX')
        self.extra_path.write_bytes(b'Unrelated native companion')
        self.grid_authority = grid_store.GridWriteAuthority(str(self.source),'synthetic-library',schema,'2',
                                                           track_uuid=self.uid,manual_bpm_accepted=True)
        self.cue_authority = cue_store.CueWriteAuthority(str(self.source),'synthetic-library',schema,'2')
        for target in ('soundbox.rekordbox_cue_store._closed','soundbox.rekordbox_tags._assert_closed',
                       'desktop.prep_controller.assert_rekordbox_closed'):
            self.enterContext(mock.patch(target))
        for target in ('soundbox.rekordbox_cue_store._installed_version','soundbox.rekordbox_tags._installed_version'):
            self.enterContext(mock.patch(target,return_value=tags.NATIVE_VERSION))
        self.enterContext(mock.patch('soundbox.rekordbox_installations.installed_version',return_value=tags.NATIVE_VERSION))
        self.enterContext(mock.patch.object(MainWindow,'_refresh_devices',lambda *_:None))
        self.enterContext(mock.patch('soundbox.rekordbox_db.db_available',return_value=False))
        self.enterContext(mock.patch('desktop.player.NativeDeckBackend',
            side_effect=lambda _wave,parent:UnavailableDeckBackend('Generated physical transport isolation',parent)))
        self.repository = StateRepository(self.root/'app/library.json')
        record = dict(engine=analysis.ENGINE,path=str(self.audio),epoch=analysis.identity(self.audio.stat()),
            size=self.audio.stat().st_size,sha256=self.audio_hash,duration=31,bpm=90,key='8A',
            first_cue=None,beats=self.initial_rows)
        analysis.validate_result(record)
        self.repository.save({'settings':{prep_edits.KEY:[], 'analysis_results':{analysis.result_key(self.audio):record}}})
        grants = {'grid':grid_store.GridLibraryAuthority(str(self.source),'synthetic-library',schema,True,
                                                        manual_bpm_accepted=True),
                  'cues':cue_store.CueLibraryAuthority(str(self.source),'synthetic-library',schema,True)}
        for domain, grant in grants.items():
            filename = 'rekordbox-grid-authority.json' if domain=='grid' else 'rekordbox-cue-authority.json'
            (self.root/'app'/filename).write_bytes(permissions.encode_authority(domain,grant))
        self.window = None
        self.addCleanup(self.close_window)
        self.open_window()

    def open_window(self, configure_tags=None):
        window = MainWindow(providers=Providers('public'),isolated_dir=self.root/'app',repository=self.repository)
        self.window = window
        snapshot = cue_store.PilotCueStore(self.cue_authority,self.root/'readback').snapshot()
        track = Track('logical-2','Generated','',self.audio.as_uri(),bpm=f"{snapshot.track['BPM']/100:.2f}",
            source_native_id='2',source_uuid=self.uid,source_analysis_path=str(self.dat_path),
            info={'nativeFileType':11,'nativeAnalysisFlags':105},**rekordbox_db.cue_snapshot_fields(snapshot))
        library = Library({track.track_id:track},[],self.source,source_kind='rekordbox-db',source_library_id='synthetic-library')
        window.lib = library
        if configure_tags:
            configure_tags(window, library)
        window.tag_controller.configure(library,True)
        window.grid_controller.configure()
        self.assertTrue(window.grid_controller._requires_authority)
        self.assertTrue(window.tag_controller._requires_cue_authority)
        self.assertEqual(window.grid_controller._authority.bind('2',self.uid),self.grid_authority)
        window.model = TrackModel([window._row_for(track)])
        pb = window.player_bar
        pb._track_id = track.track_id
        pb._src_path = str(self.audio)
        pb._native_error = ''
        pb._pending_autoplay = False
        pb._dur = 31_000
        pb.reserve_load_request()
        pb.cue_panel._loaded = True
        rows = [[beat.number,beat.time_ms,beat.tempo/100] for beat in grid.read_grid(self.dat_path.read_bytes())]
        pb._analysis_parts = dict(beats=rows,provenance={'grid':'rekordbox'},
                                  _prep_audio_epoch=tuple(analysis.identity(self.audio.stat())))
        pb.wave.set_grid(rows)
        window.grid_controller.set_current(track.track_id,force=True)
        window.prep_controller._native_owner_not_before = time.monotonic()+3600
        window.prep_controller.timer.stop()
        window.show()
        self.wait(lambda:not window.grid_controller.reason(track.track_id))
        self.wait(lambda:window.tag_controller.observed_native_version is not None)
        window._sync_grid()
        window._sync_cue_editing()

    def close_window(self):
        if self.window is not None:
            self.assertIsNot(self.window.shutdown(), False)
            self.assertTrue(self.window._shutdown_complete)
            self.window.close()
            self.window.deleteLater()
            self.app.processEvents()
            self.window = None

    def wait(self,condition,pump=False):
        deadline=time.monotonic()+10
        while not condition() and time.monotonic()<deadline:
            if pump:
                self.window.prep_controller._native_owner_not_before=0
                self.window.prep_controller.pump()
            self.app.processEvents()
            time.sleep(.001)
        self.assertTrue(condition(),self.window.prep_controller.errors)

    def settle(self):
        controller=self.window.prep_controller
        self.wait(lambda:not controller.pending and not controller.busy and not controller.admission_pending,pump=True)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY],[])

    def assert_unrelated_preserved(self, allowed_tables):
        conn=writer._connect(self.source,readonly=True)
        try:
            current=writer._state(conn)
            self.assertEqual(current['schema'],self.source_before['schema'])
            self.assertEqual(current['metadata'],self.source_before['metadata'])
            self.assertEqual({table:value for table,value in current['tables'].items() if table not in allowed_tables},
                {table:value for table,value in self.source_before['tables'].items() if table not in allowed_tables})
            self.assertEqual([row for row in writer._rows(conn,'djmdContent') if row['ID']!='2'],self.other_content)
            self.assertEqual([row for row in writer._rows(conn,'djmdCue') if row['ContentID']!='2'],self.other_cues)
        finally:
            conn.close()
        self.assertEqual(hashlib.sha256(self.audio.read_bytes()).hexdigest(),self.audio_hash)
        self.assertEqual(self.extra_path.read_bytes(),b'Unrelated native companion')
        # Native EXT can contain separate hot and memory cue sections with
        # the same type. Check every occurrence, in order, including waveforms.
        before = grid.AnalysisImage.parse(self.ext_before).sections
        after = grid.AnalysisImage.parse(self.ext_path.read_bytes()).sections
        self.assertTrue({b'PCOB', b'PWV3'} <= {section.kind for section in before})
        self.assertEqual([section.raw for section in after if section.kind != b'PQT2'],
                         [section.raw for section in before if section.kind != b'PQT2'])

    def _restore_double(self):
        # Simulate an older build stopping after it persisted the exact
        # Double request. No native write has happened at this point.
        from dataclasses import asdict
        import json
        self.close_window()
        data = read_state(self.repository.path)
        record = next(iter(data['settings']['analysis_results'].values()))
        snapshot = grid_store.PilotGridStore(self.grid_authority, self.root/'readback').snapshot()
        base = dict(version=2, id='11111111-2222-4333-8444-555555555555',
                    track_id='logical-2', native_id='2', source_uuid=self.uid,
                    path=str(self.audio), native_path=str(self.audio), source=str(self.source),
                    library_id='synthetic-library', native_ready=True, duration=31,
                    epoch=record['epoch'], sha256=record['sha256'], grid=self.initial_rows,
                    cues=[], operations=[], prepared=None, error='')
        job = prep_edits.operation(base, 'grid', 'double')
        request = grid.GridEdit('2', self.uid, snapshot.revision, 'double', 0)
        job['prepared'] = dict(operation_id=job['operations'][0]['id'], kind='grid',
                               request=json.loads(json.dumps(asdict(request))))
        job['error'] = 'Unverified grid/audio end bounds'
        data['settings'][prep_edits.KEY] = [job]
        self.repository.save(data)
        self.open_window()
        return job

    def test_cue_during_source_ack_survives_direct_shutdown_and_applies_once_on_restart(self):
        from copy import deepcopy

        w = self.window
        prep = w.prep_controller
        shared = w.tag_controller
        shared.reserve_source_ack(object())
        prep._native_owner_not_before = 0
        applied = []
        original = cue_store.PilotCueStore.apply

        def apply(store, request):
            applied.append(request)
            return original(store, request)

        with mock.patch.object(cue_store.PilotCueStore, 'apply', apply), \
                mock.patch.object(shared, 'request_cue', wraps=shared.request_cue) as direct:
            self.assertTrue(w._edit_cue('hot', 0, 'add'))
            direct.assert_not_called()
            self.assertFalse(shared._cue_queue)
            accepted = deepcopy(prep.state_lane.job('logical-2')['operations'])
            operation, = accepted
            self.assertEqual((operation['kind'], operation['page'], operation['slot']), ('cue', 'hot', 0))
            self.assertIsNot(w.shutdown(), False)
            self.assertTrue(w._shutdown_complete)
            self.assertTrue(shared.source_ack_pending)
            saved, = read_state(self.repository.path)['settings'][prep_edits.KEY]
            self.assertEqual(saved['operations'], accepted)
            self.assertEqual(applied, [])
            self.assert_unrelated_preserved(set())

            self.close_window()
            self.repository = StateRepository(self.root/'app/library.json')
            self.open_window()
            self.assertEqual(self.window.prep_controller.job('logical-2')['operations'], accepted)
            self.settle()
            request, = applied
            self.assertEqual((request.track_id, request.page, request.slot), ('2', 'hot', 0))
            conn = writer._connect(self.source, readonly=True)
            try:
                rows = conn.execute("SELECT Kind,InMsec FROM djmdCue WHERE ContentID='2'").fetchall()
                self.assertEqual(rows, [(1, operation['position'])])
            finally:
                conn.close()

    def test_prep_capacity_rejection_leaves_cue_and_keyboard_previews_unchanged(self):
        w = self.window
        panel = w.player_bar.cue_panel
        before = list(w.player_bar.wave._beat_times)
        lane = w.prep_controller.state_lane
        with mock.patch.object(lane, 'capacity_reason', return_value='Wait for pending cue/grid edits to finish'), \
                mock.patch.object(w, '_flash_status', wraps=w._flash_status) as flash:
            release = w._dispatch_keyboard_action('grid.right')
            release()
            flash.assert_any_call('Wait for pending cue/grid edits to finish', 10)
            self.assertEqual(w.player_bar.wave._beat_times, before)
            self.assertIsNone(panel._cues['hot'][0])
            self.assertTrue(panel.hot_slots[0].isEnabled())
            QTest.mouseClick(panel.hot_slots[0], Qt.LeftButton)
            self.assertIsNone(panel._cues['hot'][0])
            self.assertFalse(lane.pending)
            self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [])
        QTest.mouseClick(panel.hot_slots[0], Qt.LeftButton)
        self.settle()
        self.assertIsNotNone(panel._cues['hot'][0])

    def test_last_cue_fills_grid_history_and_refusals_survive_restart(self):
        from uuid import UUID

        w = self.window
        base = w.prep_controller._new(w.lib.tracks_by_id['logical-2'], kind='grid')
        shifted = prep_edits.operation(base, 'grid', 'shift', 1)
        restored = prep_edits.operation(shifted, 'grid', 'shift', -1)
        self.assertEqual(restored['grid'], base['grid'])
        # Alternate a reversible pair with distinct identities up to the last slot.
        pair = restored['operations']
        shifted['operations'] = [dict(pair[i % 2], id=str(UUID(int=i + 1))) for i in range(2047)]
        prep_edits.validate([shifted])
        self.close_window()
        data = read_state(self.repository.path)
        data['settings'][prep_edits.KEY] = [shifted]
        self.repository.save(data)
        self.open_window()
        w = self.window
        panel = w.player_bar.cue_panel
        self.assertTrue(panel.hot_slots[0].isEnabled())
        QTest.mouseClick(panel.hot_slots[0], Qt.LeftButton)
        self.assertTrue(w.prep_controller.admission_pending)
        before = list(w.player_bar.wave._beat_times)
        message = 'Wait for pending cue/grid edits to finish'
        release = w._dispatch_keyboard_action('grid.right')
        release()
        self.assertEqual(w.status_label.text(), message)
        self.assertEqual(w.player_bar.wave._beat_times, before)
        self.wait(lambda: not w.prep_controller.admission_pending)
        saved, = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(saved['operations'][:-1], shifted['operations'])
        last = saved['operations'][-1]
        self.assertEqual((last['kind'], last['page'], last['slot'], last['operation']), ('cue', 'hot', 0, 'add'))
        self.assertEqual(saved['grid'], shifted['grid'])
        panel.toggle_page()
        self.assertTrue(panel.memory_slots[0].isEnabled())
        w._set_status_text('Ready')
        QTest.mouseClick(panel.memory_slots[0], Qt.LeftButton)
        self.assertEqual(w.status_label.text(), message)
        self.assertIsNone(panel._cues['memory'][0])
        self.assertFalse(w.prep_controller.admission_pending)
        self.close_window()
        self.repository = StateRepository(self.root/'app/library.json')
        self.open_window()
        self.assertEqual(self.window.prep_controller.pending, [saved])
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [saved])
        self.assert_unrelated_preserved(set())

    def test_new_endpoint_refusal_requires_observation_before_yielding_without_restart(self):
        from soundbox.rekordbox_write import WriteProofError
        job = self._restore_double()
        w = self.window
        prep = w.prep_controller
        self.assertTrue(prep.retry())
        self.wait(lambda: not prep.busy and not prep.admission_pending)
        before = self.dat_path.read_bytes()
        with mock.patch.object(grid_store.PilotGridStore, 'apply',
                               side_effect=WriteProofError(job['error'])) as apply:
            prep._native_owner_not_before = 0
            prep.schedule()
            self.wait(lambda: apply.called and not prep.busy and not prep.admission_pending)
            self.wait(lambda: not w.tag_controller.prep_priority and not prep.busy)
            self.assertEqual(apply.call_count, 1)
        self.assertEqual(self.dat_path.read_bytes(), before)
        pending, = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(pending['prepared'], job['prepared'])
        self.assertEqual(pending['error'], job['error'])
        self.assertTrue(prep._parked(prep.pending[0]))
        self.assertTrue(prep.retry())
        self.settle()
        self.assertEqual(grid.read_grid(self.dat_path.read_bytes())[0].tempo, 18000)

    def test_reconciliation_blocks_retry_and_departure_retires_only_observation(self):
        from dataclasses import replace
        job = self._restore_double()
        w = self.window
        prep = w.prep_controller
        owner = prep._source_job_owner(job)
        prep._native_owner_not_before = 0
        prep.schedule()
        self.wait(lambda: not w.tag_controller.prep_priority and not prep.busy)
        self.assertTrue(prep._parked(prep.pending[0]))
        with mock.patch.object(w.lib, 'source_binding_issues', {job['track_id']: 'ambiguous'}):
            self.assertFalse(prep._parked(prep.pending[0]))
        key = prep._attention_key(owner)
        prep._source_attention[key] = (owner, None, 'unpublished')
        self.assertTrue(prep.needs_reconciliation())
        self.assertFalse(prep.retry())
        self.assertIn('reconciliation', w.tag_controller.footer_status_text)
        previous = w.lib
        w.lib = replace(previous, source_library_id='another-library')
        try:
            prep._refresh_priority()
            self.assertTrue(w.tag_controller.prep_priority)
            self.assertFalse(prep._parked_endpoints)
            self.assertFalse(prep.needs_reconciliation())
            self.assertIn(key, prep._source_attention)
        finally:
            w.lib = previous
        self.assertTrue(prep.needs_reconciliation())
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [job])

    def test_footer_reports_invalid_prep_operation_until_queue_replaced(self):
        from copy import deepcopy
        job = self._restore_double()
        w = self.window
        tags = w.tag_controller
        with mock.patch.object(w.prep_controller.state_lane, 'failed', [({}, OSError())]):
            self.assertEqual(tags.footer_status_text, 'Prep edits need attention: OSError')
        invalid = deepcopy(job)
        invalid.update(prepared=None, error='')
        invalid['operations'][0]['kind'] = 'unknown'
        before = deepcopy(invalid)
        self.assertIn(job['error'], tags.footer_status_text)
        with mock.patch.dict(w.settings, {prep_edits.KEY: [invalid]}):
            w.prep_controller.pump()
            with mock.patch.object(prep_edits, 'validate', side_effect=AssertionError('footer revalidated queue')):
                status = tags.footer_status_text
            self.assertIn('Invalid pending prep operation', status)
            self.assertIn('attention', status)
            self.assertEqual(w.settings[prep_edits.KEY], [before])
        self.assertIn(job['error'], tags.footer_status_text)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [job])

    def test_retained_failure_remains_visible_after_transient_status_and_restart(self):
        self._restore_double()
        for attempt in range(2):
            if attempt:
                self.close_window()
                self.repository = StateRepository(self.root/'app/library.json')
                self.open_window()
            w = self.window
            w._set_status_text('Ready')
            self.assertEqual(w.status_label.focusPolicy(), Qt.NoFocus)
            self.assertEqual(w.status_label.contextMenuPolicy(), Qt.DefaultContextMenu)
            self.assertIn('Unverified grid/audio end bounds', w.status_label.text())
            self.assertEqual(w.status_label.text(), 'Prep edits need attention: Unverified grid/audio end bounds')
        prep = w.prep_controller
        before = self.dat_path.read_bytes()
        prep._native_owner_not_before = 0
        prep.schedule()
        self.wait(lambda: not w.tag_controller.prep_priority and not prep.busy)
        self.assertEqual(self.dat_path.read_bytes(), before)
        self.assertTrue(read_state(self.repository.path)['settings'][prep_edits.KEY][0]['error'])
        completed = []
        self.assertTrue(w.tag_controller.run_playlist_job(lambda: True, lambda worker: completed.append(worker.result)))
        self.wait(lambda: completed == [True])
        self.assertTrue(prep.retry())
        self.settle()
        self.assertEqual(grid.read_grid(self.dat_path.read_bytes())[0].tempo, 18000)
        w._set_status_text('Ready')
        self.assertNotIn('bounds', w.status_label.text())

    def _tag_fixture(self, record_write):
        from copy import deepcopy
        from soundbox.library import LibraryTag

        memberships = {}

        def apply_tags(request):
            record_write(request)
            for target in request.tracks:
                assigned = memberships.setdefault((target.track_id, target.source_uuid), set())
                if request.present:
                    assigned.add(request.tag_id)
                else:
                    assigned.discard(request.tag_id)

        def project_tags(library):
            for track in library.tracks_by_id.values():
                track.source_tag_ids = sorted(memberships.get((track.native_id, track.source_uuid), ()))

        def configure_tags(window, library):
            # Only tag storage is synthetic. Use the normal controller, worker,
            # canonical queue and ACK alongside the encrypted prep fixture.
            project_tags(library)
            library.source_tags = [LibraryTag('11', 'Test', source_uuid='tag-uuid')]
            controller = window.tag_controller
            controller._requires_authority = False
            controller._ready = True
            controller._store_factory = lambda _: mock.Mock(apply=apply_tags)
            def readback(_):
                result = deepcopy(window.lib)
                project_tags(result)
                return result
            controller._loader = readback

        return configure_tags, memberships

    def test_last_tag_admission_retries_storage_failure_and_reopens_full(self):
        from copy import deepcopy
        from desktop.tag_assignment_intents import KEY

        writes = []
        configure_tags, _ = self._tag_fixture(writes.append)
        # The prepared grid holds native dispatch while local admissions proceed.
        self._restore_double()
        w = self.window
        configure_tags(w, w.lib)
        controller = w.tag_controller
        self.assertTrue(controller.request(['logical-2'], '11', True))
        self.wait(lambda: controller.assignment_reserved)
        self.close_window()
        data = read_state(self.repository.path)
        first, = data['settings'][KEY]
        jobs = []
        for index in range(255):
            job = deepcopy(first)
            request = job['request']
            request['operation_id'] = f'{index + 1:032x}'
            request['present'] = index % 2 == 0
            request['tracks'][0]['expected_present'] = not request['present']
            jobs.append(job)
        data['settings'][KEY] = jobs
        self.repository.save(data)
        self.open_window(configure_tags)
        w = self.window
        controller = w.tag_controller
        lane = controller.tag_state_lane
        ids = ['logical-2']
        self.assertEqual(controller.selected_tags(ids), [{'11'}])
        commit = self.repository.commit_patch

        def fail_tag_commit(patch, **kwargs):
            if ('settings', KEY) in patch.edits()[0]:
                raise OSError('Generated tag storage failure')
            return commit(patch, **kwargs)

        with (
            mock.patch.object(self.repository, 'commit_patch', fail_tag_commit),
            mock.patch.object(w, '_start_rekordbox_refresh'),
        ):
            self.assertTrue(controller.request(ids, '11', False))
            accepted = deepcopy(lane.queue[0]['job'])
            self.assertFalse(controller.request(ids, '11', True))
            self.assertIn('Wait for pending tag changes', controller.reason(ids))
            self.assertEqual(controller.selected_tags(ids), [set()])
            self.wait(lambda: not lane.pending)
            self.assertIn('Generated tag storage failure', controller.footer_status_text)
            self.assertFalse(controller.request(ids, '11', True))
            self.assertEqual(read_state(self.repository.path)['settings'][KEY], jobs)
        self.assertTrue(lane.retry())
        self.wait(lambda: not lane.pending)
        self.assertFalse(lane.error)
        self.assertEqual(read_state(self.repository.path)['settings'][KEY], [*jobs, accepted])
        self.close_window()
        self.repository = StateRepository(self.root/'app/library.json')
        self.open_window(configure_tags)
        controller = self.window.tag_controller
        self.assertEqual(controller.pending, [*jobs, accepted])
        self.assertFalse(controller.request(ids, '11', True))
        self.assertIn('Wait for pending tag changes', controller.reason(ids))
        self.assertEqual(controller.selected_tags(ids), [set()])
        self.assertEqual(writes, [])
        self.assert_unrelated_preserved(set())

    def test_queued_tags_do_not_mask_restored_prep_failure_during_writer_hold(self):
        from desktop.tag_assignment_intents import KEY

        writes = []
        held = True

        def record_write(request):
            if held:
                raise writer.WriteProofError('Close rekordbox and its background agent before editing')
            writes.append(request.operation_id)

        configure_tags, _ = self._tag_fixture(record_write)
        job = self._restore_double()
        message = 'Prep edits need attention: ' + job['error']

        def check_footer():
            w = self.window
            w._flash_status('Transient', 0)
            self.assertEqual(w.status_label.text(), 'Transient')
            self.wait(lambda: w.status_label.text() != 'Transient')
            self.assertEqual(w.status_label.text(), message)

        w = self.window
        configure_tags(w, w.lib)
        self.assertTrue(w.tag_controller.request(['logical-2'], '11', True))
        self.wait(lambda: w.tag_controller.assignment_reserved)
        assignment, = read_state(self.repository.path)['settings'][KEY]
        check_footer()
        self.close_window()
        self.repository = StateRepository(self.root/'app/library.json')
        self.open_window(configure_tags)
        w = self.window
        controller = w.tag_controller
        self.assertTrue(controller.assignment_reserved)
        check_footer()
        before = self.dat_path.read_bytes()
        w.prep_controller._native_owner_not_before = 0
        w.prep_controller.schedule()
        self.wait(lambda: controller._tag_waiting)
        check_footer()
        self.assertEqual(writes, [])
        self.assertEqual(self.dat_path.read_bytes(), before)
        settings = read_state(self.repository.path)['settings']
        self.assertEqual(settings[KEY], [assignment])
        self.assertEqual(settings[prep_edits.KEY][0]['prepared'], job['prepared'])

        held = False
        controller._pump_tag_intent()
        self.wait(lambda: not controller.pending and not controller.tag_ack_pending)
        self.assertEqual(writes, [assignment['request']['operation_id']])
        check_footer()
        self.assertTrue(w.prep_controller.retry())
        self.settle()
        self.assertEqual(grid.read_grid(self.dat_path.read_bytes())[0].tempo, 18000)
        self.assertFalse(read_state(self.repository.path)['settings'][KEY])
        w._flash_status('Transient', 0)
        self.wait(lambda: w.status_label.text() != 'Transient')
        self.assertNotIn(job['error'], w.status_label.text())
        self.assertEqual(hashlib.sha256(self.audio.read_bytes()).hexdigest(), self.audio_hash)

    def test_restored_double_allows_independent_tag_commit_and_cold_receipt_retry(self):
        from contextlib import closing
        from copy import deepcopy
        import json
        from threading import Event
        from desktop.tag_assignment_intents import KEY
        from soundbox.library import LibraryTag

        other = self.root / 'other.wav'
        other.write_bytes(self.audio.read_bytes())
        with closing(writer._connect(self.source)) as conn:
            conn.execute("UPDATE djmdContent SET FolderPath=? WHERE ID='1'", (str(other),))
            authority = tags.TagWriteAuthority(str(self.source), 'synthetic-library', tags._schema(conn))
        grant = self.root / 'app/rekordbox-tag-authority.json'
        grant.write_bytes(permissions.encode_authority('tags', authority))

        def links():
            with closing(writer._connect(self.source, readonly=True)) as conn:
                return conn.execute("SELECT * FROM djmdSongMyTag WHERE ContentID='1' AND MyTagID='12'").fetchall()

        def configure(window, library):
            # Read the fixture's actual encrypted memberships. Both writers use
            # the normal authority lookup, shared journal and durable ACK.
            library.source_tags = [LibraryTag('12', 'Riddim', source_uuid='tag-riddim')]
            library.tracks_by_id['logical-1'] = Track('logical-1', 'Other', '', other.as_uri(),
                source_native_id='1', source_uuid='track-one', source_tag_ids=['11'])
            def readback(source):
                self.assertEqual(source, self.source)
                result = deepcopy(library)
                if links():
                    result.tracks_by_id['logical-1'].source_tag_ids.append('12')
                return result
            window.tag_controller._loader = readback

        job = self._restore_double()
        self.close_window()
        self.open_window(configure)
        w = self.window
        controller = w.tag_controller
        controller.probe()
        self.wait(lambda: not controller.checking)
        self.assertTrue(controller.request(['logical-1'], '12', True), controller.reason(['logical-1']))
        self.wait(lambda: controller.assignment_reserved)
        assignment, = read_state(self.repository.path)['settings'][KEY]
        root = controller._write_root(w.lib)
        journal = root / 'transaction.json'
        before = self.dat_path.read_bytes()
        entered, release = Event(), Event()

        def interrupt(phase):
            if phase == 'after-commit':
                entered.set()
                if not release.wait(15):
                    raise RuntimeError('Fixture never released tag commit')
                raise OSError('Interrupted after tag commit')

        with (mock.patch.object(tags, '_fault', interrupt),
              mock.patch.object(w, '_start_rekordbox_refresh')):
            try:
                w.prep_controller._native_owner_not_before = 0
                w.prep_controller.schedule()
                self.wait(entered.is_set)
                self.assertTrue(controller.busy)
                self.assertTrue(w.prep_controller._parked(w.prep_controller.pending[0]))
                self.assertFalse(controller.run_playlist_job(lambda: True, lambda _: None))
                saved = read_state(self.repository.path)['settings']
                self.assertEqual(saved[KEY], [assignment])
                self.assertEqual(saved[prep_edits.KEY], [job])
            finally:
                release.set()
            self.wait(lambda: not controller.busy and not controller.tag_ack_pending)
        retained, = read_state(self.repository.path)['settings'][KEY]
        self.assertIn('Interrupted after tag commit', retained['error'])
        self.assertEqual(retained['request'], assignment['request'])
        self.assertEqual(json.loads(journal.read_bytes())['request'], assignment['request'])
        committed, = links()
        self.close_window()

        # No session evidence or cached store can authorize a cold recovery.
        self.repository = StateRepository(self.root / 'app/library.json')
        self.open_window(configure)
        w = self.window
        controller = w.tag_controller
        self.assertTrue(controller.prep_priority)
        self.assertEqual(controller.pending, [retained])
        self.assertEqual(w.prep_controller.pending, [job])
        self.assertTrue(controller.retry())
        replay = tags.LiveTagStore._replay
        verified = []

        def observe(store, conn, request):
            result = replay(store, conn, request)
            verified.append(json.loads((root / 'current-assignment.json').read_bytes())['request'])
            return result

        with mock.patch.object(tags.LiveTagStore, '_apply', side_effect=AssertionError('Duplicate tag SQL')), \
                mock.patch.object(tags.LiveTagStore, '_replay', observe):
            w.prep_controller._native_owner_not_before = 0
            w.prep_controller.schedule()
            self.wait(lambda: not controller.pending and not controller.tag_ack_pending)
        self.assertFalse(journal.exists())
        receipt = json.loads((root / 'current-assignment.json').read_bytes())
        self.assertEqual(verified, [assignment['request']])
        self.assertEqual(receipt['operation_id'], assignment['request']['operation_id'])
        self.assertEqual(receipt['outcome'], 'committed')
        self.assertEqual(links(), [committed])
        self.assertEqual(controller.selected_tags(['logical-1']), [{'11', '12'}])
        self.assertEqual(self.dat_path.read_bytes(), before)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [job])
        self.assertTrue(w.prep_controller.retry())
        self.settle()
        self.assertEqual(grid.read_grid(self.dat_path.read_bytes())[0].tempo, 18000)
        self.assertEqual(links(), [committed])
        self.assertEqual(read_state(self.repository.path)['settings'][KEY], [])
        for path in (self.audio, other):
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), self.audio_hash)

    def test_cold_prepared_double_and_ready_assignment_drain_with_new_cues(self):
        from threading import Event
        from desktop.tag_assignment_intents import KEY

        writes = []
        configure_tags, memberships = self._tag_fixture(writes.append)
        self._restore_double()
        w = self.window
        configure_tags(w, w.lib)
        self.assertTrue(w.prep_controller.retry())
        self.wait(lambda: not w.prep_controller.busy and not w.prep_controller.admission_pending)
        self.assertTrue(w.tag_controller.request(['logical-2'], '11', True))
        self.wait(lambda: w.tag_controller.assignment_reserved)
        settings = read_state(self.repository.path)['settings']
        self.assertFalse(settings[prep_edits.KEY][0]['error'])
        self.assertTrue(settings[prep_edits.KEY][0]['prepared'])
        operation_id = settings[KEY][0]['request']['operation_id']
        self.close_window()
        self.repository = StateRepository(self.root/'app/library.json')
        self.open_window(configure_tags)
        w = self.window
        self.assertTrue(w.tag_controller.assignment_reserved)
        entered, release = Event(), Event()
        original = grid_store.PilotGridStore.apply
        applications = []
        def hold(store, request, **kwargs):
            applications.append(request.operation)
            entered.set()
            if not release.wait(12):
                raise RuntimeError('Fixture did not release prepared grid')
            return original(store, request, **kwargs)
        with mock.patch.object(grid_store.PilotGridStore, 'apply', hold):
            try:
                w.prep_controller._native_owner_not_before = 0
                w.prep_controller.schedule()
                self.wait(entered.is_set)
                w._flash_status('Transient', 0)
                self.wait(lambda: w.status_label.text() != 'Transient')
                self.assertEqual(w.status_label.text(), 'Updating My Tags…')
                self.assertEqual(writes, [])
                panel = w.player_bar.cue_panel
                QTest.mouseClick(panel.hot_slots[0], Qt.LeftButton)
                panel.toggle_page()
                QTest.mouseClick(panel.memory_slots[0], Qt.LeftButton)
                self.assertTrue(w.prep_controller.admission_pending)
            finally:
                release.set()
            self.wait(lambda: not w.prep_controller.pending and not w.prep_controller.busy
                      and not w.prep_controller.admission_pending and not w.tag_controller.pending
                      and not w.tag_controller.tag_ack_pending)
        self.assertEqual(applications, ['double'])
        request, = writes
        self.assertEqual(request.operation_id, operation_id)
        self.assertEqual(request.library_id, 'synthetic-library')
        self.assertEqual((request.tag_id, request.tag_uuid), ('11', 'tag-uuid'))
        self.assertIs(request.present, True)
        self.assertEqual(request.tracks, (tags.SelectedTagTrack('2', self.uid, False),))
        self.assertEqual(memberships, {('2', self.uid): {'11'}})
        self.close_window()
        self.repository = StateRepository(self.root/'app/library.json')
        self.open_window(configure_tags)
        settings = read_state(self.repository.path)['settings']
        self.assertEqual(settings[KEY], [])
        self.assertEqual(settings[prep_edits.KEY], [])
        self.assertEqual(self.window.bpm_value.text(), '180.00')
        self.assertEqual(self.window.tag_controller.selected_tags(['logical-2']), [{'11'}])
        for page in ('hot', 'memory'):
            cues = self.window.player_bar.cue_panel._cues[page]
            self.assertEqual(cues[0]['position_ms'], 0)

    def test_grid_hold_cannot_resume_after_popup_or_source_departure(self):
        from PySide6.QtCore import QEvent, QObject
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QMenu
        from desktop.keyboard import Keymap

        class RepeatTicks(QObject):
            count = 0

            def eventFilter(self, watched, event):
                if event.type() == QEvent.Timer:
                    self.count += 1
                return False

        w = self.window
        router = w._keyboard_router
        router.keymap = Keymap({'bindings': {'grid.right': ['F6']}})
        button = w.grid_edit_buttons[2]
        menu = QMenu(w)
        menu.addAction('Temporary action')
        with mock.patch.object(w, '_edit_grid', return_value=True) as edit:
            self.assertTrue(router.handle(QKeyEvent(QEvent.KeyPress, Qt.Key_F6, Qt.NoModifier), True))
            QTest.mousePress(button, Qt.LeftButton)
            try:
                menu.popup(button.mapToGlobal(button.rect().center()))
                self.assertTrue(menu.isVisible())
                self.assertFalse(router.held)
            finally:
                menu.close()
                QTest.mouseRelease(button, Qt.LeftButton)
            self.assertEqual(edit.call_count, 1)
            ticks = RepeatTicks(button)
            button.installEventFilter(ticks)
            QTest.mousePress(button, Qt.LeftButton)
            try:
                self.wait(lambda: edit.call_count >= 2)
                self.assertTrue(button.isDown())
                count = edit.call_count
                delivered = ticks.count
                with mock.patch.object(w, '_prep_source_occurrence', return_value=object()):
                    self.wait(lambda: ticks.count > delivered)
                    self.assertEqual(edit.call_count, count)
                    self.assertFalse(button.isDown())
            finally:
                QTest.mouseRelease(button, Qt.LeftButton)
                button.removeEventFilter(ticks)
            self.assertEqual(edit.call_count, count)
            QTest.mouseClick(button, Qt.LeftButton)
            self.assertEqual(edit.call_count, count + 1)

    def test_grid_input_cancellation_and_aliases_admit_only_live_gestures(self):
        from PySide6.QtCore import QEvent, QPoint
        from PySide6.QtGui import QKeyEvent, QMouseEvent
        from desktop.keyboard import Keymap

        w = self.window
        router = w._keyboard_router
        router.keymap = Keymap({'bindings': {'grid.right': ['F6', 'F7']}})
        def key(kind, code, repeat=False):
            event = QKeyEvent(kind, code, Qt.NoModifier, '', repeat)
            self.assertTrue(router.handle(event, True))

        button = w.grid_edit_buttons[2]
        QTest.mouseClick(button, Qt.LeftButton)
        QTest.mousePress(button, Qt.LeftButton)
        outside = QPoint(-5, -5)
        move = QMouseEvent(QEvent.MouseMove, outside.toPointF(), button.mapToGlobal(outside).toPointF(),
                           Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(button, move)
        QTest.mouseRelease(button, Qt.LeftButton, pos=outside)
        key(QEvent.KeyPress, Qt.Key_F6)
        key(QEvent.KeyRelease, Qt.Key_F6, True)
        key(QEvent.KeyPress, Qt.Key_F6, True)
        key(QEvent.KeyPress, Qt.Key_F7)
        key(QEvent.KeyRelease, Qt.Key_F6)
        self.assertEqual(len(router.held), 1)
        # A release delivered after a busy GUI turn cancels the overdue timer.
        time.sleep(.33)
        key(QEvent.KeyRelease, Qt.Key_F7)
        key(QEvent.KeyPress, Qt.Key_F6)
        w.eventFilter(w, QEvent(QEvent.WindowDeactivate))
        self.assertFalse(router.held)
        QTest.qWait(400)
        self.wait(lambda: not w.prep_controller.admission_pending)
        job, = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual([op['value'] for op in job['operations']], [w.player_bar.grid_nudge_ms()] * 3)
        self.assertEqual(len({op['id'] for op in job['operations']}), 3)
        self.assertEqual(w.player_bar.wave._beat_times, [row[1] for row in job['grid']])

    def test_restored_tempo_error_then_hot_cue_keyboard_nudge_and_bar_start(self):
        job = self._restore_double()
        w = self.window
        if w.player_bar.quantize_enabled:
            QTest.mouseClick(w.quantize_btn, Qt.LeftButton)
        slot = w.player_bar.cue_panel.hot_slots[0]
        self.assertTrue(slot.isEnabled(), w.player_bar.cue_panel._edit_reason)
        QTest.mouseClick(slot, Qt.LeftButton)
        release = w._dispatch_keyboard_action('grid.left')
        release()
        w.player_bar.wave._position_ms = 0
        QTest.mouseClick(w.grid_edit_buttons[0], Qt.LeftButton)
        self.wait(lambda: not w.prep_controller.admission_pending)
        pending, = read_state(self.repository.path)['settings'][prep_edits.KEY]
        self.assertEqual(pending['prepared'], job['prepared'])
        self.assertEqual([op['operation'] for op in pending['operations']], ['double','add','shift','downbeat'])
        self.assertFalse(pending['error'])
        self.settle()
        self.assert_unrelated_preserved({'djmdContent','agentRegistry','contentFile','contentCue','djmdCue'})
        self.close_window()
        self.repository = StateRepository(self.root/'app/library.json')
        self.open_window()
        native = grid.read_grid(self.dat_path.read_bytes())
        self.assertEqual(native[0], grid.Beat(1, 18000, 0))
        self.assertEqual([[b.number,b.time_ms,b.tempo/100] for b in native], pending['grid'])
        self.assertEqual(self.window.player_bar.wave._beat_times, [b.time_ms for b in native])
        self.assertEqual(self.window.player_bar.cue_panel._cues['hot'][0]['position_ms'], 0)

    def test_spaced_grid_edits_retire_only_new_acknowledged_baselines(self):
        from contextlib import contextmanager
        w = self.window
        captured = []
        from soundbox import native_baseline
        from soundbox.native_ack import pending_acks
        original = native_baseline.encrypted_backup
        root = w.tag_controller._write_root(w.lib)
        # This generated library was attached directly instead of through the startup reader.
        w._rekordbox_source_verified = True

        @contextmanager
        def measure(*args, **kwargs):
            with original(*args, **kwargs) as baseline:
                captured.append(baseline.stat().st_size)
                yield baseline

        step = w.player_bar.grid_nudge_ms()
        with mock.patch.object(native_baseline, 'encrypted_backup', measure):
            for index in range(6):
                if index == 3:
                    (root/'baseline.db').write_bytes(b'damaged disposable legacy baseline')
                elif index == 4:
                    replacement = root/'other-baseline.db'
                    replacement.write_bytes((root/'baseline.db').read_bytes())
                    replacement.replace(root/'baseline.db')
                elif index == 5:
                    # The same database bytes at the same path still have a new file owner.
                    replacement = self.source.with_suffix('.replacement')
                    replacement.write_bytes(self.source.read_bytes())
                    replacement.replace(self.source)
                QTest.mouseClick(w.grid_edit_buttons[2], Qt.LeftButton)
                self.wait(lambda: not w.prep_controller.admission_pending)
                self.settle()
                self.wait(lambda: not pending_acks(self.repository))
                self.assertEqual(list((root/'baselines').iterdir()), [])
                self.assertEqual(list((root/'edit-results').iterdir()), [])
                self.assertEqual(len(captured), index + 1, captured)
                self.assertGreater(captured[-1], 0)
                rows = grid.read_grid(self.dat_path.read_bytes())
                self.assertEqual(rows[-1].time_ms, self.initial_rows[-1][1] + (index + 1) * step)
                if index >= 3:
                    self.assertEqual((root/'baseline.db').read_bytes(), b'damaged disposable legacy baseline')
        self.assert_unrelated_preserved({'djmdContent', 'agentRegistry', 'contentFile'})
        self.close_window()
        self.repository = StateRepository(self.root/'app/library.json')
        self.open_window()
        self.assertEqual(self.window.player_bar.wave._beat_times[-1], self.initial_rows[-1][1] + 6 * step)

    def test_retained_grid_store_cannot_outlive_grant_or_source(self):
        from dataclasses import replace
        w = self.window
        controller = w.grid_controller
        track = w.lib.tracks_by_id['logical-2']
        cached = controller._store_for(w.lib, track)
        self.assertIs(controller._store_for(w.lib, track), cached)
        permission = self.root/'app/rekordbox-grid-authority.json'
        permission.rename(permission.with_suffix('.revoked'))
        with self.assertRaisesRegex(RuntimeError, 'not enabled'):
            controller._store_for(w.lib, track)
        self.assertNotIn(cached, controller._stores.values())
        permission.with_suffix('.revoked').rename(permission)
        self.assertIsNot(controller._store_for(w.lib, track), cached)
        with self.assertRaisesRegex(RuntimeError, 'not enabled'):
            controller._store_for(replace(w.lib, source_library_id='different-library'), track)

    def test_nudge_buttons_restore_pickup_after_reopen_without_touching_cues(self):
        # The fixture starts on 4 at 600 ms. Move right past one beat at
        # 90 BPM, then reverse after a cold read of the added beat 3.
        self.window.player_bar.wave.set_zoom(32, emit=False)
        self.assertEqual(self.window.player_bar.grid_nudge_ms(), 50)
        for button, expected in (
            (2, [[3, 33, 90.0]] + [[n, ms + 100, bpm] for n, ms, bpm in self.initial_rows]),
            (1, self.initial_rows),
        ):
            self.window.player_bar.wave.set_zoom(32, emit=False)
            for _ in range(2):
                control = self.window.grid_edit_buttons[button]
                self.assertTrue(control.isEnabled())
                QTest.mouseClick(control, Qt.LeftButton)
            self.wait(lambda: not self.window.prep_controller.admission_pending)
            self.settle()
            actual = [[b.number, b.time_ms, b.tempo / 100] for b in grid.read_grid(self.dat_path.read_bytes())]
            self.assertEqual(actual, expected)
            self.assert_unrelated_preserved({'djmdContent', 'agentRegistry', 'contentFile'})
            self.close_window()
            self.repository = StateRepository(self.root / 'app/library.json')
            self.open_window()
            self.assertEqual(self.window.player_bar.wave._beat_times, [row[1] for row in expected])
            self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY], [])

    def test_rapid_grid_controls_overlap_real_cue_write_and_reopen_preserves_both(self):
        window=self.window
        if window.player_bar.quantize_enabled:
            QTest.mouseClick(window.quantize_btn,Qt.LeftButton)
        self.assertFalse(window.player_bar.quantize_enabled)
        step=window.player_bar.grid_nudge_ms()
        for button in (1,1,2,1):
            self.assertTrue(window.grid_edit_buttons[button].isEnabled())
            QTest.mouseClick(window.grid_edit_buttons[button],Qt.LeftButton)
        window._sync_cue_editing()
        slot=window.player_bar.cue_panel.hot_slots[0]
        self.assertTrue(slot.isEnabled(),(window.tag_controller.cue_reason('logical-2'),window.player_bar.cue_panel._edit_reason,window.player_bar.cue_panel._loaded))
        QTest.mouseClick(slot,Qt.LeftButton)
        self.wait(lambda:not window.prep_controller.admission_pending)
        self.settle()
        expected=[[number,position-2*step,bpm] for number,position,bpm in self.initial_rows]
        actual=[[beat.number,beat.time_ms,beat.tempo/100] for beat in grid.read_grid(self.dat_path.read_bytes())]
        self.assertEqual(actual,expected)
        conn=writer._connect(self.source,readonly=True)
        try:
            self.assertEqual(conn.execute("SELECT Kind,InMsec FROM djmdCue WHERE ContentID='2'").fetchall(),[(1,0)])
        finally:
            conn.close()
        self.assert_unrelated_preserved({'djmdContent','agentRegistry','djmdCue','contentCue'})
        self.close_window()
        self.repository=StateRepository(self.root/'app/library.json')
        self.open_window()
        self.assertEqual(self.window.player_bar.wave._beat_times,[row[1] for row in expected])
        self.assertEqual(self.window.player_bar.cue_panel._cues['hot'][0]['position_ms'],0)
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY],[])

    def test_failed_canonical_ack_retries_actual_committed_native_result_once(self):
        window=self.window
        recovery=window.tag_controller._write_root(window.lib)
        failed=[]
        def guard(original):
            def commit(*args,**kwargs):
                if (recovery/'current-grid.json').is_file() and not failed:
                    failed.append(True)
                    raise OSError('Injected durable ACK storage failure')
                return original(*args,**kwargs)
            return commit
        with mock.patch.object(self.repository,'commit_patch',guard(self.repository.commit_patch)), \
             mock.patch.object(self.repository,'commit_prep_record_update',guard(self.repository.commit_prep_record_update)):
            field=window.bpm_value
            field.setFocus()
            field.selectAll()
            QTest.keyClicks(field,'120.00')
            QTest.keyClick(field,Qt.Key_Return)
            self.wait(lambda:bool(failed) and not window.prep_controller.busy,pump=True)
        self.assertEqual(failed,[True])
        self.assertTrue(read_state(self.repository.path)['settings'][prep_edits.KEY])
        native=self.dat_path.read_bytes()
        conn=writer._connect(self.source,readonly=True)
        try:
            committed=writer._state(conn)
            self.assertEqual(conn.execute("SELECT BPM FROM djmdContent WHERE ID='2'").fetchone(),(12000,))
        finally:
            conn.close()
        window.prep_controller.retry()
        self.wait(lambda:not window.prep_controller.state_lane.failed,pump=True)
        window.prep_controller.retry()
        self.settle()
        conn=writer._connect(self.source,readonly=True)
        try:
            self.assertEqual(writer._state(conn),committed)
        finally:
            conn.close()
        self.assertEqual(self.dat_path.read_bytes(),native)
        self.assert_unrelated_preserved({'djmdContent','agentRegistry','contentFile'})
        self.close_window()
        self.repository=StateRepository(self.root/'app/library.json')
        self.open_window()
        self.assertEqual(self.window.bpm_value.text(),'120.00')
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY],[])

    def test_fractional_halves_reopen_and_inverse_doubles_keep_native_grid_and_cues(self):
        tid = 'logical-2'
        original = self.window.prep_controller.cue_rows(tid)
        self.assertTrue(self.window._edit_grid('bpm', 14397, track_id=tid))
        for action in ('halve', 'shift', 'halve', 'halve'):
            self.assertTrue(self.window._edit_grid(action, 1 if action == 'shift' else 0, track_id=tid))
        self.settle()
        saved = grid.read_grid(self.dat_path.read_bytes())
        self.assertEqual({b.tempo for b in saved}, {1799})
        self.close_window()
        self.repository = StateRepository(self.root/'app/library.json')
        self.open_window()
        self.assertTrue(self.window._edit_grid('shift', -1, track_id=tid))
        for tempo in (3599, 7198, 14397):
            QTest.mouseClick(self.window.grid_edit_buttons[3], Qt.LeftButton)
            rows, bpm = self.window.prep_controller.grid_view(tid)
            self.assertEqual(bpm, tempo / 100)
            self.assertEqual({row[2] for row in rows}, {tempo / 100})
        self.settle()
        final = grid.read_grid(self.dat_path.read_bytes())
        self.assertTrue({b.time_ms - 1 for b in saved}.issubset({b.time_ms for b in final}))
        self.assertEqual({b.tempo for b in final}, {14397})
        snapshot = cue_store.PilotCueStore(self.cue_authority, self.root/'readback').snapshot()
        self.assertEqual(snapshot.track['BPM'], 14397)
        self.assertEqual(self.window.prep_controller.cue_rows(tid), original)

    def test_grid_buttons_manual_bpm_real_native_ack_and_reopened_window_agree(self):
        window=self.window
        self.assertTrue(window.grid_edit_buttons[1].isEnabled())
        QTest.mouseClick(window.grid_edit_buttons[1],Qt.LeftButton)
        QTest.mouseClick(window.grid_edit_buttons[2],Qt.LeftButton)
        self.wait(lambda:not window.prep_controller.admission_pending)
        self.settle()
        self.assertEqual([[beat.number,beat.time_ms,beat.tempo/100] for beat in grid.read_grid(self.dat_path.read_bytes())],
                         self.initial_rows)
        field=window.bpm_value
        self.assertFalse(field.isReadOnly())
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field,'120.00')
        QTest.keyClick(field,Qt.Key_Return)
        self.settle()
        rows=grid.read_grid(self.dat_path.read_bytes())
        self.assertEqual(rows[0],grid.Beat(4,12000,600))
        self.assertTrue(all(row.tempo==12000 for row in rows))
        conn=writer._connect(self.source,readonly=True)
        try:
            self.assertEqual(conn.execute("SELECT BPM FROM djmdContent WHERE ID='2'").fetchone(),(12000,))
            self.assertEqual(conn.execute('SELECT Hash,Size FROM contentFile').fetchone(),
                (hashlib.md5(self.dat_path.read_bytes()).hexdigest(),len(self.dat_path.read_bytes())))
        finally:
            conn.close()
        self.assert_unrelated_preserved({'djmdContent','agentRegistry','contentFile'})
        self.close_window()
        self.repository=StateRepository(self.root/'app/library.json')
        self.open_window()
        self.assertEqual(self.window.bpm_value.text(),'120.00')
        self.assertEqual(self.window.player_bar.wave._beat_times,[row.time_ms for row in rows])
        self.assertEqual(read_state(self.repository.path)['settings'][prep_edits.KEY],[])


class FirstFramePrep(unittest.TestCase):
    def cold_launch(self, *, navigation=False):
        import subprocess
        from scripts.check_tests import qt_test_python_command
        from tests.support.first_frame_prep import seed, untouched

        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='first-frame-prep-'))).resolve()
        paths = seed(root, navigation=navigation)
        before = untouched(root, paths)
        command = qt_test_python_command(
            'from pathlib import Path; import sys; from tests.support.first_frame_prep import run, switching; '
            'print(run(Path(sys.argv[1]), switching, count=3) if sys.argv[2]=="switch" else run(Path(sys.argv[1])))',
            root, 'switch' if navigation else 'quantized', platform='cocoa')
        output = subprocess.run(command, capture_output=True, text=True, timeout=45)
        self.assertEqual(output.returncode, 0, output.stdout + output.stderr)
        self.assertEqual(untouched(root, paths), before)
        self.assertFalse(StateRepository(root / 'app/library.json').load()['settings'][prep_edits.KEY])
        conn = writer._connect(root / 'source/master.db', readonly=True)
        try:
            cues = conn.execute("SELECT Kind,InMsec FROM djmdCue WHERE ContentID='1' ORDER BY Kind").fetchall()
        finally:
            conn.close()
        beats = [b.time_ms for b in grid.read_grid(paths[0][1].read_bytes())]
        return beats, cues, output.stdout

    def test_quantized_hot_cues_use_pending_grid_before_next_load(self):
        beats, cues, _ = self.cold_launch()
        self.assertEqual(beats, [ms + 30 for ms in range(100, 31000, 400)])
        self.assertEqual(cues, [(1, 130), (2, 25730)])

    def test_late_releases_and_waves_cannot_retarget_held_nudges(self):
        beats, cues, log = self.cold_launch(navigation=True)
        count = int(log.splitlines()[-1])
        self.assertGreaterEqual(count, 2)
        self.assertEqual(beats, [ms + 10 * count for ms in range(100, 31000, 400)])
        self.assertEqual(cues, [(1, 1000)])

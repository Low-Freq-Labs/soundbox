"""Mixed domains on one encrypted TEMP source and the real shared worker lane.

Metadata uses its desktop admission/readback/canonical ACK/retirement pipeline.
Cue/grid operations use qualified stores on TagEditController's source lane;
this does not exercise MainWindow prep admission or player previews.
"""
from dataclasses import asdict
import hashlib
import json
import random
import struct
import unittest
from unittest import mock
from uuid import uuid4

from desktop.metadata_controller import ACKS, KEY, MetadataController
from soundbox import rekordbox_cue_store as cues, rekordbox_cues
from soundbox import rekordbox_db, rekordbox_grid_store as grids, rekordbox_tags
from soundbox import rekordbox_metadata_field_store as native, rekordbox_metadata_store
from soundbox import rekordbox_ordinary_scalar as scalar
from soundbox import rekordbox_ordinary_related as related
from soundbox import rekordbox_ordinary_text as text
from soundbox.native_ack import pending_acks
from soundbox.native_edit_ack import edit_acks, retire_native_ack
from soundbox.prep_edits import KEY as PREP_QUEUE
from soundbox.rekordbox_analysis_store import shared_root
from soundbox.rekordbox_grid import AnalysisImage, Beat, GridEdit, read_grid, transform_grid
from soundbox.rekordbox_write import _connect
from soundbox.state_repository import read_state
from tests import test_metadata_batch as metadata_fixture
from tests.test_rekordbox_grid import container, content_file, primary, section


class MixedTrackNativeWrites(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        metadata_fixture.MetadataBatch.setUpClass()

    def setUp(self):
        self.case = metadata_fixture.MetadataBatch()
        self.case.canonical_data = True
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.choose_manual_mode('original')
        self.case.controller.stop()
        self.w = self.case.w
        self.tags = self.case.tags
        self.source = self.w.lib.source
        self.uuid = self.w.lib.tracks_by_id['1'].source_uuid
        analysis = f'/PIONEER/USBANLZ/{self.uuid[:3]}/{self.uuid[3:]}/ANLZ0000.DAT'
        self.dat_path = self.source.parent / 'share' / analysis.lstrip('/')
        self.dat_path.parent.mkdir(parents=True)
        self.dat = primary(tuple(Beat((index + 3) % 4 + 1, 9000, 39 + index * 2000 // 3)
                                 for index in range(252)))
        self.ext = container(section(b'PQT2', bytes.fromhex('000000000100000200000000')
                                     + bytes(16) + struct.pack('>IIII', 3, 123, 0, 0) + bytes(6), 56),
                             section(b'PCOB', b'preserve opaque analysis cues'),
                             section(b'PWV3', struct.pack('>III', 1, 25143, 0x960000) + bytes(25143), 24))
        self.dat_path.write_bytes(self.dat)
        self.ext_path = self.dat_path.with_suffix('.EXT')
        self.ext_path.write_bytes(self.ext)
        self.extra_path = self.dat_path.with_suffix('.2EX')
        self.extra_path.write_bytes(b'preserve independent 2EX companion')
        connection = _connect(self.source)
        try:
            connection.execute("UPDATE djmdCue SET ContentID='2',ContentUUID=? WHERE ContentID='1'",
                               (self.w.lib.tracks_by_id['2'].source_uuid,))
            connection.execute("UPDATE djmdContent SET AnalysisDataPath=?,BPM=9000,Analysed=105,"
                "AnalysisUpdated='2',TrackInfoUpdated='2',CueUpdated='0',Length=168,FileType=11,"
                "Commnt='Original comment',ReleaseYear=0,Rating=0,KeyID='700',ColorID='5',"
                "GenreID='',LabelID='',AlbumID='',ArtistID='' WHERE ID='1'", (analysis,))
            for table, identity, name in [('djmdArtist', '501', 'Mixed artist'),
                    ('djmdAlbum', '502', 'Mixed album'), ('djmdGenre', '503', 'Mixed genre'),
                    ('djmdLabel', '504', 'Mixed label')]:
                values = dict(ID=identity, Name=name, UUID=f'00000000-0000-4000-8000-{int(identity):012d}',
                    rb_data_status=0, rb_local_data_status=0, rb_local_deleted=0, rb_local_synced=0,
                    usn=None, rb_local_usn=40, created_at='2026-11-17 01:02:03.000 +00:00',
                    updated_at='2026-11-17 01:02:03.000 +00:00')
                if table == 'djmdAlbum':
                    values.update(AlbumArtistID='', ImagePath=None, Compilation=0, SearchStr=None)
                self.insert(connection, table, values)
            for identity, name in [('700', 'Am'), ('701', 'Em')]:
                self.insert(connection, 'djmdKey', dict(ID=identity, ScaleName=name, Seq=int(identity),
                    UUID='key-' + identity, rb_local_deleted=0))
            for identity, name in [('5', 'Green'), ('7', 'Blue')]:
                self.insert(connection, 'djmdColor', dict(ID=identity, Commnt=name, ColorCode=int(identity),
                    SortKey=int(identity), UUID='color-' + identity, rb_local_deleted=0))
            track = self.rows(connection, 'djmdContent', " WHERE ID='1'")[0]
            file = content_file(track, self.dat, str(self.dat_path))
            if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='contentFile'").fetchone():
                connection.execute('CREATE TABLE contentFile (' + ','.join('"' + key + '"' for key in file) + ')')
            self.insert(connection, 'contentFile', file)
            self.schema = rekordbox_tags._schema(connection)
        finally:
            connection.close()
        self.enterContext(mock.patch.object(rekordbox_tags, '_assert_closed'))
        self.enterContext(mock.patch.object(rekordbox_tags, '_installed_version', return_value=rekordbox_tags.NATIVE_VERSION))
        self.w.lib = rekordbox_db.load_live(self.source, resolve_media_paths=False)
        self.tags.lib = self.w.lib
        mapping = {**dict.fromkeys(scalar.FIELDS, scalar.PROFILE),
                   **dict.fromkeys(related.FIELDS, related.PROFILE),
                   **dict.fromkeys(text.FIELDS, text.PROFILE)}
        def factory(lib, field, *, profile):
            authority = native.FieldAuthority(str(lib.source), lib.source_library_id, self.schema,
                field, profile, True, format=native.profile_formats(profile)[2])
            return native.SourceMetadataFieldStore(authority, self.tags.data_root, require_queue=True)
        self.controller = MetadataController(self.w, loader=self.case.controller.loader,
                                             field_store_factory=lambda *_: None)
        route = self.controller.whole_saves
        route.profile_factory = factory
        route.profile_capabilities = lambda _lib: {(name, profile): None for name, profile in mapping.items()}
        route.profile_selector = lambda _lib, _track, names, _capabilities: {name: mapping[name] for name in names}
        self.case.controller = self.controller
        self.w.metadata_controller = self.controller
        self.w._save_state()
        self.root = shared_root(self.tags.data_root, self.source, self.w.lib.source_library_id)
        authority = grids.GridWriteAuthority(str(self.source), self.w.lib.source_library_id,
            self.schema, '1', track_uuid=self.uuid, manual_bpm_accepted=True)
        self.grid = grids.PilotGridStore(authority, self.root)
        self.cue = cues.PilotCueStore(cues.CueWriteAuthority(str(self.source),
            self.w.lib.source_library_id, self.schema, '1'), self.root)
        self.before = self.database_state()
        self.expected_dat, self.expected_ext = self.dat, self.ext
        self.expected_file_dat = self.dat

    @staticmethod
    def insert(connection, table, values):
        connection.execute('INSERT INTO "' + table + '" (' + ','.join('"' + key + '"' for key in values)
            + ') VALUES (' + ','.join('?' for _ in values) + ')', tuple(values.values()))

    @staticmethod
    def rows(connection, table, clause=''):
        names = [row[1] for row in connection.execute('PRAGMA table_info("' + table + '")')]
        return [dict(zip(names, row, strict=True)) for row in connection.execute('SELECT * FROM "' + table + '"' + clause)]

    def database_state(self):
        connection = _connect(self.source, readonly=True)
        try:
            tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            return {table: self.rows(connection, table) for table in tables}
        finally:
            connection.close()

    def target(self):
        return next(row for row in self.database_state()['djmdContent'] if row['ID'] == '1')

    def counter(self):
        return next(row['int_1'] for row in self.database_state()['agentRegistry']
                    if row['registry_id'] == 'localUpdateCount')

    def apply_prepared(self, store, kind, edit):
        # Exercise the persisted head and ACK boundary on the same canonical
        # repository as metadata. The player gesture is outside this fixture.
        repository = self.w._state_repository
        operation = str(uuid4())
        request = json.loads(json.dumps(asdict(edit)))
        library_id = store.authority.library_id
        job = dict(source=str(self.source), library_id=library_id,
                   operations=[dict(id=operation, kind=kind)],
                   prepared=dict(operation_id=operation, kind=kind, request=request))
        key = ('settings', PREP_QUEUE)
        self.assertFalse(read_state(repository.path)['settings'].get(PREP_QUEUE))
        repository.commit_patch(repository.prepare_patch({key: [job]}))
        self.assertEqual(read_state(repository.path)['settings'][PREP_QUEUE], [job])
        result = store.apply(edit)
        ticket, = edit_acks(self.root, self.source, library_id, request, queue_id=operation, kind=kind)
        repository.commit_patch(repository.prepare_patch({key: []}), native_acks=(ticket,))
        self.assertEqual(read_state(repository.path)['settings'][PREP_QUEUE], [])
        self.assertIn(ticket, pending_acks(repository))
        retire_native_ack(repository, ticket)
        self.assertNotIn(ticket, pending_acks(repository))
        return result

    def prep_turn(self, callback):
        result = []
        self.assertFalse(self.tags.owned)
        self.assertTrue(self.tags.run_prep_job(callback, result.append))
        self.case.wait(lambda: bool(result) and not self.tags.owner.pending)
        self.assertFalse(result[0].error, result[0].error)
        self.assertTrue(result[0].result)
        self.w.lib = self.case.reader.read_metadata(self.w.lib)
        self.tags.lib = self.w.lib
        self.assertFalse((self.root / 'transaction.json').exists())

    def retire_metadata(self):
        # This fixture has no MainWindow retirement dispatcher.
        repository = self.w._state_repository
        ticket, = pending_acks(repository)
        self.assertEqual(ticket.domain, 'metadata')
        rekordbox_metadata_store.retire_native_ack(repository, ticket)
        self.assertFalse(pending_acks(repository))

    def metadata_turn(self, field, value):
        before = self.counter()
        album_context = field == 'artist' and bool(self.target()['AlbumID'])
        self.assertTrue(self.case.enqueue_durable('1', {field: value}))
        self.case.wait(self.case.manual_idle)
        self.assertEqual(self.counter() - before, 3 if album_context else 2)
        self.assertFalse(self.controller.pending)
        self.assertFalse(self.w.settings.get(ACKS))
        self.retire_metadata()
        self.tags.lib = self.w.lib

    def grid_turn(self, operation, value):
        self.expected_dat, self.expected_ext = transform_grid(
            self.expected_dat, self.expected_ext, operation, value)
        if operation == 'bpm':self.expected_file_dat = self.expected_dat
        before = self.counter()
        def work():
            snapshot = self.grid.snapshot()
            edit = GridEdit('1', self.uuid, snapshot.revision, operation, value)
            return self.apply_prepared(self.grid, 'grid', edit)
        self.prep_turn(work)
        self.assertEqual(self.counter() - before, 4 if operation == 'bpm' else 2 if operation in ('double', 'halve') else 0)
        self.assertEqual(self.dat_path.read_bytes(), self.expected_dat)
        self.assertEqual(self.ext_path.read_bytes(), self.expected_ext)

    def cue_turn(self, page, slot, position):
        before = self.counter()
        def work():
            snapshot = self.cue.snapshot()
            selected = sum(row['Kind'] == 0 for row in snapshot.cues) if page == 'memory' else slot
            edit = rekordbox_cues.CueEdit('1', self.uuid, snapshot.revision, page, selected, 'add', position)
            return self.apply_prepared(self.cue, 'cue', edit)
        self.prep_turn(work)
        self.assertEqual(self.counter() - before, 2)

    def delete_cue(self, page, slot):
        before = self.counter()
        def work():
            snapshot = self.cue.snapshot()
            selected = rekordbox_cues.cue_at_slot(snapshot, page, slot)
            edit = rekordbox_cues.CueEdit('1', self.uuid, snapshot.revision,
                                          page, slot, 'delete', None, selected['ID'], selected['UUID'])
            return self.apply_prepared(self.cue, 'cue', edit)
        self.prep_turn(work)
        self.assertEqual(self.counter() - before, 2)

    def assert_preserved(self):
        after = self.database_state()
        permitted = {'djmdContent', 'agentRegistry', 'djmdCue', 'contentCue', 'contentFile', 'djmdAlbum'}
        self.assertEqual(set(after), set(self.before))
        for table in after:
            if table not in permitted:
                self.assertEqual(after[table], self.before[table], table)
        for table, predicate in [('djmdContent', lambda row: row['ID'] != '1'),
                ('djmdCue', lambda row: row['ContentID'] != '1'),
                ('contentCue', lambda row: row['ContentID'] != '1'),
                ('agentRegistry', lambda row: row['registry_id'] != 'localUpdateCount'),
                ('contentFile', lambda row: row['ContentID'] != '1')]:
            self.assertEqual([row for row in after[table] if predicate(row)],
                             [row for row in self.before[table] if predicate(row)], table)
        for original in self.before['djmdAlbum']:
            current = next(row for row in after['djmdAlbum'] if row['ID'] == original['ID'])
            self.assertEqual({key: value for key, value in current.items() if key not in ('rb_local_usn', 'updated_at')},
                             {key: value for key, value in original.items() if key not in ('rb_local_usn', 'updated_at')})
        target_before = next(row for row in self.before['djmdContent'] if row['ID'] == '1')
        target_after = next(row for row in after['djmdContent'] if row['ID'] == '1')
        editable = {'Title', 'ArtistID', 'AlbumID', 'GenreID', 'LabelID', 'ReleaseYear', 'Commnt',
                    'Rating', 'KeyID', 'ColorID', 'BPM', 'TrackInfoUpdated', 'AnalysisUpdated',
                    'CueUpdated', 'rb_local_usn', 'updated_at'}
        self.assertEqual({key: value for key, value in target_after.items() if key not in editable},
                         {key: value for key, value in target_before.items() if key not in editable})
        for table, mutable in [('agentRegistry', {'int_1'}),
                               ('contentFile', {'Hash', 'Size', 'rb_local_usn', 'updated_at'})]:
            for original in self.before[table]:
                key = 'registry_id' if table == 'agentRegistry' else 'ID'
                current = next(row for row in after[table] if row[key] == original[key])
                self.assertEqual({name: value for name, value in current.items() if name not in mutable},
                                 {name: value for name, value in original.items() if name not in mutable}, table)
        self.assertEqual(self.extra_path.read_bytes(), b'preserve independent 2EX companion')
        self.assertEqual(self.source.with_name('masterPlaylists6.xml').read_bytes(), b'<opaque preserved="yes"/>')
        for raw, current, mutable in [(self.dat, self.dat_path.read_bytes(), b'PQTZ'),
                                      (self.ext, self.ext_path.read_bytes(), b'PQT2')]:
            original_sections = [item.raw for item in AnalysisImage.parse(raw).sections if item.kind != mutable]
            current_sections = [item.raw for item in AnalysisImage.parse(current).sections if item.kind != mutable]
            self.assertEqual(current_sections, original_sections)
        self.assertFalse((self.root / 'transaction.json').exists())
        self.assertFalse((self.root / 'grid-transaction').exists())
        self.assertFalse(self.controller.pending)
        self.assertFalse(self.w.settings.get(ACKS))

    def test_shuffled_shared_source_domains_preserve_exact_values_counters_and_companions(self):
        metadata = dict(title='Mixed title', artist='Mixed artist', album='Mixed album', genre='Mixed genre',
                        label='Mixed label', year='2026', comments='Mixed comment', rating='4', key='701', color='7')
        actions = [('metadata', field, value) for field, value in metadata.items()]
        actions += [('grid', action, value) for action, value in
                    [('shift', 1), ('shift', -1), ('downbeat', 10009), ('double', 0), ('halve', 0), ('bpm', 9100)]]
        actions += [('cue', 'hot', slot, 1000 + slot * 500) for slot in range(8)]
        actions += [('cue', 'memory', slot, slot * 750) for slot in range(8)]
        random.Random(195).shuffle(actions)
        for action in actions:
            with self.subTest(action=action):
                if action[0] == 'metadata':self.metadata_turn(*action[1:])
                elif action[0] == 'grid':self.grid_turn(*action[1:])
                else:self.cue_turn(*action[1:])
        self.delete_cue('hot', 7)
        self.cue_turn('hot', 7, 4500)
        self.delete_cue('memory', 3)
        self.cue_turn('memory', 7, 2250)
        target = self.target()
        for column, value in dict(Title='Mixed title', ArtistID='501', AlbumID='502', GenreID='503', LabelID='504',
                ReleaseYear=2026, Commnt='Mixed comment', Rating=4, KeyID='701', ColorID='7',
                TrackInfoUpdated='15', AnalysisUpdated='3', CueUpdated='20').items():
            self.assertEqual(target[column], value, column)
        self.assertEqual(target['BPM'], read_grid(self.expected_dat)[0].tempo)
        snapshot = self.cue.snapshot()
        for slot in range(8):
            self.assertEqual(rekordbox_cues.cue_at_slot(snapshot, 'hot', slot)['InMsec'], 1000 + slot * 500)
            self.assertEqual(rekordbox_cues.cue_at_slot(snapshot, 'memory', slot)['InMsec'], slot * 750)
        file = self.grid.snapshot().content_file
        self.assertEqual((file['Hash'], file['Size']),
                         (hashlib.md5(self.expected_file_dat).hexdigest(), len(self.expected_file_dat)))
        self.assert_preserved()

    def test_metadata_commit_failed_ack_replays_after_cue_grid_interleaving_without_second_source_step(self):
        self.cue_turn('hot', 7, 5000)
        self.grid_turn('double', 0)
        before = self.counter()
        repository = self.w._state_repository
        original = repository.commit_patch
        failures = []
        def fail_ack(patch, **kwargs):
            replacements, _ = patch.edits()
            if replacements.get(('settings', KEY)) == [] and not failures:
                failures.append(True)
                raise OSError('Generated mixed-source ACK storage failure')
            return original(patch, **kwargs)
        with mock.patch.object(repository, 'commit_patch', side_effect=fail_ack):
            self.assertTrue(self.case.enqueue_durable('1', {'comments': 'Committed once'}))
            self.case.wait(lambda: bool(self.controller._state_commit_error))
        self.assertEqual(self.counter(), before + 2)
        saved = read_state(repository.path)['settings'][KEY][0]['request']
        self.assertEqual(saved['cursor'], 0)
        self.assertEqual(self.target()['Commnt'], 'Committed once')
        self.assertEqual(self.cue.snapshot().cues[0]['InMsec'], 5000)
        self.assertEqual(self.dat_path.read_bytes(), self.expected_dat)
        self.assertTrue(self.controller.retry())
        self.case.wait(self.case.manual_idle)
        self.assertEqual(self.counter(), before + 2, 'Canonical ACK replay repeated a native mutation')
        self.retire_metadata()
        self.grid_turn('bpm', 9100)
        self.cue_turn('memory', 0, 0)
        self.assertEqual(self.target()['Commnt'], 'Committed once')
        self.assertEqual(self.cue.snapshot().track['CueUpdated'], '2')
        self.assert_preserved()

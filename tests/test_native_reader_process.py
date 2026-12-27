"""Fresh encrypted TEMP source observations through the production helper."""
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import marshal
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from sqlalchemy import String, DateTime, Float, MetaData
from sqlalchemy.dialects.sqlite import dialect
from sqlalchemy.schema import CreateTable
from pyrekordbox.db6 import tables

from soundbox import rekordbox_db, library_codec
from soundbox.library import Library, Playlist, Track
from soundbox.native_reader_process import NativeReaderProcess
from tests.support.native_fixture_reader import fixture_readers
from soundbox.rekordbox_write import _connect
from soundbox.worker_protocol import ProtocolError
from soundbox.worker_protocol import FRAME_BYTES


def fixture(path, *, nullable_content=()):
    connection = _connect(path, create=True)
    try:
        schema=tables.Base.metadata
        if nullable_content:
            # This generated edge-case source must admit actual SQL NULLs.
            # Clone the schema so no other fixture's constraints are changed.
            schema=MetaData()
            for table in tables.Base.metadata.sorted_tables:table.to_metadata(schema)
            for name in nullable_content:schema.tables['djmdContent'].columns[name].nullable=True
        for table in schema.sorted_tables:
            connection.execute(str(CreateTable(table).compile(dialect=dialect())))
        def insert(table, **values):
            row = {}
            for column in table.__table__.columns:
                if isinstance(column.type, (DateTime, tables.DateTime)):value = '2026-11-17 01:02:03.000 +00:00'
                elif isinstance(column.type, String):value = ''
                elif isinstance(column.type, Float):value = 0.
                else:value = 0
                row[column.name] = value
            row.update(values)
            columns = ','.join('"' + key + '"' for key in row)
            connection.execute(f'INSERT INTO "{table.__tablename__}" ({columns}) VALUES ({",".join("?" for _ in row)})', list(row.values()))
        insert(tables.DjmdProperty, DBID='123', DBVersion='6000')
        insert(tables.DjmdContent, ID='1', UUID='00000000-0000-4000-8000-000000000001',
            Title='日本語 - Song', ArtistID='', FolderPath='/generated/raw.wav', FileNameL='raw.wav',
            BPM=15500, Length=60, FileType=11, FileSize=100, Analysed=105)
        insert(tables.DjmdPlaylist, ID='2', UUID='00000000-0000-4000-8000-000000000002',
            Name='Manual', ParentID='root', Attribute=0, Seq=1)
        for index in (1, 2):
            insert(tables.DjmdSongPlaylist, ID='member-' + str(index), UUID='member-uuid-' + str(index),
                PlaylistID='2', ContentID='1', TrackNo=index)
        insert(tables.DjmdMyTag, ID='10', UUID='category-uuid', Name='Genre', Attribute=1, ParentID='root')
        insert(tables.DjmdMyTag, ID='11', UUID='tag-uuid', Name='Tag', Attribute=0, ParentID='10')
        insert(tables.DjmdSongMyTag, ID='assignment', UUID='assignment-uuid', MyTagID='11', ContentID='1')
        insert(tables.DjmdCue, ID='cue', UUID='cue-uuid', ContentID='1', ContentUUID='00000000-0000-4000-8000-000000000001',
            Kind=1, InMsec=24000, OutMsec=-1, Comment='Retain exact cue')
    finally:connection.close()


class NativeReaderProcessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / 'master.db'
        fixture(self.source)
        create_reader = self.enterContext(fixture_readers(self.root, self.source))
        self.reader = create_reader(self.root)
        self.addCleanup(self.reader.close)

    def test_first_launch_preview_reads_real_encrypted_source_without_media_resolution(self):
        before = sha256(self.source.read_bytes()).hexdigest()
        expected = rekordbox_db.load_live(self.source, resolve_media_paths=False)
        with mock.patch.object(rekordbox_db, 'load_live', side_effect=AssertionError('No parent fallback')):
            actual = self.reader.read_preview(self.source)
        self.assertEqual(asdict(actual), asdict(expected))
        self.assertEqual(sha256(self.source.read_bytes()).hexdigest(), before)
        self.assertEqual(actual.source_library_id, '123')
        self.assertEqual(actual.tracks_by_id['1'].name, '日本語 - Song')
        self.assertFalse(list(self.root.glob('*authority*')))

    def previous(self):
        track = Track('logical', 'Old', '', 'file:///generated/canonical.wav',
            source_native_id='1', source_uuid='00000000-0000-4000-8000-000000000001',
            source_native_path='/generated/raw.wav')
        return Library({'logical': track}, [], self.source, source_kind='rekordbox-db', source_library_id='123')

    def test_default_helper_keeps_all_fresh_native_facts_and_exact_previous_canonical_scalars(self):
        before = sha256(self.source.read_bytes()).hexdigest()
        previous = self.previous()
        expected = rekordbox_db.load_metadata_readback(previous)
        self.reader.start()
        self.assertTrue(self.reader.available)
        with mock.patch.object(rekordbox_db, 'load_metadata_readback', side_effect=AssertionError('No parent reader fallback')):
            actual = self.reader.read_metadata(previous)
        self.assertEqual(asdict(actual), asdict(expected))
        self.assertEqual(actual.tracks_by_id['1'].location_uri, 'file:///generated/canonical.wav')
        self.assertEqual(actual.playlists[0].keys, ['1', '1'])
        self.assertTrue(actual.tracks_by_id['1'].source_cue_revision)
        self.assertTrue(actual.tracks_by_id['1'].source_cue_refs)
        self.assertEqual(actual.tracks_by_id['1'].source_tag_ids, ['11'])
        self.assertEqual(actual.source_tag_categories[0].category_id, '10')
        self.assertEqual(sha256(self.source.read_bytes()).hexdigest(), before)

    def test_each_read_observes_fresh_native_state_and_never_reuses_old_musical_arrays(self):
        previous = self.previous()
        first = self.reader.read_metadata(previous)
        connection = _connect(self.source)
        try:connection.execute("UPDATE djmdContent SET Title='New native title' WHERE ID='1'")
        finally:connection.close()
        second = self.reader.read_metadata(previous)
        self.assertEqual(second.tracks_by_id['1'].name, 'New native title')
        self.assertNotEqual(first.tracks_by_id['1'].name, second.tracks_by_id['1'].name)
        self.assertNotEqual(first.tracks_by_id['1'].source_cue_revision,
                            second.tracks_by_id['1'].source_cue_revision)
        self.assertEqual(second.tracks_by_id['1'].location_uri, first.tracks_by_id['1'].location_uri)
        self.assertIsNot(first.tracks_by_id['1'].source_cue_refs, second.tracks_by_id['1'].source_cue_refs)

    def test_ambiguous_or_unavailable_previous_identity_cannot_supply_a_canonical_alias(self):
        for unavailable in (False, True):
            with self.subTest(unavailable=unavailable):
                previous = self.previous()
                if unavailable:previous.source_binding_issues['logical'] = 'Historical binding unavailable'
                else:previous.tracks_by_id['different-dictionary-key'] = replace(previous.tracks_by_id['logical'], track_id='alias')
                actual = self.reader.read_metadata(previous)
                expected = rekordbox_db.load_metadata_readback(previous)
                self.assertEqual(asdict(actual), asdict(expected))
                self.assertEqual(actual.tracks_by_id['1'].location_uri, 'file://localhost/generated/raw.wav')

    def test_live_read_uses_the_same_reader_semantics_without_metadata_path_reuse(self):
        expected = rekordbox_db.load_live(self.source, retain_tracks={'123': {'1': 'uuid'}})
        actual = self.reader.read_live(self.source, retain_tracks={'123': {'1': 'uuid'}})
        self.assertEqual(asdict(actual), asdict(expected))

    def test_real_helper_preserves_large_native_records_headers_and_retained_inputs(self):
        # These are valid native strings, not cache records: the old fresh
        # reader accepted them without a cache-sized inventory ceiling.
        large = '日本語' * (FRAME_BYTES // 9 + 100)
        connection = _connect(self.source)
        try:
            connection.execute('UPDATE djmdProperty SET DBID=?', (large,))
            connection.execute('UPDATE djmdContent SET Title=? WHERE ID=?', (large, '1'))
            connection.execute('UPDATE djmdCue SET Comment=? WHERE ID=?', (large, 'cue'))
        finally:connection.close()
        previous = self.previous()
        previous.source_library_id = large
        previous.source_binding_issues['unrelated'] = large
        expected = rekordbox_db.load_metadata_readback(previous)
        self.assertGreater(len(marshal.dumps(library_codec.describe(expected))), FRAME_BYTES)
        self.assertTrue(any(len(marshal.dumps(rows)) > FRAME_BYTES
                            for _kind, _field, rows in library_codec.batches(expected)))
        before = sha256(self.source.read_bytes()).hexdigest()
        with mock.patch.object(rekordbox_db, 'load_metadata_readback',
                side_effect=AssertionError('No parent reader fallback')):
            actual = self.reader.read_metadata(previous)
        self.assertEqual(asdict(actual), asdict(expected))
        retained = {'native-library': {'retained-track': large}}
        self.assertGreater(len(marshal.dumps(retained)), FRAME_BYTES)
        expected_live = rekordbox_db.load_live(self.source, retain_tracks=retained)
        actual_live = self.reader.read_live(self.source, retain_tracks=retained)
        self.assertEqual(asdict(actual_live), asdict(expected_live))
        self.assertEqual(sha256(self.source.read_bytes()).hexdigest(), before)

    def test_failure_preserves_previous_library_and_never_runs_a_parent_fallback(self):
        previous = self.previous();before = deepcopy(asdict(previous))
        self.source.unlink()
        with mock.patch.object(rekordbox_db, 'load_metadata_readback', side_effect=AssertionError('No synchronous fallback')):
            with self.assertRaisesRegex(ProtocolError, 'pending changes are preserved'):
                self.reader.read_metadata(previous)
        self.assertEqual(asdict(previous), before)
        self.assertFalse(self.reader.available)

    def test_failed_read_retry_joins_old_process_then_freshly_recreates_reader_without_gui_fallback(self):
        previous = self.previous()
        first = self.reader.read_metadata(previous)
        old = self.reader.worker.process
        original = self.source.read_bytes()
        self.source.unlink()
        with self.assertRaises(ProtocolError):self.reader.read_metadata(previous)
        self.assertIs(self.reader.worker.process, old)
        self.source.write_bytes(original)
        with mock.patch.object(rekordbox_db, 'load_metadata_readback', side_effect=AssertionError('No parent fallback')):
            fresh = self.reader.read_metadata(previous)
        self.assertIsNot(self.reader.worker.process, old)
        self.assertIsNotNone(old.returncode)
        self.assertEqual(asdict(fresh), asdict(first))
        current = self.reader.worker.process
        self.reader.close()
        with self.assertRaises(ProtocolError):self.reader.read_metadata(previous)
        self.assertIs(self.reader.worker.process, current)

    def test_changed_native_library_id_is_attention_before_any_new_library_is_returned(self):
        previous = self.previous();before = deepcopy(asdict(previous))
        connection = _connect(self.source)
        try:connection.execute("UPDATE djmdProperty SET DBID='456'")
        finally:connection.close()
        with self.assertRaisesRegex(ProtocolError, 'source identity changed'):
            self.reader.read_metadata(previous)
        self.assertEqual(asdict(previous), before)


class FullLibraryWireFacts(unittest.TestCase):
    def test_nondefault_playlist_binding_visibility_and_nullable_cue_facts_survive(self):
        track = Track('record-id', 'Unicode 日本語', '', 'file:///never-open.wav',
            source_cues=None, source_tag_ids=[], source_cue_refs=[{'Kind': 17, 'opaque': None}],
            source_tag_times={'tag': 1.5}, source_cue_revision='revision',
            source_metadata_raw={'ReleaseYear':None,'Rating':0,'ColorID':'0','HotCueAutoLoad':'','KeyID':'17'})
        original = Library({'different-map-key': track}, [Playlist('P', ['Folder'], ['record-id'], '2', ['added'], 'legacy')],
            Path('/synthetic/master.db'), source_kind='rekordbox-db', source_library_id='123',
            hidden_ids={'hidden'}, removed_by_playlist={'2': {'removed'}}, title_junk=['rule'],
            source_binding_issues={'different-map-key': 'Keep unavailable'}, hide_untracked=True, hide_nokey=False)
        receiver = library_codec.LibraryReceiver(library_codec.describe(original), max_records=100)
        for kind, field, rows in library_codec.batches(original):receiver.add(kind, field, rows)
        self.assertEqual(asdict(receiver.finish()), asdict(original))


class RawMetadataObservations(unittest.TestCase):
    def test_related_uuid_replacement_stays_fresh_through_helper_readback_and_cache14(self):
        from soundbox import libcache
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve();source=root/'master.db'
        fixture(source)
        identities = {name:str(100+index) for index,name in enumerate(('Artist','Album','Genre','Label'))}
        original = {'djmd'+name+'.UUID':f'00000000-0000-4000-8000-{int(identity):012d}'
                    for name,identity in identities.items()}
        connection=_connect(source)
        try:
            for name,identity in identities.items():
                table='djmd'+name
                columns=list(connection.execute('PRAGMA table_info("'+table+'")'))
                row={column[1]:(0 if 'INT' in column[2].upper() else '2026-12-02 12:00:00.000 +00:00'
                               if column[1] in ('created_at','updated_at') else '') for column in columns}
                row.update(ID=identity,Name='Retained '+name,UUID=original[table+'.UUID'])
                connection.execute('INSERT INTO "'+table+'" ('+','.join('"'+key+'"' for key in row)+') VALUES ('
                    +','.join('?' for _ in row)+')',tuple(row.values()))
            connection.execute('UPDATE djmdContent SET '+','.join('"'+name+'ID"=?' for name in identities)
                               +' WHERE ID=?',(*identities.values(),'1'))
        finally:connection.close()
        create_reader = self.enterContext(fixture_readers(root, source))
        reader = create_reader(root / 'reader')
        self.addCleanup(reader.close)
        before=sha256(source.read_bytes()).hexdigest()
        first=reader.read_preview(source);first_snapshot=deepcopy(asdict(first))
        raw=first.tracks_by_id['1'].source_metadata_raw
        self.assertEqual({key:raw[key] for key in original},original)
        self.assertEqual({name:raw[name+'ID'] for name in identities},identities)
        old_cache=root/'first-cache.json';libcache.dump(first,old_cache)
        self.assertEqual(json.loads(old_cache.read_bytes())['schema'],14)
        cached_first=libcache.load(old_cache);self.assertIsNotNone(cached_first)
        cached_snapshot=deepcopy(asdict(cached_first));cached_bytes=old_cache.read_bytes()
        self.assertEqual(cached_first.tracks_by_id['1'].source_metadata_raw,raw)
        self.assertEqual(sha256(source.read_bytes()).hexdigest(),before)
        replacement={key:f'00000000-0000-4000-8000-{1000+index:012d}' for index,key in enumerate(original)}
        connection=_connect(source)
        try:
            for name,identity in identities.items():
                connection.execute('UPDATE "djmd'+name+'" SET UUID=? WHERE ID=?',
                                   (replacement['djmd'+name+'.UUID'],identity))
        finally:connection.close()
        changed=sha256(source.read_bytes()).hexdigest();self.assertNotEqual(changed,before)
        with mock.patch.object(rekordbox_db,'load_metadata_readback',side_effect=AssertionError('No parent fallback')):
            fresh=reader.read_metadata(first)
        current=fresh.tracks_by_id['1'].source_metadata_raw
        self.assertEqual(current,{**raw,**replacement})
        self.assertTrue(all(type(current[key]) is str for key in replacement))
        self.assertEqual(asdict(first),first_snapshot)
        self.assertEqual(asdict(cached_first),cached_snapshot)
        self.assertEqual(old_cache.read_bytes(),cached_bytes)
        new_cache=root/'fresh-cache.json';libcache.dump(fresh,new_cache)
        cached_fresh=libcache.load(new_cache);self.assertIsNotNone(cached_fresh)
        self.assertEqual(cached_fresh.tracks_by_id['1'].source_metadata_raw,current)
        self.assertIsNot(cached_fresh.tracks_by_id['1'].source_metadata_raw,current)
        self.assertEqual(sha256(source.read_bytes()).hexdigest(),changed)

    def test_complete_key_color_catalogs_stay_raw_fresh_and_source_immutable_through_ipc_and_cache(self):
        from soundbox import libcache
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve();source=root/'master.db'
        fixture(source)
        connection=_connect(source)
        try:
            for table,changes in (('djmdKey',dict(ID='700',ScaleName='Am',Seq=1)),
                                  ('djmdColor',dict(ID='7',Commnt='Blue',ColorCode=255,SortKey=6))):
                columns=list(connection.execute('PRAGMA table_info("'+table+'")'))
                row={column[1]:(0 if 'INT' in column[2].upper() else '2026-12-02 12:00:00.000 +00:00'
                               if column[1] in ('created_at','updated_at') else '') for column in columns}
                row.update(changes,UUID='catalog-'+changes['ID'],rb_local_synced=1,usn=9007199254740993)
                connection.execute('INSERT INTO "'+table+'" ('+','.join('"'+key+'"' for key in row)+') VALUES ('
                    +','.join('?' for _ in row)+')',tuple(row.values()))
            connection.execute("UPDATE djmdContent SET KeyID='700',ColorID='7' WHERE ID='1'")
        finally:connection.close()
        create_reader = self.enterContext(fixture_readers(root, source))
        reader = create_reader(root / 'reader')
        self.addCleanup(reader.close)
        before=sha256(source.read_bytes()).hexdigest()
        first=reader.read_preview(source)
        self.assertEqual(first.tracks_by_id['1'].key,'8A')
        self.assertEqual(first.source_metadata_catalogs['key'][0]['ScaleName'],'Am')
        self.assertEqual(first.source_metadata_catalogs['color'][0]['Commnt'],'Blue')
        self.assertEqual(first.source_metadata_catalogs['key'][0]['usn'],9007199254740993)
        self.assertIs(type(first.source_metadata_catalogs['key'][0]['usn']),int)
        self.assertEqual(sha256(source.read_bytes()).hexdigest(),before)
        connection=_connect(source)
        try:connection.execute("UPDATE djmdKey SET ScaleName='Em' WHERE ID='700'")
        finally:connection.close()
        second=reader.read_metadata(first)
        self.assertEqual(second.source_metadata_catalogs['key'][0]['ScaleName'],'Em')
        self.assertEqual(first.source_metadata_catalogs['key'][0]['ScaleName'],'Am')
        self.assertEqual(second.tracks_by_id['1'].key,'9A')
        path=root/'cache.json';libcache.dump(second,path)
        self.assertEqual(libcache.load(path).source_metadata_catalogs,second.source_metadata_catalogs)

    def test_generated_native_readback_keeps_typed_cells_through_helper_and_cache(self):
        from soundbox import libcache
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source=root/'master.db'
        values=dict(ArtistID=None,AlbumID='',GenreID=None,LabelID=None,KeyID='0',
            ReleaseYear=None,ReleaseDate='',Commnt=None,DJPlayCount=None,
            Rating=0,ColorID='0',HotCueAutoLoad='',Lyricist=None)
        fixture(source,nullable_content=values)
        def update(changes):
            connection=_connect(source)
            try:
                connection.execute('UPDATE djmdContent SET '+','.join('"'+key+'"=?' for key in changes)
                    +' WHERE ID=?',(*changes.values(),'1'))
            finally:connection.close()
        update(values)
        connection = _connect(source, readonly=True)
        try:
            eligibility_columns = ('Analysed', 'FileType', 'ServiceID', 'ContentLink', 'usn',
                'DeliveryControl', 'rb_data_status', 'rb_local_data_status',
                'rb_local_deleted', 'rb_local_synced')
            eligibility = dict(zip(eligibility_columns, connection.execute(
                'SELECT ' + ','.join('"' + name + '"' for name in eligibility_columns)
                + " FROM djmdContent WHERE ID='1'").fetchone(), strict=True))
        finally:
            connection.close()
        create_reader = self.enterContext(fixture_readers(root, source))
        reader = create_reader(root / 'reader')
        self.addCleanup(reader.close)
        before=sha256(source.read_bytes()).hexdigest()
        first=reader.read_preview(source)
        track=first.tracks_by_id['1']
        expected={'Title':'日本語 - Song',**values, **eligibility}
        self.assertEqual(track.source_metadata_raw,expected)
        self.assertIs(type(track.source_metadata_raw['Rating']),int)
        self.assertEqual((track.year,track.rating,track.info['hotCueAutoLoad']),('','','Off'))
        self.assertEqual(sha256(source.read_bytes()).hexdigest(),before)
        # A VARCHAR fixture stores PlayCount as text. Preserve that observation;
        # a display codec must not manufacture an accepted native integer.
        changes=dict(ReleaseYear=0,Rating=None,DJPlayCount='0',ColorID=None,
                     HotCueAutoLoad=None,KeyID='00')
        update(changes)
        before=sha256(source.read_bytes()).hexdigest()
        second=reader.read_metadata(first)
        current=second.tracks_by_id['1']
        self.assertEqual(current.source_metadata_raw,{**expected,**changes})
        self.assertIs(type(current.source_metadata_raw['ReleaseYear']),int)
        self.assertIs(type(current.source_metadata_raw['DJPlayCount']),str)
        self.assertEqual(track.source_metadata_raw,expected)
        self.assertEqual(sha256(source.read_bytes()).hexdigest(),before)
        path=root/'cache.json';libcache.dump(second,path)
        cached=libcache.decode(path.read_bytes())
        self.assertIsNotNone(cached)
        self.assertEqual(cached.tracks_by_id['1'].source_metadata_raw,current.source_metadata_raw)
        self.assertIs(type(cached.tracks_by_id['1'].source_metadata_raw['ReleaseYear']),int)
        self.assertIs(type(cached.tracks_by_id['1'].source_metadata_raw['DJPlayCount']),str)


class NativeReaderResponseFences(unittest.TestCase):
    def reader(self, boundary, response):
        from soundbox import native_reader_process as reader

        class Channel:
            def send(self, message):self.message = message

            def receive(self):
                message = self.message
                if message[0] == boundary:
                    return response(message[2]), 100
                sequence = message[3] if message[0] == 'input' else 0
                return ('ack', reader.VERSION, message[2], sequence), 100

        class Worker:
            available = True

            def __init__(self):self.channel = Channel();self.invalidations = []
            def start(self):return ('ready', reader.MODE, reader.VERSION, library_codec.SCHEMA)
            def invalidate(self, error):
                self.available = False
                self.invalidations.append(error)

        worker = Worker()
        return reader.NativeReaderProcess(Path('/synthetic/state'), process=worker), worker

    def previous(self):
        return Library({'1': Track('1', 'Preserved title', '', 'file:///synthetic/song.wav')},
                       [], '/synthetic/master.db', source_kind='rekordbox-db', source_library_id='123')

    def test_truncated_error_invalidates_helper_at_every_exchange_boundary(self):
        for boundary in ('begin', 'input', 'read'):
            with self.subTest(boundary=boundary):
                reader, worker = self.reader(boundary, lambda nonce: ('error', 1, nonce))
                previous = self.previous();before = deepcopy(asdict(previous))
                with self.assertRaises(ProtocolError):reader.read_metadata(previous)
                self.assertFalse(reader.available)
                self.assertEqual(len(worker.invalidations), 1)
                self.assertEqual(asdict(previous), before)

    def test_malformed_error_shape_and_identity_never_leave_helper_admitted(self):
        responses = (
            lambda nonce: ('error',),
            lambda nonce: ('error', 1),
            lambda nonce: ('error', 1, nonce, None),
            lambda nonce: ('error', 1, nonce, 'message', 'extra'),
            lambda nonce: ('error', True, nonce, 'message'),
            lambda nonce: ('error', 1, 'different-request', 'message'),
        )
        for response in responses:
            with self.subTest(response=response):
                reader, worker = self.reader('begin', response)
                with self.assertRaisesRegex(ProtocolError, 'Invalid native reader failure response'):
                    reader.read_preview('/synthetic/master.db')
                self.assertFalse(reader.available)
                self.assertEqual(len(worker.invalidations), 1)

    def test_valid_remote_error_keeps_its_message_and_invalidates_helper(self):
        reader, worker = self.reader('begin', lambda nonce: ('error', 1, nonce, 'Generated reader failure'))
        with self.assertRaisesRegex(ProtocolError, 'Could not read the native library: Generated reader failure'):
            reader.read_preview('/synthetic/master.db')
        self.assertFalse(reader.available)
        self.assertEqual(len(worker.invalidations), 1)

    def test_truncated_error_from_owned_actor_invalidates_before_join_and_preserves_library(self):
        import sys
        from soundbox.native_reader_process import MODE
        from soundbox.worker_process import WorkerProcess

        actor = '''import sys
from soundbox import library_codec
from soundbox.native_reader_process import MODE, VERSION
from soundbox.worker_protocol import PipeChannel, ProtocolError
channel = PipeChannel(int(sys.argv[-2]), int(sys.argv[-1]))
channel.send(('ready', MODE, VERSION, library_codec.SCHEMA))
message, _ = channel.receive()
channel.send(('error', VERSION, message[2]))
try:
    if channel.receive()[0] == ('stop',):channel.send(('stopped', MODE))
except ProtocolError:
    pass
channel.close()
'''
        with tempfile.TemporaryDirectory() as folder:
            worker = WorkerProcess(MODE, Path(folder), command=(sys.executable, '-c', actor))
            reader = NativeReaderProcess(Path(folder), process=worker)
            self.addCleanup(reader.close)
            previous = self.previous();before = deepcopy(asdict(previous))
            with self.assertRaises(ProtocolError):reader.read_metadata(previous)
            child = worker.process
            self.assertIsNotNone(child)
            self.assertFalse(reader.available)
            self.assertIs(worker.process, child)
            self.assertEqual(asdict(previous), before)
            reader.close()
            self.assertEqual(child.returncode, 0)


class NativeReaderRequestFences(unittest.TestCase):
    def test_invalid_rpc_counts_sequences_nonce_and_executable_operations_never_open_a_source(self):
        from soundbox import native_reader_worker
        nonce = 'a' * 32
        begin = ('begin', 1, nonce, 'metadata', ('/synthetic/master.db', 'rekordbox-db', '123'),
                 (('paths', 1), ('bindings', 0)))
        row = ('map-key', 'track-id', '1', 'uuid', 'file:///canonical.wav', '/raw.wav', False)
        cases = [
            [('begin', 1, nonce, 'apply', ('/synthetic/master.db',), ())],
            [('begin', True, nonce, 'metadata', begin[4], begin[5])],
            [('begin', 1, nonce, 'metadata', begin[4], (('paths', -1), ('bindings', 0)))],
            [('begin', 1, nonce, 'metadata', begin[4], (('paths', True), ('bindings', 0)))],
            [begin, ('read', 1, nonce)],
            [begin, ('input', 1, nonce, 2, 'paths', [row])],
            [begin, ('input', 1, nonce, True, 'paths', [row])],
            [begin, ('input', 1, 'b' * 32, 1, 'paths', [row])],
            [begin, ('input', 1, nonce, 1, 'paths', [row, row])],
        ]
        for messages in cases:
            with self.subTest(messages=messages):
                class Channel:
                    def __init__(self):self.messages = iter([*messages, ('stop',)]);self.sent = []
                    def receive(self):return next(self.messages), 100
                    def send(self, value):self.sent.append(value);return 100
                channel = Channel()
                with mock.patch.object(native_reader_worker.rekordbox_db, 'load_metadata_readback',
                        side_effect=AssertionError('No source read before complete safe request')) as read:
                    native_reader_worker.serve(channel, Path('/synthetic/state'))
                read.assert_not_called()
                self.assertTrue(any(message[0] == 'error' for message in channel.sent))
